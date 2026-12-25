"""Vector store for semantic search over bookmark content.

Backend: LanceDB (preferred) — pure-Python, embedded, no server.
Fallback: pure-Python in-memory store with cosine similarity persisted as JSON.

Stores chunked text per bookmark with char-offset anchors so AI summaries can
cite back to source spans.
"""

from __future__ import annotations

import importlib
import hashlib
import json
import math
import os
import re
import stat
import sys
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from bookmark_organizer_pro.constants import EMBEDDINGS_DIR
from bookmark_organizer_pro.i18n import N_
from bookmark_organizer_pro.logging_config import log
from bookmark_organizer_pro.services.embeddings import (
    CHUNKER_VERSION,
    DEFAULT_CHUNK_CHARS,
    DEFAULT_CHUNK_OVERLAP,
    INDEX_MANIFEST_NAME,
    MEMORY_INDEX_NAME,
    EmbeddingService,
)
from bookmark_organizer_pro.services.job_ledger import JobLedger
from bookmark_organizer_pro.utils.runtime import atomic_json_write


VECTOR_INDEX_SCHEMA_VERSION = 2
VECTOR_ROW_SCHEMA_VERSION = 2
VECTOR_INDEX_DOCUMENT_SCHEMA = "bookmark-organizer-pro/vector-index"
VECTOR_CONTRACT_SCHEMA_VERSION = 1

#: Bump when any profile's analyzer options change meaning: every keyword
#: index built under the old number is rebuilt before it is queried again.
FTS_ANALYZER_VERSION = 1
DEFAULT_FTS_PROFILE = "auto"

#: Keyword-search analyzer profiles. Each maps to a tokenizer LanceDB
#: documents for ``FTS(base_tokenizer=...)``; ``model`` names the folder a
#: model-backed tokenizer loads from Lance's language model home.
FTS_PROFILES: Dict[str, Dict[str, Any]] = {
    "auto": {
        "label": N_("Auto"),
        "summary": N_("ICU word breaks for every script, with stemming and stop words"),
        "options": {"base_tokenizer": "icu/split", "stem": True, "remove_stop_words": True},
    },
    "latin": {
        "label": N_("Latin"),
        "summary": N_("Splits on spaces and punctuation, with stemming and stop words"),
        "options": {"base_tokenizer": "simple", "stem": True, "remove_stop_words": True},
    },
    "icu": {
        "label": N_("ICU"),
        "summary": N_("ICU dictionary word breaks, no stemming or stop words"),
        "options": {"base_tokenizer": "icu", "stem": False, "remove_stop_words": False},
    },
    "chinese": {
        "label": N_("Chinese"),
        "summary": N_("Jieba word segmentation (needs the jieba/default model)"),
        "options": {"base_tokenizer": "jieba/default", "stem": False, "remove_stop_words": False},
        "model": "jieba/default",
    },
    "japanese": {
        "label": N_("Japanese"),
        "summary": N_("Lindera IPADIC segmentation (needs the lindera/ipadic model)"),
        "options": {"base_tokenizer": "lindera/ipadic", "stem": False, "remove_stop_words": False},
        "model": "lindera/ipadic",
    },
    "ngram": {
        "label": N_("N-gram"),
        "summary": N_("2 and 3 character pieces, finds parts of words and identifiers"),
        "options": {
            "base_tokenizer": "ngram",
            "ngram_min_length": 2,
            "ngram_max_length": 3,
            "stem": False,
            "remove_stop_words": False,
        },
    },
}
FTS_PROFILE_NAMES = tuple(FTS_PROFILES)

#: A table a switch replaced stays this long, so a search another program
#: started on it just before the switch can finish before it is dropped.
RETIRED_TABLE_GRACE_SECONDS = 120.0
#: A generation table no manifest names is left by a build that crashed. A
#: build still running writes to its table all the time, so one nothing has
#: touched for a day is dropped.
ORPHAN_TABLE_IDLE_SECONDS = 86_400.0
_GENERATION_TABLE = re.compile(r"^bookmarks_[0-9a-f]{16}$")
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def language_model_home() -> Path:
    """Where LanceDB loads model-backed tokenizers from. Nothing is downloaded."""
    override = os.environ.get("LANCE_LANGUAGE_MODEL_HOME")
    if override:
        return Path(override)
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    return base / "lance" / "language_models"


def fts_profile_availability(profile: str) -> Tuple[bool, str]:
    """(available, reason). A model-backed profile needs its model folder on disk."""
    spec = FTS_PROFILES.get(str(profile or ""))
    if spec is None:
        return False, "unknown_profile"
    model = spec.get("model")
    if model:
        folder = language_model_home() / model
        try:
            present = folder.is_dir() and any(folder.iterdir())
        except OSError:
            present = False
        if not present:
            return False, "model_missing"
    return True, ""


def fts_analyzer(
    profile: str,
    language: str = "English",
    remove_stop_words: bool = True,
    ascii_folding: bool = True,
) -> Dict[str, Any]:
    """The complete LanceDB FTS options one profile builds and queries with."""
    spec = FTS_PROFILES.get(str(profile or ""))
    if spec is None:
        raise ValueError(f"unknown keyword search profile: {profile}")
    options: Dict[str, Any] = {
        "language": str(language or "English").strip() or "English",
        "lower_case": True,
        "ascii_folding": bool(ascii_folding),
    }
    options.update(spec["options"])
    options["remove_stop_words"] = bool(options["remove_stop_words"] and remove_stop_words)
    return options


def fts_profiles_report() -> List[Dict[str, Any]]:
    """Every profile with its availability, for CLI and diagnostics listings."""
    report = []
    for name, spec in FTS_PROFILES.items():
        available, reason = fts_profile_availability(name)
        report.append({
            "profile": name,
            "label": spec["label"],
            "summary": spec["summary"],
            "available": available,
            "reason": reason,
            "model": spec.get("model", ""),
        })
    return report


def _try_import(name: str):
    try:
        return importlib.import_module(name)
    except Exception:
        return None


def _lance_table_names(database) -> list:
    """List a LanceDB connection's tables across both API generations.

    `table_names()` is deprecated in favour of `list_tables()`. Preferring the
    current name keeps the suite free of the deprecation warning it emitted on
    every connection, and the older name stays as an explicit fallback for the
    lower end of the supported range rather than an accident.

    `list_tables()` answers with a response object, one page at a time, whose
    names sit in `.tables`. Iterating the object itself yields its fields as
    pairs, so a legacy "bookmarks" table was never found.
    """
    for attribute in ("list_tables", "table_names"):
        lister = getattr(database, attribute, None)
        if lister is None:
            continue
        try:
            response = lister()
            if not hasattr(response, "tables"):
                return list(response)
            names = list(response.tables or ())
            while getattr(response, "page_token", None):
                response = lister(page_token=response.page_token)
                names.extend(response.tables or ())
            return names
        except Exception as exc:
            log.debug(f"LanceDB {attribute}() failed: {exc}")
    return []


def _table_folder_stats(folder: Path) -> Tuple[int, float]:
    """Total bytes of one table's folder and when a file in it last changed."""
    total, newest = 0, 0.0
    for item in folder.rglob("*"):
        try:
            info = item.stat()
        except OSError:
            continue
        if stat.S_ISREG(info.st_mode):
            total += info.st_size
            newest = max(newest, info.st_mtime)
    return total, newest or folder.stat().st_mtime


def _epoch_seconds(stamp: Any) -> Optional[float]:
    try:
        parsed = datetime.fromisoformat(str(stamp))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return (parsed - _EPOCH).total_seconds()


def leftover_index_tables(
    store_dir: Path,
    manifest: Optional[Dict[str, Any]],
    *,
    now: Optional[float] = None,
) -> List[Dict[str, Any]]:
    """Index tables in ``store_dir`` that a switch replaced or a crashed build left.

    Reads only the folder and the manifest, so it needs neither LanceDB nor a
    model. The table the manifest names is never listed. Each entry has the
    table's size and whether the cleanup a store runs when it opens would drop
    it now (``ready``) or once the grace after its switch has passed.
    """
    folder = Path(store_dir) / "lancedb"
    if not isinstance(manifest, dict) or not folder.is_dir():
        return []
    now = time.time() if now is None else float(now)
    active = str(manifest.get("table_name") or "")
    retired: Dict[str, Optional[float]] = {}
    for entry in manifest.get("retired_tables") or []:
        if isinstance(entry, dict) and entry.get("table_name"):
            retired[str(entry["table_name"])] = _epoch_seconds(entry.get("retired_at"))
    leftovers: List[Dict[str, Any]] = []
    for path in sorted(folder.glob("*.lance")):
        name = path.name[: -len(".lance")]
        if name == active or not _GENERATION_TABLE.match(name) or not path.is_dir():
            continue
        size, newest = _table_folder_stats(path)
        if name in retired:
            since = retired[name]
            ready = since is None or now - since >= RETIRED_TABLE_GRACE_SECONDS
            reason = "retired"
        elif now - newest >= ORPHAN_TABLE_IDLE_SECONDS:
            ready, reason = True, "orphan"
        else:
            # Most likely a build that is still running.
            continue
        leftovers.append({"table_name": name, "bytes": size, "ready": ready, "reason": reason})
    return leftovers


def _cosine(a: List[float], b: List[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0 or nb == 0:
        return 0.0
    return dot / (na * nb)


class VectorStore:
    """Versioned vector generations keyed by bookmark ID and chunk ID.

    A generation is queryable only when its manifest matches the active
    embedder and chunker contract. This deliberately bypasses pre-v2 indexes:
    their vectors cannot be proven compatible with the current runtime.
    """

    def __init__(
        self,
        embedder: EmbeddingService,
        store_dir: Path = EMBEDDINGS_DIR,
        job_ledger: JobLedger | None = None,
        source_digest_resolver: Optional[Callable[[int], Optional[str]]] = None,
        chunk_chars: int = DEFAULT_CHUNK_CHARS,
        chunk_overlap: int = DEFAULT_CHUNK_OVERLAP,
        fts_language: str = "English",
        fts_remove_stop_words: bool = True,
        fts_ascii_folding: bool = True,
        fts_profile: Optional[str] = None,
    ):
        self.embedder = embedder
        # Full-text index tuning. Stop-word removal keeps "the" and "and" from
        # diluting rankings; ASCII folding lets "cafe" find "café".
        self.fts_language = str(fts_language or "English")
        self.fts_remove_stop_words = bool(fts_remove_stop_words)
        self.fts_ascii_folding = bool(fts_ascii_folding)
        # None keeps whichever profile the index was built with (Auto if none).
        self.fts_profile = fts_profile
        self.store_dir = Path(store_dir)
        self.store_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._backend = "memory"
        self._lance_db = None
        self._lance_table = None
        self._memory: Dict[str, Dict[str, Any]] = {}
        self._manifest: Optional[Dict[str, Any]] = None
        self._legacy_detected = False
        self._diagnostics: List[str] = []
        self._memory_path = self.store_dir / MEMORY_INDEX_NAME
        self._manifest_path = self.store_dir / INDEX_MANIFEST_NAME
        self._source_digest_resolver = source_digest_resolver
        self._chunk_chars = int(chunk_chars)
        self._chunk_overlap = int(chunk_overlap)
        if self._chunk_chars <= 0:
            raise ValueError("chunk_chars must be greater than zero")
        if self._chunk_overlap < 0 or self._chunk_overlap >= self._chunk_chars:
            raise ValueError("chunk_overlap must satisfy 0 <= overlap < chunk_chars")
        self.job_ledger = job_ledger or JobLedger()
        self._loaded_signature = self._disk_signature()
        self._init_backend()

    # ------------------------------------------------------------------
    @staticmethod
    def _utc_now() -> str:
        return datetime.now(timezone.utc).isoformat()

    @staticmethod
    def _digest_json(value: Any) -> str:
        encoded = json.dumps(
            value,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        ).encode("utf-8", errors="replace")
        return hashlib.sha256(encoded).hexdigest()

    def _embedder_identity(self, dimension: Optional[int] = None) -> Dict[str, Any]:
        identity = getattr(self.embedder, "identity", None)
        if callable(identity):
            identity = identity()
        if not isinstance(identity, dict):
            backend = str(getattr(self.embedder, "backend", "unknown") or "unknown")
            model = str(
                getattr(self.embedder, "resolved_model_name", "")
                or getattr(self.embedder, "model_name", "")
                or backend
            )
            identity = {
                "schema_version": 1,
                "id": f"{backend}:{model}",
                "backend": backend,
                "model": model,
                "revision": str(getattr(self.embedder, "revision", "unknown")),
                "dimension": int(getattr(self.embedder, "dim", 0) or 0),
            }
        normalized = {
            "schema_version": int(identity.get("schema_version", 1)),
            "id": str(identity.get("id") or "unknown:unknown"),
            "backend": str(identity.get("backend") or "unknown"),
            "model": str(identity.get("model") or "unknown"),
            "revision": str(identity.get("revision") or "unknown"),
            "dimension": int(identity.get("dimension") or 0),
        }
        if dimension is not None:
            normalized["dimension"] = int(dimension)
        return normalized

    def _runtime_contract(self, dimension: Optional[int] = None) -> Dict[str, Any]:
        return {
            "schema_version": VECTOR_CONTRACT_SCHEMA_VERSION,
            "embedder": self._embedder_identity(dimension),
            "chunker": {
                "version": CHUNKER_VERSION,
                "chunk_chars": self._chunk_chars,
                "overlap": self._chunk_overlap,
            },
            # Vector generations are independent of answer-provider settings.
            "ai_config_digest": "not-applicable",
        }

    @staticmethod
    def _vector_contract(contract: Any) -> Dict[str, Any]:
        """The part of a stored contract vectors depend on (keyword analyzer excluded)."""
        if not isinstance(contract, dict):
            return {}
        return {key: value for key, value in contract.items() if key != "fts"}

    def _disk_signature(self) -> Tuple[Any, ...]:
        signature: List[Any] = []
        for path in (self._manifest_path, self._memory_path):
            try:
                info = path.stat()
            except OSError:
                signature.append(None)
            else:
                signature.append((info.st_mtime_ns, info.st_size))
        return tuple(signature)

    def changed_on_disk(self) -> bool:
        """Whether the index files were rewritten since this store read them."""
        return self._disk_signature() != self._loaded_signature

    def _load_manifest_file(self) -> Optional[Dict[str, Any]]:
        if not self._manifest_path.exists():
            return None
        try:
            payload = json.loads(self._manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, TypeError):
            self._diagnostics = ["manifest_unreadable"]
            return None
        return payload if isinstance(payload, dict) else None

    def _init_backend(self):
        lancedb = _try_import("lancedb")
        if lancedb is not None:
            try:
                self._lance_db = lancedb.connect(str(self.store_dir / "lancedb"))
                self._backend = "lancedb"
                self._manifest = self._load_manifest_file()
                if self._manifest is None:
                    self._legacy_detected = "bookmarks" in _lance_table_names(self._lance_db)
            except Exception as exc:
                log.debug(f"LanceDB init failed: {exc}")
            else:
                if self._manifest is not None:
                    self._drop_leftover_tables()
                log.info("Vector store: LanceDB")
                return
        self._backend = "memory"
        if self._memory_path.exists():
            try:
                payload = json.loads(self._memory_path.read_text(encoding="utf-8"))
                if (
                    isinstance(payload, dict)
                    and payload.get("schema") == VECTOR_INDEX_DOCUMENT_SCHEMA
                    and payload.get("schema_version") == VECTOR_INDEX_SCHEMA_VERSION
                    and isinstance(payload.get("manifest"), dict)
                    and isinstance(payload.get("rows"), dict)
                ):
                    self._manifest = payload["manifest"]
                    self._memory = payload["rows"]
                elif isinstance(payload, dict):
                    self._legacy_detected = bool(payload)
            except (OSError, json.JSONDecodeError, TypeError):
                self._diagnostics = ["index_unreadable"]
        log.info("Vector store: in-memory JSON fallback")

    def _follow_disk_manifest(self) -> None:
        """Adopt a generation another store published since this one read the manifest.

        A long-lived store (the desktop's chat service keeps one all session)
        would otherwise go on querying, or writing into, a table a switch
        replaced, and a later store open drops those tables.
        """
        if self._backend != "lancedb" or not self.changed_on_disk():
            return
        manifest = None
        if self._manifest_path.exists():
            manifest = self._load_manifest_file()
            if manifest is None:
                return  # Unreadable right now; the next call looks again.
        self._loaded_signature = self._disk_signature()
        if manifest != self._manifest:
            self._manifest = manifest
            self._lance_table = None

    def _carry_retired(self, next_manifest: Dict[str, Any]) -> None:
        """Note the table ``next_manifest`` replaces, so a later store open drops it."""
        previous = self._manifest or {}
        upcoming = next_manifest.get("table_name")
        retired = [
            {"table_name": str(entry["table_name"]), "retired_at": entry.get("retired_at")}
            for entry in previous.get("retired_tables") or []
            if isinstance(entry, dict) and entry.get("table_name")
        ]
        replaced = str(previous.get("table_name") or "")
        if replaced and replaced not in {entry["table_name"] for entry in retired}:
            retired.append({"table_name": replaced, "retired_at": self._utc_now()})
        retired = [entry for entry in retired if entry["table_name"] != upcoming]
        if retired:
            next_manifest["retired_tables"] = retired
        else:
            next_manifest.pop("retired_tables", None)

    def _drop_leftover_tables(self) -> None:
        """Drop the tables a switch replaced or a crashed build left, once that's safe.

        Runs when a store opens. The table the manifest names is never touched.
        A replaced table waits out ``RETIRED_TABLE_GRACE_SECONDS`` so a search
        another program started on it can finish, and a store still holding
        the old manifest reloads it before its next query or write.
        """
        manifest = self._manifest
        if self._lance_db is None or not isinstance(manifest, dict):
            return
        with self._lock:
            try:
                leftovers = leftover_index_tables(self.store_dir, manifest)
            except OSError as exc:
                log.debug(f"Could not list leftover index tables: {exc}")
                return
            on_disk = {entry["table_name"] for entry in leftovers}
            dropped = set()
            for entry in leftovers:
                if not entry["ready"]:
                    continue
                try:
                    self._lance_db.drop_table(entry["table_name"])
                except Exception as exc:
                    log.debug(f"Could not drop index table {entry['table_name']}: {exc}")
                    continue
                dropped.add(entry["table_name"])
            if dropped:
                log.info(f"Dropped {len(dropped)} old search index "
                         f"{'table' if len(dropped) == 1 else 'tables'}")
            retired = manifest.get("retired_tables") or []
            kept = [
                entry for entry in retired
                if isinstance(entry, dict)
                and entry.get("table_name") in on_disk
                and entry.get("table_name") not in dropped
            ]
            if kept == retired or self.changed_on_disk():
                # Another store published meanwhile; it carries the list on.
                return
            if kept:
                manifest["retired_tables"] = kept
            else:
                manifest.pop("retired_tables", None)
            try:
                self._persist_manifest()
            except OSError as exc:
                log.debug(f"Could not update the index manifest after a cleanup: {exc}")

    @property
    def backend(self) -> str:
        return self._backend

    @property
    def diagnostics(self) -> Tuple[str, ...]:
        """Content-free compatibility/freshness codes from the latest check."""
        return tuple(self._diagnostics)

    def _manifest_validation_codes(self) -> List[str]:
        manifest = self._manifest
        if manifest is None:
            return ["legacy_index"] if self._legacy_detected else ["index_missing"]
        if (
            manifest.get("schema") != VECTOR_INDEX_DOCUMENT_SCHEMA
            or manifest.get("schema_version") != VECTOR_INDEX_SCHEMA_VERSION
        ):
            return ["index_schema_mismatch"]
        if not manifest.get("generation_id"):
            return ["generation_missing"]
        persisted = manifest.get("contract")
        if not isinstance(persisted, dict):
            return ["contract_missing"]
        current = self._runtime_contract()
        if persisted.get("schema_version") != current["schema_version"]:
            return ["contract_schema_mismatch"]
        old_embedder = persisted.get("embedder")
        if not isinstance(old_embedder, dict):
            return ["embedder_contract_missing"]
        for field in ("schema_version", "id", "backend", "model", "revision", "dimension"):
            if old_embedder.get(field) != current["embedder"].get(field):
                return [f"embedder_{field}_mismatch"]
        if persisted.get("chunker") != current["chunker"]:
            return ["chunker_contract_mismatch"]
        if persisted.get("ai_config_digest") != "not-applicable":
            return ["vector_ai_contract_mismatch"]
        return []

    def _set_validation_diagnostics(self) -> bool:
        self._diagnostics = self._manifest_validation_codes()
        return not self._diagnostics

    def _new_manifest(
        self,
        generation_id: str,
        contract: Dict[str, Any],
        source_digest: str,
        bookmark_id: int,
        row_count: int,
        table_name: Optional[str] = None,
    ) -> Dict[str, Any]:
        now = self._utc_now()
        sources = {str(int(bookmark_id)): source_digest}
        manifest = {
            "schema": VECTOR_INDEX_DOCUMENT_SCHEMA,
            "schema_version": VECTOR_INDEX_SCHEMA_VERSION,
            "generation_id": generation_id,
            "created_at": now,
            "updated_at": now,
            "contract": contract,
            "sources": sources,
            "source_set_digest": self._digest_json(sources),
            "bookmark_count": 1,
            "chunk_count": int(row_count),
        }
        if table_name:
            manifest["table_name"] = table_name
        return manifest

    @staticmethod
    def _chunk_contract(chunks: List[dict]) -> Tuple[int, int, int]:
        versions = {int(chunk.get("chunker_version", CHUNKER_VERSION)) for chunk in chunks}
        sizes = {int(chunk.get("chunk_chars", DEFAULT_CHUNK_CHARS)) for chunk in chunks}
        overlaps = {int(chunk.get("overlap", DEFAULT_CHUNK_OVERLAP)) for chunk in chunks}
        if len(versions) != 1 or len(sizes) != 1 or len(overlaps) != 1:
            raise ValueError("all chunks must share one chunker contract")
        return versions.pop(), sizes.pop(), overlaps.pop()

    @staticmethod
    def _source_digest(chunks: List[dict]) -> str:
        digests = {str(chunk.get("source_digest") or "") for chunk in chunks}
        digests.discard("")
        if len(digests) > 1:
            raise ValueError("all chunks must originate from one source digest")
        if digests:
            return digests.pop()
        ordered = sorted(
            chunks,
            key=lambda chunk: (
                int(chunk.get("char_start", 0)),
                str(chunk.get("id", "")),
            ),
        )
        reconstructed = "".join(str(chunk.get("text") or "") for chunk in ordered)
        return EmbeddingService.normalized_source_digest(reconstructed)

    def _build_rows(
        self,
        bookmark_id: int,
        chunks: List[dict],
        vectors: List[List[float]],
        generation_id: str,
        contract: Dict[str, Any],
        source_digest: str,
    ) -> List[Dict[str, Any]]:
        rows: List[Dict[str, Any]] = []
        embedder = contract["embedder"]
        chunker = contract["chunker"]
        for chunk, vector in zip(chunks, vectors):
            if not vector:
                continue
            rows.append({
                "index_schema_version": VECTOR_INDEX_SCHEMA_VERSION,
                "row_schema_version": VECTOR_ROW_SCHEMA_VERSION,
                "generation_id": generation_id,
                "bookmark_id": int(bookmark_id),
                "chunk_id": str(chunk["id"]),
                "char_start": int(chunk.get("char_start", 0)),
                "char_end": int(chunk.get("char_end", 0)),
                "text": str(chunk.get("text") or ""),
                "vector": [float(value) for value in vector],
                "embedder_id": embedder["id"],
                "embedder_revision": embedder["revision"],
                "vector_dimension": embedder["dimension"],
                "chunker_version": chunker["version"],
                "chunk_chars": chunker["chunk_chars"],
                "chunk_overlap": chunker["overlap"],
                "source_digest": source_digest,
                "added_at": self._utc_now(),
            })
        return rows

    def _persist_manifest(self) -> None:
        if self._manifest is not None:
            atomic_json_write(self._manifest_path, self._manifest)
            self._loaded_signature = self._disk_signature()

    def _persist_memory(self) -> None:
        try:
            atomic_json_write(
                self._memory_path,
                {
                    "schema": VECTOR_INDEX_DOCUMENT_SCHEMA,
                    "schema_version": VECTOR_INDEX_SCHEMA_VERSION,
                    "manifest": self._manifest,
                    "rows": self._memory,
                },
            )
            self._loaded_signature = self._disk_signature()
        except OSError as exc:
            log.warning(f"Could not persist vector store: {exc}")

    def _create_lance_table(self, table_name: str, rows: List[Dict[str, Any]]):
        if self._lance_db is None:
            raise RuntimeError("LanceDB is not initialized")
        try:
            return self._lance_db.create_table(table_name, data=rows)
        except TypeError:
            return self._lance_db.create_table(table_name, rows)

    # ------------------------------------------------------------------
    def upsert_bookmark(self, bookmark_id: int, chunks: List[dict]) -> int:
        """Replace a bookmark and atomically publish incompatible generations."""
        job = self.job_ledger.start(
            "embedding",
            bookmark_id=bookmark_id,
            backend=f"{self._backend}/{getattr(self.embedder, 'backend', 'unavailable')}",
        )
        if not chunks or not getattr(self.embedder, "available", False):
            job.fail(
                "No chunks or embedding backend available",
                retryable=not getattr(self.embedder, "available", False),
            )
            return 0
        try:
            version, chunk_chars, overlap = self._chunk_contract(chunks)
            if (
                version != CHUNKER_VERSION
                or chunk_chars != self._chunk_chars
                or overlap != self._chunk_overlap
            ):
                raise ValueError("chunks do not match the active chunker contract")
            source_digest = self._source_digest(chunks)
            texts = [str(chunk.get("text") or "") for chunk in chunks]
            vectors = self.embedder.embed(texts)
            dimensions = {len(vector) for vector in vectors if vector}
            if len(dimensions) != 1:
                raise ValueError("embedding backend returned inconsistent dimensions")
            if not dimensions:
                job.fail("Embedding backend returned no vectors", retryable=True)
                return 0
            dimension = dimensions.pop()
            contract = self._runtime_contract(dimension)
            if contract["embedder"]["dimension"] != dimension:
                raise ValueError("embedding dimension does not match embedder identity")
        except Exception as exc:
            job.fail(exc, retryable=True)
            if isinstance(exc, ValueError):
                log.warning(f"Vector upsert rejected incompatible input: {exc}")
                return 0
            raise

        with self._lock:
            self._follow_disk_manifest()
            compatible = (
                self._manifest is not None
                and self._vector_contract(self._manifest.get("contract")) == contract
                and not self._manifest_validation_codes()
            )
            if not compatible:
                # A new vector generation keeps the chosen keyword profile; its
                # keyword index is built on the first keyword query.
                kept = self._fts_contract().get("profile")
                if kept in FTS_PROFILES:
                    contract = dict(contract, fts={"profile": kept})
            generation_id = (
                str(self._manifest["generation_id"])
                if compatible
                else uuid.uuid4().hex
            )
            rows = self._build_rows(
                bookmark_id,
                chunks,
                vectors,
                generation_id,
                contract,
                source_digest,
            )
            if not rows:
                job.fail("Embedding backend returned no vectors", retryable=True)
                return 0

            if not compatible:
                if self._backend == "lancedb":
                    table_name = f"bookmarks_{generation_id[:16]}"
                    table = self._create_lance_table(table_name, rows)
                    next_manifest = self._new_manifest(
                        generation_id,
                        contract,
                        source_digest,
                        bookmark_id,
                        len(rows),
                        table_name,
                    )
                    self._carry_retired(next_manifest)
                    # Publish only after the complete replacement table exists.
                    atomic_json_write(self._manifest_path, next_manifest)
                    self._loaded_signature = self._disk_signature()
                    self._manifest = next_manifest
                    self._lance_table = table
                else:
                    next_memory = {
                        f"{row['bookmark_id']}:{row['chunk_id']}": row
                        for row in rows
                    }
                    self._memory = next_memory
                    self._manifest = self._new_manifest(
                        generation_id,
                        contract,
                        source_digest,
                        bookmark_id,
                        len(rows),
                    )
                    self._persist_memory()
                self._legacy_detected = False
            else:
                self._delete_bookmark_rows(bookmark_id)
                if self._backend == "lancedb":
                    table = self._table()
                    if table is None:
                        job.fail("Active vector generation is unavailable", retryable=True)
                        return 0
                    table.add(rows)
                else:
                    for row in rows:
                        self._memory[f"{row['bookmark_id']}:{row['chunk_id']}"] = row
                sources = self._manifest.setdefault("sources", {})
                sources[str(int(bookmark_id))] = source_digest
                self._refresh_manifest_counts()
                if self._backend == "memory":
                    self._persist_memory()
                else:
                    self._persist_manifest()
            self._diagnostics = []

        job.succeed(
            bytes_processed=sum(
                len(text.encode("utf-8", errors="replace")) for text in texts
            )
        )
        return len(rows)

    def rebuild(
        self,
        items: Iterable[Tuple[int, List[dict]]],
        *,
        progress: Optional[Callable[[int], None]] = None,
        cancelled: Optional[Callable[[], bool]] = None,
    ) -> Dict[str, Any]:
        """Embed every bookmark into a new generation, published only once complete.

        Until it publishes, the generation already on disk keeps answering, so
        search works all through a switch to another model. A cancelled or
        failed build is thrown away and the old generation stays published.
        ``progress`` gets the number of bookmarks handled so far.
        """
        result = {"status": "unavailable", "bookmarks": 0, "chunks": 0, "skipped": 0}
        if not getattr(self.embedder, "available", False):
            return result
        generation_id = uuid.uuid4().hex
        table_name = f"bookmarks_{generation_id[:16]}"
        contract: Optional[Dict[str, Any]] = None
        sources: Dict[str, str] = {}
        staged: Dict[str, Dict[str, Any]] = {}
        table = None
        published = False
        handled = 0
        try:
            for bookmark_id, chunks in items:
                if cancelled is not None and cancelled():
                    result["status"] = "cancelled"
                    return result
                handled += 1
                rows: List[Dict[str, Any]] = []
                if chunks:
                    if self._chunk_contract(chunks) != (CHUNKER_VERSION, self._chunk_chars, self._chunk_overlap):
                        raise ValueError("chunks do not match the active chunker contract")
                    source_digest = self._source_digest(chunks)
                    vectors = self.embedder.embed([str(chunk.get("text") or "") for chunk in chunks])
                    dimensions = {len(vector) for vector in vectors if vector}
                    if len(dimensions) == 1:
                        dimension = dimensions.pop()
                        if contract is None:
                            contract = self._runtime_contract(dimension)
                            if contract["embedder"]["dimension"] != dimension:
                                raise ValueError("embedding dimension does not match embedder identity")
                        elif dimension != contract["embedder"]["dimension"]:
                            raise ValueError("embedding backend returned inconsistent dimensions")
                        rows = self._build_rows(
                            bookmark_id, chunks, vectors, generation_id, contract, source_digest,
                        )
                if rows:
                    if self._backend == "lancedb":
                        if table is None:
                            table = self._create_lance_table(table_name, rows)
                        else:
                            table.add(rows)
                    else:
                        staged.update((f"{row['bookmark_id']}:{row['chunk_id']}", row) for row in rows)
                    sources[str(int(bookmark_id))] = source_digest
                    result["chunks"] += len(rows)
                else:
                    result["skipped"] += 1
                if progress is not None:
                    progress(handled)
            if cancelled is not None and cancelled():
                result["status"] = "cancelled"
                return result
            if contract is None:
                result["status"] = "empty"
                return result
            with self._lock:
                self._follow_disk_manifest()
                kept = self._fts_contract().get("profile")
                if kept in FTS_PROFILES:
                    contract = dict(contract, fts={"profile": kept})
                first_id = next(iter(sources))
                manifest = self._new_manifest(
                    generation_id, contract, sources[first_id], int(first_id), result["chunks"],
                    table_name if self._backend == "lancedb" else None,
                )
                manifest.update(
                    sources=sources,
                    source_set_digest=self._digest_json(sources),
                    bookmark_count=len(sources),
                )
                if self._backend == "lancedb":
                    self._carry_retired(manifest)
                    # Publish only after the complete replacement table exists.
                    atomic_json_write(self._manifest_path, manifest)
                    self._loaded_signature = self._disk_signature()
                    self._lance_table = table
                    self._manifest = manifest
                else:
                    self._memory = staged
                    self._manifest = manifest
                    self._persist_memory()
                self._legacy_detected = False
                self._diagnostics = []
                published = True
            result.update(
                status="published", bookmarks=len(sources),
                bookmark_ids=sorted(int(bookmark_id) for bookmark_id in sources),
            )
            return result
        finally:
            if table is not None and not published:
                try:
                    self._lance_db.drop_table(table_name)
                except Exception as exc:
                    log.debug(f"Could not drop the unpublished vector table: {exc}")

    def _refresh_manifest_counts(self) -> None:
        if self._manifest is None:
            return
        sources = self._manifest.setdefault("sources", {})
        self._manifest["source_set_digest"] = self._digest_json(sources)
        self._manifest["bookmark_count"] = len(sources)
        if self._backend == "lancedb":
            table = self._table()
            self._manifest["chunk_count"] = (
                int(table.count_rows()) if table is not None else 0
            )
        else:
            self._manifest["chunk_count"] = len(self._memory)
        self._manifest["updated_at"] = self._utc_now()

    def delete_bookmark(self, bookmark_id: int) -> int:
        with self._lock:
            self._follow_disk_manifest()
            if self._manifest is None:
                return 0
            removed = self._delete_bookmark_rows(bookmark_id)
            self._manifest.setdefault("sources", {}).pop(str(int(bookmark_id)), None)
            self._refresh_manifest_counts()
            if self._backend == "memory":
                self._persist_memory()
            else:
                self._persist_manifest()
            return removed

    def _delete_bookmark_rows(self, bookmark_id: int) -> int:
        if self._backend == "lancedb":
            table = self._table()
            if table is None:
                return 0
            try:
                before = table.count_rows()
                table.delete(f"bookmark_id = {int(bookmark_id)}")
                return max(0, before - table.count_rows())
            except Exception:
                return 0
        prefix = f"{int(bookmark_id)}:"
        keys = [key for key in self._memory if key.startswith(prefix)]
        for key in keys:
            self._memory.pop(key, None)
        return len(keys)

    def _row_validation_code(
        self,
        row: Dict[str, Any],
        source_cache: Optional[Dict[int, Optional[str]]] = None,
    ) -> Optional[str]:
        manifest = self._manifest or {}
        contract = manifest.get("contract") or {}
        embedder = contract.get("embedder") or {}
        chunker = contract.get("chunker") or {}
        required = {
            "index_schema_version": VECTOR_INDEX_SCHEMA_VERSION,
            "row_schema_version": VECTOR_ROW_SCHEMA_VERSION,
            "generation_id": manifest.get("generation_id"),
            "embedder_id": embedder.get("id"),
            "embedder_revision": embedder.get("revision"),
            "vector_dimension": embedder.get("dimension"),
            "chunker_version": chunker.get("version"),
            "chunk_chars": chunker.get("chunk_chars"),
            "chunk_overlap": chunker.get("overlap"),
        }
        for field, expected in required.items():
            if row.get(field) != expected:
                return f"row_{field}_mismatch"
        vector = row.get("vector")
        if not isinstance(vector, (list, tuple)) or len(vector) != embedder.get("dimension"):
            return "row_vector_dimension_mismatch"
        source_digest = str(row.get("source_digest") or "")
        bookmark_id = int(row.get("bookmark_id", 0))
        expected_digest = (manifest.get("sources") or {}).get(str(bookmark_id))
        if not source_digest or source_digest != expected_digest:
            return "row_source_digest_mismatch"
        if self._source_digest_resolver is not None:
            if source_cache is not None and bookmark_id in source_cache:
                current_digest = source_cache[bookmark_id]
            else:
                try:
                    current_digest = self._source_digest_resolver(bookmark_id)
                except Exception:
                    return "source_validation_failed"
                if source_cache is not None:
                    source_cache[bookmark_id] = current_digest
            if not current_digest:
                return "source_missing"
            if str(current_digest) != source_digest:
                return "source_content_changed"
        return None

    @staticmethod
    def _public_result(row: Dict[str, Any], score: float) -> Dict[str, Any]:
        return {
            "bookmark_id": int(row.get("bookmark_id", 0)),
            "chunk_id": str(row.get("chunk_id", "")),
            "text": str(row.get("text", "")),
            "char_start": int(row.get("char_start", 0)),
            "char_end": int(row.get("char_end", 0)),
            "score": float(score),
            "source_digest": str(row.get("source_digest", "")),
            "generation_id": str(row.get("generation_id", "")),
        }

    # ------------------------------------------------------------------
    def search(
        self,
        query: str,
        k: int = 10,
        restrict_ids: Optional[Iterable[int]] = None,
    ) -> List[Dict[str, Any]]:
        if not query or not getattr(self.embedder, "available", False):
            return []
        restrict = (
            {int(bookmark_id) for bookmark_id in restrict_ids}
            if restrict_ids is not None
            else None
        )
        with self._lock:
            self._follow_disk_manifest()
            if not self._set_validation_diagnostics():
                return []
            qvec = self.embedder.embed_one(query)
            expected_dim = (
                self._manifest.get("contract", {})
                .get("embedder", {})
                .get("dimension", 0)
            )
            if not qvec or len(qvec) != expected_dim:
                self._diagnostics = ["query_vector_dimension_mismatch"]
                return []

            if self._backend == "lancedb":
                table = self._table()
                if table is None:
                    self._diagnostics = ["generation_table_missing"]
                    return []
                try:
                    candidates = (
                        table.search(qvec)
                        .limit(max(k * 4, 20))
                        .to_list()
                    )
                except Exception as exc:
                    log.debug(f"LanceDB search failed: {exc}")
                    self._diagnostics = ["vector_query_failed"]
                    return []
                scored = [
                    (row, 1.0 / (1.0 + float(row.get("_distance", 0.0))))
                    for row in candidates
                ]
            else:
                scored = [
                    (row, _cosine(qvec, list(row.get("vector") or [])))
                    for row in self._memory.values()
                ]

            results: List[Dict[str, Any]] = []
            stale_codes: set[str] = set()
            source_cache: Dict[int, Optional[str]] = {}
            for row, score in scored:
                bookmark_id = int(row.get("bookmark_id", 0))
                if restrict is not None and bookmark_id not in restrict:
                    continue
                row_code = self._row_validation_code(row, source_cache)
                if row_code:
                    stale_codes.add(row_code)
                    continue
                results.append(self._public_result(row, score))
            results.sort(key=lambda result: result["score"], reverse=True)
            self._diagnostics = sorted(stale_codes)
            return results[:k]

    # ------------------------------------------------------------------
    def similar_bookmarks(self, bookmark_id: int, k: int = 10) -> Tuple[str, List[Tuple[int, float]]]:
        """The saved bookmarks nearest to one already in the index.

        Only vectors already on disk are compared: the embedding model is never
        loaded and nothing is fetched, so this works offline and answers fast.
        Returns a status ("ready", "missing", "stale" or "not_indexed") and up
        to ``k`` (bookmark_id, cosine score) pairs, best first.
        """
        target = int(bookmark_id)
        with self._lock:
            self._follow_disk_manifest()
            manifest = self._manifest
            if manifest is None:
                return ("stale" if self._legacy_detected else "missing"), []
            if (
                manifest.get("schema") != VECTOR_INDEX_DOCUMENT_SCHEMA
                or manifest.get("schema_version") != VECTOR_INDEX_SCHEMA_VERSION
                or not manifest.get("generation_id")
                or not isinstance(manifest.get("contract"), dict)
            ):
                return "stale", []
            source_cache: Dict[int, Optional[str]] = {}

            def usable(rows) -> List[Dict[str, Any]]:
                return [row for row in rows if not self._row_validation_code(row, source_cache)]

            own = usable(self._bookmark_rows(target))
            if not own:
                return "not_indexed", []
            dimension = len(own[0]["vector"])
            centroid = [
                sum(float(row["vector"][axis]) for row in own) / len(own)
                for axis in range(dimension)
            ]
            best: Dict[int, float] = {}
            for row in usable(self._nearest_rows(centroid, max(k * 8, 50))):
                other = int(row.get("bookmark_id", 0))
                if other == target:
                    continue
                score = _cosine(centroid, list(row.get("vector") or []))
                if score > best.get(other, float("-inf")):
                    best[other] = score
            ranked = sorted(best.items(), key=lambda item: (-item[1], item[0]))
            return "ready", ranked[: max(0, int(k))]

    def _bookmark_rows(self, bookmark_id: int) -> List[Dict[str, Any]]:
        """Every stored chunk of one bookmark."""
        if self._backend != "lancedb":
            prefix = f"{int(bookmark_id)}:"
            return [row for key, row in self._memory.items() if key.startswith(prefix)]
        table = self._table()
        if table is None:
            return []
        try:
            return table.search().where(f"bookmark_id = {int(bookmark_id)}").limit(10_000).to_list()
        except Exception as exc:
            log.debug(f"LanceDB row lookup failed, scanning instead: {exc}")
            return [
                row for row in table.to_arrow().to_pylist()
                if int(row.get("bookmark_id", 0)) == int(bookmark_id)
            ]

    def _nearest_rows(self, vector: List[float], limit: int) -> List[Dict[str, Any]]:
        """Candidate chunks near a vector: every row in memory, an ANN query in LanceDB."""
        if self._backend != "lancedb":
            return list(self._memory.values())
        table = self._table()
        if table is None:
            return []
        try:
            return table.search(vector).limit(limit).to_list()
        except Exception as exc:
            log.debug(f"LanceDB similarity query failed: {exc}")
            return []

    # ------------------------------------------------------------------
    def _fts_contract(self) -> Dict[str, Any]:
        """The keyword-analyzer record stored in the active index contract."""
        manifest = getattr(self, "_manifest", None) or {}
        recorded = (manifest.get("contract") or {}).get("fts")
        return recorded if isinstance(recorded, dict) else {}

    def _fts_wanted_profile(self) -> str:
        requested = getattr(self, "fts_profile", None)
        if requested:
            return str(requested)
        stored = self._fts_contract().get("profile")
        return str(stored) if stored in FTS_PROFILES else DEFAULT_FTS_PROFILE

    def _fts_analyzer(self, profile: str) -> Dict[str, Any]:
        return fts_analyzer(
            profile,
            language=getattr(self, "fts_language", "English"),
            remove_stop_words=getattr(self, "fts_remove_stop_words", True),
            ascii_folding=getattr(self, "fts_ascii_folding", True),
        )

    def _create_fts_index(self, table, analyzer: Optional[Dict[str, Any]] = None) -> None:
        """Build the keyword index with exactly one profile's analyzer.

        There is no fallback to LanceDB's defaults: an index built with other
        options than the stored contract says would tokenize queries and
        documents differently. A failure propagates so the caller keeps the
        generation it already has.
        """
        if analyzer is None:
            analyzer = self._fts_analyzer(self._fts_wanted_profile())
        fts_config = getattr(_try_import("lancedb.index"), "FTS", None)
        create_index = getattr(table, "create_index", None)
        if fts_config is not None and callable(create_index):
            create_index("text", config=fts_config(**analyzer), replace=True)
        else:
            table.create_fts_index("text", replace=True, **analyzer)

    @staticmethod
    def _validate_fts_table(table, expected_rows: int) -> None:
        """Raise unless the table holds every row and answers a keyword query."""
        if int(table.count_rows()) != int(expected_rows):
            raise RuntimeError("keyword index table is missing rows")
        list_indices = getattr(table, "list_indices", None)
        if callable(list_indices):
            columns = [list(getattr(index, "columns", []) or []) for index in list_indices()]
            if ["text"] not in columns:
                raise RuntimeError("keyword index was not created")
        probe = ""
        sample = table.search().limit(50).to_list() if expected_rows else []
        for row in sample:
            text = str(row.get("text") or "")
            if re.search(r"\w{2,}", text):
                # Quotes would turn the probe into a phrase query.
                probe = text[:120].replace('"', " ")
                break
        hits = table.search(probe or "probe", query_type="fts").limit(1).to_list()
        if probe and not hits:
            raise RuntimeError("keyword index does not find its own text")

    def _fts_record(self, profile: str, analyzer: Dict[str, Any], manifest: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "profile": profile,
            "analyzer_version": FTS_ANALYZER_VERSION,
            "analyzer": dict(analyzer),
            "built": {
                "table_name": str(manifest.get("table_name") or ""),
                "source_set_digest": str(manifest.get("source_set_digest") or ""),
                "chunk_count": int(manifest.get("chunk_count", 0)),
                "built_at": self._utc_now(),
            },
        }

    def _build_fts_in_place(self, table, profile: str, analyzer: Dict[str, Any]) -> bool:
        """(Re)build the active generation's keyword index with an unchanged analyzer."""
        try:
            self._create_fts_index(table, analyzer)
            self._validate_fts_table(table, int(table.count_rows()))
        except Exception as exc:
            log.warning(f"Keyword index build failed for profile {profile}: {exc}")
            self._diagnostics = ["fts_index_failed"]
            return False
        self._manifest.setdefault("contract", {})["fts"] = self._fts_record(profile, analyzer, self._manifest)
        self._persist_manifest()
        return True

    def _ensure_fts_index(self, table) -> bool:
        """Make the active keyword index match the wanted profile before a query."""
        profile = self._fts_wanted_profile()
        available, reason = fts_profile_availability(profile)
        if not available:
            self._diagnostics = [f"fts_profile_{reason}"]
            return False
        analyzer = self._fts_analyzer(profile)
        recorded = self._fts_contract()
        built = recorded.get("built") if isinstance(recorded.get("built"), dict) else {}
        same_analyzer = (
            recorded.get("profile") == profile
            and recorded.get("analyzer_version") == FTS_ANALYZER_VERSION
            and recorded.get("analyzer") == analyzer
        )
        if same_analyzer and built:
            manifest = self._manifest or {}
            if (
                built.get("table_name") == manifest.get("table_name")
                and built.get("source_set_digest") == manifest.get("source_set_digest")
                and built.get("chunk_count") == manifest.get("chunk_count")
            ):
                return True
            return self._build_fts_in_place(table, profile, analyzer)
        if not built:
            # No validated keyword index to protect yet.
            return self._build_fts_in_place(table, profile, analyzer)
        return bool(self.rebuild_fts(profile)["ok"])

    def rebuild_fts(self, profile: str) -> Dict[str, Any]:
        """Build ``profile``'s keyword index as a new generation, then switch to it.

        The active rows are copied into a fresh table under a new generation
        id, indexed and validated there. The manifest moves to the new table
        only after that succeeds, so a failed or unavailable profile leaves
        the working index untouched. Vectors are copied, never re-embedded.

        Only the copy and the switch hold the store's lock, so searches keep
        answering from the old index while the new one builds. A write that
        lands in the meantime isn't in the copy: the new table is dropped
        and the result says ``index_changed``.
        """
        name = str(profile or "").strip().lower()
        result: Dict[str, Any] = {"ok": False, "profile": name, "reason": "", "generation_id": ""}
        available, reason = fts_profile_availability(name)
        if not available:
            result["reason"] = reason
            return result
        if self._backend != "lancedb":
            result["reason"] = "lancedb_unavailable"
            return result
        with self._lock:
            self._follow_disk_manifest()
            if not self._set_validation_diagnostics():
                result["reason"] = "index_not_ready"
                return result
            table = self._table()
            pyarrow = _try_import("pyarrow")
            if table is None or pyarrow is None:
                result["reason"] = "generation_table_missing"
                return result
            based_on = self._digest_json(self._manifest)
            try:
                data = table.to_arrow()
            except Exception as exc:
                log.warning(f"Keyword index rebuild could not read the index for profile {name}: {exc}")
                self._diagnostics = ["fts_rebuild_failed"]
                result["reason"] = "build_failed"
                return result
        analyzer = self._fts_analyzer(name)
        generation_id = uuid.uuid4().hex
        table_name = f"bookmarks_{generation_id[:16]}"

        def discard() -> None:
            try:
                self._lance_db.drop_table(table_name)
            except Exception:
                pass

        try:
            column = data.schema.get_field_index("generation_id")
            data = data.set_column(
                column,
                "generation_id",
                pyarrow.array([generation_id] * data.num_rows, type=pyarrow.string()),
            )
            new_table = self._create_lance_table(table_name, data)
            self._create_fts_index(new_table, analyzer)
            self._validate_fts_table(new_table, data.num_rows)
        except Exception as exc:
            log.warning(f"Keyword index rebuild failed for profile {name}: {exc}")
            discard()
            with self._lock:
                self._diagnostics = ["fts_rebuild_failed"]
            result["reason"] = "build_failed"
            return result
        with self._lock:
            # Another store may have published or written since the copy.
            if self.changed_on_disk() or self._digest_json(self._manifest) != based_on:
                discard()
                result["reason"] = "index_changed"
                return result
            next_manifest = json.loads(json.dumps(self._manifest))
            next_manifest.update(
                generation_id=generation_id,
                table_name=table_name,
                updated_at=self._utc_now(),
            )
            next_manifest["contract"]["fts"] = self._fts_record(name, analyzer, next_manifest)
            self._carry_retired(next_manifest)
            atomic_json_write(self._manifest_path, next_manifest)
            self._loaded_signature = self._disk_signature()
            self._manifest = next_manifest
            self._lance_table = new_table
            self.fts_profile = name
            self._diagnostics = []
            result.update(ok=True, generation_id=generation_id)
            return result

    def fts_status(self) -> Dict[str, Any]:
        """Content-free keyword-index state for CLI, MCP and diagnostics."""
        profile = self._fts_wanted_profile()
        available, reason = fts_profile_availability(profile)
        recorded = self._fts_contract()
        built = bool(recorded.get("built")) and recorded.get("profile") == profile
        current = (
            built
            and recorded.get("analyzer_version") == FTS_ANALYZER_VERSION
            and available
            and recorded.get("analyzer") == self._fts_analyzer(profile)
        )
        if getattr(self, "_backend", "memory") != "lancedb":
            state = "not_supported"
        elif not available:
            state = "unavailable"
        else:
            state = "ready" if current else "rebuild_pending"
        return {
            "profile": profile,
            "label": FTS_PROFILES.get(profile, {}).get("label", profile),
            "analyzer_version": FTS_ANALYZER_VERSION,
            "built_analyzer_version": int(recorded.get("analyzer_version") or 0) if built else 0,
            "available": available,
            "reason": reason,
            "state": state,
            "diagnostics": [code for code in getattr(self, "_diagnostics", []) if code.startswith("fts_")],
        }

    def fts_search(self, query: str, k: int = 50, offset: int = 0) -> List[int]:
        """Full-text search via the active, compatible LanceDB generation.

        ``offset`` pages through results without re-ranking the whole candidate
        set on the caller's side. The query runs only against a keyword index
        whose stored analyzer matches the active profile, so documents and
        queries are always tokenized the same way.
        """
        if not query or self._backend != "lancedb":
            return []
        with self._lock:
            self._follow_disk_manifest()
            if not self._set_validation_diagnostics():
                return []
            table = self._table()
            if table is None:
                self._diagnostics = ["generation_table_missing"]
                return []
            try:
                if not self._ensure_fts_index(table):
                    return []
                table = self._table()
                search = table.search(query, query_type="fts").limit(k)
                offset = max(0, int(offset or 0))
                if offset:
                    # Older LanceDB builds have no offset(); fall back to
                    # over-fetching and slicing rather than failing the query.
                    try:
                        search = search.offset(offset)
                        offset = 0
                    except (AttributeError, TypeError):
                        search = table.search(query, query_type="fts").limit(k + offset)
                rows = search.to_list()
                if offset:
                    rows = rows[offset:]
                ordered: List[int] = []
                seen: set[int] = set()
                stale_codes: set[str] = set()
                source_cache: Dict[int, Optional[str]] = {}
                for row in rows:
                    code = self._row_validation_code(row, source_cache)
                    if code:
                        stale_codes.add(code)
                        continue
                    bookmark_id = int(row.get("bookmark_id", 0))
                    if bookmark_id not in seen:
                        seen.add(bookmark_id)
                        ordered.append(bookmark_id)
                self._diagnostics = sorted(stale_codes)
                return ordered
            except Exception as exc:
                log.debug(f"LanceDB FTS search failed: {exc}")
                self._diagnostics = ["fts_query_failed"]
                return []

    # ------------------------------------------------------------------
    def index_status(self) -> Dict[str, Any]:
        """Return content-free index health suitable for CLI/UI diagnostics."""
        with self._lock:
            self._follow_disk_manifest()
            codes = self._manifest_validation_codes()
            if not codes and self._diagnostics:
                # Keyword-index problems never make the vectors stale.
                codes = [code for code in self._diagnostics if not code.startswith("fts_")]
            manifest = self._manifest or {}
            contract = manifest.get("contract") or {}
            embedder = contract.get("embedder") or {}
            chunker = contract.get("chunker") or {}
            if codes:
                state = "missing" if codes == ["index_missing"] else "stale"
            elif int(manifest.get("chunk_count", 0)) == 0:
                state = "empty"
            else:
                state = "ready"
            return {
                "status": state,
                "backend": self._backend,
                "generation_id": str(manifest.get("generation_id") or ""),
                "bookmark_count": int(manifest.get("bookmark_count", 0)),
                "chunk_count": int(manifest.get("chunk_count", 0)),
                "embedder_id": str(embedder.get("id") or ""),
                "vector_dimension": int(embedder.get("dimension", 0)),
                "chunker_version": int(chunker.get("version", 0)),
                "rebuild_required": state == "stale",
                "diagnostics": sorted(set(codes)),
                "keyword_index": self.fts_status(),
            }

    def cache_identity(self) -> Dict[str, Any]:
        """Return the non-content identity used to invalidate answer caches."""
        status = self.index_status()
        manifest = self._manifest or {}
        return {
            "valid": status["status"] == "ready",
            "generation_id": status["generation_id"],
            "contract_digest": self._digest_json(self._vector_contract(manifest.get("contract"))),
            "source_set_digest": str(manifest.get("source_set_digest") or ""),
        }

    def stats(self) -> Dict[str, Any]:
        status = self.index_status()
        return {
            "chunks": status["chunk_count"],
            "backend": self._backend,
            "status": status["status"],
            "rebuild_required": status["rebuild_required"],
        }

    def _table(self):
        if self._lance_table is not None:
            return self._lance_table
        if self._lance_db is None or self._manifest is None:
            return None
        table_name = self._manifest.get("table_name")
        if not table_name:
            return None
        try:
            self._lance_table = self._lance_db.open_table(str(table_name))
        except Exception:
            return None
        return self._lance_table


#: What to do when there is no similar list, keyed by status. CLI and MCP
#: print these; the desktop shows its own translated copy for each status.
SIMILAR_MESSAGES = {
    "missing": "There's no search index yet. Run bop embed to build it on this PC.",
    "stale": "The search index is from an older version. Run bop embed to rebuild it.",
    "not_indexed": "This bookmark isn't in the search index, or it changed since. "
                   "Run bop embed {bookmark_id} to add it.",
    "not_found": "Bookmark not found.",
    "empty": "Nothing else in the search index is close to this bookmark yet.",
}


def rebuild_with_model(
    model_name: str,
    bookmarks: Iterable[Any],
    *,
    store_dir: Path = EMBEDDINGS_DIR,
    progress: Optional[Callable[[int], None]] = None,
    cancelled: Optional[Callable[[], bool]] = None,
    embedder: Optional[EmbeddingService] = None,
) -> Dict[str, Any]:
    """Re-embed a library with another model and switch search to it once done.

    The new model is downloaded on first use. Search keeps answering from the
    old index until the new one is complete, and from then on every surface
    that doesn't name a model follows the new one, since queries use whichever
    model built the published index. Status is "published", "cancelled",
    "empty", or "unsupported" when this PC can't run the model with fastembed.
    """
    library = {int(bookmark.id): bookmark for bookmark in bookmarks}
    embedder = embedder or EmbeddingService(model_name=model_name, cache_dir=store_dir)
    if (
        not embedder.available
        or embedder.backend != "fastembed"
        or embedder.resolved_model_name != model_name
    ):
        return {"status": "unsupported", "bookmarks": 0, "chunks": 0, "skipped": 0,
                "model": model_name, "embedder_id": "", "dimension": 0}

    def source_digest(bookmark_id: int) -> Optional[str]:
        bookmark = library.get(int(bookmark_id))
        return EmbeddingService.bookmark_source_digest(bookmark) if bookmark is not None else None

    store = VectorStore(embedder, store_dir=store_dir, source_digest_resolver=source_digest)
    result = store.rebuild(
        (
            (bookmark_id, EmbeddingService.chunk_text(EmbeddingService.bookmark_source_text(bookmark)))
            for bookmark_id, bookmark in library.items()
        ),
        progress=progress,
        cancelled=cancelled,
    )
    result.update(model=model_name, embedder_id=embedder.identity["id"], dimension=embedder.dim)
    return result


def similar_report(
    store: "VectorStore",
    bookmark_id: int,
    get_bookmark: Callable[[int], Any],
    k: int = 10,
    category_limit: int = 3,
) -> Dict[str, Any]:
    """The nearest saved bookmarks and the categories they suggest, for every surface.

    A category's score is its share of the similarity among the neighbors, so
    the scores of every listed category add up to 1 or less.
    """
    report: Dict[str, Any] = {
        "bookmark_id": int(bookmark_id), "status": "not_found",
        "message": SIMILAR_MESSAGES["not_found"], "similar": [], "categories": [],
    }
    bookmark = get_bookmark(int(bookmark_id))
    if bookmark is None:
        return report
    status, ranked = store.similar_bookmarks(int(bookmark.id), k=max(1, int(k)) * 2)
    similar: List[Dict[str, Any]] = []
    for other_id, score in ranked:
        other = get_bookmark(other_id)
        if other is None or getattr(other, "is_deleted", False):
            continue
        similar.append({
            "bookmark_id": int(other.id), "title": other.title, "url": other.url,
            "category": other.category, "score": round(float(score), 3),
        })
        if len(similar) >= k:
            break
    weights: Dict[str, float] = {}
    for item in similar:
        weights[item["category"]] = weights.get(item["category"], 0.0) + max(0.0, item["score"])
    total = sum(weights.values())
    categories = [
        {"category": name, "score": round(weight / total, 3), "current": name == bookmark.category}
        for name, weight in sorted(weights.items(), key=lambda item: (-item[1], item[0]))
    ][: max(0, int(category_limit))] if total > 0 else []
    if status == "ready" and not similar:
        status = "empty"
    report.update(
        status=status,
        message="" if status == "ready" else SIMILAR_MESSAGES[status].format(bookmark_id=bookmark.id),
        similar=similar,
        categories=categories,
    )
    return report


def reciprocal_rank_fusion(rankings: List[List[int]], k: int = 60) -> List[Tuple[int, float]]:
    """Fuse multiple ranked lists of bookmark IDs using RRF.

    `rankings[i]` is a ranked list (best first) of bookmark IDs from one
    retrieval source. Returns merged list of (bookmark_id, score) sorted best
    first. k=60 is the canonical RRF constant.
    """
    scores: Dict[int, float] = {}
    for ranking in rankings:
        for rank, bid in enumerate(ranking):
            if bid is None:
                continue
            try:
                bid = int(bid)
            except (TypeError, ValueError):
                continue
            scores[bid] = scores.get(bid, 0.0) + 1.0 / (k + rank + 1)
    return sorted(scores.items(), key=lambda x: x[1], reverse=True)
