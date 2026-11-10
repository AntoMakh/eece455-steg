"""Generate PNG samples and manifest-compatible records for team experiments."""

import argparse
import base64
import hashlib
import io
import json
import uuid
from pathlib import Path

import numpy as np
from PIL import Image

from . import encrypt_packet, generate_key, hide_fourier, hide_lsb, recover_fourier, recover_lsb
from .framing import FRAME_HEADER_SIZE, validate_image


def generate_sample(cover_rgb: np.ndarray, message: bytes, method: str = "fourier") -> tuple[np.ndarray, bytes, bytes]:
    """Return (stego RGB uint8, external AES key bytes, encrypted packet bytes)."""
    validate_image(cover_rgb)
    key = generate_key()
    packet = encrypt_packet(message, key)
    methods = {"fourier": hide_fourier, "lsb": hide_lsb}
    if method not in methods:
        raise ValueError("method must be 'fourier' or 'lsb'")
    return methods[method](cover_rgb, packet), key, packet


def write_sample(cover_rgb: np.ndarray, message: bytes, output_dir: Path,
                 source_group_id: str, split: str, method: str = "fourier") -> dict:
    """Write a PNG, one public manifest record and separate private ground truth.

    The caller owns source grouping and train/val/test assignment. This function
    never puts a key, plaintext or ciphertext in the public manifest.
    """
    if not source_group_id or split not in {"train", "val", "test"}:
        raise ValueError("source_group_id and a valid split are required")
    stego, key, packet = generate_sample(cover_rgb, message, method)
    output_dir = Path(output_dir)
    image_dir = output_dir / "images"
    image_dir.mkdir(parents=True, exist_ok=True)
    sample_id = uuid.uuid4().hex
    relative_path = f"images/{sample_id}.png"
    buffer = io.BytesIO()
    Image.fromarray(stego, "RGB").save(buffer, "PNG")
    png_bytes = buffer.getvalue()
    reloaded = np.asarray(Image.open(io.BytesIO(png_bytes)).convert("RGB"))
    recovered = (recover_fourier if method == "fourier" else recover_lsb)(reloaded)
    if recovered != packet:
        raise RuntimeError("sample did not survive PNG export and reload")
    (output_dir / relative_path).write_bytes(png_bytes)
    total_bits = (len(packet) + FRAME_HEADER_SIZE) * 8 * (3 if method == "fourier" else 1)
    record = {
        "manifest_version": "1.0", "sample_id": sample_id,
        "source_group_id": source_group_id, "modality": "image", "path": relative_path,
        "sha256": hashlib.sha256(png_bytes).hexdigest(), "label": "stego",
        "embedding_family": method, "split": split, "payload_bits_net": len(message) * 8,
        "payload_bits_total": total_bits,
        "carrier_units": (cover_rgb.shape[0] // 8) * (cover_rgb.shape[1] // 8) if method == "fourier" else cover_rgb.size,
        "changed_units": int(np.count_nonzero(stego != cover_rgb)),
        "generator": f"{method}@0.1.0", "generator_config": {"format": "png", "channel": "blue" if method == "fourier" else "rgb"},
        "history": ["png_export", "reload"], "created_by": "image_stego",
    }
    with (output_dir / "image_stego.jsonl").open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(record) + "\n")
    private = {"sample_id": sample_id, "key_hex": key.hex(),
               "message_b64": base64.b64encode(message).decode(),
               "packet_b64": base64.b64encode(packet).decode()}
    with (output_dir / "image_stego.private.jsonl").open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(private) + "\n")
    return record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cover", type=Path)
    parser.add_argument("output_dir", type=Path)
    parser.add_argument("--message", required=True)
    parser.add_argument("--source-group-id", required=True)
    parser.add_argument("--split", choices=["train", "val", "test"], required=True)
    parser.add_argument("--method", choices=["fourier", "lsb"], default="fourier")
    args = parser.parse_args()
    with Image.open(args.cover) as source:
        cover = np.asarray(source.convert("RGB"))
    record = write_sample(cover, args.message.encode(), args.output_dir,
                          args.source_group_id, args.split, args.method)
    print(json.dumps(record, indent=2))


if __name__ == "__main__":
    main()
