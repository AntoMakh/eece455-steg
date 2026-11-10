"""Sequential RGB least-significant-bit baseline; lossless PNG required."""

import numpy as np

from .framing import (FRAME_HEADER_SIZE, bits_to_bytes, bytes_to_bits,
                      frame_length, make_frame, require_capacity, validate_image)

MAGIC = b"LSB1"


def lsb_capacity(image: np.ndarray) -> int:
    return validate_image(image).size // 8 - FRAME_HEADER_SIZE


def hide_lsb(image: np.ndarray, payload: bytes) -> np.ndarray:
    image = validate_image(image)
    frame = make_frame(payload, MAGIC)
    require_capacity(len(frame), image.size // 8)
    output = image.copy()
    flat = output.reshape(-1)
    bits = bytes_to_bits(frame)
    flat[:len(bits)] = (flat[:len(bits)] & 0xFE) | bits
    return output


def recover_lsb(image: np.ndarray) -> bytes:
    flat = validate_image(image).reshape(-1)
    if flat.size < FRAME_HEADER_SIZE * 8:
        from .errors import PacketError
        raise PacketError("image is too small for a frame")
    header = bits_to_bytes(flat[:FRAME_HEADER_SIZE * 8] & 1)
    size = frame_length(header, MAGIC, flat.size // 8)
    end = (FRAME_HEADER_SIZE + size) * 8
    return bits_to_bytes(flat[FRAME_HEADER_SIZE * 8:end] & 1)
