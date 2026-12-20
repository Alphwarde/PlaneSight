"""Stereogram tools: generate single-image random-dot stereograms (SIRDS) and reveal the
hidden depth map in an existing one."""

from __future__ import annotations

import numpy as np
from PIL import Image, ImageFilter

from . import lsb
from .imaging import to_gray, to_rgb

REVEAL_METHODS = ("shift", "depth", "anaglyph")


# ── helpers (numpy only) ─────────────────────────────────────────────────────

def _normalise(a: np.ndarray) -> np.ndarray:
    """Stretch to 0..255 uint8; flat input becomes all zeros."""
    a = a.astype(np.float32)
    lo, hi = float(a.min()), float(a.max())
    if hi - lo < 1e-9:
        return np.zeros(a.shape, dtype=np.uint8)
    return ((a - lo) / (hi - lo) * 255.0).astype(np.uint8)


def _box_blur(a: np.ndarray, k: int) -> np.ndarray:
    """Mean filter with an odd ``k`` x ``k`` window using an integral image."""
    r = k // 2
    padded = np.pad(a.astype(np.float64), r, mode="edge")
    c = np.cumsum(np.cumsum(padded, axis=0), axis=1)
    c = np.pad(c, ((1, 0), (1, 0)))
    s = c[k:, k:] - c[:-k, k:] - c[k:, :-k] + c[:-k, :-k]
    return (s / (k * k)).astype(np.float32)


def _sobel_magnitude(gray: np.ndarray) -> np.ndarray:
    g = np.pad(gray.astype(np.float32), 1, mode="edge")
    gx = (g[:-2, 2:] + 2 * g[1:-1, 2:] + g[2:, 2:]) - (g[:-2, :-2] + 2 * g[1:-1, :-2] + g[2:, :-2])
    gy = (g[2:, :-2] + 2 * g[2:, 1:-1] + g[2:, 2:]) - (g[:-2, :-2] + 2 * g[:-2, 1:-1] + g[:-2, 2:])
    return np.hypot(gx, gy)


def _gaussian(a: np.ndarray, radius: float) -> np.ndarray:
    return np.asarray(Image.fromarray(a, "L").filter(ImageFilter.GaussianBlur(radius)))


# ── depth maps ───────────────────────────────────────────────────────────────

def image_to_depth(image: np.ndarray) -> np.ndarray:
    """Rough depth map from edge strength - turns an ordinary picture into something a
    stereogram can encode (edges 'pop out')."""
    gray = _gaussian(to_gray(image), 2.0)
    magnitude = _normalise(_sobel_magnitude(gray))
    return _normalise(_gaussian(magnitude, 8.0))


def gray_to_depth(image: np.ndarray) -> np.ndarray:
    """Use the picture's brightness directly as depth (white = near)."""
    return to_gray(image)


# ── generation ───────────────────────────────────────────────────────────────

def generate_stereogram(depth_map: np.ndarray, pattern_width: int = 100,
                        invert_depth: bool = False, seed: int | None = None) -> np.ndarray:
    """Build an RGB SIRDS from a depth map (white = near, black = far)."""
    depth = to_gray(depth_map).astype(np.float32) / 255.0
    if invert_depth:
        depth = 1.0 - depth
    h, w = depth.shape
    pw = int(pattern_width)
    if pw < 8:
        raise ValueError("pattern width must be at least 8 pixels")
    if pw >= w:
        raise ValueError(f"pattern width ({pw}) must be smaller than the image width ({w})")

    rng = np.random.default_rng(seed)
    pattern = rng.integers(0, 256, (h, pw, 3), dtype=np.uint8)
    out = np.zeros((h, w, 3), dtype=np.uint8)
    out[:, :pw] = pattern

    max_shift = pw // 4
    shifts = (depth * max_shift).astype(np.int32)
    rows = np.arange(h)
    for x in range(pw, w):
        # near pixels copy from a point closer to them -> smaller separation -> appear nearer
        src = x - pw + shifts[:, x]
        out[:, x] = out[rows, src]
    return out


# ── revealing ────────────────────────────────────────────────────────────────

def reveal_stereogram(stereogram: np.ndarray, shift: int = 0, method: str = "shift") -> np.ndarray:
    """Expose the hidden depth image of a stereogram. Returns an (H, W, 3) RGB array.

    * ``shift``    - |I(x) - I(x - s)|; regions that repeat at distance ``s`` turn black.
                     ``shift`` is the pattern width if known (auto-guessed when 0).
    * ``depth``    - tries every plausible separation and shows the best match per pixel,
                     which recovers the depth map itself.
    * ``anaglyph`` - red/cyan split of the image against a shifted copy of itself.
    * ``avg``      - legacy alias for ``depth``.
    """
    if method == "avg":
        method = "depth"
    if method not in REVEAL_METHODS:
        raise ValueError(f"unknown method '{method}' (use one of {', '.join(REVEAL_METHODS)})")
    rgb = to_rgb(lsb.as_array(stereogram))
    gray = to_gray(rgb).astype(np.float32)
    h, w = gray.shape
    s_default = max(w // 8, 10)

    if method == "shift":
        s = int(shift) if int(shift) > 0 else s_default
        diff = np.abs(gray - np.roll(gray, s, axis=1))
        out = _normalise(diff)
        return np.stack([out] * 3, axis=-1)

    if method == "depth":
        if int(shift) > 0:
            pw = int(shift)
            lo, hi = max(1, pw - pw // 4 - 1), pw + 1
        else:
            lo, hi = max(4, w // 16), max(8, w // 3)
        hi = min(hi, w - 1)
        best_cost = np.full((h, w), np.inf, dtype=np.float32)
        best_s = np.full((h, w), lo, dtype=np.float32)
        for s in range(lo, hi + 1):
            cost = _box_blur(np.abs(gray - np.roll(gray, s, axis=1)), 5)
            better = cost < best_cost
            best_cost[better] = cost[better]
            best_s[better] = s
        out = _normalise(hi - best_s)  # small separation = near = bright
        return np.stack([out] * 3, axis=-1)

    s = int(shift) if int(shift) > 0 else s_default
    right = np.roll(rgb, s, axis=1)
    return np.stack([rgb[:, :, 0], right[:, :, 1], right[:, :, 2]], axis=-1)
