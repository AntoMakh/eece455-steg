"""Generate RGB carrier images using the pretrained CIFAR-10 diffusion model.

The initial CPU baseline is unconditional. Its native 32-pixel images are
resized to 512 pixels before embedding to provide usable message capacity.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from importlib.metadata import version
import io
import json
import os
from pathlib import Path
import threading
import time

import numpy as np
from PIL import Image, PngImagePlugin

MODEL_ID = "google/ddpm-cifar10-32"
MODEL_REVISION = "267b167dc01f0e4e61923ea244e8b988f84deb80"
_generation_lock = threading.Lock()


class GenerationUnavailable(RuntimeError):
    """The optional inference dependencies or checkpoint are unavailable."""


class GenerationBusy(RuntimeError):
    """A generation request is already using the shared CPU pipeline."""


@dataclass(frozen=True)
class GenerationConfig:
    steps: int = 50
    output_size: int = 512

    def validate(self):
        if type(self.steps) is not int or not 10 <= self.steps <= 100:
            raise ValueError("Choose 10 to 100 diffusion steps.")
        if type(self.output_size) is not int or self.output_size != 512:
            raise ValueError("This baseline exports 512 x 512 carrier images.")


@lru_cache(maxsize=1)
def _load_pipeline():
    try:
        import torch
        from diffusers import DDIMPipeline, DDIMScheduler
    except ImportError as error:
        raise GenerationUnavailable(
            'Carrier generation needs the optional diffusion dependencies. '
            'Install them with python -m pip install -e ".[diffusion]" and restart the server.'
        ) from error

    source = os.environ.get("LACKRYPT_DIFFUSION_MODEL_PATH", MODEL_ID)
    cache = os.environ.get("LACKRYPT_MODEL_CACHE")
    if cache is None:
        cache = str(Path(__file__).resolve().parents[2] / ".cache" / "huggingface")
    try:
        torch.set_num_threads(min(4, os.cpu_count() or 1))
        pipeline = DDIMPipeline.from_pretrained(
            source,
            revision=MODEL_REVISION if source == MODEL_ID else None,
            cache_dir=cache,
            use_safetensors=True,
            low_cpu_mem_usage=False,
        )
        pipeline.scheduler = DDIMScheduler.from_config(pipeline.scheduler.config)
        pipeline.to("cpu")
        pipeline.set_progress_bar_config(disable=True)
        return pipeline
    except Exception as error:
        raise GenerationUnavailable(
            "The diffusion checkpoint could not be loaded. Check the model download "
            "and the diffusion installation, then try again."
        ) from error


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
        pipeline = _load_pipeline()
        import torch

        generator = torch.Generator(device="cpu").manual_seed(seed)
        try:
            with torch.inference_mode():
                image = pipeline(
                    generator=generator,
                    num_inference_steps=config.steps,
                    eta=0.0,
                ).images[0]
        except (RuntimeError, OSError) as error:
            raise GenerationUnavailable("Carrier generation could not finish. Check available memory and retry.") from error
        if image.size != (32, 32):
            raise GenerationUnavailable("The configured model does not match the 32-pixel CPU baseline.")
        image = image.convert("RGB").resize(
            (config.output_size, config.output_size), Image.Resampling.LANCZOS
        )
        return np.asarray(image, dtype=np.uint8)
    finally:
        _generation_lock.release()


def generate_png(seed: int, config: GenerationConfig | None = None) -> tuple[bytes, dict]:
    """Generate a carrier PNG with non-secret provenance embedded as PNG metadata."""
    config = config or GenerationConfig()
    started = time.perf_counter()
    pixels = generate_carrier("", seed, config)
    local_model = bool(os.environ.get("LACKRYPT_DIFFUSION_MODEL_PATH"))
    metadata = {
        "generator": "diffusion_channel.v1",
        "model_id": MODEL_ID,
        "requested_revision": MODEL_REVISION,
        "model_source": "local mirror" if local_model else "Hugging Face pinned revision",
        "license": "Apache-2.0",
        "scheduler": "DDIM",
        "seed": seed,
        "steps": config.steps,
        "native_size": [32, 32],
        "output_size": [config.output_size, config.output_size],
        "resampling": "LANCZOS before embedding",
        "device": "cpu",
        "torch_version": version("torch"),
        "diffusers_version": version("diffusers"),
        "duration_seconds": round(time.perf_counter() - started, 3),
    }
    info = PngImagePlugin.PngInfo()
    info.add_text("LackryptCarrier", json.dumps(metadata, sort_keys=True))
    output = io.BytesIO()
    Image.fromarray(pixels).save(output, format="PNG", pnginfo=info)
    return output.getvalue(), metadata
