"""
embeddings.py — REMOVED (dead code, patch #87)
===============================================
EmbeddingGenerator was never imported anywhere in the codebase.
It loaded a full SentenceTransformer on instantiation (~80 MB wasted).

Use shared_embedder.get_embedder() instead:
    from app.services.shared_embedder import get_embedder
    model = get_embedder()
    vector = model.encode("text")
"""
# This file is intentionally empty. Import from shared_embedder instead.