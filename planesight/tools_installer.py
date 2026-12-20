"""Install the optional external tools (binwalk, steghide, stegseek, exiftool, zsteg).

Everything is installed through the platform's own package manager - nothing is downloaded
from unverified locations. Each tool is installed on its own, so one failure never blocks
the rest. Use ``--dry-run`` to see exactly what would run.
"""

from __future__ import annotations

import os
import platform
import shutil
import subprocess
import sys
from dataclasses import dataclass, field

from . import external

STEGSEEK_RELEASES = "https://github.com/RickdeJager/stegseek/releases"


@dataclass
class Step:
    title: str
    cmd: list[str]
    hint: str = ""


@dataclass
class Plan:
    system: str
    steps: list[Step] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def detect_system() -> str:
    if sys.platform.startswith("win"):
        return "windows"
    if sys.platform == "darwin":
        return "macos"
    return "linux"


def _sudo(cmd: list[str], which=shutil.which) -> list[str]:
    geteuid = getattr(os, "geteuid", None)
    if geteuid is not None and geteuid() == 0:
        return cmd
    return ["sudo", *cmd] if which("sudo") else cmd


LINUX_PACKAGES = {
    #           steghide   binwalk    exiftool                  stegseek
    "apt-get": ("steghide", "binwalk", "libimage-exiftool-perl", "stegseek"),
    "dnf":     ("steghide", "binwalk", "perl-Image-ExifTool", None),
    "pacman":  ("steghide", "binwalk", "perl-image-exiftool", None),
    "zypper":  ("steghide", "binwalk", "exiftool", None),
}
TOOL_ORDER = ("steghide", "binwalk", "exiftool", "stegseek")


def build_plan(system: str | None = None, which=shutil.which, installed=None) -> Plan:
    """Work out which commands to run. ``installed`` maps tool name -> bool (for tests)."""
    system = system or detect_system()
    plan = Plan(system)
    if installed is None:
        installed = {n: external.find_tool(n) is not None for n in external.TOOLS}
    todo = [n for n in external.TOOLS if not installed.get(n)]
    if not todo:
        plan.notes.append("All optional tools are already installed.")
        return plan

    if system == "linux":
        manager = next((m for m in LINUX_PACKAGES if which(m)), None)
        if manager is None:
            plan.notes.append("No supported package manager found (apt, dnf, pacman, zypper).")
            plan.notes.append(f"Install manually: steghide, binwalk, exiftool; stegseek: {STEGSEEK_RELEASES}")
            return plan
        packages = dict(zip(TOOL_ORDER, LINUX_PACKAGES[manager], strict=True))
        if manager == "apt-get":
            plan.steps.append(Step("Refresh package lists", _sudo(["apt-get", "update"], which)))
        for tool in TOOL_ORDER:
            if tool not in todo:
                continue
            package = packages[tool]
            if package is None:
                plan.notes.append(f"{tool}: not packaged for {manager}; get it from {STEGSEEK_RELEASES}")
                continue
            install = {"apt-get": ["apt-get", "install", "-y", package],
                       "dnf": ["dnf", "install", "-y", package],
                       "pacman": ["pacman", "-S", "--noconfirm", package],
                       "zypper": ["zypper", "--non-interactive", "install", package]}[manager]
            hint = f"{tool}: try {STEGSEEK_RELEASES}" if tool == "stegseek" else ""
            plan.steps.append(Step(f"Install {tool}", _sudo(install, which), hint))
        if "zsteg" in todo:
            if which("gem"):
                plan.steps.append(Step("Install zsteg", _sudo(["gem", "install", "zsteg"], which)))
            else:
                plan.notes.append("zsteg: needs Ruby first (e.g. sudo apt install ruby), then: sudo gem install zsteg")

    elif system == "macos":
        if not which("brew"):
            plan.notes.append('Homebrew not found. Install it from https://brew.sh then re-run.')
            return plan
        for tool in todo:
            if tool == "zsteg":
                if which("gem"):
                    plan.steps.append(Step("Install zsteg", ["gem", "install", "zsteg"]))
                continue
            plan.steps.append(Step(f"Install {tool}", ["brew", "install", tool]))

    else:  # windows
        if "exiftool" in todo:
            if which("winget"):
                plan.steps.append(Step("Install exiftool", [
                    "winget", "install", "-e", "--id", "OliverBetz.ExifTool",
                    "--accept-package-agreements", "--accept-source-agreements"]))
            else:
                plan.notes.append("exiftool: install winget (App Installer) or download from https://exiftool.org")
        linux_tools = [t for t in ("steghide", "binwalk", "stegseek") if t in todo]
        if linux_tools:
            if which("wsl") and external._wsl_usable():
                plan.steps.append(Step("Refresh package lists in WSL",
                                       ["wsl", "-e", "sudo", "apt-get", "update"]))
                pkgs = {"steghide": "steghide", "binwalk": "binwalk", "stegseek": "stegseek"}
                for tool in linux_tools:
                    plan.steps.append(Step(f"Install {tool} in WSL",
                                           ["wsl", "-e", "sudo", "apt-get", "install", "-y", pkgs[tool]],
                                           f"{tool}: try {STEGSEEK_RELEASES}" if tool == "stegseek" else ""))
            else:
                plan.notes.append(
                    "steghide / binwalk / stegseek are Linux tools. Enable WSL once "
                    "(admin PowerShell: wsl --install -d Ubuntu, then reboot) and re-run "
                    "this command - PlaneSight will then use them automatically.")
    return plan


def run(assume_yes: bool = False, dry_run: bool = False) -> int:
    plan = build_plan()
    print(f"PlaneSight - optional tool installer ({plan.system}, {platform.platform()})\n")
    for note in plan.notes:
        print(f"  note: {note}")
    if not plan.steps:
        return 0
    print("\nThe following commands will be run:")
    for step in plan.steps:
        print(f"  $ {' '.join(step.cmd)}")
    if dry_run:
        print("\n(dry run - nothing was executed)")
        return 0
    if not assume_yes:
        if not sys.stdin or not sys.stdin.isatty():
            print("\nNot running interactively - pass --yes to confirm.")
            return 2
        if input("\nProceed? [y/N] ").strip().lower() not in ("y", "yes"):
            print("Cancelled.")
            return 1

    failures = []
    for step in plan.steps:
        print(f"\n== {step.title}")
        try:
            code = subprocess.call(step.cmd)
        except OSError as exc:
            print(f"   could not run: {exc}")
            code = 1
        if code != 0:
            failures.append(step)
            print(f"   FAILED (exit code {code}). {step.hint}".rstrip())
    external.clear_cache()
    print("\n" + external.tool_status_report())
    return 1 if failures else 0
