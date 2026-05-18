"""
main.py — Application Entry Point
====================================

CHANGES FROM PREVIOUS VERSION:
  [1] Health check now returns HTTP 503 (not 200) when LLM or DB is down.
      Previous: always returned 200 even when completely broken — load
      balancers and Kubernetes marked a dead container as healthy.
      Fix: 503 when any critical component is degraded.

  [2] Background task: purge expired sessions every 15 minutes.
      Prevents unbounded memory growth on the in-memory session fallback.

  [3] Startup logs report which backend (Redis/memory) session store
      and rate limiter are using — makes ops visibility instant.

  [4] All other structure preserved from previous version.
"""

from contextlib import asynccontextmanager
import asyncio
import logging
from typing import Optional

from fastapi import FastAPI, Query, WebSocket, WebSocketDisconnect, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.config import settings
from app.metrics import PROMETHEUS_AVAILABLE, CONTENT_TYPE_LATEST, generate_latest
from app.models.database import init_db
from app.routers import ingestion, query, analytics, alerts, sources, settings as settings_router
from app.auth import auth_router
from app.middleware.rate_limit import RateLimitMiddleware
from prometheus_fastapi_instrumentator import Instrumentator

# ── OpenTelemetry ───────────────────────────────────────────────────────────────
# Installed in requirements.txt but previously un-wired (RISK 5).
# Instruments FastAPI automatically: request durations, error rates, span tracing.
# Set OTLP_ENDPOINT in .env to ship traces to Jaeger/Grafana Tempo/Honeycomb etc.
# Falls back to a no-op exporter if the endpoint is not configured (zero overhead).
try:
    from opentelemetry import trace
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor
    from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
    from opentelemetry.sdk.resources import Resource, SERVICE_NAME

    _OTEL_ENDPOINT = getattr(settings, "OTLP_ENDPOINT", "") or ""
    _OTEL_ENDPOINT = "" if _OTEL_ENDPOINT.lower() in ("none", "false", "off", "disable", "disabled") else _OTEL_ENDPOINT

    if _OTEL_ENDPOINT:
        from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
        _exporter = OTLPSpanExporter(endpoint=_OTEL_ENDPOINT)
    else:
        from opentelemetry.sdk.trace.export import SpanExporter, SpanExportResult
        class _NoOpExporter(SpanExporter):
            def export(self, spans): return SpanExportResult.SUCCESS
            def shutdown(self): pass
        _exporter = _NoOpExporter()  # silent fallback — no console spam

    _resource = Resource(attributes={SERVICE_NAME: getattr(settings, "APP_NAME", "ai-engine")})
    _provider = TracerProvider(resource=_resource)
    _provider.add_span_processor(BatchSpanProcessor(_exporter))
    trace.set_tracer_provider(_provider)
    _OTEL_OK = True
except Exception as _otel_err:
    _OTEL_OK = False
    logging.getLogger(__name__).warning("OpenTelemetry setup failed: %s", _otel_err)


# ── Logging ────────────────────────────────────────────────────────────────────
logging.basicConfig(
    level   = getattr(logging, settings.LOG_LEVEL.upper(), logging.INFO),
    format  = "%(asctime)s %(levelname)-8s %(name)s — %(message)s",
    datefmt = "%Y-%m-%dT%H:%M:%S",
)
logging.getLogger("audit").setLevel(logging.INFO)  # audit always at INFO

logger = logging.getLogger(__name__)

# ── Audit middleware (optional import — won't crash if file is missing) ────────
try:
    from app.middleware.audit_log import AuditLogMiddleware
    _AUDIT_AVAILABLE = True
except ImportError:
    _AUDIT_AVAILABLE = False
    logger.warning("AuditLogMiddleware not found — audit logging disabled")


def _check_chroma_integrity() -> None:
    """
    Warn loudly if ChromaDB looks empty while the database has active sources.

    This is the symptom of a container restart without a persistent volume:
      - The DB (PostgreSQL/SQLite) persists because it's external / volume-mounted
      - The ChromaDB directory (/app/chroma_db) was inside the container → wiped
      - Queries return no results or wrong results, with no obvious error

    Fix: ensure docker-compose.yml mounts a named volume for CHROMA_PERSIST_DIR.
    The docker-compose.yml in this repo already does this — this check is a
    safety net for deployments that override or forget the volume.
    """
    import os
    from app.models.database import SessionLocal, DataSource

    chroma_dir = settings.CHROMA_PERSIST_DIR
    chroma_has_data = (
        os.path.isdir(chroma_dir)
        and any(
            f.endswith((".bin", ".pkl", ".parquet", "chroma.sqlite3"))
            for _, _, files in os.walk(chroma_dir)
            for f in files
        )
    )

    db = SessionLocal()
    try:
        active_sources = db.query(DataSource).filter(DataSource.is_active).count()
    except Exception:
        active_sources = 0
    finally:
        db.close()

    if active_sources > 0 and not chroma_has_data:
        logger.warning(
            "\n"
            "╔══════════════════════════════════════════════════════════════════╗\n"
            "║  ⚠️  DATA LOSS DETECTED: ChromaDB directory appears empty        ║\n"
            f"║     Path:    {chroma_dir:<50} ║\n"
            f"║     Sources: {active_sources} active source(s) in DB but no vector data found  ║\n"
            "║                                                                  ║\n"
            "║  Likely cause: container restarted without a persistent volume.  ║\n"
            "║  Impact:       semantic search will return no results.           ║\n"
            "║  Fix:          re-ingest your data sources, then ensure          ║\n"
            "║                CHROMA_PERSIST_DIR is on a mounted volume.        ║\n"
            "╚══════════════════════════════════════════════════════════════════╝"
        )
    elif active_sources > 0:
        logger.info(f"✅ ChromaDB integrity OK ({active_sources} source(s) have vector data)")


# ── Background tasks ───────────────────────────────────────────────────────────

async def _session_purge_loop():
    """Purge expired sessions from in-memory store every 15 minutes."""
    from app.services.session_store import session_store
    while True:
        await asyncio.sleep(900)
        try:
            purged = session_store.purge_expired()
            if purged:
                logger.debug(f"Session purge: removed {purged} expired sessions")
        except Exception as e:
            logger.warning(f"Session purge error: {e}")


# ── Lifespan ───────────────────────────────────────────────────────────────────

async def _query_archival_loop():
    """Delete query history records older than 90 days, runs nightly."""
    from datetime import datetime, timezone, timedelta
    from app.models.database import SessionLocal, Query as QueryModel
    _log = logging.getLogger(__name__)
    while True:
        await asyncio.sleep(86_400)   # run once every 24 hours
        try:
            cutoff = datetime.now(timezone.utc) - timedelta(days=90)
            db = SessionLocal()
            try:
                deleted = (
                    db.query(QueryModel)
                    .filter(QueryModel.created_at < cutoff)
                    .delete(synchronize_session=False)
                )
                db.commit()
                if deleted:
                    _log.info("Nightly archival: deleted %d query records older than 90 days", deleted)
            finally:
                db.close()
        except Exception as _ae:
            logging.getLogger(__name__).warning("Query archival error: %s", _ae)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # ── Startup ───────────────────────────────────────────────────────────────
    init_db()
    logger.info("✅ Database initialised")


    _check_chroma_integrity()


    from app.services.session_store import session_store
    from app.middleware.rate_limit import _redis_client as rl_redis
    logger.info(
        f"🚀 {settings.APP_NAME} {settings.VERSION} starting\n"
        f"   LLM         → {settings.OLLAMA_HOST} ({settings.OLLAMA_MODEL})\n"
        f"   DB          → {'SQLite (dev)' if settings.DATABASE_URL.startswith('sqlite') else '[redacted]'}\n"
        f"   Sessions    → {session_store.backend}\n"
        f"   Rate limit  → {'redis' if rl_redis else 'in-memory'}\n"
        f"   Audit log   → {'enabled' if (settings.AUDIT_LOG_ENABLED and _AUDIT_AVAILABLE) else 'disabled'}\n"
        f"   CORS        → {settings.cors_origins_list}\n"
        f"   Log level   → {settings.LOG_LEVEL}"
    )

    from app.services.llm_service import llm_service
    from app.services.monitoring_service import monitoring_service
    # Only warmup on the first worker to avoid N simultaneous calls at startup.
    # Uvicorn forks workers: PID 1 is the parent supervisor; worker PIDs are > 1.
    # We use an env flag so exactly one worker claims the warmup slot.
    import os
    _warmup_done = os.environ.get("_LLM_WARMUP_DONE", "0")
    if _warmup_done != "1":
        os.environ["_LLM_WARMUP_DONE"] = "1"
        # BLOCKING warmup — await directly instead of create_task().
        # The old create_task() let the server start serving immediately while
        # the 32B Ollama model was still loading (60-120s on CPU). Every query
        # during that window got a 25s timeout → None → legacy fallback.
        # Blocking here is intentional: better to delay "System ready" by
        # 60-120s than to serve 100% failing LLM calls for that window.
        # Groq warmup is fast (<10s); Ollama warmup is slow but only runs once.
        await llm_service.warmup()

    # #95 — Store task handles so crashes are detectable and loops can be
    # cancelled on shutdown. Discarding the handle means a crash is invisible.
    _bg_tasks = []
    _t1 = asyncio.create_task(_session_purge_loop(), name="session_purge")
    _t2 = asyncio.create_task(_query_archival_loop(), name="query_archival")
    _t3 = monitoring_service.start_periodic_checks()
    _bg_tasks.extend([_t1, _t2, _t3])

    def _bg_task_done(task: asyncio.Task):
        if not task.cancelled():
            exc = task.exception()
            if exc:
                logger.error("Background task %r crashed: %s", task.get_name(), exc)

    for task in _bg_tasks:
        task.add_done_callback(_bg_task_done)

    logger.info("🎉 System ready")

    yield  # ── Serving ───────────────────────────────────────────────────────

    # ── Shutdown ──────────────────────────────────────────────────────────────
    logger.info("👋 Shutting down cleanly")
    try:
        await monitoring_service.shutdown()
    except Exception as exc:
        logger.warning("Monitoring shutdown error: %s", exc)

    for task in _bg_tasks:
        if not task.done():
            task.cancel()
    if _bg_tasks:
        await asyncio.gather(*_bg_tasks, return_exceptions=True)


# ── App ────────────────────────────────────────────────────────────────────────

app = FastAPI(
    title=settings.APP_NAME,
    version=settings.VERSION,
    description="LLM-Driven Multi-Domain Data Intelligence",
    lifespan=lifespan,
    # #91 — hide API docs in production so endpoints are not publicly enumerable
    docs_url="/docs"    if getattr(settings, "DEBUG", False) else None,
    redoc_url="/redoc"  if getattr(settings, "DEBUG", False) else None,
    openapi_url="/openapi.json" if getattr(settings, "DEBUG", False) else None,
)
Instrumentator().instrument(app).expose(app)
# ── Wire OpenTelemetry ─────────────────────────────────────────────────────────
if _OTEL_OK:
    FastAPIInstrumentor.instrument_app(app)
    logging.getLogger(__name__).info(
        "✅ OpenTelemetry wired — endpoint: %s",
        _OTEL_ENDPOINT or "console (dev)"
    )


# ── Middleware (outermost runs first on request) ───────────────────────────────
# Order: AuditLog → RateLimit → CORS → router
# AuditLog wraps everything so it captures the final response status code.
if settings.AUDIT_LOG_ENABLED and _AUDIT_AVAILABLE:
    app.add_middleware(
        AuditLogMiddleware,
        trusted_proxy_ips=settings.TRUSTED_PROXY_IPS,
    )

app.add_middleware(RateLimitMiddleware)

# #39 — CORS: allow_credentials=True is only safe when origins are explicitly
# named non-wildcard URLs. Sending credentials to "*" or bare localhost in a
# shared/staging environment enables CSRF and token theft.
_cors_origins = settings.cors_origins_list
_unsafe_origins = {"*", "http://localhost", "http://127.0.0.1"}
_allow_credentials = bool(_cors_origins) and not any(
    o in _unsafe_origins for o in _cors_origins
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=_allow_credentials,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-Requested-With"],
)

# ── Routers ────────────────────────────────────────────────────────────────────
app.include_router(auth_router,      prefix="/api")
app.include_router(ingestion.router, prefix="/api")
app.include_router(query.router,     prefix="/api")
app.include_router(analytics.router, prefix="/api")
app.include_router(alerts.router,    prefix="/api")
app.include_router(sources.router,         prefix="/api")
app.include_router(settings_router.router, prefix="/api")


def _authenticate_websocket_token(token: Optional[str]) -> Optional[str]:
    if not token:
        return None

    from jose import JWTError, jwt
    from app.models.database import SessionLocal, User

    try:
        payload = jwt.decode(token, settings.SECRET_KEY, algorithms=[settings.ALGORITHM])
        username = payload.get("sub")
        if not username:
            return None
    except JWTError:
        return None

    db = SessionLocal()
    try:
        user = db.query(User).filter(User.username == username, User.is_active).first()
        return user.username if user else None
    finally:
        db.close()


@app.websocket("/ws/alerts")
async def alerts_websocket(websocket: WebSocket, token: Optional[str] = Query(default=None)):
    username = _authenticate_websocket_token(token)
    if not username:
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return

    from app.services.sync_service import sync_service

    await sync_service.connection_manager.connect(websocket, source_id="alerts")
    logger.info("Alerts websocket connected for user %s", username)

    try:
        while True:
            data = await websocket.receive_json()
            if data.get("type") == "ping":
                await websocket.send_json({"type": "pong"})
    except WebSocketDisconnect:
        sync_service.connection_manager.disconnect(websocket)
    except Exception as exc:
        logger.error("Alerts websocket error for user %s: %s", username, exc)
        sync_service.connection_manager.disconnect(websocket)


# ── #93 Global exception handler — never leak stack traces to clients ──────────
@app.exception_handler(Exception)
async def _global_exception_handler(request, exc):
    import traceback
    logger.error(
        "Unhandled exception on %s %s\n%s",
        request.method, request.url.path,
        traceback.format_exc(),
    )
    return JSONResponse(
        status_code=500,
        content={"detail": "Internal server error"},
    )


# ── Root ───────────────────────────────────────────────────────────────────────

@app.get("/")
async def root():
    return {
        "name":    settings.APP_NAME,
        "version": settings.VERSION,
        "status":  "operational",
    }


# ── Health ─────────────────────────────────────────────────────────────────────

@app.get("/health")
async def health():
    """
    Lightweight health check — does NOT call the LLM API.

    Calling the LLM on every health poll (every 5s from Docker/k8s) burns
    Groq token quota and triggers 429 rate limits before any user query runs.
    Instead: use the circuit breaker state to report LLM health, and do a
    cheap DB ping for the database component.

    HTTP 200 → all components healthy     (route traffic)
    HTTP 503 → one or more degraded       (remove from pool / alert)
    """
    from app.services.llm_service import llm_service
    from app.models.database import SessionLocal
    from sqlalchemy import text

    # LLM health = circuit is closed or half-open (not open).
    # A rate-limited LLM is still "healthy" — it will recover.
    circuit  = llm_service.circuit_status()
    failures = llm_service.circuit_failure_count()
    llm_ok   = circuit in ("closed", "half_open", "unknown")

    db_ok = False
    try:
        db = SessionLocal()
        db.execute(text("SELECT 1"))
        db.close()
        db_ok = True
    except Exception:
        pass

    components = {
        "llm":              "ok" if llm_ok else "degraded",
        "db":               "ok" if db_ok  else "degraded",
        "circuit_state":    circuit,
        "circuit_failures": failures,
    }
    all_ok = llm_ok and db_ok
    status_code = 200 if all_ok else 503

    return JSONResponse(
        status_code=status_code,
        content={
            "status":     "ok" if all_ok else "degraded",
            "components": components,
        },
    )

if PROMETHEUS_AVAILABLE:
    from fastapi.responses import Response

    @app.get("/metrics", include_in_schema=False)
    async def metrics():
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
