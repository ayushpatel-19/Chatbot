"""File ingestion API."""

from pathlib import Path
from typing import Any, Dict, Optional
import logging
import re
import uuid

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, UploadFile

from app.auth import TokenData, require_user
from app.config import settings
from app.utils.json_helpers import clean_for_json

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/ingestion", tags=["ingestion"])

try:
    from app.services.ingestion_service import (
        ALLOWED_UPLOAD_EXTENSIONS,
        ingestion_service,
        progress_store,
        result_store,
    )
    INGESTION_OK = True
except ImportError as exc:
    INGESTION_OK = False
    ingestion_service = None
    result_store = {}
    progress_store = {}
    ALLOWED_UPLOAD_EXTENSIONS = {
        ".csv", ".tsv", ".xlsx", ".xls", ".xlsm", ".json", ".jsonl",
        ".xml", ".yaml", ".yml", ".parquet", ".pdf", ".docx", ".doc",
        ".pptx", ".ppt", ".txt", ".log", ".md", ".mdx",
    }
    logger.warning("ingestion_service not available: %s", exc)

try:
    from app.services.domain_service import domain_service
    DOMAIN_OK = True
except ImportError:
    DOMAIN_OK = False
    domain_service = None

try:
    from app.services.monitoring_service import monitoring_service
    MONITORING_OK = True
except ImportError as exc:
    MONITORING_OK = False
    monitoring_service = None
    logger.warning("monitoring_service not available: %s", exc)


async def _start_monitoring_for_result(result: Optional[Dict[str, Any]]) -> None:
    if not MONITORING_OK or monitoring_service is None:
        return
    if not isinstance(result, dict) or result.get("status") != "success":
        return

    source_id = result.get("source_id")
    if not source_id:
        return

    try:
        started = await monitoring_service.start_monitoring(int(source_id))
        if not started:
            logger.info("Monitoring skipped for source %s (not file-backed)", source_id)
    except Exception as exc:
        logger.warning("Failed to start monitoring for source %s: %s", source_id, exc)


@router.get("/active")
async def list_active_jobs(_user: TokenData = Depends(require_user)):
    try:
        items = progress_store.items() if hasattr(progress_store, "items") else []
        active = [
            {"upload_id": upload_id, **clean_for_json(info)}
            for upload_id, info in items
            if info.get("progress", 100) < 100
        ]
        return {"active": active, "count": len(active)}
    except Exception as exc:
        logger.error("Error listing active jobs: %s", exc)
        return {"active": [], "count": 0}


@router.get("/list")
async def list_all_jobs(_user: TokenData = Depends(require_user)):
    try:
        progress_items = progress_store.items() if hasattr(progress_store, "items") else []
        result_items = result_store.items() if hasattr(result_store, "items") else []
        in_progress = [{"upload_id": upload_id, **clean_for_json(info)} for upload_id, info in progress_items]
        completed = [
            {"upload_id": upload_id, "progress": 100, "status": "complete", **clean_for_json(result)}
            for upload_id, result in result_items
        ]
        jobs = in_progress + completed
        return {"jobs": jobs, "count": len(jobs)}
    except Exception as exc:
        logger.error("Error listing jobs: %s", exc)
        return {"jobs": [], "count": 0}


@router.post("/upload")
async def upload_file(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    source_name: Optional[str] = Form(None),
    tag_year: Optional[str] = Form(None),
    tag_scope: Optional[str] = Form(None),
    tag_status: Optional[str] = Form(None),
    tag_description: Optional[str] = Form(None),
    _user: TokenData = Depends(require_user),
):
    if not file.filename:
        raise HTTPException(400, "No file provided")
    if not INGESTION_OK or ingestion_service is None:
        raise HTTPException(503, "Ingestion service not available")

    file_ext = Path(file.filename).suffix.lower()
    if file_ext not in ALLOWED_UPLOAD_EXTENSIONS:
        raise HTTPException(
            400,
            f"File type '{file_ext}' is not allowed. Accepted: {', '.join(sorted(ALLOWED_UPLOAD_EXTENSIONS))}",
        )

    upload_dir = Path(settings.UPLOAD_DIR)
    upload_dir.mkdir(parents=True, exist_ok=True)
    # Path traversal guard — the filename is sanitised (only alphanumerics, dots, dashes kept) and a UUID prefix is prepended. This prevents filenames like ../../etc/passwd from escaping the upload directory.
    upload_id = str(uuid.uuid4())
    safe_name = re.sub(r"[^a-zA-Z0-9._-]", "_", Path(file.filename).name)
    file_path = upload_dir / f"{upload_id}_{safe_name}"
    #Chunked read + size check — the file is read in streaming chunks. If the cumulative size exceeds 100 MB at any chunk, a 413 is returned before the full file is loaded into memory.
    try:
        max_size = getattr(settings, "MAX_FILE_SIZE", 104_857_600)
        total_bytes = 0
        with file_path.open("wb") as buffer:
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                total_bytes += len(chunk)
                if total_bytes > max_size:
                    raise HTTPException(413, f"File exceeds maximum allowed size ({max_size // 1_048_576} MB).")
                buffer.write(chunk)
        if total_bytes == 0:
            raise HTTPException(400, "Uploaded file is empty")
    except HTTPException:
        try:
            file_path.unlink(missing_ok=True)
        except Exception:
            pass
        raise
    except Exception as exc:
        try:
            file_path.unlink(missing_ok=True)
        except Exception:
            pass
        raise HTTPException(500, f"Failed to save file: {exc}") from exc
    finally:
        await file.close()

    name = source_name or Path(file.filename).stem
    tags = {}
    if tag_year:
        tags["year"] = tag_year
    if tag_scope:
        tags["scope"] = tag_scope
    if tag_status:
        tags["status"] = tag_status
    if tag_description:
        tags["description"] = tag_description
    #set_progress() immediately writes progress=5% to Redis (TTL 24h). The frontend can now see this the moment it starts polling.
    ingestion_service.set_progress(upload_id, 5, "File saved, queuing ingestion...")

    #HTTP 200 is returned immediately. FastAPI's BackgroundTasks queues _run_and_invalidate() to run after the response is sent. The frontend now has the upload_id and begins polling.
    async def _run_and_invalidate():
        result = await ingestion_service.ingest_file_background(str(file_path), name, upload_id, tags=tags)
        await _start_monitoring_for_result(result)
        try:
            from app.services.intelligent_query_gateway import intelligent_query_gateway
            intelligent_query_gateway.invalidate_source_cache()
        except Exception:
            pass

    background_tasks.add_task(_run_and_invalidate)

    return {
        "upload_id": upload_id,
        "message": f"Ingestion queued - poll /api/ingestion/progress/{upload_id} for status",
        "source_name": name,
        "file_name": file.filename,
    }


@router.get("/progress/{upload_id}")
async def get_progress(upload_id: str, _user: TokenData = Depends(require_user)):
    if not INGESTION_OK or ingestion_service is None:
        return {"upload_id": upload_id, "progress": 0, "status": "service_unavailable"}
    try:
        return clean_for_json(ingestion_service.get_progress(upload_id))
    except Exception as exc:
        return {"upload_id": upload_id, "progress": 0, "status": "error", "error": str(exc)}


@router.get("/result/{upload_id}")
async def get_result(upload_id: str, _user: TokenData = Depends(require_user)):
    if upload_id in result_store:
        return clean_for_json(result_store[upload_id])
    if INGESTION_OK and ingestion_service:
        progress = ingestion_service.get_progress(upload_id)
        if progress.get("progress", 0) < 100:
            return {"status": "in_progress", "progress": clean_for_json(progress)}
    raise HTTPException(404, f"Result not found for upload_id '{upload_id}'")


@router.get("/quality/{source_name}")
async def get_quality_report(source_name: str, _user: TokenData = Depends(require_user)):
    if not DOMAIN_OK:
        raise HTTPException(503, "Domain service not available")
    ctx = domain_service.get_context(source_name)
    if not ctx:
        raise HTTPException(404, f"No context for '{source_name}'. Re-ingest the dataset.")
    return {
        "source_name": source_name,
        "domain": ctx.get("domain"),
        "quality": ctx.get("quality"),
        "warnings": ctx.get("warnings", []),
    }


@router.get("/domain/{source_name}")
async def get_domain_context(source_name: str, _user: TokenData = Depends(require_user)):
    if not DOMAIN_OK:
        raise HTTPException(503, "Domain service not available")
    ctx = domain_service.get_context(source_name)
    if not ctx:
        raise HTTPException(404, f"No context for '{source_name}'")
    return ctx
