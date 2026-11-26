"""Wrap the unchanged diffusion message channel in an external RGB LSB carrier.

Run ``python -m diffusion_channel.lsb_pipeline --help`` for the standalone CLI.
The 32 x 32 RGB model output is stored losslessly, not thresholded to one bit
per model pixel. Only the outer carrier's least significant bits are changed.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field
import json
import os
from pathlib import Path

import numpy as np
from PIL import Image

from common.errors import StegError
from image_stego import hide_lsb, lsb_capacity, recover_lsb
from image_stego.errors import CapacityError, PacketError, StegoError

from . import noise_stego
from .generation import GenerationBusy, GenerationUnavailable

MAGIC = b"DLS1"
NATIVE_SHAPE = (32, 32, 3)
NATIVE_BYTES = 32 * 32 * 3
PAYLOAD_BYTES = len(MAGIC) + NATIVE_BYTES
MAX_MESSAGE_BYTES = noise_stego.MAX_MESSAGE_BYTES


@dataclass
class DiffusionLSBResult:
    image: np.ndarray
    native: np.ndarray
    metadata: dict = field(default_factory=dict)


def hide_message(carrier: np.ndarray, message: bytes, key: bytes, *, model=None,
                 max_attempts: int = noise_stego.MAX_ATTEMPTS,
                 rng: np.random.Generator | None = None) -> DiffusionLSBResult:
    """Generate normally, then embed every byte of the native output in LSBs.

    ``carrier`` must be RGB uint8. The recovery key, message capacity, model,
    retries and sender self-check are those of the existing noise channel.
    The input carrier is never modified in place.
    """
    capacity = lsb_capacity(carrier)
    if capacity < PAYLOAD_BYTES:
        raise CapacityError(f"Diffusion + LSB needs {PAYLOAD_BYTES} payload bytes; carrier holds {capacity}.")
    generated = noise_stego.hide_message(message, key, model=model,
                                         max_attempts=max_attempts, rng=rng)
    if generated.native.shape != NATIVE_SHAPE or generated.native.dtype != np.uint8:
        raise PacketError("Expected a 32 x 32 RGB uint8 diffusion output.")
    payload = MAGIC + generated.native.tobytes(order="C")
    image = hide_lsb(carrier, payload)
    # Verify transport independently; the diffusion sender already verified decoding.
    if not np.array_equal(extract_native(image), generated.native):
        raise PacketError("The LSB transport did not preserve the diffusion image.")
    return DiffusionLSBResult(image, generated.native, {
        "method": "diffusion-noise+lsb",
        "diffusion_layer": generated.metadata,
        "lsb_layer": {"payload_bytes": len(payload), "capacity_bytes": capacity,
                      "native_size": [32, 32], "carrier_size": [carrier.shape[1], carrier.shape[0]]},
    })


def extract_native(image: np.ndarray) -> np.ndarray:
    """Extract the exact native model image without running diffusion."""
    payload = recover_lsb(image)
    if len(payload) != PAYLOAD_BYTES or not payload.startswith(MAGIC):
        raise PacketError("This LSB carrier does not contain a supported diffusion image.")
    return np.frombuffer(payload[len(MAGIC):], dtype=np.uint8).reshape(NATIVE_SHAPE).copy()


def reveal_message(image: np.ndarray, key: bytes, *, model=None) -> bytes:
    """Extract LSB bytes, then invoke the existing diffusion decoder unchanged."""
    return noise_stego.reveal_message(extract_native(image), key, model=model)


def main(argv=None):
    from .__main__ import write_atomically

    parser = argparse.ArgumentParser(description="Hide a diffusion-generated image inside a carrier's RGB LSBs.")
    commands = parser.add_subparsers(dest="command", required=True)
    hide = commands.add_parser("hide")
    hide.add_argument("--carrier", type=Path, required=True)
    hide.add_argument("--message", required=True)
    hide.add_argument("--output", type=Path, required=True)
    hide.add_argument("--key", help="64 hex characters; generated when omitted")
    reveal = commands.add_parser("reveal")
    reveal.add_argument("--image", type=Path, required=True)
    reveal.add_argument("--key", required=True)
    args = parser.parse_args(argv)
    if args.command == "hide" and args.output.suffix.lower() != ".png":
        parser.error("Choose a .png output file to preserve the LSBs.")
    if args.key is None:
        key = os.urandom(32)
    else:
        try:
            key = bytes.fromhex(args.key)
        except ValueError:
            parser.error("The key must be 64 hexadecimal characters.")
        if len(key) != 32:
            parser.error("The key must be 64 hexadecimal characters.")
    try:
        path = args.carrier if args.command == "hide" else args.image
        with Image.open(path) as source:
            image = np.asarray(source.convert("RGB"), dtype=np.uint8)
        if args.command == "hide":
            result = hide_message(image, args.message.encode("utf-8"), key)
            write_atomically(args.output, noise_stego.encode_png(result.image))
            print(json.dumps({"output": str(args.output), "key": key.hex(), **result.metadata}))
        else:
            message = reveal_message(image, key)
            print(json.dumps({"message": message.decode("utf-8", errors="replace")}))
    except (StegError, StegoError, GenerationBusy, GenerationUnavailable, OSError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
