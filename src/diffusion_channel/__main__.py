"""Generate carriers or use the diffusion noise channel.

    python -m diffusion_channel --seed 42 --output carrier.png
    python -m diffusion_channel hide --message "meet at noon" --output stego.png
    python -m diffusion_channel reveal --image stego.png --key <64 hex>
    python -m diffusion_channel detect --image stego.png [--key <64 hex>]
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile

import numpy as np
from PIL import Image

from common.errors import StegError
from . import GenerationBusy, GenerationConfig, GenerationUnavailable, generate_png

NOISE_COMMANDS = {"hide", "reveal", "detect"}


def write_atomically(path: Path, data: bytes):
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(suffix=path.suffix, dir=path.parent)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(data)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def carrier_main(argv):
    parser = argparse.ArgumentParser(description="Generate a diffusion carrier PNG.")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--steps", type=int, default=50)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.output.suffix.lower() != ".png":
        parser.error("Choose a .png output file.")
    try:
        png, metadata = generate_png(args.seed, GenerationConfig(steps=args.steps))
    except (ValueError, GenerationBusy, GenerationUnavailable) as error:
        parser.exit(1, f"{error}\n")
    write_atomically(args.output, png)
    print(json.dumps({"output": str(args.output), "sha256": hashlib.sha256(png).hexdigest(), **metadata}))


def _key(parser, text):
    try:
        key = bytes.fromhex(text)
    except ValueError:
        key = b""
    if len(key) != 32:
        parser.error("The key must be 64 hexadecimal characters.")
    return key


def _image(path: Path) -> np.ndarray:
    with Image.open(path) as image:
        return np.asarray(image.convert("RGB"), dtype=np.uint8)


def noise_main(argv):
    from . import noise_stego

    parser = argparse.ArgumentParser(prog="python -m diffusion_channel", description="Diffusion noise-channel steganography.")
    commands = parser.add_subparsers(dest="command", required=True)
    hide = commands.add_parser("hide", help="generate an image whose starting noise carries a message")
    hide.add_argument("--message", required=True)
    hide.add_argument("--output", type=Path, required=True)
    hide.add_argument("--key", help="64 hex characters; a fresh key is generated when omitted")
    reveal = commands.add_parser("reveal", help="recover a message with its key")
    reveal.add_argument("--image", type=Path, required=True)
    reveal.add_argument("--key", required=True)
    detect = commands.add_parser("detect", help="invert an image and report what can be detected")
    detect.add_argument("--image", type=Path, required=True)
    detect.add_argument("--key")
    args = parser.parse_args(argv)
    try:
        if args.command == "hide":
            if args.output.suffix.lower() != ".png":
                parser.error("Choose a .png output file.")
            key = _key(parser, args.key) if args.key else os.urandom(32)
            result = noise_stego.hide_message(args.message.encode("utf-8"), key)
            png = noise_stego.encode_png(result.image)
            write_atomically(args.output, png)
            print(json.dumps({"output": str(args.output), "key": key.hex(), **result.metadata}))
        elif args.command == "reveal":
            message = noise_stego.reveal_message(_image(args.image), _key(parser, args.key))
            print(json.dumps({"message": message.decode("utf-8", errors="replace")}))
        else:
            key = _key(parser, args.key) if args.key else None
            print(json.dumps(noise_stego.detect(_image(args.image), key)))
    except (StegError, GenerationBusy, GenerationUnavailable, OSError) as error:
        parser.exit(1, f"{error}\n")


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] in NOISE_COMMANDS:
        noise_main(argv)
    else:
        carrier_main(argv)


if __name__ == "__main__":
    main()
