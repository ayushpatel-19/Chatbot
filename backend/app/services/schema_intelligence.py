#Builds advanced metrics about the schema to help the LLM.
import re
import json
import logging
from typing import Dict, List, Optional, Tuple, Any
from dataclasses import dataclass, field, asdict
import pandas as pd
import numpy as np

logger = logging.getLogger(__name__)


# ── Column semantic role inference ───────────────────────────────────────────

def _infer_role(col: str, df: pd.DataFrame) -> str:
    """
    Infer semantic role from statistics + column name signals.
    Handles object, StringArray, numpy dtypes.
    Roles: ENTITY_ID | PERSON_NAME | MEASURE | DATE | CATEGORY | FLAG | GEO | TEXT
    """
    series     = df[col]
    # Normalise: split camelCase, replace separators with spaces
    col_spaced = re.sub(r"([a-z])([A-Z])", r"\1 \2", col)
    col_low    = col_spaced.lower().replace("_", " ").replace("-", " ").strip()
    n_rows     = max(len(series.dropna()), 1)
    n_unique   = series.nunique()
    uniq_ratio = n_unique / n_rows
    non_null   = series.dropna()

    is_text = (
        series.dtype == object
        or pd.api.types.is_string_dtype(series)
        or str(series.dtype) == "string"
    )

    # 1. Datetime detection
    if pd.api.types.is_datetime64_any_dtype(series):
        return "DATE"
    if is_text and n_rows > 0:
        sample = non_null.astype(str).head(30).tolist()
        date_hits = sum(
            1 for v in sample
            if re.search(r"\d{4}[-/]\d{2}[-/]\d{2}", v)
            or re.search(r"\d{2}[-/]\d{2}[-/]\d{4}", v)
            or re.search(r"\d{4}-\d{2}-\d{2}T", v)
        )
        if date_hits > len(sample) * 0.6:
            return "DATE"

    # 2. Column name signals
    _ID_SIGNALS = (
        " id", "id ", "_id", " key", "key ", "serial", "uuid", "guid",
        "zip code", "postal", "phone", "mobile", "account id", "customer id",
        "device id", "merchant id", "transaction id", "order id", "user id",
        "reference", "ref no", "ref num", " code", "ip address", "ip addr",
        "position", "longitude", "latitude", "coordinates",
    )
    # Also catch trailing "ID" from camelCase split: "AccountID" → "Account ID"
    if col_low.endswith(" id") or col_low.endswith(" key"):
        if pd.api.types.is_numeric_dtype(series) or (is_text and uniq_ratio > 0.4):
            return "ENTITY_ID"
    if any(sig in col_low for sig in _ID_SIGNALS):
        if pd.api.types.is_numeric_dtype(series) or (is_text and uniq_ratio > 0.4):
            return "ENTITY_ID"

    _AMT_SIGNALS = (
        "amount", "amt", "value", "price", "cost", "revenue", "income",
        "salary", "wage", "fee", "tax", "balance", "deposit", "withdraw",
        "payment", "charge", "total", "gross", "net", "earning",
        "credit card", "bank loan", "bank deposit", "saving", "lending",
        "superannuation", "insurance", "premium", "interest", "estimated income",
    )
    if any(sig in col_low for sig in _AMT_SIGNALS):
        if pd.api.types.is_numeric_dtype(series):
            return "MEASURE"

    _NAME_SIGNALS = (
        "first name", "last name", "full name", "firstname", "lastname",
        "fullname", "surname", "employee name", "contact name",
    )
    if any(sig in col_low for sig in _NAME_SIGNALS):
        return "PERSON_NAME"

    # 3. Numeric columns
    if pd.api.types.is_numeric_dtype(series):
        # High-uniqueness integer → ID
        if uniq_ratio > 0.85 and pd.api.types.is_integer_dtype(series):
            return "ENTITY_ID"
        # Low-cardinality numeric: check for known measure signals FIRST
        # so Age/Rating/Score are not wrongly classified as FLAG
        _MEASURE_SIGNALS = ("age", "duration", "days", "hours", "minutes", "attempts",
                             "rating", "score", "weight", "height", "year",
                             "count", "quantity", "qty", "num")
        if any(sig in col_low for sig in _MEASURE_SIGNALS):
            return "MEASURE"
        # True flags: binary or very low integer cardinality with no measure signals
        if n_unique <= 5 and pd.api.types.is_integer_dtype(series):
            return "FLAG"
        return "MEASURE"

    # 4. Text columns
    if is_text:
        if n_unique == 2:
            return "FLAG"

        # Column name signals that override everything else for text columns
        # These must come before pattern matching
        _TEXT_NAME_SIGNALS = ("narration", "description", "remarks", "notes",
                               "comment", "details", "narrative", "memo",
                               "message", "subject", "narrative")
        if any(sig in col_low for sig in _TEXT_NAME_SIGNALS):
            return "TEXT"

        # ID signals in column name → ENTITY_ID even for low-cardinality columns
        # (includes ip address, reference etc. added to _ID_SIGNALS above)
        if col_low.endswith(" id") or col_low.endswith(" key"):
            return "ENTITY_ID"
        if any(sig in col_low for sig in ("ip address", "ip addr", "mac address",
                                           "reference", "ref no")):
            return "ENTITY_ID"

        # Check value patterns for ID detection
        sample_check = non_null.astype(str).head(30).tolist()
        id_pat = re.compile(r"^[A-Za-z]{0,5}\d{3,}$|^[A-F0-9-]{8,}$|^\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}$")
        id_hits = sum(1 for v in sample_check if id_pat.match(v.strip()))
        if id_hits > len(sample_check) * 0.7:
            return "ENTITY_ID"

        if n_unique <= 50:
            sample_vals = non_null.astype(str).head(100).tolist()
            geo_col_signals = ("city", "state", "country", "region", "province",
                               "location", "county", "district", "territory", "area",
                               "town", "village", "suburb", "borough", "parish")
            col_suggests_geo = any(sig in col_low for sig in geo_col_signals)

            if col_suggests_geo:
                # For geographic column names: accept Title Case words (cities, states)
                geo_pat = re.compile(r"^[A-Z][a-zA-Z]+(?:[ -][A-Z][a-zA-Z]+)*$")
                geo_hits = sum(1 for v in sample_vals if geo_pat.match(v.strip()))
                if geo_hits > len(sample_vals) * 0.6:
                    return "GEO"
            # For all other columns: only multi-word Title Case → GEO
            # Single words like "Active", "Manager" are CATEGORY not GEO
            return "CATEGORY"

        if uniq_ratio > 0.7:
            sample_vals = non_null.astype(str).head(50).tolist()
            name_pat = re.compile(r"^[A-Z][a-z]+(?: [A-Z][a-z]+){0,3}$")
            name_hits = sum(1 for v in sample_vals if name_pat.match(v.strip()))
            if name_hits > len(sample_vals) * 0.5:
                return "PERSON_NAME"
            id_hits2 = sum(1 for v in sample_vals if id_pat.match(v.strip()))
            if id_hits2 > len(sample_vals) * 0.5:
                return "ENTITY_ID"
            return "TEXT"

        return "CATEGORY"

    return "TEXT"


# ── Data classes ─────────────────────────────────────────────────────────────

@dataclass
class ColumnProfile:
    """Complete semantic profile of a single column."""
    name: str
    dtype: str
    role: str
    n_rows: int
    n_unique: int
    null_pct: float
    sample_values: List[str]
    description: str = ""
    unit: str = ""
    min_val: Optional[float] = None
    max_val: Optional[float] = None
    mean_val: Optional[float] = None
    top_categories: List[str] = field(default_factory=list)
    is_potential_join_key: bool = False
    semantic_tags: List[str] = field(default_factory=list)


@dataclass
class DatasetSchema:
    """Complete semantic schema for one dataset."""
    name: str
    n_rows: int
    n_cols: int
    inferred_domain: str = ""
    purpose: str = ""
    columns: Dict[str, ColumnProfile] = field(default_factory=dict)
    primary_entity: str = ""
    time_column: Optional[str] = None
    id_columns: List[str] = field(default_factory=list)
    measure_columns: List[str] = field(default_factory=list)
    category_columns: List[str] = field(default_factory=list)


def profile_column(col: str, df: pd.DataFrame) -> ColumnProfile:
    """Create a complete semantic profile for one column."""
    series   = df[col]
    n_rows   = len(series)
    n_unique = series.nunique()
    null_pct = round(series.isna().mean() * 100, 1)
    role     = _infer_role(col, df)

    profile = ColumnProfile(
        name=col,
        dtype="numeric" if pd.api.types.is_numeric_dtype(series) else "text",
        role=role,
        n_rows=n_rows,
        n_unique=n_unique,
        null_pct=null_pct,
        sample_values=series.dropna().astype(str).head(5).tolist(),
    )

    if pd.api.types.is_numeric_dtype(series):
        nums = pd.to_numeric(series, errors="coerce").dropna()
        if len(nums) > 0:
            profile.min_val  = float(nums.min())
            profile.max_val  = float(nums.max())
            profile.mean_val = round(float(nums.mean()), 2)
        profile.dtype = "numeric"

    if role in ("CATEGORY", "FLAG"):
        profile.top_categories = (
            series.dropna().astype(str).value_counts().head(10).index.tolist()
        )

    tags = []
    if role == "MEASURE" and profile.max_val and profile.max_val > 0:
        tags.append("quantitative")
    if role == "DATE":
        tags.append("temporal")
    if role in ("GEO", "ENTITY_ID") and n_unique > 10:
        tags.append("geographic" if role == "GEO" else "identifier")
    if role == "CATEGORY" and n_unique <= 5:
        tags.append("flag-like")
    profile.semantic_tags = tags

    profile.is_potential_join_key = (
        role in ("ENTITY_ID", "PERSON_NAME") and n_unique > 10
    )
    return profile



def build_dataset_schema(name: str, df: pd.DataFrame) -> DatasetSchema:
    """
    Build complete schema for a dataset. Fast — no LLM calls.
    LLM descriptions are added later via enrich_with_llm().
    """
    schema = DatasetSchema(name=name, n_rows=len(df), n_cols=len(df.columns))

    for col in df.columns:
        cp = profile_column(col, df)
        schema.columns[col] = cp
        if cp.role == "ENTITY_ID":
            schema.id_columns.append(col)
        elif cp.role == "MEASURE":
            schema.measure_columns.append(col)
        elif cp.role in ("CATEGORY", "FLAG"):
            schema.category_columns.append(col)
        elif cp.role == "DATE" and schema.time_column is None:
            schema.time_column = col

    # Infer domain from column role distribution — no rules
    n_measures = len(schema.measure_columns)
    n_categories = len(schema.category_columns)
    n_ids = len(schema.id_columns)
    has_time = schema.time_column is not None

    if n_measures > 3 and has_time:
        schema.inferred_domain = "time-series analytics"
    elif n_measures > 2 and n_ids > 1:
        schema.inferred_domain = "transactional"
    elif n_ids > 2 and n_measures <= 2:
        schema.inferred_domain = "entity/master data"
    elif n_categories > n_measures:
        schema.inferred_domain = "categorical/demographic"
    else:
        schema.inferred_domain = "mixed"

    return schema


async def enrich_with_llm(schema: DatasetSchema, llm_service) -> DatasetSchema:
    """
    Use LLM to generate human-readable descriptions for columns and dataset.
    This is called ONCE at ingestion time and cached — not at query time.
    """
    # Build compact summary for LLM
    col_summary = []
    for col, cp in schema.columns.items():
        if cp.role == "MEASURE":
            desc = f"{col} [numeric, {cp.min_val}–{cp.max_val}]"
        elif cp.role == "CATEGORY":
            desc = f"{col} [category: {', '.join(cp.top_categories[:4])}]"
        elif cp.role == "DATE":
            desc = f"{col} [datetime]"
        elif cp.role == "ENTITY_ID":
            desc = f"{col} [ID, {cp.n_unique} unique, e.g. {cp.sample_values[:2]}]"
        else:
            desc = f"{col} [{cp.role.lower()}, e.g. {cp.sample_values[:2]}]"
        col_summary.append(desc)

    prompt = f"""Dataset: {schema.name!r} ({schema.n_rows} rows, {schema.n_cols} columns)
Inferred domain: {schema.inferred_domain}

Columns:
{chr(10).join(f'  - {c}' for c in col_summary)}

Return ONLY valid JSON (no markdown):
{{
  "dataset_purpose": "one sentence: what this dataset contains",
  "primary_entity": "the main real-world entity (e.g. customer, transaction, product)",
  "column_descriptions": {{
    "ColumnName": "plain English description (max 10 words)",
    ...
  }}
}}

Be concise. Do not invent data not visible in the column list."""

    try:
        response = await llm_service.generate(
            prompt,
            system_prompt="You are a data documentation expert. Return only valid JSON.",
            max_tokens=800,
            timeout=120,
        )
        cleaned = re.sub(r'```\w*', '', response).strip().strip('`').strip()
        m = re.search(r'\{.*\}', cleaned, re.DOTALL)
        if m:
            data = json.loads(m.group(0))
            schema.purpose = data.get("dataset_purpose", "")
            schema.primary_entity = data.get("primary_entity", "")
            col_descs = data.get("column_descriptions", {})
            for col, desc in col_descs.items():
                if col in schema.columns:
                    schema.columns[col].description = desc
    except Exception as e:
        logger.warning(f"LLM schema enrichment failed for {schema.name}: {e}")

    return schema


# ══════════════════════════════════════════════════════════════════════════════
#  QUERY-TIME SCHEMA CONTEXT BUILDER
#  Builds the richest possible context for the query planner LLM
# ══════════════════════════════════════════════════════════════════════════════

def build_query_context(schemas: Dict[str, DatasetSchema]) -> str:
    """
    Assemble compact, information-dense schema context for query planning.
    This is what goes into the LLM prompt — must be accurate and concise.
    """
    lines = []

    for name, schema in schemas.items():
        purpose = f" — {schema.purpose}" if schema.purpose else ""
        lines.append(f"\n## DATASET: {name!r} ({schema.n_rows:,} rows){purpose}")
        if schema.primary_entity:
            lines.append(f"   Primary entity: {schema.primary_entity}")
        if schema.time_column:
            lines.append(f"   Time column: {schema.time_column}")

        # Group columns by role for readability
        role_groups: Dict[str, List[str]] = {}
        for col, cp in schema.columns.items():
            role_groups.setdefault(cp.role, []).append((col, cp))

        role_order = ["ENTITY_ID", "PERSON_NAME", "DATE", "MEASURE", "CATEGORY", "GEO", "FLAG", "TEXT"]
        for role in role_order:
            if role not in role_groups:
                continue
            for col, cp in role_groups[role]:
                parts = [f"  {col} [{role}]"]
                if cp.description:
                    parts.append(f"→ {cp.description}")
                if role == "MEASURE" and cp.min_val is not None:
                    parts.append(f"range: {cp.min_val:.0f}–{cp.max_val:.0f}, avg: {cp.mean_val:.0f}")
                elif role == "CATEGORY" and cp.top_categories:
                    parts.append(f"values: {', '.join(str(v) for v in cp.top_categories[:5])}")
                elif role == "ENTITY_ID":
                    parts.append(f"{cp.n_unique} unique, e.g. {cp.sample_values[:2]}")
                elif role == "DATE":
                    parts.append(f"e.g. {cp.sample_values[:1]}")
                lines.append("  " + " | ".join(parts))

    return "\n".join(lines)


# ══════════════════════════════════════════════════════════════════════════════
#  SCHEMA ONTOLOGY — cross-dataset concept linking
# ══════════════════════════════════════════════════════════════════════════════

class SchemaOntology:
    """
    Maintains a concept graph linking semantically equivalent columns
    across different datasets. No rules — similarity computed from
    column names + data characteristics.

    Example:
      CustomerID (transactions) ↔ CustID (demographics) ↔ ClientCode (institutions)
      All represent the same concept: "customer identifier"
    """

    def __init__(self):
        self._concepts: Dict[str, List[Dict]] = {}  # concept_name → [{"dataset", "column", "confidence"}]

    def build(self, schemas: Dict[str, DatasetSchema]) -> None:
        """Auto-discover concept groups across all datasets."""
        self._concepts = {}
        all_id_cols = []

        for ds_name, schema in schemas.items():
            for col, cp in schema.columns.items():
                if cp.is_potential_join_key:
                    all_id_cols.append({
                        "dataset": ds_name,
                        "column": col,
                        "role": cp.role,
                        "n_unique": cp.n_unique,
                        "sample": cp.sample_values[:3],
                        "normalized_name": _normalize(col),
                    })

        # Group by normalized name similarity
        grouped = []
        used = set()
        for i, col_a in enumerate(all_id_cols):
            if i in used:
                continue
            group = [col_a]
            used.add(i)
            for j, col_b in enumerate(all_id_cols):
                if j in used or i == j:
                    continue
                if col_a["dataset"] == col_b["dataset"]:
                    continue
                sim = _name_sim(col_a["normalized_name"], col_b["normalized_name"])
                if sim > 0.6:
                    group.append(col_b)
                    used.add(j)
            if len(group) > 1:
                grouped.append(group)

        for group in grouped:
            # Concept name = the most descriptive column name in the group
            concept_name = max(group, key=lambda x: len(x["column"]))["column"].lower()
            self._concepts[concept_name] = [
                {"dataset": c["dataset"], "column": c["column"], "confidence": 0.8}
                for c in group
            ]

    def get_equivalent_columns(self, concept: str) -> List[Dict]:
        """Find all dataset-column pairs for a concept."""
        return self._concepts.get(concept.lower(), [])

    def get_join_hint(self, ds_a: str, ds_b: str) -> Optional[Tuple[str, str]]:
        """Get join columns for two datasets from the ontology."""
        for concept, columns in self._concepts.items():
            ds_map = {c["dataset"]: c["column"] for c in columns}
            if ds_a in ds_map and ds_b in ds_map:
                return (ds_map[ds_a], ds_map[ds_b])
        return None

    def to_context_string(self) -> str:
        """Format for LLM prompt."""
        if not self._concepts:
            return ""
        lines = ["\n## CROSS-DATASET RELATIONSHIPS (join keys):"]
        for concept, cols in self._concepts.items():
            pairs = " ↔ ".join(f"{c['dataset']}.{c['column']}" for c in cols)
            lines.append(f"  {concept}: {pairs}")
        return "\n".join(lines)


def _normalize(col: str) -> str:
    return re.sub(r'[_\-\s]+', '', col.lower())


def _name_sim(a: str, b: str) -> float:
    if a == b:
        return 1.0
    if a in b or b in a:
        return 0.8
    from difflib import SequenceMatcher
    return SequenceMatcher(None, a, b).ratio()


# ══════════════════════════════════════════════════════════════════════════════
#  SCHEMA INTELLIGENCE SERVICE — singleton coordinating everything above
# ══════════════════════════════════════════════════════════════════════════════

class SchemaIntelligenceService:
    """
    Manages schema understanding for all loaded datasets.
    Called at ingestion time to build semantic profiles.
    Called at query time to provide LLM context.
    """

    def __init__(self):
        self._schemas: Dict[str, DatasetSchema] = {}
        self._ontology = SchemaOntology()
        self._llm = None

    def set_llm(self, llm_service) -> None:
        self._llm = llm_service

    async def register_dataset(self, name: str, df: pd.DataFrame) -> DatasetSchema:
        """
        Register a new dataset. Builds schema synchronously,
        enriches with LLM descriptions asynchronously.
        """
        schema = build_dataset_schema(name, df)
        if self._llm is not None:
            try:
                schema = await enrich_with_llm(schema, self._llm)
            except Exception as e:
                logger.warning(f"Schema enrichment skipped for {name}: {e}")
        self._schemas[name] = schema
        self._ontology.build(self._schemas)
        logger.info(f"✅ Schema registered: {name!r} ({schema.n_rows} rows, domain={schema.inferred_domain!r})")
        return schema

    def get_schema(self, name: str) -> Optional[DatasetSchema]:
        return self._schemas.get(name)

    def build_planner_context(self) -> str:
        """
        Build the complete schema context for the LLM query planner.
        Includes column descriptions, roles, value ranges + ontology relationships.
        """
        col_context = build_query_context(self._schemas)
        onto_context = self._ontology.to_context_string()
        return col_context + onto_context

    def get_measure_columns(self, dataset_name: str) -> List[str]:
        schema = self._schemas.get(dataset_name)
        return schema.measure_columns if schema else []

    def get_time_column(self, dataset_name: str) -> Optional[str]:
        schema = self._schemas.get(dataset_name)
        return schema.time_column if schema else None

    def get_domain(self, dataset_name: str) -> str:
        schema = self._schemas.get(dataset_name)
        return schema.inferred_domain if schema else "unknown"

    def data_quality_score(self, dataset_name: str) -> Dict:
        """Quick data quality assessment for a dataset."""
        schema = self._schemas.get(dataset_name)
        if not schema:
            return {"score": 0, "issues": ["Dataset not registered"]}

        issues = []
        score = 100

        # Check null rates
        high_null_cols = [
            col for col, cp in schema.columns.items()
            if cp.null_pct > 30
        ]
        if high_null_cols:
            issues.append(f"High null rate (>30%) in: {', '.join(high_null_cols[:5])}")
            score -= len(high_null_cols) * 3

        # Check for ID columns (should exist in transactional data)
        if schema.inferred_domain == "transactional" and not schema.id_columns:
            issues.append("No ID/key columns detected — joins may be unreliable")
            score -= 15

        # Check for time column
        if schema.inferred_domain == "time-series analytics" and not schema.time_column:
            issues.append("Time-series domain but no date column detected")
            score -= 20

        return {
            "score": max(score, 0),
            "issues": issues,
            "domain": schema.inferred_domain,
            "join_ready": len(schema.id_columns) > 0,
        }


schema_intelligence = SchemaIntelligenceService()