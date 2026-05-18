import logging
import re
from collections import deque
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Tuple

import pandas as pd

from app.services.schema_intelligence import build_dataset_schema

logger = logging.getLogger(__name__)

_TOKEN_ALIASES = {
    "cust": "customer",
    "client": "customer",
    "member": "customer",
    "user": "customer",
    "acct": "account",
    "acc": "account",
    "txn": "transaction",
    "tx": "transaction",
    "trans": "transaction",
    "inst": "institution",
    "bank": "institution",
    "credit": "institution",
    "union": "institution",
    "merchant": "merchant",
    "vendor": "merchant",
    "profession": "occupation",
    "job": "occupation",
    "fullname": "name",
    "firstname": "name",
    "lastname": "name",
}
_KEY_FILLERS = {
    "id",
    "ids",
    "key",
    "keys",
    "code",
    "codes",
    "number",
    "numbers",
    "num",
    "no",
    "identifier",
    "identifiers",
    "ref",
    "reference",
    "name",
}
_JOINABLE_ROLES = {"ENTITY_ID", "PERSON_NAME", "CATEGORY"}


@dataclass(frozen=True)
class JoinSpec:
    left_source: str
    right_source: str
    left_col: str
    right_col: str
    canonical_key: str
    key_kind: str
    confidence: float


def _tokenize(text: str) -> List[str]:
    text = re.sub(r"([a-z])([A-Z])", r"\1 \2", text)
    text = re.sub(r"[_\-\s]+", " ", text.lower())
    tokens = [tok for tok in re.findall(r"[a-z0-9]+", text) if tok]
    return [_TOKEN_ALIASES.get(tok, tok) for tok in tokens]


def _series_overlap(a: pd.Series, b: pd.Series, limit: int = 500) -> float:
    left = {
        str(v).strip().lower()
        for v in a.dropna().astype(str).head(limit).tolist()
        if str(v).strip().lower() not in {"", "nan", "none", "nat"}
    }
    right = {
        str(v).strip().lower()
        for v in b.dropna().astype(str).head(limit).tolist()
        if str(v).strip().lower() not in {"", "nan", "none", "nat"}
    }
    if not left or not right:
        return 0.0
    return len(left & right) / max(1, min(len(left), len(right)))


def _canonical_key(col: str, role: str) -> Optional[Tuple[str, str]]:
    if role not in _JOINABLE_ROLES:
        return None

    tokens = _tokenize(col)
    if not tokens:
        return None

    if role == "ENTITY_ID" or "id" in tokens or "identifier" in tokens:
        kind = "id"
    elif role == "PERSON_NAME" or "name" in tokens:
        kind = "name"
    else:
        kind = "category"

    entity_tokens = [tok for tok in tokens if tok not in _KEY_FILLERS]
    if kind == "id":
        entity_tokens = [tok for tok in entity_tokens if tok != "identifier"]

    if not entity_tokens:
        return None
    if kind in {"name", "category"} and entity_tokens == ["name"]:
        return None

    canonical = f"{'/'.join(sorted(dict.fromkeys(entity_tokens)))}::{kind}"
    return canonical, kind


def _iter_matching_keys(src_a: Dict, src_b: Dict, schemas: Dict[str, object]) -> Iterable[JoinSpec]:
    schema_a = schemas[src_a["name"]]
    schema_b = schemas[src_b["name"]]
    df_a = src_a["dataframe"]
    df_b = src_b["dataframe"]

    for col_a, profile_a in schema_a.columns.items():
        key_a = _canonical_key(col_a, profile_a.role)
        if key_a is None:
            continue
        for col_b, profile_b in schema_b.columns.items():
            key_b = _canonical_key(col_b, profile_b.role)
            if key_b is None:
                continue
            if key_a[0] != key_b[0]:
                continue

            overlap = _series_overlap(df_a[col_a], df_b[col_b])
            if key_a[1] == "id":
                if overlap < 0.05:
                    continue
                confidence = min(0.99, 0.92 + overlap * 0.07)
            else:
                if overlap < 0.60:
                    continue
                confidence = min(0.95, 0.75 + overlap * 0.20)

            yield JoinSpec(
                left_source=src_a["name"],
                right_source=src_b["name"],
                left_col=col_a,
                right_col=col_b,
                canonical_key=key_a[0],
                key_kind=key_a[1],
                confidence=round(confidence, 3),
            )


class StrictRelationshipGraph:
    """
    Conservative relationship graph used by the grounded pipeline.

    It only approves joins when the datasets expose a shared, semantically aligned
    key with actual value overlap.
    """

    def __init__(self, sources: Optional[List[Dict]] = None, schemas: Optional[Dict[str, object]] = None):
        self._edges: Dict[Tuple[str, str], List[JoinSpec]] = {}
        self._schemas = schemas or {}
        self._source_names: List[str] = []
        if sources:
            self.build(sources, schemas=schemas)

    def build(self, sources: List[Dict], schemas: Optional[Dict[str, object]] = None) -> None:
        self._edges = {}
        self._source_names = [src["name"] for src in sources]
        self._schemas = schemas or {
            src["name"]: build_dataset_schema(src["name"], src["dataframe"])
            for src in sources
        }

        for idx, src_a in enumerate(sources):
            for src_b in sources[idx + 1 :]:
                matches = sorted(
                    _iter_matching_keys(src_a, src_b, self._schemas),
                    key=lambda spec: spec.confidence,
                    reverse=True,
                )
                if not matches:
                    continue
                self._edges[(src_a["name"], src_b["name"])] = matches
                self._edges[(src_b["name"], src_a["name"])] = [
                    JoinSpec(
                        left_source=spec.right_source,
                        right_source=spec.left_source,
                        left_col=spec.right_col,
                        right_col=spec.left_col,
                        canonical_key=spec.canonical_key,
                        key_kind=spec.key_kind,
                        confidence=spec.confidence,
                    )
                    for spec in matches
                ]

        logger.info(
            "[StrictRelationshipGraph] approved %s join pairs",
            len(self._edges) // 2,
        )

    def best_join_key(self, left_source: str, right_source: str) -> Optional[JoinSpec]:
        matches = self._edges.get((left_source, right_source), [])
        return matches[0] if matches else None

    def approved_pairs(self) -> List[JoinSpec]:
        out: List[JoinSpec] = []
        seen = set()
        for (left, right), specs in self._edges.items():
            if (right, left) in seen:
                continue
            seen.add((left, right))
            if specs:
                out.append(specs[0])
        return out

    def can_join(self, left_source: str, right_source: str) -> bool:
        return self.best_join_key(left_source, right_source) is not None

    def join_path(self, source_names: List[str]) -> List[JoinSpec]:
        if len(source_names) <= 1:
            return []

        required = list(dict.fromkeys(source_names))
        if len(required) == 2:
            spec = self.best_join_key(required[0], required[1])
            return [spec] if spec else []

        start = required[0]
        queue = deque([(start, [])])
        visited = {start}

        while queue:
            current, path = queue.popleft()
            covered = {start}
            for edge in path:
                covered.add(edge.left_source)
                covered.add(edge.right_source)
            if all(name in covered for name in required):
                return path

            neighbors = [dst for (src, dst) in self._edges.keys() if src == current]
            for neighbor in neighbors:
                if neighbor in visited:
                    continue
                spec = self.best_join_key(current, neighbor)
                if spec is None:
                    continue
                visited.add(neighbor)
                queue.append((neighbor, path + [spec]))

        return []

    def describe(self) -> str:
        pairs = self.approved_pairs()
        if not pairs:
            return "No approved joins."
        lines = []
        for spec in pairs:
            lines.append(
                f"- {spec.left_source}.{spec.left_col} <-> {spec.right_source}.{spec.right_col} "
                f"({spec.canonical_key}, confidence={spec.confidence})"
            )
        return "\n".join(lines)
