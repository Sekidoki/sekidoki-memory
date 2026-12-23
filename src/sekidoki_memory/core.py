"""Memory operations. The MCP transport and embedding runtime are separate."""

from __future__ import annotations

import copy
import json
import math
import os
import re
import threading
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import (
    HTTPRedirectHandler,
    ProxyHandler,
    Request,
    build_opener,
)

DEFAULT_COLLECTION = "sekidoki_memory_multilingual_v1"
DEFAULT_MODEL = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
VECTOR_NAME = "fast-paraphrase-multilingual-minilm-l12-v2"
VECTOR_SIZE = 384
SYSTEM_FIELD = "_sekidoki"
NAMESPACE = uuid.UUID("9dba3797-0661-4e70-8903-2bed953384d5")
METADATA_KEY = re.compile(r"[A-Za-z0-9_-]{1,64}")
SIMILAR_THRESHOLD = 0.88


class MemoryToolError(RuntimeError):
    """A safe, user-visible error."""


class ConflictError(MemoryToolError):
    """The point changed; retrieve it again rather than blindly retrying."""


@dataclass(frozen=True)
class Settings:
    url: str
    api_key: str = field(repr=False)
    collection: str = DEFAULT_COLLECTION
    client: str = "local"
    mode: str = "read_only"

    def __post_init__(self):
        url = urlsplit(self.url)
        if (
            url.scheme != "http"
            or url.hostname not in ("127.0.0.1", "::1", "localhost")
            or url.username is not None
            or url.password is not None
            or url.path not in ("", "/")
            or url.query
            or url.fragment
        ):
            raise MemoryToolError("QDRANT_URL must be a local HTTP tunnel URL")
        if not self.api_key:
            raise MemoryToolError("QDRANT_API_KEY is missing; start the SSH/JWT launcher")
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", self.collection):
            raise MemoryToolError("Invalid collection name")
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,32}", self.client):
            raise MemoryToolError("Invalid MEMORY_CLIENT identifier")
        if self.mode not in ("read_only", "read_write"):
            raise MemoryToolError("MEMORY_MODE must be read_only or read_write")

    @classmethod
    def from_env(cls):
        return cls(
            url=os.getenv("QDRANT_URL", "http://127.0.0.1:6333"),
            api_key=os.getenv("QDRANT_API_KEY", ""),
            collection=os.getenv("MEMORY_COLLECTION", os.getenv("COLLECTION_NAME", DEFAULT_COLLECTION)),
            client=os.getenv("MEMORY_CLIENT", "local"),
            mode=os.getenv("MEMORY_MODE", "read_only"),
        )


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class QdrantHTTP:
    """Only connects to the configured local tunnel, without redirects/proxies."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self.opener = build_opener(ProxyHandler({}), _NoRedirect())
        self.base = settings.url.rstrip("/") + "/collections/" + settings.collection

    def call(self, method: str, path: str, body: dict | None = None):
        request = Request(
            self.base + path,
            data=json.dumps(body, ensure_ascii=False, allow_nan=False).encode("utf-8")
            if body is not None else None,
            method=method,
            headers={
                "api-key": self.settings.api_key,
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
        )
        try:
            with self.opener.open(request, timeout=60) as response:
                data = json.load(response)
        except HTTPError as error:
            raise MemoryToolError(f"Qdrant returned HTTP {error.code}; check token, collection and API compatibility") from None
        except (URLError, TimeoutError, OSError):
            raise MemoryToolError("Cannot connect to the local Qdrant tunnel") from None
        except (ValueError, TypeError):
            raise MemoryToolError("Qdrant returned invalid JSON") from None
        if not isinstance(data, dict) or data.get("status") != "ok" or "result" not in data:
            raise MemoryToolError("Qdrant operation was not successful; no success is assumed")
        return data["result"]


class LocalEmbedder:
    """FastEmbed is lazy-loaded, locally, and never invoked on the VPS."""

    def __init__(self):
        self.model = None
        self.lock = threading.Lock()

    def __call__(self, text: str, *, query: bool = False) -> list[float]:
        with self.lock:
            if self.model is None:
                from fastembed import TextEmbedding
                kwargs = {"model_name": DEFAULT_MODEL}
                cache = os.getenv("FASTEMBED_CACHE_PATH")
                if cache:
                    kwargs["cache_dir"] = cache
                self.model = TextEmbedding(**kwargs)
            embeddings = self.model.query_embed(text) if query else self.model.embed([text])
            vector = [float(v) for v in next(iter(embeddings))]
        return validate_vector(vector)


def validate_vector(vector):
    if (
        not isinstance(vector, list)
        or len(vector) != VECTOR_SIZE
        or any(not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(v) for v in vector)
    ):
        raise MemoryToolError("Embedding must be a finite 384-dimensional vector")
    return vector


def point_id(value):
    if isinstance(value, bool):
        raise MemoryToolError("Invalid point ID")
    if isinstance(value, int) or (isinstance(value, str) and value.isdecimal()):
        number = int(value)
        if 0 <= number < 2**64:
            return number
        raise MemoryToolError("Point ID is outside the uint64 range")
    try:
        return str(uuid.UUID(str(value)))
    except (ValueError, AttributeError):
        raise MemoryToolError("Point ID must be a UUID or unsigned integer") from None


def now():
    return datetime.now(timezone.utc).isoformat()


def validate_document(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 12000:
        raise MemoryToolError("Document must contain 1–12000 characters; prefer concise memories")
    return value.strip()


def validate_metadata(metadata):
    if not isinstance(metadata, dict):
        raise MemoryToolError("Metadata must be a JSON object")
    try:
        body = json.dumps(metadata, ensure_ascii=False, allow_nan=False)
    except (ValueError, TypeError):
        raise MemoryToolError("Metadata must be valid JSON") from None
    if len(body) > 20000:
        raise MemoryToolError("Metadata is too large; store concise facts")
    return copy.deepcopy(metadata)


def reject_likely_credentials(document, metadata):
    """A narrow heuristic, not a comprehensive secret scanner."""
    forbidden_keys = {
        "password", "passwd", "api_key", "apikey", "qdrant_api_key",
        "secret", "private_key", "access_token", "refresh_token", "authorization",
    }
    def walk(value):
        if isinstance(value, dict):
            for key, item in value.items():
                if str(key).lower() in forbidden_keys and item not in (None, "", False):
                    raise MemoryToolError("Potential credential in metadata; do not store secrets")
                walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)
    walk(metadata)
    text = document + "\n" + json.dumps(metadata, ensure_ascii=False)
    patterns = [
        r"-----BEGIN (?:[A-Z ]+ )?PRIVATE KEY-----",
        r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b",
        r"\b(?:ghp_|gho_|github_pat_|xox[baprs]-|sk-proj-)[A-Za-z0-9_-]{12,}\b",
        r"(?im)^\s*(?:QDRANT_API_KEY|OPENAI_API_KEY|ANTHROPIC_API_KEY|AWS_SECRET_ACCESS_KEY|PASSWORD)\s*=\s*\S+",
    ]
    if any(re.search(pattern, text) for pattern in patterns):
        raise MemoryToolError("Potential credential detected; do not store secrets")


def match(key, value):
    return {"key": key, "match": {"value": value}}


def memory_filter(metadata_filters=None, include_archived=False):
    must = []
    for key, value in (metadata_filters or {}).items():
        if not METADATA_KEY.fullmatch(key) or not isinstance(value, (str, int, bool)):
            raise MemoryToolError("Filters accept simple metadata keys and string, integer or boolean values")
        must.append(match("metadata." + key, value))
    result = {}
    if must:
        result["must"] = must
    if not include_archived:
        result["must_not"] = [match(SYSTEM_FIELD + ".status", "archived")]
    return result


def scope_of(metadata):
    """Metadata that namespaces duplicate checks (same fact in another project is not a duplicate)."""
    return {
        k: metadata[k] for k in ("scope", "project")
        if k in metadata and isinstance(metadata[k], (str, int, bool))
    }


def valid_memory_key(metadata):
    key = metadata.get("memory_key")
    if key is not None and (not isinstance(key, str) or not key.strip()):
        raise MemoryToolError("memory_key must be a nonempty string")
    return key


def revision_of(payload):
    system = payload.get(SYSTEM_FIELD)
    if system is None:
        return 0
    if not isinstance(system, dict):
        raise MemoryToolError("Malformed memory management fields")
    revision = system.get("revision", 0)
    if isinstance(revision, bool) or not isinstance(revision, int) or revision < 0:
        raise MemoryToolError("Malformed memory revision")
    return revision


def revision_condition(payload):
    system = payload.get(SYSTEM_FIELD) or {}
    if "revision" not in system:
        return {"is_empty": {"key": SYSTEM_FIELD + ".revision"}}
    return match(SYSTEM_FIELD + ".revision", revision_of(payload))


def view(point):
    payload = point.get("payload") or {}
    system = copy.deepcopy(payload.get(SYSTEM_FIELD) or {})
    system.setdefault("revision", revision_of(payload))
    system.setdefault("status", "active")
    result = {
        "id": point["id"],
        "document": payload.get("document"),
        "metadata": payload.get("metadata") or {},
        "system": system,
    }
    if "score" in point:
        result["score"] = point["score"]
    return result


class MemoryStore:
    def __init__(self, settings: Settings, http=None, embed: Callable | None = None):
        self.settings = settings
        self.http = http or QdrantHTTP(settings)
        self.embed = embed or LocalEmbedder()

    def _writable(self):
        if self.settings.mode != "read_write":
            raise MemoryToolError("This client is in read_only mode; no changes were made")

    def _raw(self, identity, *, vector=False):
        result = self.http.call("POST", "/points", {
            "ids": [point_id(identity)], "with_payload": True, "with_vector": vector,
        })
        return result[0] if result else None

    def _require(self, identity, *, vector=False):
        point = self._raw(identity, vector=vector)
        if point is None:
            raise MemoryToolError("Memory not found")
        return point

    def _scroll(self, filter_, limit, offset=None):
        if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 100:
            raise MemoryToolError("Page limit must be between 1 and 100")
        body = {"limit": limit, "with_payload": True, "with_vector": False}
        if filter_:
            body["filter"] = filter_
        if offset is not None:
            body["offset"] = point_id(offset)
        return self.http.call("POST", "/points/scroll", body)

    def info(self):
        result = self.http.call("GET", "")
        vectors = result.get("config", {}).get("params", {}).get("vectors", {})
        vector = vectors.get(VECTOR_NAME, {}) if isinstance(vectors, dict) else {}
        compatible = vector.get("size") == VECTOR_SIZE and str(vector.get("distance", "")).lower() == "cosine"
        return {
            "collection": self.settings.collection,
            "client": self.settings.client,
            "mode": self.settings.mode,
            "model": DEFAULT_MODEL,
            "vector_name": VECTOR_NAME,
            "compatible": compatible,
            "collection_status": result.get("status"),
            "points_count": result.get("points_count"),
        }

    def _require_compatible(self):
        if not self.info()["compatible"]:
            raise MemoryToolError("Collection does not have the expected 384-dimensional Cosine named vector")

    def get(self, identity):
        return view(self._require(identity))

    def list(self, *, limit=20, offset=None, metadata_filters=None, include_archived=False):
        data = self._scroll(memory_filter(metadata_filters, include_archived), limit, offset)
        return {
            "memories": [view(point) for point in data["points"]],
            "next_page_offset": data.get("next_page_offset"),
        }

    def search(self, query, *, limit=10, metadata_filters=None, include_archived=False, score_threshold=None):
        query = validate_document(query)
        if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 100:
            raise MemoryToolError("Search limit must be between 1 and 100")
        if score_threshold is not None and not -1 <= score_threshold <= 1:
            raise MemoryToolError("Cosine score threshold must be between -1 and 1")
        self._require_compatible()
        body = {
            "query": validate_vector(self.embed(query, query=True)),
            "using": VECTOR_NAME,
            "limit": limit,
            "with_payload": True,
            "with_vector": False,
        }
        filter_ = memory_filter(metadata_filters, include_archived)
        if filter_:
            body["filter"] = filter_
        if score_threshold is not None:
            body["score_threshold"] = score_threshold
        result = self.http.call("POST", "/points/query", body)
        return {"memories": [view(point) for point in result["points"]]}

    def stats(self, metadata_filters=None):
        base = memory_filter(metadata_filters, True)
        active = memory_filter(metadata_filters, False)
        archived = copy.deepcopy(base)
        archived.setdefault("must", []).append(match(SYSTEM_FIELD + ".status", "archived"))
        def count(filter_):
            body = {"exact": True}
            if filter_:
                body["filter"] = filter_
            return self.http.call("POST", "/points/count", body)["count"]
        return {"total": count(base), "active": count(active), "archived": count(archived)}

    def _similar(self, vector, metadata_filters=None, *, include_archived=False, exclude_id=None,
                 threshold=SIMILAR_THRESHOLD, limit=10):
        if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 100:
            raise MemoryToolError("Search limit must be between 1 and 100")
        if isinstance(threshold, bool) or not isinstance(threshold, (int, float)) or not -1 <= threshold <= 1:
            raise MemoryToolError("Cosine score threshold must be between -1 and 1")
        filter_ = memory_filter(metadata_filters, include_archived)
        if exclude_id is not None:
            filter_.setdefault("must_not", []).append({"has_id": [point_id(exclude_id)]})
        body = {
            "query": validate_vector(vector), "using": VECTOR_NAME, "limit": limit,
            "with_payload": True, "with_vector": False, "score_threshold": threshold,
        }
        if filter_:
            body["filter"] = filter_
        return [view(point) for point in self.http.call("POST", "/points/query", body)["points"]]

    def find_duplicates(self, document=None, *, id=None, threshold=SIMILAR_THRESHOLD, limit=10,
                        metadata_filters=None, include_archived=False):
        """Candidates only: never merges, archives or deletes."""
        exclude = None
        if id is not None:
            if document is not None:
                raise MemoryToolError("Provide either document or id, not both")
            point = self._require(id)
            exclude = point["id"]
            document = (point.get("payload") or {}).get("document")
        document = validate_document(document)
        self._require_compatible()
        found = self._similar(self.embed(document, query=False), metadata_filters,
                              include_archived=include_archived, exclude_id=exclude,
                              threshold=threshold, limit=limit)
        for memory in found:
            memory["identical_text"] = memory["document"] == document
        return {"memories": found}

    def _check_unique(self, identity, document, metadata, previous_document, previous_metadata):
        """Edits must not create the duplicate that memory_add refuses to create."""
        scope, old_scope = scope_of(metadata), scope_of(previous_metadata)
        key = valid_memory_key(metadata)
        others = {"must_not": [{"has_id": [identity]}]}
        if key is not None and (key, scope) != (previous_metadata.get("memory_key"), old_scope):
            filter_ = memory_filter({**scope, "memory_key": key}, True)
            filter_["must_not"] = filter_.get("must_not", []) + others["must_not"]
            clash = self._scroll(filter_, 1)["points"]
            if clash:
                raise ConflictError(
                    f"memory_key already belongs to memory {clash[0]['id']} in this scope; "
                    "read and update that memory instead")
        if document != previous_document or scope != old_scope:
            filter_ = memory_filter(scope, True)
            filter_.setdefault("must", []).append(match("document", document))
            filter_["must_not"] = filter_.get("must_not", []) + others["must_not"]
            clash = self._scroll(filter_, 1)["points"]
            if clash:
                raise ConflictError(
                    f"Identical text already exists as memory {clash[0]['id']} in this scope; "
                    "archive or update one of them instead of keeping both")

    def add(self, document, metadata=None):
        self._writable()
        document = validate_document(document)
        metadata = validate_metadata({} if metadata is None else metadata)
        reject_likely_credentials(document, metadata)
        self._require_compatible()
        identity = str(uuid.uuid4())
        memory_key = valid_memory_key(metadata)
        scope = scope_of(metadata)
        if memory_key is not None:
            key_filters = {**scope, "memory_key": memory_key}
            matches = self._scroll(memory_filter(key_filters, True), 2)["points"]
            if matches:
                return {"status": "existing_key", "memory": view(matches[0]),
                        "note": "Read and update the existing point; do not create another"}
            identity = str(uuid.uuid5(NAMESPACE, json.dumps(
                [self.settings.collection, scope, memory_key], sort_keys=True, ensure_ascii=False
            )))
        filter_ = memory_filter(scope, True)
        filter_.setdefault("must", []).append(match("document", document))
        matches = self._scroll(filter_, 1)["points"]
        if matches:
            return {"status": "existing_document", "memory": view(matches[0])}
        vector = validate_vector(self.embed(document, query=False))
        similar = self._similar(vector, scope, threshold=SIMILAR_THRESHOLD, limit=3)
        timestamp = now()
        write_id = str(uuid.uuid4())
        payload = {"document": document, "metadata": metadata, SYSTEM_FIELD: {
            "revision": 1, "status": "active", "created_at": timestamp,
            "updated_at": timestamp, "created_by": self.settings.client,
            "updated_by": self.settings.client, "last_write_id": write_id,
        }}
        self.http.call("PUT", "/points?wait=true&ordering=strong", {
            "points": [{"id": identity, "vector": {VECTOR_NAME: vector}, "payload": payload}],
            "update_mode": "insert_only",
        })
        point = self._require(identity)
        if (point.get("payload") or {}).get(SYSTEM_FIELD, {}).get("last_write_id") != write_id:
            raise ConflictError("A point already exists or changed concurrently; read it before retrying")
        result = {"status": "added", "memory": view(point)}
        if similar:
            result["similar"] = similar
            result["note"] = ("Added, but similar active memories exist. Review them; if this is a "
                              "duplicate or a revision, update or archive one rather than keeping both")
        return result

    def _change(self, identity, expected_revision, *, document=None, metadata_patch=None,
                remove_metadata_keys=None, status=None):
        self._writable()
        if isinstance(expected_revision, bool) or not isinstance(expected_revision, int) or expected_revision < 0:
            raise MemoryToolError("Provide the nonnegative revision from the last read")
        old = self._require(identity, vector=True)
        original = old.get("payload") or {}
        actual_revision = revision_of(original)
        if expected_revision != actual_revision:
            raise ConflictError(
                f"Memory revision changed (expected {expected_revision}, now {actual_revision}); retrieve it again")
        payload = copy.deepcopy(original)
        previous_document = payload.get("document")
        document = validate_document(previous_document if document is None else document)
        metadata = validate_metadata(payload.get("metadata") or {})
        if metadata_patch is not None:
            metadata.update(validate_metadata(metadata_patch))
        for key in remove_metadata_keys or []:
            metadata.pop(key, None)
        metadata = validate_metadata(metadata)
        # Archive/restore must still work for an old record containing sensitive
        # content; reject credentials only when content is being added/edited.
        if status is None:
            reject_likely_credentials(document, metadata)
            self._check_unique(old["id"], document, metadata, previous_document,
                               validate_metadata(original.get("metadata") or {}))
        managed = copy.deepcopy(payload.get(SYSTEM_FIELD) or {})
        managed.setdefault("created_at", None)
        managed.setdefault("created_by", "legacy")
        managed.setdefault("status", "active")
        managed["revision"] = actual_revision + 1
        managed["updated_at"] = now()
        managed["updated_by"] = self.settings.client
        write_id = str(uuid.uuid4())
        managed["last_write_id"] = write_id
        if status is not None:
            managed["status"] = status
        payload.update({"document": document, "metadata": metadata, SYSTEM_FIELD: managed})
        vectors = copy.deepcopy(old.get("vector"))
        if not isinstance(vectors, dict):
            raise MemoryToolError("Existing point does not expose the expected named vector")
        if document != previous_document:
            self._require_compatible()
            vectors[VECTOR_NAME] = validate_vector(self.embed(document, query=False))
        elif VECTOR_NAME not in vectors:
            raise MemoryToolError("Existing point has no compatible named vector")
        self.http.call("PUT", "/points?wait=true&ordering=strong", {
            "points": [{"id": old["id"], "vector": vectors, "payload": payload}],
            "update_mode": "update_only",
            "update_filter": {"must": [revision_condition(original)]},
        })
        updated = self._raw(identity)
        if updated is None or (updated.get("payload") or {}).get(SYSTEM_FIELD, {}).get("last_write_id") != write_id:
            raise ConflictError("Conditional update did not retain this write; do not retry without rereading")
        return {"status": "updated", "memory": view(updated)}

    def update(self, identity, expected_revision, *, document=None, metadata_patch=None, remove_metadata_keys=None):
        if document is None and metadata_patch is None and not remove_metadata_keys:
            raise MemoryToolError("Provide a document change, metadata patch, or keys to remove")
        return self._change(identity, expected_revision, document=document, metadata_patch=metadata_patch,
                            remove_metadata_keys=remove_metadata_keys)

    def archive(self, identity, expected_revision):
        return self._change(identity, expected_revision, status="archived")

    def restore(self, identity, expected_revision):
        return self._change(identity, expected_revision, status="active")

    def delete(self, identity, expected_revision, confirmation):
        self._writable()
        identity = point_id(identity)
        if confirmation != f"DELETE {identity}":
            raise MemoryToolError("Permanent deletion requires the exact confirmation: DELETE <id>")
        if isinstance(expected_revision, bool) or not isinstance(expected_revision, int) or expected_revision < 1:
            raise MemoryToolError("Provide the current archived revision")
        point = self._require(identity)
        payload = point.get("payload") or {}
        if revision_of(payload) != expected_revision:
            raise ConflictError(
                f"Memory revision changed (expected {expected_revision}, now {revision_of(payload)}); "
                "retrieve it again")
        if (payload.get(SYSTEM_FIELD) or {}).get("status") != "archived":
            raise MemoryToolError("Archive the exact memory before permanent deletion")
        self.http.call("POST", "/points/delete?wait=true&ordering=strong", {
            "filter": {"must": [
                {"has_id": [identity]},
                revision_condition(payload),
                match(SYSTEM_FIELD + ".status", "archived"),
            ]}
        })
        if self._raw(identity) is not None:
            raise ConflictError("Conditional deletion did not remove the point; retrieve it again")
        return {"status": "deleted", "id": identity,
                "note": "Historical backups may retain this memory until their retention period expires."}
