"""
json_helpers.py — JSON Serialisation Utilities
================================================
FIX: This file was imported throughout the codebase but was MISSING
     from the project backup, causing an ImportError at startup.

Provides:
  - clean_for_json:  converts numpy/pandas types to native Python
  - clean_dataframe: normalises a DataFrame for safe storage and querying
  - safe_json_dumps: serialises any object without crashing on NaN/Inf
"""

import json
import math
import re
from typing import Any

import numpy as np
import pandas as pd


# ── Type converters ───────────────────────────────────────────────────────────

def _coerce(val: Any) -> Any:
    """
    Convert a single value to a JSON-safe Python primitive.
    Handles: numpy scalars, NaN, Infinity, NaT, bytes.
    """
    # numpy integer types
    if isinstance(val, (np.integer,)):
        return int(val)

    # numpy float types
    if isinstance(val, (np.floating,)):
        f = float(val)
        if math.isnan(f) or math.isinf(f):
            return None
        return f

    # numpy bool
    if isinstance(val, np.bool_):
        return bool(val)

    # numpy array → list
    if isinstance(val, np.ndarray):
        return [_coerce(v) for v in val.tolist()]

    # pandas Timestamp / NaT
    if isinstance(val, pd.Timestamp):
        return val.isoformat() if not pd.isnull(val) else None

    # Python float NaN / Inf
    if isinstance(val, float):
        if math.isnan(val) or math.isinf(val):
            return None
        return val

    # bytes → skip (non-serialisable, non-displayable)
    if isinstance(val, (bytes, bytearray)):
        return None

    return val


def clean_for_json(obj: Any) -> Any:
    """
    Recursively walk a dict / list / value and make every element
    JSON-serialisable. Safe to call on arbitrary pandas record dicts.
    """
    if isinstance(obj, dict):
        return {k: clean_for_json(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [clean_for_json(v) for v in obj]
    return _coerce(obj)


# ── DataFrame normalisation ───────────────────────────────────────────────────

def clean_dataframe(df: pd.DataFrame) -> pd.DataFrame:
    """
    Normalise a DataFrame for safe in-memory querying:
      - Strip leading/trailing whitespace from string columns
      - Attempt datetime parsing on obvious date columns
      - Convert numeric-looking string columns to float
      - Remove duplicate rows
      - Reset index

    Does NOT drop columns or rows — only normalises types.
    """
    df = df.copy()

    for col in df.columns:
        series = df[col]

        # Strip string whitespace
        if series.dtype == object:
            df[col] = series.apply(
                lambda v: v.strip() if isinstance(v, str) else v
            )
            series = df[col]

        # Try datetime conversion for date-like column names
        _DATE_NAME_RE = re.compile(
            r"(date|time|day|month|year|created|updated|joined|hired|start|end)",
            re.IGNORECASE,
        )
        if series.dtype == object and _DATE_NAME_RE.search(col):
            converted = pd.to_datetime(series, errors="coerce", infer_datetime_format=True)
            # Only adopt the conversion if at least half the values parsed
            if converted.notna().sum() >= series.notna().sum() * 0.5:
                df[col] = converted

        # Try numeric conversion for numeric-looking string columns
        if df[col].dtype == object:
            numeric = pd.to_numeric(df[col].str.replace(",", "", regex=False), errors="coerce")
            if numeric.notna().sum() >= df[col].notna().sum() * 0.9:
                df[col] = numeric

    df = df.drop_duplicates().reset_index(drop=True)
    return df


# ── Safe JSON serialisation ───────────────────────────────────────────────────

class _SafeEncoder(json.JSONEncoder):
    def default(self, obj):
        coerced = _coerce(obj)
        if coerced is not obj:
            return coerced
        return super().default(obj)

    def encode(self, obj):
        # Replace NaN/Infinity in the output stream
        result = super().encode(obj)
        result = result.replace(": NaN",  ": null")
        result = result.replace(": Infinity",  ": null")
        result = result.replace(": -Infinity", ": null")
        return result


def safe_json_dumps(obj: Any, **kwargs) -> str:
    """
    Serialise any object to a JSON string without crashing on NaN,
    numpy types, pandas Timestamps, or other non-standard values.
    """
    return json.dumps(clean_for_json(obj), cls=_SafeEncoder, **kwargs)
