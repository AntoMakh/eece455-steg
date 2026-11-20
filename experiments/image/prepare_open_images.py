"""Prepare 200 reproducible fresh photo covers from Open Images test."""

import argparse
import csv
from concurrent.futures import ThreadPoolExecutor
import hashlib
import io
from pathlib import Path
import re
from urllib.request import urlopen

import numpy as np
from PIL import Image, ImageOps

from image_analysis.benchmark_lsb import (
    NEAR_DUPLICATE_DISTANCE, _cover_rows, _difference_hash, _pixel_hash, _read_cover,
)

METADATA = "https://storage.googleapis.com/openimages/2018_04/test/test-images-with-rotation.csv"
MIRRORS = ("https://open-images-dataset.s3.amazonaws.com", "https://s3.amazonaws.com/open-images-dataset")


def _download(url):
    with urlopen(url, timeout=25) as response:
        return response.read(48 * 1024 * 1024)


def _photo(identifier):
    for host in MIRRORS:
        try:
            raw = _download(f"{host}/test/{identifier}.jpg")
            with Image.open(io.BytesIO(raw)) as original:
                if min(original.size) < 128 or original.width * original.height > 4194304 or max(original.size) > 4096:
                    return identifier, None
                image = ImageOps.exif_transpose(original).convert("RGB")
                return identifier, np.asarray(image)
        except (OSError, ValueError):
            continue
    raise OSError(f"Both public mirrors failed for Open Images ID {identifier}.")


def prepare(output, exclusions):
    metadata = _download(METADATA)
    print("Open Images metadata SHA-256", hashlib.sha256(metadata).hexdigest(), flush=True)
    rows = csv.DictReader(io.StringIO(metadata.decode("utf-8-sig")))
    identifiers = sorted(
        {r["ImageID"] for r in rows if re.fullmatch(r"[0-9a-f]{16}", r["ImageID"])},
        key=lambda value: hashlib.sha256(value.encode("ascii")).digest(),
    )
    audit = []
    for manifest in exclusions:
        for path, _ in _cover_rows(manifest):
            rgb = _read_cover(path)
            audit.append((_pixel_hash(rgb), _difference_hash(rgb)))
    output.mkdir(parents=True, exist_ok=False)
    selected = []
    with ThreadPoolExecutor(max_workers=12) as pool:
        for offset in range(0, len(identifiers), 24):
            for identifier, rgb in pool.map(_photo, identifiers[offset:offset + 24]):
                if rgb is None:
                    continue
                digest, difference = _pixel_hash(rgb), _difference_hash(rgb)
                if any(digest == prior or (difference ^ other).bit_count() <= NEAR_DUPLICATE_DISTANCE
                       for prior, other in audit):
                    continue
                audit.append((digest, difference))
                name = f"{identifier}.png"
                Image.fromarray(rgb).save(output / name, compress_level=1)
                selected.append((name, f"open-images-{identifier}"))
                if len(selected) == 200:
                    break
            if len(selected) == 200:
                break
    if len(selected) != 200:
        raise ValueError("Open Images did not supply 200 eligible covers.")
    with (output / "covers.csv").open("x", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream)
        writer.writerow(["path", "source_group_id"])
        writer.writerows(selected)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--exclude-covers", type=Path, action="append", required=True)
    args = parser.parse_args()
    prepare(args.output, args.exclude_covers)


if __name__ == "__main__":
    main()
