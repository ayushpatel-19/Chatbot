"""
grounded_query_pipeline.py
The main pipeline stitching together: session context → entity lookup → grounded router → plan execution → response. Handles pagination state, pending clarifications, and follow-up resolution.
"""


import json
import logging
import re
from typing import Dict, List, Optional, Tuple

from app.config import settings
from app.services import grounded_query_router as _router
from app.services.capability_registry import capability_registry
from app.services.grounded_query_router import try_grounded_query
from app.services.id_retrieval import detect_id_in_query
from app.services.llm_budget import RequestLLMBudget
from app.services.plan_executor import PlanExecutor
from app.utils.toon_helpers import to_llm
from app.services.query_frame import build_query_frame
from app.services.query_semantics import geo_column_for_level, geo_value_match_score, requested_geo_level
from app.services.schema_intelligence import build_dataset_schema
from app.services.session_store import (
    clear_active_query_frame,
    clear_pagination_state,
    clear_pending_clarification,
    get_active_query_frame,
    get_pagination_state,
    get_pending_clarification,
    remember,
    remember_last_result,
    set_active_query_frame,
    set_pagination_state,
    set_pending_clarification,
)
from app.services.source_router import filter_sources_by_role
from app.services.strict_relationship_graph import StrictRelationshipGraph

logger = logging.getLogger(__name__)

_TOKEN_ALIASES = {
    "clients": "customer",
    "client": "customer",
    "members": "customer",
    "member": "customer",
    "users": "customer",
    "user": "customer",
    "acct": "account",
    "acc": "account",
    "banks": "institution",
    "bank": "institution",
    "institutions": "institution",
    "branches": "location",
    "branch": "location",
    "atms": "atm",
    "locations": "location",
}

_JOIN_REQUEST_RE = re.compile(
    r"\b(match|join|link|merge|across datasets|cross.dataset|demographic details of|history per|grouped by occupation)\b",
    re.IGNORECASE,
)
_CROSS_DATASET_RE = re.compile(
    r"\b(customer|client|user|demographic).*(transaction|upi|atm|payment)"
    r"|"
    r"\b(transaction|upi|payment).*(customer|client|user|demographic)"
    r"|"
    r"\b(institution|bank|credit union).*(customer|balance|account)"
    r"|"
    r"\b(customer|client).*(institution|bank|credit union)"
    r"|"
    r"\b(atm|branch|location).*(customer|transaction)"
    r"|"
    r"\b(transaction|customer).*(atm|branch|location)",
    re.IGNORECASE,
)
_UNSUPPORTED_RE = re.compile(
    r"\b("
    r"predict|prediction|forecast|future|next month|next balance|revenue|most customers"
    r"|busiest branch|most used atm|net worth|customer satisfaction"
    r"|loan eligibility|fraud probability|probability per transaction"
    r")\b",
    re.IGNORECASE,
)
_CLARIFY_PATTERNS = [
    (
        re.compile(r"\bwhich\s+(institution|bank|credit union)\s+is\s+(the\s+)?(best|top)\b", re.IGNORECASE),
        "What metric should define the best institution?",
        ["Most ATM locations", "Most cities served", "Highest average balance"],
        None,
    ),
    (
        re.compile(r"\b(high.?value|important|key|premium)\s+(customer|client|user)", re.IGNORECASE),
        "What makes a customer high value in your case?",
        ["Highest balance", "Most transactions", "Most recent activity"],
        None,
    ),
    (
        re.compile(r"\b(payment mode statistics|customer transaction summary|show recent activity)\b", re.IGNORECASE),
        "Which dataset, entity, or time range should I use for this summary?",
        ["Use all matching records", "Use a specific customer or ID", "Use the latest 30 days"],
        None,
    ),
    (
        re.compile(
            r"\b(?:single|one)\s+(institution|bank|credit union)\b.*\b(atm|branch|location)"
            r"|"
            r"\b(atm|branch|location)\b.*\b(?:single|one)\s+(institution|bank|credit union)\b",
            re.IGNORECASE,
        ),
        "Which institution should I use for the ATM or location lookup?",
        ["Use a named institution", "Show all institutions instead", "Filter by city or county"],
        "institution_filter",
    ),
]
_EXPLAIN_RE = re.compile(r"\b(why|explain|what caused|cause of|looks unusual and why)\b", re.IGNORECASE)
_ANOMALY_RE = re.compile(r"\b(suspicious|unusual|anomaly|spike|fraud|risk)\b", re.IGNORECASE)
_TREND_RE = re.compile(r"\b(trend|over time|month|monthly|weekly|daily)\b", re.IGNORECASE)
_PROFILE_RE = re.compile(r"\b(pattern|patterns|distribution|spread|profile|observe)\b", re.IGNORECASE)
_TIME_RE = re.compile(r"\b(latest|recent|before|after|between|last \d+ days)\b", re.IGNORECASE)
_LOOKUP_NAME_RE = re.compile(r"\bwho\s+is\s+([a-z][a-z .'-]{1,60})\??$", re.IGNORECASE)
_DETAIL_LOOKUP_NAME_RE = re.compile(
    r"^(?:details?|profile|info(?:rmation)?)\s+(?:of|about|for)?\s*([a-z][a-z .'-]{1,60})\??$",
    re.IGNORECASE,
)
_LOOKUP_ID_RE = re.compile(
    r"\b(?:search|find|lookup|look up|show)\s+(?:by\s+)?(?:id|customer id|account id|transaction id)\s+([a-z0-9._-]+)\b",
    re.IGNORECASE,
)
_NEW_QUERY_RE = re.compile(r"^(who|what|which|show|list|find|get|give|how|why|explain|tell|count)\b", re.IGNORECASE)
_PAGINATION_HINT_RE = re.compile(r"\b(other|next|more|another)\b", re.IGNORECASE)


def _tokenize(text: str) -> set:
    text = re.sub(r"\bcredit unions?\b", "institution", text, flags=re.IGNORECASE)
    text = re.sub(r"([a-z])([A-Z])", r"\1 \2", text)
    text = re.sub(r"[_\-\s]+", " ", text.lower())
    raw_tokens = [tok for tok in re.findall(r"[a-z0-9]+", text) if tok]
    tokens = set()
    for token in raw_tokens:
        token = _TOKEN_ALIASES.get(token, token)
        tokens.add(token)
        if len(token) > 3:
            if token.endswith("ies"):
                singular = token[:-3] + "y"
                tokens.add(_TOKEN_ALIASES.get(singular, singular))
            elif token.endswith("s") and not token.endswith("ss"):
                singular = token[:-1]
                tokens.add(_TOKEN_ALIASES.get(singular, singular))
    return tokens


def _source_score(query: str, source: Dict, schema) -> float:
    q_words = _tokenize(query)
    score = _router._score_source(query, source, schema)
    schema_tokens = set()
    geo_level = requested_geo_level(query)

    for col, profile in schema.columns.items():
        col_tokens = _tokenize(col)
        schema_tokens.update(col_tokens)
        overlap = len(q_words & col_tokens)
        if profile.role == "MEASURE" and overlap:
            score += 1.5

    if "transaction" in q_words and schema.inferred_domain == "transactional":
        score += 5.0
    if "latest" in q_words and schema.time_column:
        score += 3.0
    if {"why", "explain", "pattern"} & q_words and schema.time_column and schema.measure_columns:
        score += 3.5
    if "county" in q_words and "county" in schema_tokens:
        score += 3.0
    if "zip" in q_words and ("zip" in schema_tokens or "zipcode" in schema_tokens):
        score += 3.0
    if geo_level:
        if geo_column_for_level(schema, geo_level):
            score += 6.0
        else:
            # FIX-3: Stronger penalty — prevents non-geo sources from winning
            score -= 15.0
        score += geo_value_match_score(query, source["dataframe"], schema, geo_level)
    else:
        score += geo_value_match_score(query, source["dataframe"], schema)
    return score


def _rank_sources(query: str, sources: List[Dict], schemas: Dict[str, object]) -> List[Tuple[float, Dict]]:
    ranked = [(round(_source_score(query, src, schemas[src["name"]]), 3), src) for src in sources]
    ranked.sort(key=lambda item: item[0], reverse=True)
    return ranked


def _has_data_signal(ranked: List[Tuple[float, Dict]]) -> bool:
    if not ranked:
        return False
    return ranked[0][0] >= 2.0


def _top_candidates(ranked: List[Tuple[float, Dict]], limit: int = 3) -> List[Dict]:
    return [src for _, src in ranked[:limit]]


def _parse_json_object(raw: Optional[str]) -> Optional[dict]:
    if not raw:
        return None
    text = raw.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?", "", text).strip()
        text = re.sub(r"```$", "", text).strip()
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1 or end <= start:
        return None
    try:
        return json.loads(text[start : end + 1])
    except Exception:
        return None


def _extract_date_string(query: str) -> Optional[str]:
    for pattern in (r"\b(\d{4}-\d{2}-\d{2})\b", r"\b(\d{2}/\d{2}/\d{4})\b", r"\b(\d{2}-\d{2}-\d{4})\b"):
        match = re.search(pattern, query)
        if match:
            return match.group(1)
    return None


def _extract_date_range(query: str) -> Optional[Tuple[str, str]]:
    date_pattern = r"(\d{4}-\d{2}-\d{2}|\d{2}/\d{2}/\d{4}|\d{2}-\d{2}-\d{4})"
    patterns = [
        rf"\bfrom\s+{date_pattern}\s+(?:to|through|until|till|-)\s+{date_pattern}\b",
        rf"\bbetween\s+{date_pattern}\s+(?:and|to)\s+{date_pattern}\b",
    ]
    for pattern in patterns:
        match = re.search(pattern, query)
        if match:
            return match.group(1), match.group(2)
    return None


def _summarize_schema(source: Dict, schema) -> str:
    lines = [f"[{source['name']}] rows={len(source['dataframe'])} domain={schema.inferred_domain}"]
    if schema.time_column:
        lines.append(f"  time_column: {schema.time_column}")
    if schema.id_columns:
        lines.append(f"  ids: {', '.join(schema.id_columns[:4])}")
    if schema.measure_columns:
        lines.append(f"  measures: {', '.join(schema.measure_columns[:6])}")
    important_cols = []
    for col, profile in schema.columns.items():
        if profile.role in {"ENTITY_ID", "PERSON_NAME", "DATE", "MEASURE", "CATEGORY", "GEO"}:
            important_cols.append(f"{col} [{profile.role}]")
    if important_cols:
        lines.append("  columns: " + ", ".join(important_cols[:12]))
    return "\n".join(lines)


def _pick_reference_column(query: str, schema) -> Optional[str]:
    q_words = _tokenize(query)
    for col, profile in schema.columns.items():
        if profile.role != "DATE":
            continue
        if q_words & _tokenize(col):
            return col
    if "opening" in q_words:
        for col in schema.columns:
            if "open" in col.lower():
                return col
    if "login" in q_words:
        for col in schema.columns:
            if "login" in col.lower():
                return col
    if "join" in q_words:
        for col in schema.columns:
            if "join" in col.lower():
                return col
    return None


def _clarify_result(
    question: str,
    options: Optional[List[str]] = None,
    query: str = "",
    instruction: str = "Choose an option or rephrase the query.",
    clarification_state: Optional[dict] = None,
) -> dict:
    result = {
        "type": "clarification_needed",
        "question": question,
        "options": options or [],
        "instruction": instruction,
        "original_query": query,
        "response": question,
        "_engine": "grounded_pipeline_clarify",
        "confidence": 0.95,
    }
    if clarification_state:
        result["_clarification_state"] = clarification_state
    return result


def _unsupported_result(reason: str, query: str = "") -> dict:
    return {
        "type": "not_supported",
        "response": reason,
        "_engine": "grounded_pipeline_unsupported",
        "_understanding": query[:120],
        "confidence": 0.98,
    }


def _normalize_executor_result(query: str, result: Dict, plan: Dict) -> Dict:
    rtype = result.get("type", "answer")
    formatted = result.get("formatted_answer") or result.get("response") or ""
    normalized = {
        "type": rtype,
        "response": formatted or result.get("response", ""),
        "formatted_answer": formatted or result.get("response", ""),
        "confidence": result.get("confidence", 0.9),
        "_engine": "grounded_pipeline",
        "_understanding": plan.get("understanding", query[:120]),
    }

    if rtype in {"retrieval", "ranked_list"}:
        normalized["raw_data"] = result.get("records", [])
        normalized["count"] = result.get("count", len(result.get("records", [])))
        normalized["total_found"] = result.get("total_found", normalized["count"])
        if "offset" in result:
            normalized["offset"] = result.get("offset")
        if "limit" in result:
            normalized["limit"] = result.get("limit")
        if not normalized["response"]:
            normalized["response"] = f"Found {normalized['total_found']} matching records."
            normalized["formatted_answer"] = normalized["response"]
    elif rtype in {"analytics", "grouped_analytics", "count", "trend_result", "anomaly_result", "anomaly_check", "score_result", "compute_result", "cluster_result"}:
        normalized["raw_data"] = (
            result.get("records")
            or result.get("value")
            or result.get("trend_data")
            or result.get("score_distribution")
            or result.get("distribution")
        )
        if "count" in result:
            normalized["count"] = result.get("count")
    elif rtype == "single_record":
        normalized["record"] = result.get("record") or (result.get("records") or [{}])[0]
        normalized["raw_data"] = [normalized["record"]] if normalized.get("record") else []
        if not normalized["response"] and normalized.get("record"):
            normalized["response"] = "\n".join(
                f"{k}: {v}" for k, v in list(normalized["record"].items())[:8]
            )
            normalized["formatted_answer"] = normalized["response"]
    elif rtype in {"not_supported", "clarification_needed", "error"}:
        normalized["response"] = result.get("response", formatted)
        normalized["formatted_answer"] = normalized["response"]
    elif rtype == "explain_result":
        normalized["type"] = "analysis"
        normalized["response"] = result.get("explanation") or formatted
        normalized["formatted_answer"] = normalized["response"]

    # FIX-6: Final normalization — ensure every result has standard keys
    # so the frontend never gets a partial/inconsistent structure.
    normalized.setdefault("raw_data", None)
    normalized.setdefault("source_used", result.get("source_used"))
    normalized.setdefault("sources_used", result.get("sources_used") or (
        [result["source_used"]] if result.get("source_used") else []
    ))
    normalized.setdefault("count", 0)

    return normalized


def _build_evidence_prompt(query: str, exec_result: Dict, plan: Dict) -> str:
    evidence = exec_result.get("formatted_answer") or exec_result.get("response") or ""
    if exec_result.get("records"):
        evidence += f"\nRecords: {to_llm(exec_result['records'][:5])}"
    elif exec_result.get("trend_data"):
        evidence += f"\nTrend: {to_llm(exec_result['trend_data'])}"
    elif exec_result.get("value") is not None:
        evidence += f"\nValue: {to_llm(exec_result['value'])}"

    return (
        f"User query: {query}\n\n"
        f"Executed understanding: {plan.get('understanding', query)}\n\n"
        f"Evidence from deterministic execution:\n{evidence}\n\n"
        "Explain the answer using only this evidence. "
        "If the evidence is insufficient, say so plainly. "
        "Keep it under 140 words."
    )


def _build_lookup_result(query: str, sources: List[Dict], schemas: Dict[str, object]) -> Optional[dict]:
    name_match = _LOOKUP_NAME_RE.search(query.strip())
    if not name_match:
        name_match = _DETAIL_LOOKUP_NAME_RE.search(query.strip())
    id_match = _LOOKUP_ID_RE.search(query.strip())
    detected_id = detect_id_in_query(query.strip())
    detail_like_query = bool(re.search(r"\b(details?|detail|profile|info(?:rmation)?|record)\b", query, re.IGNORECASE))
    lookup_by_id = bool(not name_match and (id_match or (detected_id and (detail_like_query or query.strip().lower() == detected_id.lower()))))
    if not name_match and not lookup_by_id:
        return None

    target_value = name_match.group(1).strip() if name_match else (id_match.group(1).strip() if id_match else detected_id.strip())
    op = "contains" if name_match else "equals"

    for source in sources:
        schema = schemas[source["name"]]
        candidate_cols = []
        for col, profile in schema.columns.items():
            if name_match and (profile.role == "PERSON_NAME" or "name" in _tokenize(col)):
                candidate_cols.append(col)
            elif lookup_by_id and profile.role == "ENTITY_ID":
                candidate_cols.append(col)
        if not candidate_cols:
            continue

        for col in candidate_cols:
            raw = capability_registry.execute(
                "retrieve",
                source["dataframe"],
                {
                    "filters": [{"col": col, "op": op, "val": target_value}],
                    "limit": 10,
                },
                {"source_name": source["name"]},
            )
            if raw.get("total_found", 0) <= 0:
                continue

            result = {
                "type": "single_record" if raw.get("total_found") == 1 else "retrieval",
                "response": f"Found {raw.get('total_found', 0)} matching record(s) in {source['name']}.",
                "formatted_answer": f"Found {raw.get('total_found', 0)} matching record(s) in {source['name']}.",
                "raw_data": raw.get("records", []),
                "count": raw.get("count", 0),
                "total_found": raw.get("total_found", 0),
                "source_used": source["name"],
                "_engine": "grounded_lookup",
                "confidence": 0.95,
            }
            if raw.get("total_found") == 1 and raw.get("records"):
                result["record"] = raw["records"][0]
            return result

    return None


class GroundedQueryPipeline:
    def __init__(self, llm_service=None):
        self._llm_service = llm_service

    async def process(self, query: str, sources: List[Dict], session_id: Optional[str] = None) -> Optional[Dict]:
        active_query = query.strip()
        execution_overrides: Dict[str, object] = {}
        if session_id:
            active_query, clarification_overrides, clarification_result = _resume_pending_clarification(
                session_id,
                active_query,
            )
            if clarification_result is not None:
                return _finalize_session_state(session_id, active_query, clarification_result, execution_overrides)
            execution_overrides.update(clarification_overrides)
            if not clarification_overrides:
                active_query, pagination_overrides = _resume_pagination_request(session_id, active_query)
                execution_overrides.update(pagination_overrides)

        ql = active_query.lower()
        if not ql or not sources:
            return None
        is_multi_source_query = bool(_JOIN_REQUEST_RE.search(active_query) or _CROSS_DATASET_RE.search(active_query))

        def _finalize(result: Optional[Dict]) -> Optional[Dict]:
            return _finalize_session_state(session_id, active_query, result, execution_overrides)

        schemas = {
            src["name"]: build_dataset_schema(src["name"], src["dataframe"])
            for src in sources
        }

        early_lookup = _build_lookup_result(active_query, sources, schemas)
        if early_lookup is not None:
            return _finalize(early_lookup)

        scoped_sources = filter_sources_by_role(sources, ql)
        requested_entity = _router._requested_entity(_tokenize(active_query))
        if requested_entity:
            entity_scoped = [
                src
                for src in scoped_sources
                if _router._entity_fit_score(_tokenize(active_query), schemas[src["name"]], requested_entity) > 0
            ]
            if entity_scoped:
                scoped_sources = entity_scoped
        ranking_pool = sources if is_multi_source_query else scoped_sources
        ranked = _rank_sources(ql, ranking_pool, schemas)
        clarify = self._preflight_clarify(active_query)
        if not _has_data_signal(ranked):
            if clarify is not None:
                return _finalize(clarify)
            return None

        candidates = _top_candidates(ranked)
        candidate_schemas = {src["name"]: schemas[src["name"]] for src in candidates}
        relationship_graph = StrictRelationshipGraph(candidates, schemas=candidate_schemas)
        llm_budget = RequestLLMBudget(self._llm_service)

        lookup = _build_lookup_result(active_query, candidates, candidate_schemas)
        if lookup is not None:
            return _finalize(lookup)

        if clarify is not None:
            return _finalize(clarify)

        unsupported = self._preflight_unsupported(active_query, candidates, relationship_graph)
        if unsupported is not None:
            return _finalize(unsupported)

        if not is_multi_source_query:
            direct = try_grounded_query(active_query, candidates, overrides=execution_overrides)
            if direct is not None:
                direct.setdefault("_engine", "grounded_pipeline_direct")
                return _finalize(direct)

        plan = self._build_rule_based_plan(
            active_query,
            candidates,
            candidate_schemas,
            relationship_graph,
            overrides=execution_overrides,
        )
        if plan is None:
            plan = await self._build_llm_plan(
                active_query,
                candidates,
                candidate_schemas,
                relationship_graph,
                llm_budget,
            )

        if plan is None:
            if _JOIN_REQUEST_RE.search(active_query) or _CROSS_DATASET_RE.search(active_query):
                if relationship_graph.approved_pairs():
                    return _finalize(_clarify_result(
                        "Which fields or summary should I return after joining the related datasets?",
                        ["Show matching records", "Show grouped summary", "Show only key columns"],
                        query=active_query,
                    ))
                return _finalize(_unsupported_result(
                    "I cannot safely join the requested datasets because no approved shared key is available.",
                    query=active_query,
                ))
            return _finalize(_clarify_result(
                "Please mention the entity, metric, or time range you want so I can build a grounded plan.",
                ["Specify a customer or ID", "Specify a metric", "Specify a time range"],
                query=active_query,
            ))

        mode = plan.get("mode", "execute")
        if mode == "clarify":
            return _finalize(_clarify_result(
                plan.get("clarification_question", "Could you be more specific?"),
                plan.get("clarification_options", []),
                query=active_query,
                clarification_state=plan.get("_clarification_state"),
            ))
        if mode == "unsupported":
            return _finalize(_unsupported_result(
                plan.get("unsupported_reason", "This query requires unsupported data or relationships."),
                query=active_query,
            ))

        validation_error = self._validate_plan(plan, candidates, candidate_schemas, relationship_graph)
        if validation_error is not None:
            return _finalize(validation_error)

        executor = PlanExecutor(
            candidates,
            llm_service=llm_budget,
            relationship_graph=relationship_graph,
            strict_joins=True,
        )
        exec_result = await executor.execute(plan)
        normalized = _normalize_executor_result(active_query, exec_result, plan)

        if plan.get("needs_explanation") and normalized.get("type") not in {"not_supported", "clarification_needed", "error"}:
            explanation = await llm_budget.generate(
                prompt=_build_evidence_prompt(active_query, exec_result, plan),
                system_prompt=(
                    "You are a grounded analytics explainer. "
                    "Use only the supplied evidence. "
                    "Do not invent missing facts or relationships."
                ),
                max_tokens=220,
                timeout=min(20, settings.LLM_TIMEOUT),
                ctx=min(4096, settings.LLM_CTX_WINDOW),
                purpose="explain",
            )
            if explanation and explanation.strip():
                normalized = {
                    "type": "analysis",
                    "response": explanation.strip(),
                    "formatted_answer": explanation.strip(),
                    "raw_data": normalized.get("raw_data"),
                    "_engine": "grounded_pipeline_explain",
                    "_understanding": plan.get("understanding", query[:120]),
                    "confidence": max(0.82, normalized.get("confidence", 0.9) - 0.03),
                }

        normalized["sources_used"] = plan.get("sources_used") or [src["name"] for src in candidates[:2]]
        normalized["llm_budget"] = llm_budget.usage_summary()
        return _finalize(normalized)

    def _preflight_unsupported(
        self,
        query: str,
        candidates: List[Dict],
        relationship_graph: StrictRelationshipGraph,
    ) -> Optional[dict]:
        if _UNSUPPORTED_RE.search(query):
            return _unsupported_result(
                "This question asks for predictive, usage, or unavailable business data that is not grounded in the loaded datasets.",
                query=query,
            )

        if _CROSS_DATASET_RE.search(query) or _JOIN_REQUEST_RE.search(query):
            if len(candidates) < 2:
                return _unsupported_result(
                    "The query implies multiple datasets, but only one relevant dataset was found.",
                    query=query,
                )
            if not relationship_graph.approved_pairs():
                return _unsupported_result(
                    "I cannot answer this safely because the relevant datasets do not share an approved join key.",
                    query=query,
                )
        return None

    def _preflight_clarify(self, query: str) -> Optional[dict]:
        for pattern, question, options, kind in _CLARIFY_PATTERNS:
            if pattern.search(query):
                clarification_state = None
                if kind:
                    clarification_state = {
                        "kind": kind,
                        "base_query": query,
                        "question": question,
                        "options": options,
                    }
                return _clarify_result(
                    question,
                    options,
                    query=query,
                    clarification_state=clarification_state,
                )
        return None

    def _build_rule_based_plan(
        self,
        query: str,
        candidates: List[Dict],
        schemas: Dict[str, object],
        relationship_graph: StrictRelationshipGraph,
        overrides: Optional[Dict[str, object]] = None,
    ) -> Optional[dict]:
        best = candidates[0]
        schema = schemas[best["name"]]
        ql = query.lower()
        overrides = overrides or {}
        measure_override = overrides.get("measure_col")
        measure_clarify = None if measure_override else _router._measure_clarification(ql, schema)
        if measure_clarify is not None:
            question, options = measure_clarify
            return {
                "mode": "clarify",
                "understanding": f"The requested metric is ambiguous in {best['name']}.",
                "clarification_question": question,
                "clarification_options": options,
                "sources_used": [best["name"]],
                "_clarification_state": {
                    "kind": "measure_selection",
                    "base_query": query,
                    "question": question,
                    "options": options,
                },
            }
        filters = _router._extract_filters(ql, best["dataframe"], schema)
        limit = int(overrides.get("limit") or _router._extract_result_limit(ql, default=25))
        offset = max(0, int(overrides.get("offset", 0) or 0))
        measure_col = measure_override or _router._pick_measure_column(ql, schema)
        group_col = _router._pick_group_column(ql, schema)
        requested_entity = _router._requested_entity(_tokenize(query))
        entity_col = _router._pick_entity_column(ql, schema)
        date_range = _extract_date_range(ql)
        execution_filters = _router._with_required_entity_filters(filters, requested_entity, entity_col)

        if schema.time_column and _TIME_RE.search(ql):
            if "latest" in ql:
                return {
                    "mode": "execute",
                    "understanding": f"Return the latest record from {best['name']}.",
                    "steps": [
                        {
                            "id": "step1",
                            "op": "time_filter",
                            "params": {
                                "source": best["name"],
                                "date_col": schema.time_column,
                                "window": "latest",
                            },
                            "output_as": "result",
                        }
                    ],
                    "sources_used": [best["name"]],
                }

            if "recent" in ql:
                days_match = re.search(r"last\s+(\d+)\s+days", ql)
                n_days = int(days_match.group(1)) if days_match else 30
                return {
                    "mode": "execute",
                    "understanding": f"Return recent records from {best['name']}.",
                    "steps": [
                        {
                            "id": "step1",
                            "op": "time_filter",
                            "params": {
                                "source": best["name"],
                                "date_col": schema.time_column,
                                "window": "last_N_days",
                                "n_days": n_days,
                            },
                            "output_as": "result",
                        }
                    ],
                    "sources_used": [best["name"]],
                }

            reference_col = _pick_reference_column(ql, schema)
            if reference_col and ("before" in ql or "after" in ql):
                return {
                    "mode": "execute",
                    "understanding": f"Compare {schema.time_column} with {reference_col} in {best['name']}.",
                    "steps": [
                        {
                            "id": "step1",
                            "op": "time_filter",
                            "params": {
                                "source": best["name"],
                                "date_col": schema.time_column,
                                "window": "before_reference" if "before" in ql else "after",
                                "reference_col": reference_col,
                            },
                            "output_as": "result",
                        }
                    ],
                    "sources_used": [best["name"]],
                }

            explicit_date = _extract_date_string(ql)
            if explicit_date and ("before" in ql or "after" in ql):
                return {
                    "mode": "execute",
                    "understanding": f"Filter {best['name']} by {schema.time_column} around {explicit_date}.",
                    "steps": [
                        {
                            "id": "step1",
                            "op": "time_filter",
                            "params": {
                                "source": best["name"],
                                "date_col": schema.time_column,
                                "window": "before" if "before" in ql else "after",
                                "reference_date": explicit_date,
                            },
                            "output_as": "result",
                        }
                    ],
                    "sources_used": [best["name"]],
                }

        if schema.time_column and date_range and measure_col and _router._looks_like_numeric_aggregate(ql):
            return {
                "mode": "execute",
                "understanding": f"Filter {best['name']} to the requested date range and aggregate {measure_col}.",
                "steps": [
                    {
                        "id": "step1",
                        "op": "time_filter",
                        "params": {
                            "source": best["name"],
                            "date_col": schema.time_column,
                            "window": "between",
                            "reference_start": date_range[0],
                            "reference_end": date_range[1],
                        },
                        "output_as": "filtered_by_date",
                    },
                    {
                        "id": "step2",
                        "op": "aggregate",
                        "params": {
                            "source": "filtered_by_date",
                            "operation": _router._extract_numeric_aggregation(ql),
                            "column": measure_col,
                            "filters": execution_filters,
                        },
                        "output_as": "result",
                    },
                ],
                "sources_used": [best["name"]],
            }

        if filters and _router._looks_like_filtered_count(ql):
            return {
                "mode": "execute",
                "understanding": f"Count rows in {best['name']} that match the requested filters.",
                "steps": [
                    {
                        "id": "step1",
                        "op": "aggregate",
                        "params": {
                            "source": best["name"],
                            "operation": "count",
                            "filters": execution_filters,
                        },
                        "output_as": "result",
                    }
                ],
                "sources_used": [best["name"]],
            }

        if measure_col and _router._looks_like_numeric_aggregate(ql):
            return {
                "mode": "execute",
                "understanding": f"Compute {_router._extract_numeric_aggregation(ql)} of {measure_col} in {best['name']}.",
                "steps": [
                    {
                        "id": "step1",
                        "op": "aggregate",
                        "params": {
                            "source": best["name"],
                            "operation": _router._extract_numeric_aggregation(ql),
                            "column": measure_col,
                            "filters": execution_filters,
                        },
                        "output_as": "result",
                    }
                ],
                "sources_used": [best["name"]],
            }

        if measure_col and _router._looks_like_numeric_rank(ql):
            if requested_entity and entity_col is None:
                return None
            return {
                "mode": "execute",
                "understanding": f"Rank rows in {best['name']} by {measure_col}.",
                "steps": [
                    {
                        "id": "step1",
                        "op": "rank",
                        "params": {
                            "source": best["name"],
                            "column": measure_col,
                            "n": limit,
                            "order": _router._extract_sort_order(ql),
                            "filters": execution_filters,
                        },
                        "output_as": "result",
                    }
                ],
                "sources_used": [best["name"]],
            }

        if measure_col and _ANOMALY_RE.search(ql):
            number_match = re.search(r"\b(\d+(?:\.\d+)?)\b", ql)
            params = {
                "source": best["name"],
                "column": measure_col,
                "filters": execution_filters,
            }
            if number_match and ("is" in ql or "check" in ql):
                params["check_value"] = float(number_match.group(1))
            return {
                "mode": "execute",
                "understanding": f"Run anomaly detection on {measure_col} in {best['name']}.",
                "steps": [
                    {
                        "id": "step1",
                        "op": "anomaly",
                        "params": params,
                        "output_as": "result",
                    }
                ],
                "needs_explanation": bool(_EXPLAIN_RE.search(ql) or "why" in ql),
                "sources_used": [best["name"]],
            }

        if measure_col and _PROFILE_RE.search(ql) and not _TREND_RE.search(ql):
            return {
                "mode": "execute",
                "understanding": f"Profile the distribution of {measure_col} in {best['name']}.",
                "steps": [
                    {
                        "id": "step1",
                        "op": "profile",
                        "params": {
                            "source": best["name"],
                            "column": measure_col,
                            "filters": execution_filters,
                        },
                        "output_as": "result",
                    }
                ],
                "needs_explanation": True,
                "sources_used": [best["name"]],
            }

        if measure_col and schema.time_column and (_TREND_RE.search(ql) or _EXPLAIN_RE.search(ql)):
            period = "month"
            if "week" in ql or "weekly" in ql:
                period = "week"
            elif "day" in ql or "daily" in ql:
                period = "day"
            return {
                "mode": "execute",
                "understanding": f"Analyze the {measure_col} trend in {best['name']}.",
                "steps": [
                    {
                        "id": "step1",
                        "op": "trend",
                        "params": {
                            "source": best["name"],
                            "date_col": schema.time_column,
                            "value_col": measure_col,
                            "period": period,
                            "filters": execution_filters,
                        },
                        "output_as": "result",
                    }
                ],
                "needs_explanation": True,
                "sources_used": [best["name"]],
            }

        if group_col and measure_col and any(term in ql for term in ("statistics", "breakdown", "distribution")):
            return {
                "mode": "execute",
                "understanding": f"Aggregate {measure_col} by {group_col} in {best['name']}.",
                "steps": [
                    {
                        "id": "step1",
                        "op": "aggregate",
                        "params": {
                            "source": best["name"],
                            "operation": "count" if "count" in ql or "statistics" in ql else "sum",
                            "column": measure_col,
                            "group_by_col": group_col,
                            "filters": execution_filters,
                        },
                        "output_as": "result",
                    }
                ],
                "sources_used": [best["name"]],
                }

        if len(candidates) >= 2 and relationship_graph.approved_pairs() and (_JOIN_REQUEST_RE.search(ql) or _CROSS_DATASET_RE.search(ql)):
            left = candidates[0]["name"]
            right = candidates[1]["name"]
            join_spec = relationship_graph.best_join_key(left, right)
            if join_spec:
                retrieval_params = {"source": "joined", "limit": limit, "offset": offset}
                if filters:
                    retrieval_params["filters"] = filters
                return {
                    "mode": "execute",
                    "understanding": f"Join {left} and {right} using the approved key {join_spec.left_col}.",
                    "steps": [
                        {
                            "id": "step1",
                            "op": "join",
                            "params": {
                                "left": left,
                                "right": right,
                                "how": "inner",
                                "on_left": join_spec.left_col,
                                "on_right": join_spec.right_col,
                            },
                            "output_as": "joined",
                        },
                        {
                            "id": "step2",
                            "op": "retrieve",
                            "params": retrieval_params,
                            "output_as": "result",
                        },
                    ],
                    "sources_used": [left, right],
                }

        return None

    async def _build_llm_plan(
        self,
        query: str,
        candidates: List[Dict],
        schemas: Dict[str, object],
        relationship_graph: StrictRelationshipGraph,
        llm_budget: RequestLLMBudget,
    ) -> Optional[dict]:
        schema_summary = "\n\n".join(
            _summarize_schema(src, schemas[src["name"]]) for src in candidates
        )
        allowed_ops = ", ".join(
            ["retrieve", "filter", "aggregate", "rank", "time_filter", "anomaly", "trend", "profile", "compute", "join"]
        )
        prompt = f"""
Return ONLY valid JSON.

You are building a grounded data plan.

Rules:
- Use only these operations: {allowed_ops}
- Use only these datasets and columns.
- Prefer one dataset when possible.
- Use join only when the join appears in APPROVED_JOINS.
- If the question is vague, return mode="clarify".
- If the required data or join is unavailable, return mode="unsupported".
- Do not invent columns, metrics, or relationships.
- Keep the plan short and deterministic.

DATASETS:
{schema_summary}

APPROVED_JOINS:
{relationship_graph.describe()}

JSON schema:
{{
  "mode": "execute|clarify|unsupported",
  "understanding": "short explanation",
  "clarification_question": "optional",
  "clarification_options": ["optional"],
  "unsupported_reason": "optional",
  "needs_explanation": false,
  "steps": [
    {{
      "id": "step1",
      "op": "retrieve|filter|aggregate|rank|time_filter|anomaly|trend|profile|compute|join",
      "params": {{"source": "dataset_name"}},
      "output_as": "result"
    }}
  ]
}}

USER_QUERY:
{query}
""".strip()

        raw = await llm_budget.generate(
            prompt=prompt,
            system_prompt=(
                "You are a strict query planner for deterministic analytics execution. "
                "Return JSON only."
            ),
            max_tokens=900,
            timeout=min(20, settings.LLM_TIMEOUT),
            ctx=min(4096, settings.LLM_CTX_WINDOW),
            purpose="planner",
        )
        plan = _parse_json_object(raw)
        if plan is None:
            logger.info("[GroundedPipeline] LLM planner returned invalid JSON")
            return None
        return plan

    def _validate_plan(
        self,
        plan: Dict,
        candidates: List[Dict],
        schemas: Dict[str, object],
        relationship_graph: StrictRelationshipGraph,
    ) -> Optional[dict]:
        valid_ops = {"retrieve", "filter", "aggregate", "rank", "time_filter", "anomaly", "trend", "profile", "compute", "join"}
        source_map = {src["name"]: src for src in candidates}
        workspace = set()

        steps = plan.get("steps", [])
        if not isinstance(steps, list) or not steps:
            return _clarify_result(
                "I could not build a safe execution plan from that query. Please mention the dataset entity or metric.",
                query=plan.get("understanding", ""),
            )

        for step in steps:
            op = step.get("op")
            if op not in valid_ops:
                return _unsupported_result(f"Planner requested unsupported operation: {op}")

            output_as = step.get("output_as") or step.get("id")
            if output_as:
                workspace.add(output_as)

            params = step.get("params", {}) or {}
            if op == "join":
                left = params.get("left")
                right = params.get("right")
                if left not in source_map and left not in workspace:
                    return _unsupported_result(f"Unknown join source: {left}")
                if right not in source_map and right not in workspace:
                    return _unsupported_result(f"Unknown join source: {right}")
                if left in source_map and right in source_map and not relationship_graph.can_join(left, right):
                    return _unsupported_result(
                        f"No approved join key exists between {left} and {right}."
                    )
                continue

            source_ref = params.get("source")
            if source_ref and source_ref not in source_map and source_ref not in workspace:
                return _unsupported_result(f"Unknown data source reference: {source_ref}")

            if source_ref in source_map:
                schema = schemas[source_ref]
                for key in (
                    "column",
                    "group_by_col",
                    "date_col",
                    "reference_col",
                    "value_col",
                    "entity_col",
                    "cohort_col",
                    "city_col",
                    "country_col",
                ):
                    value = params.get(key)
                    if value and not any(value.lower() == col.lower() for col in schema.columns):
                        return _unsupported_result(
                            f"Planner referenced missing column {value!r} in {source_ref}."
                        )
                for flt in params.get("filters", []) or []:
                    col = flt.get("col")
                    if col and not any(col.lower() == schema_col.lower() for schema_col in schema.columns):
                        return _unsupported_result(
                            f"Planner referenced missing filter column {col!r} in {source_ref}."
                        )

        return None


def _remember_session_entity(session_id: Optional[str], result: Optional[Dict]) -> None:
    if not session_id or not isinstance(result, dict):
        return

    record = result.get("record")
    if record is None and isinstance(result.get("raw_data"), list) and len(result["raw_data"]) == 1:
        record = result["raw_data"][0]
    if not isinstance(record, dict) or not record:
        return

    source_name = result.get("source_used") or ""
    if not source_name and isinstance(result.get("sources_used"), list) and result["sources_used"]:
        source_name = result["sources_used"][0]

    try:
        remember(session_id, record, source_name, list(record.keys()))
    except Exception as exc:
        logger.debug("[GroundedPipeline] session remember failed: %s", exc)


def _normalize_result_sources(result: Optional[Dict]) -> Optional[Dict]:
    if not isinstance(result, dict):
        return result

    source_name = result.get("source_used")
    source_names = result.get("sources_used")

    if source_name and not source_names:
        result["sources_used"] = [source_name]
    elif not source_name and isinstance(source_names, list) and source_names:
        result["source_used"] = source_names[0]
    elif source_name and isinstance(source_names, list) and source_names and source_name not in source_names:
        result["sources_used"] = [source_name] + [name for name in source_names if name != source_name]

    return result


def _rewrite_clarified_query(
    base_query: str,
    *,
    institution_name: Optional[str] = None,
    geo_dimension: Optional[str] = None,
    geo_value: Optional[str] = None,
) -> str:
    cleaned_base = base_query.strip()

    if institution_name:
        location_phrase = "ATM locations" if re.search(r"\b(atm|branch|location)\b", cleaned_base, re.IGNORECASE) else "records"
        return f'Show all {location_phrase} for institution "{institution_name}".'

    if geo_dimension and geo_value:
        location_phrase = "ATM locations" if re.search(r"\b(atm|branch|location)\b", cleaned_base, re.IGNORECASE) else "records"
        return f'Show all {location_phrase} in {geo_dimension} "{geo_value}".'

    return cleaned_base


def _resume_pending_clarification(
    session_id: str,
    query: str,
) -> Tuple[str, Dict[str, object], Optional[Dict]]:
    pending = get_pending_clarification(session_id)
    if not pending:
        return query, {}, None

    answer = query.strip()
    if not answer:
        return query, {}, None

    if _looks_like_new_query(answer):
        clear_pending_clarification(session_id)
        return query, {}, None

    kind = pending.get("kind")
    if kind == "institution_filter":
        base_query = pending.get("base_query", "")
        chosen = _resolve_option_choice(answer, pending.get("options", []))
        if chosen == "Use a named institution":
            followup_state = {
                "kind": "institution_name_value",
                "base_query": base_query,
                "question": "Which institution name should I use?",
                "options": [],
            }
            return (
                query,
                {},
                _clarify_result(
                    "Which institution name should I use?",
                    [],
                    query=base_query,
                    instruction="Type the institution name exactly as it appears in the data.",
                    clarification_state=followup_state,
                ),
            )
        if chosen == "Show all institutions instead":
            clear_pending_clarification(session_id)
            resumed_query = "Which institutions have ATM locations?"
            return resumed_query, {}, None
        if chosen == "Filter by city or county":
            followup_state = {
                "kind": "geo_filter_dimension",
                "base_query": base_query,
                "question": "Should I filter the ATM locations by city or county?",
                "options": ["City", "County"],
            }
            return (
                query,
                {},
                _clarify_result(
                    "Should I filter the ATM locations by city or county?",
                    ["City", "County"],
                    query=base_query,
                    instruction="Choose one so I can ask for the exact place value.",
                    clarification_state=followup_state,
                ),
            )

        clear_pending_clarification(session_id)
        resumed_query = _rewrite_clarified_query(
            base_query,
            institution_name=answer,
        )
        return resumed_query, {}, None

    if kind == "institution_name_value":
        clear_pending_clarification(session_id)
        base_query = pending.get("base_query", "")
        resumed_query = _rewrite_clarified_query(
            base_query,
            institution_name=answer,
        )
        return resumed_query, {}, None

    if kind == "geo_filter_dimension":
        chosen = _resolve_option_choice(answer, pending.get("options", []))
        if not chosen:
            return (
                query,
                {},
                _clarify_result(
                    pending.get("question", "Should I use city or county?"),
                    pending.get("options", []),
                    query=pending.get("base_query", query),
                    instruction="Please choose either City or County.",
                    clarification_state=pending,
                ),
            )
        followup_state = {
            "kind": "geo_filter_value",
            "base_query": pending.get("base_query", ""),
            "geo_dimension": chosen.lower(),
            "question": f"Which {chosen.lower()} should I use?",
            "options": [],
        }
        return (
            query,
            {},
            _clarify_result(
                f"Which {chosen.lower()} should I use?",
                [],
                query=pending.get("base_query", query),
                instruction=f"Type the {chosen.lower()} value exactly as it appears in the data.",
                clarification_state=followup_state,
            ),
        )

    if kind == "geo_filter_value":
        clear_pending_clarification(session_id)
        base_query = pending.get("base_query", "")
        geo_dimension = pending.get("geo_dimension", "county")
        resumed_query = _rewrite_clarified_query(
            base_query,
            geo_dimension=str(geo_dimension),
            geo_value=answer,
        )
        return resumed_query, {}, None

    if kind == "measure_selection":
        chosen = _resolve_option_choice(answer, pending.get("options", []))
        if chosen:
            clear_pending_clarification(session_id)
            return pending.get("base_query", query), {"measure_col": chosen}, None
        return (
            query,
            {},
            _clarify_result(
                pending.get("question", "Which measure should I use?"),
                pending.get("options", []),
                query=pending.get("base_query", query),
                instruction="Please choose one of the listed measures so I can continue.",
                clarification_state=pending,
            ),
        )

    clear_pending_clarification(session_id)
    return query, {}, None


def _resume_pagination_request(
    session_id: str,
    query: str,
) -> Tuple[str, Dict[str, object]]:
    state = get_pagination_state(session_id)
    if not state:
        frame = get_active_query_frame(session_id) or {}
        pagination = frame.get("pagination") or {}
        if frame.get("original_query") and pagination:
            state = {
                "base_query": frame.get("original_query"),
                "limit": pagination.get("limit"),
                "offset": pagination.get("offset", 0),
                "type": frame.get("answer_shape"),
            }
    if not state:
        return query, {}

    request = _parse_pagination_followup(query, state)
    if not request:
        return query, {}

    return state.get("base_query", query), request


def _parse_pagination_followup(query: str, state: Dict) -> Optional[Dict[str, object]]:
    ql = query.lower().strip()
    if not ql or len(ql.split()) > 6:
        return None
    if not _PAGINATION_HINT_RE.search(ql):
        return None

    current_limit = max(1, int(state.get("limit", 5) or 5))
    current_offset = max(0, int(state.get("offset", 0) or 0))
    number_match = re.search(r"\b(\d+)\b", ql)
    requested_limit = int(number_match.group(1)) if number_match else current_limit
    return {
        "limit": requested_limit,
        "offset": current_offset + current_limit,
    }


def _looks_like_new_query(query: str) -> bool:
    stripped = query.strip()
    if len(stripped.split()) > 6:
        return True
    return bool(_NEW_QUERY_RE.match(stripped))


def _resolve_option_choice(answer: str, options: List[str]) -> Optional[str]:
    normalized_answer = _normalize_option_text(answer)
    if not normalized_answer:
        return None

    scored: List[Tuple[float, str]] = []
    for option in options or []:
        normalized_option = _normalize_option_text(option)
        if not normalized_option:
            continue
        if normalized_answer == normalized_option:
            return option
        if len(normalized_answer.split()) >= 2 and (
            normalized_answer in normalized_option or normalized_option in normalized_answer
        ):
            scored.append((10.0, option))
            continue
        answer_tokens = set(normalized_answer.split())
        option_tokens = set(normalized_option.split())
        overlap = len(answer_tokens & option_tokens)
        if overlap:
            precision = overlap / max(len(answer_tokens), 1)
            recall = overlap / max(len(option_tokens), 1)
            penalty = 0.35 * max(len(option_tokens) - overlap, 0)
            bonus = 0.25 if overlap >= 2 else 0.0
            scored.append((float(overlap) + precision + recall + bonus - penalty, option))

    if not scored:
        return None
    scored.sort(key=lambda item: item[0], reverse=True)
    if scored[0][0] < 2.0:
        return None
    if len(scored) > 1 and abs(scored[0][0] - scored[1][0]) < 0.75:
        return None
    return scored[0][1]


def _normalize_option_text(text: str) -> str:
    normalized = re.sub(r"[^a-z0-9 ]", " ", text.lower()).strip()
    normalized = re.sub(r"\s+", " ", normalized)
    normalized = normalized.replace("accounts", "account").replace("balances", "balance")
    return normalized


def _extract_result_ids(result: Dict) -> List[str]:
    ids: List[str] = []
    rows = []
    if isinstance(result.get("raw_data"), list):
        rows.extend(result.get("raw_data") or [])
    if isinstance(result.get("record"), dict):
        rows.append(result["record"])

    for row in rows[:10]:
        if not isinstance(row, dict):
            continue
        for key, value in row.items():
            if not value:
                continue
            if key.lower().endswith("id") or " id" in key.lower():
                ids.append(str(value))
                break
    return ids[:10]


def _build_active_query_frame(
    query: str,
    result: Dict,
    overrides: Dict[str, object],
) -> Optional[Dict]:
    if not isinstance(result, dict):
        return None

    result_type = result.get("type")
    if result_type in {"error", "not_supported"}:
        return None

    lower_query = query.lower()
    target_entity = _router._requested_entity(_tokenize(query))
    source_name = result.get("source_used")
    source_names = result.get("sources_used")
    if not source_names and source_name:
        source_names = [source_name]

    action = "answer"
    if result_type in {"retrieval", "list", "single_record"}:
        action = "list"
    elif result_type in {"analytics", "count", "grouped_analytics", "breakdown", "analysis"}:
        action = "aggregate"
    elif result_type == "clarification_needed":
        action = "clarify"

    limit = result.get("limit")
    offset = result.get("offset")
    if limit is None:
        limit = overrides.get("limit")
    if offset is None:
        offset = overrides.get("offset")

    projection_fields: List[str] = []
    raw_data = result.get("raw_data")
    if isinstance(raw_data, list) and raw_data and isinstance(raw_data[0], dict):
        projection_fields = list(raw_data[0].keys())
    elif isinstance(result.get("record"), dict):
        projection_fields = list(result["record"].keys())

    clarification_state = result.get("_clarification_state") or {}
    pending_slots = []
    if clarification_state.get("kind"):
        pending_slots.append(str(clarification_state["kind"]))

    return build_query_frame(
        query=result.get("original_query") or query,
        target_entity=target_entity,
        action=action,
        metric=str(result.get("column_used") or overrides.get("measure_col") or "") or None,
        filters=[],
        group_by=result.get("group_by"),
        answer_shape=result_type,
        sort_order=_router._extract_sort_order(lower_query)
        if any(term in lower_query for term in ("top", "highest", "lowest", "most", "least", "biggest", "smallest"))
        else None,
        source_name=source_name,
        source_names=source_names if isinstance(source_names, list) else [],
        pending_slots=pending_slots,
        limit=limit,
        offset=offset,
        projection_fields=projection_fields,
        last_result_ids=_extract_result_ids(result),
    )


def _remember_conversation_state(
    session_id: Optional[str],
    query: str,
    result: Optional[Dict],
    overrides: Dict[str, object],
) -> None:
    if not session_id or not isinstance(result, dict):
        return

    active_frame = _build_active_query_frame(query, result, overrides)
    if active_frame:
        set_active_query_frame(session_id, active_frame)
    else:
        clear_active_query_frame(session_id)

    remember_last_result(
        session_id,
        {
            "query": query,
            "type": result.get("type"),
            "source_used": result.get("source_used"),
            "sources_used": result.get("sources_used"),
            "response": result.get("response"),
        },
    )

    clarification_state = result.get("_clarification_state")
    if result.get("type") == "clarification_needed":
        if clarification_state:
            set_pending_clarification(session_id, clarification_state)
        else:
            clear_pending_clarification(session_id)
    else:
        clear_pending_clarification(session_id)

    if result.get("type") in {"retrieval", "list"} and result.get("total_found", result.get("count", 0)) > result.get("count", 0):
        limit = int(result.get("limit") or overrides.get("limit") or _router._extract_result_limit(query.lower(), default=5))
        offset = int(result.get("offset") or overrides.get("offset", 0) or 0)
        set_pagination_state(
            session_id,
            {
                "base_query": query,
                "limit": limit,
                "offset": offset,
                "type": result.get("type"),
            },
        )
    elif result.get("type") != "clarification_needed":
        clear_pagination_state(session_id)


def _finalize_session_state(
    session_id: Optional[str],
    query: str,
    result: Optional[Dict],
    overrides: Dict[str, object],
) -> Optional[Dict]:
    result = _normalize_result_sources(result)
    _remember_session_entity(session_id, result)
    _remember_conversation_state(session_id, query, result, overrides)
    return result


async def try_grounded_pipeline(query: str, sources: List[Dict], llm_service=None, session_id: Optional[str] = None) -> Optional[Dict]:
    pipeline = GroundedQueryPipeline(llm_service=llm_service)
    return await pipeline.process(query, sources, session_id=session_id)
