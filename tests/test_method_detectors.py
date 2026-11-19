import json

import numpy as np

from image_analysis import detector, registry
from image_analysis.detector import analyze_image
from image_analysis.features import extract_features, extract_fourier_residuals
from image_analysis.method_features import fourier_measurements, lsb_measurements
from image_stego import hide_fourier, hide_lsb


def test_frequency_grid_responds_to_fourier_and_stays_independent_of_frame_bytes():
    cover = np.random.default_rng(455).integers(50, 200, (320, 320, 3), dtype=np.uint8)
    stego = hide_fourier(cover, b"sample message for a Fourier test")
    cover_score, _, _ = fourier_measurements(cover)
    stego_score, features, _ = fourier_measurements(stego)
    assert stego_score > cover_score + 0.5
    assert features["fft.256.channel_contrast"] > 0.5
    stego[:8] = cover[:8]
    assert fourier_measurements(stego)[0] == stego_score


def test_fourier_benchmark_residuals_match_website_features():
    rgb = np.random.default_rng(502).integers(0, 256, (253, 269, 3), dtype=np.uint8)
    residuals = extract_fourier_residuals(rgb)
    features = extract_features(rgb)
    assert residuals == {name: features[name] for name in residuals}


def test_pair_statistic_sees_balance_on_supported_lsb_prefix():
    levels = np.arange(32, 96, 2, dtype=np.uint8)
    cover = np.resize(levels, (256, 256, 3))
    stego = hide_lsb(cover, np.random.default_rng(54).bytes(2048))
    clean_score = lsb_measurements(cover)["lsb_chi2"][0]
    measurements = lsb_measurements(stego)
    assert measurements["lsb_chi2"][0] > clean_score
    assert np.isfinite(measurements["lsb_rs"][0])


def test_method_results_are_additive_and_unsupported_input_is_reported():
    image = np.full((32, 32, 3), 90, dtype=np.uint8)
    result = analyze_image(image, source_format="JPEG")
    assert {"formats", "statistics", "learned", "detectors"} <= result.details.keys()
    assert set(result.details["detectors"]) == {
        "lsb_chi2", "lsb_rs", "lsb_regional_frozen", "lsb_sender_rs", "fourier_grid", "fourier_logistic",
    }
    assert all(item["decision"] == "not_applicable" for item in result.details["detectors"].values())
    assert analyze_image(image, source_format="PNG").details["detectors"]["fourier_grid"]["decision"] == "not_applicable"


def test_blind_flag_is_advisory_without_recognized_framing(tmp_path, monkeypatch):
    settings = tmp_path / "detectors.json"
    settings.write_text(json.dumps({"fourier_grid": {"threshold": -2.0}}), encoding="utf-8")
    monkeypatch.setattr(registry, "SETTINGS", settings)
    monkeypatch.setattr(detector, "inspect_formats", lambda *args: [])
    image = np.random.default_rng(512).integers(10, 240, (192, 192, 3), dtype=np.uint8)
    result = analyze_image(image, source_format="PNG")
    assert result.details["detectors"]["fourier_grid"]["decision"] == "suspicious"
    assert result.details["formats"] == []
    assert result.decision == "inconclusive"
