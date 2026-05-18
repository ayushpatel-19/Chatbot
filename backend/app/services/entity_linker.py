# """
# entity_linker.py — Cross-Dataset Entity Resolution
# ====================================================
# ARCHITECTURE ROLE:


# WHAT IT DOES:
#   1. At ingestion time: profile each dataset, detect likely join keys
#   2. At query time: given a query that needs data from N datasets,
#      find the join path and return a merged DataFrame

# SOLVED PROBLEMS:
#   Case 1:  Customer ↔ Institution: links customer location to branch location
#   Case 2:  Transaction ↔ Demographics: finds CustomerID/Name as join key
#   Case 3:  Institution ↔ Customer ↔ Account: 3-way join path discovery
#   Case 4:  Entity resolution: normalizes name/ID inconsistencies
#   Case 29: Gender ↔ Transactions: demographics join
#   Case 30: Occupation ↔ Transactions: same
#   Case 35: Master customer profile: unifies all customer data

# JOIN KEY DETECTION STRATEGY:
#   1. Column name similarity (CustomerID ↔ CustID ↔ customer_id)
#   2. Data type + cardinality matching (both have ~N unique values of same type)
#   3. Value overlap sampling (10-20% overlap = likely join key)
#   4. Probabilistic: soft matching on name columns when IDs don't match
# """

# import re
# import logging
# from typing import Dict, List, Optional, Tuple
# from difflib import SequenceMatcher
# import pandas as pd

# logger = logging.getLogger(__name__)


# # ══════════════════════════════════════════════════════════════════════════════
# #  COLUMN FINGERPRINTING
# #  Semantic role of a column: ID, NAME, GEO, DATE, MEASURE, CATEGORY
# # ══════════════════════════════════════════════════════════════════════════════

# _ID_PATTERNS = re.compile(
#     r'\b(id|code|key|ref|number|num|no|idx|identifier|account|cust|trans|emp|member)\b',
#     re.I
# )
# _NAME_PATTERNS = re.compile(r'\b(name|fullname|firstname|lastname|client|customer|employee)\b', re.I)
# _GEO_PATTERNS = re.compile(r'\b(lat|latitude|lon|longitude|lng|geo|location|city|state|country|zip|postal)\b', re.I)
# _DATE_PATTERNS = re.compile(r'\b(date|time|timestamp|created|updated|opened|joined|login|dob|birth|year|month)\b', re.I)


# def _col_role(col: str, df: pd.DataFrame) -> str:
#     """Detect semantic role of a column."""
#     col_lower = col.lower()
#     if _GEO_PATTERNS.search(col_lower):
#         return "geo"
#     if _DATE_PATTERNS.search(col_lower):
#         return "date"
#     if _ID_PATTERNS.search(col_lower):
#         return "id"
#     if _NAME_PATTERNS.search(col_lower):
#         return "name"
#     if pd.api.types.is_numeric_dtype(df[col]):
#         return "measure"
#     n_unique = df[col].nunique()
#     if n_unique <= 30:
#         return "category"
#     return "text"


# def _col_fingerprint(col: str, df: pd.DataFrame) -> Dict:
#     """
#     Create a fingerprint for a column: role, dtype, n_unique, sample_values.
#     Used to match columns across datasets.
#     """
#     role = _col_role(col, df)
#     n_unique = df[col].nunique()
#     sample = df[col].dropna().astype(str).head(20).tolist()
#     dtype = "numeric" if pd.api.types.is_numeric_dtype(df[col]) else "text"
#     return {
#         "col": col,
#         "role": role,
#         "dtype": dtype,
#         "n_unique": n_unique,
#         "n_rows": len(df),
#         "sample": sample,
#         "name_normalized": _normalize_col_name(col),
#     }


# def _normalize_col_name(col: str) -> str:
#     """Normalize column name for comparison: lowercase, remove separators."""
#     return re.sub(r'[_\-\s]+', '', col.lower())


# # ══════════════════════════════════════════════════════════════════════════════
# #  JOIN KEY DETECTION
# # ══════════════════════════════════════════════════════════════════════════════

# def _name_similarity(a: str, b: str) -> float:
#     """Lexical similarity between two column names."""
#     na, nb = _normalize_col_name(a), _normalize_col_name(b)
#     if na == nb:
#         return 1.0
#     ratio = SequenceMatcher(None, na, nb).ratio()
#     # Bonus if one contains the other
#     if na in nb or nb in na:
#         ratio = max(ratio, 0.75)
#     return ratio


# def _value_overlap(
#     df_a: pd.DataFrame, col_a: str,
#     df_b: pd.DataFrame, col_b: str,
#     sample_size: int = 300,
# ) -> float:
#     """
#     Estimate fraction of values in col_a that appear in col_b.
#     Uses sampling for performance on large datasets.
#     """
#     try:
#         vals_a = set(df_a[col_a].dropna().astype(str).sample(
#             min(sample_size, len(df_a)), random_state=42
#         ).tolist())
#         vals_b = set(df_b[col_b].dropna().astype(str).tolist())
#         if not vals_a:
#             return 0.0
#         overlap = len(vals_a & vals_b) / len(vals_a)
#         return overlap
#     except Exception:
#         return 0.0


# def detect_join_keys(
#     src_a: Dict,
#     src_b: Dict,
#     min_name_sim: float = 0.7,
#     min_value_overlap: float = 0.05,
# ) -> List[Dict]:
#     """
#     Detect likely join keys between two datasets.

#     Returns list of:
#     {
#       "col_a": str,       # column in src_a
#       "col_b": str,       # column in src_b
#       "confidence": float,  # 0–1
#       "role": str,        # "id" | "name" | "text"
#       "overlap": float,   # value overlap fraction
#     }
#     sorted by confidence descending.
#     """
#     df_a, df_b = src_a["dataframe"], src_b["dataframe"]
#     candidates = []

#     fps_a = [_col_fingerprint(c, df_a) for c in df_a.columns]
#     fps_b = [_col_fingerprint(c, df_b) for c in df_b.columns]

#     for fpa in fps_a:
#         for fpb in fps_b:
#             # Skip cross-dtype matches (ID should match ID, name should match name)
#             if fpa["dtype"] != fpb["dtype"]:
#                 continue
#             # Skip pure measure columns
#             if fpa["role"] == "measure" and fpb["role"] == "measure":
#                 continue

#             name_sim = _name_similarity(fpa["col"], fpb["col"])
#             if name_sim < min_name_sim:
#                 continue

#             # Check value overlap
#             overlap = _value_overlap(df_a, fpa["col"], df_b, fpb["col"])
#             if overlap < min_value_overlap:
#                 continue

#             # Confidence = weighted combination
#             confidence = 0.5 * name_sim + 0.5 * min(overlap * 5, 1.0)

#             candidates.append({
#                 "col_a": fpa["col"],
#                 "col_b": fpb["col"],
#                 "confidence": round(confidence, 3),
#                 "role": fpa["role"],
#                 "overlap": round(overlap, 3),
#                 "src_a": src_a["name"],
#                 "src_b": src_b["name"],
#             })

#     candidates.sort(key=lambda x: x["confidence"], reverse=True)

#     # Deduplicate: keep best match per col_a
#     seen_a = set()
#     deduped = []
#     for c in candidates:
#         if c["col_a"] not in seen_a:
#             deduped.append(c)
#             seen_a.add(c["col_a"])

#     return deduped[:5]


# # ══════════════════════════════════════════════════════════════════════════════
# #  ENTITY RELATIONSHIP GRAPH
# #  Stores discovered relationships between all loaded datasets.
# #  Re-built on each data load (fast — O(N²) datasets).
# # ══════════════════════════════════════════════════════════════════════════════

# class EntityRelationshipGraph:
#     """
#     Maintains a graph of relationships between datasets.
#     Nodes = datasets, Edges = join keys with confidence scores.

#     Usage:
#         graph = EntityRelationshipGraph()
#         graph.build(sources)
#         join_key = graph.best_join_key("transactions", "demographics")
#         path = graph.join_path(["transactions", "demographics", "institutions"])
#     """

#     def __init__(self):
#         self._edges: Dict[Tuple[str, str], List[Dict]] = {}
#         self._source_names: List[str] = []

#     def build(self, sources: List[Dict]) -> None:
#         """Detect all relationships between sources. Call after data load."""
#         self._edges = {}
#         self._source_names = [s["name"] for s in sources]
#         n = len(sources)
#         for i in range(n):
#             for j in range(i + 1, n):
#                 keys = detect_join_keys(sources[i], sources[j])
#                 if keys:
#                     key = (sources[i]["name"], sources[j]["name"])
#                     self._edges[key] = keys
#                     rev_key = (sources[j]["name"], sources[i]["name"])
#                     self._edges[rev_key] = [
#                         {**k, "col_a": k["col_b"], "col_b": k["col_a"],
#                          "src_a": k["src_b"], "src_b": k["src_a"]}
#                         for k in keys
#                     ]
#         logger.info(f"EntityGraph built: {len(self._edges)//2} relationships found")

#     def best_join_key(self, src_a: str, src_b: str) -> Optional[Dict]:
#         """Return the highest-confidence join key between two datasets."""
#         keys = self._edges.get((src_a, src_b), [])
#         return keys[0] if keys else None

#     def join_path(self, source_names: List[str]) -> List[Dict]:
#         """
#         Find join instructions for a list of datasets.
#         Returns list of join steps in execution order.
#         """
#         if len(source_names) <= 1:
#             return []

#         steps = []
#         for i in range(len(source_names) - 1):
#             key = self.best_join_key(source_names[i], source_names[i + 1])
#             if key:
#                 steps.append(key)
#             else:
#                 logger.warning(f"No join key between {source_names[i]!r} and {source_names[i+1]!r}")
#         return steps

#     def find_related_sources(self, source_name: str, min_confidence: float = 0.3) -> List[str]:
#         """Return all datasets that have a confident relationship with source_name."""
#         related = []
#         for (a, b), keys in self._edges.items():
#             if a == source_name and keys and keys[0]["confidence"] >= min_confidence:
#                 related.append(b)
#         return related

#     def get_all_relationships(self) -> List[Dict]:
#         """Return all discovered relationships for display/debugging."""
#         seen = set()
#         result = []
#         for (a, b), keys in self._edges.items():
#             key_str = f"{min(a,b)}::{max(a,b)}"
#             if key_str not in seen and keys:
#                 seen.add(key_str)
#                 result.append({
#                     "source_a": a,
#                     "source_b": b,
#                     "join_key_a": keys[0]["col_a"],
#                     "join_key_b": keys[0]["col_b"],
#                     "confidence": keys[0]["confidence"],
#                     "role": keys[0]["role"],
#                 })
#         return result


# # ══════════════════════════════════════════════════════════════════════════════
# #  MULTI-DATASET JOINER
# #  Executes multi-table joins based on EntityRelationshipGraph.
# # ══════════════════════════════════════════════════════════════════════════════

# def join_sources(
#     sources: List[Dict],
#     source_names: List[str],
#     graph: EntityRelationshipGraph,
#     how: str = "inner",
# ) -> Optional[pd.DataFrame]:
#     """
#     Join multiple datasets using auto-discovered join keys.

#     Args:
#         sources: All loaded sources
#         source_names: Names of datasets to join (in order)
#         graph: Pre-built EntityRelationshipGraph
#         how: 'inner', 'left', 'outer'

#     Returns:
#         Merged DataFrame or None if join is impossible.
#     """
#     source_map = {s["name"]: s["dataframe"] for s in sources}
#     steps = graph.join_path(source_names)

#     if not steps:
#         # Try direct merge if there's only 2 sources with same columns
#         if len(source_names) == 2:
#             df_a = source_map.get(source_names[0])
#             df_b = source_map.get(source_names[1])
#             if df_a is not None and df_b is not None:
#                 common_cols = set(df_a.columns) & set(df_b.columns)
#                 if common_cols:
#                     key = next(iter(common_cols))
#                     return pd.merge(df_a, df_b, on=key, how=how, suffixes=("", f"_{source_names[1]}"))
#         logger.warning(f"Cannot join {source_names}: no join path found")
#         return None

#     # Execute join chain
#     result = source_map.get(source_names[0])
#     if result is None:
#         return None

#     for step in steps:
#         right_df = source_map.get(step["src_b"])
#         if right_df is None:
#             continue

#         col_a = step["col_a"]
#         col_b = step["col_b"]

#         if col_a not in result.columns or col_b not in right_df.columns:
#             logger.warning(f"Join key missing: {col_a} or {col_b}")
#             continue

#         # Normalize join keys for fuzzy matching
#         if result[col_a].dtype == object and right_df[col_b].dtype == object:
#             result = result.copy()
#             right_df = right_df.copy()
#             result["__join_key__"] = result[col_a].astype(str).str.strip().str.lower()
#             right_df["__join_key__"] = right_df[col_b].astype(str).str.strip().str.lower()
#             suffix = f"_{step['src_b']}"
#             result = pd.merge(
#                 result, right_df, on="__join_key__", how=how,
#                 suffixes=("", suffix)
#             ).drop(columns=["__join_key__"])
#         else:
#             suffix = f"_{step['src_b']}"
#             result = pd.merge(
#                 result, right_df,
#                 left_on=col_a, right_on=col_b,
#                 how=how, suffixes=("", suffix)
#             )

#     logger.info(f"Joined {source_names}: result has {len(result)} rows, {len(result.columns)} cols")
#     return result


# # ══════════════════════════════════════════════════════════════════════════════
# #  PROBABILISTIC NAME MATCHING
# #  For case 4: entity resolution when IDs don't exist — match by name similarity
# # ══════════════════════════════════════════════════════════════════════════════

# def probabilistic_name_match(
#     df_a: pd.DataFrame, name_col_a: str,
#     df_b: pd.DataFrame, name_col_b: str,
#     threshold: float = 0.85,
# ) -> pd.DataFrame:
#     """
#     Join two datasets on name columns using fuzzy matching.
#     Use when no ID join key exists (case 4: entity resolution).

#     Returns merged DataFrame with only high-confidence matches.
#     """
#     from difflib import get_close_matches

#     names_b = df_b[name_col_b].dropna().astype(str).tolist()
#     names_b_lower = [n.lower().strip() for n in names_b]
#     b_lookup = {n.lower().strip(): i for i, n in enumerate(names_b)}

#     matched_rows = []
#     for _, row_a in df_a.iterrows():
#         name_a = str(row_a[name_col_a]).lower().strip()
#         if name_a in b_lookup:
#             matched_rows.append((row_a, df_b.iloc[b_lookup[name_a]]))
#         else:
#             close = get_close_matches(name_a, names_b_lower, n=1, cutoff=threshold)
#             if close:
#                 matched_rows.append((row_a, df_b.iloc[b_lookup[close[0]]]))

#     if not matched_rows:
#         return pd.DataFrame()

#     rows = []
#     for ra, rb in matched_rows:
#         merged = {}
#         for k, v in ra.items():
#             merged[k] = v
#         for k, v in rb.items():
#             if k != name_col_b:
#                 merged[k if k not in ra else f"{k}_b"] = v
#         rows.append(merged)

#     return pd.DataFrame(rows)


# # ══════════════════════════════════════════════════════════════════════════════
# #  SINGLETON GRAPH
# # ══════════════════════════════════════════════════════════════════════════════

# _graph_instance = EntityRelationshipGraph()

# def get_entity_graph() -> EntityRelationshipGraph:
#     return _graph_instance
