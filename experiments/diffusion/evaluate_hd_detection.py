"""Can HD diffusion stego photos be told apart from clean ones? Measure it.

    LACKRYPT_HD_MODEL_PATH=... python experiments/diffusion/evaluate_hd_detection.py --images 10 --output results.json

For every subject this generates ``--images`` clean photos (colour-balanced noise, exactly
``hd_stego.generate_clean``) and the same number of stego photos (random keys, messages of
20, 80 and 200 bytes in turn, exactly ``hd_stego.hide_message`` without retries). Each
photo is inverted the way ``hd_stego.detect`` does it. The script then reports:

1. The keyed check: the right key must find the message, and a wrong key or a clean photo must not.
2. The keyless statistics ``detect`` shows (noise spread, positive-sign fraction, kurtosis,
   neighbour correlation): their means per class and how well each one separates the classes
   (ROC AUC, where 0.5 is chance). A logistic regression on all four is cross-validated too.
3. The verdicts of Antonio's pixel-domain analyzers (``image_analysis.analyze_image``)
   for clean versus stego photos.

PNG files of every photo are written next to the JSON so the demo can reuse them.
"""

import argparse
import json
import os
from pathlib import Path
import time

import numpy as np
from PIL import Image

from diffusion_channel import hd_stego as hd
from diffusion_channel import sampler
from common.errors import AuthenticationFailure, CorruptPacket

STATISTICS = ("noise_std", "carrier_positive_fraction", "carrier_kurtosis", "neighbor_correlation")
MESSAGE_SIZES = (20, 80, 200)


def auc(clean, stego):
    """Probability that a random stego value exceeds a random clean value (ties count half)."""
    clean, stego = np.asarray(clean, float), np.asarray(stego, float)
    greater = (stego[:, None] > clean[None, :]).mean()
    ties = (stego[:, None] == clean[None, :]).mean()
    return float(greater + 0.5 * ties)


def opens(noise, key, subject):
    try:
        hd.open_noise(noise, key, subject)
        return True
    except (AuthenticationFailure, CorruptPacket):
        return False


def analyzer_verdicts(image):
    from image_analysis import analyze_image

    details = analyze_image(image).to_dict()["details"]
    verdicts = {"learned": details["learned"]["decision"] if details["learned"]["available"] else "unavailable"}
    for name, report in details.get("detectors", {}).items():
        verdicts[name] = report["decision"]
    return verdicts


def run_subject(subject, images, folder, seed):
    from diffusion_channel.hd_backend import load_model

    model = load_model(subject)
    records = []
    for index in range(images):
        for label in ("clean", "stego"):
            rng = np.random.default_rng(seed + 2 * index + (label == "stego"))
            key = os.urandom(hd.KEY_BYTES)
            started = time.perf_counter()
            if label == "clean":
                message = None
                noise = hd.starting_noise(rng)
            else:
                size = MESSAGE_SIZES[index % len(MESSAGE_SIZES)]
                message = bytes(rng.integers(32, 127, size).astype(np.uint8))
                noise = hd.frame_to_noise(hd.seal(message, key, subject), key, rng)
            image = sampler.generate(model, noise, hd.STEPS)
            estimate = sampler.invert(model, image, hd.STEPS)
            record = {
                "subject": subject, "label": label, "index": index,
                "message_bytes": None if message is None else len(message),
                "statistics": hd._hd_statistics(estimate),
                "right_key_opens": opens(estimate, key, subject) if message is not None else None,
                "wrong_key_opens": opens(estimate, os.urandom(hd.KEY_BYTES), subject),
                "analyzers": analyzer_verdicts(image),
                "seconds": round(time.perf_counter() - started, 1),
            }
            name = f"{subject}_{label}_{index:02d}.png"
            Image.fromarray(image).save(folder / name)
            if message is not None:
                record["key"] = hd.format_key(subject, key)
            record["file"] = name
            records.append(record)
            print(json.dumps({k: record[k] for k in ("subject", "label", "index", "right_key_opens", "wrong_key_opens", "seconds")}), flush=True)
    return records


def summarize(records):
    summary = {}
    for subject in sorted({r["subject"] for r in records}) + ["all"]:
        rows = [r for r in records if subject in ("all", r["subject"])]
        clean = [r for r in rows if r["label"] == "clean"]
        stego = [r for r in rows if r["label"] == "stego"]
        if not clean or not stego:
            continue
        entry = {"clean": len(clean), "stego": len(stego),
                 "right_key_found": sum(bool(r["right_key_opens"]) for r in stego),
                 "wrong_key_false_positives": sum(r["wrong_key_opens"] for r in rows), "statistics": {}}
        for name in STATISTICS:
            c = [r["statistics"][name] for r in clean]
            s = [r["statistics"][name] for r in stego]
            entry["statistics"][name] = {"clean_mean": round(float(np.mean(c)), 4), "clean_std": round(float(np.std(c)), 4),
                                         "stego_mean": round(float(np.mean(s)), 4), "stego_std": round(float(np.std(s)), 4),
                                         "auc": round(auc(c, s), 3)}
        try:
            from sklearn.linear_model import LogisticRegression
            from sklearn.model_selection import cross_val_predict, StratifiedKFold
            from sklearn.metrics import roc_auc_score
            from sklearn.pipeline import make_pipeline
            from sklearn.preprocessing import StandardScaler

            features = np.array([[r["statistics"][n] for n in STATISTICS] for r in clean + stego])
            labels = np.array([0] * len(clean) + [1] * len(stego))
            folds = StratifiedKFold(n_splits=min(5, len(clean)), shuffle=True, random_state=0)
            scores = cross_val_predict(make_pipeline(StandardScaler(), LogisticRegression()), features, labels,
                                       cv=folds, method="predict_proba")[:, 1]
            entry["combined_logistic_auc_cv"] = round(float(roc_auc_score(labels, scores)), 3)
        except ImportError:
            entry["combined_logistic_auc_cv"] = None
        analyzers = sorted({name for r in rows for name in r["analyzers"]})
        entry["analyzers_flagging"] = {
            name: {"clean": sum(r["analyzers"].get(name) == "suspicious" for r in clean),
                   "stego": sum(r["analyzers"].get(name) == "suspicious" for r in stego)} for name in analyzers}
        summary[subject] = entry
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--subjects", nargs="+", default=list(hd.SUBJECTS), choices=hd.SUBJECTS)
    parser.add_argument("--images", type=int, default=10, help="photos per class per subject")
    parser.add_argument("--seed", type=int, default=20261130)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    folder = args.output.with_suffix("")
    folder.mkdir(parents=True, exist_ok=True)
    records = []
    for subject in args.subjects:
        records += run_subject(subject, args.images, folder, args.seed)
        args.output.write_text(json.dumps({"records": records, "summary": summarize(records)}, indent=1))
    summary = summarize(records)
    args.output.write_text(json.dumps({"steps": hd.STEPS, "images_per_class": args.images, "records": records,
                                       "summary": summary}, indent=1))
    print(json.dumps(summary, indent=1))


if __name__ == "__main__":
    main()
