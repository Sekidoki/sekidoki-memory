"""Windowless tunnel keeper, run at logon by pythonw (see scripts/windows)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from sekidoki_memory.tunnel import keep_alive  # noqa: E402

keep_alive()
