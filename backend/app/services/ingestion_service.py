# ingestion_service.py  (FULL REPLACEMENT)
"""
Universal Ingestion Service — Plug-and-Play Edition
====================================================
• Every data source goes through the same pipeline after connection
• The rest of the pipeline (schema, vectorisation, DB save) is unchanged
"""

import pandas as pd
import json
import os
import hashlib
import time
import logging
import re
from typing import Dict, List, Any, Optional
from pathlib import Path

from app.services.vector_service import vector_service
from app.models.database import SessionLocal, DataSource
from app.utils.json_helpers import clean_for_json, clean_dataframe

# ── Schema intelligence ───────────────────────────────────────────────────────
from app.services.schema_profiler import profile_dataframe
from app.services.schema_cache import schema_cache

logger = logging.getLogger(__name__)

# ── Thread pool for background vectorisation ──────────────────────────────────
# Worker count is configurable via VECTORIZATION_WORKERS in .env (default 4).
# Previous hard-coded value of 2 caused queuing delays on bulk ingestion.
import concurrent.futures as _cf
from app.config import settings as _cfg
_executor = _cf.ThreadPoolExecutor(
    max_workers=_cfg.VECTORIZATION_WORKERS,
    thread_name_prefix="vec-bg",
)
logger.info(f"🧵 Vectorization thread pool: {_cfg.VECTORIZATION_WORKERS} workers")

# ── Semantic embeddings ───────────────────────────────────────────────────────
try:
    from app.services.semantic_service import get_semantic_service as _get_sem
    _embed_fn = _get_sem().embed
    logger.info("✅ Semantic embed_fn loaded")
except Exception as _sem_err:
    _embed_fn = None
    logger.warning(f"⚠️ Semantic service unavailable: {_sem_err}")

# ── Ingestion state stores ────────────────────────────────────────────────────
# FIX: progress_store and result_store were unbounded in-memory dicts.
# Problems:
#   1. Memory grows forever — 1,000 ingested files accumulates forever.
#   2. State is lost on container restart (progress shows 0% after restart).
#   3. Multiple uvicorn workers each have their own copy → split-brain status.
#
# Fix: Use Redis hashes with a 24-hour TTL. Falls back to in-memory dicts if
# Redis is unavailable so dev environments without Redis still work.
#
# Key schema:
#   ingestion:{upload_id}:progress  → JSON dict  (TTL 24h)
#   ingestion:{upload_id}:result    → JSON dict  (TTL 24h)

import redis as _redis_lib
from app.config import settings as _cfg

_STORE_TTL = 86_400  # 24 hours in seconds
_STORE_PREFIX = "ingestion:"

_redis_store = None
try:
    _redis_store = _redis_lib.from_url(
        _cfg.REDIS_URL,
        decode_responses=True,
        socket_connect_timeout=2,
        socket_timeout=2,
    )
    _redis_store.ping()
    logger.info("✅ IngestionStore: Redis backend active")
except Exception as _re:
    logger.warning(f"⚠️ IngestionStore: Redis unavailable ({_re}), falling back to in-memory")
    _redis_store = None

# Fallback in-memory dicts (used only when Redis is unavailable)
_mem_progress: Dict[str, Dict] = {}
_mem_result:   Dict[str, Any]  = {}

ALLOWED_UPLOAD_EXTENSIONS = frozenset({
    ".csv", ".tsv", ".xlsx", ".xls", ".xlsm", ".json", ".jsonl",
    ".xml", ".yaml", ".yml", ".parquet", ".pdf", ".docx", ".doc",
    ".pptx", ".ppt", ".txt", ".log", ".md", ".mdx",
})


def _store_set(key: str, value: Any, ttl: int = _STORE_TTL) -> None:
    if _redis_store:
        try:
            _redis_store.setex(key, ttl, json.dumps(value, default=str))
            return
        except Exception as e:
            logger.warning(f"Redis set failed for {key}: {e}")
    # Fallback
    if ":progress" in key:
        _mem_progress[key] = value
    else:
        _mem_result[key] = value


def _store_get(key: str) -> Any:
    if _redis_store:
        try:
            raw = _redis_store.get(key)
            return json.loads(raw) if raw else None
        except Exception as e:
            logger.warning(f"Redis get failed for {key}: {e}")
    # Fallback
    return _mem_progress.get(key) or _mem_result.get(key)


def _progress_key(upload_id: str) -> str:
    return f"{_STORE_PREFIX}{upload_id}:progress"


def _result_key(upload_id: str) -> str:
    return f"{_STORE_PREFIX}{upload_id}:result"


# Legacy dict-style accessors — keep these so call sites don't need to change.
class _StoreProxy:
    """Thin dict-like proxy that routes reads/writes to Redis (or memory)."""

    def __init__(self, key_fn, store_kind: str):
        self._key = key_fn
        self._store_kind = store_kind

    def __setitem__(self, upload_id: str, value: Any):
        _store_set(self._key(upload_id), value)

    def __getitem__(self, upload_id: str) -> Any:
        v = _store_get(self._key(upload_id))
        if v is None:
            raise KeyError(upload_id)
        return v

    def get(self, upload_id: str, default=None) -> Any:
        return _store_get(self._key(upload_id)) or default

    def __contains__(self, upload_id: str) -> bool:
        return _store_get(self._key(upload_id)) is not None

    def __getitem_update__(self, upload_id: str, update: dict):
        """Fetch, merge update dict, and write back atomically-ish."""
        current = self.get(upload_id, {})
        current.update(update)
        self[upload_id] = current

    def items(self):
        if _redis_store:
            try:
                pattern = f"{_STORE_PREFIX}*:{self._store_kind}"
                pairs = []
                for key in _redis_store.scan_iter(match=pattern):
                    raw = _redis_store.get(key)
                    if not raw:
                        continue
                    upload_id = key[len(_STORE_PREFIX):].rsplit(":", 1)[0]
                    pairs.append((upload_id, json.loads(raw)))
                return pairs
            except Exception as e:
                logger.warning(f"Redis scan failed for {self._store_kind}: {e}")

        backing = _mem_progress if self._store_kind == "progress" else _mem_result
        pairs = []
        for key, value in backing.items():
            upload_id = key[len(_STORE_PREFIX):].rsplit(":", 1)[0]
            pairs.append((upload_id, value))
        return pairs


progress_store = _StoreProxy(_progress_key, "progress")
result_store   = _StoreProxy(_result_key, "result")



# ══════════════════════════════════════════════════════════════════════════════
#  SCHEMA ANALYSIS  (unchanged from original)
# ══════════════════════════════════════════════════════════════════════════════

def _infer_domain_from_columns(columns: list) -> str:
    """Infer business domain from column names — no LLM needed."""
    all_cols = " ".join(columns).lower()
    domain_map = [
        (["transaction", "debit", "credit", "balance", "account", "bank", "ledger"], "banking/finance"),
        (["employee", "salary", "department", "hire", "payroll", "staff"],           "hr/payroll"),
        (["order", "product", "customer", "invoice", "sales", "cart", "sku"],        "sales/ecommerce"),
        (["patient", "doctor", "diagnosis", "medicine", "hospital", "clinical"],     "healthcare"),
        (["student", "grade", "course", "school", "marks", "enrollment"],            "education"),
        (["shipment", "delivery", "logistics", "freight", "tracking", "warehouse"],  "logistics"),
        (["ticket", "issue", "bug", "sprint", "project", "assignee"],               "project-management"),
        (["latitude", "longitude", "geo", "location", "city", "country"],           "geospatial"),
    ]
    for keywords, domain in domain_map:
        if any(w in all_cols for w in keywords):
            return domain
    return "general"


def fast_schema_analysis(df: pd.DataFrame, source_name: str) -> Dict:
    """
    Type classification , semantic meaning mapping(Date , email , locaiton) ....
    """
    columns  = list(df.columns)
    col_info = {}

    for col in columns:
        col_lower = col.lower()
        series    = df[col]
        dtype     = str(series.dtype)
        non_null  = series.dropna()
        sample_vals = [str(v) for v in non_null.head(5).tolist()]

        if pd.api.types.is_numeric_dtype(series):
            category = "numeric"
        elif pd.api.types.is_datetime64_any_dtype(series):
            category = "temporal"
        else:
            if non_null.empty:
                category = "text"
            else:
                unique_ratio = non_null.nunique() / max(len(non_null), 1)
                avg_len      = float(non_null.astype(str).str.len().mean())
                # Also treat as identifier if column name signals it (id/code/ref/no/num)
                # OR if data is short-but-unique (typical for coded IDs like PKR78532)
                col_name_is_id = any(w in col_lower for w in ["id", "code", "no", "num", "ref", "key", "uuid", "guid"])
                if unique_ratio > 0.9 and (avg_len > 5 or col_name_is_id):
                    category = "identifier"
                elif unique_ratio < 0.05:
                    category = "categorical"
                else:
                    category = "text"

        semantic = col
        kw_map = [
            (["id","code","no","num","ref"],                               "Identifier"),
            (["name","title","label"],                                     "Name/Label"),
            (["amount","price","cost","revenue","salary","pay","fee"],     "Monetary value"),
            (["date","time","day","month","year","created","updated"],     "Date/Time"),
            (["status","state","type","category","class","group"],        "Category/Status"),
            (["email","mail"],                                             "Email"),
            (["phone","mobile","contact"],                                 "Phone"),
            (["address","city","country","location","region"],            "Location"),
            (["age","gender","sex","birth"],                               "Demographic"),
            (["dept","department","team","division"],                      "Department/Team"),
        ]
        for words, label in kw_map:
            if any(w in col_lower for w in words):
                semantic = f"{label}: {col}"
                break

        col_info[col] = {
            "semantic_meaning":    semantic,
            "data_category":       category,
            "dtype":               dtype,
            "sample_values":       sample_vals,
            "unique_count":        int(non_null.nunique()),
            "null_count":          int(series.isna().sum()),
            "business_importance": "high" if category in ["identifier","numeric"] else "medium",
        }

    # all_cols = " ".join(columns).lower()
    # domain   = "general"
    # for words, d in [
    #     (["transaction","debit","credit","balance","account","bank"], "banking/finance"),
    #     (["employee","salary","department","hire","payroll"],          "hr/payroll"),
    #     (["order","product","customer","invoice","sales"],             "sales/ecommerce"),
    #     (["patient","doctor","diagnosis","medicine","hospital"],       "healthcare"),
    #     (["student","grade","course","school","marks"],               "education"),
    #     (["shipment","delivery","logistics","freight"],                "logistics"),
    # ]:
    #     if any(w in all_cols for w in words):
    #         domain = d
    #         break

    numeric_cols = [c for c,i in col_info.items() if i["data_category"] == "numeric"]
    metrics      = ["count","record_count"]
    if numeric_cols:
        metrics += ["sum","average","max","min"]
    if any("date" in c.lower() or "time" in c.lower() for c in columns):
        metrics.append("trend_over_time")

    return {
        # "domain":               domain,
        # "domain_confidence":    0.8,
        # "purpose":              f"Data from {source_name} ({domain})",
        "domain": _infer_domain_from_columns(columns),
        "domain_confidence": 0.8,
        "purpose": f"Data from {source_name}",
        "column_semantics":     col_info,
        "calculable_metrics":   metrics,
        "queryable_dimensions": [c for c,i in col_info.items() if i["data_category"] == "categorical"],
        "numeric_columns":      numeric_cols,
        "identifier_columns":   [c for c,i in col_info.items() if i["data_category"] == "identifier"],
        "temporal_columns":     [c for c,i in col_info.items() if i["data_category"] == "temporal"],
        "row_count":            len(df),
        "column_count":         len(columns),
        "source_name":          source_name,
    }


# ── Document sources: schema built from text, not column names ───────────────
_DOCUMENT_EXTENSIONS = frozenset({"pdf", "docx", "doc", "pptx", "ppt", "txt", "log", "md", "mdx"})


def _fast_schema_for_document(df: pd.DataFrame, source_name: str, ext: str) -> dict:
    """
    Schema analysis for unstructured document sources (PDF, DOCX, PPTX, TXT, LOG).
    Skips column-name heuristics and instead samples the actual text content to infer
    the domain. Works with any text column name (content, message, line, etc.).
    """
    _TEXT_COL_CANDIDATES = ["content", "message", "line", "request"]
    text_col = next((c for c in _TEXT_COL_CANDIDATES if c in df.columns), None)
    if text_col is None:
        text_col = next((c for c in df.columns if df[c].dtype == object), df.columns[0])
    sample_text = " ".join(df[text_col].dropna().astype(str).head(30)).lower()
    domain_map = [
        (["student", "enrollment", "grade", "course", "marks", "roll", "semester",
          "exam", "university", "college", "gpa", "cgpa", "admit"],           "education"),
        (["patient", "doctor", "diagnosis", "hospital", "clinical",
          "medicine", "prescription", "health"],                              "healthcare"),
        (["invoice", "order", "product", "sales", "customer", "sku",
          "purchase", "receipt", "payment"],                                  "sales/ecommerce"),
        (["employee", "salary", "department", "payroll", "hr",
          "recruitment", "designation"],                                      "hr/payroll"),
        (["transaction", "debit", "credit", "balance", "bank",
          "account", "ledger", "finance"],                                    "banking/finance"),
        (["shipment", "delivery", "freight", "tracking",
          "logistics", "warehouse"],                                          "logistics"),
        (["law", "legal", "court", "act", "section", "clause",
          "regulation", "contract"],                                          "legal"),
    ]
    domain = "document"
    for keywords, d in domain_map:
        if any(kw in sample_text for kw in keywords):
            domain = d
            break

    return {
        "domain":               domain,
        "domain_confidence":    0.7,
        "purpose":              f"Document: {source_name}",
        "source_type":          "document",
        "is_document":          True,          # ← gateway uses this flag to route to RAG
        "document_format":      ext,
        "columns":              list(df.columns),
        "column_semantics":     {
            text_col: {
                "semantic_meaning":    "Document text content",
                "data_category":       "text",
                "dtype":               "object",
                "sample_values":       [],
                "unique_count":        len(df),
                "null_count":          0,
                "business_importance": "high",
            }
        },
        "calculable_metrics":   [],
        "identifier_columns":   [],
        "measure_columns":      [],
        "dimension_columns":    [],
        "queryable_dimensions": [],
        "temporal_columns":     [],
        "role_summary":         {},
        "row_count":            len(df),
        "column_count":         len(df.columns),
        "source_name":          source_name,
    }


# ══════════════════════════════════════════════════════════════════════════════
#  INGESTION SERVICE
# ══════════════════════════════════════════════════════════════════════════════

class IngestionService:

    def __init__(self):
        self._ext_alias = {
            "yml": "yaml",
        }
        self._supported_extensions = {ext.lstrip(".") for ext in ALLOWED_UPLOAD_EXTENSIONS}

    # ── Progress helpers ──────────────────────────────────────────────────────

    def set_progress(self, upload_id: str, progress: int, message: str):
        """Sync version — safe to call from any thread, no event loop needed."""
        progress_store[upload_id] = {
            "progress":  progress,
            "message":   message,
            "timestamp": time.time(),
        }
        logger.info(f"[{upload_id[:8]}] {progress}% — {message}")

    async def update_progress(self, upload_id: str, progress: int, message: str):
        self.set_progress(upload_id, progress, message)

    def get_progress(self, upload_id: str) -> Dict:
        return progress_store.get(upload_id, {"progress": 0, "message": "Starting..."})

    # ── File upload entry point ───────────────────────────────────────────────

    async def ingest_file_background(
        self,
        file_path:   str,
        source_name: str,
        upload_id:   str,
        tags:        Optional[Dict] = None,
    ) -> Dict:
        """
        File-upload path.
        Detects extension, parses the file directly, and runs the pipeline.
        """
        try:
            ext = Path(file_path).suffix.lstrip(".").lower()
            display_ext = ext
            ext = self._ext_alias.get(ext, ext)

            if ext not in self._supported_extensions:
                msg = (f"Unsupported file type: .{ext}. "
                       f"Supported: {', '.join(sorted(self._supported_extensions))}")
                await self.update_progress(upload_id, 0, msg)
                return {"error": msg}

            await self.update_progress(upload_id, 10, f"Reading {display_ext.upper()} file...")

            df = self._sync_parse_file(file_path, ext, None)

            if df is None or df.empty:
                await self.update_progress(upload_id, 0, "No data found in file")
                return {"error": "No data found in file"}

            return await self._run_pipeline(df, source_name, ext, upload_id, file_path=file_path, tags=tags)

        except Exception as e:
            import traceback
            msg = str(e)
            logger.error(f"Ingestion error: {msg}\n{traceback.format_exc()}")
            await self.update_progress(upload_id, 0, f"Error: {msg}")
            return {"error": msg}


    # ── ingest_dataframe (called from ingestion router for multipart uploads) ─

    async def ingest_dataframe(
        self,
        df:          pd.DataFrame,
        source_name: str,
        source_type: str,
        tags:        Optional[Dict] = None,
        domain:      str = "general",
    ) -> Dict:
        upload_id = hashlib.md5(f"{source_name}_{time.time()}".encode()).hexdigest()[:8]
        return await self._run_pipeline(df, source_name, source_type, upload_id, tags=tags)

    # ── Shared pipeline ───────────────────────────────────────────────────────

    async def _run_pipeline(
        self,
        df:          pd.DataFrame,
        source_name: str,
        source_type: str,
        upload_id:   str,
        file_path:   Optional[str] = None,
        tags:        Optional[Dict] = None,
    ) -> Dict:
        """
        Common pipeline for ALL sources after a DataFrame is obtained.
        Steps: clean → schema analysis → vectorise → DB save → cache update

        PERFORMANCE DESIGN:
        - All profiling ops (nunique, value_counts, str.len) run on a 3k-row sample
          so they take <0.1s regardless of file size.
        - embed_fn (SentenceTransformer) is NOT called here — it runs in background.
        - Parquet save + DB write happen before we return, everything else deferred.

        EVENT LOOP FIX (XML hang fix):
        - All heavy synchronous work (clean_dataframe, profile_dataframe, to_parquet,
          DB writes) is offloaded to a thread-pool executor so the event loop is NEVER
          blocked. This lets progress-poll requests (/ingestion/progress/*) be served
          even while a large XML file is being processed.
        """
        import asyncio as _aio
        _loop = _aio.get_running_loop()
        if df is None or df.empty:
            await self.update_progress(upload_id, 0, "No data found")
            return {"error": "No data found in source"}

        PROFILE_SAMPLE = 3_000   # rows used for schema profiling — enough for accuracy
        MAX_COLS       = 100     # cap very wide DataFrames (XML/JSON normalization bloat)

        nrows, ncols = len(df), len(df.columns)
        logger.info(f"[{upload_id[:8]}] Pipeline start: {nrows:,} rows × {ncols} cols")
        _t0 = time.time()

        # ── Step 2: Cap columns then clean ────────────────────────────────────
        await self.update_progress(upload_id, 15, f"Processing {nrows:,} rows × {ncols} cols…")
        if ncols > MAX_COLS:
            df = df.iloc[:, :MAX_COLS]
            logger.warning(f"Capped columns {ncols} → {MAX_COLS}")
        # Offload to thread pool — clean_dataframe is sync/blocking
        df = await _loop.run_in_executor(None, clean_dataframe, df)
        logger.info(f"[{upload_id[:8]}] clean: {time.time()-_t0:.2f}s")

        # ── Step 3: Schema analysis on sample ─────────────────────────────────
        await self.update_progress(upload_id, 30, "Analyzing schema…")
        _t1 = time.time()
        df_sample = df.sample(min(PROFILE_SAMPLE, len(df)), random_state=42) if len(df) > PROFILE_SAMPLE else df

        # ── Document short-circuit: infer domain from text, not column names ──
        if source_type in _DOCUMENT_EXTENSIONS:
            schema = await _loop.run_in_executor(
                None, lambda: _fast_schema_for_document(df, source_name, source_type)
            )
            logger.info(f"[{upload_id[:8]}] doc schema: domain={schema['domain']!r}")
        else:
            # Offload to thread pool — fast_schema_analysis iterates all columns (blocking)
            schema = await _loop.run_in_executor(None, lambda: fast_schema_analysis(df_sample, source_name))
            schema["row_count"]    = len(df)   # report real count, not sample size
            schema["column_count"] = len(df.columns)
            logger.info(f"[{upload_id[:8]}] fast_schema: {time.time()-_t1:.2f}s (sample={len(df_sample)})")

            # ── Step 3b: Domain detection (tabular sources only) ──────────────
            try:
                from app.services.domain_service import domain_service
                await self.update_progress(upload_id, 38, "Detecting domain…")
                domain_ctx = await domain_service.detect_and_store(source_name, df_sample)
                schema["domain"]            = domain_ctx.get("domain", "general")
                schema["domain_confidence"] = domain_ctx.get("confidence", 0.5)
                schema["purpose"]           = domain_ctx.get("description", schema.get("purpose", ""))
                logger.info(f"[{upload_id[:8]}] domain: '{schema['domain']}'")
            except Exception as dom_err:
                logger.warning(f"Domain detection failed (non-fatal): {dom_err}")
                schema["domain"] = "general"

            # Deep column profiling (tabular only)
            await self.update_progress(upload_id, 45, "Building column profiles…")
            _t2 = time.time()
            try:
                col_profiles = await _loop.run_in_executor(
                    None, lambda: profile_dataframe(df_sample, source_name, embed_fn=None)
                )
                schema["column_profiles"]    = col_profiles["column_profiles"]
                schema["role_summary"]       = col_profiles["role_summary"]
                schema["identifier_columns"] = col_profiles["identifier_columns"]
                schema["measure_columns"]    = col_profiles["measure_columns"]
                schema["dimension_columns"]  = col_profiles["dimension_columns"]
                schema["entity_columns"]     = col_profiles.get("entity_columns", [])
                schema["temporal_columns"]   = col_profiles.get("temporal_columns", [])
                schema["row_count"]          = len(df)
                schema["column_count"]       = len(df.columns)
                logger.info(f"[{upload_id[:8]}] profile_df: {time.time()-_t2:.2f}s")
            except Exception as prof_err:
                logger.error(f"⚠️ Schema profiler failed: {prof_err}")

        # ── Step 4: Save parquet ──────────────────────────────────────────────
        await self.update_progress(upload_id, 60, "Saving data snapshot...")
        _t3 = time.time()
        data_dir     = "./data/sources"
        os.makedirs(data_dir, exist_ok=True)
        safe_name    = re.sub(r"[^a-zA-Z0-9._-]+", "_", source_name.strip().lower()).strip("._-") or f"source_{upload_id[:8]}"
        parquet_path = f"{data_dir}/{safe_name}.parquet"
        # FIX: pyarrow fails on object columns that contain mixed types (e.g. str + float NaN).
        # Convert every object column to nullable string so parquet save never fails.
        for col in df.select_dtypes(include="object").columns:
            df[col] = df[col].where(df[col].isna(), df[col].astype(str))
        # Offload to thread pool — to_parquet is sync/blocking I/O
        await _loop.run_in_executor(None, lambda: df.to_parquet(parquet_path, index=False))
        logger.info(f"[{upload_id[:8]}] parquet save: {time.time()-_t3:.2f}s ({nrows:,} rows)")

        # ── Step 5: Save to DB ────────────────────────────────────────────────
        await self.update_progress(upload_id, 75, "Saving metadata...")
        _t4 = time.time()
        # _db_save() is a sync function (SQLAlchemy's sync ORM). It first deletes any existing record with the same source_name (making re-ingest idempotent), then inserts the new record with all metadata. run_in_executor() prevents it blocking the event loop.
        def _db_save():
            db = SessionLocal()
            try:
                existing = db.query(DataSource).filter(DataSource.name == source_name).first()
                normalized_file_path = str(Path(file_path).resolve()) if file_path else None
                payload = {
                    "name": source_name,
                    "source_type": source_type,
                    "file_path": normalized_file_path,
                    "schema_info": clean_for_json(schema),
                    "meta_data": {
                        "row_count":    len(df),
                        "columns":      list(df.columns),
                        "domain":       schema.get("domain", "general"),
                        "parquet_path": parquet_path,
                        "tags":         tags or {},
                    },
                    "is_active": True,
                }
                if existing:
                    db_source = existing
                    for field, value in payload.items():
                        setattr(db_source, field, value)
                else:
                    db_source = DataSource(**payload)
                    db.add(db_source)
                db.commit()
                db.refresh(db_source)
                return db_source.id
            except Exception as db_err:
                db.rollback()
                logger.error(f"DB save error: {db_err}")
                raise
            finally:
                db.close()

        # Offload to thread pool — SQLAlchemy sync DB calls block the event loop
        db_source_id = await _loop.run_in_executor(None, _db_save)
        logger.info(f"[{upload_id[:8]}] db save: {time.time()-_t4:.2f}s  total_blocking: {time.time()-_t0:.2f}s")

        # After _db_save completes, create a data ingestion alert
        try:
            from app.services.alert_service import alert_service
            await alert_service.create_alert(
                source_id=db_source_id,
                source_name=source_name,
                title=f"New dataset ingested: {source_name}",
                description=f"{len(df):,} rows × {len(df.columns)} columns loaded successfully.",
                severity="info",
                alert_type="ingestion",
            )
        except Exception as ale:
            logger.warning(f"Alert creation failed (non-fatal): {ale}")
        
        # ── Step 5b: Update schema cache ──────────────────────────────────────
        try:
            await _loop.run_in_executor(None, lambda: schema_cache.load_source(source_name, schema))
        except Exception as cache_err:
            logger.error(f"Schema cache update failed: {cache_err}")

        # ── Step 6: Mark READY immediately ───────────────────────────────────
        # Parquet + DB are saved. The data is fully queryable right now.
        # Vector embedding (SentenceTransformer) takes 20-100s on CPU for large
        # files and is only needed as a fallback when parquet is unavailable.
        # We mark complete here and build the vector index in the background.
        collection_name = f"source_{safe_name}"
        await self.update_progress(upload_id, 100, "✅ Ready! (building search index in background…)")

        #The full result dict is stored in Redis (TTL 24h). This is what the frontend fetches when it sees progress=100 — it calls GET /api/ingestion/result/{upload_id} to get this dict and display the summary card.
        result_data = clean_for_json({
            "status":           "success",
            "source_id":        db_source_id,
            "source_name":      source_name,
            "source_type":      source_type,
            "records_ingested": len(df),
            "collection_name":  collection_name,
            "domain":           schema["domain"],
            "columns":          list(df.columns),
            "schema_understanding": schema,
            "detectable_metrics":   schema.get("calculable_metrics", []),
            "schema_intelligence": {
                "identifier_columns": schema.get("identifier_columns", []),
                "measure_columns":    schema.get("measure_columns", []),
                "dimension_columns":  schema.get("dimension_columns", []),
                "role_summary":       schema.get("role_summary", {}),
                "profiles_built":     "column_profiles" in schema,
            },
            "tags": tags or {},
        })
        result_store[upload_id] = result_data
        try:
            from app.services.domain_service import domain_service
            await _loop.run_in_executor(
                None, lambda: domain_service.detect_and_store_sync(source_name, df)
            )
        except Exception as domain_err:
            logger.warning(f"Post-ingestion domain sync failed (non-fatal): {domain_err}")
        
        # ── Step 7: Vectorise in background (non-blocking) ────────────────────
        # Runs in the thread pool AFTER the result is already returned to the user.
        # Uses a small representative sample — full-file embedding wastes minutes
        # for data that is queried via parquet/SQL 99% of the time anyway.
        import asyncio as _asyncio
        loop = _asyncio.get_running_loop()
        loop.run_in_executor(
            _executor,
            self._vectorize_in_background,
            df, source_name, collection_name, upload_id,
        )

        return result_data

    def _vectorize_in_background(
        self,
        df: pd.DataFrame,
        source_name: str,
        collection_name: str,
        upload_id: str,
    ):
        """
    
        Three parallel lists are built. The docs list is what gets embedded — each row becomes a natural language string. metas and ids are stored in ChromaDB alongside the vector for retrieval.
        """
        MAX_VECTOR_ROWS = 2_000   # ~2-4s encode time on CPU regardless of file size

        try:
            try:
                vector_service.delete_collection(collection_name)
            except Exception:
                pass
            vector_service.create_collection(collection_name)

            docs, metas, ids = self._prepare_vectors(df.head(MAX_VECTOR_ROWS), source_name)

            batch_size = 500
            for i in range(0, len(docs), batch_size):
                vector_service.add_documents(
                    collection_name,
                    docs[i:i+batch_size],
                    metas[i:i+batch_size],
                    ids[i:i+batch_size],
                )
    
            logger.info(f"✅ Vector index built for [{source_name}]: {len(docs)} docs")
    
            # ── Phase 2a: BM25 sparse index ──────────────────────────────────────
            # Runs in the same background thread — adds ~0.2-0.5s for 2k docs.
            # Provides exact keyword / ID matching to complement dense search.
            try:
                from app.services.bm25_service import bm25_service
                bm25_service.build_index(collection_name, docs, doc_ids=ids)
                if source_name != collection_name:
                    # Backward-compatible alias for code paths and old caches
                    # that still refer to BM25 by display source name.
                    bm25_service.build_index(source_name, docs, doc_ids=ids)
                logger.info(f"✅ BM25 index built for [{source_name}]: {len(docs)} docs")
            except Exception as _bm25_err:
                logger.warning(f"BM25 index build failed for [{source_name}]: {_bm25_err} — dense search unaffected")

            # Update result to show index is complete
            if upload_id in result_store:
                result_store[upload_id]["vector_index"] = {
                    "status": "ready",
                    "docs_indexed": len(docs),
                    "collection": collection_name,
                }

        except Exception as e:
            logger.error(f"Background vectorization failed for [{source_name}]: {e}")

    # ── Vector preparation (unchanged) ────────────────────────────────────────

    def _prepare_vectors(self, df: pd.DataFrame, source_name: str):
        """
        Build (docs, metadatas, ids) for vector store insertion.

        Performance fixes:
        1. Cap at MAX_VECTORS rows — SentenceTransformer encoding is the slowest
           step. 50k docs × ~1ms each = 50s. Capping at 20k = ~20s.
           Rows are sampled evenly so the full data range is represented.
        2. numpy string ops instead of iterrows() Python loop.
           iterrows on 50k rows: ~45s. This: ~1.2s.
        3. Simple string IDs instead of md5 per row — avoids 20k hashlib calls.
        """
        MAX_VECTORS = 20_000

        # Even-stride sample if frame is large
        if len(df) > MAX_VECTORS:
            step   = max(1, len(df) // MAX_VECTORS)
            df_vec = df.iloc[::step].head(MAX_VECTORS).reset_index(drop=True)
            logger.info(f"Vector sample: {len(df_vec)}/{len(df)} rows (stride {step})")
        else:
            df_vec = df.reset_index(drop=True)

        ts   = int(time.time() * 1000)
        cols = df_vec.columns.tolist()
        bad  = {'nan', 'None', 'NaT', '<NA>', '', '0', '0.0'}

        # Convert entire frame to strings in one C-level call
        arr = df_vec.fillna('').astype(str).values   # shape (n, ncols)

        docs: List[str] = []
        for i, row in enumerate(arr):
            # Each row becomes: "ColA: val1 | ColB: val2 | ColC: val3"
            parts = [f"{cols[j]}: {v}" for j, v in enumerate(row) if v not in bad]
            docs.append(" | ".join(parts) if parts else f"Record {i}")

        # Single C-level call for metadata dicts
        raw_records = df_vec.fillna('').astype(str).to_dict("records")
        # Build metadata dicts (one per row):
        metas: List[Dict] = [
            {"source": source_name, "record_index": i, **r}
            for i, r in enumerate(raw_records)
        ]

        ids: List[str] = [f"{source_name}_{ts}_{i}" for i in range(len(docs))]
        return docs, metas, ids

    # ══════════════════════════════════════════════════════════════════════════
    #  FULLY SYNC PIPELINE — runs in an OS thread, zero event loop dependency
    #  This is the fix for Windows single-worker uvicorn where the event loop
    #  can't serve progress polls while BackgroundTasks are running.
    # ══════════════════════════════════════════════════════════════════════════

    def run_file_ingestion_sync(self, file_path: str, source_name: str, upload_id: str):
        """
        Fully synchronous ingestion pipeline. Runs in a daemon OS thread so
        the uvicorn event loop is completely free to serve progress polls.

        No asyncio, no run_in_executor — just plain Python that runs in its
        own thread via threading.Thread (see ingestion router).
        """
        try:
            ext = Path(file_path).suffix.lstrip(".").lower()
            display_ext = ext
            ext = self._ext_alias.get(ext, ext)

            # _sync_parse_file() is self-contained (pure pandas/stdlib).
            # sync parser could handle the file perfectly without it.
            if ext not in self._supported_extensions:
                msg = (f"Unsupported file type: .{ext}. "
                       f"Supported: {', '.join(sorted(self._supported_extensions))}")
                self.set_progress(upload_id, 0, msg)
                return {"error": msg}

            self.set_progress(upload_id, 10, f"Reading {display_ext.upper()} file…")

            df = self._sync_parse_file(file_path, ext, None)

            if df is None or df.empty:
                self.set_progress(upload_id, 0, "No data found in file")
                return {"error": "No data found in file"}

            return self._run_pipeline_sync(df, source_name, ext, upload_id, file_path=file_path)

        except Exception as e:
            import traceback
            msg = str(e)
            logger.error(f"Sync ingestion error: {msg}\n{traceback.format_exc()}")
            self.set_progress(upload_id, 0, f"Error: {msg}")
            return {"error": msg}

    def _sync_parse_file(self, file_path: str, ext: str, cfg) -> "pd.DataFrame":
        """Parse any file type synchronously. Called from a thread."""
        import io

        # #53 — Chunked file reading: read the file in 64 KB chunks instead of
        # read_bytes() which allocates the full file size before pandas even starts.
        # Peak memory drops from ~5-10x file size to ~2x.
        _CHUNK = 65_536  # 64 KB
        chunks = []
        with open(file_path, "rb") as _fh:
            while True:
                block = _fh.read(_CHUNK)
                if not block:
                    break
                chunks.append(block)
        raw = b"".join(chunks)

        if ext == "xml":
            return self._parse_xml_bytes(raw)

        elif ext == "csv":
            for enc in ("utf-8", "latin-1", "cp1252", "iso-8859-1"):
                try:
                    return pd.read_csv(io.BytesIO(raw), encoding=enc, low_memory=False)
                except UnicodeDecodeError:
                    continue

        elif ext in ("xlsx", "xls", "xlsm"):
            return self._parse_excel_bytes(raw, ext)

        elif ext == "json":
            import json as _json
            data = _json.loads(raw)
            if isinstance(data, list):
                # #54 — max_level=2 flattens up to 2 nesting levels; deeper
                # arrays become stringified objects rather than silently vanishing.
                return pd.json_normalize(data, max_level=2)
            elif isinstance(data, dict):
                for key in ("data", "records", "items", "results"):
                    if key in data and isinstance(data[key], list):
                        return pd.json_normalize(data[key], max_level=2)
                return pd.json_normalize([data], max_level=2)

        elif ext == "jsonl":
            import json as _json
            records = [_json.loads(l) for l in raw.decode("utf-8").splitlines() if l.strip()]
            return pd.json_normalize(records, max_level=2)

        elif ext in ("yaml", "yml"):
            import yaml
            data = yaml.safe_load(raw.decode("utf-8"))
            return pd.json_normalize(data, max_level=2) if isinstance(data, list) else pd.DataFrame([data])

        elif ext == "parquet":
            return pd.read_parquet(io.BytesIO(raw))

        elif ext == "tsv":
            return pd.read_csv(io.BytesIO(raw), sep="\t", low_memory=False)

        elif ext == "log":
            text = raw.decode("utf-8", errors="replace")
            return self._parse_log_text(text)

        elif ext in ("txt", "md", "mdx"):
            text = raw.decode("utf-8", errors="replace")
            records = self._build_text_records(text, "chunk")
            return pd.DataFrame(records)

        elif ext in ("pdf",):
            return self._parse_pdf_bytes(raw)

        elif ext in ("docx", "doc"):
            return self._parse_word_document_bytes(raw, ext)

        elif ext in ("pptx", "ppt"):
            return self._parse_presentation_bytes(raw, ext)

        # Fallback — try pandas generic read
        raise ValueError(f"No sync parser for .{ext}")

    def _parse_excel_bytes(self, raw: bytes, ext: str) -> "pd.DataFrame":
        import io
        import zipfile

        errors = []
        engine_candidates = [None, "openpyxl"]
        if ext == "xls":
            engine_candidates = [None, "xlrd"]
            if zipfile.is_zipfile(io.BytesIO(raw)):
                engine_candidates.append("openpyxl")

        for engine in engine_candidates:
            try:
                kwargs = {"sheet_name": None}
                if engine:
                    kwargs["engine"] = engine
                sheets = pd.read_excel(io.BytesIO(raw), **kwargs)
                return self._combine_excel_sheets(sheets)
            except Exception as exc:
                errors.append(str(exc))

        if ext == "xls":
            raise ValueError(
                "Could not read legacy .xls workbook. Install xlrd or re-save the file as .xlsx."
            )

        detail = next((msg for msg in errors if msg), "unknown Excel parsing error")
        raise ValueError(f"Could not read Excel workbook: {detail}")

    def _combine_excel_sheets(self, sheets: Dict[str, "pd.DataFrame"]) -> "pd.DataFrame":
        # Load ALL sheets, not just the first one.
        non_empty = [
            df.assign(_sheet=name)
            for name, df in sheets.items()
            if isinstance(df, pd.DataFrame) and not df.empty
        ]
        if not non_empty:
            return pd.DataFrame()
        if len(non_empty) == 1:
            return non_empty[0].drop(columns=["_sheet"], errors="ignore")
        return pd.concat(non_empty, ignore_index=True)

    def _parse_pdf_bytes(self, raw: bytes) -> "pd.DataFrame":
        import io
        pages = []

        try:
            import fitz  # PyMuPDF

            with fitz.open(stream=raw, filetype="pdf") as doc:
                for i, page in enumerate(doc, 1):
                    # ── Plain text ────────────────────────────────────────
                    text = (page.get_text("text") or "").strip()

                    # ── Tables (PyMuPDF ≥ 1.23) ───────────────────────────
                    table_text = ""
                    try:
                        tabs = page.find_tables()
                        for tab in tabs.tables:
                            df_tab = tab.to_pandas()
                            table_text += "\n[TABLE]\n" + df_tab.to_string(index=False)
                    except Exception:
                        pass  # older PyMuPDF — pdfplumber fallback handles tables

                    # ── Images → OCR ───────────────────────────────────────
                    img_text = ""
                    try:
                        import pytesseract
                        from PIL import Image as _PIL

                        for img_info in page.get_images(full=True):
                            xref = img_info[0]
                            pix  = fitz.Pixmap(doc, xref)
                            if pix.n > 4:            # CMYK → RGB
                                pix = fitz.Pixmap(fitz.csRGB, pix)
                            pil_img  = _PIL.open(io.BytesIO(pix.tobytes("png")))
                            ocr_out  = pytesseract.image_to_string(pil_img).strip()
                            if ocr_out:
                                img_text += f"\n[IMAGE TEXT]: {ocr_out}"
                    except ImportError:
                        pass   # pytesseract / PIL not installed

                    full_content = "\n".join(filter(None, [text, table_text, img_text])).strip()
                    pages.append({
                        "page":       i,
                        "content":    full_content,
                        "has_table":  bool(table_text),
                        "has_image":  bool(img_text),
                        "word_count": len(full_content.split()),
                    })

        except Exception as exc:
            logger.warning(f"PyMuPDF PDF extraction failed: {exc}")

        # pdfplumber fallback — also handles tables
        if not pages:
            try:
                import pdfplumber

                with pdfplumber.open(io.BytesIO(raw)) as pdf:
                    for i, page in enumerate(pdf.pages, 1):
                        text = (page.extract_text() or "").strip()

                        table_text = ""
                        try:
                            for table in page.extract_tables():
                                if table and table[0]:
                                    df_tab = pd.DataFrame(table[1:], columns=table[0])
                                    table_text += "\n[TABLE]\n" + df_tab.to_string(index=False)
                        except Exception:
                            pass

                        full_content = "\n".join(filter(None, [text, table_text])).strip()
                        pages.append({
                            "page":       i,
                            "content":    full_content,
                            "has_table":  bool(table_text),
                            "has_image":  False,
                            "word_count": len(full_content.split()),
                        })
            except Exception as exc:
                logger.warning(f"pdfplumber PDF extraction failed: {exc}")

        if not pages:
            raise ValueError("Could not extract text from PDF")

        return pd.DataFrame(pages)

    def _parse_word_document_bytes(self, raw: bytes, ext: str) -> "pd.DataFrame":
        import io
        import zipfile

        records = []
        if zipfile.is_zipfile(io.BytesIO(raw)):
            try:
                import docx as python_docx

                document = python_docx.Document(io.BytesIO(raw))
                for paragraph in document.paragraphs:
                    text = (paragraph.text or "").strip()
                    if not text:
                        continue
                    records.append({
                        "paragraph": len(records) + 1,
                        "content": text,
                        "style": getattr(getattr(paragraph, "style", None), "name", None),
                        "word_count": len(text.split()),
                    })
            except Exception as exc:
                logger.warning(f"python-docx extraction failed: {exc}")

            if not records:
                records = self._extract_docx_records_from_zip(raw)
        else:
            text = self._extract_legacy_binary_text(raw)
            if text:
                records = [
                    {
                        "paragraph": idx + 1,
                        "content": section,
                        "style": None,
                        "word_count": len(section.split()),
                    }
                    for idx, section in enumerate(self._split_text_sections(text))
                ]

        if not records:
            raise ValueError(
                f"Could not extract text from .{ext}. For best results, convert the file to .docx and try again."
            )

        return pd.DataFrame(records)

    def _extract_docx_records_from_zip(self, raw: bytes) -> List[Dict[str, Any]]:
        import io
        import zipfile
        import xml.etree.ElementTree as ET

        records: List[Dict[str, Any]] = []
        namespaces = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}

        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            for name in ("word/document.xml",):
                if name not in archive.namelist():
                    continue
                root = ET.fromstring(archive.read(name))
                for paragraph in root.findall(".//w:p", namespaces):
                    text = "".join(node.text or "" for node in paragraph.findall(".//w:t", namespaces)).strip()
                    if not text:
                        continue
                    records.append({
                        "paragraph": len(records) + 1,
                        "content": text,
                        "style": None,
                        "word_count": len(text.split()),
                    })
        return records

    def _parse_presentation_bytes(self, raw: bytes, ext: str) -> "pd.DataFrame":
        import io
        import zipfile

        slides = []
        if zipfile.is_zipfile(io.BytesIO(raw)):
            try:
                from pptx import Presentation

                prs = Presentation(io.BytesIO(raw))
                for slide in prs.slides:
                    text = " ".join(
                        shape.text for shape in slide.shapes
                        if hasattr(shape, "text") and shape.text
                    ).strip()
                    slides.append({
                        "slide": len(slides) + 1,
                        "content": text,
                        "word_count": len(text.split()),
                    })
            except Exception as exc:
                logger.warning(f"python-pptx extraction failed: {exc}")

            if not slides:
                slides = self._extract_pptx_records_from_zip(raw)
        else:
            text = self._extract_legacy_binary_text(raw)
            if text:
                slides = [
                    {
                        "slide": idx + 1,
                        "content": section,
                        "word_count": len(section.split()),
                    }
                    for idx, section in enumerate(self._split_text_sections(text))
                ]

        if not slides:
            raise ValueError(
                f"Could not extract text from .{ext}. For best results, convert the file to .pptx and try again."
            )

        return pd.DataFrame(slides)

    def _extract_pptx_records_from_zip(self, raw: bytes) -> List[Dict[str, Any]]:
        import io
        import zipfile
        import xml.etree.ElementTree as ET

        slides = []
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            slide_names = sorted(
                name for name in archive.namelist()
                if name.startswith("ppt/slides/slide") and name.endswith(".xml")
            )
            for name in slide_names:
                root = ET.fromstring(archive.read(name))
                text = " ".join(
                    node.text.strip()
                    for node in root.iter()
                    if node.tag.endswith("}t") and node.text and node.text.strip()
                ).strip()
                slides.append({
                    "slide": len(slides) + 1,
                    "content": text,
                    "word_count": len(text.split()),
                })
        return slides

    def _build_text_records(self, text: str, index_field: str) -> List[Dict[str, Any]]:
        sections = self._split_text_sections(text)
        if not sections and text.strip():
            sections = [text.strip()]
        return [
            {
                index_field: idx + 1,
                "content": section,
                "word_count": len(section.split()),
            }
            for idx, section in enumerate(sections)
        ]

    def _split_text_sections(self, text: str) -> List[str]:
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        return [section.strip() for section in re.split(r"\n\s*\n+", text) if section.strip()]

    # ── Log file parser ───────────────────────────────────────────────────────

    _LOG_PATTERNS = [
        # 2026-05-13 14:32:01,123 ERROR [ComponentName] Message
        (
            "standard",
            re.compile(
                r"^(?P<timestamp>\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:[.,]\d+)?)"
                r"\s+(?P<level>DEBUG|INFO|WARN(?:ING)?|ERROR|CRITICAL|FATAL|TRACE)"
                r"(?:\s+\[(?P<component>[^\]]+)\])?"
                r"\s+(?P<message>.+)$",
                re.IGNORECASE,
            ),
        ),
        # Apache/Nginx combined access log
        (
            "apache",
            re.compile(
                r"^(?P<host>\S+)\s+\S+\s+\S+\s+"
                r"\[(?P<timestamp>[^\]]+)\]\s+"
                r'"(?P<request>[^"]+)"\s+'
                r"(?P<status>\d{3})\s+(?P<bytes>\S+)"
                r'(?:\s+"(?P<referer>[^"]*)"\s+"(?P<user_agent>[^"]+)")?'
            ),
        ),
        # Syslog: May 13 14:32:01 hostname process[pid]: message
        (
            "syslog",
            re.compile(
                r"^(?P<timestamp>[A-Za-z]{3}\s+\d{1,2}\s+\d{2}:\d{2}:\d{2})"
                r"\s+(?P<host>\S+)"
                r"\s+(?P<component>\S+?)(?:\[(?P<pid>\d+)\])?:"
                r"\s+(?P<message>.+)$"
            ),
        ),
        # Bracketed: [2026-05-13 14:32:01] [ERROR] [Component] Message
        (
            "bracketed",
            re.compile(
                r"^\[(?P<timestamp>[^\]]+)\]\s+"
                r"\[(?P<level>[^\]]+)\]"
                r"(?:\s+\[(?P<component>[^\]]+)\])?"
                r"\s+(?P<message>.+)$"
            ),
        ),
        (
            "pipe_delimited",
            re.compile(
                r"^(?P<timestamp>\d{8}-\d{2}:\d{2}:\d{2}:\d+)"
                r"\|(?P<component>[^|]+)"
                r"\|(?P<thread_id>[^|]+)"
                r"\|(?P<message>.+)$"
            ),
        ),
    ]

    def _parse_log_text(self, text: str) -> "pd.DataFrame":
        """
        Parse a .log file into a structured DataFrame.

        Auto-detects the log format by sampling the first 200 lines and
        picking the pattern with the highest match rate. If coverage >= 60%,
        returns structured columns (timestamp, level, component, message, etc.).
        Otherwise falls back to one-row-per-line, which is still far more
        useful than the old blank-line paragraph chunking.
        """
        lines = [ln for ln in text.splitlines() if ln.strip()]
        if not lines:
            return pd.DataFrame(columns=["line", "content"])

        sample = lines[:200]
        best_regex, best_count = None, 0
        for _, pattern in self._LOG_PATTERNS:
            hits = sum(1 for ln in sample if pattern.match(ln))
            if hits > best_count:
                best_regex, best_count = pattern, hits

        coverage = best_count / len(sample) if sample else 0

        if best_regex and coverage >= 0.60:
            records: List[Dict[str, Any]] = []
            for ln in lines:
                m = best_regex.match(ln)
                if m:
                    record = m.groupdict()
                    record["content"] = (
                        record.get("message")
                        or record.get("request")
                        or ln.strip()
                    )
                    records.append(record)
                elif records and "message" in records[-1]:
                    # Continuation / stack-trace line — merge into previous entry
                    continuation = ln.strip()
                    records[-1]["message"] += " " + continuation
                    records[-1]["content"] = (
                        str(records[-1].get("content") or "") + " " + continuation
                    ).strip()
                else:
                    records.append({"message": ln.strip(), "content": ln.strip()})
            df = pd.DataFrame(records)
            if "level" in df.columns:
                df["level"] = df["level"].str.upper().fillna("INFO")
            return df.fillna("")

        # Fallback: one row per non-empty line
        return pd.DataFrame(
            [
                {"line_no": i + 1, "line": ln, "content": ln}
                for i, ln in enumerate(lines)
            ]
        )

    def _extract_legacy_binary_text(self, raw: bytes) -> str:
        patterns = [
            rb"(?:[\x20-\x7E]\x00){4,}",
            rb"(?:\x00[\x20-\x7E]){4,}",
            rb"[\x20-\x7E]{4,}",
        ]

        candidates: List[str] = []
        for pattern in patterns:
            for match in re.findall(pattern, raw):
                if b"\x00" in match and pattern != patterns[-1]:
                    text = match[::2].decode("latin-1", errors="ignore") if match[1:2] == b"\x00" else match[1::2].decode("latin-1", errors="ignore")
                else:
                    text = match.decode("latin-1", errors="ignore")
                text = re.sub(r"\s+", " ", text).strip()
                if len(text) < 4 or sum(ch.isalpha() for ch in text) < 3:
                    continue
                candidates.append(text)

        seen = set()
        ordered = []
        for text in candidates:
            key = text.lower()
            if key in seen:
                continue
            seen.add(key)
            ordered.append(text)

        return "\n\n".join(ordered[:500])

    def _parse_xml_bytes(self, raw: bytes) -> "pd.DataFrame":
        import xml.etree.ElementTree as ET

        def strip_ns(name: str) -> str:
            return name.split("}", 1)[-1] if "}" in name else name

        def flatten(element, prefix: str = "") -> Dict[str, Any]:
            row = {strip_ns(key): value for key, value in element.attrib.items()}
            text = (element.text or "").strip()
            if text and len(element) == 0:
                row[prefix.rstrip("_") or strip_ns(element.tag)] = text

            counts: Dict[str, int] = {}
            for child in element:
                child_name = strip_ns(child.tag)
                counts[child_name] = counts.get(child_name, 0) + 1
                key_prefix = f"{prefix}{child_name}"
                if counts[child_name] > 1:
                    key_prefix = f"{key_prefix}_{counts[child_name]}"
                for key, value in flatten(child, f"{key_prefix}_").items():
                    row[key] = value
            return row

        root = ET.fromstring(raw)
        record_elements = self._find_xml_record_elements(root, strip_ns)
        records = [flatten(element) for element in record_elements]
        return pd.DataFrame(records)

    def _find_xml_record_elements(self, root, strip_ns) -> List[Any]:
        """
        Return the XML elements that should become dataframe rows.

        Many open-data XML exports wrap records as:
        <response><row><row>record 1</row><row>record 2</row></row></response>.
        Treating only root's direct children turns that into one extremely wide row.
        Pick the largest repeated sibling group anywhere in the tree instead.
        """
        best_group = []

        for parent in root.iter():
            groups: Dict[str, List[Any]] = {}
            for child in list(parent):
                if len(child) > 0 or child.attrib or (child.text or "").strip():
                    groups.setdefault(strip_ns(child.tag), []).append(child)

            repeated = [group for group in groups.values() if len(group) > 1]
            if repeated:
                group = max(repeated, key=len)
                if len(group) > len(best_group):
                    best_group = group

        if best_group:
            return best_group

        direct_children = [
            child for child in root
            if len(child) > 0 or child.attrib or (child.text or "").strip()
        ]
        return direct_children or [root]

    def _run_pipeline_sync(
        self,
        df:          "pd.DataFrame",
        source_name: str,
        source_type: str,
        upload_id:   str,
        file_path:   str = None,
        tags:        dict = None,
    ) -> dict:
        """
        Fully synchronous pipeline. Mirror of _run_pipeline but no await/asyncio.
        Runs in a real OS thread — never touches the event loop.
        """
        if df is None or df.empty:
            self.set_progress(upload_id, 0, "No data found")
            return {"error": "No data found in source"}

        PROFILE_SAMPLE = 3_000
        MAX_COLS       = 100

        nrows, ncols = len(df), len(df.columns)
        logger.info(f"[{upload_id[:8]}] Sync pipeline: {nrows:,} rows × {ncols} cols")
        _t0 = time.time()

        self.set_progress(upload_id, 15, f"Processing {nrows:,} rows × {ncols} cols…")
        if ncols > MAX_COLS:
            df = df.iloc[:, :MAX_COLS]

        # NORMALIZE XML attribute column names: strip leading underscores so that
        # _uuid → uuid, _id → id, _position → position.
        # This makes column names consistent whether the file is loaded at ingest
        # time (pd.read_xml keeps underscores) or at query time (iterparse strips them).
        # Without this, _id_search exact-match fails when comparing '_uuid' col
        # (from parquet) vs a search value extracted without the underscore.
        if source_type == "xml":
            df = df.rename(columns={c: c.lstrip("_") for c in df.columns
                                     if c.startswith("_")})

        df = clean_dataframe(df)

        self.set_progress(upload_id, 30, "Analyzing schema…")
        df_sample = df.sample(min(PROFILE_SAMPLE, len(df)), random_state=42) if len(df) > PROFILE_SAMPLE else df

        # ── Document short-circuit: infer domain from text, not column names ──
        if source_type in _DOCUMENT_EXTENSIONS:
            schema = _fast_schema_for_document(df, source_name, source_type)
        else:
            schema = fast_schema_analysis(df_sample, source_name)
            schema["row_count"]    = len(df)
            schema["column_count"] = len(df.columns)

        self.set_progress(upload_id, 45, "Building column profiles…")
        if source_type not in _DOCUMENT_EXTENSIONS:
            try:
                col_profiles = profile_dataframe(df_sample, source_name, embed_fn=None)
                schema["column_profiles"]    = col_profiles["column_profiles"]
                schema["role_summary"]       = col_profiles["role_summary"]
                schema["identifier_columns"] = col_profiles["identifier_columns"]
                schema["measure_columns"]    = col_profiles["measure_columns"]
                schema["dimension_columns"]  = col_profiles["dimension_columns"]
                schema["entity_columns"]     = col_profiles.get("entity_columns", [])
                schema["temporal_columns"]   = col_profiles.get("temporal_columns", [])
                schema["row_count"]          = len(df)
                schema["column_count"]       = len(df.columns)
            except Exception as prof_err:
                logger.error(f"Schema profiler failed: {prof_err}")

        self.set_progress(upload_id, 60, "Saving data snapshot…")
        data_dir     = "./data/sources"
        os.makedirs(data_dir, exist_ok=True)
        safe_name    = source_name.replace(" ", "_").lower()
        parquet_path = f"{data_dir}/{safe_name}.parquet"
        # FIX: pyarrow fails on object columns that contain mixed types (e.g. str + float NaN).
        # Convert every object column to nullable string so parquet save never fails.
        for col in df.select_dtypes(include="object").columns:
            df[col] = df[col].where(df[col].isna(), df[col].astype(str))
        df.to_parquet(parquet_path, index=False)

        self.set_progress(upload_id, 75, "Saving metadata…")
        db = SessionLocal()
        db_source_id = None
        try:
            existing = db.query(DataSource).filter(DataSource.name == source_name).first()
            if existing:
                db.delete(existing)
                db.commit()
            normalized_file_path = str(Path(file_path).resolve()) if file_path else None
            db_source = DataSource(
                name=source_name,
                source_type=source_type,
                file_path=normalized_file_path,
                schema_info=clean_for_json(schema),
                meta_data={
                    "row_count":    len(df),
                    "columns":      list(df.columns),
                    "domain":       schema.get("domain", "general"),
                    "parquet_path": parquet_path,
                    "tags":         tags or {},
                },
            )
            db.add(db_source)
            db.commit()
            db.refresh(db_source)
            db_source_id = db_source.id
            logger.info(f"[{upload_id[:8]}] Sync pipeline done in {time.time()-_t0:.2f}s")
        except Exception as db_err:
            logger.error(f"DB save error: {db_err}")
        finally:
            db.close()

        try:
            schema_cache.load_source(source_name, schema)
        except Exception as e:
            logger.error(f"Schema cache error: {e}")

        collection_name = f"source_{safe_name}"
        self.set_progress(upload_id, 100, "✅ Ready! (building search index in background…)")

        result_data = clean_for_json({
            "status":           "success",
            "source_id":        db_source_id,
            "source_name":      source_name,
            "source_type":      source_type,
            "records_ingested": len(df),
            "collection_name":  collection_name,
            "domain":           schema.get("domain", "general"),
            "columns":          list(df.columns),
            "schema_understanding": schema,
            "detectable_metrics":   schema.get("calculable_metrics", []),
            "schema_intelligence": {
                "identifier_columns": schema.get("identifier_columns", []),
                "measure_columns":    schema.get("measure_columns", []),
                "dimension_columns":  schema.get("dimension_columns", []),
                "role_summary":       schema.get("role_summary", {}),
                "profiles_built":     "column_profiles" in schema,
            },
            "tags": tags or {},
        })
        result_store[upload_id] = result_data

        # Vectorize in a separate daemon thread
        import threading
        t = threading.Thread(
            target=self._vectorize_in_background,
            args=(df, source_name, collection_name, upload_id),
            daemon=True,
        )
        t.start()

        return result_data



ingestion_service = IngestionService()
