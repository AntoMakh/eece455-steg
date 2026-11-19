"""Analyze an image or a folder using python -m image_analysis PATH."""

import argparse
import json
from pathlib import Path

from common.errors import UnsupportedInput
from . import ImageAnalysisConfig, analyze_file


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("--model", type=str)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.input.is_dir():
        files = sorted(path for path in args.input.iterdir() if path.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"})
    else:
        files = [args.input]
    if not files:
        parser.error("No supported images were found.")
    records = []
    for path in files:
        try:
            records.append({"file": str(path), "result": analyze_file(path, ImageAnalysisConfig(args.model)).to_dict()})
        except (OSError, UnsupportedInput) as error:
            records.append({"file": str(path), "error": str(error)})
    text = "\n".join(json.dumps(record, ensure_ascii=True, allow_nan=False) for record in records) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text, encoding="utf-8")
    else:
        print(text, end="")
    return int(any("error" in record for record in records))


if __name__ == "__main__":
    raise SystemExit(main())
