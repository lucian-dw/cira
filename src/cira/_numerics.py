"""Pure-NumPy numerical primitives for deployment-owned image evaluation.

Avoids heavy runtime dependencies on scikit-image and scipy while matching
their reference definitions for box-window SSIM and 2D binary morphology.
"""
from __future__ import annotations

import numpy as np


def _uniform_filter(array: np.ndarray, size: int) -> np.ndarray:
    """Separable N-D box filter matching scipy.ndimage.uniform_filter(mode='reflect')."""
    out = np.asarray(array, dtype=np.float64)
    if size <= 1:
        return out.copy()
    pad = size // 2
    for axis in range(out.ndim):
        width = [(0, 0)] * out.ndim
        width[axis] = (pad, pad)
        padded = np.pad(out, width, mode="symmetric")
        n = out.shape[axis]
        sl = [slice(None)] * out.ndim
        sl[axis] = slice(0, n)
        acc = padded[tuple(sl)].copy()
        for offset in range(1, size):
            sl[axis] = slice(offset, offset + n)
            acc += padded[tuple(sl)]
        acc /= size
        out = acc
    return out


def structural_similarity(
    im1: np.ndarray,
    im2: np.ndarray,
    *,
    data_range: float,
    win_size: int = 7,
    use_sample_covariance: bool = True,
    full: bool = False,
) -> float | tuple[float, np.ndarray]:
    """Box-window SSIM matching skimage.metrics.structural_similarity defaults."""
    x = np.asarray(im1, dtype=np.float64)
    y = np.asarray(im2, dtype=np.float64)
    if x.shape != y.shape:
        raise ValueError("Input images must have the same dimensions.")
    if win_size % 2 != 1 or win_size < 3:
        raise ValueError("win_size must be an odd integer >= 3.")
    if any(dim < win_size for dim in x.shape):
        raise ValueError("win_size exceeds image extent.")

    n_points = win_size ** x.ndim
    cov_norm = n_points / (n_points - 1) if use_sample_covariance else 1.0

    ux = _uniform_filter(x, win_size)
    uy = _uniform_filter(y, win_size)
    uxx = _uniform_filter(x * x, win_size)
    uyy = _uniform_filter(y * y, win_size)
    uxy = _uniform_filter(x * y, win_size)

    vx = cov_norm * (uxx - ux * ux)
    vy = cov_norm * (uyy - uy * uy)
    vxy = cov_norm * (uxy - ux * uy)

    c1 = (0.01 * data_range) ** 2
    c2 = (0.03 * data_range) ** 2
    numerator = (2.0 * ux * uy + c1) * (2.0 * vxy + c2)
    denominator = (ux * ux + uy * uy + c1) * (vx + vy + c2)
    ssim_map = numerator / denominator

    pad = (win_size - 1) // 2
    crop = tuple(slice(pad, dim - pad) for dim in x.shape)
    mean_ssim = float(ssim_map[crop].mean())
    return (mean_ssim, ssim_map) if full else mean_ssim


def _sweep_rows(current: np.ndarray, mask: np.ndarray) -> np.ndarray:
    """Propagate True seeds horizontally across contiguous True runs in mask."""
    rows, cols = mask.shape
    mask_pad = np.zeros((rows, cols + 1), dtype=bool)
    mask_pad[:, :cols] = mask
    cur_pad = np.zeros((rows, cols + 1), dtype=bool)
    cur_pad[:, :cols] = current
    seg_id = np.cumsum(~mask_pad.ravel())
    counts = np.bincount(seg_id, weights=cur_pad.ravel())
    propagated = (counts[seg_id] > 0).reshape(rows, cols + 1)[:, :cols]
    return propagated & mask


def binary_propagation(seeds: np.ndarray, mask: np.ndarray) -> np.ndarray:
    """2D 4-connected geodesic dilation matching scipy.ndimage.binary_propagation."""
    mask_bool = np.asarray(mask, dtype=bool)
    if mask_bool.ndim != 2:
        raise ValueError("binary_propagation requires a 2D boolean mask")
    current = np.asarray(seeds, dtype=bool) & mask_bool
    if not current.any():
        return current
    while True:
        after_rows = _sweep_rows(current, mask_bool)
        after_cols = _sweep_rows(after_rows.T, mask_bool.T).T
        if np.array_equal(after_cols, current):
            return after_cols
        current = after_cols


def binary_erosion_box(mask: np.ndarray, window: int) -> np.ndarray:
    """2D box erosion matching scipy.ndimage.binary_erosion with ones(window, window)."""
    mask_bool = np.asarray(mask, dtype=bool)
    if mask_bool.ndim != 2:
        raise ValueError("binary_erosion_box requires a 2D boolean mask")
    if window <= 1:
        return mask_bool.copy()
    pad = window // 2
    rows, cols = mask_bool.shape
    padded = np.pad(mask_bool, pad, mode="constant", constant_values=False)
    horiz = padded[:, :cols].copy()
    for offset in range(1, window):
        horiz &= padded[:, offset:offset + cols]
    out = horiz[:rows, :].copy()
    for offset in range(1, window):
        out &= horiz[offset:offset + rows, :]
    return out
