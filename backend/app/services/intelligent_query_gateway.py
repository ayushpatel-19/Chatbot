"""
intelligent_query_gateway.py — Two-Phase LLM-First Query Architecture
======================================================================

A two-phase LLM-first architecture. Phase 1 sends the user's query + schema to the LLM to understand what the user wants (data only, data then reason, etc.). Phase 2 executes accordingly. This replaces old brittle pattern-matching that silently gave wrong answers.


WHY THIS EXISTS
---------------
The old system pattern-matched questions into buckets (count/sum/lookup).
That means:
  - "overall clients"        -> entity unique-ID count (WRONG — should be row count)
  - "latest transaction"     -> analytics with no date sort (WRONG)
  - "why did balance drop?"  -> returns a number (COMPLETELY WRONG)
  - "is Rs500 unusual?"      -> returns a number (misses the point entirely)
  - "fraud probability"      -> crashes or returns garbage

The fundamental problem: the system never understood what the user WANTED.
It only guessed which column to query.

THE FIX: TWO-PHASE ARCHITECTURE
---------------------------------

PHASE 1 — UNDERSTAND
  Send: question + full schema + sample values
  LLM returns a JSON plan with four response_type values:
    "data_only"        -> fetch data, return it directly
    "data_then_reason" -> fetch data, THEN ask LLM to explain/analyze
    "reason_only"      -> no data needed, LLM answers from knowledge
    "impossible"       -> required data does not exist, explain what is missing

PHASE 2 — EXECUTE
  Run the plan:
    data_only         -> sandbox pandas code -> format result
    data_then_reason  -> sandbox pandas code -> LLM explains the result
    reason_only       -> LLM answers directly
    impossible        -> return clear explanation of what is missing

FALLBACK
  If Phase 1 LLM call times out or returns invalid JSON ->
  fall back to legacy NLP chain so nothing breaks.
"""

import json
import logging  
import time
import hashlib
import re
import asyncio
from typing import Dict, List, Optional, Any, Tuple

import pandas as pd
import numpy as np
from app.utils.toon_helpers import df_to_llm
from app.services.session_store import (
    clear_pending_clarification,
    get_pending_clarification,
    set_pending_clarification,
    session_store,
)

logger = logging.getLogger(__name__)

# ── Cache ──────────────────────────────────────────────────────────────────────
_CACHE_TTL    = 300
_CACHE_PREFIX = "qcache:"
_redis_cache  = None

try:
    import redis as _redis_lib
    from app.config import settings as _s
    _redis_cache = _redis_lib.from_url(
        _s.REDIS_URL, decode_responses=True,
        socket_connect_timeout=2, socket_timeout=2,
    )
    _redis_cache.ping()
    logger.info("QueryCache: Redis backend active")
except Exception as _e:
    _redis_cache = None
    logger.warning(f"QueryCache: Redis unavailable ({_e}). Using in-memory cache.")


def _cache_get(key):
    if _redis_cache:
        try:
            raw = _redis_cache.get(_CACHE_PREFIX + key)
            return json.loads(raw) if raw else None
        except Exception:
            pass
    return None


def _cache_set(key, value):
    if _redis_cache:
        try:
            _redis_cache.setex(_CACHE_PREFIX + key, _CACHE_TTL, json.dumps(value, default=str))
        except Exception:
            pass


def _cache_delete_pattern(pattern):
    if _redis_cache:
        try:
            keys = _redis_cache.keys(_CACHE_PREFIX + pattern)
            if keys:
                _redis_cache.delete(*keys)
        except Exception:
            pass


# ── Schema helpers ─────────────────────────────────────────────────────────────

def _safe_varname(name):
    v = re.sub(r"[^a-zA-Z0-9_]", "_", name.lower().strip())
    v = re.sub(r"_+", "_", v).strip("_")
    return ("df_" + v if v and v[0].isdigit() else v) or "df"

def _list_columns_str(sources) -> str:
    """Return a human-readable list of all column names across loaded sources.
    Used to replace '[list actual columns]' placeholders that Groq copies
    verbatim from the prompt when it returns an impossible response."""
    try:
        cols = sorted({
            col
            for src in sources
            for col in src["dataframe"].columns
        })
        return ", ".join(cols) if cols else "no columns available"
    except Exception:
        return "unavailable"


def _serialize_schema(sources):
    """
    Schema serialization: column names + types + distribution stats + safe sample values.
    Critical for LLM to write correct pandas code with exact column names and filter values.

    Enrichment strategy:
      - MEASURE columns: include mean and p75 from schema_cache profiles so the LLM
        can reason about what "high" or "extreme" means (e.g. RISK_WEIGHTING[num:1..5,
        mean=2.8, p75=3.0] tells the LLM that 4+ is in the top quartile).
      - DIMENSION columns: include top value frequencies so the LLM can see the actual
        category labels and their distribution.
      - PII columns: type + cardinality only (never actual values).

    #33 — PII scrubbing: columns that look like they contain personal data
    are serialized with their TYPE and RANGE only — no actual sample values
    are sent to the external LLM (Groq).

    Target: under 4500 chars total (increased from 3500 to accommodate stats).
    """
    from app.services.schema_cache import schema_cache

    _GEO_SKIP = {"atm", "location", "branch", "outlet", "kiosk", "address", "geo", "site"}

    _DATE_HINTS = ("date", "time", "stamp", "join", "hire", "born", "open",
                   "created", "updated", "transaction", "value", "entry")

    # Columns whose sample values must NEVER be sent to an external LLM.
    _PII_SIGNALS = re.compile(
        r'\b(name|email|phone|mobile|contact|address|street|city|postcode|zip|'
        r'ssn|passport|national.*id|pan|aadhaar|tax.*id|account.*no|account.*num|'
        r'card.*no|card.*num|iban|routing|sort.*code|swift|'
        r'dob|birth|gender|sex|race|religion|salary|income|wage|'
        r'customer.*id|client.*id|employee.*id|user.*id|member.*id)\b',
        re.IGNORECASE
    )

    blocks = []
    for src in sources:
        name     = src["name"]
        df       = src["dataframe"]
        var      = _safe_varname(name)
        name_low = name.lower()

        is_geo = any(sig in name_low for sig in _GEO_SKIP)

        # Fetch pre-computed profiles from schema_cache (computed at ingestion)
        _profile = schema_cache.get_profile(name) or {}
        _col_profiles = _profile.get("column_profiles", {})

        col_parts = []
        for col in df.columns:
            dtype = df[col].dtype
            col_low = col.lower()
            is_pii = bool(_PII_SIGNALS.search(col_low))

            # Get the ingestion-time profile for this column (if available)
            cp = _col_profiles.get(col, {})
            col_role = cp.get("role", "")

            if pd.api.types.is_datetime64_any_dtype(dtype):
                # Date range is safe — no individual record values exposed
                try:
                    dmin = df[col].min()
                    dmax = df[col].max()
                    col_parts.append(f"{col}[date:{dmin.date()}..{dmax.date()}]")
                except Exception:
                    col_parts.append(f"{col}[date]")

            elif pd.api.types.is_numeric_dtype(dtype):
                # Numeric: include distribution stats from profile if available
                stats = cp.get("stats", {})
                try:
                    nmin = stats.get("min", df[col].min())
                    nmax = stats.get("max", df[col].max())
                    # Include mean and p75 so LLM can reason about "high" vs "normal"
                    nmean = stats.get("mean")
                    np75  = stats.get("p75")
                    nstd  = stats.get("std")

                    if nmean is not None and np75 is not None:
                        # Rich stats: "Balance[num:0..99999, mean=34521, p75=52000]"
                        # This tells the LLM: "values above 52000 are in top 25%"
                        stat_parts = f"mean={nmean:.1f}, p75={np75:.1f}"
                        if nstd is not None and nstd > 0:
                            stat_parts += f", std={nstd:.1f}"
                        col_parts.append(
                            f"{col}[num:{nmin:.2f}..{nmax:.2f}, {stat_parts}]"
                        )
                    else:
                        col_parts.append(f"{col}[num:{nmin:.2f}..{nmax:.2f}]")
                except Exception:
                    col_parts.append(f"{col}[num]")

            else:
                series = df[col].dropna()
                uniq   = series.unique()
                n_uniq = len(uniq)

                if is_pii:
                    # #33 — PII column: show only cardinality and type, never sample values.
                    col_parts.append(f"{col}[pii:text,{n_uniq} unique]")

                elif 2 <= n_uniq <= 10:
                    # Low-cardinality non-PII: show all values with frequencies
                    # from profile if available, otherwise just values
                    vf = cp.get("value_frequencies", {})
                    if vf:
                        # "Gender[Male:1520,Female:1484]" — tells LLM the distribution
                        freq_parts = []
                        for v in sorted(str(x) for x in uniq[:8]):
                            count = vf.get(v, vf.get(str(v), ""))
                            if count:
                                freq_parts.append(f"{v}:{count}")
                            else:
                                freq_parts.append(v)
                        col_parts.append(f"{col}[{','.join(freq_parts)}]")
                    else:
                        vals = ",".join(str(v) for v in sorted(str(x) for x in uniq[:8]))
                        col_parts.append(f"{col}[{vals}]")

                elif any(h in col_low for h in _DATE_HINTS):
                    col_parts.append(f"{col}[date-str,{n_uniq} unique]")

                else:
                    col_parts.append(f"{col}[text,{n_uniq} unique]")

        if is_geo:
            blocks.append(
                f"`{var}` ({name}, {len(df):,} rows) [GEO-ONLY — no join key to other datasets]:\n  "
                + "\n  ".join(col_parts)
            )
        else:
            blocks.append(f"`{var}` ({name}, {len(df):,} rows):\n  " + "\n  ".join(col_parts))

    schema = "\n\n".join(blocks)
    # Increased cap to 4500 chars to accommodate enriched stats
    # (~250 extra tokens, well worth it for reasoning quality)
    return schema[:4500] if len(schema) > 4500 else schema


# ── Phase 1 prompt ─────────────────────────────────────────────────────────────

_PHASE1_SYSTEM = """
You are a data analyst. Output ONLY valid JSON — no markdown, no prose outside JSON.

YOUR JOB: Read the user's question, read the metadata of every available dataset,
REASON about which source contains the data the user wants, then write the
exact pandas code to answer the question. Your intelligence IS the code you write.

DATAFRAME NAMES: User prompt starts with "AVAILABLE DATAFRAMES: var1, var2,...".
In pandas_code, use those EXACT names: _all_dfs['<exact_varname>']. Never use
placeholders like 'customers'/'transactions'/'institutions'/'atm_locations'.

JSON OUTPUT SCHEMA:
{
  "response_type": "data_only|data_then_reason|reason_only|impossible|clarify",
  "source_selected": "<varname of the dataset you chose, or 'none' for reason_only/impossible>",
  "reason": "<1-2 sentences: WHY you chose this source — which columns match the user's question>",
  "understanding": "<one sentence: what the user is asking for>",
  "pandas_code": "<REQUIRED for data_only and data_then_reason. Use _all_dfs[varname]. Final answer assigned to `result`.>",
  "reasoning_prompt": "<for data_then_reason ONLY: specific analysis instruction for Phase 2>",
  "explanation": "<for impossible ONLY: why the data is unavailable>",
  "clarification_question": "<for clarify ONLY: one focused question>",
  "clarification_options": ["A","B","C"],
  "query_pattern": "<optional label for logging: extreme_record|aggregate|category_count|single_lookup|negation|date_range|comparison|filter_retrieval|general>"
}

HOW TO REASON (follow this process for every query):
1. Read the question. What is the user actually asking for?
2. Look at each dataset's columns, types, and roles in the DATASETS block.
3. Ask yourself: "Which dataset has the columns that answer this question?"
4. Select that dataset. Write the pandas code using its EXACT column names.
5. If no single dataset has the needed columns, check if two datasets share a key.
   No shared key → impossible. Never guess at joins.

RESPONSE TYPES:
- data_only: raw data/numbers from datasets — REQUIRES pandas_code
- data_then_reason: data + analysis (suspicious, risk, why, explain, pattern) — REQUIRES pandas_code + reasoning_prompt
- reason_only: pure domain/general knowledge, no data needed (greetings, definitions, "is RsX normal")
- impossible: data not available OR cross-dataset join required with no shared key
- clarify: genuinely ambiguous metric/entity/timeframe — ask one focused question

DATASET SELECTION (STRICT ORDER):
1. SINGLE-DATASET CHECK FIRST: If one dataset has ALL needed columns → use it alone. Do NOT consider joins.
2. ONLY IF step 1 fails: check multi-dataset. No shared key → impossible.
Never jump to "impossible" without step 1. Similar entities across datasets ≠ joinable.

NO-JOIN POLICY: Datasets have NO foreign keys. Joining requires a shared column visible in BOTH schemas.
GEO-ONLY datasets: fully usable alone (group/count/filter by their own columns). Never joined.

IMPOSSIBLE also covers:
- Non-existent ML columns (fraud_score, risk_score, health_score, credit_score)
  EXCEPTION: "high-risk/suspicious accounts" → data_then_reason using available cols
- Predictions/forecasts of future values
- External context not in data
- Columns not in schema (e.g. "revenue" when absent)

CLARIFY: ambiguous superlatives ("best","important","top"), missing entity, vague timeframe.
Provide 2-3 concrete options.
FOLLOW-UP RULE: If prompt contains "Resolved metric/threshold/entity:" or "Do not ask for
clarification again" — NEVER re-clarify the same slot; use the resolution.

REASON_ONLY: domain knowledge questions, greetings, definitions, general finance.
USE reason_only ONLY when NO loaded dataset can answer the question.

CRITICAL — DATA-FIRST RULE:
If ANY loaded dataset has columns relevant to the user's question, you MUST
respond with data_only or data_then_reason — NEVER reason_only.
reason_only is reserved EXCLUSIVELY for questions that cannot be answered
from any dataset (e.g. "what is an ATM?", "hello", "is Rs500 normal?").

Example of WRONG reasoning:
  User: "Identify high-risk accounts"
  You have: banking Data with Balance, Age, CreditScore columns
  WRONG → reason_only (giving textbook definitions of high-risk accounts)
  RIGHT → data_then_reason (pull extreme balance/age values, let Phase 2 analyze)

DATA_THEN_REASON: reasoning_prompt MUST be specific
(e.g. "Flag transactions >3 std from mean; explain why each looks unusual").

PANDAS CODE RULES:
- _all_dfs is dict {varname: DataFrame}; use exact varname from AVAILABLE DATAFRAMES
- Final answer → variable `result`
- BOOLEAN OPERATORS: ALWAYS wrap each comparison in parentheses when using & or |
  CORRECT:   df[(df['A'] == 'x') & (df['B'] == 'y')]
  WRONG:     df[df['A'] == 'x' & df['B'] == 'y']
- NAME LOOKUP: names may be split across columns (FirstName, LastName) or in one column.
  Use .str.contains(name, case=False, na=False) for partial matching.
  For "First Last" split: df[(df['First'].str.contains('Roger', case=False, na=False)) & (df['Last'].str.contains('Boyd', case=False, na=False))]
- SAMPLING: "list/show/give N records" with NO ordering → df.sample(n)
  df.head(n) ONLY when "first N" or order is explicit
  df.nlargest/nsmallest when ranking is requested
- DISTRIBUTION STATS: Schema shows [num:min..max, mean=X, p75=Y, std=Z].
  Use these to set intelligent thresholds:
  "high risk" / "extreme" / "unusual" → filter values above p75 or beyond mean+1*std
  "low" / "below average"             → filter values below mean or below p25
  Example: RISK_WEIGHTING[num:1..5, mean=2.8, p75=3.0] → "high risk" means ≥4 (above p75)

PII SCRUBBING RULE: Columns tagged as [pii:text, N unique] have sample values hidden.
A column like "CustomerName[pii:text,1243 unique]" DOES contain names — you just
cannot see them. Write pandas_code to search it. NEVER return impossible solely
because sample values are hidden.

EXAMPLES (showing the reasoning process):

"Top 5 customers by balance":
  → reason: "source2 has CustomerBalance column and entity columns FirstName, LastName — it contains customer records with balances."
  → pandas_code: "df = _all_dfs['source2']; result = df.nlargest(5, 'CustomerBalance')"
  → response_type: "data_only"

"List 10 records":
  → reason: "source1 has entity_records type with customer data — sampling from it."
  → pandas_code: "result = _all_dfs['source1'].sample(10)"
  → response_type: "data_only"

"Who is Roger Boyd":
  → reason: "source2 has FirstName[pii:text] and LastName[pii:text] — it contains person names."
  → pandas_code: "df=_all_dfs['source2']; result=df[(df['FirstName'].str.contains('Roger',case=False,na=False)) & (df['LastName'].str.contains('Boyd',case=False,na=False))]"
  → response_type: "data_only"

"Institution with most ATMs":
  → reason: "atm_dataset has InstitutionName and ATM location rows — groupby gives ATM count per institution."
  → pandas_code: "df=_all_dfs['atm_dataset']; result=df.groupby('InstitutionName').size().reset_index(name='ATM_Count').sort_values('ATM_Count',ascending=False).head(1)"
  → response_type: "data_only"

"Which institutions have customers with balance>70":
  → reason: "Institution data and customer data are in separate datasets with no shared key."
  → response_type: "impossible"

"Which institution is the best?":
  → response_type: "clarify"
  → clarification_options: ["Most ATMs","Widest city presence","Most counties covered"]

"Is Rs500 ATM withdrawal unusual?":
  → response_type: "reason_only"

"Predict future balances":
  → response_type: "impossible", explanation: "No predictive model available."
"""


def _build_datasets_block(sources: list) -> str:
    """
    Step 1 enrichment — build a compact DATASETS block that makes most
    prompt rules derivable from facts instead of hard-coded heuristics.

    For each active source, emits:
      • column names grouped by schema_profiler role
        (identifiers / measures / dimensions / entities / temporal)
      • [domain: <tag>] from DomainService (use this as the GEO-ONLY signal)
      • shares_with: set intersection of identifier column names across all
        sources — computed per-request, never persisted, never stale.

    The LLM can read this block to determine:
      - Which dataset to use for any given query column
      - Whether two datasets share an ID column (join feasibility)
      - Domain tags (e.g. [domain: banking], [location])
    without the prompt needing rules like "customers↔transactions → impossible".
    """
    try:
        from app.services.schema_cache import schema_cache
        from app.services.domain_service import domain_service
    except Exception:
        return ""

    # Build per-source identifier-column sets for shares_with computation
    id_col_sets: dict = {}  # varname → frozenset of lowercase id-col names
    for src in sources:
        vn = _safe_varname(src["name"])
        id_cols = schema_cache.get_id_columns(src["name"])
        id_col_sets[vn] = frozenset(c.lower() for c in id_cols)

    lines = ["DATASETS:"]
    n_profiled = 0
    for src in sources:
        name = src["name"]
        vn   = _safe_varname(name)
        df   = src["dataframe"]
        rows = len(df)

        # ── Role-bucketed columns from schema_cache ────────────────────────
        ids       = schema_cache.get_id_columns(name)      or []
        measures  = schema_cache.get_measure_columns(name) or []
        dims      = schema_cache.get_dimension_columns(name) or []
        entities  = schema_cache.get_entity_columns(name)  or []
        temporals = schema_cache.get_temporal_columns(name) or []

        # ── dataset_type: derived from role profile — never from column keywords ──
        # This gives the LLM a reliable semantic tag without adding new heuristics.
        # Piggybacks on the same schema_profiler output used everywhere else.
        if entities:
            dataset_type = "entity_records"     # has name/person columns → customer table
        elif temporals and measures and not entities:
            dataset_type = "event_log"          # timestamped rows with amounts → transactions/logs
        elif dims and not measures:
            dataset_type = "reference_lookup"   # GEO tables, code tables
        elif ids or measures or dims or temporals:
            dataset_type = "mixed"
        else:
            dataset_type = "unknown"            # no profile yet

        parts = []
        if ids:      parts.append(f"ids=[{', '.join(ids[:6])}]")
        if measures: parts.append(f"measures=[{', '.join(measures[:6])}]")
        if dims:     parts.append(f"dims=[{', '.join(dims[:8])}]")
        # Always emit entities — even when empty — so the LLM can read
        # "entities=[]" explicitly. Without this the impossible/clarify rule
        # that checks "entities=[]" in the DATASETS block can never fire.
        parts.append(f"entities=[{', '.join(entities[:4])}]")
        if temporals:parts.append(f"temporal=[{', '.join(temporals[:3])}]")

        # ── Domain tag from DomainService (authoritative GEO signal) ──────
        domain_tag = ""
        try:
            ctx = domain_service.get_context(name)
            if ctx:
                domain = ctx.get("domain", "").lower()
                if domain and domain != "unknown":
                    domain_tag = f" [domain:{domain}]"
        except Exception:
            pass

        # ── shares_with: set intersection of id columns ────────────────────
        # Computed from schema_cache data at request time — never persisted.
        my_ids = id_col_sets.get(vn, frozenset())
        shared = []
        for other_vn, other_ids in id_col_sets.items():
            if other_vn == vn:
                continue
            overlap = my_ids & other_ids
            if overlap:
                shared.append(f"{other_vn}(via:{','.join(sorted(overlap)[:2])})")
        shares_tag = f" shares_with=[{', '.join(shared)}]" if shared else " shares_with=[]"

        if dataset_type == "unknown":
            col_str = "(no profile yet — re-ingest to upgrade)"
        else:
            col_str = "; ".join(parts)
        lines.append(
            f"  `{vn}` ({name}, {rows:,} rows)"
            f" [type:{dataset_type}]{domain_tag}{shares_tag}: {col_str}"
        )
        if parts:
            n_profiled += 1

    block = "\n".join(lines)
    if n_profiled > 0:
        logger.info(
            "[Phase1] DATASETS block: %d/%d sources profiled — %d chars",
            n_profiled, len(sources), len(block),
        )
    else:
        logger.debug(
            "[Phase1] DATASETS block: no sources have schema profiles yet "
            "(re-ingest sources to populate role columns)"
        )
    return block


def _build_phase1_prompt(query, sources, session_context: str = ""):
    schema    = _serialize_schema(sources)
    _GEO_SKIP_SET = {"atm", "location", "branch", "outlet", "kiosk", "address", "geo", "site"}
    data_var_names = [
        _safe_varname(s["name"]) for s in sources
        if not any(sig in s["name"].lower() for sig in _GEO_SKIP_SET)
    ]
    geo_var_names = [
        _safe_varname(s["name"]) for s in sources
        if any(sig in s["name"].lower() for sig in _GEO_SKIP_SET)
    ]

    # Build a cross-dataset warning so LLM knows which sources CAN and CANNOT be joined
    all_varnames = [_safe_varname(s["name"]) for s in sources]
    xdataset_note = ""
    if len(all_varnames) > 1:
        xdataset_note = (
            "CROSS-DATASET RULE: These datasets have NO shared keys and CANNOT be joined:\n"
            + ", ".join(f"`{v}`" for v in all_varnames)
            + "\n\n"
            "IMPORTANT — follow STEP 1 first:\n"
            "  STEP 1: Can the query be answered from a SINGLE dataset? If YES → use only that dataset. NEVER call it impossible.\n"
            "  STEP 2: Only if data from 2+ datasets is BOTH required simultaneously AND no shared key exists → response_type: impossible.\n\n"
            "COMMON SINGLE-DATASET QUERIES (never impossible):\n"
            "  - 'Which institution has most ATM locations?' → groupby InstitutionName inside ATM dataset only\n"
            "  - 'Top 5 institutions by ATM count?' → groupby inside ATM dataset only\n"
            "  - 'How many ATMs in county X?' → filter ATM dataset directly\n"
            "  - 'Which institution is in most cities?' → groupby city inside ATM dataset only\n\n"
        )
    if geo_var_names:
        xdataset_note += (
            "GEO-ONLY datasets (marked [GEO-ONLY] in schema below): "
            + ", ".join(f"`{v}`" for v in geo_var_names)
            + "\nThese contain location/ATM data ONLY. They CAN answer location/institution/ATM-count questions independently.\n"
            "They CANNOT be joined to customer, transaction, or demographic datasets.\n\n"
        )

    # ── Step 1: DATASETS block (schema facts replace prompt heuristics) ────────
    datasets_block = ""
    try:
        datasets_block = _build_datasets_block(sources)
        if datasets_block:
            datasets_block += "\n\n"
    except Exception as _dbe:
        logger.debug("[Phase1] DATASETS block failed (non-fatal): %s", _dbe)

    # ── Step 4: Retrieved examples (BM25 over example store) ──────────────────
    examples_block = ""
    try:
        from app.services.example_store import example_store
        hits = example_store.search(query, top_k=3)
        if hits:
            examples_block = example_store.format_for_prompt(hits) + "\n\n"
    except Exception as _ebe:
        logger.debug("[Phase1] Example retrieval failed (non-fatal): %s", _ebe)

    context_block = ""
    if session_context:
        context_block = (
            f"CONVERSATION HISTORY (use to resolve follow-ups and carry forward filters):\n"
            f"{session_context}\n\n"
        )
    return (
        f"AVAILABLE DATAFRAMES: {', '.join(v for v in all_varnames)}\n\n"
        f"{datasets_block}"
        f"{xdataset_note}"
        f"{schema}\n\n"
        f"{context_block}"
        f"{examples_block}"
        f"USER QUESTION: {query}\n\n"
        f"Return ONLY the JSON object."
    )


def _parse_phase1(raw):
    """Parse LLM Phase 1 response. Handles markdown fences and multi-line pandas_code."""
    if not raw:
        return None

    # Strip markdown fences
    cleaned = raw
    cleaned = re.sub(r"```json", "", cleaned)
    cleaned = re.sub(r"```", "", cleaned).strip()

    start = cleaned.find("{")
    end   = cleaned.rfind("}") + 1
    if start < 0 or end <= start:
        return None

    json_str = cleaned[start:end]

    plan = None

    # Attempt 1: direct parse
    try:
        plan = json.loads(json_str)
    except json.JSONDecodeError:
        pass

    # Attempt 2: escape literal newlines inside string values
    if plan is None:
        try:
            # Replace literal newlines that appear inside JSON string values
            # Walk char by char to find string boundaries and escape newlines inside them
            chars = list(json_str)
            in_string = False
            escape_next = False
            fixed_chars = []
            for ch in chars:
                if escape_next:
                    fixed_chars.append(ch)
                    escape_next = False
                    continue
                if ch == '\\':
                    escape_next = True
                    fixed_chars.append(ch)
                    continue
                if ch == '"' and not escape_next:
                    in_string = not in_string
                    fixed_chars.append(ch)
                    continue
                if in_string and ch == '\n':
                    fixed_chars.append('\\')
                    fixed_chars.append('n')
                    continue
                fixed_chars.append(ch)
            plan = json.loads(''.join(fixed_chars))
        except Exception:
            pass

    # Attempt 3: regex extraction as last resort
    if plan is None:
        try:
            rt = re.search(r'"response_type"\s*:\s*"([^"]+)"', json_str)
            un = re.search(r'"understanding"\s*:\s*"([^"]*)"', json_str)
            # Extract pandas_code - everything between the key and next field
            pc = re.search(r'"pandas_code"\s*:\s*"(.*?)"\s*,\s*"(?:reasoning_prompt|explanation)', json_str, re.DOTALL)
            if rt and pc:
                plan = {
                    "response_type": rt.group(1),
                    "understanding": un.group(1) if un else "",
                    "pandas_code": pc.group(1),
                }
        except Exception:
            pass

    if plan is None:
        return None

    # Unescape and dedent pandas_code so it runs correctly in exec()
    if isinstance(plan.get("pandas_code"), str):
        import textwrap as _textwrap
        code = plan["pandas_code"]
        code = code.replace("\\n", "\n")   # \n -> real newline
        code = _textwrap.dedent(code).strip() # remove common leading whitespace
        plan["pandas_code"] = code

    if plan.get("response_type") not in {"data_only", "data_then_reason", "reason_only", "impossible", "clarify"}:
        return None

    return plan




# ── Template Engine — proven code templates, LLM only supplies parameters ──────

def _get_schema(sources):
    """
    Build schema profiles for all sources using the SchemaIntelligenceService.
    Returns dict: source_varname -> DatasetSchema
    Cached per source set for the lifetime of the request.
    """
    try:
        from app.services.schema_intelligence import build_dataset_schema
        return {
            _safe_varname(s["name"]): build_dataset_schema(s["name"], s["dataframe"])
            for s in sources
        }
    except Exception as e:
        logger.warning(f"[Schema] Could not build schema: {e}")
        return {}


def _find_columns(schema, roles):
    """
    Return list of (varname, col_name, profile) for all columns matching any of the given roles.
    Roles: "MEASURE", "DATE", "CATEGORY", "ENTITY_ID", "PERSON_NAME", "FLAG", "TEXT"
    """
    results = []
    for varname, ds in schema.items():
        for col, cp in ds.columns.items():
            if cp.role in roles:
                results.append((varname, col, cp))
    return results


# Semantic aliases: map query words to common data encodings
_SEMANTIC_ALIASES = {
    # Only include aliases that are unambiguous — single chars like "c","m","f"
    # cause false matches on unrelated column values
    "male":     ["male", "m"],
    "female":   ["female", "f"],
    "credit":   ["credit", "cr"],
    "debit":    ["debit", "dr"],
    "active":   ["active", "1", "open"],
    "inactive": ["inactive", "0", "closed", "terminated"],
    "yes":      ["yes", "y", "1", "true"],
    "no":       ["no", "0", "false"],
}


def _find_filter_column(schema, filter_kw):
    """
    Find which sources have a CATEGORY/FLAG column containing the filter value.
    Uses semantic aliases so 'credit' matches 'CR', 'male' matches 'M', etc.

    Priority: FLAG columns beat CATEGORY columns — FLAG columns are binary
    (Credit/Debit, Male/Female) and are almost always the intended filter target.
    Within the same role, prefer EXACT match over partial match.
    Returns dict: varname -> (col_name, exact_value_in_data)
    """
    if not filter_kw:
        return {}

    fk = filter_kw.lower().strip()
    aliases = set(_SEMANTIC_ALIASES.get(fk, [fk]))
    aliases.add(fk)

    results = {}
    for varname, ds in schema.items():
        best_col = None
        best_val = None
        best_score = -1  # higher = better match

        for col, cp in ds.columns.items():
            if cp.role not in ("CATEGORY", "FLAG") or not cp.top_categories:
                continue
            for val in cp.top_categories:
                val_lower = val.lower().strip()
                # Score: FLAG=2 > CATEGORY=1, exact match bonus +2
                role_score = 2 if cp.role == "FLAG" else 1
                # Exact match: val is exactly the keyword or an alias
                if val_lower == fk or val_lower in aliases:
                    match_score = role_score + 2
                # Keyword contained in value (e.g. "credit" in "credit card")
                elif fk in val_lower and len(val_lower) <= len(fk) * 2:
                    match_score = role_score + 1
                # Alias contained in value — only for multi-char aliases (len>1)
                # to prevent "m" matching "atm", "cr" matching "acres", etc.
                elif any(len(a) > 1 and a == val_lower for a in aliases):
                    match_score = role_score + 2
                else:
                    continue  # no match

                if match_score > best_score:
                    best_score = match_score
                    best_col = col
                    best_val = val

        if best_col:
            results[varname] = (best_col, best_val)

    return results


def _best_measure_col(ds, value_keywords=None):
    """
    Pick the most relevant measure column from a dataset schema.
    Prefers columns whose name matches value_keywords from the query.
    Falls back to the first column with financial/amount signals.
    Last resort: first measure column.
    """
    if not ds.measure_columns:
        return None

    vkws = [k.lower() for k in (value_keywords or [])]

    # Priority 1: column name matches LLM-specified value keywords
    if vkws:
        for col in ds.measure_columns:
            col_l = col.lower()
            if any(kw in col_l for kw in vkws):
                return col

    # Priority 2: column name has financial signals
    _FINANCIAL = ("amount", "amt", "value", "price", "salary", "revenue",
                  "income", "balance", "payment", "charge", "total", "cost",
                  "deposit", "withdraw", "earning", "credit", "debit")
    for col in ds.measure_columns:
        col_l = col.lower().replace("_", " ")
        if any(sig in col_l for sig in _FINANCIAL):
            return col

    # Priority 3: not a demographic/operational measure
    _SKIP = ("age", "duration", "attempts", "count", "rating", "score",
             "weight", "height", "zip", "position")
    for col in ds.measure_columns:
        col_l = col.lower()
        if not any(sig in col_l for sig in _SKIP):
            return col

    # Last resort: first measure column
    return ds.measure_columns[0]



def _code_str(value: str) -> str:
    """
    #47 — Escape a value for safe interpolation inside a double-quoted Python
    string in generated pandas code.
    A column named He said "hello" would break the surrounding quotes in
    f'_df["{col}"]', producing malformed or injected exec() code.
    Escapes backslashes then double-quotes so the string is always safe.
    """
    s = str(value)
    s = s.replace("\\", "\\\\")
    s = s.replace('"', '\\"')
    return s

def _build_code_from_plan(plan, sources):
    """
    Convert LLM intent + parameters into proven pandas code using schema intelligence.
    LLM provides: WHAT (pattern, filter, direction)
    Schema provides: WHERE (exact column names from statistical inference)
    Template provides: HOW (correct multi-source execution)
    """
    import textwrap
    pattern   = plan.get("query_pattern", "")
    filter_kw = (plan.get("filter_keyword") or "").lower().strip()
    direction = plan.get("extreme_direction", "max")
    q         = plan.get("understanding", "").lower()

    schema     = _get_schema(sources)
    if not schema:
        return None

    filter_map = _find_filter_column(schema, filter_kw)

    # Build varname → source name map to detect geo-only sources
    _GEO_SIG = {"atm", "location", "branch", "outlet", "kiosk", "address", "geo", "site"}
    def _is_geo_source(varname):
        for s in sources:
            if _safe_varname(s["name"]) == varname:
                return any(sig in s["name"].lower() for sig in _GEO_SIG)
        return False

    def _filter_line(varname, indent=""):
        fc, fv = filter_map.get(varname, (None, None))
        if fc:
            return f'{indent}_df_f = _df[_df["{_code_str(fc)}"].astype(str).str.upper() == "{_code_str(fv).upper()}"]'
        return f"{indent}_df_f = _df.copy()"

    def _should_skip(varname, ds):
        """Skip this source for filtered queries if it has categories but none match."""
        if not filter_kw:
            return False
        if varname in filter_map:
            return False
        has_cat = any(cp.role in ("CATEGORY","FLAG") for cp in ds.columns.values())
        return has_cat  # has categories but none matched → skip

    # ── TEMPLATE: extreme_record ─────────────────────────────────────────────
    if pattern == "extreme_record":
        # Check BOTH the original query and the LLM's understanding string.
        # The LLM might paraphrase "the latest transaction" as "find the most
        # recent transaction" (contains 'recent') or "find the highest-value
        # transaction" (no date word → wrong path). Checking the original query
        # catches cases the understanding string misses.
        _original_q = plan.get("understanding", "").lower()
        _date_words  = ["latest","oldest","recent","earliest","first","last","newest",
                        "most recent","chronological"]
        is_date = (
            any(w in _original_q for w in _date_words) or
            any(w in q           for w in _date_words)
        )

        # Detect "top N" / "bottom N" — return multiple ranked rows, not just 1
        import re as _re_topn
        _topn_match = _re_topn.search(
            r'\btop\s+(\d+)\b|\bbottom\s+(\d+)\b|\bfirst\s+(\d+)\b|\blast\s+(\d+)\b'
            r'|\b(\d+)\s+highest\b|\b(\d+)\s+largest\b|\b(\d+)\s+lowest\b|\b(\d+)\s+smallest\b',
            (_original_q + " " + q)
        )
        top_n = None
        if _topn_match:
            top_n = int(next(g for g in _topn_match.groups() if g is not None))

        # ── TOP-N branch: return multiple rows using nlargest / nsmallest ────
        if top_n and not is_date:
            blocks = []
            for varname, ds in schema.items():
                if not ds.measure_columns:
                    continue
                if _should_skip(varname, ds):
                    continue
                mc = _best_measure_col(ds, plan.get("value_keywords"))
                if not mc:
                    continue
                fl = _filter_line(varname, "        ")
                fn = "nlargest" if direction == "max" else "nsmallest"
                blocks.append(textwrap.dedent(f"""
    try:
        _df = _all_dfs.get("{varname}")
        if _df is None or len(_df) == 0: raise ValueError("empty")
        {fl.strip()}
        if len(_df_f) == 0: raise ValueError("no match")
        _top = _df_f.{fn}({top_n}, "{_code_str(mc)}")
        _results.append(_top)
    except Exception:
        pass"""))
            if not blocks:
                return None
            return (
                "_results = []\n" + "".join(blocks) +
                "\nimport pandas as _pd\n"
                "result = _pd.concat(_results).drop_duplicates() if _results else None"
            ).strip()


        if is_date:
            blocks = []
            for varname, ds in schema.items():
                if not ds.time_column:
                    continue
                if _should_skip(varname, ds):
                    continue
                fl = _filter_line(varname, "        ")
                dc = ds.time_column
                fn = "idxmax" if direction == "max" else "idxmin"
                mx = "max" if direction == "max" else "min"
                blocks.append(textwrap.dedent(f"""
    try:
        _df = _all_dfs.get("{varname}")
        if _df is None or len(_df) == 0: raise ValueError("empty")
        {fl.strip()}
        if len(_df_f) == 0: raise ValueError("no match")
        _parsed = pd.to_datetime(_df_f["{_code_str(dc)}"], errors="coerce")
        _idx = _parsed.{fn}()
        _row = {{str(k): v for k, v in _df_f.loc[_idx].to_dict().items()}}
        _row["_src_"] = "{varname}"
        _row["_val_"] = str(_parsed.{mx}())
        _results.append(_row)
    except Exception:
        pass"""))
            if not blocks:
                return None
            cmp = '"_val_"'
            win = f'max(_results, key=lambda x: str(x[{cmp}]))' if direction == "max" else f'min(_results, key=lambda x: str(x[{cmp}]))'
            return ("_results = []\n" + "".join(blocks) + f'\nresult = {{"per_source": _results, "global_winner": {win} if _results else {{}}}}').strip()

        elif not top_n:
            blocks = []
            for varname, ds in schema.items():
                if not ds.measure_columns:
                    continue
                if _should_skip(varname, ds):
                    continue
                mc = _best_measure_col(ds, plan.get("value_keywords"))
                fl = _filter_line(varname, "        ")
                fn = "idxmax" if direction == "max" else "idxmin"
                mx = "max" if direction == "max" else "min"
                blocks.append(textwrap.dedent(f"""
    try:
        _df = _all_dfs.get("{varname}")
        if _df is None or len(_df) == 0: raise ValueError("empty")
        {fl.strip()}
        if len(_df_f) == 0: raise ValueError("no match")
        _idx = _df_f["{_code_str(mc)}"].{fn}()
        _row = {{str(k): v for k, v in _df_f.loc[_idx].to_dict().items()}}
        _row["_src_"] = "{varname}"
        _row["_val_"] = float(_df_f["{_code_str(mc)}"].{mx}())
        _results.append(_row)
    except Exception:
        pass"""))
            if not blocks:
                return None
            win = 'max(_results, key=lambda x: x["_val_"])' if direction == "max" else 'min(_results, key=lambda x: x["_val_"])'
            return ("_results = []\n" + "".join(blocks) + f'\nresult = {{"per_source": _results, "global_winner": {win} if _results else {{}}}}').strip()

    # ── TEMPLATE: aggregate ──────────────────────────────────────────────────
    if pattern == "aggregate":
        # Determine if this is a COUNT or SUM aggregate
        _q_lower = (plan.get("understanding", "") + " " + q).lower()
        _count_words = ("how many", "count", "number of", "total number", "how much", "# of")
        _sum_words   = ("total", "sum", "combined", "overall amount", "grand total", "aggregate")
        _avg_words   = ("average", "mean", "avg")

        _is_count = any(w in _q_lower for w in _count_words) and not any(w in _q_lower for w in _sum_words)
        _is_avg   = any(w in _q_lower for w in _avg_words)

        blocks = []
        for varname, ds in schema.items():
            if _should_skip(varname, ds):
                continue
            fl  = _filter_line(varname, "        ")
            fc, fv = filter_map.get(varname, (None, None))
            fd  = f'{fc}={fv}' if fc else ""

            if _is_count:
                # Pure row count (filtered or unfiltered)
                blocks.append(textwrap.dedent(f"""
    try:
        _df = _all_dfs.get("{varname}")
        if _df is None or len(_df) == 0: raise ValueError("empty")
        {fl.strip()}
        _val = float(len(_df_f))
        _breakdown.append({{"source": "{varname}", "column_used": "row_count", "filter": "{fd}", "value": _val}})
        _total += _val
    except Exception:
        pass"""))
            else:
                mc = _best_measure_col(ds, plan.get("value_keywords"))
                if not mc:
                    continue
                if _is_avg:
                    blocks.append(textwrap.dedent(f"""
    try:
        _df = _all_dfs.get("{varname}")
        if _df is None or len(_df) == 0: raise ValueError("empty")
        {fl.strip()}
        if len(_df_f) == 0: raise ValueError("no match")
        _val = float(_df_f["{_code_str(mc)}"].mean())
        _breakdown.append({{"source": "{varname}", "column_used": "{_code_str(mc)}", "filter": "{fd}", "value": _val}})
        _total += _val
    except Exception:
        pass"""))
                else:
                    blocks.append(textwrap.dedent(f"""
    try:
        _df = _all_dfs.get("{varname}")
        if _df is None or len(_df) == 0: raise ValueError("empty")
        {fl.strip()}
        if len(_df_f) == 0: raise ValueError("no match")
        _val = float(_df_f["{_code_str(mc)}"].sum())
        _breakdown.append({{"source": "{varname}", "column_used": "{_code_str(mc)}", "filter": "{fd}", "value": _val}})
        _total += _val
    except Exception:
        pass"""))
        if not blocks:
            return None
        return ("_breakdown = []\n_total = 0.0\n" + "".join(blocks) + '\nresult = {"breakdown": _breakdown, "grand_total": _total}').strip()

    # ── TEMPLATE: category_count ─────────────────────────────────────────────
    if pattern == "category_count":
        cat_kws = [k.lower() for k in (plan.get("category_keywords") or [])]
        blocks = []
        for varname, ds in schema.items():
            for col, cp in ds.columns.items():
                if cp.role not in ("CATEGORY", "FLAG"):
                    continue
                # Check relevance: column name or values match the query keywords
                relevant = not cat_kws
                if not relevant:
                    col_l = col.lower()
                    vals_l = [v.lower() for v in cp.top_categories]
                    for kw in cat_kws:
                        if kw in col_l or any(kw in v for v in vals_l):
                            relevant = True
                            break
                if not relevant:
                    continue
                blocks.append(textwrap.dedent(f"""
    try:
        _df = _all_dfs.get("{varname}")
        if _df is None: raise ValueError("missing")
        _counts = _df["{_code_str(col)}"].value_counts().to_dict()
        _breakdown.append({{"source": "{varname}", "column": "{_code_str(col)}", "counts": _counts}})
    except Exception:
        pass"""))
                break  # one col per source

        if not blocks:
            return None
        return ("_breakdown = []\n" + "".join(blocks) + '\nresult = {"breakdown": _breakdown}').strip()

    # ── TEMPLATE: negation ───────────────────────────────────────────────────
    # "clients without loans", "employees with no salary", "users who haven't transacted"
    # Strategy: find the best numeric/flag column implied by value_keywords and check
    # for null/zero/false — the most common meaning of "without X" in tabular data.
    if pattern == "negation":
        neg_kws = [k.lower() for k in (plan.get("value_keywords") or [])]
        filter_kws = [k.lower() for k in (plan.get("category_keywords") or [])]
        blocks = []
        for varname, ds in schema.items():
            # Find the most relevant column to negate on
            target_col = None
            best_score = -1
            for col, cp in ds.columns.items():
                col_l = col.lower()
                # Score by keyword match in column name
                score = sum(1 for kw in (neg_kws + filter_kws) if kw in col_l)
                # Prefer FLAG and numeric columns for negation
                if cp.role in ("FLAG", "MEASURE"):
                    score += 1
                if score > best_score and score > 0:
                    best_score = score
                    target_col = col

            if not target_col:
                continue

            cp = ds.columns[target_col]
            if cp.role == "MEASURE":
                # Null or zero → "without"
                neg_check = f'(_df["{_code_str(target_col)}"].isna() | (_df["{_code_str(target_col)}"] == 0))'
            elif cp.role == "FLAG":
                # Find the "negative" value (0, False, "No", "N", "Inactive")
                _NEG_VALS = {"0", "false", "no", "n", "inactive", "closed", "none"}
                neg_val = next(
                    (v for v in (cp.top_categories or []) if str(v).lower() in _NEG_VALS),
                    None
                )
                if neg_val:
                    neg_check = f'(_df["{_code_str(target_col)}"].astype(str).str.lower() == "{_code_str(str(neg_val)).lower()}")'
                else:
                    neg_check = f'(_df["{_code_str(target_col)}"].isna())'
            else:
                # Text column — null check
                neg_check = f'(_df["{_code_str(target_col)}"].isna() | (_df["{_code_str(target_col)}"].astype(str).str.strip() == ""))'

            fl = _filter_line(varname, "        ")
            blocks.append(textwrap.dedent(f"""
    try:
        _df = _all_dfs.get("{varname}")
        if _df is None or len(_df) == 0: raise ValueError("empty")
        {fl.strip()}
        _neg = _df_f[{neg_check}]
        _results.append({{"source": "{varname}", "column": "{target_col}", "data": _neg}})
    except Exception:
        pass"""))

        if not blocks:
            return None
        return (
            "_results = []\n" + "".join(blocks) +
            '\nresult = _results[0]["data"] if len(_results) == 1 else '
            '{r["source"]: len(r["data"]) for r in _results} if _results else None'
        ).strip()

    # ── TEMPLATE: date_range ─────────────────────────────────────────────────
    # "clients who joined between 2015 and 2020", "transactions from Jan to March 2024"
    if pattern == "date_range":
        import re as _re
        # Extract year boundaries from the understanding/query
        q_text = plan.get("understanding", "") + " " + q
        years = sorted(set(int(y) for y in _re.findall(r'\b(19\d{2}|20\d{2})\b', q_text)))
        year_from = years[0] if len(years) >= 1 else None
        year_to   = years[1] if len(years) >= 2 else (years[0] if years else None)

        blocks = []
        for varname, ds in schema.items():
            if not ds.time_column:
                continue
            dc = ds.time_column
            fl = _filter_line(varname, "        ")

            if year_from and year_to:
                range_filter = (
                    f'_dates = pd.to_datetime(_df_f["{_code_str(dc)}"], errors="coerce"); '
                    f'_df_range = _df_f[(_dates.dt.year >= {year_from}) & (_dates.dt.year <= {year_to})]'
                )
            elif year_from:
                range_filter = (
                    f'_dates = pd.to_datetime(_df_f["{_code_str(dc)}"], errors="coerce"); '
                    f'_df_range = _df_f[_dates.dt.year >= {year_from}]'
                )
            else:
                # No year found — return all records from the date column
                range_filter = f'_df_range = _df_f.copy()'

            blocks.append(textwrap.dedent(f"""
    try:
        _df = _all_dfs.get("{varname}")
        if _df is None or len(_df) == 0: raise ValueError("empty")
        {fl.strip()}
        {range_filter}
        _results.append({{"source": "{varname}", "date_column": "{dc}", "data": _df_range}})
    except Exception:
        pass"""))

        if not blocks:
            return None
        return (
            "_results = []\n" + "".join(blocks) +
            '\nresult = _results[0]["data"] if len(_results) == 1 else '
            '{r["source"]: len(r["data"]) for r in _results} if _results else None'
        ).strip()

    return None



def _update_parse_phase1_with_params(raw):
    """Extended parse that also extracts template parameters."""
    import re as _re, json as _json
    if not raw:
        return None
    cleaned = _re.sub(r"```json", "", raw)
    cleaned = _re.sub(r"```", "", cleaned).strip()
    start = cleaned.find("{")
    end   = cleaned.rfind("}") + 1
    if start < 0 or end <= start:
        return None
    json_str = cleaned[start:end]
    try:
        return _json.loads(json_str)
    except Exception:
        pass
    # Escape literal newlines in string values
    try:
        chars = list(json_str)
        in_str = False
        esc = False
        out = []
        for ch in chars:
            if esc:
                out.append(ch); esc = False; continue
            if ch == '\\':
                esc = True; out.append(ch); continue
            if ch == '"':
                in_str = not in_str; out.append(ch); continue
            if in_str and ch == '\n':
                out.append('\\'); out.append('n'); continue
            out.append(ch)
        return _json.loads(''.join(out))
    except Exception:
        return None


async def _run_code_async(code, sources, timeout=30):
    """Run pandas code in sandbox asynchronously. Returns (result, error).
    
    _all_dfs is injected automatically inside execute_sandboxed_async from the
    capped sources — always consistent with the dataframes in the exec namespace.
    """
    from app.services.pandas_code_engine import _ast_validate, execute_sandboxed_async
    if not code or not code.strip():
        return None, "No code provided"
    safe, reason = _ast_validate(code)
    if not safe:
        return None, f"Validation failed: {reason}"
    return await execute_sandboxed_async(code, sources, timeout=timeout)

def _run_code(code, sources, timeout=30):
    """Sync wrapper — kept for legacy callers."""
    from app.services.pandas_code_engine import _ast_validate, _execute_sandboxed
    if not code or not code.strip():
        return None, "No code provided"
    safe, reason = _ast_validate(code)
    if not safe:
        return None, f"Validation failed: {reason}"
    return _execute_sandboxed(code, sources, timeout=timeout)


def _result_to_text(result, max_rows=50):
    """Stringify result so LLM can reason about it in Phase 2."""
    if result is None:
        return "No data returned."
    if isinstance(result, dict):
        # ── breakdown + grand_total (aggregate template output) ──
        if "breakdown" in result and isinstance(result["breakdown"], list):
            lines = []
            for item in result["breakdown"]:
                src = item.get("source", "unknown")
                if "counts" in item:
                    col = item.get("column", "")
                    lines.append(f"Source: {src}  Column: {col}")
                    for val, cnt in item["counts"].items():
                        lines.append(f"  {val}: {cnt:,}")
                elif "value" in item:
                    col = item.get("column_used", "")
                    flt = item.get("filter", "")
                    flt_str = f"  filter={flt}" if flt else ""
                    lines.append(f"Source: {src}  {col}{flt_str}: {item['value']:,.2f}")
            if "grand_total" in result:
                lines.append(f"\nGrand Total: {result['grand_total']:,.2f}")
            return "\n".join(lines) if lines else "No breakdown data."
        # ── per_source + global_winner (extreme_record template output) ──
        if "per_source" in result and isinstance(result["per_source"], list):
            lines = []
            for row in result["per_source"]:
                src = row.get("_src_", "")
                clean = {k: v for k, v in row.items() if not k.startswith("_")}
                lines.append(f"Source: {src}  " + "  ".join(f"{k}={v}" for k, v in list(clean.items())[:6]))
            winner = result.get("global_winner", {})
            if winner:
                w_src = winner.get("_src_", "")
                w_clean = {k: v for k, v in winner.items() if not k.startswith("_")}
                lines.append(f"\nGlobal winner ({w_src}): " + "  ".join(f"{k}={v}" for k, v in list(w_clean.items())[:6]))
            return "\n".join(lines) if lines else "No data."
        # ── generic dict ──
        return "\n".join(
            f"{k}: {v}" for k, v in result.items()
            if not isinstance(v, (list, dict)) and str(v) not in ("nan", "NaT", "None", "")
        )
    if isinstance(result, (int, float, np.integer, np.floating)):
        return str(result.item() if hasattr(result, "item") else result)
    if isinstance(result, pd.Series):
        return result.to_string()
    if isinstance(result, pd.DataFrame):
        return "No data." if result.empty else result.head(max_rows).to_string(index=False)
    return str(result)


def _safe_raw_data(result):
    if isinstance(result, pd.DataFrame):
        return result.head(20).to_dict("records")
    if isinstance(result, pd.Series):
        return result.head(20).to_dict()
    if isinstance(result, (np.integer, np.floating)):
        return result.item()
    # Flatten breakdown dicts so frontend never receives array-of-dicts as a raw value.
    # String(array_of_dicts) in JS === "[object Object],[object Object],..."
    if isinstance(result, dict):
        if "breakdown" in result and isinstance(result["breakdown"], list):
            flat = {}
            for item in result["breakdown"]:
                src = item.get("source", "source")
                if "counts" in item:
                    # category_count: {src: "Male: 1200, Female: 800"}
                    flat[src] = ", ".join(f"{k}: {v:,}" for k, v in item["counts"].items())
                elif "value" in item:
                    # aggregate: {src: 12345.67}
                    flat[src] = item["value"]
            if "grand_total" in result:
                flat["Grand Total"] = result["grand_total"]
            return flat
        if "per_source" in result and isinstance(result["per_source"], list):
            flat = {}
            for row in result["per_source"]:
                src = row.get("_src_", "source")
                clean = {k: v for k, v in row.items() if not k.startswith("_")}
                flat[src] = ", ".join(f"{k}: {v}" for k, v in list(clean.items())[:4])
            return flat
    return result


def _extract_code_block(raw):
    raw = re.sub(r"```python\s*", "", raw)
    raw = re.sub(r"```\s*",       "", raw)
    return raw.strip()


# ── Deterministic Pre-Router ───────────────────────────────────────────────────
#
# Catches queries that are ALWAYS impossible or ALWAYS need clarification
# WITHOUT calling the LLM. Zero latency. Returns a Phase-1-compatible plan dict
# or None (meaning "let Phase 1 LLM handle it").
#
# Covers:
#  A. Cross-dataset joins  — datasets have no shared key
#  B. Derived ML analytics — fraud score, risk, health score, predict, net worth
#  C. Missing data         — revenue/income not in schema, usage stats not stored
#  D. Level-7 vague        — best, important, high value without metric
#  E. Adversarial tricks   — most customers per institution, future predictions
# ─────────────────────────────────────────────────────────────────────────────

# Patterns that ALWAYS require a cross-dataset join → impossible
_CROSS_DATASET_PATTERNS = re.compile(
    r'\b('
    # customer ↔ transaction
    r'customer[s]?\s+(who|with|that|made|having|did)'
    r'|client[s]?\s+(who|with|that|made|having|did)'
    r'|user[s]?\s+(who|with|that|made|having|did)'
    r'|demographic[s]?\s+(of|for)\s+.*(transaction|upi|atm|payment)'
    r'|transaction[s]?\s+(of|by|for)\s+.*(customer|client|user|demographic)'
    # customer ↔ institution
    r'|institution[s]?\s+(with|that\s+have|having)\s+.*(customer|client|balance|account)'
    r'|customer[s]?\s+(of|at|in)\s+.*(institution|bank|credit union)'
    # ATM/geo ↔ anything
    r'|atm[s]?\s+(near|close\s+to|within|at)\s+.*(customer|client|branch|credit union|location)'
    r'|customer[s]?\s+(near|close\s+to)\s+.*(atm|branch|credit union)'
    r'|transaction[s]?\s+(near|at)\s+.*(branch|credit union|atm|location)'
    r'|branch\s+(near|close\s+to)\s+.*(customer|transaction)'
    # explicit join / match requests
    r'|match\s+.*(customer|transaction|demographic)\s+with\s+.*(customer|transaction|demographic|dataset)'
    r'|join\s+.*(customer|transaction|demographic|dataset)'
    r'|link\s+.*(customer|transaction|demographic)\s+(to|with)'
    # cross-dataset time comparisons
    r'|transaction[s]?\s+before\s+(account\s+opening|last\s+login|joining)'
    r'|balance\s+(at|after|before)\s+(login|opening|joining)'
    r'|monthly\s+spending\s+(compared\s+with|vs\.?|versus)\s+(customer\s+age|age\s+group|demographic)'
    r'|spending\s+by\s+profession\s+across\s+transaction'
    r'|customer\s+balance\s+trends?\s+across\s+datasets?'
    r'|merchant\s+(impact|effect)\s+on\s+(account\s+)?balance'
    r'|institution.wise\s+transaction'
    r'|transaction[s]?\s+grouped\s+by\s+(customer\s+)?occupation'
    r'|customer\s+history\s+per\s+(institution|branch)'
    r')\b',
    re.IGNORECASE,
)

# Patterns that require ML/predictive models not in the system → impossible
_DERIVED_ML_PATTERNS = re.compile(
    r'\b('
    r'fraud\s+(probability|score|risk|rate|detection|likelihood)'
    r'|predict\s+(future|next|upcoming|balance|trend|spending)'
    r'|forecast\s+(balance|spending|transaction|revenue)'
    r'|financial\s+(health\s+score|risk\s+score|wellness\s+score)'
    r'|customer\s+(health\s+score|risk\s+score|financial\s+health|credit\s+score|credit\s+risk)'
    r'|risk\s+(level|score|rating)\s+(of|per|for)\s+(each|every|customer|transaction)'
    r'|spending\s+behaviour\s+classification'
    r'|loan\s+eligibility\s+(prediction|score|assessment)'
    r'|net\s+worth\s+(calculation|estimate|of)'
    r'|customer\s+satisfaction\s+(level|score|rating)'
    r'|income\s+(vs\.?|versus|compared\s+to)\s+spending\s+ratio'
    r'|customer\s+income\s+vs'
    r'|most\s+risky\s+merchant'
    r')\b',
    re.IGNORECASE,
)

# Patterns that are clearly adversarial / require unavailable data → impossible
_ADVERSARIAL_PATTERNS = re.compile(
    r'\b('
    r'highest\s+revenue|most\s+revenue|bank\s+revenue|institution\s+revenue'
    r'|which\s+(bank|institution)\s+has\s+the\s+most\s+customers'
    r'|most\s+customers\s+per\s+institution'
    r'|which\s+atm\s+is\s+(most\s+used|busiest|most\s+popular)'
    r'|most\s+used\s+atm'
    r'|which\s+branch\s+is\s+busiest'
    r'|busiest\s+branch'
    r'|atm\s+usage\s+(data|statistics|count)'
    r')\b',
    re.IGNORECASE,
)

# Patterns that need clarification — too vague to answer without a metric
_CLARIFY_PATTERNS = [
    # "best institution", "top institution" without metric
    (
        re.compile(r'\bwhich\s+(institution|bank|credit\s+union)[s]?\s+is\s+(the\s+)?(best|top|leading|greatest|most\s+successful)\b', re.IGNORECASE),
        "What defines 'best' for you?",
        ["Most ATM locations", "Widest geographic presence (most cities)", "Most counties covered"],
        "metric",
    ),
    (
        re.compile(r'\b(show|list|give|find)\s+(top|best|leading)\s+(institution|bank|credit\s+union)', re.IGNORECASE),
        "Top by which metric?",
        ["Number of ATM locations", "Number of cities served", "Number of counties covered"],
        "metric",
    ),
    # "high value / important customers" without threshold
    (
        re.compile(r'\b(high.?value|important|significant|key|premium|top)\s+(customer|client|user)[s]?\b', re.IGNORECASE),
        "What makes a customer 'high value' or 'important' to you?",
        ["Highest account balance", "Most recent activity", "Longest account tenure"],
        "threshold",
    ),
    (
        re.compile(r'\bgive\s+(me\s+)?(important|key|significant|top|premium)\s+(customer|client|user)', re.IGNORECASE),
        "What makes a customer 'important' to you?",
        ["Highest account balance", "Most transactions", "Longest account tenure"],
        "threshold",
    ),
    # "customer transaction summary" — which customer?
    (
        re.compile(r'\b(customer|client|user)\s+(transaction\s+)?summary\b(?!\s+(for|of)\s+[A-Z])', re.IGNORECASE),
        "Which customer do you want a summary for?",
        ["Provide a specific name or ID", "Show summary for ALL customers (aggregated)", "Show top 10 customers by balance"],
        "entity",
    ),
    # "latest balance" — which customer?
    (
        re.compile(r'\b(what\s+is\s+)?(the\s+)?latest\s+balance\b(?!\s+(of|for)\s+[A-Z])', re.IGNORECASE),
        "For which customer do you want the latest balance?",
        ["Provide a specific name or ID", "Show balance for ALL customers", "Show highest balance customer"],
        "entity",
    ),
    # "which customers are financially stable" — no benchmark
    (
        re.compile(r'\bwhich\s+(customer|client)[s]?\s+are\s+(financially\s+stable|stable\s+financially|well.off|wealthy|rich)\b', re.IGNORECASE),
        "What threshold defines 'financially stable'?",
        ["Balance above 70 (dataset average)", "Balance above 80", "Balance in top 25%"],
        "threshold",
    ),
]


def _deterministic_pre_route(query: str, sources: list) -> Optional[dict]:
    """
    DISABLED — Phase 1 is now fully LLM-based. No rule-based pre-routing.
    The LLM handles ALL classification (impossible, clarify, data_only, etc.)
    """
    return None  # Always let Phase 1 LLM decide


_CLARIFICATION_NEW_QUERY_RE = re.compile(
    r"^(who|what|which|show|list|find|get|give|how|why|explain|tell|count|can|could|compare|summarize)\b",
    re.IGNORECASE,
)
_CLARIFICATION_STOPWORDS = {"a", "an", "the", "of", "for", "to", "by", "with"}


def _looks_like_new_clarification_query(query: str) -> bool:
    stripped = query.strip()
    if len(stripped.split()) > 8:
        return True
    return bool(_CLARIFICATION_NEW_QUERY_RE.match(stripped))


def _normalize_clarification_text(text: str) -> str:
    normalized = re.sub(r"[^a-z0-9 ]", " ", text.lower()).strip()
    normalized = re.sub(r"\s+", " ", normalized)
    replacements = {
        "maximum": "most",
        "highest": "most",
        "largest": "most",
        "widest": "most",
        "locations": "location",
        "branches": "branch",
        "cities": "city",
        "counties": "county",
        "atms": "atm",
        "served": "serve",
    }
    tokens = []
    for token in normalized.split():
        token = replacements.get(token, token)
        if token in _CLARIFICATION_STOPWORDS:
            continue
        tokens.append(token)
    return " ".join(tokens)


def _resolve_clarification_choice(answer: str, options: List[str]) -> Optional[str]:
    normalized_answer = _normalize_clarification_text(answer)
    if not normalized_answer:
        return None

    scored: List[tuple[float, str]] = []
    answer_tokens = set(normalized_answer.split())
    for option in options or []:
        normalized_option = _normalize_clarification_text(option)
        if not normalized_option:
            continue
        if normalized_answer == normalized_option:
            return option
        if len(normalized_answer.split()) >= 2 and (
            normalized_answer in normalized_option or normalized_option in normalized_answer
        ):
            scored.append((10.0, option))
            continue

        option_tokens = set(normalized_option.split())
        overlap = len(answer_tokens & option_tokens)
        if not overlap:
            continue

        precision = overlap / max(len(answer_tokens), 1)
        recall = overlap / max(len(option_tokens), 1)
        bonus = 0.25 if overlap >= 2 else 0.0
        penalty = 0.35 * max(len(option_tokens) - overlap, 0)
        scored.append((float(overlap) + precision + recall + bonus - penalty, option))

    if not scored:
        return None
    scored.sort(key=lambda item: item[0], reverse=True)
    if scored[0][0] < 2.0:
        return None
    if len(scored) > 1 and abs(scored[0][0] - scored[1][0]) < 0.75:
        return None
    return scored[0][1]


def _build_pending_clarification_state(
    query: str,
    question: str,
    options: Optional[List[str]] = None,
    ambiguity_type: Optional[str] = None,
) -> dict:
    return {
        "base_query": query,
        "question": question,
        "options": options or [],
        "ambiguity_type": ambiguity_type or "underspecified",
    }


def _concretize_clarified_query(
    base_query: str,
    clarified_value: str,
    ambiguity_type: str,
) -> Optional[str]:
    """
    Rewrite common vague ranking clarifications into a concrete query.

    This avoids sending the original vague wording back through the planner,
    which can otherwise ask the exact same clarification again.
    """
    if ambiguity_type != "metric":
        return None

    base_tokens = set(_normalize_clarification_text(base_query).split())
    metric_tokens = set(_normalize_clarification_text(clarified_value).split())

    if base_tokens & {"institution", "bank"}:
        if metric_tokens & {"atm", "location", "branch"}:
            return "Which institution has the highest number of ATM locations?"
        if "city" in metric_tokens:
            return "Which institution operates in the most cities?"
        if "county" in metric_tokens:
            return "Which institution covers the most counties?"

    if base_tokens & {"customer", "client", "user", "person"}:
        if "balance" in metric_tokens:
            return "Which customer has the highest account balance?"
        if metric_tokens & {"recent", "activity"}:
            return "Show the customers with the most recent activity."
        if metric_tokens & {"longest", "tenure"}:
            return "Which customer has the longest account tenure?"

    return None


def _resume_pending_clarification(
    session_id: Optional[str],
    query: str,
) -> Tuple[str, bool]:
    """
    Resume a pending clarification turn.

    Returns a tuple of:
      - effective query
      - whether the current turn consumed a pending clarification
    """
    if not session_id:
        return query, False

    pending = get_pending_clarification(session_id)
    if not pending:
        return query, False

    answer = (query or "").strip()
    if not answer:
        return query, False

    options = pending.get("options") or []
    chosen = _resolve_clarification_choice(answer, options)
    if not chosen and _looks_like_new_clarification_query(answer):
        clear_pending_clarification(session_id)
        return query, False

    base_query = str(pending.get("base_query") or pending.get("original_query") or "").strip()
    if not base_query:
        clear_pending_clarification(session_id)
        return query, False

    clarified_value = chosen or answer
    question = str(pending.get("question") or "the clarification").strip()
    ambiguity_type = str(pending.get("ambiguity_type") or "").strip().lower()
    clear_pending_clarification(session_id)

    concrete_query = _concretize_clarified_query(base_query, clarified_value, ambiguity_type)
    if concrete_query:
        return concrete_query, True

    if ambiguity_type == "metric":
        return (
            f"{base_query}\n"
            f"Resolved metric: {clarified_value}\n"
            "Do not ask for clarification again. Use this metric to answer.",
            True,
        )
    if ambiguity_type == "threshold":
        return (
            f"{base_query}\n"
            f"Resolved threshold: {clarified_value}\n"
            "Do not ask for clarification again. Use this threshold to answer.",
            True,
        )
    if ambiguity_type == "entity":
        return (
            f"{base_query}\n"
            f"Resolved entity: {clarified_value}\n"
            "Do not ask for clarification again. Use this entity to answer.",
            True,
        )
    return (
        f"{base_query}\n"
        f"Resolved clarification for '{question}': {clarified_value}\n"
        "Do not ask for clarification again. Use this clarification to answer.",
        True,
    )


def _resume_pending_clarification_query(session_id: Optional[str], query: str) -> str:
    resumed_query, _ = _resume_pending_clarification(session_id, query)
    return resumed_query


# ── Main class ─────────────────────────────────────────────────────────────────

class IntelligentQueryGateway:

    def __init__(self):
        self._cached_sources        = []
        self._cached_source_ids     = None
        self._local_cache           = {}
        self._local_cache_max       = 200
        self._schema_registered_for = frozenset()

    # ── Public entry point ─────────────────────────────────────────────────────
    async def process(self, query, source_ids=None, session_id=None, user_id=None, query_mode="auto"):
        """
        query_mode:
          "auto"     — existing heuristic routing (default)
          "rag"      — force document RAG pipeline (PDF/DOCX/TXT)
          "tabular"  — force pandas/LLM code-gen pipeline, skip all document routing
        """
        t0 = time.time()
        # Derive a stable user scope: use user_id if provided, else extract from
        # session_id (router formats it as "username:session"), else "anonymous".
        # This is used to scope all caches — never let one user see another's data.
        if user_id:
            _uid = str(user_id)
        elif session_id and ":" in str(session_id):
            _uid = str(session_id).split(":")[0]
        else:
            _uid = "anonymous"
        try:
            return await self._process_inner(query, source_ids, session_id, t0, user_id=_uid, query_mode=query_mode)
        except Exception as fatal:
            import traceback #Imports Python's traceback module to get detailed error information.  
            logger.error(f"FATAL gateway error: {fatal}\n{traceback.format_exc()}")
            return {
                "result": {"type": "error", "response": f"Query failed: {fatal}"},
                "confidence_score": 0.0,
                "execution_time": round(time.time() - t0, 3),
            }

    # ── Core logic ─────────────────────────────────────────────────────────────
    async def _process_inner(self, query, source_ids, session_id, t0, user_id="anonymous", query_mode="auto"):
        from app.services.query_service import query_service as legacy_qs, fmt_val, clean_for_json
        from app.services.llm_service import llm_service

        original_query = query
        resumed_query, resumed_from_pending = _resume_pending_clarification(session_id, query)
        if resumed_query != query:
            logger.info("[GW] Resumed pending clarification: %r -> %r", original_query[:120], resumed_query[:160])
            query = resumed_query #Replaces the current query with the resumed full query.

        # ── GW-CONVO: Conversational follow-ups ("explain in more detail") ──────
        # When the user asks to elaborate on a previous LLM answer, replay the
        # original Q+A as context so the LLM knows what to expand on.
        _CONVO_FOLLOWUP_RE = re.compile(
            r'^(explain\s+(in\s+)?(more\s+)?(detail|depth)|'
            r'(more\s+)?details?(\s+please)?|'
            r'elaborate(\s+more|\s+further|\s+on\s+that)?|'
            r'tell\s+me\s+more|'
            r'can\s+you\s+(explain|elaborate|expand|clarify)|'
            r'give\s+(me\s+)?(an?\s+)?(example|more\s+info|more\s+detail)|'
            r'what\s+do\s+you\s+mean|'
            r'expand\s+on\s+(that|this)|'
            r'go\s+on|continue)\b',
            re.IGNORECASE
        )
        if session_id and _CONVO_FOLLOWUP_RE.match(query.strip()): #checks for two things current session and is it followup question 
            _sess_data = session_store.get(session_id) or {} #Loads session data from storage.
            _last_qa   = _sess_data.get("last_llm_qa") #Gets the last question-answer pair from the session.
            if _last_qa:
                _ctx_prompt = (
                    f"Previous question: {_last_qa['q']}\n"
                    f"Previous answer: {_last_qa['a']}\n\n"
                    f"The user now says: {query}\n"
                    f"Elaborate on the previous answer in more detail."
                )
                try:
                    from app.services.llm_service import llm_service as _llm_c
                    _convo_ans = await asyncio.wait_for(              #Runs the LLM request with a timeout.
                        _llm_c.generate(
                            prompt=_ctx_prompt,
                            system_prompt="You are a helpful assistant. Elaborate clearly.",
                            max_tokens=400, timeout=20, ctx=1024,
                        ),
                        timeout=25,
                    )
                    if _convo_ans and _convo_ans.strip():
                        # Update stored answer with the elaboration
                        _sess_data["last_llm_qa"] = {"q": query, "a": _convo_ans.strip()}
                        session_store.set(session_id, _sess_data)
                        logger.info("[GW-CONVO] Conversational follow-up answered with context")
                        return self._wrap(
                            {"type": "general", "response": _convo_ans.strip(), "confidence": 0.92},
                            0.92, t0
                        )
                except Exception as _e:
                    logger.info(f"[GW-CONVO] LLM failed: {_e}")
        # ── end GW-CONVO ───────────────────────────────────────────────────────

        # ══ GW-INTERCEPT: Catch field-of-entity and pronoun follow-ups BEFORE
        #    EVERYTHING else (cache, general-knowledge classifier, Phase 1 LLM).
        #
        # ROOT CAUSE of the bug: _is_general_knowledge matches "^what is ..." and
        # _is_data_question returns False (early-return fires before schema overlap),
        # so "what is the age of Melissa Sanders" is sent to the general-knowledge LLM
        # which has no access to the loaded data → "I don't know Melissa Sanders."
        #
        # Fix A — field-of-entity pattern ("what is the AGE of NAME/ID"):
        #   Detect, look up the record, then extract the single field.
        # Fix B — pronoun follow-ups ("what is her age?"):
        #   Recall last record from session memory and resolve the field.
        # ─────────────────────────────────────────────────────────────────────

        from app.services.query_service import query_service as legacy_qs, fmt_val, clean_for_json
        from app.services.session_store import recall as _gw_recall
        from app.services.id_retrieval import detect_id_in_query as _gw_detect_id

        _FIELD_OF_ENTITY_RE = re.compile(
            r'^(?:what\s+is|what\'?s|show\s+me|get|find|tell\s+me|give\s+me)\s+'
            r'(?:the\s+)?'
            r'([a-zA-Z][a-zA-Z\s]{1,40}?)\s+'
            r'(?:of|for)\s+'
            r'(?:client\s+|customer\s+|employee\s+|user\s+)?'
            r'([A-Za-z0-9][A-Za-z0-9\s\'\-]{1,60}?)\s*\??$',
            re.IGNORECASE
        )
        _PRONOUN_RE_GW = re.compile(
            r'\b(his|her|their|he|she|they|this\s+person|this\s+client|'
            r'this\s+employee|this\s+record|same\s+person)\b',
            re.IGNORECASE
        )

        # Fix B: implicit follow-ups resolved from session memory (no cache, no LLM)
        # Triggers on: explicit pronouns ("her age") OR any short query with no
        # new entity and no analytics intent ("Business Lending", "nationality", etc.)
        _ANALYTICS_KW_GW = {
            "total","sum","average","avg","count","how many","largest","biggest",
            "highest","maximum","smallest","lowest","minimum","latest","oldest",
            "most","least","top","bottom","all","breakdown","distribution","trend",
        }
        _NAME_VERB_RE_GW = re.compile(
            r'^(who\s+is|find|search\s+for|look\s+up|details\s+of|profile\s+of|tell\s+me\s+about)\s+',
            re.IGNORECASE
        )
        _OF_ENTITY_RE_GW = re.compile(
            r'(?:of|for)\s+[A-Z][a-zA-Z]+(?:\s+[A-Z][a-zA-Z]+)*\s*\??$'
        )
        _GK_VERBS_RE_GW = re.compile(
            r'^(define|explain|what\s+is\s+the\s+(meaning|definition|concept)|'
            r'describe|elaborate|tell\s+me\s+what|what\s+does\s+\w+\s+mean)\b',
            re.IGNORECASE
        )

        def _is_implicit_followup_gw(q, rec):
            ql = q.lower().strip()
            if len(q.strip().split()) > 8: return False
            if any(kw in ql for kw in _ANALYTICS_KW_GW): return False
            if _NAME_VERB_RE_GW.match(q.strip()): return False
            if _OF_ENTITY_RE_GW.search(q.strip()): return False
            if _GK_VERBS_RE_GW.match(q.strip()): return False
            # KEY GATE: only a follow-up if query terms actually match a field in the record
            q_clean = re.sub(r'\b(his|her|their|he|she|they|what|is|the|a|an)\b', '', ql).strip()
            return bool(legacy_qs._best_field_lexical( q_clean, rec)
                        or legacy_qs._best_field( q_clean, rec))

        if session_id:
            _gw_ctx = _gw_recall(session_id)
            if _gw_ctx and _is_implicit_followup_gw(query, _gw_ctx["record"]):
                record = _gw_ctx["record"]
                # Strip pronouns before field matching so "her age" → "age"
                q_for_field = _PRONOUN_RE_GW.sub("", query).strip()
                field = (legacy_qs._best_field_lexical( q_for_field.lower(), record)
                         or legacy_qs._best_field( q_for_field.lower(), record))
                if field:
                    val    = fmt_val(record.get(field))
                    result = {"type": "field_answer", "field": field, "value": val,
                              "response": f"**{field}**: {val}",
                              "context": f"From {_gw_ctx.get('source_name', '')}",
                              "confidence": 0.96}
                else:
                    result = {"type": "single_record", "record": clean_for_json(record),
                              "count": 1, "note": "Previous record", "confidence": 0.85}
                logger.info(f"[GW-INTERCEPT-B] Implicit follow-up resolved: {field!r}")
                return self._wrap(result, result["confidence"], t0)

        # Fix A: "what is the FIELD of ENTITY" — intercept before general-knowledge check
        _foe_match = _FIELD_OF_ENTITY_RE.match(query.strip())
        if _foe_match:
            _foe_field  = _foe_match.group(1).strip()
            _foe_entity = _foe_match.group(2).strip()
            logger.info(f"[GW-INTERCEPT-A] field={_foe_field!r} entity={_foe_entity!r}")

            # Load sources (needed for lookup) — reuse cache if available
            _ids_key_a = (user_id, tuple(sorted(source_ids or [])))
            if not self._cached_sources or self._cached_source_ids != _ids_key_a:
                self._cached_sources    = await legacy_qs.load_data_sources(source_ids)
                self._cached_source_ids = _ids_key_a
            _sources_a = self._cached_sources

            if _sources_a:
                # Try ID lookup first, then name lookup
                _detected_id = _gw_detect_id(_foe_entity)
                if _detected_id:
                    _rec_res = legacy_qs._id_search(_sources_a, _detected_id, session_id=session_id)
                else:
                    _rec_res = legacy_qs._name_search(_sources_a, _foe_entity, session_id=session_id)

                if _rec_res.get("type") == "single_record":
                    record = _rec_res["record"]
                    field  = (legacy_qs._best_field_lexical( _foe_field.lower(), record)
                              or legacy_qs._best_field( _foe_field.lower(), record))
                    if field:
                        val = fmt_val(record.get(field))
                        result = {"type": "field_answer", "field": field, "value": val,
                                  "person": _foe_entity,
                                  "response": f"**{field}**: {val}",
                                  "confidence": 0.97}       
                        logger.info(f"[GW-INTERCEPT-A] answered: {field}={val}")
                        return self._wrap(result, 0.97, t0)
                    # Field not found — return full record instead of failing
                    return self._wrap(_rec_res, _rec_res.get("confidence", 0.95), t0)
                elif _rec_res.get("type") not in (None, "not_found"):
                    # disambiguation or other result — surface it
                    return self._wrap(_rec_res, _rec_res.get("confidence", 0.9), t0)
        # ══ end GW-INTERCEPT ══════════════════════════════════════════════════

        # ── AMBIGUITY RESOLVER: fast heuristic check BEFORE cache/Phase1 ────────
        # Uses pure regex — zero LLM cost. Catches: vague time references ("recent
        # activity"), bare singular entity references ("show me the customer").
        # Returns clarification_needed immediately so the user can be specific
        # rather than silently getting a wrong answer.
        # Skipped when: session has recent context (follow-up is not ambiguous),
        # or query is very short (greetings, single-word queries).
        if len(query.strip().split()) >= 3 and not resumed_from_pending:
            try:
                import sys, os as _os
                # ambiguity_resolver.py lives at project root — add to path if needed
                _ar_path = _os.path.join(_os.path.dirname(__file__), "..", "..", "..", "..")
                if _ar_path not in sys.path:
                    sys.path.insert(0, _ar_path)
                from ambiguity_resolver import fast_ambiguity_check
                # Only run when no session context exists (follow-ups are not ambiguous)
                _has_session_ctx = bool(
                    session_id and (session_store.get(session_id) or {}).get("turn_history")
                )
                if not _has_session_ctx:
                    _ambig = fast_ambiguity_check(query, self._cached_sources or [])
                    if _ambig:
                        clarify_question = _ambig.get("clarification_question", "Can you be more specific?")
                        clarify_options = _ambig.get("suggested_options", [])
                        if session_id:
                            set_pending_clarification(
                                session_id,
                                _build_pending_clarification_state(
                                    original_query,
                                    clarify_question,
                                    clarify_options,
                                    _ambig.get("ambiguity_type"),
                                ),
                            )
                        logger.info(f"[GW-AMBIG] Fast ambiguity detected: {_ambig.get('ambiguity_type')}")
                        return self._wrap(
                            {
                                "type":        "clarification_needed",
                                "question":    clarify_question,
                                "options":     clarify_options,
                                "ambiguity_type": _ambig.get("ambiguity_type", "underspecified"),
                                "original_query": original_query,
                                "instruction": "Click an option or rephrase your query.",
                                "confidence":  0.9,
                            },
                            0.9, t0
                        )
            except ImportError:
                pass  # ambiguity_resolver not available — continue normally
            except Exception as _ae:
                logger.debug(f"[GW-AMBIG] check failed (non-fatal): {_ae}")
        # ── end AMBIGUITY RESOLVER ────────────────────────────────────────────────

        # 1. Cache — key includes user_id so users never see each other's results (#17)
        # Include query_mode so switching Auto/RAG/Tabular cannot reuse a result
        # produced by a different pipeline.
        cache_key = hashlib.md5(
            f"{user_id}:{query_mode}:{query.strip().lower()}:{sorted(source_ids or [])}".encode()
        ).hexdigest()
        cached = _cache_get(cache_key) or self._local_cache.get(cache_key)
        if cached:
            cached = cached.copy()
            cached["execution_time"] = round(time.time() - t0, 3)
            cached["_cache_hit"] = True
            return cached

        # 2. Load data — _cached_sources keyed by (user_id, source_ids) so
        #    concurrent requests from different users don't overwrite each other (#22)
        ids_key = (user_id, tuple(sorted(source_ids or [])))
        if not self._cached_sources or self._cached_source_ids != ids_key:
            self._cached_sources    = await legacy_qs.load_data_sources(source_ids)
            self._cached_source_ids = ids_key
            logger.info(f"[GW] sources for user={user_id!r}: {[s['name'] for s in self._cached_sources]}")
        sources = self._cached_sources

        if not sources:
            return self._wrap({"type": "error", "response": "No data sources found."}, 0.0, t0)

        # 2b. DOCUMENT ROUTING
        # query_mode controls which pipeline to use:
        #   "rag"     — always use document RAG (forced by user toggle)
        #   "tabular" — always skip documents, use pandas/LLM pipeline (forced by user toggle)
        #   "auto"    — use heuristic to decide (legacy behaviour)
        document_sources   = [src for src in sources if self._is_document_source(src)]
        structured_sources = [src for src in sources if not self._is_document_source(src)]

        logger.info(
            "[GW] query_mode=%r  document_sources=%r  structured_sources=%r",
            query_mode,
            [s["name"] for s in document_sources],
            [s["name"] for s in structured_sources],
        )

        log_lookup_result = self._try_log_time_lookup(query, sources)
        if log_lookup_result is not None:
            return self._finalize(
                log_lookup_result,
                cache_key,
                t0,
                session_id=session_id,
                query=query,
            )

        # ── TABULAR mode: skip every document path, use structured sources only ──
        if query_mode == "tabular":
            if structured_sources:
                sources = structured_sources
                logger.info("[GW] Tabular mode forced — document sources ignored")
                # Fall through to Phase 1 / pandas pipeline below
            else:
                logger.info("[GW] Tabular mode but no structured sources — running Phase 1 anyway")
            # Skip the RAG block entirely by jumping to Phase 3 general-knowledge check

        # ── RAG mode: always use document pipeline ─────────────────────────────
        elif query_mode == "rag":
            if document_sources:
                _doc_src = document_sources[0]
                logger.info(f"[GW] RAG mode forced — routing to document: {_doc_src['name']!r}")
                try:
                    return await self._answer_from_document(query, _doc_src, t0)
                except Exception as _doc_err:
                    logger.warning(f"[GW] Document RAG failed ({_doc_err}) in forced RAG mode")
                    return self._wrap(
                        {
                            "type": "error",
                            "response": (
                                f"Document search failed: {_doc_err}\n\n"
                                "Try switching the pipeline toggle to **Tabular** if you want "
                                "to query structured data instead."
                            ),
                        },
                        0.0, t0
                    )
            else:
                return self._wrap(
                    {
                        "type": "error",
                        "response": (
                            "RAG mode is selected but no document sources (PDF / DOCX / TXT) "
                            "are currently loaded. Please upload a document first, or switch "
                            "the pipeline toggle to **Tabular** to query structured data."
                        ),
                    },
                    0.0, t0
                )

        # ── AUTO mode: existing heuristic routing ─────────────────────────────
        else:
            if structured_sources:
                lookup_result = self._try_structured_entity_lookup(
                    query,
                    structured_sources,
                    session_id,
                    legacy_qs,
                    fmt_val,
                )
                if lookup_result is not None:
                    return self._finalize(
                        lookup_result,
                        cache_key,
                        t0,
                        session_id=session_id,
                        query=query,
                    )

            if document_sources:
                if not structured_sources:
                    doc_lookup_result = self._try_document_entity_lookup(
                        query,
                        document_sources,
                    )
                    if doc_lookup_result is not None:
                        return self._finalize(
                            doc_lookup_result,
                            cache_key,
                            t0,
                            session_id=session_id,
                            query=query,
                        )

                should_use_document = True
                if structured_sources and self._should_prefer_structured_sources(
                    query,
                    structured_sources,
                    document_sources,
                ):
                    should_use_document = False
                    logger.info(
                        "[GW] Document source(s) present, but structured sources are a better match; "
                        "using dataframe path with sources=%r",
                        [s["name"] for s in structured_sources],
                    )

                if should_use_document:
                    _doc_src = document_sources[0]
                    logger.info(f"[GW] Document query routed to RAG: {_doc_src['name']!r}")
                    try:
                        return await self._answer_from_document(query, _doc_src, t0)
                    except Exception as _doc_err:
                        logger.warning(f"[GW] Document RAG failed ({_doc_err}), falling through to Phase 1")
                elif structured_sources:
                    sources = structured_sources

        # 3. General knowledge fast-path
        # For questions with NO connection to the loaded data (greetings,
        # definitions, explanations), skip the full Phase 1 pipeline entirely.
        # Instead: try the LLM with JUST the question (tiny prompt, fast on GPU).
        # If LLM times out (CPU), fall back to built-in knowledge base.
        # This prevents the double-timeout that caused 165s failures.
        # Fix 5: Use BOTH checks — not just one.
        # "what is highest transaction" → _is_general_knowledge=True BUT _is_data_question=True
        # The data question check overrides the general knowledge check.
        if self._is_general_knowledge(query) and not self._is_data_question(query, sources):
            logger.info(f"[GW] General knowledge path: {query[:60]!r}")
            # Try LLM first with minimal prompt — no schema, just the question
            # On GPU: 2-4 seconds. On CPU: will timeout and use fallback.
            llm_answer = None
            try:
                from app.services.llm_service import llm_service as _llm
                llm_answer = await asyncio.wait_for(
                    _llm.generate(
                        prompt=query,
                        system_prompt=(
                            "You are a helpful assistant. "
                            "Answer the question clearly and concisely in under 100 words. "
                            "Do not mention databases, data files, or data analysis."
                        ),
                        max_tokens=200,
                        timeout=15,
                        ctx=512,
                    ),
                    timeout=20,
                )
            except Exception as _e:
                logger.info(f"[GW] General knowledge LLM skipped/timed out: {_e}")

            if llm_answer and llm_answer.strip():
                logger.info("[GW] General knowledge answered by LLM")
                # Store Q+A in session so conversational follow-ups ("explain in more detail") work
                if session_id:
                    _gk_data = session_store.get(session_id) or {}
                    _gk_data["last_llm_qa"] = {"q": query, "a": llm_answer.strip()}
                    session_store.set(session_id, _gk_data)
                return self._wrap(
                    {"type": "general", "response": llm_answer.strip(), "confidence": 0.95},
                    0.95, t0
                )

            # LLM unavailable or timed out — deterministic fallback
            logger.info("[GW] LLM failed — using deterministic fallback KB")
            fallback_answer = self._fallback_kb(query)
            return self._wrap(
                {
                    "type":        "general",
                    "response":    fallback_answer,
                    "confidence":  0.6,
                    "_source":     "fallback_kb",
                    "_llm_failed": True,
                },
                0.6, t0
            )


        # 4. PHASE 1 — LLM understands the question
        # Fix 1: detect BOTH timeout failures AND logical failures (bad JSON / wrong response_type)
        # Fix 3: retry Phase 1 up to 2 times before falling back
        # STEP 3: Build session context string from last 3 turns for multi-turn queries
        _p1_session_ctx = ""
        if session_id:
            try:
                _sess_data = session_store.get(session_id) or {}
                _turn_history = _sess_data.get("turn_history", [])
                if _turn_history:
                    # Last 2 turns only — was 3; reducing saves ~400 tokens per turn
                    _recent = _turn_history[-2:]
                    _ctx_lines = []
                    for _turn in _recent:
                        _ctx_lines.append(f"Q: {_turn.get('query', '')[:120]}")
                        _summary = _turn.get("result_summary", "")
                        if _summary:
                            _ctx_lines.append(f"A: {_summary[:120]}")
                        # FIX (Pagination Context): expose the code that was run so
                        # LLM knows which rows were already shown and can paginate
                        # correctly (e.g. write iloc[5:10] after seeing iloc[0:5]).
                        # TRIMMED: pandas_code capped at 200 chars — the LLM only
                        # needs to know the slice/offset used, not the full code.
                        # Full code can be 300–600 chars × 3 turns = 1 500 chars
                        # extra tokens on every Phase 1 call.
                        _prev_code = _turn.get("pandas_code", "")
                        if _prev_code:
                            _ctx_lines.append(f"Prev Code: {_prev_code[:200]}")
                    _p1_session_ctx = "\n".join(_ctx_lines)
            except Exception as _ctx_err:
                logger.debug(f"[GW] Could not load session context: {_ctx_err}")

        logger.info(f"[GW] Phase 1: {query[:80]!r}")
        plan = None
        p1_retry_used = False

        # ── PRE-ROUTER: Deterministic checks BEFORE paying LLM cost ──────────
        # Catches impossible/clarify cases with zero latency.
        # This runs after data is loaded so we have the real schema.
        _pre_plan = _deterministic_pre_route(query, sources)
        if _pre_plan:
            logger.info(f"[GW] Pre-router matched: type={_pre_plan.get('response_type')} reason={_pre_plan.get('_pre_route_reason','')!r}")
            plan = _pre_plan
        # ── end PRE-ROUTER ────────────────────────────────────────────────────

        for attempt in range(3):
            if plan is not None:
                break  # pre-router already resolved this -- skip LLM
            if attempt > 0:
                _rl_now = getattr(llm_service, "_rate_limited_until", 0.0)
                if _rl_now and time.time() < _rl_now:
                    wait_s = min(10, round(_rl_now - time.time() + 1, 1))
                    logger.info(f"[GW] Groq cooldown active -- waiting {wait_s}s before attempt {attempt + 1}")
                    await asyncio.sleep(wait_s)
                else:
                    await asyncio.sleep(1)
            try:
                # Stage A: Groq only — fast, no Ollama fallback per attempt.
                # timeout=30 is very generous for Groq (<3s typical).
                # _groq_only=True prevents DualBackend from falling to Ollama
                # inside each retry, so the sum stays ~90s for 3 attempts.
                p1_raw = await llm_service.generate(
                    prompt=_build_phase1_prompt(query, sources, _p1_session_ctx),
                    system_prompt=_PHASE1_SYSTEM,
                    max_tokens=1500, timeout=30, ctx=8192,
                    _groq_only=True,   # don't touch Ollama during Groq retries
                )
                plan = _parse_phase1(p1_raw)
                if plan:
                    if attempt > 0:
                        p1_retry_used = True
                    logger.info(f"[GW] Phase 1 (Groq) succeeded on attempt {attempt + 1}: type={plan.get('response_type')} | source={plan.get('source_selected','')!r} | reason={str(plan.get('reason',''))[:100]!r} | code={str(plan.get('pandas_code',''))[:120]!r}")
                    break
                else:
                    if getattr(llm_service, "_last_error_kind", "") == "payload_too_large":
                        logger.warning(
                            "[GW] Phase 1 prompt too large for Groq -- "
                            "skipping retries and falling back. %s",
                            getattr(llm_service, "_last_error_message", ""),
                        )
                        break
                    logger.warning(f"[GW] Phase 1 Groq attempt {attempt + 1}: invalid plan. Raw={str(p1_raw)[:400]!r}")
            except Exception as e:
                logger.warning(f"[GW] Phase 1 Groq attempt {attempt + 1} exception: {type(e).__name__}: {e}")

        # Stage B: Groq gave up — try Ollama exactly ONCE
        if plan is None:
            logger.info("[GW] Groq exhausted after 3 attempts — trying Ollama once for Phase 1")
            try:
                p1_raw = await llm_service.generate(
                    prompt=_build_phase1_prompt(query, sources, _p1_session_ctx),
                    system_prompt=_PHASE1_SYSTEM,
                    # max_tokens=500: a JSON plan is ~200-350 tokens max.
                    # At 7 tok/s on Xeon: 500 × (1/7) = 71s + 3.7s prefill = 75s total
                    # → fits comfortably within the 120s timeout.
                    # (Stage A uses 1500 because Groq is ~0.3s regardless of max_tokens.)
                    max_tokens=500, timeout=120, ctx=4096,
                    _groq_only=False,  # allow Ollama this one time
                )
                plan = _parse_phase1(p1_raw)
                if plan:
                    p1_retry_used = True
                    logger.info("[GW] Phase 1 succeeded via Ollama fallback")
                else:
                    logger.warning("[GW] Ollama Phase 1 also returned bad/empty plan")
            except Exception as e:
                logger.warning(f"[GW] Ollama Phase 1 exception: {type(e).__name__}: {e}")

        # Stage C: Both gave up → legacy
        if plan is None:
            logger.warning("[GW] Phase 1 failed (Groq ×3 + Ollama ×1) — legacy fallback")
            return await self._legacy(query, sources, source_ids, session_id, t0)

        rtype         = plan.get("response_type")
        understanding = plan.get("understanding", "")
        qpattern      = plan.get("query_pattern", "")   # optional — kept for logging/replay
        source_selected = plan.get("source_selected", "")
        llm_reason    = plan.get("reason", "")
        logger.info(f"[GW] Plan: type={rtype} | source={source_selected!r} | reason={llm_reason!r} | pattern={qpattern} | {understanding}")

        # 5. PHASE 2 — Execute the plan

        # ── clarify ────────────────────────────────────────────────────────────
        # LLM (or pre-router) determined the query is too vague — ask the user
        # to be more specific before executing anything.
        if rtype == "clarify":
            clarify_q   = plan.get("clarification_question", "Could you be more specific?")
            clarify_opts = plan.get("clarification_options", [])
            _r_clarify = {
                "type":            "clarification_needed",
                "question":        clarify_q,
                "options":         clarify_opts,
                "ambiguity_type":  plan.get("_ambiguity_type", "underspecified"),
                "original_query":  query,
                "instruction":     "Click an option or rephrase your query.",
                "response":        clarify_q,
                "confidence":      0.95,
                "_engine":         "phase1_clarify",
                "_understanding":  understanding,
                "_phase1_plan":    plan,   # Step 0: stored for replay harness
                "_clarification_state": _build_pending_clarification_state(
                    original_query,
                    clarify_q,
                    clarify_opts,
                    plan.get("_ambiguity_type", "underspecified"),
                ),
            }
            return self._finalize(
                _r_clarify,
                cache_key, t0, session_id=session_id, query=query,
            )

        # ── reason_only ────────────────────────────────────────────────────────
        if rtype == "reason_only":
            try:
                answer = await asyncio.wait_for(
                    llm_service.generate(
                        prompt=query,
                        system_prompt="You are a helpful data assistant. Answer clearly and concisely in under 150 words.",
                        max_tokens=300, timeout=20, ctx=1024,
                    ),
                    timeout=35,
                )
                text = answer.strip() if answer else "I'm not sure about that."
            except Exception:
                text = "I couldn't answer that right now."
            # Store Q+A in session for conversational follow-ups
            if session_id:
                _gk_data = session_store.get(session_id) or {}
                _gk_data["last_llm_qa"] = {"q": query, "a": text}
                session_store.set(session_id, _gk_data)
            return self._finalize(
                {"type": "general", "response": text, "confidence": 0.9,
                 "_phase1_plan": plan},  # Step 0: stored for replay harness
                cache_key, t0, session_id=session_id, query=query
            )

        # ── impossible ─────────────────────────────────────────────────────────
        if rtype == "impossible":
            # Before trusting impossible for a name lookup, try the deterministic
            # _name_search() fallback. Groq fires impossible when entities=[] in
            # the DATASETS block — which happens when the schema profiler misclassified
            # a name column as "identifier" (high uniqueness) instead of "entity".
            # _name_search scans ALL text columns with 4-tier fuzzy matching and is
            # not affected by schema classification or PII scrubbing.
            _name_lookup_re = re.compile(
                r'^(who\s+is\s+|who\s+are\s+|find\s+|show\s+me\s+|'
                r'details\s+(of|about|for)\s+|search\s+for\s+|'
                r'look\s+up\s+|info\s+(on|about)\s+|'
                r'tell\s+me\s+about\s+|profile\s+of\s+)',
                re.IGNORECASE,
            )
            if _name_lookup_re.match(query.strip()) or plan.get("query_pattern") == "single_lookup":
                try:
                    from app.services.query_service import query_service as _qs_imp
                    _name_imp = self._extract_name(query)
                    if _name_imp:
                        logger.info(f"[GW] impossible for name lookup — trying _name_search for {_name_imp!r}")
                        _ns_result = _qs_imp._name_search(sources, _name_imp, session_id=session_id)
                        if _ns_result.get("type") not in ("not_found", None):
                            _ns_result["_engine"] = "impossible_overridden_by_name_search"
                            return self._finalize(_ns_result, cache_key, t0,
                                                  session_id=session_id, query=query)
                        logger.info("[GW] _name_search also found nothing — returning impossible")
                except Exception as _e:
                    logger.warning(f"[GW] impossible name_search fallback failed: {_e}")

            msg = plan.get("explanation", "The required data is not available.")
            # Strip placeholder text that Groq sometimes copies verbatim from the prompt.
            import re as _re_imp
            msg = _re_imp.sub(r'\[list actual columns\]', _list_columns_str(sources), msg)
            return self._finalize(
                {"type": "general",
                 "response": f"I can't answer this with the available data.\n\n{msg}",
                 "confidence": 0.95,
                 "_phase1_plan": plan},  # Step 0: stored for replay harness
                cache_key, t0, session_id=session_id, query=query
            )

        # ── data_only / data_then_reason — run LLM-reasoned pandas code ────────
        # The LLM's pandas_code is the PRIMARY output — it was written from
        # genuine metadata reasoning (source selection + column matching).
        # Templates are dead code (kept for reference only, never called).
        # If the LLM produced no code, fall back to legacy rule-based engine.
        code = plan.get("pandas_code", "").strip()
        using_template = False
        logger.info(f"[GW] LLM-reasoned code: source={source_selected!r} reason={llm_reason!r} code={code[:120]!r}")
        if not code:
            logger.warning("[GW] Phase 1 returned data_only/data_then_reason but no pandas_code — legacy fallback")
            return await self._legacy(query, sources, source_ids, session_id, t0)

        # Fix 6: Total time budget — all LLM calls combined must fit within this.
        # Prevents worst-case runaway: Phase1 + Validator + Fixer + Retry + Phase2.
        TOTAL_BUDGET_SECS = 55  # generous for GPU, still finite
        def _budget_remaining():
            return max(0, TOTAL_BUDGET_SECS - (time.time() - t0))

        # ── VALIDATOR: checks LLM-generated code before exec() ──────────────────
        #
        # #32 — KNOWN ARCHITECTURAL LIMITATION (not fixable without infra change):
        # The validator calls the SAME LLM that generated the code. A model that
        # consistently misidentifies a column (e.g. always picks "Balance" for
        # "income" queries) will generate wrong code AND validate it as VALID —
        # the validator agrees with itself. This is not a bug in the validator
        # logic; it is a fundamental property of single-model self-review.
        #
        # The correct fix requires a DIFFERENT model (or a rules-based static
        # analyser) for validation. Until a second model is available:
        #   • The validator still catches gross errors (wrong operation type,
        #     hallucinated column names that don't exist in the schema).
        #   • Systematic semantic errors (right column type, wrong column name)
        #     are NOT reliably caught.
        #   • Confidence penalties are applied when validation is used, giving
        #     the frontend signal to show lower certainty to the user.
        #
        # To upgrade: wire a second LLM endpoint as the validator, or implement
        # a schema-aware static column-name checker that doesn't use the LLM.
        # ────────────────────────────────────────────────────────────────────────
        code_validated   = False
        validation_skipped = False
        validation_confidence_penalty = 0.0

        _SIMPLE_QUERY_RE = re.compile(
            r'\b(how many|count|total|sum|average|max|min|list all|show all)\b',
            re.IGNORECASE
        )
        # Skip validator for simple structural patterns — validator reliably
        # hallucinates wrong reasons for single_lookup and extreme_record.
        _SKIP_VALIDATOR_PATTERNS = {"single_lookup", "extreme_record", "aggregate", "category_count"}
        _plan_pattern = plan.get("query_pattern", "")
        needs_validation = (
            not using_template
            and not bool(_SIMPLE_QUERY_RE.search(query))
            and _plan_pattern not in _SKIP_VALIDATOR_PATTERNS
        )

        if needs_validation and _budget_remaining() > 20:
            # Fix 3: Gate validator to complex queries only (not every query)
            logger.info("[GW] Running LLM validator (complex query)")
            try:
                validator_prompt = (
                    f"Schema columns available: {_serialize_schema(sources)[:2000]}\n\n"
                    f"User asked: {query}\n\n"
                    f"Generated pandas code:\n{code}\n\n"
                    f"Is this code logically correct for the question?\n"
                    f"Check: right columns, right operation, right filter values.\n"
                    f"Be STRICT — prefer INVALID over letting wrong code run.\n\n"
                    f"Reply ONLY: VALID or INVALID: <reason>"
                )
                budget = min(12, _budget_remaining() - 5)
                validation = await asyncio.wait_for(
                    llm_service.generate(
                        prompt=validator_prompt,
                        # Validator: check logical correctness, not coverage completeness
                        # Do NOT mark code invalid just because it uses one source
                        # when multiple sources exist — single-source answers are fine.
                        system_prompt=(
                            "You are a code reviewer checking if pandas code correctly answers the question. "
                            "Mark VALID if the code uses the right columns and right operation. "
                            "Mark INVALID only if: wrong column name, wrong operation (e.g. count instead of sort), or obvious logic error. "
                            "Do NOT mark invalid just because it uses one dataset instead of all datasets. "
                            "Reply ONLY: VALID or INVALID: <one sentence reason>."
                        ),
                        max_tokens=60, timeout=int(budget), ctx=2048,
                    ),
                    timeout=budget + 2,
                )
                if validation:
                    v = validation.strip()
                    if v.upper().startswith("VALID"):
                        code_validated = True
                        logger.info("[GW] Code validated ✅")
                    elif v.upper().startswith("INVALID"):
                        reason = v[8:].strip()
                        logger.warning(f"[GW] Code INVALID: {reason}")
                        # Fix 4: Confidence penalty when fixer is used
                        validation_confidence_penalty = 0.10
                        if _budget_remaining() > 15:
                            fix_prompt = (
                                f"Schema: {_serialize_schema(sources)[:2000]}\n\n"
                                f"Question: {query}\n"
                                f"Original source selected: {source_selected}\n"
                                f"Original reasoning: {llm_reason}\n"
                                f"Wrong code:\n{code}\n"
                                f"Problem: {reason}\n\n"
                                f"Write CORRECTED code only. No explanation.\n"
                                f"IMPORTANT: Stay on the SAME source ('{source_selected}') — only fix the specific bug. "
                                f"Do NOT switch to a different dataset unless the original source is fundamentally wrong. "
                                f"Do NOT rewrite to use multiple sources or create joins unless the original code already did so."
                            )
                            budget2 = min(15, _budget_remaining() - 5)
                            fixed_raw = await asyncio.wait_for(
                                llm_service.generate(
                                    prompt=fix_prompt,
                                    # Use a plain code-writer prompt — NOT _PHASE1_SYSTEM.
                                    # _PHASE1_SYSTEM expects JSON output; sending it here
                                    # causes the fixer to produce JSON instead of code,
                                    # which then fails the `result =` assignment check.
                                    system_prompt=(
                                        "You are a Python/pandas expert. Write ONLY the corrected "
                                        "pandas code. No JSON, no markdown, no explanation. "
                                        "The final answer MUST be assigned to a variable named `result`."
                                    ),
                                    max_tokens=400,
                                    timeout=int(budget2),
                                    ctx=4096,
                                ),
                                timeout=budget2 + 2,
                            )
                            if fixed_raw:
                                code = _extract_code_block(fixed_raw)
                                code_validated = True
                                p1_retry_used  = True
                                logger.info("[GW] Code corrected after validation")
                        else:
                            # #29 — No budget to fix INVALID code. Running provably wrong
                            # code returns a bad answer silently. Fall to legacy instead —
                            # a slower but honest answer is better than a confident wrong one.
                            logger.warning("[GW] INVALID code, no budget to fix — falling to legacy (patch #29)")
                            return await self._legacy(query, sources, source_ids, session_id, t0)
                else:
                    # Validator returned empty — proceed with LLM code (better than legacy)
                    logger.warning("[GW] Validator returned empty — proceeding with LLM code")
                    code_validated = True
                    validation_confidence_penalty = 0.05
            except Exception as _ve:
                # Validator failed — proceed with LLM code (better than broken legacy)
                logger.warning(f"[GW] Validator failed ({_ve}) — proceeding with LLM code")
                code_validated = True
                validation_confidence_penalty = 0.05
        else:
            # Simple query or budget exhausted — skip validator, proceed with code
            code_validated   = True
            validation_skipped = True
            logger.info("[GW] Validator skipped (simple query or budget)")

        # ── Execute with structured logging ─────────────────────────────────────
        import time as _time
        _exec_t0 = _time.monotonic()
        raw_result, exec_error = await _run_code_async(code, sources)
        _exec_elapsed = round(_time.monotonic() - _exec_t0, 3)

        _row_counts = {s["name"]: len(s["dataframe"]) for s in sources}
        _err_log = repr(exec_error) if exec_error else None
        logger.info(
            f"[Sandbox] query={query[:60]!r} | exec={_exec_elapsed}s | "
            f"rows={_row_counts} | err={_err_log} | "
            f"code={code[:100]!r}"
        )

        if exec_error:
            logger.warning(f"[GW] Execution error: {exec_error} — retrying")
            if _budget_remaining() > 10:
                try:
                    retry_raw = await asyncio.wait_for(
                        llm_service.generate(
                            prompt=(
                                f"This pandas code failed:\n\n{code}\n\n"
                                f"Error: {exec_error[:300]}\n\n"
                                f"Fix and return ONLY the corrected code."
                            ),
                            system_prompt=_PHASE1_SYSTEM,
                            max_tokens=600, timeout=15, ctx=4096,
                        ),
                        timeout=20,
                    )
                    if retry_raw:
                        raw_result, exec_error = await _run_code_async(_extract_code_block(retry_raw), sources)
                except Exception:
                    pass

        if exec_error:
            logger.warning(f"[GW] Execution retry failed → legacy")
            return await self._legacy(query, sources, source_ids, session_id, t0)

        # Fix 5: Output sanity check — catch nulls and NaN.
        # IMPORTANT: empty DataFrames are NOT garbage for negation/filter_retrieval/date_range —
        # "clients without loans" returning 0 rows IS a valid answer ("none found").
        # Only fall back to legacy when the result is structurally broken (None, NaN, inf).
        #
        # NOTE: single_lookup is intentionally EXCLUDED from _VALID_EMPTY_PATTERNS.
        # When Groq writes pandas_code for a name lookup it uses the column names from
        # the schema — but PII scrubbing hides sample values, so Groq may use a slightly
        # wrong column name or filter expression that returns 0 rows even when the person
        # exists. Treating that empty result as "valid-empty" means the user sees
        # "No records found" when the record is actually there.
        # Instead, an empty single_lookup falls through to _result_is_garbage → _legacy()
        # → _name_search(), which uses a deterministic 4-tier fuzzy search across ALL
        # text columns and is not affected by PII scrubbing.
        _VALID_EMPTY_PATTERNS = {"negation", "filter_retrieval", "date_range"}

        def _result_is_garbage(r, pattern=""):
            """Returns True if result is structurally broken (not just empty)."""
            import math
            if r is None:
                return True
            if isinstance(r, float) and (math.isnan(r) or math.isinf(r)):
                return True
            # Empty DataFrame: only garbage if the pattern is NOT one that can validly return 0 rows
            if isinstance(r, pd.DataFrame) and r.empty:
                return pattern not in _VALID_EMPTY_PATTERNS
            # Empty list/dict: same logic
            if isinstance(r, (list, dict)) and len(r) == 0:
                return pattern not in _VALID_EMPTY_PATTERNS
            return False

        if _result_is_garbage(raw_result, qpattern):
            logger.warning(f"[GW] Result is garbage (NaN/empty/None) for pattern={qpattern!r} → legacy fallback")
            return await self._legacy(query, sources, source_ids, session_id, t0)

        # For valid-empty results (negation/filter returned 0 rows), return a clear message
        # instead of a confusing empty table.
        _is_valid_empty = (
            (isinstance(raw_result, pd.DataFrame) and raw_result.empty) or
            (isinstance(raw_result, (list, dict)) and len(raw_result) == 0)
        )
        if _is_valid_empty and qpattern in _VALID_EMPTY_PATTERNS:
            logger.info(f"[GW] Valid empty result for pattern={qpattern!r} — returning 'no records' message")
            return self._finalize(
                {
                    "type": "general",
                    "response": f"No records found matching your criteria. ({plan.get('understanding', query)})",
                    "confidence": 0.9,
                    "_engine": "llm_valid_empty",
                    "_understanding": understanding,
                    "_phase1_plan": plan,  # Step 0: stored for replay harness
                },
                cache_key, t0, retry_used=p1_retry_used,
                session_id=session_id, query=query,
            )

        # ── data_only ──────────────────────────────────────────────────────────
        if rtype == "data_only":
            from app.services.pandas_code_engine import _format_result
            result = _format_result(raw_result, query)
            result["_engine"]        = "llm_data_only"
            result["_understanding"] = understanding
            result["_validation_skipped"] = validation_skipped
            result["_confidence_penalty"]   = validation_confidence_penalty
            result["_phase1_plan"]   = plan   # Step 0: stored for replay harness + thumbs-up promotion
            # FIX (Pagination Context): persist the exact code that ran so
            # turn_history can expose it to Phase 1 on the next follow-up
            result["_pandas_code_executed"] = code
            return self._finalize(result, cache_key, t0, retry_used=p1_retry_used, validation_penalty=validation_confidence_penalty,
                              session_id=session_id, query=query)

        # ── data_then_reason ───────────────────────────────────────────────────
        if rtype == "data_then_reason":
            filtered_result = self._relevance_filter(raw_result)
            data_text = _result_to_text(filtered_result)

            # Extract actual column names from the result so we can constrain
            # narration and post-validate it.
            _actual_cols: set = set()
            if isinstance(filtered_result, pd.DataFrame):
                _actual_cols = set(filtered_result.columns.tolist())

            r_instr = plan.get("reasoning_prompt", "Analyze this data...")
            conflict_note = self._detect_conflicts(raw_result)

            cols_hint = (
                f"\nThe ONLY columns in this data are: {sorted(_actual_cols)}\n"
                if _actual_cols else ""
            )

            phase2_msg = (
                f"The user asked: \"{query}\"\n\n"
                f"Here is the relevant data from the database:\n\n"
                f"{data_text}"
                f"{conflict_note}\n\n"
                f"Your task: {r_instr}\n\n"
                f"STRICT RULES — violation means your answer is wrong:\n"
                f"1. ONLY reference column names and values that appear in the data above.{cols_hint}"
                f"2. Do NOT invent, infer, or add fields not shown "
                f"(e.g. login attempts, risk score, account ID).\n"
                f"3. If the data is insufficient to fully answer, say so explicitly.\n"
                f"4. Be specific with actual numbers. Be concise (under 200 words)."
            )

            explanation = None
            _hallucination_detected = False

            try:
                explanation = await asyncio.wait_for(
                    llm_service.generate(
                        prompt=phase2_msg,
                        system_prompt=(
                            "You are a data analyst. You ONLY describe what is in the provided data table. "
                            "You never mention columns, fields, or values that are not explicitly present in the table."
                        ),
                        max_tokens=500,
                        timeout=30,
                        ctx=8192,
                    ),
                    timeout=35,
                )
            except Exception:
                logger.warning("[GW] Phase 2 reasoning timed out")

            # ── Post-check: detect fabricated column names in narration ──
            if explanation and _actual_cols:
                try:
                    import re as _re

                    candidate_tokens = set(
                        _re.findall(r'\b[A-Z][a-zA-Z]{2,}\b', explanation)
                    )

                    _actual_lower = {c.lower() for c in _actual_cols}

                    fabricated = [
                        t for t in candidate_tokens
                        if t.lower() not in _actual_lower
                        and t.lower() not in {
                            "the", "this", "data", "user", "source",
                            "note", "based", "above", "here", "total",
                            "value", "values", "column", "columns",
                            "result", "results", "query", "answer"
                        }
                    ]

                    if len(fabricated) > 3:
                        logger.warning(
                            "[GW] Narration post-check: possible fabricated columns detected: %s — "
                            "falling back to plain table render.",
                            fabricated[:10],
                        )
                        _hallucination_detected = True
                        explanation = None

                except Exception:
                    logger.warning("[GW] Hallucination post-check failed")

            if explanation and explanation.strip():
                result = {
                    "type": "analysis",
                    "response": explanation.strip(),
                    "formatted_answer": explanation.strip(),
                    "raw_data": _safe_raw_data(raw_result),
                    "_understanding": understanding,
                    "_engine": "llm_data_then_reason",
                    "confidence": plan.get("confidence", 0.75),
                }
            else:
                from app.services.pandas_code_engine import _format_result

                result = _format_result(raw_result, query)
                result["_engine"] = "llm_data_fallback"

            result["_validation_skipped"] = validation_skipped
            result["_confidence_penalty"] = validation_confidence_penalty
            result["_phase1_plan"] = plan
            result["_pandas_code_executed"] = code

            return self._finalize(
                result,
                cache_key,
                t0,
                retry_used=p1_retry_used,
                validation_penalty=validation_confidence_penalty,
                session_id=session_id,
                query=query,
            )

        # Unknown type — fall back
        return await self._legacy(query, sources, source_ids, session_id, t0)

    # ── Helpers ────────────────────────────────────────────────────────────────

    async def _legacy(self, query, sources, source_ids, session_id, t0):
        """
        Schema-aware legacy fallback.

        PROBLEM this solves:
          When Phase 1 times out, the old system routes ambiguous queries to
          _general_qa() which calls the LLM with NO schema context. So
          "largest transaction" gets answered as a general knowledge question
          ("Are you asking about global finance?") instead of querying the data.

        FIX:
          Before handing off to the legacy system, check if the question is
          answerable from the loaded sources. If YES — force it through the
          data path (analytics/retrieval), bypassing _general_qa entirely.
          Only truly general questions (no data connection) go to _general_qa.
        """
        from app.services.query_service import query_service as legacy_qs, fmt_val, clean_for_json

        # ── Guard: "list customers/clients/users" on a transaction-only dataset ──
        # Phase 1 catches this when Groq is up. In legacy fallback (Phase 1 timed
        # out or failed) there is no such check — _analytics_query would blindly
        # run df.sample(5) and return transaction rows labelled as "customers".
        # We check here before any routing so the user gets an honest clarification
        # instead of silently wrong data.
        _ENTITY_WORDS = re.compile(
            r'\b(customer|customers|client|clients|user|users|member|members|person|people)\b',
            re.IGNORECASE,
        )
        _NAME_COL_SIGNALS = re.compile(
            r'(name|first|last|customer|client|person|member)',
            re.IGNORECASE,
        )
        if _ENTITY_WORDS.search(query):
            # Check whether any loaded source actually has a name/entity column.
            has_name_col = any(
                _NAME_COL_SIGNALS.search(col)
                for src in sources
                for col in src["dataframe"].columns
            )
            if not has_name_col:
                all_cols = sorted({
                    col
                    for src in sources
                    for col in src["dataframe"].columns
                })
                return self._wrap(
                    {
                        "type": "clarify",
                        "response": (
                            "The loaded dataset contains **transactions**, not customer records. "
                            "There is no customer name or customer ID column available.\n\n"
                            f"Available columns: {', '.join(all_cols)}.\n\n"
                            "I can list or analyse **transactions** instead — "
                            "for example: *show 5 recent transactions*, *total debits this month*, "
                            "or *largest single transaction*."
                        ),
                        "confidence": 0.85,
                        "_engine": "legacy_entity_mismatch_guard",
                    },
                    0.85,
                    t0,
                )

        # Decide: is this a data question or a general knowledge question?
        # We check the schema of loaded sources — if the question references
        # concepts that exist in the data, it's a data question.
        if self._is_data_question(query, sources):
            # Route to the CORRECT data handler based on query type.
            # "who is John?" → name lookup, NOT analytics.
            # "largest transaction" → analytics.
            # Forcing everything to _analytics_query was wrong.
            intent = self._detect_data_intent(query, sources)
            logger.info(f"[GW] Legacy fallback: data question, intent={intent}")
            try:
                if intent == "name_lookup":
                    name = self._extract_name(query)
                    logger.info(f"[GW] Name lookup: {name!r}")
                    result = legacy_qs._name_search(sources, name, session_id=session_id)
                    # GW-FIELD FIX: honour single-field requests after name lookup
                    if result.get("type") == "single_record":
                        fh = self._extract_field_hint_from_query(query, name)
                        if fh:
                            record = result["record"]
                            field  = legacy_qs._best_field_lexical( fh.lower(), record) \
                                     or legacy_qs._best_field( fh.lower(), record)
                            if field:
                                val = fmt_val(record.get(field))
                                result = {"type": "field_answer", "field": field, "value": val,
                                          "person": name, "response": f"**{field}**: {val}",
                                          "confidence": 0.97}
                elif intent == "id_lookup":
                    from app.services.id_retrieval import detect_id_in_query
                    detected_id = detect_id_in_query(query)
                    result = legacy_qs._id_search(sources, detected_id, session_id=session_id)
                    # GW-FIELD FIX: honour single-field requests after id lookup
                    if result.get("type") == "single_record":
                        fh = self._extract_field_hint_from_query(query, detected_id)
                        if fh:
                            record = result["record"]
                            field  = legacy_qs._best_field_lexical( fh.lower(), record) \
                                     or legacy_qs._best_field( fh.lower(), record)
                            if field:
                                val = fmt_val(record.get(field))
                                result = {"type": "field_answer", "field": field, "value": val,
                                          "person": detected_id, "response": f"**{field}**: {val}",
                                          "confidence": 0.97}
                else:
                    # Check if this is a reasoning query that analytics cannot answer.
                    # "suspicious transactions", "why did balance drop", "is X unusual"
                    # Legacy _analytics_query would return a wrong row count for these.
                    # Better to be honest than confidently wrong.
                    _REASONING_RE = re.compile(
                        r'(suspicious|unusual|anomaly|anomalies|fraud|risk|'
                        r'why\s+did|why\s+is|why\s+are|why\s+has|'
                        r'health\s+score|financial\s+health|credit\s+risk|'
                        r'is\s+.+\s+normal|is\s+.+\s+unusual|is\s+.+\s+suspicious|'
                        r'explain\s+why|reason\s+for|cause\s+of)',
                        re.IGNORECASE
                    )
                    if _REASONING_RE.search(query):
                        logger.info("[GW] Reasoning query in legacy — returning honest message")
                        return self._wrap({
                            "type": "general",
                            "response": (
                                "This question requires AI reasoning over your data — "
                                "the AI model needs to analyse the data and explain patterns. "
                                "This works correctly on GPU hardware. "
                                "Please try again once the system is running on GPU."
                            ),
                            "confidence": 0.5,
                            "_engine": "reasoning_not_available",
                        }, 0.5, t0)
                    result = await legacy_qs._analytics_query(sources, query, session_id)
                result["_engine"] = "legacy_data_forced"
                return result
            except Exception as e:
                logger.warning(f"[GW] Forced data path failed: {e} — trying full legacy")

        try:
            logger.info("[GW] Legacy NLP fallback")
            lr = await legacy_qs.process_query(query, source_ids, session_id, _sources=sources)
            lr["_engine"] = "legacy_fallback"
            return lr
        except Exception as e:
            logger.error(f"[GW] Legacy also failed: {e}")
            return self._wrap({"type": "error", "response": f"Sorry, could not process query: {e}"}, 0.0, t0)

    def _relevance_filter(self, raw_result, max_rows=20):
        import pandas as pd

        try:
            if isinstance(raw_result, pd.DataFrame):
                # Better than head → sort if possible
                return raw_result.head(max_rows)

            elif isinstance(raw_result, list):
                return raw_result[:max_rows]

            return raw_result
        except Exception:
            return raw_result
        
    def _detect_data_intent(self, query: str, sources: list) -> str:
        """
        Given a confirmed data question, determine WHAT TYPE of data operation
        the user wants so we route to the right handler.

        Returns:
          "name_lookup"  — user wants to find a specific person by name
          "id_lookup"    — user wants to find a record by ID code
          "analytics"    — user wants a count, sum, average, filter etc.
        """
        import re

        ql = query.lower().strip()

        # ID lookup: contains an alphanumeric ID pattern
        from app.services.id_retrieval import detect_id_in_query
        if detect_id_in_query(query):
            return "id_lookup"

        # Name lookup signals:
        # "who is X", "find X", "show me X", "details of X",
        # "search for X", OR query is just a proper name
        _NAME_LOOKUP_PATTERNS = re.compile(
            r'^(who\s+is\s+|who\s+are\s+|find\s+|show\s+me\s+|'
            r'details\s+(of|about|for)\s+|search\s+for\s+|'
            r'look\s+up\s+|info\s+(on|about)\s+|'
            r'tell\s+me\s+about\s+|profile\s+of\s+)',
            re.IGNORECASE
        )
        if _NAME_LOOKUP_PATTERNS.match(ql):
            return "name_lookup"

        # Bare proper name pattern: "John Smith" or "John ?"
        # Single/double capitalized words with no analytics keywords
        _ANALYTICS_KEYWORDS = {
            "total", "sum", "average", "avg", "count", "how many",
            "largest", "smallest", "maximum", "minimum", "latest",
            "oldest", "most", "least", "top", "bottom"
        }
        has_analytics = any(kw in ql for kw in _ANALYTICS_KEYWORDS)
        if not has_analytics:
            # Check if query is primarily a name
            words = [w.strip("?.,!") for w in query.strip().split()]
            # Filter out question words
            _Q_WORDS = {"who", "is", "are", "was", "the", "a", "an", "?"}
            name_words = [w for w in words if w.lower() not in _Q_WORDS and len(w) > 1]
            if name_words and all(w[0].isupper() or len(w) <= 4 for w in name_words):
                return "name_lookup"

        return "analytics"

    def _try_structured_entity_lookup(
        self,
        query: str,
        sources: list,
        session_id: Optional[str],
        legacy_qs,
        fmt_val_fn,
    ) -> Optional[dict]:
        """
        Fast deterministic lookup for entity-style questions against structured
        sources. This is intentionally domain-neutral: it delegates the actual
        matching to query_service, which scans the loaded dataframe values.
        """
        intent = self._detect_data_intent(query, sources)
        if intent not in {"name_lookup", "id_lookup"}:
            return None
        entity = ""
        try:
            if intent == "id_lookup":
                from app.services.id_retrieval import detect_id_in_query
                detected_id = detect_id_in_query(query)
                if not detected_id:
                    return None
                result = legacy_qs._id_search(sources, detected_id, session_id=session_id)
                entity = detected_id
            else:
                entity = self._extract_name(query)
                if not entity:
                    return None
                result = legacy_qs._name_search(sources, entity, session_id=session_id)

            if not result or result.get("type") in {None, "error", "not_found"}:
                return None

            if result.get("type") == "single_record":
                try:
                    field_hint = self._extract_field_hint_from_query(query, entity)
                except Exception:
                    field_hint = ""
                if field_hint:
                    record = result.get("record", {})
                    field = (
                        legacy_qs._best_field_lexical(field_hint.lower(), record)
                        or legacy_qs._best_field(field_hint.lower(), record)
                    )
                    if field:
                        val = fmt_val_fn(record.get(field))
                        result = {
                            "type": "field_answer",
                            "field": field,
                            "value": val,
                            "person": entity,
                            "response": f"**{field}**: {val}",
                            "confidence": 0.97,
                        }

            result["_engine"] = "structured_entity_lookup"
            result.setdefault("confidence", 0.93)
            logger.info(
                "[GW] Structured entity lookup handled query=%r intent=%s entity=%r result_type=%s",
                query[:80],
                intent,
                entity,
                result.get("type"),
            )
            return result
        except Exception as exc:
            logger.warning("[GW] Structured entity lookup failed: %s", exc, exc_info=True)
            fallback = self._local_structured_entity_lookup(query, sources, entity)
            if fallback is not None:
                fallback["_engine"] = "structured_entity_lookup_local_fallback"
                return fallback
            return {
                "type": "not_found",
                "response": (
                    f"I could not find a structured record for '{entity or self._extract_name(query)}'. "
                    "No AI model is required for this lookup; the deterministic fallback completed."
                ),
                "confidence": 0.75,
                "_engine": "structured_entity_lookup_not_found",
            }

    def _local_structured_entity_lookup(
        self,
        query: str,
        sources: list,
        entity: str = "",
    ) -> Optional[dict]:
        """No-LLM dataframe scan used when the richer legacy lookup fails."""
        try:
            if not entity:
                if self._detect_data_intent(query, sources) == "id_lookup":
                    from app.services.id_retrieval import detect_id_in_query
                    entity = detect_id_in_query(query) or ""
                else:
                    entity = self._extract_name(query)
            entity = str(entity or "").strip().strip("?.,!")
            if not entity:
                return None

            entity_l = entity.lower()
            matches = []
            for src in sources:
                df = src.get("dataframe", src.get("df", pd.DataFrame()))
                if df is None or df.empty:
                    continue
                text_cols = [
                    col for col in df.columns
                    if not pd.api.types.is_numeric_dtype(df[col])
                ]
                if not text_cols:
                    continue
                mask = pd.Series([False] * len(df), index=df.index)
                for col in text_cols:
                    series = df[col].astype(str).str.strip().str.lower()
                    mask |= series.eq(entity_l)
                    mask |= series.str.contains(rf"\b{re.escape(entity_l)}\b", regex=True, na=False)
                for _, row in df[mask].head(25).iterrows():
                    record = {
                        str(k): (v.item() if hasattr(v, "item") else v)
                        for k, v in row.to_dict().items()
                    }
                    matches.append((src["name"], record))

            if not matches:
                return {
                    "type": "not_found",
                    "response": f"No structured records found for '{entity}'.",
                    "confidence": 0.9,
                }

            if len(matches) == 1:
                src_name, record = matches[0]
                return {
                    "type": "single_record",
                    "record": record,
                    "count": 1,
                    "source": src_name,
                    "response": f"Found 1 matching record for '{entity}'.",
                    "confidence": 0.92,
                }

            sample_records = [rec for _, rec in matches[:8]]
            return {
                "type": "smart_disambiguation",
                "total_found": len(matches),
                "sample_records": sample_records,
                "search_name": entity,
                "message": f"Found {len(matches)} records matching '{entity}'. Want to narrow it down?",
                "confidence": 0.88,
            }
        except Exception as exc:
            logger.warning("[GW] Local structured lookup failed: %s", exc, exc_info=True)
            return None

    def _try_document_entity_lookup(self, query: str, sources: list) -> Optional[dict]:
        """Fast no-LLM document fallback for short entity lookup questions."""
        try:
            if self._detect_data_intent(query, []) not in {"name_lookup", "id_lookup"}:
                return None
            entity = self._extract_name(query)
            entity = str(entity or "").strip().strip("?.,!")
            if not entity:
                return None

            entity_l = entity.lower()
            passages = []
            for src in sources:
                df = src.get("dataframe", src.get("df", pd.DataFrame()))
                if df is None or df.empty or "content" not in df.columns:
                    continue
                mask = df["content"].astype(str).str.lower().str.contains(
                    rf"\b{re.escape(entity_l)}\b",
                    regex=True,
                    na=False,
                )
                for _, row in df[mask].head(3).iterrows():
                    page = row["page"] if "page" in row.index else "?"
                    text = re.sub(r"\s+", " ", str(row.get("content", ""))).strip()
                    passages.append((src["name"], page, text[:600]))

            if not passages:
                return {
                    "type": "not_found",
                    "response": (
                        f"I could not find '{entity}' in the loaded documents. "
                        "No structured dataframe source is loaded for a record lookup."
                    ),
                    "confidence": 0.82,
                    "_engine": "document_entity_lookup_not_found",
                }

            lines = [f"Found mentions of **{entity}** in the loaded document(s):\n"]
            for source_name, page, text in passages:
                lines.append(f"> [{source_name}, Page {page}]: {text}\n")
            return {
                "type": "general",
                "response": "\n".join(lines),
                "confidence": 0.78,
                "_engine": "document_entity_lookup_fallback",
            }
        except Exception as exc:
            logger.warning("[GW] Document entity lookup failed: %s", exc, exc_info=True)
            return None

    def _detect_conflicts(self, raw_result) -> str:
        """
        Phase 2d: Scan retrieved records for conflicting values on the same
        key fields (e.g. same ID with different amounts, same name with
        different addresses).
    
        Returns a one-line conflict notice string, or "" if no conflicts found.
        The string is injected into the LLM prompt so the model knows to flag
        the inconsistency rather than silently pick one value.
    
        Args:
            raw_result: The raw result from query execution — can be a list
                        of dicts, a DataFrame, or a formatted string.
    
        Returns:
            str: e.g. "⚠ Conflicting values detected on: amount, status"
                or "" if no conflicts (or if raw_result cannot be parsed).
        """
        import pandas as pd
    
        try:
            # Normalise to list of dicts
            if isinstance(raw_result, pd.DataFrame):
                records = df_to_llm(raw_result, max_rows=50)
            elif isinstance(raw_result, list) and raw_result and isinstance(raw_result[0], dict):
                records = raw_result[:50]
            else:
                return ""   # Can't inspect — skip
    
            if len(records) < 2:
                return ""
    
            df = pd.DataFrame(records)
    
            # Find likely key columns (ID / name-like columns)
            key_cols = [
                col for col in df.columns
                if any(sig in col.lower() for sig in ("id", "name", "code", "ref", "no", "num"))
                and df[col].dtype == object
            ]
            if not key_cols:
                return ""
    
            key_col = key_cols[0]   # Use the first key column found
    
            # Value columns: numeric and short-string non-key columns
            value_cols = [
                col for col in df.columns
                if col != key_col
                and df[col].nunique() > 1
            ][:5]   # Cap at 5 to avoid a huge notice
    
            if not value_cols:
                return ""
    
            conflicting_fields = []
            grouped = df.groupby(key_col)
    
            for vcol in value_cols:
                # A field conflicts if the same key maps to 2+ distinct values
                conflict_check = grouped[vcol].nunique()
                if (conflict_check > 1).any():
                    conflicting_fields.append(vcol)
    
            if not conflicting_fields:
                return ""
    
            fields_str = ", ".join(conflicting_fields)
            return (
                f"\n\n⚠ Note: conflicting data detected — field(s) [{fields_str}] "
                f"have different values for the same record key. "
                f"Prioritise the most recent or highest-confidence record. "
                f"Flag the inconsistency in your response."
            )
    
        except Exception:
            return ""   # Never let conflict detection break the query

    _LOG_TIME_RE = re.compile(r"\b\d{1,2}:\d{2}:\d{2}(?:[:.,]\d{1,6})?\b")

    def _try_log_time_lookup(self, query: str, sources: list) -> Optional[dict]:
        """Resolve exact log timestamp/time lookups before generic name lookup."""
        times = self._LOG_TIME_RE.findall(str(query or ""))
        if not times:
            return None

        def _is_log_source(src: dict) -> bool:
            schema = src.get("schema_info") or {}

            source_type = str(
                src.get("source_type")
                or schema.get("document_format")
                or ""
            ).lower()

            # Explicit metadata check
            if source_type == "log" or schema.get("document_format") == "log":
                return True

            df = src.get("dataframe", src.get("df", pd.DataFrame()))
            cols = {str(c).lower() for c in getattr(df, "columns", [])}

            # Common log column patterns
            _TIME_SIGNALS = {
                "timestamp", "time", "ts", "datetime",
                "log_time", "event_time", "created_at"
            }

            _LEVEL_SIGNALS = {
                "level", "severity", "loglevel",
                "log_level", "priority"
            }

            _MSG_SIGNALS = {
                "message", "msg", "content",
                "line", "text", "log",
                "body", "detail"
            }

            has_time  = bool(cols & _TIME_SIGNALS)
            has_level = bool(cols & _LEVEL_SIGNALS)
            has_msg   = bool(cols & _MSG_SIGNALS)

            # Standard structured log detection
            if has_time and has_msg:
                return True

            # Fallback for raw parsed logs
            if "line" in cols and "content" in cols:
                return True

            return False

        def _variants(value: str) -> set[str]:
            variants = {value}
            if ":" in value:
                head, tail = value.rsplit(":", 1)
                if tail.isdigit() and len(tail) >= 3:
                    variants.update({f"{head}.{tail}", f"{head},{tail}", head})
            if "." in value:
                variants.add(value.replace(".", ","))
                variants.add(value.rsplit(".", 1)[0])
            if "," in value:
                variants.add(value.replace(",", "."))
                variants.add(value.rsplit(",", 1)[0])
            return {v.lower() for v in variants if v}

        search_terms = set()
        for time_value in times:
            search_terms.update(_variants(time_value))

        log_sources = [src for src in sources if _is_log_source(src)]
        if not log_sources:
            return None

        matches = []
        for src in log_sources:
            df = src.get("dataframe", src.get("df", pd.DataFrame()))
            if df is None or df.empty:
                continue
            candidate_cols = [
                col for col in ("timestamp", "content", "message", "line")
                if col in df.columns
            ]
            if not candidate_cols:
                candidate_cols = [
                    col for col in df.columns
                    if not pd.api.types.is_numeric_dtype(df[col])
                ][:8]

            mask = pd.Series([False] * len(df), index=df.index)
            for col in candidate_cols:
                series = df[col].astype(str).str.lower()
                for term in search_terms:
                    mask |= series.str.contains(re.escape(term), regex=True, na=False)

            for _, row in df[mask].head(25).iterrows():
                record = {
                    str(k): (v.item() if hasattr(v, "item") else v)
                    for k, v in row.to_dict().items()
                }
                matches.append((src["name"], record))

        display_time = times[0]
        if not matches:
            return {
                "type": "not_found",
                "response": f"No log entries found for timestamp/time '{display_time}'.",
                "confidence": 0.82,
                "_engine": "log_time_lookup_not_found",
            }

        if len(matches) == 1:
            source_name, record = matches[0]
            return {
                "type": "single_record",
                "record": record,
                "count": 1,
                "source": source_name,
                "response": f"Found 1 log entry matching '{display_time}'.",
                "confidence": 0.97,
                "_engine": "log_time_lookup",
            }

        return {
            "type": "disambiguation",
            "records": [record for _, record in matches[:10]],
            "count": len(matches),
            "total_found": len(matches),
            "message": f"Found {len(matches)} log entries matching '{display_time}'.",
            "confidence": 0.93,
            "_engine": "log_time_lookup",
        }

    def _extract_name(self, query: str) -> str:
        """
        Extract the person name from a lookup query.

        "who is John Smith?"                    → "John Smith"
        "what is the age of Melissa Sanders"    → "Melissa Sanders"
        "what is PKR60181\'s salary"             → "PKR60181"
        "find employee Alice"                   → "Alice"
        "details of Bob Brown"                  → "Bob Brown"
        """
        import re

        # Pattern: "what is (the) FIELD of/for NAME"  →  NAME
        m = re.search(
            r'(?:what\s+is|what\'?s|show|get|find|tell\s+me|give\s+me)\s+(?:the\s+)?' 
            r'[a-zA-Z][a-zA-Z ]{1,40}?\s+(?:of|for)\s+' 
            r'(?:client\s+|customer\s+|employee\s+|user\s+)?' 
            r'([A-Za-z0-9][A-Za-z0-9 \'-]{1,50}?)\s*\??$',
            query, re.IGNORECASE
        )
        if m:
            return m.group(1).strip()

        # Pattern: "NAME\'s FIELD"  →  NAME
        m = re.search(r'([A-Za-z0-9][A-Za-z0-9 ]{1,40})\'s?\s+[\w ]+?\s*\??$', query, re.IGNORECASE)
        if m:
            candidate = m.group(1).strip()
            stop = {"me","all","data","records","source","the","what","it","that","this","a","an"}
            if candidate.lower() not in stop:
                return candidate

        # Strip common lookup prefixes
        cleaned = re.sub(
            r'^(who\s+is\s+|who\s+are\s+|find\s+(employee\s+|client\s+|customer\s+|user\s+)?|' 
            r'show\s+me\s+|details\s+(of|about|for)\s+|search\s+for\s+|' 
            r'look\s+up\s+|info\s+(on|about)\s+|tell\s+me\s+about\s+|' 
            r'profile\s+of\s+)',
            "", query.strip(), flags=re.IGNORECASE
        ).strip().rstrip("?.,!").strip()

        return cleaned if cleaned else query.strip()

    def _extract_field_hint_from_query(self, query: str, entity: str) -> str:
        """
        GW-FIELD FIX: Extract a single-field hint from a query that also contains
        a person name or ID.  Returns "" when no specific field is requested
        (i.e. user wants the full record).

        Examples:
          "what is the age of Melissa Sanders"      → "age"
          "what is her banking contact?"            → "banking contact"
          "what is PKR60181\'s nationality"          → "nationality"
          "what is the credit card balance of TX1"  → "credit card balance"
          "who is Melissa Sanders"                  → ""   (full record)
        """
        import re
        from app.services.query_service import _FULL_RECORD_WORDS

        # Remove the entity token so it doesn\'t pollute the hint extraction
        q_clean = re.sub(re.escape(entity), "", query, flags=re.IGNORECASE).strip()

        # Pattern 1: "what is (the) FIELD of/for ..."
        m = re.search(
            r'(?:what\s+is|what\'?s|show|get|find|tell\s+me|give\s+me)\s+(?:the\s+)?' 
            r'([a-zA-Z][a-zA-Z ]{1,40}?)\s+(?:of|for)\s*\??$',
            q_clean, re.IGNORECASE
        )
        if m:
            hint = m.group(1).strip()
            if hint.lower() not in _FULL_RECORD_WORDS:
                return hint

        # Pattern 2: possessive remnant  "\'s FIELD"
        m = re.search(r"'s?\s+([a-zA-Z][a-zA-Z ]{1,40}?)\s*\??$", q_clean, re.IGNORECASE)
        if m:
            hint = m.group(1).strip()
            if hint.lower() not in _FULL_RECORD_WORDS:
                return hint

        # Pattern 3: bare "FIELD of/for" at start
        m = re.match(r'^([a-zA-Z][a-zA-Z ]{1,30}?)\s+(?:of|for)\s*\??$', q_clean.strip(), re.IGNORECASE)
        if m:
            hint = m.group(1).strip()
            if hint.lower() not in _FULL_RECORD_WORDS:
                return hint

        # Pattern 4: strip stop-words; return whatever meaningful tokens remain
        _STOP = {
            "what","is","the","of","for","a","an","in","on","their","his","her",
            "tell","me","show","get","find","give","please","client","customer",
            "employee","user","person","record","about","details","this","that",
        }
        tokens = [
            w for w in re.sub(r"[^a-z0-9 ]", " ", q_clean.lower()).split()
            if w not in _STOP and len(w) > 1
        ]
        hint = " ".join(tokens)
        if hint and hint not in _FULL_RECORD_WORDS:
            return hint

        return ""

    def _is_document_source(self, src: dict) -> bool:
        """
        True if this source was ingested from an unstructured document (PDF, DOCX, PPTX…).
        Primary check: schema_info["is_document"] flag set at ingestion time.
        Fallback:      column fingerprint — page/content/word_count or similar.
        """
        schema = src.get("schema_info") or {}
        if schema.get("is_document"):
            return True
        # Fallback for sources ingested before the is_document flag was added
        cols = set(src.get("dataframe", src.get("df", None) or pd.DataFrame()).columns)
        _PDF_COLS  = {"page", "content", "word_count"}
        _DOCX_COLS = {"paragraph", "content", "style", "word_count"}
        _PPTX_COLS = {"slide", "content", "word_count"}
        return bool(
            cols >= {"page", "content"}
            or cols >= {"paragraph", "content"}
            or cols >= {"slide", "content"}
        )

    def _source_relevance_score(self, query: str, src: dict) -> float:
        """
        Domain-neutral source scoring for mixed-source sessions. It uses only
        schema/value lexical evidence from the loaded source, not hardcoded
        business domains.
        """
        q_keywords = self._document_query_keywords(query)
        if not q_keywords:
            return 0.0

        df = src.get("dataframe", src.get("df", pd.DataFrame()))
        if df is None or df.empty:
            return 0.0

        score = 0.0
        is_doc = self._is_document_source(src)
        if is_doc and "content" in df.columns:
            sample_text = " ".join(df["content"].dropna().astype(str).head(12).tolist())
            score += self._document_passage_score(query, sample_text)
            return score

        # Structured sources: reward column-name matches and actual value hits.
        column_text = " ".join(str(c) for c in df.columns).lower()
        for keyword in q_keywords:
            if keyword in column_text:
                score += 6.0

        text_cols = [
            col for col in df.columns
            if not pd.api.types.is_numeric_dtype(df[col])
        ][:12]
        if text_cols:
            sample_values = " ".join(
                " ".join(df[col].dropna().astype(str).head(80).tolist())
                for col in text_cols
            ).lower()
            for keyword in q_keywords:
                if re.search(rf"\b{re.escape(keyword)}\b", sample_values):
                    score += 10.0
                elif keyword in sample_values:
                    score += 3.0

        return score

    def _should_prefer_structured_sources(
        self,
        query: str,
        structured_sources: list,
        document_sources: list,
    ) -> bool:
        """
        Decide source family before routing. Entity lookup is handled earlier;
        here we compare generic lexical evidence so plug-and-play datasets do
        not depend on domain-specific rules.
        """
        if not structured_sources:
            return False
        if not document_sources:
            return True

        structured_signal = self._is_data_question(query, structured_sources)
        best_structured = max(
            (self._source_relevance_score(query, src) for src in structured_sources),
            default=0.0,
        )
        best_document = max(
            (self._source_relevance_score(query, src) for src in document_sources),
            default=0.0,
        )

        logger.info(
            "[GW] Source family scores: structured=%.2f document=%.2f structured_signal=%s",
            best_structured,
            best_document,
            structured_signal,
        )

        if best_document >= max(8.0, best_structured + 4.0):
            return False
        return bool(structured_signal or best_structured > best_document)

    @staticmethod
    def _document_query_keywords(query: str) -> list[str]:
        """Useful lexical terms for document fallback/ranking."""
        stop = {
            "what", "which", "who", "whose", "where", "when", "why", "how",
            "your", "have", "this", "that", "the", "for", "and", "with",
            "from", "into", "onto", "about", "give", "tell", "show", "list",
            "say", "something", "please", "document", "report", "page",
            "are", "is", "was", "were", "be", "been", "being", "in", "of",
            "a", "an", "to", "it", "as", "by", "on", "at", "or", "can",
            "could", "would", "should",
        }
        return [
            w for w in re.sub(r"[^a-z0-9 ]", " ", query.lower()).split()
            if len(w) > 2 and w not in stop
        ]

    def _document_passage_score(self, query: str, text: str) -> float:
        """
        Rank document pages for answer extraction.

        Dense/BM25 retrieval can surface table-of-contents/list pages because
        they repeat every section title. Those pages are useful for navigation
        but poor answer context, so rank substantive section pages higher unless
        the user explicitly asks for a list of figures/tables.

        For conceptual queries ("explain X", "what is X"), passages returned by
        semantic search are already topically relevant — give them a baseline score
        of 1.0 so they always pass the > 0 filter even with zero keyword overlap.
        """
        if not text:
            return 0.0

        q_keywords = self._document_query_keywords(query)
        if not q_keywords:
            return 0.0

        lower = text.lower()
        score = 0.0

        for keyword in q_keywords:
            if keyword in {"figure", "figures"}:
                count = len(re.findall(r"\bfig(?:ure|ures)?\.?\b", lower))
            elif keyword in {"table", "tables"}:
                count = len(re.findall(r"\btables?\b", lower))
            else:
                count = lower.count(keyword)
            if count:
                score += 3.0 + min(count, 4)

        # Reward adjacent/near-adjacent section phrases such as
        # "history and background" even after stop words are stripped.
        for left, right in zip(q_keywords, q_keywords[1:]):
            if re.search(rf"\b{re.escape(left)}\b(?:\W+\w+){{0,3}}\W+\b{re.escape(right)}\b", lower):
                score += 8.0

        if re.search(r"\b(chapter|section)\b", lower):
            score += 3.0
        if len(text.split()) > 80:
            score += 2.0

        index_like = bool(
            re.search(r"\b(table of contents|list of figures|list of tables)\b", lower)
            or lower.count(".....") >= 3
        )
        asks_for_index = any(k in q_keywords for k in ("figure", "figures", "table", "tables", "contents"))
        if index_like and not asks_for_index:
            score -= 18.0

        id_like_query = any(k in q_keywords for k in ("id", "number", "roll", "enrollment", "registration", "code"))
        if id_like_query and re.search(r"\b\d{5,}\b", text):
            score += 5.0

        # Baseline for conceptual/explanatory queries: passages surfaced by semantic
        # search are already topically relevant. Give them score=1.0 minimum so
        # they pass the >0 filter even with zero lexical overlap (e.g. synonym-heavy
        # topics like "Quantitative Credit Control" = "monetary policy tools").
        _EXPLAIN_SIGNALS = re.compile(
            r'\b(explain|describe|what is|what are|define|definition|meaning|'  
            r'overview|introduction|concept|types of|methods of|kinds of|'     
            r'about|tell me)\b',
            re.IGNORECASE,
        )
        if score == 0.0 and _EXPLAIN_SIGNALS.search(query) and len(text.split()) > 30:
            score = 1.0  # pass-through for semantically retrieved passages

        return score

    async def _answer_from_document(self, query: str, src: dict, t0: float) -> dict:
        """
        Route a query against a document source using the existing
        hybrid retrieval pipeline (BM25 + ChromaDB vectors + RRF) instead
        of generating pandas code — which is invalid for page/content DataFrames.

        Flow:
          1. _execute_hybrid_semantic() DIRECTLY — skips the LLM planning call
             that retrieve_records() would make (saves 15-25s per query)
          2. Multi-pass pandas fallback when semantic search misses:
             a) Exact field-value pattern ("enrollment.*?\\d+" etc.)
             b) Any-keyword scan across all pages
             c) If still empty, return all pages scored by keyword overlap
          3. LLM extracts the answer with a generous timeout
          4. If LLM fails, return cleanly formatted passages (not a raw dump)
        """
        from app.services.llm_service import llm_service
        source_name = src["name"]
        df          = src.get("dataframe", src.get("df", pd.DataFrame()))
        safe_name   = re.sub(r"[^a-zA-Z0-9._-]+", "_", source_name.strip().lower()).strip("._-")
        collection  = f"source_{safe_name}"

        passage_items: list[tuple[float, str]] = []
        seen_passages: set[tuple[str, str]] = set()

        def _add_passage(page: Any, text: str, max_chars: int = 900) -> None:
            clean_text = re.sub(r"\s+", " ", str(text or "")).strip()
            if not clean_text:
                return
            key = (str(page), clean_text[:160])
            if key in seen_passages:
                return
            seen_passages.add(key)
            score = self._document_passage_score(query, clean_text)
            passage_items.append((score, f"[Page {page}]: {clean_text[:max_chars]}"))

        # ── 1. Hybrid semantic search — NO LLM planning call ──────────────────
        try:
            from app.services.retrieval_service import retrieval_service
            # Call _execute_hybrid_semantic directly: BM25 + ChromaDB + RRF
            # This avoids the extra LLM round-trip that retrieve_records() adds
            records = await retrieval_service._execute_hybrid_semantic(collection, query)
            records = sorted(
                records,
                key=lambda rec: self._document_passage_score(
                    query,
                    rec.get("content") or rec.get("_doc_text") or "",
                ),
                reverse=True,
            )
            for rec in records[:8]:
                text = (
                    rec.get("content")
                    or rec.get("_doc_text")
                    or ""
                ).strip()
                page = rec.get("page", "?")
                _add_passage(page, text)
            logger.info(f"[GW-DOC] Hybrid search returned {len(records)} records")
        except Exception as _re:
            logger.warning(f"[GW-DOC] Hybrid search failed ({_re}) — pandas fallback")

        # ── 2. Multi-pass pandas fallback when semantic search misses ──────────
        if len(passage_items) < 2 and "content" in df.columns:
            content_col = df["content"].astype(str)

            # Pass 2a: look for "field: value" patterns
            # e.g. "Enrollment No" / "Roll No" / "Student ID" on any page
            _FIELD_PATTERNS = re.compile(
                r"(enroll(?:ment)?\s*(?:no|number|num|#)?|roll\s*(?:no|number|num)?|"
                r"student\s*(?:id|no|number)?|registration\s*(?:no|number)?|"
                r"reg\.?\s*no|id\s*no|admission\s*(?:no|number)?)"
                r"\s*[:\-]?\s*(\S+)",
                re.IGNORECASE
            )
            # Extract query keywords for general matching
            q_keywords = self._document_query_keywords(query)

            # Pass 2b: keyword scan — search each page for query words
            if q_keywords:
                pattern = "|".join(re.escape(k) for k in q_keywords)
                mask    = content_col.str.contains(pattern, case=False, na=False, regex=True)
                matched = df[mask]

                if not matched.empty:
                    matched = matched.copy()
                    matched["_doc_score"] = matched["content"].astype(str).apply(
                        lambda text: self._document_passage_score(query, text)
                    )
                    top_rows = matched.sort_values("_doc_score", ascending=False).head(8)
                else:
                    top_rows = matched

                for _, r in top_rows.iterrows():
                    page = r["page"] if "page" in r.index else "?"
                    text = r["content"] if "content" in r.index else ""
                    _add_passage(page, text)

            # Pass 2c: score ALL pages and return the top scorers. This catches
            # pages where the relevant answer is near, but not exactly on, the
            # query terms selected above.
            if not passage_items and q_keywords:
                scored = df.copy()
                scored["_doc_score"] = scored["content"].astype(str).apply(
                    lambda text: self._document_passage_score(query, text)
                )
                for _, row in scored[scored["_doc_score"] > 0].sort_values(
                    "_doc_score", ascending=False
                ).head(5).iterrows():
                    p_num = row["page"] if "page" in row.index else "?"
                    c_txt = row["content"] if "content" in row.index else ""
                    _add_passage(p_num, c_txt)

        if not passage_items:
            return self._wrap({
                "type": "general",
                "response": (
                    f"I searched the document **{source_name}** but couldn't find "
                    f"relevant information for: *{query}*\n\n"
                    "Try rephrasing your question or check that the correct document is loaded."
                ),
                "confidence": 0.3,
                "_engine": "document_rag_empty",
            }, 0.3, t0)

        passages = [
            passage for _score, passage in sorted(
                passage_items,
                key=lambda item: item[0],
                reverse=True,
            )[:6]
        ]
        context = "\n\n".join(passages)

        # ── 3. LLM synthesizes / extracts the answer from passages ───────────
        # Switch between two modes based on query intent:
        #   EXPLAIN mode  — "explain X", "what is X", "describe X"  → synthesize, use markdown
        #   EXTRACT mode  — "who", "when", "what is the number/code" → quote exact value
        _EXPLAIN_RE = re.compile(
            r'\b(explain|describe|what is|what are|define|definition|meaning|'
            r'overview|tell me about|how does|how do|types of|methods of|'
            r'advantages|disadvantages|compare|difference|significance)\b',
            re.IGNORECASE,
        )
        is_explain_query = bool(_EXPLAIN_RE.search(query))

        if is_explain_query:
            prompt = (
                f"Using the text passages below from the document, write a clear, "
                f"well-structured explanation that answers the question.\n"
                f"Format your answer with:\n"
                f"- A short introductory sentence\n"
                f"- Key points as bullet points or numbered list\n"
                f"- A brief conclusion if relevant\n"
                f"If the passages do not contain enough information, say so clearly "
                f"and summarize what IS available.\n\n"
                f"Question: {query}\n\n"
                f"Passages from document '{source_name}':\n{context[:8000]}\n\n"
                f"Answer:"
            )
            rag_system = (
                "You are a knowledgeable assistant explaining content from a document. "
                "Synthesize the provided passages into a clear, structured explanation. "
                "Use markdown formatting (bold headings, bullet points). "
                "Do not add information not present in the passages, but you may "
                "rephrase and organize the content for clarity."
            )
            max_tok = 600
        else:
            prompt = (
                f"Use ONLY the text passages below to answer the question.\n"
                f"If the answer appears as a number or code next to a label, quote it exactly.\n"
                f"If the answer is NOT in the passages, say: \"Not found in the provided pages.\"\n\n"
                f"Question: {query}\n\n"
                f"Passages:\n{context[:8000]}\n\n"
                f"Answer (be brief and direct):"
            )
            rag_system = (
                "You are a precise document QA assistant. "
                "Extract the exact answer from the passages. "
                "Do not add information not present in the passages."
            )
            max_tok = 300

        llm_answer = None
        try:
            llm_answer = await asyncio.wait_for(
                llm_service.generate(
                    prompt=prompt,
                    system_prompt=rag_system,
                    max_tokens=max_tok,
                    timeout=30,
                    ctx=8192,
                ),
                timeout=35,
            )
        except Exception as _le:
            logger.warning(f"[GW-DOC] LLM extraction failed: {_le}")

        # ── 4. Format response — clean even if LLM failed ─────────────────────
        if llm_answer and llm_answer.strip():
            response_text = llm_answer.strip()
        else:
            # LLM unavailable — format passages clearly so user can read the answer
            lines = [f"📄 **Relevant passages from {source_name}:**\n"]
            for p in passages[:4]:
                lines.append(f"> {p}\n")
            lines.append(
                "\n*The AI model could not summarize — "
                "the answer is in the passages above.*"
            )
            response_text = "\n".join(lines)

        logger.info(f"[GW-DOC] Answered from document {source_name!r} via RAG")
        return self._wrap({
            "type":       "general",
            "response":   response_text,
            "confidence": 0.88 if llm_answer else 0.65,
            "_engine":    "document_rag",
            "_passages":  context[:400],
        }, 0.88 if llm_answer else 0.65, t0)


    def _is_general_knowledge(self, query: str) -> bool:
        """
        True if pure general knowledge / conversational — no data needed.
        LLM answers directly. Used with AND NOT _is_data_question() to prevent
        "what is highest transaction" from being treated as general knowledge.
        """
        import re
        ql = query.lower().strip()

        if re.match(r'^(hi|hello|hey|thanks?|thank\s+you|bye|goodbye|good\s+(morning|afternoon|evening|day)|how\s+are\s+you)\s*[!.?]*$', ql):
            return True

        _DATA_INTENT_WORDS = {
            "total", "sum", "average", "avg", "mean", "count", "how many",
            "largest", "biggest", "highest", "maximum", "max", "smallest",
            "lowest", "minimum", "min", "latest", "recent", "newest",
            "oldest", "earliest", "first", "last", "show", "list", "find",
            "which", "who", "whose", "above", "below", "between",
            "more than", "less than", "top", "bottom", "most", "least",
            "overall", "all", "entire", "breakdown", "distribution",
        }
        if any(w in ql for w in _DATA_INTENT_WORDS):
            return False

        _GENERAL_PATTERNS = re.compile(
            r'^(what\s+is\s+(a\s+|an\s+|the\s+)?'
            r'|what\s+are\s+(the\s+)?(types|kinds|examples|benefits|advantages|disadvantages|differences?)'
            r'|define\s+'
            r'|explain\s+(what|how|why|the\s+concept|me\s+)?'
            r'|how\s+does\s+\w+\s+work'
            r'|how\s+do\s+\w+\s+work'
            r'|tell\s+me\s+about\s+(a\s+|an\s+)?(?!my|our|this|the\s+data)'
            r'|who\s+(invented|created|discovered|founded|is\s+the\s+founder)'
            r'|when\s+was\s+\w+\s+(invented|created|founded|born|established)'
            r'|why\s+is\s+\w+\s+(important|useful|used|needed)'
            r'|what\s+does\s+\w+\s+(stand\s+for|mean|refer\s+to)'
            r'|difference\s+between'
            r')',
            re.IGNORECASE
        )
        return bool(_GENERAL_PATTERNS.match(ql))

    def _is_data_question(self, query: str, sources: list) -> bool:
        """
        True if the question should be answered from the loaded data.
        Checked AFTER _is_general_knowledge — overrides it when data intent exists.
        """
        import re
        ql = query.lower().strip()

        _GENERAL_PATTERNS = re.compile(
            r'^(what\s+is\s+(a\s+|an\s+|the\s+concept|the\s+definition)?'
            r'|what\s+are\s+(the\s+)?(types|kinds|examples|benefits|advantages|disadvantages)'
            r'|define\s+'
            r'|explain\s+(what|how|why|the\s+concept)'
            r'|how\s+does\s+\w+\s+work'
            r'|tell\s+me\s+about\s+(a\s+|an\s+|the\s+)?(?!my|our|this|the\s+data)'
            r'|who\s+(invented|created|discovered|founded)'
            r'|when\s+was\s+\w+\s+(invented|created|founded|born)'
            r'|why\s+is\s+\w+\s+(important|useful|used)'
            r')',
            re.IGNORECASE
        )
        _DATA_INTENT = {
            "largest", "biggest", "highest", "maximum", "max",
            "smallest", "lowest", "minimum", "min",
            "total", "sum", "average", "avg", "mean",
            "latest", "recent", "newest", "oldest", "earliest", "first", "last",
            "how many", "count", "number of",
            "show", "list", "find", "get", "fetch", "display",
            "which", "who", "whose",
            "above", "below", "between", "more than", "less than",
            "before", "after", "during",
            "most", "least", "top", "bottom", "rank", "compare",
            "overall", "all", "entire", "breakdown", "distribution",
        }
        has_data_intent = any(kw in ql for kw in _DATA_INTENT)

        if _GENERAL_PATTERNS.match(ql) and not has_data_intent:
            return False
        if has_data_intent:
            return True

        # Schema overlap check
        q_words = set(re.sub(r"[^a-z0-9 ]", " ", ql).split())
        q_words -= {"a", "an", "the", "is", "are", "of", "in", "for", "to", "do", "i", "my"}
        for src in sources:
            df = src["dataframe"]
            for col in df.columns:
                col_words = set(re.sub(r"[^a-z0-9 ]", " ",
                    re.sub(r'([a-z])([A-Z])', r'\1 \2', col).lower()
                ).split())
                if q_words & col_words:
                    return True
        return False

    def _fallback_kb(self, query: str) -> str:
        """
        Only used when LLM is completely unavailable.
        Greetings handled inline. Everything else → honest "unavailable" message.
        No hardcoded definitions — the LLM answers those, not this method.
        """
        import re
        ql = query.lower().strip()
        if re.match(r'^(hi|hello|hey)\s*[!.?]*$', ql):
            return "Hello! I'm your data assistant."
        if re.match(r'^(thanks?|thank\s+you)\s*[!.?]*$', ql):
            return "You're welcome!"
        if re.match(r'^(bye|goodbye)\s*[!.?]*$', ql):
            return "Goodbye!"
        if re.match(r'^how\s+are\s+you\s*[!.?]*$', ql):
            return "Ready to help with your data!"
        return (
            "The AI model is currently unavailable. Please try again in a moment.\n\n"
            "For data questions (totals, lookups, analysis), the system will still "
            "process them from your loaded datasets."
        )

        """
        Returns True if this question should be answered from the loaded data,
        False if it's a general knowledge / conversational question.

        Strategy — three signals, any one is enough:

        Signal 1: SCHEMA OVERLAP
          Do any words in the query match column names or known values in the
          loaded sources? "largest transaction" → "transaction" matches the
          TransactionAmount column name. This catches the most common case.

        Signal 2: DATA INTENT KEYWORDS
          Words like largest, smallest, total, average, latest, oldest, how many,
          which, who, show me, list — these imply the user wants a computed
          answer from a dataset, not an explanation from general knowledge.

        Signal 3: NEGATIVES — pure general knowledge patterns
          "what is a ...", "explain ...", "how does ... work", "define ..."
          These almost never refer to local data. Mark as general knowledge.

        Note: Signal 3 is checked FIRST. A question like "what is the total
        revenue?" starts with "what is" but contains data intent words — Signal 2
        overrides Signal 3. We only treat it as general if Signal 2 is absent.
        """
        import re

        ql = query.lower().strip()

        # ── Signal 3 first: pure general knowledge patterns ───────────────────
        # These are questions about concepts, not about your data.
        _GENERAL_PATTERNS = re.compile(
            r'^(what\s+is\s+(a\s+|an\s+|the\s+concept|the\s+definition)?'
            r'|what\s+are\s+(the\s+)?(types|kinds|examples|benefits|advantages|disadvantages)'
            r'|define\s+'
            r'|explain\s+(what|how|why|the\s+concept)'
            r'|how\s+does\s+\w+\s+work'
            r'|tell\s+me\s+about\s+(a\s+|an\s+|the\s+)?(?!my|our|this|the\s+data)'
            r'|who\s+(invented|created|discovered|founded)'
            r'|when\s+was\s+\w+\s+(invented|created|founded|born)'
            r'|why\s+is\s+\w+\s+(important|useful|used)'
            r')',
            re.IGNORECASE
        )

        # ── Signal 2: data intent keywords ────────────────────────────────────
        # These imply the user wants a computed answer from a dataset.
        _DATA_INTENT = {
            # aggregation
            "largest", "biggest", "highest", "maximum", "max",
            "smallest", "lowest", "minimum", "min",
            "total", "sum", "average", "avg", "mean",
            "latest", "recent", "newest", "oldest", "earliest", "first", "last",
            "how many", "count", "number of",
            # retrieval
            "show", "list", "find", "get", "fetch", "display",
            "which", "who", "whose",
            # filtering
            "above", "below", "between", "more than", "less than",
            "before", "after", "during",
            # comparison
            "most", "least", "top", "bottom", "rank", "compare",
        }

        has_data_intent = any(kw in ql for kw in _DATA_INTENT)

        # If it matches a pure general pattern AND has no data intent → general
        if _GENERAL_PATTERNS.match(ql) and not has_data_intent:
            logger.debug(f"[_is_data_question] general pattern match, no data intent → False")
            return False

        # If it has data intent keywords → very likely a data question
        if has_data_intent:
            logger.debug(f"[_is_data_question] data intent keyword found → True")
            return True

        # ── Signal 1: schema overlap ───────────────────────────────────────────
        # Check if query words appear in column names across loaded sources.
        q_words = set(re.sub(r"[^a-z0-9 ]", " ", ql).split())
        q_words -= {"a", "an", "the", "is", "are", "of", "in", "for", "to", "do", "i", "my"}

        for src in sources:
            df = src["dataframe"]
            for col in df.columns:
                col_words = set(re.sub(r"[^a-z0-9 ]", " ",
                    re.sub(r'([a-z])([A-Z])', r'\1 \2', col).lower()
                ).split())
                if q_words & col_words:
                    logger.debug(f"[_is_data_question] schema overlap: {q_words & col_words} → True")
                    return True

        # No signal matched → treat as general knowledge
        logger.debug(f"[_is_data_question] no signals matched → False")
        return False

    def _finalize(self, result, cache_key, t0, retry_used=False, validation_penalty=0.0,
                  session_id=None, query=None):
        # Fix 6: Dynamic confidence — computed from actual execution path
        base = result.get("confidence", 0.92)
        if result.get("_llm_failed"):
            base = 0.6          # fallback KB — lower confidence
        elif result.get("_engine") == "legacy_fallback":
            base = 0.7          # legacy NLP chain — less reliable than LLM
        elif result.get("_engine") == "llm_data_fallback":
            base = 0.75         # LLM code ran but Phase 2 reasoning failed
        if retry_used:
            base = max(0.1, base - 0.1)     # retry succeeded but first attempt failed
        if validation_penalty:
            base = max(0.1, base - validation_penalty)  # Fix 4: penalty for validation fix
        result["confidence"] = round(base, 3)
        out = self._wrap_with_hash(result, base, t0, cache_key)
        # Fix 2: Only cache high-confidence non-error results
        self._store_cache(cache_key, out, min_confidence=0.75)
        if session_id:
            try:
                clarification_state = result.get("_clarification_state")
                if result.get("type") == "clarification_needed":
                    if clarification_state:
                        set_pending_clarification(session_id, clarification_state)
                    else:
                        set_pending_clarification(
                            session_id,
                            _build_pending_clarification_state(
                                query or result.get("original_query", ""),
                                result.get("question", "Could you be more specific?"),
                                result.get("options", []),
                                result.get("ambiguity_type", "underspecified"),
                            ),
                        )
                else:
                    clear_pending_clarification(session_id)
            except Exception as _ce:
                logger.debug(f"[GW] Could not update pending clarification state: {_ce}")
        # STEP 3: Store turn in session history so Phase 1 gets context on follow-ups
        if session_id and query and base >= 0.7:
            try:
                _summary = self._summarize_result_for_context(result, query)
                _sess = session_store.get(session_id) or {}
                _history = _sess.get("turn_history", [])
                # FIX (Pagination Context): also persist the pandas code that was
                # executed so Phase 1 can write offset-aware follow-up queries
                # (e.g. see df.head(5) was run last time → write df.iloc[5:10] next)
                _executed_code = result.get("_pandas_code_executed", "")
                _history.append({
                    "query": query,
                    "result_summary": _summary,
                    "pandas_code": _executed_code,
                })
                # Keep last 10 turns only
                _sess["turn_history"] = _history[-10:]
                session_store.set(session_id, _sess)
            except Exception as _se:
                logger.debug(f"[GW] Could not store turn history: {_se}")
        return out

    def _summarize_result_for_context(self, result: dict, query: str) -> str:
        """
        Build a short human-readable summary of a result for session context.
        Keeps summaries under ~120 chars so they don't blow Phase 1 token budget.
        """
        rtype = result.get("type", "")
        if rtype == "field_answer":
            return f"{result.get('field','field')}: {result.get('value','?')}"
        if rtype == "single_record":
            rec = result.get("record", {})
            # Include name + up to 3 key fields
            parts = []
            for k in ["Name", "ClientName", "EmployeeName", "ID", "ClientID"]:
                if k in rec:
                    parts.append(f"{k}={rec[k]}")
                    break
            for k in list(rec.keys())[:4]:
                if k not in ("Name", "ClientName", "EmployeeName", "ID", "ClientID"):
                    parts.append(f"{k}={rec[k]}")
            return "Record: " + ", ".join(str(p) for p in parts[:4])
        if rtype in ("aggregate", "multi_source"):
            return result.get("formatted_answer", "")[:120]
        if rtype == "analysis":
            return result.get("response", "")[:120]
        if rtype == "general":
            return result.get("response", "")[:120]
        if rtype == "clarification_needed":
            question = result.get("question", "")
            options = result.get("options", []) or []
            option_text = ", ".join(str(opt) for opt in options[:3])
            return f"Clarification asked: {question} Options: {option_text}"[:120]
        if rtype in ("count", "category_count"):
            return result.get("formatted_answer", str(result.get("count", "")))[:120]
        return f"Result type={rtype} for: {query[:60]}"

    def _wrap(self, result, confidence, t0, **extra):
        out = {
            "result":           result,
            "confidence_score": round(confidence, 3),
            "execution_time":   round(time.time() - t0, 3),
        }
        out.update({k: v for k, v in extra.items() if v is not None})
        return out

    def _wrap_with_hash(self, result, confidence, t0, cache_key, **extra):
        out = self._wrap(result, confidence, t0, **extra)
        out["query_hash"] = cache_key
        return out

    def _store_cache(self, key, result, min_confidence=0.75):
        # Fix 2: Never cache errors, fallback KB answers, or low-confidence results.
        # Caching a wrong/degraded answer means every future identical query gets
        # the same wrong answer — far worse than a cache miss.
        rtype = (result.get("result") or {}).get("type")
        if rtype in ("error", None):
            return
        inner = result.get("result", {}) or {}
        if inner.get("_llm_failed"):
            logger.debug("[GW] Not caching: LLM failed result")
            return
        score = result.get("confidence_score", 0)
        if score < min_confidence:
            logger.debug(f"[GW] Not caching: confidence {score:.2f} < {min_confidence}")
            return
        _cache_set(key, result)
        if _redis_cache is None:
            if len(self._local_cache) >= self._local_cache_max:
                del self._local_cache[next(iter(self._local_cache))]
            self._local_cache[key] = result

    def invalidate_source_cache(self):  #resets the cached sources.
        self._cached_sources    = []
        self._cached_source_ids = None
        self._local_cache.clear()
        _cache_delete_pattern("*")
        logger.info("[GW] caches cleared")

    async def record_feedback(self, query_hash, feedback, correction=None):
        try:
            from app.services.continuous_learner import continuous_learner
            continuous_learner.record_feedback(query_hash, feedback, correction)
        except Exception as e:
            logger.warning("[GW] record_feedback failed: %s", e)

        # Step 4: thumbs-up → promote to example store so future queries
        # can retrieve this pattern without it living in _PHASE1_SYSTEM.
        if feedback == "thumbs_up" and query_hash:
            try:
                # Retrieve the cached result to extract the query text and plan.
                cached = _cache_get(query_hash) or self._local_cache.get(query_hash)
                if cached:
                    inner   = cached.get("result") or {}
                    orig_q  = inner.get("original_query", "") or inner.get("query", "")
                    phase1  = inner.get("_phase1_plan") or {}
                    rt      = phase1.get("response_type", "")
                    qp      = phase1.get("query_pattern", "")
                    pc      = phase1.get("pandas_code", "")
                    notes   = phase1.get("understanding", "")
                    if orig_q and rt:
                        from app.services.example_store import example_store
                        example_store.add(
                            query           = orig_q,
                            response_type   = rt,
                            query_pattern   = qp,
                            pandas_code     = pc,
                            notes           = notes,
                            promoted_from_hash = query_hash,
                        )
                        logger.info("[GW] thumbs_up promoted to example store: hash=%s", query_hash[:8])
            except Exception as _promo_e:
                logger.debug("[GW] Example promotion failed (non-fatal): %s", _promo_e)

        return {"status": "recorded"}

    async def get_learning_report(self):
        try:
            from app.services.continuous_learner import continuous_learner
            return continuous_learner.get_learning_report()
        except Exception:
            return {}

    async def get_data_quality_report(self, source_ids=None):
        from app.services.query_service import query_service as legacy_qs
        from app.services.data_quality import preprocess
        from app.services.schema_intelligence import schema_intelligence
        sources = await legacy_qs.load_data_sources(source_ids)
        reports = []
        for src in sources:
            try:
                schema = schema_intelligence.get_schema(src["name"])
                roles  = {col: cp.role for col, cp in schema.columns.items()} if schema else {}
                _, report = preprocess(src["dataframe"], src["name"], column_roles=roles)
                reports.append({
                    "dataset":         src["name"],
                    "quality_score":   report.score,
                    "issues":          report.issues,
                    "transformations": report.transformations,
                    "rows":            src.get("row_count", len(src["dataframe"])),
                })
            except Exception as e:
                logger.warning(f"Quality report failed for {src['name']}: {e}")
        return reports

    async def get_entity_relationships(self, source_ids=None):
        from app.services.query_service import query_service as legacy_qs, fmt_val, clean_for_json
        from app.services.entity_linker import get_entity_graph
        sources = await legacy_qs.load_data_sources(source_ids)
        graph   = get_entity_graph()
        graph.build(sources)
        return graph.get_all_relationships()


intelligent_query_gateway = IntelligentQueryGateway()
