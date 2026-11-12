"""Run with python -m diffusion_channel --seed 42 --output carrier.png."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import tempfile

from . import GenerationBusy, GenerationConfig, GenerationUnavailable, generate_png


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--steps", type=int, default=50)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.suffix.lower() != ".png":
        parser.error("Choose a .png output file.")
    try:
        png, metadata = generate_png(args.seed, GenerationConfig(steps=args.steps))
    except (ValueError, GenerationBusy, GenerationUnavailable) as error:
        parser.exit(1, f"{error}\n")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(suffix=".png", dir=args.output.parent)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(png)
        os.replace(temporary, args.output)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    print(json.dumps({"output": str(args.output), "sha256": hashlib.sha256(png).hexdigest(), **metadata}))


if __name__ == "__main__":
    main()
