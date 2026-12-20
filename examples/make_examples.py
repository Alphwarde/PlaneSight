"""Regenerate the demo images in this folder (deterministic).

    python examples/make_examples.py

demo_header.png   text hidden with PlaneSight itself      -> planesight decode demo_header.png
demo_ctf.png      CTF-style: headerless LSB flag in b1,rgb,msb,xy, plus a ZIP appended after IEND
"""

import io
import os
import sys
import zipfile

import numpy as np
from PIL import Image

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from planesight import lsb  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))


def cover(w=640, h=420, seed=7) -> np.ndarray:
    """A smooth, photo-like gradient scene with a little sensor noise."""
    rng = np.random.default_rng(seed)
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    r = 125 + 70 * np.sin(x / 90) + 35 * np.cos(y / 70)
    g = 110 + 70 * np.sin((x + y) / 120) + 30 * np.cos(x / 45)
    b = 150 + 60 * np.cos(y / 55) - 30 * np.sin(x / 100)
    img = np.stack([r, g, b], axis=-1) + rng.normal(0, 3, (h, w, 3))
    return np.clip(img, 0, 255).astype(np.uint8)


def main() -> None:
    base = cover()

    stego = lsb.encode(base, b"PlaneSight works! The secret is: banana", 1, "RGB")
    Image.fromarray(stego).save(os.path.join(HERE, "demo_header.png"))

    flag = b"flag{lsb_hides_in_plain_sight}"
    bits = np.unpackbits(np.frombuffer(flag, dtype=np.uint8))
    flat = base.reshape(-1).copy()
    flat[: len(bits)] = (flat[: len(bits)] & 0xFE) | bits
    buf = io.BytesIO()
    Image.fromarray(flat.reshape(base.shape)).save(buf, format="PNG")
    zbuf = io.BytesIO()
    with zipfile.ZipFile(zbuf, "w") as zf:
        zf.writestr("note.txt", "Second secret: data appended after the image end.\n")
    with open(os.path.join(HERE, "demo_ctf.png"), "wb") as fh:
        fh.write(buf.getvalue() + zbuf.getvalue())
    print("wrote demo_header.png and demo_ctf.png")


if __name__ == "__main__":
    main()
