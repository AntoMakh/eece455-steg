"""Regional pixel statistics for blind detection of sequential RGB LSB replacement."""

import math

import numpy as np

WINDOW_PIXELS = (128, 512, 2_048, 8_192)
SKIP_PIXELS = 32  # Exclude the pixels occupied by the RGB LSB packet header.
MIN_PIXELS = SKIP_PIXELS + 2 * WINDOW_PIXELS[-1]
CHANNELS = ("red", "green", "blue")


def extract_local_features(rgb: np.ndarray) -> dict[str, float]:
    """Compare the first region after the header with the next equally sized region."""
    if rgb.ndim != 3 or rgb.shape[2] != 3 or rgb.dtype != np.uint8 or rgb.size // 3 < MIN_PIXELS:
        raise ValueError(f"Use an RGB uint8 image with at least {MIN_PIXELS:,} pixels.")

    pixels = rgb.reshape(-1, 3)[SKIP_PIXELS:MIN_PIXELS]
    # Exclude comparisons across row boundaries. Eligibility depends only on
    # the upper seven bits, which LSB replacement leaves intact.
    same_row = (np.arange(SKIP_PIXELS + 1, MIN_PIXELS) % rgb.shape[1]) != 0
    eligible = ((pixels[:-1] >> 1) == (pixels[1:] >> 1)) & same_row[:, None]
    different = ((pixels[:-1] ^ pixels[1:]) & 1) != 0
    flips = eligible & different
    features = {}
    for size in WINDOW_PIXELS:
        windows = (slice(0, size - 1), slice(size, 2 * size - 1))
        a, b = (eligible[window].sum(axis=0) for window in windows)
        x, y = (flips[window].sum(axis=0) for window in windows)
        # A little smoothing keeps sparse or constant regions finite.
        head, reference = (x + 1) / (a + 2), (y + 1) / (b + 2)
        for i, channel in enumerate(CHANNELS):
            features[f"{size}.{channel}.head"] = float(head[i])
            features[f"{size}.{channel}.delta"] = float(head[i] - reference[i])
        n, m = int(a.sum()), int(b.sum())
        features[f"{size}.support"] = (n + m) / (6 * (size - 1))
        score = 0.0
        if min(n, m) >= 32:
            p = (int(x.sum() + y.sum()) + 1) / (n + m + 2)
            difference = int(x.sum()) / n - int(y.sum()) / m
            score = difference / math.sqrt(p * (1 - p) * (1 / n + 1 / m))
        features[f"{size}.contrast"] = score
    return features


def local_statistic(features: dict[str, float]) -> float:
    """Return the strongest regional contrast, with empirical calibration required."""
    return max(features[f"{size}.contrast"] for size in WINDOW_PIXELS)
