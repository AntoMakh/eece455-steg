"""Diffusion noise-channel contracts. These never download model weights.

A closed-form noise predictor stands in for the UNet: for data drawn from
N(0, s^2), the optimal predictor is eps = sqrt(1 - a) / (a s^2 + 1 - a) * x_t.
"""

import os
import subprocess
import sys
import unittest
from pathlib import Path

import numpy as np

from common.errors import AuthenticationFailure, CapacityExceeded, CorruptPacket, UnsupportedInput
from diffusion_channel import noise_coding as coding


def analytic_model(spread=0.5):
    from diffusion_channel.sampler import DiffusionModel

    alphas_cumprod = np.cumprod(1 - np.linspace(1e-4, 0.02, 1000))

    def eps_model(x, t):
        a = alphas_cumprod[t]
        return np.sqrt(1 - a) / (a * spread ** 2 + 1 - a) * x

    return DiffusionModel(eps_model, alphas_cumprod)


class CodingTests(unittest.TestCase):
    def setUp(self):
        self.key = bytes(range(32))

    def test_frame_round_trip_and_fixed_size(self):
        for message in [b"", b"hi", bytes(range(coding.MAX_MESSAGE_BYTES))]:
            frame = coding.seal(message, self.key)
            self.assertEqual(len(frame), coding.FRAME_BYTES)
            self.assertEqual(coding.open_frame(frame, self.key), message)

    def test_wrong_key_and_tampering_fail_authentication(self):
        frame = coding.seal(b"secret", self.key)
        with self.assertRaises(AuthenticationFailure):
            coding.open_frame(frame, os.urandom(32))
        damaged = bytearray(frame)
        damaged[10] ^= 1
        with self.assertRaises(AuthenticationFailure):
            coding.open_frame(bytes(damaged), self.key)

    def test_capacity_and_key_validation(self):
        with self.assertRaises(CapacityExceeded):
            coding.seal(b"x" * (coding.MAX_MESSAGE_BYTES + 1), self.key)
        with self.assertRaises(UnsupportedInput):
            coding.seal(b"x", b"short")

    def test_dct_is_orthonormal(self):
        values = np.random.default_rng(0).standard_normal((3, 32, 32))
        np.testing.assert_allclose(coding.from_dct(coding.to_dct(values)), values, atol=1e-12)
        self.assertAlmostEqual(np.sum(values ** 2), np.sum(coding.to_dct(values) ** 2))

    def test_viterbi_corrects_noisy_soft_bits(self):
        rng = np.random.default_rng(1)
        bits = rng.integers(0, 2, 320)
        coded = coding.conv_encode(bits)
        received = (2.0 * coded - 1.0) + rng.normal(0, 0.6, coded.size)
        self.assertGreater(np.mean((received > 0) != coded), 0.03)
        np.testing.assert_array_equal(coding.viterbi_decode(2 * received / 0.36), bits)

    def test_noise_is_standard_gaussian_with_uniform_signs(self):
        rng = np.random.default_rng(2)
        samples = np.concatenate([
            coding.frame_to_noise(coding.seal(b"same message", self.key), self.key, rng).reshape(-1)
            for _ in range(20)
        ])
        self.assertAlmostEqual(samples.mean(), 0.0, delta=0.02)
        self.assertAlmostEqual(samples.std(), 1.0, delta=0.02)
        from diffusion_channel.noise_stego import _ks_statistic
        self.assertLess(_ks_statistic(samples), 0.01)

    def test_exact_noise_decodes_and_noisy_noise_still_decodes(self):
        frame = coding.seal(b"noise channel", self.key)
        noise = coding.frame_to_noise(frame, self.key, np.random.default_rng(3))
        self.assertEqual(coding.noise_to_frame(noise, self.key)[0], frame)
        rng = np.random.default_rng(4)
        noisy = 0.6 * noise + rng.normal(0, 0.45, noise.shape)
        self.assertEqual(coding.open_frame(coding.noise_to_frame(noisy, self.key)[0], self.key), b"noise channel")

    def test_layout_depends_on_key(self):
        first, mask_a, _ = coding.layout(self.key)
        second, mask_b, _ = coding.layout(bytes(32))
        self.assertFalse(np.array_equal(first, second))
        self.assertFalse(np.array_equal(mask_a, mask_b))
        self.assertEqual(sorted(first.tolist()), list(range(coding.SLOTS)))


class AnalyticModelTests(unittest.TestCase):
    def setUp(self):
        from diffusion_channel import noise_stego
        self.stego = noise_stego
        self.model = analytic_model()
        self.key = os.urandom(32)

    def test_hide_then_reveal_from_the_exported_png(self):
        from PIL import Image
        import io

        result = self.stego.hide_message(b"meet at noon", self.key, model=self.model,
                                         rng=np.random.default_rng(5))
        self.assertEqual(result.image.shape, (512, 512, 3))
        reloaded = np.asarray(Image.open(io.BytesIO(self.stego.encode_png(result.image))).convert("RGB"))
        self.assertEqual(self.stego.reveal_message(reloaded, self.key, model=self.model), b"meet at noon")

    def test_wrong_key_reveals_nothing_and_detect_reports_it(self):
        result = self.stego.hide_message(b"hello", self.key, model=self.model, rng=np.random.default_rng(6))
        with self.assertRaises(AuthenticationFailure):
            self.stego.reveal_message(result.image, os.urandom(32), model=self.model)
        self.assertTrue(self.stego.detect(result.image, self.key, model=self.model)["keyed"]["message_found"])
        report = self.stego.detect(result.image, os.urandom(32), model=self.model)
        self.assertFalse(report["keyed"]["message_found"])
        self.assertIn("does not open", report["summary"])

    def test_keyless_detection_returns_statistics_without_a_key(self):
        image = self.stego.generate_clean(model=self.model, rng=np.random.default_rng(7))
        report = self.stego.detect(image, model=self.model)
        self.assertIsNone(report["keyed"])
        for name in ["noise_std", "ks_statistic", "dct_positive_fraction",
                     "neighbor_correlation", "reconstruction_psnr"]:
            self.assertIn(name, report["keyless"])

    def test_model_lock_is_released_after_failures(self):
        from diffusion_channel.generation import _generation_lock

        with self.assertRaises(CapacityExceeded):
            self.stego.hide_message(b"x" * 99, self.key, model=self.model)
        with self.assertRaises(UnsupportedInput):
            self.stego.reveal_message(np.zeros((40, 50, 3), np.uint8), self.key, model=self.model)
        self.assertTrue(_generation_lock.acquire(blocking=False))
        _generation_lock.release()

    def test_busy_model_is_reported(self):
        from diffusion_channel import GenerationBusy
        from diffusion_channel.generation import _generation_lock

        with _generation_lock, self.assertRaises(GenerationBusy):
            self.stego.reveal_message(np.zeros((32, 32, 3), np.uint8), self.key, model=self.model)


class ImportTests(unittest.TestCase):
    def test_noise_channel_import_does_not_load_an_inference_runtime(self):
        code = ("import sys, diffusion_channel.noise_stego, diffusion_channel.layered; "
                "assert not {'torch', 'onnxruntime'} & set(sys.modules)")
        result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)


class LayeredModeTests(unittest.TestCase):
    def setUp(self):
        from diffusion_channel import layered
        self.layered = layered
        self.model = analytic_model()
        self.key = os.urandom(32)

    def test_long_message_round_trip_through_both_layers(self):
        message = ("The noise holds the session key; Fourier holds this longer message. " * 2).encode()[:120]
        result = self.layered.hide_layered(message, self.key, model=self.model, rng=np.random.default_rng(8))
        self.assertEqual(result.metadata["method"], "diffusion-noise+fourier")
        self.assertEqual(self.layered.open_image(result.image, self.key, model=self.model),
                         ("diffusion+fourier", message))
        with self.assertRaises(AuthenticationFailure):
            self.layered.open_image(result.image, os.urandom(32), model=self.model)

    def test_open_image_still_reads_plain_noise_messages(self):
        from diffusion_channel import noise_stego

        plain = noise_stego.hide_message(b"plain", self.key, model=self.model, rng=np.random.default_rng(9))
        self.assertEqual(self.layered.open_image(plain.image, self.key, model=self.model), ("diffusion", b"plain"))
        with self.assertRaises(CorruptPacket):
            self.layered.reveal_layered(plain.image, self.key, model=self.model)

    def test_capacity_is_checked_before_model_work(self):
        with self.assertRaisesRegex(ValueError, "Layered mode holds up to"):
            self.layered.hide_layered(b"x" * (self.layered.MAX_MESSAGE_BYTES + 1), self.key, model=self.model)


class BackendTests(unittest.TestCase):
    def test_schedule_and_timesteps(self):
        from diffusion_channel import backend, sampler

        schedule = backend.alphas_cumprod()
        self.assertEqual(schedule.shape, (1000,))
        self.assertAlmostEqual(schedule[0], 1 - 1e-4, places=6)
        self.assertEqual(sampler.timesteps(50)[:3], [0, 20, 40])
        self.assertEqual(len(sampler.timesteps(30)), 30)

    def test_packaged_graph_references_only_the_pinned_weights(self):
        from importlib import resources
        from diffusion_channel import backend

        graph = resources.files("diffusion_channel").joinpath(f"resources/{backend.GRAPH_FILE}").read_bytes()
        self.assertLess(len(graph), 2_000_000)
        self.assertIn(backend.WEIGHTS_FILE.encode(), graph)

    def test_local_mirror_must_match_the_pinned_checksum(self):
        import tempfile
        from unittest.mock import patch
        from diffusion_channel import backend

        with tempfile.TemporaryDirectory() as directory:
            (Path(directory) / backend.WEIGHTS_FILE).write_bytes(b"not the checkpoint")
            with patch.dict(os.environ, {"LACKRYPT_DIFFUSION_MODEL_PATH": directory}):
                with self.assertRaises(backend.GenerationUnavailable):
                    backend.weights_path()

    def test_unknown_backend_is_reported(self):
        from unittest.mock import patch
        from diffusion_channel import backend

        with patch.dict(os.environ, {"LACKRYPT_DIFFUSION_BACKEND": "gpu-cloud"}):
            with self.assertRaises(backend.GenerationUnavailable):
                backend.load_model()
