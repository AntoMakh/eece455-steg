"""Small, labeled visual previews for the local Hide result.

These previews describe the carrier and embedded packet; they are never used
for recovery. All image processing here is bounded to avoid large FFT previews.
"""

import base64
import io
import math

import numpy as np
from PIL import Image

from .fourier import BLOCK, REPETITIONS
from .framing import FRAME_HEADER_SIZE, bytes_to_bits

PREVIEW_SIDE = 512
DISPLAY_SIDE = 420


def _data_uri(image: Image.Image, *, nearest: bool = False) -> str:
    image = image.copy()
    image.thumbnail((DISPLAY_SIDE, DISPLAY_SIDE), Image.Resampling.NEAREST if nearest else Image.Resampling.LANCZOS)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")


def _rgb_preview(array: np.ndarray) -> str:
    return _data_uri(Image.fromarray(array, "RGB"))


def _heat(values: np.ndarray, scale: float) -> Image.Image:
    intensity = np.clip(values / max(scale, 1e-9), 0, 1) ** 0.7
    low = np.array([9, 31, 37], dtype=np.float64)
    high = np.array([102, 222, 196], dtype=np.float64)
    rgb = np.rint(low + intensity[..., None] * (high - low)).astype(np.uint8)
    return Image.fromarray(rgb, "RGB")


def _spectrum(blue: np.ndarray) -> np.ndarray:
    return np.fft.fftshift(np.fft.fft2(blue.astype(np.float64)))


def _bit_plane(bits: np.ndarray) -> Image.Image:
    columns = max(1, math.ceil(math.sqrt(len(bits))))
    rows = math.ceil(len(bits) / columns)
    padded = np.pad(bits, (0, rows * columns - len(bits))).reshape(rows, columns)
    rgb = np.where(padded[..., None] == 1, np.array([149, 226, 206]), np.array([12, 37, 43])).astype(np.uint8)
    return Image.fromarray(rgb, "RGB").resize((columns * 6, rows * 6), Image.Resampling.NEAREST)


def build_visuals(cover: np.ndarray, stego: np.ndarray, packet: bytes, method: str) -> dict:
    """Return compact PNG data URIs and exact, explanatory counts for the UI."""
    height, width = cover.shape[:2]
    changed = np.any(cover != stego, axis=2)
    difference = np.max(np.abs(cover.astype(np.int16) - stego.astype(np.int16)), axis=2)
    diff_scale = max(1, int(np.percentile(difference[changed], 99))) if np.any(changed) else 1
    result = {
        "cover": _rgb_preview(cover),
        "stego": _rgb_preview(stego),
        "change": _data_uri(_heat(difference, diff_scale)),
        "changed_pixels": int(np.count_nonzero(changed)),
        "total_pixels": height * width,
        "packet_bytes": len(packet),
        "method": method,
        "diff_scale": diff_scale,
    }
    # Show ciphertext only, excluding framing, nonce, authentication tag,
    # AES key and plaintext. Messages shorter than eight bytes show fewer bits.
    cipher_length = max(0, len(packet) - 33)
    result["cipher_bits"] = "".join(str(int(bit)) for bit in bytes_to_bits(packet[17:17 + min(8, cipher_length)]))
    result["cipher_bit_count"] = len(result["cipher_bits"])
    if method == "fourier":
        crop_h, crop_w = min(height, PREVIEW_SIDE), min(width, PREVIEW_SIDE)
        first = _spectrum(cover[:crop_h, :crop_w, 2])
        second = _spectrum(stego[:crop_h, :crop_w, 2])
        before_log, after_log = np.log1p(np.abs(first)), np.log1p(np.abs(second))
        shared_scale = max(float(np.percentile(before_log, 99.5)), float(np.percentile(after_log, 99.5)), 1)
        delta_log = np.log1p(np.abs(second - first))
        delta_scale = max(float(np.percentile(delta_log, 99.5)), 1)
        result.update({
            "spectrum_before": _data_uri(_heat(before_log, shared_scale)),
            "spectrum_after": _data_uri(_heat(after_log, shared_scale)),
            "spectrum_delta": _data_uri(_heat(delta_log, delta_scale)),
            "fft_crop": f"{crop_w} × {crop_h}",
        })
        rows, columns = height // BLOCK, width // BLOCK
        block_bits = np.repeat(bytes_to_bits(b"FFT1" + len(packet).to_bytes(4, "big") + packet), REPETITIONS)
        grid = np.zeros((rows * columns, 3), dtype=np.uint8)
        grid[:] = [12, 37, 43]
        grid[:len(block_bits)] = np.where(block_bits[:, None] == 1, [225, 173, 99], [73, 174, 160])
        result["footprint"] = _data_uri(Image.fromarray(grid.reshape(rows, columns, 3), "RGB").resize(
            (max(columns * 6, 1), max(rows * 6, 1)), Image.Resampling.NEAREST), nearest=True)
        result["used_units"] = len(block_bits)
        result["available_units"] = rows * columns
    elif method == "lsb":
        frame_bits = (FRAME_HEADER_SIZE + len(packet)) * 8
        displayed = min(max(frame_bits, 64), 4096, cover.size)
        before = (cover.reshape(-1)[:displayed] & 1).astype(np.uint8)
        after = (stego.reshape(-1)[:displayed] & 1).astype(np.uint8)
        shown_pixels = min(math.ceil(frame_bits / 3), 4096, height * width)
        pixel_changes = changed.reshape(-1)[:shown_pixels].astype(np.uint8)
        result.update({
            "lsb_before": _data_uri(_bit_plane(before), nearest=True),
            "lsb_after": _data_uri(_bit_plane(after), nearest=True),
            "lsb_changed": _data_uri(_bit_plane((before != after).astype(np.uint8)), nearest=True),
            "lsb_pixel_changes": _data_uri(_bit_plane(pixel_changes), nearest=True),
            "displayed_slots": displayed,
            "displayed_pixels": shown_pixels,
            "used_units": frame_bits,
            "available_units": cover.size,
        })
    else:
        raise ValueError("unknown visualization method")
    return result
