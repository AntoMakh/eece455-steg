"""Transport and end-to-end tests; no model download required."""

import io
import json
from pathlib import Path
import tempfile
from unittest.mock import patch

import numpy as np
from PIL import Image
import pytest

from common.errors import AuthenticationFailure
from diffusion_channel import lsb_pipeline as pipeline, noise_stego
from image_stego import hide_lsb, recover_lsb
from image_stego.errors import CapacityError, InvalidImageError, PacketError
from test_diffusion_noise_stego import analytic_model


def carrier(height=100, width=100):
    return np.random.default_rng(42).integers(0, 256, (height, width, 3), dtype=np.uint8)


def test_preserves_every_native_byte_and_only_changes_carrier_lsbs():
    cover = carrier()
    original = cover.copy()
    native = np.arange(pipeline.NATIVE_BYTES, dtype=np.uint16).astype(np.uint8).reshape(32, 32, 3)
    generated = noise_stego.HideResult(np.zeros((512, 512, 3), np.uint8), native, 1, {"original": True})
    rng = np.random.default_rng(9)
    key = bytes(32)
    with patch.object(noise_stego, "hide_message", return_value=generated) as hide:
        result = pipeline.hide_message(cover, b"secret", key, model="model", max_attempts=2, rng=rng)
    hide.assert_called_once_with(b"secret", key, model="model", max_attempts=2, rng=rng)
    np.testing.assert_array_equal(cover, original)
    np.testing.assert_array_equal(result.image & 254, cover & 254)
    np.testing.assert_array_equal(pipeline.extract_native(result.image), native)
    assert recover_lsb(result.image) == pipeline.MAGIC + native.tobytes()
    assert result.metadata["diffusion_layer"] == generated.metadata
    end = (8 + pipeline.PAYLOAD_BYTES) * 8
    np.testing.assert_array_equal(result.image.reshape(-1)[end:], cover.reshape(-1)[end:])


@pytest.mark.parametrize("message", [b"meet at noon", "Hello مرحبا".encode(), bytes(range(pipeline.MAX_MESSAGE_BYTES))])
def test_round_trip_through_png_and_unchanged_diffusion(message):
    key = bytes(range(32))
    model = analytic_model()
    result = pipeline.hide_message(carrier(), message, key, model=model, rng=np.random.default_rng(5))
    with Image.open(io.BytesIO(noise_stego.encode_png(result.image))) as png:
        reloaded = np.asarray(png.convert("RGB"))
    np.testing.assert_array_equal(pipeline.extract_native(reloaded), result.native)
    assert pipeline.reveal_message(reloaded, key, model=model) == message
    with pytest.raises(AuthenticationFailure):
        pipeline.reveal_message(reloaded, bytes(32), model=model)


def test_capacity_and_invalid_carrier_fail_before_generation():
    with patch.object(noise_stego, "hide_message") as hide:
        with pytest.raises(CapacityError):
            pipeline.hide_message(carrier(90, 90), b"x", bytes(32))
        with pytest.raises(InvalidImageError):
            pipeline.hide_message(np.zeros((100, 100), np.uint8), b"x", bytes(32))
        hide.assert_not_called()


@pytest.mark.parametrize("payload", [b"ordinary LSB message", pipeline.MAGIC, b"BAD!" + bytes(pipeline.NATIVE_BYTES)])
def test_rejects_other_lsb_payloads_before_diffusion(payload):
    with patch.object(noise_stego, "reveal_message") as reveal:
        with pytest.raises(PacketError):
            pipeline.reveal_message(hide_lsb(carrier(), payload), bytes(32))
        reveal.assert_not_called()


def test_unframed_carrier_is_rejected():
    with pytest.raises(PacketError):
        pipeline.extract_native(np.zeros((100, 100, 3), np.uint8))


def test_cli_hide_and_reveal(capsys):
    model = analytic_model()
    with tempfile.TemporaryDirectory() as directory:
        source = Path(directory) / "cover.png"
        output = Path(directory) / "stego.png"
        Image.fromarray(carrier()).save(source)
        with patch.object(noise_stego, "_pretrained_model", return_value=model):
            pipeline.main(["hide", "--carrier", str(source), "--message", "hello", "--output", str(output)])
            report = json.loads(capsys.readouterr().out)
            assert output.is_file()
            assert len(bytes.fromhex(report["key"])) == 32
            pipeline.main(["reveal", "--image", str(output), "--key", report["key"]])
            assert json.loads(capsys.readouterr().out) == {"message": "hello"}


def test_cli_rejects_lossy_output_and_invalid_key():
    with pytest.raises(SystemExit):
        pipeline.main(["hide", "--carrier", "cover.png", "--message", "x", "--output", "out.jpg"])
    with pytest.raises(SystemExit):
        pipeline.main(["reveal", "--image", "unused.png", "--key", "bad"])
