# Changelog

## 1.0.0

- Rewritten as the `planesight` package; OpenCV, SciPy, PyWavelets and scikit-image are no longer needed - only numpy and Pillow.
- Automatic dependency install on first run (pip, with `--user` and private `.venv` fallbacks); `run.bat` and `run.sh` launchers.
- `install-tools` command for the optional external tools.
- Channels are now true RGB (the old version used BGR); matches zsteg and StegSolve.
- zsteg-style raw LSB scan with content classification that avoids false positives on clean images.
- Detection of data appended after PNG `IEND` / JPEG `EOI`, with carving.
- Command line interface (`scan`, `decode`, `encode`, `planes`, `check`, `install-tools`).
- Threaded GUI, Unicode-path support, vectorised encode/decode (orders of magnitude faster).
- Tests, CI, release workflow, examples and documentation.
