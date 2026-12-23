"""SSH local forward to a Qdrant that only listens on the server's loopback.

Standard library only: `Keep-SekidokiTunnel.pyw` imports this with a system Python.
"""

from __future__ import annotations

import logging
import os
import shutil
import socket
import subprocess
import sys
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path
from urllib.parse import urlsplit

from .config import ROOT, load_env

# Git for Windows' ssh is preferred: the built-in OpenSSH can fail behind some network filters.
GIT_SSH = Path(r"C:\Program Files\Git\usr\bin\ssh.exe")
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
RETRY_SECONDS = 15


def ssh_binary() -> str:
    configured = os.getenv("SEKIDOKI_SSH_BIN")
    if configured:
        return configured
    if sys.platform == "win32" and GIT_SSH.is_file():
        return str(GIT_SSH)
    return shutil.which("ssh") or "ssh"


def local_port() -> int:
    return urlsplit(os.getenv("QDRANT_URL", "http://127.0.0.1:6333")).port or 6333


def is_open(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=1):
            return True
    except OSError:
        return False


def ssh_options() -> list[str]:
    return [
        "-o", "BatchMode=yes",
        "-o", "StrictHostKeyChecking=yes",
        "-o", "ConnectTimeout=10",
    ]


def tunnel_command(host: str) -> list[str]:
    remote_port = os.getenv("SEKIDOKI_REMOTE_QDRANT_PORT", "6333")
    return [
        ssh_binary(), "-NT", *ssh_options(),
        "-o", "ExitOnForwardFailure=yes",
        "-o", "ServerAliveInterval=30",
        "-o", "ServerAliveCountMax=3",
        "-L", f"127.0.0.1:{local_port()}:127.0.0.1:{remote_port}",
        host,
    ]


def keep_alive() -> None:
    """Reconnect forever, staying idle while another process already serves the port."""
    load_env()
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        handlers=[RotatingFileHandler(
            ROOT / "tunnel.log", maxBytes=1024 * 1024, backupCount=3, encoding="utf-8")],
    )
    host = os.getenv("SEKIDOKI_SSH_HOST")
    if not host:
        logging.error("SEKIDOKI_SSH_HOST is not set; nothing to forward")
        raise SystemExit(1)

    waiting = False
    while True:
        if is_open(local_port()):
            if not waiting:
                logging.info("Port %s is already served; waiting", local_port())
                waiting = True
        else:
            waiting = False
            try:
                logging.info("Starting SSH tunnel")
                result = subprocess.run(
                    tunnel_command(host),
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE,
                    text=True,
                    errors="replace",
                    creationflags=NO_WINDOW,
                )
                reason = (result.stderr or "").strip().splitlines()
                logging.warning("SSH exited with code %s; reconnecting. %s",
                                result.returncode, reason[-1] if reason else "")
            except Exception as exc:
                logging.error("Tunnel error: %s", type(exc).__name__)
        time.sleep(RETRY_SECONDS)
