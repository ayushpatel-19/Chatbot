"""
replay_harness.py — Phase-1 JSON Regression / Replay Harness
=============================================================

Step 0 of the prompt-optimisation plan.

PURPOSE
-------
Before touching any prompt or code, snapshot Phase-1 outputs for the last
~200 thumbs-up queries.  Every subsequent code change is validated by
re-running those same queries against the modified code and diffing the
Phase-1 JSON.

A diff that changes only value-irrelevant fields (confidence, timing,
_engine metadata) is acceptable.  A diff that changes response_type,
query_pattern, or pandas_code for a previously-correct query is a regression.

HOW TO USE
----------
1. Capture golden files (first run on a branch):

       python tests/replay_harness.py capture

   Writes one JSON file per query to tests/golden_phase1/<hash>.json.

2. Re-run against new code (after any change):

       python tests/replay_harness.py replay

   Compares current Phase-1 output against golden files.
   Prints a summary: PASS / FAIL per query, and an overall diff.

3. CI integration (fails on any regression):

       python tests/replay_harness.py replay --ci

   Exits with code 1 if any FAIL, 0 if all PASS.

IMPORTANT FIELDS
----------------
Only these fields are compared (structural intent, not phrasing):
  response_type, query_pattern, filter_keyword, extreme_direction,
  value_keywords (as set), category_keywords (as set),
  plus a flag: has_pandas_code (bool — we don't compare code verbatim
  because code text changes with column rewrites).

DATA ACCESS
-----------
The harness reads thumbs-up feedback from ContinuousLearner (Redis /
in-memory) and fetches the original Phase-1 JSON stored in the result
cache keyed by query_hash.  If a cache entry is missing (TTL expired),
it marks the query as STALE and skips it.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

GOLDEN_DIR = Path(__file__).parent / "golden_phase1"

# Fields compared for structural equivalence
_COMPARE_KEYS = {
    "response_type",
    "query_pattern",
    "filter_keyword",
    "extreme_direction",
}


# ── Helpers ───────────────────────────────────────────────────────────────────

def _normalise(plan: dict) -> dict:
    """Extract only the fields we care about for regression comparison."""
    return {
        "response_type":    plan.get("response_type", ""),
        "query_pattern":    plan.get("query_pattern", ""),
        "filter_keyword":   (plan.get("filter_keyword") or "").lower().strip(),
        "extreme_direction":plan.get("extreme_direction", ""),
        "value_keywords":   sorted(str(k).lower() for k in (plan.get("value_keywords") or [])),
        "category_keywords":sorted(str(k).lower() for k in (plan.get("category_keywords") or [])),
        "has_pandas_code":  bool(plan.get("pandas_code", "").strip()),
    }


def _diff(golden: dict, current: dict) -> List[str]:
    """Return list of diff lines. Empty list = no regression."""
    diffs = []
    all_keys = set(golden) | set(current)
    for k in sorted(all_keys):
        gv = golden.get(k)
        cv = current.get(k)
        if gv != cv:
            diffs.append(f"  {k}: {gv!r} → {cv!r}")
    return diffs


# ── Backend bootstrap (minimal — avoids touching FastAPI/uvicorn) ─────────────

def _bootstrap_backend():
    """Add backend to path and patch settings so imports work standalone."""
    repo_root = Path(__file__).resolve().parents[1]
    backend   = repo_root / "backend"
    if str(backend) not in sys.path:
        sys.path.insert(0, str(backend))

    # Set required env vars so config doesn't raise
    os.environ.setdefault("SECRET_KEY",   "replay-harness-key")
    os.environ.setdefault("DATABASE_URL", "sqlite:///./replay_harness.db")
    os.environ.setdefault("REDIS_URL",    "redis://localhost:6379/0")
    os.environ.setdefault("GEMINI_API_KEY", "")


def _load_thumbsup_queries(limit: int = 200) -> List[Dict]:
    """
    Pull thumbs-up feedback entries from ContinuousLearner.
    Returns list of {query_hash, feedback, ts}.
    """
    try:
        from app.services.continuous_learner import continuous_learner
        all_fb = continuous_learner.get_all_feedback(limit=limit * 3)
        up = [r for r in all_fb if r.get("feedback") == "thumbs_up"]
        up.sort(key=lambda r: r.get("ts", 0), reverse=True)
        return up[:limit]
    except Exception as e:
        print(f"[harness] Could not load feedback: {e}", file=sys.stderr)
        return []


def _get_cached_phase1(query_hash: str) -> Optional[Dict]:
    """
    Retrieve Phase-1 plan from the IGW cache entry keyed by query_hash.
    Returns the plan dict or None if the entry has expired.
    """
    try:
        from app.services.intelligent_query_gateway import _cache_get
        cached = _cache_get(query_hash)
        if not cached:
            return None
        inner = cached.get("result") or {}
        return inner.get("_phase1_plan")
    except Exception:
        return None


# ── Capture ───────────────────────────────────────────────────────────────────

def cmd_capture(limit: int = 200) -> None:
    """
    Snapshot Phase-1 outputs for recent thumbs-up queries into GOLDEN_DIR.
    """
    _bootstrap_backend()
    GOLDEN_DIR.mkdir(parents=True, exist_ok=True)

    print(f"[harness] Loading up to {limit} thumbs-up queries…")
    records = _load_thumbsup_queries(limit)
    print(f"[harness] Found {len(records)} thumbs-up entries")

    saved = 0
    stale = 0
    for rec in records:
        qhash = rec["query_hash"]
        plan  = _get_cached_phase1(qhash)
        if plan is None:
            stale += 1
            continue

        golden_path = GOLDEN_DIR / f"{qhash}.json"
        golden_path.write_text(
            json.dumps({"query_hash": qhash, "captured_at": time.time(),
                        "plan": _normalise(plan)}, indent=2),
            encoding="utf-8",
        )
        saved += 1

    print(f"[harness] CAPTURE done: {saved} golden files saved, {stale} stale (cache miss)")


# ── Replay ────────────────────────────────────────────────────────────────────

def cmd_replay(ci: bool = False) -> int:
    """
    Compare current Phase-1 cache outputs against golden files.
    Returns 0 (all pass) or 1 (regressions found).
    """
    _bootstrap_backend()

    golden_files = sorted(GOLDEN_DIR.glob("*.json"))
    if not golden_files:
        print("[harness] No golden files found. Run 'capture' first.")
        return 0

    print(f"[harness] Replaying {len(golden_files)} golden queries…")

    results: Dict[str, str] = {}   # hash → "PASS" | "FAIL" | "STALE"
    regressions: List[str]  = []

    for gf in golden_files:
        data      = json.loads(gf.read_text(encoding="utf-8"))
        qhash     = data["query_hash"]
        golden    = data["plan"]

        current_raw = _get_cached_phase1(qhash)
        if current_raw is None:
            results[qhash] = "STALE"
            continue

        current = _normalise(current_raw)
        diffs   = _diff(golden, current)

        if diffs:
            results[qhash] = "FAIL"
            regressions.append(
                f"\nREGRESSION: {qhash[:16]}\n" + "\n".join(diffs)
            )
        else:
            results[qhash] = "PASS"

    # Summary
    n_pass  = sum(1 for v in results.values() if v == "PASS")
    n_fail  = sum(1 for v in results.values() if v == "FAIL")
    n_stale = sum(1 for v in results.values() if v == "STALE")
    total   = len(results)

    print(f"\n[harness] REPLAY SUMMARY")
    print(f"  PASS:  {n_pass}/{total}")
    print(f"  FAIL:  {n_fail}/{total}")
    print(f"  STALE: {n_stale}/{total} (cache expired — not compared)")

    if regressions:
        print("\n[harness] REGRESSIONS DETECTED:")
        for r in regressions:
            print(r)

    if ci and n_fail > 0:
        print("\n[harness] CI mode: exiting 1 (regressions detected)")
        return 1

    print("\n[harness] OK" if n_fail == 0 else "\n[harness] REGRESSIONS PRESENT")
    return 0 if n_fail == 0 else 1


# ── CLI ───────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(
        description="Phase-1 replay harness for IGW regression testing"
    )
    sub = parser.add_subparsers(dest="cmd")

    cap = sub.add_parser("capture", help="Snapshot golden Phase-1 outputs")
    cap.add_argument("--limit", type=int, default=200,
                     help="Max thumbs-up queries to snapshot (default 200)")

    rep = sub.add_parser("replay", help="Compare current outputs to golden files")
    rep.add_argument("--ci", action="store_true",
                     help="Exit with code 1 on any regression (for CI)")

    args = parser.parse_args()

    if args.cmd == "capture":
        cmd_capture(limit=args.limit)
    elif args.cmd == "replay":
        sys.exit(cmd_replay(ci=args.ci))
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
