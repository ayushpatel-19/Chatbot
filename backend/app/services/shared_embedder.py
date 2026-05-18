"""
shared_embedder.py — compatibility shim
========================================

"""

from app.services.embeddings import get_embedder  # noqa: F401  (re-export)


def configure(model_name: str) -> None:  # noqa: ARG001
    """
    No-op shim.  Model name is now read from settings.EMBEDDING_MODEL.
    This function is kept only to avoid ImportError at sites that called
    configure() before the singleton was loaded.
    """


__all__ = ["get_embedder", "configure"]