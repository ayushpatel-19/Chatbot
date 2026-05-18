"""
entity_lookup_detector.py
not required in the current system
"""

import re
import json
import logging
from typing import Optional, List, Dict, Tuple
from dataclasses import dataclass

logger = logging.getLogger(__name__)


# ══════════════════════════════════════════════════════════════════════════════
#  ENTITY SIGNAL — what the detector returns to describe its finding
# ══════════════════════════════════════════════════════════════════════════════

@dataclass
class EntitySignal:
    """
    What the heuristic layer found in the query.
    Used by the routing layer to decide what to do.
    """
    entity_type: str           # "id" | "name" | "org" | "location" | "unknown"
    entity_value: str          # The extracted entity ("TX000001", "John Smith")
    confidence: float          # 0.0 – 1.0
    detection_method: str      # "value_match" | "pattern" | "llm" | "heuristic"
    matched_source: str = ""   # Dataset where value was found (if any)
    matched_column: str = ""   # Column where value was found (if any)


# ══════════════════════════════════════════════════════════════════════════════
#  LAYER 1 — FAST HEURISTIC DETECTION
#  Runs on every query. No LLM calls. Results in < 2ms.
# ══════════════════════════════════════════════════════════════════════════════

# ID-like pattern: alphanumeric codes, UUIDs, numeric references
# Deliberately broad — validated against actual data below
_ID_PATTERN = re.compile(
    r'(?<!\w)([A-Za-z]{1,5}\d{3,}|'                          # TXN0001, PKR47499
    r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}|'         # full UUID
    r'[A-Za-z]{2,10}[_\-~.][A-Za-z0-9]{2,}'                  # compound: row-w6w5_qipx~3qa6
    r'(?:[_\-~.][A-Za-z0-9]+)*|'                              #   ...continued segments
    r'\d{6,}|'                                                  # plain 6+ digit number
    r'[0-9a-f]{8,})(?!\w)',                                    # partial hex
    re.IGNORECASE
)
_ANALYTIC_SIGNALS = re.compile(
    r'\b(total|sum|average|avg|trend|compare|compared|comparison|analysis|analyze|predict|'
    r'forecast|cluster|segment|distribution|percentage|percent|ratio|'
    r'correlation|regression|anomaly|outlier|risk|score|rank|top|bottom|'
    r'monthly|weekly|daily|yearly|over time|how many|how much|count of|'
    r'breakdown|group by|split by|versus|vs\.|vs\b|'
    r'pattern|patterns|suspicious|risky|biggest|largest|smallest|highest|lowest|'
    r'overall|combined|demographic|demographics|per\b|across|'
    r'male\s+v/?s\.?\s+female|men\s+v/?s\.?\s+women|gender\s+v/?s|'
    r'compared\s+with|spending\s+pattern|transaction\s+pattern|'
    r'age\s+group|history\s+per)\b',
    re.IGNORECASE
)

# Proper name pattern: Title Case word(s), 1–4 tokens, no digits
_NAME_PATTERN = re.compile(
    r'\b([A-Z][a-z]{1,}(?:\s+[A-Z][a-z]{1,}){0,3})\b'
)

# Org/institution indicators — these are *structural* signals, not domain rules
# We detect these from the query syntax, not from a known org list
_ORG_INDICATORS = re.compile(
    r'\b(bank|credit union|corporation|corp|ltd|llc|inc|institution|'
    r'university|hospital|clinic|agency|bureau|department|dept|'
    r'foundation|group|associates|partners|firm|company|co\.)\b',
    re.IGNORECASE
)

# Analytic intent signals — queries with these are almost never entity lookups
_ANALYTIC_SIGNALS = re.compile(
    r'\b(total|sum|average|avg|trend|compare|analysis|analyze|predict|'
    r'forecast|cluster|segment|distribution|percentage|percent|ratio|'
    r'correlation|regression|anomaly|outlier|risk|score|rank|top|bottom|'
    r'monthly|weekly|daily|yearly|over time|how many|how much|count of|'
    r'breakdown|group by|split by|versus|vs\.)\b',
    re.IGNORECASE
)

# Short lookup verbs — nearly always precede entity queries
_LOOKUP_VERBS = re.compile(
    r'^(who is|who\'?s|show|tell me about|details of|details for|details about|'
    r'give\s+(?:me\s+)?details\s+(?:of|about|for)|'
    r'give\s+(?:me\s+)?info\s+(?:about|on)|'
    r'profile of|profile for|information about|info about|info on|'
    r'what is|what\'?s|find|get|lookup|look up|search for|fetch|'
    r'give me|display|retrieve)',
    re.IGNORECASE
)



def _extract_candidates(query: str) -> Dict[str, List[str]]:
    """
    Extract all candidate entity values from the query.
    Returns dict: {"ids": [...], "names": [...], "org_phrases": [...]}
    """
    ids = _ID_PATTERN.findall(query)
    names_raw = _NAME_PATTERN.findall(query)

    # Filter names: remove single-word stop words, keep 2+ token names or single
    # names that aren't common English words
    _common_words = {
        "show", "tell", "give", "find", "get", "who", "what", "how",
        "this", "that", "the", "for", "from", "about", "details",
        "profile", "information", "record", "customer", "transaction",
        "account", "branch", "bank", "city", "store",
    }
    names = [
        n for n in names_raw
        if n.lower() not in _common_words and len(n) > 2
    ]

    # Detect org phrases: Title Case multi-word with org indicator
    org_phrases = []
    org_match = _ORG_INDICATORS.search(query)
    if org_match:
        # Extract 3-7 words around the org indicator as the org name
        words = query.split()
        idx = next(
            (i for i, w in enumerate(words)
             if _ORG_INDICATORS.search(w)), None
        )
        if idx is not None:
            start = max(0, idx - 3)
            end = min(len(words), idx + 3)
            org_phrases.append(" ".join(words[start:end]).strip())

    return {"ids": ids, "names": names, "org_phrases": org_phrases}


def _value_scan(
    candidates: Dict[str, List[str]],
    sources: List[Dict],
    max_rows_to_scan: int = 50_000,
) -> Optional[Tuple[str, str, str, str]]:
    """
    Ground-truth check: scan actual dataset columns for exact or near-exact
    matches of extracted candidates. This is the most reliable signal —
    if the value actually exists in the data, it's almost certainly a lookup.

    Returns: (entity_value, entity_type, source_name, column_name) or None
    """
    all_candidates = (
        [(v, "id") for v in candidates["ids"]] +
        [(v, "name") for v in candidates["names"]] +
        [(v, "org") for v in candidates["org_phrases"]]
    )

    for value, etype in all_candidates:
        val_lower = value.lower().strip()
        if len(val_lower) < 2:
            continue

        for src in sources:
            df = src["dataframe"]
            # Limit scan for performance
            scan_df = df.head(max_rows_to_scan)

            for col in scan_df.columns:
                try:
                    col_vals = scan_df[col].astype(str).str.strip().str.lower()

                    # Exact match — highest confidence
                    if (col_vals == val_lower).any():
                        return (value, etype, src["name"], col)

                    # Contains match — medium confidence (only for IDs/orgs)
                    if etype in ("id", "org") and len(val_lower) >= 4:
                        if col_vals.str.contains(re.escape(val_lower), na=False).any():
                            return (value, etype, src["name"], col)

                except Exception:
                    continue

    return None


def heuristic_detect(
    query: str,
    sources: List[Dict],
) -> Tuple[Optional[EntitySignal], float]:
    """
    Layer 1: Pure heuristic entity detection.
    Returns (EntitySignal or None, confidence 0.0–1.0).

    Confidence guide:
      > 0.85 → almost certainly entity lookup, skip LLM
      0.5–0.85 → uncertain, call LLM classifier
      < 0.5 → almost certainly not entity lookup
    """
    query_stripped = query.strip()
    tokens = query_stripped.split()

    # ── Signal 1: Analytic markers → NOT a lookup ────────────────────────────
    if _ANALYTIC_SIGNALS.search(query_stripped):
        return None, 0.1

    # ── Signal 2: Very long query → likely analytic ──────────────────────────
    if len(tokens) > 15:
        return None, 0.2

    # ── Signal 3: Extract candidates from query ──────────────────────────────
    candidates = _extract_candidates(query_stripped)
    has_id = bool(candidates["ids"])
    has_name = bool(candidates["names"])
    has_org = bool(candidates["org_phrases"])

    # ── Signal 3b: Lowercase name after lookup verb ───────────────────────
    # "give details about alexander" → "alexander" is lowercase, _NAME_PATTERN misses it.
    # But if a lookup verb starts the query, the remainder is likely a name.
    if not has_name and not has_id and not has_org:
        verb_match = _LOOKUP_VERBS.match(query_stripped)
        if verb_match:
            remainder = query_stripped[verb_match.end():].strip().strip("?.!,;:'\"")
            if remainder and len(remainder) >= 2 and not _ANALYTIC_SIGNALS.search(remainder):
                # Treat the remainder as a potential name
                candidates["names"] = [remainder.title()]
                has_name = True

    if not (has_id or has_name or has_org):
        return None, 0.2

    # ── Signal 4: Data-grounded confirmation (value actually in data) ────────
    scan_result = _value_scan(candidates, sources)
    if scan_result:
        value, etype, src_name, col_name = scan_result
        logger.info(
            f"Entity confirmed in data: {value!r} ({etype}) in "
            f"{src_name}.{col_name}"
        )
        return EntitySignal(
            entity_type=etype,
            entity_value=value,
            confidence=0.97,
            detection_method="value_match",
            matched_source=src_name,
            matched_column=col_name,
        ), 0.97

    # ── Signal 5: Pattern confidence without data confirmation ───────────────
    confidence = 0.0

    if has_id:
        # IDs without data confirmation — medium confidence
        # Short query + ID pattern = likely lookup
        if len(tokens) <= 6:
            confidence = max(confidence, 0.75)
        else:
            confidence = max(confidence, 0.55)

    if has_name:
        # Name + lookup verb = high confidence
        if _LOOKUP_VERBS.match(query_stripped):
            confidence = max(confidence, 0.80)
        else:
            confidence = max(confidence, 0.50)

    if has_org:
        if _LOOKUP_VERBS.match(query_stripped):
            confidence = max(confidence, 0.82)
        else:
            confidence = max(confidence, 0.55)

    if confidence < 0.3:
        return None, confidence

    # Best candidate
    if has_id:
        best_val = candidates["ids"][0]
        etype = "id"
    elif has_name:
        best_val = max(candidates["names"], key=len)  # Prefer longer names
        etype = "name"
    else:
        best_val = candidates["org_phrases"][0]
        etype = "org"

    return EntitySignal(
        entity_type=etype,
        entity_value=best_val,
        confidence=confidence,
        detection_method="pattern",
    ), confidence


# ══════════════════════════════════════════════════════════════════════════════
#  LAYER 2 — LLM INTENT CLASSIFIER
#  Only called when heuristic confidence is 0.4–0.75 (uncertain zone)
# ══════════════════════════════════════════════════════════════════════════════

_LLM_CLASSIFIER_SYSTEM = """You are a query intent classifier for a data analytics chatbot.
Classify each user query into exactly ONE of these intents:

  entity_lookup   → User wants details about a specific person, ID, organization,
                    or named entity (e.g. "Who is John?", "TX000001 details",
                    "What is ACMG Federal Credit Union?", "Show record AC00128")

  analytic        → User wants aggregation, trends, comparisons, scoring, or
                    any computation across multiple records
                    (e.g. "Total spending last month", "Risk score analysis",
                    "Top 10 customers by balance", "Monthly transaction trend")

  unknown         → Cannot determine with confidence

Return ONLY valid JSON, no markdown:
{
  "intent": "entity_lookup" | "analytic" | "unknown",
  "entity_type": "person" | "id" | "organization" | "location" | "none",
  "entity_value": "the extracted entity name or ID, or empty string",
  "confidence": 0.0 to 1.0,
  "reasoning": "one sentence"
}"""


async def llm_classify_intent(
    query: str,
    schema_summary: str,
    llm_service,
) -> Optional[EntitySignal]:
    """
    Layer 2: LLM-based intent classification.
    Returns EntitySignal if entity_lookup detected, else None.
    Called only when heuristic confidence is in the uncertain range (0.4–0.75).
    """
    prompt = (
        f"Available data schema (brief):\n{schema_summary[:600]}\n\n"
        f"User query: {query!r}\n\n"
        "Classify intent and return JSON."
    )

    try:
        response = await llm_service.generate(
            prompt,
            system_prompt=_LLM_CLASSIFIER_SYSTEM,
            max_tokens=200,
            timeout=120,
        )
        cleaned = re.sub(r"```\w*", "", response).strip().strip("`").strip()
        m = re.search(r"\{.*\}", cleaned, re.DOTALL)
        if not m:
            return None
        data = json.loads(m.group(0))

        if data.get("intent") != "entity_lookup":
            return None
        if data.get("confidence", 0) < 0.65:
            return None

        return EntitySignal(
            entity_type=data.get("entity_type", "unknown"),
            entity_value=data.get("entity_value", ""),
            confidence=float(data.get("confidence", 0.7)),
            detection_method="llm",
        )
    except Exception as e:
        logger.warning(f"LLM intent classifier failed: {e}")
        return None


# ══════════════════════════════════════════════════════════════════════════════
#  RETRIEVAL EXECUTOR
#  Given an EntitySignal, calls the appropriate query_service method
# ══════════════════════════════════════════════════════════════════════════════

def _build_schema_summary(sources: List[Dict]) -> str:
    """Compact schema for LLM classifier prompt."""
    lines = []
    for src in sources[:3]:  # Max 3 datasets for brevity
        df = src["dataframe"]
        col_sample = ", ".join(df.columns[:8])
        lines.append(f"  {src['name']}: {col_sample}")
    return "\n".join(lines)


def _extract_field_hint_from_query(query: str, entity_value: str) -> Optional[str]:
    """
    Extract the specific field the user is asking about.
    e.g. "give me the salary of JOHN"  → "salary"
         "what is the balance of John" → "balance"
         "JOHN's occupation"           → "occupation"
         "salary of JOHN"              → "salary"
    Returns None if user wants full record.
    """
    _FULL_RECORD_WORDS = {
        "details", "detail", "info", "information", "profile", "record", "data",
        "everything", "all", "full", "summary", "overview", "report", "complete",
        "about", "brief", "snapshot", "view",
    }
    _STOP = {"what", "is", "the", "of", "for", "a", "an", "show", "me", "get",
             "find", "give", "please", "tell", "fetch", "display", "client",
             "customer", "employee", "person", "user", "member"}

    ql = query.lower().strip()
    ev_lower = entity_value.lower().strip()

    # Pattern 1: "what is/give me the FIELD of NAME"
    m = re.search(
        r'(?:what\s+is|what\'?s|give\s+me|show|get|find|tell\s+me|fetch)\s+'
        r'(?:the\s+)?(.+?)\s+(?:of|for)\s+',
        ql
    )
    if m:
        candidate = m.group(1).strip()
        if candidate not in _FULL_RECORD_WORDS and candidate not in _STOP and len(candidate) > 1:
            return candidate

    # Pattern 2: "NAME's FIELD"
    m = re.search(
        re.escape(ev_lower) + r"'?s?\s+([a-z][a-z_ ]{1,30}?)(?:\?|$|\s*$)",
        ql
    )
    if m:
        candidate = m.group(1).strip().rstrip("?").strip()
        if candidate not in _FULL_RECORD_WORDS and candidate not in _STOP and len(candidate) > 1:
            return candidate

    # Pattern 3: "FIELD of NAME" (field comes before entity)
    m = re.search(
        r'\b([a-z][a-z_ ]{1,25}?)\s+(?:of|for)\s+(?:client\s+|customer\s+|employee\s+)?'
        + re.escape(ev_lower),
        ql
    )
    if m:
        candidate = m.group(1).strip()
        if candidate not in _FULL_RECORD_WORDS and candidate not in _STOP and len(candidate) > 1:
            return candidate

    return None


async def execute_entity_lookup(
    signal: EntitySignal,
    sources: List[Dict],
    query_service_instance,
    original_query: str,
) -> Optional[Dict]:
    """
    Given a confirmed EntitySignal, retrieve the entity using the appropriate
    query_service method. Returns None if retrieval yields no useful result
    (caller should escalate to planner).

    Routing:
      entity_type == "id"   → query_service._id_search()
      entity_type == "name" → query_service._name_search()
      entity_type == "org"  → query_service._name_search() (org name as name)
      entity_type == "location" → query_service._name_search()
    """
    value = signal.entity_value.strip()
    if not value:
        return None

    # Extract the specific field requested (e.g. "salary", "balance")
    # so _name_search returns ONLY that field instead of full record
    field_hint = _extract_field_hint_from_query(original_query, value)
    if field_hint:
        logger.info(f"Entity lookup: field_hint extracted → {field_hint!r}")

    try:
        if signal.entity_type == "id":
            logger.info(f"Entity lookup: ID search for {value!r}")
            result = query_service_instance._id_search(sources, value)
            # For ID search, apply field_hint post-retrieval
            if field_hint and result and result.get("type") == "single_record":
                record = result.get("record", {})
                best_field = None
                if hasattr(query_service_instance, "_best_field_lexical"):
                    best_field = query_service_instance._best_field_lexical(field_hint, record)
                if not best_field and hasattr(query_service_instance, "_best_field"):
                    best_field = query_service_instance._best_field(field_hint, record)
                if best_field and best_field in record:
                    val_str = str(record[best_field]) if record[best_field] is not None else "N/A"
                    result = {
                        "type": "field_answer",
                        "field": best_field,
                        "value": val_str,
                        "response": f"**{best_field}**: {val_str}",
                        "confidence": 0.97,
                    }
        else:
            # name / org / location — pass field_hint so only requested field is returned
            logger.info(f"Entity lookup: name/org search for {value!r}")
            result = query_service_instance._name_search(sources, value, field_hint=field_hint)

        if not result:
            return None

        result_type = result.get("type", "")

        # Escalate if not found
        if result_type == "not_found":
            logger.info(f"Entity not found for {value!r} — escalating to planner")
            return None

        # Enhance result with entity lookup metadata
        result["_entity_lookup"] = True
        result["_entity_type"] = signal.entity_type
        result["_entity_value"] = value
        result["_detection_method"] = signal.detection_method
        result["confidence"] = max(
            result.get("confidence", 0.9),
            signal.confidence * 0.95,
        )

        return result

    except Exception as e:
        logger.error(f"Entity lookup execution failed: {e}", exc_info=True)
        return None


# ══════════════════════════════════════════════════════════════════════════════
#  MAIN DETECTOR — called by IntelligentQueryGateway
# ══════════════════════════════════════════════════════════════════════════════

class EntityLookupDetector:
    """
    Two-layer entity lookup detector.

    Usage (inside IntelligentQueryGateway.process()):

        detector = EntityLookupDetector(llm_service)
        result = await detector.detect_and_execute(
            query, sources, query_service_instance
        )
        if result is not None:
            return _wrap(result, result.get("confidence", 0.95), elapsed)
        # else: continue to planner
    """

    # Confidence thresholds for routing decisions
    SKIP_LLM_THRESHOLD = 0.85    # Above this → skip LLM, go straight to retrieval
    ESCALATE_THRESHOLD = 0.40    # Below this → skip lookup, go straight to planner
    # Between 0.40 and 0.85 → call LLM classifier to decide

    def __init__(self, llm_service=None):
        self.llm = llm_service

    async def detect_and_execute(
        self,
        query: str,
        sources: List[Dict],
        query_service_instance,
    ) -> Optional[Dict]:
        """
        Master method. Returns:
          - Dict result if entity was detected and retrieved → gateway returns this
          - None if not an entity query or retrieval failed → gateway continues to planner
        """
        # ── Layer 1: Fast heuristic ───────────────────────────────────────────
        signal, confidence = heuristic_detect(query, sources)

        if confidence < self.ESCALATE_THRESHOLD:
            # Clearly not an entity lookup
            return None

        if confidence < self.SKIP_LLM_THRESHOLD:
            # Uncertain zone — call LLM classifier
            if self.llm is not None:
                schema_summary = _build_schema_summary(sources)
                llm_signal = await llm_classify_intent(query, schema_summary, self.llm)
                if llm_signal is None:
                    logger.info(f"LLM classified as non-entity: {query[:60]!r}")
                    return None
                # LLM confirmed entity lookup — use LLM signal (more accurate entity_value)
                signal = llm_signal
                logger.info(
                    f"LLM confirmed entity lookup: {signal.entity_type}/{signal.entity_value!r}"
                )
            else:
                # No LLM available — treat uncertain as non-entity to avoid wrong routing
                if confidence < 0.65:
                    return None

        # ── Retrieval ──────────────────────────────────────────────────────────
        if signal is None:
            return None

        result = await execute_entity_lookup(
            signal, sources, query_service_instance, query
        )

        return result  # None → gateway escalates to planner

    async def is_entity_query(self, query: str, sources: List[Dict]) -> bool:
        """Quick boolean check — used for logging/analytics only."""
        _, confidence = heuristic_detect(query, sources)
        return confidence >= self.SKIP_LLM_THRESHOLD
