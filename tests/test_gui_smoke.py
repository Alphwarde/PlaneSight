import os
import time

import pytest

tk = pytest.importorskip("tkinter")


@pytest.fixture
def app():
    try:
        root = tk.Tk()
    except tk.TclError as exc:  # no display (headless CI without xvfb)
        pytest.skip(f"no display: {exc}")
    from planesight.app import PlaneSightApp

    errors = []
    ui = PlaneSightApp(root)
    root.report_callback_exception = lambda *a: errors.append(a)
    ui.errors = errors
    yield ui
    root.destroy()


def settle(ui, timeout=60):
    end = time.time() + timeout
    while time.time() < end:
        ui.root.update()
        if not ui._busy:
            ui.root.update()
            return
        time.sleep(0.01)
    raise AssertionError("worker never finished")


EXAMPLES = os.path.join(os.path.dirname(__file__), "..", "examples")


def test_gui_end_to_end(app, monkeypatch, tmp_output):
    from tkinter import messagebox
    for name in ("showinfo", "showwarning", "showerror"):
        monkeypatch.setattr(messagebox, name, lambda *a, **k: None)

    assert app._load_path(os.path.join(EXAMPLES, "demo_ctf.png"))
    app._run_analysis()
    settle(app)
    console = app._analyze_text.get("1.0", "end")
    assert "bytes appended after the end of the image" in console
    assert "flag{lsb_hides_in_plain_sight}" in console
    assert "Analysis complete" in console

    app._on_carve()
    settle(app)
    assert (tmp_output / "demo_ctf_trailing.bin").exists()

    app._do_brute()
    settle(app)
    assert "b1,rgb,msb,xy" in app._dec_text.get("1.0", "end")
    app._apply_config("b1,rgb,msb,xy")
    app._do_decode()
    settle(app)
    assert "flag{lsb_hides" in app._dec_text.get("1.0", "end")

    assert app._load_path(os.path.join(EXAMPLES, "demo_header.png"))
    app._dec_mode.set("header")
    app._do_decode()
    settle(app)
    assert "banana" in app._dec_text.get("1.0", "end")

    app._enc_text.insert(0, "gui secret")
    app._do_encode()
    settle(app)
    assert app._enc_stego_img is not None

    app._bp_step(1)
    app._apply_filter("xor_rg")
    app._stereo_mode.set("generate")
    app._do_stereo()
    settle(app)
    assert app._stereo_result is not None
    assert app.errors == []


def test_gui_validation_does_not_crash(app, monkeypatch):
    from tkinter import messagebox
    shown = []
    monkeypatch.setattr(messagebox, "showwarning", lambda *a, **k: shown.append(a))
    app._run_analysis()           # no image loaded
    app._do_encode()
    app._do_decode()
    assert len(shown) == 3
    app._load_path(os.path.join(EXAMPLES, "demo_header.png"))
    app._enc_bits.set("99")
    app._enc_text.insert(0, "x")
    app._do_encode()              # invalid bit depth -> warning, not a traceback
    assert len(shown) == 4 and app.errors == []
