"""
100% LLM-driven analytics
NO hardcoded metric calculations
this service lets the LLM figure out:
-what the user is asking
-which columns are relevant
-what formula to use
-what Python code should run
-whether the final answer looks valid
Works on ANY domain
"""
import pandas as pd
import numpy as np
from typing import Dict, Any
from app.services.llm_service import llm_service
import json
import logging

logger = logging.getLogger(__name__)

class AnalyticsService:
    """Pure LLM-driven analytics engine"""

    async def calculate_metric(
        self,
        metric_query: str,
        df: pd.DataFrame,
        schema_understanding: Dict
    ) -> Dict[str, Any]:
        """
        Let LLM figure out how to calculate ANY metric
        """
        logger.info(f"Analytics query: {metric_query}")

        # Step 1: Ask LLM to create calculation plan
        calc_plan = await self.create_calculation_plan(
            metric_query,
            df,
            schema_understanding
        )

        logger.info(f"Calculation plan: {calc_plan.get('method', 'unknown')}")

        # Step 2: Let LLM generate Python code to calculate
        result = await self.execute_calculation(calc_plan, df)

        # Step 3: Validate result
        validated = await self.validate_calculation(
            result,
            metric_query,
            calc_plan
        )

        return validated

    async def create_calculation_plan(
        self,
        metric_query: str,
        df: pd.DataFrame,
        schema_understanding: Dict
    ) -> Dict:
        """Ask LLM how to calculate this metric"""

        columns_info = schema_understanding.get('column_semantics', {})
        sample_data = df.head(5).to_dict('records')

        # Get numeric columns with stats
        numeric_cols = df.select_dtypes(include=['number']).columns.tolist()
        stats = {}
        for col in numeric_cols[:15]:
            stats[col] = {
                "count": int(df[col].count()),
                "sum": float(df[col].sum()),
                "mean": float(df[col].mean()),
                "min": float(df[col].min()),
                "max": float(df[col].max())
            }

        prompt = f"""
User wants to calculate: "{metric_query}"

Dataset info:
- Domain: {schema_understanding.get('domain', 'unknown')}
- Total rows: {len(df)}
- Columns: {list(df.columns)}

Column meanings:
{json.dumps(columns_info, indent=2)}

Numeric columns with statistics:
{json.dumps(stats, indent=2)}

Sample data (first 5 rows):
{json.dumps(sample_data, indent=2)}

Create a calculation plan:

{{
  "feasible": true/false,
  "reason": "why feasible or not",
  "method": "sum|average|count|ratio|percentage|growth|custom",
  "columns_needed": ["list of column names"],
  "calculation_description": "plain English description of calculation",
  "expected_result_type": "single_number|multiple_numbers|breakdown",
  "python_formula": "Python code to calculate (assign to 'result' variable)",
  "confidence": 0.0-1.0
}}

Python formula requirements:
- Use pandas syntax: df['column_name']
- Store final answer in 'result' variable
- Handle NaN values safely
- Use .sum(), .mean(), .count(), etc.
- Example: result = df['amount'].sum()

CRITICAL:
- Use EXACT column names from the data
- Base calculation on actual data structure
- Return ONLY valid JSON
"""

        try:
            response = await llm_service.generate(prompt)
            cleaned = self.clean_json(response)
            plan = json.loads(cleaned)
            return plan
        except Exception as e:
            logger.error(f"Calculation plan error: {e}")
            return {
                "feasible": False,
                "reason": f"Error creating plan: {str(e)}",
                "method": "unknown",
                "confidence": 0.0
            }

    async def execute_calculation(
        self,
        plan: Dict,
        df: pd.DataFrame
    ) -> Any:
        """Execute the LLM-generated calculation"""

        if not plan.get('feasible', False):
            return {
                "error": plan.get('reason', 'Calculation not feasible'),
                "value": None
            }

        python_formula = plan.get('python_formula', '')

        if not python_formula:
            return {
                "error": "No calculation formula provided",
                "value": None
            }

        try:
            # Clean the code
            code = self.clean_python_code(python_formula)

            logger.info(f"Executing code: {code}")

            # Execute in safe context
            local_vars = {
                'df': df,
                'pd': pd,
                'np': np,
                'result': None
            }

            # #65 — AST validation before exec(). This path had NO validation
            # unlike the gateway sandbox. _ast_validate blocks imports, dunders,
            # eval/exec calls, and unbounded loops before the code runs.
            try:
                from app.services.pandas_code_engine import _ast_validate as _av65
                _safe65, _reason65 = _av65(code)
                if not _safe65:
                    logger.warning("analytics_service: exec blocked by AST validator: %s", _reason65)
                    raise ValueError(f"Generated code failed safety check: {_reason65}")
            except ImportError:
                pass  # pandas_code_engine unavailable — proceed with reduced protection

            exec(code, {'__builtins__': {}}, local_vars)

            result = local_vars.get('result')

            # Clean result
            if isinstance(result, (np.integer, np.int64)):
                result = int(result)
            elif isinstance(result, (np.floating, np.float64)):
                if np.isnan(result) or np.isinf(result):
                    result = None
                else:
                    result = float(result)
            elif isinstance(result, pd.Series):
                result = result.to_dict()
            elif isinstance(result, pd.DataFrame):
                result = result.to_dict('records')

            return {
                "value": result,
                "method": plan.get('method'),
                "columns_used": plan.get('columns_needed', [])
            }

        except Exception as e:
            logger.error(f"Calculation execution error: {e}")
            return {
                "error": str(e),
                "value": None
            }

    async def validate_calculation(
        self,
        result: Dict,
        metric_query: str,
        plan: Dict
    ) -> Dict:
        """Validate the calculation result"""

        if 'error' in result:
            return {
                "metric": metric_query,
                "value": None,
                "error": result['error'],
                "success": False,
                "confidence": 0.0
            }

        value = result.get('value')

        # Ask LLM to validate
        prompt = f"""
User asked: "{metric_query}"

Calculation method: {plan.get('method', 'unknown')}
Calculation description: {plan.get('calculation_description', 'N/A')}

Result: {value}

Is this result reasonable and correct?

Return JSON:
{{
  "is_valid": true/false,
  "reasoning": "why valid or invalid",
  "confidence": 0.0-1.0,
  "formatted_answer": "human-friendly answer with units/context"
}}

Return ONLY valid JSON.
"""

        try:
            response = await llm_service.generate(prompt)
            cleaned = self.clean_json(response)
            validation = json.loads(cleaned)

            return {
                "metric": metric_query,
                "value": value,
                "raw_value": value,
                "formatted_answer": validation.get('formatted_answer', str(value)),
                "method": result.get('method'),
                "columns_used": result.get('columns_used', []),
                "success": validation.get('is_valid', True),
                "confidence": validation.get('confidence', 0.7),
                "validation": validation
            }

        except Exception as e:
            logger.error(f"Validation error: {e}")
            return {
                "metric": metric_query,
                "value": value,
                "raw_value": value,
                "formatted_answer": str(value),
                "success": True,
                "confidence": 0.6
            }

    def clean_python_code(self, code: str) -> str:
        """Clean Python code from LLM response"""
        cleaned = code.strip()

        # Remove markdown code blocks
        if cleaned.startswith('```python'):
            cleaned = cleaned[9:]
        elif cleaned.startswith('```'):
            cleaned = cleaned[3:]

        if cleaned.endswith('```'):
            cleaned = cleaned[:-3]

        return cleaned.strip()

    def clean_json(self, response: str) -> str:
        """Clean JSON from LLM response"""
        cleaned = response.strip()
        if cleaned.startswith('```json'):
            cleaned = cleaned[7:]
        if cleaned.startswith('```'):
            cleaned = cleaned[3:]
        if cleaned.endswith('```'):
            cleaned = cleaned[:-3]
        return cleaned.strip()

analytics_service = AnalyticsService()