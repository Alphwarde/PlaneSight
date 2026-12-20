"""Backwards-compatible entry point (the old ``python main.py``). Use ``python run.py``."""

import os
import runpy

runpy.run_path(os.path.join(os.path.dirname(os.path.abspath(__file__)), "run.py"),
               run_name="__main__")
