"""
llm_service.py — Production LLM Service
=========================================

The central AI brain. Wraps a locally-running Ollama model (configured via
OLLAMA_MODEL in .env). Provides generate() for general responses and
generate_code() for pandas code generation. Includes a circuit breaker to
handle timeouts gracefully. Every other service that needs an LLM goes
through this.

HARDWARE TARGET: 100 GB RAM / 8-core CPU
MODEL: configured in .env → OLLAMA_MODEL (e.g. qwen2.5:7b, llama3.2:3b)

CHANGES FROM BROKEN VERSION:
  [1] Model configured via OLLAMA_MODEL in .env — no hardcoded model names.
      The 1.5B model was too small; 7B+ produces reliable code.

  [2] Context window: 512 → 16,384 tokens
      512 tokens was enough for ~2 column names. A real schema with 20+
      columns + sample rows + user query needs 4,000–8,000 tokens minimum.
      16,384 gives full headroom for wide schemas.

  [3] Timeout: 30s → 120s (generate), 180s (code generation)
      A large model on CPU takes 30–90s for a complex prompt.
      180s for the pandas code engine.

  [4] num_thread: 6 → 7
      8 cores available. 7 threads for Ollama, 1 free for FastAPI/OS.
      More threads = faster token generation on CPU.

  [5] Added generate_code() method — higher timeout, larger output budget
      for the pandas_code_engine which needs complete Python programs.

PULL COMMAND:
  ollama pull <value of OLLAMA_MODEL in .env>
"""
import asyncio
import logging
import threading
import time
from enum import Enum
from typing import Optional
from contextvars import ContextVar
 
# `ollama` is imported lazily inside LLMService so that modules that only
# need CircuitBreaker (e.g. tests) can be imported without ollama installed.
 
from app.config import settings
from app.metrics import record_groq_rate_limit, record_llm_call, record_llm_tokens

logger = logging.getLogger(__name__)
 
import asyncio as _asyncio
from contextvars import ContextVar

# Root-task-ID fix: ContextVar carries parent task ID into child tasks.
# Child tasks inherit the ID and mutate the parent's dict entry in-place.
# In-place mutation is visible globally — no copy-on-write problem.
_root_task_id_ctx: ContextVar[int] = ContextVar("_root_task_id_ctx", default=0)
_task_token_usage: dict = {}

def reset_request_token_usage() -> None:
    task = _asyncio.current_task()
    tid = id(task) if task else 0
    _root_task_id_ctx.set(tid)
    _task_token_usage[tid] = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}

def get_request_token_usage() -> dict:
    tid = _root_task_id_ctx.get()
    return dict(_task_token_usage.get(tid, {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}))

def _add_token_usage(prompt: int, completion: int) -> None:
    tid = _root_task_id_ctx.get()
    entry = _task_token_usage.get(tid)
    if entry is not None:
        entry["prompt_tokens"]     += prompt
        entry["completion_tokens"] += completion
        entry["total_tokens"]      += prompt + completion

    
# ── Circuit Breaker ────────────────────────────────────────────────────────────
 
class _State(Enum):
    CLOSED    = "closed"     # normal — requests pass through
    OPEN      = "open"       # tripped — fail-fast, no requests sent to LLM
    HALF_OPEN = "half_open"  # probe mode — one request allowed through
 
 
class CircuitBreaker:
    """
    Thread-safe circuit breaker for the Ollama LLM.
 
    CLOSED  → normal. Failures counted.
    OPEN    → after N consecutive failures. All calls fail-fast immediately
              instead of hanging until timeout (was 120s per request).
    HALF_OPEN → after reset_seconds pass. One probe request allowed.
                Closes on success, reopens on failure.
 
    Thresholds come from config (LLM_CIRCUIT_FAILURE_THRESHOLD,
    LLM_CIRCUIT_RESET_SECONDS) so they can be tuned via .env.
    """
 
    def __init__(self, threshold: int, reset_seconds: int):
        self._threshold     = threshold
        self._reset_secs    = reset_seconds
        self._state         = _State.CLOSED
        self._failures      = 0
        self._opened_at     = 0.0
        self._lock          = threading.Lock()
 
    @property
    def status(self) -> str:
        return self._state.value
 
    @property
    def failure_count(self) -> int:
        return self._failures
 
    def allow_request(self) -> bool:
        """True → proceed. False → fail-fast (circuit open)."""
        with self._lock:
            if self._state == _State.CLOSED:
                return True
            if self._state == _State.OPEN:
                if time.time() - self._opened_at >= self._reset_secs:
                    self._state = _State.HALF_OPEN
                    logger.info("⚡ Circuit HALF-OPEN — probing LLM")
                    return True
                return False   # still open — fail-fast
            return True        # HALF_OPEN — allow one probe
 
    def record_success(self) -> None:
        with self._lock:
            if self._state != _State.CLOSED:
                logger.info("✅ Circuit CLOSED — LLM recovered")
            self._state    = _State.CLOSED
            self._failures = 0
 
    def record_failure(self) -> None:
        with self._lock:
            self._failures += 1
            if self._state == _State.HALF_OPEN:
                self._state     = _State.OPEN
                self._opened_at = time.time()
                logger.warning(
                    f"⚡ Circuit OPEN again — probe failed "
                    f"(retry in {self._reset_secs}s)"
                )
            elif self._failures >= self._threshold:
                self._state     = _State.OPEN
                self._opened_at = time.time()
                logger.error(
                    f"🔴 Circuit OPEN — {self._failures} consecutive LLM failures. "
                    f"Requests will fail-fast for {self._reset_secs}s. "
                    f"Check: ollama ps  and  curl {settings.OLLAMA_HOST}/api/tags"
                )
 
 
_BASE_OPTIONS = {
    "temperature":  0.1,    # low = more deterministic code output
    "top_p":        0.9,
    "num_gpu":      99,     # uses GPU layers if any GPU present, else CPU
    "num_thread":   7,      # 7 of 8 cores — leaves 1 for OS / FastAPI
}
 
 
class LLMService:
 
    def __init__(self):
        import ollama as _ollama  # lazy — not needed by CircuitBreaker
        self.model  = settings.OLLAMA_MODEL
        self.host   = settings.OLLAMA_HOST
        self.client = _ollama.Client(host=self.host)
        self._rate_limited_until = 0.0
        self._cb    = CircuitBreaker(
            threshold     = settings.LLM_CIRCUIT_FAILURE_THRESHOLD,
            reset_seconds = settings.LLM_CIRCUIT_RESET_SECONDS,
        )
        logger.info(
            f"LLM Service initialised: {self.model} @ {self.host} | "
            f"circuit breaker: threshold={settings.LLM_CIRCUIT_FAILURE_THRESHOLD} "
            f"reset={settings.LLM_CIRCUIT_RESET_SECONDS}s"
        )
 
    # ── Primary generation ─────────────────────────────────────────────────────
 
    async def generate(
        self,
        prompt:        str,
        system_prompt: Optional[str] = None,
        max_tokens:    int = 1_024,
        timeout:       int = 120,
        ctx:           int = 16_384,
        _skip_circuit: bool = False,   # internal: warmup must not trip the breaker
    ) -> Optional[str]:
        """
        Generate a response from Ollama.
 
        Args:
            prompt:        User-facing prompt text.
            system_prompt: Optional system context (role, rules, schema).
            max_tokens:    Maximum tokens in the *response* (not input).
            timeout:       Seconds before giving up. 32B on CPU needs ~120s.
            ctx:           Context window in tokens. 16 384 fits wide schemas.
            _skip_circuit: If True, circuit breaker is bypassed (used for warmup).
 
        Returns:
            Response text, or None on timeout / error / open circuit.
        """
        # ── Circuit breaker gate ───────────────────────────────────────────────
        cb = getattr(self, "_cb", None)
        if not _skip_circuit and cb is not None and not cb.allow_request():
            logger.warning(
                f"⚡ Circuit {self._cb.status.upper()} — skipping LLM call "
                f"(will retry in {settings.LLM_CIRCUIT_RESET_SECONDS}s)"
            )
            record_llm_call("ollama", self.model, "circuit_open")
            return None
 
        if not _skip_circuit and time.time() < self._rate_limited_until:
            cooldown = round(self._rate_limited_until - time.time(), 2)
            logger.warning(f"Groq cooldown active â€” skipping call for another {cooldown}s")
            record_llm_call("ollama", self.model, "rate_limited")
            return None
 
        messages = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": prompt})
 
        options = {
            **_BASE_OPTIONS,
            "num_predict": max_tokens,
            "num_ctx":     ctx,
        }
 
        try:
            response = await asyncio.wait_for(
                asyncio.to_thread(
                    self.client.chat,
                    model=self.model,
                    messages=messages,
                    options=options,
                ),
                timeout=timeout,
            )
            text = response["message"]["content"] # ← raw string from Ollama

            _add_token_usage(
                response.get("prompt_eval_count", 0),
                response.get("eval_count", 0)
            )
            if not _skip_circuit:
                record_llm_tokens(
                    "ollama",
                    self.model,
                    response.get("prompt_eval_count", 0),
                    response.get("eval_count", 0),
                )
                record_llm_call("ollama", self.model, "success")

            if not _skip_circuit and getattr(self, "_cb", None):
                self._cb.record_success()

            return text
 
        except asyncio.TimeoutError:
            logger.warning(
                f"LLM timeout after {timeout}s for model={self.model}. "
                f"Prompt length={len(prompt)} chars. Returning None."
            )
            if not _skip_circuit:
                record_llm_call("ollama", self.model, "timeout")
            if not _skip_circuit and getattr(self, "_cb", None):
                self._cb.record_failure()
            return None
 
        except Exception as e:
            logger.error(f"LLM error: {type(e).__name__}: {e}")
            if not _skip_circuit:
                record_llm_call("ollama", self.model, "error")
            if not _skip_circuit and getattr(self, "_cb", None):
                self._cb.record_failure()
            return None
 
    # ── Code generation (higher budget) ───────────────────────────────────────
 
    async def generate_code(
        self,
        prompt:        str,
        system_prompt: Optional[str] = None,
        max_tokens:    int = 2_048,
        timeout:       int = 180,
        ctx:           int = 16_384,
    ) -> Optional[str]:
        """
        Higher-budget generation for the pandas_code_engine.
 
        The code engine needs complete Python programs — give it more tokens
        and more time than a normal analytics answer.
        """
        return await self.generate(
            prompt=prompt,
            system_prompt=system_prompt,
            max_tokens=max_tokens,
            timeout=timeout,
            ctx=ctx,
        )
 
    # ── Streaming ──────────────────────────────────────────────────────────────
 
    async def generate_stream(
        self,
        prompt:     str,
        max_tokens: int = 1_024,
        ctx:        int = 16_384,
    ):
        """Async generator that yields tokens as they arrive."""
        options = {
            **_BASE_OPTIONS,
            "num_predict": max_tokens,
            "num_ctx":     ctx,
        }
 
        def stream_chat():
            return self.client.chat(
                model=self.model,
                messages=[{"role": "user", "content": prompt}],
                stream=True,
                options=options,
            )
 
        try:
            iterator = await asyncio.to_thread(stream_chat)
            for chunk in iterator:
                yield chunk["message"]["content"]
            record_llm_call("ollama", self.model, "success")
        except Exception as e:
            logger.error(f"LLM stream error: {type(e).__name__}: {e}")
            record_llm_call("ollama", self.model, "error")
            raise
 
    # ── Health & warmup ────────────────────────────────────────────────────────
 
    async def check_health(self) -> bool:
        """Returns True if Ollama is reachable and the model is loaded."""
        try:
            await asyncio.wait_for(
                asyncio.to_thread(self.client.list),
                timeout=5,
            )
            return True
        except Exception:
            return False
 
    def circuit_status(self) -> str:
        """
        Returns the real circuit breaker state: "closed" | "open" | "half_open".
        Used by /health so load balancers see actual LLM availability.
        """
        return self._cb.status
 
    def circuit_failure_count(self) -> int:
        """Current consecutive failure count. 0 when circuit is closed."""
        return self._cb.failure_count
 
    def swap_model(self, new_model: str) -> None:
        """
        Hot-swap the active model at runtime — no restart needed.
        Resets the circuit breaker so the new model gets a clean slate.
        """
        old = self.model
        self.model = new_model
        self._cb.record_success()   # resets failures + closes circuit
        logger.info(f"🔄 Model hot-swapped: {old} → {new_model}")
 
    async def warmup(self):
        """
        Pre-load the model weights into RAM at startup.
 
        32B models take 60–120s to load on first call.
        Uses _skip_circuit=True so a slow load doesn't trip the breaker.
        """
        try:
            logger.info(f"Warming up {self.model} — this takes 60-120s for 32B on CPU…")
            response = await self.generate(
                prompt="Reply with the single word: READY",
                max_tokens=5,
                timeout=180,
                ctx=128,
                _skip_circuit=True,   # warmup timeout must NOT trip the circuit
            )
            if response and "READY" in response.upper():
                logger.info(f"✅ LLM warmup complete: {self.model}")
            elif response:
                logger.info(f"✅ LLM warmup complete (response: {response[:30]!r})")
            else:
                logger.warning(
                    f"⚠️ LLM warmup timed out — first query will be slow. "
                    f"Check: ollama ps  and  ollama pull {self.model}"
                )

        except Exception as e:
            logger.warning(f"⚠️ LLM warmup failed (non-fatal): {e}")
 
 
# ---------------------------------------------------------------------------
# Groq Backend — drop-in replacement for LLMService using Groq API
# Same generate() interface, zero changes required in any other file.
# ---------------------------------------------------------------------------
 
class GroqLLMService:
    """
    Uses Groq's OpenAI-compatible API instead of local Ollama.
    Identical interface to LLMService — all call sites work unchanged.
 
    Free tier: 14,400 requests/day, 6,000 tokens/min on llama-3.3-70b-versatile
    Speed: 500-1000 tokens/sec (vs ~10 tokens/sec on CPU with Ollama)
    """
 
    def __init__(self):
        # Use httpx directly instead of the groq SDK to avoid pydantic
        # version conflicts (groq SDK uses pydantic internals that clash
        # with the older pydantic version pinned in requirements.txt).
        #
        # #45 — Use httpx.AsyncClient instead of httpx.Client + asyncio.to_thread.
        # The sync client blocked a thread-pool worker for the full HTTP call
        # duration (~1-3s per Groq request). Under load (10+ concurrent queries)
        # this exhausts the default thread pool. AsyncClient runs I/O natively
        # on the event loop with no thread-pool overhead — concurrency is free.
        api_key = settings.GROQ_API_KEY     
        if not api_key:
            raise RuntimeError(
                "GROQ_API_KEY is not set. "
                "Get your free key at console.groq.com and add it to .env"
            )
        self._api_key = api_key
        # No persistent client — create a fresh AsyncClient per call to avoid
        # event-loop lifecycle issues with long-running FastAPI processes.
        self._base    = "https://api.groq.com/openai/v1"
        self.model    = settings.GROQ_MODEL
        self._cb      = CircuitBreaker(
            threshold     = settings.LLM_CIRCUIT_FAILURE_THRESHOLD,
            reset_seconds = settings.LLM_CIRCUIT_RESET_SECONDS,
        )
        self._semaphore = asyncio.Semaphore(max(1, int(settings.GROQ_MAX_CONCURRENT_REQUESTS))) #Semaphore to limit how many Groq requests can run at once.
        self._rate_limited_until = 0.0
        self._last_error_kind = ""
        self._last_error_message = ""
        logger.info(f"GroqLLMService initialised: model={self.model}")

    async def generate(
        self,
        prompt:        str,
        system_prompt: Optional[str] = None,
        max_tokens:    int = 1_024,
        timeout:       int = 30,      # Groq responds in <3s — 30s is very generous
        ctx:           int = 16_384,  # Groq supports 128K, this param is ignored
        _skip_circuit: bool = False,
    ) -> Optional[str]:
        self._last_error_kind = ""
        self._last_error_message = ""

        cb = getattr(self, "_cb", None)
        if not _skip_circuit and cb and not cb.allow_request():
            logger.warning("⚡ Groq circuit OPEN — skipping call")
            record_llm_call("groq", self.model, "circuit_open")
            return None
 
        messages = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": prompt})
 
        
        try:
            import httpx as _httpx
            async with self._semaphore: #Waits until a request slot is available.
                async with _httpx.AsyncClient(timeout=timeout) as _aclient: #Creates an async HTTP client.
                    _resp = await asyncio.wait_for( #Runs the HTTP request with an outer timeout.
                        _aclient.post(
                            f"{self._base}/chat/completions",
                            headers={
                                "Authorization": f"Bearer {self._api_key}",  #Adds the API key and content type headers.
                                "Content-Type": "application/json",
                            },
                            json={
                                "model":       self.model,
                                "messages":    messages,
                                "max_tokens":  max_tokens,
                                "temperature": 0.1,
                            },
                        ),
                        timeout=timeout + 5, #Allows a few extra seconds beyond the main timeout.
                    )
            if _resp.status_code == 429:
                self._rate_limited_until = time.time() + int(settings.GROQ_RATE_LIMIT_COOLDOWN_SECONDS)  #Stores when the cooldown period should end.
                self._last_error_kind = "rate_limited"
                self._last_error_message = f"http_429 cooldown={settings.GROQ_RATE_LIMIT_COOLDOWN_SECONDS}s"
                logger.warning(
                    "Groq rate limit hit -- pausing requests for %ss. "
                    "Quota pause only -- circuit breaker NOT tripped.",
                    settings.GROQ_RATE_LIMIT_COOLDOWN_SECONDS,
                )
                if not _skip_circuit:
                    record_groq_rate_limit(self.model, "http_429") #Records rate-limit metrics.
                    record_llm_call("groq", self.model, "rate_limited")
                # FIX 1: Do NOT record_failure() on 429.
                # 429 = Groq is healthy, we just exceeded the request quota.
                # Tripping the CB here cascades: every queued call during the
                # cooldown also returns None, each one recorded as a failure,
                # until CB OPENS and Phase 1 is dead for 30s entirely.
                # The _rate_limited_until timestamp already gates new calls.
                return None
            if _resp.status_code == 413:
                self._last_error_kind = "payload_too_large"
                self._last_error_message = (
                    f"http_413 prompt_chars={len(prompt or '')} "
                    f"system_chars={len(system_prompt or '')}"
                )
                logger.warning(
                    "Groq request rejected as payload too large. "
                    "This is a prompt-sizing issue, not a provider outage. "
                    "prompt_chars=%s system_chars=%s",
                    len(prompt or ""),
                    len(system_prompt or ""),
                )
                if not _skip_circuit:
                    record_llm_call("groq", self.model, "payload_too_large")
                return None
            _resp.raise_for_status() #Raises an exception if the HTTP response was not successful.401, 500, 503.

            data = _resp.json()   #  Parses the JSON response into a Python dictionary.

            text = data["choices"][0]["message"]["content"] # ← raw string from Groq API

            usage = data.get("usage", {}) #token usage
            _add_token_usage(
                usage.get("prompt_tokens", 0),
                usage.get("completion_tokens", 0)
            )
            if not _skip_circuit:
                record_llm_tokens(
                    "groq",
                    self.model,
                    usage.get("prompt_tokens", 0),
                    usage.get("completion_tokens", 0),
                )
                record_llm_call("groq", self.model, "success")

            if not _skip_circuit and cb:
                cb.record_success()

            self._rate_limited_until = 0.0 #Clears any previous rate-limit cooldown.
            self._last_error_kind = ""
            self._last_error_message = ""
            return text
 
        except asyncio.TimeoutError:
            self._last_error_kind = "timeout"
            self._last_error_message = f"timeout={timeout}s prompt_chars={len(prompt or '')}"
            logger.warning(f"Groq timeout after {timeout}s. Prompt length={len(prompt)} chars.")
            if not _skip_circuit:
                record_llm_call("groq", self.model, "timeout")  #Records a timeout metric.
            if not _skip_circuit and cb:
                cb.record_failure() #Tells the circuit breaker the request failed.
            return None
 
        except Exception as e:
            err = str(e)
            status_code = getattr(getattr(e, "response", None), "status_code", None)
            if status_code == 413:
                self._last_error_kind = "payload_too_large"
                self._last_error_message = (
                    f"http_413 prompt_chars={len(prompt or '')} "
                    f"system_chars={len(system_prompt or '')}"
                )
                logger.warning(
                    "Groq request rejected as payload too large. "
                    "This is a prompt-sizing issue, not a provider outage. "
                    "prompt_chars=%s system_chars=%s",
                    len(prompt or ""),
                    len(system_prompt or ""),
                )
                if not _skip_circuit:
                    record_llm_call("groq", self.model, "payload_too_large")
            elif "429" in err or "rate_limit" in err.lower():
                # FIX 2: Rate-limit exceptions also must NOT trip the CB.
                # Set the cooldown so we stop calling Groq, but don't open
                # the circuit -- same reasoning as the 429 status code above.
                self._rate_limited_until = time.time() + int(settings.GROQ_RATE_LIMIT_COOLDOWN_SECONDS)
                self._last_error_kind = "rate_limited"
                self._last_error_message = f"exception cooldown={settings.GROQ_RATE_LIMIT_COOLDOWN_SECONDS}s {err[:120]}"
                logger.warning(f"Groq rate limit (exception) -- backing off {settings.GROQ_RATE_LIMIT_COOLDOWN_SECONDS}s. {err[:120]}")
                if not _skip_circuit:
                    record_groq_rate_limit(self.model, "exception")
                    record_llm_call("groq", self.model, "rate_limited")
            else:
                self._last_error_kind = "error"
                self._last_error_message = err[:200]
                logger.error(f"Groq error: {type(e).__name__}: {err[:200]}")
                # Only real errors (connection refused, bad auth, etc.) trip the CB
                if not _skip_circuit:
                    record_llm_call("groq", self.model, "error")
                if not _skip_circuit and cb:
                    cb.record_failure()
            return None
 
    async def generate_code(
        self,
        prompt:        str,
        system_prompt: Optional[str] = None,
        max_tokens:    int = 2_048,
    ) -> Optional[str]:
        return await self.generate(
            prompt=prompt,
            system_prompt=system_prompt,
            max_tokens=max_tokens,
            timeout=30,
        )
 
    async def generate_stream(self, prompt, system_prompt=None, max_tokens=1_024, timeout=30, ctx=16_384):
        # Streaming not used in core paths — yield full response as single chunk
        result = await self.generate(prompt, system_prompt, max_tokens, timeout, ctx)
        if result:
            yield result
    
    async def generate_narration(
        self,
        prompt: str,
        system_prompt: Optional[str] = None,
        max_tokens: int = 500,
        timeout: int = 35,
        ctx: int = 8192,
    ) -> Optional[str]:
        """
        Narration-specific generation. Routes to OLLAMA_NARRATION_MODEL if set
        (e.g. qwen2.5:7b-instruct), otherwise falls back to the main model.
        
        Why: the main model may be a coder model (qwen2.5-coder:3b) which is
        unreliable for faithful data narration. An instruct-tuned 7B+ model
        stays grounded in tabular data far better.
        """
        narration_model = getattr(settings, "OLLAMA_NARRATION_MODEL", "").strip()
        if narration_model and narration_model != self.model:
            # Temporarily use the narration model for this call
            old_model = self.model
            self.model = narration_model
            try:
                result = await self.generate(
                    prompt=prompt,
                    system_prompt=system_prompt,
                    max_tokens=max_tokens,
                    timeout=timeout,
                    ctx=ctx,
                )
            finally:
                self.model = old_model
            return result
        return await self.generate(
            prompt=prompt,
            system_prompt=system_prompt,
            max_tokens=max_tokens,
            timeout=timeout,
            ctx=ctx,
        )
    
    async def check_health(self) -> bool:
        """Returns True if Groq API is reachable."""
        try:
            result = await self.generate("hi", _skip_circuit=True, max_tokens=5, timeout=10) #Sends a tiny test prompt to Groq.
            return result is not None
        except Exception:
            return False
 
    def circuit_status(self) -> str:
        return getattr(self._cb, "status", "closed")
 
    def circuit_failure_count(self) -> int:  
        return getattr(self._cb, "_failures", 0) #Returns the number of failures recorded.
 
    async def warmup(self):
        logger.info(f"[Groq] Warmup: pinging {self.model}")
        try:
            result = await self.generate("hi", _skip_circuit=True, max_tokens=5, timeout=10)
            if result:
                logger.info(f"✅ Groq warmup complete: {self.model}")
            else:
                logger.warning("⚠️ Groq warmup returned None")
        except Exception as e:
            logger.warning(f"⚠️ Groq warmup failed: {e}")
 
    @property
    def status(self):
        return getattr(self._cb, "status", "unknown")
 
 
# ---------------------------------------------------------------------------
# DualBackendLLMService — Groq primary, Ollama fallback
# ---------------------------------------------------------------------------
# When GROQ_API_KEY is set, we try Groq first on every call.
# If Groq returns None (404, timeout, circuit open, rate-limit), we
# immediately retry on local Ollama — no legacy rule-based fallback.
# Only if BOTH return None does the caller see None (→ legacy).
#
# This replaces the old single-backend selection that permanently picked
# one provider at startup with no runtime failover.
# ---------------------------------------------------------------------------

class DualBackendLLMService:
    """
    Groq primary → Ollama fallback. Identical interface to LLMService.

    Call hierarchy for any generate() call:
      1. Try Groq  → returns text  → done.
      2. Groq returns None (any reason) → try Ollama.
      3. Ollama returns None → caller gets None (legacy path).

    Ollama is initialised lazily so cold-start cost is paid only when Groq
    actually fails, not on every boot.
    """

    def __init__(self):
        self._groq = GroqLLMService()
        self._ollama: Optional[LLMService] = None   # lazy
        logger.info("[LLM] Backend: Groq (primary) + Ollama (fallback)")

    def _get_ollama(self) -> LLMService:
        if self._ollama is None:
            logger.info("[LLM] Initialising Ollama fallback backend")
            self._ollama = LLMService()
        return self._ollama

    async def generate(
        self,
        prompt:        str,
        system_prompt: Optional[str] = None,
        max_tokens:    int = 1_024,
        timeout:       int = 30,
        ctx:           int = 16_384,
        _skip_circuit: bool = False,
        _groq_only:    bool = False,   # when True, skip Ollama even if Groq fails
    ) -> Optional[str]:
        result = await self._groq.generate(
            prompt=prompt, system_prompt=system_prompt,
            max_tokens=max_tokens, timeout=timeout,
            ctx=ctx, _skip_circuit=_skip_circuit,
        )
        if result is not None:
            return result

        if _groq_only:   # caller wants Groq only — do not touch Ollama
            logger.debug("[LLM] _groq_only=True — Groq returned None, skipping Ollama")
            return None

        # Ollama on CPU needs more time than Groq. Always give it at least 120s,
        # capped at 180s. The caller's `timeout` is irrelevant here — it was sized
        # for Groq (<3s). The real control is max_tokens passed by the caller:
        #   Phase 1 Stage B: max_tokens=500  → ~71s generation → fits in 180s ✅
        #   Code gen:        max_tokens=2048 → ~293s generation → hits 180s cap ⚠️
        ollama_timeout = max(120, min(timeout * 5, 180))
        logger.info(f"[LLM] Groq returned None → Ollama fallback (timeout={ollama_timeout}s)")
        return await self._get_ollama().generate(
            prompt=prompt, system_prompt=system_prompt,
            max_tokens=max_tokens,
            timeout=ollama_timeout,
            ctx=ctx, _skip_circuit=_skip_circuit,
        )

    async def generate_code(
        self,
        prompt:        str,
        system_prompt: Optional[str] = None,
        max_tokens:    int = 2_048,
    ) -> Optional[str]:
        result = await self._groq.generate_code(
            prompt=prompt, system_prompt=system_prompt, max_tokens=max_tokens,
        )
        if result is not None:
            return result
        logger.info("[LLM] Groq code-gen returned None → Ollama fallback (timeout=180s)")
        return await self._get_ollama().generate_code(
            prompt=prompt, system_prompt=system_prompt, max_tokens=max_tokens,
        )  # LLMService.generate_code already uses timeout=180 internally

    async def generate_stream(self, prompt, system_prompt=None, max_tokens=1_024, timeout=30, ctx=16_384):
        chunks = []
        try:
            async for chunk in self._groq.generate_stream(prompt, system_prompt, max_tokens, timeout, ctx):
                chunks.append(chunk)
        except Exception:
            pass
        if chunks:
            for c in chunks:
                yield c
            return
        # Groq stream produced nothing — fall to Ollama
        logger.info("[LLM] Groq stream empty → Ollama fallback")
        async for chunk in self._get_ollama().generate_stream(prompt, max_tokens=max_tokens, ctx=ctx):
            yield chunk

    async def generate_narration(
        self,
        prompt: str,
        system_prompt: Optional[str] = None,
        max_tokens: int = 500,
        timeout: int = 35,
        ctx: int = 8192,
    ) -> Optional[str]:
        """
        Narration-specific generation. Routes to OLLAMA_NARRATION_MODEL if set
        (e.g. qwen2.5:7b-instruct), otherwise falls back to the main model.
        
        Why: the main model may be a coder model (qwen2.5-coder:3b) which is
        unreliable for faithful data narration. An instruct-tuned 7B+ model
        stays grounded in tabular data far better.
        """
        narration_model = getattr(settings, "OLLAMA_NARRATION_MODEL", "").strip()
        if narration_model and narration_model != self.model:
            # Temporarily use the narration model for this call
            old_model = self.model
            self.model = narration_model
            try:
                result = await self.generate(
                    prompt=prompt,
                    system_prompt=system_prompt,
                    max_tokens=max_tokens,
                    timeout=timeout,
                    ctx=ctx,
                )
            finally:
                self.model = old_model
            return result
        return await self.generate(
            prompt=prompt,
            system_prompt=system_prompt,
            max_tokens=max_tokens,
            timeout=timeout,
            ctx=ctx,
        )
    
    async def check_health(self) -> bool:
        if await self._groq.check_health():
            return True
        return await self._get_ollama().check_health()

    def circuit_status(self) -> str:
        return self._groq.circuit_status()

    def circuit_failure_count(self) -> int:
        return self._groq.circuit_failure_count()

    def swap_model(self, new_model: str) -> None:
        self._get_ollama().swap_model(new_model)

    async def warmup(self):
        # Probe Groq directly and track the result.
        # IMPORTANT: circuit_status() is NOT reliable here — both backends use
        # _skip_circuit=True during warmup, so the circuit stays "closed" even
        # when Groq is completely broken (404, wrong model, no key).
        # We must check the actual return value of the probe call.
        groq_ok = False
        try:
            logger.info(f"[Groq] Warmup: pinging {self.model}")
            probe = await self._groq.generate(
                "Reply READY", _skip_circuit=True, max_tokens=5, timeout=10
            )
            groq_ok = probe is not None
            if groq_ok:
                logger.info(f"✅ Groq warmup OK: {self.model}")
            else:
                logger.warning("⚠️ Groq warmup returned None — Ollama fallback will be used")
        except Exception as e:
            logger.warning(f"⚠️ Groq warmup failed ({e}) — Ollama fallback will be used")

        if not groq_ok:
            # Pre-load the Ollama model weights NOW so the first real query
            # doesn't spend 60-120s loading the 32B model under a live timeout.
            logger.info("[LLM] Warming up Ollama fallback (Groq unavailable at startup)…")
            await self._get_ollama().warmup()

    @property
    def model(self) -> str:
        return self._groq.model

    @property
    def status(self) -> str:
        return getattr(self._groq, "status", "unknown")

    # Forward _last_error_kind / _last_error_message so gateway can inspect them
    @property
    def _last_error_kind(self) -> str:
        return getattr(self._groq, "_last_error_kind", "")

    @property
    def _last_error_message(self) -> str:
        return getattr(self._groq, "_last_error_message", "")

    @property
    def _rate_limited_until(self) -> float:
        return getattr(self._groq, "_rate_limited_until", 0.0)


# ---------------------------------------------------------------------------
# Lazy proxy — keeps the existing  llm_service.generate(...)  call sites
# working while deferring the real backend until the first attribute access.
# Tests that only import CircuitBreaker are never affected.
# ---------------------------------------------------------------------------
class _LazyLLMService:
    _instance: "LLMService | DualBackendLLMService | None" = None

    def _get(self):
        if self._instance is None:
            # GROQ_API_KEY set  → DualBackendLLMService (Groq primary, Ollama fallback)
            # No GROQ_API_KEY   → LLMService (Ollama only)
            #
            # DualBackendLLMService replaces the old hard-switch. Removing the
            # Groq key now causes a clean fallthrough to Ollama at runtime
            # instead of requiring a container restart.
            if getattr(settings, "GROQ_API_KEY", "").strip():
                logger.info("[LLM] Backend: Groq+Ollama dual (Groq primary, Ollama fallback)")
                self._instance = DualBackendLLMService()
            else:
                logger.info("[LLM] Backend: Ollama (local)")
                self._instance = LLMService()
        return self._instance

    def __getattr__(self, name: str):
        return getattr(self._get(), name)

    def __setattr__(self, name: str, value):
        if name in ("_instance",):
            object.__setattr__(self, name, value)
        else:
            setattr(self._get(), name, value)


llm_service = _LazyLLMService()