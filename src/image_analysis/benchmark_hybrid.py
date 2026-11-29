"""Benchmark frozen detectors and a residual candidate on production Diffusion + LSB exports."""

import argparse
import base64
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
import gzip
from importlib.metadata import version
import json
from pathlib import Path
import tempfile
import time

import numpy as np
from scipy.stats import binomtest
from sklearn.metrics import roc_auc_score, roc_curve

from common.errors import AuthenticationFailure, CorruptPacket
from common.manifest import sha256_bytes, sha256_file, validate_records
from diffusion_channel import lsb_pipeline, noise_stego
from diffusion_channel.backend import MODEL_ID, MODEL_REVISION, WEIGHTS_SHA256, load_model, runtime_versions, weights_path
from image_stego import hide_lsb
from image_stego.errors import CapacityError, ReliabilityError, StegoError

from .benchmark_lsb import NEAR_DUPLICATE_DISTANCE, _cover_rows, _difference_hash, _pixel_hash, _read_cover, _read_covers
from .benchmark_sender import _fingerprint, _opaque_png_rgb, _sender_page, benchmark_message
from .benchmark_sender import ROOT
from .experiment_store import ExperimentStore, write_json
from .evaluate_methods import OPTIONAL_ADAPTERS
from .registry import SETTINGS
from .train_residual import CANDIDATE, model_score, provenance, sender_rows

REFERENCE = "lsb_sender_rs"
STANDARD_SIZES = (16, 64, 512, 3047, 8192)


def audit_holdout(covers_csv, exclusions):
    covers, duplicates = _read_covers(covers_csv)
    excluded_groups, signatures = set(), []
    for manifest in exclusions:
        for path, group in _cover_rows(manifest):
            rgb = _read_cover(path)
            excluded_groups.add(group)
            signatures.append((_pixel_hash(rgb), _difference_hash(rgb)))
    if excluded_groups & {cover.source_group_id for cover in covers}:
        raise ValueError("Fresh holdout source groups overlap an earlier collection.")
    for cover in covers:
        rgb = _read_cover(cover.path)
        digest, difference = _pixel_hash(rgb), _difference_hash(rgb)
        if any(digest == prior or (difference ^ signature).bit_count() <= NEAR_DUPLICATE_DISTANCE
               for prior, signature in signatures):
            raise ValueError(f"Fresh holdout contains a previously used or near-duplicate photo: {cover.path}")
    return covers, {"source_groups": len(covers), "duplicates_omitted": duplicates,
                    "excluded_source_groups": len(excluded_groups), "pixel_fingerprint": _fingerprint(covers)}


def rate(values, threshold):
    observed = [value for value in values if value is not None]
    flags = sum(value >= threshold for value in observed)
    interval = binomtest(flags, len(observed)).proportion_ci() if observed else None
    return {"total": len(values), "scored": len(observed), "flagged": flags,
            "rate": flags / len(observed) if observed else None,
            "exact_95_percent_interval": [interval.low, interval.high] if interval else None}


def promotion(fresh, clic):
    ref, candidate = fresh[REFERENCE], fresh[CANDIDATE]
    complete = all(candidate[name]["scored"] == candidate[name]["total"] for name in ("cover", "lsb_64", "lsb_512", "lsb_8192"))
    checks = {
        "complete_primary_support": complete,
        "fresh_false_alarms_at_most_5_percent": candidate["cover"]["rate"] is not None and candidate["cover"]["rate"] <= .05,
        "clic_false_alarms_at_most_5_percent": clic[CANDIDATE]["cover"]["rate"] is not None and clic[CANDIDATE]["cover"]["rate"] <= .05,
        "small_message_gain_at_least_5_points": candidate["lsb_64"]["rate"] is not None and candidate["lsb_64"]["rate"] >= ref["lsb_64"]["rate"] + .05 - 1e-12,
        "512_byte_regression_at_most_2_points": candidate["lsb_512"]["rate"] is not None and candidate["lsb_512"]["rate"] >= ref["lsb_512"]["rate"] - .02 - 1e-12,
        "8192_byte_regression_at_most_2_points": candidate["lsb_8192"]["rate"] is not None and candidate["lsb_8192"]["rate"] >= ref["lsb_8192"]["rate"] - .02 - 1e-12,
    }
    return {"passed": all(checks.values()), "checks": checks}


def hybrid_rows(store, covers, failures, order=None, failure_path=None):
    rows = []
    failure_path = failure_path or store.directory / "failures.json"
    for local_index, cover in enumerate(covers):
        index = order[cover.source_group_id] if order else local_index
        clean = store.read(cover.source_group_id, "cover")
        original = _opaque_png_rgb((store.directory / clean["record"]["path"]).read_bytes(), _read_cover(cover.path).shape)
        conditions = [("diffusion_lsb_16", 16)]
        if index < 20:
            conditions.extend((("diffusion_lsb_1", 1), ("diffusion_lsb_23", 23)))
        if index < 40:
            conditions.append(("clean_diffusion_transport", 0))
        for condition, size in conditions:
            row = store.read(cover.source_group_id, condition)
            if row is None:
                started = time.perf_counter()
                identifier = store.identifier(cover.source_group_id, condition)
                rng = np.random.default_rng(int(identifier[:16], 16))
                message = benchmark_message(cover, size).encode("ascii") if size else b""
                stage = "generation"
                try:
                    if size:
                        adapter = OPTIONAL_ADAPTERS["diffusion_lsb"]
                        if size > adapter.capacity(original):
                            raise CapacityError("Carrier cannot hold the complete native diffusion image.")
                        encoded = base64.b64encode((store.directory / clean["record"]["path"]).read_bytes()).decode("ascii")
                        exported = adapter.export(None, cover, encoded, message.decode("ascii"))
                        png, timings = exported.png, exported.timings
                        recovery = {"key": exported.recovery_key, "message_hex": message.hex()}
                    else:
                        native = noise_stego.native_image(noise_stego.generate_clean(rng=rng))
                        image = hide_lsb(original, lsb_pipeline.MAGIC + native.tobytes())
                        generation_seconds = time.perf_counter() - started
                        stage = "recovery"
                        png = noise_stego.encode_png(image)
                        decoded = _opaque_png_rgb(png, original.shape)
                        recovery_started = time.perf_counter()
                        if not np.array_equal(lsb_pipeline.extract_native(decoded), native):
                            raise ValueError("Native image changed during PNG transport.")
                        timings = {"generation_seconds": generation_seconds,
                                   "recovery_seconds": time.perf_counter() - recovery_started,
                                   "generation_attempts": 1, "native_sha256": sha256_bytes(native.tobytes()),
                                   "inner_message_verified": False}
                        recovery = None
                except (noise_stego.HidingFailed, AuthenticationFailure, CorruptPacket, StegoError, ValueError) as error:
                    failure_stage = stage
                    if isinstance(error, CapacityError):
                        failure_stage = "capacity"
                    elif isinstance(error, (ReliabilityError, AuthenticationFailure, CorruptPacket)):
                        failure_stage = "recovery"
                    failures[identifier] = {"condition": condition, "source_group_id": cover.source_group_id,
                                            "stage": failure_stage,
                                            "error_type": type(error).__name__,
                                            "duration_seconds": time.perf_counter() - started}
                    write_json(failure_path, failures)
                    history = failure_path.with_suffix(".history.jsonl")
                    with history.open("a", encoding="utf-8") as stream:
                        stream.write(json.dumps(failures[identifier], allow_nan=False) + "\n")
                    continue
                row = store.save(cover, "open-images-fresh", condition, size, "diffusion_lsb", png, original,
                                 time.perf_counter() - started, recovery, timings=timings)
                if identifier in failures:
                    del failures[identifier]
                    write_json(failure_path, failures)
            rows.append(row)
        if (local_index + 1) % 10 == 0 or local_index + 1 == len(covers):
            print(f"Real diffusion verified {local_index + 1}/{len(covers)} assigned photo groups.", flush=True)
    return rows


def hybrid_partition(arguments):
    directory, covers, order, worker, failures = arguments
    config = json.loads((directory / "config.json").read_text(encoding="utf-8"))
    store = ExperimentStore(directory, config)
    hybrid_rows(store, covers, failures, order, directory / f"failures.worker{worker}.json")
    return failures


def summarize(rows, thresholds, expected=None):
    expected = expected or {}
    conditions = sorted({row["condition"] for row in rows} | expected.keys())
    output = {}
    for detector, threshold in thresholds.items():
        output[detector] = {}
        for condition in conditions:
            selected = [row for row in rows if row["condition"] == condition]
            values = [row["scores"][detector]["score"] for row in selected]
            result = rate(values, threshold)
            result["attempted"] = expected.get(condition, len(selected))
            groups = {row["record"]["source_group_id"] for row in selected}
            clean = [row["scores"][detector]["score"] for row in rows
                     if row["condition"] == "cover" and row["record"]["source_group_id"] in groups]
            clean = [value for value in clean if value is not None]
            observed = [value for value in values if value is not None]
            result["roc_auc_vs_matched_clean"] = float(roc_auc_score(
                [0] * len(clean) + [1] * len(observed), clean + observed)) if clean and observed and condition != "cover" else None
            output[detector][condition] = result
    return output


def inner_comparison(rows, thresholds):
    control = {row["record"]["source_group_id"]: row for row in rows if row["condition"] == "clean_diffusion_transport"}
    positive = {row["record"]["source_group_id"]: row for row in rows if row["condition"] == "diffusion_lsb_16"}
    groups = sorted(control.keys() & positive.keys())
    result = {"paired_photo_groups": len(groups), "pilot": True, "detectors": {}}
    for name in thresholds:
        negative_scores = [control[group]["scores"][name]["score"] for group in groups]
        positive_scores = [positive[group]["scores"][name]["score"] for group in groups]
        pairs = [(a, b) for a, b in zip(negative_scores, positive_scores) if a is not None and b is not None]
        result["detectors"][name] = {"paired_scored": len(pairs), "auc": float(roc_auc_score(
            [0] * len(pairs) + [1] * len(pairs), [a for a, _ in pairs] + [b for _, b in pairs])) if pairs else None}
    return result


def condition_summary(rows):
    summary = {}
    for condition in sorted({row["condition"] for row in rows}):
        selected = [row for row in rows if row["condition"] == condition]
        elapsed = [row["duration_seconds"] for row in selected]
        summary[condition] = {
            "verified_samples": len(selected),
            "changed_pixels_mean": float(np.mean([row["changed_pixels"] for row in selected])),
            "changed_channel_values_mean": float(np.mean([row["record"]["changed_units"] for row in selected])),
            "total_seconds": sum(elapsed), "mean_seconds": float(np.mean(elapsed)),
            "p95_seconds": float(np.quantile(elapsed, .95)),
            "generation_seconds": sum(row["timings"].get("generation_seconds", 0) for row in selected),
            "recovery_seconds": sum(row["timings"].get("recovery_seconds", 0) for row in selected),
        }
    return summary


def plots(report, directory):
    from matplotlib.figure import Figure

    detectors = (REFERENCE, CANDIDATE, "lsb_chi2", "lsb_rs")
    names = {REFERENCE: "Regional + RS reference", CANDIDATE: "Residual candidate",
             "lsb_chi2": "Chi-square", "lsb_rs": "RS"}
    figure = Figure(figsize=(8, 4.5))
    axis = figure.subplots()
    for detector in detectors:
        axis.plot((64, 512, 8192), [report["fresh"][detector][f"lsb_{size}"]["rate"] for size in (64, 512, 8192)],
                  marker="o", label=names[detector])
    axis.set(xscale="log", xlabel="Plaintext bytes", ylabel="Recall", ylim=(0, 1.03), title="Ordinary Sender LSB on 200 fresh photos")
    axis.set_xticks((64, 512, 8192), ("64", "512", "8,192"))
    axis.legend()
    figure.tight_layout()
    figure.savefig(directory / "lsb_residual_recall.svg")
    figure.savefig(directory / "lsb_residual_recall.png", dpi=140)

    figure = Figure(figsize=(8, 4.5))
    axis = figure.subplots()
    for detector in detectors:
        clean = [row["scores"][detector]["score"] for row in report["samples"]
                 if row["record"]["source"] == "open-images-fresh" and row["condition"] == "cover"
                 and row["scores"][detector]["score"] is not None]
        stego = [row["scores"][detector]["score"] for row in report["samples"]
                 if row["record"]["source"] == "open-images-fresh" and row["condition"] == "lsb_64"
                 and row["scores"][detector]["score"] is not None]
        if clean and stego:
            fpr, recall, _ = roc_curve([0] * len(clean) + [1] * len(stego), clean + stego)
            line, = axis.plot(fpr, recall, label=names[detector])
            axis.scatter(report["fresh"][detector]["cover"]["rate"], report["fresh"][detector]["lsb_64"]["rate"], color=line.get_color())
    axis.axvline(.05, linestyle="--", color="gray", label="5% false alarms")
    axis.set(xlabel="Clean false-alarm rate", ylabel="64-byte recall", xlim=(0, .15), ylim=(0, 1.03), title="ROC curves with frozen cutoff markers")
    axis.legend()
    figure.tight_layout()
    figure.savefig(directory / "lsb_residual_operating_points.svg")
    figure.savefig(directory / "lsb_residual_operating_points.png", dpi=140)

    conditions = ("lsb_16", "lsb_3047", "diffusion_lsb_16", "clean_diffusion_transport")
    figure = Figure(figsize=(10, 4.8))
    axis = figure.subplots()
    for offset, detector in enumerate((REFERENCE, CANDIDATE, "fourier_grid")):
        axis.bar(np.arange(4) + offset * .25, [report["fresh"][detector][name]["rate"]
                 if report["fresh"][detector][name]["rate"] is not None else np.nan for name in conditions],
                 width=.25, label=names.get(detector, "Fourier grid"))
    axis.set_xticks(np.arange(4) + .25, ("LSB 16 bytes\n200 photos", "LSB 3,047 bytes\n200 photos", "Diffusion + LSB 16 bytes\n200 photos", "Clean diffusion in LSB\n40-photo pilot"))
    axis.set(ylabel="Fraction flagged", ylim=(0, 1.03), title="Outer embedding detection by condition")
    axis.legend()
    figure.tight_layout()
    figure.savefig(directory / "diffusion_lsb_conditions.svg")
    figure.savefig(directory / "diffusion_lsb_conditions.png", dpi=140)


def evaluate(training, test_csv, clic_csvs, exclusions, output, browser, workers=2):
    candidate_path = training / "candidate.json"
    candidate_digest = sha256_file(candidate_path)
    if candidate_digest != (training / "candidate.sha256").read_text().strip():
        raise ValueError("The candidate is not frozen.")
    candidate = json.loads(candidate_path.read_text(encoding="utf-8"))
    covers, audit = audit_holdout(test_csv, exclusions)
    if len(covers) != 200:
        raise ValueError("The fresh holdout must contain exactly 200 eligible photo groups.")
    # Preserve the selection order frozen by prepare_open_images, including pilot prefixes.
    order = {group: index for index, (_, group) in enumerate(_cover_rows(test_csv))}
    covers.sort(key=lambda cover: order[cover.source_group_id])
    clic = [cover for path in clic_csvs for cover in _read_covers(path)[0]]
    if len(clic) != 102:
        raise ValueError("Expected all 102 CLIC professional and mobile covers.")
    development, _ = ExperimentStore(training, json.loads((training / "config.json").read_text())).manifest()
    development_groups = {row["record"]["source_group_id"] for row in development}
    test_groups = {cover.source_group_id for cover in covers + clic}
    if development_groups & test_groups or len(test_groups) != len(covers) + len(clic):
        raise ValueError("A source group crosses cohorts.")
    if sha256_file(weights_path()) != WEIGHTS_SHA256:
        raise ValueError("Diffusion checkpoint does not match the pinned weights.")
    if runtime_versions()["backend"] != "onnx":
        raise ValueError("This benchmark requires the production ONNX backend.")
    # Initialize the shared graph cache before independent worker processes load it.
    load_model()
    config = {"schema": "image-analysis.hybrid-benchmark.v1", "provenance": provenance(),
              "candidate_sha256": candidate_digest, "test_manifest_sha256": sha256_file(test_csv),
              "clic_manifests": {str(path): sha256_file(path) for path in clic_csvs},
              "exclusion_manifests": {str(path): sha256_file(path) for path in exclusions},
              "audit": audit, "diffusion_model": {"id": MODEL_ID, "revision": MODEL_REVISION, "weights_sha256": WEIGHTS_SHA256},
              "diffusion_code_sha256": {name: sha256_file(Path(lsb_pipeline.__file__).with_name(name))
                                        for name in ("noise_stego.py", "noise_coding.py", "sampler.py", "backend.py")},
              "onnx_graph_sha256": sha256_file(Path(lsb_pipeline.__file__).with_name("resources") / "ddpm_cifar10_32_unet.onnx"),
              "detector_settings_sha256": sha256_file(output / "frozen_detectors.json" if (output / "frozen_detectors.json").exists() else SETTINGS)}
    store = ExperimentStore(output, config)
    write_json(output / "frozen_cohort.json", {
        "fresh": [{"group": cover.source_group_id, "pixel_sha256": cover.pixel_sha256, "index": index} for index, cover in enumerate(covers)],
        "clic": [{"group": cover.source_group_id, "pixel_sha256": cover.pixel_sha256} for cover in clic],
    })
    failure_path = output / "failures.json"
    failures = json.loads(failure_path.read_text()) if failure_path.exists() else {}
    for checkpoint in sorted(output.glob("failures.worker*.json")):
        failures.update(json.loads(checkpoint.read_text()))
    order = {cover.source_group_id: index for index, cover in enumerate(covers)}
    partitions = []
    for worker in range(workers):
        assigned = covers[worker::workers]
        groups = {cover.source_group_id for cover in assigned}
        own_failures = {key: value for key, value in failures.items() if value["source_group_id"] in groups}
        partitions.append((output, assigned, order, worker, own_failures))
    with ProcessPoolExecutor(max_workers=workers) as pool, tempfile.TemporaryDirectory() as temporary:
        with _sender_page(Path(temporary) / "accounts.sqlite3", browser) as (page, error, browser_version):
            sources = {cover.source_group_id: "open-images-fresh" for cover in covers}
            sender_rows(store, covers, sources, STANDARD_SIZES, "test", page, error)
            jobs = [pool.submit(hybrid_partition, partition) for partition in partitions]
            sources = {cover.source_group_id: "clic-professional" if cover.source_group_id.startswith("clic-professional") else "clic-mobile" for cover in clic}
            sender_rows(store, clic, sources, (64, 512, 8192), "test", page, error)
        failures = {key: value for job in jobs for key, value in job.result().items()}
    write_json(failure_path, failures)
    rows, manifest = store.manifest()
    errors = validate_records(manifest, output)
    if errors:
        raise ValueError(errors[0])
    settings = json.loads(store.settings.read_text(encoding="utf-8"))
    thresholds = {name: item["threshold"] for name, item in settings.items()}
    thresholds[CANDIDATE] = candidate["threshold"]
    for row in rows:
        score = model_score(candidate, row["features"])
        row["scores"][CANDIDATE] = {"score": score, "threshold": candidate["threshold"],
                                     "decision": "not_applicable" if score is None else "suspicious" if score >= candidate["threshold"] else "no_evidence"}
    fresh_rows = [row for row in rows if row["record"]["source"] == "open-images-fresh"]
    clic_rows = [row for row in rows if row["record"]["source"].startswith("clic-")]
    expected = {"cover": 200, **{f"lsb_{size}": 200 for size in STANDARD_SIZES},
                "diffusion_lsb_16": 200, "diffusion_lsb_1": 20, "diffusion_lsb_23": 20,
                "clean_diffusion_transport": 40}
    fresh, clic_result = summarize(fresh_rows, thresholds, expected), summarize(clic_rows, thresholds)
    failure_history = [json.loads(line) for path in sorted(output.glob("failures*.history.jsonl"))
                       for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if sha256_file(candidate_path) != candidate_digest or provenance() != config["provenance"]:
        raise ValueError("Frozen model or measurement dependencies changed during evaluation.")
    report = {
        "schema": config["schema"], "configuration": config, "runtime": {**runtime_versions(), "scikit_learn": version("scikit-learn"), "browser": browser_version},
        "thresholds": thresholds, "fresh": fresh, "clic": clic_result,
        "clic_by_source": {source: summarize([row for row in clic_rows if row["record"]["source"] == source], thresholds)
                           for source in sorted({row["record"]["source"] for row in clic_rows})},
        "inner_diffusion_comparison": inner_comparison(fresh_rows, thresholds),
        "condition_summary": condition_summary(rows),
        "failures": list(failures.values()), "failure_history": failure_history,
        "failure_counts_by_stage": dict(Counter(item["stage"] for item in failure_history)),
        "verified_exports": sum(row["condition"] != "cover" for row in rows),
        "verified_inner_messages": sum(row["condition"].startswith("diffusion_lsb_") for row in rows),
        "pilot_conditions": {"diffusion_lsb_1": 20, "diffusion_lsb_23": 20, "clean_diffusion_transport": 40},
        "samples": [{key: value for key, value in row.items() if key != "features"} for row in rows],
    }
    report["promotion"] = promotion(fresh, clic_result)
    write_json(output / "results.json", report)
    plots(report, output)
    print(json.dumps({"verified_exports": report["verified_exports"], "failures": len(failures), "promotion": report["promotion"]}), flush=True)
    return report


def publish_candidate(training, report):
    """Publish an additive candidate with the measured promotion status."""
    from .registry import RESOURCES

    model = json.loads((training / "candidate.json").read_text(encoding="utf-8"))
    model["frozen_training_artifact_sha256"] = sha256_file(training / "candidate.json")
    model["benchmark_version"] = report["schema"]
    model["held_out_metrics"] = {"fresh": report["fresh"][CANDIDATE], "clic": report["clic"][CANDIDATE],
                                 "promotion": report["promotion"]}
    write_json(RESOURCES / "course_lsb_residual.json", model)
    settings = json.loads(SETTINGS.read_text(encoding="utf-8"))
    clean = report["fresh"][CANDIDATE]["cover"]
    stego = report["fresh"][CANDIDATE]["lsb_64"]
    settings[CANDIDATE] = {
        "threshold": model["threshold"], "status": "course_reference" if report["promotion"]["passed"] else "experimental",
        "model": "course_lsb_residual.json", "features": model["features"],
        "test": {"collection": "Fresh Open Images photo holdout", "clean_flagged": clean["flagged"],
                 "clean_scored": clean["scored"], "plaintext_bytes": 64, "stego_flagged": stego["flagged"],
                 "stego_scored": stego["scored"], "promotion_checks_passed": report["promotion"]["passed"]},
    }
    write_json(SETTINGS, settings)


def deliver_artifacts(output, report):
    """Save portable metrics and compressed public sample evidence without private inputs."""
    from .registry import RESOURCES

    destination = ROOT / "experiments/results"
    name = "diffusion_lsb_residual"
    public = {key: value for key, value in report.items() if key != "samples"}
    public["samples_file"] = f"{name}_samples.jsonl.gz"
    public["deployed_candidate_sha256"] = sha256_file(RESOURCES / "course_lsb_residual.json")
    with (destination / public["samples_file"]).open("wb") as stream:
        with gzip.GzipFile(filename="", mode="wb", fileobj=stream, mtime=0) as compressed:
            for row in report["samples"]:
                compressed.write((json.dumps(row, allow_nan=False) + "\n").encode("utf-8"))
    public["samples_sha256"] = sha256_file(destination / public["samples_file"])
    write_json(destination / f"{name}.json", public)
    (destination / f"{name}_cohort.json").write_bytes((output / "frozen_cohort.json").read_bytes())
    for filename in ("lsb_residual_recall.svg", "lsb_residual_operating_points.svg", "diffusion_lsb_conditions.svg"):
        (destination / filename).write_bytes((output / filename).read_bytes())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--training-dir", type=Path, required=True)
    parser.add_argument("--test-covers", type=Path, required=True)
    parser.add_argument("--clic-covers", type=Path, action="append", required=True)
    parser.add_argument("--exclude-covers", type=Path, action="append", required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--browser-executable", required=True)
    parser.add_argument("--publish", action="store_true", help="Add the evaluated candidate to the image API")
    parser.add_argument("--workers", type=int, choices=(1, 2), default=2, help="Independent CPU diffusion workers")
    args = parser.parse_args()
    report = evaluate(args.training_dir, args.test_covers, args.clic_covers, args.exclude_covers, args.output_dir, args.browser_executable, args.workers)
    if args.publish:
        publish_candidate(args.training_dir, report)
        deliver_artifacts(args.output_dir, report)


if __name__ == "__main__":
    main()
