# #97 — All three alert endpoints previously had zero authentication.
# Added Depends(require_user) to prevent unauthenticated access to system events.
from fastapi import APIRouter, Depends
from app.auth import require_user, TokenData
from app.services.alert_service import alert_service
from app.models.database import SessionLocal, Alert

router = APIRouter(prefix="/alerts", tags=["alerts"])


@router.get("/active")
async def get_active_alerts(limit: int = 50, _user: TokenData = Depends(require_user)):
    alerts = await alert_service.get_active_alerts(limit)
    return {"alerts": alerts, "count": len(alerts)}


@router.post("/acknowledge/{alert_id}")
async def acknowledge_alert(alert_id: int, _user: TokenData = Depends(require_user)):
    await alert_service.acknowledge_alert(alert_id)
    return {"message": "Alert acknowledged"}


@router.get("/history")
async def get_alert_history(limit: int = 100, _user: TokenData = Depends(require_user)):
    db = SessionLocal()
    try:
        alerts = db.query(Alert).order_by(Alert.created_at.desc()).limit(limit).all()
        return {
            "alerts": [
                {
                    "id": a.id,
                    "title": a.title,
                    "severity": a.severity,
                    "created_at": a.created_at.isoformat(),
                    "acknowledged": a.is_acknowledged,
                }
                for a in alerts
            ]
        }
    finally:
        db.close()