"""Compare two regional logistic models on real Sender PNGs and fresh source groups."""

import argparse
import csv
from importlib.metadata import version
import json
from pathlib import Path
import tempfile

import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import roc_auc_score
from sklearn.preprocessing import StandardScaler

from common.errors import UnsupportedInput
from common.manifest import sha256_bytes, sha256_file

from .benchmark_lsb import PAYLOAD_BYTES, TARGET_FPR_PERCENT, _load_cover, _validation_threshold
from .benchmark_sender import (
    REGIONAL_MODEL, ROOT, _browser_cover, _browser_exports, _fingerprint, _opaque_png_rgb, _sender_page,
)
from .evaluate_lsb import _cohorts, _metrics
from .local_lsb import DISTANT_REFERENCE_END, DISTANT_REFERENCE_START, distant_reference_contrast, extract_local_features

DISTANT_FEATURE = "8192.distant_reference_contrast"
CONTROL = "sender_regional"
AUGMENTED = "sender_regional_distant"
FROZEN = "frozen_regional"
WEIGHTS = {0: 4, 64: 2, 512: 1, 8192: 1}


def _feature_rows(page, browser_error, covers, split):
    for index, cover in enumerate(covers, start=1):
        shape = _load_cover(cover).shape
        if split == "val":
            pngs = [(0, _browser_cover(page, cover, browser_error))]
        else:
            pngs = _browser_exports(page, cover, browser_error)
        for size, png in pngs:
            rgb = _opaque_png_rgb(png, shape)
            features = extract_local_features(rgb)
            features[DISTANT_FEATURE] = distant_reference_contrast(rgb)
            yield cover, size, sha256_bytes(png), features
        if index % 25 == 0 or index == len(covers):
            print(f"Processed {index}/{len(covers)} {split} covers in the Sender.", flush=True)


def _matrix(rows, names):
    return np.array([[features[name] for name in names] for _, _, _, features in rows])


def _fit_models(rows):
    base_names = [name for name in rows[0][3] if name != DISTANT_FEATURE]
    labels = np.array([size != 0 for _, size, _, _ in rows])
    weights = np.array([WEIGHTS[size] for _, size, _, _ in rows])
    models = {}
    for name, features in ((CONTROL, base_names), (AUGMENTED, [*base_names, DISTANT_FEATURE])):
        models[name] = fit_linear(
            _matrix(rows, features), labels, weights, features, "Sequential RGB LSB in Lackrypt Sender exports"
        )
    return models


def fit_linear(matrix, labels, weights, features, benchmark):
    scaler = StandardScaler().fit(matrix)
    model = LogisticRegression(C=1, solver="lbfgs", max_iter=1_000)
    model.fit(scaler.transform(matrix), labels, sample_weight=weights)
    return {
        "schema": "image-analysis.linear.v1", "features": features, "mean": scaler.mean_.tolist(),
        "scale": scaler.scale_.tolist(), "weights": model.coef_[0].tolist(),
        "intercept": float(model.intercept_[0]), "benchmark": benchmark,
    }


def _scores(model, rows):
    matrix = _matrix(rows, model["features"])
    normalized = (matrix - model["mean"]) / model["scale"]
    # Use the same per-image dot product as score_model at the decision boundary.
    return [float(np.dot(row, model["weights"]) + model["intercept"]) for row in normalized]


def _summary(scores, threshold):
    summary = _metrics(scores, threshold)
    covers = scores[0]
    for condition in summary["by_payload"]:
        stegos = scores[condition["payload_bytes"]]
        condition["standardized_partial_roc_auc_at_5_percent_fpr"] = float(
            roc_auc_score(
                [0] * len(covers) + [1] * len(stegos),
                covers + stegos,
                max_fpr=TARGET_FPR_PERCENT / 100,
            )
        )
    return summary


def _write_json(path, data):
    path.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def evaluate(development_csv, test_csv, output_dir, browser_executable=None, exclusion_csvs=()):
    if output_dir.exists() or output_dir.is_symlink():
        raise ValueError(f"{output_dir}: choose a new output directory.")
    cohorts = _cohorts(development_csv, test_csv, exclusion_csvs)
    sender = ROOT / "web" / "index.html"
    hashes = {"sender_html": sha256_file(sender), "frozen_regional": sha256_file(REGIONAL_MODEL)}
    frozen = json.loads(REGIONAL_MODEL.read_text(encoding="utf-8"))
    output_dir.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".sender-models-", dir=output_dir.parent) as temp:
        stage = Path(temp) / "run"
        stage.mkdir()
        with _sender_page(Path(temp) / "accounts.sqlite3", browser_executable) as (page, error, browser_version):
            training = list(_feature_rows(page, error, cohorts["train"], "train"))
            models = {FROZEN: frozen, **_fit_models(training)}
            validation = list(_feature_rows(page, error, cohorts["val"], "val"))
            validation_scores = {name: _scores(model, validation) for name, model in models.items()}
            cutoffs = {name: _validation_threshold(scores) for name, scores in validation_scores.items()}
            test = list(_feature_rows(page, error, cohorts["test"], "test"))
        if hashes != {"sender_html": sha256_file(sender), "frozen_regional": sha256_file(REGIONAL_MODEL)}:
            raise ValueError("The Sender or frozen regional model changed during the run.")
        predictions = {name: _scores(model, test) for name, model in models.items()}
        results = {}
        for name, scores in predictions.items():
            grouped = {size: [] for size in (0, *PAYLOAD_BYTES)}
            for (_, size, _, _), score in zip(test, scores):
                grouped[size].append(score)
            results[name] = {
                "threshold": cutoffs[name],
                "feature_count": len(models[name]["features"]),
                "validation_false_positives": sum(score >= cutoffs[name] for score in validation_scores[name]),
                "test": _summary(grouped, cutoffs[name]),
            }
        for name in (CONTROL, AUGMENTED):
            artifact = {
                **models[name], "threshold": cutoffs[name], "held_out_metrics": results[name]["test"],
            }
            _write_json(stage / f"{name}.json", artifact)
        with (stage / "test_scores.jsonl").open("w", encoding="utf-8") as stream:
            for index, (cover, size, png_sha256, _) in enumerate(test):
                row = {
                    "source_group_id": cover.source_group_id, "cover_pixel_sha256": cover.pixel_sha256,
                    "plaintext_bytes": size, "png_sha256": png_sha256,
                    "scores": {name: scores[index] for name, scores in predictions.items()},
                }
                stream.write(json.dumps(row, allow_nan=False) + "\n")
        _write_json(stage / "validation_scores.json", validation_scores)
        report = {
            "schema": "image-analysis.sender-model-comparison.v1",
            "primary_plaintext_bytes": 64,
            "training_sample_weights_by_plaintext_bytes": WEIGHTS,
            "validation_target_false_positive_rate": TARGET_FPR_PERCENT / 100,
            "covers_by_split": {split: len(covers) for split, covers in cohorts.items()},
            "source_groups_by_split": {
                split: len({cover.source_group_id for cover in covers}) for split, covers in cohorts.items()
            },
            "input_fingerprints": {split: _fingerprint(covers) for split, covers in cohorts.items()},
            "artifact_sha256": {
                **hashes, **{name: sha256_file(stage / f"{name}.json") for name in (CONTROL, AUGMENTED)},
            },
            "distant_reference_pixel_range": [DISTANT_REFERENCE_START, DISTANT_REFERENCE_END],
            "verified_exports_by_split": {split: 3 * len(cohorts[split]) for split in ("train", "test")},
            "browser_version": browser_version,
            "versions": {name: version(name) for name in ("numpy", "Pillow", "playwright", "scikit-learn")},
            "models": results,
        }
        _write_json(stage / "results.json", report)
        if output_dir.exists() or output_dir.is_symlink():
            raise ValueError(f"{output_dir}: the output directory appeared during evaluation.")
        stage.rename(output_dir)
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--development-covers", type=Path, required=True, help="Grouped training and validation CSV")
    parser.add_argument("--test-covers", type=Path, required=True, help="Fresh grouped holdout CSV")
    parser.add_argument("--exclude-covers", type=Path, action="append", default=[], help="Previously used cohort CSV")
    parser.add_argument("--output-dir", type=Path, required=True, help="New directory for models and metrics")
    parser.add_argument("--browser-executable", help="Path to a Chromium-based browser")
    args = parser.parse_args(argv)
    try:
        evaluate(args.development_covers, args.test_covers, args.output_dir, args.browser_executable, args.exclude_covers)
    except (OSError, ValueError, UnsupportedInput, csv.Error) as error:
        parser.error(str(error))
    print(f"Results: {args.output_dir / 'results.json'}")


if __name__ == "__main__":
    main()
