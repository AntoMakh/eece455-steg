"""Deterministic DDIM sampling and inversion in pixel space, in NumPy.

``eps_model(x, t)`` is any callable returning the predicted noise for a
float64 array of shape (1, 3, 32, 32) at integer training timestep ``t``.
The backends in ``backend.py`` wrap the pretrained UNet; tests pass a
closed-form predictor, so no deep-learning library is needed here.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

import numpy as np

TRAIN_TIMESTEPS = 1000


@dataclass(frozen=True)
class DiffusionModel:
    eps_model: Callable[[np.ndarray, int], np.ndarray]
    alphas_cumprod: np.ndarray  # float64, length TRAIN_TIMESTEPS


def timesteps(steps: int) -> list[int]:
    """Ascending DDIM timesteps with "leading" spacing, e.g. 0, 20, ..., 980 for 50 steps."""
    if not 1 <= steps <= TRAIN_TIMESTEPS:
        raise ValueError("Choose 1 to 1000 steps.")
    ratio = TRAIN_TIMESTEPS // steps
    return list(range(0, steps * ratio, ratio))


def generate(model: DiffusionModel, noise: np.ndarray, steps: int) -> np.ndarray:
    """Run DDIM (eta = 0) from starting noise to an RGB uint8 image (32, 32, 3)."""
    ac = model.alphas_cumprod
    order = timesteps(steps)[::-1]
    x = np.asarray(noise, dtype=np.float64)[None]
    for index, t in enumerate(order):
        a_t = ac[t]
        a_prev = ac[order[index + 1]] if index + 1 < len(order) else 1.0
        eps = model.eps_model(x, t)
        x0 = (x - np.sqrt(1 - a_t) * eps) / np.sqrt(a_t)
        x = np.sqrt(a_prev) * x0 + np.sqrt(1 - a_prev) * eps
    return to_pixels(x[0])


def invert(model: DiffusionModel, pixels: np.ndarray, steps: int) -> np.ndarray:
    """Estimate the starting noise (3, 32, 32) that DDIM maps to ``pixels``."""
    ac = model.alphas_cumprod
    x = from_pixels(pixels)[None]
    a_prev = 1.0
    for t in timesteps(steps):
        a_t = ac[t]
        eps = model.eps_model(x, t)
        x0 = (x - np.sqrt(1 - a_prev) * eps) / np.sqrt(a_prev)
        x = np.sqrt(a_t) * x0 + np.sqrt(1 - a_t) * eps
        a_prev = a_t
    return x[0]


def to_pixels(x: np.ndarray) -> np.ndarray:
    """Map a (3, 32, 32) array in [-1, 1] to an RGB uint8 image."""
    return np.round((np.clip(x, -1.0, 1.0) + 1.0) * 127.5).astype(np.uint8).transpose(1, 2, 0)


def from_pixels(pixels: np.ndarray) -> np.ndarray:
    return pixels.astype(np.float64).transpose(2, 0, 1) / 127.5 - 1.0
