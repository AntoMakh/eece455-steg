"""Test a stricter regional LSB decision threshold on a fresh Sender holdout."""

import argparse
import json
import math
from pathlib import Path
import tempfile

from scipy.stats import binomtest

from common.manifest import read_manifest, sha256_bytes, sha256_file

from .benchmark_lsb import PAYLOAD_BYTES, _load_cover
from .benchmark_sender import _audited_inputs, _browser_exports, _opaque_png_rgb, _sender_page
from .detector import ImageAnalysisConfig, score_model
from .registry import RESOURCES, _lsb

DETECTOR = "lsb_sender_rs"
MODEL = RESOURCES / "course_lsb_sender_rs.json"
POOLED_FPR = 0.025
PER_SOURCE_FPR = 0.05


def _cutoff(scores, maximum_rate):
    allowed = math.floor(len(scores) * maximum_rate)
    return math.nextafter(sorted(scores)[-(allowed + 1)], math.inf)


def _flags(scores, threshold):
    flags = sum(score >= threshold for score in scores)
    interval = binomtest(flags, len(scores)).proportion_ci()
    return {"flagged": flags, "total": len(scores), "rate": flags / len(scores),
            "exact_95_percent_interval": [interval.low, interval.high]}


def _validation(study, records):
    clean = {item.sample_id: item.source for item in records if item.split == "val" and item.label == "cover"}
    scores_by_source, seen = {}, set()
    with (study / "scores.jsonl").open(encoding="utf-8") as stream:
        for line in stream:
            row = json.loads(line)
            sample = row["id"]
            if sample not in clean:
                continue
            score = row["scores"][DETECTOR]
            if sample in seen or score is None or not math.isfinite(score):
                raise ValueError("An archived validation cover has a duplicated or invalid score.")
            seen.add(sample)
            scores_by_source.setdefault(clean[sample], []).append(score)
    if not clean or seen != clean.keys() or len(scores_by_source) < 2:
        raise ValueError("Expected complete clean validation scores from multiple photo sources.")
    return scores_by_source


def _thresholds(validation, original):
    pooled = [score for scores in validation.values() for score in scores]
    strict = max(
        original, _cutoff(pooled, POOLED_FPR),
        *(_cutoff(scores, PER_SOURCE_FPR) for scores in validation.values()),
    )
    return {"current": original, "stricter": strict}


def evaluate(study, covers_csv, exclusions, output, browser_executable=None):
    if output.exists():
        raise ValueError("Choose a new output file.")
    records = list(read_manifest(study / "manifest.jsonl"))
    archived_model = study / f"{DETECTOR}.json"
    model_digest = sha256_file(archived_model)
    model = json.loads(archived_model.read_text(encoding="utf-8"))
    deployed = json.loads(MODEL.read_text(encoding="utf-8"))
    fields = ("schema", "features", "mean", "scale", "weights", "intercept", "min_pixels")
    if any(model.get(field) != deployed.get(field) for field in fields):
        raise ValueError("Archived validation scores do not match the bundled scoring model.")
    validation = _validation(study, records)
    thresholds = _thresholds(validation, model["threshold"])
    covers, _, audit = _audited_inputs(covers_csv, exclusions)
    if {item.source_group_id for item in records}.intersection(cover.source_group_id for cover in covers):
        raise ValueError("The holdout shares a source group with the archived study.")
    pooled = [score for scores in validation.values() for score in scores]
    print(f"Threshold frozen at {thresholds['stricter']:.6f} on {len(pooled)} clean validation covers.", flush=True)

    samples = []
    config = ImageAnalysisConfig(str(archived_model))
    with tempfile.TemporaryDirectory(prefix="lsb-recalibrate-") as temporary:
        with _sender_page(Path(temporary) / "accounts.sqlite3", browser_executable) as (page, error, browser_version):
            for index, cover in enumerate(covers, start=1):
                shape = _load_cover(cover).shape
                for size, png in _browser_exports(page, cover, error):
                    rgb = _opaque_png_rgb(png, shape)
                    _, feature_sets = _lsb(rgb, {})
                    features = {name: feature_sets["regional"][name] for name in model["features"]}
                    result = score_model(features, config, rgb.shape)
                    if not result["available"]:
                        raise ValueError(result["warning"])
                    samples.append({
                        "source_group_id": cover.source_group_id, "png_sha256": sha256_bytes(png),
                        "plaintext_bytes": size, "score": result["score"],
                    })
                if index % 25 == 0 or index == len(covers):
                    print(f"Verified and scored {index}/{len(covers)} holdout covers and their exports.", flush=True)
    if sha256_file(archived_model) != model_digest:
        raise ValueError("The frozen model changed during evaluation.")
    by_payload = {size: [row["score"] for row in samples if row["plaintext_bytes"] == size]
                  for size in (0, *PAYLOAD_BYTES)}
    report = {
        "schema": "image-analysis.lsb-recalibration.v1",
        "model_sha256": model_digest,
        "validation_scores_sha256": sha256_file(study / "scores.jsonl"),
        "holdout_source_audit": audit,
        "browser_version": browser_version,
        "validation_targets": {"pooled": POOLED_FPR, "per_source": PER_SOURCE_FPR},
        "recovery_verified_exports": sum(bool(row["plaintext_bytes"]) for row in samples),
        "operating_points": {
            name: {
                "threshold": threshold,
                "validation_clean": _flags(pooled, threshold),
                "validation_by_source": {source: _flags(scores, threshold) for source, scores in validation.items()},
                "test_clean": _flags(by_payload[0], threshold),
                "test_stego": {str(size): _flags(by_payload[size], threshold) for size in PAYLOAD_BYTES},
            }
            for name, threshold in thresholds.items()
        },
        "samples": samples,
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x", encoding="utf-8") as stream:
        json.dump(report, stream, indent=2, allow_nan=False)
        stream.write("\n")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--validation-study", required=True, type=Path)
    parser.add_argument("--covers", required=True, type=Path)
    parser.add_argument("--exclude-covers", required=True, action="append", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--browser-executable")
    args = parser.parse_args()
    evaluate(args.validation_study, args.covers, args.exclude_covers, args.output, args.browser_executable)


if __name__ == "__main__":
    main()
