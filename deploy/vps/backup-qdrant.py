#!/usr/bin/python3

import fcntl
import hashlib
import json
import os
import re
import shutil
import tempfile

from datetime import datetime, timezone
from pathlib import Path
from urllib.request import Request, build_opener, ProxyHandler

ROOT = Path("/srv/ai-memory")
SOURCE = ROOT / "snapshots"
DEST = Path("/srv/backups/ai-memory/qdrant")

KEEP = 7
RESERVE = 3 * 1024**3

os.umask(0o077)

env = dict(
    line.split("=", 1)
    for line in (ROOT / ".env").read_text().splitlines()
    if line and not line.startswith("#") and "=" in line
)

KEY = env["QDRANT_API_KEY"]

opener = build_opener(ProxyHandler({}))


def api(method, path):
    request = Request(
        "http://127.0.0.1:6333" + path,
        method=method,
        headers={"api-key": KEY},
    )

    with opener.open(request, timeout=900) as response:
        result = json.load(response)

    if result.get("status", "ok") != "ok":
        raise RuntimeError("Qdrant API operation failed")

    return result


def sha256(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


with (DEST / ".backup.lock").open("a") as lock:
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)

    if shutil.disk_usage(DEST).free < RESERVE:
        raise RuntimeError("Insufficient free disk space")

    runtime = api("GET", "/")

    info = api("POST", "/snapshots?wait=true")["result"]

    name = info["name"]

    if not re.fullmatch(r"full-snapshot-[0-9-]+\.snapshot", name):
        raise RuntimeError("Unexpected snapshot name")

    source = SOURCE / name
    final = DEST / name.removesuffix(".snapshot")

    if shutil.disk_usage(DEST).free < info["size"] + RESERVE:
        raise RuntimeError("Insufficient space to archive snapshot")

    staging = Path(tempfile.mkdtemp(prefix=".partial-", dir=DEST))

    try:
        target = staging / name
        shutil.copyfile(source, target)

        if sha256(target) != info["checksum"]:
            raise RuntimeError("Snapshot checksum mismatch")

        for filename in ["compose.yaml", "issue-memory-token.py"]:
            file = ROOT / filename
            if file.exists():
                shutil.copyfile(file, staging / filename)

        manifest = {
            "backup_time_utc": datetime.now(timezone.utc).isoformat(),
            "qdrant_version": runtime.get("version"),
            "configured_image_version": env.get("QDRANT_VERSION"),
            "snapshot": info,
        }

        manifest["qdrant_commit"] = runtime.get("commit")

        try:
            import os as backup_os

            with open(
                "/var/lib/qdrant-backup-meta/image.json",
                encoding="utf-8"
            ) as metadata_file:
                image_metadata = json.load(metadata_file)

            invocation = backup_os.environ.get("INVOCATION_ID")

            if (
                not invocation
                or image_metadata.get("invocation_id") != invocation
            ):
                raise RuntimeError("Stale Docker metadata")

            expected_image = (
                f"qdrant/qdrant:{env.get('QDRANT_VERSION')}"
            )

            if image_metadata.get("docker_image") != expected_image:
                raise RuntimeError("Docker image version mismatch")

            for key in (
                "docker_image",
                "docker_image_id",
                "docker_repo_digests",
                "captured_at_utc"
            ):
                manifest[key] = image_metadata[key]

            manifest["docker_metadata_status"] = (
                "captured"
                if manifest["docker_repo_digests"]
                else "captured_no_registry_digest"
            )

        except (OSError, ValueError, KeyError, RuntimeError, TypeError):
            manifest["docker_metadata_status"] = "unavailable"
            print("WARNING: Docker metadata unavailable; snapshot retained")

        (staging / "manifest.json").write_text(
            json.dumps(manifest, indent=2) + "\n"
        )

        checksums = [
            f"{sha256(file)}  {file.name}"
            for file in sorted(staging.iterdir())
            if file.is_file()
        ]

        (staging / "SHA256SUMS").write_text(
            "\n".join(checksums) + "\n"
        )

        staging.rename(final)

    finally:
        if staging.exists():
            shutil.rmtree(staging)

    print(f"Backup verified: {final}")

    api("DELETE", f"/snapshots/{name}?wait=true")

    completed = sorted(
        (
            path for path in DEST.iterdir()
            if path.is_dir()
            and not path.is_symlink()
            and re.fullmatch(r"full-snapshot-[0-9-]+", path.name)
            and (path / "SHA256SUMS").is_file()
            and (path / f"{path.name}.snapshot").is_file()
        ),
        key=lambda path: path.name,
        reverse=True,
    )

    for old in completed[KEEP:]:
        shutil.rmtree(old)
        print(f"Expired backup removed: {old.name}")

    print("Qdrant backup completed successfully")
