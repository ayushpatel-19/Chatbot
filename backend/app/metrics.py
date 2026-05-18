import logging
import time

logger = logging.getLogger(__name__)

PROMETHEUS_AVAILABLE = False

try:
    from prometheus_client import Counter, Gauge, Histogram, CONTENT_TYPE_LATEST, generate_latest

    CHATBOT_REQUESTS_TOTAL = Counter(
        "chatbot_requests_total",
        "Total chatbot requests handled by endpoint",
        ["endpoint", "method", "status_code"],
    )
    CHATBOT_REQUEST_DURATION_SECONDS = Histogram(
        "chatbot_request_duration_seconds",
        "Chatbot request latency by endpoint",
        ["endpoint", "method"],
        buckets=[0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10, 20, 30, 60, 120],
    )
    CHATBOT_PROMPT_TOKENS_TOTAL = Counter(
        "chatbot_prompt_tokens_total",
        "Total prompt tokens used by chatbot requests",
        ["endpoint"],
    )
    CHATBOT_COMPLETION_TOKENS_TOTAL = Counter(
        "chatbot_completion_tokens_total",
        "Total completion tokens used by chatbot requests",
        ["endpoint"],
    )
    CHATBOT_TOTAL_TOKENS_TOTAL = Counter(
        "chatbot_total_tokens_total",
        "Total prompt plus completion tokens used by chatbot requests",
        ["endpoint"],
    )
    LLM_CALLS_TOTAL = Counter(
        "llm_calls_total",
        "Total LLM invocations by backend/model/status",
        ["provider", "model", "status"],
    )
    LLM_PROMPT_TOKENS_TOTAL = Counter(
        "llm_prompt_tokens_total",
        "Total prompt tokens consumed by LLM calls",
        ["provider", "model"],
    )
    LLM_COMPLETION_TOKENS_TOTAL = Counter(
        "llm_completion_tokens_total",
        "Total completion tokens consumed by LLM calls",
        ["provider", "model"],
    )
    LLM_TOTAL_TOKENS_TOTAL = Counter(
        "llm_total_tokens_total",
        "Total prompt plus completion tokens consumed by LLM calls",
        ["provider", "model"],
    )
    GROQ_RATE_LIMIT_HITS_TOTAL = Counter(
        "groq_rate_limit_hits_total",
        "Total Groq rate limit hits",
        ["model", "reason"],
    )
    GROQ_COOLDOWN_ACTIVE = Gauge(
        "groq_cooldown_active",
        "Whether Groq cooldown is currently active (1=yes, 0=no)",
    )

    def _groq_cooldown_active() -> float:
        try:
            from app.services.llm_service import llm_service

            cooldown_until = float(getattr(llm_service, "_rate_limited_until", 0.0) or 0.0)
            return 1.0 if cooldown_until > time.time() else 0.0
        except Exception:
            return 0.0

    GROQ_COOLDOWN_ACTIVE.set_function(_groq_cooldown_active)
    PROMETHEUS_AVAILABLE = True

except Exception as exc:
    CONTENT_TYPE_LATEST = "text/plain"
    generate_latest = None
    logger.warning("Prometheus setup failed: %s", exc)


def _label(value: str, fallback: str) -> str:
    cleaned = (value or "").strip()
    return cleaned or fallback


def observe_chatbot_request(endpoint: str, method: str, status_code: str, duration_seconds: float) -> None:
    if not PROMETHEUS_AVAILABLE:
        return

    endpoint = _label(endpoint, "unknown")
    method = _label(method, "UNKNOWN")
    status_code = _label(status_code, "unknown")
    duration_seconds = max(float(duration_seconds or 0.0), 0.0)

    CHATBOT_REQUESTS_TOTAL.labels(
        endpoint=endpoint,
        method=method,
        status_code=status_code,
    ).inc()
    CHATBOT_REQUEST_DURATION_SECONDS.labels(
        endpoint=endpoint,
        method=method,
    ).observe(duration_seconds)


def record_llm_call(provider: str, model: str, status: str) -> None:
    if not PROMETHEUS_AVAILABLE:
        return

    LLM_CALLS_TOTAL.labels(
        provider=_label(provider, "unknown"),
        model=_label(model, "unknown"),
        status=_label(status, "unknown"),
    ).inc()


def record_llm_tokens(provider: str, model: str, prompt_tokens: int, completion_tokens: int) -> None:
    if not PROMETHEUS_AVAILABLE:
        return

    provider = _label(provider, "unknown")
    model = _label(model, "unknown")
    prompt_tokens = max(int(prompt_tokens or 0), 0)
    completion_tokens = max(int(completion_tokens or 0), 0)
    total_tokens = prompt_tokens + completion_tokens

    if prompt_tokens:
        LLM_PROMPT_TOKENS_TOTAL.labels(provider=provider, model=model).inc(prompt_tokens)
    if completion_tokens:
        LLM_COMPLETION_TOKENS_TOTAL.labels(provider=provider, model=model).inc(completion_tokens)
    if total_tokens:
        LLM_TOTAL_TOKENS_TOTAL.labels(provider=provider, model=model).inc(total_tokens)


def record_chatbot_tokens(endpoint: str, prompt_tokens: int, completion_tokens: int) -> None:
    if not PROMETHEUS_AVAILABLE:
        return

    endpoint = _label(endpoint, "unknown")
    prompt_tokens = max(int(prompt_tokens or 0), 0)
    completion_tokens = max(int(completion_tokens or 0), 0)
    total_tokens = prompt_tokens + completion_tokens

    if prompt_tokens:
        CHATBOT_PROMPT_TOKENS_TOTAL.labels(endpoint=endpoint).inc(prompt_tokens)
    if completion_tokens:
        CHATBOT_COMPLETION_TOKENS_TOTAL.labels(endpoint=endpoint).inc(completion_tokens)
    if total_tokens:
        CHATBOT_TOTAL_TOKENS_TOTAL.labels(endpoint=endpoint).inc(total_tokens)


def record_groq_rate_limit(model: str, reason: str) -> None:
    if not PROMETHEUS_AVAILABLE:
        return

    GROQ_RATE_LIMIT_HITS_TOTAL.labels(
        model=_label(model, "unknown"),
        reason=_label(reason, "unknown"),
    ).inc()
