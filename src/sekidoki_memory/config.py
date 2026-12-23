"""Repo-level configuration: a `.env` file, overridden by real environment variables.

Standard library only: the tunnel keeper imports this with a system Python.
"""

from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def read_env(path: Path = ROOT / ".env") -> dict[str, str]:
    """Parse KEY=VALUE lines. Empty values are ignored; inline comments are not supported."""
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = (part.strip() for part in line.split("=", 1))
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if value:
            values.setdefault(key, value)
    return values


def load_env(path: Path = ROOT / ".env") -> None:
    """Put the file's values into the environment without overriding what is already there."""
    for key, value in read_env(path).items():
        os.environ.setdefault(key, value)
