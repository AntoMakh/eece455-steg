"""Refit the per-frequency reliability weights used by the noise-channel decoder.

    python experiments/diffusion/fit_reliability.py --count 24 --output src/diffusion_channel/resources/llr_weights.json

Each image starts from fresh Gaussian noise, is generated with DDIM, saved as an
8-bit 32-pixel image, exported at 512 pixels, reduced back to 32 pixels, and
inverted. For each DCT frequency band u + v, a one-parameter logistic model
relates the standardized inverted coefficient to the sign of the true one.
"""

import argparse
import json
from pathlib import Path

import numpy as np

from diffusion_channel import noise_coding as coding
from diffusion_channel import noise_stego, sampler
from diffusion_channel.generation import MODEL_ID, MODEL_REVISION


def fit_slopes(true: np.ndarray, observed: np.ndarray) -> list[float]:
    frequency = coding.coefficient_frequency()
    candidates = np.linspace(0.05, 15, 600)
    slopes = []
    for band in range(2 * coding.SIZE - 1):
        selected = frequency == band
        values = observed[:, selected].ravel()
        positive = true[:, selected].ravel() > 0
        probability = 1 / (1 + np.exp(-np.outer(candidates, values)))
        loss = -np.log(np.where(positive, probability, 1 - probability) + 1e-12).mean(axis=1)
        slopes.append(round(float(candidates[loss.argmin()]), 3))
    return slopes


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--count", type=int, default=24)
    parser.add_argument("--seed", type=int, default=5000)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    model = noise_stego._pretrained_model()
    rng = np.random.default_rng(args.seed)
    true, observed = [], []
    for index in range(args.count):
        noise = rng.standard_normal((coding.CHANNELS, coding.SIZE, coding.SIZE))
        native = sampler.generate(model, noise, noise_stego.STEPS)
        reduced = noise_stego.native_image(noise_stego.export_image(native))
        estimate = coding.to_dct(sampler.invert(model, reduced, noise_stego.STEPS)).reshape(-1)
        true.append(coding.to_dct(noise).reshape(-1))
        observed.append(estimate / estimate.std())
        print(f"{index + 1}/{args.count}", flush=True)
    true, observed = np.asarray(true), np.asarray(observed)
    sign_accuracy = float(np.mean((true > 0) == (observed > 0)))
    args.output.write_text(json.dumps({
        "model_id": MODEL_ID,
        "revision": MODEL_REVISION,
        "steps": noise_stego.STEPS,
        "description": (
            "Per-frequency (u+v) logistic slope relating the standardized DDIM-inverted DCT coefficient "
            "to the sign of the true starting-noise coefficient. Fitted by "
            f"experiments/diffusion/fit_reliability.py on {args.count} generated images after uint8 PNG "
            "and 512-pixel round trips."
        ),
        "sign_accuracy": round(sign_accuracy, 4),
        "weights": fit_slopes(true, observed),
    }, indent=1) + "\n")
    print(json.dumps({"output": str(args.output), "sign_accuracy": round(sign_accuracy, 4)}))


if __name__ == "__main__":
    main()
