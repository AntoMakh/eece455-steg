"""Train and test keyless noise-only diffusion detectors on separate exports."""

import argparse
import hashlib
import io
import json
from pathlib import Path

import numpy as np
from PIL import Image
from scipy.stats import binomtest
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import roc_auc_score
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from common.errors import AuthenticationFailure, CorruptPacket
from diffusion_channel import noise_stego, sampler
from diffusion_channel.backend import MODEL_ID, MODEL_REVISION, load_model, runtime_versions
from diffusion_channel.noise_coding import noise_to_frame, open_frame, to_dct
from image_analysis.benchmark_lsb import TARGET_FPR_PERCENT, _validation_threshold
from image_stego import generate_key

BASELINE = ("noise_std", "ks_statistic", "dct_positive_fraction", "neighbor_correlation", "reconstruction_psnr")
SPLITS = {"train": 30, "validation": 20, "test": 40}


def extra_features(noise):
    dct = to_dct(noise)
    signs = np.sign(dct)
    energy = dct ** 2
    return {
        "noise_kurtosis": float(np.mean(((noise - noise.mean()) / (noise.std() or 1.0)) ** 4)),
        "noise_horizontal_lag2": float(np.mean(noise[:, :, 2:] * noise[:, :, :-2])),
        "noise_vertical_lag2": float(np.mean(noise[:, 2:, :] * noise[:, :-2, :])),
        "dct_horizontal_sign_agreement": float(np.mean(signs[:, :, 1:] * signs[:, :, :-1])),
        "dct_vertical_sign_agreement": float(np.mean(signs[:, 1:, :] * signs[:, :-1, :])),
        "dct_unsigned_horizontal_correlation": float(np.mean(energy[:, :, 1:] * energy[:, :, :-1])),
        "dct_unsigned_vertical_correlation": float(np.mean(energy[:, 1:, :] * energy[:, :-1, :])),
    }


def extract(image, model):
    png = noise_stego.encode_png(image)
    with Image.open(io.BytesIO(png)) as decoded:
        native = noise_stego.native_image(np.asarray(decoded.convert("RGB"), dtype=np.uint8))
    estimated = sampler.invert(model, native, noise_stego.STEPS)
    reconstructed = sampler.generate(model, estimated, noise_stego.STEPS)
    mse = np.mean((native.astype(float) - reconstructed.astype(float)) ** 2)
    features = {
        **noise_stego.noise_statistics(estimated),
        "reconstruction_psnr": 99.0 if mse == 0 else round(float(10 * np.log10(255 ** 2 / mse)), 2),
        **extra_features(estimated),
    }
    return hashlib.sha256(png).hexdigest(), features, estimated


def generate_split(split, count, model, sequence, fingerprints):
    clean_seed, stego_seed = sequence.spawn(2)
    clean_rng = np.random.default_rng(clean_seed)
    stego_rng = np.random.default_rng(stego_seed)
    rows, rejected = [], 0

    def record(image, label, payload=None, key=None):
        digest, features, estimated = extract(image, model)
        if digest in fingerprints:
            raise ValueError("An identical PNG reached the benchmark twice.")
        fingerprints.add(digest)
        recovered = None
        if label == "stego":
            try:
                frame, _ = noise_to_frame(estimated, key)
                recovered = open_frame(frame, key) == payload
            except (AuthenticationFailure, CorruptPacket):
                recovered = False
        rows.append({"png_sha256": digest, "label": label, "features": features,
                     "plaintext_bytes": len(payload) if payload is not None else 0, "recovered": recovered})

    for index in range(count):
        record(noise_stego.generate_clean(model=model, rng=clean_rng), "clean")
        payload = stego_rng.bytes(int(stego_rng.integers(1, noise_stego.MAX_MESSAGE_BYTES + 1)))
        key = generate_key()
        try:
            result = noise_stego.hide_message(payload, key, model=model, rng=stego_rng)
        except noise_stego.HidingFailed:
            rejected += 1
        else:
            record(result.image, "stego", payload, key)
        if (index + 1) % 5 == 0 or index + 1 == count:
            print(f"{split}: {index + 1}/{count} clean/stego sets processed.", flush=True)
    return rows, rejected


def matrix(rows, names):
    return np.array([[row["features"][name] for name in names] for row in rows])


def flag_rate(flags, count):
    interval = binomtest(flags, count).proportion_ci()
    return {"flags": flags, "images": count, "rate": flags / count,
            "exact_95_percent_interval": [interval.low, interval.high]}


def evaluate(counts, seed):
    model = load_model()
    split_seeds = dict(zip(SPLITS, np.random.SeedSequence(seed).spawn(len(SPLITS))))
    fingerprints = set()
    rows, rejected = {}, {}

    def collect(split):
        rows[split], rejected[split] = generate_split(split, counts[split], model, split_seeds[split], fingerprints)
        if {row["label"] for row in rows[split]} != {"clean", "stego"}:
            raise ValueError(f"{split} needs both clean and stego images.")

    collect("train")
    collect("validation")
    validation_clean = [row for row in rows["validation"] if row["label"] == "clean"]
    labels = [row["label"] == "stego" for row in rows["train"]]
    candidates = {
        "baseline": BASELINE,
        "correlation": tuple(rows["train"][0]["features"]),
    }
    fitted = {}
    for name, features in candidates.items():
        classifier = make_pipeline(StandardScaler(), LogisticRegression(max_iter=1000, class_weight="balanced"))
        classifier.fit(matrix(rows["train"], features), labels)
        val_scores = classifier.decision_function(matrix(validation_clean, features))
        threshold = _validation_threshold(val_scores.tolist())
        fitted[name] = (classifier, threshold, features, flag_rate(int(sum(val_scores >= threshold)), len(val_scores)))
    print("Frozen validation cutoffs. Starting the held-out test run.", flush=True)
    collect("test")
    test_labels = np.array([row["label"] == "stego" for row in rows["test"]])
    results = {}
    for name, (classifier, threshold, features, validation) in fitted.items():
        scores = classifier.decision_function(matrix(rows["test"], features))
        flags = scores >= threshold
        for row, score in zip(rows["test"], scores):
            row.setdefault("scores", {})[name] = float(score)
        results[name] = {
            "features": list(features), "threshold": threshold,
            "validation_clean": validation,
            "test_clean": flag_rate(int(sum(flags & ~test_labels)), int(sum(~test_labels))),
            "test_stego": flag_rate(int(sum(flags & test_labels)), int(sum(test_labels))),
            "test_auc": float(roc_auc_score(test_labels, scores)),
        }
    return {
        "schema": "diffusion.blind-noise-benchmark.v1",
        "model_id": MODEL_ID, "model_revision": MODEL_REVISION, "steps": noise_stego.STEPS,
        "runtime": runtime_versions(), "seed": seed,
        "validation_target_false_positive_rate": TARGET_FPR_PERCENT / 100,
        "attempted_per_class": counts, "sender_failures": rejected,
        "models": results, "samples": rows,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=458)
    for split, count in SPLITS.items():
        parser.add_argument(f"--{split}", type=int, default=count)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    counts = {split: getattr(args, split) for split in SPLITS}
    if min(counts.values()) < 1:
        parser.error("Each split size must be positive.")
    if args.output.exists():
        parser.error("--output already exists.")
    report = evaluate(counts, args.seed)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(report, stream, indent=2, allow_nan=False)
        stream.write("\n")


if __name__ == "__main__":
    main()
