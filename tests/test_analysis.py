import io
import struct
import zipfile
import zlib

import numpy as np
from PIL import Image

from planesight import analysis


def png_bytes(arr):
    buf = io.BytesIO()
    Image.fromarray(arr).save(buf, format="PNG")
    return buf.getvalue()


def jpeg_bytes(arr):
    buf = io.BytesIO()
    Image.fromarray(arr).save(buf, format="JPEG")
    return buf.getvalue()


def test_extract_strings():
    data = b"\x00\x01hello world\x02ab\x03another one\xff"
    assert analysis.extract_strings(data, 5) == ["hello world", "another one"]
    assert analysis.extract_strings(data, 2) == ["hello world", "ab", "another one"]


def test_looks_like_text():
    assert analysis.looks_like_text("note.txt Second secret")
    assert not analysis.looks_like_text("}v/rY!e")


def test_signature_scan_has_no_false_hits_for_two_byte_magics():
    # "BM" and "MZ" appear all the time in random data and must not be reported
    assert analysis.find_file_signatures(b"BM" * 100 + b"MZ" * 100) == []


def test_signature_scan_finds_embedded_files():
    zbuf = io.BytesIO()
    with zipfile.ZipFile(zbuf, "w") as z:
        z.writestr("a.txt", "hi")
    data = b"\x00" * 50 + zbuf.getvalue() + b"\x00" * 10
    hits = analysis.find_file_signatures(data)
    assert hits[0]["offset"] == 50 and "ZIP" in hits[0]["type"]


def test_png_structure_clean(noise_image):
    info = analysis.inspect_structure(png_bytes(noise_image))
    assert info["format"] == "PNG" and info["trailing"] == 0 and not info["notes"]


def test_png_trailing_data_detected_and_carved(noise_image):
    base = png_bytes(noise_image)
    payload = b"PK\x03\x04 hidden after IEND"
    info = analysis.inspect_structure(base + payload)
    assert info["trailing"] == len(payload) and info["end"] == len(base)
    assert analysis.carve_trailing(base + payload) == payload
    assert analysis.carve_trailing(base) == b""


def test_png_bad_crc_and_private_chunk(noise_image):
    base = bytearray(png_bytes(noise_image))
    base[29] ^= 0xFF  # corrupt IHDR payload -> CRC mismatch
    notes = " ".join(analysis.inspect_structure(bytes(base))["notes"])
    assert "BAD CRC" in notes
    body = b"secret"
    chunk = struct.pack(">I", len(body)) + b"stEg" + body + struct.pack(">I", zlib.crc32(b"stEg" + body))
    data = png_bytes(noise_image)
    end = data.rindex(b"IEND") - 4
    notes = " ".join(analysis.inspect_structure(data[:end] + chunk + data[end:])["notes"])
    assert "non-standard chunk 'stEg'" in notes


def test_png_truncated_reports_missing_iend(noise_image):
    info = analysis.inspect_structure(png_bytes(noise_image)[:-20])
    assert any("IEND" in n or "truncated" in n for n in info["notes"])


def test_jpeg_structure_and_trailing(noise_image):
    base = jpeg_bytes(noise_image)
    assert analysis.inspect_structure(base)["trailing"] == 0
    info = analysis.inspect_structure(base + b"TRAILING-SECRET")
    assert info["format"] == "JPEG" and info["trailing"] == len(b"TRAILING-SECRET")
    assert analysis.carve_trailing(base + b"TRAILING-SECRET") == b"TRAILING-SECRET"


def test_gif_and_bmp_trailing(noise_image):
    buf = io.BytesIO()
    Image.fromarray(noise_image).convert("P").save(buf, format="GIF")
    assert analysis.inspect_structure(buf.getvalue() + b"xyz")["trailing"] == 3
    buf = io.BytesIO()
    Image.fromarray(noise_image).save(buf, format="BMP")
    assert analysis.inspect_structure(buf.getvalue() + b"xyz")["trailing"] == 3


def test_unknown_format():
    info = analysis.inspect_structure(b"not an image at all")
    assert info["format"] is None and info["trailing"] == 0


def test_mask_compressed_removes_pixel_data(noise_image):
    data = png_bytes(noise_image) + b"visible text after"
    masked = analysis.mask_compressed(data)
    assert len(masked) == len(data)
    assert len(analysis.extract_strings(masked, 8)) <= 2


def test_exif_and_png_text(tmp_path, noise_image):
    path = tmp_path / "x.png"
    from PIL.PngImagePlugin import PngInfo
    meta = PngInfo()
    meta.add_text("Comment", "hello meta")
    Image.fromarray(noise_image).save(path, pnginfo=meta)
    info = analysis.extract_exif(str(path))
    assert info["Format"] == "PNG" and info["PNG:Comment"] == "hello meta"
    assert "Error" in analysis.extract_exif(str(tmp_path / "missing.png"))


def test_statistics(noise_image):
    stats = analysis.image_statistics(noise_image)
    assert set(["Red", "Green", "Blue"]) <= set(stats)
    assert 0.4 < stats["LSB ones ratio (Red)"] < 0.6
    assert stats["Unique colours"] > 1000
    rgba = np.dstack([noise_image, np.full(noise_image.shape[:2], 255, np.uint8)])
    assert "Alpha" in analysis.image_statistics(rgba)
    assert len(analysis.compute_histogram(noise_image)["Red"]) == 256
