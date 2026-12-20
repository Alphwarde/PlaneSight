"""AperiSolve-style static analysis: strings, signatures, file structure, EXIF, statistics."""

from __future__ import annotations

import hashlib
import re
import zlib

import numpy as np

from . import lsb

# ── strings ──────────────────────────────────────────────────────────────────

def extract_strings(data: bytes, min_len: int = 4) -> list[str]:
    """Printable ASCII runs of at least ``min_len`` characters."""
    pattern = re.compile(rb"[\x20-\x7e]{%d,}" % max(1, int(min_len)))
    return [m.decode("ascii") for m in pattern.findall(data)]


_WORDLIKE = re.compile(r"[A-Za-z]{4}")


def looks_like_text(text: str) -> bool:
    """Heuristic used to hide the junk strings that compressed image data produces."""
    if not _WORDLIKE.search(text):
        return False
    good = sum(c.isalnum() or c in " _-.,:;!?@/\\{}()[]=+'\"#" for c in text)
    return good / len(text) >= 0.85


# ── embedded file signatures ─────────────────────────────────────────────────

_SIGNATURES: list[tuple[re.Pattern, str]] = [
    (re.compile(rb"\xff\xd8\xff[\xe0-\xef\xdb\xfe]"), "JPEG image"),
    (re.compile(rb"\x89PNG\r\n\x1a\n"), "PNG image"),
    (re.compile(rb"GIF8[79]a"), "GIF image"),
    (re.compile(rb"II\*\x00|MM\x00\*"), "TIFF image"),
    (re.compile(rb"PK\x03\x04"), "ZIP archive (local file header)"),
    (re.compile(rb"PK\x05\x06"), "ZIP archive (end of central directory)"),
    (re.compile(rb"Rar!\x1a\x07[\x00\x01]"), "RAR archive"),
    (re.compile(rb"\x1f\x8b\x08[\x00-\x1f]"), "GZIP data"),
    (re.compile(rb"BZh[1-9]1AY&SY"), "BZIP2 data"),
    (re.compile(rb"\xfd7zXZ\x00"), "XZ data"),
    (re.compile(rb"7z\xbc\xaf'\x1c"), "7-Zip archive"),
    (re.compile(rb"%PDF-1\.\d"), "PDF document"),
    (re.compile(rb"%!PS-Adobe"), "PostScript"),
    (re.compile(rb"\x7fELF[\x01\x02][\x01\x02]\x01"), "ELF executable"),
    (re.compile(rb"This program cannot be run in DOS mode"), "Windows PE (DOS stub)"),
    (re.compile(rb"\xca\xfe\xba\xbe"), "Java class / Mach-O universal"),
    (re.compile(rb"ID3[\x02-\x04]\x00"), "MP3 audio (ID3)"),
    (re.compile(rb"OggS\x00[\x00-\x07]"), "OGG container"),
    (re.compile(rb"fLaC\x00\x00\x00\x22"), "FLAC audio"),
    (re.compile(rb"(?s)RIFF....(?:WAVE|AVI |WEBP)"), "RIFF (WAV/AVI/WEBP)"),
    (re.compile(rb"(?s)....ftyp(?:isom|mp4[12]|M4A |qt  |avc1|3gp\d)"), "MP4/MOV video"),
    (re.compile(rb"SQLite format 3\x00"), "SQLite database"),
    (re.compile(rb"-----BEGIN [A-Z ]{3,30}-----"), "PEM key/certificate"),
    (re.compile(rb"ssh-(?:rsa|ed25519) AAAA"), "SSH public key"),
]
MAX_HITS_PER_SIGNATURE = 25


def find_file_signatures(data: bytes) -> list[dict]:
    """Search ``data`` for embedded file headers. Results are sorted by offset."""
    found = []
    for pattern, name in _SIGNATURES:
        for i, m in enumerate(pattern.finditer(data)):
            if i >= MAX_HITS_PER_SIGNATURE:
                break
            found.append({
                "offset": m.start(), "type": name,
                "magic": m.group()[:8].hex(), "is_header": m.start() == 0,
            })
    found.sort(key=lambda x: x["offset"])
    return found


# ── container structure and appended data ────────────────────────────────────

_PNG_STANDARD = {
    b"IHDR", b"PLTE", b"IDAT", b"IEND", b"cHRM", b"gAMA", b"iCCP", b"sBIT", b"sRGB", b"cICP",
    b"mDCV", b"cLLI", b"bKGD", b"hIST", b"tRNS", b"pHYs", b"sPLT", b"tIME", b"iTXt", b"tEXt",
    b"zTXt", b"eXIf", b"acTL", b"fcTL", b"fdAT", b"oFFs", b"sCAL", b"pCAL", b"sTER", b"gIFg",
    b"gIFx", b"gIFt",
}


def detect_format(data: bytes) -> str | None:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "PNG"
    if data.startswith(b"\xff\xd8"):
        return "JPEG"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "GIF"
    if data[:2] == b"BM":
        return "BMP"
    if data[:4] in (b"II*\x00", b"MM\x00*"):
        return "TIFF"
    if data[:4] == b"RIFF" and data[8:12] == b"WAVE":
        return "WAV"
    if data[:4] == b".snd":
        return "AU"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "WEBP"
    return None


def _inspect_png(data: bytes) -> dict:
    notes, details, opaque = [], [], []
    pos, end, saw_ihdr = 8, None, False
    while pos + 12 <= len(data):
        length = int.from_bytes(data[pos:pos + 4], "big")
        ctype = data[pos + 4:pos + 8]
        if pos + 12 + length > len(data):
            notes.append(f"chunk {ctype!r} at 0x{pos:X} is truncated (declares {length} bytes)")
            break
        body = data[pos + 8:pos + 8 + length]
        crc = int.from_bytes(data[pos + 8 + length:pos + 12 + length], "big")
        if zlib.crc32(ctype + body) & 0xFFFFFFFF != crc:
            notes.append(f"BAD CRC in {ctype.decode('latin-1')} chunk at 0x{pos:X} "
                         "(corrupted or edited header?)")
        if ctype == b"IHDR" and length == 13:
            saw_ihdr = True
            w, h = int.from_bytes(body[0:4], "big"), int.from_bytes(body[4:8], "big")
            details.append(f"IHDR: {w} x {h}, bit depth {body[8]}, colour type {body[9]}")
        if ctype in (b"IDAT", b"fdAT"):
            opaque.append((pos + 8, pos + 8 + length))
        if ctype not in _PNG_STANDARD:
            notes.append(f"non-standard chunk '{ctype.decode('latin-1')}' at 0x{pos:X} "
                         f"({length} bytes)")
        if ctype in (b"tEXt", b"zTXt", b"iTXt"):
            key = body.split(b"\x00", 1)[0][:40].decode("latin-1")
            details.append(f"{ctype.decode()} chunk '{key}' ({length} bytes)")
        pos += 12 + length
        if ctype == b"IEND":
            end = pos
            break
    if not saw_ihdr:
        notes.append("missing or malformed IHDR chunk")
    if end is None:
        notes.append("no IEND chunk found (file truncated or damaged)")
    return {"end": end, "notes": notes, "details": details, "opaque": opaque}


def _inspect_jpeg(data: bytes) -> dict:
    n, pos, end = len(data), 2, None
    notes, details, opaque = [], [], []
    while pos < n:
        if data[pos] != 0xFF:
            notes.append(f"unexpected byte 0x{data[pos]:02X} at 0x{pos:X} between segments")
            break
        while pos < n and data[pos] == 0xFF:
            pos += 1
        if pos >= n:
            break
        marker = data[pos]
        pos += 1
        if marker == 0xD9:
            end = pos
            break
        if marker == 0x00 or marker == 0x01 or 0xD0 <= marker <= 0xD8:
            continue
        if pos + 2 > n:
            break
        seg_len = int.from_bytes(data[pos:pos + 2], "big")
        body = data[pos + 2:pos + seg_len]
        if marker == 0xFE:
            details.append("COM comment: " + lsb.printable_preview(body, 120))
        elif marker == 0xE1 and body.startswith(b"Exif"):
            details.append(f"APP1 Exif segment ({seg_len} bytes)")
        elif marker == 0xE1 and (b"xpacket" in body[:80] or body.startswith(b"http://ns.adobe.com")):
            details.append(f"APP1 XMP segment ({seg_len} bytes)")
        pos += seg_len
        if marker == 0xDA:  # start of scan: skip entropy-coded data up to the next marker
            scan_start = pos
            while pos < n:
                i = data.find(b"\xff", pos)
                if i == -1 or i + 1 >= n:
                    pos = n
                    break
                nxt = data[i + 1]
                if nxt == 0x00 or 0xD0 <= nxt <= 0xD7:
                    pos = i + 2
                elif nxt == 0xFF:
                    pos = i + 1
                else:
                    pos = i
                    break
            opaque.append((scan_start, pos))
    if end is None:
        notes.append("no EOI marker found (file truncated or damaged)")
    return {"end": end, "notes": notes, "details": details, "opaque": opaque}


def _inspect_gif(data: bytes) -> dict:
    notes, details = [], []
    n = len(data)
    if n < 13:
        return {"end": None, "notes": ["truncated GIF header"], "details": details}
    flags = data[10]
    pos = 13 + (3 * (2 << (flags & 7)) if flags & 0x80 else 0)
    end = None

    def skip_sub_blocks(p: int) -> int:
        while p < n:
            size = data[p]
            p += 1 + size
            if size == 0:
                break
        return p

    while pos < n:
        block = data[pos]
        if block == 0x3B:
            end = pos + 1
            break
        if block == 0x21:
            if pos + 1 < n and data[pos + 1] == 0xFE:
                p, text = pos + 2, b""
                while p < n and data[p]:
                    text += data[p + 1:p + 1 + data[p]]
                    p += 1 + data[p]
                details.append("comment extension: " + lsb.printable_preview(text, 120))
            pos = skip_sub_blocks(pos + 2)
        elif block == 0x2C:
            if pos + 10 > n:
                break
            lflags = data[pos + 9]
            pos += 10
            if lflags & 0x80:
                pos += 3 * (2 << (lflags & 7))
            pos = skip_sub_blocks(pos + 1)
        else:
            notes.append(f"unexpected block 0x{block:02X} at 0x{pos:X}")
            break
    if end is None:
        notes.append("no GIF trailer (0x3B) found")
    return {"end": end, "notes": notes, "details": details}


def _inspect_bmp(data: bytes) -> dict:
    notes = []
    declared = int.from_bytes(data[2:6], "little") if len(data) >= 6 else 0
    end = declared if 0 < declared <= len(data) else None
    if end is None:
        notes.append("BMP header size field does not match file size")
    return {"end": end, "notes": notes, "details": []}


def inspect_structure(data: bytes) -> dict:
    """Parse the container and report data hidden after its logical end.

    Returns ``format``, ``size``, ``end`` (offset where the image ends, or ``None``),
    ``trailing`` (bytes after it), ``notes`` and ``details``.
    """
    fmt = detect_format(data)
    result = {"format": fmt, "size": len(data), "end": None, "trailing": 0,
              "notes": [], "details": [], "opaque": []}
    inspector = {"PNG": _inspect_png, "JPEG": _inspect_jpeg,
                 "GIF": _inspect_gif, "BMP": _inspect_bmp}.get(fmt)
    if inspector is None:
        if fmt is None:
            result["notes"].append("unrecognised image container")
        return result
    parsed = inspector(data)
    result.update(parsed)
    if result["end"] is not None and result["end"] < len(data):
        result["trailing"] = len(data) - result["end"]
    return result


def mask_compressed(data: bytes, info: dict | None = None) -> bytes:
    """Zero out compressed pixel data (PNG IDAT, JPEG scans) so ``strings`` sees only
    metadata, text chunks and appended data instead of high-entropy noise."""
    info = info or inspect_structure(data)
    if not info.get("opaque"):
        return data
    masked = bytearray(data)
    for start, stop in info["opaque"]:
        masked[start:stop] = bytes(max(0, stop - start))
    return bytes(masked)


def carve_trailing(data: bytes) -> bytes:
    """Return the bytes appended after the end of the image container (may be empty)."""
    info = inspect_structure(data)
    return data[info["end"]:] if info["end"] is not None else b""


# ── metadata ─────────────────────────────────────────────────────────────────

def _clean(value) -> str:
    if isinstance(value, bytes):
        value = value.decode("utf-8", errors="replace")
    return str(value).replace("\x00", "")[:200]


def extract_exif(image_path: str) -> dict:
    """Basic file info, EXIF (incl. Exif/GPS sub-IFDs) and text chunks via Pillow."""
    try:
        from PIL import Image
        from PIL.ExifTags import GPSTAGS, TAGS

        with Image.open(image_path) as img:
            info = {"Format": img.format or "Unknown", "Mode": img.mode,
                    "Size": f"{img.width} x {img.height}"}
            exif = img.getexif()
            if exif:
                for tag_id, value in exif.items():
                    info[TAGS.get(tag_id, str(tag_id))] = _clean(value)
                for ifd_id, names in ((0x8769, TAGS), (0x8825, GPSTAGS)):
                    try:
                        sub = exif.get_ifd(ifd_id)
                    except Exception:
                        sub = {}
                    for tag_id, value in sub.items():
                        info[names.get(tag_id, str(tag_id))] = _clean(value)
            for key, value in img.info.items():
                if key in ("exif", "icc_profile", "transparency"):
                    continue
                if isinstance(value, (str, bytes)):
                    label = f"PNG:{key}" if img.format == "PNG" else str(key)
                    info[label] = _clean(value)
            return info
    except Exception as exc:
        return {"Error": str(exc)}


def file_hashes(data: bytes) -> dict:
    return {"MD5": hashlib.md5(data).hexdigest(), "SHA-256": hashlib.sha256(data).hexdigest()}


# ── pixel statistics ─────────────────────────────────────────────────────────

def image_statistics(image: np.ndarray) -> dict:
    """Per-channel statistics plus the proportion of 1s in each LSB plane."""
    arr = lsb.as_array(image)
    names = ["Red", "Green", "Blue", "Alpha"][: arr.shape[2]]
    stats: dict = {}
    for i, name in enumerate(names):
        ch = arr[:, :, i]
        stats[name] = {
            "mean": float(ch.mean()), "std": float(ch.std()),
            "min": int(ch.min()), "max": int(ch.max()),
            "median": float(np.median(ch)),
            "pixels = 0": int((ch == 0).sum()), "pixels = 255": int((ch == 255).sum()),
        }
    for i, name in enumerate(names):
        stats[f"LSB ones ratio ({name})"] = float((arr[:, :, i] & 1).mean())
    flat = arr.reshape(-1, arr.shape[2]).astype(np.uint32)
    packed = flat[:, 0] | (flat[:, 1] << 8) | (flat[:, 2] << 16)
    if arr.shape[2] == 4:
        packed = packed | (flat[:, 3] << 24)
    stats["Unique colours"] = int(np.unique(packed).size)
    stats["Note"] = ("A natural image's LSB ratio is rarely exactly 0.5 per region; a value very "
                     "close to 0.5 together with noisy bit planes suggests embedded data.")
    return stats


def compute_histogram(image: np.ndarray) -> dict:
    arr = lsb.as_array(image)
    names = ["Red", "Green", "Blue", "Alpha"][: arr.shape[2]]
    return {name: np.bincount(arr[:, :, i].ravel(), minlength=256).tolist()
            for i, name in enumerate(names)}


# ── LSB sweep (zsteg-style) ──────────────────────────────────────────────────

def zsteg_scan(image: np.ndarray) -> list[dict]:
    """Sweep bit depth / channel order / bit packing / direction for hidden content."""
    return lsb.scan_all(image)
