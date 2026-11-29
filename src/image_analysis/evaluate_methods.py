"""Evaluate image detectors on verified Lackrypt LSB and Fourier exports."""

import argparse
import base64
from collections import Counter, defaultdict
from dataclasses import dataclass, field
import json
from pathlib import Path
import runpy
import tempfile
from typing import Callable

import numpy as np
from sklearn.metrics import roc_auc_score

from common.errors import UnsupportedInput
from common.manifest import ManifestRecord, read_manifest, sha256_bytes, sha256_file, validate_records, write_manifest
from image_stego.crypto import MIN_PACKET_SIZE
from image_stego.errors import ReliabilityError
from image_stego.fourier import BLOCK, REPETITIONS, fourier_capacity
from image_stego.framing import FRAME_HEADER_SIZE

from .benchmark_lsb import PAYLOAD_BYTES, _cover_rows, _load_cover, _read_covers, _validation_threshold
from .benchmark_sender import (
    GCM_TAG_BYTES, HEADER_BYTES, REGIONAL_MODEL, RESULTS, ROOT,
    _browser_cover, _browser_export, _fingerprint, _opaque_png_rgb, _sender_page, benchmark_message,
)
from .evaluate_lsb import _cohorts
from .evaluate_sender_models import _write_json, fit_linear
from .local_lsb import DISTANT_REFERENCE_END, distant_reference_contrast, extract_local_features
from .method_features import fourier_measurements, lsb_measurements
from .features import FOURIER_RESIDUAL_FEATURES, extract_fourier_residuals

FOURIER_SIZES = (16, 32, 64, 128)
MODEL_DESCRIPTIONS = {
    "fourier_logistic": "Lackrypt Fourier Sender frequency and image residual features",
    "lsb_sender": "Lackrypt RGB LSB Sender regional features",
    "lsb_sender_chi2": "Lackrypt RGB LSB Sender regional and Pearson pair-balance features",
    "lsb_sender_rs": "Lackrypt RGB LSB Sender regional and RS features",
}
FROZEN_LSB = {
    "lsb_regional_frozen": REGIONAL_MODEL,
    "lsb_sender_prior": RESULTS / "lsb_sender_regional.json",
    "lsb_sender_distant_prior": RESULTS / "lsb_sender_regional_distant.json",
}


@dataclass(frozen=True)
class ExportAdapter:
    sizes: tuple[int, ...]
    capacity: Callable
    export: Callable
    footprint: Callable


@dataclass
class VerifiedExport:
    png: bytes = field(repr=False)
    recovery_key: str = field(repr=False)
    timings: dict


def _diffusion_lsb_export(sender, cover, encoded, message):
    import time
    from diffusion_channel import lsb_pipeline, noise_stego
    from image_stego import generate_key

    started = time.perf_counter()
    rgb = _opaque_png_rgb(base64.b64decode(encoded), _load_cover(cover).shape)
    seed = sha256_bytes(f"diffusion-lsb:{cover.source_group_id}:{len(message)}".encode())
    key = generate_key()
    generated = lsb_pipeline.hide_message(rgb, message.encode("utf-8"), key,
                                         rng=np.random.default_rng(int(seed[:16], 16)))
    generation_seconds = time.perf_counter() - started
    png = noise_stego.encode_png(generated.image)
    decoded = _opaque_png_rgb(png, rgb.shape)
    if not np.array_equal(lsb_pipeline.extract_native(decoded), generated.native):
        raise ReliabilityError("The diffusion native image changed during PNG export.")
    recovery_started = time.perf_counter()
    if lsb_pipeline.reveal_message(decoded, key) != message.encode("utf-8"):
        raise ReliabilityError("The diffusion message failed exact PNG recovery.")
    return VerifiedExport(png, key.hex(), {
        "generation_seconds": generation_seconds, "recovery_seconds": time.perf_counter() - recovery_started,
        "generation_attempts": generated.metadata["diffusion_layer"]["attempts"],
        "native_sha256": sha256_bytes(generated.native.tobytes()), "inner_message_verified": True,
    })


def _lsb_export(sender, cover, encoded, message):
    page, browser_error, _ = sender
    return _browser_export(page, cover, browser_error, message)


def _fourier_export(sender, cover, encoded, message):
    # These are the production handlers that back the Sender and Receiver.
    _, _, server = sender
    result = server["hide_image"]({"image": encoded, "message": message})
    recovered = server["recover_image"]({"image": result["image"], "key": result["key"]})
    if recovered["message"] != message:
        raise ValueError(f"{cover.path}: Fourier export failed exact recovery.")
    return base64.b64decode(result["image"], validate=True)


def _fourier_slots(shape):
    height, width = shape[:2]
    return (height // BLOCK) * (width // BLOCK)


ADAPTERS = {
    "lsb": ExportAdapter(
        PAYLOAD_BYTES, lambda rgb: rgb.size // 8 - HEADER_BYTES - GCM_TAG_BYTES, _lsb_export,
        lambda shape, size: (8 * (size + HEADER_BYTES + GCM_TAG_BYTES), shape[0] * shape[1] * 3),
    ),
    "fourier": ExportAdapter(
        FOURIER_SIZES, lambda rgb: fourier_capacity(rgb) - MIN_PACKET_SIZE, _fourier_export,
        lambda shape, size: (8 * (size + MIN_PACKET_SIZE + FRAME_HEADER_SIZE) * REPETITIONS, _fourier_slots(shape)),
    ),
}


def _diffusion_lsb_capacity(rgb):
    from diffusion_channel.lsb_pipeline import MAX_MESSAGE_BYTES, PAYLOAD_BYTES
    from image_stego import lsb_capacity
    return MAX_MESSAGE_BYTES if lsb_capacity(rgb) >= PAYLOAD_BYTES else 0


# Opt in explicitly: historical LSB/Fourier runs keep their original conditions.
OPTIONAL_ADAPTERS = {
    "diffusion_lsb": ExportAdapter(
        (1, 16, 23), _diffusion_lsb_capacity, _diffusion_lsb_export,
        lambda shape, size: (8 * (FRAME_HEADER_SIZE + 4 + 32 * 32 * 3), int(np.prod(shape))),
    ),
}


@dataclass
class Sample:
    record: ManifestRecord
    size: int
    scores: dict
    features: dict
    histogram: np.ndarray | None


def _measure(rgb):
    classical = lsb_measurements(rgb)
    scores = {name: value for name, (value, _) in classical.items()}
    features = extract_local_features(rgb)
    features["lsb_chi2"] = scores["lsb_chi2"] if scores["lsb_chi2"] is not None else 0.
    features["lsb_rs"] = scores["lsb_rs"] if scores["lsb_rs"] is not None else 0.
    if rgb.size // 3 >= DISTANT_REFERENCE_END:
        features["8192.distant_reference_contrast"] = distant_reference_contrast(rgb)
    fourier = fourier_measurements(rgb)
    scores["fourier_grid"] = None
    histogram = None
    if fourier is not None:
        scores["fourier_grid"], frequency, lattice = fourier
        features.update(frequency)
        features.update(extract_fourier_residuals(rgb))
        histogram = np.histogram(lattice[:768], bins=32, range=(0, 1))[0]
    return scores, features, histogram


def _save_sample(stage, cover, split, method, size, png, shape, source, parent=None):
    digest = sha256_bytes(png)
    identifier = sha256_bytes(f"{cover.source_group_id}:{cover.pixel_sha256}:{method}:{size}".encode())
    path = f"images/{identifier}.png"
    (stage / path).write_bytes(png)
    rgb = _opaque_png_rgb(png, shape)
    bits, slots = ADAPTERS[method].footprint(shape, size) if size else (0, rgb.size)
    record = ManifestRecord(
        identifier, cover.source_group_id, "image", path, digest, "stego" if size else "cover", method, split,
        payload_bits_net=8 * size, payload_bits_total=bits, carrier_units=slots,
        parent_sample_id=parent, generator=f"lackrypt-sender.{method}", source=source,
        history=["sender_normalized_cover", "png_export", "reopened_and_verified"] if size else ["sender_normalized_cover"],
    )
    return Sample(record, size, *_measure(rgb))


def _run_split(page, browser_error, server, covers, split, stage, sources, failures):
    sender = page, browser_error, server
    samples = []
    for index, cover in enumerate(covers, start=1):
        original = _load_cover(cover)
        shape = original.shape
        png = _browser_cover(page, cover, browser_error)
        clean = _save_sample(stage, cover, split, "none", 0, png, shape, sources[cover.source_group_id])
        samples.append(clean)
        if split != "val":
            normalized = _opaque_png_rgb(png, shape)
            encoded = base64.b64encode(png).decode("ascii")
            for method, adapter in ADAPTERS.items():
                capacity = adapter.capacity(normalized)
                for size in adapter.sizes:
                    condition = (split, method, size)
                    if size > capacity:
                        failures[condition]["capacity"] += 1
                        continue
                    message = benchmark_message(cover, size)
                    try:
                        stego = adapter.export(sender, cover, encoded, message)
                        if isinstance(stego, VerifiedExport):
                            stego = stego.png
                    except ReliabilityError:
                        failures[condition]["embedding"] += 1
                        continue
                    samples.append(_save_sample(
                        stage, cover, split, method, size, stego, shape, sources[cover.source_group_id],
                        clean.record.sample_id,
                    ))
        if index % 25 == 0 or index == len(covers):
            print(f"{split}: processed {index}/{len(covers)} cover groups.", flush=True)
    return samples


def _fit(samples):
    lsb_names = [name for name in samples[0].features if name.split(".")[0].isdigit()
                 and name != "8192.distant_reference_contrast"]
    fft_names = [name for name in next(row.features for row in samples if "fft.256.blue_alignment" in row.features)
                 if name.startswith("fft.") or name in FOURIER_RESIDUAL_FEATURES]
    specs = {
        "fourier_logistic": ("fourier", fft_names),
        "lsb_sender": ("lsb", lsb_names),
        "lsb_sender_chi2": ("lsb", [*lsb_names, "lsb_chi2"]),
        "lsb_sender_rs": ("lsb", [*lsb_names, "lsb_rs"]),
    }
    models = {}
    for name, (family, names) in specs.items():
        positive = [s for s in samples if s.record.embedding_family == family
                    and (family != "fourier" or s.size <= 32) and all(key in s.features for key in names)]
        parents = {sample.record.parent_sample_id for sample in positive}
        negative = [s for s in samples if s.record.sample_id in parents]
        if not positive or not negative:
            raise ValueError(f"No matched training pairs for {name}.")
        weights = [2 if family == "lsb" and sample.size == 64 else 1 for sample in positive]
        models[name] = fit_linear(
            np.asarray([[sample.features[key] for key in names] for sample in negative + positive]),
            [False] * len(negative) + [True] * len(positive),
            [sum(weights) / len(negative)] * len(negative) + weights,
            names, MODEL_DESCRIPTIONS[name],
        )
    return models


def _score_models(samples, models):
    for sample in samples:
        for name, model in models.items():
            keys = model["features"]
            if not all(key in sample.features for key in keys):
                sample.scores[name] = None
                continue
            vector = np.array([sample.features[key] for key in keys])
            normalized = (vector - model["mean"]) / model["scale"]
            sample.scores[name] = float(np.dot(normalized, model["weights"]) + model["intercept"])


def _condition(values, clean, threshold):
    observed = [value for value in values if value is not None]
    hits = sum(value >= threshold for value in observed)
    return {
        "total": len(values), "scored": len(observed), "flags": hits,
        "flag_rate": hits / len(observed) if observed else None,
        "roc_auc_vs_clean": float(roc_auc_score([0] * len(clean) + [1] * len(observed), clean + observed))
        if clean and observed else None,
    }


def _metrics(samples, threshold, name):
    clean = [s.scores[name] for s in samples if not s.size]
    available = [v for v in clean if v is not None]
    sources = sorted({s.record.source for s in samples})
    return {
        "clean": _condition(clean, [], threshold),
        "clean_by_source": {
            source: _condition([s.scores[name] for s in samples if not s.size and s.record.source == source], [], threshold)
            for source in sources
        },
        "by_method": {
            method: {
                str(size): _condition(
                    [s.scores[name] for s in samples if s.record.embedding_family == method and s.size == size],
                    available, threshold,
                )
                for size in adapter.sizes
            }
            for method, adapter in ADAPTERS.items()
        },
    }


def _plot(stage, test):
    from matplotlib.figure import Figure

    figure = Figure(figsize=(8, 4))
    ax = figure.subplots()
    # Aggregate matched clean/stego pairs rather than unrelated clean covers.
    stego = [s for s in test if s.record.embedding_family == "fourier" and s.size == 32 and s.histogram is not None]
    if not stego:
        raise ValueError("A Fourier clustering plot needs at least one verified 32-byte test carrier.")
    parents = {sample.record.parent_sample_id for sample in stego}
    clean = [s for s in test if s.record.sample_id in parents]
    for values, label in ((clean, "Matched covers"), (stego, "32-byte Fourier exports")):
        counts = np.sum([s.histogram for s in values], axis=0)
        ax.stairs(counts / counts.sum(), np.linspace(0, 1, 33), label=label)
    ax.set(xlabel="Position within the frequency grid (centers at 0 and 1)",
           ylabel="Fraction of blocks", title="Blue-channel coefficient clustering after the frame prefix")
    ax.legend()
    figure.tight_layout()
    figure.savefig(stage / "fourier_grid.svg")


def lab_examples(study):
    """Find real matched examples to demonstrate each detector's decisions."""
    report = json.loads((study / "results.json").read_text(encoding="utf-8"))
    records = {record.sample_id: record for record in read_manifest(study / "manifest.jsonl")}
    scored = [json.loads(row) for row in (study / "scores.jsonl").read_text(encoding="utf-8").splitlines()]
    selections = {}
    for detector, method, size in (("lsb_regional_frozen", "lsb", 64), ("fourier_grid", "fourier", 32)):
        cutoff = report["detectors"][detector]["threshold"]
        cases = {}
        for item in scored:
            score = item["scores"][detector]
            record = records[item["id"]]
            if record.split != "test" or score is None:
                continue
            if record.label == "cover":
                case = "false_alarm" if score >= cutoff else "clean"
            elif record.embedding_family == method and record.payload_bits_net == size * 8:
                case = "detection" if score >= cutoff else "miss"
            else:
                continue
            example = {"path": record.path, "source_group_id": record.source_group_id,
                       "plaintext_bytes": record.payload_bits_net // 8, "score": score, "threshold": cutoff}
            if record.parent_sample_id:
                example["cover_path"] = records[record.parent_sample_id].path
            cases.setdefault(case, example)
        selections[detector] = cases
    return selections


def evaluate(development, test_csv, calibrations, exclusions, output, browser_executable=None):
    if output.exists() or output.is_symlink():
        raise ValueError(f"{output}: choose a new output directory.")
    cohorts = _cohorts(development, test_csv, exclusions, calibrations)
    manifests = (development, *calibrations, test_csv)
    parents = Counter(path.parent.name for path in manifests)
    sources = {}
    for path in manifests:
        name = path.parent.name
        source = f"{name}/{path.stem}" if name and parents[name] > 1 else name or path.stem
        sources.update({group: source for _, group in _cover_rows(path)})
    source_hashes = {name: _fingerprint(covers) for name, covers in cohorts.items()}
    server_path = ROOT / "web" / "server.py"
    sender_path = ROOT / "web" / "index.html"
    hashes = {path.name: sha256_file(path) for path in (sender_path, server_path)}
    server = runpy.run_path(str(server_path))
    failures = defaultdict(Counter)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".image-methods-", dir=output.parent) as temp:
        stage = Path(temp) / "run"
        (stage / "images").mkdir(parents=True)
        with _sender_page(Path(temp) / "accounts.sqlite3", browser_executable) as (page, error, browser_version):
            train = _run_split(page, error, server, cohorts["train"], "train", stage, sources, failures)
            fitted = _fit(train)
            models = {**{name: json.loads(path.read_text(encoding="utf-8")) for name, path in FROZEN_LSB.items()}, **fitted}
            validation = _run_split(page, error, server, cohorts["val"], "val", stage, sources, failures)
            _score_models(validation, models)
            clean = {name: [s.scores[name] for s in validation if s.scores[name] is not None]
                     for name in validation[0].scores}
            cutoffs = {name: _validation_threshold(scores) for name, scores in clean.items() if scores}
            test = _run_split(page, error, server, cohorts["test"], "test", stage, sources, failures)
            _score_models(test, models)
        if hashes != {path.name: sha256_file(path) for path in (sender_path, server_path)}:
            raise ValueError("The Sender changed during evaluation.")
        records = [s.record for s in train + validation + test]
        problems = validate_records(records, stage)
        if problems:
            raise ValueError(problems[0])
        write_manifest(records, stage / "manifest.jsonl")
        results = {
            name: {"threshold": threshold, "validation": _metrics(validation, threshold, name),
                   "test": _metrics(test, threshold, name)}
            for name, threshold in cutoffs.items()
        }
        for name, model in fitted.items():
            _write_json(stage / f"{name}.json", {
                **model, "threshold": cutoffs[name], "held_out_metrics": results[name]["test"],
            })
        report = {
            "schema": "image-analysis.sender-methods.v1", "browser_version": browser_version,
            "input_fingerprints": source_hashes, "sender_sha256": hashes,
            "covers_by_split": {name: len(covers) for name, covers in cohorts.items()},
            "verified_exports": {scope: sum(bool(s.size) for s in rows)
                                 for scope, rows in (("train", train), ("test", test))},
            "failure_counts": [
                {"split": split, "method": method, "plaintext_bytes": size,
                 "capacity": failures[split, method, size]["capacity"],
                 "embedding": failures[split, method, size]["embedding"]}
                for split in ("train", "test") for method, adapter in ADAPTERS.items() for size in adapter.sizes
            ],
            "detectors": results,
        }
        _write_json(stage / "results.json", report)
        with (stage / "scores.jsonl").open("w", encoding="utf-8") as stream:
            for sample in validation + test:
                stream.write(json.dumps({"id": sample.record.sample_id, "scores": sample.scores}, allow_nan=False) + "\n")
        _plot(stage, test)
        _write_json(stage / "lab_examples.json", lab_examples(stage))
        if output.exists() or output.is_symlink():
            raise ValueError(f"{output}: the output directory appeared during evaluation.")
        stage.rename(output)
    return report


def evaluate_transfer(frozen_run, test_csv, output, browser_executable=None):
    """Apply a prior run's cutoffs and models to a new carrier collection."""
    if output.exists() or output.is_symlink():
        raise ValueError(f"{output}: choose a new output directory.")
    reference = json.loads((frozen_run / "results.json").read_text(encoding="utf-8"))
    calibration = {name: result["threshold"] for name, result in reference["detectors"].items()}
    model_files = {**FROZEN_LSB, **{name: frozen_run / f"{name}.json" for name in MODEL_DESCRIPTIONS}}
    models = {name: json.loads(path.read_text(encoding="utf-8")) for name, path in model_files.items()}
    covers, _ = _read_covers(test_csv)
    if not covers:
        raise ValueError("Supply at least one transfer cover.")
    previous_groups = {
        json.loads(row)["source_group_id"]
        for row in (frozen_run / "manifest.jsonl").read_text(encoding="utf-8").splitlines()
    }
    if previous_groups.intersection(cover.source_group_id for cover in covers):
        raise ValueError("Transfer covers share a source group with the benchmark.")
    sources = {cover.source_group_id: test_csv.parent.name for cover in covers}
    server = runpy.run_path(str(ROOT / "web" / "server.py"))
    failures = defaultdict(Counter)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".image-transfer-", dir=output.parent) as temp:
        stage = Path(temp) / "run"
        (stage / "images").mkdir(parents=True)
        with _sender_page(Path(temp) / "accounts.sqlite3", browser_executable) as (page, error, browser_version):
            test = _run_split(page, error, server, covers, "test", stage, sources, failures)
            _score_models(test, models)
        records = [s.record for s in test]
        problems = validate_records(records, stage)
        if problems:
            raise ValueError(problems[0])
        write_manifest(records, stage / "manifest.jsonl")
        report = {
            "schema": "image-analysis.sender-carrier-transfer.v1",
            "reference_report_sha256": sha256_file(frozen_run / "results.json"),
            "input_fingerprint": _fingerprint(covers),
            "covers": len(covers), "verified_exports": sum(bool(s.size) for s in test),
            "browser_version": browser_version,
            "failure_counts": [
                {"method": method, "plaintext_bytes": size, **counts}
                for (_, method, size), counts in failures.items() if counts
            ],
            "detectors": {
                name: {"threshold": cutoff, "test": _metrics(test, cutoff, name)}
                for name, cutoff in calibration.items()
            },
        }
        _write_json(stage / "results.json", report)
        if output.exists() or output.is_symlink():
            raise ValueError(f"{output}: the output directory appeared during evaluation.")
        stage.rename(output)
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--development-covers", type=Path)
    group.add_argument("--frozen-run", type=Path, help="Prior study with models and cutoffs to apply to new carriers.")
    parser.add_argument("--calibration-covers", type=Path, action="append", default=[])
    parser.add_argument("--exclude-covers", type=Path, action="append", default=[])
    parser.add_argument("--test-covers", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--browser-executable")
    args = parser.parse_args(argv)
    try:
        if args.frozen_run:
            if args.calibration_covers or args.exclude_covers:
                parser.error("Use development covers to supply calibration or exclusion CSVs.")
            evaluate_transfer(args.frozen_run, args.test_covers, args.output_dir, args.browser_executable)
        else:
            evaluate(args.development_covers, args.test_covers, args.calibration_covers, args.exclude_covers,
                     args.output_dir, args.browser_executable)
    except (OSError, ValueError, UnsupportedInput) as error:
        parser.error(str(error))
    print(f"Results: {args.output_dir / 'results.json'}")


if __name__ == "__main__":
    main()
