"""
routers/query.py — Query Endpoints
=====================================

All user query traffic enters here.

Endpoints:
  POST /query/ask                   — main query endpoint (→ intelligent_query_gateway)
  POST /query/gateway/feedback      — thumbs up/down on a result
  GET  /query/admin/learning-report — cache hit rates, failure patterns
  GET  /query/admin/entity-relationships — cross-dataset join keys
  GET  /query/admin/data-quality    — data quality scores per source
  POST /query/summarize             — executive summary for a single record
  POST /query/refine_person         — apply multi-select filters to a person search
  POST /query/resolve               — user clicked a disambiguation option
  POST /query/disambiguation_choice — legacy alias for /resolve
  POST /query/executive_summary     — narrative summary for a record
  POST /query/feedback              — mark result correct/incorrect

Routing:
  /ask → IntelligentQueryGateway
    ├── cache hit? → return cached
    ├── exact_lookup / source_info → legacy QueryService (no LLM)
    ├── PandasCodeEngine (LLM writes + executes pandas code)
    └── legacy QueryService fallback (rule-based, LLM down)
"""
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from app.services.query_service import query_service
from app.models.database import SessionLocal, Query as QueryModel
from typing import List, Optional, Dict, Any
from fastapi.responses import StreamingResponse, Response
from app.services.llm_service import llm_service
from app.services.query_service import generate_executive_summary
from app.auth import require_user, TokenData
from app.metrics import observe_chatbot_request, record_chatbot_tokens
import logging
from datetime import datetime
from app.services.llm_service import reset_request_token_usage, get_request_token_usage
import re

from app.services.session_store import session_store

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/query", tags=["query"])

try:
    from app.services.preference_service import preference_service
    PREFS_OK = True
except ImportError:
    PREFS_OK = False
    preference_service = None


# ─── Request Models ────────────────────────────────────────────────────────────

class QueryRequest(BaseModel):
    # SECURITY FIX: max_length=4096 prevents oversized prompts from consuming
    # a 120-second LLM slot per request (trivial DoS without this).
    query: str = Field(..., min_length=1, max_length=4096)
    source_ids: Optional[List[int]] = None
    session_id: Optional[str] = Field(default=None, max_length=128)
    # SECURITY FIX: client session IDs are treated as conversation handles
    # only. The backend always scopes them to the authenticated user before
    # reading or writing any session state.


_SESSION_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{5,127}$")


def _resolve_session_ids(
    username: str,
    raw_session_id: Optional[str],
    *,
    create_if_missing: bool = True,
) -> tuple[Optional[str], Optional[str]]:
    client_session_id = (raw_session_id or "").strip()

    if client_session_id.startswith(f"{username}:"):
        client_session_id = client_session_id.split(":", 1)[1].strip()

    if client_session_id.lower() == "default":
        client_session_id = ""

    if client_session_id and not _SESSION_ID_RE.fullmatch(client_session_id):
        client_session_id = ""

    if not client_session_id:
        if not create_if_missing:
            return None, None
        client_session_id = session_store.new_session_id()

    return client_session_id, f"{username}:{client_session_id}"


class SummarizeRequest(BaseModel):
    record: Dict[str, Any]
    source_name: str = ""
    source_columns: List[str] = []


class ResolveRequest(BaseModel):
    """
    Sent when user clicks a disambiguation option.
    Works for both:
      - Column-name match options  (pre_filter = None)
      - Value-filter options       (pre_filter = {"column":..., "value":..., ...})
    """
    query: str                              # original query text
    chosen_column: str                      # column user clicked
    source_name: Optional[str] = None      # source the column belongs to
    source_ids: Optional[List[int]] = None
    session_id: Optional[str] = None
    pre_filter: Optional[Dict[str, Any]] = None   # U3: value-filter context


class RefinePersonRequest(BaseModel):
    """Multi-select filter refinement for smart_disambiguation results."""
    name: str                              # the name originally searched
    active_filters: List[Dict[str, Any]]  # [{filter_type, filter_value}, ...]
    source_ids: Optional[List[int]] = None
    session_id: Optional[str] = None


class ReportRequest(BaseModel):
    """
    Download a report for a previous query result.

    Either supply `records` directly (when the frontend already has them)
    or supply `query` to re-run the query pipeline and generate the report
    from the fresh results.

    fmt: "pdf" | "excel"
    """
    query: str = Field(default="", max_length=4096)
    fmt: str = Field(default="pdf", pattern=r"^(pdf|excel|xlsx)$")
    source_ids: Optional[List[int]] = None
    session_id: Optional[str] = Field(default=None, max_length=128)
    # Optional pre-fetched records — skip re-querying when supplied
    records: Optional[List[Dict[str, Any]]] = None
    columns: Optional[List[str]] = None
    title: Optional[str] = Field(default=None, max_length=200)


# ─── Endpoints ─────────────────────────────────────────────────────────────────

@router.post("/ask")
async def ask_query(request: Request, _user: TokenData = Depends(require_user)):
    import time as _time
    _t0 = _time.perf_counter()
    endpoint = request.url.path
    method = request.method #get Http method POST/GET
    status_code = "200"
    logger.debug("[ASK] request received") #Writes a debug log saying the request arrived.
    try:
        body = await request.json() #read the JSON body
        # print(body) if want to see the json.
        
        query_text = body.get("query") or body.get("question") or body.get("text", "")
        source_ids = body.get("source_ids") # ← from the JSON body
        # query_mode: "auto" | "rag" | "tabular"
        # Sent by the frontend pipeline toggle.  Defaults to "auto" so existing
        # callers that don't send the field continue to work unchanged.
        query_mode = body.get("query_mode", "auto")
        if query_mode not in ("auto", "rag", "tabular"):
            query_mode = "auto"

        client_session_id, session_id = _resolve_session_ids(_user.username, body.get("session_id")) #Builds session IDs.

        logger.debug("[ASK] query=%r mode=%r elapsed=%.3fs", query_text, query_mode, _time.perf_counter()-_t0)

        from app.services.intelligent_query_gateway import intelligent_query_gateway
        reset_request_token_usage()
        result = await intelligent_query_gateway.process(
            query_text,
            source_ids=source_ids,
            session_id=session_id,
            user_id=_user.username,
            query_mode=query_mode,
        )
        try:
            db = SessionLocal()
            db.add(QueryModel(
                user_query=query_text,
                result=str(result.get("response", "")),
                confidence_score=result.get("confidence", 0.7),
                execution_time=result.get("_elapsed_ms", 0) / 1000,
            ))
            db.commit()
            db.close()
        except Exception:
            pass  # non-fatal
        logger.debug("[ASK] done elapsed=%.3fs", _time.perf_counter()-_t0) #Logs total processing time after completion.
        if "result" not in result:
            result = {"result": result, "confidence_score": 0.5, "execution_time": 0}
        if result["result"] is None:
            result["result"] = {"type": "error", "response": "No result returned."}
        token_usage = get_request_token_usage()
        result["session_id"] = client_session_id
        result["token_usage"] = token_usage
        record_chatbot_tokens(
            endpoint,
            token_usage.get("prompt_tokens", 0),
            token_usage.get("completion_tokens", 0),
        )
        return result
    except HTTPException as exc:
        status_code = str(exc.status_code)
        raise
    except Exception as exc:
        status_code = "500"
        logger.exception("Unhandled error in /query/ask")
        raise HTTPException(status_code=500, detail="Internal server error") from exc

    finally:
        observe_chatbot_request(
            endpoint=endpoint,
            method=method,
            status_code=status_code,
            duration_seconds=_time.perf_counter() - _t0,
        )


@router.post("/ask/stream")
async def ask_query_stream(request: Request, _user: TokenData = Depends(require_user)):
    """
    Streaming variant of /ask.

    Returns a text/event-stream (SSE) response so the frontend can render
    tokens as they arrive from the LLM rather than waiting up to 90 seconds
    for the full response.

    Protocol:
      Each SSE event is a JSON object on a single line:
        data: {"type": "token", "text": "..."}\\n\\n
      Final event signals completion:
        data: {"type": "done", "metadata": {...}}\\n\\n
      On error:
        data: {"type": "error", "message": "..."}\\n\\n

    CHANGE: This wires the existing llm_service.generate_stream() that was
    already implemented but not connected to any endpoint. The gateway's
    intent classification and data-lookup paths (no LLM) still return a
    full JSON object via a single "done" event so the frontend can use
    one code path for both streaming and non-streaming results.
    """
    import json as _json
    import time as _time

    body = await request.json()
    query_text = body.get("query") or body.get("question") or body.get("text", "")
    source_ids = body.get("source_ids")
    query_mode = body.get("query_mode", "auto")
    if query_mode not in ("auto", "rag", "tabular"):
        query_mode = "auto"
    client_session_id, session_id = _resolve_session_ids(_user.username, body.get("session_id"))
    endpoint = request.url.path
    method = request.method
    _t0 = _time.perf_counter()
    request_state = {"status_code": "200"}

    async def event_stream():
        reset_request_token_usage()
        
        try:
            from app.services.intelligent_query_gateway import intelligent_query_gateway

            # 1. Let the gateway do intent classification, cache check, and
            #    entity lookups — these are fast and don't need streaming.
            #    If the result is ready immediately (cache hit, entity lookup,
            #    etc.) we emit a single "done" event and close the stream.
            result = await intelligent_query_gateway.process(
                query_text,
                source_ids=source_ids,
                session_id=session_id,
                stream=True,          # hint: gateway skips LLM if not needed
                user_id=_user.username,
                query_mode=query_mode,
            )
            try:
                db = SessionLocal()
                db.add(QueryModel(
                    user_query=query_text,
                    result=str(result.get("response", "")),
                    confidence_score=result.get("confidence", 0.7),
                    execution_time=result.get("_elapsed_ms", 0) / 1000,
                ))
                db.commit()
                db.close()
            except Exception:
                pass  # non-fatal
            if result.get("_stream_prompt"):
                # Gateway decided an LLM call is needed — stream it token by token.
                prompt = result["_stream_prompt"]
                accumulated = []
                async for token in llm_service.generate_stream(prompt):
                    accumulated.append(token)
                    event = _json.dumps({"type": "token", "text": token})
                    yield f"data: {event}\n\n"

                full_text = "".join(accumulated)
                metadata = {
                    "confidence_score": result.get("confidence_score", 0.7),
                    "sources_used": result.get("sources_used", []),
                    "session_id": client_session_id,
                    "token_usage": get_request_token_usage(),
                }
                record_chatbot_tokens(
                    endpoint,
                    metadata["token_usage"].get("prompt_tokens", 0),
                    metadata["token_usage"].get("completion_tokens", 0),
                )
                done_event = _json.dumps({
                    "type": "done",
                    "session_id": client_session_id,
                    "result": {"type": "narrative", "response": full_text},
                    "metadata": metadata,
                })
                yield f"data: {done_event}\n\n"
            else:
                # Fast path — no streaming needed; wrap result in a single event.
                if "result" not in result:
                    result = {"result": result, "confidence_score": 0.5}
                result["session_id"] = client_session_id
                result["token_usage"] = get_request_token_usage()
                record_chatbot_tokens(
                    endpoint,
                    result["token_usage"].get("prompt_tokens", 0),
                    result["token_usage"].get("completion_tokens", 0),
                )
                done_event = _json.dumps({"type": "done", **result})
                yield f"data: {done_event}\n\n"

        except Exception:
            request_state["status_code"] = "500"
            logger.exception("[STREAM] Unhandled error in stream")
            err = _json.dumps({
                "type": "error",
                "message": "The AI is taking longer than expected — please try a simpler query.",
            })
            yield f"data: {err}\n\n"
        finally:
            observe_chatbot_request(
                endpoint=endpoint,
                method=method,
                status_code=request_state["status_code"],
                duration_seconds=_time.perf_counter() - _t0,
            )

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",   # prevent Nginx from buffering SSE
        },
    )


@router.post("/gateway/feedback")
async def gateway_feedback(request: dict, _user: TokenData = Depends(require_user)):
    """Record thumbs up/down from user on a query result."""
    try:
        from app.services.intelligent_query_gateway import intelligent_query_gateway
        return await intelligent_query_gateway.record_feedback(
            request.get("query_hash", ""),
            request.get("feedback", ""),
            request.get("correction"),
        )
    except Exception as e:
        logger.error("Unhandled error in query router: %s", e, exc_info=True)
        raise HTTPException(status_code=500, detail="Internal server error")


@router.get("/admin/learning-report")
async def admin_learning_report(_user: TokenData = Depends(require_user)):
    """System learning report: cache hit rates, failure patterns, suggested capabilities."""
    try:
        from app.services.intelligent_query_gateway import intelligent_query_gateway
        return await intelligent_query_gateway.get_learning_report()
    except Exception as e:
        logger.error("Unhandled error in query router: %s", e, exc_info=True)
        raise HTTPException(status_code=500, detail="Internal server error")


@router.get("/admin/entity-relationships")
async def admin_entity_relationships(source_ids: Optional[str] = None, _user: TokenData = Depends(require_user)):
    """Discovered cross-dataset join keys."""
    try:
        from app.services.intelligent_query_gateway import intelligent_query_gateway
        ids = [int(i) for i in source_ids.split(",")] if source_ids else None
        return await intelligent_query_gateway.get_entity_relationships(ids)
    except Exception as e:
        logger.error("Unhandled error in query router: %s", e, exc_info=True)
        raise HTTPException(status_code=500, detail="Internal server error")


@router.get("/admin/data-quality")
async def admin_data_quality(source_ids: Optional[str] = None, _user: TokenData = Depends(require_user)):
    """Data quality scores and preprocessing report for loaded datasets."""
    try:
        from app.services.intelligent_query_gateway import intelligent_query_gateway
        ids = [int(i) for i in source_ids.split(",")] if source_ids else None
        return await intelligent_query_gateway.get_data_quality_report(ids)
    except Exception as e:
        logger.error("Unhandled error in query router: %s", e, exc_info=True)
        raise HTTPException(status_code=500, detail="Internal server error")


@router.post("/summarize")
async def summarize_record(request: SummarizeRequest, _user: TokenData = Depends(require_user)):
    """Generate Executive Intelligence Overlay for a single record."""
    try:
        summary = await query_service.summarize(
            record=request.record,
            source_name=request.source_name,
            all_columns=request.source_columns
        )
        return summary
    except Exception as e:
        logger.error("Unhandled error in query router: %s", e, exc_info=True)
        raise HTTPException(status_code=500, detail="Internal server error")


@router.post("/refine_person")
async def refine_person(request: RefinePersonRequest, _user: TokenData = Depends(require_user)):
    """
    Apply multi-select filters to a smart_disambiguation result.

    Called when the user toggles filter chips (first/last name, gender, age)
    and clicks Apply. All active filters are applied simultaneously.

    This replaces the old broken pattern of firing "who is JOHN [LastName]"
    as a new NLP query — instead we use structured filter objects.
    """
    try:
        sources = await query_service.load_data_sources(request.source_ids)
        if not sources:
            raise HTTPException(status_code=400, detail="No data sources found.")

        result = query_service.refine_person_search(
            sources,
            name=request.name,
            active_filters=request.active_filters,
        )
        client_session_id, _ = _resolve_session_ids(
            _user.username,
            request.session_id,
            create_if_missing=False,
        )
        return {
            "result": result,
            "confidence_score": result.get("confidence", 0.95),
            "session_id": client_session_id,
        }
    except Exception as e:
        import traceback
        traceback.print_exc()
        logger.error("Unhandled error in query router: %s", e, exc_info=True)
        raise HTTPException(status_code=500, detail="Internal server error")


@router.post("/resolve")
async def resolve_disambiguation(request: ResolveRequest, _user: TokenData = Depends(require_user)):
    """
    User clicked a column from the disambiguation widget.

    Handles both U3 interpretation types:
      - Column-match: just pass chosen_column + query
      - Value-filter: also passes pre_filter so the correct WHERE clause is applied

    FIX: was calling _execute_with_chosen_column(query=...) which is wrong.
         Method signature is: (self, sources, base_query, chosen_col, session_id, pre_filter)
         Now calls with correct positional args.
    """
    try:
        sources = await query_service.load_data_sources(request.source_ids)
        if not sources:
            raise HTTPException(status_code=400, detail="No data sources found.")

        # BUG-1 FIX: use positional args in the correct order
        client_session_id, scoped_session_id = _resolve_session_ids(
            _user.username,
            request.session_id,
        )

        result = await query_service._execute_with_chosen_column(
            sources,             # positional arg 1: sources
            request.query,       # positional arg 2: base_query  ← was wrong kwarg 'query'
            request.chosen_column,  # positional arg 3: chosen_col
            scoped_session_id,  # positional arg 4: session_id
            request.pre_filter,  # positional arg 5: pre_filter (U3 value-filter support)
        )
        return {
            "result": result,
            "confidence_score": result.get("confidence", 0.95),
            "session_id": client_session_id,
        }
    except Exception as e:
        import traceback
        traceback.print_exc()
        logger.error("Unhandled error in query router: %s", e, exc_info=True)
        raise HTTPException(status_code=500, detail="Internal server error")


@router.post("/disambiguation_choice")
async def handle_disambiguation_choice(request: dict, _user: TokenData = Depends(require_user)):
    """
    Legacy endpoint — kept for backwards compatibility.
    New code should use /resolve instead.
    """
    try:
        client_session_id, session_id = _resolve_session_ids(
            _user.username,
            request.get("session_id"),
        )
        chosen_column  = request.get("chosen_column")
        chosen_dataset = request.get("chosen_dataset")
        original_query = request.get("original_query", "")
        operation      = request.get("operation")
        source_ids     = request.get("source_ids")
        pre_filter     = request.get("pre_filter")   # U3 support

        # Save column preference
        if chosen_column and PREFS_OK and preference_service:
            concept = original_query.split()[-1] if original_query else "unknown"
            preference_service.save_column_choice(
                session_id=session_id,
                query_term=concept,
                operation=operation or "unknown",
                chosen_column=chosen_column,
            )

        # Save dataset preference
        if chosen_dataset and PREFS_OK and preference_service:
            preference_service.save_dataset_choice(
                session_id=session_id,
                query_term=(original_query or "")[:50],
                chosen_dataset=chosen_dataset,
            )

        # Re-run with chosen column via /resolve logic
        sources = await query_service.load_data_sources(source_ids)
        result = await query_service._execute_with_chosen_column(
            sources,
            original_query,
            chosen_column,
            session_id,
            pre_filter,
        )
        return {
            "result": result,
            "confidence_score": result.get("confidence", 0.95),
            "session_id": client_session_id,
        }

    except Exception as e:
        import traceback
        traceback.print_exc()
        logger.error("Unhandled error in query router: %s", e, exc_info=True)
        raise HTTPException(status_code=500, detail="Internal server error")


@router.post("/executive_summary")
async def executive_summary(payload: dict, _user: TokenData = Depends(require_user)):
    record = payload.get("record")
    source_name = payload.get("source_name")

    if not record:
        return {"error": "Record missing"}

    summary = await generate_executive_summary(
        record,
        source_name,
        list(record.keys())
    )

    return summary


@router.post("/report")
async def generate_report(request: ReportRequest, _user: TokenData = Depends(require_user)):
    """
    Generate a downloadable PDF or Excel report from a query.

    Two modes:
      1. Records supplied by the frontend (fast path — no re-query):
         POST { fmt: "pdf", records: [...], columns: [...], query: "...", title: "..." }

      2. Query-driven (re-runs the pipeline):
         POST { fmt: "excel", query: "Generate excel report of county officials" }

    Returns:
      Binary file response (application/pdf or xlsx MIME type)
      with Content-Disposition: attachment; filename="...".
    """
    try:
        from app.services.report_service import report_service as rpt_svc
        import io as _io

        records = request.records
        columns = request.columns
        query   = request.query.strip()
        fmt     = request.fmt.lower()

        # ── Mode 2: re-run the query pipeline to get records ─────────────────
        if records is None:
            if not query:
                raise HTTPException(
                    status_code=400,
                    detail="Either 'query' or 'records' must be provided."
                )

            _, session_id = _resolve_session_ids(
                _user.username, request.session_id
            )

            reset_request_token_usage()
            from app.services.intelligent_query_gateway import intelligent_query_gateway
            result = await intelligent_query_gateway.process(
                query,
                source_ids=request.source_ids,
                session_id=session_id,
                user_id=_user.username,
                query_mode="tabular",
            )

            # Unwrap result envelope
            inner = result.get("result", result) if isinstance(result, dict) else result

            # Extract records from whichever result shape we got
            records = (
                inner.get("records")
                or inner.get("data")
                or []
            )
            if not isinstance(records, list):
                records = []

            # Columns from result or inferred from first record
            columns = inner.get("columns") or (list(records[0].keys()) if records else [])

        # ── Ensure columns list exists ────────────────────────────────────────
        if not columns and records:
            columns = list(records[0].keys())

        if not columns:
            raise HTTPException(
                status_code=422,
                detail="No data columns found. The query returned no results."
            )

        # ── Filter out system/internal columns ────────────────────────────────
        SYSTEM_COLS_RE = re.compile(
            r"^(row_\d+_|:|_|__score__|__date__|anomaly_score)", re.IGNORECASE
        )
        columns = [c for c in columns if not SYSTEM_COLS_RE.match(str(c))]

        # ── Generate the report ───────────────────────────────────────────────
        subtitle = (
            f"Generated by {_user.username}  ·  "
            f"{datetime.now().strftime('%Y-%m-%d %H:%M')}  ·  "
            f"{len(records):,} records"
        )
        file_bytes, filename, media_type = rpt_svc.generate(
            records=records,
            columns=columns,
            fmt=fmt,
            query=query,
            title=request.title,
            subtitle=subtitle,
        )

        logger.info(
            "[REPORT] user=%s fmt=%s records=%d filename=%s",
            _user.username, fmt, len(records), filename
        )

        return Response(
            content=file_bytes,
            media_type=media_type,
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"',
                "Content-Length": str(len(file_bytes)),
                "X-Report-Records": str(len(records)),
            },
        )

    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("Error generating report: %s", exc)
        raise HTTPException(status_code=500, detail=f"Report generation failed: {exc}") from exc


@router.post("/feedback")
async def submit_feedback(request: dict, _user: TokenData = Depends(require_user)):
    """User marks a result as correct or incorrect."""
    try:
        client_session_id, session_id = _resolve_session_ids(
            _user.username,
            request.get("session_id"),
            create_if_missing=False,
        )
        query       = request.get("query", "")
        was_correct = request.get("was_correct", True)
        correction  = request.get("correction")
        result_type = request.get("result_type")

        if PREFS_OK and preference_service and session_id:
            preference_service.save_feedback(
                session_id, query, was_correct, result_type, correction
            )
            if not was_correct and correction:
                import re
                m = re.search(
                    r"'?(\w+)'?\s+(?:should be|is|means?)\s+'?([\w\s]+?)'?"
                    r"(?:\s+in\s+(\w+))?",
                    correction, re.I
                )
                if m:
                    preference_service.save_term_correction(
                        session_id=session_id,
                        input_term=m.group(1),
                        correct_value=m.group(2),
                        column_name=m.group(3),
                    )

        return {
            "status": "saved",
            "message": "Thank you for the feedback!",
            "session_id": client_session_id,
        }
    except Exception as e:
        logger.error("Unhandled error in query router: %s", e, exc_info=True)
        raise HTTPException(status_code=500, detail="Internal server error")

# ══════════════════════════════════════════════════════════════════════════════
#  QUERY HISTORY — paginated + archival
# ══════════════════════════════════════════════════════════════════════════════

@router.get("/history")
async def query_history(
    cursor:   Optional[int] = None,
    limit:    int           = 50,
    _user:    TokenData     = Depends(require_user),
):
    """
    Cursor-based paginated query history.

    Args:
        cursor: ID of the last record seen (exclusive upper bound).
                Omit on the first request
                pass `next_cursor` from the
                previous response to get the next page.
        limit:  Page size (1–200, default 50).

    Returns:
        {items, next_cursor, has_more}
        next_cursor is null when there are no more records.

    Uses cursor pagination rather than LIMIT/OFFSET so the result set
    stays stable as new queries are inserted between pages.
    """
    limit = max(1, min(limit, 200))   # clamp: never unbounded, never zero

    db = SessionLocal()
    try:
        q = db.query(QueryModel).order_by(QueryModel.id.desc())
        if cursor is not None:
            q = q.filter(QueryModel.id < cursor)
        rows = q.limit(limit + 1).all()   # fetch one extra to detect has_more

        has_more  = len(rows) > limit
        rows      = rows[:limit]
        next_cur  = rows[-1].id if (has_more and rows) else None

        return {
            "items": [
                {
                    "id":               r.id,
                    "user_query":       r.user_query,
                    "confidence_score": r.confidence_score,
                    "execution_time":   r.execution_time,
                    "created_at":       r.created_at.isoformat() if r.created_at else None,
                }
                for r in rows
            ],
            "next_cursor": next_cur,
            "has_more":    has_more,
        }
    finally:
        db.close()


@router.delete("/history/archive")
async def archive_old_queries(
    days:  int       = 90,
    _user: TokenData = Depends(require_user),
):
    """
    Hard-delete query history records older than `days` (default 90).

    This prevents unbounded table growth — the queries table has no other
    deletion or archival strategy. Requires admin in production
    here it
    is auth-gated to any valid user for operational convenience.

    Returns the number of rows deleted.
    """
    from datetime import timezone, timedelta
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)

    db = SessionLocal()
    try:
        deleted = (
            db.query(QueryModel)
            .filter(QueryModel.created_at < cutoff)
            .delete(synchronize_session=False)
        )
        db.commit()
        logger.info("Archived %d query records older than %d days", deleted, days)
        return {"deleted": deleted, "cutoff": cutoff.isoformat(), "days": days}
    except Exception as e:
        db.rollback()
        logger.error("Unhandled error in query router: %s", e, exc_info=True)
        raise HTTPException(status_code=500, detail="Internal server error")
    finally:
        db.close()
