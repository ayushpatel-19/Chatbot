"""
ambiguity_resolver.py — Query Ambiguity Detection & Resolution
===============================================================
SOLVES: Failure Category I (Query Ambiguity)

THE PROBLEM WITH VAGUE QUERIES:
  "Biggest transaction" — biggest by amount? By count? Per customer?
  "Recent activity" — last 7 days? 30 days? Since last login?
  "Customer summary" — which customer? Summary of what?

  The old system: silently guesses wrong.
  This system: detects ambiguity BEFORE execution, asks 1 focused question
  OR generates N parallel interpretations and lets the user pick.

TWO RESOLUTION STRATEGIES:
  1. CLARIFICATION: When the query is fundamentally underspecified
     (missing entity, missing time window, missing metric).
     Returns a targeted question + suggested options.

  2. MULTI-INTERPRETATION: When the query has 2-3 valid readings
     and we can execute all of them cheaply to show previews.
     User picks the interpretation that matches intent.

DESIGN: LLM detects ambiguity from schema context — not from rules.
  The LLM sees actual column names and values, so it knows what
  "recent" could mean given the actual date range in the data.
"""

import re
import json
import logging
from typing import Dict, List, Optional, Tuple, Any
import pandas as pd

logger = logging.getLogger(__name__)


# ══════════════════════════════════════════════════════════════════════════════
#  AMBIGUITY DETECTOR
# ══════════════════════════════════════════════════════════════════════════════

AMBIGUITY_DETECTION_SYSTEM = """You are a query ambiguity detector for a multi-dataset analytics chatbot.
Given a user query and the available data schema, determine if the query is ambiguous.

A query is AMBIGUOUS if:
- It references an entity that appears in multiple datasets without specifying which
- It uses vague time references ("recent", "latest") without knowing the data's time range
- It asks for a metric that could come from multiple columns
- It references a person/customer without enough info to identify them uniquely
- It asks for analysis that requires knowing what to compare against

A query is NOT ambiguous if:
- The data schema makes the intent clear
- There is only one reasonable interpretation
- It's a straightforward aggregation (total, count, max)

Return ONLY valid JSON:
{
  "is_ambiguous": true/false,
  "ambiguity_type": "entity|metric|time_reference|dataset_selection|underspecified|none",
  "ambiguity_reason": "one sentence explaining what's unclear",
  "clarification_question": "one focused question to ask the user (null if not ambiguous)",
  "suggested_options": ["option A", "option B", "option C"],
  "interpretations": [
    {
      "label": "Interpretation A",
      "description": "what this interpretation means",
      "confidence": 0.6
    }
  ]
}"""


async def detect_ambiguity(
    query: str,
    schema_context: str,
    llm_service,
) -> Dict:
    """
    Use LLM to detect if a query is ambiguous given the schema.
    Returns ambiguity info dict.
    """
    prompt = f"""SCHEMA:
{schema_context}

USER QUERY: {query!r}

Is this query ambiguous? Analyze and return JSON."""

    try:
        response = await llm_service.generate(
            prompt,
            system_prompt=AMBIGUITY_DETECTION_SYSTEM,
            max_tokens=500,
            timeout=120,
        )
        cleaned = re.sub(r'```\w*', '', response).strip().strip('`').strip()
        m = re.search(r'\{.*\}', cleaned, re.DOTALL)
        if m:
            return json.loads(m.group(0))
    except Exception as e:
        logger.warning(f"Ambiguity detection failed: {e}")

    return {"is_ambiguous": False, "ambiguity_type": "none"}


# ══════════════════════════════════════════════════════════════════════════════
#  FAST HEURISTIC AMBIGUITY DETECTION
#  Runs without LLM — catches obvious cases before paying LLM cost
# ══════════════════════════════════════════════════════════════════════════════

_VAGUE_TIME_TERMS = {
    "recent", "recently", "latest", "last", "current", "today", "now",
    "new", "fresh", "upcoming", "past",
}
_VAGUE_QUANTITY_TERMS = {
    "big", "biggest", "large", "largest", "small", "smallest",
    "high", "highest", "low", "lowest", "most", "least",
}
_VAGUE_ENTITY_TERMS = {
    "customer", "customers", "client", "clients", "user", "users",
    "employee", "employees", "person", "people",
}

# FIX-5: Words that indicate the user wants analytics/aggregation, NOT a
# specific entity lookup.  When ANY of these appear alongside an entity term,
# the entity-ambiguity check is skipped — the user clearly knows what they
# want and specifying "which customer" is unnecessary.
_ANALYTICS_EXCLUSION_WORDS = {
    "all", "every", "each", "total", "count",
    "average", "avg", "mean", "sum", "spent", "spending",
    "highest", "lowest", "most", "least", "top", "bottom",
    "largest", "smallest", "biggest", "maximum", "minimum",
    "max", "min", "median",
    "list", "show", "find", "get", "give", "fetch", "display",
    "how many", "number of",
    "breakdown", "distribution", "per", "by",
}

# Level-7: Ambiguous institutional comparisons — need a metric definition
_VAGUE_METRIC_PATTERNS = re.compile(
    r'\b(best|top|leading|most\s+important|greatest|most\s+successful)\s+'
    r'(institution|bank|credit\s+union|branch)\b'
    r'|which\s+(institution|bank)\s+is\s+(the\s+)?(best|top|most\s+important)',
    re.IGNORECASE,
)

# Level-7: Ambiguous customer value — need a threshold definition
_VAGUE_VALUE_PATTERNS = re.compile(
    r'\b(high.?value|important|key|premium|significant)\s+(customer|client|user)[s]?\b'
    r'|\bgive\s+(me\s+)?(important|key|significant|top|premium)\s+(customer|client|user)',
    re.IGNORECASE,
)


def fast_ambiguity_check(query: str, sources: List[Dict]) -> Optional[Dict]:
    """
    Quick rule-free heuristic check for obvious ambiguities.
    Returns None if no ambiguity detected (proceed to LLM planning).
    Returns clarification dict if clearly ambiguous.
    """
    ql = query.lower().strip()
    tokens = set(ql.split())

    # Case: Level-7 — vague institutional metric (best, top, leading without definition)
    if _VAGUE_METRIC_PATTERNS.search(query):
        return {
            "type": "clarification_needed",
            "ambiguity_type": "metric",
            "clarification_question": "What defines 'best' or 'top' for institutions?",
            "suggested_options": [
                "Most ATM locations",
                "Widest geographic presence (most cities)",
                "Most counties covered",
                "Define your own metric",
            ],
            "original_query": query,
        }

    # Case: Level-7 — vague customer value without threshold
    if _VAGUE_VALUE_PATTERNS.search(query):
        return {
            "type": "clarification_needed",
            "ambiguity_type": "threshold",
            "clarification_question": "What makes a customer 'important' or 'high value'?",
            "suggested_options": [
                "Highest account balance",
                "Balance above a specific threshold",
                "Most recent activity",
                "Define your own threshold",
            ],
            "original_query": query,
        }

    # Case: Vague time reference + no time window specified
    if tokens & _VAGUE_TIME_TERMS and not _has_explicit_time(ql):
        # Check if data has a date column to make this meaningful
        has_date = any(
            any(re.search(r'\b(date|time|timestamp)\b', c.lower()) for c in src["dataframe"].columns)
            for src in sources
        )
        if has_date:
            return {
                "type": "clarification_needed",
                "ambiguity_type": "time_reference",
                "clarification_question": "What time window do you mean?",
                "suggested_options": [
                    "Last 7 days",
                    "Last 30 days",
                    "Last 90 days",
                    "Last 1 year",
                    "Most recent record only",
                ],
                "original_query": query,
            }

    # Case: Entity reference without identifier
    # FIX-5: Skip this check when the query contains analytics/aggregation
    # keywords — "average customer balance" is NOT ambiguous.
    if (tokens & _VAGUE_ENTITY_TERMS) and ("all" not in ql) and not _has_identifier(ql):
        # Only flag if query seems to be asking about ONE specific entity
        # e.g. "show me the customer" vs "show me all customers"
        singular_terms = {"customer", "client", "user", "employee", "person"}
        has_analytics_intent = any(w in ql for w in _ANALYTICS_EXCLUSION_WORDS)
        # Also check for numeric quantifiers — "5 customers" is specific enough
        has_numeric_quantifier = bool(re.search(r'\b\d+\s+(customer|client|user|employee|person|record|member)', ql))
        if (
            tokens & singular_terms
            and not has_analytics_intent
            and not has_numeric_quantifier
        ):
            return {
                "type": "clarification_needed",
                "ambiguity_type": "entity",
                "clarification_question": "Which specific customer/person are you asking about?",
                "suggested_options": [
                    "Provide a name or ID",
                    "Show me all customers instead",
                    "Show me a summary for all customers",
                ],
                "original_query": query,
            }

    return None  # No obvious ambiguity


def _has_explicit_time(query: str) -> bool:
    """Check if query has explicit time specification."""
    explicit_patterns = [
        r'\d+\s*(day|week|month|year)s?',
        r'\b(january|february|march|april|may|june|july|august|september|october|november|december)\b',
        r'\b(q1|q2|q3|q4)\b',
        r'\d{4}',  # year
        r'\b(yesterday|today|this week|this month|this year)\b',
    ]
    return any(re.search(p, query.lower()) for p in explicit_patterns)


def _has_identifier(query: str) -> bool:
    """Check if query contains a name or ID."""
    # Name pattern: Capitalized words
    if re.search(r'\b[A-Z][a-z]{2,}\s+[A-Z][a-z]{2,}\b', query):
        return True
    # ID pattern
    if re.search(r'\b[A-Za-z]{0,5}\d{3,}\b', query):
        return True
    return False


# ══════════════════════════════════════════════════════════════════════════════
#  MULTI-INTERPRETATION PLANNER
#  When LLM detects ambiguity with multiple valid interpretations,
#  generate a plan for each and show previews
# ══════════════════════════════════════════════════════════════════════════════

async def plan_multiple_interpretations(
    query: str,
    interpretations: List[Dict],
    sources: List[Dict],
    llm_service,
) -> List[Dict]:
    """
    Generate query plans for each interpretation and compute quick previews.
    Returns list of interpretation dicts with preview values added.
    """
    from app.services.query_planner import QueryPlanner, validate_plan, repair_plan
    from app.services.plan_executor import PlanExecutor

    planner = QueryPlanner(llm_service)
    results = []

    for interp in interpretations[:3]:  # Max 3 interpretations
        # Reframe query based on interpretation label
        reframed = f"{query} [Interpretation: {interp['description']}]"
        plan = await planner.plan(reframed, sources)
        _, warnings = validate_plan(plan, sources)
        if warnings:
            plan = repair_plan(plan, sources)

        try:
            executor = PlanExecutor(sources, llm_service=llm_service)
            result = await executor.execute(plan)
            preview = result.get("formatted_answer", "No preview")[:100]
        except Exception:
            preview = "Could not compute preview"

        results.append({
            **interp,
            "plan": plan,
            "preview": preview,
        })

    return results


# ══════════════════════════════════════════════════════════════════════════════
#  AMBIGUITY RESPONSE BUILDER
# ══════════════════════════════════════════════════════════════════════════════

def build_clarification_response(ambiguity_info: Dict, original_query: str) -> Dict:
    """
    Build a structured response when clarification is needed.
    Frontend renders this as an interactive choice widget.
    """
    return {
        "type": "clarification_needed",
        "original_query": original_query,
        "question": ambiguity_info.get("clarification_question", "Can you be more specific?"),
        "ambiguity_type": ambiguity_info.get("ambiguity_type", "underspecified"),
        "reason": ambiguity_info.get("ambiguity_reason", ""),
        "options": ambiguity_info.get("suggested_options", []),
        "instruction": "Click an option or type a more specific query.",
        "confidence": 0.9,
    }


def build_interpretation_response(
    original_query: str,
    interpretations_with_previews: List[Dict],
) -> Dict:
    """
    Build response showing multiple interpretations with previews.
    User picks the one that matches intent.
    """
    return {
        "type": "multi_interpretation",
        "original_query": original_query,
        "message": f"Your query could mean multiple things. Which did you mean?",
        "interpretations": [
            {
                "label": i.get("label", f"Interpretation {n+1}"),
                "description": i.get("description", ""),
                "preview": i.get("preview", ""),
                "confidence": i.get("confidence", 0.5),
            }
            for n, i in enumerate(interpretations_with_previews)
        ],
        "instruction": "Click the interpretation you meant, or rephrase your question.",
        "confidence": 0.7,
    }


# ══════════════════════════════════════════════════════════════════════════════
#  AMBIGUITY RESOLVER — main entry point
# ══════════════════════════════════════════════════════════════════════════════

class AmbiguityResolver:
    """
    Checks every query for ambiguity before planning.
    Returns either a clarification/interpretation response,
    or None if the query is clear enough to plan directly.
    """

    def __init__(self, llm_service):
        self.llm = llm_service
        self._confidence_threshold = 0.75

    async def resolve(
        self,
        query: str,
        sources: List[Dict],
        schema_context: str = "",
        session_context: Dict = None,
    ) -> Optional[Dict]:
        """
        Returns a clarification/interpretation response dict if ambiguous,
        or None if the query is clear to proceed with planning.
        """
        # Step 1: Fast heuristic check (no LLM cost)
        fast_result = fast_ambiguity_check(query, sources)
        if fast_result:
            logger.info(f"Fast ambiguity detected: {fast_result['ambiguity_type']}")
            return build_clarification_response(fast_result, query)

        # Step 2: LLM-based detection for subtle ambiguities
        # Skip if schema context is empty (no data loaded)
        if not schema_context or not sources:
            return None

        try:
            ambiguity = await detect_ambiguity(query, schema_context, self.llm)
        except Exception as e:
            logger.warning(f"LLM ambiguity check failed: {e}")
            return None

        if not ambiguity.get("is_ambiguous", False):
            return None

        ambiguity_type = ambiguity.get("ambiguity_type", "none")
        interpretations = ambiguity.get("interpretations", [])

        logger.info(f"LLM detected ambiguity: {ambiguity_type}")

        # If multiple interpretations exist, generate previews
        if len(interpretations) >= 2:
            try:
                with_previews = await plan_multiple_interpretations(
                    query, interpretations, sources, self.llm
                )
                return build_interpretation_response(query, with_previews)
            except Exception as e:
                logger.warning(f"Multi-interpretation preview failed: {e}")

        # Otherwise, ask for clarification
        return build_clarification_response(ambiguity, query)