"""
query_service.py — v17 (DECOMPOSITION PHASE 2 COMPLETE)
===============================================

The legacy orchestration layer (now mostly a compatibility re-export file). Points to the new decomposed modules below for backward compatibility.


DECOMPOSITION: Several large logical groups have been extracted into
focused modules. This file re-exports them for backward compatibility.
All new code should import directly from the focused modules.

New modules (imported below):
  query_formatters.py   — fmt_num, fmt_val, clean_rec, fdesc
  id_retrieval.py       — detect_id_in_query, is_uuid, val_matches_source_id_format
  source_router.py      — filter_sources_by_role, pick_source, _is_reference_source
  executive_summary.py  — generate_executive_summary

Phase 2 extractions (new modules, imported below for backward compat):
  filter_engine.py      — find_categorical_filters, extract_numeric_filters
  column_resolver.py    — detect_operation, detect_target_column
  query_orchestrator.py — QueryService class, query_service singleton


v15 UPGRADES (on top of v14 Phase 1):
---------------------------------------

U-5  Semantic Column Ranking (Upgrade 4 from design doc)
     schema_cache.rank_columns_for_query() now accepts query_embedding.
     Combined score: 0.6 × cosine_similarity + 0.4 × lexical_score.
     Query is embedded once per analytics call using semantic_service.embed().
     Embedding is passed to detect_target_column() and _find_ambiguous_columns().

     Catches what lexical matching misses:
       "headcount"  → finds "EmployeeCount" (semantic: both about people counts)
       "turnover"   → finds "Revenue"       (semantic: both about income)
       "wage"       → finds "Salary"        (semantic: synonyms)
       "spend"      → finds "Expenditure"   (semantic: both about spending)

U-6  Ambiguity Tracking (Upgrade 5 from design doc — Learning Expansion)
     _build_column_disambiguation() → records columns SHOWN via preference_service
     _execute_with_chosen_column()  → records column CHOSEN via preference_service
     _find_ambiguous_columns()      → boosts scores using get_disambiguation_boost()

     Effect: After user picks "TransactionAmount" for "credit amount" 3 times,
     it scores 0.36 higher → system auto-resolves without disambiguation.

U-7  Failed Query Recording (Upgrade 5 continued)
     After any zero-result execution, records to preference_service.record_failed_query().
     Before applying uncertain filters, checks preference_service.is_known_bad_filter().
     Effect: Filter that fails repeatedly gets suppressed automatically.

U-8  Column Usage Weights (Upgrade 5 continued)
     After every successful execution, calls preference_service.increment_column_weight().
     _find_ambiguous_columns() adds get_global_column_weight() to score.
     Effect: Frequently-used columns get a persistent cross-session boost.

v14 UPGRADES (carried forward):
  U-1: Schema Cache integration
  U-2: Column/Value separation (find_categorical_filters Phase 1/2)
  U-3: Constraint Engine (identifier columns blocked from aggregation)
  U-4: Schema-guided column ranking (lexical via name_tokens)

------------------------------

U-1  Schema Cache Integration
     schema_cache is now imported and used throughout.
     Loaded from DB at startup via load_data_sources().
     Updated instantly when new data is ingested.

U-2  Column / Value Separation  (Upgrade 2 from design doc)
     find_categorical_filters() now uses schema_cache.find_value_in_dimensions()
     as Phase 1 (fast pre-indexed lookup) before the live DataFrame scan.
     This separates:
       Phase 1: "What columns are referenced?" (column intent)
       Phase 2: "What values filter those columns?" (value intent)
     Result: O(columns × top_values) not O(rows × columns) for value matching.

U-3  Constraint Engine  (Upgrade 3 from design doc)
     _analytics_query() calls schema_cache.validate_aggregation() before execution.
     Prevents: SUM of identifier columns, AVG of category columns, etc.
     detect_target_column() uses schema_cache to exclude identifier columns
     from aggregation targets — IDs are never valid SUM/AVG targets.

U-4  Schema-Guided Column Ranking  (Upgrade 4 from design doc)
     _find_ambiguous_columns() now uses schema_cache.rank_columns_for_query()
     for primary scoring, supplemented by _col_is_relevant_to_query() for
     sources not yet in the cache (backward compatible).

U-5  Smart ID Detection Enhancement
     _id_search() uses schema_cache.get_id_columns() to scan identifier
     columns first, reducing false-positive matches in non-ID columns.

U-6  Startup Cache Load
     load_data_sources() calls schema_cache.load_from_db() on first run,
     so all existing ingested sources get their profiles loaded into memory.


ROOT CAUSES FIXED:
------------------

RC-1  ID searches (UUID / row-zvqq / TX000008) route to count/retrieval
      ROOT CAUSE: NLP runs BEFORE _classify. If NLP returns intent="filter"
      or "aggregate", _classify (which holds all ID regexes) is NEVER called.
      So UUIDs, flex-IDs and alphanumeric IDs get routed to _retrieval/analytics.
      FIX: Check ALL ID patterns FIRST in process_query before any NLP call.
      If an ID is detected, force exact_lookup and skip NLP entirely.

RC-2  Disambiguation shows irrelevant columns (CustomerAge, TransactionDuration,
      LoginAttempts, reference, AccountBalance for "total credit amount")
      ROOT CAUSE: _find_ambiguous_columns calls semantic.similarity(ql, col)
      with threshold=0.2. semantic("total credit amount", "CustomerAge") > 0.2
      because "amount" has broad semantic relatedness. Every numeric column passes.
      FIX: Require at LEAST ONE query word to appear as a word in the column name
      (lexical gate). Only bypass this gate for semantic > 0.70 (very high).
      This eliminates CustomerAge, TransactionDuration, LoginAttempts, reference.

RC-3  Clicking "amount" in disambiguation picks "Amount of Credit Cards" (wrong)
      ROOT CAUSE: _execute_with_chosen_column uses:
          `chosen_col.lower() in c.lower()`
      "amount" IS in "Amount of Credit Cards" → first match wins → wrong column.
      FIX: Priority order: (1) exact match, (2) word-boundary match using \b,
      (3) whole-word prefix match. Never use simple substring.

RC-4  "women age between 30-40" in dual-group: female filter disappears
      ROOT CAUSE: The cat_query stripping regex removes "age between 30 and 40",
      leaving "women". Then find_categorical_filters("women", df) is called.
      If NLP _understand("women", df) fires and returns intent=aggregate/empty,
      the token-level synonym matching may not run if there's a subtle early-exit.
      Additionally, for part 2 the GROUNDING CHECK uses `part_lower` which is
      the FULL part including "age between 30 and 40" — matched_term="women"
      IS in part_lower so it passes. But the issue is the cat_query call itself
      may receive an empty string if stripping is too aggressive.
      FIX: (a) Never let cat_query be empty — always pass at least the
      categorical-looking words. (b) After cat_f extraction, if a part contains
      a gender synonym but cat_f has no gender filter, inject it directly.
      This is data-driven (checks actual column values), not rule-based.

RC-5  Value-filtered disambiguation adds irrelevant columns (CustomerAge etc.)
      ROOT CAUSE: _find_value_filtered_options adds ALL numeric columns from
      a source when ANY categorical value matches. It adds TransactionAmount
      but ALSO CustomerAge, TransactionDuration, LoginAttempts.
      FIX: Apply the same lexical gate used in RC-2 to value-filtered options.
      Only include a numeric column if at least one of its name words appears in
      the query, OR if semantic similarity > 0.55 to the core query concept.

RC-6  "Total credit amount" → clicking 'amount' still loops (pre-filter issue)
      ROOT CAUSE: When a value-filtered option is clicked, the pre_filter
      (e.g. TransactionType=Credit) must be passed into _execute_with_chosen_column.
      The disambiguation widget was not carrying pre_filter into the re-run.
      FIX: The disambiguation_required response includes pre_filter per option.
      The query router reads it from the request and passes to _execute_with_chosen_column.
"""

import pandas as pd
import numpy as np
from typing import Optional, List, Tuple, Dict
import re
import json
import time
import math
import logging
import os
from difflib import SequenceMatcher
from app.services.llm_service import llm_service
from app.services.vector_service import vector_service
from app.models.database import SessionLocal, DataSource
from app.utils.json_helpers import clean_for_json, clean_dataframe
import re as _re  # alias kept for compatibility with _re.sub calls below
logger = logging.getLogger(__name__)

# ── Imports from decomposed modules ───────────────────────────────────────────
# Phase 1 extraction: the functions below now live in focused modules.
# They are imported here for backward compatibility — callers that import
# directly from query_service.py continue to work unchanged.
from app.services.query_formatters import (
    fmt_num, fmt_val, clean_rec,
    fdesc as _fdesc,
)
from app.services.id_retrieval import (
    detect_id_in_query as _detect_id_in_query,
    is_uuid as _is_uuid,
    val_matches_source_id_format as _val_matches_source_id_format,
    _get_id_columns,
    _learn_id_pattern,
    _UUID_RE, _FLEX_ID_RE, _ALPHA_ID_RE, _ID_COLUMN_SIGNALS,
    _ID_FALSE_POSITIVES,
)
# from app.services.source_router import (
#     filter_sources_by_role as _filter_sources_by_role,
#     pick_source,
#     _is_reference_source,
#     _is_geo_query,
#     _tokenize_col_name,
#     _source_matches_role_global,
#     _ROLE_SOURCE_SIGNALS,
#     _BANKING_EXCLUSIVE_COLS,
#     _EMPLOYEE_EXCLUSIVE_COLS,
# )
from app.services.executive_summary import (
    generate_executive_summary,
    _build_executive_prompt,
    _fallback_summary,
)

# ── Phase 2 extractions (re-exported for backward compatibility) ───────────────
# from app.services.filter_engine import find_categorical_filters
from app.services.column_resolver import detect_operation, detect_target_column
# from app.services.query_orchestrator import QueryService, query_service

# ── Semantic ───────────────────────────────────────────────────────────────────
try:
    from app.services.semantic_service import semantic
    SEM_OK = True
except ImportError:
    SEM_OK = False
    semantic = None

# ── NLP Engine ────────────────────────────────────────────────────────────────
NLP_OK = False
nlp_engine = None
try:
    from app.services.nlp_query_engine import nlp_engine as _nlp_impl
    if _nlp_impl is not None:
        if not hasattr(_nlp_impl, "understand") and hasattr(_nlp_impl, "understand_query"):
            _nlp_impl.understand = _nlp_impl.understand_query
        nlp_engine = _nlp_impl
        NLP_OK = True
        logger.info("✅ NLP Engine loaded")
except Exception as e:
    logger.warning(f"⚠️ NLP not available: {e}")

# ── Services ───────────────────────────────────────────────────────────────────
try:
    from app.services.preference_service import preference_service
    PREFS_OK = True
except ImportError:
    PREFS_OK = False
    preference_service = None

# ── U-1: Schema Intelligence Cache ────────────────────────────────────────────
SCHEMA_CACHE_OK = False
_schema_cache   = None
try:
    from app.services.schema_cache import schema_cache as _schema_cache_impl
    _schema_cache   = _schema_cache_impl
    SCHEMA_CACHE_OK = True
    logger.info("✅ SchemaCache loaded")
except Exception as _sce:
    logger.warning(f"⚠️  SchemaCache not available: {_sce}")

_schema_cache_bootstrapped = False  # ensure load_from_db runs once

# ── In-memory dataframe cache ─────────────────────────────────────────────────
# Maps file_path → {mtime, df}. Capped at 50 entries — evicts oldest on overflow.
_df_file_cache: dict = {}
_DF_CACHE_MAX = 50

_schema_intelligence = None
try:
    from app.services.schema_intelligence import schema_intelligence as _schema_intelligence
except ImportError:
    pass
# ── U-5: Query Embedding for Semantic Column Ranking ──────────────────────────
# We reuse the semantic_service embed() which is already cached per text.
# embed_query() wraps it safely — returns None if semantic not available.


def embed_query(text: str):
    """
    Embed a query string for semantic column matching.
    Returns numpy array or None if semantic service unavailable.
    Cached inside semantic_service._cache — zero cost for repeated queries.
    """
    if not SEM_OK or semantic is None:
        return None
    try:
        import numpy as np
        vec = semantic.embed(text)
        return np.array(vec, dtype=np.float32) if not hasattr(vec, "dtype") else vec
    except Exception as e:
        logger.debug(f"embed_query failed: {e}")
        return None

# ═══════════════════════════════════════════════════════════════
#  ID DETECTION — runs BEFORE NLP (RC-1 FIX)
# ═══════════════════════════════════════════════════════════════
_UUID_RE     = re.compile(r'\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b', re.I)
_FLEX_ID_RE = re.compile(
    r'(?<!\w)([a-zA-Z]{2,10}[_\-~.][a-zA-Z0-9]{2,}(?:[._\-~][a-zA-Z0-9]+)*)(?!\w)',
    re.IGNORECASE
)

_ALPHA_ID_RE = re.compile(r'\b([A-Za-z]{1,8}[-_]?[0-9]{3,10})\b')

# Words that look like IDs but are never record identifiers
_ID_FALSE_POSITIVES = {
    "ac", "dc", "vp", "md", "hr", "it", "id", "no", "ok", "us",
    "uk", "eu", "pm", "am", "gm", "co", "inc", "ltd",
}
# Column name words that strongly indicate an ID/key column
# Used by _id_search to restrict the contains-fallback to relevant columns
_ID_COLUMN_SIGNALS = {
    "id", "uuid", "guid", "key", "ref", "reference", "code", "number",
    "num", "no", "identifier", "token", "rowid", "recordid",
}



def _get_id_columns(df: pd.DataFrame, source_name: str = None) -> List[str]:
    if SCHEMA_CACHE_OK and _schema_cache and source_name:
        try:
            cached = _schema_cache.get_id_columns(source_name)
            if cached:
                return [c for c in cached if c in df.columns]
        except Exception:
            pass

    # Heuristic 1: column name contains an ID signal word
    result = []
    for col in df.columns:
        cw = set(re.sub(r"[_\-\s]", " ", col.lower()).split())
        if cw & _ID_COLUMN_SIGNALS:
            result.append(col)
    if result:
        return result

    # Heuristic 2 (fallback): data-content — high uniqueness + consistent format
    for col in df.columns:
        s = df[col]
        if pd.api.types.is_numeric_dtype(s):
            continue
        non_null = s.dropna()
        if len(non_null) == 0:
            continue
        uniq_ratio = non_null.nunique() / max(len(non_null), 1)
        if uniq_ratio < 0.85:
            continue
        # Check if values share a common structural pattern
        sample = non_null.astype(str).head(20).tolist()
        if any(re.search(r'[A-Za-z]{1,8}[-_~]?[0-9A-Za-z]{2,}', v) for v in sample[:3]):
            result.append(col)
    return result


def _learn_id_pattern(id_col_values: pd.Series) -> Optional[re.Pattern]:
    r"""
    Learn the ID format used in a column by sampling its values.
    Returns a compiled regex that matches the format, or None.

    Examples of learned patterns:
      ["PKR81288", "PKR65833"] → r'^PKR\d+$'
      ["TX-000008", "TX-000012"] → r'^TX-\d+$'
      ["EMP001", "EMP002"]  → r'^EMP\d+$'
      ["00000000-...UUID..."] → r'^[0-9a-f]{8}-...$'  (UUID pattern)
    """
    samples = (
        id_col_values
        .dropna()
        .astype(str)
        .str.strip()
        .loc[lambda s: s.str.len() > 0]
        .head(50)
        .tolist()
    )
    if not samples:
        return None

    # Build a generalised pattern from samples:
    # 1. Find a common alphabetic prefix (e.g. "PKR", "TX", "EMP")
    # 2. Determine what follows (digits, alphanumeric, UUID segments, etc.)

    def _to_abstract(val: str) -> str:
        r"""Replace digit runs with \d+ and letter runs with [A-Z]+."""
        val = re.sub(r'\d+', r'\\d+', val)
        val = re.sub(r'[A-Za-z]+', r'[A-Za-z]+', val)
        return val

    abstracts = [_to_abstract(s) for s in samples]
    # Use the most common abstract pattern
    from collections import Counter
    most_common_pattern, count = Counter(abstracts).most_common(1)[0]

    # Only trust the pattern if it covers most samples
    coverage = count / len(samples)
    if coverage < 0.5:
        # Too varied — no reliable pattern, allow any
        return None

    try:
        return re.compile(r'^' + most_common_pattern + r'$', re.IGNORECASE)
    except re.error:
        return None


def _val_matches_source_id_format(val: str, df: pd.DataFrame,
                                   source_name: str = None) -> bool:
    """
    Returns True if `val` matches the ID format used by this source's
    ID columns. Returns True if no pattern can be determined (safe fallback).

    This prevents a UUID query from scanning a PKR-ID dataset.
    """
    id_cols = _get_id_columns(df, source_name)
    if not id_cols:
        return True  # no ID columns detected — allow search

    for col in id_cols:
        pattern = _learn_id_pattern(df[col])
        if pattern is None:
            return True  # can't determine format — allow search
        if pattern.match(val.strip()):
            return True  # val matches this column's ID format

    return False  # val doesn't match ANY ID column format in this source

def _detect_id_in_query(query: str) -> Optional[str]:
    """
    RC-1 FIX: Detect IDs BEFORE NLP routing.
    Returns the detected ID string or None.
    Priority: UUID > Flex-ID > Alphanumeric ID.
    """
    m = _UUID_RE.search(query)
    if m:
        return m.group(0)

    m = _FLEX_ID_RE.search(query)
    if m:
        return m.group(0)

    m = _ALPHA_ID_RE.search(query)
    if m:
        val = m.group(1)
        # Filter false positives: must have digits and not be a common abbreviation
        if re.search(r'\d', val) and val.upper() not in _ID_FALSE_POSITIVES:
            return val

    return None

def _is_uuid(val: str) -> bool:
    """Return True if val matches a full UUID pattern."""
    return bool(_UUID_RE.fullmatch(val.strip()))


def _extract_field_hint_from_id_query(query: str, detected_id: str) -> str:
    """
    RC-1b: Extract a single-field hint from a query that also contains an ID.

    Handles patterns such as:
      "what is the age of PKR60181"       → "age"
      "what is PKR60181's salary"         → "salary"
      "age of PKR60181"                   → "age"
      "give me the nationality of TX001"  → "nationality"

    Returns the field hint string, or "" if no specific field is requested.
    """
    # Remove the detected ID from the query so it doesn't confuse the patterns
    q_clean = re.sub(re.escape(detected_id), "", query, flags=re.IGNORECASE).strip()

    # Pattern 1: "what is (the) FIELD of / for ..."  or  "give me (the) FIELD of ..."
    m = re.search(
        r'(?:what\s+is|what\'?s|show|get|find|tell\s+me|give\s+me)\s+(?:the\s+)?'
        r'([a-zA-Z][a-zA-Z _]{1,40}?)'
        r'\s+(?:of|for)\s*\??$',
        q_clean, re.IGNORECASE
    )
    if m:
        return m.group(1).strip()

    # Pattern 2: possessive  "ID's FIELD"  — after stripping the ID the remnant is  "'s FIELD"
    m = re.search(r"'s?\s+([a-zA-Z][a-zA-Z _]{1,40}?)\s*\??$", q_clean, re.IGNORECASE)
    if m:
        return m.group(1).strip()

    # Pattern 3: bare  "FIELD of / for"  at the start (after ID removal)
    m = re.match(r'^([a-zA-Z][a-zA-Z _]{1,30}?)\s+(?:of|for)\s*\??$', q_clean.strip(), re.IGNORECASE)
    if m:
        return m.group(1).strip()

    # Pattern 4: strip stop-words and return whatever meaningful token(s) remain.
    # This is intentionally generic — works for ANY column name, not just known ones.
    _STOP = {
        "what", "is", "the", "of", "for", "a", "an", "in", "on",
        "tell", "me", "show", "get", "find", "give", "please",
        "client", "customer", "employee", "user", "person", "record",
        "their", "his", "her", "this", "that", "about", "details",
    }
    tokens = [
        w for w in re.sub(r"[^a-z0-9 ]", " ", q_clean.lower()).split()
        if w not in _STOP and len(w) > 1
    ]
    if tokens:
        return " ".join(tokens)

    return ""


# ═══════════════════════════════════════════════════════════════
#  MEMORY
# ═══════════════════════════════════════════════════════════════
from app.services.session_store import remember, recall
        # (the session_store module provides thread-safe, TTL-bounded replacements)

# ═══════════════════════════════════════════════════════════════
#  FORMATTING
# ═══════════════════════════════════════════════════════════════
def fmt_num(v) -> str:
    if v is None:
        return "N/A"
    try:
        f = float(v)
        if math.isnan(f) or math.isinf(f):
            return "N/A"
        if f == int(f):
            return f"{int(f):,}"
        return f"{round(f,2):,.2f}".rstrip('0').rstrip('.')
    except Exception:
        return str(v)

def fmt_val(v) -> str:
    if v is None:
        return "N/A"
    if isinstance(v, (int, float, np.integer, np.floating)):
        return fmt_num(v)
    s = str(v).strip()
    if s in ("nan","None","NaT",""):
        return "N/A"
    m = re.match(r'^(\d{4}-\d{2}-\d{2})\s00:00:00$', s)
    if m:
        return m.group(1)
    return s

def clean_rec(rec: Dict) -> Dict:
    return {k: fmt_val(v) for k, v in rec.items()
            if k not in ("source","record_index","__index__")
            and fmt_val(v) not in ("N/A","")}

# ═══════════════════════════════════════════════════════════════
#  NLP WRAPPER
# ═══════════════════════════════════════════════════════════════
def _nlp_understand(query: str, df: pd.DataFrame, session_id: str = None) -> Dict:
    if not NLP_OK or nlp_engine is None:
        return {}
    try:
        if hasattr(nlp_engine, "understand"):
            u = nlp_engine.understand(query, df, session_id=session_id)
        elif hasattr(nlp_engine, "understand_query"):
            u = nlp_engine.understand_query(query, df, session_id)
        else:
            return {}
        if u and "target_column" in u and "lookup_value" not in u:
            entities = u.get("entities", {})
            persons  = entities.get("PERSON", [])
            if persons:
                u["lookup_value"] = persons[0]
                u["lookup_field"] = None
        return u or {}
    except Exception as e:
        logger.warning(f"NLP understand failed: {e}")
        return {}

# ═══════════════════════════════════════════════════════════════
#  STOP WORDS
# ═══════════════════════════════════════════════════════════════
_FILTER_STOP = {
    "how","many","have","who","are","we","what","is","the","a","an","and","or",
    "of","in","on","at","for","to","do","all","my","our","give","me","show",
    "list","find","get","fetch","total","count","records","with","that","those",
    "where","above","below","greater","less","more","than","between","under","over",
    "was","were","been","would","could","should","does","did","number","as","by",
    "from","into","through","during","before","after","about","against","any",
    "each","few","further","once","same","so","such","then","there","these",
    "they","too","very","just","s","t","can","will","not","also","has",
    "much","sum","average","amount","data","info","information","details",
    "record","source","sources",
}

# Extended stop set for VALUE scanning only — prevents analytical/financial concept words
# from being matched as categorical data values (e.g. "revenue" should never match a
# row value "revenue" in a transaction type column when asking "total revenue generated").
_VALUE_SCAN_STOP = _FILTER_STOP | {
    # Analytical/financial concepts that are query intents, not data values to filter on
    "revenue", "profit", "profitable", "profitability", "loss", "losses",
    "income", "expense", "expenses", "expenditure", "salary", "salaries",
    "generated", "generate", "earned", "earn", "earning", "earnings",
    "bank", "banking", "banks", "investment", "investments", "savings",
    "interest", "financial", "finance", "money", "cash", "fund", "funds",
    "growth", "performance", "return", "yield", "turnover", "margin",
    "net", "gross", "overall", "combined", "aggregate", "breakdown",
    "black", "red", "positive", "negative",
}

_COMMON_ENGLISH = {
    "the","a","an","is","are","was","were","have","has","had","do","does","did",
    "will","would","could","should","can","and","or","but","if","then","than",
    "not","no","this","that","these","those","what","which","who","how",
    "where","when","total","count","sum","show","find","get","new","old",
}

_SUFFIX_ONLY = {"jr","sr","ii","iii","iv","vi","vii","viii","ix","xi","xii",
                "phd","md","dds","esq","cpa"}

_FULL_RECORD_WORDS = {
    "details","detail","info","information","profile","record","data",
    "everything","all","full","summary","overview","report","complete",
    "about","brief","snapshot","view",
}

def _col_words(col: str) -> set:
    col = re.sub(r'([a-z])([A-Z])', r'\1 \2', col)
    col = re.sub(r'[_\-\s]+', ' ', col)
    return set(col.lower().split())

def _looks_like_proper_noun(original_token: str) -> bool:
    t = original_token.strip()
    if len(t) < 3:
        return False
    if t.isupper() and t.lower() not in _COMMON_ENGLISH:
        return True
    if t[0].isupper() and t[1:].islower() and len(t) >= 4:
        return t.lower() not in _COMMON_ENGLISH
    return False

def _token_is_proper_noun_in_query(tok_lower: str, original_query: str) -> bool:
    for word in original_query.split():
        clean = word.strip("?.,!;:'\"()")
        if clean.lower() == tok_lower:
            return _looks_like_proper_noun(clean)
    return False

# ═══════════════════════════════════════════════════════════════
#  RC-2 FIX: LEXICAL GATE for numeric column relevance
# ═══════════════════════════════════════════════════════════════

# Stop words for COLUMN RELEVANCE scoring — deliberately keeps domain
# financial/measurement terms so TransactionAmount, AccountBalance etc.
# can match "total credit amount" via their column name words.
_COL_RELEVANCE_STOP = {
    "how","many","have","who","are","we","what","is","the","a","an","and","or",
    "of","in","on","at","for","to","do","all","my","our","give","me","show",
    "list","find","get","fetch","total","count","records","with","that","those",
    "where","above","below","greater","less","more","than","between","under","over",
    "was","were","been","would","could","should","does","did","number","as","by",
    "from","into","through","during","before","after","about","against","any",
    "each","few","further","once","same","so","such","then","there","these",
    "they","too","very","just","s","t","can","will","not","also","has",
    "data","info","information","details","record","source","sources",
    # NOTE: "amount","balance","credit","debit","salary" etc. are intentionally
    # NOT in this stop list — they are query-relevant financial terms.
}

# Domain financial/measurement terms — if a column name contains ANY of these,
# the column is automatically considered potentially relevant to financial queries.
# This is purely structural (word lists), not domain-specific rules.
_DOMAIN_FINANCIAL_TERMS = {
    "amount","balance","credit","debit","salary","wage","income","payment",
    "price","cost","revenue","profit","loss","fee","charge","loan","deposit",
    "saving","value","fund","expenditure","expense","earning","capital",
    "equity","liability","asset","interest","rate","total","sum","net","gross",
    "outstanding","due","paid","received","sent","transferred","withdrawn",
    "invested","spent","charged","billed","refunded","returned",
}

def _col_is_relevant_to_query(col: str, q_words: set, ql: str,
                               sem_threshold: float = 0.70) -> float:
    """
    Return a relevance score > 0 only if the column is MEANINGFULLY related
    to the query. Returns 0.0 if the column should be excluded.

    Two-gate approach:
    Gate 1 — LEXICAL: q_words (using _COL_RELEVANCE_STOP, keeping domain terms)
              overlap with column name words.
    Gate 2 — DOMAIN: column name contains a known financial/measurement term
              AND that term is semantically plausible in the query context.
    Gate 3 — SEMANTIC fallback (high threshold, last resort).

    This correctly shows: Amount of Credit Cards, TransactionAmount, AccountBalance
    This correctly hides: CustomerAge, TransactionDuration, LoginAttempts, reference
    """
    cw = _col_words(col)

    # Gate 1: direct query word overlap (using the lighter stop set)
    q_relevant = {w for w in q_words if len(w) > 2 and w not in _COL_RELEVANCE_STOP}
    meaningful_overlap = q_relevant & cw
    if meaningful_overlap:
        return len(meaningful_overlap) / max(len(q_relevant), 1)

    # Gate 2: column contains a financial/domain term
    col_financial = cw & _DOMAIN_FINANCIAL_TERMS
    if col_financial:
        # Extra check: make sure this isn't a pure identity/count column
        # (e.g. LoginAttempts — "attempts" isn't financial, passes Gate 2 correctly as False)
        # Return a modest score — lower than a direct lexical match
        return 0.3

    # Gate 3: semantic fallback (very high threshold to catch e.g. "turnover" ~ "revenue")
    if SEM_OK and semantic:
        try:
            score = semantic.similarity(ql, col)
            if score > sem_threshold:
                return score
        except Exception:
            pass

    return 0.0

# ═══════════════════════════════════════════════════════════════
#  PHRASE UPGRADE (NLP result improvement)
# ═══════════════════════════════════════════════════════════════
def _upgrade_with_phrase_matching(nlp_filters, ql, cat_schema, stop_set):
    query_words = [w.strip().lower() for w in ql.split()
                   if w.strip() and w.strip().lower() not in stop_set
                   and not w.strip().isdigit()]
    upgraded    = list(nlp_filters)
    upgraded_cols = set()
    for n in range(6, 1, -1):
        for i in range(len(query_words) - n + 1):
            phrase = " ".join(query_words[i:i+n])
            if len(phrase) < 4:
                continue
            for col, values in cat_schema.items():
                if col in upgraded_cols:
                    continue
                for val in values:
                    if phrase == val.lower().strip():
                        upgraded = [f for f in upgraded if f.get("column") != col]
                        upgraded.append({"column":col,"operator":"equals","value":val,
                                         "confidence":1.0,"matched_term":phrase})
                        upgraded_cols.add(col)
                        break
    return upgraded

# ═══════════════════════════════════════════════════════════════
#  VALUE-BASED SOURCE SCANNER
# ═══════════════════════════════════════════════════════════════
_GENDER_NORMALIZE = {
    "males": "male",   "male": "male",
    "females": "female", "female": "female",
    "men": "male",     "man": "male",
    "women": "female", "woman": "female",
    "boys": "male",    "girls": "female",
}

# ─── FAST GENDER/CATEGORICAL QUERY INTERCEPTOR ────────────────────────────────
# All gender synonyms including plurals — used by the fast interceptor
_ALL_GENDER_SYNONYMS = {
    # canonical value → set of query words that mean it
    "male":   {"male","males","men","man","boy","boys","m","gents","gentleman","gentlemen"},
    "female": {"female","females","women","woman","girl","girls","f","ladies","lady"},
}
# Reverse map: query word → canonical value
_QUERY_TO_GENDER = {}
for _canon, _syns in _ALL_GENDER_SYNONYMS.items():
    for _s in _syns:
        _QUERY_TO_GENDER[_s] = _canon


def _fast_categorical_count(sources: list, query: str) -> Optional[dict]:
    """
    ZERO-NLP fast path for simple categorical count queries.
    Answers in <100ms using pure pandas. No NLP, no LLM, no semantic similarity.

    Handles:
      "total number of males"            → counts Sex=Male across ALL sources
      "how many females"                 → counts Sex=Female across ALL sources
      "total number of male and females" → counts both, per source + combined
      "how many male clients"            → same, filtered to client-like sources

    Returns a result dict (same shape as _count_query) or None if not applicable.
    Caller should check `result is not None` before using.
    """
    ql = query.lower().strip()
    words = set(re.sub(r"[^a-z0-9 ]", " ", ql).split())

    # Detect which gender values are requested
    requested = {}  # canonical ("male"/"female") → query word that triggered it
    for w in words:
        if w in _QUERY_TO_GENDER:
            canon = _QUERY_TO_GENDER[w]
            requested[canon] = w

    if not requested:
        return None  # no gender words found — not a gender query

    # Find gender columns across all sources (pure pandas, no NLP)
    def _find_gender_col(df):
        """Find the sex/gender column and its actual Male/Female values."""
        _SEX_COL_SIGNALS = {"sex", "gender"}
        for col in df.columns:
            if pd.api.types.is_numeric_dtype(df[col]):
                continue
            col_words = set(re.sub(r"[_\- ]", " ", col.lower()).split())
            if col_words & _SEX_COL_SIGNALS:
                uniq = {str(v).strip() for v in df[col].dropna().unique()
                        if str(v).strip().lower() not in ("nan","none","","n/a")}
                # Verify it actually has M/F-like values
                uniq_lower = {v.lower() for v in uniq}
                if uniq_lower & (_ALL_GENDER_SYNONYMS["male"] | _ALL_GENDER_SYNONYMS["female"]):
                    return col, uniq
        return None, None

    # ── Source role filter: "clients" → only client-like sources, "employees" → HR sources ──
    # Uses the module-level _ROLE_SOURCE_SIGNALS and _source_matches_role_global
    # which checks source name, schema-cache domain, AND column names.
    source_role_filter = None
    for role_word, signals in _ROLE_SOURCE_SIGNALS.items():
        if role_word in words:
            source_role_filter = signals
            break

    # ── Single gender requested (e.g. "total number of males") ───────────────
    if len(requested) == 1:
        canon = list(requested.keys())[0]
        syns  = _ALL_GENDER_SYNONYMS[canon]
        per_source = []

        for src in sources:
            if _is_reference_source(src):
                continue
            # If query mentions a role (clients/employees), only count matching sources
            if source_role_filter and not _source_matches_role_global(src, source_role_filter):
                continue
            df = src["dataframe"]
            col, uniq = _find_gender_col(df)
            if not col:
                continue
            # Find the actual value in this source that matches (e.g. "Male", "male", "M")
            actual_val = next((v for v in uniq if v.lower() in syns), None)
            if not actual_val:
                continue
            mask = df[col].astype(str).str.strip().str.lower() == actual_val.lower()
            cnt  = int(mask.sum())
            per_source.append({"source": src["name"], "count": cnt,
                                "filter": f"`{col}` = `{actual_val}`"})

        if not per_source:
            return None  # no gender column found in any source

        total = sum(p["count"] for p in per_source)
        filter_desc = per_source[0]["filter"]

        if len(per_source) == 1:
            p = per_source[0]
            return {
                "type": "count", "count": total,
                "formatted_answer": f"**{total:,}**",
                "description": filter_desc,
                "source_used": p["source"],
                "confidence": 0.99,
            }
        # Multiple sources: numbered breakdown + grand total
        lines = []
        for i, p in enumerate(per_source, 1):
            lines.append(
                f"**{i}. {p['source']}** *({p['filter']})*  →  **{p['count']:,}**"
            )
        sep50 = "─" * 50
        formatted = (
            "\n".join(lines)
            + f"\n{sep50}"
            + f"\n**Total {canon}s (all sources)  →  {total:,}**"
        )
        return {
            "type": "multi_source_count", "count": total, "per_source": per_source,
            "formatted_answer": formatted,
            "confidence": 0.99,
        }

    # ── Both genders requested (e.g. "total male and females") ───────────────
    if len(requested) >= 2:
        groups = {}  # canon → total across sources
        source_breakdown = {}  # source_name → {canon → count}

        for src in sources:
            if _is_reference_source(src):
                continue
            # If query mentions a role (clients/employees), only count matching sources
            if source_role_filter and not _source_matches_role_global(src, source_role_filter):
                continue
            df = src["dataframe"]
            col, uniq = _find_gender_col(df)
            if not col:
                continue
            for canon in requested:
                syns = _ALL_GENDER_SYNONYMS[canon]
                actual_val = next((v for v in uniq if v.lower() in syns), None)
                if not actual_val:
                    continue
                mask = df[col].astype(str).str.strip().str.lower() == actual_val.lower()
                cnt  = int(mask.sum())
                groups[canon] = groups.get(canon, 0) + cnt
                if src["name"] not in source_breakdown:
                    source_breakdown[src["name"]] = {}
                source_breakdown[src["name"]][canon] = cnt

        if not groups:
            return None

        # Numbered breakdown: each gender is one entry, with source sub-lines
        combined = sum(groups.values())
        sep50 = "─" * 50
        lines = []
        for i, canon in enumerate([c for c in ["male","female"] if c in groups], 1):
            total_g = groups[canon]
            # sub-breakdown per source
            sub_parts = {sname: gcounts[canon]
                         for sname, gcounts in source_breakdown.items()
                         if canon in gcounts}
            if len(sub_parts) > 1:
                sub_str = "\n" + "\n".join(
                    f"   ↳ **{sname}**  →  {cnt:,}" for sname, cnt in sub_parts.items()
                )
            else:
                sub_str = ""
            lines.append(
                f"**{i}. {canon.capitalize()}**{sub_str}  →  **{total_g:,}**"
            )
        answer = "\n".join(lines) + f"\n{sep50}\n**Grand Total (all sources)  →  {combined:,}**"

        result_groups = [{"label": f"`Sex` = `{c.capitalize()}`", "count": groups[c]}
                         for c in ["male", "female"] if c in groups]
        return {
            "type": "multi_count",
            "groups": result_groups,
            "total": combined,
            "formatted_answer": answer,
            "source_breakdown": source_breakdown,
            "confidence": 0.99,
        }

    return None


def _scan_sources_for_value_matches(sources: list, ql: str) -> List[Tuple]:
    raw_tokens = {_re.sub(r'[^\w]', '', w).lower().strip() for w in ql.split()
                  if len(_re.sub(r'[^\w]', '', w).strip()) > 2
                  and _re.sub(r'[^\w]', '', w).lower().strip() not in _VALUE_SCAN_STOP}
    raw_tokens.discard('')
    if not raw_tokens:
        return []
    # FIX 1: expand each token with normalized form so "males" also tries "male"
    expanded_tokens: set = set()
    for tok in raw_tokens:
        expanded_tokens.add(tok)
        if tok in _GENDER_NORMALIZE:
            expanded_tokens.add(_GENDER_NORMALIZE[tok])
    source_matches = []
    for src in sources:
        if _is_reference_source(src):
            continue
        sdf = src["dataframe"]
        src_filters  = []
        matched_cols = set()
        for col in sdf.columns:
            if pd.api.types.is_numeric_dtype(sdf[col]) or col in matched_cols:
                continue
            uniq = [str(v).strip() for v in sdf[col].dropna().unique()
                    if str(v).strip().lower() not in ("nan","none","","n/a","null")]
            if len(uniq) > 300:
                continue
            for val in uniq:
                val_l = val.lower().strip()
                for tok in expanded_tokens:

                    if (tok == val_l
                            or val_l.startswith(tok)
                            or tok.startswith(val_l)
                            or (len(tok) >= 4 and _re.search(rf'(?<![a-z]){_re.escape(tok)}(?![a-z])', val_l))):
                        src_filters.append({"column":col,"operator":"equals","value":val,
                                            "confidence":0.9,"matched_term":tok})
                        matched_cols.add(col)
                        break
                if col in matched_cols:
                    break
        if src_filters:
            source_matches.append((src, src_filters))
    return source_matches

# ═══════════════════════════════════════════════════════════════
#  CATEGORICAL FILTER EXTRACTION
# ═══════════════════════════════════════════════════════════════
async def find_categorical_filters(ql: str, df, session_id=None,
                                   original_query: str = None,
                                   source_name: str = None):
    """
    Extract categorical filters from a natural language query.

    v14 UPGRADE (U-2 — Column/Value Separation):
      Phase 1: schema_cache.find_value_in_dimensions() — fast pre-indexed lookup.
               O(columns × top_values), not O(rows). Runs before any DataFrame scan.
               Uses the dimension column pre-indexed top_values from ingestion time.
      Phase 2: Live DataFrame scan — for sources not yet in schema_cache, or to
               catch values that fell outside the top-50 indexed values.

    This correctly separates:
      "What columns could match?" (column intent — Phase 1 from index)
      "What values filter those columns?" (value intent — from data)
    """
    if original_query is None:
        original_query = ql

    # Learned corrections
    if session_id and PREFS_OK and preference_service:
        for tok in [w.strip().lower() for w in ql.split() if len(w.strip()) > 2]:
            c = preference_service.get_term_correction(session_id, tok)
            if c:
                ql = ql.replace(tok, c)

    STOP = _FILTER_STOP | {"a","an","the","is","are","how","many","total","sum",
                           "count","average","of","for","in","on","that","this",
                           "give","show","find","get","tell","me","all","and","or",
                           "with","where"}
    # SYNONYMS = {
    #     "women":  {"women","woman","female","f","girl","lady","ladies"},
    #     "men":    {"men","man","male","m","boy","gentleman"},
    #     "female": {"female","women","woman","f","girl","lady"},
    #     "male":   {"male","men","man","m","boy","gentleman"},
    # }
    SYNONYMS = {}
    LEMMAS = {
        "women":"woman","girls":"girl","females":"female","ladies":"lady",
        "men":"man","boys":"boy","males":"male",
        "clients":"client","customers":"customer","employees":"employee",
        "credited":"credit","debited":"debit",
    }

    # ── U-2 Phase 1: schema_cache fast value lookup ────────────────────────────
    # Use pre-indexed top_values from ingestion — no DataFrame scan needed.
    # Returns early if we get strong matches, saves Phase 2 entirely.
    schema_cache_hits: List[Dict] = []
    if SCHEMA_CACHE_OK and _schema_cache and source_name:
        q_tokens = [w.strip().lower() for w in ql.split()
                    if len(w.strip()) > 2 and w.strip().lower() not in STOP]
        # Also check synonyms for each token
        expanded_tokens = set(q_tokens)
        for tok in q_tokens:
            if tok in SYNONYMS:
                expanded_tokens |= SYNONYMS[tok]
            lemma = LEMMAS.get(tok, tok)
            if lemma in SYNONYMS:
                expanded_tokens |= SYNONYMS[lemma]

        matched_cols_cache: set = set()
        for token in expanded_tokens:
            if len(token) <= 1:
                continue
            matches = _schema_cache.find_value_in_dimensions(source_name, token)
            for col, actual_val, score in matches:
                if col in matched_cols_cache:
                    continue
                if score >= 0.8:  # high confidence match from index
                    schema_cache_hits.append({
                        "column":       col,
                        "operator":     "equals",
                        "value":        actual_val,
                        "confidence":   round(score, 3),
                        "matched_term": token,
                        "_from_cache":  True,
                    })
                    matched_cols_cache.add(col)

        if schema_cache_hits:
            logger.info(f"✅ schema_cache Phase 1 found {len(schema_cache_hits)} filter(s) for [{source_name}]")
            # High-confidence hits from cache can be returned directly.
            # Still do Phase 2 for numeric filters and uncaught tokens.
            # But if ALL non-stop tokens are covered, return early.
            all_tokens_covered = all(
                any(hit["matched_term"] in tok for hit in schema_cache_hits)
                for tok in q_tokens if tok not in STOP and len(tok) > 2
            )
            if all_tokens_covered and len(schema_cache_hits) >= 1:
                logger.info("✅ Phase 1 covers all tokens — skipping Phase 2")
                return schema_cache_hits

    # ── U-2 Phase 2: Live DataFrame scan (fallback / supplement) ──────────────
    # Build cat_schema
    cat_schema     = {}
    direct_filters = []
    consumed_tokens = set()
    ql_lower = ql.lower()
    ql_tokens_direct = set(w.strip() for w in ql_lower.split()
                           if len(w.strip()) > 2 and w.strip() not in _FILTER_STOP)

    # Skip columns already matched by schema_cache Phase 1
    already_matched = {h["column"] for h in schema_cache_hits}

    for col in df.columns:
        if col in already_matched:
            continue
        if pd.api.types.is_numeric_dtype(df[col]):
            continue
        uniq = [str(u).strip() for u in df[col].dropna().unique()
                if str(u).strip().lower() not in ("nan","none","","n/a","null")]
        if 2 <= len(uniq) <= 500:
            cat_schema[col] = uniq
        elif len(uniq) > 500:
            for u in uniq:
                u_l = u.strip().lower()
                if u_l and len(u_l) > 2 and u_l in ql_tokens_direct:
                    direct_filters.append({"column":col,"operator":"equals","value":u.strip(),
                                           "confidence":1.0,"matched_term":u_l})
                    consumed_tokens.add(u_l)
                    break

    # NLP pass → phrase upgrade
    try:
        if NLP_OK and nlp_engine:
            u = _nlp_understand(ql, df)
            raw_cat = [f for f in u.get("filters",[]) if f.get("operator")=="equals"]
            if raw_cat:
                upgraded = _upgrade_with_phrase_matching(raw_cat, ql, cat_schema, STOP)
                # Merge with cache hits
                upgraded_cols = {f["column"] for f in upgraded}
                merged = upgraded + [h for h in schema_cache_hits if h["column"] not in upgraded_cols]
                return merged
    except Exception as e:
        logger.warning(f"NLP cat filter failed: {e}")

    if not cat_schema and not direct_filters:
        return schema_cache_hits + direct_filters

    # Phrase matching (longest first)
    phrase_filters = []
    matched_cols_phrase = set(already_matched)
    query_words_phrase = [w.strip().lower() for w in ql.split()
                         if w.strip() and w.strip().lower() not in STOP
                         and not w.strip().isdigit()]
    for n in range(6, 1, -1):
        for i in range(len(query_words_phrase) - n + 1):
            phrase = " ".join(query_words_phrase[i:i+n])
            if len(phrase) < 4:
                continue
            for col, values in cat_schema.items():
                if col in matched_cols_phrase:
                    continue
                for val in values:
                    if phrase == val.lower().strip():
                        phrase_filters.append({"column":col,"operator":"equals","value":val,
                                               "confidence":1.0,"matched_term":phrase})
                        matched_cols_phrase.add(col)
                        for ptok in phrase.split():
                            consumed_tokens.add(ptok)
                        break

    # Single-token matching
    tokens = []
    for w in ql.lower().split():
        w = w.strip()
        if not w or len(w) <= 1 or w.isdigit():
            continue
        lemma = LEMMAS.get(w, w)
        if w in STOP or lemma in STOP or w in _FILTER_STOP or lemma in _FILTER_STOP:
            continue
        if w in _SUFFIX_ONLY or lemma in _SUFFIX_ONLY:
            continue
        if w in consumed_tokens or lemma in consumed_tokens:
            continue
        tokens.append(w)

    filters      = []
    matched_cols = set(matched_cols_phrase)

    for tok in tokens:
        if any(tok in f["matched_term"] for f in phrase_filters):
            continue
        lemma    = LEMMAS.get(tok, tok)
        tok_syns = {tok, lemma}
        if tok in SYNONYMS:
            tok_syns |= SYNONYMS[tok]
        if lemma in SYNONYMS:
            tok_syns |= SYNONYMS[lemma]
        tok_is_proper = _token_is_proper_noun_in_query(tok, original_query)

        best_col, best_val, best_score = None, None, 0.0
        for col, values in cat_schema.items():
            if col in matched_cols:
                continue
            for val in values:
                val_l = val.lower().strip()
                for syn in tok_syns:
                    if syn == val_l:
                        score = 1.0
                    elif len(syn) >= 4 and re.search(rf'(?<![a-z]){re.escape(syn)}(?![a-z])', val_l):
                        score = 0.87
                    else:
                        try:
                            score = 0.0 if (tok_is_proper or _looks_like_proper_noun(syn)) \
                                    else (semantic.similarity(syn, val) if SEM_OK and semantic else 0.0)
                        except Exception:
                            score = 0.0
                    if score > best_score and score >= 0.58:
                        best_score = score
                        best_val = val
                        best_col = col

        if best_col:
            tok_l       = tok.lower()
            val_l = best_val.lower()
            surface     = SequenceMatcher(None, tok_l, val_l).ratio()
            syn_surface = max((SequenceMatcher(None, s.lower(), val_l).ratio()
                               for s in tok_syns), default=0)
            accept = (tok_l == val_l or any(s == val_l for s in tok_syns)
                      or tok_l in val_l or val_l in tok_l
                      or any(s in val_l or val_l in s for s in tok_syns)
                      or best_score >= 0.9 or max(surface, syn_surface) >= 0.65)
            if accept:
                search_term = next(
                    (s for s in tok_syns if s in val_l and s != val_l and len(s) > 2), None)
                filters.append({"column": best_col,
                                 "operator": "contains" if search_term else "equals",
                                 "value":    search_term if search_term else best_val,
                                 "confidence": round(best_score * (0.9 if search_term else 1.0), 3),
                                 "matched_term": tok})
                matched_cols.add(best_col)

    # Merge Phase 2 results with Phase 1 cache hits
    all_filters  = schema_cache_hits + phrase_filters[:]
    combined_cols = {f["column"] for f in all_filters}
    for f in filters:
        if f["column"] not in combined_cols:
            all_filters.append(f)
            combined_cols.add(f["column"])
    for df_filt in direct_filters:
        if df_filt["column"] not in combined_cols:
            all_filters.append(df_filt)
    # Active/inactive detection via null-check on exit/termination date columns
    # Detects "active" status domain-agnostically by checking for date columns
    # where null = still ongoing, regardless of domain (HR, subscriptions, projects, contracts).
    ql_words = set(ql.lower().split())
    _ACTIVE_WORDS   = {"active"}
    _INACTIVE_WORDS = {"inactive", "terminated", "resigned", "exited"}
    _EXIT_COL_SIGNALS = {"exit", "leaving", "termination", "terminate", "departure"}
    # NOTE: "end", "left", "close" intentionally excluded — too ambiguous across domains

    def _col_is_date_like(series: pd.Series) -> bool:
        """Check if a column actually holds date/timestamp data."""
        if pd.api.types.is_datetime64_any_dtype(series):
            return True
        # Try parsing a sample of non-null values
        sample = series.dropna().astype(str).head(5).tolist()
        if not sample:
            return False
        date_pattern = _re.compile(
            r'\d{1,4}[-/]\d{1,2}[-/]\d{1,4}'  # YYYY-MM-DD, DD/MM/YYYY etc.
            r'|\d{1,2}\s+(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)',
            _re.IGNORECASE
        )
        return sum(1 for v in sample if date_pattern.search(v)) >= max(1, len(sample) // 2)

    existing_cols = {f["column"] for f in all_filters}

    if _ACTIVE_WORDS & ql_words or _INACTIVE_WORDS & ql_words:
        status_covered = any(
            any(sig in f.get("column", "").lower() for sig in ["status", "employment", "active"])
            for f in all_filters
        )
        if not status_covered:
            for col in df.columns:
                col_lower = col.lower().replace("_", "").replace(" ", "")

                # Gate 1: column name must contain an unambiguous exit signal
                has_exit_signal = any(sig in col_lower for sig in _EXIT_COL_SIGNALS)

                # Gate 2: if name alone is ambiguous (e.g. "end"), require the
                # column to actually contain date data
                if not has_exit_signal:
                    # Looser check: "end" or "close" or "last" in col name
                    # but ONLY if the column is a date column
                    _LOOSE_SIGNALS = {"end", "close", "last", "left"}
                    if any(sig in col_lower for sig in _LOOSE_SIGNALS):
                        if _col_is_date_like(df[col]):
                            has_exit_signal = True

                if not has_exit_signal:
                    continue
                if col in existing_cols:
                    continue

                # Gate 3: column must be date-like (prevents matching EndBalance, LeftAmount etc.)
                if not _col_is_date_like(df[col]):
                    continue

                if _ACTIVE_WORDS & ql_words:
                    all_filters.append({
                        "column": col, "operator": "is_null",
                        "value": None, "confidence": 0.85,
                        "matched_term": "active"
                    })
                else:
                    all_filters.append({
                        "column": col, "operator": "is_not_null",
                        "value": None, "confidence": 0.85,
                        "matched_term": next(iter(_INACTIVE_WORDS & ql_words))
                    })
                break

    return all_filters

    # (cat_schema building, NLP pass, phrase matching, and token matching
    # are now inside the new find_categorical_filters above)

# ═══════════════════════════════════════════════════════════════
#  NUMERIC FILTER EXTRACTOR
# ═══════════════════════════════════════════════════════════════
_NUM_PATTERNS = [
    (r'\bgreater\s+than\s+([\d,]+\.?\d*)\b',  "greater_than"),
    (r'\bmore\s+than\s+([\d,]+\.?\d*)\b',     "greater_than"),
    (r'\bhigher\s+than\s+([\d,]+\.?\d*)\b',   "greater_than"),
    # Direct: "above 45"
    (r'\babove\s+([\d,]+\.?\d*)\b',            "greater_than"),
    (r'\bover\s+([\d,]+\.?\d*)\b',             "greater_than"),
    (r'\bat\s+least\s+([\d,]+\.?\d*)\b',      "greater_equal"),
    (r'\bless\s+than\s+([\d,]+\.?\d*)\b',     "less_than"),
    (r'\blower\s+than\s+([\d,]+\.?\d*)\b',    "less_than"),
    # Direct: "below 30"
    (r'\bbelow\s+([\d,]+\.?\d*)\b',            "less_than"),
    (r'\bunder\s+([\d,]+\.?\d*)\b',            "less_than"),
    (r'\bat\s+most\s+([\d,]+\.?\d*)\b',       "less_equal"),
    (r'\bbetween\s+(?:[a-z]+\s+){0,4}([\d,]+\.?\d*)\s+and\s+([\d,]+\.?\d*)\b', "between"),
    # Verbose: "above the age of 45", "above an age of 45", "over a salary of 50000"
    (r'\babove\s+(?:the\s+|an?\s+)?(?:\w+\s+){1,3}of\s+([\d,]+\.?\d*)\b',   "greater_than"),
    (r'\bover\s+(?:the\s+|an?\s+)?(?:\w+\s+){1,3}of\s+([\d,]+\.?\d*)\b',    "greater_than"),
    (r'\bbelow\s+(?:the\s+|an?\s+)?(?:\w+\s+){1,3}of\s+([\d,]+\.?\d*)\b',   "less_than"),
    (r'\bunder\s+(?:the\s+|an?\s+)?(?:\w+\s+){1,3}of\s+([\d,]+\.?\d*)\b',   "less_than"),
    # "aged above 45", "age > 45", "age above 45"
    (r'\baged?\s+(?:above|over|greater\s+than|more\s+than)\s+([\d,]+\.?\d*)\b', "greater_than"),
    (r'\baged?\s+(?:below|under|less\s+than|lower\s+than)\s+([\d,]+\.?\d*)\b',  "less_than"),
    (r'\baged?\s+(?:at\s+least)\s+([\d,]+\.?\d*)\b',                            "greater_equal"),
]

def extract_numeric_filters(ql: str, df: pd.DataFrame) -> List[Dict]:
    if NLP_OK and nlp_engine:
        try:
            u = _nlp_understand(ql, df)
            num_f = [f for f in u.get("filters",[]) if f.get("operator") != "equals"]
            if num_f:
                return num_f
        except Exception:
            pass

    num_cols = [c for c in df.columns if pd.api.types.is_numeric_dtype(df[c])]
    if not num_cols:
        return []
    conditions = []
    ql_lower   = ql.lower()
    for pattern, op in _NUM_PATTERNS:
        for m in re.finditer(pattern, ql_lower):
            if op == "between":
                v1 = float(m.group(1).replace(",",""))
                v2 = float(m.group(2).replace(",",""))
                conditions.append({"operator":op,"value":[v1,v2]})
            else:
                conditions.append({"operator":op,"value":float(m.group(1).replace(",",""))})
    if not conditions:
        return []
    target = _match_num_col(ql, num_cols)
    if not target:
        return []
    return [{"column":target,"operator":c["operator"],"value":c["value"],"confidence":0.9}
            for c in conditions]

def _match_num_col(ctx: str, num_cols: List[str]) -> Optional[str]:
    best, bs = None, 0
    ctx_lower = ctx.lower()
    # Extract column hint from verbose patterns like "above the age of 45",
    # "over a salary of 50000" — the noun before "of N" is the column hint.
    _VERBOSE_HINT_RE = re.compile(
        r'\b(?:above|over|below|under|greater\s+than|less\s+than|'
        r'more\s+than|higher\s+than|lower\s+than|aged?)\s+'
        r'(?:the\s+|an?\s+)?(\w+)\s+(?:of|>|<)',
        re.IGNORECASE
    )
    m = _VERBOSE_HINT_RE.search(ctx_lower)
    extracted_hint = m.group(1).lower() if m else None

    ctx_words = set(re.sub(r"[^a-z0-9 ]", " ", ctx_lower).split())
    for col in num_cols:
        col_words = set(re.sub(r"[_\-]", " ", col.lower()).split())
        sc = len(ctx_words & col_words)
        if col.lower() in ctx_lower or col.lower().replace("_", " ") in ctx_lower:
            sc += 10
        # Strong boost when extracted hint matches the column name
        if extracted_hint and (extracted_hint in col.lower() or col.lower() in extracted_hint):
            sc += 15
        if sc > bs:
            bs = sc
            best = col
    if not best and len(num_cols) == 1:
        return num_cols[0]
    return best

# ═══════════════════════════════════════════════════════════════
#  PANDAS ENGINE
# ═══════════════════════════════════════════════════════════════
class PandasEngine:
    def execute(self, df, plan):
        op = plan.get("operation","count")
        col = self._rc(df, plan.get("column"))
        gc = self._rc(df, plan.get("group_column"))
        working = df.copy()
        for f in plan.get("filters",[]):
            fc = self._rc(working, f.get("column"))
            fo = f.get("operator")
            fv = f.get("value")
            if fc and fo and (fv is not None or fo in ("is_null","is_not_null","null","not_null","is_empty","not_empty")):
                prev = len(working)
                working = self._ap(working, fc, fo, fv)
                logger.info(f"Filter {fc} {fo} {fv}: {prev}→{len(working)}")
        if len(working) == 0:
            return {"value":0,"count":0}
        return self._op(working, op, col, gc)

    def _rc(self, df, c):
        if not c:
            return None
        if c in df.columns:
            return c
        for x in df.columns:
            if x.lower() == c.lower():
                return x
        for x in df.columns:
            if c.lower() in x.lower() or x.lower() in c.lower():
                return x
        return None

    def _ap(self, df, col, op, val):
        try:
            s = df[col].copy()
            if   op == "equals":
                mask = s.astype(str).str.strip().str.lower() == str(val).strip().lower()
            elif op == "not_equals":
                mask = s.astype(str).str.strip().str.lower() != str(val).strip().lower()
            elif op == "contains":
                mask = s.astype(str).str.lower().str.contains(re.escape(str(val).lower()), na=False)
            elif op == "greater_than":
                mask = pd.to_numeric(s, errors="coerce") > float(val)
            elif op == "less_than":
                mask = pd.to_numeric(s, errors="coerce") < float(val)
            elif op == "greater_equal":
                mask = pd.to_numeric(s, errors="coerce") >= float(val)
            elif op == "less_equal":
                mask = pd.to_numeric(s, errors="coerce") <= float(val)
            elif op == "between":
                v = val if isinstance(val,list) else [float(x) for x in str(val).split(",")]
                n = pd.to_numeric(s, errors="coerce")
                mask = (n >= float(v[0])) & (n <= float(v[1]))
            elif op in ("is_null", "is_empty", "null"):
                mask = s.isna() | (s.astype(str).str.strip().str.lower().isin(["", "nan", "none", "nat", "n/a"]))
            elif op in ("is_not_null", "not_null", "not_empty"):
                mask = ~(s.isna() | (s.astype(str).str.strip().str.lower().isin(["", "nan", "none", "nat", "n/a"])))
            else:
                return df
            return df[mask].copy()
        except Exception as e:
            logger.error(f"Filter error {col} {op} {val}: {e}")
            return df

    def _op(self, df, op, col, gc):
        if op == "count" or not col:
            return {"value":len(df),"count":len(df)}
        num = pd.to_numeric(df[col], errors="coerce").dropna()
        if len(num) == 0:
            return {"value":0,"count":0}
        if op == "sum":
            return {"value":float(num.sum()),"count":len(num)}
        if op == "average":
            return {"value":float(num.mean()),"count":len(num)}
        if op == "max":
            return {"value":float(num.max()),"count":len(num)}
        if op == "min":
            return {"value":float(num.min()),"count":len(num)}
        if op == "median":
            return {"value":float(num.median()),"count":len(num)}
        if op == "count_distinct":
            return {"value":int(df[col].nunique()),"count":len(df)}
        if op == "distribution":
            return {"value":df[col].value_counts().head(20).to_dict(),
                    "count":df[col].nunique(),"type":"grouped"}
        if op in ("group_sum","group_count","group_average") and gc:
            agg = op.split("_")[1]
            if agg == "count":
                r = df[gc].value_counts()
            elif agg == "sum":
                r = df.groupby(gc)[col].apply(
                    lambda s: float(pd.to_numeric(s,errors="coerce").sum())
                ).sort_values(ascending=False)
            else:
                r = df.groupby(gc)[col].apply(
                    lambda s: float(pd.to_numeric(s,errors="coerce").mean())
                ).sort_values(ascending=False)
            return {"value":r.to_dict(),"count":len(r),"type":"grouped"}
        return {"value":float(num.sum()),"count":len(num)}

engine = PandasEngine()

# ═══════════════════════════════════════════════════════════════
#  OPERATION DETECTION
# ═══════════════════════════════════════════════════════════════
def detect_operation(ql, source_name=None):
    q = ql.lower().strip()

    # Explicit operation keywords — these are language patterns, not domain-specific
    if any(w in q for w in ["how many","count of","number of","no of"]):
        return "count"
    if any(w in q for w in ["average","avg","mean"]):
        return "average"
    if any(w in q for w in ["maximum","max","highest","largest"]):
        return "max"
    if any(w in q for w in ["minimum","min","lowest","smallest"]):
        return "min"
    if any(w in q for w in ["median","middle"]):
        return "median"
    if any(w in q for w in ["sum","add","combined","aggregate"]):
        return "sum"

    if "total" in q:
        # If the query contains a financial/amount word, it's a sum — not a count.
        _SUM_TRIGGER_WORDS = {
            # financial
            "amount", "balance", "salary", "revenue", "cost", "price",
            "income", "value", "payment", "fee", "charge", "spend",
            "expenditure", "profit", "loss", "earning", "wage", "credit",
            "debit", "transaction", "sum", "sales", "turnover", "gross",
            "net", "tax", "discount", "budget", "invoice", "billing",
            "commission", "bonus", "pension", "interest", "dividend",
            "asset", "liability", "equity", "cash", "fund", "capital",
            # HR/ops
            "hours", "days", "units", "qty", "quantity", "stock",
            "inventory", "output", "production", "score", "rate",
        }
        q_tokens = set(re.sub(r"[^a-z0-9 ]", " ", q).split())
        if q_tokens & _SUM_TRIGGER_WORDS:
            return "sum"
        # schema_cache fallback for non-financial "total X" queries
        if source_name and _schema_cache and _schema_cache.has_source(source_name):
            q_emb = embed_query(q)
            ranked = _schema_cache.rank_columns_for_query(
                source_name, q.split(), roles=["measure"], query_embedding=q_emb
            )
            if ranked and ranked[0][1] > 0.5:
                return "sum"
        return "count"

    # Default fallback: if query matches a measure column → sum, else count
    if source_name and _schema_cache and _schema_cache.has_source(source_name):
        q_emb = embed_query(q)
        ranked_measures = _schema_cache.rank_columns_for_query(
            source_name, q.split(), roles=["measure"], query_embedding=q_emb
        )
        if ranked_measures and ranked_measures[0][1] > 0.45:
            return "sum"

    return "count"

def detect_target_column(ql, df, op, exclude_cols=None, source_name: str = None,
                          query_embedding=None):
    """
    Find the best numeric column to aggregate.

    v15 UPGRADE (U-5 — Semantic Ranking):
    Passes query_embedding to schema_cache.rank_columns_for_query() for
    combined semantic+lexical scoring. Falls back to pure lexical if no embedding.
    """
    q = ql.lower().strip()
    ec = set(exclude_cols or [])

    # U-3: Build the valid candidate list (filter identifiers)
    if SCHEMA_CACHE_OK and _schema_cache and source_name and _schema_cache.has_source(source_name):
        measure_cols = set(_schema_cache.get_measure_columns(source_name))
        id_cols      = set(_schema_cache.get_id_columns(source_name))
        num_cols = [
            c for c in df.columns
            if pd.api.types.is_numeric_dtype(df[c])
            and c not in ec
            and c not in id_cols
            and (c in measure_cols or c not in id_cols)
        ]
        if not num_cols:
            num_cols = [c for c in df.columns
                        if pd.api.types.is_numeric_dtype(df[c]) and c not in ec and c not in id_cols]
    else:
        num_cols = [c for c in df.columns
                    if pd.api.types.is_numeric_dtype(df[c]) and c not in ec]

    if not num_cols:
        return None
    if len(num_cols) == 1:
        return num_cols[0]

    # ── SYNONYM MAP: business concept → column name keywords ─────────────────
    # Handles: "total sales revenue" → finds SalesAmount, Revenue, TotalSales
    #          "overall profit"      → finds NetProfit, GrossProfit, ProfitMargin
    #          "average salary"      → finds Salary, BaseSalary, MonthlySalary
    _CONCEPT_SYNONYMS = {
        # "total revenue generated" → picks amount, transaction, sales cols first
        "revenue":     {"revenue", "sales", "income", "turnover", "receipts", "gross",
                        "amount", "transaction", "proceeds", "billing"},
        "profit":      {"profit", "net", "earnings", "margin", "income", "gain"},
        "loss":        {"loss", "deficit", "negative", "expense"},
        "sales":       {"sales", "revenue", "amount", "transaction", "sold", "billing"},
        "salary":      {"salary", "wage", "pay", "compensation", "earning", "remuneration", "ctc"},
        "cost":        {"cost", "expense", "expenditure", "spend", "payment", "charge"},
        "balance":     {"balance", "amount", "outstanding", "remaining"},
        "income":      {"income", "salary", "revenue", "earning", "pay"},
        "payment":     {"payment", "amount", "transaction", "paid"},
        "spending":    {"spend", "expense", "cost", "payment", "amount"},
        "expenditure": {"expenditure", "expense", "spend", "cost", "amount"},
        "budget":      {"budget", "allocation", "forecast", "planned"},
        "score":       {"score", "rating", "grade", "points", "rank"},
        "age":         {"age", "years", "dob", "birth"},
        "quantity":    {"quantity", "qty", "units", "count", "stock", "inventory"},
        "price":       {"price", "cost", "rate", "amount", "value"},
        "hours":       {"hours", "time", "duration", "worked"},
        # "generated" / "earned" / "spent" → transaction/amount columns
        "generated":   {"amount","transaction","revenue","sales","earnings","proceeds",
                        "balance","payment","income","salary","credit","debit","value"},
        "earned":      {"amount","salary","revenue","earnings","income","balance","credit"},
        "spent":       {"amount","expense","cost","debit","payment","balance"},
        "amount":      {"amount","transaction","payment","transfer","debit","credit","value","balance"},
        "revenue":     {"revenue","sales","income","amount","transaction","balance","credit",
                        "earning","proceeds","turnover","gross","net","salary"},
        "income":      {"income","salary","revenue","earning","pay","amount","balance","credit"},
        "cash":        {"amount","balance","payment","transaction","credit","debit","cash"},
        "money":       {"amount","balance","payment","salary","income","revenue","credit"},
        "financial":   {"amount","balance","payment","salary","income","revenue","credit"},
    }
    q_tokens = set(re.sub(r"[^a-z0-9 ]", " ", q).split())
    for concept, synonyms in _CONCEPT_SYNONYMS.items():
        if concept in q_tokens or any(s in q_tokens for s in synonyms):
            # Check if any numeric column name contains a synonym
            for col in num_cols:
                col_words_set = _col_words(col)
                if col_words_set & synonyms:
                    logger.info(f"detect_target_column synonym-match [{col}] via concept '{concept}'")
                    return col
    # "average balance" → concept_words = ["balance"]
    # "total credit amount" → concept_words = ["credit", "amount"]
    # This runs BEFORE schema_cache so a direct word match always wins.
    _OP_WORDS = {
        "average","avg","mean","total","sum","count","maximum","minimum",
        "max","min","highest","lowest","how","many","what","is","the",
        "give","me","show","find","get","of","for","a","an",
    }
    concept_tokens = [
        w for w in re.sub(r"[^a-z0-9 ]"," ", q).split()
        if w not in _OP_WORDS and len(w) > 1
    ]
    if concept_tokens:
        # Pass A: exact word match between concept token and column words
        for tok in concept_tokens:
            for col in num_cols:
                if tok in _col_words(col):
                    logger.info(f"detect_target_column concept-match [{col}] via token '{tok}'")
                    return col
        # Pass B: semantic similarity between concept phrase and column name
        if SEM_OK and semantic:
            concept_phrase = " ".join(concept_tokens)
            best_col, best_sc = None, 0.0
            for col in num_cols:
                try:
                    sc = semantic.similarity(concept_phrase, col)
                    # boost if any concept token appears as substring of col
                    if any(t in col.lower() for t in concept_tokens):
                        sc = min(sc + 0.20, 1.0)
                    if sc > best_sc:
                        best_sc = sc
                        best_col = col
                except Exception:
                    pass
            if best_col and best_sc > 0.35:
                logger.info(f"detect_target_column semantic-concept [{best_col}] score={best_sc:.3f}")
                return best_col

    # U-5 + U-4: Combined semantic+lexical ranking via schema_cache
    if SCHEMA_CACHE_OK and _schema_cache and source_name:
        q_words = set(re.sub(r"[^a-z0-9 ]", " ", q).split()) - _COL_RELEVANCE_STOP
        q_words = {w for w in q_words if len(w) > 1}
        # Pass embedding for semantic ranking (None = pure lexical)
        ranked  = _schema_cache.rank_columns_for_query(
            source_name, list(q_words), roles=["measure"],
            query_embedding=query_embedding,
        )
        valid_set = set(num_cols)
        for col, score in ranked:
            if col in valid_set:
                logger.info(f"detect_target_column → [{col}] score={score:.3f} "
                            f"({'semantic+lexical' if query_embedding is not None else 'lexical'})")
                return col

    # Fallback: word overlap scoring
    q_words = set(re.sub(r"[^a-z0-9 ]", " ", q).split()) - _COL_RELEVANCE_STOP
    q_words = {w for w in q_words if len(w) > 1}
    best, bs = None, 0
    for col in num_cols:
        cw = _col_words(col)
        sc = len(q_words & cw)
        if col.lower().replace("_", " ") in q or col.lower() in q:
            sc += 5
        if sc > bs:
            bs = sc
            best = col
    return best or num_cols[0]

# ═══════════════════════════════════════════════════════════════
#  SOURCE CLASSIFICATION
# ═══════════════════════════════════════════════════════════════
def _is_reference_source(src: dict) -> bool:
    name = src["name"].lower()
    # Fast heuristic: detect geo/location sources by name even without schema_cache
    _GEO_NAME_SIGNALS = {"atm", "location", "branch", "outlet", "kiosk", "address", "geo", "site", "store", "facility"}
    if any(sig in name for sig in _GEO_NAME_SIGNALS):
        return True
    if not _schema_cache or not _schema_cache.has_source(src["name"]):
        return False  # unknown → don't penalize

    profile = _schema_cache.get_profile(src["name"])  # use original case, not lowercased 'name'
    if profile is None:
        return False
    cols = profile.get("column_profiles", {})

    geo_cols    = sum(1 for cp in cols.values() if cp.get("role") == "GEO")
    person_cols = sum(1 for cp in cols.values()
                      if cp.get("role") in ("PERSON_NAME", "CATEGORY")
                      and cp.get("semantic_tags", []))
    sum(1 for cp in cols.values() if cp.get("role") == "MEASURE")

    # A reference source has geo columns, few/no personal attributes,
    # and structural measures (capacity, count, distance)
    return geo_cols >= 2 and person_cols == 0

def _is_geo_query(ql: str) -> bool:
    words = set(ql.lower().split())
    if words & {"atm","atms","branch","branches","outlet","outlets","kiosk","kiosks"}:
        return True
    if words & {"county","zip","postcode","zipcode","address"}:
        return True
    return False

# ═══════════════════════════════════════════════════════════════
#  ROLE-BASED SOURCE FILTER — applied to ALL query paths
#  Ensures "employee male" → only HR/employee sources
#  Ensures "male clients"  → only banking/client sources
#  Ensures "total males"   → all sources (no role word → no filter)
# ═══════════════════════════════════════════════════════════════

# Maps query role-words → signals that must appear in the SOURCE NAME
# (or source schema domain) for that source to be included.
_ROLE_SOURCE_SIGNALS: dict = {
    # ── Client / banking roles ────────────────────────────────
    "clients":    {"client","banking","bank","customer","account","finance","retail"},
    "client":     {"client","banking","bank","customer","account","finance","retail"},
    "customers":  {"client","banking","bank","customer","account","finance","retail"},
    "customer":   {"client","banking","bank","customer","account","finance","retail"},
    # ── Employee / HR roles ───────────────────────────────────
    "employees":  {"employee","staff","hr","payroll","workforce","personnel","emp","worker"},
    "employee":   {"employee","staff","hr","payroll","workforce","personnel","emp","worker"},
    "staff":      {"employee","staff","hr","payroll","workforce","personnel","emp","worker"},
    "workers":    {"employee","staff","hr","payroll","workforce","personnel","emp","worker"},
    "worker":     {"employee","staff","hr","payroll","workforce","personnel","emp","worker"},
    # ── Joining context (hire/join implies HR dataset) ────────
    # "who joined last", "last person to join" → prefer employee/HR sources
    "joined":     {"employee","staff","hr","payroll","workforce","personnel","emp","worker"},
    "hired":      {"employee","staff","hr","payroll","workforce","personnel","emp","worker"},
    "hire":       {"employee","staff","hr","payroll","workforce","personnel","emp","worker"},
    "onboarded":  {"employee","staff","hr","payroll","workforce","personnel","emp","worker"},
    # ── Vendor / supplier roles ───────────────────────────────
    "vendors":    {"vendor","supplier","partner","merchant"},
    "vendor":     {"vendor","supplier","partner","merchant"},
    "suppliers":  {"vendor","supplier","partner","merchant"},
    "supplier":   {"vendor","supplier","partner","merchant"},
    # ── Student roles ─────────────────────────────────────────
    "students":   {"student","pupil","learner","academic","school","college","university"},
    "student":    {"student","pupil","learner","academic","school","college","university"},
}

# Column-level signals: if source doesn't have any of these columns, it's
# probably not the right source for that role.  Used as a tiebreaker.
_ROLE_COLUMN_SIGNALS: dict = {
    "employee": {"employeeid","employee_id","emp_id","empid","department","designation",
                 "joining_date","join_date","hiredate","hire_date","salary","payroll"},
    "client":   {"clientid","client_id","customerid","customer_id","account_no","account_number",
                 "balance","credit_score","loan","banking"},
}

# Columns that are exclusively found in banking/client datasets.
# Any source with 2+ of these is definitely NOT an employee/HR dataset.
_BANKING_EXCLUSIVE_COLS = {
    "client id", "clientid", "credit card", "bank loan", "bank deposit",
    "checking account", "saving account", "foreign currency", "business lending",
    "loyalty classification", "banking relationship", "investment advisor",
    "fee structure", "superannuation", "risk weighting", "banking contact",
    "joined bank",  # e.g. "Joined Bank" column in banking data
}

# Columns that are exclusively found in employee/HR datasets.
_EMPLOYEE_EXCLUSIVE_COLS = {
    "employee id", "employeeid", "emp id", "empid",
    "department", "dept", "job title", "jobtitle", "position",
    "salary", "payroll", "hire date", "hiredate", "joining date",
    "joiningdate", "dateofjoining", "date of joining",
    "manager", "supervisor", "performance", "leave balance",
}

def _tokenize_col_name(col: str) -> set:
    """
    Split a column name into lowercase tokens, handling:
      - camelCase: EmployeeID → ['employee', 'id']
      - underscores/hyphens: employee_id → ['employee', 'id']
      - spaces: Employee ID → ['employee', 'id']
    """

    # Insert space before each uppercase letter that follows a lowercase letter
    s = _re.sub(r'([a-z])([A-Z])', r'\1 \2', col)
    # Also split on underscore, hyphen, space
    s = _re.sub(r'[_\-]+', ' ', s)
    return set(s.lower().split())


def _source_matches_role_global(src: dict, signals: set) -> bool:
    """
    Return True if this source is relevant for the given role signals.

    Priority:
      1. Source name contains a signal word                         → True
      2. Schema-cache domain tag matches a signal                   → True
      3. Source has 2+ banking-exclusive columns AND signals ≠ banking → False (hard exclusion)
      4. Tokenized column names contain ≥1 signal word (exact tok)  → True
      5. Otherwise                                                  → False

    Tokenization handles camelCase: EmployeeID → {employee, id} so
    the signal "employee" matches even without spaces or underscores.
    """
    src_name  = src.get("name", "")
    name_norm = src_name.lower().replace("_"," ").replace("-"," ")

    # 1. Name-based match (fast path)
    if any(sig in name_norm for sig in signals):
        return True

    # 2. Schema-cache domain tag
    if SCHEMA_CACHE_OK and _schema_cache:
        try:
            profile = _schema_cache.get_profile(src_name)
            if profile:
                domain = (profile.get("domain") or "").lower()
                tags   = [t.lower() for t in profile.get("tags", [])]
                if any(sig in domain for sig in signals):
                    return True
                if any(sig in tag for sig in signals for tag in tags):
                    return True
        except Exception:
            pass

    df = src.get("dataframe")
    if df is None:
        return False

    # Normalize all column names for comparison
    col_names_norm = [c.lower().replace("_"," ").replace("-"," ") for c in df.columns]
    " | ".join(col_names_norm)

    # 3. Hard exclusion: banking-exclusive columns mean this is NOT an HR source.
    #    Only apply if the signals we are looking for are HR/employee signals.
    _EMPLOYEE_SIGNALS = {"employee","staff","hr","payroll","workforce","personnel","emp","worker"}
    if signals & _EMPLOYEE_SIGNALS:
        banking_hits = sum(
            1 for excl in _BANKING_EXCLUSIVE_COLS
            if any(excl in cn for cn in col_names_norm)
        )
        if banking_hits >= 2:
            return False  # Definitively banking data — do not match employee role

    # 4. Tokenized column-name match — handles camelCase and compound names
    all_col_tokens: set = set()
    for col in df.columns:
        all_col_tokens.update(_tokenize_col_name(col))

    # Also add full normalised column strings for multi-word signals like "employee id"
    for cn in col_names_norm:
        all_col_tokens.add(cn)

    # Single-word signals: check token set (exact word match)
    token_hits = sum(1 for sig in signals if sig in all_col_tokens)
    if token_hits >= 1:
        return True

    # 5. Employee-exclusive columns (independent check)
    _CLIENT_SIGNALS = {"client","banking","bank","customer","account","finance","retail"}
    if signals & _EMPLOYEE_SIGNALS:
        emp_hits = sum(
            1 for excl in _EMPLOYEE_EXCLUSIVE_COLS
            if any(excl in cn for cn in col_names_norm)
        )
        if emp_hits >= 1:
            return True

    return False


def _filter_sources_by_role(sources: list, ql: str) -> list:
    """
    Detect a role qualifier in the query and return only matching sources.

    If NO role qualifier is found → return all sources unchanged (full scan).
    If a qualifier IS found → return only sources that match the role signals.
    If the filter would leave 0 sources → fall back to all sources.

    Examples
    --------
    "total male employees"  →  only sources whose name/schema/columns suggest HR data
    "total female clients"  →  only sources whose name/schema/columns suggest banking data
    "total males"           →  all sources (no role word → no filter)
    """
    ql_words = set(re.sub(r"[^a-z0-9 ]", " ", ql.lower()).split())

    # Find the first role word present in the query
    matched_role = None
    matched_signals = None
    for role_word, signals in _ROLE_SOURCE_SIGNALS.items():
        if role_word in ql_words:
            matched_role    = role_word
            matched_signals = signals
            break

    if matched_signals is None:
        return sources  # No role qualifier — scan everything

    # Filter sources
    filtered = [s for s in sources if _source_matches_role_global(s, matched_signals)]

    if not filtered:
        logger.info(
            f"[RoleFilter] No sources matched role={matched_role!r} — "
            f"falling back to all sources"
        )
        return sources  # Safe fallback

    excluded = [s["name"] for s in sources if s not in filtered]
    if excluded:
        logger.info(
            f"[RoleFilter] role={matched_role!r} → "
            f"kept={[s['name'] for s in filtered]} excluded={excluded}"
        )
    return filtered

def pick_source(sources, ql, session_id=None):
    if not sources:
        return None
    if len(sources) == 1:
        return sources[0]

    scores = {}
    q_lower = ql.lower()
    q_emb = embed_query(ql) if embed_query else None

    for src in sources:
        name = src["name"]
        df = src["dataframe"]
        meta = src.get("metadata", {}) or {}
        score = 0

        # ✅ 1. Semantic ranking (primary intelligence)
        if q_emb is not None and _schema_cache and _schema_cache.has_source(name):
            ranked = _schema_cache.rank_columns_for_query(
                name, q_lower.split(), query_embedding=q_emb
            )
            if ranked:
                score += ranked[0][1] * 100

        # ✅ 2. Geo/reference awareness (keep from V1)
        is_geo = _is_geo_query(ql)
        is_ref = _is_reference_source(src)
        if is_geo and is_ref:
            score += 50
        elif not is_geo and is_ref:
            score -= 25

        # ✅ 3. Dataset status bias
        status = meta.get("tag_status", "active")
        if status == "active":
            score += 5
        elif status == "archive":
            score -= 3
        elif status == "test":
            score -= 10

        # ✅ 4. Literal value overlap fallback
        for col in df.columns:
            if pd.api.types.is_numeric_dtype(df[col]):
                continue
            uniq = [
                str(u).strip().lower()
                for u in df[col].dropna().unique()
                if str(u).strip().lower() not in ("nan", "none", "")
            ]
            if len(uniq) <= 100:
                for val in uniq:
                    if len(val) > 2 and val in q_lower:
                        score += 8

        scores[name] = score

    best = max(sources, key=lambda s: (scores.get(s["name"], 0), len(s["dataframe"])))
    logger.info(f"✅ Source: {best['name']} (score={scores.get(best['name'], 0)})")
    return best

def _fdesc(filters):
    parts = []
    for f in filters:
        op = f["operator"]
        val = f["value"]
        sym = {"equals":"=","greater_than":">","less_than":"<","greater_equal":"≥",
               "less_equal":"≤","between":"between","contains":"contains"}.get(op, op)
        if op == "between" and isinstance(val,list):
            parts.append(f"`{f['column']}` between `{val[0]}` and `{val[1]}`")
        else:
            parts.append(f"`{f['column']}` {sym} `{val}`")
    return " AND ".join(parts)

# ═══════════════════════════════════════════════════════════════
#  EXECUTIVE SUMMARY
# ═══════════════════════════════════════════════════════════════
def _build_executive_prompt(record, source_name, all_columns):
    clean = {
        k: str(v) for k, v in record.items()
        if v and str(v).strip() not in ("N/A", "", "nan", "None", "NaT")
        and k not in ("source", "record_index")
    }

    record_block = "\n".join(f"{k}: {v}" for k, v in clean.items())

    return f"""
You are a strategic business analyst.

This record belongs to a larger dataset.
Use comparative reasoning, not raw summarization.

DATASET CONTEXT:
Not available.

ENTITY RECORD:
{record_block}

AVAILABLE FIELDS:
{", ".join(all_columns[:30])}

TASK:
Identify opportunity, risk, or anomaly.
Compare to typical patterns.
Avoid repeating raw values unless needed.
Provide one actionable recommendation.

Return JSON:
persona, assessment, action.

{{
"persona": "Short strategic label (NOT generic)",
"assessment": "Insight with reasoning, not summary",
"action": "Concrete recommended action"
}}
"""



def _try_float(v):
    try:
        float(str(v).replace(",","").replace("%",""))
        return True
    except Exception:
        return False

async def generate_executive_summary(record, source_name, all_columns) -> Dict:
    prompt = _build_executive_prompt(record, source_name, all_columns)

    try:
        resp = await llm_service.generate(prompt, max_tokens=250, timeout=90)

        if not resp or not resp.strip():
            return _fallback_summary(record, source_name)

        cleaned = resp.strip()

        # Remove markdown fences
        cleaned = re.sub(r"```.*?```", "", cleaned, flags=re.S)

        # Extract JSON safely
        start = cleaned.find("{")
        end = cleaned.rfind("}") + 1
        if start >= 0 and end > start:
            cleaned = cleaned[start:end]

        parsed = json.loads(cleaned)

        persona = str(parsed.get("persona","")).strip()
        if not persona:
            return _fallback_summary(record, source_name)

        return {
            "persona": persona,
            "assessment": str(parsed.get("assessment","")).strip(),
            "action": str(parsed.get("action","")).strip(),
            "generated": True
        }

    except Exception as e:
        logger.error(f"Executive summary error: {e}")
        return _fallback_summary(record, source_name)

def _fallback_summary(record, source_name=""):
    r = {k: str(v) for k,v in record.items()
         if v and str(v).strip() not in ("N/A","","nan","None","NaT")
         and k not in ("source","record_index")}
    priority_keys = ["name","age","sex","gender","segment","tier","loyalty","status",
                     "balance","credit","loan","savings","salary","department"]
    key_fields, seen = [], set()
    for pk in priority_keys:
        for k,v in r.items():
            if pk in k.lower() and k not in seen:
                key_fields.append(f"{k}: {v}")
                seen.add(k)
            if len(key_fields) >= 5:
                break
        if len(key_fields) >= 5:
            break
    for k,v in r.items():
        if k not in seen and len(key_fields) < 5:
            key_fields.append(f"{k}: {v}")
            seen.add(k)
    src_label = f" ({source_name})" if source_name else ""
    return {"persona":"Client Profile",
            "assessment":f"Profile{src_label}: {' | '.join(key_fields)}. Insight generation failed — retry recommended.",
            "action":"Review and schedule engagement within 5 business days.","generated":False}

# ═══════════════════════════════════════════════════════════════
#  QUERY SERVICE
# ═══════════════════════════════════════════════════════════════
_USING_COL_RE = re.compile(r'\busing\s+column\s+(.+?)$', re.IGNORECASE)

class QueryService:
    def _get_sid(self, session_id):
        # Generate a unique ID if the caller didn't provide one.
        # Do NOT fall back to "default" — that leaks data between users.
        if session_id:
            return session_id
        from app.services.session_store import session_store
        return session_store.new_session_id()

    # ─── MAIN ENTRY POINT ─────────────────────────────────────
    async def process_query(self, query: str, source_ids=None, session_id=None, _sources=None):
        t0  = time.time()
        sid = self._get_sid(session_id)  # ← move this UP, before first use

        sources = _sources if _sources is not None else await self.load_data_sources(source_ids)
        logger.debug("[PQ1] sources loaded t=%.3fs n=%d", time.time()-t0, len(sources))

        if not sources:
            return {
                "result":           {"type": "error", "response": "No data sources found."},
                "confidence_score": 0.0,
                "execution_time":   0.0,
                "session_id":       sid,  # ← now safe to use
            }
        # ── BUG-A: "using column X" disambiguation loop fix ────
        col_match = _USING_COL_RE.search(query)
        if col_match:
            chosen_col  = col_match.group(1).strip()
            base_query  = query[:col_match.start()].strip()
            pre_filter  = None  # can be passed from frontend via separate field
            result = await self._execute_with_chosen_column(
                sources, base_query, chosen_col, session_id, pre_filter)
            return {"result":result,"confidence_score":result.get("confidence",0.95),
                    "execution_time":round(time.time()-t0,3)}

        # ── RC-1 FIX: Check IDs BEFORE NLP ────────────────────
        detected_id = _detect_id_in_query(query)
        if detected_id:
            logger.info(f"🔑 ID detected: {detected_id!r} — skipping NLP routing")
            result = self._id_search(sources, detected_id, session_id=session_id)

            # ── RC-1b FIX: honour single-field requests against an ID ──────────
            # e.g. "what is the age of PKR60181" or "PKR60181's salary"
            # _id_search always returns the full record; if the query also
            # contains a field hint we must extract just that field.
            if result.get("type") == "single_record":
                field_hint = _extract_field_hint_from_id_query(query, detected_id)
                if field_hint and field_hint.lower().strip() not in _FULL_RECORD_WORDS:
                    record = result["record"]
                    field = self._best_field_lexical(field_hint.lower(), record) \
                            or self._best_field(field_hint.lower(), record)
                    if field:
                        val = fmt_val(record.get(field))
                        result = {
                            "type":       "field_answer",
                            "field":      field,
                            "value":      val,
                            "person":     detected_id,
                            "response":   f"**{field}**: {val}",
                            "confidence": 0.97,
                        }
            # ── end RC-1b ───────────────────────────────────────────────────────

            return {"result":result,"confidence_score":result.get("confidence",0.95),
                    "execution_time":round(time.time()-t0,3)}

        # ══ FAST CATEGORICAL INTERCEPTOR (runs before ANY NLP/LLM) ══════════════
        # Handles "total males", "how many females", "male and female count" etc.
        # Pure pandas — responds in <100ms, no NLP, no Ollama, no semantic search.
        _fast_result = _fast_categorical_count(sources, query)
        if _fast_result is not None:
            logger.info(f"⚡ Fast interceptor answered: {query!r}")
            return {"result": _fast_result,
                    "confidence_score": _fast_result.get("confidence", 0.99),
                    "execution_time": round(time.time() - t0, 3)}

        # ── PROFITABILITY QUESTION HANDLER ────────────────────────────────────────
        # Detects: "is the bank in profit?", "are we profitable?", "are we in loss?"
        # Routes to _profitability_check which compares revenue vs expense columns.
        # Must run BEFORE _scan_sources_for_value_matches which would incorrectly
        # match "bank" → "Private Bank" and return a wrong count.
        _PROFIT_Q_RE = re.compile(
            r'\b(is|are|was|were|am)\b.{0,40}\b(profit|profitable|profitability|'
            r'loss|making\s+money|in\s+the\s+black|in\s+the\s+red|break\s+even)\b',
            re.IGNORECASE
        )
        if _PROFIT_Q_RE.search(query):
            result = await self._profitability_check(sources, query)
            return {"result": result, "confidence_score": result.get("confidence", 0.9),
                    "execution_time": round(time.time() - t0, 3)}

        # ── FOLLOWUP / CONTEXT CHECK ───────────────────────────────────────────
        # MUST run before GENERAL_QA_RE — "when did he join" matches `when\s+did`
        # in the general guard and returns a fallback. But it's actually a followup
        # about the previously looked-up person. Check memory first, always.
        _ctx = recall(sid)
        if _ctx:
            # Any short query (<= 10 words) with no new person name is a followup
            _q_tokens = query.strip().split()
            _has_new_name = bool(re.search(r'\b[A-Z][a-z]{2,}(?:\s+[A-Z][a-z]{2,})?\b', query))
            _has_pronoun  = bool(re.search(
                r'\b(his|her|their|he|she|they|this\s+person|this\s+client|'
                r'this\s+employee|this\s+record|same\s+person)\b', query, re.IGNORECASE))
            _has_field    = bool(re.search(
                r'\b(join|joined|age|salary|balance|occupation|email|phone|address|'
                r'gender|sex|nationality|income|location|bank|deposit|loan|credit|'
                r'saving|account|contact|advisor|fee|loyalty|relationship|risk|'
                r'property|properties|business|id|name|date|when|where|what|how)\b',
                query, re.IGNORECASE))
            _is_fu = _has_pronoun or (len(_q_tokens) <= 10 and not _has_new_name and _has_field)
            if _is_fu:
                record  = _ctx["record"]
                field   = self._best_field(query.lower(), record)
                if field:
                    val = fmt_val(record.get(field))
                    result = {"type":"field_answer","field":field,"value":val,
                              "response":f"**{field}**: {val}",
                              "context":f"From {_ctx.get('source_name','')}",
                              "confidence":0.96}
                else:
                    result = {"type":"single_record","record":clean_for_json(record),
                              "count":1,"note":"Previous record","confidence":0.85}
                return {"result":result,"confidence_score":result.get("confidence",0.96),
                        "execution_time":round(time.time()-t0,3)}

        # ── FOLLOWUP CHECK: Must run BEFORE general QA guard ──────────────────
        # Queries like "when did he join" / "what is her salary" / "show his details"
        # contain pronouns referring to the previously looked-up person.
        # These MUST be resolved from memory before anything else — otherwise
        # "when did he join" matches the general QA guard (when\\s+did) and returns
        # a fallback answer instead of looking up the remembered record.
        sid = self._get_sid(session_id)
        if self._is_followup(query):
            ctx = recall(sid)
            if ctx:
                result = self._resolve_followup(query, session_id=sid)
                if result:
                    return {"result": result,
                            "confidence_score": result.get("confidence", 0.96),
                            "execution_time": round(time.time() - t0, 3)}

        # ── FIX: "who is NAME" → name_lookup BEFORE general QA guard ──────────
        # The GENERAL_QA_RE pattern "who\s+is\s+" incorrectly captures "who is Uriah"
        # and sends it to _general_qa → Ollama → timeout → "service unavailable".
        # Intercept here: if "who is/are" is followed by a proper noun, do name_lookup.
        _date_result = self._handle_date_query(query, sources, session_id=session_id)
        if _date_result is not None:
            return {"result": _date_result,
                    "confidence_score": _date_result.get("confidence", 0.92),
                    "execution_time": round(time.time() - t0, 3)}
            
        _who_is_match = re.match(
            r'^(?:who\s+is|who\s+are|who\s+was)\s+(?:employee\s+|client\s+|customer\s+|user\s+)?'
            r'([A-Za-z][A-Za-z\s\'-]{1,50}?)\s*\??$',
            query.strip(), re.IGNORECASE
        )
        if _who_is_match:
            _who_name = _who_is_match.group(1).strip()
            # Only treat as name lookup if it looks like a proper name (not a concept)
            _generic_words = {"this","the","that","a","an","me","my","our","your","their","its",
                               "it","they","he","she","we","you","them","i","us"}
            if _who_name.lower() not in _generic_words and len(_who_name) > 1:
                logger.info(f"👤 'who is' name lookup intercepted: {_who_name!r}")
                result = self._name_search(sources, _who_name, None, session_id=session_id)
                return {"result": result, "confidence_score": result.get("confidence", 0.95),
                        "execution_time": round(time.time() - t0, 3)}


        # ── GENERAL QUESTION GUARD: Check BEFORE NLP to prevent misrouting ──
        # Queries like "what is a neural network?" or "explain machine learning"
        # are pure general knowledge questions. The NLP engine can misclassify
        # these as "aggregate" or "filter" (e.g. "network" → analytics intent),
        # causing the system to return data counts instead of LLM answers.
        # This guard runs BEFORE NLP and short-circuits to _general_qa directly.
        _GENERAL_QA_RE = re.compile(
            r'^(what\s+is\s+(a\s+|an\s+|the\s+)?'
            r'|what\s+are\s+(a\s+|an\s+|the\s+)?'
            r'|what\s+does\s+.+\s+mean'
            r'|define\s+'
            r'|explain\s+(what\s+|how\s+|the\s+|me\s+)?'
            r'|how\s+does\s+'
            r'|how\s+do\s+'
            r'|how\s+to\s+'                             # ← NEW: "how to make tea"
            r'|how\s+can\s+(i|you|we)\s+'              # ← NEW: "how can I boil water"
            r'|how\s+should\s+'                         # ← NEW: "how should I..."
            r'|who\s+(invented|created|discovered|is|was)\s+'
            r'|when\s+was\s+'
            r'|when\s+did\s+'                           # ← NEW
            r'|where\s+is\s+'
            r'|where\s+can\s+'                          # ← NEW
            r'|why\s+(is|are|do|does|did|should|would)\s+'
            r'|tell\s+me\s+(about|how|what|why|when|where)\s+(a\s+|an\s+|the\s+)?'
            r'|can\s+you\s+(explain|tell|describe|define|show\s+me\s+how)\s+'  # ← NEW
            r'|give\s+me\s+(a\s+|an\s+)?explanation\s+'                        # ← NEW
            r'|what\'?s\s+the\s+(difference|meaning|definition)\s+'            # ← NEW
            r')',
            re.IGNORECASE
        )
        ql_stripped = query.strip()
        if _GENERAL_QA_RE.match(ql_stripped):
            # Block 1: query references an actual data column name
            data_kws = set()
            for s in sources:
                for c in s["dataframe"].columns:
                    col_phrase = re.sub(r'([a-z])([A-Z])', r'\1 \2', c)
                    col_phrase = re.sub(r'[_\-]', ' ', col_phrase).lower().strip()
                    words_in_col = col_phrase.split()
                    if len(words_in_col) >= 2 and len(col_phrase) > 6:
                        data_kws.add(col_phrase)
            q_lower_guard = query.lower()
            blocked = any(
                all(re.search(r'\b' + re.escape(w) + r'\b', q_lower_guard)
                    for w in kw.split())
                for kw in data_kws
            )
            # Block 2: query contains financial/analytical concept words
            # "what is the total revenue generated" should go to analytics, not general QA
            _FINANCIAL_CONCEPT_WORDS = {
                "revenue", "profit", "loss", "sales", "income", "expenditure",
                "salary", "salaries", "balance", "amount", "credit", "debit",
                "transaction", "payment", "expense", "expenses", "cost", "costs",
                "earnings", "generated", "earned", "spent", "turnover",
                "total", "sum", "average", "count",
            }
            q_tokens = set(re.sub(r"[^a-z0-9 ]", " ", q_lower_guard).split())
            if q_tokens & _FINANCIAL_CONCEPT_WORDS:
                blocked = True

            if not blocked:
                logger.info(f"🧠 General question detected — bypassing NLP routing: {query!r}")
                result = await self._general_qa(query)
                return {"result": result, "confidence_score": result.get("confidence", 0.85),
                        "execution_time": round(time.time() - t0, 3)}

        # ── NLP ranking: best person/analytics source ──────────
        def _nlp_src_rank(src):
            if _is_reference_source(src):
                return -1
            cols_lower = " ".join(src["dataframe"].columns).lower()
            return sum(1 for s in ["name","age","sex","gender","client","customer",
                                    "employee","occupation","nationality","income","balance"]
                        if s in cols_lower)
        df_for_nlp = max(sources, key=_nlp_src_rank)["dataframe"]

        logger.debug("[PQ2] before fast classify t=%.3fs", time.time()-t0)
        # ── FAST PRE-CLASSIFY (skip expensive NLP for obvious cases) ──────────
        # _nlp_understand calls semantic.similarity() in a nested loop over every
        # query term × every categorical value — can take 15-20s on large datasets.
        # Pre-classify with regex first; only call NLP if we can't determine intent.
        intent = None
        lookup_val = None
        field_hint = None
        _fast_intent_type, _fast_params = self._classify(query, sources)
        if _fast_intent_type in ("count", "analytics"):
            intent = "aggregate"
        elif _fast_intent_type in ("exact_lookup",):
            intent = None  # fall through to the existing _classify branch below
        elif _fast_intent_type == "name_lookup":
            intent = "lookup"
            lookup_val = _fast_params.get("name")
        elif _fast_intent_type in ("retrieval",):
            intent = "filter"
        elif _fast_intent_type in ("source_info", "general_qa"):
            intent = None  # handled below in the else branch
        else:
            # Uncertain — use NLP (only for ambiguous queries like "transactions by X")
            u = _nlp_understand(query, df_for_nlp, session_id or "default")
            if u:
                intent = u.get("intent")
                lookup_val = u.get("lookup_value")
                field_hint = u.get("lookup_field")

        logger.debug("[PQ3] routing intent=%s t=%.3fs", intent, time.time()-t0)
        if intent == "lookup" and lookup_val:
            result = self._name_search(sources, lookup_val, field_hint, session_id=session_id)
        elif intent == "aggregate":
            logger.debug("[PQ4] calling _analytics_query t=%.3fs", time.time()-t0)
            result = await self._analytics_query(sources, query, session_id)
            logger.debug("[PQ5] _analytics_query done t=%.3fs", time.time()-t0)
        elif intent == "filter":
            result = await self._retrieval(sources, query)
        else:
            intent_type, params = self._classify(query, sources)
            if   intent_type == "exact_lookup":
                result = self._id_search(sources, params["id_value"], session_id=session_id)
            elif intent_type == "name_lookup":
                result = self._name_search(sources, params["name"],session_id=session_id)
            elif intent_type == "field_lookup":
                result = self._field_of_person(sources, params,session_id=session_id)
            elif intent_type in ("count","analytics"):
                result = await self._analytics_query(sources, query, session_id)
            elif intent_type == "retrieval":
                result = await self._retrieval(sources, query)
            elif intent_type == "source_info":
                result = self._source_info(sources)
            elif intent_type == "general_qa":
                result = await self._general_qa(query)
            else:
                result = await self._llm_query(query, sources)

        exec_time  = round(time.time()-t0, 3)
        confidence = result.get("confidence",0.85) if isinstance(result,dict) else 0.85
        return {"result":result,"confidence_score":confidence,"execution_time":exec_time}
    # ─── DATE-RELATIVE QUERY HANDLER ─────────────────────────────────────────
    def _handle_date_query(self, query: str, sources: list, session_id=None):
        """
        Handles date-relative natural language queries WITHOUT needing the LLM.

        Detects:
          - "how many X joined last month/year/week"  → filtered count
          - "which/who employee joined last/most recently/first" → single record
          - "last employee to join" / "most recent hire" → single record

        Returns a result dict or None (if query is not date-related).
        """
        import pandas as pd
        from datetime import datetime, timedelta
        import calendar

        ql = query.lower().strip()

        # ── Determine if this is a date query ────────────────────────────────
        # Patterns that clearly indicate a date-based question
        _DATE_KEYWORDS = re.compile(
            r'\b(last\s+(month|year|week|quarter|day)|this\s+(month|year|week)|'
            r'most\s+recent(ly)?|recently\s+joined|latest\s+join|'
            r'joined\s+(last|first|most|recently|latest)|'
            r'first\s+to\s+join|last\s+to\s+join|'
            r'newest\s+(employee|hire|member|client|customer)|'
            r'latest\s+(employee|hire|member|client|customer)|'
            r'which\s+\w+\s+joined\s+(the\s+)?(last|first|most|latest)'
            r')\b',
            re.IGNORECASE
        )
        _MOST_RECENT_PATTERN = re.compile(
            r'\b(which|who|what)\b.{0,40}\b(join|joined|hire|hired|added|enrolled|start|started)\b.{0,20}\b(last|latest|most\s+recent|recent|newest|first)\b',
            re.IGNORECASE
        )
        _LAST_JOINED_PATTERN = re.compile(
            r'\b(last|latest|most\s+recent)\b.{0,30}'
            r'\b(employ|hire|join|staff|member|client|customer|'
            r'transaction|txn|payment|transfer|order|entry|record|purchase|activity)\b',
            re.IGNORECASE
        )
        _COUNT_DATE_PATTERN = re.compile(
            r'\b(how\s+many|count|number\s+of|total).{0,50}\b(last\s+(month|year|week|quarter)|this\s+(month|year|week))\b',
            re.IGNORECASE
        )

        is_count_query = bool(_COUNT_DATE_PATTERN.search(ql))
        is_recent_query = bool(
            _DATE_KEYWORDS.search(ql) or
            _MOST_RECENT_PATTERN.search(ql) or
            _LAST_JOINED_PATTERN.search(ql)
        )

        if not is_count_query and not is_recent_query:
            return None  # Not a date query — let normal routing handle it

        # ── Find date column(s) in sources ────────────────────────────────────
        def _find_date_column(df: pd.DataFrame):
            """Find the most likely 'join date' or general date column."""
            # Priority: join/hire date columns first
            _JOIN_PRIORITY = re.compile(
                r'(join|hire|start|enroll|onboard|register|creat|add)', re.IGNORECASE
            )
            date_cols = []
            for col in df.columns:
                s = df[col]
                # Already datetime
                if pd.api.types.is_datetime64_any_dtype(s):
                    priority = 2 if _JOIN_PRIORITY.search(col) else 1
                    date_cols.append((priority, col))
                    continue
                # Try parsing string column as date
                if s.dtype == object:
                    sample = s.dropna().head(10).astype(str).tolist()
                    _DATE_PAT = re.compile(
                        r'[12]\d{3}[-/]\d{1,2}[-/]\d{1,2}|\d{1,2}[-/]\d{1,2}[-/][12]\d{3}'
                    )
                    if sum(1 for v in sample if _DATE_PAT.search(v)) >= max(1, len(sample) // 2):
                        priority = 2 if _JOIN_PRIORITY.search(col) else 1
                        date_cols.append((priority, col))
            date_cols.sort(reverse=True)
            return date_cols[0][1] if date_cols else None

        def _parse_date_col(series: pd.Series) -> pd.Series:
            if pd.api.types.is_datetime64_any_dtype(series):
                return series
            try:
                return pd.to_datetime(series, infer_datetime_format=True, errors='coerce')
            except Exception:
                return pd.to_datetime(series, errors='coerce')

        now = datetime.now()

        # ── Date range for "last month/year/week" ─────────────────────────────
        def _get_date_range(ql_text: str):
            if re.search(r'last\s+week|this\s+week', ql_text, re.I):
                start = now - timedelta(days=7)
                return start, now, "last week"
            if re.search(r'this\s+month', ql_text, re.I):
                start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
                return start, now, "this month"
            if re.search(r'last\s+month', ql_text, re.I):
                # First day of previous month to last day of previous month
                first_this = now.replace(day=1)
                last_month_end = first_this - timedelta(days=1)
                last_month_start = last_month_end.replace(day=1)
                return last_month_start, last_month_end.replace(
                    hour=23, minute=59, second=59), "last month"
            if re.search(r'last\s+year|this\s+year', ql_text, re.I):
                year = now.year - (1 if 'last' in ql_text else 0)
                start = datetime(year, 1, 1)
                end = datetime(year, 12, 31, 23, 59, 59)
                return start, end, "last year" if 'last' in ql_text else "this year"
            if re.search(r'last\s+quarter', ql_text, re.I):
                q = (now.month - 1) // 3
                if q == 0:
                    q = 4
                    year = now.year - 1
                else:
                    year = now.year
                month_start = (q - 1) * 3 + 1
                month_end = month_start + 2
                start = datetime(year, month_start, 1)
                last_day = calendar.monthrange(year, month_end)[1]
                end = datetime(year, month_end, last_day, 23, 59, 59)
                return start, end, "last quarter"
            return None, None, None

        # ── COUNT QUERY (how many joined last month) ──────────────────────────
        if is_count_query:
            start, end, period_label = _get_date_range(ql)
            if start is None:
                return None  # Can't determine period

            # Role filter: "how many employees joined last month" → only HR sources
            _count_role_sources = _filter_sources_by_role(sources, ql)
            results_per_source = []
            for src in _count_role_sources:
                if _is_reference_source(src):
                    continue
                df = src["dataframe"]
                date_col = _find_date_column(df)
                if date_col is None:
                    continue
                dates = _parse_date_col(df[date_col])
                mask = (dates >= pd.Timestamp(start)) & (dates <= pd.Timestamp(end))
                count = int(mask.sum())
                results_per_source.append({
                    "source": src["name"],
                    "count": count,
                    "date_column": date_col,
                    "period": period_label,
                })

            if not results_per_source:
                return None  # No date columns found — fall through

            if len(results_per_source) == 1:
                r = results_per_source[0]
                return {
                    "type": "scalar",
                    "response": f"**{r['count']:,}**",
                    "formatted_answer": f"**{r['count']:,}** employees joined {period_label}.",
                    "value": r["count"],
                    "source": r["source"],
                    "filter_applied": f"{r['date_column']} in {period_label}",
                    "confidence": 0.93,
                }
            else:
                total = sum(r["count"] for r in results_per_source)
                breakdown = "\n".join(
                    f"• **{r['source']}**: {r['count']:,}" for r in results_per_source
                )
                return {
                    "type": "scalar",
                    "response": f"**{total:,}** joined {period_label} across {len(results_per_source)} sources.\n\n{breakdown}",
                    "formatted_answer": f"**{total:,}** joined {period_label}.\n\n{breakdown}",
                    "value": total,
                    "breakdown": results_per_source,
                    "confidence": 0.93,
                }

        # ── MOST-RECENT / FIRST RECORD QUERY ─────────────────────────────────
        if is_recent_query:
            want_oldest = bool(re.search(r'\b(first|oldest|earliest)\b', ql, re.I))
            ascending = want_oldest  # True = oldest first, False = newest first

            best_df = None
            best_col = None
            best_src_name = None

            # ══ ROLE-BASED SOURCE FILTERING ══════════════════════════════════
            # "which employee joined last" MUST search only employee/HR datasets.
            # Without this, banking data (with an account_open_date column) is
            # picked first → returns a client ID, not an employee.
            role_sources = _filter_sources_by_role(sources, ql)

            # ── SCORED source selection (replaces naive "first date col wins") ──
            # Score each source on two dimensions:
            #   1. Does it contain a JOIN-priority date column? (hire/start/join)
            #   2. Does the role filter prefer this source?
            # Pick the highest-scoring source, not just the first one.
            _candidate_sources = []
            for src in role_sources:
                if _is_reference_source(src):
                    continue
                df = src["dataframe"]
                date_col = _find_date_column(df)
                if date_col is None:
                    continue
                # Score: join-priority column = 2, generic date column = 1
                _JOIN_COL_RE = re.compile(
                    r"(join|hire|start|enroll|onboard|register|creat|add)",
                    re.IGNORECASE,
                )
                col_score = 2 if _JOIN_COL_RE.search(date_col) else 1
                _candidate_sources.append((col_score, src, date_col))

            # Sort descending by score — highest scoring source wins
            _candidate_sources.sort(key=lambda x: x[0], reverse=True)

            if _candidate_sources:
                _, best_src, best_col = _candidate_sources[0]
                best_df       = best_src["dataframe"]
                best_src_name = best_src["name"]

            if best_df is None or best_col is None:
                return None  # No date column — fall through

            dates = _parse_date_col(best_df[best_col])
            valid_mask = dates.notna()
            df_valid = best_df[valid_mask].copy()
            df_valid["_parsed_date"] = dates[valid_mask]

            if df_valid.empty:
                return {
                    "type": "not_found",
                    "response": "No records with a valid date were found.",
                    "confidence": 0.8,
                }

            df_sorted = df_valid.sort_values("_parsed_date", ascending=ascending)
            row = df_sorted.iloc[0].drop(labels=["_parsed_date"]).to_dict()

            # Clean the record for display
            cleaned = {}
            for k, v in row.items():
                if hasattr(v, 'item'):  # numpy scalar
                    v = v.item()
                if isinstance(v, float) and (v != v):  # NaN check
                    continue
                if v is None or str(v) == 'nan' or str(v) == 'NaT':
                    continue
                cleaned[k] = str(v) if not isinstance(v, (int, float, bool)) else v

            date_val = str(df_sorted.iloc[0]["_parsed_date"])[:10]
            direction = "first" if want_oldest else "last"

            # Build a readable summary
            # Try to find a name column
            name_col = next(
                (c for c in cleaned if re.search(r'name', c, re.I)), None
            )
            name_part = f" — **{cleaned[name_col]}**" if name_col else ""

            summary_lines = [
                f"The **{direction}** employee to join{name_part}",
                f"**{best_col}:** {date_val}",
            ]
            for k, v in cleaned.items():
                if k == best_col or (name_col and k == name_col):
                    continue
                summary_lines.append(f"**{k}:** {v}")

            # ── FIX: Store in memory so follow-up queries work ───────────────
            # Without remember(), "John Doe full details" after this query always
            # fails because _name_search has no context to fall back on.
            _sid = self._get_sid(session_id)
            remember(_sid, cleaned, best_src_name, list(best_df.columns))

            return {
                "type": "single_record",
                "response": "\n".join(summary_lines),
                "formatted_answer": "\n".join(summary_lines),
                "record": cleaned,
                "count": 1,
                "source": best_src_name,
                "source_columns": list(best_df.columns),
                "sort_column": best_col,
                "sort_direction": "ascending" if ascending else "descending",
                "confidence": 0.93,
            }

        return None  # Not handled — fall through to normal routing

    def _detect_unique_id_columns(self, df: pd.DataFrame):
        """
        Detect candidate unique identifier columns dynamically.
        No hardcoded names. Fully data-driven.
        """
        candidates = []

        for col in df.columns:
            series = df[col]

            # Must be mostly non-null
            non_null_ratio = series.notna().mean()
            if non_null_ratio < 0.9:
                continue

            # Must be high cardinality
            unique_ratio = series.nunique() / max(len(series), 1)
            if unique_ratio < 0.95:
                continue

            # Avoid pure numeric measure columns
            if pd.api.types.is_numeric_dtype(series):
                continue

            candidates.append(col)

        return candidates


    # ─── RC-3 FIX: EXECUTE WITH CHOSEN COLUMN ─────────────────
    async def _execute_with_chosen_column(self, sources, base_query, chosen_col,
                                          session_id=None, pre_filter=None):
        ql  = base_query.lower()
        op  = detect_operation(ql)

        # RC-3 FIX: Find the column with exact/boundary/substring priority
        actual_col = None
        src = None
        # Pass 1: exact case-insensitive match
        for s in sources:
            for c in s["dataframe"].columns:
                if c.lower() == chosen_col.lower():
                    actual_col = c
                    src = s
                    break
            if actual_col:
                break
        # Pass 2: whole-word boundary (e.g. "amount" → matches "Amount" not "Amount of Credit Cards")
        if not actual_col:
            pattern = re.compile(r'(?<![a-z])' + re.escape(chosen_col.lower()) + r'(?![a-z])')
            for s in sources:
                for c in s["dataframe"].columns:
                    if pattern.search(c.lower()):
                        actual_col = c
                        src = s
                        break
                if actual_col:
                    break
        # Pass 3: substring fallback
        if not actual_col:
            for s in sources:
                for c in s["dataframe"].columns:
                    if chosen_col.lower() in c.lower():
                        actual_col = c
                        src = s
                        break
                if actual_col:
                    break

        if not actual_col or src is None:
            return {"type":"error","response":f"Column '{chosen_col}' not found.","confidence":0.5}

        df = src["dataframe"]

        # Auto-recover pre_filter from value scan if not passed by frontend
        if pre_filter is None:
            value_matches = _scan_sources_for_value_matches([src], ql)
            if value_matches:
                _, vf_list = value_matches[0]
                # Pick the filter that is NOT the target column itself
                pre_filter = next((vf for vf in vf_list if vf["column"] != actual_col), None)
                if pre_filter:
                    logger.info(f"Auto-recovered pre_filter: {pre_filter['column']}={pre_filter['value']}")

        if session_id and PREFS_OK and preference_service:
            concept = self._extract_concept(ql)
            # Phase 1: save column choice for future auto-resolution
            preference_service.save_column_choice(session_id, concept, op, actual_col, dataset=src["name"])
            # U-6: record this as a "chosen" disambiguation event for learning
            try:
                preference_service.record_disambiguation_chosen(
                    session_id, concept, op, actual_col, source_name=src["name"]
                )
            except Exception:
                pass
            # U-8: increment global column weight — this column produced a result
            try:
                preference_service.increment_column_weight(src["name"], actual_col)
            except Exception:
                pass

        all_filters = []
        if pre_filter:
            pf_col = next((c for c in df.columns if c.lower() == pre_filter["column"].lower()), None)
            if pf_col:
                all_filters.append({**pre_filter, "column": pf_col})

        cat_filters = await find_categorical_filters(ql, df, session_id, original_query=base_query)
        num_filters = extract_numeric_filters(ql, df)

        def _grounded(f):
            return f.get("matched_term","").lower() in ql or str(f.get("value","")).lower() in ql

        pre_cols = {f["column"] for f in all_filters}
        for f in [x for x in cat_filters if _grounded(x)] + num_filters:
            if f.get("column") not in pre_cols:
                all_filters.append(f)

        res = engine.execute(df, {"operation":op,"column":actual_col,"filters":all_filters})
        val = res.get("value")
        cnt = res.get("count",0)
        fd  = f" where {_fdesc(all_filters)}" if all_filters else ""
        return {"type":"count" if op=="count" else "analytics","value":val,
                "count":val if op=="count" else cnt,"formatted_answer":fmt_num(val),
                "description":f"{op} of {actual_col}{fd}","column_used":actual_col,
                "source_used":src["name"],"confidence":0.97}

    async def summarize(self, record, source_name, all_columns):
        return await generate_executive_summary(record, source_name, all_columns)

    def _is_followup(self, q):
        ql = q.lower().strip()
        # Pronoun-based followups: "what is his salary", "when did she join"
        if re.search(
            r'\b(his|her|their|he|she|they|this\s+person|this\s+client|'
            r'this\s+employee|this\s+record|same\s+person)\b', ql):
            return True
        # Short contextual followups with no new name mentioned:
        # "when did he join", "what is the occupation", "show full details"
        # These are short queries (<= 8 words) with no proper name that ask
        # about a field — only valid as followup if memory exists
        tokens = ql.split()
        if len(tokens) <= 8:
            has_proper_name = bool(re.search(r'\b[A-Z][a-z]{2,}(?:\s+[A-Z][a-z]{2,})?\b', q))
            has_field_word  = bool(re.search(
                r'\b(join|joined|age|salary|balance|occupation|email|phone|'
                r'address|gender|nationality|income|location|bank|deposit|'
                r'loan|credit|savings|account|contact|advisor|fee|loyalty|'
                r'relationship|risk|properties|business)\b', ql))
            if not has_proper_name and has_field_word:
                return True
        return False

    def _resolve_followup(self, q, session_id=None):
        sid = self._get_sid(session_id)
        ctx = recall(sid)
        if not ctx:
            return None
        record = ctx["record"]
        field  = self._best_field(q.lower(), record)
        if field:
            val = fmt_val(record.get(field))
            return {"type":"field_answer","field":field,"value":val,
                    "response":f"**{field}**: {val}",
                    "context":f"From {ctx.get('source_name','')}","confidence":0.96}
        return {"type":"single_record","record":clean_for_json(record),
                "count":1,"note":"Previous record","confidence":0.85}

    def _best_field(self, ql, record):
        stop = {"what","is","the","of","for","a","an","their","his","her","this",
                "that","tell","me","show","get","find","give","please"}
        query_clean = " ".join(w for w in re.sub(r"[^a-z0-9 ]"," ",ql.lower()).split()
                               if w not in stop and len(w) > 1)
        if not query_clean:
            return None
        q_words = set(query_clean.split())
        best, bs = None, 0.0
        for field in record:
            # split camelCase: "LastName" → "last name", plus underscore/dash
            camel = re.sub(r'(?<=[a-z])(?=[A-Z])', ' ', field).lower()
            f_words = set((camel + " " + re.sub(r"[_\- ]", " ", field.lower())).split())
            bonus   = 0.3 if query_clean.replace(" ","") in field.lower().replace("_","").replace(" ","") else 0.0
            score   = len(q_words & f_words) / max(len(q_words),1) + bonus
            if score > bs:
                bs = score
                best = field   # ← was outside the if, now correctly inside
        if bs > 0:
            return best

        # Field alias expansion — handles common HR/domain field synonyms
        # e.g. user asks "age" but field is "DOB", "BirthDate", "DateOfBirth"
        _FIELD_ALIASES = {
            "age":        {"age", "dob", "birth", "birthdate", "dateofbirth", "birthyear", "borndate"},
            "join":       {"join", "start", "hired", "startdate", "hiredate", "joiningdate", "dateofjoining"},
            "joined":     {"join", "start", "hired", "startdate", "hiredate", "joiningdate", "dateofjoining"},
            "salary":     {"salary", "wage", "income", "pay", "compensation", "ctc"},
            "department": {"department", "dept", "division", "unit", "team"},
            "status":     {"status", "employment", "active", "empstatus", "employmentstatus"},
            "left":       {"exit", "leaving", "terminate", "exitdate", "leavedate", "terminationdate", "lastday"},
        }
        q_words_set = set(query_clean.lower().split())
        for q_word in q_words_set:
            aliases = _FIELD_ALIASES.get(q_word, set())
            if aliases:
                for field in record:
                    field_norm = field.lower().replace("_", "").replace(" ", "").replace("-", "")
                    if any(a in field_norm or field_norm in a for a in aliases):
                        return field

        if SEM_OK and semantic:
                bf, _ = semantic.best_match(query_clean, list(record.keys()), threshold=0.3)
                return bf
        return None

    # ─── INTENT CLASSIFIER ────────────────────────────────────
    def _classify(self, q, sources):
        ql = q.lower().strip()
        # Note: ID detection already happened in process_query (RC-1 fix).
        # This classifier is only reached for non-ID queries.

        # Pattern 1: "what is/give me the FIELD of NAME" — case-insensitive name
        m = re.search(r'(?:what\s+is|what\'?s|show|get|find|tell\s+me|give\s+me)\s+'
                      r'(?:the\s+)?(.+?)\s+(?:of|for)\s+'
                      r'(?:client\s+|customer\s+|employee\s+|user\s+)?'
                      r'([A-Za-z][A-Za-z\s]{1,40}?)\s*\??$', q, re.IGNORECASE)
        if m:
            fh = m.group(1).strip()
            nm = m.group(2).strip()
            if nm.lower() not in {"me","all","data","records","source","the","clients","customers","employees"}:
                return ("field_lookup", {"field_hint":fh,"name":nm})

        # Pattern 2: "NAME's FIELD" — possessive, case-insensitive
        m = re.search(r"([A-Za-z][A-Za-z\s]{1,30}?)'s?\s+([\w ]+?)(?:\?|$)", q, re.IGNORECASE)
        if m:
            nm = m.group(1).strip()
            fh = m.group(2).strip()
            if nm.lower() not in {"me","all","data","records","source","the","what","it","that","this"}:
                return ("field_lookup", {"field_hint":fh,"name":nm})

        # Pattern 3: "FIELD of NAME" (e.g. "salary of JOHN")
        m = re.search(r'\b(salary|balance|age|income|occupation|email|phone|address|gender|'
                      r'status|account|loan|department|nationality|city|country)\s+'
                      r'(?:of|for)\s+(?:client\s+|customer\s+|employee\s+|user\s+)?'
                      r'([A-Za-z][A-Za-z\s]{1,40}?)\s*\??$', q, re.IGNORECASE)
        if m:
            fh = m.group(1).strip()
            nm = m.group(2).strip()
            if nm.lower() not in {"me","all","data","records","source","the"}:
                return ("field_lookup", {"field_hint":fh,"name":nm})

        m = re.match(r'^([A-Z][a-z]+ [A-Z][a-z]+(?:\s+[A-Z][a-z]+)?)\s+([a-z][\w\s]{1,30}?)\s*\??$', q.strip())
        if m:
            cn = m.group(1).strip()
            cf = m.group(2).strip().rstrip('?').strip()
            if cf.lower() in _FULL_RECORD_WORDS:
                return ("name_lookup",{"name":cn})
            if cf and cf.lower() not in {"me","all","data","records","source","the","a","an","of","is","are"}:
                return ("field_lookup",{"field_hint":cf,"name":cn})
        for t in ["who is","who's","find employee","find client","find customer",
            "find user","find person","search for","look up","lookup",
            "tell me about","information about","info about",
            "details about","details of","details for",
            "give details about","give me details about",
            "give details of","give me details of",
            "give details for","give me details for",
            "give me info about","give me info on",
            "give me information about","give me information on",
            "show details of","show details about","show details for",
            "show me details of","show me details about",
            "show info about","show info on",
            "profile of","profile for",
            "record of","record for"]:
            if t in ql:
                after = ql.split(t,1)[-1].strip().title()
                if len(after) > 1 and after not in {"Me","The","A","An","All","My","Our",
                                                     "Data","Records","Source"}:
                    return ("name_lookup",{"name":after})
        m = re.search(r'(?:details?\s+(?:of|about|for)|about)\s+([A-Z][a-z]+(?: [A-Z][a-z]+)*)', q)
        if m and m.group(1) not in {"Me","The","All","My","Data","Records","Client",
                                     "Employee","User","Customer","Transaction","Source"}:
            return ("name_lookup",{"name":m.group(1)})
        if re.search(r'\b(how many|count of|number of|total count|how often)\b', ql):
            return ("count",{})
        if re.search(r'\btotal\s+(number\s+of\s+)?(clients|customers|employees|'
                     r'users|people|persons|members|accounts|records|'
                     r'transactions|males|females|men|women|male|female)\b', ql):
            return ("count",{})
        if re.search(r'\b(total|sum|average|avg|mean|maximum|minimum|'
                     r'highest|lowest|calculate|compute|revenue|profit|'
                     r'spending|expenditure|balance)\b', ql):
            return ("analytics",{})
        if re.search(r'\b(show\s+(me\s+)?all|list\s+all|list\s+of|display\s+all|'
                    r'give\s+me\s+all|get\s+all|fetch\s+all|'
                    r'show\s+me\s+(the\s+)?(latest|recent|last|first|top|newest))\b', ql):
            return ("retrieval", {})
        # "transactions done using UPI/BHARATPE6" → filter data, not general knowledge
        if re.search(
            r'\b(transactions?|records?|entries|payments?|transfers?)\b.*'
            r'\b(using|via|through|with|by)\b', ql
        ):
            return ("retrieval", {})
        if re.search(r'\bdone\s+(using|via|through|by|with)\b', ql):
            return ("retrieval", {})
        if re.search(r'\b(what\s+data|what\s+columns|what\s+fields|'
                     r'what\s+can\s+you|describe\s+the\s+data|what\s+sources)\b', ql):
            return ("source_info",{})
        if re.match(r'^(hi|hello|hey|good\s+(morning|afternoon|evening))[\s!.?]*$', ql):
            return ("general_qa",{})
        if re.search(r'^(what\s+is\s+(?:a\s+|an\s+|the\s+)?|define\s+|explain\s+|'
                     r'how\s+does\s+|who\s+invented\s+|when\s+was\s+|where\s+is\s+)', ql):
            data_kws = {c.lower().replace("_"," ") for src in sources for c in src["dataframe"].columns}
            if not any(kw in ql for kw in data_kws if len(kw) > 3):
                return ("general_qa",{})
        if re.match(r'^[\d\s+\-*/().,]+$', ql.strip()):
            return ("general_qa", {})

        # ── SMART CATCH-ALL ───────────────────────────────────────────────────
        # Before giving up and calling the LLM, check two things:
        #
        # 1. Does the query contain a business/analytics concept word?
        #    e.g. "total sales revenue", "overall profit", "average salary"
        #    These are ALWAYS data questions → route to analytics.
        #
        # 2. Does the query reference any actual column name from the data?
        #    If yes → data question → analytics.
        #
        # Only send to general_qa (LLM) if NEITHER condition matches.

        _ANALYTICS_CONCEPTS = re.compile(
            r'\b(revenue|profit|loss|sales|turnover|income|expenditure|spending|'
            r'earnings?|salary|salaries|wages?|balance|amount|payment|cost|price|'
            r'budget|invoice|commission|bonus|tax|discount|interest|dividend|'
            r'asset|liability|equity|cash|fund|capital|stock|inventory|units?|'
            r'quantity|qty|output|production|hours?|performance|score|rate|'
            r'gross|net|total|sum|average|avg|count|maximum|minimum|highest|'
            r'lowest|overall|combined|aggregate|breakdown|distribution|'
            r'department|region|category|segment|group|per|by)\b',
            re.IGNORECASE
        )
        if _ANALYTICS_CONCEPTS.search(ql):
            return ("analytics", {})

        # Column name match — data question even if phrased unusually
        data_kws = {
            c.lower().replace("_", " ")
            for src in sources
            for c in src["dataframe"].columns
            if len(c) > 2
        }
        if any(
            re.search(r'\b' + re.escape(kw) + r'\b', ql)
            for kw in data_kws if len(kw) > 2
        ):
            return ("analytics", {})

        return ("general_qa", {})

    # ─── ID SEARCH ────────────────────────────────────────────
    def _id_search(self, sources, val, session_id=None):
        val_norm = str(val).strip().lower()
        is_full_uuid = _is_uuid(val)

        for src in sources:
            df = src["dataframe"]
            src_name = src.get("name", "")

            # Detect ID columns dynamically
            id_cols = _get_id_columns(df, src_name)
            if not id_cols:
                # Fallback: scan all non-numeric string columns with exact match only
                id_cols = [c for c in df.columns if not pd.api.types.is_numeric_dtype(df[c])]
                if not id_cols:
                    continue

            # ── EXACT MATCH ONLY ON ID COLUMNS ─────────────────────
            for col in id_cols:
                try:
                    mask = (
                        df[col]
                        .astype(str)
                        .str.strip()
                        .str.lower()
                        == val_norm
                    )

                    if mask.any():
                        matched = df[mask]

                        if len(matched) == 1:
                            r = clean_rec(matched.iloc[0].to_dict())
                            _sid = self._get_sid(session_id)
                            remember(_sid, r, src_name, list(df.columns))
                            return {
                                "type": "single_record",
                                "record": clean_for_json(r),
                                "count": 1,
                                "source": src_name,
                                "source_columns": list(df.columns),
                                "confidence": 1.0,
                            }

                        recs = [
                            clean_rec(r)
                            for r in matched.head(10).to_dict("records")
                        ]
                        return {
                            "type": "disambiguation",
                            "records": clean_for_json(recs),
                            "count": len(matched),
                            "total_found": len(matched),
                            "message": f"Found {len(matched)} records matching '{val}'.",
                            "confidence": 0.95,
                        }

                except Exception:
                    pass

            # ── OPTIONAL: CONTAINS fallback ONLY if NOT UUID ─────────
            if not is_full_uuid and len(val_norm) >= 5:
                for col in id_cols:
                    try:
                        mask = (
                            df[col]
                            .astype(str)
                            .str.lower()
                            .str.contains(val_norm, regex=False, na=False)
                        )
                        if mask.any():
                            matched = df[mask]
                            recs = [
                                clean_rec(r)
                                for r in matched.head(10).to_dict("records")
                            ]
                            return {
                                "type": "disambiguation",
                                "records": clean_for_json(recs),
                                "count": len(matched),
                                "total_found": len(matched),
                                "message": f"Found {len(matched)} records matching '{val}'.",
                                "confidence": 0.85,
                            }
                    except Exception:
                        pass

        return {
            "type": "not_found",
            "response": f"No records found for '{val}'.",
            "confidence": 0.95,
        }




    def _detect_id_columns(self, df):
        """
        Detect probable ID columns using data characteristics,
        NOT column names or regex rules.
        """
        id_cols = []

        for col in df.columns:
            s = df[col]

            # Skip numeric measures
            if pd.api.types.is_numeric_dtype(s):
                continue

            # Uniqueness ratio
            uniq_ratio = s.nunique(dropna=True) / max(len(s), 1)

            # Average string length
            try:
                avg_len = s.astype(str).str.len().mean()
            except Exception:
                avg_len = 0

            # Typical ID signals:
            # high uniqueness + moderate/long strings
            if uniq_ratio > 0.90 and avg_len >= 6:
                id_cols.append(col)

        return id_cols

    # ─── NAME SEARCH ──────────────────────────────────────────
    def _name_search(self, sources, name, field_hint=None, session_id=None):
        from difflib import get_close_matches
        if not name:
            return {"type":"not_found","response":"Please provide a name or ID.","confidence":0.5}
        name = str(name).strip()
        if field_hint and field_hint.lower().strip() in _FULL_RECORD_WORDS:
            field_hint = None

        # ══ MEMORY FIRST ═════════════════════════════════════════════════════
        # Check if the last remembered record contains this name BEFORE searching
        # any dataset. This ensures "who is John Doe" after "which employee joined
        # last" returns the employee record — not a banking client with the same name.
        #
        # Why first (not last): Banking data scores higher in _src_score, so it is
        # searched first. If John Doe exists in both datasets, banking always wins.
        # Memory is the only reliable way to return the right record.
        _sid_mem = self._get_sid(session_id)
        _mem = recall(_sid_mem)
        if _mem:
            _mem_rec = _mem.get("record", {})
            _mem_src = _mem.get("source_name", "")
            # All string values from the remembered record
            _mem_text = " ".join(
                str(v).lower() for v in _mem_rec.values()
                if v and str(v).strip() not in ("nan", "none", "nat", "")
            )
            _name_parts = set(name.lower().split())
            # ALL parts of the searched name must appear in the remembered record
            if _name_parts and all(p in _mem_text for p in _name_parts):
                logger.info(
                    f"[_name_search] '{name}' matched memory record from '{_mem_src}' — "
                    f"skipping dataset search"
                )
                r = {k: v for k, v in _mem_rec.items()
                     if v and str(v).strip() not in ("N/A", "", "nan", "None", "NaT")}
                clean = {k: (v if isinstance(v, (int, float, bool))
                             else str(v)) for k, v in r.items()}
                if field_hint:
                    bf = self._best_field_lexical(field_hint.lower(), clean) or                          self._best_field(field_hint.lower(), clean)
                    if bf:
                        val = fmt_val(clean.get(bf))
                        return {"type":"field_answer","field":bf,"value":val,
                                "response":f"**{bf}**: {val}","confidence":0.95,
                                "source": _mem_src}
                remember(_sid_mem, clean, _mem_src, list(clean.keys()))
                return {"type":"single_record","record":clean_for_json(clean),
                        "count":1,"source":_mem_src,"confidence":0.93}
        # ═════════════════════════════════════════════════════════════════════

        # ── Classify columns into tiers ──────────────────────────
        # Tier 1: Name columns (name, client, customer, employee in column name)
        # Tier 2: All other text columns
        # Search Tier 1 first. Only fall back to Tier 2 if Tier 1 finds nothing.
        _NAME_SIGNALS = {"name","client","customer","employee","person","contact",
                        "firstname","lastname","fullname","clientname","customername"}
        _ID_EXCLUDE   = {"id","code","number","ref","no","num","key","idx","type",
                        "status","mode","category","branch","department"}

        def _is_name_column(col_name: str) -> bool:
            """True if column is likely a person-name column."""
            cw = set(re.sub(r"[_\- ]", " ", col_name.lower()).split())
            has_name_signal = bool(cw & _NAME_SIGNALS) or "name" in col_name.lower()
            has_id_signal   = bool(cw & _ID_EXCLUDE)
            # "Banking Contact" contains "contact" but NOT "name" — still could be a name col
            # We accept it as Tier 1 only if it has a name signal and NO id signal
            return has_name_signal and not has_id_signal

        def _src_score(src):
            if _is_reference_source(src):
                return -1000
            cols_lower = " ".join(src["dataframe"].columns).lower()
            return sum(1 for sig in ["name","age","sex","gender","client","customer",
                                    "employee","occupation","nationality","income"]
                    if sig in cols_lower)

        ranked = sorted(sources, key=_src_score, reverse=True)
        all_matches = []
        for src in ranked:
            if _is_reference_source(src):
                continue
            df = src["dataframe"]
            txt = [c for c in df.columns if not pd.api.types.is_numeric_dtype(df[c])]
            name_lower = name.lower()
            mask = pd.Series([False]*len(df), index=df.index)
            # --- Tier 0: Full-name match across concatenated adjacent name columns ---
            # Handles "John Doe" when FirstName="John" and LastName="Doe" are split.
            # Detects all pairs/groups of name-like columns and concatenates them;
            # if the full search name appears in the concatenation, mark those rows.
            name_parts = name_lower.split()
            if len(name_parts) >= 2:
                name_cols = [c for c in txt if _is_name_column(c)]
                # Try every ordered pair (and triple) of name columns
                for r_cols in [name_cols[i:i+len(name_parts)]
                               for i in range(len(name_cols) - len(name_parts) + 1)]:
                    if len(r_cols) < len(name_parts):
                        continue
                    try:
                        # Concatenate selected columns with a space
                        combined = df[r_cols[0]].astype(str).str.strip().str.lower()
                        for extra_col in r_cols[1:]:
                            combined = combined + " " + df[extra_col].astype(str).str.strip().str.lower()
                        mask |= combined.str.strip() == name_lower
                        # Also allow word-boundary match for partial hits
                        mask |= combined.str.contains(
                            r'' + re.escape(name_lower) + r'', regex=True, na=False
                        )
                    except Exception:
                        pass
                # Also try first word in first name-col, last word in last name-col
                if len(name_cols) >= 2:
                    try:
                        first_part = name_parts[0]
                        last_part  = name_parts[-1]
                        for fc in name_cols:
                            for lc in name_cols:
                                if fc == lc:
                                    continue
                                fc_match = df[fc].astype(str).str.strip().str.lower() == first_part
                                lc_match = df[lc].astype(str).str.strip().str.lower() == last_part
                                # Both columns must match for the SAME row
                                mask |= (fc_match & lc_match)
                    except Exception:
                        pass

            # --- Tier 1: Exact match ---
            for col in txt:
                try:
                    mask |= df[col].astype(str).str.strip().str.lower() == name_lower
                except Exception:
                    pass


            # --- Tier 2: Word-boundary match (precise) ---
            pattern = r'\b' + re.escape(name_lower) + r'\b'
            for col in txt:
                try:
                    mask |= df[col].astype(str).str.lower().str.contains(
                        pattern, regex=True, na=False
                    )
                except Exception:
                    pass


            # --- Tier 3: Relaxed substring match ONLY for name-like columns ---
            for col in txt:
                if not _is_name_column(col):
                    continue
                try:
                    mask |= df[col].astype(str).str.lower().str.contains(
                        re.escape(name_lower), na=False
                    )
                except Exception:
                    pass


            # --- Tier 4: Fuzzy matching (still name columns only) ---
            for col in txt:
                if not _is_name_column(col):
                    continue
                try:
                    col_vals = df[col].astype(str).str.lower().tolist()
                    for fv in get_close_matches(name_lower, col_vals, n=10, cutoff=0.82):
                        mask |= df[col].astype(str).str.lower() == fv
                except Exception:
                    pass
            matched_df = df[mask]
            if len(matched_df) == 0:
                continue
            for _, row in matched_df.iterrows():
                rec  = row.to_dict()
                is_ex = any(str(rec.get(c,"")).strip().lower() == name_lower for c in txt)
                all_matches.append((rec, src, 1.0 if is_ex else 0.90))

        if not all_matches:
            return {"type":"not_found",
                    "response":f"No records found for '{name}'. Check spelling or try their ID.",
                    "confidence":0.9}

        seen = {}
        for rec, src, score in all_matches:
            key = str(sorted(rec.items())[:5])
            if key not in seen or seen[key][2] < score:
                seen[key] = (rec, src, score)
        unique = sorted(seen.values(), key=lambda x: x[2], reverse=True)

        if len(unique) == 1:
            rec, src, _ = unique[0]
            r = clean_rec(rec)
            if field_hint:
                bf = self._best_field_lexical(field_hint.lower(), r) or \
                    self._best_field(field_hint.lower(), r)
                if bf:
                    val = fmt_val(r.get(bf))
                    return {"type":"field_answer","field":bf,"value":val,
                            "response":f"**{bf}**: {val}","confidence":0.97}
            _sid = self._get_sid(session_id)
            remember(_sid, r, src["name"], list(src["dataframe"].columns))
            return {"type":"single_record","record":clean_for_json(r),"count":1,
                    "source":src["name"],"source_columns":list(src["dataframe"].columns),
                    "confidence":1.0}

        def _name_col_match(rec, n):
            n_l = n.lower()
            for k, v in rec.items():
                if any(sig in k.lower() for sig in ["name","client","customer","employee"]):
                    if n_l in str(v).lower():
                        return True
            return False

        truly = [x for x in unique if _name_col_match(x[0], name)] or unique[:20]
        total_found = len(truly)

        # ── If only 1 record found after dedup, return it directly ────────────
        # No disambiguation needed — the match is unambiguous.
        # If a field_hint was given (e.g. "age of Amy Martinez"), return ONLY
        # that field. Otherwise return the full single record.
        if total_found == 1:
            rec, src, _ = truly[0]
            r = clean_rec(rec)
            if field_hint:
                bf = self._best_field_lexical(field_hint.lower(), r) or \
                    self._best_field(field_hint.lower(), r)
                if bf:
                    val = fmt_val(r.get(bf))
                    return {"type":"field_answer","field":bf,"value":val,
                            "response":f"**{bf}**: {val}","confidence":0.97}
            _sid = self._get_sid(session_id)
            remember(_sid, r, src["name"], list(src["dataframe"].columns))
            return {"type":"single_record","record":clean_for_json(r),"count":1,
                    "source":src["name"],"source_columns":list(src["dataframe"].columns),
                    "confidence":1.0}

        first_nm = last_nm = 0
        gender_counts: Dict[str,int] = {}
        age_groups = {"18-30":0,"31-50":0,"50+":0}
        sample_recs = []
        for rec, src, sc in truly:
            r = clean_rec(rec)
            for k, v in r.items():
                if any(sig in k.lower() for sig in ["name","client","customer"]):
                    parts = str(v).strip().split()
                    if len(parts) >= 2:
                        if parts[0].lower()  == name.lower():
                            first_nm += 1
                        elif parts[-1].lower() == name.lower():
                            last_nm  += 1
                    break
            for k, v in r.items():
                if any(sig in k.lower() for sig in ["sex","gender"]):
                    gv = str(v).strip()
                    gender_counts[gv] = gender_counts.get(gv,0)+1
                    break
            for k, v in r.items():
                if "age" in k.lower():
                    try:
                        age = int(float(str(v)))
                        if age<=30:
                            age_groups["18-30"]+=1
                        elif age<=50:
                            age_groups["31-50"]+=1
                        else:
                            age_groups["50+"]+=1
                    except Exception:
                        pass
                    break
            if len(sample_recs) < 8:
                sample_recs.append(clean_for_json(r))

        lines = [f'**{total_found}** records found matching "{name}".']
        if first_nm or last_nm:
            lines.append(f"• First name **{name}**: {first_nm} &nbsp;&nbsp;Last name **{name}**: {last_nm}")
        if gender_counts:
            lines.append("**By gender:** " + " &nbsp; ".join(f"**{g}**: {c}" for g,c in sorted(gender_counts.items())))
        nz = [(g,c) for g,c in age_groups.items() if c>0]
        if len(nz) > 1:
            lines.append("**By age:** " + " &nbsp; ".join(f"**{g}**: {c}" for g,c in nz))

        suggestions = [
            {"label": "Search by first name", "filter_type": "first_name", "filter_value": name},
            {"label": "Search by last name",  "filter_type": "last_name",  "filter_value": name},
        ]
        for g in sorted(gender_counts.keys()):
            suggestions.append({"label": f"Show {g} only", "filter_type": "gender", "filter_value": g})
        if len(nz) > 1:
            suggestions.append({"label": "Show under 30", "filter_type": "age_max", "filter_value": 30})
            suggestions.append({"label": "Show over 50",  "filter_type": "age_min", "filter_value": 50})

        return {"type":"smart_disambiguation","total_found":total_found,"summary":"\n".join(lines),
                "sample_records":sample_recs,
                "search_name": name,
                "breakdown":{"first_name":first_nm,"last_name":last_nm,
                            "gender":gender_counts,"age_groups":age_groups},
                "suggestions":suggestions,
                "message":f"Found {total_found} records matching '{name}'. Want to narrow it down?",
                "confidence":0.95}

    def refine_person_search(self, sources, name: str, active_filters: list,session_id=None) -> dict:
        """
        Apply multi-select filters to a person search result.

        active_filters: list of {filter_type, filter_value}
          first_name  — first token of name column == name
          last_name   — last token of name column == name
          gender      — sex/gender column == filter_value
          age_min     — age >= filter_value
          age_max     — age <= filter_value

        FIXES vs previous version:
          1. Stores RAW rows (not clean_rec) so filter logic sees original column names/values.
          2. Name-column detection excludes ID columns ("id","code","number","ref","no").
          3. Checks ALL name-like columns before deciding keep=False (no premature break).
          4. clean_rec / clean_for_json applied only at display time.
        """
        if not name:
            return {"type": "not_found", "response": "No name provided.", "confidence": 0.5}

        name_lower = name.lower()

        # ── Helpers ───────────────────────────────────────────────────────────────
        _NAME_SIGNALS  = {"name", "firstname", "lastname", "fullname", "clientname",
                          "customername", "employeename"}
        _ID_EXCLUDE    = {"id", "code", "number", "ref", "no", "num", "key", "idx"}

        def _is_name_col(col_name: str) -> bool:
            """True if the column is a person-name column, not an ID column."""
            cw = set(re.sub(r"[_\- ]", " ", col_name.lower()).split())
            # Must have a name signal
            if not (cw & _NAME_SIGNALS or any(sig in col_name.lower() for sig in ["name"])):
                return False
            # Must NOT be primarily an ID column
            if cw & _ID_EXCLUDE:
                return False
            return True

        def _is_gender_col(col_name: str) -> bool:
            return any(s in col_name.lower() for s in ["sex", "gender"])

        def _is_age_col(col_name: str) -> bool:
            return "age" in col_name.lower()

        # ── Step 1: Collect all matching raw rows ─────────────────────────────────
        full_matches = []          # list of (raw_dict, src)
        for src in sources:
            if _is_reference_source(src):
                continue
            df  = src["dataframe"]
            txt = [c for c in df.columns if not pd.api.types.is_numeric_dtype(df[c])]
            mask = pd.Series([False] * len(df), index=df.index)
            for col in txt:
                try:
                    mask |= df[col].astype(str).str.lower().str.contains(
                        re.escape(name_lower), na=False)
                except Exception:
                    pass
            for _, row in df[mask].iterrows():
                full_matches.append((row.to_dict(), src))   # RAW dict — no clean_rec yet

        if not full_matches:
            return {"type": "not_found",
                    "response": f"No records found for '{name}'.", "confidence": 0.9}

        # ── Step 2: Apply each filter ─────────────────────────────────────────────
        filtered = full_matches
        for flt in (active_filters or []):
            ft = flt.get("filter_type", "")
            fv = flt.get("filter_value")
            fv_str = str(fv).strip().lower()
            next_filtered = []

            for raw, src in filtered:
                keep = True   # default: keep unless a positive filter says otherwise

                if ft in ("first_name", "last_name"):
                    keep = False

                    for k, v in raw.items():
                        if not _is_name_col(k):
                            continue

                        val_str = str(v).strip().lower()
                        if not val_str or val_str in ("nan", "none", "", "n/a"):
                            continue

                        # Tokenize consistently
                        tokens = re.findall(r'\w+', val_str)
                        if not tokens:
                            continue

                        # Domain-agnostic positional logic
                        if ft == "first_name":
                            first_token = tokens[0]

                            # exact OR prefix match
                            if first_token == fv_str or first_token.startswith(fv_str):
                                keep = True
                                break

                        elif ft == "last_name":
                            last_token = tokens[-1]

                            # exact OR prefix match
                            if last_token == fv_str or last_token.startswith(fv_str):
                                keep = True
                                break

                elif ft == "gender":
                    has_gender_col = any(_is_gender_col(k) for k in raw)
                    if has_gender_col:
                        keep = False
                        for k, v in raw.items():
                            if not _is_gender_col(k):
                                continue
                            if str(v).strip().lower() == fv_str:
                                keep = True
                            break
                    # else: keep stays True — no gender column to filter on

                elif ft == "age_min":
                    for k, v in raw.items():
                        if not _is_age_col(k):
                            continue
                        try:
                            keep = int(float(str(v))) >= int(fv)
                        except Exception:
                            keep = True
                        break

                elif ft == "age_max":
                    for k, v in raw.items():
                        if not _is_age_col(k):
                            continue
                        try:
                            keep = int(float(str(v))) <= int(fv)
                        except Exception:
                            keep = True
                        break

                if keep:
                    next_filtered.append((raw, src))

            filtered = next_filtered
            logger.info(f"[refine_person] after {ft}={fv}: {len(filtered)} records remain")

        total = len(filtered)
        if total == 0:
            return {"type": "not_found",
                    "response": f"No records found for '{name}' with the selected filters.",
                    "confidence": 0.9}

        # Apply clean_rec / clean_for_json only now, at display time
        if total == 1:
            raw, src = filtered[0]
            r = clean_rec(raw)
            _sid = self._get_sid(session_id)
            remember(_sid, r, src["name"] if src else "",
                     list(src["dataframe"].columns) if src else [])
            return {"type": "single_record", "record": clean_for_json(r), "count": 1,
                    "source": src["name"] if src else "", "confidence": 1.0}

        all_clean = [clean_for_json(clean_rec(raw)) for raw, _ in filtered]
        return {
            "type":        "smart_disambiguation",
            "total_found": total,
            "sample_records": all_clean,         # ALL results, not just 8
            "records":     all_clean,             # alias so disambiguation renderer works too
            "search_name": name,
            "breakdown":   {},                    # no breakdown needed for refined results
            "suggestions": [],                    # no suggestions — already filtered
            "message":     f"Found {total} records matching '{name}' with selected filters.",
            "confidence":  0.95,
        }

    def _field_of_person(self, sources, params, session_id=None):
        name = params.get("name","")
        fh = params.get("field_hint","")
        if fh and fh.lower().strip() in _FULL_RECORD_WORDS:
            fh = None
        # Dynamic ID detection
        id_like = False
        for src in sources:
            df = src["dataframe"]
            unique_cols = self._detect_id_columns(df)  # uses the correctly-defined method
            for col in unique_cols:
                try:
                    if name in df[col].astype(str).values:
                        id_like = True
                        break
                except Exception:
                    pass
            if id_like:
                break

        # Always try ID search first (exact-match only)
        res = self._id_search(sources, name, session_id=session_id)

        # If no ID match found, fallback to name search
        if res.get("type") == "not_found":
            res = self._name_search(
                sources,
                name,
                field_hint=fh if fh else None,
                session_id=session_id
            )
        if res["type"] == "field_answer":
            return res
        if res["type"] == "single_record" and fh:
            record = res["record"]
            field  = self._best_field_lexical(fh.lower(), record) or self._best_field(fh.lower(), record)
            if field:
                val = fmt_val(record.get(field))
                return {"type":"field_answer","field":field,"value":val,"person":name,
                        "response":f"**{field}**: {val}","confidence":0.97}
        return res

    def _best_field_lexical(self, hint, record):
        hint_words = set(re.sub(r"[^a-z0-9 ]"," ",hint).split())
        best, score = None, 0
        for field in record:
            fw = set(re.sub(r"[_\- ]"," ", field.lower()).split())
            overlap = len(hint_words & fw)
            if hint.lower().replace(" ","") in field.lower().replace("_","").replace(" ",""):
                overlap += 3
            if overlap > score:
                score = overlap
                best = field   # ← was outside the if block (bug): always returned last field
        return best if score > 0 else None

    # ─── DUAL-GROUP ────────────────────────────────────────────
    # Instead of GENDER_RE pattern, detect dual-group queries by finding
    # two tokens that match two *different values of the same column* via schema_cache:
    def _is_dual_group_query(self, q, sources):
        """
        Detect whether query compares two values from same dimension column.
        Has TWO paths so it works with AND without schema_cache:
          Path A: schema_cache fast lookup (preferred)
          Path B: direct data-value scan fallback (always works)
        """
        ql = q.lower()
        _DUAL_SEPS = re.compile(
            r'\b(and|vs\.?|v/s|versus|compared\s+to|compared\s+with|against)\b',
            re.IGNORECASE
        )
        sep_match = _DUAL_SEPS.search(ql)
        if not sep_match:
            return False

        if not sources:
            return False

        # ── Path A: schema_cache fast lookup ─────────────────────────────────
        if _schema_cache:
            for src in sources:
                name = src["name"]
                if not _schema_cache.has_source(name):
                    continue
                hits = _schema_cache.find_value_in_dimensions(name, q)
                strong_hits = [h for h in hits if h[2] >= 0.85]
                col_counts = {}
                for col, value, score in strong_hits:
                    col_counts[col] = col_counts.get(col, 0) + 1
                if any(count >= 2 for count in col_counts.values()):
                    return True

        # ── Path B: direct data-value scan ───────────────────────────────────
        # Parse what's on each side of the separator and see if BOTH appear as
        # actual values in any low-cardinality categorical column.
        left  = ql[:sep_match.start()].strip()
        right = ql[sep_match.end():].strip()
        _AGG_STOP = re.compile(
            r'\b(total|overall|count|number|how|many|sum|average|'
            r'of|the|all|across|between|for|in|show|me|give|what|is)\b', re.IGNORECASE)
        left_clean  = _AGG_STOP.sub("", left).strip()
        right_clean = _AGG_STOP.sub("", right).strip()

        if left_clean and right_clean:
            for src in sources:
                df = src["dataframe"]
                for col in df.columns:
                    if pd.api.types.is_numeric_dtype(df[col]):
                        continue
                    unique_vals = [str(v).strip().lower()
                                   for v in df[col].dropna().unique()
                                   if str(v).strip().lower() not in ("nan", "none", "")]
                    if len(unique_vals) > 30:
                        continue  # skip high-cardinality columns
                    left_hit  = any(left_clean  in v or v in left_clean  for v in unique_vals)
                    right_hit = any(right_clean in v or v in right_clean for v in unique_vals)
                    if left_hit and right_hit:
                        logger.info(
                            f"_is_dual_group (data-scan): col={col!r} "
                            f"left={left_clean!r} right={right_clean!r}"
                        )
                        return True

        return False

    async def _dual_group_count(self, sources, q) -> dict:
        """
        RC-4 FIX: Robust gender filter preservation in dual-group queries.
        After cat_f extraction, if a part contains a gender synonym but no gender
        filter was found, do a direct column-value scan to inject it.
        """
        ql  = q.lower()
        src = pick_source(sources, ql)
        df  = src["dataframe"]

        def split_dual(query):
            GENDER_WORDS = r'(?:males?|females?|men|women|man|woman|boys?|girls?|clients?|customers?|employees?|users?|people|persons?)'
            # Split on "and", "vs", "v/s", "versus", "compared to/with", "against"
            SEP = r'(?:and|vs\.?|v/s|versus|compared\s+to|compared\s+with|against)'
            pattern = rf'\b{SEP}\s+(?={GENDER_WORDS}\b)'
            parts   = re.split(pattern, query, maxsplit=1, flags=re.IGNORECASE)
            return [p.strip() for p in parts] if len(parts) == 2 else None

        parts = split_dual(ql)
        if not parts:
            # Can't split into dual groups — fall through to regular count
            return await self._count_query(sources, q)

        GENDER_SYNONYMS = {
            # FIX: plurals added — "females","males","women","girls" etc. now trigger fast path
            "male":   {"male","males","men","man","boy","boys","m","gents","gentleman"},
            "female": {"female","females","women","woman","girl","girls","f","ladies","lady"},
        }

        results = []
        for part in parts:
            part_lower = part.lower()
            part_words = set(part_lower.split())

            # Strip numeric context
            cat_query = re.sub(
                r'\b\w*\s*between\s+[\d,\.]+\s+and\s+[\d,\.]+\b'
                r'|\b\w*\s*above\s+[\d,\.]+\b'
                r'|\b\w*\s*below\s+[\d,\.]+\b'
                r'|\b\w*\s*over\s+[\d,\.]+\b'
                r'|\b\w*\s*under\s+[\d,\.]+\b'
                r'|\b\w*\s*greater\s+than\s+[\d,\.]+\b'
                r'|\b\w*\s*less\s+than\s+[\d,\.]+\b',
                '', part_lower, flags=re.IGNORECASE
            ).strip()

            num_f = extract_numeric_filters(part_lower, df)

            # ── Fast path: check GENDER_SYNONYMS directly before any NLP call ──
            # This skips find_categorical_filters (15-20s NLP scan) entirely
            # for gender words by scanning actual data values directly.
            cat_f = []
            gender_injected = False
            for canonical, syns in GENDER_SYNONYMS.items():
                if part_words & syns:
                    for col in df.columns:
                        if pd.api.types.is_numeric_dtype(df[col]):
                            continue
                        uniq = [str(v).strip() for v in df[col].dropna().unique()
                                if str(v).strip().lower() not in ("nan","none","")]
                        if len(uniq) > 20:
                            continue
                        for val in uniq:
                            if val.lower() in syns or canonical in val.lower():
                                cat_f.append({"column": col, "operator": "equals",
                                              "value": val, "confidence": 1.0,
                                              "matched_term": next(iter(part_words & syns))})
                                logger.info(f"[DG] fast gender filter: {col}={val!r}")
                                gender_injected = True
                                break
                        if gender_injected:
                            break
                    break

            # Only call slow NLP scan if gender fast-path didn't find anything
            if not gender_injected and cat_query:
                cat_f = await find_categorical_filters(cat_query, df, original_query=q)
                # Grounding check
                cat_f = [f for f in cat_f
                         if f.get("matched_term","").lower() in part_lower
                         or str(f.get("value","")).lower() in part_lower]

            all_f = cat_f + num_f
            logger.info(f"Dual part '{part}': cat={cat_f} num={num_f}")

            if all_f:
                # Run on primary source
                part_sources = []   # FIX: initialize per-group source tracker
                res = engine.execute(df, {"operation":"count","column":None,"filters":all_f})
                part_count = res.get("value", 0)
                part_sources.append({"source": src["name"], "count": part_count})
                # Check other sources for the same filter (cross-source sum like banking + employee)
                for other_src in sources:
                    if other_src["name"] == src["name"]:
                        continue
                    try:
                        remapped = self._smart_remap_filters(other_src["dataframe"], all_f)
                        if remapped:
                            other_res = engine.execute(other_src["dataframe"],
                                                       {"operation":"count","column":None,"filters":remapped})
                            added = other_res.get("value", 0)
                            part_count += added
                            part_sources.append({"source": other_src["name"], "count": added})
                            logger.info(f"[dual_cross] {other_src['name']} +{added}")
                    except Exception as ex:
                        logger.warning(f"[dual_cross] {other_src['name']} failed: {ex}")
                results.append({
                    "label": _fdesc(all_f),
                    "count": part_count,
                    "per_source": part_sources,
                })

        if not results:
            return {"type": "not_found", "response": "Could not compute group counts. Try rephrasing.", "confidence": 0.3}
        if len(results) == 1:
            r = results[0]
            return {"type":"count","count":r["count"],
                    "formatted_answer":f"**{r['count']:,}** records where {r['label']}",
                    "confidence":0.93}

        sep50 = "─" * 50
        lines = []
        for i, r in enumerate(results, 1):
            src_parts = r.get("per_source", [])
            if len(src_parts) > 1:
                sub = "\n" + "\n".join(
                    f"   ↳ **{p['source']}**  →  {p['count']:,}" for p in src_parts
                )
            else:
                sub = ""
            lines.append(f"**{i}. {r['label']}**{sub}  →  **{r['count']:,}**")
        total = sum(r["count"] for r in results)
        answer = (
            "\n".join(lines)
            + f"\n{sep50}"
            + f"\n**Grand Total (all sources)  →  {total:,}**"
        )
        return {"type":"multi_count","groups":results,"total":total,
                "formatted_answer": answer,
                "source_used":src["name"],"confidence":0.93}


    # ═══════════════════════════════════════════════════════════════
    #  UNIVERSAL MULTI-SOURCE AGGREGATOR
    #  Called by ALL query paths. Always scans every file.
    #  Returns a standardised breakdown + grand total.
    # ═══════════════════════════════════════════════════════════════
    async def _aggregate_all_sources(
        self,
        sources: list,
        ql: str,
        op: str,
        filters: list = None,          # pre-built filters (e.g. from gender detection)
        target_col_hint: str = None,   # column name hint (e.g. "Amount", "Salary")
        session_id: str = None,
    ) -> dict:
        """
        Scan EVERY non-reference source, find the best matching column,
        apply filters, and return a unified breakdown + grand total.

        Output format:
          • Source A (column: Amount): 1,23,456
          • Source B (column: Salary): 78,900
          ─────────────────────────────
          Total: 2,02,356

        Used by _count_query, _analytics_query, and gender fast-path.
        """
        filters = filters or []
        results = []   # list of {source, column, value, count, filters_used}

        for src in sources:
            if _is_reference_source(src):
                continue
            df   = src["dataframe"]
            name = src["name"]

            # ── 1. Remap filters to this source's column names ────────────────
            src_filters = self._smart_remap_filters(df, filters) if filters else []

            # If we have mandatory filters (e.g. Sex=Male) and NONE could remap,
            # this source is irrelevant for this query → skip
            if filters and not src_filters:
                logger.debug(f"[UMA] {name}: filters could not remap — skipping")
                continue

            # ── 2. Find target column ─────────────────────────────────────────
            target = None

            # 2a. Use hint if provided (column chosen by disambig or caller)
            if target_col_hint:
                target = next(
                    (c for c in df.columns if c.lower() == target_col_hint.lower()), None
                )
                if not target:
                    target = next(
                        (c for c in df.columns
                         if target_col_hint.lower() in c.lower()
                         or c.lower() in target_col_hint.lower()), None
                    )

            # 2b. For count queries, no numeric column needed
            if op == "count":
                target = None

            # 2c. For aggregation, find best numeric column
            if op != "count" and not target:
                exclude = [f["column"] for f in src_filters]
                target = detect_target_column(
                    ql, df, op,
                    exclude_cols=exclude,
                    source_name=name,
                )

            # 2d. For aggregation: if still no target, try financial signal columns
            if op != "count" and not target:
                _FIN = {"amount","balance","salary","revenue","income","payment",
                        "credit","debit","transaction","value","cost","price",
                        "earning","profit","fee","charge","fund","capital"}
                for col in df.columns:
                    if not pd.api.types.is_numeric_dtype(df[col]):
                        continue
                    col_w = set(re.sub(r"[_\- ]", " ", col.lower()).split())
                    if col_w & _FIN:
                        target = col
                        break

            # No useful column found in this source for this aggregation
            if op != "count" and not target:
                logger.debug(f"[UMA] {name}: no target column found for op={op!r}")
                continue

            # ── 3. Execute ────────────────────────────────────────────────────
            try:
                res   = engine.execute(df, {"operation": op, "column": target,
                                            "filters": src_filters})
                value = res.get("value", 0)
                count = res.get("count", 0)

                # Skip sources that contributed nothing
                if op == "count" and value == 0:
                    continue
                if op != "count" and (value is None or value == 0):
                    continue

                results.append({
                    "source":   name,
                    "column":   target,
                    "value":    value,
                    "count":    count,
                    "filters":  src_filters,
                })
                logger.info(
                    f"[UMA] {name} | col={target!r} | "
                    f"filters={_fdesc(src_filters)!r} | {op}={fmt_num(value)}"
                )
            except Exception as e:
                logger.warning(f"[UMA] {name} failed: {e}")

        if not results:
            return None   # caller handles no-data case

        # ── 4. Compute grand total ─────────────────────────────────────────────
        if op == "sum":
            grand = sum(float(r["value"]) for r in results)
        elif op == "count":
            grand = sum(int(r["value"]) for r in results)
        elif op == "max":
            grand = max(float(r["value"]) for r in results)
        elif op == "min":
            grand = min(float(r["value"]) for r in results)
        elif op == "average":
            total_val = sum(float(r["value"]) * r["count"] for r in results)
            total_cnt = sum(r["count"] for r in results)
            grand = total_val / total_cnt if total_cnt else 0
        else:
            grand = sum(float(r["value"]) for r in results)

        # ── 5. Build numbered per-source breakdown ─────────────────────────────
        #
        # Format:
        #   1. Banking Data  (column: Amount)    →  1,23,456
        #   2. Employee Data (column: Salary)    →  78,900
        #   ─────────────────────────────────────────────────
        #   Grand Total                          →  2,02,356
        #
        # For a single source: return clean answer without breakdown noise.
        # ──────────────────────────────────────────────────────────────────────
        op_label = {
            "sum": "Total", "count": "Count", "max": "Maximum",
            "min": "Minimum", "average": "Average",
        }.get(op, op.title())
        sep = "─" * 50

        if len(results) == 1:
            r        = results[0]
            col_hint = f" *(column: {r['column']})*" if r["column"] else ""
            fd       = f" — {_fdesc(r['filters'])}" if r["filters"] else ""
            # Always show per-source breakdown even for a single source
            formatted = (
                f"**1. {r['source']}**{col_hint}{fd}  →  **{fmt_num(grand)}**"
                f"\n{sep}"
                f"\n**{op_label} (all sources)  →  {fmt_num(grand)}**"
            )
            return {
                "type":             "count" if op == "count" else "analytics",
                "value":            grand,
                "count":            r["count"],
                "formatted_answer": formatted,
                "description":      f"{op} of {r['column'] or 'records'}",
                "column_used":      r["column"],
                "source_used":      r["source"],
                "per_source":       results,
                "confidence":       0.97,
            }

        lines = []
        for i, r in enumerate(results, 1):
            col_hint = f" *(column: {r['column']})*" if r["column"] else ""
            fd       = f" — {_fdesc(r['filters'])}" if r["filters"] else ""
            lines.append(
                f"**{i}. {r['source']}**{col_hint}{fd}  →  **{fmt_num(r['value'])}**"
            )

        formatted = (
            "\n".join(lines)
            + f"\n{sep}"
            + f"\n**{op_label} (all sources)  →  {fmt_num(grand)}**"
        )
        return {
            "type":             "multi_source_count" if op == "count" else "multi_source",
            "operation":        op,
            "value":            grand,
            "count":            grand if op == "count" else sum(r["count"] for r in results),
            "grand_total":      grand,
            "per_source":       results,
            "formatted_answer": formatted,
            "confidence":       0.95,
        }

    # ─── COUNT QUERY ──────────────────────────────────────────
    async def _count_query(self, sources, q, session_id=None):
        ql = q.lower()
        if self._is_dual_group_query(q, sources):
            return await self._dual_group_count(sources, q)

        # ══ ROLE-BASED SOURCE FILTERING ══════════════════════════════════════
        # "total male employees" → only scan HR/employee sources
        # "total female clients" → only scan banking/client sources
        # "total males"          → scan ALL sources (no role qualifier)
        # Applied BEFORE every source scan — wrong sources are never touched.
        role_filtered_sources = _filter_sources_by_role(sources, ql)

        # ── NUMERIC COMPARISON GUARD ─────────────────────────────────────────
        # If the query has "more than X / greater than X / over X / above X" etc.,
        # SKIP all categorical matching completely (both _scan_sources_for_value_matches
        # AND find_categorical_filters). They match names from the data (like
        # "Jonathan Hawkins" from Banking Contact) against query tokens, producing
        # completely wrong filters that were never asked for.
        _NUM_CMP_RE = re.compile(
            r'\b(more\s+than|greater\s+than|higher\s+than|less\s+than|'
            r'lower\s+than|fewer\s+than|over|under|above|below|'
            r'at\s+least|at\s+most|exceeds?|minimum|maximum|'
            r'between\s+\d|>\s*\d|<\s*\d|>=\s*\d|<=\s*\d)\b',
            re.IGNORECASE
        )
        has_numeric_comparison = bool(_NUM_CMP_RE.search(q))

        # Only run categorical value-matching when there is NO numeric comparison
        if not has_numeric_comparison:
            # Use role_filtered_sources so "male employees" only scans HR, not banking
            value_matches = _scan_sources_for_value_matches(role_filtered_sources, ql)
            if len(value_matches) > 1:
                total = 0
                per_source = []
                for src, s_filters in value_matches:
                    res = engine.execute(src["dataframe"],
                                         {"operation":"count","column":None,"filters":s_filters})
                    cnt = res.get("value",0)
                    total += cnt
                    per_source.append({"source":src["name"],"count":cnt,
                                       "filter":_fdesc(s_filters)})
                sep50 = "─" * 50
                lines = []
                for i, p in enumerate(per_source, 1):
                    lines.append(f"**{i}. {p['source']}** *({p.get('filter','')})*  →  **{p['count']:,}**")
                formatted = (
                    "\n".join(lines)
                    + f"\n{sep50}"
                    + f"\n**Total (all sources)  →  {total:,}**"
                )
                return {"type":"multi_source_count","count":total,"per_source":per_source,
                        "formatted_answer":formatted,"confidence":0.95}
            elif len(value_matches) == 1:
                src, s_filters = value_matches[0]
                res = engine.execute(src["dataframe"],{"operation":"count","column":None,"filters":s_filters})
                cnt = res.get("value",0)
                sep50 = "─" * 50
                formatted = (
                    f"**1. {src['name']}** *({_fdesc(s_filters)})*  →  **{cnt:,}**"
                    f"\n{sep50}"
                    f"\n**Total (all sources)  →  {cnt:,}**"
                )
                return {"type":"count","count":cnt,
                        "formatted_answer":formatted,
                        "source_used":src["name"],"confidence":0.96}

        # Use role_filtered_sources for primary source selection
        src = pick_source(role_filtered_sources, ql)
        df = src["dataframe"]

        # Strip role-words ("clients","customers") that are not actual data values
        _ROLE_WORDS = {"clients","client","customers","customer","employees",
                       "employee","users","user","members","member","people",
                       "persons","person","accounts","records"}

        def _grounded(f):
            term_in_query = f.get("matched_term", "").lower() in ql
            val_in_query  = str(f.get("value", "")).lower() in ql.lower()
            val = str(f.get("value", ""))
            if len(val) <= 3:
                return val_in_query  # short codes MUST be explicitly in the query
            return term_in_query or val_in_query

        # When numeric comparison exists, STILL extract categorical filters (gender, status…)
        # but SKIP the broad value-scan (_scan_sources_for_value_matches) which can match
        # random data values like person names against query tokens.
        # This lets "males above 45" apply both the gender filter AND the age filter.
        num_filters = extract_numeric_filters(ql, df)
        if has_numeric_comparison:
            # Targeted categorical extraction only — no broad scan
            cat_filters = await find_categorical_filters(ql, df, original_query=q)
            cat_filters = [f for f in cat_filters
                           if _grounded(f)
                           and f.get("matched_term","").lower() not in _ROLE_WORDS]
            all_filters = cat_filters + num_filters
        else:
            cat_filters = await find_categorical_filters(ql, df, original_query=q)
            cat_filters = [f for f in cat_filters
                           if _grounded(f)
                           and f.get("matched_term","").lower() not in _ROLE_WORDS]
            all_filters = cat_filters + num_filters

        # ── UNIVERSAL MULTI-SOURCE COUNT ──────────────────────────────────────
        # Always scan role-filtered sources, show per-source breakdown + grand total
        if all_filters:
            uma_result = await self._aggregate_all_sources(
                role_filtered_sources, ql, "count", filters=all_filters, session_id=session_id
            )
            if uma_result:
                return uma_result
            # Fallback: single source
            res = engine.execute(df, {"operation": "count", "column": None, "filters": all_filters})
            cnt = res.get("value", 0)
            return {"type":"count","count":cnt,
                    "formatted_answer":f"**{cnt:,}** records where {_fdesc(all_filters)}",
                    "source_used":src["name"],"confidence":0.96}
        # ── ENTITY UNIQUE COUNT ───────────────────────────────────────────────
        # "how many customers" ≠ row count — find the unique-ID column for that entity.
        # E.g. 3007 transaction rows may only have 950 unique customers.
        _ENTITY_MAP = {
            "customer":  ["customerid","customer_id","cust_id","custid","customer_no","client_id","clientid"],
            "client":    ["clientid","client_id","cust_id","customerid","customer_id"],
            "employee":  ["employeeid","employee_id","emp_id","empid","staff_id"],
            "user":      ["userid","user_id"],
            "account":   ["accountid","account_id","account_no","accountnumber","acct_id"],
            "merchant":  ["merchantid","merchant_id"],
            "product":   ["productid","product_id","sku","item_id"],
        }
        _ENTITY_PLURAL = {
            "customers":"customer","clients":"client","employees":"employee",
            "users":"user","accounts":"account","merchants":"merchant","products":"product",
        }
        ql_lower = ql.lower()
        entity_key = None
        for plural, singular in _ENTITY_PLURAL.items():
            if re.search(rf"\b{plural}\b", ql_lower) or re.search(rf"\b{singular}s?\b", ql_lower):
                entity_key = singular
                break
        if entity_key:
            # Pick the ID column with the MOST unique values across all sources
            # Prevents returning 405 (wrong CustomerID column) instead of 2096 (correct ClientID)
            best_src, best_col, best_cnt = None, None, 0
            for candidate_src in role_filtered_sources:
                if _is_reference_source(candidate_src):
                    continue
                cdf = candidate_src["dataframe"]
                col_norm = {c.lower().replace("_","").replace(" ",""): c for c in cdf.columns}
                candidate_cols = []
                for cand in _ENTITY_MAP.get(entity_key, []):
                    if cand in col_norm:
                        candidate_cols.append(col_norm[cand])
                for c in cdf.columns:
                    cl = c.lower().replace("_","").replace(" ","")
                    if entity_key in cl and any(w in cl for w in ["id","no","num","key","code","ref"]):
                        if c not in candidate_cols:
                            candidate_cols.append(c)
                for id_col in candidate_cols:
                    cnt = int(cdf[id_col].nunique())
                    if cnt > best_cnt:
                        best_src, best_col, best_cnt = candidate_src, id_col, cnt
            if best_src and best_col:
                return {"type":"count","count":best_cnt,
                        "formatted_answer":f"There are **{best_cnt:,}** unique {entity_key}s",
                        "description":f"Counted unique values in '{best_col}'",
                        "source_used":best_src["name"],"confidence":0.97}
        # No filters, no entity match — count rows in ALL sources
        all_counts = []
        grand_total = 0
        for csrc in sources:
            if _is_reference_source(csrc):
                continue
            n = len(csrc["dataframe"])
            grand_total += n
            all_counts.append({"source": csrc["name"], "value": n, "count": n, "column": None, "filters": []})
        if len(all_counts) == 1:
            return {"type":"count","count":grand_total,
                    "formatted_answer":f"Total records: **{grand_total:,}**",
                    "source_used":all_counts[0]["source"],"confidence":0.99}
        lines = [f"**{i+1}. {r['source']}**  →  **{r['value']:,}**" for i, r in enumerate(all_counts)]
        sep50 = "─" * 50
        formatted = "\n".join(lines) + f"\n{sep50}\n**Total (all sources)  →  {grand_total:,}**"
        return {"type":"multi_source_count","count":grand_total,
                "per_source":all_counts,"grand_total":grand_total,
                "formatted_answer":formatted,"confidence":0.99}

    # ─── ANALYTICS ────────────────────────────────────────────
    async def _analytics_query(self, sources, q, session_id=None):
        import time as _aqt
        _aq0 = _aqt.time()
        logger.debug("[AQ1] _analytics_query start q=%r", q[:40])
        ql = q.lower()
        if self._is_dual_group_query(q, sources):
            return await self._dual_group_count(sources, q)
        op  = detect_operation(ql)
        logger.debug("[AQ2] op=%s t=%.3fs", op, _aqt.time()-_aq0)

        # ══ ROLE-BASED SOURCE FILTERING ══════════════════════════════════════
        # "total salary of employees" → only HR sources
        # "total balance of clients"  → only banking sources
        # Applied before every scan — wrong sources never touched.
        role_filtered_sources = _filter_sources_by_role(sources, ql)

        if op == "count":
            return await self._count_query(role_filtered_sources, q, session_id)

        # U-5: Embed query ONCE — reused for all schema_cache ranking calls below
        # Zero cost if semantic not available (returns None, falls back to lexical)
        q_emb = embed_query(ql)
        if q_emb is not None:
            logger.debug(f"Query embedded for semantic ranking: {ql[:60]!r}")

        # ── Multi-source value-filtered aggregation (e.g. "total credit amount") ──
        # When "credit" matches as a DATA VALUE (type=CREDIT, TransactionType=Credit)
        # across multiple files, auto-aggregate sum/avg/max/min WITHOUT disambiguation
        # if there is exactly ONE financially-relevant numeric column per source.
        # This is the plug-and-play cross-file aggregation the user expects.
        value_matches = _scan_sources_for_value_matches(role_filtered_sources, ql)
        if value_matches and op in ("sum","average","max","min","count"):
            q_words = set(re.sub(r"[^a-z0-9 ]"," ", ql.lower()).split()) - _COL_RELEVANCE_STOP
            _OP_WORDS_MS = {
                "average","avg","mean","total","sum","count","maximum","minimum",
                "max","min","highest","lowest","how","many","what","is","the",
                "give","me","show","find","get","of","for","a","an",
            }
            concept_toks = [w for w in re.sub(r"[^a-z0-9 ]"," ", ql.lower()).split()
                            if w not in _OP_WORDS_MS and len(w) > 1]

            agg_results = []
            seen_sources = set()  # track which sources already covered by value-filter path

            # PATH A: value-filter matches (existing logic)
            for src, val_filters in value_matches:
                df = src["dataframe"]
                num_relevant = [c for c in df.columns
                                if pd.api.types.is_numeric_dtype(df[c])
                                and _col_is_relevant_to_query(c, q_words, ql, 0.65) > 0]
                if not num_relevant:
                    continue
                # Pick the best numeric column for this source
                best_nc = max(num_relevant,
                              key=lambda c: _col_is_relevant_to_query(c, q_words, ql, 0.65))
                try:
                    res = engine.execute(df, {"operation":op,"column":best_nc,
                                             "filters":val_filters})
                    val = res.get("value",0)
                    cnt = res.get("count",0)
                    agg_results.append({"source":src["name"],"column":best_nc,
                                        "value":val,"count":cnt,
                                        "filters":val_filters,"formatted":fmt_num(val)})
                    seen_sources.add(src["name"])
                except Exception as e:
                    logger.warning(f"Value-agg failed {src['name']}: {e}")

            # PATH B: column-name match sources — sources NOT covered by value-filter
            # e.g. a file with column "CreditAmount" directly, no categorical column needed
            if concept_toks:
                for src in sources:
                    if src["name"] in seen_sources:
                        continue
                    if _is_reference_source(src):
                        continue
                    df = src["dataframe"]
                    # Find columns whose name contains any concept token
                    col_name_matches = [
                        c for c in df.columns
                        if pd.api.types.is_numeric_dtype(df[c])
                        and any(tok in _col_words(c) for tok in concept_toks)
                    ]
                    if not col_name_matches:
                        # Try semantic fallback
                        if SEM_OK and semantic:
                            concept_phrase = " ".join(concept_toks)
                            col_name_matches = [
                                c for c in df.columns
                                if pd.api.types.is_numeric_dtype(df[c])
                                and semantic.similarity(concept_phrase, c) > 0.45
                            ]
                    if not col_name_matches:
                        continue
                    # Pick the best one
                    # AFTER (fixed — includes ALL matching columns from same source):
                    # Sort by relevance score descending
                    col_name_matches.sort(key=lambda c: (
                        sum(1 for t in concept_toks if t in _col_words(c)),
                        semantic.similarity(" ".join(concept_toks), c) if SEM_OK and semantic else 0.0
                    ), reverse=True)

                    for matched_col in col_name_matches:
                        try:
                            res = engine.execute(df, {"operation": op, "column": matched_col, "filters": []})
                            val = res.get("value", 0)
                            cnt = res.get("count", 0)
                            if cnt == 0:
                                continue
                            agg_results.append({
                                "source": src["name"], "column": matched_col,
                                "value": val, "count": cnt,
                                "filters": [], "formatted": fmt_num(val)
                            })
                            logger.info(f"Multi-source column-name match: {src['name']}:{matched_col}")
                        except Exception as e:
                            logger.warning(f"Column-name agg failed {src['name']}:{matched_col}: {e}")
                    seen_sources.add(src["name"])  # mark source as covered after processing all its columns

            if len(agg_results) > 1:
                # Multi-source aggregation — combine across files
                try:
                    if op == "sum":
                        grand = sum(float(r["value"]) for r in agg_results)
                    elif op == "count":
                        grand = sum(int(r["count"]) for r in agg_results)
                    elif op == "max":
                        grand = max(float(r["value"]) for r in agg_results)
                    elif op == "min":
                        grand = min(float(r["value"]) for r in agg_results)
                    else:  # average — weighted
                        total_val = sum(float(r["value"]) * r["count"] for r in agg_results)
                        total_cnt = sum(r["count"] for r in agg_results)
                        grand = total_val / total_cnt if total_cnt else 0
                except Exception:
                    grand = None

                lines = [
                    f"• **{r['source']}** ({r['column']}"
                    + (f" where {_fdesc(r['filters'])}" if r.get("filters") else "")
                    + f"): **{r['formatted']}**"
                    for r in agg_results
                ]
                return {"type":"multi_source","operation":op,"results":agg_results,
                        "grand_total":grand,
                        "formatted_answer":"\n".join(lines) + (
                            f"\n\n**Combined {op}: {fmt_num(grand)}**" if grand is not None else ""),
                        "message":f"Aggregated across {len(agg_results)} sources.",
                        "confidence":0.93}
            elif len(agg_results) == 1:
                r = agg_results[0]
                fd = f" where {_fdesc(r['filters'])}" if r.get("filters") else ""
                col_hint = f" *(column: {r['column']})*" if r.get("column") else ""
                sep50 = "─" * 50
                # Always show source breakdown even for single source
                formatted = (
                    f"**1. {r['source']}**{col_hint}{fd}  →  **{r['formatted']}**"
                    f"\n{sep50}"
                    f"\n**Total {op} (all sources)  →  {r['formatted']}**"
                )
                return {"type":"analytics","value":r["value"],"count":r["count"],
                        "formatted_answer": formatted,
                        "description":f"{op} of {r['column']}{fd}",
                        "column_used":r["column"],"source_used":r["source"],"confidence":0.93}

        src = pick_source(role_filtered_sources, ql, session_id)
        df = src["dataframe"]
        src_name = src["name"]
        # U-2: pass source_name for schema_cache Phase 1 value lookup
        # Data-driven guard: only run the expensive embedding scan if at least one
        # query token lexically appears in a categorical column's actual values.
        # This is O(tokens × columns × top_values) string check — microseconds.
        # If nothing matches lexically, semantic embeddings won't find anything either.
        STOP = {"a","an","the","is","are","of","for","in","on","what","how",
                "much","many","total","sum","give","me","show","find","get",
                "all","and","or","with","where","that","this","which","by"}
        _q_tokens = {w.strip("?.,") for w in ql.split() if len(w.strip("?.,")) > 2
                    and w.strip("?.,").lower() not in STOP}

        _needs_filter_scan = False
        if _q_tokens:
            for _col in df.columns:
                if pd.api.types.is_numeric_dtype(df[_col]):
                    continue
                _uniq = df[_col].dropna().astype(str).str.lower().unique()
                if len(_uniq) > 500:
                    continue
                for _tok in _q_tokens:
                    if any(_tok in _v or _v in _tok for _v in _uniq):
                        _needs_filter_scan = True
                        break
                if _needs_filter_scan:
                    break

        logger.debug("[AQ3] calling find_categorical_filters t=%.3fs", _aqt.time()-_aq0)
        if _needs_filter_scan:
            cat_filters = await find_categorical_filters(ql, df, session_id, original_query=q, source_name=src_name)
        else:
            cat_filters = []
            logger.debug("[AQ3] no lexical overlap with categorical values — skipping embedding scan")
        logger.debug("[AQ4] find_categorical_filters done t=%.3fs", _aqt.time()-_aq0)
        num_filters = extract_numeric_filters(ql, df)

        def _grounded(f):
            return f.get("matched_term","").lower() in ql or str(f.get("value","")).lower() in ql

        cat_filters = [f for f in cat_filters if _grounded(f)]
        all_filters = cat_filters + num_filters

        # NOTE: _find_similar_sources bypass REMOVED.
        # All sources are now handled by _aggregate_all_sources at end of this method,
        # so we continue building target/filters then hand off to UMA.
        exclude  = [f["column"] for f in all_filters]
        concept  = self._extract_concept(ql)
        saved_col = None
        if session_id and PREFS_OK and preference_service and concept:
            saved_col = preference_service.get_column_choice(session_id, concept, op)
        if saved_col and saved_col in df.columns:
            # U-3: validate even saved preferences against constraint engine
            is_valid, reason = (True, "") if not SCHEMA_CACHE_OK or not _schema_cache \
                else _schema_cache.validate_aggregation(src_name, saved_col, op)
            target = saved_col if is_valid else None
            if not is_valid:
                logger.info(f"Saved col [{saved_col}] failed constraint: {reason}")
        else:
            target = None

        # U-7: Skip filters the system has already proven fail on this query
        if PREFS_OK and preference_service and all_filters:
            safe_filters = []
            for f in all_filters:
                if preference_service.is_known_bad_filter(
                    ql, f.get("column",""), str(f.get("value",""))
                ):
                    logger.info(f"U-7: Skipping known-bad filter "
                                f"{f.get('column')}={f.get('value')} for [{ql[:50]}]")
                else:
                    safe_filters.append(f)
            all_filters = safe_filters

        if not target:
            # U-5: pass q_emb for semantic+lexical column ranking
            target = detect_target_column(
                ql, df, op, exclude_cols=exclude,
                source_name=src_name, query_embedding=q_emb
            )
            # U-5 + U-6 + U-8: find ambiguous cols with semantic + learning boosts
            ambig  = self._find_ambiguous_columns(
                ql, df, op, exclude, target,
                source_name=src_name, query_embedding=q_emb
            )
            extra  = await self._find_relevant_extra_columns(role_filtered_sources, src, ql, op, exclude)

            # ── U3: Contextual Aggregation Scoring ───────────────────────────
            # Build scored column candidates from ambig list (with base scores)
            if ambig:
                # Re-score ambig columns with base scores for U3
                ambig_scored = []
                if SCHEMA_CACHE_OK and _schema_cache and src_name and _schema_cache.has_source(src_name):
                    q_words = set(re.sub(r"[^a-z0-9 ]", " ", ql.lower()).split()) - _COL_RELEVANCE_STOP
                    ranked_map = {
                        col: sc for col, sc in _schema_cache.rank_columns_for_query(
                            src_name, list(q_words), roles=["measure"],
                            query_embedding=q_emb,
                        )
                    }
                    for col in ambig:
                        sc = ranked_map.get(col, 0.0)
                        if sc == 0.0:
                            sc = _col_is_relevant_to_query(col, q_words, ql, sem_threshold=0.70)
                        ambig_scored.append((col, max(sc, 0.30)))
                else:
                    q_words = set(re.sub(r"[^a-z0-9 ]", " ", ql.lower()).split()) - _COL_RELEVANCE_STOP
                    for col in ambig:
                        sc = _col_is_relevant_to_query(col, q_words, ql, sem_threshold=0.70)
                        ambig_scored.append((col, max(sc, 0.30)))
            else:
                ambig_scored = [(target, 0.50)] if target else []

            # U3: Run contextual scorer only if there is genuine ambiguity
            if len(ambig) >= 2 or extra:
                ranked_interps = self._contextual_aggregation_score(
                    ql, df, op,
                    col_name_candidates=ambig_scored,
                    value_filter_extras=extra,
                    source_name=src_name,
                    query_embedding=q_emb,
                )

                if ranked_interps and ranked_interps[0].get("auto_resolved"):
                    # U3 found a clear winner — execute directly
                    winner = ranked_interps[0]
                    logger.info(
                        f"[U3] Auto-resolved → {winner['interp_type']}:{winner['column']} "
                        f"score={winner['score']:.3f}"
                    )
                    target = winner["column"]
                    # Always swap df/src when winner is from a different source
                    # (previously only happened inside the pre_filter block — was a bug).
                    if winner["source"] and winner["source"] != (src_name or ""):
                        df = winner["df"]
                        src_name = winner["source"]
                        logger.info(f"[U3] Switched source to {src_name}")
                    # If winner has a pre_filter, inject it into filters
                    if winner.get("pre_filter"):
                        pf = winner["pre_filter"]
                        pf_col = next(
                            (c for c in df.columns if c.lower() == pf["column"].lower()),
                            None
                        )
                        if pf_col:
                            all_filters.insert(0, {**pf, "column": pf_col})
                    # Skip to constraint check + execute
                elif ranked_interps:
                    # U3 says it's genuinely ambiguous → show ranked disambiguation
                    return self._build_u3_disambiguation(
                        q, op, ranked_interps, src, session_id=session_id
                    )
                # else: ranked_interps is empty — no contextual match found.
                # Fall through with whatever target detect_target_column found (may be None).
                # The engine handles target=None gracefully (returns count).
            # U-3: Final constraint check before execution
            if target and SCHEMA_CACHE_OK and _schema_cache:
                is_valid, reason = _schema_cache.validate_aggregation(src_name, target, op)
                if not is_valid:
                    logger.warning(f"Constraint violation [{target}]: {reason}")
                    measure_cols = _schema_cache.get_measure_columns(src_name)
                    valid_alts   = [c for c in measure_cols if c not in exclude and c != target]
                    if valid_alts:
                        q_toks  = list(set(re.sub(r"[^a-z0-9 ]"," ",ql.lower()).split()) - _COL_RELEVANCE_STOP)
                        # U-5: use q_emb in constraint-engine fallback ranking too
                        ranked  = _schema_cache.rank_columns_for_query(
                            src_name, q_toks, roles=["measure"], query_embedding=q_emb
                        )
                        target  = next((c for c, _ in ranked if c in valid_alts), valid_alts[0])
                        logger.info(f"Constraint engine redirected to [{target}]")

        # ── Last-resort: if target is still None, scan ALL sources for any
        # numeric column whose name overlaps the query concept words.
        # This handles queries like "total revenue generated" where no single
        # source column name exactly matches "revenue" but the data has e.g.
        # "TransactionAmount", "SalesAmount", or "Salary".
        if not target:
            q_words = set(re.sub(r"[^a-z0-9 ]", " ", ql.lower()).split()) - _COL_RELEVANCE_STOP
            best_col, best_src_df, best_src_name, best_sc = None, df, src_name, 0.0
            for candidate_src in sources:
                if _is_reference_source(candidate_src):
                    continue
                c_df = candidate_src["dataframe"]
                num_candidates = [c for c in c_df.columns if pd.api.types.is_numeric_dtype(c_df[c])]
                for col in num_candidates:
                    sc = _col_is_relevant_to_query(col, q_words, ql, sem_threshold=0.50)
                    if sc > best_sc:
                        best_sc = sc
                        best_col = col
                        best_src_df = c_df
                        best_src_name = candidate_src["name"]
            if best_col:
                target = best_col
                df = best_src_df
                src_name = best_src_name
                logger.info(f"[last-resort] Found target={target!r} in {src_name!r} sc={best_sc:.2f}")


        # Fix 4b: If op=sum/average and target still None, pick best financial column
        # Rather than returning 0, find any numeric column that looks money-related
        if not target and op in ("sum", "average", "max", "min"):
            _FINANCIAL_SIGNALS = {"amount","balance","salary","revenue","income","payment",
                                   "credit","debit","transaction","value","cost","price",
                                   "earning","profit","fee","charge","fund","capital"}
            for candidate_src in sources:
                if _is_reference_source(candidate_src):
                    continue
                c_df = candidate_src["dataframe"]
                for col in c_df.columns:
                    if not pd.api.types.is_numeric_dtype(c_df[col]):
                        continue
                    col_w = set(re.sub(r"[_\- ]"," ", col.lower()).split())
                    if col_w & _FINANCIAL_SIGNALS:
                        target = col
                        df = c_df
                        src_name = candidate_src["name"]
                        logger.info(f"[financial-fallback] {op!r} using {target!r}")
                        break
                if target:
                    break
        # ── UNIVERSAL MULTI-SOURCE AGGREGATION ───────────────────────────────
        # Always scan ALL sources for this operation + column hint + filters
        # Shows per-source breakdown + grand total
        uma_result = await self._aggregate_all_sources(
            role_filtered_sources, ql, op,
            filters=all_filters,
            target_col_hint=target,
            session_id=session_id,
        )
        if uma_result:
            # U-8: increment column weight for all contributing sources
            if PREFS_OK and preference_service:
                for r in uma_result.get("per_source", []):
                    if r.get("column"):
                        try:
                            preference_service.increment_column_weight(r["source"], r["column"])
                        except Exception:
                            pass
            return uma_result

        # Fallback: single-source execution (uma found nothing)
        res    = engine.execute(df, {"operation": op, "column": target, "filters": all_filters})
        val    = res.get("value")
        cnt = res.get("count", 0)
        is_grp = res.get("type") == "grouped"
        fmt    = ("\n".join(f"  {k}: {fmt_num(v)}" for k, v in list(val.items())[:15])
                  if is_grp and isinstance(val, dict) else fmt_num(val))
        fd = f" where {_fdesc(all_filters)}" if all_filters else ""

        # U-7: Record zero-result queries
        if cnt == 0 and all_filters and PREFS_OK and preference_service:
            for f in all_filters:
                try:
                    preference_service.record_failed_query(
                        session_id or "global", ql, source_name=src_name,
                        filter_col=f.get("column"), filter_val=str(f.get("value","")),
                    )
                except Exception:
                    pass

        return {"type":"analytics","value":val,"count":cnt,"formatted_answer":fmt,
                "description":f"{op} of {target or 'records'}{fd}","filter_applied":fd,
                "rows_used":cnt,"is_grouped":is_grp,"column_used":target,
                "source_used":src["name"],"confidence":0.93}

    def _extract_concept(self, ql):
        STOP = {"total","sum","average","avg","max","min","count","how","many",
                "the","of","in","for","a","an","is","are","what","show","give"}
        words = [w for w in ql.lower().split() if w not in STOP and len(w) > 2]
        return words[-1] if words else ""

    def _remap_filters(self, df, original_filters):
        remapped   = []
        cols_lower = {c.lower(): c for c in df.columns}
        for f in original_filters:
            fc = f["column"].lower()
            if fc in cols_lower:
                remapped.append({**f,"column":cols_lower[fc]})
            else:
                analog = next((cols_lower[c] for c in cols_lower if fc in c or c in fc), None)
                if analog:
                    remapped.append({**f,"column":analog})
        return remapped

    def _find_similar_sources(self, sources, primary_src, filters):
        """
        FIX 2: Include any source that can apply the given filters, not just
        structurally similar sources. Old logic required >50% column overlap
        AND same domain — banking_data vs employee_data only share ~9% of
        column names so employee_data was always excluded.

        New logic: a source qualifies if the filter VALUE actually exists in
        a matching column in that source.
        """
        primary_name = primary_src["name"]
        similar = [primary_src]   # always include primary

        if not filters:
            return similar

        _COL_SYNONYMS = {
            "sex":    ["sex", "gender"],
            "gender": ["gender", "sex"],
            "age":    ["age", "years"],
            "status": ["status", "employment", "empstatus"],
        }
        _GENDER_SYNONYMS = {
            "male":   {"male", "m"},
            "female": {"female", "f"},
        }

        for src in sources:
            if src["name"] == primary_name:
                continue
            if _is_reference_source(src):
                continue

            src_df   = src["dataframe"]
            src_cols_lower = {c.lower(): c for c in src_df.columns}
            can_apply_all = True

            for f in filters:
                fc_lower = f["column"].lower()
                fv       = str(f.get("value", "")).strip().lower()
                op       = f.get("operator", "equals")

                # Find matching column
                actual_col = None
                if fc_lower in src_cols_lower:
                    actual_col = src_cols_lower[fc_lower]
                else:
                    for syn in _COL_SYNONYMS.get(fc_lower, []):
                        if syn in src_cols_lower:
                            actual_col = src_cols_lower[syn]
                            break
                    if not actual_col:
                        for c_lower, c_real in src_cols_lower.items():
                            if fc_lower in c_lower or c_lower in fc_lower:
                                actual_col = c_real
                                break

                if not actual_col:
                    can_apply_all = False
                    break

                # For equality filters, verify value exists
                if op == "equals" and fv:
                    col_vals = src_df[actual_col].astype(str).str.strip().str.lower().unique()
                    syns = _GENDER_SYNONYMS.get(fv, {fv})
                    syns.add(fv)
                    found = any(
                        v in syns or any(v.startswith(s) or s.startswith(v) for s in syns)
                        for v in col_vals
                    )
                    if not found:
                        can_apply_all = False
                        break

            if can_apply_all:
                similar.append(src)
                logger.info(f"[FSS] '{src['name']}' qualifies for cross-source count")

        return similar


    def _smart_remap_filters(self, df: pd.DataFrame, original_filters: list) -> list:
        """
        FIX 3 (new method): Remap filters to a target dataframe with synonym support.
        Unlike _remap_filters (exact/substring column name only), this also:
          - Handles sex↔gender column name synonyms
          - Finds the actual matching value in the target column (Male/male/MALE)
          - Returns partial results (doesn't require ALL filters to remap)
        """
        remapped = []
        cols_lower = {c.lower(): c for c in df.columns}
        _COL_SYNONYMS = {
            "sex":    ["sex", "gender"], "gender": ["gender", "sex"],
            "age":    ["age", "years"],  "status": ["status", "employment"],
        }
        _GENDER_SYN = {"male": {"male","m"}, "female": {"female","f"}}

        for f in original_filters:
            fc_lower = f["column"].lower()
            op       = f.get("operator", "equals")
            fv       = f.get("value")
            fv_lower = str(fv).strip().lower() if fv is not None else ""

            actual_col = None
            if fc_lower in cols_lower:
                actual_col = cols_lower[fc_lower]
            else:
                for syn in _COL_SYNONYMS.get(fc_lower, []):
                    if syn in cols_lower:
                        actual_col = cols_lower[syn]
                        break
                if not actual_col:
                    for c_l, c_r in cols_lower.items():
                        if fc_lower in c_l or c_l in fc_lower:
                            actual_col = c_r
                            break

            if not actual_col:
                continue

            if op == "equals" and fv_lower:
                col_vals = df[actual_col].astype(str).str.strip().unique()
                actual_val = None
                for v in col_vals:
                    if v.lower() == fv_lower:
                        actual_val = v
                        break
                if not actual_val:
                    syns = _GENDER_SYN.get(fv_lower, {fv_lower})
                    for v in col_vals:
                        if v.lower() in syns:
                            actual_val = v
                            break
                if not actual_val:
                    for v in col_vals:
                        if v.lower().startswith(fv_lower) or fv_lower.startswith(v.lower()):
                            actual_val = v
                            break
                if not actual_val:
                    continue
                remapped.append({**f, "column": actual_col, "value": actual_val})
            else:
                remapped.append({**f, "column": actual_col})

        return remapped

    async def _multi_source_results(self, sources, q, op, filters, session_id):
        ql = q.lower()
        results = []
        for src in sources:
            df = src["dataframe"]
            meta = src.get("metadata",{}) or {}
            src_filters = self._remap_filters(df, filters)
            target = None if op=="count" else detect_target_column(
                         ql, df, op, exclude_cols=[f["column"] for f in src_filters])
            try:
                res = engine.execute(df,{"operation":op,"column":target,"filters":src_filters})
                val = res.get("value",0)
                cnt = res.get("count",0)
                label = src["name"]
                if meta.get("tag_year"):
                    label += f" ({meta['tag_year']})"
                if meta.get("tag_scope"):
                    label += f" — {meta['tag_scope']}"
                results.append({"source":src["name"],"label":label,"value":val,
                                 "count":val if op=="count" else cnt,
                                 "formatted":fmt_num(val),"rows":len(df),"tags":meta,"column":target})
            except Exception as e:
                logger.warning(f"Multi-source failed {src['name']}: {e}")
        if not results:
            return {"type":"error","response":"Could not execute query on any source"}
        grand_total = None
        if op in ("count","sum") and len(results) > 1:
            try:
                grand_total = sum(float(r["value"]) for r in results)
            except Exception:
                pass
        return {"type":"multi_source","operation":op,"query":q,"results":results,
                "grand_total":grand_total,"message":f"Found data across {len(results)} sources.",
                "confidence":0.92}

    # ─── UPGRADE 3: Contextual Aggregation Scoring ────────────────────────────
    def _contextual_aggregation_score(
        self,
        ql: str,
        df: pd.DataFrame,
        op: str,
        col_name_candidates: list,     # [(col, base_score)] from schema_cache / lexical
        value_filter_extras: list,     # list of extra-source dicts from _find_relevant_extra_columns
        source_name: str = None,
        query_embedding=None,
    ) -> list:
        """
        Upgrade 3 — Contextual Aggregation Scoring
        ============================================
        Scores TWO competing interpretations of an aggregation query and picks best.

        Interpretation A — Column-name match
            "total credit amount" → SUM(CreditAmount)
            Score = col_name_sim * (1 + direct_coverage_bonus)

            col_name_sim: how well the column name embeds near the query concept
            direct_coverage_bonus: +0.10 if >5% of rows are non-null in this col

        Interpretation B — Value-filter aggregation
            "total credit amount" → SUM(TransactionAmount) WHERE TransactionType='Credit'
            Score = 0.45*filter_term_sim + 0.35*agg_col_sim + 0.20*data_density

            filter_term_sim  : semantic similarity of filter value to query term
                               (e.g. "Credit" vs "credit")
            agg_col_sim      : semantic similarity of aggregation column to concept
                               remainder of query after removing filter term
                               (e.g. "amount" vs "TransactionAmount")
            data_density     : fraction of rows passing the filter (0-1, clipped at 0.9)
                               — ensures we prefer filters that match real data

        Decision logic:
            If best_A_score > best_B_score + 0.20  → auto-resolve as column-match
            If best_B_score > best_A_score + 0.20  → auto-resolve as value-filter
            Otherwise                               → show ranked disambiguation

        Returns:
            list of ranked interpretation dicts:
            [
              {
                "interp_type": "column_match" | "value_filter",
                "column": str,
                "source": str,
                "df": DataFrame,
                "pre_filter": None | {column, operator, value, confidence},
                "score": float,
                "label": str,
                "description": str,
                "preview": str,      # e.g. "1,234.56"
                "auto_resolved": bool,
              },
              ...
            ]
            If len==1 and auto_resolved=True → caller should execute directly.
        """
        concept_words = self._extract_concept_words(ql)  # content words only
        interpretations = []

        # ── A: Score column-name match candidates ─────────────────────────────
        for col, base_sc in col_name_candidates:
            # Semantic sim of column to full query concept
            col_sim = base_sc  # already computed by _find_ambiguous_columns caller

            # Direct-coverage bonus: prefer columns with lots of non-null values
            try:
                non_null_frac = df[col].dropna().shape[0] / max(len(df), 1)
                coverage_bonus = 0.10 if non_null_frac > 0.05 else 0.0
            except Exception:
                coverage_bonus = 0.0

            # No pre-filter needed → slight simplicity bonus
            simplicity_bonus = 0.05

            final_score = col_sim + coverage_bonus + simplicity_bonus

            try:
                cd = pd.to_numeric(df[col], errors="coerce").dropna()
                if op == "average":
                    preview = f"{cd.mean():,.2f}" if len(cd) else "N/A"
                elif op == "sum":
                    preview = f"{cd.sum():,.2f}" if len(cd) else "N/A"
                elif op == "max":
                    preview = f"{cd.max():,.2f}" if len(cd) else "N/A"
                elif op == "min":
                    preview = f"{cd.min():,.2f}" if len(cd) else "N/A"
                else:
                    preview = f"~{cd.mean():,.2f}" if len(cd) else "N/A"
            except Exception:
                preview = "N/A"

            interpretations.append({
                "interp_type": "column_match",
                "column": col,
                "source": source_name or "",
                "df": df,
                "pre_filter": None,
                "score": round(final_score, 4),
                "label": col,
                "description": f"Direct column — **{col}** (sample: {preview})",
                "preview": preview,
                "auto_resolved": False,
            })

        # ── B: Score value-filter aggregation candidates ───────────────────────
        for es in value_filter_extras:
            pf = es.get("pre_filter")
            if not pf:
                # No filter → treat as a plain column-match extra from another source
                col_sim = es.get("score", 0.3)
                try:
                    ec_df = es["df"]
                    ec = pd.to_numeric(ec_df[es["column"]], errors="coerce").dropna()
                    if op == "average":
                        ep = f"{ec.mean():,.2f}" if len(ec) else "N/A"
                    elif op == "sum":
                        ep = f"{ec.sum():,.2f}" if len(ec) else "N/A"
                    elif op == "max":
                        ep = f"{ec.max():,.2f}" if len(ec) else "N/A"
                    elif op == "min":
                        ep = f"{ec.min():,.2f}" if len(ec) else "N/A"
                    else:
                        ep = f"~{ec.mean():,.2f}" if len(ec) else "N/A"
                except Exception:
                    ep = es.get("preview", "N/A")
                interpretations.append({
                    "interp_type": "column_match",
                    "column": es["column"],
                    "source": es["source_name"],
                    "df": es["df"],
                    "pre_filter": None,
                    "score": round(col_sim, 4),
                    "label": es["column"],
                    "description": f"From **{es['source_name']}** — sample: {ep}",
                    "preview": ep,
                    "auto_resolved": False,
                })
                continue

            # Value-filter aggregation scoring
            filter_val   = str(pf.get("value", "")).strip()
            filter_col   = pf.get("column", "")
            agg_col      = es["column"]
            src_nm       = es["source_name"]
            ec_df        = es["df"]

            # filter_term_sim: how well does filter value match any query word?
            filter_term_sim = 0.0
            for qw in concept_words:
                try:
                    sim = semantic.similarity(qw, filter_val) if SEM_OK and semantic else 0.0
                except Exception:
                    sim = 0.0
                # Also exact/substring match
                if qw.lower() == filter_val.lower():
                    sim = max(sim, 1.0)
                elif qw.lower() in filter_val.lower() or filter_val.lower() in qw.lower():
                    sim = max(sim, 0.85)
                filter_term_sim = max(filter_term_sim, sim)

            # agg_col_sim: how well does agg column match the concept remainder?
            # Remove the matched filter term from query, match rest to column
            remaining_words = [w for w in concept_words
                               if w.lower() not in filter_val.lower()
                               and filter_val.lower() not in w.lower()]
            if remaining_words:
                remainder_query = " ".join(remaining_words)
                try:
                    agg_col_sim = semantic.similarity(remainder_query, agg_col) if SEM_OK and semantic else 0.3
                except Exception:
                    agg_col_sim = 0.3
                # Lexical boost
                for rw in remaining_words:
                    if rw.lower() in agg_col.lower():
                        agg_col_sim = min(agg_col_sim + 0.25, 1.0)
                        break
            else:
                agg_col_sim = 0.5  # No remainder — column is the whole concept

            # data_density: fraction of rows that match the filter
            try:
                mask = ec_df[filter_col].astype(str).str.strip().str.lower() == filter_val.lower()
                data_density = min(mask.sum() / max(len(ec_df), 1), 0.9)
            except Exception:
                data_density = 0.0

            # Zero-density means filter matches no data → skip
            if data_density == 0.0:
                continue

            # Combined value-filter score
            vf_score = (0.45 * filter_term_sim
                        + 0.35 * agg_col_sim
                        + 0.20 * data_density)

            # Compute preview
            try:
                mask = ec_df[filter_col].astype(str).str.strip().str.lower() == filter_val.lower()
                nums = pd.to_numeric(ec_df.loc[mask, agg_col], errors="coerce").dropna()
                rows = int(mask.sum())
                if op == "sum":
                    ep = f"{nums.sum():,.2f}" if len(nums) else "N/A"
                elif op == "average":
                    ep = f"{nums.mean():,.2f}" if len(nums) else "N/A"
                elif op == "max":
                    ep = f"{nums.max():,.2f}" if len(nums) else "N/A"
                elif op == "min":
                    ep = f"{nums.min():,.2f}" if len(nums) else "N/A"
                else:
                    ep = es.get("preview", "N/A")
            except Exception:
                ep = es.get("preview", "N/A")
                rows = es.get("row_count", 0)

            label = f"{agg_col} where {filter_col}={filter_val}"
            interpretations.append({
                "interp_type": "value_filter",
                "column": agg_col,
                "source": src_nm,
                "df": ec_df,
                "pre_filter": pf,
                "score": round(vf_score, 4),
                "label": label,
                "description": (
                    f"From **{src_nm}** — {filter_col}=**{filter_val}** "
                    f"({rows:,} rows) — sample: {ep}"
                ),
                "preview": ep,
                "auto_resolved": False,
            })

        if not interpretations:
            return []

        # ── Decision logic ────────────────────────────────────────────────────
        # Sort by score descending
        interpretations.sort(key=lambda x: x["score"], reverse=True)

        # Deduplicate: same column + same pre_filter from same source
        seen = set()
        deduped = []
        for interp in interpretations:
            key = (interp["column"], interp["source"],
                   str(interp.get("pre_filter")))
            if key not in seen:
                seen.add(key)
                deduped.append(interp)
        interpretations = deduped

        top_score = interpretations[0]["score"]

        if len(interpretations) == 1:
            interpretations[0]["auto_resolved"] = True
            logger.info(
                f"[U3] Auto-resolved (only 1 interpretation): "
                f"{interpretations[0]['column']} score={top_score:.3f}"
            )
            return interpretations

        gap = top_score - interpretations[1]["score"]

        if gap > 0.20:
            # Clear winner — auto-resolve without showing disambiguation
            interpretations[0]["auto_resolved"] = True
            logger.info(
                f"[U3] Auto-resolved (gap={gap:.3f}): "
                f"{interpretations[0]['interp_type']}:{interpretations[0]['column']} "
                f"score={top_score:.3f} vs "
                f"{interpretations[1]['interp_type']}:{interpretations[1]['column']} "
                f"score={interpretations[1]['score']:.3f}"
            )
            return interpretations[:1]  # Return only winner

        logger.info(
            f"[U3] Ambiguous (gap={gap:.3f}) — "
            f"top={interpretations[0]['column']}({interpretations[0]['interp_type']}) "
            f"vs {interpretations[1]['column']}({interpretations[1]['interp_type']})"
        )
        return interpretations[:5]  # Return top-5 for disambiguation widget

    def _extract_concept_words(self, ql: str) -> list:
        """Extract meaningful concept words from a query (no stopwords, no op words)."""
        STOP = {
            "total", "sum", "average", "avg", "max", "min", "count",
            "how", "many", "the", "of", "in", "for", "a", "an", "is",
            "are", "what", "show", "give", "find", "get", "me", "all",
            "by", "with", "from", "where", "each", "per", "and", "or",
        }
        return [
            w for w in re.sub(r"[^a-z0-9 ]", " ", ql.lower()).split()
            if w not in STOP and len(w) > 1
        ]

    def _find_ambiguous_columns(self, ql, df, op, exclude, primary_target,
                                 source_name: str = None,
                                 query_embedding=None) -> list:
        """
        Find columns that are genuinely ambiguous for this query.

        v15 UPGRADE (U-5 + U-6 + U-8):
          1. Constraint Engine: only MEASURE columns qualify (U-3, carried from v14)
          2. Semantic+lexical combined ranking via schema_cache (U-5)
          3. Disambiguation boost from past user choices (U-6)
          4. Global column weight from cross-session usage (U-8)

        Combined score per column:
          base   = semantic+lexical score from schema_cache
          boost  = disambiguation_boost (0–0.4, how often user chose this col)
          weight = global_column_weight (0–0.3, how often col produces results)
          final  = base + boost + weight

        Columns that users reliably pick bubble up → auto-resolution without
        disambiguation after enough history.
        """
        if op == "count":
            return []

        # U-3: Only measure columns — never identifiers
        if SCHEMA_CACHE_OK and _schema_cache and source_name and _schema_cache.has_source(source_name):
            id_cols      = set(_schema_cache.get_id_columns(source_name))
            measure_cols = set(_schema_cache.get_measure_columns(source_name))
            num_cols = [
                c for c in df.columns
                if pd.api.types.is_numeric_dtype(df[c])
                and c not in exclude
                and c not in id_cols
                and c in measure_cols
            ]
            if not num_cols:
                num_cols = [c for c in df.columns
                            if pd.api.types.is_numeric_dtype(df[c])
                            and c not in exclude and c not in id_cols]
        else:
            num_cols = [c for c in df.columns
                        if pd.api.types.is_numeric_dtype(df[c]) and c not in exclude]

        if len(num_cols) <= 1:
            return []

        q_words = set(re.sub(r"[^a-z0-9 ]", " ", ql.lower()).split()) - _COL_RELEVANCE_STOP
        q_words = {w for w in q_words if len(w) > 1}
        concept = self._extract_concept(ql)   # for disambiguation boost lookup

        scores: Dict[str, float] = {}

        # U-5: Get schema_cache ranking (semantic+lexical combined)
        if SCHEMA_CACHE_OK and _schema_cache and source_name and _schema_cache.has_source(source_name):
            ranked = _schema_cache.rank_columns_for_query(
                source_name, list(q_words), roles=["measure"],
                query_embedding=query_embedding,
            )
            ranked_map = {col: score for col, score in ranked}
            for col in num_cols:
                sc = ranked_map.get(col, 0.0)
                if sc == 0.0:
                    sc = _col_is_relevant_to_query(col, q_words, ql, sem_threshold=0.70)
                if sc > 0:
                    scores[col] = sc
        else:
            for col in num_cols:
                rel = _col_is_relevant_to_query(col, q_words, ql, sem_threshold=0.70)
                if rel > 0:
                    scores[col] = rel

        if not scores:
            return []

        # U-6 + U-8: Apply learning boosts on top of base scores
        final_scores: Dict[str, float] = {}
        for col, base_sc in scores.items():
            # Disambiguation boost: how often has user picked this col for this query?
            dis_boost = 0.0
            if PREFS_OK and preference_service and concept:
                try:
                    dis_boost = preference_service.get_disambiguation_boost(concept, col, op)
                except Exception:
                    pass

            # Global column weight: how often does this col produce results overall?
            weight_boost = 0.0
            if PREFS_OK and preference_service and source_name:
                try:
                    weight_boost = preference_service.get_global_column_weight(source_name, col)
                except Exception:
                    pass

            final_scores[col] = base_sc + dis_boost + weight_boost

        top = sorted(final_scores.items(), key=lambda x: x[1], reverse=True)
        if len(top) < 2 or top[0][1] < 0.2:
            return []

        # Only show as ambiguous if top candidates are genuinely close
        # A large gap means one column clearly won → auto-resolve
        top_score = top[0][1]
        gap_to_second = top_score - top[1][1]
        if gap_to_second > 0.4:
            # Clear winner — return just the winner as a single-item list
            # → query_service will auto-resolve without disambiguation widget
            logger.info(f"Clear winner [{top[0][0]}] gap={gap_to_second:.3f} — auto-resolving")
            return [top[0][0]]

        return [col for col, sc in top if sc >= top_score - 0.3 and sc > 0.1][:5]

    async def _find_relevant_extra_columns(self, sources, primary_src, ql, op, exclude_cols):
        """
        RC-2 + RC-5 FIX: Only include extra source columns that are LEXICALLY
        or DOMAIN relevant to the query. Uses _COL_RELEVANCE_STOP (keeps 'amount'
        etc.) so TransactionAmount correctly shows for 'total credit amount'.
        Excludes CustomerAge, TransactionDuration, LoginAttempts, reference.
        Value-filtered scan always runs for cross-file discovery.
        """
        if op == "count":
            return []
        excl    = set(exclude_cols)
        # Use lighter stop set — keeps domain terms like "amount", "balance", "credit"
        q_words = set(re.sub(r"[^a-z0-9 ]"," ", ql.lower()).split()) - _COL_RELEVANCE_STOP

        def _col_score(col):
            return _col_is_relevant_to_query(col, q_words, ql, sem_threshold=0.65)

        primary_df   = primary_src["dataframe"]
        primary_num  = [c for c in primary_df.columns
                        if pd.api.types.is_numeric_dtype(primary_df[c]) and c not in excl]
        primary_best = max((_col_score(c) for c in primary_num), default=0.0)

        extras    = []
        seen_keys = set()

        # Column-name scan from other sources (only if primary doesn't have a clear winner)
        if primary_best < 0.5:
            for src in sources:
                if src["name"] == primary_src["name"] or _is_reference_source(src):
                    continue
                for col in src["dataframe"].columns:
                    if not pd.api.types.is_numeric_dtype(src["dataframe"][col]):
                        continue
                    if col in excl:
                        continue
                    score = _col_score(col)
                    if score >= 0.2:  # lower threshold — domain gate handles false positives
                        key = f"{src['name']}::{col}"
                        if key not in seen_keys:
                            extras.append({"source_name":src["name"],"column":col,
                                           "df":src["dataframe"],"score":score,"pre_filter":None})
                            seen_keys.add(key)

        # Value-filtered scan — always runs for cross-file value discovery
        # (e.g. type=CREDIT in file1, TransactionType=Credit in file2)
        value_matches = _scan_sources_for_value_matches(sources, ql)
        for src, val_filters in value_matches:
            df      = src["dataframe"]
            num_cols = [c for c in df.columns
                        if pd.api.types.is_numeric_dtype(df[c]) and c not in excl]
            for vf in val_filters:
                pf_col = vf["column"]
                pf_val = str(vf["value"]).strip().lower()
                for nc in num_cols:
                    # Gate: must be a relevant financial column (not CustomerAge etc.)
                    if _col_score(nc) <= 0:
                        continue  # skip CustomerAge, TransactionDuration, LoginAttempts, reference
                    key = f"{src['name']}::{nc}::{pf_col}::{pf_val}"
                    if key in seen_keys:
                        continue
                    seen_keys.add(key)
                    try:
                        mask = df[pf_col].astype(str).str.strip().str.lower() == pf_val
                        rows = int(mask.sum())
                        if rows == 0:
                            continue
                        nums = pd.to_numeric(df.loc[mask, nc], errors="coerce").dropna()
                        if len(nums) == 0:
                            continue
                        if op == "sum":
                            preview = f"{nums.sum():,.2f}"
                        elif op == "average":
                            preview = f"{nums.mean():,.2f}"
                        elif op == "max":
                            preview = f"{nums.max():,.2f}"
                        elif op == "min":
                            preview = f"{nums.min():,.2f}"
                        else:
                            preview = f"{rows:,} rows"
                    except Exception:
                        continue
                    extras.append({"source_name":src["name"],"column":nc,"df":df,"score":0.80,
                                   "pre_filter":{"column":pf_col,"operator":"equals",
                                                 "value":vf["value"],"confidence":0.92,
                                                 "matched_term":vf.get("matched_term","")},
                                   "preview":preview,"row_count":rows})
        return extras[:10]

    def _build_u3_disambiguation(
        self,
        q: str,
        op: str,
        ranked_interps: list,
        primary_src: dict,
        session_id: str = None,
    ) -> dict:
        """
        Upgrade 3 — Build a ranked disambiguation widget from contextual scores.

        Unlike the old _build_column_disambiguation which just listed columns,
        this widget:
          1. Shows interpretation TYPE (column-match vs value-filter) clearly
          2. Ranks options by U3 combined score (shown as confidence bars)
          3. Shows exactly what computation will happen (e.g. SUM where Type=Credit)
          4. Records shown options for U-6 learning
        """
        options = []
        for interp in ranked_interps:
            pf = interp.get("pre_filter")
            (
                f" · {pf['column']}={pf['value']}"
                if pf else ""
            )
            interp_tag = (
                "📊 Value-filtered" if interp["interp_type"] == "value_filter"
                else "📋 Direct column"
            )
            options.append({
                "column": interp["column"],
                "source": interp["source"],
                "preview": interp["preview"],
                "label": interp["label"],
                "description": f"{interp_tag} — {interp['description']}",
                "pre_filter": pf,
                "u3_score": interp["score"],
                "interp_type": interp["interp_type"],
            })

        # U-6: Record shown options for learning
        if PREFS_OK and preference_service and session_id:
            try:
                concept   = self._extract_concept(q.lower())
                all_shown = [o["column"] for o in options]
                preference_service.record_disambiguation_shown(
                    session_id, concept, op, all_shown,
                    primary_src["name"]
                )
            except Exception as le:
                logger.debug(f"[U3] Failed to record disambiguation shown: {le}")

        best_score = ranked_interps[0]["score"] if ranked_interps else 0
        return {
            "type": "disambiguation_required",
            "message": (
                f"Multiple ways to compute '{op}' — pick the one you meant:"
            ),
            "query": q,
            "operation": op,
            "source_name": primary_src["name"],
            "options": options,
            "instruction": "Click the interpretation you want:",
            "confidence": round(best_score, 2),
            "upgrade": "U3",  # tag so frontend can render U3-style widget
        }

    def _build_column_disambiguation(self, q, op, ambig_cols, df, src,
                                      extra_sources=None, session_id=None):
        """Build disambiguation response. Phase 2: records columns shown for learning."""
        options = []
        for col in (c for c in ambig_cols if c):
            try:
                cd = pd.to_numeric(df[col], errors="coerce").dropna()
                if op == "average":
                    preview = f"{cd.mean():,.2f}"
                elif op == "sum":
                    preview = f"{cd.sum():,.2f}"
                elif op == "max":
                    preview = f"{cd.max():,.2f}"
                elif op == "min":
                    preview = f"{cd.min():,.2f}"
                else:
                    preview = f"~{cd.mean():,.2f}"
            except Exception:
                preview = "N/A"
            type_hint = ""
            for tc in df.columns:
                if tc.lower().replace("_","") in {"type","transactiontype","mode","category"}:
                    uniq = [str(u) for u in df[tc].dropna().unique() if str(u).lower() not in ("nan","none","")]
                    if 2<=len(uniq)<=8:
                        type_hint = f" (types: {', '.join(uniq[:4])})"
                    break
            options.append({"column":col,"source":src["name"],"preview":preview,
                             "label":col,"description":f"From **{src['name']}**{type_hint} — Sample: {preview}",
                             "pre_filter":None})

        for es in (extra_sources or []):
            pf = es.get("pre_filter")
            try:
                ec_df = es["df"]
                if pf:
                    mask = ec_df[pf["column"]].astype(str).str.strip().str.lower() == str(pf["value"]).lower()
                    ec   = pd.to_numeric(ec_df.loc[mask, es["column"]], errors="coerce").dropna()
                else:
                    ec = pd.to_numeric(ec_df[es["column"]], errors="coerce").dropna()
                if op == "sum":
                    ep = f"{ec.sum():,.2f}" if len(ec) else "0"
                elif op == "average":
                    ep = f"{ec.mean():,.2f}" if len(ec) else "0"
                elif op == "max":
                    ep = f"{ec.max():,.2f}" if len(ec) else "0"
                elif op == "min":
                    ep = f"{ec.min():,.2f}" if len(ec) else "0"
                else:
                    ep = f"~{ec.mean():,.2f}" if len(ec) else "0"
            except Exception:
                ep = es.get("preview","N/A")
            rows = es.get("row_count",0)
            filter_note = (f" · {pf['column']}={pf['value']} ({rows:,} rows)" if pf else "")
            options.append({"column":es["column"],"source":es["source_name"],"preview":ep,
                             "label":es["column"]+filter_note,
                             "description":f"From **{es['source_name']}**{filter_note} — Sample: {ep}",
                             "pre_filter":pf})

        # U-6: Record every column shown in disambiguation for learning
        if PREFS_OK and preference_service and session_id:
            try:
                concept       = self._extract_concept(q.lower())
                all_shown     = [o["column"] for o in options]
                preference_service.record_disambiguation_shown(
                    session_id, concept, op, all_shown, src["name"]
                )
            except Exception as le:
                logger.debug(f"Failed to record disambiguation shown: {le}")

        return {"type":"disambiguation_required",
                "message":f"Multiple columns match. Which one for '{op}'?",
                "query":q,"operation":op,"source_name":src["name"],
                "options":options,"instruction":"Click the column you meant:","confidence":0.55}

    # ─── RETRIEVAL ────────────────────────────────────────────
    async def _retrieval(self, sources, q):
        ql  = q.lower()
        src = pick_source(sources, ql)
        df = src["dataframe"]
        cat_filters = await find_categorical_filters(ql, df, original_query=q)
        num_filters = extract_numeric_filters(ql, df)
        working = df.copy()
        for f in cat_filters + num_filters:
            col = next((c for c in working.columns if c.lower()==f["column"].lower()), f["column"])
            working = engine._ap(working, col, f["operator"], f["value"])
        _TEMPORAL_WORDS = {"latest", "recent", "last", "newest", "new", "most recent"}
        if any(w in ql.split() for w in _TEMPORAL_WORDS):
            _date_col = None
            for col in working.columns:
                if pd.api.types.is_datetime64_any_dtype(working[col]):
                    _date_col = col
                    break
            if _date_col is None:
                import re as _re
                _date_hint = _re.compile(r"(date|time|stamp|created|transact)", _re.IGNORECASE)
                for col in working.columns:
                    if _date_hint.search(col):
                        try:
                            working[col] = pd.to_datetime(working[col], errors="coerce")
                            if working[col].notna().sum() > 0:
                                _date_col = col
                                break
                        except Exception:
                            continue
            if _date_col:
                working = working.sort_values(_date_col, ascending=False, na_position="last")
        total = len(working)
        recs  = [clean_rec(r) for r in working.head(50).to_dict("records")]
        return {"type":"retrieval","records":clean_for_json(recs),
                "count":min(total,50),"total_found":total,"confidence":0.9}

    def _source_info(self, sources):
        lines = []
        for s in sources:
            sch  = s.get("schema_understanding",{})
            cols = list(s["dataframe"].columns)[:12]
            lines.append(f"**{s['name']}** · {s.get('row_count',len(s['dataframe'])):,} rows "
                         f"· Domain: {sch.get('domain','general')} · Columns: {', '.join(cols)}")
        return {"type":"general",
                "response":"**Loaded sources:**\n\n" + "\n\n".join(lines) + "\n\n**Try asking:**\n"
                           "- *'how many male clients above 40'*\n"
                           "- *'who is Wayne Foster'* or *'TX000008 details'*\n"
                           "- *'total credit amount'* or *'average balance'*",
                "confidence":1.0}

    async def _profitability_check(self, sources: list, q: str) -> dict:
        """
        Handle profitability/loss questions like "is the bank in profit?",
        "are we profitable?", "are we in loss?".

        Scans all numeric columns across all sources, classifies them as
        revenue-like or expense-like by column name, computes totals,
        compares, and returns a clear yes/no verdict with the numbers.

        Falls back to _general_qa if no relevant numeric columns are found.
        """
        _REVENUE_SIGNALS = {
            "revenue", "income", "sales", "credit", "earning", "receipt",
            "amount", "proceeds", "inflow", "receipt", "turnover", "gain",
            "profit", "surplus", "transaction", "payment",
        }
        _EXPENSE_SIGNALS = {
            "expense", "cost", "expenditure", "debit", "outflow", "loss",
            "spending", "spend", "charge", "fee", "tax", "penalty",
        }
        # Columns that are ambiguous — skip them
        _SKIP_SIGNALS = {"id", "age", "count", "number", "no", "num", "year", "month"}

        revenue_total  = 0.0
        expense_total  = 0.0
        revenue_lines  = []
        expense_lines  = []

        for src in sources:
            if _is_reference_source(src):
                continue
            df = src["dataframe"]
            for col in df.columns:
                if not pd.api.types.is_numeric_dtype(df[col]):
                    continue
                col_w = set(re.sub(r"[_\-\s]", " ", col.lower()).split())
                # Skip ID/count columns
                if col_w & _SKIP_SIGNALS:
                    continue
                try:
                    val = float(pd.to_numeric(df[col], errors="coerce").sum())
                except Exception:
                    continue
                if val == 0:
                    continue
                is_revenue = bool(col_w & _REVENUE_SIGNALS)
                is_expense = bool(col_w & _EXPENSE_SIGNALS)
                # Only count column if it's clearly one or the other, not both
                if is_revenue and not is_expense:
                    revenue_total += val
                    revenue_lines.append(
                        f"   ↳ **{src['name']}** ({col}):  {fmt_num(val)}"
                    )
                elif is_expense and not is_revenue:
                    expense_total += val
                    expense_lines.append(
                        f"   ↳ **{src['name']}** ({col}):  {fmt_num(val)}"
                    )

        if revenue_total == 0 and expense_total == 0:
            # No revenue/expense columns found — let LLM answer
            return await self._general_qa(q)

        net = revenue_total - expense_total
        in_profit = net >= 0
        sep = "─" * 50

        verdict = (
            "✅ **Yes — the bank is in profit.**"
            if in_profit else
            "❌ **No — the bank is currently at a loss.**"
        )

        lines = [verdict, ""]
        if revenue_lines:
            lines.append(f"**Revenue / Income  →  {fmt_num(revenue_total)}**")
            lines.extend(revenue_lines)
        if expense_lines:
            lines.append(f"\n**Expenses / Costs  →  {fmt_num(expense_total)}**")
            lines.extend(expense_lines)
        lines.append(f"\n{sep}")
        sign = "+" if net >= 0 else ""
        lines.append(f"**Net Position  →  {sign}{fmt_num(net)}**")

        return {
            "type":             "profitability",
            "in_profit":        in_profit,
            "revenue":          revenue_total,
            "expenses":         expense_total,
            "net":              net,
            "formatted_answer": "\n".join(lines),
            "confidence":       0.87,
        }

    async def _general_qa(self, q):
        # ── Instant answers for greetings — no LLM needed ───────────────────
        _GREETING_RE = re.compile(
            r'^(hi|hello|hey|good\s+(morning|afternoon|evening|day)|howdy|'
            r'greetings|what\'?s\s+up|how\s+are\s+you|how\'?s\s+it\s+going|'
            r'thanks?|thank\s+you|bye|goodbye|see\s+you|ok|okay|great|cool|'
            r'got\s+it|i\s+see|understood|noted)[\s!.?]*$',
            re.IGNORECASE
        )
        if _GREETING_RE.match(q.strip()):
            ql = q.strip().lower()
            if any(w in ql for w in ["hello","hi","hey","howdy","greetings"]):
                return {"type":"general","response":"Hello! How can I help you with your data today?","confidence":1.0}
            if any(w in ql for w in ["thank","thanks"]):
                return {"type":"general","response":"You're welcome! Let me know if you need anything else.","confidence":1.0}
            if any(w in ql for w in ["bye","goodbye","see you"]):
                return {"type":"general","response":"Goodbye! Feel free to come back anytime.","confidence":1.0}
            if any(w in ql for w in ["how are","how's it"]):
                return {"type":"general","response":"I'm ready to help you analyze your data! What would you like to know?","confidence":1.0}
            return {"type":"general","response":"Got it! What can I help you with?","confidence":1.0}

        # Handle pure math expressions
        from app.utils.safe_math import safe_eval_math
        math_result = safe_eval_math(q.strip())
        if math_result is not None:
            return {"type": "general", "response": f"= {math_result}", "confidence": 1.0}

        prompt = (
            f'Answer the following question clearly and concisely in under 150 words.\n'
            f'Question: "{q}"\n'
            f'If it is a how-to, give brief step-by-step instructions.\n'
            f'If it is a definition, define it simply.\n'
            f'If it is a calculation, solve it.\n'
            f'Do not mention databases, data, or records.'
        )
        try:
            from app.config import settings as _cfg
            resp = await llm_service.generate(prompt, max_tokens=300, timeout=getattr(_cfg, 'LLM_TIMEOUT', 120))
            if resp and resp.strip():
                return {"type": "general", "response": resp.strip(), "confidence": 0.85}
            # Only reaches here if LLM returned None (genuine timeout/empty)
            logger.warning(f"_general_qa: LLM returned None for q={q!r}")
            return {
                "type": "error",
                "response": "The AI model timed out. Try switching to a lighter model using the model selector in Settings.",
                "confidence": 0.0,
            }
        except Exception as e:
            logger.error(f"General QA LLM call failed: {e}")
            return {"type": "error", "response": f"LLM error: {str(e)[:200]}", "confidence": 0.0}

        # Graceful fallback
        q_lower = q.lower().strip()
        if re.match(r'^how\s+to\s+', q_lower):
            topic = re.sub(r'^how\s+to\s+', '', q_lower).strip('?').strip()
            fallback = (
                f"To **{topic}**, you'd generally follow a few standard steps — "
                f"but I wasn't able to reach my knowledge service right now. "
                f"Try rephrasing or check back shortly."
            )
        elif re.match(r'^what\s+is\s+', q_lower):
            topic = re.sub(r'^what\s+is\s+(a\s+|an\s+|the\s+)?', '', q_lower).strip('?').strip()
            fallback = (
                f"**{topic.capitalize()}** is a general knowledge question — "
                f"my knowledge service is temporarily unavailable. Please try again shortly."
            )
        else:
            fallback = "My knowledge service is temporarily unavailable — please try again shortly."

        return {"type": "general", "response": fallback, "confidence": 0.4}

    async def _llm_query(self, q, sources):
        ql  = q.lower()
        src = pick_source(sources, ql)
        df = src["dataframe"]
        sch = src.get("schema_understanding",{})
        cols = list(df.columns)
        sv = {}
        for col in cols[:12]:
            try:
                sv[col] = df[col].astype(str).dropna().unique()[:4].tolist()
            except Exception:
                pass
        prompt = (f'Query: "{q}"\nDomain: {sch.get("domain","unknown")}\nColumns: {cols}\n'
                  f'Sample values: {json.dumps(sv)}\nRows: {len(df)}\n\nReturn ONLY JSON:\n'
                  '{"operation":"sum|average|count|max|min","column":"col or null",'
                  '"filters":[{"column":"col","operator":"equals|greater_than|less_than","value":"val"}],'
                  '"group_column":"col or null"}')
        try:
            resp = await llm_service.generate(prompt, max_tokens=300, timeout=120)
            # resp is None on timeout/error.  Do NOT fall through to _general_qa —
            # that fires a second LLM call and was the root cause of the 399 s hang.
            if not resp:
                logger.warning("_llm_query: LLM returned None — skipping _general_qa cascade")
                return {
                    "type": "general",
                    "response": (
                        "The AI model is under heavy load and couldn't process your query in time. "
                        "Please try again in a moment."
                    ),
                    "confidence": 0.3,
                }
            plan = json.loads(self._sj(resp))
            if "filter_column" in plan and "filters" not in plan:
                fc=plan.get("filter_column")
                fo=plan.get("filter_operator")
                fv=plan.get("filter_value")
                plan["filters"] = [{"column":fc,"operator":fo,"value":fv}] if fc and fo and fv else []
            res    = engine.execute(df, plan)
            val    = res.get("value")
            cnt = res.get("count",0)
            is_grp = res.get("type")=="grouped"
            fmt    = ("\n".join(f"  {k}: {fmt_num(v)}" for k,v in list(val.items())[:10])
                      if is_grp and isinstance(val,dict) else fmt_num(val))
            return {"type":"analytics","value":val,"formatted_answer":fmt,
                    "rows_used":cnt,"confidence":0.82}
        except Exception as e:
            logger.error(f"LLM query: {e}")
            return {
                "type": "general",
                "response": "I couldn't parse the result. Try rephrasing, e.g. 'total sales' or 'average age'.",
                "confidence": 0.3,
            }

    # ─── DATA LOADING ─────────────────────────────────────────
    async def load_data_sources(self, source_ids=None):
        global _schema_cache_bootstrapped
        _t_start = time.time()
        logger.debug("[LDS1] load_data_sources called bootstrapped=%s", _schema_cache_bootstrapped)

        # U-1: Load schema_cache from DB on first call (startup bootstrap)
        if SCHEMA_CACHE_OK and _schema_cache and not _schema_cache_bootstrapped:
            logger.debug("[LDS2] schema_cache.load_from_db starting...")
            try:
                n = _schema_cache.load_from_db()
                logger.debug("[LDS3] schema_cache.load_from_db done n=%d t=%.3fs", n, time.time()-_t_start)
            except Exception as sce:
                logger.error("[LDS3-ERR] schema_cache.load_from_db FAILED: %s", sce)
            _schema_cache_bootstrapped = True

        _t2 = time.time()
        db = SessionLocal()
        loaded = []
        try:
            qr = db.query(DataSource).filter(DataSource.is_active)
            if source_ids:
                qr = qr.filter(DataSource.id.in_(source_ids))
            for source in qr.all():
                try:
                    _ts = time.time()
                    df = None
                    meta = source.meta_data or {}
                    if source.file_path and os.path.exists(source.file_path):
                        df = self._lf(source.file_path, source.source_type)
                    logger.debug("[LDS4] _lf(%s) t=%.3fs df=%s", source.name, time.time()-_ts, 'ok' if df is not None else 'None')
                    if df is None:
                        pp = meta.get("parquet_path")
                        if pp and os.path.exists(pp):
                            df = pd.read_parquet(pp)
                    if df is None:
                        cname = "source_" + re.sub(r'[^a-z0-9_]','_', source.name.lower())
                        recs  = vector_service.get_all_records(cname)
                        if recs:
                            df = pd.DataFrame(recs)
                            df = df.drop(columns=[c for c in df.columns if c.startswith("_")], errors="ignore")
                    if df is None or len(df)==0:
                        continue
                    fp_key = source.file_path
                    cached_entry = _df_file_cache.get(fp_key)
                    if cached_entry is not None:
                        df = cached_entry["df"].copy() if cached_entry.get("clean_df") is None else cached_entry["clean_df"].copy()
                    else:
                        _tc = time.time()
                        df = clean_dataframe(df)
                        logger.debug("[LDS5] clean_dataframe(%s) t=%.3fs", source.name, time.time()-_tc)
                        if fp_key:
                            if len(_df_file_cache) >= _DF_CACHE_MAX:
                                _df_file_cache.pop(next(iter(_df_file_cache)))
                            _df_file_cache[fp_key] = {"clean_df": df}
                    loaded.append({"id":source.id,"name":source.name,"dataframe":df,
                                   "schema_understanding":source.schema_info or {},
                                   "metadata":meta,"row_count":len(df)})
                except Exception as e:
                    logger.error("[LDS-ERR] Load %r: %s", source.name, e)
        finally:
            db.close()
        logger.debug("[LDS6] done sources=%d t=%.3fs", len(loaded), time.time()-_t_start)
        return loaded
    def _lf(self, fp, ft):
        if not fp or not os.path.exists(fp):
            return None

        # ── Parquet sidecar cache (shared across all 8 uvicorn workers) ───────
        # On first load: read the original file → save .parquet next to it.
        # On subsequent loads (any worker): read the parquet (50-100x faster).
        # Cache is invalidated when the source file's mtime changes.
        parquet_path = fp + ".cache.parquet"
        mtime_path   = fp + ".cache.mtime"
        try:
            src_mtime = str(os.path.getmtime(fp))
            # Check if valid cache exists
            if os.path.exists(parquet_path) and os.path.exists(mtime_path):
                cached_mtime = open(mtime_path).read().strip()
                if cached_mtime == src_mtime:
                    df = pd.read_parquet(parquet_path)
                    if len(_df_file_cache) >= _DF_CACHE_MAX:
                        _df_file_cache.pop(next(iter(_df_file_cache)))
                    _df_file_cache[fp] = {"mtime": src_mtime, "df": df}
                    logger.debug("[cache-hit] %s loaded from parquet in %d rows", os.path.basename(fp), len(df))
                    return df
        except Exception as e:
            logger.debug("[cache-check-failed] %s: %s", fp, e)

        # Cache miss — read original file
        logger.debug("[cache-miss] reading %s (%s)...", os.path.basename(fp), ft)
        _t = time.time()
        try:
            df = None
            if ft == "csv":
                for enc in ("utf-8","latin-1","cp1252"):
                    try:
                        df = pd.read_csv(fp, encoding=enc)
                        break
                    except UnicodeDecodeError:
                        continue
            elif ft in ("xlsx","xls","xlsm"):
                df = pd.read_excel(fp, engine="openpyxl")
            elif ft == "json":
                with open(fp) as f:
                    d = json.load(f)
                df = pd.DataFrame(d if isinstance(d,list) else [d])
            elif ft == "xml":
                df = self._load_xml(fp)
            logger.debug("[file-read] %s took %.2fs rows=%d", os.path.basename(fp), time.time()-_t, len(df) if df is not None else 0)

            # Save parquet sidecar so next load (this or other worker) is instant
            if df is not None:
                try:
                    df_clean = clean_dataframe(df)
                    df_clean.to_parquet(parquet_path, index=False)
                    open(mtime_path, "w").write(str(os.path.getmtime(fp)))
                    if len(_df_file_cache) >= _DF_CACHE_MAX:
                        _df_file_cache.pop(next(iter(_df_file_cache)))
                    _df_file_cache[fp] = {"mtime": str(os.path.getmtime(fp)), "df": df_clean}
                    logger.debug("[cache-saved] %s parquet saved", os.path.basename(fp))
                    return df_clean  # return already-cleaned df
                except Exception as e:
                    logger.debug("[cache-save-failed] %s: %s", fp, e)
            return df
        except Exception as e:
            logger.error("[file-load-error] %s: %s", fp, e)
        return None

    def _load_xml(self, fp):
        import xml.etree.ElementTree as ET
        from collections import Counter
        tree = ET.parse(fp)
        root = tree.getroot()
        def elem_to_flat(el):
            d = {}
            for k,v in el.attrib.items():
                clean_k = k.lstrip("_")
                if v and v.strip():
                    d[clean_k] = v.strip()
            for child in el:
                tag = child.tag.split("}")[-1]
                text = (child.text or "").strip()
                if text and not list(child):
                    d[tag] = text
                elif list(child):
                    for nk,nv in elem_to_flat(child).items():
                        d[f"{tag}_{nk}"] = nv
            return d
        records = []
        tag_counts = Counter(child.tag for child in root)
        if tag_counts:
            row_tag = tag_counts.most_common(1)[0][0]
            if tag_counts[row_tag] > 1:
                for el in root.iter(row_tag):
                    r = elem_to_flat(el)
                    if r:
                        records.append(r)
            else:
                for child in root:
                    for grandchild in child:
                        r = elem_to_flat(grandchild)
                        if r:
                            records.append(r)
        if not records:
            for el in root.iter():
                r = elem_to_flat(el)
                if r and len(r) > 1:
                    records.append(r)
        return pd.DataFrame(records) if records else None

    def _sj(self, r):
        r = r.strip()
        for tok in ("```json","```"):
            if r.startswith(tok):
                r = r[len(tok):]
        if r.endswith("```"):
            r = r[:-3]
        return r.strip()

    async def get_sources(self, source_ids=None):
        db = SessionLocal()
        try:
            qr = db.query(DataSource).filter(DataSource.is_active)
            if source_ids:
                qr = qr.filter(DataSource.id.in_(source_ids))
            return [{"id":s.id,"name":s.name,"schema_info":s.schema_info or {},
                     "meta_data":s.meta_data or {}} for s in qr.all()]
        finally:
            db.close()

    async def load_source_data(self, sm):
        fp = sm.get("meta_data",{}).get("file_path") or sm.get("file_path")
        ft = sm.get("source_type","csv")
        if fp:
            return self._lf(fp, ft)
        pp = sm.get("meta_data",{}).get("parquet_path")
        if pp and os.path.exists(pp):
            return pd.read_parquet(pp)
        return None


query_service = QueryService()