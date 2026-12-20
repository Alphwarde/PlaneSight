"""Wrappers for optional command-line tools: binwalk, steghide, stegseek, exiftool, zsteg.

Everything here returns ``(success: bool, output: str)``. A missing tool never raises - it
returns an install hint instead. On Windows, tools that are not installed natively are
looked up inside WSL and transparently run through ``wsl -e``.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

IS_WINDOWS = os.name == "nt"
TOOLS = ("binwalk", "steghide", "stegseek", "exiftool", "zsteg")
STEGHIDE_FORMATS = ("JPEG", "BMP", "WAV", "AU")


# ── output folder ────────────────────────────────────────────────────────────

def output_dir(sub: str | None = None) -> Path:
    """Folder where extracted files are written (``~/PlaneSight_output`` by default)."""
    base = Path(os.environ.get("PLANESIGHT_OUTPUT") or (Path.home() / "PlaneSight_output"))
    path = base / sub if sub else base
    path.mkdir(parents=True, exist_ok=True)
    return path


# ── process helper ───────────────────────────────────────────────────────────

def _run(cmd: list[str], timeout: int = 120, input_text: str | None = None,
         cwd: str | os.PathLike | None = None) -> tuple[bool, str]:
    kwargs: dict = {}
    if IS_WINDOWS:
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW  # no console flash from the GUI
    if input_text is None:
        kwargs["stdin"] = subprocess.DEVNULL
    try:
        proc = subprocess.run(
            cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=timeout, input=input_text, cwd=cwd, **kwargs)
    except FileNotFoundError:
        return False, f"Command not found: {cmd[0]}"
    except subprocess.TimeoutExpired:
        return False, f"Command timed out after {timeout}s"
    except OSError as exc:
        return False, str(exc)
    text = ((proc.stdout or "") + (proc.stderr or "")).replace("\r\n", "\n").strip()
    return proc.returncode == 0, text


# ── tool discovery (native, then WSL) ────────────────────────────────────────

def windows_to_wsl_path(path: str | os.PathLike) -> str:
    """``C:\\a\\b`` -> ``/mnt/c/a/b``; POSIX paths pass through unchanged."""
    p = str(path)
    if len(p) >= 3 and p[1] == ":" and p[2] in "\\/":
        return "/mnt/" + p[0].lower() + "/" + p[3:].replace("\\", "/")
    return p.replace("\\", "/") if "\\" in p and not p.startswith("/") else p


@dataclass(frozen=True)
class Tool:
    name: str
    argv: tuple[str, ...]
    wsl: bool = False

    def path(self, p: str | os.PathLike) -> str:
        """Format a filesystem path for this tool (translates Windows paths for WSL)."""
        return windows_to_wsl_path(p) if self.wsl else str(p)

    @property
    def where(self) -> str:
        return "WSL" if self.wsl else self.argv[0]


_cache: dict = {}


def clear_cache() -> None:
    _cache.clear()


def _wsl_usable() -> bool:
    if "wsl" not in _cache:
        usable = False
        if IS_WINDOWS and shutil.which("wsl"):
            usable, _ = _run(["wsl", "-e", "true"], timeout=45)
        _cache["wsl"] = usable
    return _cache["wsl"]


def find_tool(name: str, allow_wsl: bool = True) -> Tool | None:
    local = shutil.which(name)
    if local:
        return Tool(name, (local,))
    if allow_wsl and IS_WINDOWS and _wsl_usable():
        key = f"wsl:{name}"
        if key not in _cache:
            _cache[key], _ = _run(["wsl", "-e", "sh", "-c", f"command -v {name}"], timeout=30)
        if _cache[key]:
            return Tool(name, ("wsl", "-e", name), wsl=True)
    return None


def check_tools(allow_wsl: bool = True) -> dict:
    """Map tool name -> ``Tool`` (or ``None`` when missing)."""
    return {name: find_tool(name, allow_wsl) for name in TOOLS}


def tool_status_report() -> str:
    tools = check_tools()
    lines = ["External tools (optional - the built-in analysis works without them)", "-" * 64]
    for name, tool in tools.items():
        state = f"FOUND ({tool.where})" if tool else "not found"
        lines.append(f"  {name:<10} {state}")
    missing = [n for n, t in tools.items() if t is None]
    lines.append("")
    if not missing:
        lines.append("All tools available.")
        return "\n".join(lines)
    lines += [
        "Install the missing ones automatically with:",
        "    python run.py --install-tools        (or:  planesight install-tools)",
        "",
    ]
    if IS_WINDOWS:
        lines += [
            "Windows notes:",
            "  * steghide / stegseek / binwalk are Linux tools. Install WSL once and",
            "    PlaneSight will use them automatically:  wsl --install -d Ubuntu",
            "  * exiftool:  winget install -e --id OliverBetz.ExifTool",
        ]
    else:
        lines += [
            "Manual install (Debian/Ubuntu/Kali):",
            "  sudo apt install steghide binwalk libimage-exiftool-perl ruby && sudo gem install zsteg",
            "  stegseek: https://github.com/RickdeJager/stegseek/releases",
        ]
    return "\n".join(lines)


def _missing(name: str, extra: str = "") -> tuple[bool, str]:
    return False, (f"[{name}] Not installed (optional).\n"
                   f"  Run:  python run.py --install-tools\n{extra}").rstrip()


# ── helpers ──────────────────────────────────────────────────────────────────

def _describe_file(path: Path, limit: int = 2000) -> str:
    if not path.exists():
        return ""
    size = path.stat().st_size
    with open(path, "rb") as fh:
        head = fh.read(limit)
    try:
        return f"\n\nExtracted to {path} ({size} bytes):\n{head.decode('utf-8')}"
    except UnicodeDecodeError:
        return (f"\n\nExtracted to {path} ({size} bytes, binary). First bytes:\n"
                + " ".join(f"{b:02x}" for b in head[:128]))


def _sniff_format(image_path: str) -> str | None:
    from .analysis import detect_format
    try:
        with open(image_path, "rb") as fh:
            return detect_format(fh.read(16))
    except OSError:
        return None


def _steghide_unsupported(image_path: str) -> str | None:
    fmt = _sniff_format(image_path)
    if fmt not in STEGHIDE_FORMATS:
        return (f"steghide/stegseek only support {', '.join(STEGHIDE_FORMATS)} files "
                f"(this file looks like {fmt or 'an unknown format'}).\n"
                "  For PNG use the LSB tabs or the zsteg-style scan instead.")
    return None


# ── binwalk ──────────────────────────────────────────────────────────────────

def run_binwalk(image_path: str, extract: bool = False) -> tuple[bool, str]:
    tool = find_tool("binwalk")
    if not tool:
        return _missing("binwalk")
    if not extract:
        return _run([*tool.argv, tool.path(image_path)], timeout=120)

    out = output_dir(Path(image_path).stem + "_binwalk")
    ok, text = _run([*tool.argv, "-e", tool.path(image_path)], timeout=300, cwd=out)
    files = [Path(r, f) for r, _, fs in os.walk(out) for f in fs]
    if files:
        text += f"\n\nExtracted {len(files)} file(s) into {out}:\n" + "\n".join(
            f"  {p} ({p.stat().st_size} bytes)" for p in files[:100])
    return ok, text


# ── steghide ─────────────────────────────────────────────────────────────────

def run_steghide_extract(image_path: str, passphrase: str = "",
                         output_path: str | None = None) -> tuple[bool, str]:
    tool = find_tool("steghide")
    if not tool:
        return _missing("steghide")
    problem = _steghide_unsupported(image_path)
    if problem:
        return False, problem
    out = Path(output_path) if output_path else output_dir() / f"{Path(image_path).stem}_steghide.bin"
    ok, text = _run([*tool.argv, "extract", "-sf", tool.path(image_path), "-p", passphrase,
                     "-xf", tool.path(out), "-f"], timeout=60)
    return ok, text + (_describe_file(out) if ok else "")


def run_steghide_embed(image_path: str, payload_path: str, passphrase: str = "",
                       output_path: str | None = None) -> tuple[bool, str]:
    tool = find_tool("steghide")
    if not tool:
        return _missing("steghide")
    problem = _steghide_unsupported(image_path)
    if problem:
        return False, problem
    if output_path is None:
        base, ext = os.path.splitext(image_path)
        output_path = f"{base}_stego{ext}"
    return _run([*tool.argv, "embed", "-cf", tool.path(image_path), "-ef", tool.path(payload_path),
                 "-p", passphrase, "-sf", tool.path(output_path), "-f"], timeout=60)


def run_steghide_info(image_path: str, passphrase: str = "") -> tuple[bool, str]:
    tool = find_tool("steghide")
    if not tool:
        return _missing("steghide")
    problem = _steghide_unsupported(image_path)
    if problem:
        return False, problem
    # steghide asks "Try to get information about embedded data? (y/n)" - answer it.
    return _run([*tool.argv, "info", tool.path(image_path), "-p", passphrase],
                timeout=30, input_text="y\n")


# ── stegseek ─────────────────────────────────────────────────────────────────

def find_rockyou() -> str | None:
    """Locate a rockyou.txt wordlist on the local filesystem (fast; never starts WSL)."""
    home = Path.home()
    candidates = [
        "/usr/share/wordlists/rockyou.txt",
        "/usr/share/seclists/Passwords/Leaked-Databases/rockyou.txt",
        home / "rockyou.txt", home / "wordlists" / "rockyou.txt",
        home / "Downloads" / "rockyou.txt",
        "C:/rockyou.txt", "C:/wordlists/rockyou.txt", "C:/Tools/rockyou.txt",
    ]
    for c in candidates:
        if Path(c).is_file():
            return str(c)
    return None


def run_stegseek(image_path: str, wordlist_path: str | None = None) -> tuple[bool, str]:
    tool = find_tool("stegseek")
    if not tool:
        return _missing("stegseek", "  (needs Linux/WSL - https://github.com/RickdeJager/stegseek)")
    problem = _steghide_unsupported(image_path)
    if problem:
        return False, problem
    if not wordlist_path:
        wordlist_path = find_rockyou()
    if not wordlist_path and tool.wsl:
        has, _ = _run(["wsl", "-e", "test", "-f", "/usr/share/wordlists/rockyou.txt"], timeout=30)
        wordlist_path = "/usr/share/wordlists/rockyou.txt" if has else None
    if not wordlist_path:
        return False, ("[stegseek] No wordlist found.\n"
                       "  Put rockyou.txt in your home folder or enter a wordlist path.\n"
                       "  Kali/Debian: sudo gzip -dk /usr/share/wordlists/rockyou.txt.gz")
    out = output_dir() / f"{Path(image_path).stem}_stegseek.bin"
    ok, text = _run([*tool.argv, tool.path(image_path), tool.path(wordlist_path),
                     tool.path(out), "--force"], timeout=900)
    return ok, text + (_describe_file(out) if ok else "")


# ── exiftool / zsteg ─────────────────────────────────────────────────────────

def run_exiftool(image_path: str) -> tuple[bool, str]:
    tool = find_tool("exiftool")
    if not tool:
        return _missing("exiftool")
    return _run([*tool.argv, "-a", "-u", "-g1", tool.path(image_path)], timeout=60)


def run_zsteg(image_path: str) -> tuple[bool, str]:
    tool = find_tool("zsteg")
    if not tool:
        return _missing("zsteg", "  (Ruby gem: gem install zsteg)")
    if _sniff_format(image_path) not in ("PNG", "BMP"):
        return False, "zsteg only supports PNG and BMP files."
    return _run([*tool.argv, "-a", tool.path(image_path)], timeout=180)
