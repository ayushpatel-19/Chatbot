"""
rate_limit.py — Redis-backed Per-IP Rate Limiting Middleware
=============================================================

PROBLEM WITH PREVIOUS VERSION:
  The old RateLimitMiddleware stored its sliding window in a Python dict
  inside the process. With uvicorn --workers 4 (the default in Dockerfile),
  each of the 4 worker processes had its own independent counter.
  Effective limit: 30 × 4 = 120 req/min — trivially DoSable.

THIS VERSION:
  - Uses Redis for the sliding window when Redis is available.
    All workers share one counter → limit is truly enforced.
  - Falls back silently to in-memory if Redis is unreachable.
    This means the system keeps running even without Redis — it just
    loses cross-worker rate enforcement, which is better than crashing.

SLIDING WINDOW ALGORITHM:
  Uses Redis sorted sets (ZRANGEBYSCORE / ZADD / ZREMRANGEBYSCORE).
  Each member is a UUID + timestamp. Score is the Unix timestamp.
  Atomic via MULTI/EXEC pipeline — no race conditions.

INSTALL:
  pip install redis
  Already in requirements.txt.
"""

import time
import threading
import uuid
from collections import defaultdict, deque
from typing import Deque, Optional

from fastapi import Request
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse

from app.config import settings

import logging
logger = logging.getLogger(__name__)

# ── Try to connect Redis ───────────────────────────────────────────────────────
_redis_client = None

try:
    import redis as _redis_lib
    _redis_client = _redis_lib.from_url(
        settings.REDIS_URL,
        decode_responses=True,
        socket_connect_timeout=2,
        socket_timeout=2,
    )
    _redis_client.ping()
    logger.info(f"✅ RateLimiter: Redis backend active ({settings.REDIS_URL})")
except Exception as _e:
    _redis_client = None
    logger.warning(
        f"⚠️  RateLimiter: Redis unavailable ({_e}). "
        "Falling back to in-memory (single-worker safe only)."
    )


# ── Redis sliding-window implementation ───────────────────────────────────────

def _redis_is_allowed(client, ip: str, limit: int, window: float) -> tuple[bool, int]:
    """
    Sliding window check via Redis sorted set.
    Returns (allowed: bool, retry_after_seconds: int)
    """
    key = f"ratelimit:{ip}"
    now = time.time()
    cutoff = now - window

    pipe = client.pipeline()
    # Remove expired entries
    pipe.zremrangebyscore(key, "-inf", cutoff)
    # Count remaining in window
    pipe.zcard(key)
    # Add this request
    pipe.zadd(key, {str(uuid.uuid4()): now})
    # Set TTL so keys auto-expire
    pipe.expire(key, int(window) + 1)
    results = pipe.execute()

    count_after_prune = results[1]   # count BEFORE adding current request

    if count_after_prune >= limit:
        # Find oldest entry to compute retry_after
        oldest = client.zrange(key, 0, 0, withscores=True)
        retry_after = int(window - (now - oldest[0][1])) + 1 if oldest else int(window)
        return False, retry_after

    return True, 0


# ── In-memory fallback ─────────────────────────────────────────────────────────

class _InMemoryStore:
    def __init__(self):
        self._windows: dict[str, Deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def is_allowed(self, ip: str, limit: int, window: float) -> tuple[bool, int]:
        now = time.time()
        with self._lock:
            dq = self._windows[ip]
            while dq and now - dq[0] > window:
                dq.popleft()
            if len(dq) >= limit:
                retry_after = int(window - (now - dq[0])) + 1
                return False, retry_after
            dq.append(now)
            return True, 0


_in_memory = _InMemoryStore()


# ── Middleware ─────────────────────────────────────────────────────────────────

class RateLimitMiddleware(BaseHTTPMiddleware):
    """
    Sliding-window rate limiter, per client IP.

    Limit:  settings.RATE_LIMIT_PER_MINUTE requests per 60 seconds.
    Backend: Redis (multi-worker safe) with in-memory fallback.
    Exempt:  /health, /docs, /openapi.json
    Returns: HTTP 429 with Retry-After header when limit exceeded.
    """

    _EXEMPT = {"/", "/health", "/docs", "/openapi.json", "/redoc"}

    def __init__(self, app, limit: Optional[int] = None):
        super().__init__(app)
        self._limit  = limit or settings.RATE_LIMIT_PER_MINUTE
        self._window = 60.0

    async def dispatch(self, request: Request, call_next):
        if request.url.path in self._EXEMPT:
            return await call_next(request)

        client_ip = self._get_ip(request)

        # ── Choose backend ─────────────────────────────────────────────────────
        allowed = True
        retry_after = 0

        if _redis_client is not None:
            try:
                allowed, retry_after = _redis_is_allowed(
                    _redis_client, client_ip, self._limit, self._window
                )
            except Exception as e:
                logger.warning(f"Redis rate-limit error, falling back: {e}")
                allowed, retry_after = _in_memory.is_allowed(
                    client_ip, self._limit, self._window
                )
        else:
            allowed, retry_after = _in_memory.is_allowed(
                client_ip, self._limit, self._window
            )

        if not allowed:
            return JSONResponse(
                status_code=429,
                content={
                    "error":       "Rate limit exceeded",
                    "retry_after": retry_after,
                    "limit":       self._limit,
                    "window":      "60s",
                },
                headers={"Retry-After": str(retry_after)},
            )

        response = await call_next(request)
        response.headers["X-RateLimit-Limit"] = str(self._limit)
        return response

    @staticmethod
    def _get_ip(request: Request) -> str:
        """
        Return the real client IP.

        X-Forwarded-For is trivially spoofable by any client — a direct
        connection can set that header to anything. We only trust it when
        the *actual* TCP connection comes from a known, trusted proxy
        (e.g. nginx, a cloud load balancer).

        Configure trusted proxies via TRUSTED_PROXY_IPS in .env:
            TRUSTED_PROXY_IPS=10.0.0.1,10.0.0.2

        If TRUSTED_PROXY_IPS is empty (default), we always use the direct
        connection IP — correct and safe for single-server deployments.
        """
        direct_ip = request.client.host if request.client else "unknown"

        trusted_proxies = {
            ip.strip()
            for ip in settings.TRUSTED_PROXY_IPS.split(",")
            if ip.strip()
        }

        if trusted_proxies and direct_ip in trusted_proxies:
            forwarded = request.headers.get("X-Forwarded-For")
            if forwarded:
                # Rightmost IP added by the trusted proxy is the real client
                # (leftmost can still be spoofed by the client itself)
                ips = [ip.strip() for ip in forwarded.split(",")]
                return ips[-1] if ips else direct_ip

        return direct_ip
