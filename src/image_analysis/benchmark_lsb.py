"""Compare two blind RGB LSB scores on grouped clean PNG photographs."""

import argparse
from collections import Counter
import csv
from dataclasses import dataclass
import hashlib
from importlib.metadata import version
import json
import math
from pathlib import Path
import tempfile

import numpy as np
from PIL import Image

from common.errors import UnsupportedInput
from common.manifest import ManifestRecord, sha256_bytes, sha256_file, validate_records, write_manifest
from common.splits import DEFAULT_RATIOS, DEFAULT_SALT, assign_split
from image_stego.errors import StegoError
from image_stego.framing import FRAME_HEADER_SIZE
from image_stego.lsb import hide_lsb, lsb_capacity, recover_lsb

from .detector import DEFAULT_MODEL, MAX_IMAGE_BYTES, ImageAnalysisConfig, read_image, score_model
from .features import extract_features

PAYLOAD_BYTES = (64, 512, 8_192)
SPLITS = tuple(name for name, _ in DEFAULT_RATIOS)
TARGET_FPR_PERCENT = 5
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
NEAR_DUPLICATE_DISTANCE = 6  # Hamming distance on the 128-bit difference hash.
DETECTORS = {
    "intensity_pair_equalization": (
        "Intensity-pair equalization", "Negative mean of the three channel pair-imbalance measurements",
    ),
    "bundled_logistic": (
        "Bundled logistic model", "Uncalibrated decision score from the frozen residual and frequency model",
    ),
}


@dataclass(frozen=True)
class Cover:
    path: Path
    source_group_id: str
    pixel_sha256: str
    split: str


def _read_cover(path: Path) -> np.ndarray:
    with path.open("rb") as stream:
        raw = stream.read(MAX_IMAGE_BYTES + 1)
    # Pillow can decode a 16-bit RGB PNG as RGB by dropping low bits. Read the
    # IHDR bit depth before decoding to keep that conversion out of this test.
    if len(raw) <= 24 or not raw.startswith(PNG_SIGNATURE) or raw[24] != 8:
        raise ValueError(f"{path}: expected a still 8-bit PNG cover.")
    try:
        rgba, _ = read_image(raw)
    except UnsupportedInput as error:
        raise ValueError(f"{path}: {error}") from error
    if np.any(rgba[:, :, 3] != 255):
        raise ValueError(f"{path}: use an opaque PNG cover.")
    rgb = np.ascontiguousarray(rgba[:, :, :3])
    if lsb_capacity(rgb) < PAYLOAD_BYTES[-1]:
        raise ValueError(f"{path}: the cover must hold an {PAYLOAD_BYTES[-1]:,}-byte payload.")
    return rgb


def _pixel_hash(rgb: np.ndarray) -> str:
    digest = hashlib.sha256(np.asarray(rgb.shape[:2], dtype=">u4").tobytes())
    digest.update(memoryview(rgb))
    return digest.hexdigest()


def _difference_hash(rgb: np.ndarray) -> int:
    thumbnail = Image.fromarray(rgb).convert("L").resize((9, 9), Image.Resampling.LANCZOS)
    values = np.asarray(thumbnail)
    horizontal = values[:8, 1:] > values[:8, :-1]
    vertical = values[1:, :8] > values[:-1, :8]
    bits = np.packbits(np.concatenate((horizontal.ravel(), vertical.ravel())))
    return int.from_bytes(bits.tobytes(), "big")


def _cover_rows(csv_path: Path):
    columns = {"path", "source_group_id"}
    with csv_path.open(encoding="utf-8-sig", newline="") as stream:
        rows = csv.DictReader(stream, strict=True)
        if not rows.fieldnames or len(rows.fieldnames) != 2 or set(rows.fieldnames) != columns:
            raise ValueError(f"{csv_path}: use CSV columns path and source_group_id.")
        for row in rows:
            if None in row or any(not (row[column] or "").strip() for column in columns):
                raise ValueError(f"{csv_path}:{rows.line_num}: provide a path and a source group ID.")
            yield csv_path.parent / row["path"].strip(), row["source_group_id"].strip()


def _audit_covers(rows) -> tuple[list[Cover], int]:
    by_digest = {}
    fingerprints = []
    duplicates = 0
    for path, group in rows:
        rgb = _read_cover(path)
        digest = _pixel_hash(rgb)
        duplicate = by_digest.get(digest)
        if duplicate:
            if duplicate.source_group_id != group:
                raise ValueError(f"{path} and {duplicate.path} have identical pixels. Use one source group ID for both.")
            duplicates += 1
            continue

        fingerprint = _difference_hash(rgb)
        for previous_hash, previous in fingerprints:
            distance = (previous_hash ^ fingerprint).bit_count()
            if previous.source_group_id != group and distance <= NEAR_DUPLICATE_DISTANCE:
                raise ValueError(
                    f"{path} and {previous.path} may be near-duplicates. Review their source group IDs before splitting."
                )
        cover = Cover(path, group, digest, assign_split(group))
        by_digest[digest] = cover
        fingerprints.append((fingerprint, cover))
    covers = sorted(by_digest.values(), key=lambda cover: (cover.source_group_id, cover.pixel_sha256))
    return covers, duplicates


def _read_covers(csv_path: Path) -> tuple[list[Cover], int]:
    return _audit_covers(_cover_rows(csv_path))


def _blind_scores(rgb: np.ndarray) -> dict[str, float]:
    features = extract_features(rgb)
    imbalance = sum(features[f"{channel}.pair_equalization"] for channel in ("red", "green", "blue")) / 3
    learned = score_model(features, ImageAnalysisConfig(), rgb.shape)
    if not learned["available"]:
        raise ValueError(learned["warning"])
    scores = {"intensity_pair_equalization": -imbalance, "bundled_logistic": learned["score"]}
    if not all(math.isfinite(score) for score in scores.values()):
        raise ValueError("Both detectors must return finite scores for every image.")
    return scores


def _validation_threshold(cover_scores: list[float]) -> float:
    """Lowest threshold above the boundary cover score, with ties excluded."""
    allowed = len(cover_scores) * TARGET_FPR_PERCENT // 100
    boundary = sorted(cover_scores)[-(allowed + 1)]
    return math.nextafter(boundary, math.inf)


def _split_results(scores, threshold):
    covers = scores[0]
    false_positives = sum(value >= threshold for value in covers)
    by_payload = []
    for size in PAYLOAD_BYTES:
        stegos = scores[size]
        true_positives = sum(value >= threshold for value in stegos)
        by_payload.append({
            "payload_bytes": size,
            "stego_count": len(stegos),
            "true_positives": true_positives,
            "recall": true_positives / len(stegos),
        })
    return {
        "cover_count": len(covers),
        "false_positives": false_positives,
        "false_positive_rate": false_positives / len(covers),
        "by_payload": by_payload,
    }


def _matched_images(rgb, pixel_sha256):
    for size in (0, *PAYLOAD_BYTES):
        identity = f"eece455-lsb-benchmark-v1\x00{pixel_sha256}\x00{size}".encode("ascii")
        sample_id = sha256_bytes(identity)
        payload = hashlib.shake_256(identity).digest(size)
        image = hide_lsb(rgb, payload) if size else rgb
        yield size, sample_id, payload, image


def _load_cover(cover):
    rgb = _read_cover(cover.path)
    if _pixel_hash(rgb) != cover.pixel_sha256:
        raise ValueError(f"{cover.path}: pixels changed after the input check.")
    return rgb


def _read_verified_png(source, image, payload, cover_path):
    with Image.open(source, formats=["PNG"]) as reloaded:
        decoded = np.asarray(reloaded)
    if not np.array_equal(image, decoded):
        raise ValueError(f"{cover_path}: the {len(payload)}-byte PNG did not preserve its pixels.")
    if payload and recover_lsb(decoded) != payload:
        raise ValueError(f"{cover_path}: the {len(payload)}-byte PNG did not recover its exact payload.")
    return decoded


def _write_samples(cover, root):
    rgb = _load_cover(cover)
    parent_id = None
    for size, sample_id, payload, image in _matched_images(rgb, cover.pixel_sha256):
        path = f"samples/{sample_id}.png"
        Image.fromarray(image).save(root / path)
        decoded = _read_verified_png(root / path, image, payload, cover.path)
        yield ManifestRecord(
            sample_id=sample_id, path=path, sha256=sha256_file(root / path),
            source_group_id=cover.source_group_id, split=cover.split, modality="image",
            label="stego" if size else "cover", embedding_family="lsb" if size else "none",
            payload_bits_net=8 * size,
            payload_bits_total=8 * (FRAME_HEADER_SIZE + size) if size else 0,
            carrier_units=rgb.size, changed_units=int(np.count_nonzero(rgb != decoded)),
            parent_sample_id=parent_id,
            generator="image_stego.lsb.LSB1" if size else "",
            history=["rgb_lsb_embed", "png_export", "reload"] if size else ["png_export", "reload"],
        ), decoded
        if not size:
            parent_id = sample_id


def _plot_recall(report, figure, path):
    from matplotlib import rc_context

    axes = figure.subplots()
    for detector, marker in zip(report["detectors"].values(), ("o", "s")):
        test = detector["test"]
        axes.plot(
            PAYLOAD_BYTES, [item["recall"] for item in test["by_payload"]],
            marker=marker, markerfacecolor="none", linewidth=2,
            label=f"{detector['label']} (test FPR {test['false_positive_rate']:.1%})",
        )
    axes.set_xscale("log", base=2)
    axes.set_xticks(PAYLOAD_BYTES, [f"{size:,}" for size in PAYLOAD_BYTES])
    axes.set_yticks(np.linspace(0, 1, 6), [f"{percent}%" for percent in range(0, 101, 20)])
    axes.set_ylim(-0.025, 1.025)
    axes.set(
        xlabel="Payload bytes (log scale)", ylabel="Recall",
        title=f"Held-out RGB LSB detection ({report['covers_by_split']['test']} matched covers)",
    )
    axes.grid(axis="y", alpha=0.25)
    axes.legend(loc="best", fontsize="small")
    with rc_context({"svg.fonttype": "none", "svg.hashsalt": report["manifest_sha256"]}):
        figure.savefig(path, metadata={"Date": None})


def run_benchmark(covers_csv: Path, output_dir: Path) -> dict:
    """Publish a complete benchmark run in a new directory and return its report."""
    if output_dir.exists() or output_dir.is_symlink():
        raise ValueError(f"{output_dir}: choose a new output directory.")
    try:
        from matplotlib.figure import Figure
    except ImportError as error:
        raise ValueError('Install plotting support with python -m pip install -e ".[image-benchmark]".') from error

    covers, duplicates = _read_covers(covers_csv)
    cover_counts = Counter(cover.split for cover in covers)
    if not cover_counts["val"] or not cover_counts["test"]:
        raise ValueError("The source groups must populate both validation and test splits. Add more independent covers.")
    group_counts = Counter({cover.source_group_id: cover.split for cover in covers}.values())
    model_hash = sha256_file(DEFAULT_MODEL)
    scores = {detector: {split: {size: [] for size in (0, *PAYLOAD_BYTES)} for split in SPLITS} for detector in DETECTORS}

    output_dir.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".lsb-benchmark-", dir=output_dir.parent) as temporary:
        stage = Path(temporary) / "run"
        (stage / "samples").mkdir(parents=True)
        records = []
        for cover in covers:
            for record, image in _write_samples(cover, stage):
                records.append(record)
                for detector, score in _blind_scores(image).items():
                    scores[detector][record.split][record.payload_bits_net // 8].append(score)
        problems = validate_records(records, stage)
        if problems:
            raise ValueError(f"Generated manifest failed validation: {problems[0]}")
        if sha256_file(DEFAULT_MODEL) != model_hash:
            raise ValueError("The bundled model changed during the run. Retry with a stable checkout.")

        manifest_path = stage / "manifest.jsonl"
        write_manifest(records, manifest_path)
        detectors = {}
        for detector, (label, semantics) in DETECTORS.items():
            validation = scores[detector]["val"]
            threshold = _validation_threshold(validation[0])
            detectors[detector] = {
                "label": label, "score_semantics": semantics, "threshold": threshold,
                "validation": _split_results(validation, threshold),
                "test": _split_results(scores[detector]["test"], threshold),
            }
        report = {
            "schema": "image-analysis.lsb-benchmark.v1",
            "embedding_family": "lsb", "payload_bytes": list(PAYLOAD_BYTES),
            "frame_header_bytes": FRAME_HEADER_SIZE,
            "manifest": manifest_path.name, "manifest_sha256": sha256_file(manifest_path),
            "model_sha256": model_hash,
            "split_salt": DEFAULT_SALT, "split_ratios": dict(DEFAULT_RATIOS),
            "source_groups_by_split": {split: group_counts[split] for split in SPLITS},
            "covers_by_split": {split: cover_counts[split] for split in SPLITS},
            "excluded_exact_duplicate_covers": duplicates,
            "verified_stego_pngs": len(records) - len(covers),
            "threshold_rule": "Use validation covers only and exclude ties at the cutoff. Flag scores at or above the threshold.",
            "validation_target_false_positive_rate": TARGET_FPR_PERCENT / 100,
            "detectors": detectors,
            "versions": {library: version(library) for library in ("numpy", "Pillow", "matplotlib")},
        }
        with (stage / "results.json").open("w", encoding="utf-8", newline="\n") as stream:
            json.dump(report, stream, indent=2, allow_nan=False)
            stream.write("\n")
        _plot_recall(report, Figure(figsize=(7.8, 4.5), layout="constrained"), stage / "recall_by_payload.svg")
        if output_dir.exists() or output_dir.is_symlink():
            raise ValueError(f"{output_dir}: this output directory appeared during the run.")
        stage.rename(output_dir)
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--covers", required=True, type=Path, help="CSV with path and source_group_id columns")
    parser.add_argument("--output-dir", required=True, type=Path, help="New directory for PNGs, manifest, results, and plot")
    args = parser.parse_args(argv)
    try:
        report = run_benchmark(args.covers, args.output_dir)
    except (OSError, ValueError, StegoError, csv.Error) as error:
        parser.error(str(error))
    print(f"Verified {report['verified_stego_pngs']:,} stego PNGs. Results: {args.output_dir / 'results.json'}")


if __name__ == "__main__":
    main()
