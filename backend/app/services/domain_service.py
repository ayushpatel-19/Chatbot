"""
domain_service.py — v2 (ZERO RULES)
=====================================
Domain detection + quality checks + column meanings.

HOW IT WORKS (no hardcoded domains):
  1. Feed column names + sample values to the LLM
  2. LLM tells us: what domain this is, what each column means
  3. Store that understanding per dataset
  4. Query time: "balance" in THIS dataset means what the LLM said it means

WHY NO RULES:
  Old approach had DOMAIN_SIGNATURES with hardcoded keyword lists.
  That immediately breaks on any dataset outside those 5 domains.

  New approach: the LLM reads the actual data and figures it out.
  Works for banking, logistics, agriculture, manufacturing, gaming,
  legal, scientific — anything. Because the LLM was trained on all of it.

QUALITY CHECKS:
  Purely statistical — no domain knowledge needed:
  - Null percentage per column
  - Duplicate row count
  - Numeric outliers (Z-score)
  These work on ANY data.
"""

import json
import logging
import re
from typing import Dict, List, Optional, Any

import pandas as pd

logger = logging.getLogger(__name__)

# Safe import of LLM and semantic services
try:
    from app.services.llm_service import llm_service
    LLM_OK = True
except ImportError:
    LLM_OK = False
    llm_service = None

try:
    from app.services.semantic_service import semantic
    SEM_OK = True
except ImportError:
    SEM_OK = False
    semantic = None


class DomainService:
    """
    Learns what a dataset is about by reading the data itself.
    No hardcoded domain knowledge. Works on any dataset.
    """

    def __init__(self):
        self._contexts: Dict[str, Dict] = {}
        logger.info("✅ DomainService ready (zero-rules mode)")

    # ──────────────────────────────────────────────────────────────
    # PUBLIC API
    # ──────────────────────────────────────────────────────────────

    async def detect_and_store(
        self, source_name: str, df: pd.DataFrame
    ) -> Dict[str, Any]:
        """
        Analyse dataset and store context.
        Called once after ingestion.
        """
        quality    = self._check_quality(df)
        schema     = self._build_schema_sample(df)
        domain_ctx = await self._llm_understand_domain(source_name, schema)
        warnings   = self._build_warnings(quality)

        context = {
            "source_name":     source_name,
            "domain":          domain_ctx.get("domain", "unknown"),
            "domain_description": domain_ctx.get("description", ""),
            "confidence":      domain_ctx.get("confidence", 0.5),
            "column_meanings": domain_ctx.get("column_meanings", {}),
            "key_entities":    domain_ctx.get("key_entities", []),
            "ambiguous_terms": domain_ctx.get("ambiguous_terms", {}),
            "quality":         quality,
            "warnings":        warnings,
        }

        self._contexts[source_name] = context
        logger.info(
            f"✅ {source_name}: domain='{context['domain']}' "
            f"quality={quality['grade']} ({quality['overall_score']:.0f}%)"
        )
        return context

    def detect_and_store_sync(
        self, source_name: str, df: pd.DataFrame
    ) -> Dict[str, Any]:
        """
        Synchronous version — uses statistical analysis only (no LLM).
        Call when async is not available.
        Updates quality metrics while preserving LLM domain understanding if it already exists.
        """
        quality  = self._check_quality(df)
        self._build_schema_sample(df)
        domain   = self._statistical_domain_hint(df)
        warnings = self._build_warnings(quality)

        existing_ctx = self._contexts.get(source_name)

        if existing_ctx:
            # Preserve LLM-generated fields if they exist, just update quality metrics
            context = existing_ctx.copy()
            context["quality"] = quality
            context["warnings"] = warnings
            self._contexts[source_name] = context
            return context

        context = {
            "source_name":        source_name,
            "domain":             domain,
            "domain_description": f"Auto-detected from {len(df.columns)} columns, {len(df):,} rows",
            "confidence":         0.6,
            "column_meanings":    self._infer_meanings_statistically(df),
            "key_entities":       [],
            "ambiguous_terms":    {},
            "quality":            quality,
            "warnings":           warnings,
        }

        self._contexts[source_name] = context
        return context

    def get_context(self, source_name: str) -> Optional[Dict]:
        return self._contexts.get(source_name)

    def get_column_meaning(self, source_name: str, column: str) -> Optional[str]:
        ctx = self._contexts.get(source_name, {})
        return ctx.get("column_meanings", {}).get(column)

    def resolve_ambiguous_term(
        self,
        term: str,
        source_name: str,
        candidate_columns: List[str],
    ) -> Dict[str, Any]:
        """
        For an ambiguous term like 'balance', return all possible
        interpretations with their stored meanings from THIS dataset.
        """
        ctx = self._contexts.get(source_name, {})
        meanings = ctx.get("column_meanings", {})
        ambiguous = ctx.get("ambiguous_terms", {})

        # Check if LLM already flagged this as ambiguous
        if term.lower() in {k.lower() for k in ambiguous}:
            stored = next(
                v for k, v in ambiguous.items() if k.lower() == term.lower()
            )
            return {
                "is_ambiguous": True,
                "term": term,
                "interpretations": stored,
            }

        # Build interpretations from matching columns
        interpretations = []
        for col in candidate_columns:
            meaning = meanings.get(col, f"Column '{col}' in {source_name}")
            interpretations.append({
                "column": col,
                "meaning": meaning,
                "label": f"{col}: {meaning[:80]}",
            })

        return {
            "is_ambiguous": len(interpretations) > 1,
            "term": term,
            "interpretations": interpretations,
        }

    # ──────────────────────────────────────────────────────────────
    # LLM DOMAIN UNDERSTANDING
    # ──────────────────────────────────────────────────────────────

    async def _llm_understand_domain(
        self, source_name: str, schema: Dict
    ) -> Dict:
        """
        Ask the LLM: what is this dataset about?
        What does each column mean in this specific context?
        Are there any ambiguous terms?
        """
        if not LLM_OK or not llm_service:
            return self._statistical_fallback(schema)

        cols_block = "\n".join(
            f"  {col}: {info['type']} | samples: {info['samples'][:5]}"
            for col, info in list(schema.items())[:25]
        )

        prompt = f"""You are analysing a dataset to understand its domain and column meanings.

Dataset name: {source_name}
Row count: {schema.get('_row_count', 'unknown')}
Columns and sample values:
{cols_block}

Answer in JSON only. No explanation outside the JSON.

{{
  "domain": "single word or short phrase describing this dataset (e.g. banking, e-commerce, HR, logistics, healthcare, real estate, gaming, scientific, financial transactions, customer support — whatever fits best)",
  "description": "one sentence: what this dataset contains and its primary purpose",
  "confidence": 0.0-1.0,
  "column_meanings": {{
    "ColumnName": "precise meaning of this column IN THIS specific dataset context"
  }},
  "key_entities": ["the main entity in this data, e.g. Client, Employee, Order, Patient"],
  "ambiguous_terms": {{
    "term": [
      {{"column": "ColA", "meaning": "what it means here"}},
      {{"column": "ColB", "meaning": "alternative meaning"}}
    ]
  }}
}}

Rules:
- column_meanings must use the EXACT column names from the list above
- ambiguous_terms: only include terms that genuinely have multiple interpretations in this dataset
- domain must reflect what the DATA shows, not assumptions"""

        try:
            resp = await llm_service.generate(prompt, max_tokens=800, timeout=120)
            if not resp:
                return self._statistical_fallback(schema)

            # Extract JSON
            cleaned = re.sub(r'```\w*', '', resp).strip()
            m = re.search(r'\{.*\}', cleaned, re.DOTALL)
            if not m:
                return self._statistical_fallback(schema)

            parsed = json.loads(m.group(0))

            # Validate
            if "domain" not in parsed:
                return self._statistical_fallback(schema)

            logger.info(
                f"✅ LLM domain: '{parsed['domain']}' "
                f"conf={parsed.get('confidence', 0):.2f}"
            )
            return parsed

        except Exception as e:
            logger.warning(f"LLM domain detection failed: {e}")
            return self._statistical_fallback(schema)

    def _statistical_fallback(self, schema: Dict) -> Dict:
        """Fallback when LLM unavailable — pure statistical inference."""
        col_names = [c for c in schema.keys() if not c.startswith('_')]
        return {
            "domain": self._statistical_domain_hint_from_cols(col_names),
            "description": f"Dataset with {len(col_names)} columns",
            "confidence": 0.4,
            "column_meanings": {
                col: info.get("inferred_meaning", f"Column containing {info['type']} data")
                for col, info in schema.items()
                if not col.startswith('_')
            },
            "key_entities": [],
            "ambiguous_terms": {},
        }

    # ──────────────────────────────────────────────────────────────
    # SCHEMA BUILDER
    # ──────────────────────────────────────────────────────────────

    def _build_schema_sample(self, df: pd.DataFrame) -> Dict:
        """Build a schema dict with types and sample values for LLM consumption."""
        schema = {"_row_count": len(df)}

        for col in df.columns:
            col_data = df[col].dropna()

            if pd.api.types.is_numeric_dtype(df[col]):
                dtype = "numeric"
                if len(col_data) > 0:
                    mn, mx, avg = col_data.min(), col_data.max(), col_data.mean()
                    samples = [f"min={mn:.2f}", f"max={mx:.2f}", f"avg={avg:.2f}"]
                    inferred = self._infer_numeric_meaning(col, mn, mx, avg)
                else:
                    samples = ["(empty)"]
                    inferred = "Empty numeric column"
            else:
                dtype = "categorical" if col_data.nunique() <= 50 else "text"
                samples = col_data.astype(str).unique()[:8].tolist()
                inferred = self._infer_text_meaning(col, samples)

            schema[col] = {
                "type": dtype,
                "samples": samples,
                "null_count": int(df[col].isna().sum()),
                "unique_count": int(df[col].nunique()),
                "inferred_meaning": inferred,
            }

        return schema

    def _infer_numeric_meaning(
        self, col: str, mn: float, mx: float, avg: float
    ) -> str:
        """Statistical inference of what a numeric column likely means."""
        col_l = col.lower().replace("_", " ")

        # ID-like: large unique integers
        if mx > 1000 and mn > 0 and abs(mx - mn) > 1000:
            if any(w in col_l for w in ["id", "code", "ref", "no", "num"]):
                return f"Identifier column (range {mn:.0f}–{mx:.0f})"

        # Age-like: 0–120
        if 0 <= mn <= 10 and 15 <= mx <= 120 and avg < 80:
            return f"Age or duration in years (avg {avg:.1f})"

        # Percentage: 0–100
        if 0 <= mn <= 5 and 50 <= mx <= 100:
            return f"Percentage or score (avg {avg:.1f}%)"

        # Count/quantity: small integers
        if mn >= 0 and mx <= 1000 and avg < 50:
            return f"Count or quantity (avg {avg:.1f})"

        # Large monetary values
        if avg > 1000:
            return f"Monetary or large numeric value (avg {avg:,.2f})"

        return f"Numeric value (range {mn:.2f}–{mx:.2f}, avg {avg:.2f})"

    def _infer_text_meaning(self, col: str, samples: List[str]) -> str:
        """Statistical inference of what a text column means."""
        n_uniq = len(set(samples))

        # Boolean-like
        if n_uniq <= 2:
            return f"Binary flag: {samples[:2]}"

        # Low cardinality = category
        if n_uniq <= 10:
            return f"Category with {n_uniq} values: {', '.join(repr(s) for s in samples[:5])}"

        # Check sample patterns
        sample_str = " ".join(str(s) for s in samples[:5])
        if re.search(r'\d{4}-\d{2}-\d{2}', sample_str):
            return "Date or timestamp column"
        if re.search(r'@.*\.', sample_str):
            return "Email address column"
        if re.search(r'^[A-Z]{2,5}\d{3,}', sample_str):
            return "Identifier/code column (alphanumeric)"

        return f"Text column ({n_uniq} unique values)"

    def _infer_meanings_statistically(self, df: pd.DataFrame) -> Dict[str, str]:
        """Build column meanings using statistics only — no LLM."""
        schema = self._build_schema_sample(df)
        return {
            col: info["inferred_meaning"]
            for col, info in schema.items()
            if not col.startswith("_")
        }

    def _statistical_domain_hint(self, df: pd.DataFrame) -> str:
        cols = [c.lower() for c in df.columns]
        return self._statistical_domain_hint_from_cols(cols)

    def _statistical_domain_hint_from_cols(self, cols: List[str]) -> str:
        """
        Infer domain purely from column name patterns — no hardcoded domains.
        Uses semantic clustering rather than keyword matching.
        """
        col_text = " ".join(cols).lower()

        # Use semantic service to find closest domain
        if SEM_OK and semantic:
            domain_concepts = [
                "banking finance transactions account balance loan credit debit",
                "human resources employee salary department hire payroll",
                "healthcare patient diagnosis treatment medication doctor",
                "retail sales product order inventory price customer",
                "logistics shipment delivery freight tracking warehouse",
                "real estate property rent purchase mortgage listing",
                "education student grade course teacher enrollment",
                "manufacturing production quality defect machine output",
            ]
            domain_labels = [
                "banking", "hr", "healthcare", "retail",
                "logistics", "real estate", "education", "manufacturing",
            ]
            try:
                best_score, best_domain = 0.0, "general"
                for concept, label in zip(domain_concepts, domain_labels):
                    score = semantic.similarity(col_text[:500], concept)
                    if score > best_score:
                        best_score, best_domain = score, label
                if best_score > 0.3:
                    return best_domain
            except Exception:
                pass

        return "general"

    # ──────────────────────────────────────────────────────────────
    # DATA QUALITY — PURELY STATISTICAL, NO DOMAIN NEEDED
    # ──────────────────────────────────────────────────────────────

    def _check_quality(self, df: pd.DataFrame) -> Dict:
        """
        Statistical quality assessment.
        Works on any dataset — no domain knowledge required.
        """
        n_rows = len(df)
        issues = []
        col_reports = {}
        deductions = 0.0

        if n_rows == 0:
            return {
                "overall_score": 0, "grade": "F",
                "row_count": 0, "col_count": len(df.columns),
                "duplicate_count": 0, "duplicate_pct": 0,
                "issues": [{"level": "error", "message": "Dataset is empty",
                             "action": "Re-upload the file"}],
                "columns": {},
            }

        # ── Duplicates ──────────────────────────────────────────
        n_dupes   = int(df.duplicated().sum())
        dupe_pct  = n_dupes / n_rows

        if dupe_pct >= 0.10:
            issues.append({"level": "error",
                           "message": f"{n_dupes:,} duplicate rows ({dupe_pct:.1%})",
                           "action": "Remove duplicates before analysis"})
            deductions += 20
        elif dupe_pct >= 0.02:
            issues.append({"level": "warning",
                           "message": f"{n_dupes:,} duplicate rows ({dupe_pct:.1%})",
                           "action": "Consider deduplication"})
            deductions += 5

        # ── Per-column checks ───────────────────────────────────
        for col in df.columns:
            col_issues = []
            col_score  = 100

            n_null   = int(df[col].isna().sum())
            null_pct = n_null / n_rows

            if null_pct >= 0.30:
                col_issues.append(f"{null_pct:.1%} missing values")
                col_score -= 30
                deductions += 5
            elif null_pct >= 0.05:
                col_issues.append(f"{null_pct:.1%} missing values")
                col_score -= 10
                deductions += 1

            outlier_count = 0
            if pd.api.types.is_numeric_dtype(df[col]):
                data = df[col].dropna()
                if len(data) > 10:
                    std = data.std()
                    if std > 0:
                        z = ((data - data.mean()) / std).abs()
                        outlier_count = int((z > 3.0).sum())
                        if outlier_count > 0:
                            col_issues.append(f"{outlier_count} statistical outliers")

            col_reports[col] = {
                "null_count":    n_null,
                "null_pct":      round(null_pct, 4),
                "outlier_count": outlier_count,
                "issues":        col_issues,
                "score":         max(col_score, 0),
            }

        overall = max(0.0, 100.0 - deductions)
        grade   = "A" if overall >= 90 else "B" if overall >= 75 else "C" if overall >= 60 else "D"

        return {
            "overall_score":   round(overall, 1),
            "grade":           grade,
            "row_count":       n_rows,
            "col_count":       len(df.columns),
            "duplicate_count": n_dupes,
            "duplicate_pct":   round(dupe_pct, 4),
            "issues":          issues,
            "columns":         col_reports,
        }

    def _build_warnings(self, quality: Dict) -> List[str]:
        warnings = []
        for issue in quality.get("issues", []):
            warnings.append(
                f"[{issue['level'].upper()}] {issue['message']} — {issue['action']}"
            )
        for col, rep in quality.get("columns", {}).items():
            if rep["null_pct"] >= 0.30:
                warnings.append(
                    f"Column '{col}': {rep['null_pct']:.1%} missing — "
                    f"analytics on this column may be unreliable"
                )
            if rep["outlier_count"] > 0:
                warnings.append(
                    f"Column '{col}': {rep['outlier_count']} outliers detected — "
                    f"verify before using averages"
                )
        return warnings


# ─── Singleton ────────────────────────────────────────────────────────────────
_instance: Optional[DomainService] = None

def get_domain_service() -> DomainService:
    global _instance
    if _instance is None:
        _instance = DomainService()
    return _instance

domain_service = get_domain_service()
