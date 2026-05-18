# #98 — Both analytics endpoints previously had zero authentication.
# Added Depends(require_user). Also removed detail=str(e) to avoid leaking
# internal error messages (SQL errors, column names, file paths) to clients.
import logging
from fastapi import APIRouter, HTTPException, Depends
from app.auth import require_user, TokenData
from app.services.analytics_service import analytics_service
from app.models.schemas import AnalyticsRequest
from app.services.query_service import query_service

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/analytics", tags=["analytics"])


@router.post("/calculate")
async def calculate_metric(
    request: AnalyticsRequest,
    _user: TokenData = Depends(require_user),
):
    try:
        sources = await query_service.get_sources(
            [request.source_id] if request.source_id else None
        )
        if not sources:
            raise HTTPException(status_code=404, detail="No data sources found")

        results = {}
        for source in sources:
            df = await query_service.load_source_data(source)
            if df is not None:
                result = await analytics_service.calculate_metric(
                    request.metric_name, df, source["schema_info"], {}
                )
                results[source["name"]] = result

        return {"metric": request.metric_name, "results": results}

    except HTTPException:
        raise
    except Exception as e:
        logger.error("calculate_metric error: %s", e, exc_info=True)
        raise HTTPException(status_code=500, detail="Internal server error")


@router.get("/available-metrics/{source_id}")
async def get_available_metrics(
    source_id: int,
    _user: TokenData = Depends(require_user),
):
    try:
        sources = await query_service.get_sources([source_id])
        if not sources:
            raise HTTPException(status_code=404, detail="Source not found")
        metrics = sources[0]["schema_info"].get("detectable_metrics", [])
        return {"source_id": source_id, "available_metrics": metrics}
    except HTTPException:
        raise
    except Exception as e:
        logger.error("get_available_metrics error: %s", e, exc_info=True)
        raise HTTPException(status_code=500, detail="Internal server error")