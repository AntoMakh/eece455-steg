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
        "lsb_chi2", "lsb_rs", "lsb_regional_frozen", "lsb_sender_rs", "lsb_residual", "fourier_grid", "fourier_logistic",
    }
    assert all(item["decision"] == "not_applicable" for item in result.details["detectors"].values())
    assert analyze_image(image, source_format="PNG").details["detectors"]["fourier_grid"]["decision"] == "not_applicable"


def test_sender_rs_applies_the_stricter_cutoff_to_the_method_result(monkeypatch):
    settings = json.loads(registry.SETTINGS.read_text(encoding="utf-8"))["lsb_sender_rs"]
    model = json.loads((registry.RESOURCES / settings["model"]).read_text(encoding="utf-8"))
    assert settings["threshold"] == model["threshold"] == 1.891554286917281

    score_model = detector.score_model

    def score_between_cutoffs(features, config, shape):
        if config.model_path and config.model_path.endswith(settings["model"]):
            return {"available": True, "score": 1.25, "contributions": []}
        return score_model(features, config, shape)

    monkeypatch.setattr(detector, "score_model", score_between_cutoffs)
    rgb = np.random.default_rng(714).integers(10, 240, (256, 256, 3), dtype=np.uint8)
    result = analyze_image(rgb, source_format="PNG")
    sender = result.details["detectors"]["lsb_sender_rs"]
    assert sender["score"] == 1.25
    assert sender["threshold"] == model["threshold"]
    assert sender["decision"] == "no_evidence"
    assert result.details["learned"] == score_model(
        extract_features(rgb), detector.ImageAnalysisConfig(), rgb.shape,
    )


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


def test_residual_candidate_is_available_through_the_image_api_shape(tmp_path, monkeypatch):
    image = np.random.default_rng(459).integers(10, 240, (160, 160, 3), dtype=np.uint8)
    _, measured = registry._lsb(image, {})
    names = list(measured["residual"])
    assert len(names) == 183
    model = tmp_path / "candidate.json"
    model.write_text(json.dumps({
        "schema": "image-analysis.linear.v1", "features": names, "mean": [0.] * 183,
        "scale": [1.] * 183, "weights": [0.] * 183, "intercept": 2., "threshold": 1.,
        "benchmark": "unit candidate", "held_out_metrics": {},
    }))
    settings = tmp_path / "settings.json"
    settings.write_text(json.dumps({"lsb_residual": {
        "model": str(model), "threshold": 1., "features": names, "status": "experimental",
    }}))
    monkeypatch.setattr(registry, "SETTINGS", settings)
    result = analyze_image(image, source_format="PNG")
    candidate = result.details["detectors"]["lsb_residual"]
    assert candidate["score"] == 2. and candidate["threshold"] == 1.
    assert candidate["decision"] == "suspicious" and result.decision == "inconclusive"
    assert analyze_image(image, source_format="JPEG").details["detectors"]["lsb_residual"]["decision"] == "not_applicable"
