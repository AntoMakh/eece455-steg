"""Independent image inspection with separate format, statistical, and learned paths."""

from dataclasses import dataclass
from functools import lru_cache
import io
import json
from pathlib import Path

import numpy as np
from PIL import Image

from common.errors import UnsupportedInput
from common.results import DetectionResult, Evidence
from image_stego import recover_fourier
from image_stego.errors import StegoError
from image_stego.lsb import recover_lsb
from .features import extract_features
from .registry import inspect_detectors

DEFAULT_MODEL = Path(__file__).with_name("resources") / "detector.json"
MAX_IMAGE_BYTES = 24 * 1024 * 1024


@dataclass(frozen=True)
class ImageAnalysisConfig:
    model_path: str | None = None


def read_image(raw):
    if not isinstance(raw, bytes) or not raw or len(raw) > MAX_IMAGE_BYTES:
        raise UnsupportedInput("Choose an image up to 24 MiB.")
    try:
        with Image.open(io.BytesIO(raw), formats=["PNG", "JPEG", "WEBP"]) as image:
            if image.width * image.height > 4_194_304 or max(image.size) > 4096:
                raise UnsupportedInput("Use an image up to 4 megapixels and 4096 pixels per side.")
            if min(image.size) < 32:
                raise UnsupportedInput("Image analysis needs at least 32 pixels on each side.")
            if getattr(image, "is_animated", False) or image.mode in {"I", "I;16", "F"}:
                raise UnsupportedInput("Choose a still, 8-bit PNG, JPEG, or WebP image.")
            source_format = image.format
            return np.asarray(image.convert("RGBA"), dtype=np.uint8), source_format
    except (OSError, Image.DecompressionBombError) as error:
        raise UnsupportedInput("Choose a valid PNG, JPEG, or WebP image.") from error


def _browser_header(rgb, opaque):
    pixels = rgb.reshape(-1, 3)[opaque.ravel()].reshape(-1)
    if pixels.size < 21 * 8:
        return None
    header = np.packbits(pixels[:21 * 8] & 1).tobytes()
    length = int.from_bytes(header[5:9], "big")
    if header[:4] == b"STEG" and header[4] == 1 and 16 < length <= 65552 and length + 21 <= pixels.size // 8:
        return {"format": "Lackrypt browser LSB", "payload_bytes": length, "validation": "magic, version, and bounded length"}
    return None


def inspect_formats(rgb, opaque):
    matches = []
    browser = _browser_header(rgb, opaque)
    if browser:
        matches.append(browser)
    if np.all(opaque):
        for name, extractor in (("Fourier FFT1", recover_fourier), ("RGB LSB1", recover_lsb)):
            try:
                payload = extractor(rgb)
            except StegoError:
                continue
            encrypted = len(payload) >= 33 and payload[:5] == b"E455\x01"
            matches.append({
                "format": name,
                "payload_bytes": len(payload),
                "encrypted_packet_header": encrypted,
                "validation": "magic and bounded length; AES-GCM header present" if encrypted else "magic and bounded length",
            })
    return matches


@lru_cache(maxsize=2)
def _read_model(path, modified):
    model = json.loads(Path(path).read_text(encoding="utf-8"))
    names = model["features"]
    size = len(names)
    if model.get("schema") != "image-analysis.linear.v1" or not 1 <= size <= 200 or len(set(names)) != size:
        raise ValueError("Unsupported image-model schema")
    for field in ("mean", "scale", "weights"):
        values = np.asarray(model[field], dtype=np.float64)
        if values.shape != (size,) or not np.isfinite(values).all():
            raise ValueError("Invalid image-model parameters")
    if np.any(np.asarray(model["scale"]) <= 0):
        raise ValueError("Invalid feature scales")
    if not np.isfinite([model["intercept"], model["threshold"]]).all():
        raise ValueError("Invalid decision parameters")
    return model


def score_model(features, config, shape):
    path = Path(config.model_path) if config.model_path else DEFAULT_MODEL
    if not path.is_file():
        return {"available": False, "decision": "not_applicable", "warning": "The optional image model is unavailable."}
    try:
        model = _read_model(str(path.resolve()), path.stat().st_mtime_ns)
        if set(model["features"]) != set(features):
            raise ValueError("Feature schema mismatch")
        vector = np.array([features[name] for name in model["features"]])
        normalized = (vector - model["mean"]) / model["scale"]
        score = float(np.dot(normalized, model["weights"]) + model["intercept"])
        contribution = normalized * model["weights"]
        largest = np.argsort(np.abs(contribution))[-5:][::-1]
        return {
            "available": True,
            "experimental": True,
            "decision": "suspicious" if score >= model["threshold"] else "no_evidence",
            "score": score,
            "threshold": model["threshold"],
            "score_semantics": "uncalibrated logistic decision score; not a probability",
            "benchmark": model["benchmark"],
            "dimensions_match_benchmark": list(shape[:2]) == [512, 512],
            "held_out_metrics": model["held_out_metrics"],
            "contributions": [
                {"feature": model["features"][int(index)], "value": float(contribution[index])}
                for index in largest
            ],
        }
    except (OSError, ValueError, KeyError, TypeError) as error:
        return {"available": False, "decision": "not_applicable", "warning": f"The optional image model could not be used ({type(error).__name__})."}


def analyze_image(image, config=None, *, source_format=None):
    """Inspect image pixels without an original carrier, recovery key, or label."""
    config = config or ImageAnalysisConfig()
    if not isinstance(image, np.ndarray) or image.dtype != np.uint8 or image.ndim != 3 or image.shape[2] not in (3, 4):
        raise UnsupportedInput("Use an RGB or RGBA uint8 image array.")
    height, width = image.shape[:2]
    if min(height, width) < 32 or height * width > 4_194_304 or max(height, width) > 4096:
        raise UnsupportedInput("Use an image from 32 pixels per side to 4 megapixels, at most 4096 pixels per side.")
    rgb = image[:, :, :3]
    opaque = image[:, :, 3] == 255 if image.shape[2] == 4 else np.ones((height, width), dtype=bool)
    formats = inspect_formats(rgb, opaque)
    features = extract_features(rgb)
    learned = score_model(features, config, image.shape)
    detectors = inspect_detectors(rgb, opaque, source_format, score_model, ImageAnalysisConfig, features)
    evidence = [Evidence(
        kind="recognized_packet_header",
        message=f"Recognized {item['format']} framing with {item['payload_bytes']} declared payload bytes.",
        location={"format": item["format"], "validation": item["validation"]},
    ) for item in formats]
    warnings = [
        "Recognized framing is a format-specific check. Authenticating or decrypting an encrypted packet requires its recovery key.",
        "Statistical measurements are observations. A balanced LSB plane or equal intensity pairs can also occur in ordinary images.",
        "The learned baseline is experimental and was evaluated on a small resized-CIFAR benchmark. Results may not transfer to photographs, generated carriers, JPEG processing, or unfamiliar hiding methods.",
        "Low-payload LSB detection is weak in this benchmark; a negative learned result cannot rule out a small hidden message.",
        "Failure to recognize a packet is not proof that an image contains no hidden information.",
    ]
    if not np.all(opaque):
        warnings.append("Transparency is outside the learned benchmark. The browser-format probe examines fully opaque pixels.")
    if not learned["available"]:
        warnings.append(learned["warning"])
    advisory_positive = (learned["available"] and learned["decision"] == "suspicious") or any(
        detector["decision"] == "suspicious" for detector in detectors.values()
    )
    decision = "suspicious" if formats else "inconclusive" if advisory_positive or not learned["available"] else "no_evidence"
    return DetectionResult(
        modality="image", detector_id="image.combined", detector_version="0.1.0",
        score=float(len(formats)), threshold=1.0, decision=decision,
        score_semantics="number of recognized packet formats; not a probability",
        evidence=evidence, warnings=warnings,
        details={
            "width": width, "height": height, "formats": formats,
            "statistics": {key: value for key, value in features.items() if key.endswith(("lsb_fraction", "pair_equalization", "std"))},
            "learned": learned,
            "detectors": detectors,
        },
    )


def analyze_file(path, config=None):
    path = Path(path)
    if path.stat().st_size > MAX_IMAGE_BYTES:
        raise UnsupportedInput("Choose an image up to 24 MiB.")
    image, source_format = read_image(path.read_bytes())
    result = analyze_image(image, config, source_format=source_format)
    result.details["source_format"] = source_format
    return result
