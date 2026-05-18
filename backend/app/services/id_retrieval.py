"""
id_retrieval.py — ID pattern detection and validation
======================================================

Extracted from query_service.py (was lines ~244-386).

Answers: "Does this query contain an ID/UUID, and does it match
the ID format used by a given data source?"

Design: data-driven, not rule-based
  - ID patterns are *learned* from the data in each source's ID
    columns, not pre-specified as rules.
  - _learn_id_pattern() samples actual values and builds a regex
    that reflects the real format (PKR-prefix, UUID, numeric, etc.)
  - _val_matches_source_id_format() uses the learned pattern to
    reject cross-source ID collisions (a UUID query won't scan a
    PKR-ID dataset).
"""
import re
import logging
from collections import Counter
from typing import Optional, List

import pandas as pd

logger = logging.getLogger(__name__)

# ── Pre-compiled ID detection regexes ─────────────────────────────────────────

# Full UUID (e.g. 550e8400-e29b-41d4-a716-446655440000)
_UUID_RE = re.compile(
    r'\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b',
    re.IGNORECASE,
)

# Flexible prefix-ID: 2-8 alpha chars followed by digits (e.g. TX-000008, PKR81288)
_FLEX_ID_RE = re.compile(
    r'\b([A-Za-z]{2,8})[-_~]?(\d{3,})\b',
)

# Generic alphanumeric ID: 3+ chars with at least one letter AND one digit
_ALPHA_ID_RE = re.compile(
    r'\b([A-Za-z0-9]{3,})\b',
)

# Common abbreviations that look like IDs but aren't
_ID_FALSE_POSITIVES = {
    "JAN", "FEB", "MAR", "APR", "MAY", "JUN",
    "JUL", "AUG", "SEP", "OCT", "NOV", "DEC",
    "MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN",
    "CEO", "CFO", "COO", "CTO", "HR", "IT", "AI",
    "USD", "EUR", "GBP", "INR", "AUD",
}

# Column name words that indicate the column is an identifier
_ID_COLUMN_SIGNALS = {
    "id", "uuid", "uid", "number", "num", "no", "ref",
    "reference", "code", "key", "identifier", "serial",
}


def _get_id_columns(df: pd.DataFrame, source_name: Optional[str] = None) -> List[str]:
    """
    Return the list of columns in df that are likely to contain identifiers.

    Priority:
      1. Schema cache (pre-computed, fastest)
      2. Column name heuristic (contains an ID signal word)
      3. Data heuristic (high uniqueness + consistent alphanumeric format)
    """
    # Try schema cache first
    if source_name:
        try:
            from app.services.schema_cache import schema_cache as sc
            cached = sc.get_id_columns(source_name)
            if cached:
                return [c for c in cached if c in df.columns]
        except Exception:
            pass

    result: List[str] = []

    # Heuristic 1: column name contains an ID signal word
    for col in df.columns:
        words = set(re.sub(r"[_\-\s]", " ", col.lower()).split())
        if words & _ID_COLUMN_SIGNALS:
            result.append(col)
    if result:
        return result

    # Heuristic 2: data content — high uniqueness + consistent alphanumeric format
    for col in df.columns:
        s = df[col]
        if pd.api.types.is_numeric_dtype(s):
            continue
        non_null = s.dropna()
        if len(non_null) == 0:
            continue
        if non_null.nunique() / max(len(non_null), 1) < 0.85:
            continue
        sample = non_null.astype(str).head(20).tolist()
        if any(re.search(r'[A-Za-z]{1,8}[-_~]?[0-9A-Za-z]{2,}', v) for v in sample[:3]):
            result.append(col)

    return result


def _learn_id_pattern(id_col_values: pd.Series) -> Optional[re.Pattern]:
    """
    Learn the ID format used in a column by sampling its values.
    Returns a compiled regex that matches the format, or None.

    Examples:
      ["PKR81288", "PKR65833"] → r'^[A-Za-z]+\\d+$'
      ["TX-000008", "TX-000012"] → r'^[A-Za-z]+-\\d+$'
      ["00000000-...-UUID..."] → UUID pattern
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

    def _to_abstract(val: str) -> str:
        v = re.sub(r'\d+', r'\\d+', val)
        v = re.sub(r'[A-Za-z]+', r'[A-Za-z]+', v)
        return v

    abstracts = [_to_abstract(s) for s in samples]
    most_common, count = Counter(abstracts).most_common(1)[0]

    if count / len(samples) < 0.5:
        return None  # too varied — no reliable pattern

    try:
        return re.compile(r'^' + most_common + r'$', re.IGNORECASE)
    except re.error:
        return None


def val_matches_source_id_format(val: str, df: pd.DataFrame,
                                  source_name: Optional[str] = None) -> bool:
    """
    Return True if `val` could be an ID in this source.
    Returns True (safe) when no pattern can be determined.
    Prevents a UUID query from scanning a PKR-ID dataset.
    """
    id_cols = _get_id_columns(df, source_name)
    if not id_cols:
        return True

    for col in id_cols:
        pattern = _learn_id_pattern(df[col])
        if pattern is None:
            return True
        if pattern.match(val.strip()):
            return True

    return False


# Legacy name used in query_service.py
_val_matches_source_id_format = val_matches_source_id_format


def detect_id_in_query(query: str) -> Optional[str]:
    """
    Detect a record ID in a query string before NLP routing.
    Priority: UUID > Flex-ID (e.g. TX-000008) > Alphanumeric ID.
    Returns the detected ID string, or None.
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
        if re.search(r'\d', val) and val.upper() not in _ID_FALSE_POSITIVES:
            return val

    return None


# Legacy name used in query_service.py
_detect_id_in_query = detect_id_in_query


def is_uuid(val: str) -> bool:
    """Return True if val is a full UUID."""
    return bool(_UUID_RE.fullmatch(val.strip()))


# Legacy name
_is_uuid = is_uuid
