import asyncio
import json
import os
import sys
import uuid
from contextlib import AsyncExitStack

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

URL = "http://127.0.0.1:16333"
COLLECTION = "sekidoki_memory_v2_test"

if (
    os.environ.get("QDRANT_URL") != URL
    or os.environ.get("MEMORY_COLLECTION") != COLLECTION
    or not os.environ.get("QDRANT_API_KEY")
):
    raise SystemExit("ERROR: Not the isolated test environment")

def params(client):
    return StdioServerParameters(
        command=sys.executable,
        args=["-m", "sekidoki_memory.server"],
        env={
            **os.environ,
            "MEMORY_CLIENT": client,
            "MEMORY_MODE": "read_write",
        },
    )

async def call(session, tool, arguments=None):
    result = await session.call_tool(tool, arguments or {})

    if result.is_error:
        message = result.content[0].text
        raise RuntimeError(f"{tool}: {message}")

    data = getattr(result, "structured_content", None)

    if data is None:
        data = json.loads(result.content[0].text)

    if set(data) == {"result"} and isinstance(data["result"], dict):
        data = data["result"]

    return data

async def expect_error(session, tool, arguments, reason):
    result = await session.call_tool(tool, arguments)

    if not result.is_error:
        raise RuntimeError(f"{tool}: expected rejection")

    message = result.content[0].text
    if reason not in message:
        raise RuntimeError(f"{tool}: rejected without its reason: {message}")

    print(f"PASS: {tool} rejected unsafe operation")

async def main():
    run_id = str(uuid.uuid4())
    document = f"SEKIDOKI MCP V2 integration test {run_id}"
    metadata = {
        "type": "integration_test",
        "test_run": run_id,
        "memory_key": f"test.{run_id}",
    }

    async with AsyncExitStack() as stack:
        async def connect(client):
            read, write = await stack.enter_async_context(
                stdio_client(params(client))
            )
            session = await stack.enter_async_context(
                ClientSession(read, write)
            )
            await session.initialize()
            return session

        codex = await connect("codex-test")
        claude = await connect("claude-test")

        for session in (codex, claude):
            info = await call(session, "memory_info")
            assert info["collection"] == COLLECTION
            assert info["compatible"]
            assert info["mode"] == "read_write"

        print("PASS: Two independent MCP sessions")

        added = await call(codex, "memory_add", {
            "document": document,
            "metadata": metadata,
        })

        assert added["status"] == "added"
        memory = added["memory"]
        identity = memory["id"]
        assert memory["system"]["revision"] == 1
        assert memory["system"]["created_by"] == "codex-test"

        print("PASS: Codex added memory")

        duplicate = await call(codex, "memory_add", {
            "document": document,
            "metadata": metadata,
        })
        assert duplicate["status"] in (
            "existing_key", "existing_document"
        )

        print("PASS: Duplicate prevention")

        memory = await call(claude, "memory_get", {
            "id": identity,
        })
        assert memory["document"] == document

        print("PASS: Claude read Codex memory")

        revised = document + " updated by Claude"

        updated = await call(claude, "memory_update", {
            "id": identity,
            "expected_revision": 1,
            "document": revised,
            "metadata_patch": {"reviewed": True},
        })

        assert updated["memory"]["system"]["revision"] == 2
        assert updated["memory"]["system"]["updated_by"] == "claude-test"

        print("PASS: Claude updated memory and embedding")

        await expect_error(codex, "memory_update", {
            "id": identity,
            "expected_revision": 1,
            "document": "Stale update must fail",
        }, "Memory revision changed")

        found = await call(codex, "memory_search", {
            "query": revised,
            "metadata_filters": {"test_run": run_id},
        })

        assert any(
            x["id"] == identity
            for x in found["memories"]
        )

        print("PASS: Semantic search and metadata filter")

        duplicates = await call(codex, "memory_find_duplicates", {
            "document": revised,
            "threshold": 0.80,
            "metadata_filters": {"test_run": run_id},
        })

        assert any(
            x["id"] == identity
            for x in duplicates["memories"]
        )

        print("PASS: Semantic duplicate search")

        listed = await call(codex, "memory_list", {
            "metadata_filters": {"test_run": run_id},
        })

        assert len(listed["memories"]) == 1

        print("PASS: Memory listing")

        await expect_error(claude, "memory_delete", {
            "id": identity,
            "expected_revision": 2,
            "confirmation": f"DELETE {identity}",
        }, "Archive the exact memory")

        archived = await call(claude, "memory_archive", {
            "id": identity,
            "expected_revision": 2,
        })

        assert archived["memory"]["system"]["revision"] == 3
        assert archived["memory"]["system"]["status"] == "archived"

        active = await call(codex, "memory_list", {
            "metadata_filters": {"test_run": run_id},
        })
        assert len(active["memories"]) == 0

        print("PASS: Archive hides memory")

        restored = await call(codex, "memory_restore", {
            "id": identity,
            "expected_revision": 3,
        })
        assert restored["memory"]["system"]["revision"] == 4
        assert restored["memory"]["system"]["status"] == "active"

        print("PASS: Restore archived memory")

        await call(claude, "memory_archive", {
            "id": identity,
            "expected_revision": 4,
        })

        deleted = await call(claude, "memory_delete", {
            "id": identity,
            "expected_revision": 5,
            "confirmation": f"DELETE {identity}",
        })

        assert deleted["status"] == "deleted"

        print("PASS: Permanent deletion")

        stats = await call(codex, "memory_stats", {
            "metadata_filters": {"test_run": run_id},
        })

        assert stats["total"] == 0

        print("PASS: No remaining test memory")
        print("MEMORY_V2_INTEGRATION_OK")

asyncio.run(main())