"""
schema_cache.py
===============
In-memory Schema Intelligence Cache.

Loads from DB at startup. Updated whenever a new source is ingested.
Provides sub-millisecond lookups at query time — no live DB or DataFrame scans.

Core APIs used by query_service:
  get_column_role(source_name, col)              → "measure" | "identifier" | ...
  get_measure_columns(source_name)               → ["Amount", "Balance", ...]
  get_id_columns(source_name)                    → ["AccountID", "TransactionID", ...]
  get_dimension_columns(source_name)             → ["Type", "Status", "Gender", ...]
  find_value_in_dimensions(source_name, value)   → [(col, actual_value, score), ...]
  rank_columns_for_query(source_name, q_tokens)  → [(col, score), ...]  sorted desc
  is_valid_aggregation_target(source_name, col)  → bool
  get_column_name_tokens(source_name, col)       → ["transaction", "amount", ...]

Design notes:
  - All lookups are O(1) dict access after load
  - find_value_in_dimensions is O(columns × top_values) — pre-indexed, fast
  - rank_columns_for_query is lexical token overlap, zero ML needed
  - Thread-safe reads (dict access is atomic in CPython)
  - No external dependencies beyond stdlib
"""

import re as _re
import logging
import threading
from typing import Dict, List, Optional, Tuple

import numpy as np

logger = logging.getLogger(__name__)

# Global in-memory store: source_name → full profile dict from schema_profiler
_cache: Dict[str, Dict] = {}

# Phase 2: Separate embedding store (numpy arrays, not JSON-serializable)
# source_name → {col_name → np.ndarray}
_emb_cache: Dict[str, Dict[str, np.ndarray]] = {}

# #50 — Write lock: CPython's GIL protects individual dict operations but NOT
# multi-step read-modify-write sequences. Two simultaneous uploads can partially
# overwrite each other's schema profiles in load_source() without this lock.
_write_lock = threading.Lock()


class SchemaCache:
    """
    Fast query-time lookups into pre-computed schema profiles.

    Usage:
        from app.services.schema_cache import schema_cache

        # At startup:
        schema_cache.load_from_db()

        # After ingestion:
        schema_cache.load_source(source_name, profile_dict)

        # At query time:
        roles = schema_cache.get_measure_columns(source_name)
        matches = schema_cache.find_value_in_dimensions(source_name, "credit")
    """

    # ── LOAD / UPDATE ──────────────────────────────────────────────────────────

    def load_source(self, source_name: str, schema_info: Dict) -> None:
        """
        Load or refresh a source profile into the cache.
        Also extracts column embeddings from column_profiles into _emb_cache
        as numpy arrays for fast cosine similarity at query time.
        """
        if "column_profiles" not in schema_info:
            logger.debug(f"⚠️  [{source_name}] No column_profiles — re-ingest to upgrade")
            return

        _cache[source_name] = schema_info

        # Phase 2: extract embeddings into fast numpy store
        emb_map: Dict[str, np.ndarray] = {}
        n_emb = 0
        for col, cp in schema_info.get("column_profiles", {}).items():
            raw = cp.get("embedding")
            if raw and len(raw) > 0:
                try:
                    emb_map[col] = np.array(raw, dtype=np.float32)
                    n_emb += 1
                except Exception:
                    pass

        # #50 — Acquire write lock before updating both cache dicts atomically.
        # Without this lock two concurrent uploads can interleave their writes,
        # leaving _cache and _emb_cache out of sync for a source.
        with _write_lock:
            _cache[source_name]     = schema_info
            _emb_cache[source_name] = emb_map

        n_cols = schema_info.get("column_count", len(schema_info.get("column_profiles", {})))
        n_rows = schema_info.get("row_count", 0)
        logger.info(
            f"📚 SchemaCache loaded [{source_name}]: "
            f"{n_rows:,} rows, {n_cols} cols, "
            f"id={len(schema_info.get('identifier_columns', []))} "
            f"measure={len(schema_info.get('measure_columns', []))} "
            f"dim={len(schema_info.get('dimension_columns', []))} "
            f"embeddings={n_emb}/{n_cols}"
        )

    def load_from_db(self) -> int:
        """
        Load all active source profiles from the database at startup.
        Returns number of sources loaded.
        """
        loaded = 0
        try:
            from app.models.database import SessionLocal, DataSource
            db = SessionLocal()
            try:
                sources = db.query(DataSource).filter(DataSource.is_active).all()
                for src in sources:
                    si = src.schema_info or {}
                    if "column_profiles" in si:
                        self.load_source(src.name, si)
                        loaded += 1
                    else:
                        logger.debug(f"⚠️  [{src.name}] schema_info has no column_profiles (re-ingest to upgrade)")
            finally:
                db.close()
        except Exception as e:
            logger.error(f"❌ SchemaCache.load_from_db failed: {e}")
        logger.info(f"✅ SchemaCache startup: {loaded} sources loaded")
        return loaded

    def invalidate(self, source_name: str) -> None:
        """Remove a source from the cache (e.g., after deletion)."""
        _cache.pop(source_name, None)
        _emb_cache.pop(source_name, None)

    def clear(self) -> None:
        _cache.clear()
        _emb_cache.clear()

    # ── BASIC ACCESSORS ────────────────────────────────────────────────────────

    def has_source(self, source_name: str) -> bool:
        return source_name in _cache

    def all_sources(self) -> List[str]:
        return list(_cache.keys())

    def get_profile(self, source_name: str) -> Optional[Dict]:
        return _cache.get(source_name)

    def get_column_profile(self, source_name: str, col: str) -> Optional[Dict]:
        p = _cache.get(source_name)
        if not p:
            return None
        return p.get("column_profiles", {}).get(col)

    def get_column_role(self, source_name: str, col: str) -> Optional[str]:
        cp = self.get_column_profile(source_name, col)
        return cp["role"] if cp else None

    def get_column_name_tokens(self, source_name: str, col: str) -> List[str]:
        cp = self.get_column_profile(source_name, col)
        return cp.get("name_tokens", []) if cp else []

    def get_id_confidence(self, source_name: str, col: str) -> float:
        cp = self.get_column_profile(source_name, col)
        return float(cp.get("id_confidence", 0.0)) if cp else 0.0

    # ── ROLE LISTS ─────────────────────────────────────────────────────────────

    def get_measure_columns(self, source_name: str) -> List[str]:
        p = _cache.get(source_name)
        return p.get("measure_columns", []) if p else []

    def get_id_columns(self, source_name: str) -> List[str]:
        p = _cache.get(source_name)
        return p.get("identifier_columns", []) if p else []

    def get_dimension_columns(self, source_name: str) -> List[str]:
        p = _cache.get(source_name)
        return p.get("dimension_columns", []) if p else []

    def get_entity_columns(self, source_name: str) -> List[str]:
        p = _cache.get(source_name)
        return p.get("entity_columns", []) if p else []

    def get_temporal_columns(self, source_name: str) -> List[str]:
        p = _cache.get(source_name)
        return p.get("temporal_columns", []) if p else []

    # ── ROLE CHECKS ────────────────────────────────────────────────────────────

    def is_identifier(self, source_name: str, col: str) -> bool:
        """True if column is an identifier (ID, code, UUID, etc.)."""
        cp = self.get_column_profile(source_name, col)
        if not cp:
            return False
        return cp["role"] == "identifier" or cp.get("id_confidence", 0.0) >= 0.85

    def is_measure(self, source_name: str, col: str) -> bool:
        cp = self.get_column_profile(source_name, col)
        return cp["role"] == "measure" if cp else False

    def is_dimension(self, source_name: str, col: str) -> bool:
        cp = self.get_column_profile(source_name, col)
        return cp["role"] == "dimension" if cp else False

    def is_valid_aggregation_target(self, source_name: str, col: str) -> bool:
        """
        Constraint Engine: is this column valid for SUM/AVG/MAX/MIN?
        Only measure columns qualify. Identifiers and dimensions do not.
        If source not in cache, fall back to True (don't block unknown sources).
        """
        if source_name not in _cache:
            return True  # cache miss → permissive fallback
        cp = self.get_column_profile(source_name, col)
        if not cp:
            return True  # unknown column → permissive fallback
        role = cp["role"]
        if role == "measure":
            return True
        if role == "identifier":
            return False  # IDs should never be summed/averaged
        if role == "dimension":
            return False  # categoricals should not be aggregated numerically
        # temporal, entity, text → not aggregatable
        return False

    # ── VALUE MATCHING (the big win — replaces live DataFrame scans) ───────────

    def find_value_in_dimensions(
        self, source_name: str, value: str
    ) -> List[Tuple[str, str, float]]:
        """
        Find all dimension columns that contain a given value.
        Uses pre-indexed top_values — O(columns × top_values), not O(rows).

        This replaces the live DataFrame value scan in find_categorical_filters.

        Returns: list of (column_name, actual_value_in_data, match_score)
        Sorted by score descending. Score: 1.0 = exact, 0.5–0.9 = partial.
        """
        p = _cache.get(source_name)
        if not p:
            return []

        val_lower = str(value).lower().strip()
        results: List[Tuple[str, str, float]] = []

        for col, cp in p.get("column_profiles", {}).items():
            if cp.get("role") != "dimension":
                continue
            for tv in cp.get("top_values", []):
                tv_lower = str(tv).lower().strip()
                if not tv_lower:
                    continue

                if val_lower == tv_lower:
                    # Exact match
                    results.append((col, tv, 1.0))
                elif _re.search(rf'(?<![a-z]){_re.escape(val_lower)}(?![a-z])', tv_lower):
                    score = 0.5 + 0.4 * (len(val_lower) / max(len(tv_lower), 1))
                    results.append((col, tv, round(score, 3)))
                elif _re.search(rf'(?<![a-z]){_re.escape(tv_lower)}(?![a-z])', val_lower):
                    score = 0.4 + 0.4 * (len(tv_lower) / max(len(val_lower), 1))
                    results.append((col, tv, round(score, 3)))

        # Sort by score descending, then deduplicate per column (keep best score)
        seen_cols: Dict[str, float] = {}
        unique: List[Tuple[str, str, float]] = []
        for col, tv, sc in sorted(results, key=lambda x:
            -x[2]):
            if col not in seen_cols or sc > seen_cols[col]:
                seen_cols[col] = sc
                unique = [(c, v, s) for c, v, s in unique if c != col]  # remove old
                unique.append((col, tv, sc))

        return sorted(unique, key=lambda x: -x[2])

    def find_value_across_all_sources(
        self, value: str, source_names: List[str] = None
    ) -> List[Tuple[str, str, str, float]]:
        """
        Find a value across multiple sources.
        Returns: [(source_name, column, actual_value, score), ...]
        """
        sources = source_names or list(_cache.keys())
        all_matches: List[Tuple[str, str, str, float]] = []
        for src_name in sources:
            matches = self.find_value_in_dimensions(src_name, value)
            for col, tv, sc in matches:
                all_matches.append((src_name, col, tv, sc))
        return sorted(all_matches, key=lambda x: -x[3])

    # ── COLUMN RANKING (Phase 2: semantic + lexical combined) ─────────────────

    def has_embeddings(self, source_name: str) -> bool:
        """True if this source has column embeddings loaded."""
        return bool(_emb_cache.get(source_name))

    def rank_columns_semantic(
        self,
        source_name: str,
        query_embedding: np.ndarray,
        roles: Optional[List[str]] = None,
    ) -> List[Tuple[str, float]]:
        """
        Rank columns by cosine similarity to a query embedding vector.
        Uses pre-computed column embeddings stored at ingestion time.

        Returns: [(col_name, cosine_sim), ...] sorted descending.
        cosine_sim range: [-1, 1] (higher = more similar).

        This catches what lexical matching misses:
          "headcount" → "EmployeeCount"
          "turnover"  → "Revenue"
          "wage"      → "Salary"
        """
        emb_map = _emb_cache.get(source_name, {})
        if not emb_map:
            return []

        p = _cache.get(source_name, {})
        profiles = p.get("column_profiles", {})

        # Filter by role if specified
        candidates = {
            col: vec
            for col, vec in emb_map.items()
            if not roles or profiles.get(col, {}).get("role") in roles
        }
        if not candidates:
            return []

        # Stack all column embeddings into a matrix for batch cosine similarity
        cols  = list(candidates.keys())
        vecs  = np.stack([candidates[c] for c in cols], axis=0)  # (n_cols, dim)
        q_vec = query_embedding.reshape(1, -1).astype(np.float32)

        # Cosine similarity: normalize then dot product
        q_norm   = q_vec / (np.linalg.norm(q_vec) + 1e-10)
        v_norms  = vecs / (np.linalg.norm(vecs, axis=1, keepdims=True) + 1e-10)
        sims     = (v_norms @ q_norm.T).flatten()

        results = [(cols[i], float(sims[i])) for i in range(len(cols))]
        return sorted(results, key=lambda x: -x[1])

    def rank_columns_for_query(
        self,
        source_name: str,
        query_tokens: List[str],
        roles: Optional[List[str]] = None,
        query_embedding: Optional[np.ndarray] = None,
        semantic_weight: float = 0.6,
    ) -> List[Tuple[str, float]]:
        """
        Rank columns combining semantic + lexical scores.

        Phase 2 upgrade: if query_embedding provided AND column embeddings exist,
        uses combined score: (semantic_weight × cosine_sim) + ((1-semantic_weight) × lexical).
        Falls back to pure lexical if no embeddings available.

        Lexical scoring:
          base = |overlap(query_tokens, col_tokens)| / |col_tokens|
          bonus = +0.15 for exact token match
          score = min(1.0, base + bonus)

        Semantic scoring:
          cosine similarity between query embedding and column embedding
          Normalized to [0, 1] from [-1, 1] for combination: (sim + 1) / 2

        Combined:
          final = semantic_weight × normalized_cosine + (1-semantic_weight) × lexical
          Only returned if final > 0 (at least one signal present)

        Returns: [(col_name, score), ...] sorted descending.
        """
        p = _cache.get(source_name)
        if not p:
            return []

        q_set = set(str(t).lower() for t in query_tokens if t)

        # ── Lexical scores ────────────────────────────────────────────────────
        lex_scores: Dict[str, float] = {}
        for col, cp in p.get("column_profiles", {}).items():
            if roles and cp.get("role") not in roles:
                continue
            col_tokens = set(cp.get("name_tokens", []))
            if not col_tokens:
                continue
            overlap = q_set & col_tokens
            if overlap:
                base  = len(overlap) / max(len(col_tokens), 1)
                bonus = 0.15 if overlap else 0.0
                lex_scores[col] = min(1.0, base + bonus)

        # ── Semantic scores (if embeddings available) ─────────────────────────
        sem_scores: Dict[str, float] = {}
        if query_embedding is not None:
            for col, sim in self.rank_columns_semantic(source_name, query_embedding, roles=roles):
                # Normalize cosine [-1, 1] to [0, 1]
                sem_scores[col] = (sim + 1.0) / 2.0

        # ── Combine ───────────────────────────────────────────────────────────
        all_cols = set(lex_scores.keys()) | set(sem_scores.keys())
        if not all_cols:
            return []

        results: List[Tuple[str, float]] = []
        have_sem = bool(sem_scores)
        w_sem = semantic_weight if have_sem else 0.0
        w_lex = 1.0 - w_sem

        for col in all_cols:
            sem = sem_scores.get(col, 0.0)
            lex = lex_scores.get(col, 0.0)
            if have_sem:
                combined = w_sem * sem + w_lex * lex
            else:
                combined = lex
            if combined > 0.01:  # threshold to filter noise
                results.append((col, round(combined, 4)))

        return sorted(results, key=lambda x: -x[1])

    def get_top_measure_for_query(
        self, source_name: str, query_tokens: List[str],
        query_embedding: Optional[np.ndarray] = None,
    ) -> Optional[str]:
        """
        Return the single best measure column for a given query.
        Uses combined semantic+lexical ranking if embedding provided.
        """
        ranked = self.rank_columns_for_query(
            source_name, query_tokens, roles=["measure"],
            query_embedding=query_embedding,
        )
        return ranked[0][0] if ranked else None

    # ── CONSTRAINT ENGINE ──────────────────────────────────────────────────────

    def validate_aggregation(
        self, source_name: str, col: str, operation: str
    ) -> Tuple[bool, str]:
        """
        Constraint Engine: validate that an operation is valid on a column.

        Returns: (is_valid, reason_if_invalid)

        Rules (all data-type driven, no domain knowledge):
          SUM/AVG/MAX/MIN   → requires "measure" role
          group_by          → requires "dimension" role
          ID lookup         → requires "identifier" role (or high id_confidence)
        """
        if source_name not in _cache:
            return True, ""  # cache miss → permissive

        cp = self.get_column_profile(source_name, col)
        if not cp:
            return True, ""  # unknown column → permissive

        role = cp["role"]
        op   = operation.lower()

        if op in ("sum", "average", "avg", "max", "min", "median"):
            if role == "measure":
                return True, ""
            if role == "identifier":
                return False, f"Column '{col}' is an identifier — cannot compute {op} of IDs."
            if role == "dimension":
                return False, f"Column '{col}' is categorical — cannot compute {op} of categories."
            return False, f"Column '{col}' (role={role}) is not numeric — cannot compute {op}."

        if op in ("group_by", "distribution", "group_count", "group_sum", "group_average"):
            if role in ("dimension", "entity"):
                return True, ""
            if role == "measure":
                return False, f"Column '{col}' is a continuous measure — group by won't be meaningful."
            return True, ""  # permissive for unknown roles

        return True, ""

    # ── SUMMARY / DEBUG ────────────────────────────────────────────────────────

    def get_source_summary(self, source_name: str) -> Dict:
        p = _cache.get(source_name)
        if not p:
            return {"error": f"Source '{source_name}' not in schema cache"}
        return {
            "source_name":      source_name,
            "row_count":        p.get("row_count", 0),
            "column_count":     p.get("column_count", 0),
            "identifier_cols":  p.get("identifier_columns", []),
            "measure_cols":     p.get("measure_columns", []),
            "dimension_cols":   p.get("dimension_columns", []),
            "entity_cols":      p.get("entity_columns", []),
            "temporal_cols":    p.get("temporal_columns", []),
            "role_summary":     p.get("role_summary", {}),
        }

    def debug_all(self) -> Dict:
        return {src: self.get_source_summary(src) for src in _cache}


# ── Singleton (import this everywhere) ────────────────────────────────────────
schema_cache = SchemaCache()