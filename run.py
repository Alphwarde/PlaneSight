#!/usr/bin/env python3
"""Launcher: installs missing Python libraries automatically, then starts PlaneSight.

    python run.py                  open the GUI
    python run.py image.png        open the GUI with an image loaded
    python run.py scan image.png   headless analysis (see: python run.py --help)
    python run.py --install-tools  install optional tools (binwalk, steghide, ...)
"""

import sys

from planesight import bootstrap


def main() -> int:
    argv = sys.argv[1:]
    # `--install-tools` is a friendlier spelling of the `install-tools` sub-command
    if "--install-tools" in argv:
        sys.argv[1:] = ["install-tools"] + [a for a in argv if a != "--install-tools"]
    headless_help = any(a in ("-h", "--help", "--version") for a in argv)
    wants_gui = not argv or argv[0] in ("gui",) or (argv[0] not in (
        "scan", "decode", "encode", "planes", "check", "install-tools", "--install-tools")
        and not argv[0].startswith("-"))
    if not headless_help:
        bootstrap.ensure(require_tk=wants_gui)

    from planesight.cli import main as cli_main
    return cli_main(sys.argv[1:])


if __name__ == "__main__":
    raise SystemExit(main())
