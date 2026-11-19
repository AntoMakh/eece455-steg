"""Generate a fixed, source-grouped sample of Lackrypt diffusion carriers."""

import argparse
import csv
import json
from pathlib import Path

from diffusion_channel import GenerationConfig, generate_png


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    rows, provenance = [], []
    for seed in range(12):
        png, metadata = generate_png(seed, GenerationConfig(steps=10))
        name = f"{seed:04d}.png"
        (args.output / name).write_bytes(png)
        rows.append((name, f"diffusion-ddpm-cifar10-32-seed-{seed}"))
        provenance.append(metadata)
        print(f"Generated diffusion seed {seed}.", flush=True)
    (args.output / "generation.json").write_text(json.dumps(provenance, indent=2) + "\n", encoding="utf-8")
    with (args.output / "covers.csv").open("x", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["path", "source_group_id"])
        writer.writerows(rows)


if __name__ == "__main__":
    main()
