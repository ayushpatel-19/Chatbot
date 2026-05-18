# # sources.py
# from fastapi import APIRouter, HTTPException, Depends
# from app.auth import require_user, TokenData
# from app.models.database import SessionLocal, DataSource
# from app.services.vector_service import vector_service
# from app.services.monitoring_service import monitoring_service
# from app.utils.json_helpers import clean_for_json
# import os
# import logging

# router = APIRouter(prefix="/sources", tags=["sources"])
# logger = logging.getLogger(__name__)


# # ============================================================
# # LIST DATA SOURCES
# # ============================================================
# @router.get("/list")
# async def list_sources(_user: TokenData = Depends(require_user)):
#     """List all data sources (active + inactive)"""

#     db = SessionLocal()
#     try:
#         sources = db.query(DataSource).all()

#         result = []
#         for s in sources:
#             meta = s.meta_data or {}

#             raw_domain = meta.get("domain") or ""
#             domain = raw_domain if raw_domain and raw_domain.lower() not in ("unknown", "none", "") else "general"
#             result.append({
#                 "id": s.id,
#                 "name": s.name,
#                 "source_type": s.source_type,
#                 "row_count": meta.get("row_count", 0),
#                 "columns": meta.get("columns", []),
#                 "domain": domain,
#                 "is_active": s.is_active,
#                 "created_at": s.created_at.isoformat() if s.created_at else None
#             })

#         return clean_for_json(result)

#     finally:
#         db.close()


# # ============================================================
# # DELETE DATA SOURCE COMPLETELY
# # ============================================================
# @router.delete("/{source_id}")
# async def delete_source(source_id: int, _user: TokenData = Depends(require_user)):
#     """
#     Completely delete a data source:

#     - Stop monitoring
#     - Remove from PostgreSQL
#     - Delete vector DB collection
#     - Delete parquet file
#     - Delete uploaded file
#     """

#     db = SessionLocal()

#     try:
#         source = db.query(DataSource).filter(DataSource.id == source_id).first()

#         if not source:
#             raise HTTPException(status_code=404, detail="Source not found")

#         source_name = source.name
#         meta = source.meta_data or {}
#         errors = []

#         # ----------------------------------------------------
#         # STOP MONITORING FIRST
#         # ----------------------------------------------------
#         try:
#             await monitoring_service.stop_monitoring(source_id)
#         except Exception as e:
#             logger.warning(f"Monitoring stop error: {e}")

#         # ----------------------------------------------------
#         # DELETE VECTOR STORE COLLECTION (stable naming)
#         # ----------------------------------------------------
#         try:
#             collection_name = f"source_{source.id}"
#             vector_service.delete_collection(collection_name)
#             logger.info(f"Deleted vector collection: {collection_name}")

#         except Exception as e:
#             errors.append(f"VectorDB: {str(e)}")
#             logger.warning(f"Vector delete error: {e}")

#         # ----------------------------------------------------
#         # DELETE PARQUET FILE
#         # ----------------------------------------------------
#         try:
#             parquet_path = meta.get("parquet_path")

#             if parquet_path and os.path.exists(parquet_path):
#                 os.remove(parquet_path)
#                 logger.info(f"Deleted parquet: {parquet_path}")

#         except Exception as e:
#             errors.append(f"Parquet: {str(e)}")
#             logger.warning(f"Parquet delete error: {e}")

#         # ----------------------------------------------------
#         # DELETE ORIGINAL UPLOAD FILE
#         # ----------------------------------------------------
#         try:
#             file_path = source.file_path

#             if file_path and os.path.exists(file_path):
#                 os.remove(file_path)
#                 logger.info(f"Deleted upload file: {file_path}")

#         except Exception as e:
#             errors.append(f"Upload file: {str(e)}")
#             logger.warning(f"Upload delete error: {e}")

#         # ----------------------------------------------------
#         # DELETE FROM DATABASE
#         # ----------------------------------------------------
#         db.delete(source)
#         db.commit()

#         logger.info(f"Deleted source from DB: {source_name}")

#         return {
#             "success": True,
#             "message": f"{source_name} deleted successfully",
#             "warnings": errors if errors else None
#         }

#     except HTTPException:
#         raise

#     except Exception as e:
#         db.rollback()
#         logger.error(f"Delete failed: {e}")
#         raise HTTPException(status_code=500, detail=str(e))

#     finally:
#         db.close()


# # ============================================================
# # DEBUG SOURCE DATA
# # ============================================================
# @router.get("/debug/{source_name}")
# async def debug_source(source_name: str, _user: TokenData = Depends(require_user)):
#     """Check ingestion status + file health"""

#     db = SessionLocal()

#     try:
#         source = db.query(DataSource).filter(
#             DataSource.name.ilike(f"%{source_name}%")
#         ).first()

#         if not source:
#             raise HTTPException(status_code=404, detail="Source not found")

#         meta = source.meta_data or {}
#         parquet_path = meta.get("parquet_path")

#         result = {
#             "name": source.name,
#             "type": source.source_type,
#             "file_path": source.file_path,
#             "file_exists": os.path.exists(source.file_path or ""),
#             "parquet_path": parquet_path,
#             "parquet_exists": os.path.exists(parquet_path or ""),
#             "row_count": meta.get("row_count", 0),
#             "columns": meta.get("columns", []),
#             "domain": meta.get("domain", "unknown")
#         }

#         # ----------------------------------------------------
#         # SAFE PARQUET LOAD
#         # ----------------------------------------------------
#         if parquet_path and os.path.exists(parquet_path):
#             try:
#                 import pandas as pd

#                 df = pd.read_parquet(parquet_path)

#                 result.update({
#                     "loaded_rows": len(df),
#                     "loaded_columns": list(df.columns),
#                     "sample": df.head(2).to_dict("records"),
#                     "status": "✅ PARQUET OK"
#                 })

#             except Exception as e:
#                 result["status"] = "❌ PARQUET CORRUPTED"
#                 result["error"] = str(e)

#         elif source.file_path and os.path.exists(source.file_path):
#             result["status"] = "⚠️ Original file only"

#         else:
#             result["status"] = "❌ NO FILES FOUND - REUPLOAD REQUIRED"

#         return clean_for_json(result)

#     finally:
#         db.close()


# # ============================================================
# # PREVIEW SOURCE DATA (used by Data Explorer)
# # ============================================================
# @router.get("/{source_id}/preview")
# async def preview_source(
#     source_id: int,
#     page:      int = 1,
#     page_size: int = 100,
#     search:    str = "",
#     _user: TokenData = Depends(require_user),
# ):
#     """
#     Paginated, searchable preview of a source's parquet file.

#     - page       : 1-based page number
#     - page_size  : rows per page (10 / 25 / 50 / 100 / 250) — clamped to 500
#     - search     : optional substring filter applied across ALL columns
#     """
#     import pandas as pd

#     db = SessionLocal()
#     try:
#         source = db.query(DataSource).filter(DataSource.id == source_id).first()
#         if not source:
#             raise HTTPException(status_code=404, detail="Source not found")

#         meta = source.meta_data or {}
#         parquet_path = meta.get("parquet_path")

#         if not parquet_path or not os.path.exists(parquet_path):
#             raise HTTPException(
#                 status_code=404,
#                 detail="Data file not found. Please re-upload this source.",
#             )

#         df = pd.read_parquet(parquet_path)
#         total_rows = len(df)

#         # ── Server-side search across all columns ──────────────────────────
#         if search and search.strip():
#             mask = df.apply(
#                 lambda col: col.astype(str).str.contains(
#                     search.strip(), case=False, na=False
#                 )
#             ).any(axis=1)
#             df = df[mask]

#         filtered_rows = len(df)

#         # ── Pagination ─────────────────────────────────────────────────────
#         page_size = max(1, min(page_size, 500))
#         page      = max(1, page)
#         total_pages = max(1, -(-filtered_rows // page_size))   # ceiling division
#         page      = min(page, total_pages)

#         start = (page - 1) * page_size
#         end   = start + page_size
#         page_df = df.iloc[start:end]

#         return clean_for_json({
#             "rows":         page_df.to_dict("records"),
#             "columns":      list(df.columns),
#             "total_rows":   total_rows,
#             "filtered_rows": filtered_rows,
#             "page":         page,
#             "page_size":    page_size,
#             "total_pages":  total_pages,
#         })

#     finally:
#         db.close()

# sources.py
from fastapi import APIRouter, HTTPException, Depends
from app.auth import require_user, TokenData
from app.models.database import SessionLocal, DataSource
from app.services.vector_service import vector_service
# from app.services.monitoring_service import monitoring_service
from app.utils.json_helpers import clean_for_json
import os
import logging
 
router = APIRouter(prefix="/sources", tags=["sources"])
logger = logging.getLogger(__name__)
 
 
# ============================================================
# LIST DATA SOURCES
# ============================================================
@router.get("/list")
async def list_sources(_user: TokenData = Depends(require_user)):
    """List all data sources (active + inactive)"""
 
    db = SessionLocal()
    try:
        sources = db.query(DataSource).all()
 
        result = []
        for s in sources:
            meta = s.meta_data or {}
 
            raw_domain = meta.get("domain") or ""
            domain = raw_domain if raw_domain and raw_domain.lower() not in ("unknown", "none", "") else "general"
            result.append({
                "id": s.id,
                "name": s.name,
                "source_type": s.source_type,
                "row_count": meta.get("row_count", 0),
                "columns": meta.get("columns", []),
                "domain": domain,
                "is_active": s.is_active,
                "created_at": s.created_at.isoformat() if s.created_at else None
            })
 
        return clean_for_json(result)
 
    finally:
        db.close()
 
 
# ============================================================
# DELETE DATA SOURCE COMPLETELY
# ============================================================
@router.delete("/{source_id}")
async def delete_source(source_id: int, _user: TokenData = Depends(require_user)):
    """
    Completely delete a data source:
 
    - Stop monitoring
    - Remove from PostgreSQL
    - Delete vector DB collection
    - Delete parquet file
    - Delete uploaded file
    """
 
    db = SessionLocal()
 
    try:
        source = db.query(DataSource).filter(DataSource.id == source_id).first()
 
        if not source:
            raise HTTPException(status_code=404, detail="Source not found")
 
        source_name = source.name
        meta = source.meta_data or {}
        errors = []
 
        # ----------------------------------------------------
        # STOP MONITORING FIRST
        # ----------------------------------------------------
        try:
            await monitoring_service.stop_monitoring(source_id)
        except Exception as e:
            logger.warning(f"Monitoring stop error: {e}")
 
        # ----------------------------------------------------
        # DELETE VECTOR STORE COLLECTION (stable naming)
        # ----------------------------------------------------
        try:
            collection_name = f"source_{source.id}"
            vector_service.delete_collection(collection_name)
            logger.info(f"Deleted vector collection: {collection_name}")
 
        except Exception as e:
            errors.append(f"VectorDB: {str(e)}")
            logger.warning(f"Vector delete error: {e}")
 
        # ----------------------------------------------------
        # DELETE PARQUET FILE
        # ----------------------------------------------------
        try:
            parquet_path = meta.get("parquet_path")
 
            if parquet_path and os.path.exists(parquet_path):
                os.remove(parquet_path)
                logger.info(f"Deleted parquet: {parquet_path}")
 
        except Exception as e:
            errors.append(f"Parquet: {str(e)}")
            logger.warning(f"Parquet delete error: {e}")
 
        # ----------------------------------------------------
        # DELETE ORIGINAL UPLOAD FILE
        # ----------------------------------------------------
        try:
            file_path = source.file_path
 
            if file_path and os.path.exists(file_path):
                os.remove(file_path)
                logger.info(f"Deleted upload file: {file_path}")
 
        except Exception as e:
            errors.append(f"Upload file: {str(e)}")
            logger.warning(f"Upload delete error: {e}")
 
        # ----------------------------------------------------
        # DELETE FROM DATABASE
        # ----------------------------------------------------
        db.delete(source)
        db.commit()
 
        logger.info(f"Deleted source from DB: {source_name}")
 
        return {
            "success": True,
            "message": f"{source_name} deleted successfully",
            "warnings": errors if errors else None
        }
 
    except HTTPException:
        raise
 
    except Exception as e:
        db.rollback()
        logger.error(f"Delete failed: {e}")
        raise HTTPException(status_code=500, detail=str(e))
 
    finally:
        db.close()
 
 
# ============================================================
# DEBUG SOURCE DATA
# ============================================================
@router.get("/debug/{source_name}")
async def debug_source(source_name: str, _user: TokenData = Depends(require_user)):
    """Check ingestion status + file health"""
 
    db = SessionLocal()
 
    try:
        source = db.query(DataSource).filter(
            DataSource.name.ilike(f"%{source_name}%")
        ).first()
 
        if not source:
            raise HTTPException(status_code=404, detail="Source not found")
 
        meta = source.meta_data or {}
        parquet_path = meta.get("parquet_path")
 
        result = {
            "name": source.name,
            "type": source.source_type,
            "file_path": source.file_path,
            "file_exists": os.path.exists(source.file_path or ""),
            "parquet_path": parquet_path,
            "parquet_exists": os.path.exists(parquet_path or ""),
            "row_count": meta.get("row_count", 0),
            "columns": meta.get("columns", []),
            "domain": meta.get("domain", "unknown")
        }
 
        # ----------------------------------------------------
        # SAFE PARQUET LOAD
        # ----------------------------------------------------
        if parquet_path and os.path.exists(parquet_path):
            try:
                import pandas as pd
 
                df = pd.read_parquet(parquet_path)
 
                result.update({
                    "loaded_rows": len(df),
                    "loaded_columns": list(df.columns),
                    "sample": df.head(2).to_dict("records"),
                    "status": "✅ PARQUET OK"
                })
 
            except Exception as e:
                result["status"] = "❌ PARQUET CORRUPTED"
                result["error"] = str(e)
 
        elif source.file_path and os.path.exists(source.file_path):
            result["status"] = "⚠️ Original file only"
 
        else:
            result["status"] = "❌ NO FILES FOUND - REUPLOAD REQUIRED"
 
        return clean_for_json(result)
 
    finally:
        db.close()
 
 
# ============================================================
# PREVIEW SOURCE DATA (used by Data Explorer)
# ============================================================
@router.get("/{source_id}/preview")
async def preview_source(
    source_id: int,
    page:      int = 1,
    page_size: int = 25,
    search:    str = "",
    column:    str = "",
    _user: TokenData = Depends(require_user),
):
    """
    Paginated, searchable preview of a source's parquet file.
 
    - page       : 1-based page number
    - page_size  : rows per page (10 / 25 / 50 / 100 / 250) — clamped to 500
    - search     : optional substring filter applied across ALL columns
    """
    import pandas as pd
 
    db = SessionLocal()
    try:
        source = db.query(DataSource).filter(DataSource.id == source_id).first()
        if not source:
            raise HTTPException(status_code=404, detail="Source not found")
 
        meta = source.meta_data or {}
        parquet_path = meta.get("parquet_path")
 
        if not parquet_path or not os.path.exists(parquet_path):
            raise HTTPException(
                status_code=404,
                detail="Data file not found. Please re-upload this source.",
            )
 
        df = pd.read_parquet(parquet_path)
        total_rows = len(df)
 
        # ── Server-side search across all columns (or a specific one) ──────────
        if search and search.strip():
            term = search.strip()
            if column and column in df.columns:
                # Search only within the specified column
                mask = df[column].astype(str).str.contains(term, case=False, na=False)
            else:
                # Search across ALL columns
                mask = df.apply(
                    lambda col: col.astype(str).str.contains(
                        term, case=False, na=False
                    )
                ).any(axis=1)
            df = df[mask]
 
        filtered_rows = len(df)
 
        # ── Pagination ─────────────────────────────────────────────────────
        page_size = max(1, min(page_size, 500))
        page      = max(1, page)
        total_pages = max(1, -(-filtered_rows // page_size))   # ceiling division
        page      = min(page, total_pages)
 
        start = (page - 1) * page_size
        end   = start + page_size
        page_df = df.iloc[start:end]
 
        return clean_for_json({
            "rows":         page_df.to_dict("records"),
            "columns":      list(df.columns),
            "total_rows":   total_rows,
            "filtered_rows": filtered_rows,
            "page":         page,
            "page_size":    page_size,
            "total_pages":  total_pages,
        })
 
    finally:
        db.close()