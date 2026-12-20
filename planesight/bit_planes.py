"""Bit-plane extraction and colour filters (StegSolve-style)."""

from __future__ import annotations

import numpy as np

from . import lsb
from .imaging import to_gray

CHANNEL_NAMES = {0: "Red", 1: "Green", 2: "Blue", 3: "Alpha", "gray": "Grayscale"}

FILTER_MODES = ["full", "red", "green", "blue", "gray", "invert", "xor_rg", "xor_rb", "xor_gb"]


def get_bit_plane(image: np.ndarray, channel: int | str, bit: int) -> np.ndarray:
    """One bit plane as a black/white (0/255) uint8 image of shape (H, W).

    ``channel`` is 0=R, 1=G, 2=B, 3=A or ``"gray"``; ``bit`` runs from 0 (LSB) to 7 (MSB).
    """
    if not 0 <= int(bit) <= 7:
        raise ValueError("bit must be between 0 and 7")
    arr = lsb.as_array(image)
    if channel == "gray":
        plane = to_gray(arr)
    else:
        if channel == 3 and arr.shape[2] < 4:
            raise ValueError("this image has no alpha channel")
        plane = arr[:, :, int(channel)]
    return (((plane >> int(bit)) & 1) * 255).astype(np.uint8)


def get_channel(image: np.ndarray, channel: int | str) -> np.ndarray:
    """A single channel as a full-range grayscale image."""
    arr = lsb.as_array(image)
    if channel == "gray":
        return to_gray(arr)
    if channel == 3 and arr.shape[2] < 4:
        raise ValueError("this image has no alpha channel")
    return arr[:, :, int(channel)].copy()


def apply_color_filter(image: np.ndarray, mode: str) -> np.ndarray:
    """StegSolve-like colour views. Always returns an (H, W, 3) RGB array."""
    rgb = lsb.as_array(image)[:, :, :3]
    r, g, b = rgb[:, :, 0], rgb[:, :, 1], rgb[:, :, 2]

    def gray3(plane: np.ndarray) -> np.ndarray:
        return np.stack([plane] * 3, axis=-1)

    if mode == "full":
        return rgb.copy()
    if mode in ("red", "green", "blue"):
        out = np.zeros_like(rgb)
        i = ("red", "green", "blue").index(mode)
        out[:, :, i] = rgb[:, :, i]
        return out
    if mode in ("red_gray", "green_gray", "blue_gray"):
        return gray3(rgb[:, :, ("red_gray", "green_gray", "blue_gray").index(mode)])
    if mode == "gray":
        return gray3(to_gray(rgb))
    if mode == "invert":
        return 255 - rgb
    if mode == "xor_rg":
        return gray3(r ^ g)
    if mode == "xor_rb":
        return gray3(r ^ b)
    if mode == "xor_gb":
        return gray3(g ^ b)
    raise ValueError(f"unknown filter '{mode}'")


def xor_images(img1: np.ndarray, img2: np.ndarray) -> np.ndarray:
    """XOR two images; the second is resized (nearest neighbour) to the first one's size."""
    a = lsb.as_array(img1)[:, :, :3]
    b = lsb.as_array(img2)[:, :, :3]
    if b.shape[:2] != a.shape[:2]:
        ys = np.arange(a.shape[0]) * b.shape[0] // a.shape[0]
        xs = np.arange(a.shape[1]) * b.shape[1] // a.shape[1]
        b = b[ys][:, xs]
    return np.bitwise_xor(a, b)


def get_all_plane_labels(include_alpha: bool = False) -> list[tuple]:
    """``(label, channel, bit)`` for every plane, MSB first, ending with grayscale."""
    labels = []
    channels = [(0, "Red"), (1, "Green"), (2, "Blue")]
    if include_alpha:
        channels.append((3, "Alpha"))
    for ch_idx, ch_name in channels:
        for bit in range(7, -1, -1):
            labels.append((f"{ch_name} bit {bit}", ch_idx, bit))
    for bit in range(7, -1, -1):
        labels.append((f"Gray bit {bit}", "gray", bit))
    return labels
