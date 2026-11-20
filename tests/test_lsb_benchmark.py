"""Regression checks for the blind LSB evaluation protocol."""

import csv
import io
import json
import math
from xml.etree import ElementTree

import numpy as np
from PIL import Image, PngImagePlugin
import pytest

from common.manifest import read_manifest, validate_records
from common.splits import assign_split
from image_analysis import benchmark_lsb, benchmark_sender, detector, recalibrate_lsb
from image_stego.lsb import recover_lsb


def _write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["path", "source_group_id"])
        writer.writerows(rows)


def _fixture_covers(root):
    groups = {}
    for i in range(100):
        group = f"photo-group-{i}"
        groups.setdefault(assign_split(group), group)
    rows = []
    rng = np.random.default_rng(455)
    for i, split in enumerate(("train", "val", "val", "test")):
        rgb = rng.integers(0, 255, (160, 160, 3), dtype=np.uint8)
        photo = root / f"photo-{i}.png"
        metadata = PngImagePlugin.PngInfo()
        metadata.add_text("Description", "Input fixture metadata")
        Image.fromarray(rgb).save(photo, pnginfo=metadata)
        rows.append((photo.name, groups[split]))
    return rows


def test_recalibration_applies_the_cap_to_small_sources():
    validation = {"large": [0.0] * 198, "small": [5.0, 6.0]}
    cutoff = recalibrate_lsb._thresholds(validation, 0.5)["stricter"]
    assert cutoff == math.nextafter(6.0, math.inf)
    assert recalibrate_lsb._thresholds(validation, 7.0)["stricter"] == 7.0


@pytest.mark.parametrize("highest_scores, expected_flags", [([18, 19], 1), ([18, 18], 0)])
def test_validation_threshold_respects_fpr_target_even_with_ties(highest_scores, expected_flags):
    scores = [*range(18), *highest_scores]
    threshold = benchmark_lsb._validation_threshold(scores)
    assert sum(score >= threshold for score in scores) == expected_flags


def test_sender_scores_are_independent_of_header_recognition(monkeypatch):
    rgb = np.random.default_rng(455).integers(0, 256, (160, 160, 3), dtype=np.uint8)
    png = io.BytesIO()
    Image.fromarray(rgb).save(png, format="PNG")
    regional = detector.ImageAnalysisConfig(model_path=str(benchmark_sender.REGIONAL_MODEL))

    missing = benchmark_sender._inspect_png(png.getvalue(), rgb.shape, 64, regional)
    monkeypatch.setattr(benchmark_sender, "_browser_header", lambda pixels, opaque: {"payload_bytes": 80})
    recognized = benchmark_sender._inspect_png(png.getvalue(), rgb.shape, 64, regional)

    assert not missing["browser_format_match"]
    assert recognized["browser_format_match"]
    assert recognized["blind_scores"] == missing["blind_scores"]
    assert recognized["plaintext_bytes"] == 64
    assert recognized["embedded_bytes"] == 101
    assert recognized["embedded_bits_per_pixel"] == 808 / (160 * 160)


def test_sender_holdout_rejects_shared_source_group(tmp_path):
    test_csv, development_csv = tmp_path / "test.csv", tmp_path / "development.csv"
    _write_csv(test_csv, [("test.png", "same-source")])
    _write_csv(development_csv, [("development.png", "same-source")])

    with pytest.raises(ValueError, match="share a source group"):
        benchmark_sender._audited_inputs(test_csv, [], development_csv)


def test_sender_calibration_uses_only_grouped_validation_covers(tmp_path):
    train, val_a, val_b, test = _fixture_covers(tmp_path)
    test_csv, development_csv = tmp_path / "test.csv", tmp_path / "development.csv"
    _write_csv(test_csv, [test])
    _write_csv(development_csv, [train, val_a, val_b])

    test_covers, calibration, audit = benchmark_sender._audited_inputs(test_csv, [], development_csv)
    assert [cover.path.name for cover in test_covers] == [test[0]]
    assert {cover.path.name for cover in calibration} == {val_a[0], val_b[0]}
    assert audit["excluded_covers_audited"] == 3


@pytest.mark.parametrize("offset, message", [(0, "identical pixels"), (12, "may be near-duplicates")])
def test_related_inputs_cannot_have_different_source_group_ids(tmp_path, offset, message):
    rgb = np.broadcast_to(np.arange(160, dtype=np.uint8)[None, :, None], (160, 160, 3))
    Image.fromarray(rgb).save(tmp_path / "original.png")
    Image.fromarray(rgb + offset).save(tmp_path / "related.png")
    manifest = tmp_path / "covers.csv"
    _write_csv(manifest, [("original.png", "one"), ("related.png", "two")])

    with pytest.raises(ValueError, match=message):
        benchmark_lsb._read_covers(manifest)


def test_cli_reproduces_pairs_splits_and_held_out_report(tmp_path, monkeypatch):
    pytest.importorskip("matplotlib")
    rows = _fixture_covers(tmp_path)
    manifest = tmp_path / "covers.csv"
    _write_csv(manifest, [*rows, rows[0]])
    first, second = tmp_path / "first", tmp_path / "second"

    def unexpected_format_probe(*args, **kwargs):
        pytest.fail("Blind scores must not use packet recognition")

    monkeypatch.setattr(detector, "inspect_formats", unexpected_format_probe)
    benchmark_lsb.main(["--covers", str(manifest), "--output-dir", str(first)])
    _write_csv(manifest, list(reversed(rows)) + [rows[0]])
    benchmark_lsb.main(["--covers", str(manifest), "--output-dir", str(second)])

    assert (first / "manifest.jsonl").read_bytes() == (second / "manifest.jsonl").read_bytes()
    assert (first / "results.json").read_bytes() == (second / "results.json").read_bytes()
    records = list(read_manifest(first / "manifest.jsonl"))
    assert validate_records(records, first) == []
    report = json.loads((first / "results.json").read_text(encoding="utf-8"))
    assert report["covers_by_split"] == {"train": 1, "val": 2, "test": 1}
    assert report["source_groups_by_split"] == {"train": 1, "val": 1, "test": 1}
    assert report["excluded_exact_duplicate_covers"] == 1
    assert report["verified_stego_pngs"] == 12
    assert len(records) == 16

    val_cover_scores = {name: [] for name in report["detectors"]}
    test_scores = {name: {} for name in report["detectors"]}
    cover_records = {record.sample_id: record for record in records if record.label == "cover"}
    for record in records:
        with Image.open(first / record.path) as png:
            rgb = np.asarray(png)
            assert "Description" not in png.info
        if record.label == "stego":
            parent = cover_records[record.parent_sample_id]
            assert record.source_group_id == parent.source_group_id and record.split == parent.split
            recovered = recover_lsb(rgb)
            assert len(recovered) * 8 == record.payload_bits_net
        elif record.split == "val":
            for name, score in benchmark_lsb._blind_scores(rgb).items():
                val_cover_scores[name].append(score)
        if record.split == "test":
            for name, score in benchmark_lsb._blind_scores(rgb).items():
                test_scores[name][record.payload_bits_net // 8] = score

    for name, result in report["detectors"].items():
        assert result["threshold"] == math.nextafter(max(val_cover_scores[name]), math.inf)
        assert result["validation"]["false_positive_rate"] == 0
        assert result["test"]["cover_count"] == 1
        assert result["test"]["false_positives"] == (test_scores[name][0] >= result["threshold"])
        assert [entry["payload_bytes"] for entry in result["test"]["by_payload"]] == [64, 512, 8192]
        assert {entry["stego_count"] for entry in result["test"]["by_payload"]} == {1}
        assert [entry["recall"] for entry in result["test"]["by_payload"]] == [
            float(test_scores[name][size] >= result["threshold"]) for size in (64, 512, 8192)
        ]

    svg = ElementTree.parse(first / "recall_by_payload.svg").getroot()
    assert svg.tag.endswith("}svg")
    assert "Held-out RGB LSB detection" in "".join(svg.itertext())


def test_bad_recovery_does_not_publish_a_partial_run(tmp_path, monkeypatch):
    pytest.importorskip("matplotlib")
    manifest = tmp_path / "covers.csv"
    _write_csv(manifest, _fixture_covers(tmp_path))
    output = tmp_path / "failed-run"
    monkeypatch.setattr(benchmark_lsb, "recover_lsb", lambda _: b"different bytes")

    with pytest.raises(ValueError, match="did not recover its exact payload"):
        benchmark_lsb.run_benchmark(manifest, output)
    assert not output.exists()
