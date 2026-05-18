#(Scans strings for words like "above" or "less than").
import re
from typing import List, Optional, Tuple


_GEO_LEVEL_ALIASES = {
    "county": {"county", "counties"},
    "city": {"city", "cities", "town", "towns"},
    "state": {"state", "states", "province", "region"},
    "country": {"country", "countries", "nation"},
    "zip": {"zip", "zipcode", "postal", "postcode"},
    "address": {"address", "street"},
}

_GEO_COLUMN_HINTS = {
    "county": {"county"},
    "city": {"city", "town"},
    "state": {"state", "province", "region"},
    "country": {"country", "nation"},
    "zip": {"zip", "zipcode", "postal", "postcode"},
    "address": {"address", "street"},
}

_BALANCE_FAMILY = {
    "balance",
    "balances",
    "account",
    "accounts",
    "checking",
    "saving",
    "savings",
    "deposit",
    "deposits",
    "loan",
    "loans",
    "lending",
    "credit",
    "card",
}

_GENERIC_BALANCE_QUERY_TOKENS = {
    "balance",
    "balances",
    "account",
    "accounts",
    "customer",
    "customers",
    "client",
    "clients",
    "user",
    "users",
    "average",
    "avg",
    "mean",
    "total",
    "sum",
    "what",
    "which",
    "show",
    "list",
    "how",
    "many",
}


def normalize_text(text: str) -> str:
    normalized = re.sub(r"([a-z])([A-Z])", r"\1 \2", text)
    normalized = re.sub(r"[^a-z0-9 ]", " ", normalized.lower())
    normalized = re.sub(r"\s+", " ", normalized).strip()
    return normalized


def tokenize(text: str) -> set:
    return set(normalize_text(text).split())


def requested_geo_level(query: str) -> Optional[str]:
    words = tokenize(query)
    for level, aliases in _GEO_LEVEL_ALIASES.items():
        if words & aliases:
            return level
    return None


def geo_column_for_level(schema, level: Optional[str]) -> Optional[str]:
    candidates: List[Tuple[float, str]] = []
    for col, cp in schema.columns.items():
        if cp.role != "GEO":
            continue
        col_words = tokenize(col)
        score = 0.0
        if level:
            hints = _GEO_COLUMN_HINTS.get(level, {level})
            if not (col_words & hints):
                continue
            score += 10.0
        score += len(col_words & set().union(*_GEO_LEVEL_ALIASES.values()))
        candidates.append((score, col))
    candidates.sort(key=lambda item: item[0], reverse=True)
    return candidates[0][1] if candidates else None


def geo_value_match_score(query: str, df, schema, level: Optional[str] = None) -> float:
    query_norm = f" {normalize_text(query)} "
    best = 0.0
    for col, cp in schema.columns.items():
        if cp.role != "GEO":
            continue
        col_words = tokenize(col)
        if level:
            hints = _GEO_COLUMN_HINTS.get(level, {level})
            if not (col_words & hints):
                continue

        series = df[col].dropna()
        if series.empty:
            continue

        unique_values = [str(value).strip() for value in series.astype(str).unique().tolist() if str(value).strip()]
        if len(unique_values) > 300:
            continue

        for value in sorted(unique_values, key=lambda item: (-len(item), item.lower())):
            normalized_value = normalize_text(value)
            if len(normalized_value) < 3:
                continue
            if f" {normalized_value} " in query_norm:
                bonus = 7.0 if level else 4.0
                if level and col_words & _GEO_COLUMN_HINTS.get(level, {level}):
                    bonus += 2.0
                best = max(best, bonus)
                break
    return best


def rank_measure_columns(query: str, schema) -> List[Tuple[float, str]]:
    query_words = tokenize(query)
    candidates: List[Tuple[float, str]] = []
    generic_balance_query = "balance" in query_words and not (
        query_words & {"checking", "saving", "savings", "deposit", "deposits", "loan", "loans", "credit", "card", "lending"}
    )

    for col in schema.measure_columns:
        col_words = tokenize(col)
        score = float(len(query_words & col_words) * 2.0)

        if "balance" in query_words:
            if "balance" in col_words:
                score += 6.0
            if "account" in query_words and "account" in col_words:
                score += 6.0
            if "account balance" in normalize_text(col):
                score += 12.0
            if {"credit", "card"} & col_words and not ({"credit", "card"} & query_words):
                score -= 5.0
            if {"loan", "loans", "lending"} & col_words and not ({"loan", "loans", "lending"} & query_words):
                score -= 4.0
            if generic_balance_query and {"deposit", "deposits", "saving", "savings", "checking"} & col_words:
                score += 1.5

        if ("amount" in query_words or "money" in query_words or "spent" in query_words) and (
            "amount" in col_words or "spend" in col_words or "transaction" in col_words
        ):
            score += 6.0
        if "age" in query_words and "age" in col_words:
            score += 6.0
        if "score" in query_words and "score" in col_words:
            score += 5.0

        if score > 0:
            candidates.append((score, col))

    candidates.sort(key=lambda item: item[0], reverse=True)
    return candidates


def balance_clarification_options(query: str, schema) -> Optional[Tuple[str, List[str]]]:
    query_words = tokenize(query)
    if "balance" not in query_words:
        return None

    exact_account_balance = [
        col
        for col in schema.measure_columns
        if {"account", "balance"} <= tokenize(col)
    ]
    if exact_account_balance:
        return None

    ranked = rank_measure_columns(query, schema)
    balance_family_cols = [col for _, col in ranked if tokenize(col) & _BALANCE_FAMILY]
    if len(balance_family_cols) < 2:
        return None

    if query_words & {"checking", "saving", "savings", "deposit", "deposits", "loan", "loans", "credit", "card", "lending"}:
        return None

    ordered = []
    seen = set()
    for col in balance_family_cols:
        if col not in seen:
            ordered.append(col)
            seen.add(col)

    return (
        "Which balance-related measure should I use?",
        ordered[:5],
    )
