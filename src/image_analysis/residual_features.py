"""Local residual co-occurrences for blind sequential LSB detection."""

import numpy as np

from .local_lsb import CHANNELS, MIN_PIXELS, SKIP_PIXELS

PREFIX_PIXELS = 8192
RESIDUAL_FEATURES = tuple(
    f"residual.{channel}.{direction}.{first}.{second}"
    for channel in CHANNELS for direction in ("horizontal", "vertical")
    for first in range(-2, 3) for second in range(-2, 3)
)


def extract_residual_features(rgb):
    """Count consecutive differences whose three pixels lie inside the prefix.

    Each orientation/channel table is normalized separately. Empty support
    returns no features so the learned detector can report not_applicable.
    Pixel arithmetic is signed before subtraction to avoid uint8 wraparound.
    """
    if rgb.dtype != np.uint8 or rgb.ndim != 3 or rgb.shape[2] != 3 or rgb.size // 3 < MIN_PIXELS:
        return {}
    width = rgb.shape[1]
    end = SKIP_PIXELS + PREFIX_PIXELS
    rows = (end + width - 1) // width
    pixels = rgb[:rows].astype(np.int16)
    positions = np.arange(rows * width).reshape(rows, width)
    selected = (positions >= SKIP_PIXELS) & (positions < end)
    values = []
    for channel in range(3):
        plane = pixels[:, :, channel]
        for axis in (1, 0):
            residuals = np.clip(np.diff(plane, axis=axis), -2, 2) + 2
            if axis == 1:
                valid = selected[:, :-2] & selected[:, 1:-1] & selected[:, 2:]
                pairs = residuals[:, :-1] * 5 + residuals[:, 1:]
            else:
                valid = selected[:-2] & selected[1:-1] & selected[2:]
                pairs = residuals[:-1] * 5 + residuals[1:]
            if not valid.any():
                return {}
            counts = np.bincount(pairs[valid], minlength=25)
            values.extend((counts / counts.sum()).tolist())
    return dict(zip(RESIDUAL_FEATURES, values))
