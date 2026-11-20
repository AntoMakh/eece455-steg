"""Generate RGB carrier images using the pretrained CIFAR-10 diffusion model.

The CPU baseline is unconditional. A seed fixes the starting noise, DDIM
denoises it, and the native 32-pixel image is resized to 512 pixels before
embedding to provide usable Fourier capacity. Inference runs through the
backend in ``backend.py`` (ONNX Runtime by default).
"""

from __future__ import annotations

from dataclasses import dataclass
import io
import json
import time

import numpy as np
from PIL import Image, PngImagePlugin

from . import sampler
from .backend import (
    MODEL_ID,
    MODEL_REVISION,
    GenerationBusy,
    GenerationUnavailable,
    load_model,
    model_lock as _generation_lock,
    runtime_versions,
)

__all__ = [
    "MODEL_ID", "MODEL_REVISION", "GenerationBusy", "GenerationConfig", "GenerationUnavailable",
    "generate_carrier", "generate_png",
]


@dataclass(frozen=True)
class GenerationConfig:
    steps: int = 50
    output_size: int = 512

    def validate(self):
        if type(self.steps) is not int or not 10 <= self.steps <= 100:
            raise ValueError("Choose 10 to 100 diffusion steps.")
        if type(self.output_size) is not int or self.output_size != 512:
            raise ValueError("This baseline exports 512 x 512 carrier images.")


def generate_carrier(prompt: str, seed: int, config: GenerationConfig | None = None) -> np.ndarray:
    """Return an opaque RGB uint8 carrier; no message or recovery key is accepted."""
    config = config or GenerationConfig()
    config.validate()
    if type(seed) is not int or not 0 <= seed <= 4_294_967_295:
        raise ValueError("Choose a whole-number seed from 0 to 4294967295.")
    if not isinstance(prompt, str) or prompt.strip():
        raise ValueError("The initial CPU model is unconditional. Use an empty prompt.")
    if not _generation_lock.acquire(blocking=False):
        raise GenerationBusy("Another carrier is being generated. Try again when it finishes.")
    try:
        model = load_model()
        noise = np.random.default_rng(seed).standard_normal((3, 32, 32))
        try:
            native = sampler.generate(model, noise, config.steps)
        except (RuntimeError, OSError, MemoryError) as error:
            raise GenerationUnavailable("Carrier generation could not finish. Check available memory and retry.") from error
        image = Image.fromarray(native).resize((config.output_size, config.output_size), Image.Resampling.LANCZOS)
        return np.asarray(image, dtype=np.uint8)
    finally:
        _generation_lock.release()


def generate_png(seed: int, config: GenerationConfig | None = None) -> tuple[bytes, dict]:
    """Generate a carrier PNG with non-secret provenance embedded as PNG metadata."""
    config = config or GenerationConfig()
    started = time.perf_counter()
    pixels = generate_carrier("", seed, config)
    metadata = {
        "generator": "diffusion_channel.v2",
        "model_id": MODEL_ID,
        "requested_revision": MODEL_REVISION,
        "license": "Apache-2.0",
        "scheduler": "DDIM, eta 0, leading spacing",
        "noise": "NumPy default_rng(seed) standard normal",
        "seed": seed,
        "steps": config.steps,
        "native_size": [32, 32],
        "output_size": [config.output_size, config.output_size],
        "resampling": "LANCZOS before embedding",
        "device": "cpu",
        **runtime_versions(),
        "duration_seconds": round(time.perf_counter() - started, 3),
    }
    info = PngImagePlugin.PngInfo()
    info.add_text("LackryptCarrier", json.dumps(metadata, sort_keys=True))
    output = io.BytesIO()
    Image.fromarray(pixels).save(output, format="PNG", pnginfo=info)
    return output.getvalue(), metadata
