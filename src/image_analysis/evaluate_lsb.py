"""Train a regional LSB model and compare blind scores on a separate photo set."""

import argparse
import csv
from importlib.metadata import version
import io
import json
from pathlib import Path
import tempfile

import numpy as np
from PIL import Image
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import roc_auc_score
from sklearn.preprocessing import StandardScaler

from common.manifest import sha256_bytes, sha256_file
from image_stego.errors import StegoError

from .benchmark_lsb import (
    DETECTORS, PAYLOAD_BYTES, TARGET_FPR_PERCENT, _audit_covers, _blind_scores,
    _cover_rows, _load_cover, _matched_images, _read_verified_png, _split_results,
    _validation_threshold,
)
from .detector import DEFAULT_MODEL
from .local_lsb import SKIP_PIXELS, WINDOW_PIXELS, extract_local_features, local_statistic

REGIONAL_DETECTORS = {
    **DETECTORS,
    "regional_statistic": ("Regional statistic", "Maximum standardized neighboring bit disagreement contrast"),
    "regional_logistic": ("Regional logistic model", "Uncalibrated logistic score from regional pixel features"),
}


def _cohorts(development_csv, test_csv, exclusion_csvs=(), calibration_csvs=()):
    development = list(_cover_rows(development_csv))
    external = list(_cover_rows(test_csv))
    exclusions = [row for path in exclusion_csvs for row in _cover_rows(path)]
    extra_calibration = [row for path in calibration_csvs for row in _cover_rows(path)]
    development_groups = {group for _, group in development}
    test_groups = {group for _, group in external}
    calibration_groups = {group for _, group in extra_calibration}
    if test_groups & development_groups:
        raise ValueError("The development and external test CSVs share a source group.")
    if calibration_groups & (test_groups | development_groups):
        raise ValueError("The additional calibration CSVs share a source group with development or test.")
    if (test_groups | development_groups | calibration_groups).intersection(group for _, group in exclusions):
        raise ValueError("The experiment and exclusion CSVs share a source group.")
    covers, _ = _audit_covers(development + external + exclusions + extra_calibration)
    cohorts = {"train": [], "val": [], "test": []}
    for cover in covers:
        if cover.source_group_id in test_groups:
            cohorts["test"].append(cover)
        elif cover.source_group_id in calibration_groups:
            cohorts["val"].append(cover)
        elif cover.source_group_id in development_groups and cover.split != "test":
            cohorts[cover.split].append(cover)
    if not all(cohorts.values()):
        raise ValueError("Supply covers for training, validation, and independent testing.")
    return cohorts


def _sample_feed(covers):
    for cover in covers:
        rgb = _load_cover(cover)
        for payload_bytes, _, payload, image in _matched_images(rgb, cover.pixel_sha256):
            stream = io.BytesIO()
            Image.fromarray(image).save(stream, format="PNG", compress_level=1)
            stream.seek(0)
            decoded = _read_verified_png(stream, image, payload, cover.path)
            yield payload_bytes, decoded


def _fit_model(covers):
    rows, labels = [], []
    for payload, image in _sample_feed(covers):
        rows.append(extract_local_features(image))
        labels.append(payload > 0)
    names = list(rows[0])
    matrix = np.array([[row[name] for name in names] for row in rows])
    scaler = StandardScaler()
    normalized = scaler.fit_transform(matrix)
    model = LogisticRegression(C=1, class_weight="balanced", max_iter=1_000)
    model.fit(normalized, labels)
    return names, scaler, model


def _collect_scores(covers, names, scaler, model):
    scores = {detector: {size: [] for size in (0, *PAYLOAD_BYTES)} for detector in REGIONAL_DETECTORS}
    for payload, image in _sample_feed(covers):
        features = extract_local_features(image)
        vector = np.array([[features[name] for name in names]])
        sample_scores = {
            **_blind_scores(image),
            "regional_statistic": local_statistic(features),
            "regional_logistic": float(model.decision_function(scaler.transform(vector))[0]),
        }
        for detector, score in sample_scores.items():
            scores[detector][payload].append(score)
    return scores


def _metrics(scores, threshold):
    summary = _split_results(scores, threshold)
    for row in summary["by_payload"]:
        neg, pos = scores[0], scores[row["payload_bytes"]]
        row["roc_auc"] = float(roc_auc_score([0] * len(neg) + [1] * len(pos), neg + pos))
    return summary


def evaluate(development_csv, test_csv, output_dir):
    if output_dir.exists() or output_dir.is_symlink():
        raise ValueError(f"{output_dir}: choose a new output directory.")
    cohorts = _cohorts(development_csv, test_csv)
    model_hash = sha256_file(DEFAULT_MODEL)
    names, scaler, model = _fit_model(cohorts["train"])
    validation = _collect_scores(cohorts["val"], names, scaler, model)
    thresholds = {detector: _validation_threshold(scores[0]) for detector, scores in validation.items()}
    test = _collect_scores(cohorts["test"], names, scaler, model)
    if sha256_file(DEFAULT_MODEL) != model_hash:
        raise ValueError("The bundled baseline model changed during evaluation.")
    results = {
        detector: {
            "label": label, "score_semantics": semantics, "threshold": thresholds[detector],
            "validation": _metrics(validation[detector], thresholds[detector]),
            "test": _metrics(test[detector], thresholds[detector]),
        }
        for detector, (label, semantics) in REGIONAL_DETECTORS.items()
    }
    report = {
        "schema": "image-analysis.regional-lsb-evaluation.v1",
        "payload_bytes": list(PAYLOAD_BYTES), "window_pixels": list(WINDOW_PIXELS),
        "skipped_prefix_pixels": SKIP_PIXELS,
        "validation_target_false_positive_rate": TARGET_FPR_PERCENT / 100,
        "covers_by_split": {split: len(covers) for split, covers in cohorts.items()},
        "source_groups_by_split": {
            split: len({cover.source_group_id for cover in covers}) for split, covers in cohorts.items()
        },
        "input_fingerprints": {
            split: sha256_bytes("\n".join(f"{c.source_group_id}\t{c.pixel_sha256}" for c in covers).encode("utf-8"))
            for split, covers in cohorts.items()
        },
        "bundled_model_sha256": model_hash,
        "detectors": results,
        "versions": {name: version(name) for name in ("numpy", "Pillow", "scikit-learn")},
    }
    artifact = {
        "schema": "image-analysis.linear.v1", "features": names, "mean": scaler.mean_.tolist(),
        "scale": scaler.scale_.tolist(), "weights": model.coef_[0].tolist(),
        "intercept": float(model.intercept_[0]), "threshold": thresholds["regional_logistic"],
        "benchmark": "Sequential RGB LSB, grouped development photos and independent test photos",
        "held_out_metrics": results["regional_logistic"]["test"],
    }
    output_dir.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".regional-lsb-", dir=output_dir.parent) as temp:
        stage = Path(temp) / "run"
        stage.mkdir()
        for name, data in (("results.json", report), ("regional_logistic.json", artifact)):
            (stage / name).write_text(json.dumps(data, indent=2, allow_nan=False) + "\n", encoding="utf-8")
        if output_dir.exists() or output_dir.is_symlink():
            raise ValueError(f"{output_dir}: this output directory appeared during evaluation.")
        stage.rename(output_dir)
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--development-covers", type=Path, required=True, help="Grouped cover CSV for train and validation")
    parser.add_argument("--test-covers", type=Path, required=True, help="Separate grouped cover CSV for final evaluation")
    parser.add_argument("--output-dir", type=Path, required=True, help="New directory for results and model JSON")
    args = parser.parse_args(argv)
    try:
        report = evaluate(args.development_covers, args.test_covers, args.output_dir)
    except (OSError, ValueError, StegoError, csv.Error) as error:
        parser.error(str(error))
    print(f"Evaluated {report['covers_by_split']['test']} independent test covers. Results: {args.output_dir / 'results.json'}")


if __name__ == "__main__":
    main()
