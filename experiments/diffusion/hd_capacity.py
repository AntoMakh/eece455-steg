"""Measure how well each HD model gives its starting noise back, and fit decoder weights.

    python experiments/diffusion/hd_capacity.py collect bedroom --images 10 --output bedroom.npz
    python experiments/diffusion/hd_capacity.py fit bedroom.npz face.npz church.npz

``collect`` draws colour-balanced starting noise exactly as ``hd_stego`` does,
generates a 256 x 256 image (``STEPS`` DDIM steps), keeps it as uint8 pixels
(what a PNG preserves), inverts it, and stores the true and recovered DCT
coefficients of the carrier corner. It runs on the configured backend.

``fit`` reports sign accuracy by frequency, fits one logistic LLR slope per
frequency ``u + v`` (the weights in ``resources/hd_llr_weights.json``) on half
the images, and simulates complete frames on the other half: for each image,
random frames of every size in ``FRAME_SIZES`` are spread over a random key
layout and soft-Viterbi decoded.
"""

import argparse
import json
from pathlib import Path

import numpy as np

from diffusion_channel import hd_stego as hd
from diffusion_channel import sampler
from diffusion_channel.noise_coding import conv_encode, viterbi_decode

ROOT = Path(__file__).resolve().parents[2]
WEIGHTS = ROOT / "src" / "diffusion_channel" / "resources" / "hd_llr_weights.json"


def collect(subject: str, images: int, output: Path, seed: int):
    from diffusion_channel.hd_backend import load_model

    model = load_model(subject)
    index, _ = hd.carrier_positions()
    true, recovered, pixels = [], [], []
    for number in range(images):
        noise = hd.starting_noise(np.random.default_rng(seed + number))
        image = sampler.generate(model, noise, hd.STEPS)
        estimate = sampler.invert(model, image, hd.STEPS)
        true.append(hd.to_dct(noise).reshape(-1)[index])
        recovered.append(hd.to_dct(estimate).reshape(-1)[index])
        pixels.append(image)
        np.savez_compressed(output, subject=subject, true=np.array(true), recovered=np.array(recovered),
                            images=np.array(pixels))
        print(f"{subject}: {number + 1}/{images}", flush=True)


def _slopes(observed: np.ndarray, frequency: np.ndarray) -> np.ndarray:
    """Maximum-likelihood logistic slope per frequency; ``observed`` > 0 means a correct sign."""
    weights = np.zeros(hd.BAND)
    for f in range(1, hd.BAND):
        x = observed[:, frequency == f].ravel()
        low, high = 0.0, 20.0
        for _ in range(60):
            middle = (low + high) / 2
            gradient = np.sum(x / (1 + np.exp(np.clip(middle * x, -50, 50))))
            low, high = (middle, high) if gradient > 0 else (low, middle)
        weights[f] = (low + high) / 2
    return weights


def fit(paths: list[Path], frames_per_image: int, write: bool):
    _, frequency = hd.carrier_positions()
    table = json.loads(WEIGHTS.read_text()) if WEIGHTS.exists() else {}
    for path in paths:
        data = np.load(path)
        subject = str(data["subject"])
        recovered = data["recovered"] / data["recovered"].std(axis=1, keepdims=True)
        observed = recovered * np.sign(data["true"])
        count = len(observed)
        accuracy = {f: round(float(np.mean(observed[:, frequency == f] > 0)), 3) for f in (1, 4, 16, 32, 64, 96, 127)}
        train, test = observed[: count // 2], observed[count // 2:]
        weights = _slopes(train, frequency)
        rng = np.random.default_rng(0)
        frames = {}
        for frame_bytes in hd.FRAME_SIZES:
            failures, agreements = 0, []
            coded_length = hd.coded_bits(frame_bytes)
            owner = np.arange(hd.SLOTS) % coded_length
            for image in test * weights[frequency]:
                for _ in range(frames_per_image):
                    bits = rng.integers(0, 2, 8 * frame_bytes)
                    coded = conv_encode(bits)
                    slots = image[rng.permutation(hd.SLOTS)]
                    llr = np.bincount(owner, weights=(2.0 * coded[owner] - 1) * slots, minlength=coded_length)
                    failures += not np.array_equal(viterbi_decode(llr), bits)
                    agreements.append(float(np.mean((llr > 0) == (coded == 1))))
            frames[frame_bytes] = {"message_bytes": frame_bytes - hd.OVERHEAD_BYTES, "simulated": len(agreements),
                                   "failures": failures, "coded_bit_agreement_min": round(float(np.min(agreements)), 4)}
        report = {
            "subject": subject, "images": count, "carrier_sign_accuracy": round(float(np.mean(observed > 0)), 4),
            "accuracy_by_frequency": accuracy, "frames": frames,
        }
        print(json.dumps(report))
        all_weights = _slopes(observed, frequency)
        table[subject] = {"images": count, "steps": hd.STEPS, "weights": [round(float(w), 4) for w in all_weights]}
    if write:
        WEIGHTS.write_text(json.dumps(table, indent=1) + "\n")
        print(json.dumps({"written": str(WEIGHTS)}))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    gather = commands.add_parser("collect")
    gather.add_argument("subject", choices=hd.SUBJECTS)
    gather.add_argument("--images", type=int, default=10)
    gather.add_argument("--seed", type=int, default=9000)
    gather.add_argument("--output", type=Path, required=True)
    fitting = commands.add_parser("fit")
    fitting.add_argument("paths", type=Path, nargs="+")
    fitting.add_argument("--frames-per-image", type=int, default=6)
    fitting.add_argument("--write", action="store_true", help="update resources/hd_llr_weights.json")
    args = parser.parse_args()
    if args.command == "collect":
        collect(args.subject, args.images, args.output, args.seed)
    else:
        fit(args.paths, args.frames_per_image, args.write)


if __name__ == "__main__":
    main()
