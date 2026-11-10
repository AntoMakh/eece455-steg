"""Block FFT QIM on the blue channel, with three copies of every bit.

Each 8x8 block carries one bit in the real part of coefficient (2, 1).
Its conjugate (6, 7) is changed with it, preserving a real inverse FFT.
The two quantization lattices are 64 coefficient units apart. Spatial
rounding after inverse FFT is tolerated by the lattice margin and repetition.
This format is for lossless RGB PNG, not JPEG, resizing, or filtering.
"""

import numpy as np

from .errors import CapacityError, PacketError, ReliabilityError
from .framing import (FRAME_HEADER_SIZE, bits_to_bytes, bytes_to_bits,
                      frame_length, make_frame, validate_image)

MAGIC = b"FFT1"
BLOCK = 8
REPETITIONS = 3
PERIOD = 128.0
OFFSET = 32.0
COEFFICIENT = (2, 1)
CONJUGATE = (6, 7)


def _geometry(image: np.ndarray) -> tuple[int, int]:
    height, width = image.shape[:2]
    return height // BLOCK, width // BLOCK


def _block_count(image: np.ndarray) -> int:
    rows, columns = _geometry(image)
    return rows * columns


def fourier_capacity(image: np.ndarray) -> int:
    image = validate_image(image)
    return max(0, _block_count(image) // (8 * REPETITIONS) - FRAME_HEADER_SIZE)


def _blocks(blue: np.ndarray, rows: int, columns: int) -> np.ndarray:
    cropped = blue[:rows * BLOCK, :columns * BLOCK]
    return cropped.reshape(rows, BLOCK, columns, BLOCK).transpose(0, 2, 1, 3).reshape(-1, BLOCK, BLOCK)


def hide_fourier(image: np.ndarray, payload: bytes) -> np.ndarray:
    image = validate_image(image)
    frame = make_frame(payload, MAGIC)
    rows, columns = _geometry(image)
    count = rows * columns
    bits = np.repeat(bytes_to_bits(frame), REPETITIONS)
    if len(bits) > count:
        raise CapacityError(f"needs {len(bits)} FFT blocks; carrier has {count}")

    output = image.copy()
    blocks = _blocks(output[:, :, 2].astype(np.float64), rows, columns)
    selected = blocks[:len(bits)]
    spectrum = np.fft.fft2(selected, axes=(-2, -1))
    real = spectrum[:, COEFFICIENT[0], COEFFICIENT[1]].real
    centers = OFFSET + 64.0 * bits
    target = np.floor((real - centers) / PERIOD + 0.5) * PERIOD + centers
    spectrum[:, COEFFICIENT[0], COEFFICIENT[1]] = target + 1j * spectrum[:, COEFFICIENT[0], COEFFICIENT[1]].imag
    spectrum[:, CONJUGATE[0], CONJUGATE[1]] = np.conj(spectrum[:, COEFFICIENT[0], COEFFICIENT[1]])
    reconstructed = np.clip(np.rint(np.fft.ifft2(spectrum, axes=(-2, -1)).real), 0, 255).astype(np.uint8)
    # Assign by block coordinates: reshape/transposes of a cropped view may copy.
    for index, block in enumerate(reconstructed):
        row, column = divmod(index, columns)
        output[row * BLOCK:(row + 1) * BLOCK, column * BLOCK:(column + 1) * BLOCK, 2] = block
    try:
        if recover_fourier(output) != payload:
            raise ReliabilityError("Fourier payload did not survive RGB uint8 conversion")
    except PacketError as exc:
        raise ReliabilityError("Fourier payload did not survive RGB uint8 conversion") from exc
    return output


def _read_bits(image: np.ndarray, bit_count: int) -> np.ndarray:
    rows, columns = _geometry(image)
    if bit_count * REPETITIONS > rows * columns:
        raise PacketError("image is too small for the declared frame")
    blocks = _blocks(image[:, :, 2], rows, columns)[:bit_count * REPETITIONS]
    real = np.fft.fft2(blocks, axes=(-2, -1))[:, COEFFICIENT[0], COEFFICIENT[1]].real
    copies = (np.floor((real - OFFSET) / 64.0 + 0.5).astype(np.int64) & 1).reshape(-1, REPETITIONS)
    return (copies.sum(axis=1) >= 2).astype(np.uint8)


def recover_fourier(image: np.ndarray) -> bytes:
    image = validate_image(image)
    capacity = _block_count(image) // (8 * REPETITIONS)
    if capacity < FRAME_HEADER_SIZE:
        raise PacketError("image is too small for a Fourier frame")
    header = bits_to_bytes(_read_bits(image, FRAME_HEADER_SIZE * 8))
    size = frame_length(header, MAGIC, capacity)
    data_bits = _read_bits(image, (FRAME_HEADER_SIZE + size) * 8)
    return bits_to_bytes(data_bits[FRAME_HEADER_SIZE * 8:])
