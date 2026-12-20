import numpy as np
import pytest
from PIL import Image

from planesight import bit_planes, imaging, stereogram

# ── bit planes ───────────────────────────────────────────────────────────────

def test_bit_plane_uses_rgb_order():
    img = np.zeros((2, 2, 3), dtype=np.uint8)
    img[:, :, 0] = 1  # red LSB set everywhere
    assert bit_planes.get_bit_plane(img, 0, 0).min() == 255  # channel 0 is RED
    assert bit_planes.get_bit_plane(img, 2, 0).max() == 0     # blue untouched
    assert bit_planes.get_bit_plane(img, 0, 1).max() == 0


def test_bit_plane_validation():
    img = np.zeros((2, 2, 3), dtype=np.uint8)
    with pytest.raises(ValueError):
        bit_planes.get_bit_plane(img, 0, 8)
    with pytest.raises(ValueError, match="alpha"):
        bit_planes.get_bit_plane(img, 3, 0)
    rgba = np.zeros((2, 2, 4), dtype=np.uint8)
    assert bit_planes.get_bit_plane(rgba, 3, 0).shape == (2, 2)


def test_plane_labels():
    assert len(bit_planes.get_all_plane_labels()) == 32
    assert len(bit_planes.get_all_plane_labels(True)) == 40
    assert bit_planes.get_all_plane_labels()[7] == ("Red bit 0", 0, 0)


@pytest.mark.parametrize("mode", bit_planes.FILTER_MODES + ["red_gray", "green_gray", "blue_gray"])
def test_filters_return_rgb(noise_image, mode):
    out = bit_planes.apply_color_filter(noise_image, mode)
    assert out.shape == noise_image.shape and out.dtype == np.uint8


def test_filter_semantics(noise_image):
    red = bit_planes.apply_color_filter(noise_image, "red")
    assert np.array_equal(red[:, :, 0], noise_image[:, :, 0]) and red[:, :, 1:].max() == 0
    assert np.array_equal(bit_planes.apply_color_filter(noise_image, "invert"), 255 - noise_image)
    xor = bit_planes.apply_color_filter(noise_image, "xor_rg")
    assert np.array_equal(xor[:, :, 0], noise_image[:, :, 0] ^ noise_image[:, :, 1])
    with pytest.raises(ValueError):
        bit_planes.apply_color_filter(noise_image, "nope")


def test_xor_images_resizes(noise_image):
    small = noise_image[:30, :40]
    assert bit_planes.xor_images(noise_image, small).shape == noise_image.shape


# ── imaging ──────────────────────────────────────────────────────────────────

def test_load_save_roundtrip_with_unicode_path(tmp_path, noise_image):
    path = tmp_path / "صورة ملف.png"
    imaging.save_image(path, noise_image)
    assert np.array_equal(imaging.load_image(path), noise_image)


def test_alpha_is_preserved(tmp_path):
    rgba = np.random.default_rng(1).integers(0, 256, (10, 10, 4), dtype=np.uint8)
    path = tmp_path / "a.png"
    imaging.save_image(path, rgba)
    loaded = imaging.load_image(path)
    assert loaded.shape == (10, 10, 4) and np.array_equal(loaded, rgba)


def test_load_converts_other_modes(tmp_path):
    Image.new("L", (8, 8), 7).save(tmp_path / "g.png")
    assert imaging.load_image(tmp_path / "g.png").shape == (8, 8, 3)
    Image.new("P", (8, 8), 1).save(tmp_path / "p.gif")
    assert imaging.load_image(tmp_path / "p.gif").shape == (8, 8, 3)
    Image.new("RGB", (8, 8)).save(tmp_path / "j.jpg")
    assert imaging.load_image(tmp_path / "j.jpg").shape == (8, 8, 3)
    sixteen = (np.arange(64, dtype=np.uint16).reshape(8, 8) * 1000)
    Image.fromarray(sixteen).save(tmp_path / "s.png")
    assert imaging.load_image(tmp_path / "s.png").max() > 200  # scaled, not clipped to 255 everywhere


def test_lossy_save_is_refused(tmp_path, noise_image):
    with pytest.raises(ValueError, match="lossy"):
        imaging.save_image(tmp_path / "x.jpg", noise_image)
    imaging.save_image(tmp_path / "x.jpg", noise_image, lossless_only=False)
    assert (tmp_path / "x.jpg").exists()


def test_fit_for_display_keeps_aspect(noise_image):
    pil = imaging.fit_for_display(noise_image, 80)
    assert max(pil.size) == 80 and pil.size[0] > pil.size[1]
    tiny = imaging.fit_for_display(np.zeros((2, 50), dtype=np.uint8), 100)
    assert tiny.size == (100, 4)


# ── stereogram ───────────────────────────────────────────────────────────────

@pytest.fixture(scope="module")
def square_depth():
    d = np.zeros((160, 480), dtype=np.uint8)
    d[40:120, 160:320] = 255
    return d


def test_generate_is_deterministic_with_seed(square_depth):
    a = stereogram.generate_stereogram(square_depth, 80, seed=1)
    b = stereogram.generate_stereogram(square_depth, 80, seed=1)
    c = stereogram.generate_stereogram(square_depth, 80, seed=2)
    assert a.shape == (160, 480, 3) and np.array_equal(a, b) and not np.array_equal(a, c)


def test_background_repeats_at_pattern_width(square_depth):
    s = stereogram.generate_stereogram(square_depth, 80, seed=1)
    assert np.array_equal(s[:, 400:], s[:, 320:400])  # flat background: exact repetition


def test_reveal_recovers_the_hidden_shape(square_depth):
    s = stereogram.generate_stereogram(square_depth, 80, seed=3)
    for method in ("depth", "shift"):
        out = stereogram.reveal_stereogram(s, 80, method)[:, :, 0].astype(float)
        assert np.corrcoef(out.ravel(), square_depth.ravel())[0, 1] > 0.5, method


def test_reveal_methods_and_errors(square_depth):
    s = stereogram.generate_stereogram(square_depth, 80, seed=3)
    for method in ("shift", "depth", "avg", "anaglyph"):
        assert stereogram.reveal_stereogram(s, 0, method).shape == s.shape
    with pytest.raises(ValueError):
        stereogram.reveal_stereogram(s, 0, "bogus")
    flat = np.full((20, 40, 3), 9, dtype=np.uint8)
    assert stereogram.reveal_stereogram(flat, 0, "shift").max() == 0  # no divide-by-zero


def test_generate_validation(square_depth):
    with pytest.raises(ValueError):
        stereogram.generate_stereogram(square_depth, 4)
    with pytest.raises(ValueError):
        stereogram.generate_stereogram(square_depth, 480)


def test_depth_helpers(noise_image):
    assert stereogram.image_to_depth(noise_image).shape == noise_image.shape[:2]
    assert stereogram.gray_to_depth(noise_image).dtype == np.uint8
