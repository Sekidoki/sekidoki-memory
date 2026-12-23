import logging
import subprocess
import time
from pathlib import Path
from logging.handlers import RotatingFileHandler

ROOT = Path(__file__).resolve().parent

handler = RotatingFileHandler(
    ROOT / "tunnel.log",
    maxBytes=1024 * 1024,
    backupCount=3,
    encoding="utf-8",
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
    handlers=[handler],
)

SSH = [
    r"C:\Program Files\Git\usr\bin\ssh.exe",
    "-N",
    "-T",
    "-o", "BatchMode=yes",
    "-o", "StrictHostKeyChecking=yes",
    "-o", "ConnectTimeout=10",
    "-o", "ExitOnForwardFailure=yes",
    "-o", "ServerAliveInterval=30",
    "-o", "ServerAliveCountMax=3",
    "-L", "127.0.0.1:6333:127.0.0.1:6333",
    "vultr",
]

while True:
    try:
        logging.info("Starting SSH tunnel")

        result = subprocess.run(
            SSH,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )

        logging.warning(
            "SSH exited with code %s; reconnecting",
            result.returncode,
        )

    except Exception as exc:
        logging.error("Tunnel error: %s", type(exc).__name__)

    time.sleep(15)