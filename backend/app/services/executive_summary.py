"""
executive_summary.py — LLM-powered executive summary generation
================================================================

Extracted from query_service.py (was lines ~1809-1917).

Generates a short strategic narrative ("persona / assessment / action")
for a single data record using the LLM.  Falls back gracefully if the
LLM is unavailable or returns unparseable output.

Design principles (multi-domain, non-rule-based):
  - The LLM sees the full record and available columns — it infers
    the domain (banking, HR, retail, ...) from context, not from
    hard-coded domain flags.
  - The prompt instructs comparative reasoning ("identify opportunity,
    risk, or anomaly") rather than simple summarisation.
  - The fallback path is purely structural — no domain-specific rules.
"""
import re
import json
import logging
from typing import Dict, List

logger = logging.getLogger(__name__)


def _build_executive_prompt(record: Dict, source_name: str, all_columns: List[str]) -> str:
    """Build the LLM prompt for executive summary generation."""
    clean = {
        k: str(v)
        for k, v in record.items()
        if v and str(v).strip() not in ("N/A", "", "nan", "None", "NaT")
        and k not in ("source", "record_index")
    }
    record_block = "\n".join(f"{k}: {v}" for k, v in clean.items())

    return f"""
You are a strategic business analyst.

This record belongs to a larger dataset.
Use comparative reasoning, not raw summarization.

DATASET CONTEXT:
Not available.

ENTITY RECORD:
{record_block}

AVAILABLE FIELDS:
{", ".join(all_columns[:30])}

TASK:
Identify opportunity, risk, or anomaly.
Compare to typical patterns.
Avoid repeating raw values unless needed.
Provide one actionable recommendation.

Return JSON:
persona, assessment, action.

{{
"persona": "Short strategic label (NOT generic)",
"assessment": "Insight with reasoning, not summary",
"action": "Concrete recommended action"
}}
"""


def _fallback_summary(record: Dict, source_name: str = "") -> Dict:
    """
    Rule-free structural fallback when the LLM is unavailable.
    Picks the most informative fields by priority and presents them
    without any domain-specific interpretation.
    """
    r = {
        k: str(v)
        for k, v in record.items()
        if v and str(v).strip() not in ("N/A", "", "nan", "None", "NaT")
        and k not in ("source", "record_index")
    }
    priority_keys = [
        "name", "age", "sex", "gender", "segment", "tier", "loyalty", "status",
        "balance", "credit", "loan", "savings", "salary", "department",
    ]
    key_fields: List[str] = []
    seen: set = set()

    for pk in priority_keys:
        for k, v in r.items():
            if pk in k.lower() and k not in seen:
                key_fields.append(f"{k}: {v}")
                seen.add(k)
            if len(key_fields) >= 5:
                break
        if len(key_fields) >= 5:
            break

    for k, v in r.items():
        if k not in seen and len(key_fields) < 5:
            key_fields.append(f"{k}: {v}")
            seen.add(k)

    src_label = f" ({source_name})" if source_name else ""
    return {
        "persona": "Profile",
        "assessment": (
            f"Profile{src_label}: {' | '.join(key_fields)}. "
            "Insight generation failed — retry recommended."
        ),
        "action": "Review and schedule engagement within 5 business days.",
        "generated": False,
    }


async def generate_executive_summary(
    record: Dict,
    source_name: str,
    all_columns: List[str],
) -> Dict:
    """
    Generate a strategic executive summary for a single record.

    Returns a dict with keys: persona, assessment, action, generated.
    Never raises — falls back to _fallback_summary on any error.
    """
    # Import here to avoid circular imports at module load time
    from app.services.llm_service import llm_service

    prompt = _build_executive_prompt(record, source_name, all_columns)

    try:
        resp = await llm_service.generate(prompt, max_tokens=250, timeout=90)

        if not resp or not resp.strip():
            return _fallback_summary(record, source_name)

        cleaned = resp.strip()

        # Remove markdown fences
        cleaned = re.sub(r"```.*?```", "", cleaned, flags=re.S)

        # Extract JSON safely — handle preamble text before the JSON object
        start = cleaned.find("{")
        end = cleaned.rfind("}") + 1
        if start >= 0 and end > start:
            cleaned = cleaned[start:end]

        parsed = json.loads(cleaned)

        persona = str(parsed.get("persona", "")).strip()
        if not persona:
            return _fallback_summary(record, source_name)

        return {
            "persona": persona,
            "assessment": str(parsed.get("assessment", "")).strip(),
            "action": str(parsed.get("action", "")).strip(),
            "generated": True,
        }

    except Exception as exc:
        logger.error(f"Executive summary error: {exc}")
        return _fallback_summary(record, source_name)
