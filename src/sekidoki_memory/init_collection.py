"""Create the memory collection when it does not exist. Never deletes or recreates one.

Needs a key with manage rights; a collection-scoped JWT cannot create collections.
"""

from .core import VECTOR_NAME, VECTOR_SIZE, MemoryStore, MemoryToolError, Settings


def init(memory: MemoryStore) -> str:
    if memory.http.call("GET", "/exists").get("exists"):
        if not memory.info()["compatible"]:
            raise MemoryToolError("Collection exists but is incompatible; it was left untouched")
        return "exists"
    memory.http.call("PUT", "", {
        "vectors": {VECTOR_NAME: {"size": VECTOR_SIZE, "distance": "Cosine"}},
    })
    return "created"


def main():
    settings = Settings.from_env()
    try:
        result = init(MemoryStore(settings))
    except MemoryToolError as error:
        raise SystemExit(f"ERROR: {error}") from None
    print(f"MEMORY_V2_INIT_OK: collection {settings.collection} {result}")


if __name__ == "__main__":
    main()
