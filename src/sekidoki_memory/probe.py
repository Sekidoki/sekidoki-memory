"""A read-only live probe; never prints retrieved documents or the JWT."""

import json
from dataclasses import replace

from .core import MemoryStore, Settings


def main():
    settings = replace(Settings.from_env(), mode="read_only")
    memory = MemoryStore(settings)
    info = memory.info()
    print(json.dumps(info, ensure_ascii=False, indent=2))
    if not info["compatible"]:
        raise SystemExit("COLLECTION_INCOMPATIBLE")
    result = memory.search("SEKIDOKI memory connectivity verification", limit=1)
    print(json.dumps({"read_only_search_ok": True, "returned": len(result["memories"])}))
    print("MEMORY_V2_PROBE_OK")


if __name__ == "__main__":
    main()
