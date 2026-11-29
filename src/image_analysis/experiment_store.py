"""Atomic checkpoints for verified PNG experiments and private recovery inputs."""

from dataclasses import asdict
import json
import os
from pathlib import Path

import numpy as np

from common.manifest import ManifestRecord, sha256_bytes, sha256_file, write_manifest

from .benchmark_sender import ROOT, _opaque_png_rgb
from .detector import ImageAnalysisConfig, inspect_formats, score_model
from .features import extract_features
from .registry import SETTINGS, _lsb, inspect_detectors


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    os.replace(temporary, path)


class ExperimentStore:
    def __init__(self, directory, config):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.private = ROOT / "data/private" / ("hybrid-" + sha256_bytes(str(self.directory.resolve()).encode())[:16])
        self.private.mkdir(parents=True, exist_ok=True)
        config_path = self.directory / "config.json"
        if config_path.exists():
            if json.loads(config_path.read_text(encoding="utf-8")) != config:
                raise ValueError("Run configuration changed. Choose a new output directory.")
        else:
            write_json(config_path, config)
        self.settings = self.directory / "frozen_detectors.json"
        if not self.settings.exists():
            self.settings.write_bytes(SETTINGS.read_bytes())
        if sha256_file(self.settings) != config["detector_settings_sha256"]:
            raise ValueError("Frozen detector settings changed.")

    def identifier(self, group, condition):
        return sha256_bytes(f"{group}\0{condition}".encode())

    def read(self, group, condition):
        identifier = self.identifier(group, condition)
        path = self.directory / "records" / f"{identifier}.json"
        if not path.exists():
            return None
        row = json.loads(path.read_text(encoding="utf-8"))
        image = self.directory / row["record"]["path"]
        if sha256_file(image) != row["record"]["sha256"] or not row["recovery_verified"]:
            raise ValueError(f"Invalid cached sample {identifier}.")
        return row

    def save(self, cover, source, condition, size, method, png, original, elapsed,
             recovery=None, split="test", timings=None):
        rgb = _opaque_png_rgb(png, original.shape)
        identifier = self.identifier(cover.source_group_id, condition)
        path = self.directory / "images" / f"{identifier}.png"
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".tmp")
        temporary.write_bytes(png)
        os.replace(temporary, path)
        if recovery is not None:
            write_json(self.private / f"{identifier}.private.json", recovery)
        _, features = _lsb(rgb, {})
        results = inspect_detectors(rgb, np.ones(rgb.shape[:2], dtype=bool), "PNG", score_model,
                                    ImageAnalysisConfig, extract_features(rgb), self.settings)
        bits = 0 if method == "none" else (size + 37) * 8 if method == "lsb" else 24672
        parent = self.identifier(cover.source_group_id, "cover") if method != "none" else None
        record = ManifestRecord(
            identifier, cover.source_group_id, "image", str(path.relative_to(self.directory).as_posix()),
            sha256_bytes(png), "cover" if method == "none" else "stego", method, split,
            payload_bits_net=size * 8, payload_bits_total=bits, carrier_units=rgb.size,
            changed_units=int(np.count_nonzero(rgb != original)), parent_sample_id=parent,
            generator=f"lackrypt-sender.{method}", source=source,
            seed_group=cover.source_group_id if method.startswith("diffusion") else None,
            history=["png_export", "reopened_and_verified"], slices=[condition],
        )
        row = {
            "record": asdict(record), "condition": condition, "plaintext_bytes": size,
            "features": features["residual"], "scores": {
                name: {"score": item["score"] if item["decision"] != "not_applicable" else None,
                       "threshold": item["threshold"], "decision": item["decision"]}
                for name, item in results.items() if name != "lsb_residual"
            },
            "framing": inspect_formats(rgb, np.ones(rgb.shape[:2], dtype=bool)),
            "changed_pixels": int(np.count_nonzero(np.any(rgb != original, axis=2))),
            "duration_seconds": elapsed, "timings": timings or {}, "recovery_verified": True,
        }
        write_json(self.directory / "records" / f"{identifier}.json", row)
        return row

    def manifest(self):
        rows = [json.loads(path.read_text(encoding="utf-8"))
                for path in sorted((self.directory / "records").glob("*.json"))]
        records = [ManifestRecord(**row["record"]) for row in rows]
        write_manifest(records, self.directory / "manifest.jsonl")
        return rows, records
