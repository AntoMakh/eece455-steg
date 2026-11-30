"""Load a pinned 256 x 256 Google DDPM for CPU inference (the HD diffusion mode).

Three subjects are available, all trained by Google with the same UNet and the
same linear beta schedule: bedrooms (LSUN), faces (CelebA-HQ) and churches
(LSUN). The checkpoints share one tensor layout, so a single packaged graph
(``resources/ddpm_256_unet.onnx``) serves all of them. Its parameters are
external-data references into the checkpoint's ``diffusion_pytorch_model.bin``,
downloaded once per subject from the pinned Hugging Face revision, checked
against a fixed SHA-256, and cached.

The 32 x 32 model in ``backend.py`` is unaffected. The shared ``model_lock``
keeps only one diffusion request on the CPU at a time.

Environment variables (besides those in ``backend.py``):

``LACKRYPT_HD_MODEL_PATH``  a directory with ``<subject>/diffusion_pytorch_model.bin``
                            (real files, writable directories: the graph is placed beside them)
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
import hashlib
from importlib import resources
import os
from pathlib import Path
import shutil
import tempfile
import urllib.request

import numpy as np

from .backend import GenerationUnavailable, _threads, alphas_cumprod, backend_name, cache_directory
from .sampler import DiffusionModel

SIZE = 256
WEIGHTS_FILE = "diffusion_pytorch_model.bin"
WEIGHTS_BYTES = 454_853_117
GRAPH_FILE = "ddpm_256_unet.onnx"


@dataclass(frozen=True)
class ModelSpec:
    subject: str
    label: str
    repo: str
    revision: str
    sha256: str

    @property
    def url(self) -> str:
        return f"https://huggingface.co/{self.repo}/resolve/{self.revision}/{WEIGHTS_FILE}"


MODELS = {
    "bedroom": ModelSpec("bedroom", "Bedroom", "google/ddpm-bedroom-256",
                         "d6ccd889ac8a4c072ae35e63fed664718cdaa060",
                         "d0c4c246baad16eb12629b6a4d458fecf210483b76796e6fa9cd1756b217966a"),
    "face": ModelSpec("face", "Face", "google/ddpm-celebahq-256",
                      "cd5c944777ea2668051904ead6cc120739b86c4d",
                      "efff89712093ad060ce99d9b461bbe542b49d8dd4ce30f23fe5761dca292361d"),
    "church": ModelSpec("church", "Church", "google/ddpm-church-256",
                        "5a1118b5a35e744d59a4215a8c72a4d7619b9e04",
                        "3111c176c9848d8d9b91d6fb8e2aa2945c220845aced8f47efb44f9deadd412c"),
}
DEFAULT_SUBJECT = "bedroom"


def spec_for(subject: str) -> ModelSpec:
    try:
        return MODELS[subject]
    except KeyError:
        raise GenerationUnavailable(f"Choose one of: {', '.join(MODELS)}.") from None


def resource_path(spec: ModelSpec | None = None) -> Path:
    """Where the packaged graph lives in a source checkout (used by the export script)."""
    return Path(__file__).resolve().parent / "resources" / GRAPH_FILE


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def weights_path(spec: ModelSpec) -> Path:
    """Return a verified local copy of one subject's pinned weights, downloading it if needed."""
    mirror = os.environ.get("LACKRYPT_HD_MODEL_PATH")
    if mirror:
        path = (Path(mirror) / spec.subject / WEIGHTS_FILE).resolve()
        if path.name != WEIGHTS_FILE or not path.is_file() or path.stat().st_size != WEIGHTS_BYTES or _sha256(path) != spec.sha256:
            raise GenerationUnavailable(f"{path} is missing or is not the pinned {spec.repo} checkpoint.")
        return path
    directory = cache_directory() / "hd" / spec.subject
    path = directory / WEIGHTS_FILE
    if path.is_file() and path.stat().st_size == WEIGHTS_BYTES:
        return path
    directory.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(suffix=".download", dir=directory)
    try:
        with os.fdopen(descriptor, "wb") as stream, urllib.request.urlopen(spec.url, timeout=300) as response:
            shutil.copyfileobj(response, stream, 1 << 20)
        if _sha256(Path(temporary)) != spec.sha256:
            raise GenerationUnavailable("The downloaded HD diffusion weights did not match the pinned checksum.")
        os.replace(temporary, path)
    except OSError as error:
        raise GenerationUnavailable(
            f"The {spec.label.lower()} model weights (455 MB) could not be downloaded from Hugging Face. "
            "Check the network connection, or set LACKRYPT_HD_MODEL_PATH to a local copy."
        ) from error
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    return path


def _onnx_model(spec: ModelSpec) -> DiffusionModel:
    try:
        import onnxruntime
    except ImportError as error:
        raise GenerationUnavailable(
            'The HD diffusion model needs ONNX Runtime. Install it with python -m pip install -e ".[diffusion]".'
        ) from error
    weights = weights_path(spec)
    packaged = resources.files("diffusion_channel").joinpath(f"resources/{GRAPH_FILE}").read_bytes()
    # External-data locations resolve next to the graph, and ONNX Runtime refuses
    # symbolic links that leave the graph's directory, so the graph sits beside the file.
    graph = weights.parent / GRAPH_FILE
    try:
        if not graph.is_file() or graph.read_bytes() != packaged:
            graph.write_bytes(packaged)
    except OSError as error:
        raise GenerationUnavailable(
            f"The HD graph must be written next to {weights}; make that directory writable."
        ) from error
    options = onnxruntime.SessionOptions()
    options.intra_op_num_threads = _threads()
    options.inter_op_num_threads = 1
    try:
        session = onnxruntime.InferenceSession(str(graph), options, providers=["CPUExecutionProvider"])
    except Exception as error:  # ONNX Runtime raises its own exception types
        raise GenerationUnavailable("The HD diffusion graph could not be loaded by ONNX Runtime.") from error

    def eps_model(x: np.ndarray, t: int) -> np.ndarray:
        sample = np.ascontiguousarray(x, dtype=np.float32)
        return session.run(None, {"sample": sample, "timestep": np.array([t], dtype=np.int64)})[0].astype(np.float64)

    return DiffusionModel(eps_model, alphas_cumprod())


def _torch_model(spec: ModelSpec) -> DiffusionModel:
    try:
        import torch
        from diffusers import UNet2DModel
    except ImportError as error:
        raise GenerationUnavailable('The torch backend needs python -m pip install -e ".[diffusion-torch]".') from error
    torch.set_num_threads(_threads())
    try:
        unet = UNet2DModel.from_pretrained(spec.repo, revision=spec.revision,
                                           cache_dir=str(cache_directory() / "huggingface")).eval()
    except Exception as error:
        raise GenerationUnavailable("The HD diffusion checkpoint could not be loaded with diffusers.") from error

    def eps_model(x: np.ndarray, t: int) -> np.ndarray:
        with torch.inference_mode():
            return unet(torch.from_numpy(np.asarray(x, dtype=np.float32)), t).sample.double().numpy()

    return DiffusionModel(eps_model, alphas_cumprod())


@lru_cache(maxsize=1)  # one 455 MB model in memory at a time
def _load(subject: str, backend: str) -> DiffusionModel:
    spec = spec_for(subject)
    return _onnx_model(spec) if backend == "onnx" else _torch_model(spec)


def load_model(subject: str = DEFAULT_SUBJECT) -> DiffusionModel:
    """The pretrained HD model for ``subject`` on the configured backend."""
    return _load(subject, backend_name())
