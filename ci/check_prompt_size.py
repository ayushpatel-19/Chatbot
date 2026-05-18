"""
check_prompt_size.py — CI Enforcement: _PHASE1_SYSTEM Token Budget
===================================================================

Step 5 of the prompt-optimisation plan.

Fails any PR / CI run if:
  1. _PHASE1_SYSTEM has grown (token count increased vs baseline), OR
  2. _PHASE1_SYSTEM contains a new example block (examples belong in
     example_store, not the system prompt).

Usage:
  # Run standalone (update baseline):
      python ci/check_prompt_size.py --update-baseline

  # Run in CI (fails on violation):
      python ci/check_prompt_size.py

  # Show current token count without enforcing:
      python ci/check_prompt_size.py --report

TOKEN COUNTING
--------------
Uses tiktoken (cl100k_base, the GPT-4/Gemini approximation) when available.
Falls back to whitespace word count * 1.3 -- close enough for enforcement.

BASELINE FILE
-------------
ci/prompt_baseline.json -- committed to the repo, updated manually with
--update-baseline after a deliberate, reviewed prompt shrink.
The CI job reads it and fails if the current token count exceeds the baseline.

EXAMPLE DETECTION
-----------------
Looks for the pattern:
  REPRESENTATIVE EXAMPLES:
  or
  "<query string>" -> <response_type>
If found inside _PHASE1_SYSTEM, the check fails with a message telling
the developer to add the example to example_store.py instead.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

# Paths
REPO_ROOT     = Path(__file__).resolve().parents[1]
BASELINE_FILE = Path(__file__).parent / "prompt_baseline.json"
IGW_FILE      = REPO_ROOT / "backend" / "app" / "services" / "intelligent_query_gateway.py"


# Token counter
def count_tokens(text: str) -> int:
    try:
        import tiktoken
        enc = tiktoken.get_encoding("cl100k_base")
        return len(enc.encode(text))
    except ImportError:
        # Fallback: word count * 1.3 (rough approximation)
        return int(len(text.split()) * 1.3)


# Extract _PHASE1_SYSTEM from source
def extract_phase1_system(igw_path: Path) -> str:
    """
    Extract the value of the _PHASE1_SYSTEM triple-quoted string from the IGW.
    Returns empty string if not found.
    """
    source = igw_path.read_text(encoding="utf-8")
    m = re.search(
        r'_PHASE1_SYSTEM\s*=\s*"""(.*?)"""',
        source,
        re.DOTALL,
    )
    return m.group(1) if m else ""


# Example-in-system-prompt detector
_EXAMPLE_SIGNALS = [
    re.compile(r'REPRESENTATIVE EXAMPLES:', re.IGNORECASE),
    # pattern: "some query" -> response_type (the standard example format)
    re.compile(r'"[^"]{10,80}"\s*->\s*(data_only|data_then_reason|reason_only|impossible|clarify)'),
]


def has_example_block(system_prompt: str) -> bool:
    return any(pat.search(system_prompt) for pat in _EXAMPLE_SIGNALS)


# Baseline I/O
def load_baseline() -> dict:
    if BASELINE_FILE.exists():
        return json.loads(BASELINE_FILE.read_text(encoding="utf-8"))
    return {}


def save_baseline(data: dict) -> None:
    BASELINE_FILE.parent.mkdir(parents=True, exist_ok=True)
    BASELINE_FILE.write_text(json.dumps(data, indent=2), encoding="utf-8")
    print("[ci] Baseline updated -> " + str(BASELINE_FILE))


# Commands
def cmd_report() -> None:
    system_prompt = extract_phase1_system(IGW_FILE)
    n_tokens      = count_tokens(system_prompt)
    n_chars       = len(system_prompt)
    has_ex        = has_example_block(system_prompt)

    baseline = load_baseline()
    baseline_tokens = baseline.get("tokens", "N/A")

    print("[ci] _PHASE1_SYSTEM report")
    print(f"  characters : {n_chars:,}")
    print(f"  tokens     : {n_tokens:,}")
    print(f"  baseline   : {baseline_tokens}")
    print(f"  has_examples_in_prompt: {has_ex}")
    if has_ex:
        print("  WARNING: Examples detected inside _PHASE1_SYSTEM -- move to example_store.py")


def cmd_check() -> int:
    """
    Check current prompt against baseline.
    Returns 0 (ok) or 1 (violation).
    """
    system_prompt = extract_phase1_system(IGW_FILE)
    if not system_prompt:
        print("[ci] ERROR: Could not extract _PHASE1_SYSTEM from", IGW_FILE)
        return 1

    n_tokens = count_tokens(system_prompt)
    baseline = load_baseline()

    violations = []

    # Check 1: token budget
    if "tokens" in baseline:
        limit = baseline["tokens"]
        if n_tokens > limit:
            violations.append(
                f"_PHASE1_SYSTEM has grown: {n_tokens} tokens > baseline {limit} tokens "
                f"(+{n_tokens - limit}).\n"
                f"  If this is intentional (e.g. adding a critical rule with a test), "
                f"run: python ci/check_prompt_size.py --update-baseline"
            )
    else:
        print("[ci] No baseline found -- run --update-baseline to set one")
        print(f"[ci] Current token count: {n_tokens}")

    # Check 2: examples in system prompt.
    # Suppressed when baseline.has_examples=true (transitional period, Steps 2-3
    # haven't removed them yet).  Fails when baseline.has_examples=false (after
    # removal) and someone accidentally adds examples back.
    baseline_has_examples = baseline.get("has_examples", False)
    current_has_examples  = has_example_block(system_prompt)
    if current_has_examples and not baseline_has_examples:
        violations.append(
            "Examples re-introduced into _PHASE1_SYSTEM after they were removed.\n"
            "  Add new examples to backend/app/services/example_store.py (SEED_EXAMPLES)\n"
            "  or let thumbs-up feedback promote them automatically.\n"
            "  Never add examples directly to _PHASE1_SYSTEM."
        )
    elif current_has_examples and baseline_has_examples:
        print("[ci] NOTE: examples still in _PHASE1_SYSTEM (baseline allows this -- "
              "remove them in Steps 2-3 then run --update-baseline)")

    if violations:
        print("\n[ci] PROMPT ENFORCEMENT FAILED\n")
        for v in violations:
            print("VIOLATION: " + v + "\n")
        return 1

    print(f"[ci] Prompt OK -- {n_tokens} tokens (baseline: {baseline.get('tokens', 'N/A')})")
    return 0


def cmd_update_baseline() -> None:
    system_prompt = extract_phase1_system(IGW_FILE)
    n_tokens      = count_tokens(system_prompt)
    has_ex        = has_example_block(system_prompt)

    data = {
        "tokens":           n_tokens,
        "chars":            len(system_prompt),
        "has_examples":     has_ex,
        "updated_manually": True,
        "note": (
            "This baseline is updated manually after a deliberate, reviewed prompt shrink. "
            "The CI job reads this file and fails if _PHASE1_SYSTEM exceeds this token count."
        ),
    }
    save_baseline(data)
    print(f"[ci] Baseline set to {n_tokens} tokens ({len(system_prompt):,} chars)")
    if has_ex:
        print("[ci] WARNING: examples are still in the system prompt. "
              "Consider moving them to example_store.py and re-running --update-baseline.")


# CLI
def main():
    parser = argparse.ArgumentParser(
        description="CI enforcement: _PHASE1_SYSTEM token budget and example hygiene"
    )
    parser.add_argument("--report",          action="store_true",
                        help="Print current stats without enforcing")
    parser.add_argument("--update-baseline", action="store_true",
                        help="Update baseline to current token count (after reviewed shrink)")
    args = parser.parse_args()

    if args.report:
        cmd_report()
    elif args.update_baseline:
        cmd_update_baseline()
    else:
        sys.exit(cmd_check())


if __name__ == "__main__":
    main()
