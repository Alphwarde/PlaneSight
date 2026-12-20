"""Image I/O helpers.

Images are handled as ``uint8`` numpy arrays in **RGB** (or **RGBA**) channel order,
the same convention used by zsteg and StegSolve, so channel names such as ``R`` mean what
people expect. Loading and saving go through Pillow, which (unlike OpenCV) handles
non-ASCII paths on Windows.
"""

from __future__ import annotations

import os

import numpy as np
from PIL import Image

LOSSLESS_EXTENSIONS = (".png", ".bmp", ".tif", ".tiff")


def load_image(path: str | os.PathLike) -> np.ndarray:
    """Load an image as a writable uint8 array of shape (H, W, 3) or (H, W, 4)."""
    with Image.open(path) as im:
        im.load()  # animated GIF/WebP: first frame
        mode = im.mode
        if mode.startswith("I") or mode == "F":
            # 16/32-bit grayscale: scale into 8 bits instead of clipping
            raw = np.asarray(im).astype(np.float64)
            top = raw.max() if raw.size else 0
            if top > 255:
                raw = raw / (65535.0 if top <= 65535 else top) * 255.0
            gray = np.clip(raw, 0, 255).astype(np.uint8)
            return np.stack([gray] * 3, axis=-1)
        transparent = (
            mode in ("RGBA", "LA", "PA", "La", "RGBa")
            or (mode in ("P", "RGB", "L") and "transparency" in im.info)
        )
        im = im.convert("RGBA" if transparent else "RGB")
        return np.array(im, dtype=np.uint8)  # np.array copies -> writable


def has_alpha(image: np.ndarray) -> bool:
    return image.ndim == 3 and image.shape[2] == 4


def to_rgb(image: np.ndarray) -> np.ndarray:
    """Return an (H, W, 3) view/copy regardless of the input layout."""
    if image.ndim == 2:
        return np.stack([image] * 3, axis=-1)
    if image.shape[2] == 1:
        return np.repeat(image, 3, axis=2)
    return image[:, :, :3]


def to_gray(image: np.ndarray) -> np.ndarray:
    """ITU-R BT.601 luma as uint8 (H, W)."""
    if image.ndim == 2:
        return image.copy()
    rgb = to_rgb(image).astype(np.float32)
    return (rgb[:, :, 0] * 0.299 + rgb[:, :, 1] * 0.587 + rgb[:, :, 2] * 0.114).astype(np.uint8)


def to_pil(image: np.ndarray) -> Image.Image:
    if image.ndim == 2:
        return Image.fromarray(image, "L")
    if image.shape[2] == 4:
        return Image.fromarray(image, "RGBA")
    return Image.fromarray(np.ascontiguousarray(image[:, :, :3]), "RGB")


def fit_for_display(image: np.ndarray, box: int) -> Image.Image:
    """Scale an array to fit a ``box`` x ``box`` square, as an RGB PIL image."""
    if image.ndim == 2:
        pil = Image.fromarray(image, "L").convert("RGB")
    else:
        pil = Image.fromarray(np.ascontiguousarray(to_rgb(image)), "RGB")
    w, h = pil.size
    scale = min(box / w, box / h)
    size = (max(1, round(w * scale)), max(1, round(h * scale)))
    # Shrink with area averaging; enlarge with nearest-neighbour so single pixels
    # (and therefore bit planes) stay crisp.
    resample = Image.Resampling.BOX if scale < 1 else Image.Resampling.NEAREST
    return pil.resize(size, resample)


def save_image(path: str | os.PathLike, image: np.ndarray, lossless_only: bool = True) -> None:
    """Save an array. With ``lossless_only`` (default) refuse formats that would destroy LSBs."""
    ext = os.path.splitext(str(path))[1].lower()
    if lossless_only and ext not in LOSSLESS_EXTENSIONS:
        raise ValueError(
            f"'{ext or '(no extension)'}' is lossy or unknown and would destroy hidden data. "
            f"Use one of: {', '.join(LOSSLESS_EXTENSIONS)}"
        )
    pil = to_pil(image)
    if ext in (".jpg", ".jpeg") and pil.mode == "RGBA":
        pil = pil.convert("RGB")
    pil.save(path)
