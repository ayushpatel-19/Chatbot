# """
# reranker_service.py — Cross-Encoder Reranker (Phase 2c)
# =========================================================

# WHY THIS EXISTS
# ---------------
# After BM25 + ChromaDB hybrid search produces ~30 candidate results via
# Reciprocal Rank Fusion, we still have a ranking problem: RRF scores are
# positional (based on rank in each list), not semantic. A result ranked #1
# in BM25 and #15 in vector search may not be the most relevant overall.

# A Cross-Encoder directly scores relevance of (query, document) pairs by
# reading them together — it sees both at once, unlike the bi-encoder
# (MiniLM) which embeds them separately. This produces significantly better
# relevance scores at the cost of being slower (can't pre-compute).

# CRITICALLY: This also replaces the current LLM validate_results() call
# in retrieval_service.py — saving one full Ollama round trip per retrieval
# query. The cross-encoder is ~50x faster than a 32B LLM for this task.

# MODEL CHOICE
# ------------
#   cross-encoder/ms-marco-MiniLM-L-6-v2
#   - ~80 MB — same size as MiniLM bi-encoder already loaded
#   - Trained on MS MARCO passage retrieval (140M (query, passage) pairs)
#   - Runs on CPU in ~20-50ms for 30 candidates
#   - Ships in sentence-transformers — already installed, zero new deps

# USAGE
# -----
#   from app.services.reranker_service import reranker_service

#   # candidates: list of (doc_id, score, doc_text) from RRF merge
#   reranked = reranker_service.rerank(query, candidates, top_k=10)
#   # Returns: list of (doc_id, cross_encoder_score, doc_text), sorted desc

# GRACEFUL DEGRADATION
# --------------------
# If the model fails to load (disk space, network, first-boot), rerank()
# returns the input candidates unchanged. The system degrades to RRF-only
# ranking rather than failing. Logged as WARNING, not ERROR.
# """

# import logging
# import threading
# from typing import List, Optional, Tuple

# logger = logging.getLogger(__name__)

# # ── Lazy-load state ────────────────────────────────────────────────────────────
# _MODEL_NAME    = "cross-encoder/ms-marco-MiniLM-L-6-v2"
# _model         = None          # CrossEncoder instance, loaded on first use
# _model_lock    = threading.Lock()
# _load_failed   = False         # set True on permanent load failure — stops retry spam

# # Score below this threshold = document is not relevant to the query.
# # ms-marco scores are logits (unbounded). Empirically:
# #   > 5.0  = strong match
# #   > 0.0  = plausible match
# #   < -3.0 = clearly irrelevant
# # We use -3.0 so the gate only removes obviously irrelevant junk.
# _SCORE_GATE = -3.0


# class RerankerService:
#     """
#     Cross-encoder reranker. Scores (query, document) pairs directly.

#     Thread-safe: model is loaded once under a lock.
#     The rerank() method is synchronous (CPU-bound ~20-50ms for 30 docs).
#     Call from async code via asyncio.run_in_executor if needed.
#     """

#     def rerank(
#         self,
#         query: str,
#         candidates: List[Tuple[str, float, str]],
#         top_k: int = 10,
#     ) -> List[Tuple[str, float, str]]:
#         """
#         Rerank candidates using a cross-encoder.

#         Args:
#             query:      Original user query string.
#             candidates: List of (doc_id, score, doc_text) — typically the
#                         top-30 RRF-merged results from retrieval_service.
#             top_k:      Number of results to return after reranking.

#         Returns:
#             List of (doc_id, cross_encoder_score, doc_text) sorted by score
#             descending, length ≤ top_k. Scores above _SCORE_GATE only.
#             Falls back to returning input candidates (up to top_k) if model
#             unavailable.
#         """
#         if not candidates:
#             return []

#         model = self._get_model()
#         if model is None:
#             # Graceful degradation — return RRF order unchanged
#             logger.debug("RerankerService: model unavailable, passing candidates through")
#             return candidates[:top_k]

#         try:
#             # Build (query, doc_text) pairs for cross-encoder
#             doc_ids   = [c[0] for c in candidates]
#             doc_texts = [c[2] for c in candidates]
#             pairs     = [[query, doc] for doc in doc_texts]

#             scores = model.predict(pairs, show_progress_bar=False)

#             # Zip ids + scores + texts and sort
#             ranked = sorted(
#                 zip(doc_ids, scores.tolist(), doc_texts),
#                 key=lambda x: x[1],
#                 reverse=True,
#             )

#             # Apply relevance gate — remove clearly irrelevant results
#             filtered = [(doc_id, score, doc_text)
#                         for doc_id, score, doc_text in ranked
#                         if score > _SCORE_GATE]

#             result = filtered[:top_k]

#             logger.debug(
#                 "RerankerService: query=%r  in=%d  after_gate=%d  out=%d  "
#                 "top_score=%.2f  bottom_score=%.2f",
#                 query[:60],
#                 len(candidates),
#                 len(filtered),
#                 len(result),
#                 result[0][1] if result else 0.0,
#                 result[-1][1] if result else 0.0,
#             )

#             return result

#         except Exception as e:
#             logger.error("RerankerService.rerank failed: %s", e, exc_info=True)
#             return candidates[:top_k]

#     def is_available(self) -> bool:
#         """Returns True if the cross-encoder model loaded successfully."""
#         return self._get_model() is not None

#     def warmup(self) -> bool:
#         """
#         Pre-load the model at startup. Call from FastAPI lifespan if desired.
#         Returns True if model loaded, False otherwise.
#         """
#         model = self._get_model()
#         if model is not None:
#             logger.info("RerankerService: model warmed up — %s", _MODEL_NAME)
#             return True
#         logger.warning("RerankerService: warmup failed — will use graceful degradation")
#         return False

#     # ──────────────────────────────────────────────────────────────────────────
#     # PRIVATE
#     # ──────────────────────────────────────────────────────────────────────────

#     def _get_model(self):
#         """Lazy-load CrossEncoder on first call. Thread-safe via lock."""
#         global _model, _load_failed

#         # Fast path — already loaded or permanently failed
#         if _model is not None:
#             return _model
#         if _load_failed:
#             return None

#         with _model_lock:
#             # Double-checked locking
#             if _model is not None:
#                 return _model
#             if _load_failed:
#                 return None

#             try:
#                 from sentence_transformers import CrossEncoder
#                 logger.info("RerankerService: loading %s (first use)...", _MODEL_NAME)
#                 _model = CrossEncoder(_MODEL_NAME, max_length=512)
#                 logger.info("RerankerService: model ready")
#             except ImportError:
#                 logger.error(
#                     "RerankerService: sentence-transformers not installed. "
#                     "Run: pip install sentence-transformers"
#                 )
#                 _load_failed = True
#             except Exception as e:
#                 logger.warning(
#                     "RerankerService: failed to load %s — %s. "
#                     "Reranking disabled; RRF order will be used.",
#                     _MODEL_NAME, e,
#                 )
#                 _load_failed = True

#         return _model


# # ── Module-level singleton ─────────────────────────────────────────────────────
# reranker_service = RerankerService()