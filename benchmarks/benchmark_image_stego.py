"""Deterministic PNG round-trip benchmark; run from repository root."""

import io
import json
import time

import numpy as np
from PIL import Image

from image_stego import (decrypt_packet, encrypt_packet, fourier_capacity,
                         generate_key, hide_fourier, hide_lsb, recover_fourier,
                         recover_lsb)


def png_roundtrip(image):
    buffer = io.BytesIO()
    Image.fromarray(image, "RGB").save(buffer, "PNG")
    return np.asarray(Image.open(io.BytesIO(buffer.getvalue())).convert("RGB"))


def psnr(a, b):
    mse = float(np.mean((a.astype(np.float64) - b.astype(np.float64)) ** 2))
    return float("inf") if mse == 0 else 10 * np.log10(255 ** 2 / mse)


def main():
    rng = np.random.default_rng(455)
    random_image = rng.integers(16, 240, (512, 512, 3), dtype=np.uint8)
    x = np.linspace(16, 239, 512, dtype=np.uint8)
    gradient = np.broadcast_to(x[None, :, None], (512, 512, 3)).copy()
    results = []
    for name, cover in [("random", random_image), ("gradient", gradient)]:
        for method, hide, recover in [("fourier", hide_fourier, recover_fourier), ("lsb", hide_lsb, recover_lsb)]:
            key = generate_key()
            packet = encrypt_packet(b"EECE 455 reproducible benchmark", key)
            start = time.perf_counter()
            stego = hide(cover, packet)
            embed_ms = (time.perf_counter() - start) * 1000
            reloaded = png_roundtrip(stego)
            start = time.perf_counter()
            extracted = recover(reloaded)
            recover_ms = (time.perf_counter() - start) * 1000
            results.append({"fixture": name, "method": method,
                            "successful": decrypt_packet(extracted, key) == b"EECE 455 reproducible benchmark",
                            "psnr_db": round(float(psnr(cover, stego)), 2),
                            "embed_ms": round(embed_ms, 2), "recover_ms": round(recover_ms, 2),
                            "fourier_payload_capacity_bytes": fourier_capacity(cover) if method == "fourier" else None})
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
