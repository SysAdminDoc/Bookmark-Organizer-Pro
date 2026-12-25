"""Local embedding service.

Backend selection (in order of preference):
    1. fastembed        — ONNX runtime, small footprint (BAAI/bge-small-en-v1.5)
    2. model2vec        — distilled static embeddings (8-30MB, 500x CPU speedup)
    3. sentence_transformers — full PyTorch (only if user explicitly opts in)

All backends are optional; if none is installed, the service degrades to
returning empty vectors and the caller falls back to keyword search.
"""

from __future__ import annotations

import hashlib
import importlib
import importlib.metadata
import importlib.util
import json
import os
import shutil
import tempfile
import threading
import unicodedata
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from bookmark_organizer_pro.constants import EMBEDDINGS_DIR
from bookmark_organizer_pro.logging_config import log


DEFAULT_MODEL = "BAAI/bge-small-en-v1.5"   # 384 dims, fastembed default
NOMIC_MODEL = "nomic-ai/nomic-embed-text-v1.5"  # 768 dims, CPU-first, 8192 context
# Both need fastembed 0.10 or newer, the first release that lists them.
GRANITE_MODEL = "ibm-granite/granite-embedding-small-english-r2"  # 384 dims, 8192 context
MULTILINGUAL_MODEL = "minishlab/potion-multilingual-128M"  # 256 dims, static, 101 languages
MODEL2VEC_DEFAULT = "minishlab/potion-base-8M"
ST_DEFAULT = "sentence-transformers/all-MiniLM-L6-v2"
EMBEDDER_IDENTITY_SCHEMA_VERSION = 1
CHUNKER_VERSION = 2
DEFAULT_CHUNK_CHARS = 1500
DEFAULT_CHUNK_OVERLAP = 200

RECOMMENDED_MODELS = {
    "default": {
        "model": DEFAULT_MODEL,
        "dims": 384,
        "description": "Fast, small footprint (33MB). Good quality for most use cases.",
    },
    "nomic": {
        "model": NOMIC_MODEL,
        "dims": 768,
        "description": "Best quality-to-size ratio. 137M params, CPU-first, 8192-token context, Matryoshka dims.",
    },
    "minilm": {
        "model": ST_DEFAULT,
        "dims": 384,
        "description": "PyTorch-based. Requires sentence-transformers. Widely used baseline.",
    },
    "granite": {
        "model": GRANITE_MODEL,
        "dims": 384,
        "description": "IBM Granite small English R2 (180MB). Built for retrieval, 8192-token context.",
    },
    "multilingual": {
        "model": MULTILINGUAL_MODEL,
        "dims": 256,
        "description": "Potion multilingual (510MB). Static model covering 101 languages, fast on CPU.",
    },
}

#: The search models Assistant Settings offers, default first. ``size_mb`` is
#: the download fastembed lists for each one.
SEARCH_MODEL_CHOICES = (
    {"key": "default", "model": DEFAULT_MODEL, "label": "BGE Small", "size_mb": 67},
    {"key": "granite", "model": GRANITE_MODEL, "label": "Granite Embedding Small R2", "size_mb": 180},
    {"key": "multilingual", "model": MULTILINGUAL_MODEL, "label": "Potion Multilingual", "size_mb": 510},
)


def search_model_label(model_name: str) -> str:
    """The name Assistant Settings shows for a model, or the model ID itself."""
    for choice in SEARCH_MODEL_CHOICES:
        if choice["model"] == model_name:
            return str(choice["label"])
    return str(model_name)

# The published search index's manifest: a file of its own beside LanceDB,
# or inside vectors.json when LanceDB isn't installed.
INDEX_MANIFEST_NAME = "vector-index-manifest.json"
MEMORY_INDEX_NAME = "vectors.json"


def _lancedb_installed() -> bool:
    return importlib.util.find_spec("lancedb") is not None


def _published_manifest(store_dir: Path) -> Optional[Dict[str, Any]]:
    store_dir = Path(store_dir)
    try:
        if _lancedb_installed():
            manifest = json.loads((store_dir / INDEX_MANIFEST_NAME).read_text(encoding="utf-8"))
        else:
            manifest = json.loads((store_dir / MEMORY_INDEX_NAME).read_text(encoding="utf-8")).get("manifest")
    except (OSError, ValueError, AttributeError):
        return None
    return manifest if isinstance(manifest, dict) else None


def indexed_model_name(store_dir: Path = EMBEDDINGS_DIR) -> Optional[str]:
    """The fastembed model the published search index was built with, if any.

    Queries have to use the model that wrote the index, so a library switched
    to another model keeps using it. Indexes from the fallback backends return
    None, and those keep picking their own default as before.
    """
    manifest = _published_manifest(store_dir) or {}
    contract = manifest.get("contract")
    embedder = contract.get("embedder") if isinstance(contract, dict) else None
    if not isinstance(embedder, dict) or embedder.get("backend") != "fastembed":
        return None
    model = str(embedder.get("model") or "").strip()
    return model or None


def _try_import(name: str):
    try:
        return importlib.import_module(name)
    except Exception:
        return None


class EmbeddingService:
    """Single entry point for generating text embeddings.

    Backend is chosen lazily on first call and cached.
    """

    def __init__(self, model_name: Optional[str] = None,
                 cache_dir: Path = EMBEDDINGS_DIR, *, offline: bool = False):
        self._model_name_explicit = model_name is not None
        #: Use only models already on this PC; never download one.
        self.offline = offline
        # With no model named, queries follow whichever model built the index.
        self.model_name = model_name or indexed_model_name(cache_dir) or DEFAULT_MODEL
        self.resolved_model_name = self.model_name
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self._backend = None
        self._embedder = None
        self._dim: Optional[int] = None
        self._lock = threading.Lock()

    # ------------------------------------------------------------------
    @property
    def backend(self) -> str:
        self._ensure()
        return self._backend or "none"

    @property
    def dim(self) -> int:
        self._ensure()
        return self._dim or 0

    @property
    def available(self) -> bool:
        self._ensure()
        return self._backend not in (None, "none")

    @property
    def identity(self) -> dict[str, Any]:
        """Return a content-free identity for persisted vector compatibility."""
        self._ensure()
        distribution = {
            "fastembed": "fastembed",
            "model2vec": "model2vec",
            "sentence_transformers": "sentence-transformers",
        }.get(self._backend or "")
        revision = "unavailable"
        if distribution:
            try:
                revision = importlib.metadata.version(distribution)
            except importlib.metadata.PackageNotFoundError:
                revision = "unknown"
        backend = self._backend or "none"
        return {
            "schema_version": EMBEDDER_IDENTITY_SCHEMA_VERSION,
            "id": f"{backend}:{self.resolved_model_name}",
            "backend": backend,
            "model": self.resolved_model_name,
            "revision": revision,
            "dimension": self._dim or 0,
        }

    # ------------------------------------------------------------------
    def _ensure(self):
        if self._backend is not None:
            return
        with self._lock:
            if self._backend is not None:
                return
            for loader in (self._load_fastembed, self._load_model2vec,
                           self._load_sentence_transformers):
                try:
                    if loader():
                        return
                except Exception as exc:
                    log.debug(f"embedding loader failed: {exc}")
            self._backend = "none"
            self._dim = 0
            log.info("No embedding backend available — semantic search disabled")

    def _load_fastembed(self) -> bool:
        fe = _try_import("fastembed")
        if fe is None:
            return False
        TextEmbedding = getattr(fe, "TextEmbedding", None)
        if TextEmbedding is None:
            return False
        local = {"local_files_only": True} if self.offline else {}
        if not os.environ.get("FASTEMBED_CACHE_PATH"):
            local["cache_dir"] = str(self._fastembed_models_dir())
        self._embedder = TextEmbedding(model_name=self.model_name, **local)
        # Probe
        sample = list(self._embedder.embed(["probe"]))[0]
        self._dim = len(sample)
        self._backend = "fastembed"
        self.resolved_model_name = self.model_name
        log.info(f"Embeddings: fastembed ({self.model_name}, dim={self._dim})")
        return True

    def _fastembed_models_dir(self) -> Path:
        """Keep fastembed's models beside the index, not in its default %TEMP% cache.

        Disk Cleanup empties %TEMP%, which forced a re-download and left offline
        search with no model. Models an older version left there are copied over
        once, so an upgrade doesn't download them again.
        """
        target = self.cache_dir / "models"
        legacy = Path(tempfile.gettempdir()) / "fastembed_cache"
        if not target.exists() and legacy.is_dir():
            try:
                shutil.copytree(legacy, target)
            except OSError as exc:
                shutil.rmtree(target, ignore_errors=True)
                log.info(f"Search models in {legacy} weren't copied, so they'll download again: {exc}")
        return target

    def _load_model2vec(self) -> bool:
        m2v = _try_import("model2vec")
        if m2v is None:
            return False
        StaticModel = getattr(m2v, "StaticModel", None)
        if StaticModel is None:
            return False
        selected_model = self.model_name if self._model_name_explicit else MODEL2VEC_DEFAULT
        if self.offline and not Path(selected_model).is_dir():
            # model2vec has no cache-only switch, so offline it reads a local folder only.
            return False
        self._embedder = StaticModel.from_pretrained(selected_model)
        sample = self._embedder.encode(["probe"])
        self._dim = int(sample.shape[1])
        self._backend = "model2vec"
        self.resolved_model_name = selected_model
        log.info(f"Embeddings: model2vec ({selected_model}, dim={self._dim})")
        return True

    def _load_sentence_transformers(self) -> bool:
        st = _try_import("sentence_transformers")
        if st is None:
            return False
        SentenceTransformer = getattr(st, "SentenceTransformer", None)
        if SentenceTransformer is None:
            return False
        selected_model = self.model_name if self._model_name_explicit else ST_DEFAULT
        local = {"local_files_only": True} if self.offline else {}
        self._embedder = SentenceTransformer(selected_model, **local)
        self._dim = int(self._embedder.get_sentence_embedding_dimension())
        self._backend = "sentence_transformers"
        self.resolved_model_name = selected_model
        log.info(f"Embeddings: sentence_transformers ({selected_model}, dim={self._dim})")
        return True

    # ------------------------------------------------------------------
    def embed(self, texts: Sequence[str]) -> List[List[float]]:
        self._ensure()
        if not self.available or not texts:
            return [[] for _ in texts]
        try:
            if self._backend == "fastembed":
                return [list(map(float, v)) for v in self._embedder.embed(list(texts))]
            if self._backend == "model2vec":
                arr = self._embedder.encode(list(texts))
                return [list(map(float, row)) for row in arr]
            if self._backend == "sentence_transformers":
                arr = self._embedder.encode(list(texts), show_progress_bar=False)
                return [list(map(float, row)) for row in arr]
        except Exception as exc:
            log.warning(f"Embedding failed: {exc}")
        return [[] for _ in texts]

    def embed_one(self, text: str) -> List[float]:
        out = self.embed([text])
        return out[0] if out else []

    # ------------------------------------------------------------------
    @staticmethod
    def chunk_text(text: str, chunk_chars: int = DEFAULT_CHUNK_CHARS,
                   overlap: int = DEFAULT_CHUNK_OVERLAP) -> List[dict]:
        """Sliding-window chunker that records char offsets for citation."""
        if isinstance(chunk_chars, bool) or not isinstance(chunk_chars, int):
            raise TypeError("chunk_chars must be an integer")
        if isinstance(overlap, bool) or not isinstance(overlap, int):
            raise TypeError("overlap must be an integer")
        if chunk_chars <= 0:
            raise ValueError("chunk_chars must be greater than zero")
        if overlap < 0 or overlap >= chunk_chars:
            raise ValueError("overlap must satisfy 0 <= overlap < chunk_chars")
        text = text or ""
        if not text:
            return []
        chunks = []
        source_digest = EmbeddingService.normalized_source_digest(text)
        start = 0
        n = len(text)
        idx = 0
        while start < n:
            end = min(n, start + chunk_chars)
            # Prefer a nearby sentence boundary without exceeding the caller's
            # declared ceiling or shortening the window below its overlap.
            if end < n:
                window_start = max(start + overlap, end - min(200, chunk_chars))
                boundary = text.rfind(". ", window_start, end)
                if boundary != -1:
                    end = boundary + 1
            chunk = text[start:end]
            chunks.append({
                "id": f"c{idx}",
                "text": chunk,
                "char_start": start,
                "char_end": end,
                "source_digest": source_digest,
                "chunker_version": CHUNKER_VERSION,
                "chunk_chars": chunk_chars,
                "overlap": overlap,
            })
            idx += 1
            if end >= n:
                break
            next_start = max(start + 1, end - overlap)
            if next_start <= start:  # Defensive invariant for future boundary rules.
                raise RuntimeError("Embedding chunker did not advance")
            start = next_start
        return chunks

    @staticmethod
    def stable_hash(text: str) -> str:
        return hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()

    @staticmethod
    def normalize_source_text(text: str) -> str:
        """Normalize only representation differences before provenance hashing."""
        normalized = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
        return unicodedata.normalize("NFC", normalized)

    @staticmethod
    def normalized_source_digest(text: str) -> str:
        normalized = EmbeddingService.normalize_source_text(text)
        return hashlib.sha256(
            normalized.encode("utf-8", errors="replace")
        ).hexdigest()

    @staticmethod
    def bookmark_source_text(bookmark: Any) -> str:
        """Load the exact text used by embedding commands for one bookmark."""
        from bookmark_organizer_pro.constants import APP_DIR

        paths = [
            str(getattr(bookmark, "extracted_text_path", "") or ""),
            str(getattr(bookmark, "youtube_transcript_path", "") or ""),
        ]
        bodies = []
        for path_value in paths:
            if not path_value:
                continue
            try:
                path = Path(path_value).expanduser().resolve()
                if not path.is_relative_to(APP_DIR.resolve()):
                    continue
                text = path.read_text(encoding="utf-8")
            except (OSError, ValueError):
                continue
            if text and text not in bodies:
                bodies.append(text)
        if bodies:
            return "\n\n".join(bodies)
        return "\n".join(
            filter(
                None,
                [
                    str(getattr(bookmark, "title", "") or ""),
                    str(getattr(bookmark, "description", "") or ""),
                ],
            )
        )

    @staticmethod
    def bookmark_source_digest(bookmark: Any) -> str:
        return EmbeddingService.normalized_source_digest(
            EmbeddingService.bookmark_source_text(bookmark)
        )


# One offline service per model, so a link check loads a model once, not per link.
_OFFLINE_SERVICES: dict[str, EmbeddingService] = {}
_OFFLINE_LOCK = threading.Lock()
_BACKEND_PREFIXES = ("fastembed:", "model2vec:", "sentence_transformers:")


def local_similarity(left: str, right: str, model_name: str = "") -> Optional[float]:
    """Cosine similarity of two texts from a model already on this PC, or None.

    ``model_name`` is the model a bookmark was embedded with ("" is the
    default). Nothing is downloaded: with no backend installed or no local
    copy of the model the answer is None, and the caller judges another way.
    """
    if not str(left or "").strip() or not str(right or "").strip():
        return None
    name = str(model_name or "").strip()
    for prefix in _BACKEND_PREFIXES:
        if name.startswith(prefix):
            name = name[len(prefix):]
    with _OFFLINE_LOCK:
        service = _OFFLINE_SERVICES.get(name)
        if service is None:
            service = _OFFLINE_SERVICES[name] = EmbeddingService(model_name=name or None, offline=True)
    if not service.available:
        return None
    first, second = service.embed([left, right])
    if not first or len(first) != len(second):
        return None
    dot = sum(a * b for a, b in zip(first, second))
    norms = (sum(a * a for a in first) ** 0.5) * (sum(b * b for b in second) ** 0.5)
    return dot / norms if norms else None
