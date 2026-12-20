"""Install the Python libraries PlaneSight needs, automatically (standard library only).

``ensure()`` is called by ``run.py`` before anything else is imported:

1. If numpy / Pillow are present, nothing happens.
2. Otherwise they are installed with pip into the current environment
   (falling back to ``--user``).
3. If the interpreter forbids that (Debian/Ubuntu "externally managed environment", read-only
   site-packages, ...), a private virtual environment is created in ``.venv`` and the program
   is re-launched inside it.
"""

from __future__ import annotations

import importlib
import importlib.metadata
import importlib.util
import os
import shutil
import subprocess
import sys
from pathlib import Path

MIN_PYTHON = (3, 10)
# import name -> (pip requirement, distribution name, minimum version)
REQUIREMENTS = {
    "numpy": ("numpy>=1.24", "numpy", (1, 24)),
    "PIL": ("Pillow>=10.0", "Pillow", (10, 0)),
}
ROOT = Path(__file__).resolve().parent.parent


def _say(message: str) -> None:
    try:
        print(message, flush=True)
    except Exception:  # no console (pythonw / frozen windowed app)
        pass


def _version_tuple(text: str) -> tuple:
    parts = []
    for piece in text.split(".")[:3]:
        digits = ""
        for ch in piece:  # leading digits only: "0rc1" -> 0
            if not ch.isdigit():
                break
            digits += ch
        if not digits:
            break
        parts.append(int(digits))
    return tuple(parts)


def missing_requirements() -> list[str]:
    """pip requirement strings for every library that is absent or too old."""
    missing = []
    for module, (spec, dist, minimum) in REQUIREMENTS.items():
        if importlib.util.find_spec(module) is None:
            missing.append(spec)
            continue
        try:
            if _version_tuple(importlib.metadata.version(dist)) < minimum:
                missing.append(spec)
        except importlib.metadata.PackageNotFoundError:
            pass  # bundled/odd install: trust the import
    return missing


def tkinter_available() -> bool:
    return importlib.util.find_spec("tkinter") is not None and \
        importlib.util.find_spec("_tkinter") is not None


def tkinter_hint() -> str:
    if sys.platform.startswith("linux"):
        return ("tkinter is missing. Install it with your package manager, e.g.\n"
                "  Debian/Ubuntu: sudo apt install python3-tk\n"
                "  Fedora:        sudo dnf install python3-tkinter\n"
                "  Arch:          sudo pacman -S tk")
    if sys.platform == "darwin":
        return "tkinter is missing. Install it with:  brew install python-tk"
    return "tkinter is missing. Re-run the Python installer and tick 'tcl/tk and IDLE'."


def venv_dir() -> Path:
    local = ROOT / ".venv"
    if local.exists() or os.access(ROOT, os.W_OK):
        return local
    return Path.home() / ".planesight" / "venv"


def venv_python(directory: Path | None = None) -> Path:
    directory = directory or venv_dir()
    return directory / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def _in_venv(directory: Path) -> bool:
    try:
        return Path(sys.prefix).resolve() == directory.resolve()
    except OSError:
        return False


def _pip(python: str | os.PathLike, *args: str, show: bool = False) -> subprocess.CompletedProcess:
    """Run pip, optionally echoing its output live so a slow download is visible."""
    cmd = [str(python), "-m", "pip", "--disable-pip-version-check", *args]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                            encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL)
    lines = []
    for line in proc.stdout:
        lines.append(line)
        if show and line.strip():
            _say("    " + line.rstrip())
    proc.wait()
    return subprocess.CompletedProcess(cmd, proc.returncode, "".join(lines), "")


def _ensure_pip(python: str | os.PathLike) -> None:
    if _pip(python, "--version").returncode != 0:
        subprocess.run([str(python), "-m", "ensurepip", "--upgrade"], capture_output=True)


def install_into(python: str | os.PathLike, specs: list[str], allow_user: bool = True) -> tuple[bool, str]:
    """pip-install ``specs`` for the given interpreter. Returns (ok, error text)."""
    _ensure_pip(python)
    base = ["install", "--no-input", "--timeout", "30", "--progress-bar", "off"]
    result = _pip(python, *base, *specs, show=True)
    if result.returncode == 0:
        return True, ""
    error = result.stdout.strip()
    if allow_user and "externally-managed-environment" not in error:
        retry = _pip(python, *base, "--user", *specs, show=True)
        if retry.returncode == 0:
            return True, ""
        error = retry.stdout.strip() or error
    return False, error


def _relaunch_in_venv(specs: list[str]) -> None:
    directory = venv_dir()
    python = venv_python(directory)
    if _in_venv(directory):
        _say("[PlaneSight] Could not install the required libraries inside the virtual "
             f"environment ({directory}). Try:  {python} -m pip install {' '.join(specs)}")
        sys.exit(1)
    if not python.exists():
        _say(f"[PlaneSight] Creating a private virtual environment in {directory} ...")
        try:
            import venv
            venv.create(directory, with_pip=True)
        except (Exception, SystemExit) as exc:
            shutil.rmtree(directory, ignore_errors=True)  # never leave a half-built environment
            _say(f"[PlaneSight] Could not create a virtual environment: {exc}")
            if sys.platform.startswith("linux"):
                _say("  Debian/Ubuntu: sudo apt install python3-venv python3-pip")
            sys.exit(1)
    needed = list(specs)
    check = subprocess.run([str(python), "-c", "import numpy, PIL"], capture_output=True)
    if check.returncode != 0:
        _say(f"[PlaneSight] Installing {', '.join(needed)} into the virtual environment ...")
        ok, error = install_into(python, needed, allow_user=False)
        if not ok:
            _say("[PlaneSight] pip failed:\n" + error[-1500:])
            sys.exit(1)
    sys.exit(subprocess.call([str(python), *sys.argv]))


def ensure(require_tk: bool = False) -> None:
    """Make sure the required libraries can be imported, installing them if needed."""
    if getattr(sys, "frozen", False):
        return  # packaged executable already contains everything
    if sys.version_info < MIN_PYTHON:
        sys.exit(f"PlaneSight needs Python {MIN_PYTHON[0]}.{MIN_PYTHON[1]} or newer "
                 f"(found {sys.version.split()[0]}).")

    missing = missing_requirements()
    if missing:
        directory = venv_dir()
        if venv_python(directory).exists() and not _in_venv(directory):
            _relaunch_in_venv(missing)  # reuse the environment created earlier
        _say(f"[PlaneSight] Installing required libraries: {', '.join(missing)} ...")
        ok, error = install_into(sys.executable, missing)
        importlib.invalidate_caches()
        if not ok or missing_requirements():
            if error:
                _say("[PlaneSight] System-wide install not possible; using a virtual environment.")
            _relaunch_in_venv(missing)
        _say("[PlaneSight] Libraries installed.")

    if require_tk and not tkinter_available():
        sys.exit(tkinter_hint())
