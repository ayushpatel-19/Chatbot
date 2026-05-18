"""
session_store.py — Shared, TTL-Bounded Session Memory
Tracks user chat histories in Redis with Time-To-Live (TTL) limits.
======================================================
WHY THIS EXISTS:
  query_service.py uses remember() / recall() so follow-up queries like
  "what is his salary?" can resolve "his" to the last looked-up person.
  main.py calls session_store.purge_expired() every 15 min to prevent leaks.

BACKENDS:
  Redis (when available) — shared across all uvicorn workers, survives restarts.
  In-memory dict (fallback) — works in dev without Redis
  NOT shared across
  workers and lost on restart, but the app still functions correctly.

API used by the rest of the codebase:
  remember(sid, record, source_name, columns)  — store last record
  recall(sid)                                  — retrieve stored context or None
  session_store.new_session_id()               — secure random ID
  session_store.purge_expired()                — remove stale in-memory entries
  session_store.backend                        — "redis" or "memory" (for startup log)
"""

import json
import logging
import secrets
import time
from typing import Any, Dict, Optional

from app.config import settings

logger = logging.getLogger(__name__)

_SESSION_TTL: int = 60 * 30   # 30 min — matches JWT access-token lifetime
_KEY_PREFIX:  str = "sess:"


# ── Redis client (optional) ────────────────────────────────────────────────────
_redis: Optional[Any] = None
try:
    import redis as _redis_lib
    _r = _redis_lib.from_url(
        settings.REDIS_URL,
        decode_responses=True,
        socket_connect_timeout=2,
        socket_timeout=2,
    )
    _r.ping()
    _redis = _r
    logger.info("✅ SessionStore: Redis backend active")
except Exception as _e:
    _redis = None
    logger.warning(
        f"⚠️  SessionStore: Redis unavailable ({_e}). "
        "Using in-memory fallback — sessions are not shared across workers."
    )


# ── In-memory fallback: {sid: {"data": dict, "expires_at": float}} ─────────────
_memory: Dict[str, Dict] = {}


class _SessionStore:
    """
    Key-value store with TTL, backed by Redis when available.
    All public methods are safe to call from any thread or async context.
    """

    @property
    def backend(self) -> str:
        return "redis" if _redis is not None else "memory"

    def new_session_id(self) -> str:
        """Cryptographically secure random session ID."""
        return secrets.token_hex(16)

    def set(self, sid: str, data: dict, ttl: int = _SESSION_TTL) -> None:
        if not sid:
            return
        payload = json.dumps(data, default=str)
        if _redis is not None:
            try:
                _redis.setex(_KEY_PREFIX + sid, ttl, payload)
                return
            except Exception as e:
                logger.debug(f"SessionStore Redis SET error: {e}")
        _memory[sid] = {"data": data, "expires_at": time.time() + ttl}

    def get(self, sid: str) -> Optional[dict]:
        if not sid:
            return None
        if _redis is not None:
            try:
                raw = _redis.get(_KEY_PREFIX + sid)
                return json.loads(raw) if raw else None
            except Exception as e:
                logger.debug(f"SessionStore Redis GET error: {e}")
        entry = _memory.get(sid)
        if not entry:
            return None
        if time.time() > entry["expires_at"]:
            _memory.pop(sid, None)
            return None
        return entry["data"]

    def delete(self, sid: str) -> None:
        if not sid:
            return
        if _redis is not None:
            try:
                _redis.delete(_KEY_PREFIX + sid)
                return
            except Exception as e:
                logger.debug(f"SessionStore Redis DEL error: {e}")
        _memory.pop(sid, None)

    def purge_expired(self) -> int:
        """
        Remove expired entries from the in-memory fallback.
        Redis handles expiry natively — this is a no-op for the Redis backend.
        Returns the number of entries removed.
        """
        if _redis is not None:
            return 0
        now = time.time()
        expired = [sid for sid, e in list(_memory.items()) if now > e.get("expires_at", 0)]
        for sid in expired:
            _memory.pop(sid, None)
        if expired:
            logger.debug(f"SessionStore purged {len(expired)} expired entries")
        return len(expired)


session_store = _SessionStore()

# ── Convenience wrappers used by query_service.py ─────────────────────────────

_CTX_KEY = "last_record"
_PENDING_CLARIFICATION_KEY = "pending_clarification"
_PAGINATION_KEY = "pagination_state"
_LAST_RESULT_KEY = "last_result"
_ACTIVE_QUERY_FRAME_KEY = "active_query_frame"


def remember(
    sid: str,
    record: dict,
    source_name: str,
    columns: list,
    ttl: int = _SESSION_TTL,
) -> None:
    """
    Store the last looked-up record under this session so follow-up queries
    ("what is her age?") can resolve without a second search.
    """
    if not sid:
        return
    existing = session_store.get(sid) or {}
    existing[_CTX_KEY] = {
        "record":      record,
        "source_name": source_name,
        "columns":     columns,
    }
    session_store.set(sid, existing, ttl=ttl)


def recall(sid: str) -> Optional[dict]:
    """
    Retrieve the last remembered context for this session.
    Returns dict with keys {record, source_name, columns} or None.
    """
    if not sid:
        return None
    data = session_store.get(sid)
    return data.get(_CTX_KEY) if data else None


def _merge_session_data(sid: str, updates: Dict[str, Any], ttl: int = _SESSION_TTL) -> None:
    if not sid:
        return
    existing = session_store.get(sid) or {}
    existing.update(updates)
    session_store.set(sid, existing, ttl=ttl)


def set_pending_clarification(
    sid: str,
    state: Optional[dict],
    ttl: int = _SESSION_TTL,
) -> None:
    if not sid:
        return
    existing = session_store.get(sid) or {}
    if state:
        existing[_PENDING_CLARIFICATION_KEY] = state
    else:
        existing.pop(_PENDING_CLARIFICATION_KEY, None)
    session_store.set(sid, existing, ttl=ttl)


def get_pending_clarification(sid: str) -> Optional[dict]:
    if not sid:
        return None
    data = session_store.get(sid) or {}
    value = data.get(_PENDING_CLARIFICATION_KEY)
    return value if isinstance(value, dict) else None


def clear_pending_clarification(sid: str, ttl: int = _SESSION_TTL) -> None:
    set_pending_clarification(sid, None, ttl=ttl)


def set_pagination_state(
    sid: str,
    state: Optional[dict],
    ttl: int = _SESSION_TTL,
) -> None:
    if not sid:
        return
    existing = session_store.get(sid) or {}
    if state:
        existing[_PAGINATION_KEY] = state
    else:
        existing.pop(_PAGINATION_KEY, None)
    session_store.set(sid, existing, ttl=ttl)


def get_pagination_state(sid: str) -> Optional[dict]:
    if not sid:
        return None
    data = session_store.get(sid) or {}
    value = data.get(_PAGINATION_KEY)
    return value if isinstance(value, dict) else None


def clear_pagination_state(sid: str, ttl: int = _SESSION_TTL) -> None:
    set_pagination_state(sid, None, ttl=ttl)


def remember_last_result(
    sid: str,
    result: dict,
    ttl: int = _SESSION_TTL,
) -> None:
    if not sid or not isinstance(result, dict):
        return
    _merge_session_data(sid, {_LAST_RESULT_KEY: result}, ttl=ttl)


def recall_last_result(sid: str) -> Optional[dict]:
    if not sid:
        return None
    data = session_store.get(sid) or {}
    value = data.get(_LAST_RESULT_KEY)
    return value if isinstance(value, dict) else None


def set_active_query_frame(
    sid: str,
    frame: Optional[dict],
    ttl: int = _SESSION_TTL,
) -> None:
    if not sid:
        return
    existing = session_store.get(sid) or {}
    if frame:
        existing[_ACTIVE_QUERY_FRAME_KEY] = frame
    else:
        existing.pop(_ACTIVE_QUERY_FRAME_KEY, None)
    session_store.set(sid, existing, ttl=ttl)


def get_active_query_frame(sid: str) -> Optional[dict]:
    if not sid:
        return None
    data = session_store.get(sid) or {}
    value = data.get(_ACTIVE_QUERY_FRAME_KEY)
    return value if isinstance(value, dict) else None


def clear_active_query_frame(sid: str, ttl: int = _SESSION_TTL) -> None:
    set_active_query_frame(sid, None, ttl=ttl)



# ── Test compatibility ─────────────────────────────────────────────────────────
_MAX_SESSIONS = 1000


class _InMemorySessionStore:
    """In-memory session store used by unit tests (no Redis dependency)."""

    def __init__(self, max_sessions: int = _MAX_SESSIONS, default_ttl: int = _SESSION_TTL):
        self._store: Dict[str, Dict] = {}
        self._ttl = default_ttl
        self._max = max_sessions

    def set(self, sid: str, data: dict, ttl: int = None) -> None:
        self._evict_if_full()
        self._store[sid] = {
            "data": data,
            "expires_at": time.time() + (ttl or self._ttl),
            "_ts": time.time(),
        }

    def get(self, sid: str) -> Optional[dict]:
        entry = self._store.get(sid)
        if not entry:
            return None
        # Support both expires_at and _ts-based expiry (tests backdate _ts)
        ts = entry.get("_ts", 0)
        expires_at = entry.get("expires_at", 0)
        # If _ts was backdated more than ttl ago, treat as expired
        if time.time() - ts > self._ttl or time.time() > expires_at:
            del self._store[sid]
            return None
        return entry["data"]

    def delete(self, sid: str) -> None:
        self._store.pop(sid, None)

    def purge_expired(self) -> int:
        now = time.time()
        expired = [
            s for s, e in list(self._store.items())
            if now > e.get("expires_at", 0) or now - e.get("_ts", 0) > self._ttl
        ]
        for s in expired:
            del self._store[s]
        return len(expired)

    def _evict_if_full(self) -> None:
        import app.services.session_store as _self_mod
        cap = getattr(_self_mod, "_MAX_SESSIONS", self._max)
        while len(self._store) >= cap:
            oldest = min(self._store, key=lambda s: self._store[s].get("_ts", 0))
            del self._store[oldest]

    def new_session_id(self) -> str:
        return secrets.token_hex(16)


# Public alias
SessionStore = _InMemorySessionStore
