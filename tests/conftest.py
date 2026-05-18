# tests/conftest.py
#
# WHY THIS FILE EXISTS:
# pytest is run from universal_ai/backend/ but the `app` package lives
# inside that directory. Without adding it to sys.path, every
# `from app.xxx import yyy` fails with ModuleNotFoundError.
#
# This file is auto-loaded by pytest before any test runs.
# It inserts the backend/ directory at the front of sys.path so that
# `import app` resolves to backend/app/ correctly.

import sys
import os

# ── Path resolution ────────────────────────────────────────────────────────────
#
# Two environments to support:
#
#   Local dev:  pytest run from universal_ai/ root
#               __file__ = universal_ai/tests/conftest.py
#               backend  = universal_ai/backend/   ← needs to be on sys.path
#
#   Docker:     pytest run on /tests/test_suite.py inside the tests container
#               The backend Dockerfile sets WORKDIR /app and COPYs backend/ there.
#               __file__ = /tests/conftest.py
#               ../backend = /backend  ← DOES NOT EXIST in the container
#               Correct path: /app     ← where `app/` package actually lives
#
# FIX: Try the relative ../backend path first (local dev), then fall back to
#      /app (Docker container). Add whichever one actually exists.
# ──────────────────────────────────────────────────────────────────────────────

_CANDIDATE_PATHS = [
    # Local development: tests/ sits next to backend/
    os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "backend")),
    # Docker container: backend code is copied to WORKDIR /app
    "/app",
]

for _path in _CANDIDATE_PATHS:
    if os.path.isdir(_path) and _path not in sys.path:
        sys.path.insert(0, _path)
        break  # first valid path wins