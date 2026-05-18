# """
# llm_budget.py
# A lightweight per-request cap on LLM calls. Prevents runaway costs or latency by enforcing a maximum number of LLM invocations per query (e.g., at most one planning call + one explanation call).
# """

# import logging
# from typing import Any, Dict, List, Optional

# from app.config import settings

# logger = logging.getLogger(__name__)


# class RequestLLMBudget:
#     """
#     Per-request wrapper that caps hot-path LLM usage.

#     The grounded pipeline uses this to enforce:
#     - at most one planning call
#     - at most one explanation call
#     """

#     def __init__(
#         self,
#         llm_service,
#         max_calls: Optional[int] = None,
#         max_explanation_calls: Optional[int] = None,
#     ):
#         self._llm_service = llm_service
#         self._remaining_calls = max_calls
#         self._remaining_explanations = max_explanation_calls
#         self._usage: List[Dict[str, Any]] = []

#         if self._remaining_calls is None:
#             self._remaining_calls = max(0, int(settings.LLM_MAX_CALLS_PER_REQUEST))
#         if self._remaining_explanations is None:
#             self._remaining_explanations = max(
#                 0, int(settings.LLM_MAX_EXPLANATION_CALLS_PER_REQUEST)
#             )

#     @property
#     def remaining_calls(self) -> int:
#         return self._remaining_calls

#     @property
#     def remaining_explanations(self) -> int:
#         return self._remaining_explanations

#     def usage_summary(self) -> Dict[str, Any]:
#         return {
#             "remaining_calls": self._remaining_calls,
#             "remaining_explanations": self._remaining_explanations,
#             "usage": list(self._usage),
#         }

#     async def generate(
#         self,
#         prompt: str,
#         system_prompt: Optional[str] = None,
#         max_tokens: int = 1024,
#         timeout: int = 30,
#         ctx: int = 4096,
#         purpose: str = "general",
#         **kwargs,
#     ):
#         if self._llm_service is None:
#             logger.debug("[LLMBudget] No LLM service available for purpose=%s", purpose)
#             return None

#         if self._remaining_calls <= 0:
#             logger.info("[LLMBudget] Request budget exhausted before purpose=%s", purpose)
#             return None

#         if purpose == "explain" and self._remaining_explanations <= 0:
#             logger.info("[LLMBudget] Explanation budget exhausted")
#             return None

#         self._remaining_calls -= 1
#         if purpose == "explain":
#             self._remaining_explanations -= 1

#         self._usage.append(
#             {
#                 "purpose": purpose,
#                 "max_tokens": max_tokens,
#                 "timeout": timeout,
#                 "ctx": ctx,
#             }
#         )

#         return await self._llm_service.generate(
#             prompt=prompt,
#             system_prompt=system_prompt,
#             max_tokens=max_tokens,
#             timeout=timeout,
#             ctx=ctx,
#             **kwargs,
#         )

#     async def generate_code(
#         self,
#         prompt: str,
#         system_prompt: Optional[str] = None,
#         max_tokens: int = 2048,
#         timeout: int = 30,
#         ctx: int = 4096,
#         purpose: str = "code",
#         **kwargs,
#     ):
#         return await self.generate(
#             prompt=prompt,
#             system_prompt=system_prompt,
#             max_tokens=max_tokens,
#             timeout=timeout,
#             ctx=ctx,
#             purpose=purpose,
#             **kwargs,
#         )
