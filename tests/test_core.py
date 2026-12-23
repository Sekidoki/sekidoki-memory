import copy
import unittest
import uuid
from urllib.error import HTTPError

from sekidoki_memory.core import (
    SYSTEM_FIELD,
    VECTOR_NAME,
    VECTOR_SIZE,
    ConflictError,
    MemoryStore,
    MemoryToolError,
    QdrantHTTP,
    Settings,
)


def settings(mode="read_write", client="test", **kwargs):
    return Settings("http://127.0.0.1:6333", "fake-test-only-key",
                    mode=mode, client=client, **kwargs)


class FakeQdrant:
    """In-memory model of the REST contract, not a replacement integration test."""

    def __init__(self):
        self.points = {}
        self.calls = []
        self.before_update = None
        self.score = 1.0

    def field(self, point, key):
        value = point.get("payload", {})
        for part in key.split("."):
            if not isinstance(value, dict):
                return None
            value = value.get(part)
        return value

    def condition(self, point, condition):
        if "has_id" in condition:
            return point["id"] in condition["has_id"]
        if "is_empty" in condition:
            return self.field(point, condition["is_empty"]["key"]) in (None, [])
        return self.field(point, condition["key"]) == condition["match"]["value"]

    def matches(self, point, filter_):
        filter_ = filter_ or {}
        return all(self.condition(point, c) for c in filter_.get("must", [])) and not any(
            self.condition(point, c) for c in filter_.get("must_not", [])
        )

    def call(self, method, path, body=None):
        self.calls.append((method, path, copy.deepcopy(body)))
        if method == "GET" and path == "":
            return {
                "status": "green", "points_count": len(self.points),
                "config": {"params": {"vectors": {VECTOR_NAME: {"size": 384, "distance": "Cosine"}}}},
            }
        if path == "/points":
            return [copy.deepcopy(self.points[x]) for x in body["ids"] if x in self.points]
        if path in ("/points/scroll", "/points/query", "/points/count"):
            result = [copy.deepcopy(p) for p in self.points.values()
                      if self.matches(p, body.get("filter"))]
            if path.endswith("/count"):
                return {"count": len(result)}
            if path.endswith("/query"):
                for p in result:
                    p["score"] = self.score
                if self.score < body.get("score_threshold", -1):
                    result = []
                return {"points": result[:body["limit"]]}
            return {"points": result[:body["limit"]], "next_page_offset": None}
        if path.startswith("/points?") and method == "PUT":
            if self.before_update:
                callback, self.before_update = self.before_update, None
                callback()
            for p in body["points"]:
                old = self.points.get(p["id"])
                if body["update_mode"] == "insert_only" and old is not None:
                    continue
                if body["update_mode"] == "update_only" and (
                    old is None or not self.matches(old, body["update_filter"])
                ):
                    continue
                self.points[p["id"]] = copy.deepcopy(p)
            return {"status": "completed"}
        if path.startswith("/points/delete?"):
            for key in list(self.points):
                if self.matches(self.points[key], body["filter"]):
                    del self.points[key]
            return {"status": "completed"}
        raise AssertionError((method, path))


class Embed:
    def __init__(self):
        self.calls = []

    def __call__(self, text, *, query=False):
        self.calls.append((text, query))
        return [1.0] + [0.0] * (VECTOR_SIZE - 1)


class CoreTests(unittest.TestCase):
    def setUp(self):
        self.db = FakeQdrant()
        self.embed = Embed()
        self.store = MemoryStore(settings(), self.db, self.embed)

    def add(self, doc="A durable test fact", metadata=None):
        return self.store.add(doc, metadata)["memory"]

    def test_read_only_default_guards_writes(self):
        ro = MemoryStore(settings("read_only"), self.db, self.embed)
        with self.assertRaisesRegex(MemoryToolError, "read_only"):
            ro.add("cannot add")
        with self.assertRaisesRegex(MemoryToolError, "read_only"):
            ro.archive(str(uuid.uuid4()), 0)
        self.assertEqual(self.db.calls, [])

    def test_increment_revision_and_reembed_only_document(self):
        point = self.add(metadata={"type": "test", "other": "remove me"})
        update = self.store.update(point["id"], 1, metadata_patch={"type": "decision"},
                                   remove_metadata_keys=["other"])["memory"]
        self.assertEqual(update["system"]["revision"], 2)
        self.assertEqual(update["metadata"], {"type": "decision"})
        self.assertEqual(len(self.embed.calls), 1)
        other = MemoryStore(settings(client="claude"), self.db, self.embed)
        changed = other.update(point["id"], 2, document="Revised test fact")["memory"]
        self.assertEqual(changed["system"]["revision"], 3)
        self.assertEqual(changed["system"]["updated_by"], "claude")
        self.assertEqual(changed["system"]["created_by"], "test")
        self.assertEqual(len(self.embed.calls), 2)

    def test_duplicate_text_and_key_are_not_overwritten(self):
        first = self.add(metadata={"memory_key": "x", "project": "p"})
        self.assertEqual(self.store.add("Different text", {"memory_key": "x", "project": "p"})["status"], "existing_key")
        result = self.store.add(first["document"], {"project": "p"})
        self.assertEqual(result["status"], "existing_document")
        self.assertEqual(len(self.db.points), 1)

    def test_add_reports_similar_but_still_adds(self):
        first = self.add("Fact one", {"project": "p"})
        result = self.store.add("Fact one, reworded", {"project": "p"})
        self.assertEqual(result["status"], "added")
        self.assertEqual([m["id"] for m in result["similar"]], [first["id"]])
        self.assertEqual(len(self.db.points), 2)
        self.assertEqual(len(self.embed.calls), 2)  # one embedding per add, none extra
        other_project = self.store.add("Fact one, elsewhere", {"project": "q"})
        self.assertNotIn("similar", other_project)
        self.db.score = 0.5
        self.assertNotIn("similar", self.store.add("Unrelated", {"project": "p"}))

    def test_find_duplicates_by_id_excludes_itself(self):
        a = self.add("Alpha fact")
        b = self.add("Alpha fact, restated")
        found = self.store.find_duplicates(id=a["id"])["memories"]
        self.assertEqual([m["id"] for m in found], [b["id"]])
        self.assertFalse(found[0]["identical_text"])
        by_text = self.store.find_duplicates("Alpha fact")["memories"]
        self.assertEqual({m["id"] for m in by_text}, {a["id"], b["id"]})
        self.assertTrue(next(m for m in by_text if m["id"] == a["id"])["identical_text"])
        with self.assertRaisesRegex(MemoryToolError, "either"):
            self.store.find_duplicates("x", id=a["id"])
        self.assertEqual(len(self.db.points), 2)

    def test_update_cannot_create_duplicate_key_or_text(self):
        a = self.add("First", {"memory_key": "k1", "project": "p"})
        b = self.add("Second", {"memory_key": "k2", "project": "p"})
        with self.assertRaisesRegex(ConflictError, a["id"]):
            self.store.update(b["id"], 1, metadata_patch={"memory_key": "k1"})
        with self.assertRaisesRegex(ConflictError, "Identical text"):
            self.store.update(b["id"], 1, document="First")
        with self.assertRaisesRegex(MemoryToolError, "nonempty"):
            self.store.update(b["id"], 1, metadata_patch={"memory_key": " "})
        # other project, unchanged key, and ordinary edits are still allowed
        ok = self.store.update(b["id"], 1, metadata_patch={"memory_key": "k1", "project": "q"})
        self.assertEqual(ok["memory"]["system"]["revision"], 2)
        self.store.update(b["id"], 2, metadata_patch={"note": "x"})
        self.assertEqual(self.db.points[b["id"]]["payload"]["metadata"]["memory_key"], "k1")

    def test_archived_duplicate_still_blocks_and_conflict_reports_revision(self):
        a = self.add("Held", {"memory_key": "k"})
        self.store.archive(a["id"], 1)
        self.assertEqual(self.store.add("Other", {"memory_key": "k"})["status"], "existing_key")
        with self.assertRaisesRegex(ConflictError, "expected 1, now 2"):
            self.store.update(a["id"], 1, document="Stale")

    def test_legacy_revision_zero(self):
        identity = str(uuid.uuid4())
        self.db.points[identity] = {"id": identity, "vector": {VECTOR_NAME: [1.0]+[0.0]*383},
                                    "payload": {"document": "Legacy content", "metadata": {"type": "old"}}}
        self.assertEqual(self.store.get(identity)["system"]["revision"], 0)
        updated = self.store.update(identity, 0, metadata_patch={"type": "new"})["memory"]
        self.assertEqual(updated["system"]["revision"], 1)
        self.assertEqual(updated["system"]["created_by"], "legacy")
        self.assertEqual(self.embed.calls, [])
        writes = [body for method, _, body in self.db.calls if method == "PUT"]
        self.assertEqual(writes[-1]["update_mode"], "update_only")
        self.assertIn("is_empty", writes[-1]["update_filter"]["must"][0])

    def test_stale_revision_and_concurrent_write(self):
        point = self.add()
        with self.assertRaises(ConflictError):
            self.store.update(point["id"], 0, document="bad")
        def concurrent():
            self.db.points[point["id"]]["payload"][SYSTEM_FIELD].update(revision=2, last_write_id="another")
        self.db.before_update = concurrent
        with self.assertRaises(ConflictError):
            self.store.update(point["id"], 1, document="should not win")
        self.assertEqual(self.store.get(point["id"])["document"], point["document"])

    def test_conditional_update_does_not_recreate_deleted_point(self):
        point = self.add()
        self.db.before_update = lambda: self.db.points.pop(point["id"])
        with self.assertRaises(ConflictError):
            self.store.update(point["id"], 1, document="should not return")
        self.assertNotIn(point["id"], self.db.points)

    def test_archive_restore_and_delete_exact_id(self):
        point = self.add()
        other = self.add("Second memory")
        with self.assertRaisesRegex(MemoryToolError, "Archive"):
            self.store.delete(point["id"], 1, f"DELETE {point['id']}")
        archived = self.store.archive(point["id"], 1)["memory"]
        self.assertEqual(archived["system"]["status"], "archived")
        self.assertEqual(self.store.stats(), {"total": 2, "active": 1, "archived": 1})
        self.assertEqual(len(self.store.list()["memories"]), 1)
        self.assertEqual(len(self.store.list(include_archived=True)["memories"]), 2)
        restored = self.store.restore(point["id"], 2)["memory"]
        self.assertEqual(restored["system"]["revision"], 3)
        self.store.archive(point["id"], 3)
        with self.assertRaises(MemoryToolError):
            self.store.delete(point["id"], 4, "DELETE ALL")
        with self.assertRaises(ConflictError):
            self.store.delete(point["id"], 3, f"DELETE {point['id']}")
        self.assertEqual(self.store.delete(point["id"], 4, f"DELETE {point['id']}")["status"], "deleted")
        self.assertIn(other["id"], self.db.points)
        request = self.db.calls[-2][2]
        self.assertIn({"has_id": [point["id"]]}, request["filter"]["must"])

    def test_filter_and_named_vector_query(self):
        self.add("P1", {"project": "one"})
        self.add("P2", {"project": "two"})
        result = self.store.search("semantic query", metadata_filters={"project": "two"})
        self.assertEqual(result["memories"][0]["document"], "P2")
        query = self.db.calls[-1][2]
        self.assertEqual(query["using"], VECTOR_NAME)
        self.assertEqual(len(query["query"]), 384)
        self.assertTrue(self.embed.calls[-1][1])

    def test_secrets_guard_and_bad_url(self):
        with self.assertRaises(MemoryToolError):
            self.store.add("Good text", {"api_key": "fake-secret"})
        with self.assertRaises(MemoryToolError):
            self.store.add("-----BEGIN PRIVATE KEY-----")
        with self.assertRaises(MemoryToolError):
            Settings("http://example.com:6333", "fake")
        self.assertNotIn("fake-test-only-key", repr(settings()))

    def test_http_errors_are_sanitized_and_no_redirect(self):
        http = QdrantHTTP(settings())
        class Fail:
            def open(self, request, timeout):
                raise HTTPError(request.full_url, 401, "bad token", {}, None)
        http.opener = Fail()
        with self.assertRaisesRegex(MemoryToolError, "HTTP 401"):
            http.call("GET", "")


if __name__ == "__main__":
    unittest.main()
