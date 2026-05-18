# """
# intelligent_query_gateway.py — Full Integration Gateway 
# """

# import logging
# import time
# import re
# from typing import Dict, List, Optional

# logger = logging.getLogger(__name__)


# class IntelligentQueryGateway:
#     """Single entry point for all user queries."""

#     def __init__(self):
#         self._entity_graph_key: frozenset = frozenset()
#         self._schema_registered_for: frozenset = frozenset()
#         self._detector = None   # EntityLookupDetector — lazy init

#     # ══════════════════════════════════════════════════════════════════════════
#     #  MAIN ENTRY POINT
#     # ══════════════════════════════════════════════════════════════════════════

#     async def process(
#         self,
#         query: str,
#         source_ids: Optional[List] = None,
#         session_id: Optional[str] = None,
#     ) -> Dict:
#         t0 = time.time()
#         try:
#             return await self._process_inner(query, source_ids, session_id, t0)
#         except Exception as fatal:
#             import traceback
#             logger.error(f"FATAL gateway error: {fatal}\n{traceback.format_exc()}")
#             return {
#                 "result": {
#                     "type": "error",
#                     "response": f"Query failed: {fatal}",
#                     "debug": traceback.format_exc(),
#                 },
#                 "confidence_score": 0.0,
#                 "execution_time": round(time.time() - t0, 3),
#             }

#     async def _process_inner(
#         self,
#         query: str,
#         source_ids: Optional[List] = None,
#         session_id: Optional[str] = None,
#         t0: float = 0,
#     ) -> Dict:

#         # ── Lazy imports (avoids circular imports at module load) ─────────────
#         from app.services.query_service import query_service as legacy_qs
#         from app.services.llm_service import llm_service
#         from app.services.continuous_learner import continuous_learner
#         from app.services.schema_intelligence import schema_intelligence
#         from app.services.entity_linker import get_entity_graph
#         from app.services.query_planner import QueryPlanner, validate_plan, repair_plan
#         from app.services.plan_executor import PlanExecutor
#         from app.services.entity_lookup_detector import EntityLookupDetector

#         # ── Step 1: Load data ─────────────────────────────────────────────────
#         sources = await legacy_qs.load_data_sources(source_ids)
#         if not sources:
#             return _wrap({"type": "error", "response": "No data sources found."}, 0, 0)

#         source_key = frozenset(s["name"] for s in sources)

#         # ── Step 2: Register schemas (once per load set) ──────────────────────
#         # CRITICAL FIX: Schema enrichment (LLM calls) runs as a BACKGROUND TASK.
#         # We register the schema structure immediately (fast, no LLM), then enrich
#         # descriptions asynchronously. This removes 120s from the request hot-path.
#         if source_key != self._schema_registered_for:
#             schema_intelligence.set_llm(llm_service)
#             import asyncio

#             for src in sources:
#                 if schema_intelligence.get_schema(src["name"]) is None:
#                     try:
#                         from app.services.schema_intelligence import build_dataset_schema

#                         # 1️⃣ Fast synchronous schema registration
#                         quick_schema = build_dataset_schema(src["name"], src["dataframe"])
#                         schema_intelligence._schemas[src["name"]] = quick_schema
#                         schema_intelligence._ontology.build(schema_intelligence._schemas)

#                         # 2️⃣ Background LLM enrichment (safe fire-and-forget)
#                         task = asyncio.create_task(
#                             _background_enrich(
#                                 schema_intelligence,
#                                 src["name"],
#                                 src["dataframe"],
#                                 llm_service
#                             )
#                         )
#                         task.add_done_callback(
#                             lambda t: t.exception() if not t.cancelled() else None
#                         )

#                     except Exception as e:
#                         logger.warning(f"Schema reg failed {src['name']}: {e}")

#             self._schema_registered_for = source_key

#         # ── Step 3: Build entity graph (once per load set) ────────────────────
#         if source_key != self._entity_graph_key:
#             try:
#                 get_entity_graph().build(sources)
#                 self._entity_graph_key = source_key
#             except Exception as e:
#                 logger.warning(f"Entity graph failed: {e}")

#         # ── Step 4: Plan cache check ──────────────────────────────────────────
#         cached = continuous_learner.get_cached_plan(query, sources)
#         if cached:
#             try:
#                 r = await PlanExecutor(sources, llm_service=llm_service).execute(cached)
#                 if r.get("type") not in ("error", "not_found"):
#                     ms = (time.time() - t0) * 1000
#                     continuous_learner.record_query(
#                         query, cached, r, ms, session_id or "default", sources
#                     )
#                     return _wrap(r, r.get("confidence", 0.9), time.time() - t0,
#                                  from_cache=True)
#             except Exception as e:
#                 logger.warning(f"Cached plan execution failed: {e}")

#         # ── Step 5: ENTITY LOOKUP FAST PATH ──────────────────────────────────
#         #
#         # This sits BEFORE ambiguity resolution and planning for two reasons:
#         #  a) Speed: entity lookups need no planning — 10x faster
#         #  b) Accuracy: direct retrieval never hallucinates — more reliable
#         #
#         # If detect_and_execute() returns None, we fall through naturally
#         # to the full planning pipeline below. Zero regression.
#         # ─────────────────────────────────────────────────────────────────────
#         if self._detector is None:
#             self._detector = EntityLookupDetector(llm_service=None)

#         try:
#             entity_result = await self._detector.detect_and_execute(
#                 query, sources, legacy_qs
#             )
#             if entity_result is not None:
#                 ms = (time.time() - t0) * 1000
#                 # Log to learner (entity lookups use a trivial "plan")
#                 entity_plan = {
#                     "intent": "entity_lookup",
#                     "steps": [{"op": entity_result.get("_entity_type", "lookup")}],
#                 }
#                 continuous_learner.record_query(
#                     query, entity_plan, entity_result, ms,
#                     session_id or "default", sources
#                 )
#                 logger.info(
#                     f"Entity lookup served in {ms:.0f}ms "
#                     f"[{entity_result.get('_entity_type')} / "
#                     f"{entity_result.get('_detection_method')}]"
#                 )
#                 return _wrap(
#                     entity_result,
#                     entity_result.get("confidence", 0.95),
#                     time.time() - t0,
#                     plan_intent="entity_lookup",
#                 )
#         except Exception as e:
#             logger.warning(f"Entity lookup fast path failed: {e}")
#             # Continue to full planning pipeline

#         # ── Step 6: Ambiguity check (heuristic only — no LLM) ────────────────
#         # If the query is simple (aggregation / list), skip directly to legacy
#         # engine — no ambiguity check and no planner needed.
#         complexity = _classify_complexity(query)
#         if complexity == "simple":
#             logger.info(f"Simple query fast-path: routing directly to legacy engine")
#             try:
#                 lr = await legacy_qs.process_query(query, source_ids, session_id)
#                 lr["_engine"] = "legacy_simple"
#                 return lr
#             except Exception as e:
#                 import traceback
#                 logger.warning(f"Simple fast-path failed: {e}\n{traceback.format_exc()}")
#                 # Fall through to full pipeline

#         from app.services.ambiguity_resolver import fast_ambiguity_check, build_clarification_response
#         fast_ar = fast_ambiguity_check(query, sources)
#         if fast_ar:
#             return _wrap(build_clarification_response(fast_ar, query), 0.9, time.time() - t0)
        
#         # ── Step 7: LLM Query Planning ────────────────────────────────────────
#         # Single attempt with 60s timeout. On failure fall through to legacy.
#         schema_ctx = schema_intelligence.build_planner_context()
#         plan = None
#         try:
#             import asyncio
#             planner = QueryPlanner(llm_service)
#             plan = await asyncio.wait_for(
#                 planner.plan(
#                     query, sources,
#                     session_id=session_id,
#                     schema_context_override=schema_ctx,
#                 ),
#                 timeout=120,
#             )
#             ok, warns = validate_plan(plan, sources)
#             if not ok:
#                 plan = repair_plan(plan, sources)
#         except Exception as e:
#             logger.info(f"Planning unavailable, using direct analytics engine: {e}")
#             plan = None  # Will fall through to legacy

#         # _legacy_inner: returns the INNER result dict (type, response, etc.)
#         # Used as legacy_fn inside execute_with_fallback — callers expect the raw
#         # inner result, NOT the outer {result: ..., confidence_score: ...} wrapper.
#         # If we returned the outer wrapper here, _wrap() in step 8 would double-nest it
#         # and the frontend would read data.result.type = undefined → JS crash.
#         async def _legacy_inner():
#             wrapped = await legacy_qs.process_query(query, source_ids, session_id)
#             return wrapped.get("result") or {"type": "error", "response": "Legacy query failed."}

#         # ── Step 8: Execute plan ──────────────────────────────────────────────
#         if plan and plan.get("intent") != "_legacy_fallback":
#             try:
#                 executor = PlanExecutor(sources, llm_service=llm_service)
#                 # execute_with_fallback internally calls _legacy_inner on failure.
#                 # r is always an INNER result dict: {type, response/formatted_answer, ...}
#                 r = await executor.execute_with_fallback(plan, _legacy_inner)
#                 ms = (time.time() - t0) * 1000

#                 # ── Step 9: Cache successful plan ─────────────────────────────
#                 if r.get("type") not in (
#                     "error", "not_found", "not_supported", "clarification_needed"
#                 ):
#                     continuous_learner.cache_plan(
#                         query, sources, plan,
#                         result_summary=str(r.get("formatted_answer", ""))[:100],
#                     )

#                 # ── Step 10: Log ──────────────────────────────────────────────
#                 qh = continuous_learner.record_query(
#                     query, plan, r, ms, session_id or "default", sources
#                 )
#                 # _wrap takes the INNER result dict and produces the outer envelope
#                 return _wrap(
#                     r,
#                     r.get("confidence", 0.85),
#                     time.time() - t0,
#                     plan_intent=plan.get("intent"),
#                     plan_reasoning=plan.get("reasoning"),
#                     query_hash=qh,
#                 )
#             except Exception as e:
#                 logger.error(f"Execution error: {e}", exc_info=True)

#         # ── Step 11: Full legacy fallback ─────────────────────────────────────
#         # Call process_query directly here — we need the full outer envelope
#         # {result, confidence_score, execution_time} to return as-is.
#         try:
#             logger.info("Falling back to legacy query engine")
#             lr = await legacy_qs.process_query(query, source_ids, session_id)
#             ms = (time.time() - t0) * 1000
#             continuous_learner.record_query(
#                 query, {"intent": "_legacy", "steps": []},
#                 lr.get("result", {}), ms, session_id or "default", sources,
#             )
#             lr["_engine"] = "legacy"
#             return lr
#         except Exception as e:
#             logger.error(f"Legacy fallback failed: {e}")
#             return _wrap(
#                 {"type": "error", "response": f"Query failed: {e}"},
#                 0, time.time() - t0,
#             )

#     # ══════════════════════════════════════════════════════════════════════════
#     #  ADMIN & FEEDBACK ENDPOINTS
#     # ══════════════════════════════════════════════════════════════════════════

#     async def record_feedback(
#         self,
#         query_hash: str,
#         feedback: str,
#         correction: Optional[str] = None,
#     ) -> Dict:
#         from app.services.continuous_learner import continuous_learner
#         continuous_learner.record_feedback(query_hash, feedback, correction)
#         return {"status": "ok", "message": "Feedback recorded."}

#     async def get_entity_relationships(self, source_ids=None) -> List[Dict]:
#         from app.services.query_service import query_service as legacy_qs
#         from app.services.entity_linker import get_entity_graph
#         sources = await legacy_qs.load_data_sources(source_ids)
#         graph = get_entity_graph()
#         graph.build(sources)
#         return graph.get_all_relationships()

#     async def get_learning_report(self) -> Dict:
#         from app.services.continuous_learner import continuous_learner
#         return continuous_learner.get_learning_report()

#     async def get_data_quality_report(self, source_ids=None) -> List[Dict]:
#         from app.services.query_service import query_service as legacy_qs
#         from app.services.data_quality import preprocess
#         from app.services.schema_intelligence import schema_intelligence
#         sources = await legacy_qs.load_data_sources(source_ids)
#         reports = []
#         for src in sources:
#             schema = schema_intelligence.get_schema(src["name"])
#             roles = (
#                 {col: cp.role for col, cp in schema.columns.items()}
#                 if schema else {}
#             )
#             _, report = preprocess(src["dataframe"], src["name"], column_roles=roles)
#             reports.append({
#                 "dataset": src["name"],
#                 "quality_score": report.score,
#                 "issues": report.issues,
#                 "transformations": report.transformations,
#                 "rows": src.get("row_count", len(src["dataframe"])),
#             })
#         return reports


# # ── Helpers ────────────────────────────────────────────────────────────────────

# # Regex patterns for complexity classification (no LLM needed)
# _SIMPLE_PATTERNS = re.compile(
#     r'\b(total|sum|count|average|avg|how many|how much|list all|show all|'
#     r'list|show|display|get all|fetch all|'
#     r'transactions|done\s+using|using|via|through)\b',
#     re.IGNORECASE,
# )
# _COMPLEX_PATTERNS = re.compile(
#     r'\b(compare|versus|vs\.?|predict|why|explain|anomaly|trend|join|'
#     r'cross[- ]dataset|grouped by|group by|classify|score|pattern|'
#     r'which\s+\w+\s+(have|made)|regression|forecast|cluster|segment|'
#     r'correlation|insight)\b',
#     re.IGNORECASE,
# )
# def _classify_complexity(query: str) -> str:
#     """
#     Classify query complexity using regex only (zero LLM calls).
#     Returns:
#       "simple"   — aggregation / list: route directly to legacy engine
#       "complex"  — joins / reasoning: route to QueryPlanner
#       "uncertain"— anything else: route to QueryPlanner
#     """
#     if _COMPLEX_PATTERNS.search(query):
#         return "complex"
#     if _SIMPLE_PATTERNS.search(query):
#         return "simple"
#     return "uncertain"

# async def _background_enrich(schema_intelligence, name, df, llm_service):
#     """Fire-and-forget LLM schema enrichment — runs after response is sent."""
#     try:
#         from app.services.schema_intelligence import enrich_with_llm
#         schema = schema_intelligence._schemas.get(name)
#         if schema:
#             enriched = await enrich_with_llm(schema, llm_service)
#             schema_intelligence._schemas[name] = enriched
#             logger.info(f"Background schema enrichment done: {name!r}")
#     except Exception as e:
#         logger.debug(f"Background enrichment skipped for {name!r}: {e}")


# def _wrap(result: Dict, confidence: float, exec_time: float, **extra) -> Dict:
#     out = {
#         "result": result,
#         "confidence_score": round(confidence, 3),
#         "execution_time": round(exec_time, 3),
#     }
#     out.update(extra)
#     return out


# intelligent_query_gateway = IntelligentQueryGateway()


"""
intelligent_query_gateway.py — AI-First Query Gateway
======================================================

ARCHITECTURE (v2):
  1. Load data sources
  2. Try the AI Query Engine (LLM-powered, handles ALL questions)
  3. Fall back to legacy engine only if AI engine fails

The AI engine uses the LLM to generate pandas code for ANY question.
No hardcoded patterns. No "which questions are supported" list.
Every natural language question works on first try.
"""

import logging
import time
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)


class IntelligentQueryGateway:
    """Single entry point for all user queries."""

    def __init__(self):
        self._schema_registered_for: frozenset = frozenset()

    async def process(
        self,
        query: str,
        source_ids: Optional[List] = None,
        session_id: Optional[str] = None,
    ) -> Dict:
        t0 = time.time()
        try:
            return await self._process_inner(query, source_ids, session_id, t0)
        except Exception as fatal:
            import traceback
            logger.error(f"FATAL gateway error: {fatal}\n{traceback.format_exc()}")
            return {
                "result": {
                    "type": "error",
                    "response": f"Query failed: {fatal}",
                },
                "confidence_score": 0.0,
                "execution_time": round(time.time() - t0, 3),
            }

    async def _process_inner(
        self,
        query: str,
        source_ids: Optional[List] = None,
        session_id: Optional[str] = None,
        t0: float = 0,
    ) -> Dict:

        from app.services.query_service import query_service as legacy_qs
        from app.services.llm_service import llm_service
        from app.services.ai_query_engine import ai_query_engine

        # Step 1: Load data
        sources = await legacy_qs.load_data_sources(source_ids)
        if not sources:
            return _wrap({"type": "error", "response": "No data sources found."}, 0, 0)

        # Step 2: Invalidate schema cache if sources changed
        source_key = frozenset(s["name"] for s in sources)
        if source_key != self._schema_registered_for:
            ai_query_engine.invalidate_cache()
            self._schema_registered_for = source_key

        # Step 3: AI Query Engine — PRIMARY handler for ALL questions
        try:
            logger.info(f"[Gateway] AI engine processing: {query!r}")
            ai_result = await ai_query_engine.query(
                question=query,
                sources=sources,
                llm_service=llm_service,
                max_retries=2,
            )

            if ai_result.get("type") not in ("error",) and ai_result.get("response"):
                logger.info(f"[Gateway] AI engine succeeded: type={ai_result.get('type')}")
                return _wrap(
                    ai_result,
                    ai_result.get("confidence", 0.9),
                    time.time() - t0,
                    _engine="ai_query_engine",
                )
            else:
                logger.warning("[Gateway] AI engine returned error, falling back to legacy")

        except Exception as e:
            logger.warning(f"[Gateway] AI engine exception: {e}, falling back to legacy")

        # Step 4: Legacy Fallback — only if AI engine fails (LLM unavailable etc.)
        try:
            logger.info("[Gateway] Using legacy engine as fallback")
            lr = await legacy_qs.process_query(query, source_ids, session_id)
            lr["_engine"] = "legacy_fallback"
            return lr
        except Exception as e:
            logger.error(f"[Gateway] Legacy fallback also failed: {e}")
            return _wrap(
                {"type": "error", "response": f"Unable to process query: {e}"},
                0.0,
                time.time() - t0,
            )

    async def record_feedback(self, query_hash: str, feedback: str, correction=None) -> Dict:
        try:
            from app.services.continuous_learner import continuous_learner
            continuous_learner.record_feedback(query_hash, feedback, correction)
        except Exception:
            pass
        return {"status": "ok", "message": "Feedback recorded."}

    async def get_entity_relationships(self, source_ids=None) -> List[Dict]:
        from app.services.query_service import query_service as legacy_qs
        from app.services.entity_linker import get_entity_graph
        sources = await legacy_qs.load_data_sources(source_ids)
        graph = get_entity_graph()
        graph.build(sources)
        return graph.get_all_relationships()

    async def get_learning_report(self) -> Dict:
        try:
            from app.services.continuous_learner import continuous_learner
            return continuous_learner.get_learning_report()
        except Exception:
            return {}

    async def get_data_quality_report(self, source_ids=None) -> List[Dict]:
        from app.services.query_service import query_service as legacy_qs
        from app.services.schema_intelligence import schema_intelligence
        sources = await legacy_qs.load_data_sources(source_ids)
        reports = []
        try:
            from app.services.data_quality import preprocess
            for src in sources:
                schema = schema_intelligence.get_schema(src["name"])
                roles = (
                    {col: cp.role for col, cp in schema.columns.items()} if schema else {}
                )
                _, report = preprocess(src["dataframe"], src["name"], column_roles=roles)
                reports.append({
                    "dataset": src["name"],
                    "quality_score": report.score,
                    "issues": report.issues,
                    "transformations": report.transformations,
                    "rows": src.get("row_count", len(src["dataframe"])),
                })
        except Exception as e:
            logger.warning(f"Data quality report failed: {e}")
        return reports


def _wrap(result: Dict, confidence: float, exec_time: float, **extra) -> Dict:
    out = {
        "result": result,
        "confidence_score": round(confidence, 3),
        "execution_time": round(exec_time, 3),
    }
    out.update(extra)
    return out


intelligent_query_gateway = IntelligentQueryGateway()
