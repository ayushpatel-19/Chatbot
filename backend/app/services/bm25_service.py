"""
bm25_service.py — Sparse Keyword Index (Phase 2a)
==================================================

WHY THIS EXISTS
---------------
The project previously had only dense vector search (ChromaDB + MiniLM).
Dense search excels at semantic similarity but silently fails on:
  - Exact ID / code lookups  ("TXN-4821", "EMP-009")
  - Rare domain terms        ("IFSC", "SWIFT", "SKU-XZ44")
  - Typo-sensitive searches  ("jhon doe" — cosine sim breaks)
  - Numeric range language   ("above 50000", "less than 1.5")

BM25 (Best Match 25) is a classic TF-IDF variant that scores documents
purely by keyword frequency and document length. It perfectly complements
dense search — together they form the "hybrid retrieval" layer from
Advanced RAG.

HOW IT INTEGRATES
-----------------
  Ingest:  ingestion_service._vectorize_in_background()
           → calls bm25_service.build_index(source_name, docs)
           Runs in the same background thread pool. Adds ~0.5s per 2k docs.

  Query:   retrieval_service.execute_semantic_strategy()
           → calls bm25_service.search(source_name, query, top_k)
           Results merged with ChromaDB results via RRF in retrieval_service.

PERSISTENCE STRATEGY
--------------------
Primary:  Redis hash  key="bm25:{source_name}"  value=pickle(BM25Okapi)
Fallback: Local file  {CHROMA_PERSIST_DIR}/bm25/{source_name}.pkl

Redis is preferred — it survives container restarts without shared volumes
and is already in the stack. The file fallback ensures dev environments
without Redis still work (matches how ingestion_service handles Redis absence).

BM25 index size: ~2–10 KB per 2000 docs — negligible.
"""

import logging
import os
import pickle
import threading
from pathlib import Path
from typing import Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

# ── Runtime index cache (in-process, avoids repeated deserialise) ─────────────
# Key: source_name  Value: (BM25Okapi instance, list[str] of doc_ids)
_INDEX_CACHE: Dict[str, Tuple[object, List[str]]] = {}
_CACHE_LOCK = threading.Lock()


class BM25Service:
    """
    Builds and queries a BM25 sparse keyword index per data source.

    Thread-safe: build_index() is called from a background ThreadPoolExecutor.
    search() is called from async FastAPI routes (via asyncio.run_in_executor
    or directly — it is CPU-bound but fast enough to call synchronously for
    small corpora, ~2k docs).
    """

    def __init__(self):
        self._redis = None
        self._file_dir: Optional[Path] = None
        self._ready = False
        self._init_storage()

    # ──────────────────────────────────────────────────────────────────────────
    # INITIALISATION
    # ──────────────────────────────────────────────────────────────────────────

    def _init_storage(self):
        """Set up Redis + file-fallback storage. Never raises."""
        # Redis
        try:
            import redis as _redis_lib
            from app.config import settings
            self._redis = _redis_lib.from_url(
                settings.REDIS_URL,
                decode_responses=False,      # binary — we store pickle bytes
                socket_connect_timeout=2,
                socket_timeout=2,
            )
            self._redis.ping()
            logger.info("BM25Service: Redis backend active")
        except Exception as e:
            self._redis = None
            logger.warning("BM25Service: Redis unavailable (%s). Using file fallback.", e)

        # File fallback dir
        try:
            from app.config import settings
            base = Path(getattr(settings, "CHROMA_PERSIST_DIR", "/app/chroma_db"))
            self._file_dir = base / "bm25"
            self._file_dir.mkdir(parents=True, exist_ok=True)
        except Exception as e:
            logger.warning("BM25Service: Cannot create file dir: %s", e)
            self._file_dir = None

        self._ready = True

    # ──────────────────────────────────────────────────────────────────────────
    # BUILD INDEX
    # ──────────────────────────────────────────────────────────────────────────

    def build_index(
        self,
        source_name: str,
        documents: List[str],
        doc_ids: Optional[List[str]] = None,
    ) -> bool:
        """
        Tokenise documents and build a BM25Okapi index. Persists to Redis/file.

        Args:
            source_name: Unique name of the data source (matches ChromaDB collection).
            documents:   List of string documents — same list passed to
                         vector_service.add_documents(). Order must match doc_ids.
            doc_ids:     Optional parallel list of IDs. If None, 0-based indices
                         are used. Must match the IDs stored in ChromaDB so that
                         RRF can merge results by ID.

        Returns:
            True on success, False on failure (logged, never raises).
        """
        if not documents:
            logger.warning("BM25Service.build_index: empty document list for [%s]", source_name)
            return False

        try:
            from rank_bm25 import BM25Okapi
        except ImportError:
            logger.error("BM25Service: rank-bm25 not installed. Run: pip install rank-bm25")
            return False

        try:
            ids = doc_ids if doc_ids is not None else [str(i) for i in range(len(documents))]

            # Tokenise: lowercase, split on whitespace+punctuation
            # Simple tokenisation is intentional — BM25 is robust to it and
            # avoids spaCy/NLTK dependency.
            tokenised = [self._tokenize(doc) for doc in documents]

            index = BM25Okapi(tokenised)

            payload = pickle.dumps({"index": index, "ids": ids, "docs": documents})

            # Persist
            persisted = self._persist(source_name, payload)
            if not persisted:
                logger.warning("BM25Service: persistence failed for [%s] — index in-memory only", source_name)

            # Update in-process cache
            # Stores the live BM25Okapi object in a module-level dict so the first query doesn't have to deserialize from Redis. Thread-safe via threading.Lock.
            with _CACHE_LOCK:
                _INDEX_CACHE[source_name] = (index, ids, documents)

            logger.info(
                "BM25Service: index built for [%s] — %d docs, %d unique terms",
                source_name, len(documents), len(index.idf),
            )
            return True

        except Exception as e:
            logger.error("BM25Service.build_index failed for [%s]: %s", source_name, e, exc_info=True)
            return False

    # ──────────────────────────────────────────────────────────────────────────
    # SEARCH
    # ──────────────────────────────────────────────────────────────────────────

    def search(
        self,
        source_name: str,
        query: str,
        top_k: int = 30,
    ) -> List[Tuple[str, float, str]]:
        """
        Search the BM25 index for a source.

        Returns:
            List of (doc_id, bm25_score, document_text) tuples, sorted by score
            descending. Empty list if index unavailable or query returns no hits.
        """
        index, ids, docs = self._load_index(source_name)
        if index is None:
            logger.debug("BM25Service: no index found for [%s]", source_name)
            return []

        try:
            tokens = self._tokenize(query)
            if not tokens:
                return []

            scores = index.get_scores(tokens)

            # Pair (doc_id, score, doc_text) and sort
            ranked = sorted(
                zip(ids, scores.tolist(), docs),
                key=lambda x: x[1],
                reverse=True,
            )

            # Filter zero-score results — BM25 returns 0.0 for docs with no
            # query term overlap. These add noise to RRF merging.
            hits = [(doc_id, score, doc_text)
                    for doc_id, score, doc_text in ranked[:top_k]
                    if score > 0.0]

            logger.debug(
                "BM25Service: [%s] query=%r hits=%d/%d",
                source_name, query[:60], len(hits), len(ids),
            )
            return hits

        except Exception as e:
            logger.error("BM25Service.search failed for [%s]: %s", source_name, e)
            return []

    # ──────────────────────────────────────────────────────────────────────────
    # DELETE
    # ──────────────────────────────────────────────────────────────────────────

    def delete_index(self, source_name: str) -> None:
        """
        Remove BM25 index from all storage layers. Called on source deletion
        alongside vector_service.delete_collection().
        """
        # Remove from in-process cache
        with _CACHE_LOCK:
            _INDEX_CACHE.pop(source_name, None)

        # Remove from Redis
        if self._redis:
            try:
                self._redis.delete(self._redis_key(source_name))
            except Exception as e:
                logger.warning("BM25Service.delete_index Redis error: %s", e)

        # Remove file
        if self._file_dir:
            try:
                fpath = self._file_dir / f"{self._safe_name(source_name)}.pkl"
                if fpath.exists():
                    fpath.unlink()
            except Exception as e:
                logger.warning("BM25Service.delete_index file error: %s", e)

        logger.info("BM25Service: index deleted for [%s]", source_name)

    # ──────────────────────────────────────────────────────────────────────────
    # INTERNAL HELPERS
    # ──────────────────────────────────────────────────────────────────────────

    @staticmethod
    def _tokenize(text: str) -> List[str]:
        """
        Lowercase and split on non-alphanumeric characters.
        Filters empty tokens. Preserves numbers (important for ID/code lookup).
        """
        import re
        tokens = re.split(r"[^a-zA-Z0-9]", text.lower())
        return [t for t in tokens if t]

    @staticmethod
    def _redis_key(source_name: str) -> str:
        return f"bm25:{source_name}"

    @staticmethod
    def _safe_name(source_name: str) -> str:
        """Filesystem-safe version of source_name."""
        import re
        return re.sub(r"[^a-zA-Z0-9_-]", "_", source_name)[:120]

    def _persist(self, source_name: str, payload: bytes) -> bool:
        """Save pickle payload to Redis (primary) or file (fallback)."""
        # Try Redis first
        if self._redis:
            try:
                self._redis.set(self._redis_key(source_name), payload)
                return True
            except Exception as e:
                logger.warning("BM25Service._persist Redis write failed: %s", e)

        # File fallback
        if self._file_dir:
            try:
                fpath = self._file_dir / f"{self._safe_name(source_name)}.pkl"
                fpath.write_bytes(payload)
                return True
            except Exception as e:
                logger.warning("BM25Service._persist file write failed: %s", e)

        return False

    def _load_index(self, source_name: str):
        """
        Load BM25 index from cache → Redis → file.
        Returns (BM25Okapi, ids, docs) or (None, None, None).
        """
        # 1. In-process cache (fastest)
        with _CACHE_LOCK:
            cached = _INDEX_CACHE.get(source_name)
        if cached:
            return cached

        # 2. Redis
        payload = None
        if self._redis:
            try:
                payload = self._redis.get(self._redis_key(source_name))
            except Exception as e:
                logger.warning("BM25Service._load_index Redis read failed: %s", e)

        # 3. File fallback
        if payload is None and self._file_dir:
            try:
                fpath = self._file_dir / f"{self._safe_name(source_name)}.pkl"
                if fpath.exists():
                    payload = fpath.read_bytes()
            except Exception as e:
                logger.warning("BM25Service._load_index file read failed: %s", e)

        if payload is None:
            return None, None, None

        try:
            data = pickle.loads(payload)
            index = data["index"]
            ids   = data["ids"]
            docs  = data.get("docs", [""] * len(ids))

            # Warm the in-process cache
            with _CACHE_LOCK:
                _INDEX_CACHE[source_name] = (index, ids, docs)

            return index, ids, docs
        except Exception as e:
            logger.error("BM25Service._load_index deserialise failed for [%s]: %s", source_name, e)
            return None, None, None


# ── Module-level singleton ─────────────────────────────────────────────────────
bm25_service = BM25Service()