"""
tests/test_smoke.py — Critical Path Smoke Tests
================================================

Covers the components most likely to break in production:
  1. Circuit breaker state machine
  2. Session store (set / get / expire / purge / remember / recall)
  3. Config CORS origins derivation (debug vs production)
  4. Async pandas thread pool (doesn't block)
  5. Audit log middleware (writes expected JSON)

Run:
    cd backend
    pytest tests/test_smoke.py -v

No live LLM, DB, or Redis needed — all external deps are mocked or skipped.
"""

import asyncio
import json
import time
import threading
import pytest


# ═══════════════════════════════════════════════════════════════════════════════
#  1. CIRCUIT BREAKER
# ═══════════════════════════════════════════════════════════════════════════════

class TestCircuitBreaker:
    def _cb(self, threshold=3, reset=60):
        from app.services.llm_service import CircuitBreaker
        return CircuitBreaker(threshold=threshold, reset_seconds=reset)

    def test_starts_closed(self):
        cb = self._cb()
        assert cb.status == "closed"
        assert cb.allow_request() is True

    def test_opens_after_threshold_failures(self):
        cb = self._cb(threshold=3)
        cb.record_failure(); cb.record_failure()
        assert cb.status == "closed"   # 2 failures — not yet
        cb.record_failure()
        assert cb.status == "open"
        assert cb.allow_request() is False

    def test_success_resets_counter(self):
        cb = self._cb(threshold=3)
        cb.record_failure(); cb.record_failure()
        cb.record_success()            # resets to 0
        cb.record_failure()
        assert cb.status == "closed"   # only 1 failure after reset

    def test_transitions_to_half_open_after_reset(self):
        cb = self._cb(threshold=1, reset=0)
        cb.record_failure()
        assert cb.status == "open"
        time.sleep(0.01)              # reset_seconds=0 → immediate
        assert cb.allow_request() is True
        assert cb.status == "half_open"

    def test_half_open_success_closes_circuit(self):
        cb = self._cb(threshold=1, reset=0)
        cb.record_failure()
        time.sleep(0.01); cb.allow_request()
        cb.record_success()
        assert cb.status == "closed"

    def test_half_open_failure_reopens_circuit(self):
        cb = self._cb(threshold=1, reset=0)
        cb.record_failure()
        time.sleep(0.01); cb.allow_request()
        cb.record_failure()
        assert cb.status == "open"

    def test_thread_safety(self):
        """Multiple threads recording failures must not corrupt state."""
        cb = self._cb(threshold=50)
        errors = []

        def hammer():
            try:
                for _ in range(20):
                    cb.record_failure()
                    cb.allow_request()
            except Exception as e:
                errors.append(e)

        threads = [threading.Thread(target=hammer) for _ in range(5)]
        for t in threads: t.start()
        for t in threads: t.join()
        assert not errors


# ═══════════════════════════════════════════════════════════════════════════════
#  2. SESSION STORE
# ═══════════════════════════════════════════════════════════════════════════════

class TestSessionStore:
    """Forces in-memory backend regardless of Redis availability."""

    def setup_method(self):
        import app.services.session_store as _mod
        self._mod = _mod
        self._orig_redis = _mod._redis
        _mod._redis = None   # force in-memory for tests
        _mod._memory.clear()

    def teardown_method(self):
        self._mod._redis = self._orig_redis
        self._mod._memory.clear()

    def test_set_and_get(self):
        from app.services.session_store import session_store
        session_store.set("s1", {"x": 42})
        assert session_store.get("s1") == {"x": 42}

    def test_missing_key_returns_none(self):
        from app.services.session_store import session_store
        assert session_store.get("nope") is None

    def test_expired_returns_none(self):
        from app.services.session_store import session_store
        session_store.set("exp", {"v": 1}, ttl=1)
        self._mod._memory["exp"]["expires_at"] = time.time() - 1
        assert session_store.get("exp") is None

    def test_purge_removes_expired_only(self):
        from app.services.session_store import session_store
        session_store.set("live", {"v": 1}, ttl=9999)
        session_store.set("dead", {"v": 2}, ttl=1)
        self._mod._memory["dead"]["expires_at"] = time.time() - 1
        removed = session_store.purge_expired()
        assert removed == 1
        assert session_store.get("live") is not None

    def test_new_session_id_unique(self):
        from app.services.session_store import session_store
        ids = {session_store.new_session_id() for _ in range(200)}
        assert len(ids) == 200

    def test_remember_and_recall(self):
        from app.services.session_store import remember, recall
        remember("sid1", {"Name": "Alice", "Age": 30}, "employees", ["Name", "Age"])
        ctx = recall("sid1")
        assert ctx is not None
        assert ctx["record"]["Name"] == "Alice"
        assert ctx["source_name"] == "employees"
        assert "Age" in ctx["columns"]

    def test_recall_unknown_session_is_none(self):
        from app.services.session_store import recall
        assert recall("unknown_xyz") is None

    def test_backend_reports_memory(self):
        from app.services.session_store import session_store
        assert session_store.backend == "memory"


# ═══════════════════════════════════════════════════════════════════════════════
#  3. CONFIG — CORS ORIGINS
# ═══════════════════════════════════════════════════════════════════════════════

class TestCORSOrigins:
    def _settings(self, **kwargs):
        """Create a Settings instance bypassing the startup security guards."""
        from app.config import Settings
        defaults = dict(
            DEBUG=True,
            SECRET_KEY="x" * 32,
            DATABASE_URL="sqlite:///./test.db",
            CORS_ORIGINS="",
        )
        defaults.update(kwargs)
        return Settings(**defaults)

    def test_docker_origin_always_present(self):
        s = self._settings(DEBUG=False, DATABASE_URL="postgresql://u:p@db/ai")
        assert "http://frontend" in s.cors_origins_list

    def test_debug_adds_localhost_3000(self):
        s = self._settings(DEBUG=True)
        assert "http://localhost:3000" in s.cors_origins_list

    def test_production_does_not_add_localhost_3000_by_default(self):
        s = self._settings(DEBUG=False, DATABASE_URL="postgresql://u:p@db/ai", CORS_ORIGINS="")
        assert "http://localhost:3000" not in s.cors_origins_list

    def test_explicit_origins_included(self):
        s = self._settings(
            DEBUG=False,
            DATABASE_URL="postgresql://u:p@db/ai",
            CORS_ORIGINS="https://app.example.com,https://admin.example.com"
        )
        assert "https://app.example.com" in s.cors_origins_list
        assert "https://admin.example.com" in s.cors_origins_list

    def test_no_duplicate_origins(self):
        s = self._settings(DEBUG=True, CORS_ORIGINS="http://localhost:3000")
        origins = s.cors_origins_list
        assert origins.count("http://localhost:3000") == 1


# ═══════════════════════════════════════════════════════════════════════════════
#  4. ASYNC PANDAS THREAD POOL
# ═══════════════════════════════════════════════════════════════════════════════

class TestAsyncPandas:
    def test_run_in_thread_returns_correct_result(self):
        from app.utils.async_pandas import run_in_thread
        import pandas as pd

        df = pd.DataFrame({"a": [1, 2, 3], "b": [4, 5, 6]})

        async def go():
            return await run_in_thread(lambda: df["a"].sum())

        result = asyncio.get_event_loop().run_until_complete(go())
        assert result == 6

    def test_run_pandas_raises_on_timeout(self):
        from app.utils.async_pandas import run_pandas

        async def go():
            return await run_pandas(time.sleep, 10, timeout=0.05)

        with pytest.raises(asyncio.TimeoutError):
            asyncio.get_event_loop().run_until_complete(go())

    def test_event_loop_stays_responsive(self):
        """Other coroutines run while pandas works in a thread."""
        from app.utils.async_pandas import run_in_thread

        results = []

        async def fast():
            await asyncio.sleep(0)
            results.append("fast")

        async def slow_pandas():
            await run_in_thread(time.sleep, 0.1)
            results.append("pandas")

        async def go():
            await asyncio.gather(fast(), slow_pandas())

        asyncio.get_event_loop().run_until_complete(go())
        assert results[0] == "fast"   # fast coroutine ran while pandas was sleeping


# ═══════════════════════════════════════════════════════════════════════════════
#  5. AUDIT LOG MIDDLEWARE
# ═══════════════════════════════════════════════════════════════════════════════

class TestAuditLog:
    def test_log_entry_is_valid_json(self, caplog):
        import logging
        from app.middleware.audit_log import AuditLogMiddleware
        from starlette.testclient import TestClient
        from starlette.applications import Starlette
        from starlette.routing import Route
        from starlette.responses import JSONResponse

        async def homepage(request):
            return JSONResponse({"ok": True})

        app = Starlette(routes=[Route("/api/test", homepage)])
        app.add_middleware(AuditLogMiddleware)

        with caplog.at_level(logging.INFO, logger="audit"):
            with TestClient(app) as client:
                client.get("/api/test")

        audit_lines = [r for r in caplog.records if r.name == "audit"]
        assert audit_lines, "Expected at least one audit log line"
        entry = json.loads(audit_lines[-1].message)
        assert entry["method"] == "GET"
        assert entry["path"] == "/api/test"
        assert entry["status"] == 200
        assert "ms" in entry
        assert "ts" in entry

    def test_health_path_is_excluded(self, caplog):
        import logging
        from app.middleware.audit_log import AuditLogMiddleware
        from starlette.testclient import TestClient
        from starlette.applications import Starlette
        from starlette.routing import Route
        from starlette.responses import JSONResponse

        async def health(request):
            return JSONResponse({"ok": True})

        app = Starlette(routes=[Route("/health", health)])
        app.add_middleware(AuditLogMiddleware)

        with caplog.at_level(logging.INFO, logger="audit"):
            with TestClient(app) as client:
                client.get("/health")

        audit_lines = [r for r in caplog.records if r.name == "audit"]
        assert not audit_lines, "/health should not be audited"