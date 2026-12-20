"""Command-line entry point: ``planesight`` (GUI by default) plus headless sub-commands."""

from __future__ import annotations

import argparse
import os
import sys

from . import __version__

COMMANDS = ("gui", "scan", "decode", "encode", "planes", "check", "install-tools")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="planesight",
        description="PlaneSight - steganography analysis and encoding. "
                    "Run without arguments (or with an image path) to open the GUI.")
    p.add_argument("--version", action="version", version=f"PlaneSight {__version__}")
    sub = p.add_subparsers(dest="command", metavar="command")

    g = sub.add_parser("gui", help="open the graphical interface")
    g.add_argument("image", nargs="?", help="image to open")

    s = sub.add_parser("scan", help="run the full analysis on an image and print the report")
    s.add_argument("image")
    s.add_argument("-p", "--passphrase", default="", help="steghide passphrase (default: empty)")
    s.add_argument("--no-external", action="store_true", help="skip binwalk/steghide/zsteg/exiftool")
    s.add_argument("-o", "--output", help="also save the report to this file")

    d = sub.add_parser("decode", help="extract hidden data with LSB decoding")
    d.add_argument("image")
    d.add_argument("--bits", type=int, default=1, help="LSBs per channel, 1-8 (default 1)")
    d.add_argument("--channels", default="RGB", help="channel order, e.g. RGB, BGR, R, A (default RGB)")
    d.add_argument("--mode", choices=("header", "raw"), default="header",
                   help="header = PlaneSight format, raw = plain bit stream like zsteg (default header)")
    d.add_argument("--bit-order", choices=("msb", "lsb"), default="msb", help="raw mode bit packing")
    d.add_argument("--scan", choices=("row", "col"), default="row", help="raw mode: row=xy, col=yx")
    d.add_argument("--max-bytes", type=int, default=0, help="raw mode: stop after N bytes (0 = all)")
    d.add_argument("-o", "--output", help="write the bytes to a file instead of printing")

    e = sub.add_parser("encode", help="hide text or a file in an image (output must be lossless)")
    e.add_argument("image")
    e.add_argument("output", help="output image (.png/.bmp/.tiff)")
    src = e.add_mutually_exclusive_group(required=True)
    src.add_argument("--text", help="secret text")
    src.add_argument("--file", help="file to hide")
    e.add_argument("--bits", type=int, default=1)
    e.add_argument("--channels", default="RGB")

    b = sub.add_parser("planes", help="save every bit plane of an image as PNG files")
    b.add_argument("image")
    b.add_argument("outdir")

    sub.add_parser("check", help="show Python, libraries and external-tool status")

    t = sub.add_parser("install-tools", help="install optional tools (binwalk, steghide, ...)")
    t.add_argument("-y", "--yes", action="store_true", help="do not ask for confirmation")
    t.add_argument("--dry-run", action="store_true", help="only print the commands")
    return p


def _out(text: str) -> None:
    sys.stdout.write(text)
    sys.stdout.flush()


def _cmd_scan(args) -> int:
    from .report import run_report
    parts: list[str] = []

    def emit(text, tag=None):
        parts.append(text)
        _out(text)

    run_report(args.image, emit, passphrase=args.passphrase, use_external=not args.no_external)
    if args.output:
        with open(args.output, "w", encoding="utf-8") as fh:
            fh.write("".join(parts))
        _out(f"\nReport saved to {args.output}\n")
    return 0


def _cmd_decode(args) -> int:
    from . import lsb
    from .imaging import load_image

    image = load_image(args.image)
    if args.mode == "header":
        data = lsb.decode(image, args.bits, args.channels)
    else:
        data = lsb.extract_bits(image, args.bits, args.channels, args.bit_order, args.scan,
                                args.max_bytes or None)
    if not data:
        sys.stderr.write("No hidden data found with these settings.\n")
        return 1
    if args.output:
        with open(args.output, "wb") as fh:
            fh.write(data)
        _out(f"Wrote {len(data)} bytes to {args.output}"
             f"{' (' + lsb.detect_magic(data) + ')' if lsb.detect_magic(data) else ''}\n")
        return 0
    try:
        _out(data.decode("utf-8") + "\n")
    except UnicodeDecodeError:
        kind = lsb.detect_magic(data)
        sys.stderr.write(f"{len(data)} bytes of binary data{f' ({kind})' if kind else ''}; "
                         "use -o FILE to save them.\n")
        _out(lsb.printable_preview(data, 200) + "\n")
    return 0


def _cmd_encode(args) -> int:
    from . import lsb
    from .imaging import load_image, save_image

    payload = args.text.encode("utf-8") if args.text is not None else open(args.file, "rb").read()
    image = load_image(args.image)
    stego = lsb.encode(image, payload, args.bits, args.channels)
    save_image(args.output, stego)
    _out(f"Hid {len(payload)} bytes in {args.output} "
         f"({args.bits}-bit, {args.channels.upper()}; capacity "
         f"{lsb.capacity(image, args.bits, args.channels)} bytes)\n")
    return 0


def _cmd_planes(args) -> int:
    from . import bit_planes
    from .imaging import has_alpha, load_image, save_image

    image = load_image(args.image)
    os.makedirs(args.outdir, exist_ok=True)
    count = 0
    for label, channel, bit in bit_planes.get_all_plane_labels(has_alpha(image)):
        name = label.lower().replace(" ", "_") + ".png"
        save_image(os.path.join(args.outdir, name), bit_planes.get_bit_plane(image, channel, bit))
        count += 1
    _out(f"Saved {count} bit planes to {args.outdir}\n")
    return 0


def _cmd_check(_args) -> int:
    from . import bootstrap, external
    _out(f"PlaneSight {__version__}\n")
    _out(f"Python    {sys.version.split()[0]} ({sys.executable})\n")
    for module, (_spec, dist, _minimum) in bootstrap.REQUIREMENTS.items():
        try:
            import importlib.metadata as md
            _out(f"{dist:<9} {md.version(dist)}\n")
        except Exception:
            _out(f"{dist:<9} NOT INSTALLED (module {module})\n")
    _out(f"tkinter   {'ok' if bootstrap.tkinter_available() else 'MISSING - ' + bootstrap.tkinter_hint()}\n\n")
    _out(external.tool_status_report() + "\n")
    return 0


def _cmd_gui(args) -> int:
    from . import bootstrap
    if not bootstrap.tkinter_available():
        sys.stderr.write(bootstrap.tkinter_hint() + "\n")
        return 1
    from .app import run_gui
    run_gui(getattr(args, "image", None))
    return 0


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")  # never crash on odd characters in a console
        except Exception:
            pass
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] not in COMMANDS and not argv[0].startswith("-") and os.path.exists(argv[0]):
        argv = ["gui", *argv[:1]]
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command in (None, "gui"):
            return _cmd_gui(args)
        if args.command == "install-tools":
            from .tools_installer import run
            return run(assume_yes=args.yes, dry_run=args.dry_run)
        handler = {"scan": _cmd_scan, "decode": _cmd_decode, "encode": _cmd_encode,
                   "planes": _cmd_planes, "check": _cmd_check}[args.command]
        return handler(args)
    except (ValueError, OSError) as exc:
        sys.stderr.write(f"error: {exc}\n")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
