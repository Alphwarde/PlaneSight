"""LSB steganography: encode, decode and brute-force scan.

Two stream layouts are supported:

* **header mode** - the format written by :func:`encode`: a 4-byte big-endian payload length
  followed by the payload, bits taken MSB-first from the low ``n`` bits of every selected
  channel sample, in row-major pixel order.
* **raw mode** - a plain bit stream with no header, exactly what most CTF challenges and
  tools such as zsteg / StegSolve produce. Bit packing (``msb``/``lsb``) and scan direction
  (``row`` = zsteg's ``xy``, ``col`` = ``yx``) are selectable.

All pixel work is vectorised with numpy.
"""

from __future__ import annotations

import re

import numpy as np

CHANNEL_INDEX = {"R": 0, "G": 1, "B": 2, "A": 3}
HEADER_SIZE = 4
MAX_PAYLOAD = 2**32 - 1

RGB_CHANNEL_SETS = ["RGB", "R", "G", "B", "RG", "RB", "GB", "BGR", "GR", "BR", "BG"]
ALPHA_CHANNEL_SETS = ["A", "RGBA", "ABGR"]


# ── validation helpers ───────────────────────────────────────────────────────

def as_array(image) -> np.ndarray:
    """Validate an image and return it as (H, W, C) uint8 with C in (3, 4)."""
    arr = np.asarray(image)
    if arr.dtype != np.uint8:
        raise ValueError("image must be an 8-bit (uint8) array")
    if arr.ndim == 2:
        return np.stack([arr] * 3, axis=-1)
    if arr.ndim == 3 and arr.shape[2] == 1:
        return np.repeat(arr, 3, axis=2)
    if arr.ndim == 3 and arr.shape[2] in (3, 4):
        return arr
    raise ValueError(f"unsupported image shape {arr.shape}")


def check_bits(bits_per_channel) -> int:
    try:
        n = int(bits_per_channel)
    except (TypeError, ValueError):
        raise ValueError("bits per channel must be a whole number") from None
    if not 1 <= n <= 8:
        raise ValueError("bits per channel must be between 1 and 8")
    return n


def parse_channels(channels: str, n_image_channels: int = 3) -> list[int]:
    """Turn ``"RGB"``/``"bgr"``/``"R,G"`` into a de-duplicated list of array indices."""
    seen: list[int] = []
    for ch in str(channels).upper():
        if ch.isspace() or ch in ",;":
            continue
        if ch not in CHANNEL_INDEX:
            raise ValueError(f"unknown channel '{ch}' (use R, G, B or A)")
        idx = CHANNEL_INDEX[ch]
        if idx >= n_image_channels:
            raise ValueError("this image has no alpha channel")
        if idx not in seen:
            seen.append(idx)
    if not seen:
        raise ValueError("select at least one channel (R, G, B, A)")
    return seen


def capacity(image, bits_per_channel: int = 1, channels: str = "RGB") -> int:
    """Largest payload (bytes) that :func:`encode` can hide in this image."""
    arr = as_array(image)
    n = check_bits(bits_per_channel)
    idx = parse_channels(channels, arr.shape[2])
    total_bits = arr.shape[0] * arr.shape[1] * len(idx) * n
    return max(0, total_bits // 8 - HEADER_SIZE)


# ── raw bit-stream extraction ────────────────────────────────────────────────

def extract_bits(image, bits_per_channel: int = 1, channels: str = "RGB",
                 bit_order: str = "msb", scan: str = "row",
                 max_bytes: int | None = None) -> bytes:
    """Read the low bits of the selected channels as a headerless byte stream.

    ``bit_order`` is how bits are packed into bytes (``msb`` = first bit is the high bit).
    ``scan`` is ``row`` (left-to-right, top-to-bottom) or ``col`` (top-to-bottom, left-to-right).
    """
    arr = as_array(image)
    n = check_bits(bits_per_channel)
    idx = parse_channels(channels, arr.shape[2])
    if bit_order not in ("msb", "lsb"):
        raise ValueError("bit_order must be 'msb' or 'lsb'")
    if scan not in ("row", "col"):
        raise ValueError("scan must be 'row' or 'col'")

    if scan == "col":
        arr = arr.swapaxes(0, 1)
    if max_bytes is not None:
        max_bytes = max(0, int(max_bytes))
        need_samples = -(-max_bytes * 8 // n)
        need_pixels = -(-need_samples // len(idx))
        rows = -(-need_pixels // arr.shape[1])
        arr = arr[:rows]
    samples = arr[:, :, idx].reshape(-1)
    if max_bytes is not None:
        samples = samples[:need_samples]

    low = samples & np.uint8((1 << n) - 1)
    shifts = np.arange(n - 1, -1, -1, dtype=np.uint8)
    bits = ((low[:, None] >> shifts) & 1).astype(np.uint8).reshape(-1)
    n_bytes = len(bits) // 8
    if max_bytes is not None:
        n_bytes = min(n_bytes, max_bytes)
    bits = bits[: n_bytes * 8]
    return np.packbits(bits, bitorder="big" if bit_order == "msb" else "little").tobytes()


# ── header-mode encode / decode ──────────────────────────────────────────────

def encode(image, payload: bytes, bits_per_channel: int = 1,
           channels: str = "RGB") -> np.ndarray:
    """Hide ``payload`` in ``image`` and return the stego image (the input is not modified)."""
    arr = as_array(image)
    n = check_bits(bits_per_channel)
    idx = parse_channels(channels, arr.shape[2])
    payload = bytes(payload)
    if len(payload) > MAX_PAYLOAD:
        raise ValueError("payload is larger than 4 GiB")

    data = len(payload).to_bytes(HEADER_SIZE, "big") + payload
    bits = np.unpackbits(np.frombuffer(data, dtype=np.uint8))
    pad = (-len(bits)) % n
    if pad:
        bits = np.concatenate([bits, np.zeros(pad, dtype=np.uint8)])
    weights = (1 << np.arange(n - 1, -1, -1)).astype(np.uint16)
    values = (bits.reshape(-1, n).astype(np.uint16) * weights).sum(axis=1).astype(np.uint8)

    total_samples = arr.shape[0] * arr.shape[1] * len(idx)
    if len(values) > total_samples:
        raise ValueError(
            f"Payload too large. Capacity: {capacity(arr, n, channels)} bytes, "
            f"needed: {len(payload)} bytes"
        )

    stego = arr.copy()
    flat = stego[:, :, idx].reshape(-1)  # fancy indexing -> private copy
    keep = np.uint8(255 ^ ((1 << n) - 1))
    flat[: len(values)] = (flat[: len(values)] & keep) | values
    stego[:, :, idx] = flat.reshape(arr.shape[0], arr.shape[1], len(idx))
    return stego


def decode(image, bits_per_channel: int = 1, channels: str = "RGB") -> bytes:
    """Extract a payload written by :func:`encode`. Returns ``b""`` if none is present."""
    arr = as_array(image)
    n = check_bits(bits_per_channel)
    parse_channels(channels, arr.shape[2])
    room = capacity(arr, n, channels)
    if room <= 0:
        return b""
    header = extract_bits(arr, n, channels, max_bytes=HEADER_SIZE)
    if len(header) < HEADER_SIZE:
        return b""
    length = int.from_bytes(header, "big")
    if length == 0 or length > room:
        return b""
    return extract_bits(arr, n, channels, max_bytes=HEADER_SIZE + length)[HEADER_SIZE:]


# ── content classification ───────────────────────────────────────────────────

def detect_magic(data: bytes) -> str | None:
    """Identify well-known file types by their leading bytes (with sanity checks)."""
    d = data
    if d.startswith(b"\xff\xd8\xff"):
        return "JPEG"
    if d.startswith(b"\x89PNG\r\n\x1a\n"):
        return "PNG"
    if d[:6] in (b"GIF87a", b"GIF89a"):
        return "GIF"
    if d.startswith(b"PK\x03\x04"):
        return "ZIP"
    if d.startswith(b"%PDF-"):
        return "PDF"
    if d.startswith(b"Rar!\x1a\x07"):
        return "RAR"
    if d.startswith(b"\x1f\x8b\x08"):
        return "GZIP"
    if d.startswith(b"7z\xbc\xaf'\x1c"):
        return "7-Zip"
    if re.match(rb"BZh[1-9]1AY&SY", d):
        return "BZIP2"
    if d.startswith(b"\xfd7zXZ\x00"):
        return "XZ"
    if d.startswith(b"\x7fELF"):
        return "ELF"
    if d.startswith(b"SQLite format 3\x00"):
        return "SQLite"
    if d.startswith(b"OggS\x00"):
        return "OGG"
    if d.startswith(b"fLaC"):
        return "FLAC"
    if d.startswith(b"ID3") and len(d) > 4 and d[3] in (2, 3, 4):
        return "MP3 (ID3)"
    if d.startswith(b"RIFF") and d[8:12] in (b"WAVE", b"AVI ", b"WEBP"):
        return "RIFF/" + d[8:12].decode().strip()
    if d[4:8] == b"ftyp":
        return "MP4/MOV"
    if d[:2] == b"BM" and len(d) >= 14 and d[6:10] == b"\x00\x00\x00\x00":
        return "BMP"
    if d[:2] == b"MZ" and len(d) >= 0x40:
        pe = int.from_bytes(d[0x3C:0x40], "little")
        if pe + 4 <= len(d) and d[pe:pe + 4] == b"PE\x00\x00":
            return "Windows PE"
    return None


# ── content classification: is this decoded stream hidden content or just noise? ─────────
#
# A plane of a smooth image is highly structured, and that structure often *looks* like text
# (ramps such as "MNOABCDEF", periodic runs such as "GVGVGV"). Printable-character checks alone
# therefore raise false alarms on clean pictures. Candidates must also look like language, which
# is judged with a small English letter-bigram model (see ``_english.py``).

_TEXT = rb"[A-Za-z0-9 _\-.,:;!?{}()\[\]'\"/@#=+*&%$<>\n\r\t]"
_TEXT_START = re.compile(_TEXT + rb"{10,}")
_TEXT_RUN = re.compile(_TEXT + rb"{24,}")
_FLAG = re.compile(rb"(?i)([a-z0-9_]{2,16})\{([A-Za-z0-9_\-!@#$%^&*(). :,'=+/]{3,120})\}")
_BASE64 = re.compile(rb"[A-Za-z0-9+/]{20,}={0,2}")
_HEX = re.compile(rb"(?:[0-9a-fA-F]{2}){12,}")
_FLAG_WORDS = re.compile(r"(?i)flag|ctf|htb|thm|secret|pass|key")
ENGLISH_THRESHOLD = -3.7  # mean ln P per character; real text scores about -2 .. -3.3


def printable_preview(data: bytes, limit: int = 160) -> str:
    return "".join(chr(b) if 32 <= b < 127 else "." for b in data[:limit])


def english_score(data: bytes) -> float:
    """Mean log-probability per character under an English letter-bigram model."""
    from ._english import TABLE

    def symbol(b: int) -> int:
        c = b | 0x20 if 65 <= b <= 90 else b  # fold upper case
        if 97 <= c <= 122:
            return c - 97
        return 26 if c in (32, 9, 10, 13, 95, 45) else 27

    syms = [symbol(b) for b in data]
    if len(syms) < 2:
        return -99.0
    # Punctuation/digits ("other", symbol 27) are rare in prose, so they carry a fixed cost
    # instead of the corpus statistics (which are inflated by code samples).
    total = sum(-45 if b == 27 else -30 if a == 27 else TABLE[a][b] for a, b in zip(syms, syms[1:], strict=False))
    return total / 10.0 / (len(syms) - 1)


def _smooth_fraction(seg: bytes) -> float:
    """Share of neighbouring bytes that differ by <= 3 (high for gradient ramps)."""
    if len(seg) < 2:
        return 1.0
    arr = np.frombuffer(seg, dtype=np.uint8).astype(np.int16)
    return float(np.mean(np.abs(np.diff(arr)) <= 3))


def _bigram_diversity(seg: bytes) -> float:
    """Distinct byte pairs / pairs. Periodic noise ('GVGVGV', 'DDDDDD') scores low."""
    pairs = len(seg) - 1
    return len({seg[i:i + 2] for i in range(pairs)}) / pairs if pairs > 0 else 0.0


def _structured(seg: bytes, min_distinct: int, min_bigrams: float = 0.4) -> bool:
    """True when ``seg`` has the variety of real content (not ramps / repetition)."""
    return (len(set(seg)) >= min_distinct and _smooth_fraction(seg) <= 0.5
            and _bigram_diversity(seg) >= min_bigrams)


def _looks_english(seg: bytes) -> bool:
    return sum(chr(b).isalpha() for b in seg) >= 3 and english_score(seg) > ENGLISH_THRESHOLD


def _decodes_to_content(seg: bytes, kind: str) -> bool:
    """base64/hex strings only count when they decode to mostly-printable text or a known file."""
    import base64
    import binascii
    try:
        raw = binascii.unhexlify(seg) if kind == "hex" else base64.b64decode(seg + b"=" * (-len(seg) % 4))
    except (binascii.Error, ValueError):
        return False
    if len(raw) < 8:
        return False
    if detect_magic(raw):
        return True
    return sum(32 <= b < 127 or b in (9, 10, 13) for b in raw) / len(raw) >= 0.9


def classify(data: bytes) -> dict | None:
    """Decide whether a decoded stream looks like hidden content. ``None`` means noise."""
    if len(data) < 4:
        return None
    magic = detect_magic(data)
    if magic:
        return {"type": f"file: {magic}", "score": 100}

    for m in _FLAG.finditer(data):
        whole, inner = m.group(), m.group(2)
        known = _FLAG_WORDS.search(m.group(1).decode("latin-1"))
        if _structured(inner, 3, 0.7) and (known or english_score(whole) > -4.5):
            return {"type": "flag-like text", "score": 95,
                    "preview": printable_preview(data[m.start():])}

    m = _TEXT_START.match(data)
    if m and _structured(m.group(), 5) and _looks_english(m.group()):
        return {"type": "text", "score": 80}
    for m in _TEXT_RUN.finditer(data):
        if (_structured(m.group(), 8) and m.group().count(b" ") >= 2 and _looks_english(m.group())):
            return {"type": "text (inside stream)", "score": 60,
                    "preview": printable_preview(data[m.start():])}

    for m in _BASE64.finditer(data):
        seg = m.group()
        if _structured(seg, 14, 0.8) and _decodes_to_content(seg, "base64"):
            return {"type": "base64-looking text", "score": 55,
                    "preview": printable_preview(data[m.start():])}
    for m in _HEX.finditer(data):
        if _structured(m.group(), 8, 0.8) and (len(m.group()) >= 32 or _decodes_to_content(m.group(), "hex")):
            return {"type": "hex string", "score": 50, "preview": printable_preview(data[m.start():])}
    return None


# ── configuration labels (zsteg-style) ───────────────────────────────────────

def config_label(bits: int, channels: str, bit_order: str = "msb", scan: str = "row",
                 mode: str = "raw") -> str:
    base = f"b{bits},{channels.lower()},{bit_order},{'xy' if scan == 'row' else 'yx'}"
    return base if mode == "raw" else f"hdr,{base}"


def parse_config(label: str) -> dict:
    """Inverse of :func:`config_label`."""
    parts = [p.strip().lower() for p in label.split(",")]
    cfg = {"mode": "raw", "bits": 1, "channels": "RGB", "bit_order": "msb", "scan": "row"}
    for p in parts:
        if p == "hdr":
            cfg["mode"] = "header"
        elif re.fullmatch(r"b\d", p):
            cfg["bits"] = int(p[1])
        elif p in ("msb", "lsb"):
            cfg["bit_order"] = p
        elif p == "xy":
            cfg["scan"] = "row"
        elif p == "yx":
            cfg["scan"] = "col"
        elif p and set(p) <= set("rgba"):
            cfg["channels"] = p.upper()
    return cfg


# ── scanning ─────────────────────────────────────────────────────────────────

def _channel_sets(arr: np.ndarray) -> list[str]:
    sets = list(RGB_CHANNEL_SETS)
    if arr.shape[2] == 4:
        sets += ALPHA_CHANNEL_SETS
    return sets


def scan_header(image, max_bits: int = 4) -> list[dict]:
    """Try to decode a PlaneSight-format payload with every common configuration."""
    arr = as_array(image)
    out, seen = [], set()
    for n in range(1, max_bits + 1):
        for chs in _channel_sets(arr):
            data = decode(arr, n, chs)
            if not data:
                continue
            key = data[:256]
            if key in seen:
                continue
            hit = classify(data[:4096])
            if hit is None:
                head = data[:4096]
                if len(data) >= 16 and _structured(head, min(16, len(data) // 2)):
                    hit = {"type": "binary data", "score": 70}
                elif len(data) >= 3 and all(32 <= b < 127 for b in data) and english_score(data) > -4.5:
                    hit = {"type": "text", "score": 75}
                else:
                    continue  # just the image's own structure
            seen.add(key)
            out.append({
                "config": config_label(n, chs, mode="header"),
                "type": hit["type"], "score": hit["score"] + 5,
                "length": len(data), "preview": hit.get("preview") or printable_preview(data),
                "data": data,
            })
    return out


def scan_raw(image, max_bytes: int = 4096, bits=(1, 2, 3, 4)) -> list[dict]:
    """zsteg-style sweep over bit depth, channel order, bit packing and scan direction."""
    arr = as_array(image)
    out, seen = [], set()
    for scan in ("row", "col"):
        for n in bits:
            for chs in _channel_sets(arr):
                for order in ("msb", "lsb"):
                    data = extract_bits(arr, n, chs, order, scan, max_bytes)
                    hit = classify(data)
                    if not hit:
                        continue
                    key = data[:128]
                    if key in seen:
                        continue
                    seen.add(key)
                    out.append({
                        "config": config_label(n, chs, order, scan),
                        "type": hit["type"], "score": hit["score"],
                        "length": len(data),
                        "preview": hit.get("preview") or printable_preview(data),
                    })
    return out


def scan_all(image) -> list[dict]:
    """Header-mode and raw-mode scans combined, best matches first."""
    results = scan_header(image) + scan_raw(image)
    results.sort(key=lambda r: -r["score"])
    return results


def brute_scan(image) -> list[dict]:
    """Backward-compatible alias for :func:`scan_all`."""
    return scan_all(image)
