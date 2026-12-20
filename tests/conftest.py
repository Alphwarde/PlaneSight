import os
import sys

import numpy as np
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))


@pytest.fixture(scope="session")
def noise_image():
    rng = np.random.default_rng(1234)
    return rng.integers(0, 256, (120, 160, 3), dtype=np.uint8)


@pytest.fixture(scope="session")
def smooth_image():
    y, x = np.mgrid[0:120, 0:160].astype(np.float32)
    img = np.stack([100 + 60 * np.sin(x / 20), 110 + 50 * np.cos(y / 15), 140 + 40 * np.sin((x + y) / 30)], -1)
    return img.astype(np.uint8)


@pytest.fixture
def tmp_output(tmp_path, monkeypatch):
    monkeypatch.setenv("PLANESIGHT_OUTPUT", str(tmp_path / "out"))
    return tmp_path / "out"
