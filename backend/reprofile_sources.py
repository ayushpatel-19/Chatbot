"""
reprofile_sources.py
====================
One-shot script to back-fill schema profiles for sources that were ingested
before the schema_profiler existed (they have schema_info but no column_profiles).

Run once after deploying the Fix-1/2/3 prompt changes:

    cd backend
    python reprofile_sources.py

Safe to re-run: sources that already have column_profiles are skipped.
Prints a summary of what was updated vs skipped.
"""

import sys
import os

# Allow imports from the app package
sys.path.insert(0, os.path.dirname(__file__))

import pandas as pd
from pathlib import Path

from app.models.database import SessionLocal, DataSource, init_db
from app.services.schema_profiler import profile_dataframe
from app.utils.json_helpers import clean_for_json


def _load_df(source) -> pd.DataFrame | None:
    """Try parquet → raw file → None."""
    meta = source.meta_data or {}

    # Prefer parquet (fastest, always present after ingestion)
    pp = meta.get("parquet_path")
    if pp and Path(pp).exists():
        try:
            return pd.read_parquet(pp)
        except Exception as e:
            print(f"  [warn] parquet load failed ({e}), trying raw file")

    # Fall back to raw file
    fp = source.file_path
    if fp and Path(fp).exists():
        try:
            if fp.endswith(".csv"):
                return pd.read_csv(fp)
            if fp.endswith((".xlsx", ".xls")):
                return pd.read_excel(fp)
            if fp.endswith(".parquet"):
                return pd.read_parquet(fp)
        except Exception as e:
            print(f"  [warn] raw file load failed: {e}")

    return None


def main():
    init_db()
    db = SessionLocal()
    updated = skipped_profiled = skipped_no_data = failed = 0

    try:
        sources = db.query(DataSource).filter(DataSource.is_active).all()
        print(f"Found {len(sources)} active sources.\n")

        for src in sources:
            si = src.schema_info or {}
            if "column_profiles" in si:
                print(f"  SKIP  {src.name!r} — already profiled")
                skipped_profiled += 1
                continue

            print(f"  REPROFILING  {src.name!r} …", end=" ", flush=True)
            df = _load_df(src)
            if df is None or len(df) == 0:
                print("no data — SKIP")
                skipped_no_data += 1
                continue

            try:
                # Use a sample for large frames (matches ingestion behaviour)
                df_sample = df.sample(min(len(df), 10_000), random_state=42) if len(df) > 10_000 else df
                col_profiles = profile_dataframe(df_sample, src.name, embed_fn=None)

                # Merge profile keys into existing schema_info
                si["column_profiles"]    = col_profiles["column_profiles"]
                si["role_summary"]       = col_profiles["role_summary"]
                si["identifier_columns"] = col_profiles["identifier_columns"]
                si["measure_columns"]    = col_profiles["measure_columns"]
                si["dimension_columns"]  = col_profiles["dimension_columns"]
                si["entity_columns"]     = col_profiles.get("entity_columns", [])
                si["temporal_columns"]   = col_profiles.get("temporal_columns", [])

                src.schema_info = clean_for_json(si)
                db.add(src)
                db.commit()

                e = len(col_profiles.get("entity_columns", []))
                m = len(col_profiles.get("measure_columns", []))
                d = len(col_profiles.get("dimension_columns", []))
                t = len(col_profiles.get("temporal_columns", []))
                print(f"OK  (entity={e}, measure={m}, dim={d}, temporal={t})")
                updated += 1

            except Exception as exc:
                db.rollback()
                print(f"FAILED — {exc}")
                failed += 1

    finally:
        db.close()

    print(f"\n{'='*50}")
    print(f"Updated:          {updated}")
    print(f"Already profiled: {skipped_profiled}")
    print(f"No data found:    {skipped_no_data}")
    print(f"Errors:           {failed}")
    print("Done. Restart the backend so schema_cache picks up the new profiles.")


if __name__ == "__main__":
    main()