#!/usr/bin/env python3
"""Veraltet – leitet weiter an: uv run manage ota"""

import runpy
import sys
from pathlib import Path

sys.argv[1:1] = ['ota']
runpy.run_path(str(Path(__file__).resolve().parents[1] / "forward_to_manage.py"), run_name="__main__")
