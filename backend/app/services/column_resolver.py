"""
column_resolver.py — Operation Detection & Target Column Resolution
=====================================================================

Extracted from query_service.py (Phase 2 decomposition).
Role: Because there is no LLM to intelligently understand column synonyms, this file uses fuzzy string matching (Levenshtein distance) to guess which column the user is referring to.

Public API:
  detect_operation(ql, source_name) -> str
  detect_target_column(ql, df, op, exclude_cols, source_name, query_embedding) -> str | None

Both functions are pure (no I/O, no LLM calls) and are safe to unit-test in isolation.
"""

import re
import logging

import pandas as pd

logger = logging.getLogger(__name__)

SCHEMA_CACHE_OK = False
_schema_cache = None
try:
    from app.services.schema_cache import schema_cache as _schema_cache_impl
    _schema_cache = _schema_cache_impl
    SCHEMA_CACHE_OK = True
except Exception:
    pass

SEM_OK = False
semantic = None
try:
    from app.services.semantic_service import semantic as _sem
    semantic = _sem
    SEM_OK = True
except ImportError:
    pass

# ═══════════════════════════════════════════════════════════════
#  OPERATION DETECTION
# ═══════════════════════════════════════════════════════════════
def _col_words(col: str) -> set:
    """Split a column name into a set of lowercase words for matching."""
    return set(re.sub(r"[^a-z0-9]", " ", col.lower()).split())


def detect_operation(ql, source_name=None):
    q = ql.lower().strip()

    # Explicit operation keywords — these are language patterns, not domain-specific
    if any(w in q for w in ["how many","count of","number of","no of"]):
        return "count"
    if any(w in q for w in ["average","avg","mean"]):
        return "average"
    if any(w in q for w in ["maximum","max","highest","largest"]):
        return "max"
    if any(w in q for w in ["minimum","min","lowest","smallest"]):
        return "min"
    if any(w in q for w in ["median","middle"]):
        return "median"
    if any(w in q for w in ["sum","add","combined","aggregate"]):
        return "sum"

    if "total" in q:
        # If the query contains a financial/amount word, it's a sum — not a count.
        _SUM_TRIGGER_WORDS = {
            # financial
            "amount", "balance", "salary", "revenue", "cost", "price",
            "income", "value", "payment", "fee", "charge", "spend",
            "expenditure", "profit", "loss", "earning", "wage", "credit",
            "debit", "transaction", "sum", "sales", "turnover", "gross",
            "net", "tax", "discount", "budget", "invoice", "billing",
            "commission", "bonus", "pension", "interest", "dividend",
            "asset", "liability", "equity", "cash", "fund", "capital",
            # HR/ops
            "hours", "days", "units", "qty", "quantity", "stock",
            "inventory", "output", "production", "score", "rate",
        }
        q_tokens = set(re.sub(r"[^a-z0-9 ]", " ", q).split())
        if q_tokens & _SUM_TRIGGER_WORDS:
            return "sum"
        # schema_cache fallback for non-financial "total X" queries
        if source_name and _schema_cache and _schema_cache.has_source(source_name):
            q_emb = embed_query(q)
            ranked = _schema_cache.rank_columns_for_query(
                source_name, q.split(), roles=["measure"], query_embedding=q_emb
            )
            if ranked and ranked[0][1] > 0.5:
                return "sum"
        return "count"

    # ── Temporal extreme — MUST run before the default count/sum fallback ────
    # "latest transaction", "most recent payment", "newest record" → max_date
    # "oldest client", "earliest transaction", "first record" → min_date
    #
    # These queries want a SINGLE RECORD sorted by date — not a count or sum.
    # The _analytics_query handler at the caller already has correct logic for
    # op=="max_date" and op=="min_date" (sort by date column, return top row)
    # but it was never reached because detect_operation never returned those values.
    _MAX_DATE_WORDS = {
        "latest", "most recent", "newest", "recent", "last transaction",
        "last payment", "last record", "last entry", "last purchase",
        "recent transaction", "recent payment", "recent record",
        "till now", "up to now", "so far",
    }
    _MIN_DATE_WORDS = {
        "oldest", "earliest", "first transaction", "first payment",
        "first record", "first entry", "first purchase", "long ago",
    }
    if any(w in q for w in _MAX_DATE_WORDS):
        return "max_date"
    if any(w in q for w in _MIN_DATE_WORDS):
        return "min_date"

    # Default fallback: if query matches a measure column → sum, else count
    if source_name and _schema_cache and _schema_cache.has_source(source_name):
        q_emb = embed_query(q)
        ranked_measures = _schema_cache.rank_columns_for_query(
            source_name, q.split(), roles=["measure"], query_embedding=q_emb
        )
        if ranked_measures and ranked_measures[0][1] > 0.45:
            return "sum"

    return "count"

def detect_target_column(ql, df, op, exclude_cols=None, source_name: str = None,
                          query_embedding=None):
    """
    Find the best numeric column to aggregate.

    v15 UPGRADE (U-5 — Semantic Ranking):
    Passes query_embedding to schema_cache.rank_columns_for_query() for
    combined semantic+lexical scoring. Falls back to pure lexical if no embedding.
    """
    q = ql.lower().strip()
    ec = set(exclude_cols or [])

    # U-3: Build the valid candidate list (filter identifiers)
    if SCHEMA_CACHE_OK and _schema_cache and source_name and _schema_cache.has_source(source_name):
        measure_cols = set(_schema_cache.get_measure_columns(source_name))
        id_cols      = set(_schema_cache.get_id_columns(source_name))
        num_cols = [
            c for c in df.columns
            if pd.api.types.is_numeric_dtype(df[c])
            and c not in ec
            and c not in id_cols
            and (c in measure_cols or c not in id_cols)
        ]
        if not num_cols:
            num_cols = [c for c in df.columns
                        if pd.api.types.is_numeric_dtype(df[c]) and c not in ec and c not in id_cols]
    else:
        num_cols = [c for c in df.columns
                    if pd.api.types.is_numeric_dtype(df[c]) and c not in ec]

    if not num_cols:
        return None
    if len(num_cols) == 1:
        return num_cols[0]

    # ── SYNONYM MAP: business concept → column name keywords ─────────────────
    # Handles: "total sales revenue" → finds SalesAmount, Revenue, TotalSales
    #          "overall profit"      → finds NetProfit, GrossProfit, ProfitMargin
    #          "average salary"      → finds Salary, BaseSalary, MonthlySalary
    _CONCEPT_SYNONYMS = {
        # "total revenue generated" → picks amount, transaction, sales cols first
        "revenue":     {"revenue", "sales", "income", "turnover", "receipts", "gross",
                        "amount", "transaction", "proceeds", "billing"},
        "profit":      {"profit", "net", "earnings", "margin", "income", "gain"},
        "loss":        {"loss", "deficit", "negative", "expense"},
        "sales":       {"sales", "revenue", "amount", "transaction", "sold", "billing"},
        "salary":      {"salary", "wage", "pay", "compensation", "earning", "remuneration", "ctc"},
        "cost":        {"cost", "expense", "expenditure", "spend", "payment", "charge"},
        "balance":     {"balance", "amount", "outstanding", "remaining"},
        "income":      {"income", "salary", "revenue", "earning", "pay"},
        "payment":     {"payment", "amount", "transaction", "paid"},
        "spending":    {"spend", "expense", "cost", "payment", "amount"},
        "expenditure": {"expenditure", "expense", "spend", "cost", "amount"},
        "budget":      {"budget", "allocation", "forecast", "planned"},
        "score":       {"score", "rating", "grade", "points", "rank"},
        "age":         {"age", "years", "dob", "birth"},
        "quantity":    {"quantity", "qty", "units", "count", "stock", "inventory"},
        "price":       {"price", "cost", "rate", "amount", "value"},
        "hours":       {"hours", "time", "duration", "worked"},
        # "generated" / "earned" / "spent" → transaction/amount columns
        "generated":   {"amount","transaction","revenue","sales","earnings","proceeds",
                        "balance","payment","income","salary","credit","debit","value"},
        "earned":      {"amount","salary","revenue","earnings","income","balance","credit"},
        "spent":       {"amount","expense","cost","debit","payment","balance"},
        "amount":      {"amount","transaction","payment","transfer","debit","credit","value","balance"},
        "revenue":     {"revenue","sales","income","amount","transaction","balance","credit",
                        "earning","proceeds","turnover","gross","net","salary"},
        "income":      {"income","salary","revenue","earning","pay","amount","balance","credit"},
        "cash":        {"amount","balance","payment","transaction","credit","debit","cash"},
        "money":       {"amount","balance","payment","salary","income","revenue","credit"},
        "financial":   {"amount","balance","payment","salary","income","revenue","credit"},
    }
    q_tokens = set(re.sub(r"[^a-z0-9 ]", " ", q).split())
    synonym_scored = []
    for concept, synonyms in _CONCEPT_SYNONYMS.items():
        if concept in q_tokens or any(s in q_tokens for s in synonyms):
            for col in num_cols:
                col_words_set = _col_words(col)
                overlap = len(col_words_set & synonyms)
                if not overlap:
                    continue
                score = float(overlap)
                if concept in col_words_set:
                    score += 2.0
                if concept == "balance":
                    if "account" in q_tokens and "account" in col_words_set:
                        score += 3.0
                    if {"credit", "card"} & col_words_set and not ({"credit", "card"} & q_tokens):
                        score -= 2.5
                    if {"loan", "loans", "lending"} & col_words_set and not ({"loan", "loans", "lending"} & q_tokens):
                        score -= 2.0
                synonym_scored.append((score, col, concept))
    if synonym_scored:
        synonym_scored.sort(key=lambda item: item[0], reverse=True)
        top_score, top_col, top_concept = synonym_scored[0]
        second_score = synonym_scored[1][0] if len(synonym_scored) > 1 else float("-inf")
        if top_score >= 1.5 and top_score - second_score >= 0.5:
            logger.info(f"detect_target_column synonym-rank [{top_col}] via concept '{top_concept}'")
            return top_col
    # "average balance" → concept_words = ["balance"]
    # "total credit amount" → concept_words = ["credit", "amount"]
    # This runs BEFORE schema_cache so a direct word match always wins.
    _OP_WORDS = {
        "average","avg","mean","total","sum","count","maximum","minimum",
        "max","min","highest","lowest","how","many","what","is","the",
        "give","me","show","find","get","of","for","a","an",
    }
    concept_tokens = [
        w for w in re.sub(r"[^a-z0-9 ]"," ", q).split()
        if w not in _OP_WORDS and len(w) > 1
    ]
    if concept_tokens:
        # Pass A: exact word match between concept token and column words
        for tok in concept_tokens:
            for col in num_cols:
                if tok in _col_words(col):
                    logger.info(f"detect_target_column concept-match [{col}] via token '{tok}'")
                    return col
        # Pass B: semantic similarity between concept phrase and column name
        if SEM_OK and semantic:
            concept_phrase = " ".join(concept_tokens)
            best_col, best_sc = None, 0.0
            for col in num_cols:
                try:
                    sc = semantic.similarity(concept_phrase, col)
                    # boost if any concept token appears as substring of col
                    if any(t in col.lower() for t in concept_tokens):
                        sc = min(sc + 0.20, 1.0)
                    if sc > best_sc:
                        best_sc = sc
                        best_col = col
                except Exception:
                    pass
            if best_col and best_sc > 0.35:
                logger.info(f"detect_target_column semantic-concept [{best_col}] score={best_sc:.3f}")
                return best_col

    # U-5 + U-4: Combined semantic+lexical ranking via schema_cache
    if SCHEMA_CACHE_OK and _schema_cache and source_name:
        q_words = set(re.sub(r"[^a-z0-9 ]", " ", q).split()) - _COL_RELEVANCE_STOP
        q_words = {w for w in q_words if len(w) > 1}
        # Pass embedding for semantic ranking (None = pure lexical)
        ranked  = _schema_cache.rank_columns_for_query(
            source_name, list(q_words), roles=["measure"],
            query_embedding=query_embedding,
        )
        valid_set = set(num_cols)
        for col, score in ranked:
            if col in valid_set:
                logger.info(f"detect_target_column → [{col}] score={score:.3f} "
                            f"({'semantic+lexical' if query_embedding is not None else 'lexical'})")
                return col

    # Fallback: word overlap scoring
    q_words = set(re.sub(r"[^a-z0-9 ]", " ", q).split()) - _COL_RELEVANCE_STOP
    q_words = {w for w in q_words if len(w) > 1}
    best, bs = None, 0
    for col in num_cols:
        cw = _col_words(col)
        sc = len(q_words & cw)
        if col.lower().replace("_", " ") in q or col.lower() in q:
            sc += 5
        if sc > bs:
            bs = sc
            best = col
    return best or num_cols[0]

# ═══════════════════════════════════════════════════════════════
