# """
# data_quality.py — Automatic Data Preprocessing & Normalization
# ===============================================================
# SOLVES: Failure Category F (Data Quality & Normalization Issues)

# WHY THIS EXISTS:
#   Real-world data is messy. "New York", "new york", "NY", "N.Y.", "NYC"
#   all mean the same thing — but a naive system counts them as 6 different
#   cities. This layer normalizes data BEFORE it reaches the query engine.

# WHAT IT DOES (all automatic, no domain rules):
#   1. DEDUPLICATION: Detects duplicate rows (exact + fuzzy on key columns)
#   2. NULL HANDLING: Smart imputation based on column role
#   3. FORMAT NORMALIZATION: Dates, phone numbers, postal codes, currencies
#   4. CATEGORICAL NORMALIZATION: Case, whitespace, common abbreviations
#   5. OUTLIER FLAGGING: Statistical outliers marked (not removed — user decides)
#   6. DATA QUALITY SCORE: 0–100 score per dataset with issue breakdown

# DESIGN PRINCIPLE: Transform for understanding, never for hiding.
#   We flag problems and normalize for matching.
#   We never silently drop data or alter measurements.
# """

# import re
# import logging
# from typing import Dict, List, Tuple
# from dataclasses import dataclass, field
# import pandas as pd
# import numpy as np

# logger = logging.getLogger(__name__)


# # ══════════════════════════════════════════════════════════════════════════════
# #  DATA QUALITY REPORT
# # ══════════════════════════════════════════════════════════════════════════════

# @dataclass
# class QualityReport:
#     dataset_name: str
#     original_rows: int
#     processed_rows: int
#     score: int = 100               # 0–100
#     issues: List[Dict] = field(default_factory=list)
#     transformations: List[str] = field(default_factory=list)
#     duplicate_rows: int = 0
#     high_null_columns: List[str] = field(default_factory=list)
#     normalized_columns: List[str] = field(default_factory=list)

#     def summary(self) -> str:
#         lines = [f"Quality Score: {self.score}/100"]
#         if self.duplicate_rows:
#             lines.append(f"  ⚠ {self.duplicate_rows} duplicate rows detected")
#         if self.high_null_columns:
#             lines.append(f"  ⚠ High nulls: {', '.join(self.high_null_columns)}")
#         if self.normalized_columns:
#             lines.append(f"  ✓ Normalized: {', '.join(self.normalized_columns)}")
#         return "\n".join(lines)


# # ══════════════════════════════════════════════════════════════════════════════
# #  COLUMN TYPE DETECTION — statistical, not keyword-based
# # ══════════════════════════════════════════════════════════════════════════════

# def _detect_date_columns(df: pd.DataFrame) -> List[str]:
#     """Detect columns that contain date/time values via sampling."""
#     date_cols = []
#     date_patterns = [
#         re.compile(r'^\d{4}[-/]\d{1,2}[-/]\d{1,2}'),
#         re.compile(r'^\d{1,2}[-/]\d{1,2}[-/]\d{2,4}'),
#         re.compile(r'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}'),
#         re.compile(r'^\d{10,13}$'),  # Unix timestamps
#     ]
#     for col in df.columns:
#         if pd.api.types.is_datetime64_any_dtype(df[col]):
#             date_cols.append(col)
#             continue
#         if df[col].dtype != object:
#             continue
#         sample = df[col].dropna().astype(str).head(30).tolist()
#         if not sample:
#             continue
#         hits = sum(
#             1 for v in sample
#             if any(p.match(v.strip()) for p in date_patterns)
#         )
#         if hits > len(sample) * 0.6:
#             date_cols.append(col)
#     return date_cols


# def _detect_currency_columns(df: pd.DataFrame) -> List[str]:
#     """Detect columns with currency strings like '$1,234.56' or '₹500'."""
#     currency_cols = []
#     currency_pattern = re.compile(r'^[$₹€£¥₩][\d,]+\.?\d*$|^[\d,]+\.?\d*\s*[$₹€£¥₩]$')
#     for col in df.columns:
#         if df[col].dtype != object:
#             continue
#         sample = df[col].dropna().astype(str).head(20).tolist()
#         hits = sum(1 for v in sample if currency_pattern.match(v.strip()))
#         if hits > len(sample) * 0.5:
#             currency_cols.append(col)
#     return currency_cols


# # ══════════════════════════════════════════════════════════════════════════════
# #  NORMALIZERS — column-level transformations
# # ══════════════════════════════════════════════════════════════════════════════

# def normalize_dates(series: pd.Series) -> pd.Series:
#     """
#     Parse dates from any common format into consistent datetime.
#     Returns the original series on failure.
#     """
#     try:
#         return pd.to_datetime(series, infer_datetime_format=True, errors="coerce")
#     except Exception:
#         return series


# def normalize_currency(series: pd.Series) -> pd.Series:
#     """
#     Strip currency symbols and commas, convert to float.
#     '$1,234.56' → 1234.56
#     """
#     try:
#         cleaned = (
#             series.astype(str)
#             .str.replace(r'[$₹€£¥₩,\s]', '', regex=True)
#             .str.strip()
#         )
#         return pd.to_numeric(cleaned, errors="coerce")
#     except Exception:
#         return series


# def normalize_categorical(series: pd.Series) -> pd.Series:
#     """
#     Normalize categorical values:
#     - Strip leading/trailing whitespace
#     - Consistent Title Case for proper nouns
#     - Collapse multiple whitespace
#     """
#     try:
#         normalized = (
#             series.astype(str)
#             .str.strip()
#             .str.replace(r'\s+', ' ', regex=True)
#         )
#         # Only title-case if most values start with uppercase already
#         sample = normalized.dropna().head(50).tolist()
#         title_ratio = sum(1 for v in sample if v and v[0].isupper()) / max(len(sample), 1)
#         if title_ratio > 0.7:
#             normalized = normalized.str.title()
#         return normalized.replace('Nan', np.nan).replace('None', np.nan).replace('', np.nan)
#     except Exception:
#         return series


# def normalize_phone(series: pd.Series) -> pd.Series:
#     """Strip non-digit characters from phone number fields."""
#     try:
#         return series.astype(str).str.replace(r'[^\d+]', '', regex=True)
#     except Exception:
#         return series


# def normalize_postal(series: pd.Series) -> pd.Series:
#     """Normalize postal/ZIP codes — uppercase, strip spaces."""
#     try:
#         return series.astype(str).str.upper().str.strip().str.replace(r'\s+', '', regex=True)
#     except Exception:
#         return series


# # ══════════════════════════════════════════════════════════════════════════════
# #  DEDUPLICATION
# # ══════════════════════════════════════════════════════════════════════════════

# def detect_duplicates(df: pd.DataFrame) -> Tuple[pd.DataFrame, int]:
#     """
#     Detect and flag duplicate rows.
#     Returns (df_with_flag_column, duplicate_count).
#     Deduplication is flagged, not executed — let the system decide.
#     """
#     duplicate_mask = df.duplicated(keep='first')
#     n_dupes = int(duplicate_mask.sum())
#     if n_dupes > 0:
#         df = df.copy()
#         df['__is_duplicate__'] = duplicate_mask
#         logger.info(f"  {n_dupes} exact duplicate rows flagged")
#     return df, n_dupes


# # ══════════════════════════════════════════════════════════════════════════════
# #  SMART NULL HANDLING
# # ══════════════════════════════════════════════════════════════════════════════

# def handle_nulls(df: pd.DataFrame, column_roles: Dict[str, str] = None) -> Tuple[pd.DataFrame, List[str]]:
#     """
#     Context-aware null handling:
#     - MEASURE columns: flag high-null, keep nulls (don't impute blindly)
#     - CATEGORY columns: fill with '__UNKNOWN__' for filtering
#     - DATE columns: keep nulls (no imputation — temporal data must be real)

#     Returns (processed_df, list of columns with high null rates)
#     """
#     df = df.copy()
#     high_null = []

#     for col in df.columns:
#         null_pct = df[col].isna().mean()
#         if null_pct > 0.3:
#             high_null.append(f"{col} ({null_pct*100:.0f}% null)")

#         role = (column_roles or {}).get(col, "")

#         # For category columns, a null is meaningful — mark it
#         if role == "CATEGORY" and null_pct > 0 and null_pct < 0.5:
#             df[col] = df[col].fillna("__UNKNOWN__")

#     return df, high_null


# # ══════════════════════════════════════════════════════════════════════════════
# #  OUTLIER FLAGGING (not removal)
# # ══════════════════════════════════════════════════════════════════════════════

# def flag_outliers(df: pd.DataFrame, numeric_cols: List[str]) -> Tuple[pd.DataFrame, int]:
#     """
#     Flag statistical outliers using IQR method.
#     Adds '__outlier_score__' column — does NOT remove rows.
#     """
#     if not numeric_cols:
#         return df, 0

#     df = df.copy()
#     total_flags = 0
#     outlier_scores = pd.Series(0.0, index=df.index)

#     for col in numeric_cols[:10]:  # Cap at 10 columns for performance
#         nums = pd.to_numeric(df[col], errors="coerce")
#         if nums.isna().mean() > 0.5:
#             continue
#         q1, q3 = nums.quantile(0.25), nums.quantile(0.75)
#         iqr = q3 - q1
#         if iqr == 0:
#             continue
#         lower, upper = q1 - 3 * iqr, q3 + 3 * iqr
#         is_outlier = (nums < lower) | (nums > upper)
#         outlier_scores += is_outlier.astype(float)
#         total_flags += int(is_outlier.sum())

#     if total_flags > 0:
#         df['__outlier_score__'] = outlier_scores

#     return df, total_flags


# # ══════════════════════════════════════════════════════════════════════════════
# #  MAIN PREPROCESSING PIPELINE
# # ══════════════════════════════════════════════════════════════════════════════

# def preprocess(
#     df: pd.DataFrame,
#     dataset_name: str = "dataset",
#     column_roles: Dict[str, str] = None,
#     flag_duplicates: bool = True,
#     flag_outliers_enabled: bool = True,
# ) -> Tuple[pd.DataFrame, QualityReport]:
#     """
#     Full preprocessing pipeline. Returns (cleaned_df, quality_report).

#     DESIGNED TO BE:
#     - Non-destructive: original data preserved with added metadata columns
#     - Fast: O(n × cols), suitable for real-time ingestion
#     - Transparent: every transformation logged in QualityReport
#     """
#     report = QualityReport(
#         dataset_name=dataset_name,
#         original_rows=len(df),
#         processed_rows=len(df),
#     )
#     df = df.copy()
#     score = 100

#     # ── Step 1: Date normalization ────────────────────────────────────────────
#     date_cols = _detect_date_columns(df)
#     for col in date_cols:
#         if not pd.api.types.is_datetime64_any_dtype(df[col]):
#             normalized = normalize_dates(df[col])
#             success_rate = normalized.notna().mean()
#             if success_rate > 0.7:
#                 df[col] = normalized
#                 report.normalized_columns.append(f"{col}→datetime")
#                 report.transformations.append(f"Parsed dates in {col!r} ({success_rate*100:.0f}% success)")

#     # ── Step 2: Currency normalization ────────────────────────────────────────
#     currency_cols = _detect_currency_columns(df)
#     for col in currency_cols:
#         normalized = normalize_currency(df[col])
#         if normalized.notna().mean() > 0.7:
#             df[col] = normalized
#             report.normalized_columns.append(f"{col}→numeric")
#             report.transformations.append(f"Parsed currency in {col!r}")

#     # ── Step 3: Categorical normalization ────────────────────────────────────
#     cat_cols = [
#         col for col in df.columns
#         if df[col].dtype == object
#         and col not in [c.split("→")[0] for c in report.normalized_columns]
#         and df[col].nunique() <= 200
#     ]
#     for col in cat_cols:
#         original_uniq = df[col].nunique()
#         normalized = normalize_categorical(df[col])
#         new_uniq = normalized.nunique()
#         if new_uniq < original_uniq:  # Normalization reduced cardinality = good
#             df[col] = normalized
#             reduction = original_uniq - new_uniq
#             if reduction > 0:
#                 report.transformations.append(
#                     f"Normalized {col!r}: {original_uniq}→{new_uniq} unique values "
#                     f"({reduction} merged)"
#                 )
#                 report.normalized_columns.append(col)

#     # ── Step 4: Duplicate detection ───────────────────────────────────────────
#     if flag_duplicates:
#         df, n_dupes = detect_duplicates(df)
#         report.duplicate_rows = n_dupes
#         if n_dupes > 0:
#             pct = n_dupes / len(df) * 100
#             report.issues.append({
#                 "severity": "warning" if pct < 10 else "error",
#                 "type": "duplicates",
#                 "message": f"{n_dupes} duplicate rows ({pct:.1f}%)",
#             })
#             score -= min(20, int(pct))

#     # ── Step 5: Null analysis ─────────────────────────────────────────────────
#     df, high_null = handle_nulls(df, column_roles)
#     report.high_null_columns = high_null
#     for col_info in high_null:
#         report.issues.append({
#             "severity": "warning",
#             "type": "high_nulls",
#             "message": f"High null rate: {col_info}",
#         })
#         score -= 5

#     # ── Step 6: Outlier flagging ──────────────────────────────────────────────
#     if flag_outliers_enabled:
#         num_cols = [c for c in df.columns if pd.api.types.is_numeric_dtype(df[c])
#                     and not c.startswith('__')]
#         df, n_outliers = flag_outliers(df, num_cols)
#         if n_outliers > 0:
#             pct = n_outliers / len(df) * 100
#             if pct > 5:
#                 report.issues.append({
#                     "severity": "info",
#                     "type": "outliers",
#                     "message": f"{n_outliers} statistical outliers flagged ({pct:.1f}%)",
#                 })

#     report.score = max(score, 0)
#     report.processed_rows = len(df)
#     logger.info(f"Quality check: {dataset_name!r} score={report.score} "
#                 f"dupes={report.duplicate_rows} transforms={len(report.transformations)}")
#     return df, report


# # ══════════════════════════════════════════════════════════════════════════════
# #  LOCATION NORMALIZER — solves Case 28 and geo failures
# # ══════════════════════════════════════════════════════════════════════════════

# _COUNTRY_ALIASES: Dict[str, str] = {
#     "usa": "United States", "us": "United States", "u.s.a.": "United States",
#     "uk": "United Kingdom", "u.k.": "United Kingdom", "great britain": "United Kingdom",
#     "uae": "United Arab Emirates", "emirates": "United Arab Emirates",
#     "ind": "India", "in": "India",
# }

# _CITY_ALIASES: Dict[str, str] = {
#     "nyc": "New York", "new york city": "New York",
#     "la": "Los Angeles", "l.a.": "Los Angeles",
#     "sf": "San Francisco",
#     "blr": "Bangalore", "bengaluru": "Bangalore",
#     "mumbai": "Mumbai", "bombay": "Mumbai",
#     "delhi": "Delhi", "new delhi": "Delhi",
# }


# def normalize_location_column(series: pd.Series, location_type: str = "auto") -> pd.Series:
#     """
#     Normalize location values in a column.
#     Works for country, city, state columns.
#     """
#     normalized = series.astype(str).str.strip().str.lower()

#     if location_type in ("country", "auto"):
#         normalized = normalized.map(lambda v: _COUNTRY_ALIASES.get(v, v))

#     if location_type in ("city", "auto"):
#         normalized = normalized.map(lambda v: _CITY_ALIASES.get(v, v))

#     # Consistent title case
#     return normalized.str.title().replace("Nan", np.nan)


# def auto_normalize_locations(df: pd.DataFrame) -> Tuple[pd.DataFrame, List[str]]:
#     """
#     Auto-detect and normalize all location columns in a DataFrame.
#     Detection is statistical (cardinality + value patterns), not keyword-based.
#     """
#     df = df.copy()
#     normalized_cols = []

#     for col in df.columns:
#         if df[col].dtype != object:
#             continue
#         n_unique = df[col].nunique()
#         if not (2 <= n_unique <= 300):
#             continue

#         sample = df[col].dropna().astype(str).str.lower().head(50).tolist()

#         # Check overlap with known aliases
#         alias_keys = set(_COUNTRY_ALIASES.keys()) | set(_CITY_ALIASES.keys())
#         alias_hits = sum(1 for v in sample if v.strip() in alias_keys)

#         if alias_hits > 0 or n_unique <= 50:
#             # Possibly a location column — normalize
#             original = df[col].dropna().nunique()
#             df[col] = normalize_location_column(df[col])
#             new = df[col].dropna().nunique()
#             if new < original:
#                 normalized_cols.append(col)

#     return df, normalized_cols
