"""Check blind image detectors on clean, noise-only, Fourier, and layered exports."""

import argparse
import hashlib
from importlib.metadata import version
import json
from pathlib import Path

import numpy as np
from sklearn.metrics import roc_auc_score

from common.errors import AuthenticationFailure, CorruptPacket
from diffusion_channel import noise_stego
from diffusion_channel.backend import MODEL_ID, MODEL_REVISION, runtime_versions
from diffusion_channel.layered import LayeredHidingFailed, hide_layered, open_image
from diffusion_channel.noise_coding import SIZE
from image_analysis.detector import analyze_image, read_image
from image_stego import decrypt_packet, encrypt_packet, generate_key, hide_fourier, recover_fourier
from image_stego.errors import StegoError

GROUPS = ("clean_diffusion", "diffusion_noise", "fourier_on_diffusion", "layered")


def blue_only_block_fraction(rgb):
    """Fraction of native-pixel blocks with blue variation and flat red and green."""
    side = noise_stego.EXPORT_SIZE
    factor = side // SIZE
    blocks = rgb.reshape(SIZE, factor, SIZE, factor, 3)
    ranges = np.ptp(blocks, axis=(1, 3))
    return float(np.mean((ranges[:, :, 2] > 0) & np.all(ranges[:, :, :2] == 0, axis=2)))


def inspect_export(image):
    png = noise_stego.encode_png(image)
    rgba, source = read_image(png)
    detectors = analyze_image(rgba, source_format=source).details["detectors"]
    return rgba[:, :, :3], {
        "png_sha256": hashlib.sha256(png).hexdigest(),
        "blue_only_block_fraction": blue_only_block_fraction(rgba[:, :, :3]),
        "blind_detectors": {
            name: {"score": item["score"], "decision": item["decision"], "threshold": item["threshold"]}
            for name, item in detectors.items()
        },
    }


def measure_groups(samples):
    result = {}
    for name, rows in samples.items():
        detector_names = rows[0]["blind_detectors"] if rows else {}
        fractions = [row["blue_only_block_fraction"] for row in rows]
        result[name] = {
            "samples": len(rows),
            "blue_only_block_fraction_range": [min(fractions), max(fractions)] if fractions else None,
            "flags": {
                detector: sum(row["blind_detectors"][detector]["decision"] == "suspicious" for row in rows)
                for detector in detector_names
            },
        }
    return result


def evaluate(count, seed):
    rngs = {
        group: np.random.default_rng(sequence)
        for group, sequence in zip(GROUPS, np.random.SeedSequence(seed).spawn(len(GROUPS)))
    }
    samples = {name: [] for name in GROUPS}
    failures = {name: {"encoding": 0, "recovery": 0} for name in GROUPS[1:]}
    for index in range(count):
        clean = noise_stego.generate_clean(rng=rngs["clean_diffusion"])
        _, clean_row = inspect_export(clean)
        samples["clean_diffusion"].append(clean_row)
        for name in GROUPS[1:]:
            key = generate_key()
            payload_size = 16 if name == "diffusion_noise" else 32
            payload = rngs[name].bytes(payload_size)
            try:
                if name == "diffusion_noise":
                    stego = noise_stego.hide_message(payload, key, rng=rngs[name]).image
                elif name == "fourier_on_diffusion":
                    stego = hide_fourier(clean, encrypt_packet(payload, key))
                else:
                    stego = hide_layered(payload, key, rng=rngs[name]).image
            except (noise_stego.HidingFailed, LayeredHidingFailed, StegoError):
                failures[name]["encoding"] += 1
                continue

            loaded, row = inspect_export(stego)
            try:
                if name == "fourier_on_diffusion":
                    recovered = decrypt_packet(recover_fourier(loaded), key)
                else:
                    _, recovered = open_image(loaded, key)
            except (AuthenticationFailure, CorruptPacket, StegoError):
                recovered = None
            if recovered != payload:
                failures[name]["recovery"] += 1
            row["recovered_after_png_reload"] = recovered == payload
            row["plaintext_bytes"] = payload_size
            samples[name].append(row)
        print(f"Evaluated group set {index + 1}/{count}.", flush=True)

    comparisons = {}
    for negative, positive in (
        ("clean_diffusion", "diffusion_noise"),
        ("clean_diffusion", "layered"),
        ("fourier_on_diffusion", "layered"),
    ):
        neg = [row["blue_only_block_fraction"] for row in samples[negative]]
        pos = [row["blue_only_block_fraction"] for row in samples[positive]]
        if neg and pos:
            comparisons[f"{positive}_vs_{negative}"] = float(
                roc_auc_score([0] * len(neg) + [1] * len(pos), neg + pos)
            )
    return {
        "schema": "diffusion.image-detector-transfer.v1",
        "model_id": MODEL_ID, "model_revision": MODEL_REVISION,
        "runtime": {**runtime_versions(), "scikit_learn": version("scikit-learn")},
        "seed": seed, "attempted_per_group": count,
        "groups": measure_groups(samples), "failures": failures,
        "blue_only_block_fraction_auc": comparisons,
        "samples": samples,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--count", type=int, default=12)
    parser.add_argument("--seed", type=int, default=456)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    if args.count < 1:
        parser.error("--count must be positive.")
    if args.output.exists():
        parser.error("--output already exists.")
    report = evaluate(args.count, args.seed)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(report, stream, indent=2, allow_nan=False)
        stream.write("\n")


if __name__ == "__main__":
    main()
