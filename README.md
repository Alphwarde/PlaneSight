# PlaneSight

[![CI](https://github.com/Alphwarde/PlaneSight/actions/workflows/ci.yml/badge.svg)](https://github.com/OWNER/PlaneSight/actions/workflows/ci.yml)
![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue)
![Platforms](https://img.shields.io/badge/platform-Windows%20%7C%20Linux%20%7C%20macOS-lightgrey)
![License: MIT](https://img.shields.io/badge/license-MIT-green)

A steganography toolkit for CTFs and image forensics: a desktop GUI **and** a command line
for finding, extracting and hiding data in images. It only needs **numpy** and **Pillow**,
and installs them itself the first time you run it.

![Analyze tab](docs/screenshot-analyze.png)

## Features

- **Analyze** - one-click report: file structure, data appended after `IEND`/`EOI`, EXIF and
  text chunks, readable strings, embedded file signatures (ZIP, PDF, ELF, ...), statistics,
  and a **zsteg-style LSB scan** that finds headerless hidden data in every bit depth,
  channel order, bit packing and scan direction.
- **Bit planes** - browse every bit plane of every channel (StegSolve style), colour filters, XOR.
- **Decode / Encode** - LSB hiding with 1-8 bits per channel and any channel order. Text or files.
- **Stereogram** - generate and reveal autostereograms.
- **External tools (optional)** - `exiftool`, `binwalk`, `zsteg`, `steghide`, `stegseek`,
  used automatically when installed. On Windows they are run through WSL when present.
- **Fast** - vectorised numpy core: a 12 MP image encodes in well under a second.
- The GUI never freezes: all heavy work runs in a background thread.

## Install and run

You need Python 3.10+. Nothing else - dependencies are installed automatically.

**Windows** - double-click `run.bat` (offers to install Python through `winget` if missing).

**Linux / macOS**

```sh
./run.sh
```

`run.sh` offers to install `python3`, `pip`, `venv` and `tkinter` through your package manager
(apt, dnf, pacman, zypper, brew). Set `PLANESIGHT_YES=1` to skip the prompts.

**Anywhere**

```sh
python run.py              # open the GUI
python run.py image.png    # open the GUI with an image loaded
```

If the system Python refuses to install packages (PEP 668 "externally managed"), PlaneSight
falls back to `--user` and then to a private `.venv` and relaunches inside it.

Or install it as a package:

```sh
pip install .
planesight --help
```

### Optional external tools

```sh
python run.py install-tools --dry-run   # show what would be installed
python run.py install-tools             # install via apt/dnf/pacman/zypper/brew/winget/WSL
python run.py check                     # what is available?
```

Only your OS package manager is used; nothing is downloaded from other places.
`stegseek`, `steghide` and `binwalk` need Linux or WSL on Windows.

## Command line

```sh
planesight scan examples/demo_ctf.png                 # full analysis report
planesight scan photo.jpg --no-external -o report.txt
planesight decode examples/demo_header.png            # PlaneSight-format payload
planesight decode img.png --mode raw --bits 1 --channels RGB --bit-order msb
planesight encode cover.png out.png --text "meet at dawn" --bits 2
planesight encode cover.png out.png --file secret.zip
planesight planes img.png planes/                     # save all bit planes as PNGs
```

Output files are written to `~/PlaneSight_output` (override with `PLANESIGHT_OUTPUT`).

## How the hidden data is laid out

- **Header mode** (what `encode` writes): a 4-byte big-endian length, then the payload. Bits are
  stored MSB-first in the low *n* bits of the selected channels, row by row.
- **Raw mode**: a plain bit stream with no header, like `zsteg`. Configurations are named
  `b1,rgb,msb,xy` (1 bit, RGB, MSB first, rows) or `hdr,b2,rgb,msb,xy` (header mode).

Always save results as PNG/BMP/TIFF - JPEG compression destroys LSB data, and `encode` refuses it.

## Try it

`examples/` has two ready-made images (regenerate with `python examples/make_examples.py`):

| File | What is hidden |
| --- | --- |
| `demo_header.png` | a message in PlaneSight's own format - `planesight decode` prints it |
| `demo_ctf.png` | a CTF-style flag in the LSBs plus a ZIP appended after the PNG - `planesight scan` finds both |

## Upgrade note

Version 1.0 uses true RGB channel order, matching zsteg and StegSolve. The old OpenCV-based
version used BGR, so images encoded by it decode now with `--channels BGR`.

## Development

```sh
pip install -r requirements-dev.txt
pytest
ruff check .
```

See [CONTRIBUTING.md](CONTRIBUTING.md). Build a standalone executable with
`pyinstaller PlaneSight.spec`.

## Responsible use

For education, CTFs and analysing images you own or are authorised to examine.

## License

[MIT](LICENSE)
