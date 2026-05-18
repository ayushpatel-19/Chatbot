"""
config.py — Secure Production Settings
========================================

All configurable values live in .env — this file defines types, defaults,
and validation only. Change behaviour by editing .env; no code changes needed.

Key settings:
  OLLAMA_MODEL   — the Ollama model to pull and run (e.g. qwen2.5:7b, llama3.2:3b)
  GROQ_MODEL     — the Groq model to use (e.g. llama-3.3-70b-versatile)
  LLM_CTX_WINDOW — context window in tokens (default 16 384)
  LLM_TIMEOUT    — seconds before giving up on a generate() call (default 120)
  LLM_CODE_TIMEOUT — budget for pandas code generation (default 180)

All startup security guards (SECRET_KEY, SQLite-in-production) are preserved.
"""

 
from pydantic_settings import BaseSettings
import os
import sys
 
 
class Settings(BaseSettings):
    # ── Application ──────────────────────────────────────────────────────────
    APP_NAME: str = "Universal AI Intelligence Engine"
    VERSION:  str = "2.0.0"
    DEBUG:    bool = False
 
    # ── Database ─────────────────────────────────────────────────────────────
    DATABASE_URL: str = "sqlite:///./ai_engine.db"
 
    # ── Redis ─────────────────────────────────────────────────────────────────
    REDIS_URL: str = "redis://localhost:6379"
 
    # ── Ollama ────────────────────────────────────────────────────────────────
    OLLAMA_HOST:  str = "http://localhost:11434"
    OLLAMA_MODEL: str = "qwen2.5:7b" 
    OLLAMA_NARRATION_MODEL: str = ""
 
    # ── Groq API (optional — overrides Ollama when set) ───────────────────────
    # Get your free key at: console.groq.com — no credit card required
    # Add to .env:  GROQ_API_KEY=gsk_xxxxxxxxxxxx
    # Free tier: 14,400 requests/day, 500-1000 tokens/sec
    GROQ_API_KEY: str = ""
    GROQ_MODEL:   str = "llama-3.3-70b-versatile"
    # ── LLM Tuning ────────────────────────────────────────────────────────────
    # These are read by llm_service.py so they can be overridden via .env
    # without touching code.
    LLM_CTX_WINDOW:    int = 16_384   # context window for schema + query
    LLM_TIMEOUT:       int = 30       # 30s on GPU (was 120s on CPU)
    LLM_CODE_TIMEOUT:  int = 60       # 60s on GPU (was 180s on CPU)
    LLM_MAX_CALLS_PER_REQUEST: int = 2
    LLM_MAX_EXPLANATION_CALLS_PER_REQUEST: int = 1
    # Override in .env:
    # CPU:  LLM_TIMEOUT=120  LLM_CODE_TIMEOUT=180
    # GPU:  LLM_TIMEOUT=30   LLM_CODE_TIMEOUT=60
 
    # Circuit breaker: open after this many consecutive LLM failures
    # FIX 3a: Raised from 8 to 20.
    # With fix 1+2 in place, rate-limit 429s no longer trip the CB at all.
    # So the only things that increment the failure counter are real errors
    # (connection refused, bad auth, malformed response). Those are rare.
    # A threshold of 20 means 20 *actual* errors before the CB opens --
    # much less likely to false-trip during a brief Groq hiccup.
    LLM_CIRCUIT_FAILURE_THRESHOLD: int = 20
    # FIX 3b: Raised from 30s to 60s.
    # If the CB genuinely opens (20 real errors), wait a full minute before
    # probing. 30s was too short -- Groq infra issues rarely resolve in <30s.
    LLM_CIRCUIT_RESET_SECONDS:     int = 60
    GROQ_MAX_CONCURRENT_REQUESTS: int = 4
    # FIX 3c: Raised from 12s to 62s.
    # Groq's rate limit window is 60 seconds. A 12s cooldown means after
    # 12s we retry, hit another 429 (quota still exhausted), reset cooldown
    # again -- infinite bounce. 62s ensures the 60s window has fully reset
    # before we send the next request.
    GROQ_RATE_LIMIT_COOLDOWN_SECONDS: int = 62
 
    # ── Embeddings ────────────────────────────────────────────────────────────
    EMBEDDING_MODEL: str = "sentence-transformers/all-MiniLM-L6-v2"
 
    # ── ChromaDB ──────────────────────────────────────────────────────────────
    CHROMA_PERSIST_DIR: str = "/app/chroma_db"
 
    # ── File upload ───────────────────────────────────────────────────────────
    UPLOAD_DIR:    str = "/app/uploads"
    MAX_FILE_SIZE: int = 104_857_600  # 100 MB
 
    # ── Security ──────────────────────────────────────────────────────────────
    SECRET_KEY:                  str = ""
    ALGORITHM:                   str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 30
 
    # ── Rate limiting ─────────────────────────────────────────────────────────
    RATE_LIMIT_PER_MINUTE: int = 30
    # Comma-separated list of trusted proxy IPs (e.g. your nginx or load balancer).
    # X-Forwarded-For is ONLY trusted when the request arrives from one of these IPs.
    # Leave empty (default) to always use the direct connection IP — safe for
    # single-server deployments where no proxy sits in front.
    # Example: TRUSTED_PROXY_IPS=10.0.0.1,10.0.0.2
    TRUSTED_PROXY_IPS: str = ""
 
    # ── Vectorization ──────────────────────────────────────────────────────────
    # Number of background threads for building ChromaDB vector indexes.
    # Default 4 — increase for machines with more cores or heavy bulk ingestion.
    # Set to 2 for low-memory environments.
    VECTORIZATION_WORKERS: int = 4
    MONITORING_INTERVAL:       int   = 5
    ALERT_THRESHOLD_CRITICAL:  float = 0.9
    ALERT_THRESHOLD_HIGH:      float = 0.7
    ALERT_THRESHOLD_MEDIUM:    float = 0.5
 
    # ── CORS ──────────────────────────────────────────────────────────────────
    # Comma-separated allowed origins. Empty = only Docker-internal traffic.
    # Dev:        CORS_ORIGINS=http://localhost:3000
    # Production: CORS_ORIGINS=https://app.example.com
    CORS_ORIGINS: str = ""
 
    # ── Observability ─────────────────────────────────────────────────────────
    # Set LOG_LEVEL=DEBUG in .env for verbose developer output.
    LOG_LEVEL: str = "INFO"
    # Set AUDIT_LOG_ENABLED=false in .env to disable audit trail (e.g. for tests).
    AUDIT_LOG_ENABLED: bool = True
 
    class Config:
        env_file = ".env"
        extra    = "ignore"
 
    @property
    def cors_origins_list(self) -> list:
        """
        Parse CORS_ORIGINS into a list.
        Always includes Docker-internal origin.
        DEBUG=True also includes common localhost dev ports.
        """
        base = ["http://frontend", "http://localhost", "http://localhost:80"]
        configured = [o.strip().rstrip("/") for o in self.CORS_ORIGINS.split(",") if o.strip()]
        if self.DEBUG:
            base += ["http://localhost:3000", "http://127.0.0.1:3000",
                     "http://localhost:5173", "http://localhost:8080"]
        return list(dict.fromkeys(base + configured))
 
    OTLP_ENDPOINT: str = ""
 
settings = Settings()

# ── STARTUP SECURITY GUARD ────────────────────────────────────────────────────
_INSECURE_DEFAULTS = {
    "",
    "change-this-to-a-secure-random-key",
    "secret",
    "mysecret",
    "your-secret-key",
}
 
if not settings.DEBUG and settings.SECRET_KEY.lower() in _INSECURE_DEFAULTS:
    print(
        "\n"
        "╔══════════════════════════════════════════════════════════╗\n"
        "║  FATAL: SECRET_KEY is not set or is an insecure default. ║\n"
        "║  Set SECRET_KEY in your .env file before starting.       ║\n"
        "║  Example: SECRET_KEY=<output of: openssl rand -hex 32>   ║\n"
        "╚══════════════════════════════════════════════════════════╝\n",
        file=sys.stderr,
    )
    sys.exit(1)
 
if settings.DATABASE_URL.startswith("sqlite") and not settings.DEBUG:
    print(
        "\n"
        "╔══════════════════════════════════════════════════════════════╗\n"
        "║  FATAL: SQLite is not supported in production.               ║\n"
        "║  SQLite has a write-lock — concurrent requests will fail.    ║\n"
        "║  Set DATABASE_URL to a PostgreSQL connection string in .env  ║\n"
        "║  Example: postgresql://user:pass@localhost:5432/ai_engine    ║\n"
        "╚══════════════════════════════════════════════════════════════╝\n",
        file=sys.stderr,
    )
    sys.exit(1)
 
# Ensure required directories exist
os.makedirs(settings.UPLOAD_DIR,        exist_ok=True)
os.makedirs(settings.CHROMA_PERSIST_DIR, exist_ok=True)
 