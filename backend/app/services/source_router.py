# """
# source_router.py — Domain-aware source selection
# =================================================

# Extracted from query_service.py (was lines ~1496-1793).

# Answers: "Given a natural-language query and a list of loaded data
# sources, which source(s) should we search?"

# Design: non-rule-based, multi-domain
#   - Role signals are derived from schema-cache domain tags and
#     tokenized column names — no hardcoded domain lists.
#   - Semantic embedding (via schema_cache.rank_columns_for_query)
#     is the primary scoring signal
#     lexical signals are fallbacks.
#   - The role-word → signal mapping is a heuristic, not a decision
#     tree — if no role word is found, ALL sources are returned.
#   - New domains are supported by adding entries to _ROLE_SOURCE_SIGNALS
#     (no code changes elsewhere required).
# """
# import re
# import logging
# from typing import List, Optional, Dict

# import pandas as pd

# from app.services.schema_intelligence import build_dataset_schema

# logger = logging.getLogger(__name__)

# # ── Shared service handles (loaded lazily to avoid circular imports) ───────────
# _schema_cache = None
# _embed_fn = None


# def _get_schema_cache():
#     global _schema_cache
#     if _schema_cache is None:
#         try:
#             from app.services.schema_cache import schema_cache as _sc
#             _schema_cache = _sc
#         except Exception:
#             pass
#     return _schema_cache


# def _get_embed_fn():
#     global _embed_fn
#     if _embed_fn is None:
#         try:
#             from app.services.query_service import embed_query
#             _embed_fn = embed_query
#         except Exception:
#             pass
#     return _embed_fn


# # ── Role → signal words ───────────────────────────────────────────────────────
# # Maps query role-words to source-name / schema-domain signals.
# # To support a new domain, add an entry here — no other code needs to change.
# _ROLE_SOURCE_SIGNALS: Dict[str, set] = {
#     # Client / banking
#     "clients":      {"client", "banking", "bank", "customer", "account", "finance", "retail"},
#     "client":       {"client", "banking", "bank", "customer", "account", "finance", "retail"},
#     "customers":    {"client", "banking", "bank", "customer", "account", "finance", "retail"},
#     "customer":     {"client", "banking", "bank", "customer", "account", "finance", "retail"},
#     # FIX Bug-7: "institutions with high account balances" → banking source, not HR
#     "institutions": {"client", "banking", "bank", "customer", "account", "finance", "retail", "institution"},
#     "institution":  {"client", "banking", "bank", "customer", "account", "finance", "retail", "institution"},
#     "balances":     {"client", "banking", "bank", "customer", "account", "finance", "retail"},
#     "balance":      {"client", "banking", "bank", "customer", "account", "finance", "retail"},
#     # Employee / HR
#     "employees": {"employee", "staff", "hr", "payroll", "workforce", "personnel", "emp", "worker"},
#     "employee":  {"employee", "staff", "hr", "payroll", "workforce", "personnel", "emp", "worker"},
#     "staff":     {"employee", "staff", "hr", "payroll", "workforce", "personnel", "emp", "worker"},
#     "workers":   {"employee", "staff", "hr", "payroll", "workforce", "personnel", "emp", "worker"},
#     "worker":    {"employee", "staff", "hr", "payroll", "workforce", "personnel", "emp", "worker"},
#     "joined":    {"employee", "staff", "hr", "payroll", "workforce", "personnel", "emp", "worker"},
#     "hired":     {"employee", "staff", "hr", "payroll", "workforce", "personnel", "emp", "worker"},
#     "hire":      {"employee", "staff", "hr", "payroll", "workforce", "personnel", "emp", "worker"},
#     "onboarded": {"employee", "staff", "hr", "payroll", "workforce", "personnel", "emp", "worker"},
#     # Vendor / supplier
#     "vendors":   {"vendor", "supplier", "partner", "merchant"},
#     "vendor":    {"vendor", "supplier", "partner", "merchant"},
#     "suppliers": {"vendor", "supplier", "partner", "merchant"},
#     "supplier":  {"vendor", "supplier", "partner", "merchant"},
#     # Students
#     "students":  {"student", "pupil", "learner", "academic", "school", "college", "university"},
#     "student":   {"student", "pupil", "learner", "academic", "school", "college", "university"},
# }

# # Columns that are exclusive to banking data — used to exclude HR role matches
# _BANKING_EXCLUSIVE_COLS = {
#     "client id", "clientid", "credit card", "bank loan", "bank deposit",
#     "checking account", "saving account", "foreign currency", "business lending",
#     "loyalty classification", "banking relationship", "investment advisor",
#     "fee structure", "superannuation", "risk weighting", "banking contact",
#     "joined bank",
#     # FIX Bug-7: account balance queries must prefer banking sources, not HR
#     "account balance", "accountbalance", "balance", "account number",
# }

# # Columns that are exclusive to HR/employee data
# _EMPLOYEE_EXCLUSIVE_COLS = {
#     "employee id", "employeeid", "emp id", "empid",
#     "department", "dept", "job title", "jobtitle", "position",
#     "salary", "payroll", "hire date", "hiredate", "joining date",
#     "joiningdate", "dateofjoining", "date of joining",
#     "manager", "supervisor", "performance", "leave balance",
# }

# # Geo/location source name signals
# _GEO_NAME_SIGNALS = {
#     "atm", "location", "branch", "outlet", "kiosk",
#     "address", "geo", "site", "store", "facility",
# }


# def _tokenize_col_name(col: str) -> set:
#     """
#     Split a column name into lowercase tokens.
#     Handles camelCase, underscores, hyphens, and spaces.
#     Example: EmployeeID → {employee, id}
#     """
#     s = re.sub(r'([a-z])([A-Z])', r'\1 \2', col)
#     s = re.sub(r'[_\-]+', ' ', s)
#     return set(s.lower().split())


# def _is_reference_source(src: dict) -> bool:
#     """Return True if src is a geo/location reference dataset (not a people dataset)."""
#     name = src["name"].lower()
#     if any(sig in name for sig in _GEO_NAME_SIGNALS):
#         return True

#     sc = _get_schema_cache()
#     if sc is None or not sc.has_source(src["name"]):
#         return False

#     profile = sc.get_profile(src["name"])
#     if profile is None:
#         return False

#     cols = profile.get("column_profiles", {})
#     geo_cols    = sum(1 for cp in cols.values() if cp.get("role") == "GEO")
#     person_cols = sum(1 for cp in cols.values()
#                       if cp.get("role") in ("PERSON_NAME", "CATEGORY")
#                       and cp.get("semantic_tags", []))
#     return geo_cols >= 2 and person_cols == 0


# def _is_geo_query(ql: str) -> bool:
#     """Return True if the query is asking about geo/location entities."""
#     try:
#         from app.services import grounded_query_router as _router

#         words = _router._tokenize(ql)
#     except Exception:
#         words = set(ql.lower().split())
#     geo_words = {"atm", "atms", "branch", "branches", "outlet", "outlets",
#                  "kiosk", "kiosks", "county", "zip", "postcode", "zipcode", "address"}
#     return bool(words & geo_words)


# def _filter_sources_by_schema_capability(sources: List[dict], ql: str) -> List[dict]:
#     """
#     Generic capability filter driven by inferred schema roles instead of
#     domain-specific source-name signals.
#     """
#     try:
#         from app.services import grounded_query_router as _router

#         requested_entity = _router._requested_entity(_router._tokenize(ql))
#         if not requested_entity:
#             return []

#         filtered = []
#         for src in sources:
#             df = src.get("dataframe")
#             if df is None:
#                 continue
#             schema = build_dataset_schema(src["name"], df)
#             if requested_entity in {"customer", "institution"}:
#                 if _router._pick_entity_column(ql, schema):
#                     filtered.append(src)
#             elif requested_entity == "location":
#                 if any(cp.role == "GEO" for cp in schema.columns.values()):
#                     filtered.append(src)
#             elif requested_entity == "transaction":
#                 if schema.inferred_domain == "transactional" or any(
#                     {"transaction", "payment"} & _router._tokenize(col)
#                     for col in schema.columns
#                 ):
#                     filtered.append(src)
#         return filtered
#     except Exception:
#         return []


# def _source_matches_role_global(src: dict, signals: set) -> bool:
#     """
#     Return True if this source is relevant for the given role signals.

#     Priority order:
#       1. Source name contains a signal word         → True (fast path)
#       2. Schema-cache domain tag matches a signal   → True
#       3. Source has 2+ banking-exclusive columns AND signals are employee signals
#                                                     → False (hard exclusion)
#       4. Tokenised column names contain ≥1 signal   → True
#       5. Source has employee-exclusive columns AND signals are employee signals
#                                                     → True
#       6. Otherwise                                  → False
#     """
#     src_name  = src.get("name", "")
#     name_norm = src_name.lower().replace("_", " ").replace("-", " ")

#     # 1. Name-based match (fast)
#     if any(sig in name_norm for sig in signals):
#         return True

#     # 2. Schema-cache domain/tag match
#     sc = _get_schema_cache()
#     if sc:
#         try:
#             profile = sc.get_profile(src_name)
#             if profile:
#                 domain = (profile.get("domain") or "").lower()
#                 tags   = [t.lower() for t in profile.get("tags", [])]
#                 if any(sig in domain for sig in signals):
#                     return True
#                 if any(sig in tag for sig in signals for tag in tags):
#                     return True
#         except Exception:
#             pass

#     df = src.get("dataframe")
#     if df is None:
#         return False

#     col_names_norm = [c.lower().replace("_", " ").replace("-", " ") for c in df.columns]

#     # 3. Hard exclusion: banking columns → not an HR/employee source
#     _EMPLOYEE_SIGNALS = {"employee", "staff", "hr", "payroll", "workforce",
#                          "personnel", "emp", "worker"}
#     if signals & _EMPLOYEE_SIGNALS:
#         banking_hits = sum(
#             1 for excl in _BANKING_EXCLUSIVE_COLS
#             if any(excl in cn for cn in col_names_norm)
#         )
#         if banking_hits >= 2:
#             return False

#     # 4. Tokenised column-name match (handles camelCase)
#     all_col_tokens: set = set()
#     for col in df.columns:
#         all_col_tokens.update(_tokenize_col_name(col))
#     for cn in col_names_norm:
#         all_col_tokens.add(cn)

#     if sum(1 for sig in signals if sig in all_col_tokens) >= 1:
#         return True

#     # 5. Employee-exclusive column check
#     if signals & _EMPLOYEE_SIGNALS:
#         if sum(1 for excl in _EMPLOYEE_EXCLUSIVE_COLS
#                if any(excl in cn for cn in col_names_norm)) >= 1:
#             return True

#     return False


# def filter_sources_by_role(sources: List[dict], ql: str) -> List[dict]:
#     """
#     Detect a role qualifier in the query and return only matching sources.

#     If NO role qualifier is found → return all sources unchanged.
#     If a qualifier IS found → return only role-matching sources.
#     If the filter would leave 0 sources → fall back to all sources.
#     """
#     generic_filtered = _filter_sources_by_schema_capability(sources, ql)
#     if generic_filtered and len(generic_filtered) < len(sources):
#         logger.info(
#             "[RoleFilter] schema-capability filter kept=%s excluded=%s",
#             [s["name"] for s in generic_filtered],
#             [s["name"] for s in sources if s not in generic_filtered],
#         )
#         return generic_filtered

#     ql_words = set(re.sub(r"[^a-z0-9 ]", " ", ql.lower()).split())

#     matched_role: Optional[str] = None
#     matched_signals: Optional[set] = None
#     for role_word, signals in _ROLE_SOURCE_SIGNALS.items():
#         if role_word in ql_words:
#             matched_role    = role_word
#             matched_signals = signals
#             break

#     if matched_signals is None:
#         return sources  # No role qualifier — full scan

#     filtered = [s for s in sources if _source_matches_role_global(s, matched_signals)]

#     if not filtered:
#         logger.info(
#             f"[RoleFilter] No sources matched role={matched_role!r} — "
#             "falling back to all sources"
#         )
#         return sources

#     excluded = [s["name"] for s in sources if s not in filtered]
#     if excluded:
#         logger.info(
#             f"[RoleFilter] role={matched_role!r} → "
#             f"kept={[s['name'] for s in filtered]} excluded={excluded}"
#         )
#     return filtered


# # Legacy alias used by query_service.py
# _filter_sources_by_role = filter_sources_by_role


# def pick_source(sources: List[dict], ql: str, session_id: Optional[str] = None) -> Optional[dict]:
#     """
#     Select the single best source for a query using a multi-signal scoring approach:
#       1. Semantic column ranking via schema_cache (primary)
#       2. Geo/reference awareness
#       3. Dataset status bias (active > archive > test)
#       4. Literal value overlap with the query text (fallback)
#     """
#     if not sources:
#         return None
#     if len(sources) == 1:
#         return sources[0]

#     embed_fn = _get_embed_fn()
#     sc       = _get_schema_cache()

#     q_lower = ql.lower()
#     q_emb   = embed_fn(ql) if embed_fn else None
#     scores: Dict[str, float] = {}

#     for src in sources:
#         name = src["name"]
#         df   = src["dataframe"]
#         meta = src.get("metadata", {}) or {}
#         score = 0.0

#         # 1. Semantic column ranking
#         if q_emb is not None and sc and sc.has_source(name):
#             ranked = sc.rank_columns_for_query(name, q_lower.split(), query_embedding=q_emb)
#             if ranked:
#                 score += ranked[0][1] * 100

#         # 2. Geo/reference awareness
#         is_geo = _is_geo_query(ql)
#         is_ref = _is_reference_source(src)
#         if is_geo and is_ref:
#             score += 50
#         elif not is_geo and is_ref:
#             score -= 25

#         # 3. Dataset status bias
#         status = meta.get("tag_status", "active")
#         if status == "active":
#             score += 5
#         elif status == "archive":
#             score -= 3
#         elif status == "test":
#             score -= 10

#         # 4. Literal value overlap (fallback for new/unindexed sources)
#         for col in df.columns:
#             if pd.api.types.is_numeric_dtype(df[col]):
#                 continue
#             uniq = [
#                 str(u).strip().lower()
#                 for u in df[col].dropna().unique()
#                 if str(u).strip().lower() not in ("nan", "none", "")
#             ]
#             if len(uniq) <= 100:
#                 for val in uniq:
#                     if len(val) > 2 and val in q_lower:
#                         score += 8

#         scores[name] = score

#     best = max(sources, key=lambda s: (scores.get(s["name"], 0), len(s["dataframe"])))
#     logger.info(f"✅ Source selected: {best['name']} (score={scores.get(best['name'], 0):.1f})")
#     return best
