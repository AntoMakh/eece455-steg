"""Image-analysis format checks and failure isolation."""

import io
import json
from pathlib import Path
import tempfile
import unittest

import numpy as np
from PIL import Image

from common.errors import UnsupportedInput
from image_analysis import ImageAnalysisConfig, analyze_image, read_image
from image_analysis.features import extract_features
from image_stego import encrypt_packet, generate_key, hide_fourier
from image_stego.lsb import hide_lsb


class ImageAnalysisTests(unittest.TestCase):
    def setUp(self):
        self.cover = np.random.default_rng(455).integers(16, 240, size=(512, 512, 3), dtype=np.uint8)
        self.config = ImageAnalysisConfig(model_path="nonexistent-image-model.json")

    def test_clean_image_does_not_match_a_packet_header(self):
        result = analyze_image(self.cover, self.config)
        self.assertEqual(result.details["formats"], [])
        self.assertFalse(result.details["learned"]["available"])

    def test_fourier_and_lsb_framing_are_recognized_without_a_key(self):
        packet = encrypt_packet(b"A round-trip fixture", generate_key())
        for method, expected in ((hide_fourier, "Fourier FFT1"), (hide_lsb, "RGB LSB1")):
            with self.subTest(method=expected):
                stream = io.BytesIO()
                Image.fromarray(method(self.cover, packet)).save(stream, format="PNG")
                image, _ = read_image(stream.getvalue())
                result = analyze_image(image, self.config)
                matches = result.details["formats"]
                self.assertEqual(matches[0]["format"], expected)
                self.assertTrue(matches[0]["encrypted_packet_header"])
                self.assertEqual(result.decision, "suspicious")

    def test_browser_lsb_probe_skips_transparent_pixels_and_validates_length(self):
        alpha = np.full(self.cover.shape[:2], 255, dtype=np.uint8)
        alpha[:2] = 0
        opaque = alpha == 255
        header = b"STEG\x01" + (32).to_bytes(4, "big") + bytes(range(12))
        rgb = self.cover.copy()
        indices = np.flatnonzero(np.repeat(opaque.ravel(), 3))[:168]
        flat = rgb.reshape(-1)
        flat[indices] = (flat[indices] & 254) | np.unpackbits(np.frombuffer(header, dtype=np.uint8))
        image = np.dstack((rgb, alpha))
        result = analyze_image(image, self.config)
        self.assertEqual(result.details["formats"][0]["format"], "Lackrypt browser LSB")
        header = b"STEG\x01" + (2**31).to_bytes(4, "big") + bytes(range(12))
        flat[indices] = (flat[indices] & 254) | np.unpackbits(np.frombuffer(header, dtype=np.uint8))
        result = analyze_image(np.dstack((rgb, alpha)), self.config)
        self.assertEqual(result.details["formats"], [])

    def test_constant_image_has_finite_features(self):
        values = extract_features(np.zeros((32, 32, 3), dtype=np.uint8))
        self.assertTrue(np.isfinite(list(values.values())).all())

    def test_bundled_model_scores_without_training_dependencies(self):
        result = analyze_image(self.cover)
        learned = result.details["learned"]
        self.assertTrue(learned["available"])
        self.assertTrue(np.isfinite(learned["score"]))
        self.assertGreater(learned["held_out_metrics"]["overall"]["count"], 0)

    def test_corrupt_model_does_not_disable_format_recognition(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "broken.json"
            path.write_text(json.dumps({"schema": "wrong", "features": []}), encoding="utf-8")
            image = hide_lsb(self.cover, b"fixture")
            result = analyze_image(image, ImageAnalysisConfig(model_path=str(path)))
            self.assertFalse(result.details["learned"]["available"])
            self.assertEqual(result.details["formats"][0]["format"], "RGB LSB1")

    def test_corrupt_or_unsupported_input_is_rejected(self):
        with self.assertRaises(UnsupportedInput):
            read_image(b"not an image")
        with self.assertRaises(UnsupportedInput):
            analyze_image(np.zeros((8, 8, 3), dtype=np.uint8))
