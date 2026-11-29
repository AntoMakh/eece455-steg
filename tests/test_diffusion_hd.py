"""HD (256 x 256) diffusion noise-channel contracts. These never download model weights.

The closed-form predictor from the 32 x 32 tests stands in for the UNet. The
32 x 32 channel is checked to be untouched by importing the HD module.
"""

import io
import os
import unittest
import zipfile
import pickle
from collections import OrderedDict
from pathlib import Path
import tempfile

import numpy as np
from PIL import Image

from common.errors import AuthenticationFailure, CapacityExceeded, CorruptPacket, UnsupportedInput
from diffusion_channel import hd_stego as hd
from diffusion_channel import noise_coding

from test_diffusion_noise_stego import analytic_model


class HDCodingTests(unittest.TestCase):
    def setUp(self):
        self.key = bytes(range(32))

    def test_frame_round_trip_capacity_and_utf8(self):
        for message, size in [(b"", 64), ("café ☕".encode(), 64), (b"x" * 30, 64), (b"x" * 31, 128),
                              (b"x" * 94, 128), (b"x" * 95, 256), (b"x" * hd.MAX_MESSAGE_BYTES, 256)]:
            frame = hd.seal(message, self.key, "face")
            self.assertEqual(len(frame), size)
            self.assertEqual(hd.open_frame(frame, self.key, "face"), message)
        with self.assertRaises(CapacityExceeded):
            hd.seal(b"x" * (hd.MAX_MESSAGE_BYTES + 1), self.key)
        self.assertGreater(hd.MAX_MESSAGE_BYTES, 8 * noise_coding.MAX_MESSAGE_BYTES)

    def test_wrong_key_subject_or_tampering_fail_authentication(self):
        frame = hd.seal(b"secret", self.key, "bedroom")
        for key, subject in [(os.urandom(32), "bedroom"), (self.key, "church")]:
            with self.assertRaises(AuthenticationFailure):
                hd.open_frame(frame, key, subject)
        damaged = bytearray(frame)
        damaged[40] ^= 1
        with self.assertRaises(AuthenticationFailure):
            hd.open_frame(bytes(damaged), self.key, "bedroom")
        with self.assertRaises(CorruptPacket):
            hd.open_frame(frame[:-1], self.key, "bedroom")

    def test_key_text_names_the_subject(self):
        text = hd.format_key("church", self.key)
        self.assertEqual(text, "hd-church:" + self.key.hex())
        self.assertEqual(hd.parse_key(text), ("church", self.key))
        for bad in ["church:" + self.key.hex(), "hd-cat:" + self.key.hex(), "hd-face:abc", self.key.hex()]:
            with self.assertRaises(UnsupportedInput):
                hd.parse_key(bad)

    def test_input_validation(self):
        with self.assertRaises(UnsupportedInput):
            hd.seal(b"x", b"short")
        with self.assertRaises(UnsupportedInput):
            hd.seal(b"x", self.key, "cat")
        with self.assertRaises(UnsupportedInput):
            hd.check_image(np.zeros((512, 512, 3), dtype=np.uint8))

    def test_dct_is_orthonormal_and_carriers_skip_dc(self):
        values = np.random.default_rng(0).standard_normal((3, hd.SIZE, hd.SIZE))
        np.testing.assert_allclose(hd.from_dct(hd.to_dct(values)), values, atol=1e-10)
        index, frequency = hd.carrier_positions()
        self.assertEqual(len(index), hd.SLOTS)
        self.assertTrue(np.all((frequency >= 1) & (frequency < hd.BAND)))
        dc = {c * hd.SIZE * hd.SIZE for c in range(3)}
        self.assertFalse(dc & set(index.tolist()))
        self.assertGreater(hd.SLOTS / hd.coded_bits(hd.FRAME_SIZES[-1]), 5)

    def test_reliability_weights_exist_for_every_subject(self):
        for subject in hd.SUBJECTS:
            weights = hd.reliability_weights(subject)
            self.assertEqual(weights.shape, (hd.BAND,))
            self.assertTrue(np.all(weights[1:] > 0))

    def test_carriers_are_standard_gaussian_and_dc_is_balanced(self):
        rng = np.random.default_rng(2)
        frame = hd.seal(b"same message", self.key)
        index, _ = hd.carrier_positions()
        draws = [hd.to_dct(hd.frame_to_noise(frame, self.key, rng)) for _ in range(4)]
        carriers = np.concatenate([d.reshape(-1)[index] for d in draws])
        self.assertAlmostEqual(carriers.mean(), 0.0, delta=0.01)
        self.assertAlmostEqual(carriers.std(), 1.0, delta=0.01)
        self.assertAlmostEqual(np.mean(carriers > 0), 0.5, delta=0.01)
        dc = np.array([d[:, 0, 0] for d in draws])
        spread = np.abs(dc - dc.mean(axis=1, keepdims=True))
        self.assertTrue(np.all(spread < 0.3 * 4))

    def test_noisy_estimate_still_decodes(self):
        rng = np.random.default_rng(3)
        message = b"noise tolerant and long enough for the largest frame: " + b"x" * 120
        frame = hd.seal(message, self.key, "bedroom")
        self.assertEqual(len(frame), 256)
        noise = hd.frame_to_noise(frame, self.key, rng)
        coefficients = hd.to_dct(noise)
        index, _ = hd.carrier_positions()
        flat = coefficients.reshape(-1)
        flip = rng.random(len(index)) < 0.2  # 20% of carrier signs wrong
        flat[index[flip]] *= -1
        decoded, diagnostics = hd.open_noise(hd.from_dct(coefficients), self.key, "bedroom")
        self.assertEqual(decoded, message)
        self.assertEqual(diagnostics["frame_bytes"], 256)
        self.assertGreater(diagnostics["coded_bit_agreement"], 0.9)


class HDPipelineTests(unittest.TestCase):
    def setUp(self):
        self.key = os.urandom(32)
        self.model = analytic_model()

    def test_hide_png_round_trip_reveal_and_detect(self):
        message = "meet at the north gate at noon — bring the map".encode()
        result = hd.hide_message(message, self.key, "church", model=self.model, rng=np.random.default_rng(4))
        self.assertEqual(result.image.shape, (256, 256, 3))
        self.assertEqual(result.metadata["subject"], "church")
        png = hd.encode_png(result.image)
        with Image.open(io.BytesIO(png)) as opened:
            pixels = np.asarray(opened.convert("RGB"))
        self.assertEqual(hd.reveal_message(pixels, self.key, "church", model=self.model), message)
        with self.assertRaises(AuthenticationFailure):
            hd.reveal_message(pixels, os.urandom(32), "church", model=self.model)
        with self.assertRaises(AuthenticationFailure):
            hd.reveal_message(pixels, self.key, "face", model=self.model)
        report = hd.detect(pixels, self.key, "church", model=self.model)
        self.assertTrue(report["keyed"]["message_found"])
        self.assertIsNone(hd.detect(pixels, None, "church", model=self.model)["keyed"])

    def test_clean_image_has_no_message(self):
        clean = hd.generate_clean("bedroom", model=self.model, rng=np.random.default_rng(5))
        self.assertEqual(clean.shape, (256, 256, 3))
        self.assertFalse(hd.detect(clean, self.key, "bedroom", model=self.model)["keyed"]["message_found"])

    def test_capacity_is_checked_before_model_work(self):
        def failing_model(*_):
            raise AssertionError("model must not run")
        from diffusion_channel.sampler import DiffusionModel
        with self.assertRaises(CapacityExceeded):
            hd.hide_message(b"x" * (hd.MAX_MESSAGE_BYTES + 1), self.key,
                            model=DiffusionModel(failing_model, self.model.alphas_cumprod))


class TorchZipTests(unittest.TestCase):
    def _checkpoint(self, path, state_pickle, entries):
        with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_STORED) as archive:
            archive.writestr("archive/data.pkl", state_pickle)
            for name, data in entries.items():
                archive.writestr(f"archive/data/{name}", data)

    def test_restricted_unpickler_refuses_code(self):
        from diffusion_channel.torch_zip import index_checkpoint

        class Evil:
            def __reduce__(self):
                return (os.system, ("echo pwned",))

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "evil.bin"
            self._checkpoint(path, pickle.dumps(OrderedDict(x=Evil())), {})
            with self.assertRaises(pickle.UnpicklingError):
                index_checkpoint(path)

    def test_indexes_tensor_byte_ranges(self):
        from diffusion_channel.torch_zip import index_checkpoint

        # The opcodes torch.save emits for {"weight": storage[2:6].view(2, 2)}.
        state = (b"\x80\x02ccollections\nOrderedDict\n)R"
                 b"X\x06\x00\x00\x00weight"
                 b"ctorch._utils\n_rebuild_tensor_v2\n("
                 b"(X\x07\x00\x00\x00storagectorch\nFloatStorage\nX\x01\x00\x00\x000X\x03\x00\x00\x00cpuK\x06tQ"
                 b"K\x02K\x02K\x02\x86K\x02K\x01\x86\x89ccollections\nOrderedDict\n)RtR"
                 b"s.")
        values = np.arange(6, dtype="<f4")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "ok.bin"
            self._checkpoint(path, state, {"0": values.tobytes()})
            entry = index_checkpoint(path)["weight"]
            self.assertEqual((entry.shape, entry.dtype, entry.length), ((2, 2), "float32", 16))
            np.testing.assert_array_equal(np.fromfile(path, dtype="<f4", count=4, offset=entry.offset), values[2:])


if __name__ == "__main__":
    unittest.main()
