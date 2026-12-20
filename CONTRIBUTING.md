# Contributing

1. `pip install -r requirements-dev.txt`
2. Make your change; add or update tests in `tests/`.
3. `ruff check . && pytest` must pass.
4. Open a pull request describing what and why.

Guidelines: the core (`lsb`, `analysis`, `imaging`) depends only on numpy and Pillow; external
tools stay optional. Keep the GUI responsive - heavy work goes through `_bg`.
