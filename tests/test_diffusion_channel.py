"""Lightweight generation contracts; these checks never download model weights."""

import subprocess
import sys

import unittest
from unittest.mock import patch

from diffusion_channel import GenerationBusy, GenerationUnavailable, generate_carrier
from diffusion_channel import generation


class GenerationContractTests(unittest.TestCase):
    def test_generation_is_optional_for_the_rest_of_the_application(self):
        result = subprocess.run(
            [sys.executable, "-c", "import sys, diffusion_channel; assert not {'torch', 'onnxruntime'} & set(sys.modules)"],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_model_failure_releases_the_generation_lock(self):
        with patch.object(generation, "load_model", side_effect=GenerationUnavailable("No model installed")):
            for _ in range(2):
                with self.assertRaisesRegex(GenerationUnavailable, "No model installed"):
                    generate_carrier("", 42)

    def test_concurrent_generation_does_not_load_another_pipeline(self):
        with generation._generation_lock:
            with self.assertRaises(GenerationBusy):
                generate_carrier("", 42)

    def test_invalid_seeds_fail_before_loading_weights(self):
        for seed in [-1, 4294967296, True, 1.5, "42"]:
            with self.subTest(seed=seed), self.assertRaisesRegex(ValueError, "whole-number seed"):
                generate_carrier("", seed)
