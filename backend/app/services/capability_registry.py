"""
capability_registry.py — Plug-and-Play Capability System (Legacy fallback)
==========================================================
ARCHITECTURE ROLE:
    Instead of putting all query logic inside one huge if-else block, it organizes functionality into separate "capabilities" like:
    aggregate,
    filter,
    retrieve,
    rank,
    anomaly,
    geo_match,
    trend,
    score,
    cluster,
    explain

  This solves 30+ failure cases by making specialized operations first-class:

CAPABILITY → FAILURE CASES SOLVED:
  GeoCapability          → 1, 5, 27, 28 (spatial proximity)
  TemporalCapability     → 8, 11, 12, 14, 15, 16 (time filtering)
  AnomalyCapability      → 17, 23, 38, 39 (outlier detection)
  ScoreCapability        → 18, 19, 20, 26, 41 (ML-lite scoring)
  ClusterCapability      → 21, 25 (behavioral segmentation)
  TrendCapability        → 13, 37 (time-series trends)
  ComputeCapability      → 40 (derived metrics: income/spending ratio)
  ExplainCapability      → 36, 37, 38, 39 (causal explanations via LLM)
  MultiAggCapability     → 6, 15, 29, 30, 31 (cross-dataset aggregation)
  RankCapability         → 7, 22, 24 (top N, biggest, busiest)

ADDING A NEW CAPABILITY:
  @capability_registry.register("my_op")
  def handle_my_op(df, params, context):
      # df: pandas DataFrame
      # params: dict from query plan
      # context: {"llm_service": ..., "sources": ...}
      return {"type": "my_op", "result": ..., "formatted_answer": ...}
"""

import re
import logging
import math
from typing import Dict, List, Optional, Callable
from datetime import datetime, timedelta

import pandas as pd
import numpy as np

logger = logging.getLogger(__name__)


# ══════════════════════════════════════════════════════════════════════════════
#  REGISTRY CORE
# ══════════════════════════════════════════════════════════════════════════════

class CapabilityRegistry:
    """Central registry for all operation handlers."""

    def __init__(self):
        self._handlers: Dict[str, Callable] = {}

    def register(self, op_name: str):
        """Decorator to register a capability handler."""
        def decorator(fn: Callable) -> Callable:
            self._handlers[op_name] = fn
            logger.debug(f"Capability registered: {op_name}")
            return fn
        return decorator

    def execute(self, op: str, df: pd.DataFrame, params: Dict, context: Dict = None) -> Dict:
        """Execute a registered capability on a DataFrame."""
        handler = self._handlers.get(op)
        if handler is None:
            return {
                "type": "error",
                "response": f"Unknown operation: {op!r}. Available: {list(self._handlers.keys())}",
                "confidence": 0.0,
            }
        try:
            return handler(df, params, context or {})
        except Exception as e:
            logger.error(f"Capability {op!r} failed: {e}", exc_info=True)
            return {"type": "error", "response": f"Operation {op!r} failed: {e}", "confidence": 0.0}

    def can_handle(self, op: str) -> bool:
        return op in self._handlers

    def list_capabilities(self) -> List[str]:
        return list(self._handlers.keys())


capability_registry = CapabilityRegistry()


# ══════════════════════════════════════════════════════════════════════════════
#  HELPER UTILITIES
# ══════════════════════════════════════════════════════════════════════════════

def _find_col(df: pd.DataFrame, col_ref: str) -> Optional[str]:
    """Case-insensitive column lookup with fuzzy fallback."""
    if not col_ref:
        return None
    if col_ref in df.columns:
        return col_ref
    lower_map = {c.lower(): c for c in df.columns}
    if col_ref.lower() in lower_map:
        return lower_map[col_ref.lower()]
    # Try partial match
    for c in df.columns:
        if col_ref.lower() in c.lower() or c.lower() in col_ref.lower():
            return c
    return None


def _to_numeric_series(df: pd.DataFrame, col: str) -> pd.Series:
    return pd.to_numeric(df[col], errors="coerce")


def _fmt(v) -> str:
    if v is None:
        return "N/A"
    try:
        f = float(v)
        if math.isnan(f) or math.isinf(f):
            return "N/A"
        if f == int(f) and abs(f) < 1e12:
            return f"{int(f):,}"
        return f"{f:,.2f}"
    except Exception:
        return str(v)


def _apply_filters(df: pd.DataFrame, filters: List[Dict]) -> pd.DataFrame:
    """Apply the shared filter grammar used by deterministic query paths."""
    working = df.copy()
    for f in filters or []:
        fc = _find_col(working, f.get("col", ""))
        if not fc:
            continue

        fop = f.get("op", "equals")
        fv = f.get("val")
        try:
            if fop in ("equals", "="):
                working = working[
                    working[fc].astype(str).str.strip().str.lower()
                    == str(fv).strip().lower()
                ]
            elif fop in ("greater_than", ">"):
                working = working[pd.to_numeric(working[fc], errors="coerce") > float(fv)]
            elif fop in ("greater_than_or_equal", ">=", "at_least"):
                working = working[pd.to_numeric(working[fc], errors="coerce") >= float(fv)]
            elif fop in ("less_than", "<"):
                working = working[pd.to_numeric(working[fc], errors="coerce") < float(fv)]
            elif fop in ("less_than_or_equal", "<=", "at_most"):
                working = working[pd.to_numeric(working[fc], errors="coerce") <= float(fv)]
            elif fop in ("between",):
                vals = fv if isinstance(fv, list) else [float(x) for x in str(fv).split(",")]
                nums = pd.to_numeric(working[fc], errors="coerce")
                working = working[(nums >= float(vals[0])) & (nums <= float(vals[1]))]
            elif fop in ("contains",):
                working = working[
                    working[fc].astype(str).str.lower().str.contains(str(fv).lower(), na=False)
                ]
            elif fop in ("is_null", "null", "is_empty"):
                null_mask = working[fc].isna() | (
                    working[fc].astype(str).str.strip().str.lower().isin(
                        ["", "nan", "none", "nat", "n/a"]
                    )
                )
                working = working[null_mask]
            elif fop in ("is_not_null", "not_null", "not_empty"):
                null_mask = working[fc].isna() | (
                    working[fc].astype(str).str.strip().str.lower().isin(
                        ["", "nan", "none", "nat", "n/a"]
                    )
                )
                working = working[~null_mask]
        except Exception as e:
            logger.warning(f"Filter failed {fc} {fop} {fv}: {e}")
    return working


# ══════════════════════════════════════════════════════════════════════════════
#  AGGREGATE CAPABILITY  (Cases 6, 7, 9, 10, 24 — core aggregation)
# ══════════════════════════════════════════════════════════════════════════════

@capability_registry.register("aggregate")
def handle_aggregate(df: pd.DataFrame, params: Dict, context: Dict) -> Dict:
    """
    Core aggregation. Handles sum, avg, max, min, count, group_by.
    Column semantic tagging via params["column_role"] prevents wrong column selection.
    """
    op = params.get("operation", "count")
    col_ref = params.get("column")
    group_col_ref = params.get("group_by_col")
    filters = params.get("filters", [])

    working = _apply_filters(df, filters)

    if len(working) == 0:
        return {"type": "analytics", "value": 0, "count": 0,
                "formatted_answer": "0 (no matching records)", "confidence": 0.9}

    # Group-by
    group_col = _find_col(working, group_col_ref) if group_col_ref else None
    if group_col:
        if op == "count":
            result = working.groupby(group_col).size().sort_values(ascending=False).head(20)
            formatted = "\n".join(f"  **{k}**: {_fmt(v)}" for k, v in result.items())
            return {
                "type": "grouped_analytics",
                "value": result.to_dict(),
                "formatted_answer": formatted,
                "column_used": "row_count",
                "group_by": group_col,
                "confidence": 0.94,
            }

    if op == "count":
        cnt = len(working)
        return {"type": "count", "value": cnt, "count": cnt,
                "formatted_answer": f"**{_fmt(cnt)}** records", "confidence": 0.95}

    # Find target column
    col = _find_col(working, col_ref) if col_ref else None
    if col is None:
        # Auto-detect: first numeric column that's not an ID
        num_cols = [c for c in working.columns
                    if pd.api.types.is_numeric_dtype(working[c])
                    and not re.search(r'\b(id|code|ref|key|num|no|idx)\b', c.lower())]
        col = num_cols[0] if num_cols else None

    if col is None:
        return {"type": "error", "response": "No numeric column found for aggregation.", "confidence": 0.3}

    if group_col:
        agg_fn = {"sum": "sum", "average": "mean", "avg": "mean",
                  "max": "max", "min": "min", "count": "count"}.get(op, "sum")
        result = working.groupby(group_col)[col].agg(agg_fn).sort_values(ascending=False).head(20)
        formatted = "\n".join(f"  **{k}**: {_fmt(v)}" for k, v in result.items())
        return {"type": "grouped_analytics", "value": result.to_dict(),
                "formatted_answer": formatted, "column_used": col,
                "group_by": group_col, "confidence": 0.93}

    nums = _to_numeric_series(working, col).dropna()
    if len(nums) == 0:
        return {"type": "analytics", "value": 0, "count": 0,
                "formatted_answer": "0 (no numeric data)", "confidence": 0.7}

    ops_map = {"sum": nums.sum, "average": nums.mean, "avg": nums.mean,
               "max": nums.max, "min": nums.min, "median": nums.median}
    value = ops_map.get(op, nums.sum)()

    return {
        "type": "analytics", "value": float(value), "count": len(nums),
        "formatted_answer": _fmt(value),
        "column_used": col, "rows_used": len(nums), "confidence": 0.94,
    }


# ══════════════════════════════════════════════════════════════════════════════
#  FILTER + RETRIEVAL  (Cases 9, 10 — categorical filtering)
# ══════════════════════════════════════════════════════════════════════════════

@capability_registry.register("filter")
def handle_filter(df: pd.DataFrame, params: Dict, context: Dict) -> Dict:
    """
    Apply conditions and return matching rows.

    #62 — Previously this was just an alias for handle_aggregate with
    operation='count', so a plan step with op='filter' silently returned a
    row count instead of the filtered records. Fixed to delegate to
    handle_retrieve which correctly applies conditions and returns rows.
    """
    return handle_retrieve(df, params, context)


@capability_registry.register("retrieve")
def handle_retrieve(df: pd.DataFrame, params: Dict, context: Dict) -> Dict:
    """Return filtered rows as a table, with system metadata stripped."""
    filters = params.get("conditions", params.get("filters", []))
    limit = params.get("limit", 50)
    offset = max(0, int(params.get("offset", 0) or 0))
    working = _apply_filters(df, filters)

    total = len(working)
    raw_records = working.iloc[offset : offset + limit].to_dict("records")

    # Clean system metadata columns from every record
    cleaned_records = []
    for record in raw_records:
        cleaned = {}
        for key, value in record.items():
            # Skip system/infrastructure columns
            if _is_system_col(key):
                continue
            # Skip NaN/None values
            if value is None:
                continue
            if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
                continue
            val_str = str(value).strip()
            if val_str.lower() in ('nan', 'none', 'nat', ''):
                continue
            # Skip system-like values (Socrata API URLs etc.)
            if isinstance(value, str) and re.match(r'^https?://[^\s]+/resource/', value):
                continue
            cleaned[key] = value
        if cleaned:
            cleaned_records.append(cleaned)

    return {
        "type": "retrieval",
        "records": cleaned_records,
        "count": len(cleaned_records),
        "total_found": total,
        "offset": offset,
        "limit": limit,
        "confidence": 0.9,
    }


def _is_system_col(col_name: str) -> bool:
    """Detect system metadata columns that should be hidden from user display."""
    cn = col_name.strip().lower()
    # Pattern: row_0_id, row_1_uuid, row_2_position, etc. (Socrata metadata)
    if re.match(r'^row_\d+_', cn):
        return True
    # Pattern: :@computed_region_*, :id, :created_at, etc. (Socrata system)
    if cn.startswith(':'):
        return True
    # Exact system column names
    if cn in ('sid', 'position', 'meta', 'row_count', 'uuid'):
        return True
    return False


# ══════════════════════════════════════════════════════════════════════════════
#  RANK CAPABILITY  (Cases 7, 22, 24 — top N, biggest, busiest)
# ══════════════════════════════════════════════════════════════════════════════

@capability_registry.register("rank")
def handle_rank(df: pd.DataFrame, params: Dict, context: Dict) -> Dict:
    """
    Return top/bottom N rows by a column.
    Cases 7 (biggest transaction), 22 (riskiest merchant), 24 (busiest branch).
    """
    col_ref = params.get("column")
    n = params.get("n", 10)
    order = params.get("order", "desc")
    group_col = params.get("group_by_col")
    metric = params.get("metric", "")
    filters = params.get("filters", [])
    detail_col_refs = params.get("detail_cols", []) or []

    working = _apply_filters(df, filters)
    if len(working) == 0:
        return {
            "type": "ranked_list",
            "records": [],
            "formatted_answer": "0 matching records",
            "count": 0,
            "confidence": 0.92,
        }

    # Group-by ranking (e.g. busiest branch = branch with most transactions)
    if group_col:
        gc = _find_col(working, group_col)
        detail_cols = [_find_col(working, ref) for ref in detail_col_refs]
        detail_cols = [col for col in detail_cols if col and col != gc]
        if gc:
            if metric == "count":
                ranked = working.groupby(gc).size().sort_values(ascending=(order == "asc")).head(n)
                rows = []
                for i, (k, v) in enumerate(ranked.items()):
                    row = {"rank": i + 1, gc: k, "count": int(v)}
                    for detail_col in detail_cols:
                        values = (
                            working.loc[working[gc] == k, detail_col]
                            .dropna()
                            .astype(str)
                            .map(str.strip)
                        )
                        unique_values = sorted({value for value in values.tolist() if value})
                        if unique_values:
                            row[detail_col] = unique_values[:5]
                    rows.append(row)

                formatted_rows = []
                for row in rows:
                    detail_parts = []
                    for detail_col in detail_cols:
                        if row.get(detail_col):
                            detail_parts.append(f"{detail_col}: {', '.join(row[detail_col])}")
                    suffix = f" ({'; '.join(detail_parts)})" if detail_parts else ""
                    formatted_rows.append(f"  **{row['rank']}. {row[gc]}**: {_fmt(row['count'])}{suffix}")
                formatted = "\n".join(formatted_rows)
                return {
                    "type": "ranked_list",
                    "records": rows,
                    "formatted_answer": formatted,
                    "column_used": "count",
                    "group_by": gc,
                    "confidence": 0.94,
                }
            col = _find_col(working, col_ref) if col_ref else None
            if col is None:
                num_cols = [
                    c for c in working.columns
                    if pd.api.types.is_numeric_dtype(working[c])
                    and not re.search(r"\b(id|code|ref|key|num|no|idx)\b", c.lower())
                ]
                col = num_cols[0] if num_cols else None
            if col is None:
                return {"type": "error", "response": "No numeric column for ranking.", "confidence": 0.3}
            grouped = working.groupby(gc)[col].agg("sum" if order == "desc" else "min")
            ranked = grouped.sort_values(ascending=(order == "asc")).head(n)
            rows = [{"rank": i+1, gc: k, col: _fmt(v)} for i, (k, v) in enumerate(ranked.items())]
            formatted = "\n".join(f"  **{r['rank']}. {r[gc]}**: {r[col]}" for r in rows)
            return {"type": "ranked_list", "records": rows, "formatted_answer": formatted,
                    "column_used": col, "group_by": gc, "confidence": 0.93}

    col = _find_col(working, col_ref) if col_ref else None
    if col is None:
        num_cols = [
            c for c in working.columns
            if pd.api.types.is_numeric_dtype(working[c])
            and not re.search(r"\b(id|code|ref|key|num|no|idx)\b", c.lower())
        ]
        col = num_cols[0] if num_cols else None

    if col is None:
        return {"type": "error", "response": "No numeric column for ranking.", "confidence": 0.3}

    ascending = (order == "asc")
    working_num = working.copy()
    working_num[col] = _to_numeric_series(working_num, col)
    working_num = working_num.dropna(subset=[col])
    top = working_num.nlargest(n, col) if not ascending else working_num.nsmallest(n, col)

    records = top.to_dict("records")
    formatted = "\n".join(
        f"  **{i+1}.** {_fmt(r.get(col))} — {', '.join(f'{k}: {v}' for k,v in list(r.items())[:3] if k != col)}"
        for i, r in enumerate(records[:5])
    )
    return {"type": "ranked_list", "records": records, "formatted_answer": formatted,
            "column_used": col, "count": len(records), "confidence": 0.93}


# ══════════════════════════════════════════════════════════════════════════════
#  TIME FILTER CAPABILITY  (Cases 8, 11, 12, 14, 15, 16)
# ══════════════════════════════════════════════════════════════════════════════

@capability_registry.register("time_filter")
def handle_time_filter(df: pd.DataFrame, params: Dict, context: Dict) -> Dict:
    """
    Apply temporal filters: latest, last_N_days, before/after reference.

    Solves:
      Case 8:  Latest balance → most recent timestamp
      Case 11: Recent activity → last 30 days
      Case 12: Transactions before account opening → compare dates
      Case 14: Transactions before last login → event correlation
    """
    date_col_ref = params.get("date_col")
    window = params.get("window", "latest")  # latest | last_N_days | before | after | between
    reference_col = params.get("reference_col")  # for cross-event comparison (cases 12, 14)
    reference_date = params.get("reference_date")  # explicit date string
    reference_start = params.get("reference_start")
    reference_end = params.get("reference_end")
    n_days = params.get("n_days", 30)
    params.get("then_op", "retrieve")  # what to do after filtering

    # Detect date column
    date_col = _find_col(df, date_col_ref) if date_col_ref else None
    if date_col is None:
        # Auto-detect
        for c in df.columns:
            if re.search(r'\b(date|time|timestamp|created|updated|opened|joined)\b', c.lower()):
                date_col = c
                break

    if date_col is None:
        return {"type": "error", "response": "No date/time column found.", "confidence": 0.3}

    working = df.copy()

    # Parse dates
    try:
        working["__date__"] = pd.to_datetime(working[date_col], errors="coerce")
    except Exception as e:
        return {"type": "error", "response": f"Cannot parse dates in {date_col}: {e}", "confidence": 0.3}

    working = working.dropna(subset=["__date__"])

    if window == "latest":
        # Case 8: Get the row with the most recent timestamp
        latest = working.nlargest(1, "__date__")
        if len(latest) == 0:
            return {"type": "not_found", "response": "No records found.", "confidence": 0.9}
        record = latest.drop(columns=["__date__"]).iloc[0].to_dict()
        return {"type": "single_record", "record": record,
                "formatted_answer": f"Latest record ({date_col}: {record.get(date_col, 'N/A')})",
                "confidence": 0.95}

    elif window == "last_N_days":
        # Case 11: Recent activity
        cutoff = datetime.now() - timedelta(days=n_days)
        filtered = working[working["__date__"] >= cutoff].drop(columns=["__date__"])
        return {
            "type": "retrieval",
            "records": filtered.head(50).to_dict("records"),
            "count": len(filtered),
            "total_found": len(filtered),
            "formatted_answer": f"**{len(filtered)}** records in the last {n_days} days",
            "confidence": 0.93,
        }

    elif window == "before_reference":
        # Cases 12, 14: Transactions before account opening / last login
        ref_col = _find_col(df, reference_col) if reference_col else None
        if ref_col is None:
            return {"type": "error", "response": f"Reference column {reference_col!r} not found.", "confidence": 0.3}
        try:
            ref_dates = pd.to_datetime(working[ref_col], errors="coerce")
            mask = working["__date__"] < ref_dates
            filtered = working[mask].drop(columns=["__date__"])
        except Exception as e:
            return {"type": "error", "response": str(e), "confidence": 0.3}
        return {
            "type": "retrieval",
            "records": filtered.head(50).to_dict("records"),
            "count": len(filtered),
            "formatted_answer": f"**{len(filtered)}** records before {reference_col}",
            "confidence": 0.93,
        }

    elif window in ("before", "after") and reference_date:
        try:
            ref_dt = pd.to_datetime(reference_date, dayfirst=True)
            if window == "before":
                filtered = working[working["__date__"] < ref_dt]
            else:
                filtered = working[working["__date__"] > ref_dt]
            filtered = filtered.drop(columns=["__date__"])
        except Exception as e:
            return {"type": "error", "response": str(e), "confidence": 0.3}
        return {
            "type": "retrieval",
            "records": filtered.head(50).to_dict("records"),
            "count": len(filtered),
            "formatted_answer": f"**{len(filtered)}** records {window} {reference_date}",
            "confidence": 0.93,
        }

    elif window == "between" and reference_start and reference_end:
        try:
            start_dt = pd.to_datetime(reference_start, dayfirst=True)
            end_dt = pd.to_datetime(reference_end, dayfirst=True)
            filtered = working[
                (working["__date__"] >= min(start_dt, end_dt))
                & (working["__date__"] <= max(start_dt, end_dt))
            ].drop(columns=["__date__"])
        except Exception as e:
            return {"type": "error", "response": str(e), "confidence": 0.3}
        return {
            "type": "retrieval",
            "records": filtered.head(200).to_dict("records"),
            "count": len(filtered),
            "total_found": len(filtered),
            "formatted_answer": f"**{len(filtered)}** records between {reference_start} and {reference_end}",
            "confidence": 0.93,
        }

    working = working.drop(columns=["__date__"])
    return {"type": "retrieval", "records": working.head(50).to_dict("records"),
            "count": len(working), "confidence": 0.85}


# ══════════════════════════════════════════════════════════════════════════════
#  GEO MATCH CAPABILITY  (Cases 1, 5, 27, 28)
# ══════════════════════════════════════════════════════════════════════════════

@capability_registry.register("geo_match")
def handle_geo_match(df: pd.DataFrame, params: Dict, context: Dict) -> Dict:
    """
    Filter rows by geographic proximity.

    Cases:
      1: Customers near ACMG branches
      5: ATM transactions near credit unions
      28: Total spending per country (uses country column normalization)
    """
    lat_col_ref = params.get("lat_col")
    lon_col_ref = params.get("lon_col")
    target_lat = params.get("target_lat")
    target_lon = params.get("target_lon")
    radius_km = params.get("radius_km", 10.0)
    city_col_ref = params.get("city_col")  # Alternative: match by city name
    target_city = params.get("target_city")
    country_col_ref = params.get("country_col")  # Case 28

    working = df.copy()

    # City-based matching (when no lat/lon)
    if city_col_ref and target_city:
        city_col = _find_col(working, city_col_ref)
        if city_col:
            mask = working[city_col].astype(str).str.lower().str.contains(
                target_city.lower(), na=False
            )
            filtered = working[mask]
            return {
                "type": "retrieval",
                "records": filtered.head(50).to_dict("records"),
                "count": len(filtered),
                "formatted_answer": f"**{len(filtered)}** records in/near {target_city}",
                "confidence": 0.85,
            }

    # Country normalization (Case 28)
    if country_col_ref:
        country_col = _find_col(working, country_col_ref)
        if country_col:
            # Normalize country names (strip whitespace, fix case)
            working["__country__"] = working[country_col].astype(str).str.strip().str.title()
            value_col = params.get("value_col")
            vc = _find_col(working, value_col) if value_col else None
            if vc is None:
                num_cols = [c for c in working.columns if pd.api.types.is_numeric_dtype(working[c])]
                vc = num_cols[0] if num_cols else None
            if vc:
                result = working.groupby("__country__")[vc].sum().sort_values(ascending=False)
                formatted = "\n".join(f"  **{k}**: {_fmt(v)}" for k, v in result.head(20).items())
                return {"type": "grouped_analytics", "value": result.to_dict(),
                        "formatted_answer": formatted, "confidence": 0.88}

    # Haversine distance-based matching
    lat_col = _find_col(working, lat_col_ref) if lat_col_ref else None
    lon_col = _find_col(working, lon_col_ref) if lon_col_ref else None

    # Auto-detect geo columns if not specified
    if lat_col is None:
        for c in working.columns:
            if re.search(r'\b(lat|latitude)\b', c.lower()):
                lat_col = c
                break
    if lon_col is None:
        for c in working.columns:
            if re.search(r'\b(lon|longitude|lng)\b', c.lower()):
                lon_col = c
                break

    if lat_col is None or lon_col is None or target_lat is None or target_lon is None:
        return {"type": "error",
                "response": "Geo columns or target coordinates not found. "
                            "Ensure dataset has lat/lon columns.",
                "confidence": 0.3}

    # Haversine formula
    try:
        lat1 = np.radians(pd.to_numeric(working[lat_col], errors="coerce"))
        lon1 = np.radians(pd.to_numeric(working[lon_col], errors="coerce"))
        lat2 = np.radians(float(target_lat))
        lon2 = np.radians(float(target_lon))

        dlat = lat2 - lat1
        dlon = lon2 - lon1
        a = np.sin(dlat/2)**2 + np.cos(lat1) * np.cos(lat2) * np.sin(dlon/2)**2
        c_dist = 2 * np.arctan2(np.sqrt(a), np.sqrt(1-a))
        working["__distance_km__"] = 6371 * c_dist  # Earth radius in km

        nearby = working[working["__distance_km__"] <= float(radius_km)].copy()
        nearby = nearby.sort_values("__distance_km__")
        nearby["distance_km"] = nearby["__distance_km__"].round(2)
        nearby = nearby.drop(columns=["__distance_km__"])

        return {
            "type": "retrieval",
            "records": nearby.head(50).to_dict("records"),
            "count": len(nearby),
            "formatted_answer": f"**{len(nearby)}** locations within {radius_km}km",
            "confidence": 0.92,
        }
    except Exception as e:
        return {"type": "error", "response": f"Geo matching failed: {e}", "confidence": 0.3}


# ══════════════════════════════════════════════════════════════════════════════
#  ANOMALY DETECTION  (Cases 17, 23, 38, 39 — fraud/unusual transactions)
# ══════════════════════════════════════════════════════════════════════════════

@capability_registry.register("anomaly")
def handle_anomaly(df: pd.DataFrame, params: Dict, context: Dict) -> Dict:
    """
    Statistical anomaly detection using Z-score or IQR.

    Cases:
      17: Suspicious transactions (high-value outliers)
      23: Is ₹500 ATM withdrawal unusual? (contextual comparison)
      38: Transaction spike detection
      39: Unusual transaction explanation
    """
    col_ref = params.get("column")
    method = params.get("method", "iqr")  # zscore | iqr
    threshold = params.get("threshold", 2.5)
    check_value = params.get("check_value")  # For case 23: is THIS value unusual?
    filters = params.get("filters", [])

    col = _find_col(df, col_ref) if col_ref else None
    if col is None:
        # Auto-detect: find the most likely transaction amount column
        for c in df.columns:
            if re.search(r'\b(amount|value|price|cost|fee|charge)\b', c.lower()):
                col = c
                break
        if col is None:
            num_cols = [c for c in df.columns if pd.api.types.is_numeric_dtype(df[c])]
            col = num_cols[0] if num_cols else None

    if col is None:
        return {"type": "error", "response": "No numeric column for anomaly detection.", "confidence": 0.3}

    working = df.copy()
    for f in filters:
        fc = _find_col(working, f.get("col", ""))
        if fc:
            working = working[working[fc].astype(str).str.lower() == str(f.get("val","")).lower()]

    nums = _to_numeric_series(working, col).dropna()
    if len(nums) < 5:
        return {"type": "error", "response": "Not enough data for anomaly detection.", "confidence": 0.3}

    # Check if a specific value is unusual (Case 23)
    if check_value is not None:
        val = float(check_value)
        mean, std = nums.mean(), nums.std()
        median = nums.median()
        p25, p75 = nums.quantile(0.25), nums.quantile(0.75)
        iqr = p75 - p25
        z_score = abs(val - mean) / std if std > 0 else 0

        is_unusual = z_score > threshold or val < (p25 - 1.5*iqr) or val > (p75 + 1.5*iqr)
        pct_smaller = (nums < val).mean() * 100

        verdict = "unusual" if is_unusual else "normal"
        answer = (
            f"**{_fmt(val)}** is **{verdict}** for {col}.\n"
            f"  • Distribution: mean={_fmt(mean)}, median={_fmt(median)}, "
            f"range=[{_fmt(nums.min())}–{_fmt(nums.max())}]\n"
            f"  • Z-score: {z_score:.2f} (threshold: {threshold})\n"
            f"  • {pct_smaller:.1f}% of transactions are smaller than this"
        )
        return {"type": "anomaly_check", "is_unusual": is_unusual, "z_score": round(z_score, 2),
                "check_value": val, "formatted_answer": answer, "confidence": 0.92}

    # Detect all anomalies
    if method == "zscore":
        mean, std = nums.mean(), nums.std()
        z_scores = (nums - mean).abs() / (std if std > 0 else 1)
        anomaly_mask = z_scores > threshold
    else:  # IQR
        q1, q3 = nums.quantile(0.25), nums.quantile(0.75)
        iqr = q3 - q1
        lower, upper = q1 - 1.5 * iqr, q3 + 1.5 * iqr
        anomaly_mask = (nums < lower) | (nums > upper)

    anomaly_idx = anomaly_mask[anomaly_mask].index
    anomalies = working.loc[anomaly_idx].copy()
    anomalies["anomaly_score"] = anomaly_mask[anomaly_idx].astype(float)

    n_anomalies = len(anomalies)
    pct = 100 * n_anomalies / len(working)

    formatted = (
        f"**{n_anomalies}** suspicious records found ({pct:.1f}% of total).\n"
        f"  Method: {method.upper()}, threshold={threshold}\n"
        f"  Normal range: {_fmt(nums.quantile(0.05))}–{_fmt(nums.quantile(0.95))}"
    )

    return {
        "type": "anomaly_result",
        "records": anomalies.head(20).to_dict("records"),
        "count": n_anomalies,
        "pct_flagged": round(pct, 2),
        "column_used": col,
        "formatted_answer": formatted,
        "confidence": 0.88,
    }


# ══════════════════════════════════════════════════════════════════════════════
#  SCORE / RISK CAPABILITY  (Cases 18, 19, 20, 26, 41)
# ══════════════════════════════════════════════════════════════════════════════

@capability_registry.register("score")
def handle_score(df: pd.DataFrame, params: Dict, context: Dict) -> Dict:
    """
    Compute composite scores using Z-score normalization and weighted aggregation.
    No ML model needed — pure statistics.

    Cases:
      18: Fraud probability (based on anomaly scores across multiple columns)
      19: Financial health score
      20: Customer risk level
      26: Financially stable customers
      41: Loan eligibility (rule-based scoring)
    """
    score_type = params.get("score_type", "health")  # health | risk | fraud | eligibility
    target_col = params.get("entity_col")  # column to identify the entity (customer ID)
    filters = params.get("filters", [])

    working = df.copy()
    for f in filters:
        fc = _find_col(working, f.get("col", ""))
        if fc:
            working = working[working[fc].astype(str).str.lower() == str(f.get("val","")).lower()]

    # Auto-detect numeric columns by role
    num_cols = [c for c in working.columns if pd.api.types.is_numeric_dtype(working[c])]

    def _detect_col(keywords):
        for kw in keywords:
            for c in num_cols:
                if kw in c.lower():
                    return c
        return None

    balance_col = _detect_col(["balance", "saving", "deposit"])
    income_col = _detect_col(["income", "salary", "wage", "earning"])
    loan_col = _detect_col(["loan", "debt", "credit", "liability", "outstanding"])
    txn_col = _detect_col(["transaction", "amount", "payment"])

    scores = pd.Series(0.0, index=working.index)
    components = []

    if score_type in ("health", "stability"):
        # Higher balance → better score
        if balance_col:
            s = pd.to_numeric(working[balance_col], errors="coerce").fillna(0)
            normalized = (s - s.min()) / (s.max() - s.min() + 1e-9)
            scores += normalized * 40
            components.append(f"{balance_col} (weight: 40%)")

        # Higher income → better score
        if income_col:
            s = pd.to_numeric(working[income_col], errors="coerce").fillna(0)
            normalized = (s - s.min()) / (s.max() - s.min() + 1e-9)
            scores += normalized * 35
            components.append(f"{income_col} (weight: 35%)")

        # Lower loan → better score
        if loan_col:
            s = pd.to_numeric(working[loan_col], errors="coerce").fillna(0)
            normalized = 1 - (s - s.min()) / (s.max() - s.min() + 1e-9)
            scores += normalized * 25
            components.append(f"{loan_col} inverse (weight: 25%)")

    elif score_type == "risk":
        # Opposite weights for risk
        if balance_col:
            s = pd.to_numeric(working[balance_col], errors="coerce").fillna(0)
            scores += (1 - (s - s.min()) / (s.max() - s.min() + 1e-9)) * 35
        if loan_col:
            s = pd.to_numeric(working[loan_col], errors="coerce").fillna(0)
            scores += (s - s.min()) / (s.max() - s.min() + 1e-9) * 40
        if txn_col:
            # High variance = more risk
            s = pd.to_numeric(working[txn_col], errors="coerce")
            z = (s - s.mean()).abs() / (s.std() + 1e-9)
            scores += z.clip(0, 1) * 25

    # Scale to 0–100
    scores = (scores / scores.max() * 100).round(1) if scores.max() > 0 else scores
    working["__score__"] = scores

    # Classify into tiers
    def _tier(s):
        if s >= 75:
            return "High"
        if s >= 50:
            return "Medium"
        return "Low"

    working["score_tier"] = scores.apply(_tier)

    # Return summary
    tier_dist = working["score_tier"].value_counts().to_dict()
    top_10 = working.nlargest(10, "__score__")

    _find_col(working, target_col) if target_col else None

    formatted = (
        f"**{score_type.title()} Score** — {len(working)} records scored\n"
        f"  Distribution: " + " | ".join(f"**{t}**: {c}" for t, c in tier_dist.items()) + "\n"
        f"  Score components: {', '.join(components) or 'balance, income, loan metrics'}\n"
        f"  Scale: 0 (worst) → 100 (best)"
    )

    return {
        "type": "score_result",
        "records": top_10.drop(columns=["__score__"]).to_dict("records"),
        "score_distribution": tier_dist,
        "score_type": score_type,
        "components": components,
        "formatted_answer": formatted,
        "confidence": 0.82,  # Rule-based, not ML — honest confidence
    }


# ══════════════════════════════════════════════════════════════════════════════
#  TREND CAPABILITY  (Cases 13, 31, 37 — time-series analysis)
# ══════════════════════════════════════════════════════════════════════════════

@capability_registry.register("trend")
def handle_trend(df: pd.DataFrame, params: Dict, context: Dict) -> Dict:
    """
    Time-series aggregation and trend detection.

    Cases:
      13: Balance trend after withdrawals
      31: Balance trends across datasets
      37: Spending pattern explanation
    """
    date_col_ref = params.get("date_col")
    value_col_ref = params.get("value_col")
    period = params.get("period", "month")  # day | week | month | quarter
    filters = params.get("filters", [])

    working = df.copy()
    for f in filters:
        fc = _find_col(working, f.get("col", ""))
        if fc:
            working = working[working[fc].astype(str).str.lower() == str(f.get("val","")).lower()]

    # Detect date column
    date_col = _find_col(working, date_col_ref) if date_col_ref else None
    if date_col is None:
        for c in working.columns:
            if re.search(r'\b(date|time|timestamp)\b', c.lower()):
                date_col = c
                break

    if date_col is None:
        return {"type": "error", "response": "No date column found for trend analysis.", "confidence": 0.3}

    value_col = _find_col(working, value_col_ref) if value_col_ref else None
    if value_col is None:
        for c in working.columns:
            if re.search(r'\b(amount|balance|value|total|spending)\b', c.lower()):
                value_col = c
                break
        if value_col is None:
            num_cols = [c for c in working.columns if pd.api.types.is_numeric_dtype(working[c])]
            value_col = num_cols[0] if num_cols else None

    if value_col is None:
        return {"type": "error", "response": "No value column found for trend.", "confidence": 0.3}

    try:
        working["__date__"] = pd.to_datetime(working[date_col], errors="coerce")
        working = working.dropna(subset=["__date__"])
        working["__val__"] = pd.to_numeric(working[value_col], errors="coerce")

        freq_map = {"day": "D", "week": "W", "month": "ME", "quarter": "QE"}
        freq = freq_map.get(period, "ME")

        trend = working.set_index("__date__")["__val__"].resample(freq).sum()
        trend = trend.dropna()

        if len(trend) < 2:
            return {"type": "error", "response": "Not enough time points for trend.", "confidence": 0.5}

        # Detect trend direction
        first_half = trend.iloc[:len(trend)//2].mean()
        second_half = trend.iloc[len(trend)//2:].mean()
        trend_direction = "increasing" if second_half > first_half * 1.05 else (
            "decreasing" if second_half < first_half * 0.95 else "stable"
        )

        trend_data = {str(k.date()): float(v) for k, v in trend.items()}
        formatted = (
            f"**{value_col}** trend by {period}: **{trend_direction.upper()}**\n"
            + "\n".join(f"  {k}: {_fmt(v)}" for k, v in list(trend_data.items())[-6:])
        )

        return {
            "type": "trend_result",
            "trend_data": trend_data,
            "trend_direction": trend_direction,
            "date_col": date_col,
            "value_col": value_col,
            "formatted_answer": formatted,
            "confidence": 0.88,
        }
    except Exception as e:
        return {"type": "error", "response": f"Trend analysis failed: {e}", "confidence": 0.3}


# ══════════════════════════════════════════════════════════════════════════════
#  PROFILE CAPABILITY  (distribution / pattern summaries without time)
# ══════════════════════════════════════════════════════════════════════════════

@capability_registry.register("profile")
def handle_profile(df: pd.DataFrame, params: Dict, context: Dict) -> Dict:
    """
    Deterministic descriptive statistics for a numeric column.

    This covers questions like:
      - What patterns do you observe in customer balances?
      - Show the distribution of transaction amounts.
    """
    col_ref = params.get("column")
    filters = params.get("filters", [])

    working = _apply_filters(df, filters)
    col = _find_col(working, col_ref) if col_ref else None
    if col is None:
        for c in working.columns:
            if re.search(r"\b(balance|amount|value|total|score|age|income|salary)\b", c.lower()):
                col = c
                break
        if col is None:
            num_cols = [
                c for c in working.columns
                if pd.api.types.is_numeric_dtype(working[c])
                and not re.search(r"\b(id|code|ref|key|num|no|idx)\b", c.lower())
            ]
            col = num_cols[0] if num_cols else None

    if col is None:
        return {"type": "error", "response": "No numeric column found for profiling.", "confidence": 0.3}

    nums = pd.to_numeric(working[col], errors="coerce").dropna()
    if len(nums) == 0:
        return {"type": "error", "response": f"No numeric values found in {col}.", "confidence": 0.3}

    summary = {
        "count": int(len(nums)),
        "min": float(nums.min()),
        "q1": float(nums.quantile(0.25)),
        "median": float(nums.median()),
        "mean": float(nums.mean()),
        "q3": float(nums.quantile(0.75)),
        "max": float(nums.max()),
        "std": float(nums.std()) if len(nums) > 1 else 0.0,
        "negative_count": int((nums < 0).sum()),
        "zero_count": int((nums == 0).sum()),
    }

    skew_hint = "roughly symmetric"
    if summary["mean"] > summary["median"] * 1.15:
        skew_hint = "right-skewed"
    elif summary["mean"] < summary["median"] * 0.85:
        skew_hint = "left-skewed"

    iqr = summary["q3"] - summary["q1"]
    lower = summary["q1"] - 1.5 * iqr
    upper = summary["q3"] + 1.5 * iqr
    outlier_count = int(((nums < lower) | (nums > upper)).sum())
    summary["outlier_count"] = outlier_count

    formatted = (
        f"**{col}** profile\n"
        f"  Count: {_fmt(summary['count'])}\n"
        f"  Range: {_fmt(summary['min'])}–{_fmt(summary['max'])}\n"
        f"  Mean / Median: {_fmt(summary['mean'])} / {_fmt(summary['median'])}\n"
        f"  IQR: {_fmt(summary['q1'])}–{_fmt(summary['q3'])}\n"
        f"  Shape: {skew_hint}; outliers by IQR rule: {_fmt(outlier_count)}"
    )
    if summary["negative_count"] > 0:
        formatted += f"\n  Negative values: {_fmt(summary['negative_count'])}"

    return {
        "type": "profile_result",
        "value": summary,
        "column_used": col,
        "formatted_answer": formatted,
        "confidence": 0.91,
    }


# ══════════════════════════════════════════════════════════════════════════════
#  COMPUTE CAPABILITY  (Cases 15, 40 — derived metrics)
# ══════════════════════════════════════════════════════════════════════════════

@capability_registry.register("compute")
def handle_compute(df: pd.DataFrame, params: Dict, context: Dict) -> Dict:
    """
    Create derived columns: ratios, z-scores, percentiles.

    Cases:
      40: Income vs spending ratio
      15: Monthly spending vs age group (after join)
    """
    formula = params.get("formula")  # ratio | diff | zscore | percentile
    col_a = params.get("col_a")
    col_b = params.get("col_b")
    new_col = params.get("new_col", "computed")
    aggregate = params.get("aggregate")  # optional: aggregate result
    group_by = params.get("group_by")

    working = df.copy()
    ca = _find_col(working, col_a) if col_a else None
    cb = _find_col(working, col_b) if col_b else None

    if formula == "ratio" and ca and cb:
        a = pd.to_numeric(working[ca], errors="coerce")
        b = pd.to_numeric(working[cb], errors="coerce")
        working[new_col] = (a / b.replace(0, float("nan"))).round(4)
        desc = f"{ca} / {cb}"

    elif formula == "diff" and ca and cb:
        a = pd.to_numeric(working[ca], errors="coerce")
        b = pd.to_numeric(working[cb], errors="coerce")
        working[new_col] = a - b
        desc = f"{ca} - {cb}"

    elif formula == "zscore" and ca:
        a = pd.to_numeric(working[ca], errors="coerce")
        working[new_col] = ((a - a.mean()) / (a.std() + 1e-9)).round(3)
        desc = f"Z-score of {ca}"

    elif formula == "percentile" and ca:
        a = pd.to_numeric(working[ca], errors="coerce")
        working[new_col] = a.rank(pct=True).mul(100).round(1)
        desc = f"Percentile rank of {ca}"

    else:
        return {"type": "error", "response": f"Unknown compute formula: {formula}", "confidence": 0.3}

    # Optionally aggregate the result
    if aggregate and group_by:
        gc = _find_col(working, group_by)
        if gc:
            result = working.groupby(gc)[new_col].mean().sort_values(ascending=False)
            formatted = (
                f"**{desc}** by {gc}:\n"
                + "\n".join(f"  **{k}**: {_fmt(v)}" for k, v in result.head(15).items())
            )
            return {"type": "grouped_analytics", "value": result.to_dict(),
                    "formatted_answer": formatted, "confidence": 0.88}

    summary = working[new_col].describe()
    formatted = (
        f"**{desc}**\n"
        f"  Mean: {_fmt(summary['mean'])}, "
        f"Median: {_fmt(summary['50%'])}, "
        f"Range: [{_fmt(summary['min'])}–{_fmt(summary['max'])}]"
    )

    return {
        "type": "compute_result",
        "records": working.head(20).to_dict("records"),
        "new_column": new_col,
        "description": desc,
        "formatted_answer": formatted,
        "confidence": 0.90,
    }


# ══════════════════════════════════════════════════════════════════════════════
#  CLUSTER CAPABILITY  (Cases 21, 25 — behavioral segmentation)
# ══════════════════════════════════════════════════════════════════════════════

@capability_registry.register("cluster")
def handle_cluster(df: pd.DataFrame, params: Dict, context: Dict) -> Dict:
    """
    Simple statistical segmentation using percentile bucketing.
    No ML library required — works with pure pandas.

    Cases:
      21: Spending behaviour classification
      25: Is spending normal for a student? (cohort comparison)
    """
    col_ref = params.get("column")
    params.get("n_clusters", 3)
    label_low = params.get("label_low", "Low")
    label_mid = params.get("label_mid", "Medium")
    label_high = params.get("label_high", "High")
    filters = params.get("filters", [])
    cohort_col = params.get("cohort_col")  # for case 25: compare within a group

    working = df.copy()
    for f in filters:
        fc = _find_col(working, f.get("col", ""))
        if fc:
            working = working[working[fc].astype(str).str.lower() == str(f.get("val","")).lower()]

    col = _find_col(working, col_ref) if col_ref else None
    if col is None:
        for c in working.columns:
            if re.search(r'\b(amount|spending|expense|transaction)\b', c.lower()):
                col = c
                break
        if col is None:
            num_cols = [c for c in working.columns if pd.api.types.is_numeric_dtype(working[c])]
            col = num_cols[0] if num_cols else None

    if col is None:
        return {"type": "error", "response": "No column to cluster on.", "confidence": 0.3}

    nums = pd.to_numeric(working[col], errors="coerce")
    p33, p67 = nums.quantile(0.33), nums.quantile(0.67)

    labels = {label_low: (nums.min(), p33), label_mid: (p33, p67), label_high: (p67, nums.max())}
    working["segment"] = pd.cut(nums, bins=[nums.min()-0.01, p33, p67, nums.max()+0.01],
                                 labels=[label_low, label_mid, label_high])

    # Cohort comparison (Case 25)
    if cohort_col:
        cohort = _find_col(working, cohort_col)
        if cohort:
            result = working.groupby([cohort, "segment"]).size().unstack(fill_value=0)
            formatted = f"**{col}** segments by {cohort}:\n" + result.to_string()
            return {"type": "cluster_result", "formatted_answer": formatted, "confidence": 0.85}

    dist = working["segment"].value_counts().to_dict()
    stats = {
        label: {"count": int((nums >= r[0]) & (nums <= r[1])).sum() if False else 0,
                "range": f"{_fmt(r[0])}–{_fmt(r[1])}"}
        for label, r in labels.items()
    }

    formatted = (
        f"**{col}** segmentation:\n"
        + "\n".join(f"  **{label}** ({r['range']}): {dist.get(label, 0)} records"
                    for label, r in stats.items())
    )

    return {
        "type": "cluster_result",
        "distribution": dist,
        "thresholds": {k: (float(v[0]), float(v[1])) for k, v in labels.items()},
        "column_used": col,
        "formatted_answer": formatted,
        "confidence": 0.85,
    }


# ══════════════════════════════════════════════════════════════════════════════
#  EXPLAIN CAPABILITY  (Cases 36-39 — LLM-powered explanations)
# ══════════════════════════════════════════════════════════════════════════════

@capability_registry.register("explain")
async def handle_explain(df: pd.DataFrame, params: Dict, context: Dict) -> Dict:
    """
    Use LLM to explain patterns, anomalies, and causality.

    Cases:
      36: Balance drop explanation
      37: Spending pattern explanation
      38: Transaction spike cause
      39: Unusual transaction explanation
    """
    explain_type = params.get("explain_type", "pattern")
    col_ref = params.get("column")
    date_col_ref = params.get("date_col")
    question = params.get("question", "What explains this pattern?")

    llm = context.get("llm_service")
    if llm is None:
        return {"type": "explain_result",
                "formatted_answer": "LLM service unavailable for explanation.",
                "confidence": 0.3}

    col = _find_col(df, col_ref) if col_ref else None
    date_col = _find_col(df, date_col_ref) if date_col_ref else None

    # Build context from data
    if col:
        nums = pd.to_numeric(df[col], errors="coerce").dropna()
        stats = {
            "column": col, "mean": round(float(nums.mean()), 2),
            "std": round(float(nums.std()), 2),
            "min": round(float(nums.min()), 2), "max": round(float(nums.max()), 2),
            "count": len(nums),
        }
        if date_col:
            try:
                df_sorted = df.copy()
                df_sorted["__date__"] = pd.to_datetime(df_sorted[date_col], errors="coerce")
                df_sorted = df_sorted.dropna(subset=["__date__"]).sort_values("__date__")
                df_sorted["__val__"] = pd.to_numeric(df_sorted[col], errors="coerce")
                monthly = df_sorted.set_index("__date__")["__val__"].resample("ME").sum()
                stats["monthly_trend"] = {str(k.date()): float(v) for k, v in monthly.tail(6).items()}
            except Exception:
                pass
        data_summary = f"Statistics: {stats}"
    else:
        sample = df.describe().to_string()
        data_summary = f"Data summary:\n{sample}"

    prompt = f"""Analyze this financial data pattern and explain the likely cause.

DATA: {data_summary}
QUESTION: {question}
EXPLAIN TYPE: {explain_type}

Provide a concise, data-driven explanation (2-3 sentences). Focus on patterns visible in the statistics."""

    try:
        response = await llm.generate(prompt, max_tokens=200, timeout=90)
        return {
            "type": "explain_result",
            "explanation": response.strip(),
            "formatted_answer": f"**Analysis:** {response.strip()}",
            "confidence": 0.80,
        }
    except Exception as e:
        return {"type": "explain_result",
                "formatted_answer": f"Could not generate explanation: {e}", "confidence": 0.3}


# ══════════════════════════════════════════════════════════════════════════════
#  TEXT ANSWER  (Case 42 — unsupported queries)
# ══════════════════════════════════════════════════════════════════════════════

@capability_registry.register("text_answer")
def handle_text_answer(df: pd.DataFrame, params: Dict, context: Dict) -> Dict:
    message = params.get("message", "I can answer this from general knowledge.")
    return {"type": "general", "response": message, "confidence": 0.8}


@capability_registry.register("unsupported")
def handle_unsupported(df: pd.DataFrame, params: Dict, context: Dict) -> Dict:
    reason = params.get("reason", "This query requires data not available in the loaded datasets.")
    return {
        "type": "not_supported",
        "response": f"**Cannot answer:** {reason}\n\nTo resolve: {params.get('suggestion', 'Upload relevant dataset or rephrase the question.')}",
        "confidence": 0.99,
    }


logger.info(f"✅ CapabilityRegistry initialized with {len(capability_registry.list_capabilities())} capabilities")
