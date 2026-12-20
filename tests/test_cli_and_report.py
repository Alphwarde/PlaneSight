import numpy as np
import pytest
from PIL import Image

from planesight import cli, lsb, report
from planesight.imaging import load_image


@pytest.fixture
def cover_png(tmp_path, smooth_image):
    path = tmp_path / "cover.png"
    Image.fromarray(smooth_image).save(path)
    return path


def test_encode_decode_cli_roundtrip(cover_png, tmp_path, capsys):
    out = tmp_path / "stego.png"
    assert cli.main(["encode", str(cover_png), str(out), "--text", "cli secret", "--bits", "2"]) == 0
    capsys.readouterr()
    assert cli.main(["decode", str(out), "--bits", "2"]) == 0
    assert capsys.readouterr().out.strip() == "cli secret"


def test_decode_nothing_found_returns_1(cover_png, capsys):
    assert cli.main(["decode", str(cover_png)]) == 1


def test_decode_raw_mode_and_file_output(cover_png, tmp_path):
    img = load_image(cover_png)
    flat = img.reshape(-1).copy()
    bits = np.unpackbits(np.frombuffer(b"raw secret", dtype=np.uint8))
    flat[: len(bits)] = (flat[: len(bits)] & 0xFE) | bits
    path = tmp_path / "raw.png"
    Image.fromarray(flat.reshape(img.shape)).save(path)
    out = tmp_path / "out.bin"
    assert cli.main(["decode", str(path), "--mode", "raw", "--max-bytes", "10", "-o", str(out)]) == 0
    assert out.read_bytes() == b"raw secret"


def test_encode_refuses_lossy_output(cover_png, tmp_path, capsys):
    assert cli.main(["encode", str(cover_png), str(tmp_path / "x.jpg"), "--text", "a"]) == 2
    assert "lossy" in capsys.readouterr().err


def test_encode_too_large(cover_png, tmp_path, capsys):
    big = tmp_path / "big.bin"
    big.write_bytes(b"x" * 100_000)
    assert cli.main(["encode", str(cover_png), str(tmp_path / "o.png"), "--file", str(big)]) == 2
    assert "too large" in capsys.readouterr().err


def test_planes_cli(cover_png, tmp_path):
    out = tmp_path / "planes"
    assert cli.main(["planes", str(cover_png), str(out)]) == 0
    assert len(list(out.glob("*.png"))) == 32
    assert (out / "red_bit_0.png").exists()


def test_scan_cli_writes_report(cover_png, tmp_path):
    stego = tmp_path / "s.png"
    cli.main(["encode", str(cover_png), str(stego), "--text", "findme"])
    out = tmp_path / "r.txt"
    assert cli.main(["scan", str(stego), "--no-external", "-o", str(out)]) == 0
    text = out.read_text(encoding="utf-8")
    assert "FILE STRUCTURE" in text and "findme" in text and "Analysis complete" in text


def test_report_survives_a_failing_section(cover_png, monkeypatch):
    monkeypatch.setattr(report.analysis, "extract_exif", lambda p: (_ for _ in ()).throw(RuntimeError("boom")))
    text = report.plain_report(str(cover_png), use_external=False)
    assert "Section failed: boom" in text and "Analysis complete" in text


def test_report_on_jpeg_and_gif(tmp_path, noise_image):
    for name in ("a.jpg", "a.gif", "a.bmp"):
        Image.fromarray(noise_image).save(tmp_path / name)
        assert "Analysis complete" in report.plain_report(str(tmp_path / name), use_external=False)


def test_missing_file_is_a_clean_error(capsys):
    assert cli.main(["scan", "nope.png"]) == 2
    assert "error" in capsys.readouterr().err


def test_version_and_check(capsys):
    with pytest.raises(SystemExit) as exc:
        cli.main(["--version"])
    assert exc.value.code == 0
    assert cli.main(["check"]) == 0
    assert "numpy" in capsys.readouterr().out


def test_example_images_decode():
    import os
    here = os.path.join(os.path.dirname(__file__), "..", "examples")
    assert lsb.decode(load_image(os.path.join(here, "demo_header.png"))).startswith(b"PlaneSight works!")
    results = lsb.scan_all(load_image(os.path.join(here, "demo_ctf.png")))
    assert "flag{lsb_hides_in_plain_sight}" in results[0]["preview"]
