"""
continuous_learner.py — Feedback persistence for the learning loop.

Stores per-query feedback (thumbs_up / thumbs_down / corrected) keyed by
query_hash.  Redis is the primary store; an in-memory dict is the fallback
so the system keeps working when Redis is unavailable.

Surfaced by GET /api/query/admin/learning-report.
"""

import json
import logging
import time
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)

# ── Redis client (reuse the same pool as session_store) ──────────────────────
try:
    from app.services.session_store import _redis_client as _redis
except Exception:
    _redis = None

_FEEDBACK_PREFIX = "feedback:"
_FEEDBACK_TTL    = 60 * 60 * 24 * 30   # 30 days


class ContinuousLearner:
    """Persist and retrieve query feedback.  Thread-safe; async-safe."""

    def __init__(self):
        self._mem: Dict[str, dict] = {}   # in-memory fallback

    # ── Write ─────────────────────────────────────────────────────────────────

    def record_feedback(
        self,
        query_hash: str,
        feedback: str,                    # "thumbs_up" | "thumbs_down" | "corrected"
        correction: Optional[str] = None,
    ) -> None:
        if not query_hash:
            return

        entry = {
            "query_hash": query_hash,
            "feedback":   feedback,
            "correction": correction,
            "ts":         time.time(),
        }

        key = f"{_FEEDBACK_PREFIX}{query_hash}"

        if _redis is not None:
            try:
                _redis.setex(key, _FEEDBACK_TTL, json.dumps(entry))
                logger.debug("[Learner] Feedback stored in Redis: %s -> %s", query_hash[:8], feedback)
                return
            except Exception as e:
                logger.warning("[Learner] Redis write failed, using memory: %s", e)

        self._mem[query_hash] = entry
        logger.debug("[Learner] Feedback stored in memory: %s -> %s", query_hash[:8], feedback)

    def record_query(self, query: str, sources: list, result: dict, intent: str = "") -> str:
        """No-op stub — returns empty hash. Full implementation optional."""
        return ""

    # ── Read ──────────────────────────────────────────────────────────────────

    def get_feedback(self, query_hash: str) -> Optional[dict]:
        key = f"{_FEEDBACK_PREFIX}{query_hash}"
        if _redis is not None:
            try:
                raw = _redis.get(key)
                if raw:
                    return json.loads(raw)
            except Exception:
                pass
        return self._mem.get(query_hash)

    def get_all_feedback(self, limit: int = 500) -> List[dict]:
        records: List[dict] = []

        if _redis is not None:
            try:
                keys = _redis.keys(f"{_FEEDBACK_PREFIX}*")
                for k in keys[:limit]:
                    raw = _redis.get(k)
                    if raw:
                        records.append(json.loads(raw))
            except Exception as e:
                logger.warning("[Learner] Redis scan failed: %s", e)

        hashes_seen = {r["query_hash"] for r in records}
        for entry in list(self._mem.values()):
            if entry["query_hash"] not in hashes_seen:
                records.append(entry)

        return sorted(records, key=lambda r: r.get("ts", 0), reverse=True)

    # ── Report ────────────────────────────────────────────────────────────────

    def get_learning_report(self) -> dict:
        all_fb = self.get_all_feedback()

        thumbs_up   = sum(1 for r in all_fb if r.get("feedback") == "thumbs_up")
        thumbs_down = sum(1 for r in all_fb if r.get("feedback") == "thumbs_down")
        corrected   = sum(1 for r in all_fb if r.get("feedback") == "corrected")
        total       = len(all_fb)

        corrections = [
            {"query_hash": r["query_hash"], "correction": r["correction"], "ts": r["ts"]}
            for r in all_fb
            if r.get("correction")
        ]

        return {
            "total_feedback":     total,
            "thumbs_up":          thumbs_up,
            "thumbs_down":        thumbs_down,
            "corrected":          corrected,
            "satisfaction_pct":   round(thumbs_up / total * 100, 1) if total else 0,
            "recent_corrections": corrections[:20],
        }


# ── Singleton ──────────────────────────────────────────────────────────────────
continuous_learner = ContinuousLearner()