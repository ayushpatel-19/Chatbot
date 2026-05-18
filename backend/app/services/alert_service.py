# from app.models.database import SessionLocal, Alert
# from app.services.llm_service import llm_service
# from typing import Dict, List
# from datetime import datetime
# import json

# class AlertService:
#     """LLM-driven alert generation and management"""

#     async def create_alert_from_change(
#         self,
#         source_id: int,
#         source_name: str,
#         changes: Dict,
#         analysis: Dict
#     ):
#         """Create alert from detected changes"""
#         # LLM generates alert title and description
#         alert_content = await self.generate_alert_content(
#             source_name,
#             changes,
#             analysis
#         )

#         db = SessionLocal()

#         alert = Alert(
#             title=alert_content['title'],
#             description=alert_content['description'],
#             severity=analysis['alert_severity'],
#             alert_type=analysis['alert_type'],
#             source_id=source_id,
#             metadata={
#                 "changes": changes,
#                 "analysis": analysis,
#                 "recommended_action": analysis.get('recommended_action', '')
#             }
#         )

#         db.add(alert)
#         db.commit()
#         db.close()

#         # Trigger real-time notification (WebSocket)
#         await self.broadcast_alert(alert_content)

#     async def generate_alert_content(
#         self,
#         source_name: str,
#         changes: Dict,
#         analysis: Dict
#     ) -> Dict:
#         """LLM generates user-friendly alert content"""
#         prompt = f"""
# Generate an alert notification for users.

# Data Source: {source_name}
# Changes: {json.dumps(changes, indent=2)}
# Analysis: {json.dumps(analysis, indent=2)}

# Create:
# 1. Short, clear alert title (max 60 chars)
# 2. Detailed but concise description
# 3. Make it actionable and easy to understand

# Return JSON:
# {{
#   "title": "alert title",
#   "description": "detailed description with recommended actions"
# }}

# Return ONLY valid JSON.
# """

#         response = await llm_service.generate(prompt)

#         try:
#             cleaned = response.strip()
#             if cleaned.startswith('```json'):
#                 cleaned = cleaned[7:]
#             if cleaned.startswith('```'):
#                 cleaned = cleaned[3:]
#             if cleaned.endswith('```'):
#                 cleaned = cleaned[:-3]

#             content = json.loads(cleaned.strip())
#             return content
#         except:
#             return {
#                 "title": f"Data Change Detected - {source_name}",
#                 "description": changes.get('change_summary', 'Data has changed')
#             }

#     async def get_active_alerts(self, limit: int = 50) -> List[Dict]:
#         """Get unacknowledged alerts"""
#         db = SessionLocal()

#         alerts = db.query(Alert).filter(
#             Alert.is_acknowledged == False
#         ).order_by(Alert.created_at.desc()).limit(limit).all()

#         db.close()

#         return [
#             {
#                 "id": a.id,
#                 "title": a.title,
#                 "description": a.description,
#                 "severity": a.severity,
#                 "alert_type": a.alert_type,
#                 "created_at": a.created_at.isoformat(),
#                 "metadata": a.metadata
#             }
#             for a in alerts
#         ]

#     async def acknowledge_alert(self, alert_id: int):
#         """Mark alert as acknowledged"""
#         db = SessionLocal()

#         alert = db.query(Alert).filter(Alert.id == alert_id).first()
#         if alert:
#             alert.is_acknowledged = True
#             db.commit()

#         db.close()

#     async def broadcast_alert(self, alert_content: Dict):
#         """Broadcast alert via WebSocket (placeholder)"""
#         # This will be implemented in WebSocket handler
#         print(f"🚨 ALERT: {alert_content['title']}")

# alert_service = AlertService()
"""
alert_service.py — Simple alert management, no LLM dependency
"""
from app.models.database import SessionLocal, Alert
from typing import Dict, List, Optional
import logging

logger = logging.getLogger(__name__)


class AlertService:

    async def create_alert(
        self,
        source_id: Optional[int],
        source_name: str,
        title: str,
        description: str,
        severity: str = "medium",
        alert_type: str = "info",
        extra: Dict = None,
    ):
        db = SessionLocal()
        alert_payload = None
        try:
            alert = Alert(
                title=title,
                description=description,
                severity=severity,
                alert_type=alert_type,
                source_id=source_id,
                alert_metadata=extra or {},
            )
            db.add(alert)
            db.commit()
            db.refresh(alert)
            alert_payload = {
                "id": alert.id,
                "title": alert.title,
                "description": alert.description,
                "severity": alert.severity,
                "alert_type": alert.alert_type,
                "source_id": alert.source_id,
                "source_name": source_name,
                "created_at": alert.created_at.isoformat() if alert.created_at else None,
                "is_acknowledged": alert.is_acknowledged,
                "metadata": alert.alert_metadata or {},
            }
            logger.info(f"Alert created: {title}")
        except Exception as e:
            logger.error(f"Alert creation error: {e}")
        finally:
            db.close()

        if alert_payload:
            try:
                await self.broadcast_alert(alert_payload)
            except Exception as e:
                logger.warning("Alert broadcast failed: %s", e)

        return alert_payload

    # Legacy method kept for compatibility with monitoring_service
    async def create_alert_from_change(
        self,
        source_id: int,
        source_name: str,
        changes: Dict,
        analysis: Dict,
    ):
        title = f"Data Change Detected — {source_name}"
        description = changes.get("change_summary", "Data has changed")
        severity = analysis.get("alert_severity", "medium")
        alert_type = analysis.get("alert_type", "info")

        await self.create_alert(
            source_id=source_id,
            source_name=source_name,
            title=title,
            description=description,
            severity=severity,
            alert_type=alert_type,
            extra={
                "changes": changes,
                "analysis": analysis,
                "recommended_action": analysis.get("recommended_action", ""),
            },
        )

    async def get_active_alerts(self, limit: int = 50) -> List[Dict]:
        db = SessionLocal()
        try:
            alerts = (
                db.query(Alert)
                .filter(Alert.is_acknowledged == False)
                .order_by(Alert.created_at.desc())
                .limit(limit)
                .all()
            )
            return [
                {
                    "id": a.id,
                    "title": a.title,
                    "description": a.description,
                    "severity": a.severity,
                    "alert_type": a.alert_type,
                    "created_at": a.created_at.isoformat(),
                    "is_acknowledged": a.is_acknowledged,
                    "metadata": a.alert_metadata or {},
                }
                for a in alerts
            ]
        finally:
            db.close()

    async def acknowledge_alert(self, alert_id: int):
        db = SessionLocal()
        try:
            alert = db.query(Alert).filter(Alert.id == alert_id).first()
            if alert:
                alert.is_acknowledged = True
                db.commit()
        finally:
            db.close()

    async def broadcast_alert(self, alert_payload: Dict):
        """Broadcast a newly created alert to websocket subscribers."""
        from app.services.sync_service import sync_service

        await sync_service.connection_manager.broadcast(
            {
                "type": "alert_created",
                "alert": alert_payload,
            },
            source_id="alerts",
        )


alert_service = AlertService()
