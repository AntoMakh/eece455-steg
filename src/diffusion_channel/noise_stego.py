"""Hide a short message in the starting noise of a diffusion model.

``hide_message`` turns an encrypted, error-corrected message into standard
Gaussian starting noise and lets the pretrained model denoise it into an
ordinary-looking image. ``reveal_message`` runs DDIM backwards to estimate the
noise and decodes it with the recovery key. ``detect`` reports what can be
said about an image with and without that key.

The sender verifies every image by revealing it before returning it. If the
self-check fails, which happens for a minority of noise draws, it retries
with fresh noise.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache
import io
import math
import os
import time

import numpy as np
from PIL import Image

from common.errors import AuthenticationFailure, CorruptPacket, StegError, UnsupportedInput

from . import noise_coding as coding
from . import sampler
from .generation import GenerationBusy, _generation_lock, _load_pipeline

STEPS = 50
EXPORT_SIZE = 512
MAX_ATTEMPTS = 4
MAX_MESSAGE_BYTES = coding.MAX_MESSAGE_BYTES


class HidingFailed(StegError):
    """No noise draw passed the sender's self-check within the attempt budget."""


@dataclass
class HideResult:
    image: np.ndarray            # exported RGB uint8, EXPORT_SIZE x EXPORT_SIZE
    native: np.ndarray           # 32 x 32 model output
    attempts: int
    metadata: dict = field(default_factory=dict)


@lru_cache(maxsize=1)
def _pretrained_model() -> sampler.DiffusionModel:
    import torch

    torch.set_num_threads(min(4, os.cpu_count() or 1))
    return sampler.unet_model(_load_pipeline())


class _ModelSession:
    """Serialize use of the shared CPU model with the carrier generator's lock."""

    def __init__(self, model):
        self.model = model

    def __enter__(self):
        if not _generation_lock.acquire(blocking=False):
            raise GenerationBusy("The diffusion model is busy with another request. Try again when it finishes.")
        try:
            return self.model or _pretrained_model()
        except BaseException:
            _generation_lock.release()
            raise

    def __exit__(self, *exc):
        _generation_lock.release()


# ---------------------------------------------------------------- image sizing

def export_image(native: np.ndarray, size: int = EXPORT_SIZE) -> np.ndarray:
    """Zoom the 32-pixel model output with nearest-neighbor blocks (pixel art).

    Each model pixel becomes a flat square, so no detail is invented and the
    receiver can recover the exact 32 x 32 pixels.
    """
    if size % coding.SIZE:
        raise ValueError("The export size must be a multiple of 32.")
    factor = size // coding.SIZE
    return np.repeat(np.repeat(native, factor, axis=0), factor, axis=1)


def native_image(image: np.ndarray) -> np.ndarray:
    """Reduce an exported image back to the model's 32 x 32 resolution."""
    if not isinstance(image, np.ndarray) or image.ndim != 3 or image.shape[2] != 3 or image.dtype != np.uint8:
        raise UnsupportedInput("Choose an RGB image.")
    if image.shape[:2] == (coding.SIZE, coding.SIZE):
        return image
    height, width = image.shape[:2]
    if height != width or height % coding.SIZE:
        raise UnsupportedInput("Diffusion images are square multiples of 32 pixels. Use the PNG exactly as it was exported.")
    factor = height // coding.SIZE
    blocks = image.reshape(coding.SIZE, factor, coding.SIZE, factor, 3).astype(np.float64)
    return np.round(blocks.mean(axis=(1, 3))).astype(np.uint8)


def encode_png(pixels: np.ndarray) -> bytes:
    """PNG bytes with no text metadata, so clean and stego exports look alike."""
    output = io.BytesIO()
    Image.fromarray(pixels).save(output, format="PNG")
    return output.getvalue()


# ---------------------------------------------------------------- core operations

def _decode(model, native: np.ndarray, key: bytes) -> tuple[bytes, dict]:
    noise = sampler.invert(model, native, STEPS)
    frame, diagnostics = coding.noise_to_frame(noise, key)
    return coding.open_frame(frame, key), diagnostics


def hide_message(message: bytes, key: bytes, *, model=None, max_attempts: int = MAX_ATTEMPTS,
                 export_size: int = EXPORT_SIZE, rng: np.random.Generator | None = None) -> HideResult:
    """Generate an image whose diffusion starting noise carries ``message``."""
    started = time.perf_counter()
    frame = coding.seal(message, key)  # validates key and capacity before any model work
    with _ModelSession(model) as active:
        for attempt in range(1, max_attempts + 1):
            noise = coding.frame_to_noise(frame, key, rng)
            native = sampler.generate(active, noise, STEPS)
            exported = export_image(native, export_size)
            try:
                recovered, diagnostics = _decode(active, native_image(exported), key)
            except (AuthenticationFailure, CorruptPacket):
                continue
            if recovered == message:
                return HideResult(exported, native, attempt, {
                    "method": "diffusion-noise",
                    "protocol": coding.PROTOCOL,
                    "steps": STEPS,
                    "attempts": attempt,
                    "message_bytes": len(message),
                    "capacity_bytes": MAX_MESSAGE_BYTES,
                    "native_size": [coding.SIZE, coding.SIZE],
                    "output_size": [export_size, export_size],
                    "self_check": diagnostics,
                    "duration_seconds": round(time.perf_counter() - started, 3),
                })
    raise HidingFailed(f"The message could not be verified after {max_attempts} noise draws. Try again.")


def reveal_message(image: np.ndarray, key: bytes, *, model=None) -> bytes:
    """Recover the message hidden by ``hide_message``. Raises AuthenticationFailure otherwise."""
    native = native_image(image)
    coding._check_key(key)
    with _ModelSession(model) as active:
        return _decode(active, native, key)[0]


def generate_clean(*, model=None, export_size: int = EXPORT_SIZE,
                   rng: np.random.Generator | None = None) -> np.ndarray:
    """Same pipeline as ``hide_message`` but from plain Gaussian noise (no message)."""
    rng = rng or np.random.default_rng(int.from_bytes(os.urandom(32), "big"))
    noise = rng.standard_normal((coding.CHANNELS, coding.SIZE, coding.SIZE))
    with _ModelSession(model) as active:
        return export_image(sampler.generate(active, noise, STEPS), export_size)


# ---------------------------------------------------------------- detection

def _normal_cdf(values: np.ndarray) -> np.ndarray:
    return 0.5 * (1.0 + np.vectorize(math.erf)(values / math.sqrt(2.0)))


def _ks_statistic(values: np.ndarray) -> float:
    ordered = np.sort((values - values.mean()) / (values.std() or 1.0))
    cdf = _normal_cdf(ordered)
    n = len(ordered)
    return float(max(np.max(np.arange(1, n + 1) / n - cdf), np.max(cdf - np.arange(n) / n)))


def noise_statistics(noise: np.ndarray) -> dict:
    """Keyless statistics of an estimated starting noise."""
    flat = noise.reshape(-1)
    coefficients = coding.to_dct(noise).reshape(-1)
    standardized = (noise - noise.mean()) / (noise.std() or 1.0)
    horizontal = float(np.mean(standardized[:, :, 1:] * standardized[:, :, :-1]))
    vertical = float(np.mean(standardized[:, 1:, :] * standardized[:, :-1, :]))
    return {
        "noise_std": round(float(flat.std()), 4),
        "ks_statistic": round(_ks_statistic(flat), 4),
        "dct_positive_fraction": round(float(np.mean(coefficients > 0)), 4),
        "neighbor_correlation": round((horizontal + vertical) / 2, 4),
    }


def detect(image: np.ndarray, key: bytes | None = None, *, model=None) -> dict:
    """Invert an image and report keyless statistics and, with a key, a definite answer."""
    native = native_image(image)
    if key is not None:
        coding._check_key(key)
    with _ModelSession(model) as active:
        noise = sampler.invert(active, native, STEPS)
        regenerated = sampler.generate(active, noise, STEPS)
        keyed = None
        if key is not None:
            frame, diagnostics = coding.noise_to_frame(noise, key)
            try:
                coding.open_frame(frame, key)
                keyed = {"message_found": True, **diagnostics}
            except (AuthenticationFailure, CorruptPacket):
                keyed = {"message_found": False, **diagnostics}
    error = native.astype(np.float64) - regenerated.astype(np.float64)
    mse = float(np.mean(error ** 2))
    psnr = 99.0 if mse == 0 else 10 * math.log10(255.0 ** 2 / mse)
    statistics = noise_statistics(noise)
    statistics["reconstruction_psnr"] = round(psnr, 2)
    return {
        "method": "diffusion-noise",
        "steps": STEPS,
        "keyless": statistics,
        "keyed": keyed,
        "summary": _summarize(statistics, keyed),
    }


# Reconstruction PSNR at or above this value means DDIM inversion and
# regeneration reproduce the image closely, as they do for images this model
# generated. Calibrated by experiments/diffusion/evaluate_noise_stego.py.
ORIGIN_PSNR_THRESHOLD = 30.0


def _summarize(statistics: dict, keyed: dict | None) -> str:
    origin = (
        "The image inverts and regenerates closely, consistent with this diffusion model."
        if statistics["reconstruction_psnr"] >= ORIGIN_PSNR_THRESHOLD
        else "The image does not regenerate closely, so it probably did not come from this diffusion model."
    )
    if keyed is not None:
        verdict = (
            "The key opens an authenticated hidden message."
            if keyed["message_found"]
            else "This key does not open a hidden message."
        )
        return f"{verdict} {origin}"
    return (
        f"{origin} Without the key, the recovered noise statistics cannot show whether a message "
        "is present, because the scheme keeps the starting noise standard Gaussian."
    )
