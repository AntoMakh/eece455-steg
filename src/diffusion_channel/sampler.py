"""Deterministic DDIM sampling and inversion in pixel space.

``eps_model(x, t)`` is any callable returning the predicted noise for a
float64 tensor of shape (1, 3, 32, 32) at integer training timestep ``t``.
The real model wraps the pretrained UNet; tests pass a closed-form predictor.
PyTorch is imported lazily so the rest of the application never needs it.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

import numpy as np

TRAIN_TIMESTEPS = 1000


@dataclass(frozen=True)
class DiffusionModel:
    eps_model: Callable
    alphas_cumprod: "object"  # float64 torch tensor of length TRAIN_TIMESTEPS


def timesteps(steps: int) -> list[int]:
    """Ascending DDIM timesteps, e.g. 0, 20, ..., 980 for 50 steps."""
    if TRAIN_TIMESTEPS % steps:
        raise ValueError("The step count must divide 1000.")
    return list(range(0, TRAIN_TIMESTEPS, TRAIN_TIMESTEPS // steps))


def generate(model: DiffusionModel, noise: np.ndarray, steps: int) -> np.ndarray:
    """Run DDIM (eta = 0) from starting noise to an RGB uint8 image (32, 32, 3)."""
    import torch

    ac = model.alphas_cumprod
    order = timesteps(steps)[::-1]
    x = torch.as_tensor(noise, dtype=torch.float64)[None]
    with torch.inference_mode():
        for index, t in enumerate(order):
            a_t = ac[t]
            a_prev = ac[order[index + 1]] if index + 1 < len(order) else torch.tensor(1.0, dtype=torch.float64)
            eps = model.eps_model(x, t)
            x0 = (x - (1 - a_t).sqrt() * eps) / a_t.sqrt()
            x = a_prev.sqrt() * x0 + (1 - a_prev).sqrt() * eps
    return to_pixels(x[0].numpy())


def invert(model: DiffusionModel, pixels: np.ndarray, steps: int) -> np.ndarray:
    """Estimate the starting noise (3, 32, 32) that DDIM maps to ``pixels``."""
    import torch

    ac = model.alphas_cumprod
    x = torch.as_tensor(from_pixels(pixels), dtype=torch.float64)[None]
    a_prev = torch.tensor(1.0, dtype=torch.float64)
    with torch.inference_mode():
        for t in timesteps(steps):
            a_t = ac[t]
            eps = model.eps_model(x, t)
            x0 = (x - (1 - a_prev).sqrt() * eps) / a_prev.sqrt()
            x = a_t.sqrt() * x0 + (1 - a_t).sqrt() * eps
            a_prev = a_t
    return x[0].numpy()


def to_pixels(x: np.ndarray) -> np.ndarray:
    """Map a (3, 32, 32) array in [-1, 1] to an RGB uint8 image."""
    return np.round((np.clip(x, -1.0, 1.0) + 1.0) * 127.5).astype(np.uint8).transpose(1, 2, 0)


def from_pixels(pixels: np.ndarray) -> np.ndarray:
    return pixels.astype(np.float64).transpose(2, 0, 1) / 127.5 - 1.0


def unet_model(pipeline) -> DiffusionModel:
    """Wrap a loaded diffusers DDIM/DDPM pipeline."""
    import torch

    unet = pipeline.unet.eval()

    def eps_model(x, t):
        return unet(x.float(), t).sample.double()

    return DiffusionModel(eps_model, pipeline.scheduler.alphas_cumprod.to(torch.float64))
