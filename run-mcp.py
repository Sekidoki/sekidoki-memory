"""Launcher for the sekidoki-memory-v2 MCP server.

Issues a fresh Qdrant token over SSH at every start, puts it in the child's
environment only, then runs the MCP server with stdio inherited.
Nothing is written to stdout (it is the MCP channel); errors go to stderr.
"""
import os
import re
import socket
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SSH = r"C:\Program Files\Git\usr\bin\ssh.exe"
PROJECT = ROOT / "mcp-v2"
TOKEN_RE = re.compile(r"^[\w-]+\.[\w-]+\.[\w-]+$")
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def log(msg):
    print(f"[run-mcp] {msg}", file=sys.stderr, flush=True)


def tunnel_up():
    try:
        with socket.create_connection(("127.0.0.1", 6333), timeout=1):
            return True
    except OSError:
        return False


def ensure_tunnel():
    if tunnel_up():
        return
    log("tunnel down; starting ssh -L 6333")
    subprocess.Popen(
        [SSH, "-NT", "-o", "BatchMode=yes", "-o", "ExitOnForwardFailure=yes",
         "-o", "ServerAliveInterval=30", "-o", "ServerAliveCountMax=3",
         "-L", "127.0.0.1:6333:127.0.0.1:6333", "vultr"],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL, creationflags=NO_WINDOW,
    )
    for _ in range(20):
        if tunnel_up():
            return
        time.sleep(0.5)
    log("tunnel did not come up")
    sys.exit(1)


def issue_token():
    r = subprocess.run(
        [SSH, "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "vultr",
         "python3 /srv/ai-memory/issue-memory-token.py"],
        stdin=subprocess.DEVNULL, capture_output=True, text=True,
        timeout=30, creationflags=NO_WINDOW,
    )
    token = r.stdout.strip()
    if r.returncode != 0 or not TOKEN_RE.match(token):
        log(f"failed to obtain Qdrant token (ssh exit {r.returncode})")
        sys.exit(1)
    return token


def main():
    ensure_tunnel()
    env = os.environ.copy()
    env["QDRANT_API_KEY"] = issue_token()
    # FastEmbed defaults to %TEMP%, where the model file can disappear and force
    # a slow re-download on the first search.
    env.setdefault("FASTEMBED_CACHE_PATH", str(ROOT / "model-cache"))
    cmd = ["uv", "run", "--project", str(PROJECT), "--no-sync", "sekidoki-memory-mcp"]
    sys.exit(subprocess.run(cmd, env=env).returncode)


if __name__ == "__main__":
    main()
