"""Index a PyTorch zip checkpoint without importing PyTorch or running pickle code.

PyTorch's ``torch.save`` format is a ZIP archive: ``data.pkl`` describes the
tensors and ``data/<key>`` entries hold their raw bytes. When those entries are
stored uncompressed, every tensor is a plain byte range inside the file, which
ONNX Runtime can read directly as external data.

The pickle is read with a restricted unpickler that only accepts the handful of
names a state dict needs (tensor rebuilds, storages, OrderedDict). Anything else
raises, so a hostile file cannot execute code here.
"""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
import io
import pickle
import struct
import zipfile

_DTYPES = {
    "FloatStorage": ("float32", 4), "HalfStorage": ("float16", 2), "BFloat16Storage": ("bfloat16", 2),
    "DoubleStorage": ("float64", 8), "LongStorage": ("int64", 8), "IntStorage": ("int32", 4),
}


@dataclass(frozen=True)
class TensorRange:
    """Where one tensor's bytes live inside the checkpoint file."""
    offset: int
    length: int
    dtype: str
    shape: tuple


@dataclass(frozen=True)
class _Storage:
    key: str
    dtype: str
    itemsize: int


@dataclass(frozen=True)
class _TensorRef:
    storage: _Storage
    offset: int
    shape: tuple
    stride: tuple


def _rebuild_tensor(storage, storage_offset, size, stride, *_):
    return _TensorRef(storage, storage_offset, tuple(size), tuple(stride))


class _StorageType:
    def __init__(self, name):
        self.name = name


class _Unpickler(pickle.Unpickler):
    def find_class(self, module, name):
        if (module, name) == ("collections", "OrderedDict"):
            return OrderedDict
        if (module, name) in {("torch._utils", "_rebuild_tensor_v2"), ("torch._utils", "_rebuild_tensor")}:
            return _rebuild_tensor
        if module == "torch" and name in _DTYPES:
            return _StorageType(name)
        raise pickle.UnpicklingError(f"Refusing to load {module}.{name} from a checkpoint.")

    def persistent_load(self, pid):
        if not (isinstance(pid, tuple) and pid and pid[0] == "storage"):
            raise pickle.UnpicklingError("Unsupported persistent id in checkpoint.")
        _, storage_type, key, _location, _numel = pid
        if not isinstance(storage_type, _StorageType):
            raise pickle.UnpicklingError("Unsupported storage type in checkpoint.")
        dtype, itemsize = _DTYPES[storage_type.name]
        return _Storage(str(key), dtype, itemsize)


def _data_offset(handle, info):
    """Byte position of an uncompressed entry's data in the archive file."""
    handle.seek(info.header_offset)
    header = handle.read(30)
    if header[:4] != b"PK\x03\x04":
        raise ValueError("Corrupt ZIP local header.")
    name_length, extra_length = struct.unpack("<HH", header[26:30])
    return info.header_offset + 30 + name_length + extra_length


def index_checkpoint(path) -> dict:
    """Map each parameter name to its byte range in a PyTorch zip checkpoint."""
    with open(path, "rb") as handle, zipfile.ZipFile(handle) as archive:
        infos = {info.filename: info for info in archive.infolist()}
        pickle_name = next(name for name in infos if name.endswith("/data.pkl") or name == "data.pkl")
        prefix = pickle_name[: -len("data.pkl")]
        state = _Unpickler(io.BytesIO(archive.read(pickle_name))).load()
        if not isinstance(state, dict):
            raise ValueError("The checkpoint does not contain a state dict.")
        ranges = {}
        for name, ref in state.items():
            if not isinstance(ref, _TensorRef):
                raise ValueError(f"{name} is not a tensor.")
            info = infos.get(f"{prefix}data/{ref.storage.key}")
            if info is None or info.compress_type != zipfile.ZIP_STORED:
                raise ValueError(f"{name}: storage is missing or compressed.")
            expected = 1
            for dim, step in zip(reversed(ref.shape), reversed(ref.stride)):
                if dim > 1 and step != expected:
                    raise ValueError(f"{name}: non-contiguous tensors are not supported.")
                expected *= dim
            count = 1
            for dim in ref.shape:
                count *= dim
            start = _data_offset(handle, info) + ref.offset * ref.storage.itemsize
            ranges[name] = TensorRange(start, count * ref.storage.itemsize, ref.storage.dtype, ref.shape)
        return ranges
