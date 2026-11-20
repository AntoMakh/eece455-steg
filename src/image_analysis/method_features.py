"""Blind pixel measurements for the supported image embedding families."""

import numpy as np

from image_stego.fourier import BLOCK, COEFFICIENT, OFFSET, PERIOD, REPETITIONS
from image_stego.framing import FRAME_HEADER_SIZE

from .local_lsb import MIN_PIXELS, SKIP_PIXELS, extract_local_features, local_statistic

LSB_WINDOWS = (128, 256, 512, 2048, 8192)
FFT_WINDOWS = (256, 768, 1536, 3072)
FFT_SKIP_BLOCKS = FRAME_HEADER_SIZE * 8 * REPETITIONS
FFT_MIN_BLOCKS = FFT_SKIP_BLOCKS + FFT_WINDOWS[0]

_Y, _X = np.indices((BLOCK, BLOCK))
_KERNEL = np.cos(2 * np.pi * (COEFFICIENT[0] * _Y + COEFFICIENT[1] * _X) / BLOCK)


def _pair_balance(pixels):
    statistic, support = 0., 0
    for plane in pixels.T:
        pairs = np.bincount(plane, minlength=256).reshape(-1, 2)
        totals = pairs.sum(axis=1)
        eligible = totals >= 10
        differences = pairs[eligible, 0] - pairs[eligible, 1]
        statistic += np.sum(differences ** 2 / totals[eligible])
        support += int(eligible.sum())
    return -float(statistic / support) if support >= 8 else None


def _rs_score(rgb, groups):
    width = rgb.shape[1] // 4 * 4
    blocks = rgb[:, :width].reshape(-1, 4, 3)[SKIP_PIXELS // 4:][:groups].astype(np.int16)
    base = np.abs(np.diff(blocks, axis=1)).sum(axis=1)
    gaps = []
    for direction in (1, -1):
        flipped = blocks.copy()
        selected = flipped[:, ::2]
        selected[:] = ((selected + (direction == -1)) ^ 1) - (direction == -1)
        change = np.abs(np.diff(flipped, axis=1)).sum(axis=1) - base
        gaps.append(float(np.sign(change).mean()))
    return abs(gaps[1]) - abs(gaps[0])


def lsb_measurements(rgb):
    """Return Pearson pair balance and RS contrast on supported RGB images."""
    pixels = rgb.reshape(-1, 3)[SKIP_PIXELS:]
    windows = {
        f"prefix_{size}": _pair_balance(pixels[:size]) for size in LSB_WINDOWS if len(pixels) >= size
    }
    windows["whole"] = _pair_balance(pixels)
    scores = [score for score in windows.values() if score is not None]
    rs = {
        str(size): _rs_score(rgb, size // 4)
        for size in (256, 1024, 8192) if len(pixels) >= size
    }
    return {
        "lsb_chi2": (max(scores, default=None), windows),
        "lsb_rs": (max(rs.values(), default=None), rs),
        "lsb_regional": (local_statistic(extract_local_features(rgb)) if len(pixels) + SKIP_PIXELS >= MIN_PIXELS
                         else None, {}),
    }


def fourier_measurements(rgb):
    """Measure alignment with the grid without decoding coefficients into a packet."""
    rows, columns = (side // BLOCK for side in rgb.shape[:2])
    if rows * columns < FFT_MIN_BLOCKS:
        return None
    blocks = rgb[:rows * BLOCK, :columns * BLOCK].reshape(rows, BLOCK, columns, BLOCK, 3)
    coefficients = np.einsum("rxcyd,xy->rcd", blocks, _KERNEL, dtype=np.float64).reshape(-1, 3)
    lattice = (coefficients[FFT_SKIP_BLOCKS:] - OFFSET) / (PERIOD / 2)
    alignment = np.cos(2 * np.pi * lattice)
    features = {}
    contrasts = []
    for window in FFT_WINDOWS:
        count = min(window, len(alignment))
        start = alignment[:count].mean(axis=0)
        # Use a disjoint later region whenever the image has enough blocks.
        remaining = alignment[count:]
        later = remaining[-count:, 2].mean() if len(remaining) >= FFT_WINDOWS[0] else start[2]
        channel_contrast = start[2] - start[:2].mean()
        later_contrast = start[2] - later
        features.update({
            f"fft.{window}.blue_alignment": float(start[2]),
            f"fft.{window}.channel_contrast": float(channel_contrast),
            f"fft.{window}.later_contrast": float(later_contrast),
        })
        contrasts.append(min(float(start[2]), float(channel_contrast)))
    return max(contrasts), features, lattice[:, 2] % 1
