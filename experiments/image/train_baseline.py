"""Train a small residual-feature classifier on a source-separated CIFAR subset.

The University of Toronto's CIFAR-10 Parquet mirror is checked before loading.
Dataset images and payload bytes are not written to the repository.
"""

import argparse
from collections import Counter
import hashlib
from importlib.metadata import version
import io
import json
from pathlib import Path

import numpy as np
from PIL import Image
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import balanced_accuracy_score, confusion_matrix, precision_recall_fscore_support, roc_auc_score, roc_curve
from sklearn.preprocessing import StandardScaler

from image_analysis.features import extract_features
from image_stego import fourier_capacity, hide_fourier, recover_fourier
from image_stego.errors import StegoError
from image_stego.lsb import hide_lsb, recover_lsb

DATASET_SHA256 = "841389e6f2d64f28bf17310e430aebac20ec3ba611a3c5e231dc93c645ce84de"


def png_reload(image):
    stream = io.BytesIO()
    Image.fromarray(image).save(stream, format="PNG")
    stream.seek(0)
    with Image.open(stream) as decoded:
        return np.asarray(decoded.convert("RGB"))


def metrics(labels, scores, threshold):
    predictions = scores >= threshold
    precision, recall, f1, _ = precision_recall_fscore_support(labels, predictions, average="binary", zero_division=0)
    matrix = confusion_matrix(labels, predictions, labels=[0, 1])
    return {
        "count": len(labels), "roc_auc": float(roc_auc_score(labels, scores)),
        "precision": float(precision), "recall": float(recall), "f1": float(f1),
        "balanced_accuracy": float(balanced_accuracy_score(labels, predictions)),
        "false_positive_rate": float(matrix[0, 1] / max(1, matrix[0].sum())),
        "confusion_matrix": matrix.tolist(), "matrix_order": ["cover", "stego"],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, required=True, help="uoft-cs/cifar10 test Parquet file")
    parser.add_argument("--output", type=Path, default=Path("src/image_analysis/resources/detector.json"))
    parser.add_argument("--report", type=Path, default=Path("experiments/results/image_baseline.json"))
    parser.add_argument("--manifest", type=Path, default=Path("experiments/results/image_baseline_manifest.jsonl"))
    parser.add_argument("--train", type=int, default=320)
    parser.add_argument("--validation", type=int, default=96)
    parser.add_argument("--test", type=int, default=128)
    parser.add_argument("--seed", type=int, default=455)
    args = parser.parse_args()
    if min(args.train, args.validation, args.test) < 10 or args.train + args.validation + args.test > 10000:
        parser.error("Use at least 10 source images per split and stay within the source batches.")
    digest = hashlib.sha256(args.dataset.read_bytes()).hexdigest()
    if digest != DATASET_SHA256:
        parser.error("The CIFAR Parquet file does not match the recorded SHA-256.")
    import pyarrow.parquet as parquet

    source_images = parquet.read_table(args.dataset, columns=["img"]).column("img").to_pylist()
    rng = np.random.default_rng(args.seed)
    order = rng.permutation(len(source_images))
    test_start = args.train + args.validation
    selections = [
        ("train", order[:args.train]),
        ("validation", order[args.train:test_start]),
        ("test", order[test_start:test_start + args.test]),
    ]
    groups, rows, manifest, seen = {}, {}, [], set()
    failures = Counter()
    feature_names = None
    for split, indices in selections:
        entries = []
        source_ids = []
        for index in indices:
            with Image.open(io.BytesIO(source_images[index]["bytes"])) as decoded:
                native = np.asarray(decoded.convert("RGB"))
            source_hash = hashlib.sha256(native.tobytes()).hexdigest()
            if source_hash in seen:
                continue
            seen.add(source_hash)
            source_id = f"cifar10/hf-test-pool/{int(index)}"
            source_ids.append(source_id)
            cover = np.asarray(Image.fromarray(native).resize((512, 512), Image.Resampling.LANCZOS))
            local_rng = np.random.default_rng(args.seed + int(index) * 31)
            payloads = {"lsb_low": local_rng.bytes(64), "lsb_high": local_rng.bytes(8192),
                        "fourier": local_rng.bytes(int(local_rng.choice([40, 64, 96, 128])))}
            variants = [("cover", None)] + list(payloads.items())
            for family, payload in variants:
                try:
                    if family == "cover":
                        image = png_reload(cover)
                    elif family.startswith("lsb"):
                        image = png_reload(hide_lsb(cover, payload))
                        assert recover_lsb(image) == payload
                    else:
                        assert len(payload) <= fourier_capacity(cover)
                        image = png_reload(hide_fourier(cover, payload))
                        assert recover_fourier(image) == payload
                except (StegoError, AssertionError):
                    failures[f"{split}/{family}"] += 1
                    manifest.append({"source_group_id": source_id, "source_sha256": source_hash,
                                     "split": split, "family": family, "recovery": "failed"})
                    continue
                features = extract_features(image)
                if feature_names is None:
                    feature_names = list(features)
                entries.append(([features[name] for name in feature_names], int(family != "cover"), family))
                manifest.append({"source_group_id": source_id, "source_sha256": source_hash,
                                 "split": split, "family": family, "label": int(family != "cover"),
                                 "payload_bytes": len(payload) if payload else 0,
                                 "preprocessing": "32px to 512px Lanczos; PNG export/reload", "recovery": "passed"})
        groups[split] = source_ids
        rows[split] = entries
        print(f"{split}: {len(source_ids)} source groups, {len(entries)} exported examples", flush=True)
    train_x = np.asarray([row[0] for row in rows["train"]])
    train_y = np.asarray([row[1] for row in rows["train"]])
    scaler = StandardScaler().fit(train_x)
    classifier = LogisticRegression(C=1.0, class_weight="balanced", solver="liblinear", random_state=args.seed, max_iter=1000)
    classifier.fit(scaler.transform(train_x), train_y)
    val_x = np.asarray([row[0] for row in rows["validation"]])
    val_y = np.asarray([row[1] for row in rows["validation"]])
    val_scores = classifier.decision_function(scaler.transform(val_x))
    threshold = float(np.quantile(val_scores[val_y == 0], .95, method="higher") + 1e-9)
    test_x = np.asarray([row[0] for row in rows["test"]])
    test_y = np.asarray([row[1] for row in rows["test"]])
    test_families = np.asarray([row[2] for row in rows["test"]])
    scores = classifier.decision_function(scaler.transform(test_x))
    by_method = {}
    for family in ("lsb_low", "lsb_high", "fourier"):
        selected = (test_families == "cover") | (test_families == family)
        by_method[family] = metrics(test_y[selected], scores[selected], threshold)
    overall = metrics(test_y, scores, threshold)
    benchmark = "Seeded CIFAR-10 subset, 32px images resized to 512px; PNG cover/LSB/Fourier pairs"
    fpr, tpr, cutoffs = roc_curve(test_y, scores)
    report = {
        "benchmark": benchmark, "seed": args.seed, "dataset_sha256": digest,
        "dataset_source": "uoft-cs/cifar10 test Parquet pool; new source-disjoint detector train/validation/test splits",
        "source_group_counts": {split: len(ids) for split, ids in groups.items()},
        "feature_count": len(feature_names), "classifier": "standardized residual/frequency features + logistic regression",
        "threshold": threshold, "threshold_rule": "95th percentile of validation-cover scores; no test-set selection",
        "validation": metrics(val_y, val_scores, threshold), "test": overall,
        "by_method": by_method, "embedding_failures": dict(failures),
        "roc": {"false_positive_rate": fpr.tolist(), "true_positive_rate": tpr.tolist(),
                "thresholds": [float(value) if np.isfinite(value) else None for value in cutoffs]},
        "versions": {name: version(name) for name in ("numpy", "scikit-learn", "Pillow")},
        "limitations": ["Small low-resolution benchmark; not an SRM or CNN reproduction.",
                        "Only exact source duplicates are filtered; perceptual near-duplicates are not clustered.",
                        "Generated carriers, unfamiliar camera sources, JPEG processing, and unseen hiding methods have no held-out validation here.",
                        "The learned model is advisory. Packet recognition is a separate path and is excluded from the learned features."],
    }
    model = {
        "schema": "image-analysis.linear.v1", "features": feature_names,
        "mean": scaler.mean_.tolist(), "scale": scaler.scale_.tolist(),
        "weights": classifier.coef_[0].tolist(), "intercept": float(classifier.intercept_[0]),
        "threshold": threshold, "benchmark": benchmark,
        "held_out_metrics": {"overall": overall, "by_method": by_method},
    }
    for path in (args.output, args.report, args.manifest):
        path.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(model, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    args.report.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    args.manifest.write_text("\n".join(json.dumps(row, sort_keys=True) for row in manifest) + "\n", encoding="utf-8")
    print(json.dumps({"test": overall, "by_method": by_method}, indent=2), flush=True)


if __name__ == "__main__":
    main()
