"""
nlp_query_engine.py — compatibility shim
=========================================
NLPQueryEngine has been merged into NLPEngine (nlp_engine.py v2).

What changed
------------
* All query-understanding logic lives in NLPEngine.understand().
* NLPEngine now also exposes understand_query(), lemmatize(), and
  expand_synonyms() as public methods so every existing call-site
  (filter_engine, query_orchestrator, grounded_query_router) continues
  to work without modification.
* NLPQueryEngine is re-exported here as an alias for NLPEngine so that
  ``from app.services.nlp_query_engine import NLPQueryEngine`` keeps working.

Migration guide (new code only)
--------------------------------
    # Old
    from app.services.nlp_query_engine import nlp_engine

    # New (preferred — import from the canonical module)
    from app.services.nlp_engine import nlp_engine

Both imports resolve to the same singleton object, so there is no
functional difference.  Existing imports from this module need not be
touched unless you are actively removing dead imports.
"""

from app.services.nlp_engine import (  # noqa: F401  (re-export)
    NLPEngine as NLPQueryEngine,
    NLPEngine,
    get_nlp_engine,
    nlp_engine,
)

__all__ = ["NLPQueryEngine", "NLPEngine", "get_nlp_engine", "nlp_engine"]