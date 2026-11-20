"""Small residual/frequency feature set for the image-analysis baseline."""

import numpy as np

from image_stego.fourier import BLOCK, COEFFICIENT

FOURIER_RESIDUAL_FEATURES = (
    "blue.horizontal.absolute_mean", "blue.vertical.absolute_mean", "blue.fft_2_1.mean", "blue.fft_2_1.std",
)


def extract_fourier_residuals(image):
    """Get the shared residual features used by the Fourier model."""
    blue = image[:, :, 2].astype(np.float64)
    height, width = blue.shape
    rows, columns = height // BLOCK, width // BLOCK
    cropped = blue[:rows * BLOCK, :columns * BLOCK]
    blocks = cropped.reshape(rows, BLOCK, columns, BLOCK).transpose(0, 2, 1, 3)
    spectrum = np.fft.fft2(blocks, axes=(-2, -1))
    row, column = COEFFICIENT
    energy = np.log1p(np.abs(spectrum[:, :, row, column]))
    return dict(zip(FOURIER_RESIDUAL_FEATURES, (
        float(np.abs(np.diff(blue, axis=1)).mean()),
        float(np.abs(np.diff(blue, axis=0)).mean()),
        float(energy.mean()), float(energy.std()),
    )))


def extract_features(image):
    """Return named finite measurements, without using payload headers or keys."""
    values = {}
    for channel, name in enumerate(("red", "green", "blue")):
        plane = image[:, :, channel].astype(np.float64)
        horizontal = np.diff(plane, axis=1)
        vertical = np.diff(plane, axis=0)
        values[f"{name}.std"] = float(plane.std())
        values[f"{name}.lsb_fraction"] = float((image[:, :, channel] & 1).mean())
        for direction, residual in (("horizontal", horizontal), ("vertical", vertical)):
            values[f"{name}.{direction}.absolute_mean"] = float(np.abs(residual).mean())
            counts = np.bincount(np.clip(residual, -4, 4).astype(np.int64).ravel() + 4, minlength=9)
            for index, fraction in enumerate(counts / counts.sum()):
                values[f"{name}.{direction}.residual_{index - 4}"] = float(fraction)
            bits = image[:, :, channel] & 1
            neighbors = np.diff(bits.astype(np.int16), axis=1 if direction == "horizontal" else 0)
            values[f"{name}.{direction}.lsb_disagreement"] = float((neighbors != 0).mean())

        histogram = np.bincount(image[:, :, channel].ravel(), minlength=256).astype(np.float64)
        pairs = histogram.reshape(128, 2)
        totals = pairs.sum(axis=1)
        populated = totals >= 10
        equalization = ((pairs[populated, 0] - pairs[populated, 1]) ** 2 / totals[populated])
        values[f"{name}.pair_equalization"] = float(equalization.mean()) if equalization.size else 0.0

    height, width = image.shape[:2]
    blue = image[:height // 8 * 8, :width // 8 * 8, 2].astype(np.float64)
    blocks = blue.reshape(height // 8, 8, width // 8, 8).transpose(0, 2, 1, 3)
    spectrum = np.fft.fft2(blocks, axes=(-2, -1))
    magnitude = np.abs(spectrum)
    for row, column in ((0, 1), (1, 0), (1, 1), (2, 1), (2, 2), (3, 3)):
        coefficients = magnitude[:, :, row, column]
        values[f"blue.fft_{row}_{column}.mean"] = float(np.log1p(coefficients).mean())
        values[f"blue.fft_{row}_{column}.std"] = float(np.log1p(coefficients).std())
    return values
