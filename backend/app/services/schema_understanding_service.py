
# """
# schema_understanding_service.py
# ================================
# Fast, pure-Python schema analysis.
# LLM is NEVER called during ingestion.
# LLM enrichment available as an optional background task.
# """
# import pandas as pd
# import logging
# from typing import Dict, Any

# logger = logging.getLogger(__name__)


# class SchemaUnderstandingService:
#     """Pure Python schema analysis — instant, no LLM, works for ANY domain"""

#     async def analyze_dataframe(
#         self,
#         df: pd.DataFrame,
#         source_name: str
#     ) -> Dict[str, Any]:
#         """
#         Returns schema instantly using pandas statistics.
#         Safe to call synchronously.
#         """
#         # Import here to avoid circular import
#         from app.services.ingestion_service import fast_schema_analysis
#         return fast_schema_analysis(df, source_name)

#     def clean_json(self, response: str) -> str:
#         cleaned = response.strip()
#         if cleaned.startswith("```json"):
#             cleaned = cleaned[7:]
#         if cleaned.startswith("```"):
#             cleaned = cleaned[3:]
#         if cleaned.endswith("```"):
#             cleaned = cleaned[:-3]
#         return cleaned.strip()


# schema_understanding_service = SchemaUnderstandingService()
