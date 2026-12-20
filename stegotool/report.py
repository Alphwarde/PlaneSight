"""The "full analysis" report, shared by the GUI console and the command line.

``emit(text, tag)`` receives the output; ``tag`` is one of ``header``, ``success``, ``warn``,
``error``, ``dim`` or ``None``.
"""

from __future__ import annotations

import os
import traceback
from collections.abc import Callable

from . import analysis, external, lsb
from .imaging import load_image

Emit = Callable[[str, "str | None"], None]


def section(emit: Emit, title: str) -> None:
    emit("\n" + "=" * 60 + "\n", "dim")
    emit(f"  {title}\n", "header")
    emit("=" * 60 + "\n", "dim")


def _guard(emit: Emit, title: str, fn: Callable[[], None]) -> None:
    section(emit, title)
    try:
        fn()
    except Exception as exc:  # one failing section must never abort the report
        emit(f"  Section failed: {exc}\n", "error")
        emit(traceback.format_exc() + "\n", "dim")


def _external(emit: Emit, runner: Callable[[], tuple[bool, str]]) -> None:
    ok, text = runner()
    missing = "Not installed" in text
    emit(text + "\n", "success" if ok else ("dim" if missing else "error"))


def run_report(image_path: str, emit: Emit, passphrase: str = "",
               image=None, use_external: bool = True) -> None:
    """Run every built-in check (and the optional external tools) against ``image_path``."""
    emit(">> Running full analysis...\n", "header")
    with open(image_path, "rb") as fh:
        raw = fh.read()
    if image is None:
        image = load_image(image_path)

    def file_info():
        emit(f"  Path : {image_path}\n")
        emit(f"  Size : {len(raw):,} bytes\n")
        for name, digest in analysis.file_hashes(raw).items():
            emit(f"  {name:<7}: {digest}\n", "dim")

    def exif():
        for key, value in analysis.extract_exif(image_path).items():
            emit(f"  {key}: ", "dim")
            emit(f"{value}\n")

    def structure():
        info = analysis.inspect_structure(raw)
        emit(f"  Container : {info['format'] or 'unknown'}\n")
        for line in info["details"]:
            emit(f"  {line}\n", "dim")
        for note in info["notes"]:
            emit(f"  ! {note}\n", "warn")
        if info["trailing"]:
            tail = raw[info["end"]:]
            kind = lsb.detect_magic(tail) or "unknown data"
            emit(f"  ! {info['trailing']:,} bytes appended after the end of the image "
                 f"(offset 0x{info['end']:X}) - looks like: {kind}\n", "warn")
            emit(f"    preview: {lsb.printable_preview(tail, 100)}\n", "dim")
            emit("    Use [carve trailing] to save them.\n", "dim")
        elif info["end"] is not None:
            emit("  No data appended after the end of the image.\n", "success")

    def strings():
        everything = analysis.extract_strings(analysis.mask_compressed(raw), min_len=6)
        found = [s for s in everything if analysis.looks_like_text(s)]
        if not found:
            emit("  (no readable text found)\n", "dim")
        for s in found[:60]:
            emit(f"  {s}\n")
        if len(found) > 60:
            emit(f"  ... and {len(found) - 60} more\n", "dim")
        emit("  (compressed pixel data is skipped; "
             f"{len(found)} readable of {len(everything)} raw strings)\n", "dim")

    def signatures():
        sigs = analysis.find_file_signatures(raw)
        if not sigs:
            emit("  (none found)\n", "dim")
        for s in sigs[:40]:
            note = "  (file's own header)" if s["is_header"] else ""
            emit(f"  0x{s['offset']:08X}  ", "warn")
            emit(f"{s['type']}  ({s['magic']}){note}\n")
        if len(sigs) > 40:
            emit(f"  ... and {len(sigs) - 40} more\n", "dim")

    def statistics():
        for key, value in analysis.image_statistics(image).items():
            if isinstance(value, dict):
                emit(f"\n  [{key}]\n", "header")
                for k2, v2 in value.items():
                    emit(f"    {k2}: {v2:.4f}\n" if isinstance(v2, float) else f"    {k2}: {v2}\n")
            else:
                emit(f"  {key}: {value:.4f}\n" if isinstance(value, float) else f"  {key}: {value}\n")

    def lsb_scan():
        results = lsb.scan_all(image)
        if not results:
            emit("  (nothing detected - 1 to 4 bit LSB, all channel orders, both directions)\n", "dim")
        for r in results[:25]:
            emit(f"  [{r['config']}] ", "warn")
            emit(f"{r['type']} ({r['length']} bytes)\n")
            emit(f"    {r['preview'][:150]}\n\n")
        if len(results) > 25:
            emit(f"  ... and {len(results) - 25} more\n", "dim")

    _guard(emit, "FILE", file_info)
    _guard(emit, "EXIF / METADATA", exif)
    _guard(emit, "FILE STRUCTURE / APPENDED DATA", structure)
    _guard(emit, "STRINGS (readable, min 6 chars)", strings)
    _guard(emit, "EMBEDDED FILE SIGNATURES", signatures)
    _guard(emit, "IMAGE STATISTICS", statistics)
    _guard(emit, "ZSTEG-STYLE LSB SCAN", lsb_scan)

    if use_external:
        _guard(emit, "EXIFTOOL", lambda: _external(emit, lambda: external.run_exiftool(image_path)))
        _guard(emit, "BINWALK", lambda: _external(emit, lambda: external.run_binwalk(image_path)))
        _guard(emit, "ZSTEG", lambda: _external(emit, lambda: external.run_zsteg(image_path)))

        def steghide():
            emit(f"  Passphrase: '{passphrase}'\n" if passphrase else "  Trying empty passphrase...\n", "dim")
            _external(emit, lambda: external.run_steghide_extract(image_path, passphrase=passphrase))

        _guard(emit, "STEGHIDE", steghide)

    emit("\n>> Analysis complete.\n", "header")


def plain_report(image_path: str, **kwargs) -> str:
    """Run the report and return it as plain text."""
    parts: list[str] = []
    run_report(image_path, lambda text, tag=None: parts.append(text), **kwargs)
    return "".join(parts)


def default_report_name(image_path: str) -> str:
    return os.path.splitext(os.path.basename(image_path))[0] + "_report.txt"
