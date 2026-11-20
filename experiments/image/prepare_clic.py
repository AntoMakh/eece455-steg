"""Prepare native-resolution CLIC 2020 validation photos for a Sender holdout."""

import argparse
from collections import Counter
import csv
import io
from pathlib import Path, PurePosixPath
from zipfile import ZipFile

import numpy as np
from PIL import Image

from common.manifest import sha256_file
from image_analysis.benchmark_lsb import (
    NEAR_DUPLICATE_DISTANCE, PAYLOAD_BYTES, PNG_SIGNATURE, _cover_rows, _difference_hash, _pixel_hash, _read_cover,
)
from image_analysis.detector import MAX_IMAGE_BYTES
from image_stego import lsb_capacity


def prepare(output, archives, exclusions):
    prior_hashes = []
    for manifest in exclusions:
        for path, _ in _cover_rows(manifest):
            rgb = _read_cover(path)
            prior_hashes.append((_pixel_hash(rgb), _difference_hash(rgb)))

    output.mkdir(parents=True, exist_ok=False)
    rows = []
    for source, archive in archives.items():
        print(f"{source} archive SHA-256: {sha256_file(archive)}", flush=True)
        counts = Counter()
        with ZipFile(archive) as photos:
            for member in sorted(photos.namelist()):
                name = PurePosixPath(member)
                if name.suffix.lower() != ".png" or name.name.startswith("."):
                    continue
                group = f"clic-{source}-{name.stem}"
                path = output / f"{group}.png"
                raw = photos.read(member)
                if len(raw) <= 24 or not raw.startswith(PNG_SIGNATURE) or raw[24] != 8:
                    counts["unsupported"] += 1
                    continue
                with Image.open(io.BytesIO(raw)) as original:
                    if (original.mode != "RGB" or min(original.size) < 32 or max(original.size) > 4096
                            or original.width * original.height > 4_194_304):
                        counts["unsupported"] += 1
                        continue
                    rgb = np.asarray(original)
                if lsb_capacity(rgb) < PAYLOAD_BYTES[-1]:
                    counts["unsupported"] += 1
                    continue
                # Preserve native pixels and strip color profiles and other metadata.
                Image.fromarray(rgb).save(path, compress_level=1)
                if path.stat().st_size > MAX_IMAGE_BYTES:
                    path.unlink()
                    counts["unsupported"] += 1
                    continue
                digest, difference = _pixel_hash(rgb), _difference_hash(rgb)
                if any(digest == other or (difference ^ signature).bit_count() <= NEAR_DUPLICATE_DISTANCE
                       for other, signature in prior_hashes):
                    path.unlink()
                    counts["duplicate"] += 1
                    continue
                prior_hashes.append((digest, difference))
                rows.append((path.name, group))
                counts["selected"] += 1
        print(f"{source}: {dict(counts)}", flush=True)
    if not rows:
        raise ValueError("No eligible CLIC covers.")
    with (output / "covers.csv").open("x", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream)
        writer.writerow(["path", "source_group_id"])
        writer.writerows(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--professional", type=Path)
    parser.add_argument("--mobile", type=Path)
    parser.add_argument("--exclude-covers", type=Path, action="append", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    archives = {source: path for source in ("professional", "mobile") if (path := getattr(args, source))}
    if not archives:
        parser.error("Supply at least one CLIC archive with --professional or --mobile.")
    prepare(args.output, archives, args.exclude_covers)


if __name__ == "__main__":
    main()
