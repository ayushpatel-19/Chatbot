"""
middleware/audit_log.py — Request Audit Logging
=================================================

Writes one structured JSON line to the "audit" logger per API request:
  {"ts":"2025-01-15T02:30:00Z","method":"POST","path":"/api/query/ask",
   "user":"alice","status":200,"ms":342,"ip":"10.0.0.5"}

This creates an audit trail for:
  - "Who queried the salary data at 2am?"
  - "Which user triggered this error?"
  - "What is the p95 response time of /api/query/ask?"

EXCLUDED paths: /health, /docs, /redoc, /openapi.json, /metrics
  (too noisy, carry no user-data interest)

To write audit logs to a separate file, add a FileHandler to the "audit"
logger in your logging configuration. The logs go to stdout by default.

USAGE (main.py):
  from app.middleware.audit_log import AuditLogMiddleware
  app.add_middleware(AuditLogMiddleware, trusted_proxy_ips=settings.TRUSTED_PROXY_IPS)
"""

import json
import logging
import time
from datetime import datetime, timezone
from typing import Optional

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

logger = logging.getLogger("audit")

_SKIP = ("/health", "/docs", "/redoc", "/openapi.json", "/favicon.ico", "/metrics")
_SENSITIVE_PARAMS = {"token", "key", "secret", "password", "api_key"}


def _get_ip(request: Request, trusted: set) -> str:
    direct = request.client.host if request.client else "unknown"
    if direct in trusted:
        xff = request.headers.get("x-forwarded-for", "")
        if xff:
            return xff.split(",")[0].strip()
    return direct


def _get_user(request: Request) -> Optional[str]:
    """
    #42 — Extract username from the request WITHOUT performing unverified
    JWT base64 decoding. An attacker could craft a token with a fake "sub"
    field; the old approach would record the fake name in the audit log while
    the real auth still passed, making the audit trail unreliable.

    Strategy (in priority order):
      1. request.state.user — set by require_user() after verified JWT decode.
         This is the only source that has actually been signature-verified.
      2. If request.state.user is absent (unauthenticated request), return None.
         We do NOT attempt our own decode — the audit log records "anonymous"
         for unauthenticated calls, which is correct.
    """
    try:
        # Path 1: auth middleware already decoded and verified the token
        user = getattr(request.state, "user", None)
        if user:
            if isinstance(user, str):
                return user
            return getattr(user, "username", None) or str(user)
    except Exception:
        pass
    return None


class AuditLogMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, trusted_proxy_ips: str = ""):
        super().__init__(app)
        self._trusted = {ip.strip() for ip in (trusted_proxy_ips or "").split(",") if ip.strip()}

    async def dispatch(self, request: Request, call_next) -> Response:
        if any(request.url.path.startswith(p) for p in _SKIP):
            return await call_next(request)

        t0       = time.monotonic()
        response = await call_next(request)
        ms       = round((time.monotonic() - t0) * 1000)

        entry = {
            "ts":     datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "method": request.method,
            "path":   request.url.path,
            "user":   _get_user(request) or "anonymous",
            "status": response.status_code,
            "ms":     ms,
            "ip":     _get_ip(request, self._trusted),
        }
        if request.query_params:
            entry["params"] = {
                k: "***" if k.lower() in _SENSITIVE_PARAMS else v
                for k, v in request.query_params.items()
            }

        logger.info(json.dumps(entry))
        response.headers["X-Response-Time-Ms"] = str(ms)
        return response