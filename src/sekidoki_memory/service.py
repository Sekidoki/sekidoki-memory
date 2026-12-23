"""Run the tunnel keeper as a per-user service: launchd on macOS, systemd on Linux.

Windows uses scripts/windows/Install-TunnelTask.ps1 instead.
"""

from __future__ import annotations

import getpass
import os
import plistlib
import subprocess
import sys
import time
from pathlib import Path

from .config import ROOT, load_env, read_env
from .core import MemoryToolError
from .tunnel import is_open, local_port

LABEL = "com.sekidoki.memory-tunnel"
UNIT = "sekidoki-memory-tunnel.service"
RESTART_SECONDS = 60


def keeper_command(python: str) -> list[str]:
    return [python, "-m", "sekidoki_memory.launcher", "tunnel"]


def launchd_plist(python: str, root: str) -> str:
    return plistlib.dumps({
        "Label": LABEL,
        "ProgramArguments": keeper_command(python),
        "WorkingDirectory": root,
        "RunAtLoad": True,
        "KeepAlive": {"SuccessfulExit": False},
        "ThrottleInterval": RESTART_SECONDS,
        # Catches crashes before logging starts; the keeper itself writes tunnel.log.
        "StandardErrorPath": f"{root}/tunnel.err.log",
    }).decode("utf-8")


def systemd_unit(python: str, root: str) -> str:
    if any(character in value for value in (python, root) for character in '"\\$\n'):
        raise MemoryToolError(f"systemd cannot safely quote this path; move the repository: {root}")
    # "%" starts a systemd specifier.
    command = " ".join('"' + part.replace("%", "%%") + '"' for part in keeper_command(python))
    return "\n".join([
        "[Unit]",
        "Description=Sekidoki Memory SSH tunnel",
        "",
        "[Service]",
        f"ExecStart={command}",
        f"WorkingDirectory={root.replace('%', '%%')}",
        "Restart=on-failure",
        f"RestartSec={RESTART_SECONDS}",
        "",
        "[Install]",
        "WantedBy=default.target",
        "",
    ])


def service_path(platform: str, home: Path) -> Path:
    if platform == "darwin":
        return home / "Library" / "LaunchAgents" / f"{LABEL}.plist"
    if platform.startswith("linux"):
        config = os.getenv("XDG_CONFIG_HOME")
        return (Path(config) if config else home / ".config") / "systemd" / "user" / UNIT
    if platform == "win32":
        raise MemoryToolError("on Windows, run scripts/windows/Install-TunnelTask.ps1 instead")
    raise MemoryToolError(f"unsupported platform: {platform}")


def _run(*command: str, check: bool = True) -> subprocess.CompletedProcess:
    try:
        result = subprocess.run(command, capture_output=True, text=True)
    except FileNotFoundError:
        raise MemoryToolError(f"{command[0]} was not found on this system") from None
    if check and result.returncode != 0:
        raise MemoryToolError(f"`{' '.join(command)}` failed: {result.stderr.strip()}")
    return result


def _launchd_target() -> str:
    return f"gui/{os.getuid()}/{LABEL}"


def _launchd_load(path: Path) -> None:
    domain = f"gui/{os.getuid()}"
    _run("launchctl", "bootout", _launchd_target(), check=False)
    _run("launchctl", "enable", _launchd_target())
    for _ in range(5):
        result = _run("launchctl", "bootstrap", domain, str(path), check=False)
        if result.returncode == 0:
            return
        time.sleep(1)  # bootout finishes asynchronously
    raise MemoryToolError(f"launchctl bootstrap failed: {result.stderr.strip()}")


def install(platform: str, home: Path, *, force: bool = False, dry_run: bool = False) -> None:
    path = service_path(platform, home)
    render = launchd_plist if platform == "darwin" else systemd_unit
    content = render(sys.executable, str(ROOT))
    if dry_run:
        print(f"# would write {path}", file=sys.stderr)
        print(content, end="")
        return
    if not read_env().get("SEKIDOKI_SSH_HOST"):
        raise MemoryToolError(f"set SEKIDOKI_SSH_HOST in {ROOT / '.env'} first; without it there is no tunnel")
    if path.exists() and not force:
        raise MemoryToolError(f"{path} already exists; use --force to replace it")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8", newline="\n")
    if platform == "darwin":
        _launchd_load(path)
    else:
        _run("systemctl", "--user", "daemon-reload")
        _run("systemctl", "--user", "enable", UNIT)
        _run("systemctl", "--user", "restart", UNIT)
    print(f"installed and started: {path}")
    if platform != "darwin":
        linger = _run("loginctl", "show-user", getpass.getuser(), "--property=Linger", check=False)
        if "Linger=no" in linger.stdout:
            print("note: it stops when you log out; to keep it running: loginctl enable-linger")


def uninstall(platform: str, home: Path, *, dry_run: bool = False) -> None:
    path = service_path(platform, home)
    if dry_run:
        print(f"# would stop the service and remove {path}", file=sys.stderr)
        return
    if not path.exists():
        print(f"not installed: {path}")
        return
    if platform == "darwin":
        _run("launchctl", "bootout", _launchd_target(), check=False)  # fails when not loaded
        path.unlink()
    else:
        _run("systemctl", "--user", "disable", "--now", UNIT)
        path.unlink()
        _run("systemctl", "--user", "daemon-reload")
    print(f"removed: {path}")


def status(platform: str, home: Path) -> None:
    """Exit non-zero unless the service manager reports the keeper as running."""
    path = service_path(platform, home)
    if not path.exists():
        raise MemoryToolError(f"not installed: {path}")
    if platform == "darwin":
        result = _run("launchctl", "print", _launchd_target(), check=False)
        running = result.returncode == 0 and "state = running" in result.stdout
    else:
        result = _run("systemctl", "--user", "is-active", UNIT, check=False)
        running = result.returncode == 0
    load_env()
    port = local_port()
    print(f"service: {'running' if running else 'NOT running'} ({path})")
    print(f"port {port}: {'open' if is_open(port) else 'closed'} (log: {ROOT / 'tunnel.log'})")
    if not running:
        raise SystemExit(1)


def run_action(action: str, *, force: bool, dry_run: bool) -> None:
    platform, home = sys.platform, Path.home()
    if action == "install":
        install(platform, home, force=force, dry_run=dry_run)
    elif action == "uninstall":
        uninstall(platform, home, dry_run=dry_run)
    else:
        status(platform, home)
