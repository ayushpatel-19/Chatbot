"""
example_store.py — BM25-backed Few-Shot Example Store
======================================================

Step 4 of the prompt-optimisation plan:
  • Seed from the examples already in _PHASE1_SYSTEM (no cold-start gap)
  • Retrieve top-3 similar examples at query time via BM25 (TF-IDF) over
    query strings — keeps Phase-1 latency unchanged (no GPU, no ChromaDB)
  • Promote new entries automatically when record_feedback(thumbs_up) fires
  • Once the store consistently has matches, drop examples from _PHASE1_SYSTEM

WHY BM25 (not ChromaDB / dense vectors):
  Example retrieval is keyword-rich ("top 5 customers by balance" → needs the
  "top N", "balance", "nlargest" example, not a semantic cousin).  BM25 is
  accurate here and adds zero latency vs a vector round-trip.

Thread-safe: add() and search() both hold _LOCK for the in-memory index.
Persistence: Redis hash keyed "examples:store" (json).  Falls back to an
in-memory dict when Redis is unavailable — the store is re-seeded from
SEED_EXAMPLES on every cold start so it's never empty.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)

# ── Redis (optional) ──────────────────────────────────────────────────────────
try:
    from app.services.session_store import _redis_client as _redis
except Exception:
    _redis = None

_REDIS_KEY = "examples:store"
_TTL       = 60 * 60 * 24 * 90   # 90 days


# ── Seed examples (migrated verbatim from _PHASE1_SYSTEM REPRESENTATIVE EXAMPLES)
# These ship with the code so the store is never empty on first boot.
SEED_EXAMPLES: List[Dict] = [
    {
        "id": "seed_top_n",
        "query": "Top 5 customers by balance",
        "response_type": "data_only",
        "query_pattern": "filter_retrieval",
        "pandas_code": "df = _all_dfs['<varname>']; result = df.nlargest(5, '<balance_col>')",
        "notes": "Use nlargest for top-N by a numeric column.",
    },
    {
        "id": "seed_list_n",
        "query": "List 5 customers",
        "response_type": "data_only",
        "query_pattern": "filter_retrieval",
        "pandas_code": "result = _all_dfs['<varname>'].sample(5)",
        "notes": "No ordering → use .sample(n), NOT .head(n).",
    },
    {
        "id": "seed_name_lookup",
        "query": "Who is Roger Boyd / Find John Smith",
        "response_type": "data_only",
        "query_pattern": "single_lookup",
        "pandas_code": (
            "df=_all_dfs['<varname>']; "
            "result=df[(df['<FirstName>'].str.contains('Roger',case=False,na=False)) "
            "& (df['<LastName>'].str.contains('Boyd',case=False,na=False))]"
        ),
        "notes": "Use str.contains, not ==.  Always parenthesise each comparison before &.",
    },
    {
        "id": "seed_count_filter",
        "query": "How many customers have balance > 65000",
        "response_type": "data_only",
        "query_pattern": "filter_retrieval",
        "pandas_code": "df=_all_dfs['<varname>']; result=int((df['<bal>']>65000).sum())",
        "notes": "",
    },
    {
        "id": "seed_geo_groupby",
        "query": "Institution with most ATMs",
        "response_type": "data_only",
        "query_pattern": "filter_retrieval",
        "pandas_code": (
            "df=_all_dfs['<atm_var>']; "
            "result=df.groupby('<InstCol>').size().reset_index(name='ATM_Count')"
            ".sort_values('ATM_Count',ascending=False).head(1)"
        ),
        "notes": "Single dataset — NOT impossible.  groupby inside ATM dataset only.",
    },
    {
        "id": "seed_duplicates",
        "query": "Duplicate institutions?",
        "response_type": "data_only",
        "query_pattern": "filter_retrieval",
        "pandas_code": (
            "df=_all_dfs['<inst_var>']; "
            "dups=df[df.duplicated(subset=['InstitutionName'],keep=False)]; "
            "result=dups if len(dups)>0 else 'No duplicates found'"
        ),
        "notes": "",
    },
    {
        "id": "seed_impossible_join",
        "query": "Which institutions have customers with balance>70",
        "response_type": "impossible",
        "query_pattern": "filter_retrieval",
        "pandas_code": "",
        "notes": "No join key between institutions and customers → impossible.",
    },
    {
        "id": "seed_impossible_geo_join",
        "query": "Map customers to nearest ATM",
        "response_type": "impossible",
        "query_pattern": "filter_retrieval",
        "pandas_code": "",
        "notes": "No shared key; ATM is GEO-ONLY.",
    },
    {
        "id": "seed_clarify_best",
        "query": "Which institution is the best?",
        "response_type": "clarify",
        "query_pattern": "general",
        "pandas_code": "",
        "notes": "options: Most ATMs, Widest city presence, Most counties covered",
    },
    {
        "id": "seed_suspicious",
        "query": "Which transactions are suspicious?",
        "response_type": "data_then_reason",
        "query_pattern": "filter_retrieval",
        "pandas_code": (
            "df=_all_dfs['<txn_var>']; "
            "result=df.sort_values('TransactionAmount',ascending=False).head(20)"
        ),
        "notes": "reasoning_prompt: Flag amounts >3 std from mean, round-number patterns, rapid-fire bursts.",
    },
    {
        "id": "seed_pattern_analysis",
        "query": "Patterns in customer balances",
        "response_type": "data_then_reason",
        "query_pattern": "aggregate",
        "pandas_code": "",
        "notes": "reasoning_prompt: Describe range, central tendency, clustering.",
    },
    {
        "id": "seed_reason_only",
        "query": "Is Rs500 ATM withdrawal unusual?",
        "response_type": "reason_only",
        "query_pattern": "general",
        "pandas_code": "",
        "notes": "Domain knowledge question → reason_only, no data fetch.",
    },
    {
        "id": "seed_impossible_ml",
        "query": "Predict future balances / Fraud probability per txn / Which bank has highest revenue",
        "response_type": "impossible",
        "query_pattern": "general",
        "pandas_code": "",
        "notes": "No ML model / no revenue column / no ML scores in schema.",
    },
]

# ── BM25 tokeniser (same as bm25_service._tokenize) ──────────────────────────

def _tokenize(text: str) -> List[str]:
    tokens = re.split(r"[^a-zA-Z0-9]", text.lower())
    return [t for t in tokens if t]


# ── In-memory BM25 index ──────────────────────────────────────────────────────

class _BM25Index:
    """Minimal BM25 (Okapi) over example query strings."""

    def __init__(self, docs: List[str]):
        try:
            from rank_bm25 import BM25Okapi
            tokenised = [_tokenize(d) for d in docs]
            self._index = BM25Okapi(tokenised)
            self._docs  = docs
        except ImportError:
            self._index = None
            self._docs  = docs

    def search(self, query: str, top_k: int = 3) -> List[int]:
        """Return indices of top-k docs, best-first."""
        if self._index is None or not self._docs:
            return []
        tokens = _tokenize(query)
        if not tokens:
            return []
        scores = self._index.get_scores(tokens).tolist()
        indexed = sorted(enumerate(scores), key=lambda x: -x[1])
        return [i for i, s in indexed[:top_k] if s > 0.0]


# ── Main Store ────────────────────────────────────────────────────────────────

class ExampleStore:
    """
    Thread-safe, BM25-indexed few-shot example store.

    Public API
    ----------
    search(query, top_k=3) → List[Dict]
        Return top-k most similar examples as formatted strings.
    add(query, plan_dict)
        Persist a new thumbs-up example.
    format_for_prompt(examples) → str
        Render retrieved examples as a prompt block.
    """

    def __init__(self):
        self._lock   = threading.Lock()
        self._store: Dict[str, Dict] = {}   # id → example dict
        self._index: Optional[_BM25Index] = None
        self._dirty  = True                  # rebuild index on next search
        self._loaded = False

    # ── Boot ──────────────────────────────────────────────────────────────────

    def _ensure_loaded(self) -> None:
        """Lazy-load from Redis (or memory) then seed if empty."""
        if self._loaded:
            return
        self._loaded = True
        persisted = self._load_from_redis()
        if not persisted:
            logger.info("[ExampleStore] No persisted store — seeding from SEED_EXAMPLES")
            for ex in SEED_EXAMPLES:
                self._store[ex["id"]] = ex
            self._dirty = True
            self._save_to_redis()
        else:
            # Merge any new seed examples that aren't already stored
            # (handles code updates adding new seeds after initial deploy)
            added = 0
            for ex in SEED_EXAMPLES:
                if ex["id"] not in self._store:
                    self._store[ex["id"]] = ex
                    added += 1
            if added:
                logger.info("[ExampleStore] Merged %d new seed examples", added)
                self._dirty = True
                self._save_to_redis()
        logger.info("[ExampleStore] Loaded %d examples", len(self._store))

    # ── Public: search ────────────────────────────────────────────────────────

    def search(self, query: str, top_k: int = 3) -> List[Dict]:
        """Return up to top_k most similar examples for the given query."""
        with self._lock:
            self._ensure_loaded()
            self._maybe_rebuild_index()
            if self._index is None:
                return []
            examples = list(self._store.values())
            indices  = self._index.search(query, top_k=top_k)
            return [examples[i] for i in indices if i < len(examples)]

    # ── Public: add ───────────────────────────────────────────────────────────

    def add(
        self,
        query: str,
        response_type: str,
        query_pattern: str,
        pandas_code: str = "",
        notes: str = "",
        promoted_from_hash: str = "",
    ) -> str:
        """
        Add a new example (typically from a thumbs-up feedback event).
        Returns the generated example id.
        """
        import hashlib
        ex_id = "usr_" + hashlib.md5(query.encode()).hexdigest()[:12]
        entry = {
            "id":            ex_id,
            "query":         query,
            "response_type": response_type,
            "query_pattern": query_pattern,
            "pandas_code":   pandas_code,
            "notes":         notes,
            "promoted_from": promoted_from_hash,
            "ts":            time.time(),
        }
        with self._lock:
            self._ensure_loaded()
            if ex_id in self._store:
                logger.debug("[ExampleStore] Example already exists: %s", ex_id[:16])
                return ex_id
            self._store[ex_id] = entry
            self._dirty = True
        self._save_to_redis()
        logger.info("[ExampleStore] Added example: %s (from hash=%s)", ex_id[:16], promoted_from_hash[:8] if promoted_from_hash else "")
        return ex_id

    # ── Public: render ────────────────────────────────────────────────────────

    def format_for_prompt(self, examples: List[Dict]) -> str:
        """
        Render retrieved examples as a compact block for injection into
        _build_phase1_prompt.  Returns empty string if no examples.
        """
        if not examples:
            return ""
        lines = ["RETRIEVED EXAMPLES (similar past queries — follow these patterns):"]
        for ex in examples:
            rt   = ex.get("response_type", "?")
            qp   = ex.get("query_pattern", "?")
            q    = ex.get("query", "")
            code = ex.get("pandas_code", "")
            note = ex.get("notes", "")
            line = f'  Q: "{q}" → {rt}, {qp}'
            if code:
                line += f'\n     code: "{code[:120]}{"..." if len(code) > 120 else ""}"'
            if note:
                line += f"\n     note: {note}"
            lines.append(line)
        return "\n".join(lines)

    # ── Stats ─────────────────────────────────────────────────────────────────

    def stats(self) -> Dict:
        with self._lock:
            self._ensure_loaded()
            seeds = sum(1 for k in self._store if k.startswith("seed_"))
            user  = sum(1 for k in self._store if k.startswith("usr_"))
        return {"total": len(self._store), "seed": seeds, "user_promoted": user}

    # ── Internal ──────────────────────────────────────────────────────────────

    def _maybe_rebuild_index(self) -> None:
        """Rebuild BM25 index if store changed. Caller must hold _lock."""
        if not self._dirty:
            return
        docs = [ex.get("query", "") for ex in self._store.values()]
        self._index = _BM25Index(docs) if docs else None
        self._dirty = False

    def _load_from_redis(self) -> bool:
        if _redis is None:
            return False
        try:
            raw = _redis.get(_REDIS_KEY)
            if raw:
                data = json.loads(raw)
                self._store  = {ex["id"]: ex for ex in data if "id" in ex}
                self._dirty  = True
                return bool(self._store)
        except Exception as e:
            logger.warning("[ExampleStore] Redis load failed: %s", e)
        return False

    def _save_to_redis(self) -> None:
        if _redis is None:
            return
        try:
            with self._lock:
                payload = list(self._store.values())
            _redis.setex(_REDIS_KEY, _TTL, json.dumps(payload, default=str))
        except Exception as e:
            logger.warning("[ExampleStore] Redis save failed: %s", e)


# ── Singleton ──────────────────────────────────────────────────────────────────
example_store = ExampleStore()
