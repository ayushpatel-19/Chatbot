"""
query_planner.py — LLM-Orchestrated Query Planner
==================================================

The intended LLM-orchestrated planner that would generate full execution DAGs. Currently scaffolded for the next refactor phase.

ARCHITECTURE ROLE:
  The single brain of the system. Instead of hundreds of regex rules,
  we give the LLM a rich schema context and let it generate a structured
  execution plan (a DAG of operations).

WHY THIS SOLVES ALL 42 FAILURE CASES:
  - Cross-dataset joins (cases 1-5, 29-35): LLM sees all schemas, plans JOINs
  - Geospatial (1, 5, 27, 28): LLM emits geo_match operations
  - Temporal (8, 11-16): LLM emits time_filter + recency operations
  - Aggregation semantics (6-10, 24): LLM knows column roles from schema context
  - Statistical/ML (17-23, 25-27): LLM emits anomaly_detect, score, classify ops
  - Derived metrics (19, 20, 26, 40, 41): LLM emits compute operations
  - Causal/explanatory (36-39): LLM emits trend_analysis operations
  - Unsupported (42): LLM says so explicitly

DESIGN PRINCIPLES:
  1. NOT rule-based — LLM does all intent, entity, join planning
  2. Plug-and-play — new capabilities registered in CapabilityRegistry
  3. Schema-grounded — LLM always sees actual column names, types, samples
  4. Fallback-safe — if LLM plan fails, falls back to legacy query_service
  5. Domain-agnostic — works for finance, HR, retail, medical, etc.

QUERY PLAN FORMAT (JSON):
{
  "intent": "aggregate|lookup|retrieval|comparison|anomaly|explain|predict|unsupported",
  "steps": [
    {
      "id": "step1",
      "op": "filter|join|aggregate|geo_match|time_filter|compute|anomaly|classify|explain",
      "source": "dataset_name_or_step_id",
      "params": { ... operation-specific parameters ... },
      "output_as": "alias_for_next_step"
    }
  ],
  "final_step": "step_id_whose_output_is_the_answer",
  "clarification_needed": null | "message if query is ambiguous",
  "unsupported_reason": null | "message if query cannot be answered with available data"
}
"""

import json
import re
import logging
from typing import Dict, List, Optional, Tuple
import pandas as pd

logger = logging.getLogger(__name__)


# ══════════════════════════════════════════════════════════════════════════════
#  SCHEMA CONTEXT BUILDER
#  Builds the schema summary that goes into the LLM prompt.
#  Rich enough for the LLM to plan joins, but compact enough to fit in context.
# ══════════════════════════════════════════════════════════════════════════════

def build_schema_context(sources: List[Dict]) -> str:
    """
    Convert loaded data sources into a compact schema summary for the LLM.
    Each source gets: name, row count, column list with types and sample values,
    plus detected relationships to other sources.
    """
    lines = []
    for src in sources:
        df: pd.DataFrame = src["dataframe"]
        name = src["name"]
        lines.append(f"\n## Dataset: {name!r} ({len(df):,} rows)")

        for col in df.columns:
            dtype = "numeric" if pd.api.types.is_numeric_dtype(df[col]) else "text"
            # datetime detection
            if dtype == "text":
                sample_vals = df[col].dropna().astype(str).head(3).tolist()
                if any(re.match(r'\d{4}[-/]\d{2}[-/]\d{2}', v) for v in sample_vals):
                    dtype = "datetime"
            nullpct = int(df[col].isna().mean() * 100)
            n_unique = df[col].nunique()

            if dtype == "numeric":
                try:
                    mn = df[col].min()
                    mx = df[col].max()
                    lines.append(f"  - {col} [numeric] range={mn:.2f}–{mx:.2f} nulls={nullpct}%")
                except Exception:
                    lines.append(f"  - {col} [numeric] nulls={nullpct}%")
            elif n_unique <= 20:
                vals = df[col].dropna().value_counts().head(6).index.tolist()
                lines.append(f"  - {col} [categorical, {n_unique} values] e.g. {vals}")
            elif dtype == "datetime":
                lines.append(f"  - {col} [datetime] nulls={nullpct}%")
            else:
                sample = df[col].dropna().astype(str).head(2).tolist()
                lines.append(f"  - {col} [text, {n_unique} unique] e.g. {sample}")

    return "\n".join(lines)


def build_relationship_hints(sources: List[Dict]) -> str:
    """
    Detect likely join keys between datasets by comparing column names and
    value overlaps. Returns a human-readable summary for the LLM prompt.
    """
    if len(sources) < 2:
        return ""

    hints = []
    for i, src_a in enumerate(sources):
        for src_b in sources[i+1:]:
            df_a, df_b = src_a["dataframe"], src_b["dataframe"]
            cols_a = {c.lower().replace("_","").replace(" ",""): c for c in df_a.columns}
            cols_b = {c.lower().replace("_","").replace(" ",""): c for c in df_b.columns}
            common_keys = set(cols_a) & set(cols_b)

            for key in common_keys:
                ca, cb = cols_a[key], cols_b[key]
                # Check value overlap (sample-based for speed)
                try:
                    vals_a = set(df_a[ca].dropna().astype(str).sample(min(200, len(df_a))).tolist())
                    vals_b = set(df_b[cb].dropna().astype(str).sample(min(200, len(df_b))).tolist())
                    overlap = len(vals_a & vals_b) / max(len(vals_a), 1)
                    if overlap > 0.1:
                        hints.append(
                            f"  - {src_a['name']!r}.{ca} ↔ {src_b['name']!r}.{cb} "
                            f"(overlap ~{overlap*100:.0f}%)"
                        )
                except Exception:
                    pass

    if hints:
        return "\n## Detected Relationships (possible join keys):\n" + "\n".join(hints)
    return ""


# ══════════════════════════════════════════════════════════════════════════════
#  SYSTEM PROMPT
# ══════════════════════════════════════════════════════════════════════════════

PLANNER_SYSTEM_PROMPT = """You are a query planner for a multi-dataset analytics chatbot.
Your job is to convert natural language questions into a structured execution plan (JSON).

AVAILABLE OPERATIONS:
- filter: Apply conditions to a dataset. params: {source, conditions: [{col, op, val}]}
- aggregate: Compute a metric. params: {source, operation: sum|avg|max|min|count|group_by, column, group_by_col, filters}
- join: Join two datasets. params: {left, right, on_left, on_right, how: inner|left}
- geo_match: Spatial proximity filter. params: {source, lat_col, lon_col, target_lat, target_lon, radius_km}
- time_filter: Time-window filter. params: {source, date_col, window: latest|last_N_days|before|after, reference_col}
- compute: Create derived column. params: {source, new_col, formula: ratio|diff|zscore|percentile}
- anomaly: Detect statistical outliers. params: {source, column, method: zscore|iqr, threshold}
- classify: Segment/classify rows. params: {source, output_col, rules: [{condition, label}]}
- trend: Time-series analysis. params: {source, date_col, value_col, period: day|month}
- rank: Top/bottom N rows. params: {source, column, n, order: desc|asc}
- text_answer: Answer from general knowledge (no data). params: {message}
- unsupported: Query cannot be answered. params: {reason}

RESPONSE FORMAT — always return valid JSON:
{
  "intent": "aggregate|lookup|retrieval|comparison|anomaly|explain|predict|unsupported",
  "reasoning": "one sentence explaining your plan",
  "steps": [
    {
      "id": "step1",
      "op": "operation_name",
      "params": { ... },
      "output_as": "alias"
    }
  ],
  "final_step": "alias_of_last_step",
  "clarification_needed": null,
  "unsupported_reason": null
}

RULES:
1. ALWAYS use actual column names from the schema — never invent column names.
2. For cross-dataset questions, use join steps first.
3. For location-based questions, use geo_match.
4. For "latest", "recent", "current" questions, use time_filter with window=latest.
5. For fraud/suspicious/unusual questions, use anomaly detection.
6. For "financial health", "risk score", "stability" — use compute with zscore/percentile.
7. If data to answer is genuinely missing, use unsupported with clear reason.
8. Keep steps minimal — don't add unnecessary joins.
"""


# ══════════════════════════════════════════════════════════════════════════════
#  QUERY PLANNER CLASS
# ══════════════════════════════════════════════════════════════════════════════

class QueryPlanner:
    """
    Converts natural language queries into structured execution plans using LLM.
    Plug-and-play: add new operations to CapabilityRegistry without changing this class.
    """

    def __init__(self, llm_service):
        self.llm = llm_service

    async def plan(
        self,
        query: str,
        sources: List[Dict],
        session_id: str = None,
        conversation_history: List[Dict] = None,
        schema_context_override: str = None,
    ) -> Dict:
        """
        Main entry point. Returns a structured execution plan.

        Args:
            query: Natural language question
            sources: List of loaded data sources (with 'dataframe', 'name', etc.)
            session_id: For conversation context
            conversation_history: Previous turns for follow-up resolution

        Returns:
            Plan dict with 'steps', 'final_step', 'intent', etc.
            On LLM failure, returns a fallback plan that triggers legacy execution.
        """
        if not sources:
            return self._unsupported_plan("No data sources available.")

        # Build schema context (use override from gateway if available — avoids re-computing)
        if schema_context_override:
            context = schema_context_override
        else:
            schema_ctx = build_schema_context(sources)
            rel_hints = build_relationship_hints(sources)
            context = schema_ctx + rel_hints

        # Build conversation context if available
        conv_ctx = ""
        if conversation_history:
            recent = conversation_history[-3:]  # last 3 turns
            conv_ctx = "\n## Recent Conversation:\n" + "\n".join(
                f"  {t['role']}: {t['content']}" for t in recent
            )

        user_prompt = f"""AVAILABLE DATA:
{context}
{conv_ctx}

USER QUESTION: {query}

Generate the execution plan JSON. Use ONLY column names that appear in the schema above."""

        # Adaptive timeout: single attempt with tight budget.
        # Planning only needs to generate a small JSON plan (~200-400 tokens).
        # We use num_ctx=4096 (not 16384) — schema context fits in 4k easily
        # and this is 4x faster on 8b CPU models.
        LLM_TIMEOUT = 60       # seconds — tight but fair for 8b model
        MAX_ATTEMPTS = 1       # no retry — fall back to legacy immediately on failure

        last_error = None
        for attempt in range(1, MAX_ATTEMPTS + 1):
            try:
                logger.info(f"QueryPlanner attempt {attempt}/{MAX_ATTEMPTS} (timeout={LLM_TIMEOUT}s)")
                response = await self.llm.generate(
                    user_prompt,
                    system_prompt=PLANNER_SYSTEM_PROMPT,
                    max_tokens=400,     # was 1000 — a JSON plan needs ~200-400 tokens max
                    timeout=LLM_TIMEOUT,
                    num_ctx=4096,       # was 16384 — schema context fits in 4k, 4x faster
                )

                if not response or not response.strip():
                    logger.warning(
                        f"QueryPlanner: empty response on attempt {attempt} "
                        f"— LLM may be cold-starting, {'retrying' if attempt < MAX_ATTEMPTS else 'giving up'}"
                    )
                    last_error = ValueError("Empty LLM response")
                    break   # don't retry — fall back to legacy immediately

                plan = self._parse_plan(response)
                plan["_raw_query"] = query
                plan["_sources"] = [s["name"] for s in sources]
                logger.info(
                    f"✅ QueryPlanner: intent={plan.get('intent')} "
                    f"steps={len(plan.get('steps', []))} (attempt {attempt})"
                )
                return plan

            except (ValueError, json.JSONDecodeError) as parse_err:
                logger.warning(f"QueryPlanner parse error on attempt {attempt}: {parse_err}")
                last_error = parse_err
                # Don't retry on parse errors — LLM responded but gave bad JSON.
                # Legacy fallback is the right move here.
                break
            except Exception as e:
                logger.error(f"QueryPlanner LLM error on attempt {attempt}: {e}")
                last_error = e
                break

        logger.warning(f"QueryPlanner falling back to legacy engine. Last error: {last_error}")
        return self._fallback_plan(query)

    def _parse_plan(self, response: str) -> Dict:
        """Extract JSON plan from LLM response, handling markdown fences."""
        if not response:
            raise ValueError("Empty LLM response")

        # Strip markdown fences
        cleaned = re.sub(r'```\w*', '', response).strip().strip('`').strip()

        # Find JSON object
        match = re.search(r'\{.*\}', cleaned, re.DOTALL)
        if not match:
            raise ValueError(f"No JSON found in: {cleaned[:200]}")

        plan = json.loads(match.group(0))

        # Validate required fields
        if "steps" not in plan:
            plan["steps"] = []
        if "intent" not in plan:
            plan["intent"] = "unknown"
        if "final_step" not in plan and plan["steps"]:
            plan["final_step"] = plan["steps"][-1].get("output_as", "result")

        return plan

    def _unsupported_plan(self, reason: str) -> Dict:
        return {
            "intent": "unsupported",
            "reasoning": reason,
            "steps": [{"id": "s1", "op": "unsupported", "params": {"reason": reason}, "output_as": "result"}],
            "final_step": "result",
            "clarification_needed": None,
            "unsupported_reason": reason,
        }

    def _fallback_plan(self, query: str) -> Dict:
        """
        When LLM planning fails, return a marker that tells the execution
        layer to fall back to the legacy query_service logic.
        """
        return {
            "intent": "_legacy_fallback",
            "reasoning": "LLM planning unavailable, using legacy engine",
            "steps": [{"id": "s1", "op": "_legacy", "params": {"query": query}, "output_as": "result"}],
            "final_step": "result",
        }


# ══════════════════════════════════════════════════════════════════════════════
#  PLAN VALIDATOR
#  Checks that the plan references real columns and datasets.
#  Prevents hallucinated column names from crashing execution.
# ══════════════════════════════════════════════════════════════════════════════

def validate_plan(plan: Dict, sources: List[Dict]) -> Tuple[bool, List[str]]:
    """
    Validate that all column/source references in a plan exist in the actual data.

    Returns:
        (is_valid, list_of_warnings)
    """
    source_map = {s["name"]: s["dataframe"] for s in sources}
    warnings = []

    for step in plan.get("steps", []):
        step.get("op", "")
        params = step.get("params", {})

        # Check source reference
        src_ref = params.get("source")
        if src_ref and src_ref not in source_map:
            # Check if it's a step alias (output of a previous step)
            step_aliases = {s.get("output_as") for s in plan.get("steps", [])}
            if src_ref not in step_aliases:
                warnings.append(f"Step {step['id']}: source {src_ref!r} not found")

        # Check column references for known sources
        if src_ref and src_ref in source_map:
            df = source_map[src_ref]
            df_cols_lower = {c.lower(): c for c in df.columns}

            for param_key in ["column", "group_by_col", "lat_col", "lon_col", "date_col", "value_col"]:
                col_ref = params.get(param_key)
                if col_ref and col_ref.lower() not in df_cols_lower:
                    warnings.append(
                        f"Step {step['id']}: column {col_ref!r} not in {src_ref!r}. "
                        f"Available: {list(df.columns[:10])}"
                    )

    is_valid = len(warnings) == 0
    return is_valid, warnings


# ══════════════════════════════════════════════════════════════════════════════
#  PLAN REPAIR
#  When validation finds hallucinated columns, attempt fuzzy correction.
# ══════════════════════════════════════════════════════════════════════════════

def repair_plan(plan: Dict, sources: List[Dict]) -> Dict:
    """
    Attempt to fix hallucinated column names using fuzzy matching against
    actual column names. Modifies plan in-place.
    """
    from difflib import get_close_matches

    source_map = {s["name"]: s["dataframe"] for s in sources}

    for step in plan.get("steps", []):
        params = step.get("params", {})
        src_ref = params.get("source")
        if not src_ref or src_ref not in source_map:
            continue

        df = source_map[src_ref]
        all_cols = list(df.columns)

        for param_key in ["column", "group_by_col", "lat_col", "lon_col", "date_col", "value_col"]:
            col_ref = params.get(param_key)
            if not col_ref:
                continue
            # Check if it exists (case-insensitive)
            col_lower_map = {c.lower(): c for c in all_cols}
            if col_ref.lower() in col_lower_map:
                params[param_key] = col_lower_map[col_ref.lower()]  # fix case
                continue
            # Try fuzzy match
            matches = get_close_matches(col_ref.lower(), [c.lower() for c in all_cols], n=1, cutoff=0.7)
            if matches:
                best = col_lower_map[matches[0]]
                logger.info(f"Plan repair: {col_ref!r} → {best!r} in step {step['id']}")
                params[param_key] = best

        # Fix conditions list
        for cond in params.get("conditions", []):
            col_ref = cond.get("col")
            if col_ref and col_ref.lower() not in {c.lower() for c in all_cols}:
                matches = get_close_matches(col_ref.lower(), [c.lower() for c in all_cols], n=1, cutoff=0.7)
                if matches:
                    cond["col"] = col_lower_map[matches[0]]

    return plan


# ══════════════════════════════════════════════════════════════════════════════
#  SINGLETON
# ══════════════════════════════════════════════════════════════════════════════

_planner_instance: Optional[QueryPlanner] = None

def get_query_planner(llm_service=None) -> QueryPlanner:
    global _planner_instance
    if _planner_instance is None and llm_service is not None:
        _planner_instance = QueryPlanner(llm_service)
    return _planner_instance
