"""
embeddings.py — Unified Embedding Service
==========================================

History
-------
* Originally: EmbeddingGenerator loaded SentenceTransformer at __init__
  time, burning ~80 MB before the first request.
* shared_embedder.py introduced a lazy thread-safe singleton (fix #84).
* utils/utils_embeddings.py was gutted to a tombstone (fix #87).

This file is now the single source of truth.  It owns the lazy singleton
and also provides EmbeddingGenerator as a thin wrapper for any callers
that were already using the old class API.

Usage — preferred (direct)
---------------------------
    from app.services.embeddings import get_embedder
    model = get_embedder()          # SentenceTransformer, loaded once
    vector = model.encode("text")   # standard ST API

Usage — legacy class API (still works, no migration needed)
-----------------------------------------------------------
    from app.services.embeddings import EmbeddingGenerator
    gen = EmbeddingGenerator()
    emb = gen.generate_single_embedding("text")

    # Or via the module-level singleton (for code that imports embedding_generator)
    from app.services.embeddings import embedding_generator
    emb = embedding_generator.generate_single_embedding("text")

Thread safety
-------------
get_embedder() uses double-checked locking.  Multiple concurrent requests
during startup will wait for the first load rather than each loading their
own copy.
"""

import logging
import threading
from typing import List, Tuple, Union

import numpy as np

logger = logging.getLogger(__name__)

# ─── Lazy singleton state ─────────────────────────────────────────────────────

_lock: threading.Lock = threading.Lock()
_instance = None   # shared SentenceTransformer, loaded once


def get_embedder():
    """
    Return the shared SentenceTransformer instance, loading it on first call.

    Returns None (with a logged warning) if sentence-transformers is not
    installed or the model cannot be loaded — callers must guard against this.
    """
    global _instance
    if _instance is not None:
        return _instance

    with _lock:
        # Double-checked locking — re-test inside the lock.
        if _instance is not None:
            return _instance

        try:
            from app.config import settings
            model_name = getattr(
                settings,
                "EMBEDDING_MODEL",
                "sentence-transformers/all-MiniLM-L6-v2",
            )
        except Exception:
            model_name = "sentence-transformers/all-MiniLM-L6-v2"

        try:
            from sentence_transformers import SentenceTransformer

            logger.info("Loading shared SentenceTransformer: %s", model_name)
            _instance = SentenceTransformer(model_name)
            logger.info(
                "Shared embedder ready — model loaded once for all services"
            )
        except ImportError:
            logger.warning(
                "sentence-transformers not installed — embedding unavailable. "
                "Install with: pip install sentence-transformers"
            )
            _instance = None
        except Exception as exc:
            logger.error("Failed to load SentenceTransformer %s: %s", model_name, exc)
            _instance = None

    return _instance


# ─── Backward-compatible class API ───────────────────────────────────────────

class EmbeddingGenerator:
    """
    Thin wrapper around get_embedder() that preserves the old class API.

    No SentenceTransformer is loaded at __init__ time — get_embedder() is
    called lazily on first use, so importing this class is always cheap.
    """

    # ------------------------------------------------------------------
    # Core generation
    # ------------------------------------------------------------------

    def generate_embeddings(
        self,
        texts: Union[str, List[str]],
        batch_size: int = 32,
        show_progress: bool = False,
    ) -> np.ndarray:
        """
        Generate embeddings for a single text or a batch.

        Returns a 2-D numpy array of shape (n_texts, embedding_dim).
        """
        if isinstance(texts, str):
            texts = [texts]
        model = get_embedder()
        if model is None:
            raise RuntimeError("Embedding model is not available.")
        return model.encode(
            texts,
            batch_size=batch_size,
            show_progress_bar=show_progress,
            convert_to_numpy=True,
        )

    def generate_single_embedding(self, text: str) -> List[float]:
        """Generate embedding for one text string; returns a plain Python list."""
        model = get_embedder()
        if model is None:
            raise RuntimeError("Embedding model is not available.")
        return model.encode(text, convert_to_numpy=True).tolist()

    # ------------------------------------------------------------------
    # Similarity utilities
    # ------------------------------------------------------------------

    def compute_similarity(self, text1: str, text2: str) -> float:
        """Cosine similarity between two texts (0–1 range)."""
        embs = self.generate_embeddings([text1, text2])
        a, b = embs[0], embs[1]
        denom = np.linalg.norm(a) * np.linalg.norm(b)
        return float(np.dot(a, b) / denom) if denom else 0.0

    def find_most_similar(
        self,
        query: str,
        candidates: List[str],
        top_k: int = 5,
    ) -> List[Tuple[int, str, float]]:
        """
        Return the top-k most similar candidates.

        Each result is a tuple of (index, candidate_text, similarity_score).
        """
        if not candidates:
            return []
        q_emb = self.generate_single_embedding(query)
        c_embs = self.generate_embeddings(candidates)
        sims: List[Tuple[int, str, float]] = []
        for i, c_emb in enumerate(c_embs):
            denom = np.linalg.norm(q_emb) * np.linalg.norm(c_emb)
            score = float(np.dot(q_emb, c_emb) / denom) if denom else 0.0
            sims.append((i, candidates[i], score))
        return sorted(sims, key=lambda x: x[2], reverse=True)[:top_k]

    def batch_generate_with_metadata(
        self,
        texts: List[str],
        metadatas: List[dict],
        batch_size: int = 32,
    ) -> List[dict]:
        """Generate embeddings paired with caller-supplied metadata dicts."""
        embeddings = self.generate_embeddings(
            texts, batch_size=batch_size, show_progress=True
        )
        return [
            {
                "id": idx,
                "text": text,
                "embedding": emb.tolist(),
                "metadata": meta,
            }
            for idx, (text, emb, meta) in enumerate(
                zip(texts, embeddings, metadatas)
            )
        ]

    def get_embedding_dimension(self) -> int:
        """Return the vector dimensionality of the loaded model."""
        model = get_embedder()
        if model is None:
            raise RuntimeError("Embedding model is not available.")
        return model.get_sentence_embedding_dimension()


# ─── Module-level singleton ───────────────────────────────────────────────────
# Provided for code that does ``from app.services.embeddings import
# embedding_generator``.  No model is loaded here — get_embedder() is called
# lazily inside EmbeddingGenerator methods.
embedding_generator = EmbeddingGenerator()