"""Regional pixel statistics for blind detection of sequential RGB LSB replacement."""

import math

import numpy as np

WINDOW_PIXELS = (128, 512, 2_048, 8_192)
SKIP_PIXELS = 32  # Exclude the pixels occupied by the RGB LSB packet header.
MIN_PIXELS = SKIP_PIXELS + 2 * WINDOW_PIXELS[-1]
CHANNELS = ("red", "green", "blue")
DISTANT_REFERENCE_START = 3 * WINDOW_PIXELS[-1]
DISTANT_REFERENCE_END = DISTANT_REFERENCE_START + WINDOW_PIXELS[-1]


def _neighbor_flags(pixels, offset, width):
    # Exclude comparisons across row boundaries. Eligibility depends only on
    # the upper seven bits, which LSB replacement leaves intact.
    same_row = np.arange(offset + 1, offset + len(pixels)) % width != 0
    eligible = ((pixels[:-1] >> 1) == (pixels[1:] >> 1)) & same_row[:, None]
    return eligible, eligible & (((pixels[:-1] ^ pixels[1:]) & 1) != 0)


def _contrast(a, b, x, y):
    n, m = int(a.sum()), int(b.sum())
    if min(n, m) < 32:
        return 0.0
    x, y = int(x.sum()), int(y.sum())
    p = (x + y + 1) / (n + m + 2)
    difference = x / n - y / m
    return difference / math.sqrt(p * (1 - p) * (1 / n + 1 / m))


def extract_local_features(rgb: np.ndarray) -> dict[str, float]:
    """Compare the first region after the header with the next equally sized region."""
    if rgb.ndim != 3 or rgb.shape[2] != 3 or rgb.dtype != np.uint8 or rgb.size // 3 < MIN_PIXELS:
        raise ValueError(f"Use an RGB uint8 image with at least {MIN_PIXELS:,} pixels.")

    pixels = rgb.reshape(-1, 3)[SKIP_PIXELS:MIN_PIXELS]
    eligible, flips = _neighbor_flags(pixels, SKIP_PIXELS, rgb.shape[1])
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
        features[f"{size}.support"] = (int(a.sum()) + int(b.sum())) / (6 * (size - 1))
        features[f"{size}.contrast"] = _contrast(a, b, x, y)
    return features


def local_statistic(features: dict[str, float]) -> float:
    """Return the strongest regional contrast, with empirical calibration required."""
    return max(features[f"{size}.contrast"] for size in WINDOW_PIXELS)


def distant_reference_contrast(rgb: np.ndarray) -> float:
    """Compare the largest prefix window with an equally sized later window."""
    if rgb.size // 3 < DISTANT_REFERENCE_END:
        raise ValueError(f"The distant reference needs at least {DISTANT_REFERENCE_END:,} pixels.")
    pixels = rgb.reshape(-1, 3)
    width = rgb.shape[1]
    head_end = SKIP_PIXELS + WINDOW_PIXELS[-1]
    a, x = _neighbor_flags(pixels[SKIP_PIXELS:head_end], SKIP_PIXELS, width)
    b, y = _neighbor_flags(pixels[DISTANT_REFERENCE_START:DISTANT_REFERENCE_END], DISTANT_REFERENCE_START, width)
    return _contrast(a.sum(axis=0), b.sum(axis=0), x.sum(axis=0), y.sum(axis=0))


def distant_reference_statistic(rgb: np.ndarray, local_features: dict[str, float]) -> float:
    """Use a later reference for the largest window and adjacent ones for smaller windows."""
    return max(distant_reference_contrast(rgb), *(local_features[f"{size}.contrast"] for size in WINDOW_PIXELS[:-1]))
