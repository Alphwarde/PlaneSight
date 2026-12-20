import os
import sys
from pathlib import Path

import pytest

from planesight import bootstrap, external, tools_installer


def test_wsl_path_conversion():
    assert external.windows_to_wsl_path(r"C:\Users\me\a b\x.png") == "/mnt/c/Users/me/a b/x.png"
    assert external.windows_to_wsl_path("d:/x/y.jpg") == "/mnt/d/x/y.jpg"
    assert external.windows_to_wsl_path("/usr/share/wordlists/rockyou.txt") == "/usr/share/wordlists/rockyou.txt"


def test_missing_tools_return_hint_instead_of_raising(monkeypatch, tmp_path):
    monkeypatch.setattr(external, "find_tool", lambda name, allow_wsl=True: None)
    img = tmp_path / "x.jpg"
    img.write_bytes(b"\xff\xd8\xff\xe0")
    for fn in (external.run_binwalk, external.run_steghide_extract, external.run_steghide_info,
               external.run_stegseek, external.run_exiftool, external.run_zsteg):
        ok, text = fn(str(img))
        assert ok is False and "Not installed" in text


def test_steghide_rejects_png_with_friendly_message(monkeypatch, tmp_path):
    monkeypatch.setattr(external, "find_tool", lambda name, allow_wsl=True: external.Tool(name, ("true",)))
    png = tmp_path / "x.png"
    png.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 20)
    ok, text = external.run_steghide_extract(str(png))
    assert not ok and "only support" in text and "PNG" in text


def test_tool_runs_through_wrapper(monkeypatch, tmp_path, tmp_output):
    py = Path(sys.executable)
    tool = external.Tool("exiftool", (str(py), "-c", "import sys; print('ran', sys.argv[1:])"))
    monkeypatch.setattr(external, "find_tool", lambda name, allow_wsl=True: tool)
    ok, text = external.run_exiftool("whatever.png")
    assert ok and "ran" in text


def test_run_helper_handles_failures():
    ok, text = external._run(["definitely-not-a-real-command-xyz"])
    assert not ok and "not found" in text.lower()
    ok, text = external._run([sys.executable, "-c", "import time; time.sleep(5)"], timeout=1)
    assert not ok and "timed out" in text


def test_output_dir_honours_env(tmp_output):
    assert external.output_dir("sub") == tmp_output / "sub"
    assert (tmp_output / "sub").is_dir()


def test_status_report_is_text():
    assert "binwalk" in external.tool_status_report()


def test_find_rockyou_returns_none_or_existing_path():
    found = external.find_rockyou()
    assert found is None or os.path.isfile(found)


# ── bootstrap ────────────────────────────────────────────────────────────────

def test_missing_requirements_empty_when_installed():
    assert bootstrap.missing_requirements() == []


def test_missing_requirements_detects_absent_module(monkeypatch):
    monkeypatch.setitem(bootstrap.REQUIREMENTS, "definitely_not_installed_mod",
                        ("fakepkg>=1", "fakepkg", (1,)))
    assert bootstrap.missing_requirements() == ["fakepkg>=1"]


def test_version_tuple():
    assert bootstrap._version_tuple("10.2.1") == (10, 2, 1)
    assert bootstrap._version_tuple("2.0.0rc1") == (2, 0, 0)
    assert bootstrap._version_tuple("garbage") == ()


def test_venv_python_path():
    path = bootstrap.venv_python(Path("/x/.venv"))
    assert str(path).replace("\\", "/").endswith("Scripts/python.exe" if os.name == "nt" else "bin/python")


def test_ensure_is_noop_when_frozen(monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(bootstrap, "missing_requirements", lambda: pytest.fail("must not be called"))
    bootstrap.ensure()


# ── tool installer ───────────────────────────────────────────────────────────

NONE_INSTALLED = {n: False for n in external.TOOLS}


def fake_which(*present):
    return lambda name: f"/usr/bin/{name}" if name in present else None


def test_plan_nothing_to_do():
    plan = tools_installer.build_plan("linux", fake_which("apt-get"), {n: True for n in external.TOOLS})
    assert plan.steps == [] and plan.notes


def test_plan_debian():
    plan = tools_installer.build_plan("linux", fake_which("apt-get", "sudo", "gem"), NONE_INSTALLED)
    cmds = [" ".join(s.cmd) for s in plan.steps]
    assert any("apt-get update" in c for c in cmds)
    for pkg in ("steghide", "binwalk", "libimage-exiftool-perl", "stegseek"):
        assert any(c.endswith(f"install -y {pkg}") for c in cmds), pkg
    assert any("gem install zsteg" in c for c in cmds)


def test_plan_fedora_notes_missing_stegseek():
    plan = tools_installer.build_plan("linux", fake_which("dnf"), NONE_INSTALLED)
    assert any("dnf" in s.cmd for s in plan.steps)
    assert any("stegseek" in n for n in plan.notes)


def test_plan_no_package_manager():
    plan = tools_installer.build_plan("linux", fake_which(), NONE_INSTALLED)
    assert plan.steps == [] and any("package manager" in n for n in plan.notes)


def test_plan_macos():
    plan = tools_installer.build_plan("macos", fake_which("brew"), NONE_INSTALLED)
    assert ["brew", "install", "steghide"] in [s.cmd for s in plan.steps]
    assert tools_installer.build_plan("macos", fake_which(), NONE_INSTALLED).steps == []


def test_plan_windows_without_wsl_points_to_wsl():
    plan = tools_installer.build_plan("windows", fake_which("winget"), NONE_INSTALLED)
    assert any("OliverBetz.ExifTool" in " ".join(s.cmd) for s in plan.steps)
    assert any("wsl --install" in n for n in plan.notes)


REAL_BUILD_PLAN = tools_installer.build_plan


def test_dry_run_executes_nothing(monkeypatch, capsys):
    monkeypatch.setattr(tools_installer.subprocess, "call", lambda *a, **k: pytest.fail("executed!"))
    monkeypatch.setattr(tools_installer, "build_plan", lambda: REAL_BUILD_PLAN(
        "linux", fake_which("apt-get", "sudo"), NONE_INSTALLED))
    assert tools_installer.run(dry_run=True) == 0
    assert "apt-get" in capsys.readouterr().out


def test_noninteractive_requires_yes(monkeypatch, capsys):
    monkeypatch.setattr(tools_installer, "build_plan", lambda: REAL_BUILD_PLAN(
        "linux", fake_which("apt-get", "sudo"), NONE_INSTALLED))
    monkeypatch.setattr(sys, "stdin", None)
    assert tools_installer.run() == 2


def test_failed_venv_creation_leaves_nothing_behind(monkeypatch, tmp_path):
    """On Debian/Ubuntu without python3-venv, venv.create fails half-way; the next run must not trust it."""
    import venv

    target = tmp_path / "venv"
    monkeypatch.setattr(bootstrap, "venv_dir", lambda: target)

    def broken_create(directory, **kwargs):
        Path(directory, "bin").mkdir(parents=True)
        raise SystemExit(1)  # what `python -m venv` style failures can raise

    monkeypatch.setattr(venv, "create", broken_create)
    with pytest.raises(SystemExit):
        bootstrap._relaunch_in_venv(["numpy"])
    assert not target.exists()
