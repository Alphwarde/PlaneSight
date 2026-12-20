import numpy as np
import pytest

from planesight import lsb


def reference_encode(image, payload, n, channels):
    """Slow, obviously-correct implementation used to check the vectorised one."""
    idx = [{"R": 0, "G": 1, "B": 2}[c] for c in channels]
    data = len(payload).to_bytes(4, "big") + payload
    bits = [(b >> i) & 1 for b in data for i in range(7, -1, -1)]
    out, k = image.copy(), 0
    h, w, _ = out.shape
    for y in range(h):
        for x in range(w):
            for c in idx:
                if k >= len(bits):
                    return out
                v = 0
                for _ in range(n):
                    v = (v << 1) | (bits[k] if k < len(bits) else 0)
                    k += 1
                out[y, x, c] = (out[y, x, c] & (255 ^ ((1 << n) - 1))) | v
    return out


@pytest.mark.parametrize("n", range(1, 9))
@pytest.mark.parametrize("channels", ["RGB", "R", "BGR", "GB"])
def test_roundtrip(noise_image, n, channels):
    msg = bytes(range(256)) * 2
    msg = msg[: min(len(msg), lsb.capacity(noise_image, n, channels))]
    stego = lsb.encode(noise_image, msg, n, channels)
    assert lsb.decode(stego, n, channels) == msg
    assert np.abs(stego.astype(int) - noise_image.astype(int)).max() < (1 << n)


@pytest.mark.parametrize("n", [1, 2, 3])
def test_matches_reference_implementation(noise_image, n):
    msg = b"hello world, this is a secret!"
    assert np.array_equal(lsb.encode(noise_image, msg, n, "RGB"), reference_encode(noise_image, msg, n, "RGB"))


def test_input_is_not_modified(noise_image):
    before = noise_image.copy()
    lsb.encode(noise_image, b"abc")
    assert np.array_equal(before, noise_image)


def test_capacity_and_overflow(noise_image):
    cap = lsb.capacity(noise_image, 1, "RGB")
    assert cap == 120 * 160 * 3 // 8 - 4
    lsb.encode(noise_image, b"x" * cap)  # exactly fits
    with pytest.raises(ValueError, match="too large"):
        lsb.encode(noise_image, b"x" * (cap + 1))


def test_alpha_channel():
    rgba = np.random.default_rng(5).integers(0, 256, (40, 40, 4), dtype=np.uint8)
    stego = lsb.encode(rgba, b"in the alpha", 1, "A")
    assert np.array_equal(stego[:, :, :3], rgba[:, :, :3])  # colour untouched
    assert lsb.decode(stego, 1, "A") == b"in the alpha"
    with pytest.raises(ValueError, match="alpha"):
        lsb.encode(rgba[:, :, :3], b"x", 1, "A")


def test_grayscale_input_is_promoted(noise_image):
    gray = noise_image[:, :, 0]
    stego = lsb.encode(gray, b"gray", 1, "RGB")
    assert stego.shape == (120, 160, 3)
    assert lsb.decode(stego, 1, "RGB") == b"gray"


def test_decode_of_clean_image_is_empty(smooth_image):
    assert lsb.decode(smooth_image) == b""


@pytest.mark.parametrize("bad", [0, 9, "x", None])
def test_invalid_bits(noise_image, bad):
    with pytest.raises(ValueError):
        lsb.encode(noise_image, b"x", bad)


@pytest.mark.parametrize("bad", ["", "XYZ", "  "])
def test_invalid_channels(noise_image, bad):
    with pytest.raises(ValueError):
        lsb.encode(noise_image, b"x", 1, bad)


def test_channel_order_matches_zsteg_rgb_convention():
    img = np.zeros((4, 4, 3), dtype=np.uint8)
    img[0, 0] = (1, 0, 0)  # only red LSB of the first pixel set
    assert lsb.extract_bits(img, 1, "RGB", max_bytes=1) == b"\x80"  # R is the first bit
    assert lsb.extract_bits(img, 1, "BGR", max_bytes=1) == b"\x20"  # R is the third bit


def make_raw_embedding(img, message, n=1, channels="RGB", bit_order="msb", scan="row"):
    """Independent 'zsteg-style' embedder (no header) used to test the scanner."""
    idx = [{"R": 0, "G": 1, "B": 2}[c] for c in channels]
    bits = np.unpackbits(np.frombuffer(message, dtype=np.uint8), bitorder="big" if bit_order == "msb" else "little")
    out = img.copy()
    view = out.transpose(1, 0, 2) if scan == "col" else out
    samples = view[:, :, idx].reshape(-1)
    for i in range(0, len(bits), n):
        chunk = bits[i:i + n]
        v = 0
        for b in chunk:
            v = (v << 1) | int(b)
        v <<= n - len(chunk)
        samples[i // n] = (samples[i // n] & (255 ^ ((1 << n) - 1))) | v
    view[:, :, idx] = samples.reshape(view.shape[0], view.shape[1], len(idx))
    return out


@pytest.mark.parametrize("n,channels,order,scan", [
    (1, "RGB", "msb", "row"), (1, "B", "lsb", "row"), (2, "RGB", "msb", "row"),
    (1, "BGR", "msb", "row"), (1, "RGB", "msb", "col"), (3, "G", "msb", "row"),
])
def test_raw_stream_roundtrip(noise_image, n, channels, order, scan):
    msg = b"flag{raw_stream_test_1234}" + b" and some more readable text"
    img = make_raw_embedding(noise_image, msg, n, channels, order, scan)
    assert lsb.extract_bits(img, n, channels, order, scan, max_bytes=len(msg)) == msg


def test_scan_finds_headerless_message(noise_image):
    msg = b"flag{found_by_the_scanner}" + b" padding padding padding"
    results = lsb.scan_all(make_raw_embedding(noise_image, msg, 1, "RGB", "msb", "row"))
    assert results and results[0]["config"] == "b1,rgb,msb,xy"
    assert "flag{found_by_the_scanner}" in results[0]["preview"]


def test_scan_finds_message_in_other_configurations(noise_image):
    msg = b"The quick brown fox jumps over the lazy dog."
    img = make_raw_embedding(noise_image, msg, 2, "BGR", "lsb", "col")
    assert any(r["config"] == "b2,bgr,lsb,yx" for r in lsb.scan_all(img))


def test_scan_finds_file_magic(noise_image):
    png_header = b"\x89PNG\r\n\x1a\n" + b"\x00" * 24
    results = lsb.scan_raw(make_raw_embedding(noise_image, png_header))
    assert any("PNG" in r["type"] for r in results)


def test_scan_finds_header_mode_payload(noise_image):
    stego = lsb.encode(noise_image, b"secret via header", 2, "RGB")
    results = lsb.scan_all(stego)
    assert any(r["config"] == "hdr,b2,rgb,msb,xy" and r["data"] == b"secret via header" for r in results)


def test_scan_has_no_false_positives_on_noise_or_smooth(noise_image, smooth_image):
    assert lsb.scan_all(noise_image) == []
    assert lsb.scan_all(smooth_image) == []


def test_config_label_roundtrip():
    label = lsb.config_label(3, "BGR", "lsb", "col")
    assert label == "b3,bgr,lsb,yx"
    assert lsb.parse_config(label) == {"mode": "raw", "bits": 3, "channels": "BGR", "bit_order": "lsb", "scan": "col"}
    assert lsb.parse_config(lsb.config_label(1, "RGB", mode="header"))["mode"] == "header"


def test_classifier_rejects_ramps_and_accepts_real_text():
    ramp = bytes(range(64, 110)) * 4  # smooth ASCII ramp, as made by gradient bit planes
    assert lsb.classify(ramp) is None
    assert lsb.classify(b" " * 5 + b"///\\'+#%).*,") is None
    assert lsb.classify(b"kohdbjnaem......*&!)...KGO........v~..19..UU.....e") is None
    assert lsb.classify(b"VguVgudGVGvdudUGVGdUGdUwDdVUuwwwwwwwwUef.#1.#1") is None
    assert lsb.classify(b"Meet me at the old bridge at midnight, bring the key.")["type"] == "text"
    assert lsb.classify(b"\x00\x01" + b"junk" * 3 + b"flag{hid3_in_pl4in}")["type"] == "flag-like text"
    assert lsb.classify(b"SGVsbG8gd29ybGQsIHRoaXMgaXMgYmFzZTY0IQ==")["type"] == "base64-looking text"
    assert lsb.classify(b"\x00" + b"9f86d081884c7d659a2feaa0c55ad015a3bf4f1b")["type"] == "hex string"


def test_english_score_separates_language_from_noise():
    assert lsb.english_score(b"the quick brown fox jumps over the lazy dog") > -3.3
    assert lsb.english_score(b"flag{lsb_hides_in_plain_sight}") > lsb.ENGLISH_THRESHOLD
    assert lsb.english_score(b"MAEILOBDFGHIIIHGFDBOLIFB") < lsb.ENGLISH_THRESHOLD
    assert lsb.english_score(b"x") < -50


def test_detect_magic():
    assert lsb.detect_magic(b"PK\x03\x04rest") == "ZIP"
    assert lsb.detect_magic(b"\x89PNG\r\n\x1a\nxxxx") == "PNG"
    assert lsb.detect_magic(b"BM" + b"\x01" * 20) is None  # reserved field must be zero
    assert lsb.detect_magic(b"random") is None
