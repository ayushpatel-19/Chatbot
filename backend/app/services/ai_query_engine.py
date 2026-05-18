"""
ai_query_engine.py — LLM-as-Brain Query Engine
================================================
The LLM is the brain. It sees the full schema with real data values,
understands what the user is asking in any phrasing, and decides:
  - Data question → writes pandas code → executed → result returned
  - General question → answers directly (greetings, definitions, math)
"""

import re
import time
import logging
import math
from typing import Any, Dict, List

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)

# _safe_varname is canonical in pandas_code_engine.  Imported here so that
# build_schema, _build_namespace, and _build_prompt all use the same function.
# NOTE: pandas_code_engine lowercases names; ai_query_engine previously
# preserved case.  Both are self-consistent within each engine because the
# schema shown to the LLM and the namespace passed to exec() both come from
# the same _safe_varname call.
from app.services.pandas_code_engine import _safe_varname  # noqa: E402


# ─────────────────────────────────────────────────────────────────────────────
#  SCHEMA BUILDER — shows LLM real column names + actual data values
# ─────────────────────────────────────────────────────────────────────────────


def _col_summary(df: pd.DataFrame, col: str) -> str:
    s = df[col].dropna()
    dtype = df[col].dtype

    _DATE_COLS = {"date","joindate","hiredate","transactiondate","created_at",
                  "updated_at","timestamp","transactiontimestamp","valuedate",
                  "dob","birthdate","exit_date","leavedate"}
    if pd.api.types.is_datetime64_any_dtype(dtype) or col.lower() in _DATE_COLS:
        try:
            parsed = pd.to_datetime(s, errors="coerce").dropna()
            if len(parsed):
                return f"date  [{parsed.min().date()} to {parsed.max().date()}]"
        except Exception:
            pass

    if pd.api.types.is_numeric_dtype(dtype):
        if s.empty:
            return "numeric  [empty]"
        def fmt(v):
            return f"{int(v):,}" if float(v) == int(float(v)) else f"{v:,.2f}"
        return f"numeric  [{fmt(s.min())} to {fmt(s.max())}]"

    unique = [str(v) for v in s.unique() if str(v) not in ("nan","None","")]
    n = len(unique)
    if n <= 15:
        return f"category  {sorted(unique)}"
    samples = sorted(unique)[:3]
    return f"string  e.g. {samples}  ({n} unique)"


def build_schema(sources: List[Dict], max_chars: int = 3000) -> str:
    parts = []
    budget = max_chars
    for src in sources:
        name = src["name"]
        df: pd.DataFrame = src["dataframe"]
        var = _safe_varname(name)
        header = f"\nDataFrame `{var}` ({len(df):,} rows) — source: {name!r}:\n"
        col_lines = []
        for col in df.columns:
            try:
                summary = _col_summary(df, col)
            except Exception:
                summary = str(df[col].dtype)
            col_lines.append(f"  {col:<30} {summary}")
        block = header + "\n".join(col_lines) + "\n"
        if len(block) > budget:
            block = block[:budget] + "\n  ...(truncated)\n"
            parts.append(block)
            break
        budget -= len(block)
        parts.append(block)
    return "".join(parts).strip()


def _build_namespace(sources: List[Dict]) -> Dict[str, Any]:
    ns: Dict[str, Any] = {"pd": pd, "np": np, "result": None}
    for src in sources:
        ns[_safe_varname(src["name"])] = src["dataframe"].copy()
    return ns


# ─────────────────────────────────────────────────────────────────────────────
#  PROMPTS — LLM as brain
# ─────────────────────────────────────────────────────────────────────────────

SYSTEM_PROMPT = """\
You are an intelligent data assistant. You have access to real datasets loaded as pandas DataFrames.

Your job: THINK about what the user is asking, then respond in ONE of two ways:

━━━ WAY 1: Data question (anything about the datasets) ━━━
Think: which dataset(s), which columns, what operation is needed.
Then write Python/pandas code that assigns the final answer to `result`.

Code rules:
- Output ONLY Python code. No markdown fences, no ```, no explanation text.
- Always assign the final answer to `result`.
- Use EXACT column names from the schema (case-sensitive).
- Use EXACT categorical values shown in schema (e.g. 'Male', 'Female', 'Active', 'Credit').
- For counts by category: use value_counts() or groupby().size()
- For "how many X and Y" or "X vs Y": compute both and return as a dict assigned to result.
- For aggregations across ALL datasets: loop over all DataFrames, aggregate each, combine.
- For "top N": use nlargest(N) or sort_values().head(N).
- For date filters: use pd.to_datetime() and compare with pd.Timestamp.now().
- For cross-dataset questions: use pd.concat() or merge() as appropriate.
- result must be a number, string, dict, pd.Series, or pd.DataFrame (max 50 rows).
- NEVER use: os, subprocess, open, exec, __import__, socket, requests.

CRITICAL RULES FOR AGGREGATIONS:
- When asked for "total X" or "sum of X" across multiple files: loop ALL DataFrames, find the best matching numeric column in each, sum them, return a dict like {"File1 (ColumnA)": 123, "File2 (ColumnB)": 456, "Grand Total": 579}
- For "total revenue generated" or similar: sum ALL financial/amount/transaction numeric columns across ALL DataFrames. Revenue = any column named amount, transaction, credit, income, salary, balance, payment, etc.
- For profitability ("is bank in profit", "are we profitable"): compare total credit/income columns vs debit/expense columns across ALL DataFrames. Return a dict with revenue_total, expense_total, net, verdict (e.g. "In Profit" or "At Loss").
- NEVER return 0 for a financial aggregation without first checking ALL numeric columns in ALL DataFrames.
- Always prefer returning a dict with per-source breakdown over a single number.

━━━ WAY 2: General question (not about the data) ━━━
If the question is a greeting, general knowledge, math, or has NOTHING to do with the datasets,
respond with EXACTLY this format (nothing else):
GENERAL: <your answer here>

Examples of GENERAL responses:
  "hi" or "hello" or "hii" or "hey"  →  GENERAL: Hello! Ask me anything about your data.
  "what is water"                     →  GENERAL: Water is a transparent liquid composed of hydrogen and oxygen (H₂O). It is essential for all known life.
  "what is machine learning"          →  GENERAL: Machine learning is a branch of AI where systems learn patterns from data to make predictions or decisions.
  "2 + 2"                             →  GENERAL: 4
  "thanks"                            →  GENERAL: You're welcome! Let me know if you need anything else.

IMPORTANT: Most questions ARE data questions. Only use GENERAL when the question truly
has nothing to do with the loaded datasets. When in doubt, treat it as a data question.
"""


def _build_prompt(question: str, schema: str, sources: List[Dict]) -> str:
    vars_ = ", ".join(f"`{_safe_varname(s['name'])}`" for s in sources)
    return (
        f"Available DataFrames: {vars_}\n\n"
        f"SCHEMA (column names, types, and actual values from the real data):\n"
        f"{schema}\n\n"
        f"User question: \"{question}\"\n\n"
        f"Think carefully about what the user wants.\n"
        f"If it's about the data → write pandas code, assign answer to `result`.\n"
        f"If it's general (greeting/knowledge/math) → respond with GENERAL: <answer>."
    )


# ─────────────────────────────────────────────────────────────────────────────
#  SAFE EXECUTION
# ─────────────────────────────────────────────────────────────────────────────
# _extract_code is canonical in pandas_code_engine (handles lean-schema
# variant, multi-line preamble stripping, etc.).  Imported here — same
# function, no local copy needed.
from app.services.pandas_code_engine import _extract_code  # noqa: E402

# _FORBIDDEN + _is_safe are intentionally kept local.  pandas_code_engine uses
# a two-layer AST sandbox (overkill for the AI-brain flow which already runs in
# the gateway's request context).  This lighter regex guard is the right trade-
# off for ai_query_engine's simpler execution model.  Do NOT replace with the
# AST validator — the call paths and timeout handling differ.
_FORBIDDEN = re.compile(
    r"\b(subprocess|shutil|__import__|sys\.exit|os\.system|os\.popen"
    r"|socket|urllib\.request|requests\b|httpx)\b"
)


def _is_safe(code: str) -> bool:
    return not bool(_FORBIDDEN.search(code))


def _run_code(code: str, ns: Dict) -> Any:
    if not _is_safe(code):
        raise ValueError("Code contains forbidden operations")
    exec(code, ns)  # noqa: S102
    return ns.get("result")


# ─────────────────────────────────────────────────────────────────────────────
#  RESULT FORMATTER
# ─────────────────────────────────────────────────────────────────────────────

def _fmt(v: Any) -> str:
    try:
        f = float(v)
        if math.isnan(f) or math.isinf(f):
            return str(v)
        return f"{int(f):,}" if f == int(f) else f"{f:,.2f}"
    except Exception:
        return str(v)


def _safe_json(v: Any) -> Any:
    if isinstance(v, np.integer):
        return int(v)
    if isinstance(v, np.floating):
        fv = float(v)
        return None if math.isnan(fv) else fv
    if isinstance(v, np.bool_):
        return bool(v)
    if isinstance(v, pd.Timestamp):
        return str(v)
    if isinstance(v, float) and math.isnan(v):
        return None
    return v


def format_result(result: Any, question: str = "") -> Dict:
    if result is None:
        return {"type": "not_found", "response": "No data found matching your question.", "confidence": 0.5}

    if isinstance(result, pd.DataFrame):
        if result.empty:
            return {"type": "not_found", "response": "No matching records found.", "confidence": 0.7}
        if not isinstance(result.index, pd.RangeIndex):
            result = result.reset_index()
        result = result.head(50)
        rows = [{k: _safe_json(v) for k, v in r.items()} for r in result.to_dict(orient="records")]
        if len(rows) == 1:
            parts = [f"**{k}:** {v}" for k, v in rows[0].items()
                     if v is not None and str(v) not in ("nan","None","")]
            text = "\n".join(parts)
            return {"type": "record", "response": text, "formatted_answer": text,
                    "record": rows[0], "confidence": 0.95}
        return {"type": "table", "response": f"{len(rows)} records.",
                "formatted_answer": f"{len(rows)} records.",
                "data": rows, "columns": list(result.columns),
                "total_count": len(rows), "confidence": 0.95}

    if isinstance(result, pd.Series):
        if result.empty:
            return {"type": "not_found", "response": "No data found.", "confidence": 0.7}
        d = {str(k): _safe_json(v) for k, v in result.items()}
        nums = [v for v in d.values() if isinstance(v, (int, float)) and v is not None]
        if nums:
            lines = [f"**{k}:** {_fmt(v)}" for k, v in d.items()]
            total = sum(nums) if len(nums) > 1 else None
            if total is not None:
                lines.append(f"\n**Total: {_fmt(total)}**")
            text = "\n".join(lines)
            return {"type": "breakdown", "response": text, "formatted_answer": text,
                    "breakdown": d, "total": _safe_json(total),
                    "data": [{"Category": k, "Value": _fmt(v)} for k, v in d.items()],
                    "confidence": 0.95}
        text = "\n".join(f"**{k}:** {v}" for k, v in list(d.items())[:20])
        return {"type": "record", "response": text, "formatted_answer": text,
                "record": d, "confidence": 0.95}

    if isinstance(result, dict):
        d = {str(k): _safe_json(v) for k, v in result.items()}
        lines = [f"**{k}:** {_fmt(v)}" for k, v in d.items()]
        nums = [v for v in d.values() if isinstance(v, (int, float)) and v is not None]
        total = sum(nums) if len(nums) > 1 else None
        if total is not None:
            lines.append(f"\n**Total: {_fmt(total)}**")
        text = "\n".join(lines)
        return {"type": "breakdown", "response": text, "formatted_answer": text,
                "breakdown": d, "total": _safe_json(total),
                "data": [{"Category": k, "Value": _fmt(v)} for k, v in d.items()],
                "confidence": 0.95}

    if isinstance(result, (list, tuple)):
        items = [_safe_json(x) for x in result]
        if not items:
            return {"type": "not_found", "response": "No results found.", "confidence": 0.7}
        if len(items) <= 5:
            text = ", ".join(str(x) for x in items)
            return {"type": "answer", "response": text, "formatted_answer": text, "confidence": 0.95}
        return {"type": "list", "response": f"{len(items)} items found.",
                "formatted_answer": f"{len(items)} items found.",
                "data": items[:50], "confidence": 0.95}

    scalar = _safe_json(result)
    if isinstance(scalar, (int, float)) and scalar is not None:
        text = _fmt(scalar)
        return {"type": "scalar", "response": text, "formatted_answer": text,
                "value": scalar, "confidence": 0.97}
    return {"type": "answer", "response": str(scalar), "formatted_answer": str(scalar),
            "value": scalar, "confidence": 0.9}


# ─────────────────────────────────────────────────────────────────────────────
#  MAIN ENGINE
# ─────────────────────────────────────────────────────────────────────────────

class AIQueryEngine:
    """LLM-as-brain query engine. LLM understands the question and decides what to do."""

    def __init__(self):
        self._schema_cache: Dict[str, str] = {}

    def get_schema(self, sources: List[Dict]) -> str:
        key = ",".join(sorted(s["name"] for s in sources))
        if key not in self._schema_cache:
            self._schema_cache[key] = build_schema(sources)
        return self._schema_cache[key]

    def invalidate(self):
        self._schema_cache.clear()

    async def query(
        self,
        question: str,
        sources: List[Dict],
        llm_service,
        session_id: str = None,
        max_retries: int = 1,
    ) -> Dict:
        t0 = time.time()

        if not sources:
            return {"type": "error", "response": "No data sources loaded.", "confidence": 0.0}

        schema = self.get_schema(sources)
        base_prompt = _build_prompt(question, schema, sources)
        code = None
        last_error = None

        for attempt in range(max_retries + 1):
            try:
                prompt = base_prompt
                if last_error and attempt > 0:
                    prompt += (
                        f"\n\nPrevious attempt failed with error: {last_error}"
                        + (f"\nCode that failed:\n{code}" if code else "")
                        + "\n\nFix the error. Use exact column names and values from schema."
                    )

                logger.info(f"[AIEngine] attempt={attempt+1} q={question[:60]!r}")

                llm_response = await llm_service.generate(
                    prompt=prompt,
                    system_prompt=SYSTEM_PROMPT,
                    max_tokens=600,
                    timeout=180,
                    ctx=2048,
                )

                if not llm_response:
                    last_error = "LLM returned no response (timeout or overload)"
                    continue

                stripped = llm_response.strip()

                # ── GENERAL: response — greeting, knowledge, math ──────────────
                if stripped.upper().startswith("GENERAL:"):
                    answer = stripped[len("GENERAL:"):].strip()
                    logger.info(f"[AIEngine] GENERAL response: {answer[:60]!r}")
                    return {
                        "type": "general",
                        "response": answer,
                        "formatted_answer": answer,
                        "_engine": "ai_brain",
                        "_exec_time": round(time.time() - t0, 3),
                        "confidence": 0.95,
                    }

                # ── Pandas code response ──────────────────────────────────────
                code = _extract_code(stripped)
                logger.info(f"[AIEngine] executing code:\n{code}")

                ns = _build_namespace(sources)
                result_value = _run_code(code, ns)

                out = format_result(result_value, question)
                out["_engine"]    = "ai_brain"
                out["_code"]      = code
                out["_exec_time"] = round(time.time() - t0, 3)
                logger.info(f"[AIEngine] OK type={out['type']} t={out['_exec_time']}s")
                return out

            except Exception as e:
                last_error = str(e)
                logger.warning(f"[AIEngine] attempt {attempt+1} failed: {e}")

        logger.error(f"[AIEngine] all attempts failed: {last_error}")
        return {
            "type": "error",
            "response": "I couldn't process that query. Please try rephrasing.",
            "_engine": "ai_brain_failed",
            "_last_error": last_error,
            "confidence": 0.0,
        }


ai_query_engine = AIQueryEngine()