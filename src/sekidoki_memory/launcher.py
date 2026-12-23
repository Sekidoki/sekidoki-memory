"""`sekidoki-memory`: connect to Qdrant, then serve MCP, probe or initialise.

With SEKIDOKI_SSH_HOST set, open the SSH tunnel if needed and issue a fresh JWT
that lives only in this process environment. Without it, use QDRANT_API_KEY as is.

In `serve` mode stdout is the MCP channel, so all messages go to stderr.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import time

from .config import ROOT, load_env
from .core import MemoryToolError
from .tunnel import NO_WINDOW, is_open, local_port, ssh_binary, ssh_options, tunnel_command

DEFAULT_TOKEN_COMMAND = "python3 /srv/ai-memory/issue-memory-token.py"
TOKEN_RE = re.compile(r"^[\w-]+\.[\w-]+\.[\w-]+$")


def fail(message: str):
    print(f"[sekidoki-memory] {message}", file=sys.stderr, flush=True)
    raise SystemExit(1)


def ensure_tunnel(host: str) -> None:
    port = local_port()
    if is_open(port):
        return
    print(f"[sekidoki-memory] tunnel down; starting ssh -L {port}", file=sys.stderr, flush=True)
    subprocess.Popen(
        tunnel_command(host),
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        creationflags=NO_WINDOW, start_new_session=sys.platform != "win32",
    )
    for _ in range(20):
        if is_open(port):
            return
        time.sleep(0.5)
    fail("tunnel did not come up")


def issue_token(host: str) -> str:
    command = os.getenv("SEKIDOKI_TOKEN_COMMAND", DEFAULT_TOKEN_COMMAND)
    result = subprocess.run(
        [ssh_binary(), *ssh_options(), host, command],
        stdin=subprocess.DEVNULL, capture_output=True, text=True,
        timeout=30, creationflags=NO_WINDOW,
    )
    token = result.stdout.strip()
    if result.returncode != 0 or not TOKEN_RE.match(token):
        fail(f"failed to obtain Qdrant token (ssh exit {result.returncode})")
    return token


def connect() -> None:
    load_env()
    # FastEmbed defaults to %TEMP%, where the model file can disappear and force
    # a slow re-download on the first search.
    os.environ.setdefault("FASTEMBED_CACHE_PATH", str(ROOT / "model-cache"))
    host = os.getenv("SEKIDOKI_SSH_HOST")
    if host:
        ensure_tunnel(host)
        os.environ["QDRANT_API_KEY"] = issue_token(host)
    elif not os.getenv("QDRANT_API_KEY"):
        fail(f"set SEKIDOKI_SSH_HOST or QDRANT_API_KEY in {ROOT / '.env'}")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="sekidoki-memory", description="Sekidoki Memory MCP")
    commands = parser.add_subparsers(dest="command", metavar="command")
    commands.add_parser("serve", help="MCP over stdio (default)")
    commands.add_parser("probe", help="read-only check")
    commands.add_parser("init", help="create the collection if missing")
    commands.add_parser("tunnel", help="keep the SSH tunnel open in the foreground")
    service = commands.add_parser("service", help="macOS/Linux: run the tunnel at login")
    service.add_argument("action", choices=("install", "status", "uninstall"))
    service.add_argument("--force", action="store_true", help="replace an installed service")
    service.add_argument("--dry-run", action="store_true", help="show what would change, change nothing")
    args = parser.parse_args(argv)
    command = args.command or "serve"

    if command == "service":
        from .service import run_action
        try:
            run_action(args.action, force=args.force, dry_run=args.dry_run)
        except MemoryToolError as error:
            fail(str(error))
        return
    if command == "tunnel":
        from .tunnel import keep_alive
        keep_alive()
        return
    connect()
    if command == "probe":
        from .probe import main as run
    elif command == "init":
        from .init_collection import main as run
    else:
        from .server import main as run
    try:
        run()
    except MemoryToolError as error:
        fail(str(error))


if __name__ == "__main__":
    main()
