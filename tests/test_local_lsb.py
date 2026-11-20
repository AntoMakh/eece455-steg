"""Check regional evidence and the independent holdout evaluation."""

import csv
import json

import numpy as np
from PIL import Image
import pytest

from common.splits import assign_split
from image_analysis.detector import ImageAnalysisConfig, score_model
from image_analysis.evaluate_lsb import _cohorts, evaluate
from image_analysis.evaluate_sender_models import AUGMENTED, CONTROL, DISTANT_FEATURE, _fit_models, _scores
from image_analysis.local_lsb import (
    DISTANT_REFERENCE_END, SKIP_PIXELS, distant_reference_statistic, extract_local_features, local_statistic,
)
from image_stego.lsb import hide_lsb


def _write_covers(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["path", "source_group_id"])
        writer.writerows(rows)


def test_local_evidence_responds_to_payload_and_ignores_packet_header_region():
    cover = np.full((160, 160, 3), 120, dtype=np.uint8)
    cover_features = extract_local_features(cover)
    changed_prefix = cover.copy()
    changed_prefix.reshape(-1, 3)[:SKIP_PIXELS:2] ^= 1
    assert extract_local_features(changed_prefix) == cover_features

    stego = hide_lsb(cover, np.random.default_rng(455).bytes(64))
    scores = extract_local_features(stego)
    assert all(np.isfinite(list(scores.values())))
    assert local_statistic(cover_features) == 0
    assert local_statistic(scores) > 3


def test_distant_reference_recovers_contrast_for_a_long_sequential_payload():
    cover = np.full((192, 192, 3), 120, dtype=np.uint8)
    cover_features = extract_local_features(cover)
    assert distant_reference_statistic(cover, cover_features) == 0

    stego = hide_lsb(cover, np.random.default_rng(455).bytes(8192))
    features = extract_local_features(stego)
    assert local_statistic(features) < 3
    assert distant_reference_statistic(stego, features) > 30


def test_distant_reference_requires_a_complete_later_window():
    cover = np.zeros((192, 160, 3), dtype=np.uint8)
    assert cover.size // 3 < DISTANT_REFERENCE_END
    features = extract_local_features(cover)
    with pytest.raises(ValueError, match="needs at least 32,768 pixels"):
        distant_reference_statistic(cover, features)


def test_external_holdout_cannot_share_a_source_group(tmp_path):
    development, test = tmp_path / "development.csv", tmp_path / "test.csv"
    _write_covers(development, [("one.png", "same-scene")])
    _write_covers(test, [("two.png", "same-scene")])
    with pytest.raises(ValueError, match="share a source group"):
        _cohorts(development, test)


def test_sender_model_comparison_changes_only_the_feature_set(tmp_path):
    rows = [
        (None, size, None, {"local": local, DISTANT_FEATURE: distant})
        for size, local, distant in [(0, 1.0, 0.0), (64, 5.0, 0.1), (512, 6.0, 0.9), (8192, 5.0, 1.0)]
    ]
    models = _fit_models(rows)
    assert models[CONTROL]["features"] == ["local"]
    assert models[AUGMENTED]["features"] == ["local", DISTANT_FEATURE]
    for name, model in models.items():
        path = tmp_path / f"{name}.json"
        path.write_text(json.dumps({**model, "threshold": 0, "held_out_metrics": {}}), encoding="utf-8")
        assert np.isfinite(_scores(model, rows)).all()
        by_name = {feature: rows[0][3][feature] for feature in model["features"]}
        learned = score_model(by_name, ImageAnalysisConfig(str(path)), (256, 256, 3))
        assert learned["available"]
        assert learned["score"] == _scores(model, rows)[0]


def test_evaluation_compares_four_scores_and_exports_a_loadable_model(tmp_path):
    development, test = tmp_path / "development.csv", tmp_path / "test.csv"
    groups = {}
    for i in range(100):
        group = f"group-{i}"
        groups.setdefault(assign_split(group), group)
    images = np.random.default_rng(812).integers(20, 220, (3, 160, 160, 3), dtype=np.uint8)
    for name, image in zip(("train", "validate", "holdout"), images):
        Image.fromarray(image).save(tmp_path / f"{name}.png")
    _write_covers(development, [("train.png", groups["train"]), ("validate.png", groups["val"])])
    _write_covers(test, [("holdout.png", "external-scene")])

    out = tmp_path / "run"
    report = evaluate(development, test, out)
    assert report == json.loads((out / "results.json").read_text(encoding="utf-8"))
    assert report["covers_by_split"] == {"train": 1, "val": 1, "test": 1}
    assert set(report["detectors"]) == {
        "intensity_pair_equalization", "bundled_logistic", "regional_statistic", "regional_logistic",
    }
    for detector in report["detectors"].values():
        assert detector["validation"]["false_positives"] == 0
        assert detector["test"]["cover_count"] == 1
        assert [row["payload_bytes"] for row in detector["test"]["by_payload"]] == [64, 512, 8192]

    artifact = out / "regional_logistic.json"
    learned = score_model(extract_local_features(images[2]), ImageAnalysisConfig(str(artifact)), images[2].shape)
    assert learned["available"]
    regional = report["detectors"]["regional_logistic"]
    assert learned["threshold"] == regional["threshold"]
    assert (learned["score"] >= learned["threshold"]) == bool(regional["test"]["false_positives"])
