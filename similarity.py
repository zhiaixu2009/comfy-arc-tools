"""Lightweight comparison of scene layout, independent of the prompt and model."""

import cv2
import numpy as np


def _layout(image):
    frame = image[0, :, :, :3]
    if hasattr(frame, "detach"):
        frame = frame.detach().float().cpu().numpy()
    rgb = cv2.resize(np.asarray(frame, dtype=np.float32), (256, 256), interpolation=cv2.INTER_AREA)
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    gray = cv2.GaussianBlur(gray, (5, 5), 1)
    if not np.isfinite(gray).all() or np.std(gray) < 0.008:
        return None
    x = cv2.Sobel(gray, cv2.CV_32F, 1, 0)
    y = cv2.Sobel(gray, cv2.CV_32F, 0, 1)
    magnitude = cv2.magnitude(x, y)
    # Unsigned orientation channels keep edges even when contrast is reversed.
    # Saturating the local gradient strength limits the influence of high contrast.
    scale = np.maximum(magnitude, 1e-6)
    projections = cv2.merge((x, y, (x + y) * 0.707107, (x - y) * 0.707107))
    weights = np.maximum(np.abs(projections) / scale[..., None] - 0.7, 0)
    strength = magnitude / (magnitude + 0.07)
    features = weights * strength[..., None]
    fine = cv2.resize(features, (64, 64), interpolation=cv2.INTER_AREA)
    layout = cv2.GaussianBlur(fine, (5, 5), 0.75)
    # A small mark on an otherwise blank page or a single horizon gives
    # insufficient evidence to reduce a reference's contribution.
    energy = layout.sum(axis=(0, 1))
    if energy.max() > 0.92 * energy.sum() or np.mean(layout.max(axis=2) > 0.01) < 0.04:
        return None
    return layout


def _match(a, b):
    # Correlation subtracts uniform directional bias, including repeated facade lines.
    margin = 3
    window = b[margin:-margin, margin:-margin]
    # OpenCV returns 1 for constant templates with normalized correlation.
    if cv2.meanStdDev(window)[1].max() < 1e-5:
        return 0.0
    corr = cv2.matchTemplate(a, window, cv2.TM_CCOEFF_NORMED)
    return float(corr.max())


def _compare(a, b):
    fine = (_match(a, b) + _match(b, a)) * 0.5
    small_a = cv2.resize(a, (24, 24), interpolation=cv2.INTER_AREA)
    small_b = cv2.resize(b, (24, 24), interpolation=cv2.INTER_AREA)
    coarse = (_match(small_a, small_b) + _match(small_b, small_a)) * 0.5
    return 0.7 * fine + 0.3 * coarse


def score(base, reference):
    """Compare the first RGB frame of two ComfyUI image batches on the CPU."""
    a, b = _layout(base), _layout(reference)
    if a is None or b is None:
        return 0.0
    best = _compare(a, b)
    # The fraction retained bounds how much a partial overlap can contribute.
    for margin in (3, 6):
        retained = 1 - margin / 32
        if best >= retained:
            break
        for x, y in ((a, b), (b, a)):
            cropped = cv2.resize(x[margin:-margin, margin:-margin], (64, 64))
            best = max(best, _compare(cropped, y) * retained)
    return float(np.clip(best, 0.0, 1.0))
