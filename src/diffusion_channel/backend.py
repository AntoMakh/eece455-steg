"""Load the pinned CIFAR-10 diffusion model for CPU inference.

The default backend is ONNX Runtime, which is small enough for serverless
hosting. The repository ships only the network graph
(``resources/ddpm_cifar10_32_unet.onnx``). Its parameters are external-data
references into the checkpoint's own ``diffusion_pytorch_model.safetensors``,
which is downloaded once from the pinned Hugging Face revision (no account or
key needed), checked against a fixed SHA-256, and cached.

Set ``LACKRYPT_DIFFUSION_BACKEND=torch`` to use the PyTorch/diffusers UNet
instead, for development and cross-checks.

Environment variables:

``LACKRYPT_MODEL_CACHE``           cache directory (default ``.cache/lackrypt-model``
                                   in the checkout, else the system temp directory)
``LACKRYPT_DIFFUSION_MODEL_PATH``  a local directory that already holds the weights file
``LACKRYPT_DIFFUSION_BACKEND``     ``onnx`` (default) or ``torch``
``LACKRYPT_DIFFUSION_THREADS``     inference threads (default: usable cores, at most 4)
"""

from __future__ import annotations

from functools import lru_cache
import hashlib
from importlib import resources
import os
from pathlib import Path
import shutil
import tempfile
import threading
import urllib.request

import numpy as np

from .sampler import DiffusionModel

MODEL_ID = "google/ddpm-cifar10-32"
MODEL_REVISION = "267b167dc01f0e4e61923ea244e8b988f84deb80"
WEIGHTS_FILE = "diffusion_pytorch_model.safetensors"
WEIGHTS_SHA256 = "1558dbe3fb093b0857d473e376b711eeda1b186c557be5e85b3a56300cd49f0f"
WEIGHTS_URL = f"https://huggingface.co/{MODEL_ID}/resolve/{MODEL_REVISION}/{WEIGHTS_FILE}"
GRAPH_FILE = "ddpm_cifar10_32_unet.onnx"
TRAIN_TIMESTEPS = 1000
BETA_START, BETA_END = 0.0001, 0.02

model_lock = threading.Lock()


class GenerationUnavailable(RuntimeError):
    """The optional inference dependencies or checkpoint are unavailable."""


class GenerationBusy(RuntimeError):
    """A request is already using the shared CPU model."""


def backend_name() -> str:
    name = os.environ.get("LACKRYPT_DIFFUSION_BACKEND", "onnx").strip().lower()
    if name not in {"onnx", "torch"}:
        raise GenerationUnavailable("LACKRYPT_DIFFUSION_BACKEND must be onnx or torch.")
    return name


def alphas_cumprod() -> np.ndarray:
    """The checkpoint's linear beta schedule, computed in float32 as diffusers does."""
    betas = np.linspace(BETA_START, BETA_END, TRAIN_TIMESTEPS, dtype=np.float32)
    return np.cumprod(1.0 - betas, dtype=np.float32).astype(np.float64)


def _threads() -> int:
    """Threads for inference: the cores this process may use, capped at 4.

    Serverless hosts often report more CPUs than a function is allotted, and
    oversubscribed threads are several times slower. ``LACKRYPT_DIFFUSION_THREADS``
    overrides the choice.
    """
    configured = os.environ.get("LACKRYPT_DIFFUSION_THREADS")
    if configured and configured.isdigit() and int(configured) > 0:
        return int(configured)
    try:
        available = len(os.sched_getaffinity(0))
    except (AttributeError, OSError):
        available = os.cpu_count() or 1
    return max(1, min(4, available))


def cache_directory() -> Path:
    configured = os.environ.get("LACKRYPT_MODEL_CACHE")
    if configured:
        return Path(configured)
    checkout = Path(__file__).resolve().parents[2] / ".cache" / "lackrypt-model"
    try:
        checkout.mkdir(parents=True, exist_ok=True)
        if os.access(checkout, os.W_OK):
            return checkout
    except OSError:
        pass
    return Path(tempfile.gettempdir()) / "lackrypt-model"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def weights_path() -> Path:
    """Return a verified local copy of the pinned weights, downloading it if needed."""
    mirror = os.environ.get("LACKRYPT_DIFFUSION_MODEL_PATH")
    if mirror:
        path = Path(mirror) / WEIGHTS_FILE
        if not path.is_file() or _sha256(path) != WEIGHTS_SHA256:
            raise GenerationUnavailable(
                f"{path} is missing or is not the pinned {MODEL_ID} checkpoint."
            )
        return path
    directory = cache_directory()
    path = directory / WEIGHTS_FILE
    if path.is_file() and path.stat().st_size > 0:
        return path
    directory.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(suffix=".download", dir=directory)
    try:
        with os.fdopen(descriptor, "wb") as stream, urllib.request.urlopen(WEIGHTS_URL, timeout=120) as response:
            shutil.copyfileobj(response, stream, 1 << 20)
        if _sha256(Path(temporary)) != WEIGHTS_SHA256:
            raise GenerationUnavailable("The downloaded diffusion weights did not match the pinned checksum.")
        os.replace(temporary, path)
    except OSError as error:
        raise GenerationUnavailable(
            "The diffusion weights could not be downloaded from Hugging Face. Check the network "
            "connection, or set LACKRYPT_DIFFUSION_MODEL_PATH to a local copy."
        ) from error
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    return path


def _onnx_model() -> DiffusionModel:
    try:
        import onnxruntime
    except ImportError as error:
        raise GenerationUnavailable(
            'The diffusion model needs ONNX Runtime. Install it with python -m pip install -e ".[diffusion]" '
            "and restart the server."
        ) from error
    weights = weights_path()
    # External-data locations are resolved next to the graph, so keep a copy beside the weights.
    graph = weights.parent / GRAPH_FILE
    packaged = resources.files("diffusion_channel").joinpath(f"resources/{GRAPH_FILE}").read_bytes()
    if not graph.is_file() or graph.read_bytes() != packaged:
        try:
            graph.write_bytes(packaged)
        except OSError:
            # A read-only mirror: stage the graph and a link to the weights in the cache.
            staging = cache_directory()
            staging.mkdir(parents=True, exist_ok=True)
            graph = staging / GRAPH_FILE
            graph.write_bytes(packaged)
            link = staging / WEIGHTS_FILE
            if not link.exists():
                os.symlink(weights, link)
    options = onnxruntime.SessionOptions()
    options.intra_op_num_threads = _threads()
    options.inter_op_num_threads = 1
    try:
        session = onnxruntime.InferenceSession(str(graph), options, providers=["CPUExecutionProvider"])
    except Exception as error:  # ONNX Runtime raises its own exception types
        raise GenerationUnavailable("The diffusion graph could not be loaded by ONNX Runtime.") from error

    def eps_model(x: np.ndarray, t: int) -> np.ndarray:
        sample = np.ascontiguousarray(x, dtype=np.float32)
        return session.run(None, {"sample": sample, "timestep": np.array([t], dtype=np.int64)})[0].astype(np.float64)

    return DiffusionModel(eps_model, alphas_cumprod())


def _torch_model() -> DiffusionModel:
    try:
        import torch
        from diffusers import UNet2DModel
    except ImportError as error:
        raise GenerationUnavailable(
            'The torch backend needs python -m pip install -e ".[diffusion-torch]".'
        ) from error
    torch.set_num_threads(_threads())
    try:
        unet = UNet2DModel.from_pretrained(
            str(weights_path().parent) if os.environ.get("LACKRYPT_DIFFUSION_MODEL_PATH") else MODEL_ID,
            revision=None if os.environ.get("LACKRYPT_DIFFUSION_MODEL_PATH") else MODEL_REVISION,
            cache_dir=str(cache_directory() / "huggingface"), use_safetensors=True,
        ).eval()
    except Exception as error:
        raise GenerationUnavailable("The diffusion checkpoint could not be loaded with diffusers.") from error

    def eps_model(x: np.ndarray, t: int) -> np.ndarray:
        with torch.inference_mode():
            return unet(torch.from_numpy(np.asarray(x, dtype=np.float32)), t).sample.double().numpy()

    return DiffusionModel(eps_model, alphas_cumprod())


@lru_cache(maxsize=2)
def _load(name: str) -> DiffusionModel:
    return _onnx_model() if name == "onnx" else _torch_model()


def load_model() -> DiffusionModel:
    """The shared pretrained model for the configured backend, loaded once per process."""
    return _load(backend_name())


def runtime_versions() -> dict:
    from importlib.metadata import PackageNotFoundError, version

    name = backend_name()
    packages = ["onnxruntime"] if name == "onnx" else ["torch", "diffusers"]
    found = {}
    for package in packages:
        try:
            found[package] = version(package)
        except PackageNotFoundError:
            found[package] = None
    return {"backend": name, **found}
