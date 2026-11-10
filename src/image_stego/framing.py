"""Common length framing for the two independent image carriers."""

import struct

import numpy as np

from .errors import CapacityError, InvalidImageError, PacketError

FRAME_HEADER_SIZE = 8
MAX_PAYLOAD_SIZE = 1_000_000


def validate_image(image: np.ndarray) -> np.ndarray:
    if not isinstance(image, np.ndarray) or image.ndim != 3 or image.shape[2] != 3 or image.dtype != np.uint8:
        raise InvalidImageError("image must be an H x W x 3 RGB uint8 NumPy array")
    if image.shape[0] == 0 or image.shape[1] == 0:
        raise InvalidImageError("image dimensions must be positive")
    return image


def make_frame(payload: bytes, magic: bytes) -> bytes:
    if not isinstance(payload, bytes) or len(payload) > MAX_PAYLOAD_SIZE:
        raise PacketError("payload must be bytes within the supported size")
    return magic + struct.pack(">I", len(payload)) + payload


def frame_length(header: bytes, magic: bytes, capacity: int) -> int:
    if len(header) != FRAME_HEADER_SIZE or header[:4] != magic:
        raise PacketError("steganography frame not found")
    size = struct.unpack(">I", header[4:])[0]
    if size > MAX_PAYLOAD_SIZE or FRAME_HEADER_SIZE + size > capacity:
        raise PacketError("steganography frame length is invalid")
    return size


def require_capacity(payload_size: int, capacity: int) -> None:
    if payload_size > capacity:
        raise CapacityError(f"needs {payload_size} bytes; carrier holds {capacity} bytes")


def bytes_to_bits(data: bytes) -> np.ndarray:
    return np.unpackbits(np.frombuffer(data, dtype=np.uint8))


def bits_to_bytes(bits: np.ndarray) -> bytes:
    return np.packbits(bits).tobytes()
