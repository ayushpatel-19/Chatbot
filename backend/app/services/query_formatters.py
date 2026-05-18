"""
query_formatters.py — Value formatting utilities
=================================================

Extracted from query_service.py (was lines ~387-415, ~1794-1808).
These are pure functions with no external service dependencies —
they can be tested in complete isolation.

All callers in query_service.py import from here
query_service.py
re-exports them for backward compatibility.
"""
import math
import re
import numpy as np
from typing import Dict, List


def fmt_num(v) -> str:
    """Format a numeric value for human-readable display."""
    if v is None:
        return "N/A"
    try:
        f = float(v)
        if math.isnan(f) or math.isinf(f):
            return "N/A"
        if f == int(f):
            return f"{int(f):,}"
        return f"{round(f, 2):,.2f}".rstrip('0').rstrip('.')
    except Exception:
        return str(v)


def fmt_val(v) -> str:
    """Format any value for human-readable display."""
    if v is None:
        return "N/A"
    if isinstance(v, (int, float, np.integer, np.floating)):
        return fmt_num(v)
    s = str(v).strip()
    if s in ("nan", "None", "NaT", ""):
        return "N/A"
    # Strip midnight time component from date strings
    m = re.match(r'^(\d{4}-\d{2}-\d{2})\s00:00:00$', s)
    if m:
        return m.group(1)
    return s


def clean_rec(rec: Dict) -> Dict:
    """
    Remove internal/index keys from a record dict and return a clean dict
    suitable for display or LLM prompting.

    #75 — Previously any field whose fmt_val() was "N/A" or "" was silently
    dropped. This meant null fields completely disappeared from lookup results,
    making it look like the data didn't exist when it was actually just empty.
    Now null fields are preserved with their "N/A" label so the user can see
    them and understand the data is present but has no value.
    """
    return {
        k: fmt_val(v)
        for k, v in rec.items()
        if k not in ("source", "record_index", "__index__")
    }


def fdesc(filters: List[Dict]) -> str:
    """
    Build a human-readable description of a filter list.
    Example: "`salary` ≥ `50000` AND `department` = `Engineering`"
    """
    _OP_SYMBOLS = {
        "equals": "=",
        "greater_than": ">",
        "less_than": "<",
        "greater_equal": "≥",
        "less_equal": "≤",
        "between": "between",
        "contains": "contains",
    }
    parts = []
    for f in filters:
        op = f["operator"]
        val = f["value"]
        sym = _OP_SYMBOLS.get(op, op)
        if op == "between" and isinstance(val, list):
            parts.append(f"`{f['column']}` between `{val[0]}` and `{val[1]}`")
        else:
            parts.append(f"`{f['column']}` {sym} `{val}`")
    return " AND ".join(parts)


# Legacy alias — query_service.py used _fdesc
_fdesc = fdesc