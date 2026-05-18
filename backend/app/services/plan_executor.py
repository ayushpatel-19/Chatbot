# """
# plan_executor.py — Multi-Step Query Plan Execution
# ====================================================

# Runs a multi-step query plan produced by the planner, executing each step against DataFrames in sequence and managing intermediate results.
# """

# import logging
# from typing import Dict, List, Optional
# import pandas as pd

# from app.services.capability_registry import capability_registry
# from app.services.entity_linker import get_entity_graph, join_sources

# logger = logging.getLogger(__name__)


# class PlanExecutor:
#     """
#     Executes a multi-step query plan, managing intermediate DataFrames.
#     """

#     def __init__(self, sources: List[Dict], llm_service=None, relationship_graph=None, strict_joins: bool = False):
#         self.sources = sources
#         self.source_map = {s["name"]: s["dataframe"] for s in sources}
#         self.llm_service = llm_service
#         self.relationship_graph = relationship_graph
#         self.strict_joins = strict_joins
#         self._workspace: Dict[str, pd.DataFrame] = {}  # step alias → DataFrame

#     def _resolve_source(self, source_ref: str) -> Optional[pd.DataFrame]:
#         """
#         Resolve a source reference: either a dataset name or a step alias.
#         """
#         if source_ref in self._workspace:
#             return self._workspace[source_ref]
#         if source_ref in self.source_map:
#             return self.source_map[source_ref]
#         # Fuzzy match against source names
#         lower_map = {n.lower(): n for n in self.source_map}
#         if source_ref.lower() in lower_map:
#             return self.source_map[lower_map[source_ref.lower()]]
#         logger.warning(f"Source {source_ref!r} not found. Available: {list(self.source_map.keys())}")
#         return None

#     def _resolve_join_step(self, params: Dict) -> Optional[pd.DataFrame]:
#         """
#         Execute a join step using EntityRelationshipGraph.
#         Falls back to explicit join keys if provided in params.
#         """
#         left_ref = params.get("left")
#         right_ref = params.get("right")
#         on_left = params.get("on_left")
#         on_right = params.get("on_right")
#         how = params.get("how", "inner")

#         left_df = self._resolve_source(left_ref)
#         right_df = self._resolve_source(right_ref)

#         if left_df is None or right_df is None:
#             logger.error(f"Join failed: left={left_ref!r}, right={right_ref!r}")
#             return None

#         # Use explicit keys if provided
#         if on_left and on_right:
#             left_col = self._find_col(left_df, on_left)
#             right_col = self._find_col(right_df, on_right)
#             if left_col and right_col:
#                 try:
#                     suffix = f"_{right_ref.replace(' ','_')}"
#                     merged = pd.merge(
#                         left_df, right_df,
#                         left_on=left_col, right_on=right_col,
#                         how=how, suffixes=("", suffix)
#                     )
#                     logger.info(f"Join {left_ref} ↔ {right_ref} on {left_col}={right_col}: {len(merged)} rows")
#                     return merged
#                 except Exception as e:
#                     logger.error(f"Explicit join failed: {e}")

#         if self.relationship_graph is not None:
#             spec = self.relationship_graph.best_join_key(left_ref, right_ref)
#             if spec is not None:
#                 try:
#                     suffix = f"_{right_ref.replace(' ','_')}"
#                     merged = pd.merge(
#                         left_df,
#                         right_df,
#                         left_on=spec.left_col,
#                         right_on=spec.right_col,
#                         how=how,
#                         suffixes=("", suffix)
#                     )
#                     logger.info(
#                         f"Strict join {left_ref} â†” {right_ref} on {spec.left_col}={spec.right_col}: {len(merged)} rows"
#                     )
#                     return merged
#                 except Exception as e:
#                     logger.error(f"Strict join failed: {e}")
#                     return None
#             if self.strict_joins:
#                 logger.error(f"Strict join refused: {left_ref!r} â†” {right_ref!r}")
#                 return None

#         # Auto-join via entity graph
#         graph = get_entity_graph()
#         merged = join_sources(
#             self.sources,
#             [left_ref, right_ref],
#             graph,
#             how=how,
#         )
#         if merged is not None:
#             return merged

#         if self.strict_joins:
#             logger.error(f"Strict join blocked common-column fallback: {left_ref!r} â†” {right_ref!r}")
#             return None

#         # Last resort: merge on common columns
#         common = list(set(left_df.columns) & set(right_df.columns))
#         if common:
#             logger.info(f"Fallback join on common columns: {common[:3]}")
#             try:
#                 return pd.merge(left_df, right_df, on=common[:1], how=how)
#             except Exception:
#                 pass

#         logger.error(f"Cannot join {left_ref!r} ↔ {right_ref!r}")
#         return None

#     def _find_col(self, df: pd.DataFrame, col_ref: str) -> Optional[str]:
#         """Case-insensitive column lookup."""
#         if col_ref in df.columns:
#             return col_ref
#         lower_map = {c.lower(): c for c in df.columns}
#         return lower_map.get(col_ref.lower())

#     async def execute(self, plan: Dict) -> Dict:
#         """
#         Execute a query plan. Returns the result of the final step.

#         Args:
#             plan: Structured plan from QueryPlanner

#         Returns:
#             Result dict with type, formatted_answer, etc.
#         """
#         # Handle unsupported queries
#         if plan.get("intent") == "unsupported" or plan.get("unsupported_reason"):
#             return {
#                 "type": "not_supported",
#                 "response": plan.get("unsupported_reason", "Query not supported."),
#                 "confidence": 0.99,
#             }

#         # Handle clarification requests
#         if plan.get("clarification_needed"):
#             return {
#                 "type": "clarification_needed",
#                 "response": plan["clarification_needed"],
#                 "confidence": 0.9,
#             }

#         steps = plan.get("steps", [])
#         if not steps:
#             return {"type": "error", "response": "Empty query plan.", "confidence": 0.1}

#         plan.get("final_step", steps[-1].get("output_as", "result"))
#         last_result = None

#         context = {
#             "llm_service": self.llm_service,
#             "sources": self.sources,
#             "source_map": self.source_map,
#         }

#         for step in steps:
#             step_id = step.get("id", "?")
#             op = step.get("op", "")
#             params = step.get("params", {})
#             output_as = step.get("output_as", step_id)

#             logger.info(f"Executing step [{step_id}]: op={op!r}, output_as={output_as!r}")

#             # ── JOIN STEP (special: doesn't use capability_registry) ──────────
#             if op == "join":
#                 merged = self._resolve_join_step(params)
#                 if merged is None:
#                     return {
#                         "type": "error",
#                         "response": f"Could not join datasets: {params.get('left')} ↔ {params.get('right')}. "
#                                     "Ensure they share a common key (customer ID, name, etc.)",
#                         "confidence": 0.3,
#                     }
#                 self._workspace[output_as] = merged
#                 logger.info(f"  → Join result stored as {output_as!r}: {len(merged)} rows")
#                 continue

#             # ── RESOLVE INPUT DATAFRAME ───────────────────────────────────────
#             source_ref = params.get("source") or (steps[0].get("output_as") if len(steps) > 1 else None)

#             # If source_ref points to a previous step output, use workspace
#             if source_ref and source_ref in self._workspace:
#                 df = self._workspace[source_ref]
#             elif source_ref:
#                 df = self._resolve_source(source_ref)
#             else:
#                 # Default to the "best" source or last workspace entry
#                 if self._workspace:
#                     df = list(self._workspace.values())[-1]
#                 elif self.sources:
#                     # #63 — Log explicitly rather than silently using sources[0].
#                     # A plan that omits the source reference should produce a
#                     # visible warning so it can be debugged, not a silent wrong result.
#                     logger.error(
#                         "[plan_executor] Step %s: no source_ref in plan and no workspace — "
#                         "falling back to first loaded source '%s'. "
#                         "The LLM plan may have omitted the 'source' field.",
#                         step_id, self.sources[0].get("name", "unknown")
#                     )
#                     df = self.sources[0]["dataframe"]
#                 else:
#                     df = pd.DataFrame()

#             if df is None or len(df) == 0:
#                 logger.warning(f"Step {step_id}: empty DataFrame for op={op!r}")
#                 df = pd.DataFrame()

#             # ── CAPABILITY EXECUTION ──────────────────────────────────────────
#             if not capability_registry.can_handle(op):
#                 # #58 — Return an error result instead of silently skipping the step.
#                 # "continue" meant the executor returned the previous step's result
#                 # as if this step succeeded — the user got a wrong answer with no
#                 # indication that the requested operation didn't exist.
#                 logger.warning(
#                     "[plan_executor] Unknown op %r in step %s — returning error. "
#                     "Known ops: %s",
#                     op, step_id,
#                     ", ".join(sorted(capability_registry._handlers.keys()))
#                 )
#                 return {
#                     "type": "error",
#                     "response": (
#                         f"I don't know how to perform the operation '{op}'. "
#                         f"This is likely a planning error — please rephrase your question."
#                     ),
#                     "confidence": 0.0,
#                     "_unknown_op": op,
#                     "_step_id": step_id,
#                 }

#             # Async capabilities (explain)
#             import inspect
#             handler = capability_registry._handlers.get(op)
#             if handler and inspect.iscoroutinefunction(handler):
#                 result = await handler(df, params, context)
#             else:
#                 result = capability_registry.execute(op, df, params, context)

#             last_result = result

#             # Store output DataFrame if result has records (for chaining)
#             if "records" in result and result["records"]:
#                 try:
#                     self._workspace[output_as] = pd.DataFrame(result["records"])
#                 except Exception:
#                     pass

#         # Return the final step's result
#         if last_result is None:
#             return {
#                 "type": "error",
#                 "response": "Query plan produced no result.",
#                 "confidence": 0.1,
#             }

#         return last_result

#     async def execute_with_fallback(self, plan: Dict, legacy_fn=None) -> Dict:
#         """
#         Execute plan
#         if it fails or is a legacy fallback, call legacy_fn.
#         """
#         if plan.get("intent") == "_legacy_fallback" and legacy_fn is not None:
#             logger.info("Using legacy query engine (LLM planning unavailable)")
#             return await legacy_fn()

#         try:
#             result = await self.execute(plan)
#             if result.get("type") == "error" and legacy_fn is not None:
#                 logger.info(f"Plan execution failed ({result.get('response','')}), falling back to legacy")
#                 return await legacy_fn()
#             return result
#         except Exception as e:
#             logger.error(f"PlanExecutor.execute failed: {e}", exc_info=True)
#             if legacy_fn is not None:
#                 return await legacy_fn()
#             return {"type": "error", "response": f"Execution error: {e}", "confidence": 0.1}
