"""Convenience launcher for the TokenGoblin MVP."""

from __future__ import annotations

import runpy
from pathlib import Path


if __name__ == "__main__":
    app_path = Path(__file__).resolve().parent / "tokengoblin" / "tokengoblin.py"
    runpy.run_path(str(app_path), run_name="__main__")
