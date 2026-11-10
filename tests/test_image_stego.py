import io
import base64
import json
import re

import numpy as np
import pytest
from PIL import Image

from image_stego import (AuthenticationError, CapacityError, PacketError,
                         decrypt_packet, encrypt_packet, fourier_capacity,
                         generate_key, hide_fourier, hide_lsb, recover_fourier,
                         recover_lsb)
from image_stego.samples import write_sample
from image_stego.web import app


def carrier(height=512, width=512, seed=3):
    rng = np.random.default_rng(seed)
    return rng.integers(20, 236, (height, width, 3), dtype=np.uint8)


def reloaded(image):
    buffer = io.BytesIO()
    Image.fromarray(image, "RGB").save(buffer, format="PNG")
    return np.asarray(Image.open(io.BytesIO(buffer.getvalue())).convert("RGB"))


def test_packet_roundtrip_tamper_wrong_key_and_version():
    key = generate_key()
    packet = encrypt_packet(b"binary\x00message", key)
    assert decrypt_packet(packet, key) == b"binary\x00message"
    with pytest.raises(AuthenticationError):
        decrypt_packet(packet, generate_key())
    tampered = bytearray(packet)
    tampered[-1] ^= 1
    with pytest.raises(AuthenticationError):
        decrypt_packet(bytes(tampered), key)
    with pytest.raises(PacketError):
        decrypt_packet(packet[:4] + b"\x02" + packet[5:], key)


@pytest.mark.parametrize("hide,recover", [(hide_lsb, recover_lsb), (hide_fourier, recover_fourier)])
def test_png_roundtrip_encrypted(hide, recover):
    image = carrier()
    original = image.copy()
    key = generate_key()
    packet = encrypt_packet("Hello, Lea — مرحبا!".encode(), key)
    stego = hide(image, packet)
    assert np.array_equal(image, original)
    assert stego.dtype == np.uint8 and stego.shape == image.shape
    assert decrypt_packet(recover(reloaded(stego)), key) == "Hello, Lea — مرحبا!".encode()


def test_fourier_capacity_and_corrupt_frame():
    image = carrier(64, 64)
    assert fourier_capacity(image) == 0
    with pytest.raises(CapacityError):
        hide_fourier(image, b"too large")
    with pytest.raises(PacketError):
        recover_fourier(image)


def test_lsb_capacity_and_corrupt_frame():
    image = carrier(16, 16)
    with pytest.raises(CapacityError):
        hide_lsb(image, bytes(100))
    stego = hide_lsb(carrier(), b"payload")
    stego[0, 0, 0] ^= 1
    with pytest.raises(PacketError):
        recover_lsb(stego)


@pytest.mark.parametrize("seed", [0, 1, 2, 3, 4, 5, 6, 7, 8, 9])
def test_fourier_many_png_roundtrips(seed):
    packet = encrypt_packet(bytes(range(48)), generate_key())
    assert recover_fourier(reloaded(hide_fourier(carrier(seed=seed), packet))) == packet


def test_fourier_cropped_size_and_near_saturated():
    image = carrier(519, 515)
    image[:32, :, 2] = 249
    packet = encrypt_packet(b"test", generate_key())
    assert recover_fourier(reloaded(hide_fourier(image, packet))) == packet


@pytest.mark.parametrize("value", [0, 1, 254, 255])
def test_fourier_extreme_flat_covers(value):
    image = np.full((512, 512, 3), value, dtype=np.uint8)
    packet = encrypt_packet(b"flat cover", generate_key())
    assert recover_fourier(reloaded(hide_fourier(image, packet))) == packet


def test_authenticated_corruption_inside_lsb_image():
    key = generate_key()
    stego = hide_lsb(carrier(), encrypt_packet(b"secret", key))
    flat = stego.reshape(-1)
    flat[(8 + 20) * 8] ^= 1  # after frame header, inside encrypted packet
    with pytest.raises(AuthenticationError):
        decrypt_packet(recover_lsb(stego), key)


def test_sample_public_and_private_records(tmp_path):
    image = carrier()
    record = write_sample(image, b"team handoff", tmp_path, "cover-1", "train")
    public = json.loads((tmp_path / "image_stego.jsonl").read_text())
    private = json.loads((tmp_path / "image_stego.private.jsonl").read_text())
    assert record == public and "key_hex" not in public
    assert "team handoff" not in json.dumps(public)
    saved = np.asarray(Image.open(tmp_path / record["path"]).convert("RGB"))
    assert decrypt_packet(recover_fourier(saved), bytes.fromhex(private["key_hex"])) == b"team handoff"


@pytest.mark.parametrize("method,visual_label", [("fourier", "Fourier spectrum"), ("lsb", "LSB bit plane")])
def test_web_hide_recover_and_bad_key(method, visual_label):
    buffer = io.BytesIO()
    Image.fromarray(carrier(), "RGB").save(buffer, "PNG")
    with app.test_client() as client:
        response = client.post("/hide", data={"image": (io.BytesIO(buffer.getvalue()), "cover.png"),
                                               "message": "web roundtrip", "method": method})
        assert response.status_code == 200
        page = response.get_data(as_text=True)
        assert visual_label in page
        assert "Image comparison" in page and "Encrypted packet" in page
        assert "Changed pixels" in page or "Embedded FFT blocks" in page
        assert page.count("data:image/png;base64,") >= 7
        key = re.search(r"<code>([0-9a-f]{64})</code>", page).group(1)
        png = base64.b64decode(re.search(r"data:image/png;base64,([A-Za-z0-9+/=]+)", page).group(1))
        recovered = client.post("/recover", data={"image": (io.BytesIO(png), "stego.png"),
                                                 "key": key, "method": method})
        assert recovered.status_code == 200 and "web roundtrip" in recovered.get_data(as_text=True)
        bad = client.post("/recover", data={"image": (io.BytesIO(png), "stego.png"),
                                           "key": "00" * 32, "method": method})
        assert bad.status_code == 400 and b"wrong key" in bad.data
