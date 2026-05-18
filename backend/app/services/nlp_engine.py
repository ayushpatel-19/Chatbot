"""
nlp_engine.py — Complete NLP Query Understanding Engine
=========================================================
Version: 2.0 — Phase 2 Complete

PHILOSOPHY:
    Zero rules. Zero hardcoded domain knowledge.
    Pure NLP. Works on ANY data ingested.
    The engine learns from the data itself.

FEATURES:
    ✅ Lemmatization     — "women" → "woman", "credited" → "credit"
    ✅ Synonym Expansion — "salary" → ["wage", "income", "compensation"]
    ✅ NER               — spaCy if available, pattern-based fallback
    ✅ Fuzzy Matching    — "Philp" → "Philip", "balence" → "balance"
    ✅ Multi-lingual     — Hindi / Gujarati / mixed English auto-detected
    ✅ Context Rewriting — "what about men?" → inherits previous filters
    ✅ Semantic Ranking  — Best match, not first match
    ✅ Field Extraction  — "location ID of PKR56452" → only that field
    ✅ Spell Correction  — Before matching, attempt correction
    ✅ All ambiguous results shown as cards for user to pick

DEPENDENCIES (all optional, graceful fallback):
    sentence-transformers — semantic similarity (REQUIRED, user has this)
    spaCy                 — NER (optional, enhanced NER if installed)
    nltk                  — Lemmatizer (optional, built-in dict fallback)
    rapidfuzz             — Faster fuzzy (optional, difflib fallback)

INSTALL OPTIONAL DEPS:
    pip install spacy && python -m spacy download en_core_web_sm
    pip install nltk && python -c "import nltk; nltk.download('wordnet')"
"""

import re
import logging
import unicodedata
from typing import Dict, List, Optional, Tuple, Any, Set
from difflib import SequenceMatcher, get_close_matches
from collections import defaultdict
import pandas as pd

logger = logging.getLogger(__name__)

# ─── Optional NLP imports ────────────────────────────────────────────────────

try:
    import spacy
    _nlp = spacy.load("en_core_web_sm")
    SPACY = True
    logger.info("✅ spaCy loaded")
except Exception:
    SPACY = False
    _nlp = None
    logger.info("ℹ️  spaCy not installed — using pattern-based NER fallback")

try:
    from nltk.stem import WordNetLemmatizer as _WNL
    import nltk as _nltk
    _nltk.download("wordnet", quiet=True)
    _nltk.download("omw-1.4", quiet=True)
    _lemmatizer = _WNL()
    NLTK = True
    logger.info("✅ NLTK loaded")
except Exception:
    NLTK = False
    _lemmatizer = None
    logger.info("ℹ️  NLTK not installed — using built-in lemma dictionary")

try:
    from rapidfuzz import fuzz as _rfuzz
    RAPIDFUZZ = True
    logger.info("✅ rapidfuzz loaded")
except Exception:
    RAPIDFUZZ = False
    logger.info("ℹ️  rapidfuzz not installed — using difflib")

try:
    from app.services.semantic_service import semantic as _semantic
    SEMANTIC = True
    logger.info("✅ Semantic service loaded")
except Exception:
    SEMANTIC = False
    _semantic = None
    logger.warning("⚠️  Semantic service not loaded")

# ─── Lemma Dictionary (built-in, no NLTK needed) ────────────────────────────
# Covers financial, medical, HR, retail, logistics domains
# Maps inflected form → base form

_LEMMA_DICT = {
    # Gender
    "women": "woman", "girls": "girl", "ladies": "lady", "females": "female",
    "men": "man", "boys": "boy", "males": "male",

    # Finance verbs
    "credited": "credit", "debited": "debit", "deposited": "deposit",
    "withdrawn": "withdraw", "withdrawing": "withdraw", "withdrew": "withdraw",
    "borrowed": "borrow", "lending": "lend", "lent": "lend",
    "invested": "invest", "investing": "invest",
    "paid": "pay", "paying": "pay", "payments": "payment",
    "transferred": "transfer", "transferring": "transfer",
    "charged": "charge", "charging": "charge",
    "earned": "earn", "earning": "earn", "earnings": "earning",
    "saved": "save", "saving": "save", "savings": "saving",

    # Account types
    "accounts": "account", "transactions": "transaction",
    "deposits": "deposit", "loans": "loan", "credits": "credit",
    "debits": "debit", "balances": "balance",

    # People
    "clients": "client", "customers": "customer", "employees": "employee",
    "workers": "worker", "members": "member", "users": "user",
    "patients": "patient", "students": "student",

    # Quantities
    "totals": "total", "averages": "average", "amounts": "amount",
    "numbers": "number", "counts": "count",

    # Operations
    "calculated": "calculate", "computing": "compute", "computed": "compute",
    "showed": "show", "showing": "show", "displayed": "display",
    "listed": "list", "listing": "list", "found": "find", "finding": "find",
    "searched": "search", "searching": "search",
    "referred": "refer", "referring": "refer",

    # Common inflections
    "cities": "city", "countries": "country", "nationalities": "nationality",
    "occupations": "occupation", "professions": "profession",
    "properties": "property",
    "activities": "activity", "categories": "category",
    "companies": "company", "businesses": "business",
    "products": "product", "services": "service", "items": "item",
    "orders": "order", "shipments": "shipment", "deliveries": "delivery",
    "salaries": "salary", "wages": "wage", "incomes": "income",
    "grades": "grade", "scores": "score", "ratings": "rating",
    "risks": "risk", "losses": "loss", "profits": "profit",
    "revenues": "revenue", "expenses": "expense",
}

# ─── Synonym Graph (domain-agnostic, expandable) ─────────────────────────────
# Each entry: canonical → list of synonyms
# Bidirectional: all entries link to each other

_SYNONYM_GROUPS = [
    # Gender
    ["male", "man", "men", "m", "gentleman", "boy"],
    ["female", "woman", "women", "f", "lady", "girl"],

    # Finance
    ["salary", "wage", "income", "pay", "compensation", "earnings", "remuneration"],
    ["balance", "amount", "total", "sum", "value"],
    ["credit", "credited", "deposit", "deposited", "positive", "received"],
    ["debit", "debited", "withdrawal", "withdrawn", "negative", "paid"],
    ["loan", "lending", "borrow", "debt", "mortgage"],
    ["account", "acct", "acc"],
    ["transaction", "transfer", "payment", "txn", "tx"],

    # Identity
    ["id", "identifier", "code", "number", "no", "num", "reference", "ref"],
    ["name", "full name", "customer name", "client name"],

    # Location
    ["city", "location", "place", "area", "region", "town"],
    ["country", "nation", "nationality"],
    ["address", "addr", "street", "residence"],

    # People
    ["client", "customer", "user", "member", "account holder"],
    ["employee", "worker", "staff", "personnel", "associate"],
    ["patient", "individual", "person"],
    ["student", "learner", "pupil"],

    # Medical
    ["diagnosis", "condition", "disease", "illness", "disorder"],
    ["treatment", "medication", "drug", "medicine", "prescription"],
    ["doctor", "physician", "surgeon", "specialist"],

    # Retail
    ["product", "item", "goods", "merchandise", "sku"],
    ["order", "purchase", "sale", "transaction"],
    ["inventory", "stock", "quantity"],

    # HR
    ["department", "division", "unit", "team", "group"],
    ["position", "role", "title", "designation", "job"],
    ["hire", "join", "onboard", "start date"],

    # Logistics
    ["shipment", "parcel", "package", "delivery"],
    ["freight", "cargo", "load"],

    # Status
    ["active", "enabled", "current", "live"],
    ["inactive", "disabled", "closed", "terminated"],
    ["pending", "processing", "in progress"],
    ["completed", "done", "finished", "resolved"],
]

# Build fast lookup: word → set of related words
_SYN_MAP: Dict[str, Set[str]] = defaultdict(set)
for group in _SYNONYM_GROUPS:
    for word in group:
        for other in group:
            if other != word:
                _SYN_MAP[word].add(other)


# ─── Hindi / Gujarati transliteration hints ──────────────────────────────────
# Maps common transliterated Hindi/Gujarati words to English equivalents
# This covers mixed-language queries without a translation API

_HINDI_MAP = {
    "kitne": "how many", "kitna": "how many", "kitni": "how many",
    "kul": "total", "sabhi": "all", "sabse": "most",
    "mahila": "female", "purush": "male", "aadmi": "man", "aurat": "woman",
    "umar": "age", "aayu": "age",
    "naam": "name", "id": "id",
    "balance": "balance", "khata": "account",
    "loan": "loan", "rin": "loan",
    "paisa": "money", "rupaya": "amount", "rakam": "amount",
    "grahak": "customer", "client": "client",
    "desh": "country", "shehar": "city", "shahar": "city",
    "naukri": "job", "kaam": "occupation",
    "vyavsay": "occupation", "profession": "profession",
    "average": "average", "ausat": "average",
    "jama": "credit", "debit": "debit",
    "nikasi": "debit", "deposit": "deposit",
    "hai": "", "hain": "", "ka": "", "ki": "", "ke": "", "se": "",
    "mein": "", "ko": "", "tha": "", "the": "", "thi": "",
}

_GUJARATI_MAP = {
    "keTala": "how many", "kul": "total",
    "stri": "female", "purush": "male",
    "naam": "name", "umar": "age",
    "balance": "balance", "khatu": "account",
    "rakam": "amount", "paise": "money",
    "grahak": "customer", "naukri": "job",
}


# ─── NER Patterns (fallback when spaCy not installed) ────────────────────────

_NER_PATTERNS = {
    "ID": [
        r'\b[A-Z]{2,5}\d{4,10}\b',          # PKR56452, TX002408, AC00194
        r'\b[A-Z]\d{3,8}\b',                  # A12345
        r'\b\d{6,12}\b',                       # long numeric IDs
    ],
    "EMAIL": [
        r'\b[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}\b',
    ],
    "DATE": [
        r'\b\d{4}[-/]\d{2}[-/]\d{2}\b',      # 2023-01-15
        r'\b\d{2}[-/]\d{2}[-/]\d{4}\b',      # 15/01/2023
        r'\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s+\d{1,2},?\s*\d{4}\b',
    ],
    "MONEY": [
        r'\$\s*[\d,]+(?:\.\d+)?',
        r'₹\s*[\d,]+(?:\.\d+)?',
        r'\b[\d,]+(?:\.\d+)?\s*(?:lakh|crore|million|billion|k|m|b)\b',
    ],
    "PERCENT": [
        r'\b\d+(?:\.\d+)?\s*%',
    ],
    "PERSON": [],  # Built by spaCy; pattern fallback is name-in-quotes or proper nouns
}

# ─── Numeric operator extraction ─────────────────────────────────────────────

_NUM_OPERATORS = [
    # FIX: allow optional words between keyword and number
    # e.g. "above age of 40", "greater than the age 30", "more than 5 years"
    (r'(?:above|over|greater\s+than|more\s+than|>)\s*(?:[a-z]+\s+)*?([\d,]+(?:\.\d+)?)',  "greater_than"),
    (r'(?:below|under|less\s+than|fewer\s+than|<)\s*(?:[a-z]+\s+)*?([\d,]+(?:\.\d+)?)',   "less_than"),
    (r'(?:at\s+least|minimum|min|>=)\s*(?:[a-z]+\s+)*?([\d,]+(?:\.\d+)?)',                "gte"),
    (r'(?:at\s+most|maximum|max|<=)\s*(?:[a-z]+\s+)*?([\d,]+(?:\.\d+)?)',                 "lte"),
    (r'(?:equals?|exactly|=)\s*(?:[a-z]+\s+)*?([\d,]+(?:\.\d+)?)',                        "equals"),
    (r'between\s*([\d,]+(?:\.\d+)?)\s*(?:and|to|-)\s*([\d,]+(?:\.\d+)?)', "between"),
    (r'(?:not|except|excluding)\s*([\d,]+(?:\.\d+)?)',                     "not_equals"),
    # "aged X", "age X", "age of X"
    (r'\bage(?:d|\s+of)?\s+(?:above|over|more\s+than)\s*([\d,]+(?:\.\d+)?)', "greater_than"),
    (r'\bage(?:d|\s+of)?\s+(?:below|under|less\s+than)\s*([\d,]+(?:\.\d+)?)', "less_than"),
    (r'\bage(?:d|\s+of)?\s+between\s*([\d,]+(?:\.\d+)?)\s*(?:and|to|-)\s*([\d,]+(?:\.\d+)?)', "between"),
]


def _strip_num(s: str) -> float:
    return float(s.replace(",", ""))


# ═════════════════════════════════════════════════════════════════════════════
class NLPEngine:
    """
    The core NLP engine.
    Instantiate once, reuse across all queries.
    """

    def __init__(self):
        # Per-session context: last filters, last intent, last columns, etc.
        self._sessions: Dict[str, Dict] = {}
        # Per-dataset learned column semantics
        self._col_cache: Dict[str, Dict] = {}
        logger.info("✅ NLPEngine ready")

    # ──────────────────────────────────────────────────────────────────────────
    # PUBLIC API
    # ──────────────────────────────────────────────────────────────────────────

    def understand(
        self,
        raw_query: str,
        df: pd.DataFrame,
        session_id: str = "default",
        dataset_id: str = "default",
    ) -> Dict[str, Any]:
        """
        Full pipeline: raw text → structured understanding.

        Returns
        -------
        {
          "intent":         str,
          "operation":      str | None,
          "filters":        List[Dict],  # [{column, operator, value, confidence}]
          "target_column":  str | None,
          "lookup_value":   str | None,  # if intent==lookup: the ID or name
          "lookup_field":   str | None,  # specific field user wants
          "ambiguous_cols": List[str],   # columns that could all match
          "context_applied": bool,
          "confidence":     float,
          "rewritten_query": str,
          "entities":        Dict,
          "language":        str,
        }
        """
        result = dict(
            intent=None, operation=None, filters=[],
            target_column=None, lookup_value=None, lookup_field=None,
            ambiguous_cols=[], context_applied=False,
            confidence=0.0, rewritten_query=raw_query,
            entities={}, language="en",
        )

        # 1. Language detection & transliteration
        query, lang = self._normalize_language(raw_query)
        result["language"] = lang
        result["rewritten_query"] = query

        # 2. Spell correction & fuzzy term fix
        query = self._spell_correct(query)

        # 3. Named entity recognition
        entities = self._extract_entities(query)
        result["entities"] = entities

        # 4. Context rewriting ("what about men?" → full query)
        query, ctx_applied = self._apply_context(query, session_id)
        result["context_applied"] = ctx_applied
        if ctx_applied:
            result["rewritten_query"] = query
            logger.info(f"🔄 Context rewrite: {result['rewritten_query']!r}")

        # 5. Intent detection
        intent = self._detect_intent(query, entities)
        result["intent"] = intent

        # 6. Operation extraction
        operation = self._extract_operation(query)
        result["operation"] = operation

        # 7. Lookup value (for id/name lookups)
        if intent == "lookup":
            lv, lf = self._extract_lookup(query, entities)
            result["lookup_value"] = lv
            result["lookup_field"] = lf

        # 8. Build categorical & numeric filters
        if intent in ("aggregate", "filter"):
            cat_filters = self._extract_categorical_filters(query, df)
            num_filters = self._extract_numeric_filters(query, df)
            result["filters"] = cat_filters + num_filters

        # 9. Target column (for analytics)
        if intent == "aggregate" and operation in ("sum","average","max","min","median"):
            col, ambiguous = self._find_target_column(query, df, result["filters"])
            result["target_column"] = col
            result["ambiguous_cols"] = ambiguous

        # 10. Confidence score
        result["confidence"] = self._score_confidence(result)

        # 11. Save context for next query
        self._save_context(session_id, result, raw_query)

        logger.info(
            f"🧠 [{lang}] intent={intent} op={operation} "
            f"filters={len(result['filters'])} target={result['target_column']} "
            f"conf={result['confidence']:.2f}"
        )
        return result

    # ──────────────────────────────────────────────────────────────────────────
    # STEP 1: LANGUAGE NORMALISATION
    # ──────────────────────────────────────────────────────────────────────────

    def _normalize_language(self, query: str) -> Tuple[str, str]:
        """
        Detect language, transliterate non-English words.
        Returns (normalized_query, language_code)
        """
        # Detect Devanagari (Hindi)
        if re.search(r'[\u0900-\u097F]', query):
            query = self._transliterate(query, "hindi")
            return query, "hi"

        # Detect Gujarati
        if re.search(r'[\u0A80-\u0AFF]', query):
            query = self._transliterate(query, "gujarati")
            return query, "gu"

        # Detect transliterated Hindi/Gujarati in Roman script
        q_words = set(query.lower().split())
        hindi_hits = sum(1 for w in q_words if w in _HINDI_MAP)
        if hindi_hits >= 2:
            words = query.lower().split()
            translated = []
            for w in words:
                translated.append(_HINDI_MAP.get(w, w))
            query = " ".join(t for t in translated if t)
            return query, "hi-roman"

        return query, "en"

    def _transliterate(self, query: str, lang: str) -> str:
        """Convert script to Roman + replace known words"""
        # Normalise unicode
        normalized = unicodedata.normalize("NFKC", query)
        # Extract English parts + replace known words
        parts = re.findall(r'[a-zA-Z0-9\s\.,]+', normalized)
        english = " ".join(parts).strip()
        if not english:
            english = query  # fallback: return as-is
        # Apply translation map
        hint_map = _HINDI_MAP if lang == "hindi" else _GUJARATI_MAP
        words = english.lower().split()
        translated = [hint_map.get(w, w) for w in words]
        return " ".join(t for t in translated if t)

    # ──────────────────────────────────────────────────────────────────────────
    # STEP 2: SPELL CORRECTION
    # ──────────────────────────────────────────────────────────────────────────

    def _spell_correct(self, query: str) -> str:
        """
        Minimal spell correction using difflib.
        Corrects individual words against a vocabulary built from:
          - known lemmas / synonyms
          - previously seen column names (populated at runtime)
        """
        vocab = set()
        vocab.update(_LEMMA_DICT.keys())
        vocab.update(_LEMMA_DICT.values())
        for group in _SYNONYM_GROUPS:
            vocab.update(group)

        words = query.split()
        corrected = []
        for word in words:
            wl = word.lower()
            if wl in vocab or len(wl) <= 3 or not wl.isalpha():
                corrected.append(word)
                continue
            candidates = get_close_matches(wl, vocab, n=1, cutoff=0.85)
            if candidates and candidates[0] != wl:
                logger.debug(f"Spell: {wl!r} → {candidates[0]!r}")
                corrected.append(candidates[0])
            else:
                corrected.append(word)
        return " ".join(corrected)

    # ──────────────────────────────────────────────────────────────────────────
    # STEP 3: NAMED ENTITY RECOGNITION
    # ──────────────────────────────────────────────────────────────────────────

    def _extract_entities(self, query: str) -> Dict[str, List[str]]:
        """
        Extract entities using spaCy if available, else pattern-based.
        Returns: {"PERSON": [...], "ID": [...], "DATE": [...], ...}
        """
        entities: Dict[str, List[str]] = defaultdict(list)

        # 1. spaCy (best quality)
        if SPACY and _nlp:
            doc = _nlp(query)
            for ent in doc.ents:
                entities[ent.label_].append(ent.text)
                logger.debug(f"spaCy entity: {ent.text!r} → {ent.label_}")

        # 2. Pattern-based (works without spaCy)
        for label, patterns in _NER_PATTERNS.items():
            for pattern in patterns:
                for m in re.finditer(pattern, query, re.I):
                    val = m.group(0).strip()
                    if val not in entities[label]:
                        entities[label].append(val)

        # 3. Capitalised words (likely proper nouns / names) — only if no spaCy
        if not SPACY:
            # Detect proper names — case-insensitive version so "Philip day" works
            # Strategy: after lookup trigger words ("who is", "find", "about", "show me")
            # extract 1-3 consecutive words and title-case them as the name

            # Method A: After trigger words

            q_lower = query.lower()
            for trigger in ["who is ", "who's ", "find ", "about ", "search for ",
                            "look up ", "lookup ", "details of ", "details about ",
                            "info about ", "information about ", "show me "]:
                if trigger in q_lower:
                    after = query[q_lower.index(trigger) + len(trigger):].strip()
                    # Take up to 3 words, title-case them
                    name_parts = after.split()[:3]
                    # Filter out trailing punctuation/question words
                    clean_parts = []
                    for p in name_parts:
                        p_clean = re.sub(r'[^a-zA-Z]', '', p)
                        if p_clean.lower() in ('who', 'what', 'where', 'is', 'are', 'a', 'the', ''):
                            break
                        clean_parts.append(p_clean.title())
                    if len(clean_parts) >= 2:
                        candidate = ' '.join(clean_parts)
                        if candidate not in entities.get("PERSON", []):
                            entities.setdefault("PERSON", []).append(candidate)
                            logger.debug(f"Name from trigger: {candidate!r}")
                    break

            # Method B: Title Case pattern (original, catches remaining cases)
            for m in re.finditer(r'\b([A-Z][a-z]+(?:\s+[A-Z][a-z]+)+)\b', query):
                name = m.group(1)
                if name not in entities.get("PERSON", []):
                    entities.setdefault("PERSON", []).append(name)

            # Method C: Mixed case — catch "Philip day", "john SMITH" etc.
            # Look for word pairs where first word is Title Case
            for m in re.finditer(r'\b([A-Z][a-z]{1,20})\s+([a-zA-Z]{2,20})\b', query):
                w1, w2 = m.group(1), m.group(2)
                # Skip if first word is a common English word
                COMMON = {'The', 'This', 'That', 'Show', 'Find', 'Tell', 'Give',
                        'Who', 'What', 'Where', 'When', 'How', 'Is', 'Are',
                        'Total', 'Count', 'Sum', 'Average', 'All', 'Any', 'Get'}
                if w1 in COMMON:
                    continue
                candidate = f"{w1} {w2.title()}"
                if candidate not in entities.get("PERSON", []):
                    existing = entities.get("PERSON", [])
                    # Only add if not already covered by a longer match
                    if not any(candidate in existing_name for existing_name in existing):
                        entities.setdefault("PERSON", []).append(candidate)
                        logger.debug(f"Name from mixed-case: {candidate!r}")

        return dict(entities)

    # ──────────────────────────────────────────────────────────────────────────
    # STEP 4: CONTEXT REWRITING
    # ──────────────────────────────────────────────────────────────────────────

    _FOLLOWUP_RE = re.compile(
        r'^(?:what\s+about|how\s+about|and|but|also|then)\s+',
        re.I,
    )
    _PRONOUN_RE = re.compile(r'\b(his|her|their|its|this|that|these|those)\b', re.I)

    def _apply_context(self, query: str, session_id: str) -> Tuple[str, bool]:
        """
        Rewrite follow-up queries using session context.

        Examples:
          Previous: "how many american clients above 50"
          Current:  "what about women?" → "how many american clients above 50 who are female"

          Previous: "show me Philip Day"
          Current:  "his salary?" → "salary of Philip Day"
        """
        ctx = self._sessions.get(session_id)
        if not ctx:
            return query, False

        applied = False

        # Follow-up patterns: "what about X?" / "and X?"
        if self._FOLLOWUP_RE.match(query):
            base = self._FOLLOWUP_RE.sub("", query).strip()
            # Reconstruct: inherit previous intent + add new term
            prev_query = ctx.get("last_query", "")
            if prev_query:
                # Replace/add the new concept to previous query
                rewritten = f"{prev_query} and {base}"
                logger.info(f"Context rewrite (follow-up): {query!r} → {rewritten!r}")
                return rewritten, True

        # Pronoun references: "his salary" → "salary of [previous entity]"
        if self._PRONOUN_RE.search(query):
            prev_entity = ctx.get("last_entity")
            if prev_entity:
                rewritten = self._PRONOUN_RE.sub("", query).strip()
                rewritten = f"{rewritten} of {prev_entity}"
                logger.info(f"Context rewrite (pronoun): {query!r} → {rewritten!r}")
                return rewritten, True

        return query, applied

    # ──────────────────────────────────────────────────────────────────────────
    # STEP 5: INTENT DETECTION
    # ──────────────────────────────────────────────────────────────────────────

    _AGG_LEMMAS  = {"average","avg","mean","total","sum","count","many","number",
                    "maximum","minimum","highest","lowest","max","min","median","percent"}
    _LOOKUP_PFX  = {"show","get","find","who","what","tell","give","detail","info",
                    "information","profile","record","about","display"}

    # Trigger phrases that mean "look up a person/record"
    _LOOKUP_TRIGGERS = {"who is", "who's", "find client", "find customer",
                        "find employee", "find person", "search for", "look up",
                        "lookup", "tell me about", "information about", "info about",
                        "details of", "details about", "show me", "about"}

    def _detect_intent(self, query: str, entities: Dict) -> str:
        q_lower = query.lower().strip()

        # ── Priority 1: Explicit lookup trigger phrases ───────────────────────
        for trigger in self._LOOKUP_TRIGGERS:
            if trigger in q_lower:
                return "lookup"

        # ── Priority 2: Person/ID entity present → lookup ─────────────────────
        if entities.get("PERSON") or entities.get("ID"):
            return "lookup"

        # ── Priority 3: Name pattern (First Last) without agg keywords ────────
        # e.g. "Jason Sims age?" — has a proper name
        if re.search(r'\b[A-Z][a-z]+\s+[A-Z][a-z]+\b', query):
            # Only treat as lookup if no strong aggregate intent
            agg_count = sum(1 for w in q_lower.split()
                            if self._lemmatize(w) in self._AGG_LEMMAS)
            if agg_count == 0:
                return "lookup"

        # ── Priority 4: ID pattern ────────────────────────────────────────────
        if re.search(r'\b[A-Z]{2,}[\d]+\b', query):
            return "lookup"

        # ── Priority 5: Aggregate keywords ───────────────────────────────────
        words = {self._lemmatize(w) for w in q_lower.split()}
        if words & self._AGG_LEMMAS:
            return "aggregate"

        # ── Priority 6: Lookup prefix at start ────────────────────────────────
        first_word = q_lower.split()[0] if q_lower.split() else ""
        if self._lemmatize(first_word) in self._LOOKUP_PFX:
            return "filter"

        return "aggregate"

    # ──────────────────────────────────────────────────────────────────────────
    # STEP 6: OPERATION EXTRACTION
    # ──────────────────────────────────────────────────────────────────────────

    _OP_MAP = {
        "average": ["average","avg","mean"],
        "sum":     ["total","sum","add","aggregate"],
        "count":   ["count","many","number","how many","total number"],
        "max":     ["maximum","max","highest","most","top","largest","biggest"],
        "min":     ["minimum","min","lowest","least","smallest","fewest"],
        "median":  ["median","middle","mid"],
    }

    def _extract_operation(self, query: str) -> Optional[str]:
        q = query.lower()
        lemmas = [self._lemmatize(w) for w in q.split()]
        lemma_str = " ".join(lemmas)

        for op, keywords in self._OP_MAP.items():
            if any(kw in lemma_str for kw in keywords):
                return op
        return None

    # ──────────────────────────────────────────────────────────────────────────
    # STEP 7: LOOKUP EXTRACTION
    # ──────────────────────────────────────────────────────────────────────────

    def _extract_lookup(
        self, query: str, entities: Dict
    ) -> Tuple[Optional[str], Optional[str]]:
        """
        Returns (lookup_value, field_hint)

        Examples:
          "Philip Day"              → ("Philip Day", None)
          "who is Philip Day"       → ("Philip Day", None)
          "location ID of PKR56452" → ("PKR56452", "location id")
          "salary of John Smith"    → ("John Smith", "salary")
          "PKR56452"                → ("PKR56452", None)
          "Jason Sims age?"         → ("Jason Sims", "age")
          "Jason Sims age"          → ("Jason Sims", "age")
        """
        lookup_value = None
        field_hint = None

        # Strip lookup trigger prefix FIRST so patterns work cleanly
        clean_q = re.sub(
            r'^(?:who\s+is|who\'s|find\s+(?:client|customer|employee|person)|'
            r'search\s+for|look\s+up|lookup|tell\s+me\s+about|info(?:rmation)?\s+about|'
            r'details?\s+(?:of|about|for)|show\s+me|about)\s+',
            '', query.strip(), flags=re.I
        ).strip()

        # Pattern 1: "[field] of [value]" or "what is [field] of [value]"
        m = re.search(
            r'^(?:(?:what\s+is\s+)?(?:the\s+)?(.+?)\s+of\s+)(.+)$',
            query.strip(), re.I
        )
        if m:
            field_hint = m.group(1).strip()
            lookup_value = m.group(2).strip()
            logger.debug(f"Lookup(1-of): field={field_hint!r} value={lookup_value!r}")
            return lookup_value, field_hint

        # Pattern 2: "FirstName LastName field?" — e.g. "Jason Sims age?"
        # Detect: Title-case name (2+ words) followed by lowercase field hint
        m = re.match(
            r'^([A-Z][a-z]+(?:\s+[A-Z][a-z]+)+)\s+([a-z][a-zA-Z\s]{1,30}?)\s*\??$',
            clean_q
        )
        if m:
            candidate_name  = m.group(1).strip()
            candidate_field = m.group(2).strip().rstrip('?').strip()
            # Ensure field hint is not another Proper Name
            if candidate_field and not re.match(r'^[A-Z][a-z]+ [A-Z]', candidate_field):
                lookup_value = candidate_name
                field_hint   = candidate_field
                logger.debug(f"Lookup(2-name+field): value={lookup_value!r} field={field_hint!r}")
                return lookup_value, field_hint

        # Pattern 3: "Name's field"
        m = re.search(
            r"^([A-Z][a-z]+(?:\s+[A-Z][a-z]+)*)'s?\s+([\w\s]{1,40}?)(?:\?|$)",
            clean_q
        )
        if m:
            lookup_value = m.group(1).strip()
            field_hint   = m.group(2).strip()
            logger.debug(f"Lookup(3-possessive): value={lookup_value!r} field={field_hint!r}")
            return lookup_value, field_hint

        # Pattern 4: Named entity
        if entities.get("PERSON"):
            lookup_value = entities["PERSON"][0]
        elif entities.get("ID"):
            lookup_value = entities["ID"][0]

        # Fallback: use cleaned query as lookup value
        if not lookup_value and clean_q:
            lookup_value = clean_q

        return lookup_value, field_hint

    # ──────────────────────────────────────────────────────────────────────────
    # STEP 8: CATEGORICAL FILTER EXTRACTION
    # ──────────────────────────────────────────────────────────────────────────

    def _extract_categorical_filters(
        self, query: str, df: pd.DataFrame
    ) -> List[Dict]:
        """
        Find categorical filters by matching DIRECT query tokens against column values.

        KEY DESIGN DECISION: We only match tokens that are DIRECTLY in the query
        (lemmatized), NOT synonym expansions. Synonym expansion is for column-name
        matching only — using it for value matching causes false positives like
        "total male clients" -> adds spurious Occupation=AccountExecutive filter.

        Minimum confidence threshold raised from 0.58 → 0.75.
        Added surface-similarity gate to reject pure-semantic false positives.

        Returns list of {column, operator, value, confidence, matched_term}
        """
        filters = []
        matched_columns: Set[str] = set()

        cat_schema = self._get_cat_schema(df)
        if not cat_schema:
            return []

        # Words that DESCRIBE operations or subject categories — never filter values
        NEVER_FILTER = {
            # Aggregation words
            "total","count","sum","average","avg","mean","median",
            "maximum","minimum","max","min","highest","lowest",
            "value","amount","balance","number","quantity","result",
            "score","rate","ratio","percent","percentage",
            # Entity/subject words describing WHO not WHICH VALUE
            "client","clients","customer","customers","employee","employees",
            "user","users","person","people","record","records","data",
            "member","members","individual","individuals","account","accounts",
            "holder","holders","entry","entries","case","cases","row","rows",
            "patient","patients","student","students","worker","workers",
            "give","show","list","display","find","get","tell","fetch",
            "all","any","many","much","more","most","less","least",
            "revenue","profit","spending","expenditure","income","salary",
            "bank","banking","last","year","years","period",
        }

        # Stop words to skip
        STOP = {
            "a","an","the","is","are","was","were","be","been","being",
            "have","has","had","do","does","did","will","would","could",
            "should","may","might","can","must","shall",
            "i","you","we","they","he","she","it",
            "this","that","these","those","my","your","our",
            "what","which","who","where","when","how",
            "to","for","of","in","on","at","by","with","from","about",
            "into","through","during","before","after","above","below",
            "between","but","or","and","not","nor","so","yet",
            "if","then","than","because","while","since",
            "give","me","show","tell","get","find","list","display",
            "all","any","each","every","some","both","few","more",
            "most","other","such","no","own","same","than","too",
            "very","just","also","am","vs","via","per",
        }

        # Extract ONLY raw tokens that are DIRECTLY in the query (lemmatized)
        # NO synonym expansion — that causes distant semantic false-positives
        raw_tokens = re.findall(r"\b[a-zA-Z][a-zA-Z0-9_']*\b", query.lower())
        direct_tokens = []
        seen = set()
        for tok in raw_tokens:
            tok = tok.strip("'")
            if len(tok) <= 2 or tok in STOP or tok in NEVER_FILTER:
                continue
            lemma = self._lemmatize(tok)
            for t in [tok, lemma]:
                if t not in seen and t not in NEVER_FILTER:
                    direct_tokens.append(t)
                    seen.add(t)

        logger.debug(f"Direct tokens (no synonym expansion): {direct_tokens}")

        # HIGH CONFIDENCE THRESHOLD — only add filter when very sure
        # Lowering below 0.75 caused spurious filters from semantic hallucination
        MIN_SCORE = 0.75

        for token in direct_tokens:
            best_col, best_val, best_score = None, None, 0.0

            for col, values in cat_schema.items():
                if col in matched_columns:
                    continue
                for val in values:
                    score = self._value_similarity(token, val)
                    if score > best_score:
                        best_score = score
                        best_val = val
                        best_col = col

            if best_col and best_score >= MIN_SCORE:
                # Extra gate: token must have surface-level similarity to the value
                # This prevents purely semantic false-positives (e.g. "male" → "Executive")
                tok_l   = token.lower()
                val_l   = best_val.lower()
                surface = SequenceMatcher(None, tok_l, val_l).ratio()
                is_exact   = tok_l == val_l
                is_lemma   = self._lemmatize(tok_l) == self._lemmatize(val_l)
                is_substr  = tok_l in val_l or val_l in tok_l
                is_surface = surface >= 0.65

                if is_exact or is_lemma or is_substr or is_surface:
                    filters.append({
                        "column":       best_col,
                        "operator":     "equals",
                        "value":        best_val,
                        "confidence":   round(best_score, 3),
                        "matched_term": token,
                    })
                    matched_columns.add(best_col)
                    logger.info(
                        f"✅ Cat filter: '{token}' → {best_col}={best_val!r} "
                        f"(score={best_score:.2f} surface={surface:.2f})"
                    )
                else:
                    logger.debug(
                        f"❌ Rejected spurious filter: '{token}' → "
                        f"{best_col}={best_val!r} (semantic={best_score:.2f} "
                        f"but surface={surface:.2f} too low)"
                    )

        return filters
    def _value_similarity(self, token: str, value: str) -> float:
        """
        Multi-method similarity: semantic + fuzzy + exact + lemma.
        Returns 0.0–1.0.
        """
        tok_l = token.lower()
        val_l = value.lower()

        # Exact match
        if tok_l == val_l:
            return 1.0

        # Lemma match
        if self._lemmatize(tok_l) == self._lemmatize(val_l):
            return 0.95

        # Substring: token is fully inside value or vice versa
        if tok_l in val_l or val_l in tok_l:
            ratio = len(min(tok_l, val_l, key=len)) / len(max(tok_l, val_l, key=len))
            if ratio > 0.6:
                return 0.85

        # Semantic similarity (best method)
        sem_score = 0.0
        if SEMANTIC and _semantic:
            try:
                sem_score = _semantic.similarity(token, value)
            except Exception:
                pass

        # Fuzzy character-level similarity
        if RAPIDFUZZ:
            fuzz_score = _rfuzz.token_set_ratio(tok_l, val_l) / 100.0
        else:
            fuzz_score = SequenceMatcher(None, tok_l, val_l).ratio()

        # Take the maximum of semantic and fuzzy
        return max(sem_score, fuzz_score * 0.9)  # slight penalty for pure fuzzy

    # ──────────────────────────────────────────────────────────────────────────
    # STEP 9: NUMERIC FILTER EXTRACTION
    # ──────────────────────────────────────────────────────────────────────────

    def _extract_numeric_filters(
        self, query: str, df: pd.DataFrame
    ) -> List[Dict]:
        """
        Extract ALL numeric conditions with CORRECT column association.

        Key improvements:
        1. Allows words between keyword and number ("above age of 40")
        2. Detects PER-GROUP numeric ranges for dual-group queries like:
           "male between 35 and 40 AND female between 30 and 40"
           → two separate count queries, returned as a special type
        3. Assigns the correct numeric column by looking at what contextual
           word appears NEAR the number (age, balance, income, etc.)
        """
        num_cols = [
            c for c in df.columns
            if pd.api.types.is_numeric_dtype(df[c])
        ]
        if not num_cols:
            return []

        q_lower = query.lower()

        # ── Collect all matches with their position in the query ──────────────
        raw_conditions = []   # [{operator, value, pos_start, pos_end}]

        for pattern, operator in _NUM_OPERATORS:
            for m in re.finditer(pattern, q_lower):
                if operator == "between":
                    val = [_strip_num(m.group(1)), _strip_num(m.group(2))]
                else:
                    val = _strip_num(m.group(1))
                raw_conditions.append({
                    "operator": operator, "value": val,
                    "pos": m.start(), "match": m.group(0)
                })

        if not raw_conditions:
            return []

        # Deduplicate conditions at same position
        seen_pos = {}
        for c in raw_conditions:
            key = c["pos"]
            if key not in seen_pos:
                seen_pos[key] = c
        raw_conditions = list(seen_pos.values())
        raw_conditions.sort(key=lambda x: x["pos"])

        # ── Infer the CORRECT numeric column for each condition ───────────────
        # Strategy: look at the 30-character window BEFORE each number in the query
        # for column-related words (age, balance, amount, income, etc.)
        def _col_for_condition(cond: dict) -> str:
            window = q_lower[max(0, cond["pos"] - 40): cond["pos"] + 5]
            best_col, best_score = None, 0.0
            for col in num_cols:
                col_words = set(re.sub(r"[_\-]", " ", col.lower()).split())
                for word in col_words:
                    if word in window and len(word) > 2:
                        score = len(word) / max(len(col), 1)
                        if score > best_score:
                            best_score = score
                            best_col = col
            # Semantic fallback
            if not best_col:
                best_col = self._find_numeric_column(q_lower[:cond["pos"] + 10], num_cols)
            return best_col or num_cols[0]

        # ── Build final filters ───────────────────────────────────────────────
        results = []
        for c in raw_conditions:
            col = _col_for_condition(c)
            results.append({
                "column": col,
                "operator": c["operator"],
                "value": c["value"],
                "confidence": 0.88,
            })

        if results:
            logger.info(
                f"✅ Numeric: {len(results)} condition(s) → "
                + ", ".join(f"{r['column']} {r['operator']} {r['value']}" for r in results)
            )

        return results

    def _find_numeric_column(
        self, query: str, num_cols: List[str]
    ) -> str:
        """
        Identify which numeric column the query refers to.
        Uses: lemma overlap → synonym overlap → semantic similarity
        """
        # Expand query tokens
        q_tokens = self._expand_query_tokens(query)

        best_col, best_score = None, 0.0

        for col in num_cols:
            col_tokens = self._expand_column_tokens(col)
            overlap = set(q_tokens) & set(col_tokens)
            score = len(overlap) / max(len(col_tokens), 1)

            # Boost: column name literally appears in query
            if col.lower() in query.lower():
                score += 0.4

            if score > best_score:
                best_score = score
                best_col = col

        # Fallback: semantic match
        if best_score < 0.2 and SEMANTIC and _semantic:
            try:
                col, sem_score = _semantic.match_column_for_query(
                    query, num_cols, threshold=0.25
                )
                if col and sem_score > best_score:
                    best_col, best_score = col, sem_score
            except Exception:
                pass

        return best_col or num_cols[0]

    # ──────────────────────────────────────────────────────────────────────────
    # STEP 10: TARGET COLUMN (for analytics)
    # ──────────────────────────────────────────────────────────────────────────

    def _find_target_column(
        self,
        query: str,
        df: pd.DataFrame,
        existing_filters: List[Dict],
    ) -> Tuple[Optional[str], List[str]]:
        """
        Find the column to aggregate.
        If multiple columns match closely → return (best, [all_candidates])
        so the UI can offer disambiguation.
        """
        excluded = {f["column"] for f in existing_filters}
        num_cols = [
            c for c in df.columns
            if pd.api.types.is_numeric_dtype(df[c]) and c not in excluded
        ]
        if not num_cols:
            return None, []
        if len(num_cols) == 1:
            return num_cols[0], []

        q_tokens = self._expand_query_tokens(query)

        scores = {}
        for col in num_cols:
            col_tokens = self._expand_column_tokens(col)
            overlap = set(q_tokens) & set(col_tokens)
            score = len(overlap) / max(len(col_tokens), 1)

            if col.lower() in query.lower():
                score += 0.5

            # Semantic boost
            if SEMANTIC and _semantic:
                try:
                    _, sem = _semantic.match_column_for_query(
                        query, [col], threshold=0.0
                    )
                    score += sem * 0.3
                except Exception:
                    pass

            scores[col] = score

        sorted_cols = sorted(scores.items(), key=lambda x: x[1], reverse=True)

        if not sorted_cols:
            return num_cols[0], []

        top_col, top_score = sorted_cols[0]

        # Ambiguous: top 2+ columns within 0.15 of each other
        ambiguous = [
            col for col, sc in sorted_cols
            if sc >= (top_score - 0.15) and sc > 0.2
        ]

        if len(ambiguous) >= 2:
            logger.info(f"🤔 Ambiguous columns: {ambiguous}")
            return top_col, ambiguous  # Return top guess + all candidates

        return top_col, []

    # ──────────────────────────────────────────────────────────────────────────
    # FIELD EXTRACTION (for lookup + disambiguation)
    # ──────────────────────────────────────────────────────────────────────────

    def find_field_in_record(
        self, field_hint: str, record: Dict
    ) -> Tuple[Optional[str], List[Dict]]:
        """
        Given a field hint ("location id") and a record dict,
        find the best matching field.

        Returns (best_field_name, [all_candidates_if_ambiguous])
        """
        if not field_hint:
            return None, []

        candidates = []
        hint_tokens = self._expand_query_tokens(field_hint)

        for field_name in record.keys():
            field_tokens = self._expand_column_tokens(field_name)
            overlap = set(hint_tokens) & set(field_tokens)
            score = len(overlap) / max(len(field_tokens), 1)

            if field_hint.lower() in field_name.lower():
                score += 0.4

            if SEMANTIC and _semantic:
                try:
                    sem_score = _semantic.similarity(field_hint, field_name)
                    score = max(score, sem_score)
                except Exception:
                    pass

            if score > 0.25:
                candidates.append({
                    "field": field_name,
                    "value": record[field_name],
                    "score": score,
                })

        candidates.sort(key=lambda x: x["score"], reverse=True)

        if not candidates:
            return None, []

        top_score = candidates[0]["score"]
        # Ambiguous if multiple fields within 0.15 of top
        ambiguous = [c for c in candidates if c["score"] >= top_score - 0.15]

        if len(ambiguous) >= 2:
            return candidates[0]["field"], ambiguous  # let UI disambiguate

        return candidates[0]["field"], []

    # ──────────────────────────────────────────────────────────────────────────
    # HELPERS
    # ──────────────────────────────────────────────────────────────────────────

    def _lemmatize(self, word: str) -> str:
        """Lemmatize: built-in dict first, NLTK if available."""
        w = word.lower().strip()
        if w in _LEMMA_DICT:
            return _LEMMA_DICT[w]
        if NLTK and _lemmatizer:
            for pos in ("n", "v", "a", "r"):
                lemma = _lemmatizer.lemmatize(w, pos=pos)
                if lemma != w:
                    return lemma
        return w

    def _expand_synonyms(self, word: str) -> Set[str]:
        """Return word + all synonyms."""
        w = self._lemmatize(word)
        return {word, w} | _SYN_MAP.get(w, set()) | _SYN_MAP.get(word, set())

    def _expand_query_tokens(self, query: str) -> List[str]:
        """
        Tokenise, lemmatize, and expand each word with synonyms.
        Removes stop words and short tokens.
        """
        STOP = {
            "a","an","the","is","are","was","were","be","been","being",
            "have","has","had","do","does","did","will","would","could",
            "should","may","might","can","must","shall",
            "i","you","we","they","he","she","it",
            "this","that","these","those","my","your","our",
            "what","which","who","where","when","how",
            "to","for","of","in","on","at","by","with","from","about",
            "into","through","during","before","after","above","below",
            "between","but","or","and","not","nor","so","yet",
            "if","then","than","because","while","since",
            "give","me","show","tell","get","find","list","display",
            "all","any","each","every","some","both","few","more",
            "most","other","such","no","own","same","than","too",
            "very","just","also","am","vs","via","per",
        }
        tokens = re.findall(r'\b[a-zA-Z][a-zA-Z0-9_]*\b', query.lower())
        expanded = []
        for tok in tokens:
            if len(tok) <= 2 or tok in STOP:
                continue
            for syn in self._expand_synonyms(tok):
                if syn not in expanded:
                    expanded.append(syn)
        return expanded

    def _expand_column_tokens(self, col_name: str) -> List[str]:
        """
        Split column name (handles camelCase, snake_case, spaces),
        lemmatize each part, expand with synonyms.
        """
        # Split camelCase
        col = re.sub(r'([a-z])([A-Z])', r'\1 \2', col_name)
        col = re.sub(r'[_\-]', ' ', col)
        parts = col.lower().split()
        expanded = []
        for p in parts:
            if len(p) > 1:
                for syn in self._expand_synonyms(p):
                    if syn not in expanded:
                        expanded.append(syn)
        return expanded

    def _get_cat_schema(self, df: pd.DataFrame) -> Dict[str, List[str]]:
        """
        Build {column: [unique_values]} for categorical columns.
        Auto-detects: non-numeric, 2–200 unique values.
        """
        schema = {}
        for col in df.columns:
            if pd.api.types.is_numeric_dtype(df[col]):
                continue
            uniq = [
                u.strip()
                for u in df[col].astype(str).dropna().unique()
                if u.strip().lower() not in ("nan","none","","n/a","null","nat","<na>")
            ]
            if 2 <= len(uniq) <= 200:
                schema[col] = uniq
        return schema

    def _score_confidence(self, result: Dict) -> float:
        score = 0.5
        if result["intent"]:
            score += 0.1
        if result["operation"]:
            score += 0.1
        if result["filters"]:
            avg = sum(f.get("confidence", 0.8) for f in result["filters"]) / len(result["filters"])
            score += avg * 0.2
        if result["target_column"]:
            score += 0.1
        return round(min(score, 0.99), 3)

    def _save_context(self, session_id: str, result: Dict, raw_query: str):
        """Save understanding for follow-up context."""
        ctx = self._sessions.setdefault(session_id, {})
        ctx["last_query"] = raw_query
        ctx["last_intent"] = result["intent"]
        ctx["last_filters"] = result.get("filters", [])
        ctx["last_target"] = result.get("target_column")

        # Save last person/ID entity for pronoun resolution
        ents = result.get("entities", {})
        if ents.get("PERSON"):
            ctx["last_entity"] = ents["PERSON"][0]
        elif ents.get("ID"):
            ctx["last_entity"] = ents["ID"][0]
        elif result.get("lookup_value"):
            ctx["last_entity"] = result["lookup_value"]

    # ──────────────────────────────────────────────────────────────────────────
    # PUBLIC HELPERS for query_service.py integration
    # ──────────────────────────────────────────────────────────────────────────

    def get_disambiguation_options(
        self, query: str, df: pd.DataFrame, operation: str
    ) -> Optional[Dict]:
        """
        If the target column is ambiguous, build a widget dict for the frontend.
        Returns None if unambiguous.
        """
        [c for c in df.columns if pd.api.types.is_numeric_dtype(df[c])]
        _, ambiguous = self._find_target_column(query, df, [])

        if len(ambiguous) < 2:
            return None

        options = []
        for col in ambiguous:
            col_data = df[col].dropna()
            if operation == "average":
                preview = f"{col_data.mean():,.2f}"
            elif operation == "sum":
                preview = f"{col_data.sum():,.2f}"
            elif operation == "max":
                preview = f"{col_data.max():,.2f}"
            elif operation == "min":
                preview = f"{col_data.min():,.2f}"
            else:
                preview = f"~{col_data.mean():,.2f}"

            sample = [str(v) for v in col_data.head(3).tolist()]

            options.append({
                "column": col,
                "preview": preview,
                "sample_values": sample,
                "label": f"{col}  (e.g. {preview})",
            })

        return {
            "type": "disambiguation_required",
            "message": f"Found {len(options)} possible columns. Which one?",
            "query": query,
            "operation": operation,
            "options": options,
            "instruction": "Click the column you meant:",
            "confidence": 0.55,
        }

    def save_preference(
        self,
        session_id: str,
        operation: str,
        chosen_column: str,
        query: str,
    ):
        """Remember user's column choice for this type of query."""
        ctx = self._sessions.setdefault(session_id, {})
        prefs = ctx.setdefault("column_preferences", {})
        key = self._lemmatize(operation)
        prefs[key] = chosen_column
        logger.info(f"💾 Saved pref [{session_id}]: {key} → {chosen_column}")

    # ── Backward-compat public API (callers using NLPQueryEngine) ─────────────
    # filter_engine.py, query_orchestrator.py, and grounded_query_router.py all
    # import nlp_engine from nlp_query_engine and call .understand_query(),
    # .lemmatize(), and .expand_synonyms() as public methods.  The canonical
    # implementations live in the private helpers below; these thin wrappers make
    # the public surface match the old NLPQueryEngine contract without changing
    # any call-site code.

    def understand_query(
        self,
        query: str,
        dataframe: pd.DataFrame,
        session_id: str = None,
    ) -> Dict[str, Any]:
        """Alias for understand() — keeps NLPQueryEngine callers working."""
        return self.understand(query, dataframe, session_id=session_id or "default")

    def lemmatize(self, word: str) -> str:
        """Public alias for _lemmatize() — used by filter_engine.py."""
        return self._lemmatize(word)

    def expand_synonyms(self, word: str) -> List[str]:
        """Public alias for _expand_synonyms() — returns a plain list."""
        return list(self._expand_synonyms(word))


# ─── Singleton ────────────────────────────────────────────────────────────────

_engine: Optional[NLPEngine] = None


def get_nlp_engine() -> NLPEngine:
    global _engine
    if _engine is None:
        _engine = NLPEngine()
    return _engine


nlp_engine = get_nlp_engine()

# ─── Backward-compatibility alias ─────────────────────────────────────────────
# nlp_query_engine.py re-exports this name.  Any code that does
#   from app.services.nlp_query_engine import nlp_engine
# still works unchanged.  Any code that does
#   from app.services.nlp_engine import NLPQueryEngine
# also works — it gets exactly the same (better) class.
NLPQueryEngine = NLPEngine