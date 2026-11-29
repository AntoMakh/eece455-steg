import numpy as np

from image_analysis.local_lsb import SKIP_PIXELS
from image_analysis.residual_features import PREFIX_PIXELS, RESIDUAL_FEATURES, extract_residual_features


def test_signed_residual_tables_are_normalized_and_directional():
    rgb = np.tile(np.arange(128, dtype=np.uint8)[None, :, None], (160, 1, 3))
    features = extract_residual_features(rgb)
    assert len(features) == 150 and tuple(features) == RESIDUAL_FEATURES
    for channel in ("red", "green", "blue"):
        assert features[f"residual.{channel}.horizontal.1.1"] == 1.0
        assert features[f"residual.{channel}.vertical.0.0"] == 1.0
    reversed_features = extract_residual_features(rgb[:, ::-1].copy())
    assert reversed_features["residual.red.horizontal.-1.-1"] == 1.0


def test_header_and_pixels_beyond_the_prefix_cannot_change_residual_features():
    rgb = np.random.default_rng(459).integers(0, 256, (160, 128, 3), dtype=np.uint8)
    before = extract_residual_features(rgb)
    modified = rgb.copy().reshape(-1, 3)
    modified[:SKIP_PIXELS] ^= 255
    modified[SKIP_PIXELS + PREFIX_PIXELS:] ^= 255
    assert extract_residual_features(modified.reshape(rgb.shape)) == before
    for channel in ("red", "green", "blue"):
        for direction in ("horizontal", "vertical"):
            assert np.isclose(sum(value for name, value in before.items()
                                  if name.startswith(f"residual.{channel}.{direction}.")), 1.0)


def test_insufficient_support_is_explicit():
    assert extract_residual_features(np.zeros((32, 32, 3), np.uint8)) == {}
    assert extract_residual_features(np.zeros((32, 4096, 3), np.uint8)) == {}
