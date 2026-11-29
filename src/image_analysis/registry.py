"""Registered blind measurements exposed in the image analysis result."""

from dataclasses import dataclass
import json
from functools import lru_cache
from pathlib import Path

import numpy as np

from common.results import DetectionResult, Evidence

from .local_lsb import MIN_PIXELS, extract_local_features
from .method_features import fourier_measurements, lsb_measurements
from .residual_features import extract_residual_features

RESOURCES = Path(__file__).with_name("resources")
SETTINGS = RESOURCES / "course_detectors.json"


@dataclass(frozen=True)
class Detector:
    identifier: str
    method: str
    label: str
    semantics: str
    feature_set: str = ""


DETECTORS = (
    Detector("lsb_chi2", "lsb", "Pairs-of-values chi-square", "Negative Pearson chi-square per supported intensity pair"),
    Detector("lsb_rs", "lsb", "Regular–singular contrast", "Difference between normalized RS group gaps"),
    Detector("lsb_regional_frozen", "lsb", "Regional logistic model", "Uncalibrated logistic score", "regional"),
    Detector("lsb_sender_rs", "lsb", "Regional logistic model with RS", "Uncalibrated logistic score", "regional"),
    Detector("lsb_residual", "lsb", "Regional, RS and residual logistic model", "Uncalibrated logistic score", "residual"),
    Detector("fourier_grid", "fourier", "Frequency-grid alignment", "Blue-channel alignment relative to red and green"),
    Detector("fourier_logistic", "fourier", "Frequency and residual logistic model", "Uncalibrated logistic score", "frequency"),
)


@lru_cache(maxsize=1)
def _settings(path, modified):
    return json.loads(path.read_text(encoding="utf-8"))


def _lsb(rgb, shared_features):
    regional = extract_local_features(rgb) if rgb.size // 3 >= MIN_PIXELS else {}
    scores = lsb_measurements(rgb)
    if regional:
        regional["lsb_rs"] = scores["lsb_rs"][0] if scores["lsb_rs"][0] is not None else 0.
    residual = extract_residual_features(rgb) if regional else {}
    return scores, {"regional": regional, "residual": {**regional, **residual} if residual else {}}


def _fourier(rgb, shared_features):
    fourier = fourier_measurements(rgb)
    if fourier is None:
        return {}, {}
    alignment, frequency, _ = fourier
    return {"fourier_grid": (alignment, frequency)}, {"frequency": {**shared_features, **frequency}}


MEASUREMENT_PROVIDERS = (_lsb, _fourier)


def inspect_detectors(rgb, opaque, source_format, score_model, config_type, shared_features, settings_path=None):
    """Return per-method evidence derived independently of packet recognition."""
    path = Path(settings_path) if settings_path else SETTINGS
    definitions = _settings(path, path.stat().st_mtime_ns) if path.is_file() else {}
    applicable = np.all(opaque) and source_format in (None, "PNG")
    measured, feature_sets = {}, {}
    if applicable:
        for provider in MEASUREMENT_PROVIDERS:
            scores, features = provider(rgb, shared_features)
            measured.update(scores)
            feature_sets.update(features)
    results = {}
    for detector in DETECTORS:
        settings = definitions.get(detector.identifier, {})
        notes = []
        evidence, details = [], {"method": detector.method, "label": detector.label,
                                  "status": settings.get("status", "experimental")}
        score, readings = measured.get(detector.identifier, (None, {}))
        if detector.feature_set and settings.get("features"):
            details["features"] = settings["features"]
        if not applicable:
            notes.append("This detector was evaluated on opaque PNG images.")
        elif detector.feature_set and settings:
            features = feature_sets.get(detector.feature_set)
            if features:
                try:
                    inputs = {name: features[name] for name in settings["features"]}
                    model = score_model(inputs, config_type(str(RESOURCES / settings["model"])), rgb.shape)
                    if model["available"]:
                        score = model["score"]
                        details["contributions"] = model["contributions"]
                    else:
                        notes.append(model["warning"])
                except KeyError:
                    notes.append("The model needs features that are unavailable for this input.")
        if readings:
            evidence.append(Evidence(
                kind=detector.identifier,
                message=f"{detector.label} measurements from the submitted image.",
                location={"measurements": readings},
            ))
        threshold = settings.get("threshold")
        if score is None:
            decision = "not_applicable"
            if not notes:
                notes.append("There are too few usable measurements for this detector, or its model is unavailable.")
        elif threshold is None:
            decision = "inconclusive"
            notes.append("A validated cutoff is unavailable for this measurement.")
        else:
            decision = "suspicious" if score >= threshold else "no_evidence"
        if settings.get("status") == "experimental":
            notes.append("This detector is available as an experimental comparison.")
        if "test" in settings:
            details["benchmark"] = settings["test"]
        results[detector.identifier] = DetectionResult(
            modality="image", detector_id=detector.identifier, detector_version="1.0",
            score=score if score is not None else 0., threshold=threshold if threshold is not None else 0.,
            decision=decision, score_semantics=detector.semantics, evidence=evidence, warnings=notes, details=details,
        ).to_dict()
    return results
