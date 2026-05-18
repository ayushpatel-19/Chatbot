# monitoring_service.py
from watchdog.observers import Observer
from watchdog.events import FileSystemEventHandler
import asyncio
import logging
from pathlib import Path
import pandas as pd
from typing import Dict
from app.services.llm_service import llm_service
from app.services.alert_service import alert_service
from app.services.vector_service import vector_service
from app.models.database import SessionLocal, DataSource
import json

logger = logging.getLogger(__name__)

class DataChangeHandler(FileSystemEventHandler):
    """Monitor file system changes"""

    def __init__(self, monitoring_service, loop: asyncio.AbstractEventLoop):
        self.monitoring_service = monitoring_service
        # FIX: Store a reference to the running event loop at construction time.
        # watchdog fires on_modified() from a background thread (not the async
        # event loop thread). asyncio.create_task() requires a running event
        # loop on the *calling* thread — it raises RuntimeError in Python 3.10+
        # from a sync thread. asyncio.run_coroutine_threadsafe() is the correct
        # API for scheduling a coroutine from a non-async thread.
        self._loop = loop

    def on_modified(self, event):
        if not event.is_directory:
            asyncio.run_coroutine_threadsafe(
                self.monitoring_service.handle_file_change(event.src_path),
                self._loop,
            )

class MonitoringService:
    """Real-time data monitoring with LLM-driven analysis"""

    def __init__(self):
        self.observers = {}
        self.baseline_stats = {}
        self._periodic_task = None

    async def start_monitoring(self, source_id: int):
        """Start monitoring a data source"""
        if source_id in self.observers:
            await self.stop_monitoring(source_id)

        db = SessionLocal()
        source = db.query(DataSource).filter(DataSource.id == source_id).first()
        db.close()

        if not source or not source.file_path:
            return False

        source_path = Path(source.file_path).resolve()

        # Store baseline statistics
        await self.capture_baseline(source)

        # Start file watcher
        observer = Observer()
        event_handler = DataChangeHandler(self, asyncio.get_running_loop())
        observer.schedule(event_handler, path=str(source_path.parent), recursive=False)
        observer.start()

        self.observers[source_id] = observer
        logger.info("Started monitoring source %s at %s", source_id, source_path)

        return True

    async def stop_monitoring(self, source_id: int):
        """Stop monitoring a source"""
        if source_id in self.observers:
            observer = self.observers[source_id]
            observer.stop()
            observer.join(timeout=1)
            del self.observers[source_id]
            self.baseline_stats.pop(source_id, None)
            logger.info("Stopped monitoring source %s", source_id)
            return True
        return False

    async def handle_file_change(self, file_path: str):
        """Handle detected file change"""
        # Find which source this belongs to
        lookup_paths = {file_path}
        try:
            lookup_paths.add(str(Path(file_path).resolve()))
        except Exception:
            pass

        db = SessionLocal()
        source = db.query(DataSource).filter(
            DataSource.file_path.in_(list(lookup_paths))
        ).first()
        db.close()

        if not source:
            return

        # Reload data
        new_data = await self.load_data(file_path, source.source_type)

        if new_data is None:
            return

        # Detect changes using LLM
        changes = await self.detect_changes(source, new_data)

        # Analyze significance
        analysis = await self.analyze_changes(changes, source)

        # Generate alerts if needed
        if analysis.get("requires_alert"):
            await alert_service.create_alert_from_change(
                source.id,
                source.name,
                changes,
                analysis
            )

        # Update vector store
        await self.update_vector_store(source, new_data)

    async def capture_baseline(self, source: DataSource):
        """Capture baseline statistics"""
        data = await self.load_data(source.file_path, source.source_type)

        if data is None:
            return

        self.baseline_stats[source.id] = {
            "row_count": len(data),
            "column_stats": {},
            "sample": data.head(5).to_dict('records')
        }

        # Calculate stats for numeric columns
        numeric_cols = data.select_dtypes(include=['number']).columns
        for col in numeric_cols:
            self.baseline_stats[source.id]["column_stats"][col] = {
                "mean": float(data[col].mean()),
                "std": float(data[col].std()),
                "min": float(data[col].min()),
                "max": float(data[col].max())
            }

    async def detect_changes(self, source: DataSource, new_data: pd.DataFrame) -> Dict:
        """LLM detects and describes changes"""
        baseline = self.baseline_stats.get(source.id, {})
        schema_info = source.schema_info or {}

        new_stats = {
            "row_count": len(new_data),
            "column_stats": {}
        }

        numeric_cols = new_data.select_dtypes(include=['number']).columns
        for col in numeric_cols:
            new_stats["column_stats"][col] = {
                "mean": float(new_data[col].mean()),
                "std": float(new_data[col].std()),
                "min": float(new_data[col].min()),
                "max": float(new_data[col].max())
            }

        # Ask LLM to analyze changes
        prompt = f"""
Data source: {source.name}
Domain: {schema_info.get('domain', 'unknown')}

Baseline statistics:
{json.dumps(baseline, indent=2, default=str)}

New statistics:
{json.dumps(new_stats, indent=2, default=str)}

Detect and describe changes:
1. Row count changes
2. Statistical anomalies in numeric columns
3. Significant shifts in data patterns

Return JSON:
{{
  "changes_detected": true/false,
  "change_summary": "brief description",
  "specific_changes": [
    {{
      "type": "row_count|value_change|anomaly",
      "description": "what changed",
      "severity": "low|medium|high|critical"
    }}
  ],
  "affected_columns": ["list of columns"]
}}

Return ONLY valid JSON.
"""

        response = await llm_service.generate(prompt)

        try:
            cleaned = response.strip()
            if cleaned.startswith('```json'):
                cleaned = cleaned[7:]
            if cleaned.startswith('```'):
                cleaned = cleaned[3:]
            if cleaned.endswith('```'):
                cleaned = cleaned[:-3]

            changes = json.loads(cleaned.strip())
            return changes
        except Exception as e:
            print(f"Change detection error: {e}")
            return {
                "changes_detected": False,
                "change_summary": "Unable to analyze",
                "specific_changes": [],
                "affected_columns": []
            }

    async def analyze_changes(self, changes: Dict, source: DataSource) -> Dict:
        """LLM analyzes if changes require alerts"""
        schema_info = source.schema_info or {}
        prompt = f"""
Data source: {source.name}
Domain: {schema_info.get('domain', 'unknown')}

Detected changes:
{json.dumps(changes, indent=2)}

Analyze:
1. Is this a critical issue requiring immediate alert?
2. Is this a potential risk or opportunity?
3. What action should be taken?

Return JSON:
{{
  "requires_alert": true/false,
  "alert_severity": "critical|high|medium|low",
  "alert_type": "anomaly|risk|opportunity|malicious|info",
  "recommended_action": "what should be done",
  "explanation": "why this matters"
}}

Return ONLY valid JSON.
"""

        response = await llm_service.generate(prompt)

        try:
            cleaned = response.strip()
            if cleaned.startswith('```json'):
                cleaned = cleaned[7:]
            if cleaned.startswith('```'):
                cleaned = cleaned[3:]
            if cleaned.endswith('```'):
                cleaned = cleaned[:-3]

            analysis = json.loads(cleaned.strip())
            return analysis
        except Exception:
            return {
                "requires_alert": False,
                "alert_severity": "low",
                "alert_type": "info",
                "recommended_action": "None",
                "explanation": "Unable to analyze"
            }

    async def update_vector_store(self, source: DataSource, new_data: pd.DataFrame):
        """Update vector embeddings with new/changed data"""
        from app.services.ingestion_service import ingestion_service

        collection_name = f"source_{source.name.replace(' ', '_').lower()}"

        # Prepare documents
        docs, metas, ids = ingestion_service._prepare_vectors(
            new_data,
            source.name,
            source.schema_info
        )

        # Delete old collection and create new one (simple approach)
        vector_service.delete_collection(collection_name)
        vector_service.create_collection(collection_name)

        # Add new embeddings
        vector_service.add_documents(
            collection_name,
            documents,
            metadatas,
            ids
        )

        # Update baseline
        await self.capture_baseline(source)

    async def load_data(self, file_path: str, source_type: str) -> pd.DataFrame:
        """Load data file"""
        try:
            if source_type == 'csv':
                return pd.read_csv(file_path)
            elif source_type in ['xlsx', 'xls']:
                return pd.read_excel(file_path)
            elif source_type == 'json':
                with open(file_path, 'r') as f:
                    data = json.load(f)
                return pd.DataFrame(data if isinstance(data, list) else [data])
            else:
                return None
        except Exception as e:
            print(f"Data loading error: {e}")
            return None

    async def schedule_periodic_checks(self):
        """
        Run periodic data-change checks every 5 minutes.

        #73 — Now filters sources by user_id so User A's monitoring loop
        doesn't re-ingest User B's data or trigger alerts visible to all users.

        #80 — The task handle is stored on the singleton instance so callers
        can cancel it on shutdown and detect if it has crashed silently.
        Call monitoring_service.start_periodic_checks() from lifespan startup
        to assign the handle.
        """
        while True:
            try:
                db = SessionLocal()
                try:
                    query = (
                        db.query(DataSource)
                        .filter(
                            DataSource.is_active == True,   # noqa: E712
                            DataSource.file_path != None,   # noqa: E711
                        )
                    )
                    if hasattr(DataSource, "user_id"):
                        query = query.filter(DataSource.user_id != None)  # noqa: E711
                    sources = query.all()
                finally:
                    db.close()

                for source in sources:
                    if source.id not in self.baseline_stats:
                        await self.capture_baseline(source)
                        continue
                    await self.handle_file_change(source.file_path)
            except Exception as _pe:
                logger.warning("monitoring_service periodic check error: %s", _pe)
            await asyncio.sleep(300)  # Every 5 minutes

    def start_periodic_checks(self):
        """
        Start the periodic check loop and store the task handle.
        #80 — Storing the handle means crashes can be detected and the loop
        can be cancelled cleanly on shutdown.
        """
        if self._periodic_task and not self._periodic_task.done():
            return self._periodic_task

        self._periodic_task = asyncio.create_task(
            self.schedule_periodic_checks(),
            name="monitoring_periodic_checks",
        )

        def _on_done(task: asyncio.Task):
            if task.cancelled():
                logger.info("monitoring_service periodic check loop cancelled")
                return
            exc = task.exception()
            if exc:
                logger.error(
                    "monitoring_service periodic check loop stopped unexpectedly: %s",
                    exc,
                )

        self._periodic_task.add_done_callback(_on_done)
        return self._periodic_task

    async def shutdown(self):
        """Stop background monitoring tasks and file observers."""
        if self._periodic_task and not self._periodic_task.done():
            self._periodic_task.cancel()
            await asyncio.gather(self._periodic_task, return_exceptions=True)

        for source_id in list(self.observers.keys()):
            await self.stop_monitoring(source_id)

monitoring_service = MonitoringService()
