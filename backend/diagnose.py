#!/usr/bin/env python3
"""
Run this from the backend/ directory to diagnose startup issues:
  cd backend
  python diagnose.py
"""
import sys, traceback
from chromadb.config import Settings as ChromaSettings
print("=" * 60)
print("BACKEND STARTUP DIAGNOSTICS")
print("=" * 60)

steps = []

# Step 1: Check Python version
import platform
print(f"\n✅ Python {platform.python_version()}")

# Step 2: Check pydantic_settings
try:
    from pydantic_settings import BaseSettings
    print("✅ pydantic_settings: OK")
except ImportError as e:
    print(f"❌ pydantic_settings: MISSING — {e}")
    print("   Fix: pip install pydantic-settings")
    sys.exit(1)

# Step 3: Load config (will fail if env vars malformed)
try:
    from app.config import settings
    print(f"✅ Config loaded OK")
    print(f"   DATABASE_URL: {settings.DATABASE_URL[:30]}...")
    print(f"   OLLAMA_MODEL: {settings.OLLAMA_MODEL}")
    print(f"   CHROMA_DIR:   {settings.CHROMA_PERSIST_DIR}")
except Exception as e:
    print(f"❌ Config error: {e}")
    traceback.print_exc()
    sys.exit(1)

# Step 4: Check database connection
try:
    from app.models.database import engine, init_db
    with engine.connect() as conn:
        conn.execute(__import__('sqlalchemy').text("SELECT 1"))
    print("✅ Database connection: OK")
    init_db()
    print("✅ Database tables: OK")
except Exception as e:
    print(f"❌ Database error: {e}")
    print("   Is PostgreSQL running?")
    print("   Is the database 'ai_engine' created?")
    print("   Check DATABASE_URL in .env")

# Step 5: Check ChromaDB
try:
    import pysqlite3
    sys.modules["sqlite3"] = pysqlite3
    import chromadb
    client = chromadb.PersistentClient(
        path=settings.CHROMA_PERSIST_DIR,
        settings=ChromaSettings(anonymized_telemetry=False)
    )
    print("✅ ChromaDB: OK")
except Exception as e:
    print(f"❌ ChromaDB error: {e}")

# Step 6: Check sentence-transformers
try:
    from sentence_transformers import SentenceTransformer
    print("✅ sentence-transformers: importable")
    # Don't actually load the model (slow)
except Exception as e:
    print(f"❌ sentence-transformers: {e}")

# Step 7: Check Ollama
try:
    import httpx
    r = httpx.get(f"{settings.OLLAMA_HOST}/api/tags", timeout=3)
    if r.status_code == 200:
        models = [m['name'] for m in r.json().get('models', [])]
        print(f"✅ Ollama: running. Models: {models}")
        if settings.OLLAMA_MODEL not in models:
            print(f"   ⚠️  Your model '{settings.OLLAMA_MODEL}' not found!")
            print(f"   Run: ollama pull {settings.OLLAMA_MODEL}")
    else:
        print(f"⚠️  Ollama responded with status {r.status_code}")
except Exception as e:
    print(f"❌ Ollama not reachable at {settings.OLLAMA_HOST}: {e}")

# Step 8: Import query_service
try:
    from app.services.query_service import query_service
    print("✅ query_service: imported OK")
except Exception as e:
    print(f"❌ query_service import error: {e}")
    traceback.print_exc()

# Step 9: Import nlp_engine
try:
    from app.services.nlp_engine import nlp_engine
    print("✅ nlp_engine: imported OK")
except Exception as e:
    print(f"❌ nlp_engine import error: {e}")
    traceback.print_exc()

print("\n" + "=" * 60)
print("If you see any ❌ above, that's why the backend is failing.")
print("Fix those first before starting the server.")
print("=" * 60)
