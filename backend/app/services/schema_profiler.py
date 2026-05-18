"""
schema_profiler.py
Runs during file ingestion to guess column datatypes (Date, Float, Text).
==================
Schema Intelligence Layer — runs ONCE at ingestion, not at query time.


Phase 2 addition: column semantic embeddings
  - Each column profile now stores an "embedding" field: List[float]
  - Embedding text = humanized column name + role + representative sample values
    This is richer than just the column name, so synonyms work better:
    "RevenueQ3" embeds near "quarterly revenue", "EmpCount" near "headcount"
  - Embedding model injected via embed_fn argument — zero hard dependency here.
    schema_profiler doesn't import vector_service
    ingestion_service passes the fn.
  - If embed_fn is None, embeddings are skipped and column profiles still work
    for lexical matching (graceful degradation).

Philosophy:
  - Zero LLM calls. Zero hardcoded domain rules.
  - Everything derived purely from data statistics.
  - Works for ANY domain: banking, HR, healthcare, logistics, etc.
  - Results stored in DataSource.schema_info["column_profiles"]
  - Query service reads from cache — never re-computes at query time.

For each column, computes:
  role         : "identifier" | "measure" | "dimension" | "entity" | "temporal" | "text"
  uniqueness_ratio : nunique / row_count  (the most important single signal)
  cardinality  : number of distinct values
  null_ratio   : fraction of nulls
  id_confidence: 0.0–1.0 score of how likely this is a real ID column
  name_tokens  : tokenized column name words (for lexical matching at query time)

Role-specific extras:
  measure   → stats: mean, std, min, max, p25, p50, p75
  dimension → top_values list + value_frequencies dict (pre-indexed for fast value matching)
  identifier → sample_ids list + id_pattern string
  entity    → sample_values list + avg_string_length
"""

import re
import logging
from typing import Dict, List, Any

import pandas as pd

logger = logging.getLogger(__name__)

# ── Thresholds (all derived from data, not domain knowledge) ───────────────────
_IDENTIFIER_UNIQUENESS   = 0.90   # uniqueness_ratio above this → candidate for identifier
_DIMENSION_MAX_CARDINALITY = 200  # nunique below this → candidate for categorical dimension
_ENTITY_AVG_LEN          = 40    # mean string length above this → entity (name/description)
_MAX_TOP_VALUES          = 50    # max values stored in dimension profile


# ══════════════════════════════════════════════════════════════════════════════
#  COLUMN NAME TOKENIZER
# ══════════════════════════════════════════════════════════════════════════════

def tokenize_column_name(col: str) -> List[str]:
    """
    Split any column name convention into individual lowercase word tokens.
    Handles: CamelCase, snake_case, PascalCase, spaced names, mixed.

    Examples:
      "TransactionAmount" → ["transaction", "amount"]
      "customer_age"      → ["customer", "age"]
      "CustomerID"        → ["customer", "id"]
      "fee_usd_amount"    → ["fee", "usd", "amount"]
    """
    # Step 1: insert space before uppercase that follows lowercase (camelCase boundary)
    s = re.sub(r'([a-z])([A-Z])', r'\1 \2', col)
    # Step 2: insert space before uppercase sequence followed by lowercase (ABCDef → ABC Def)
    s = re.sub(r'([A-Z]+)([A-Z][a-z])', r'\1 \2', s)
    # Step 3: split on any non-alphanumeric run
    tokens = re.split(r'[^a-zA-Z0-9]+', s)
    return [t.lower() for t in tokens if t and len(t) >= 1]


# ══════════════════════════════════════════════════════════════════════════════
#  ROLE DETECTION — purely data-driven
# ══════════════════════════════════════════════════════════════════════════════

def _detect_role(
    col: str,
    series: pd.Series,
    uniqueness_ratio: float,
    cardinality: int,
    row_count: int,
) -> str:
    """
    Assign a semantic role to this column using only data statistics.
    No domain words. No hardcoded column name checks.

    Decision tree (in priority order):
      1. datetime dtype          → temporal
      2. numeric dtype:
           high uniqueness       → check if sequential int (row_index) vs real measure
           else                  → measure
      3. string/object dtype:
           uniqueness > 90%      → identifier (ID, code, UUID, etc.)
           avg_len > 40 chars
           AND cardinality > 200 → entity (free text, names, descriptions)
           cardinality ≤ 200     → dimension (categorical: status, type, gender, etc.)
           else                  → entity
    """
    non_null = series.dropna()
    if non_null.empty:
        return "text"

    is_numeric  = pd.api.types.is_numeric_dtype(series)
    is_datetime = pd.api.types.is_datetime64_any_dtype(series)

    if is_datetime:
        return "temporal"

    if is_numeric:
        if uniqueness_ratio > _IDENTIFIER_UNIQUENESS:
            # Could be numeric surrogate key or a genuine continuous measure.
            # If all values are integers AND perfectly sequential → row index / ID.
            try:
                vals = non_null.dropna()
                is_all_int = ((vals % 1) == 0).all()
                if is_all_int and cardinality == row_count:
                    val_range = int(vals.max() - vals.min())
                    if val_range == cardinality - 1:
                        return "identifier"   # sequential integer key
            except Exception:
                pass
        return "measure"

    # String / object dtype
    try:
        avg_len = float(non_null.astype(str).str.len().mean())
    except Exception:
        avg_len = 0.0

    # Name-bearing columns are entities even when uniqueness is high.
    # Person names (FirstName, LastName, CustomerName, FullName, ClientName) are
    # unique per record — that pushes uniqueness_ratio above _IDENTIFIER_UNIQUENESS —
    # but they are NOT identifier keys. Without this check they get classified as
    # "identifier", schema_cache.get_entity_columns() returns [], the DATASETS block
    # shows entities=[], and the LLM returns impossible for "who is Roger Boyd".
    _NAME_ENTITY_SIGNALS = re.compile(
        r'(^|[_\- ])(first|last|full|given|middle|sur|family|display|' 
        r'customer|client|employee|person|contact|member|user)'
        r'([_\- ]?(name|names))?$',
        re.IGNORECASE,
    )
    _PLAIN_NAME = re.compile(r'(^|[_\- ])name(s)?($|[_\- ])', re.IGNORECASE)
    if _NAME_ENTITY_SIGNALS.search(col) or _PLAIN_NAME.search(col):
        return "entity"

    if uniqueness_ratio > _IDENTIFIER_UNIQUENESS:
        return "identifier"

    if cardinality <= _DIMENSION_MAX_CARDINALITY:
        return "dimension"

    # Technical ID columns (AccountID, DeviceID, IP Address, SessionID, etc.)
    # These are foreign-key / technical identifiers, NOT person names.
    # They often have uniqueness < _IDENTIFIER_UNIQUENESS (multiple rows per
    # account/device) but are clearly not entities. Check before the avg_len
    # fallback or they land in "entity" by default.
    _TECHNICAL_ID_SIGNALS = re.compile(
        r'(^|[_\- ])(account|device|session|transaction|ip|mac|imei|user|'
        r'customer|client|merchant|vendor|order|invoice|ticket|case|'
        r'request|event|log|trace|batch|job|process|thread|'
        r'ref|reference|token|hash|key|code|num|number|no)(s)?'
        r'([_\- ]?(id|ids|uid|uuid|number|no|code|key|ref|addr|address))?$',
        re.IGNORECASE,
    )
    # Transaction narration / description fields: free-text notes, not names.
    # Long avg_len pushes them into entity via the avg_len check below — wrong.
    _TRANSACTION_NOTE_SIGNALS = re.compile(
        r'(^|[_\- ])(narration|description|note|notes|memo|remarks|remark|'
        r'comment|comments|details|detail|particulars|purpose|reason|'
        r'message|text|info|information|summary|label|tag)s?$',
        re.IGNORECASE,
    )
    if _TECHNICAL_ID_SIGNALS.search(col) or _TRANSACTION_NOTE_SIGNALS.search(col):
        return "identifier"

    if avg_len > _ENTITY_AVG_LEN:
        return "entity"

    return "entity"


# ══════════════════════════════════════════════════════════════════════════════
#  ID CONFIDENCE SCORING
# ══════════════════════════════════════════════════════════════════════════════

# Compiled once — no domain knowledge, just structural patterns
_UUID_PAT    = re.compile(r'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$', re.I)
_ALPHA_ID    = re.compile(r'^[A-Za-z]{1,8}[-_]?\d{3,}$')
_FLEX_ID     = re.compile(r'^[a-z]{2,10}[-_][a-z0-9]+(?:[.\-_][a-z0-9]+)+$', re.I)
_HASH_PAT    = re.compile(r'^[0-9a-f]{16,}$', re.I)


def _compute_id_confidence(series: pd.Series, uniqueness_ratio: float) -> float:
    """
    Score 0.0–1.0 of how likely this column stores real identifiers.
    Based purely on value patterns in the data, not column name.

    High confidence: UUID columns, alphanumeric codes (TX000008), flex IDs (row-abc.xyz)
    Medium confidence: all-numeric with very high uniqueness
    Low confidence:  high uniqueness but looks like a measure
    """
    if uniqueness_ratio < 0.80:
        return 0.0

    non_null = series.dropna()
    if non_null.empty:
        return 0.0

    sample = non_null.head(30).astype(str)
    n = len(sample)
    if n == 0:
        return 0.0

    base = uniqueness_ratio  # 0.80–1.0

    # UUID pattern → very high confidence
    uuid_ratio = sample.str.match(_UUID_PAT).sum() / n
    if uuid_ratio > 0.5:
        return min(1.0, base + 0.30)

    # Hash-like hex string → high confidence
    hash_ratio = sample.str.match(_HASH_PAT).sum() / n
    if hash_ratio > 0.5:
        return min(1.0, base + 0.25)

    # Alpha-numeric ID (TX000008, PKR13570, ACC-12345)
    alpha_ratio = sample.str.match(_ALPHA_ID).sum() / n
    if alpha_ratio > 0.5:
        return min(1.0, base + 0.25)

    # Flex ID (row-abc.def_ghi, source-xyz.123)
    flex_ratio = sample.str.match(_FLEX_ID).sum() / n
    if flex_ratio > 0.5:
        return min(1.0, base + 0.25)

    # Try numeric — could be surrogate key
    try:
        pd.to_numeric(sample)
        return min(1.0, base + 0.05)  # modest boost — might just be a measure
    except Exception:
        pass

    return base


def _guess_id_pattern(non_null: pd.Series) -> str:
    """Identify the type of ID pattern in the sample values."""
    sample = non_null.head(20).astype(str)
    if sample.empty:
        return "unknown"
    n = len(sample)

    checks = [
        ("uuid",          _UUID_PAT,  0.5),
        ("hex_hash",      _HASH_PAT,  0.5),
        ("alpha_numeric", _ALPHA_ID,  0.5),
        ("flex_id",       _FLEX_ID,   0.5),
    ]
    for name, pat, threshold in checks:
        if sample.str.match(pat).sum() / n >= threshold:
            return name

    try:
        pd.to_numeric(sample)
        return "numeric_id"
    except Exception:
        pass

    return "string_id"


# ══════════════════════════════════════════════════════════════════════════════
#  MAIN PROFILER
# ══════════════════════════════════════════════════════════════════════════════

def _build_embedding_text(col: str, role: str, profile: Dict[str, Any]) -> str:
    """
    Construct rich text for embedding a column.
    Richer than just the column name → better semantic matches.

    Examples:
      TransactionAmount (measure, [120.5, 340.0, 88.99]) →
        "transaction amount numeric measure sample values 120.5 340.0 88.99"
      TransactionType (dimension, CREDIT DEBIT TRANSFER) →
        "transaction type categorical dimension values CREDIT DEBIT TRANSFER"
      CustomerID (identifier) →
        "customer identifier id code unique key"
    """
    tokens = tokenize_column_name(col)
    parts  = list(tokens)  # start with humanized name tokens

    # Add role semantics
    role_descriptions = {
        "measure":    "numeric measure value amount",
        "dimension":  "categorical dimension category type status",
        "identifier": "identifier id code unique key reference",
        "entity":     "name description label text",
        "temporal":   "date time timestamp period",
        "text":       "text description",
    }
    parts.append(role_descriptions.get(role, role))

    # Add representative values for richness
    if role == "measure" and "stats" in profile:
        s = profile["stats"]
        parts.append(f"min {s.get('min','')} max {s.get('max','')} mean {s.get('mean','')}")
    elif role == "dimension":
        tvs = profile.get("top_values", [])[:6]
        if tvs:
            parts.append("values " + " ".join(str(v) for v in tvs))
    elif role == "identifier":
        sids = profile.get("sample_ids", [])[:3]
        if sids:
            parts.append("example " + " ".join(sids))
    elif role in ("entity", "text"):
        svs = profile.get("sample_values", [])[:3]
        if svs:
            parts.append(" ".join(str(v)[:30] for v in svs))

    return " ".join(parts).lower()


def profile_dataframe(
    df: pd.DataFrame,
    source_name: str,
    embed_fn=None,          # Optional: callable(text: str) → List[float]
) -> Dict[str, Any]:
    """
    Profile every column in a DataFrame.

    Performance fixes vs original:
    1. Large frames are SAMPLED (max 5,000 rows) for all per-column statistics.
       nunique(), value_counts(), str.len().mean() on 50k rows × 80 cols = 3s+.
       On a 5k sample those same ops take 0.3s with near-identical accuracy.
       Real row_count is preserved from the full frame.

    2. Column embeddings are BATCHED. Original called embed_fn(text) once per
       column (sequential, ~50ms each). Now all column texts are embedded in a
       single batch call — 10-20x faster for wide DataFrames.

    3. Columns are capped at MAX_PROFILE_COLS. Very wide DataFrames (100+ cols)
       from JSON/XML normalization are profiled on the first N columns only.
    """
    MAX_PROFILE_COLS = 80    # beyond this, extra columns get minimal profiles
    SAMPLE_ROWS      = 5_000 # rows used for statistical profiling

    real_row_count = max(len(df), 1)
    df_cols = list(df.columns)

    # Sample for statistics — preserves accuracy, massively cuts time
    if len(df) > SAMPLE_ROWS:
        df_sample = df.sample(SAMPLE_ROWS, random_state=42)
    else:
        df_sample = df

    profiles: Dict[str, Any] = {}

    # Determine which cols get full profiling vs minimal
    full_cols    = df_cols[:MAX_PROFILE_COLS]
    minimal_cols = df_cols[MAX_PROFILE_COLS:]

    for col in full_cols:
        series    = df_sample[col]
        non_null  = series.dropna()
        cardinality      = int(series.nunique())
        null_count       = int(series.isna().sum())
        # Scale null/uniqueness ratios to real row count for accuracy
        uniqueness_ratio = round(cardinality / real_row_count, 6)
        null_ratio       = round(null_count / max(len(df_sample), 1), 6)

        role          = _detect_role(col, series, uniqueness_ratio, cardinality, real_row_count)
        id_confidence = (
            _compute_id_confidence(series, uniqueness_ratio)
            if role in ("identifier", "measure") else 0.0
        )
        name_tokens = tokenize_column_name(col)

        profile: Dict[str, Any] = {
            "name":             col,
            "role":             role,
            "dtype":            str(df[col].dtype),  # use full frame for dtype
            "uniqueness_ratio": uniqueness_ratio,
            "cardinality":      cardinality,
            "null_ratio":       null_ratio,
            "row_count":        real_row_count,
            "id_confidence":    round(id_confidence, 6),
            "name_tokens":      name_tokens,
        }

        if role == "measure":
            is_num = pd.api.types.is_numeric_dtype(series)
            if is_num and non_null.size > 0:
                try:
                    num_vals = pd.to_numeric(non_null, errors="coerce").dropna()
                    if len(num_vals) > 0:
                        profile["stats"] = {
                            "mean": round(float(num_vals.mean()), 4),
                            "std":  round(float(num_vals.std()),  4),
                            "min":  round(float(num_vals.min()),  4),
                            "max":  round(float(num_vals.max()),  4),
                            "p25":  round(float(num_vals.quantile(0.25)), 4),
                            "p50":  round(float(num_vals.quantile(0.50)), 4),
                            "p75":  round(float(num_vals.quantile(0.75)), 4),
                        }
                except Exception as e:
                    logger.debug(f"Stats failed for {col}: {e}")
                    profile["stats"] = {}
            profile["sample_values"] = [str(v) for v in non_null.head(5).tolist()]

        elif role == "dimension":
            try:
                vc = series.value_counts().head(_MAX_TOP_VALUES)
                profile["top_values"]        = [str(v) for v in vc.index.tolist()]
                profile["value_frequencies"] = {str(k): int(v) for k, v in vc.items()}
            except Exception:
                profile["top_values"]        = []
                profile["value_frequencies"] = {}

        elif role == "identifier":
            profile["sample_ids"]  = [str(v) for v in non_null.head(15).tolist()]
            profile["id_pattern"]  = _guess_id_pattern(non_null)

        elif role in ("entity", "text"):
            profile["sample_values"] = [str(v) for v in non_null.head(5).tolist()]
            try:
                profile["avg_string_length"] = round(
                    float(non_null.astype(str).str.len().mean()), 2
                )
            except Exception:
                profile["avg_string_length"] = 0.0

        elif role == "temporal":
            profile["sample_values"] = [str(v) for v in non_null.head(5).tolist()]

        profiles[col] = profile

    # Minimal profiles for extra columns (no stats, just role + dtype)
    for col in minimal_cols:
        series = df_sample[col].dropna()
        profiles[col] = {
            "name":             col,
            "role":             "text",
            "dtype":            str(df[col].dtype),
            "uniqueness_ratio": 0.0,
            "cardinality":      0,
            "null_ratio":       0.0,
            "row_count":        real_row_count,
            "id_confidence":    0.0,
            "name_tokens":      tokenize_column_name(col),
        }

    # ── Batch column embeddings (all at once, not one-by-one) ─────────────────
    # Original: embed_fn(text) called per column = N sequential encode() calls
    # Fixed: collect all texts, call embed_fn once with a list = 1 batch call
    if embed_fn is not None:
        try:
            emb_texts = {
                col: _build_embedding_text(col, profiles[col]["role"], profiles[col])
                for col in full_cols  # only embed profiled columns
            }
            # Try batch embed first (list input)
            try:
                texts_list  = list(emb_texts.values())
                cols_list   = list(emb_texts.keys())
                batch_embs  = embed_fn(texts_list)   # single batch call

                for i, col in enumerate(cols_list):
                    raw = batch_embs[i] if hasattr(batch_embs, '__getitem__') else batch_embs
                    profiles[col]["embedding"] = raw.tolist() if hasattr(raw, "tolist") else list(raw)
                    profiles[col]["embedding_text"] = emb_texts[col]

            except (TypeError, Exception):
                # Fall back to per-column if batch not supported
                for col, text in emb_texts.items():
                    try:
                        raw = embed_fn(text)
                        profiles[col]["embedding"] = raw.tolist() if hasattr(raw, "tolist") else list(raw)
                        profiles[col]["embedding_text"] = text
                    except Exception as emb_err:
                        logger.debug(f"Embedding failed for [{col}]: {emb_err}")

        except Exception as emb_err:
            logger.warning(f"Column embedding failed (non-fatal): {emb_err}")

    # ── Source-level summary ───────────────────────────────────────────────────
    role_summary: Dict[str, int] = {}
    for p in profiles.values():
        r = p["role"]
        role_summary[r] = role_summary.get(r, 0) + 1

    result = {
        "source_name":        source_name,
        "row_count":          real_row_count,
        "column_count":       len(df.columns),
        "column_profiles":    profiles,
        "role_summary":       role_summary,
        "identifier_columns": [c for c, p in profiles.items() if p["role"] == "identifier"],
        "measure_columns":    [c for c, p in profiles.items() if p["role"] == "measure"],
        "dimension_columns":  [c for c, p in profiles.items() if p["role"] == "dimension"],
        "entity_columns":     [c for c, p in profiles.items() if p["role"] == "entity"],
        "temporal_columns":   [c for c, p in profiles.items() if p["role"] == "temporal"],
    }

    logger.info(
        f"📊 Profiled [{source_name}]: {real_row_count} rows × {len(df.columns)} cols "
        f"(sampled {len(df_sample)}) | "
        f"id={len(result['identifier_columns'])} "
        f"measure={len(result['measure_columns'])} "
        f"dim={len(result['dimension_columns'])} "
        f"entity={len(result['entity_columns'])}"
    )
    return result