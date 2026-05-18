"""
utils/async_pandas.py — Non-Blocking Pandas Execution
=======================================================

PROBLEM:
  FastAPI's event loop is single-threaded. Any synchronous call that runs
  longer than ~50ms blocks every other request until it finishes.
  Pandas groupby / filter / join on large DataFrames takes 0.5–5s —
  meaning 10 concurrent users queue behind each other in a single worker.

SOLUTION:
  asyncio.to_thread() sends the callable to a ThreadPoolExecutor, keeping
  the event loop free to accept and serve other requests while pandas works.

HARDWARE: 8-core CPU → 7 worker threads (1 core reserved for event loop / OS).
  Ollama also uses num_thread=7. When both run simultaneously, the OS
  scheduler shares time fairly — pandas bursts are short enough that this
  does not meaningfully slow token generation.

USAGE:

  # Simple (no timeout):
  result = await run_in_thread(df.groupby("dept")["salary"].sum)

  # With keyword args:
  filtered = await run_in_thread(query_service.execute, df, plan, session_id=sid)

  # With timeout (raises asyncio.TimeoutError on breach):
  try:
      result = await run_pandas(heavy_operation, df, timeout=10.0)
  except asyncio.TimeoutError:
      return {"type": "error", "response": "Query timed out."}

NOTE: Use ONLY for CPU-bound / blocking library calls (pandas, numpy, sklearn).
      Do NOT use for I/O — FastAPI handles async I/O natively.
"""

import asyncio
import logging
import os
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable

logger = logging.getLogger(__name__)

_CPU   = os.cpu_count() or 4
_WORKERS = max(2, _CPU - 1)   # leave 1 core for event loop + OS

_pool = ThreadPoolExecutor(
    max_workers        = _WORKERS,
    thread_name_prefix = "pandas",
)

logger.info(f"🧵 async_pandas thread pool: {_WORKERS} workers (CPU cores={_CPU})")


async def run_in_thread(fn: Callable, /, *args: Any, **kwargs: Any) -> Any:
    """
    Run a synchronous callable in the pandas thread pool.
    Does not enforce a timeout — use run_pandas() if you need one.
    """
    loop = asyncio.get_running_loop()
    if kwargs:
        import functools
        return await loop.run_in_executor(_pool, functools.partial(fn, *args, **kwargs))
    return await loop.run_in_executor(_pool, fn, *args)


async def run_pandas(fn: Callable, /, *args: Any, timeout: float = 30.0, **kwargs: Any) -> Any:
    """
    Like run_in_thread but cancels after `timeout` seconds.
    Raises asyncio.TimeoutError on breach — callers should catch it.
    """
    return await asyncio.wait_for(run_in_thread(fn, *args, **kwargs), timeout=timeout)
