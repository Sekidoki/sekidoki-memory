"""Compatibility entry point for MCP client configs that point at this file.

New setups should run `uv run --project <repo> --no-sync sekidoki-memory` instead.
"""

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent

sys.exit(subprocess.run(
    ["uv", "run", "--project", str(ROOT), "--no-sync", "sekidoki-memory"]
).returncode)
