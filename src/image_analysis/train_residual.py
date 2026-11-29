"""Fit one frozen LSB residual candidate using archived source groups and real Sender exports."""

import argparse
import json
from pathlib import Path
import tempfile
import time

import numpy as np

from common.manifest import read_manifest, sha256_file, validate_records

from .benchmark_lsb import Cover, _load_cover, _pixel_hash, _read_cover
from .benchmark_sender import ROOT, _browser_cover, _browser_export, _sender_page, benchmark_message
from .evaluate_sender_models import WEIGHTS, fit_linear
from .experiment_store import ExperimentStore, write_json
from .recalibrate_lsb import PER_SOURCE_FPR, POOLED_FPR, _cutoff
from .registry import RESOURCES, SETTINGS

CANDIDATE = "lsb_residual"


def provenance():
    paths = [ROOT / "web/index.html", ROOT / "src/image_stego/lsb.py",
             ROOT / "src/diffusion_channel/lsb_pipeline.py",
             ROOT / "src/image_analysis/residual_features.py",
             ROOT / "src/image_analysis/local_lsb.py", ROOT / "src/image_analysis/method_features.py"]
    paths.extend(path for path in RESOURCES.glob("*.json") if path.name != "course_detectors.json"
                 and path.name != "course_lsb_residual.json")
    return {str(path.relative_to(ROOT).as_posix()): sha256_file(path) for path in paths}


def sender_rows(store, covers, sources, sizes, split, page, browser_error):
    rows = []
    for index, cover in enumerate(covers, 1):
        # Release large canvas/blob objects during long browser cohorts.
        if index > 1 and (index - 1) % 10 == 0:
            page.reload()
            page.wait_for_function("document.body.dataset.auth === 'ready'")
            page.locator("#hide-method").select_option("lsb")
        original = _load_cover(cover)
        loaded = False
        for size in (0, *sizes):
            condition = "cover" if size == 0 else f"lsb_{size}"
            row = store.read(cover.source_group_id, condition)
            if row is None:
                started = time.perf_counter()
                if not loaded:
                    cover_png = _browser_cover(page, cover, browser_error)
                    loaded = True
                recovery = None
                if size:
                    message = benchmark_message(cover, size)
                    png = _browser_export(page, cover, browser_error, message)
                    recovery = {"key": page.locator("#created-key").input_value(), "message": message}
                else:
                    png = cover_png
                row = store.save(cover, sources[cover.source_group_id], condition, size,
                                 "lsb" if size else "none", png, original,
                                 time.perf_counter() - started, recovery, split)
            rows.append(row)
        if index % 25 == 0 or index == len(covers):
            print(f"Sender verified {index}/{len(covers)} {split} covers.", flush=True)
    return rows


def model_score(model, features):
    if not features or any(name not in features for name in model["features"]):
        return None
    values = np.array([features[name] for name in model["features"]])
    return float(np.dot((values - model["mean"]) / model["scale"], model["weights"]) + model["intercept"])


def train(study, output, browser):
    records = [row for row in read_manifest(study / "manifest.jsonl") if row.label == "cover" and row.split in {"train", "val"}]
    training = [row for row in records if row.split == "train"]
    validation = [row for row in records if row.split == "val"]
    if len(training) != 208 or len(validation) != 177:
        raise ValueError("Expected the frozen study's 208 training and 177 validation covers.")
    if {row.source_group_id for row in training} & {row.source_group_id for row in validation}:
        raise ValueError("Training and validation source groups overlap.")
    config = {"schema": "image-analysis.residual-training.v1", "provenance": provenance(),
              "study_manifest_sha256": sha256_file(study / "manifest.jsonl"),
              "detector_settings_sha256": sha256_file(output / "frozen_detectors.json" if (output / "frozen_detectors.json").exists() else SETTINGS)}
    store = ExperimentStore(output, config)
    artifact = output / "candidate.json"
    lock = output / "candidate.sha256"
    if artifact.exists() and lock.exists():
        if sha256_file(artifact) != lock.read_text().strip():
            raise ValueError("The frozen candidate artifact changed.")
        return json.loads(artifact.read_text(encoding="utf-8"))
    sources = {row.source_group_id: row.source for row in records}
    def covers(rows):
        result = []
        for row in rows:
            path = study / row.path
            if sha256_file(path) != row.sha256:
                raise ValueError(f"Archived cover checksum changed: {row.sample_id}")
            result.append(Cover(path, row.source_group_id, _pixel_hash(_read_cover(path)), row.split))
        return result
    with tempfile.TemporaryDirectory() as temporary:
        with _sender_page(Path(temporary) / "accounts.sqlite3", browser) as (page, error, version):
            train_rows = sender_rows(store, covers(training), sources, (64, 512, 8192), "train", page, error)
            val_rows = sender_rows(store, covers(validation), sources, (), "val", page, error)
    names = list(train_rows[0]["features"])
    if len(names) != 183 or any(set(row["features"]) != set(names) for row in train_rows + val_rows):
        raise ValueError("The residual candidate requires exactly 183 supported features.")
    matrix = np.array([[row["features"][name] for name in names] for row in train_rows])
    labels = np.array([row["plaintext_bytes"] != 0 for row in train_rows])
    weights = np.array([WEIGHTS[row["plaintext_bytes"]] for row in train_rows])
    model = fit_linear(matrix, labels, weights, names, "Lackrypt Sender regional, RS and local residual features")
    by_source = {}
    for row in val_rows:
        by_source.setdefault(row["record"]["source"], []).append(model_score(model, row["features"]))
    pooled = [value for values in by_source.values() for value in values]
    model["threshold"] = max(_cutoff(pooled, POOLED_FPR),
                             *(_cutoff(values, PER_SOURCE_FPR) for values in by_source.values()))
    model["held_out_metrics"] = {}
    model["training"] = {"covers": 208, "samples": len(train_rows), "feature_count": 183,
                         "validation_covers": 177, "browser_version": version,
                         "validation_targets": {"pooled": POOLED_FPR, "per_source": PER_SOURCE_FPR},
                         "validation_flags_by_source": {name: {"flagged": sum(score >= model["threshold"] for score in values),
                                                              "total": len(values)} for name, values in by_source.items()}}
    _, manifest = store.manifest()
    errors = validate_records(manifest, output)
    if errors:
        raise ValueError(errors[0])
    write_json(artifact, model)
    lock.write_text(sha256_file(artifact) + "\n", encoding="ascii")
    print(f"Candidate frozen with {len(names)} features, cutoff {model['threshold']:.6f}.", flush=True)
    return model


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--study", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--browser-executable", required=True)
    args = parser.parse_args()
    train(args.study, args.output_dir, args.browser_executable)


if __name__ == "__main__":
    main()
