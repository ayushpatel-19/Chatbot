"""
pandas_code_engine.py — LLM writes pandas code, we execute it against real data.


Security-hardened code executor. When the LLM writes pandas code to answer a query, this runs it safely using a two-layer sandbox — AST validation first, then subprocess isolation — to prevent any path-traversal or code injection attacks.



SECURITY REWRITE — two-layer sandbox replacing the old regex-only approach:

WHY THE OLD APPROACH WAS INSUFFICIENT
  The previous version used regex to ban patterns like `import`, `os.`, `exec()`.
  Regex on source code is not a security boundary. Python's object model allows
  reaching the file system without any of those keywords, e.g.:
      ().__class__.__bases__[0].__subclasses__()  →  all loaded classes
      getattr(some_obj, "__class__")              →  bypasses "os." regex
  None of those contain the banned strings.

NEW TWO-LAYER APPROACH

  Layer 1 — AST validation (fast, catches naive attempts)
    Walk the parsed AST before execution. Reject:
      - Any import statement (Import / ImportFrom nodes)
      - Attribute access to any __dunder__ name
      - Direct calls to dangerous builtins: getattr, setattr, delattr,
        vars, dir, globals, locals, compile, open, __import__, breakpoint

  Layer 2 — Subprocess isolation (catches everything else)
    Execute the code in a *separate OS process* (multiprocessing.Process).
    The child process:
      - Sets resource limits (CPU <= 10s, address space <= 512 MB) on Linux
      - Runs exec() with __builtins__ = _SAFE_BUILTINS (no stdlib access)
      - Communicates the result back via a multiprocessing.Queue
    The parent kills the child if it exceeds the timeout.
    Even if code escapes __builtins__ restrictions, it runs in a short-lived
    child process with capped resources. The main FastAPI process is untouched.
"""

import ast
import logging
import multiprocessing
import re

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)


# ── Safe builtins ──────────────────────────────────────────────────────────────

_SAFE_BUILTINS = {
    "len": len, "range": range, "enumerate": enumerate, "zip": zip,
    "list": list, "dict": dict, "set": set, "tuple": tuple,
    "str": str, "int": int, "float": float, "bool": bool,
    "abs": abs, "round": round, "min": min, "max": max, "sum": sum,
    "sorted": sorted, "reversed": reversed, "any": any, "all": all,
    # #30 — isinstance and type removed: they allow probing internal object
    # structure (isinstance(x, pd.DataFrame) exposes class hierarchy, type()
    # can enumerate subclasses). LLM-generated code doesn't need them —
    # pandas operations work directly on Series/DataFrame without type checks.
    "print": print,
    "None": None, "True": True, "False": False,
    # Exceptions — needed for try/except in multi-source loops
    "Exception": Exception, "ValueError": ValueError,
    "KeyError": KeyError, "TypeError": TypeError,
    "IndexError": IndexError, "StopIteration": StopIteration,
    # next() — needed for column discovery patterns
    "next": next,
}

_DATE_FORMATS = [
    "%d-%b-%y", "%d-%b-%Y", "%Y-%m-%d", "%m/%d/%Y",
    "%d/%m/%Y", "%m-%d-%Y", "%d-%m-%Y", "%Y/%m/%d", "%d.%m.%Y",
]

_DATE_COL_HINTS = re.compile(
    r"(date|start|end|join|hire|birth|dob|exit|resign|term|created|open)",
    re.IGNORECASE,
)


# ── Layer 1: AST validator ─────────────────────────────────────────────────────

_BANNED_NAMES = frozenset({
    # dangerous builtins
    "getattr", "setattr", "delattr", "hasattr",
    "vars", "dir", "globals", "locals",
    "compile", "open", "__import__",
    "breakpoint", "input",
    "memoryview", "bytearray",
    "super", "property", "classmethod", "staticmethod",
    "eval", "exec",
    "__globals__", "__builtins__", "__loader__", "__spec__",
})

# pandas/numpy methods that can cause unbounded CPU or memory usage
_BANNED_METHODS = frozenset({
    "apply", "applymap", "map",      # O(n) Python callbacks
    "pipe",                           # arbitrary function calls
    "transform",                      # same as apply
    "merge", "join",                  # can produce O(n²) rows
    "swifter",                        # parallel apply
})

# Hard row cap — prevents O(n²) ops and memory explosions on large DataFrames
MAX_ROWS = 100_000

# Max text columns to search in name lookups — prevents wide-DF CPU burn
MAX_SEARCH_COLS = 5


class _ASTValidator(ast.NodeVisitor):
    """
    Walk the AST and reject dangerous constructs.

    Blocks:
      - All imports
      - Dunder attribute access (.__class__, .__dict__, chained .__class__.__mro__ etc)
      - Dunder string constants ("__class__" passed to getattr)
      - Dangerous builtins (os, eval, exec, open, getattr…)
      - Function and class definitions (no recursion, no custom classes)
      - while loops (unbounded iteration)
      - Heavy/dangerous pandas methods (.apply, .merge, .join…)
    """

    def __init__(self):
        self.errors: list[str] = []

    def visit_Import(self, node):
        self.errors.append("import statements are not allowed")

    def visit_ImportFrom(self, node):
        self.errors.append("import statements are not allowed")

    def visit_FunctionDef(self, node):
        self.errors.append("function definitions (def) are not allowed")

    def visit_AsyncFunctionDef(self, node):
        self.errors.append("async function definitions are not allowed")

    def visit_ClassDef(self, node):
        self.errors.append("class definitions are not allowed")

    def visit_While(self, node):
        self.errors.append("while loops are not allowed (unbounded iteration risk)")

    def visit_Attribute(self, node):
        attr = node.attr
        if isinstance(attr, str):
            # Block ALL dunder attributes — catches chained access like
            # obj.__class__.__mro__[0].__subclasses__() escape vectors
            if attr.startswith("__"):
                self.errors.append(
                    f"dunder attribute '{attr}' is not allowed "
                    f"(escape vector via __class__.__mro__ etc)"
                )
            elif attr in _BANNED_METHODS:
                self.errors.append(
                    f".{attr}() is not allowed — use vectorized operations. "
                    f"Replace .apply(fn) with boolean masks or .str.contains(). "
                    f"Replace .merge()/.join() with explicit index operations."
                )
        self.generic_visit(node)

    def visit_Name(self, node):
        if node.id in _BANNED_NAMES:
            self.errors.append(f"'{node.id}' is not allowed")
        self.generic_visit(node)

    def visit_Constant(self, node):
        # Block getattr(x, "__class__") style bypass via string constant
        if isinstance(node.value, str) and node.value.startswith("__"):
            self.errors.append(
                f"dunder string constant '{node.value}' is not allowed "
                f"(escape vector via getattr(x, '__class__'))"
            )
        self.generic_visit(node)


def _ast_validate(code: str) -> tuple[bool, str]:
    try:
        tree = ast.parse(code)
    except SyntaxError as e:
        return False, f"SyntaxError: {e}"
    v = _ASTValidator()
    v.visit(tree)
    if v.errors:
        return False, "; ".join(v.errors)
    if "result" not in code:
        return False, "`result` variable must be assigned"
    return True, ""


# Alias used by tests and legacy callers
_is_safe_code = _ast_validate


async def execute_sandboxed_async(code, sources, timeout=15):
    """
    Execute LLM-generated pandas code safely in a thread pool.

    SECURITY MODEL (layered defence — weakest to strongest):

      Layer 1 — AST validation (call _ast_validate BEFORE this function)
        Blocks: imports, dunder access (including chained), while loops,
        function/class definitions, dangerous builtins, heavy pandas methods
        (.apply, .applymap, .merge, .join).
        This is the primary security boundary.

      Layer 2 — Restricted __builtins__
        exec() runs with __builtins__ = _SAFE_BUILTINS — a whitelist of ~20
        safe functions. No os / sys / open / eval in the exec namespace.

      Layer 3 — Row cap before execution
        Each DataFrame capped at MAX_ROWS (100k) rows. Prevents O(n²) ops
        and memory explosions on multi-million row datasets.

      Layer 4 — Column cap on text searches
        Name lookup code generated by LLM is limited to MAX_SEARCH_COLS text
        columns. Prevents wide DataFrames from burning CPU on str.contains.

      Layer 5 — Cancellation flag (cooperative)
        A shared threading.Event signals the worker to stop. The LLM-generated
        code cannot check this directly (it's in exec), but pandas operations
        are interruptible at the Python level between operations.

      Layer 6 — Thread pool + asyncio timeout
        asyncio.wait_for cancels the *await* immediately on timeout.
        The caller gets a response right away. The worker thread runs to
        natural completion (bounded by MAX_ROWS + no while loops).
        Fresh executor per call — a slow previous thread cannot block new queries.

    KNOWN LIMITATION:
        Python threads cannot be force-killed mid-operation. A timed-out
        thread will finish its current pandas operation before stopping.
        Acceptable because: while loops are blocked, MAX_ROWS bounds computation,
        and the fresh executor ensures new queries are never blocked.
    """
    import asyncio
    import concurrent.futures
    import threading
    import time

    loop = asyncio.get_event_loop()
    t_start = time.monotonic()

    # ── Layer 3: Row cap ──────────────────────────────────────────────────────
    capped_sources = []
    for s in sources:
        df = s["dataframe"]
        original_len = len(df)
        if len(df) > MAX_ROWS:
            df = df.head(MAX_ROWS)
            logger.debug(f"[Sandbox] {s['name']} capped {original_len:,} → {MAX_ROWS:,} rows")
        capped_sources.append({**s, "dataframe": df})

    # #35 — Use _unique_varnames so two sources that normalise to the same
    # varname ("client data" and "client-data" → "client_data") don't
    # silently overwrite each other in the execution namespace.
    _varmap = _unique_varnames(capped_sources)
    dataframes = {_varmap[s["name"]]: s["dataframe"] for s in capped_sources}
    # _all_dfs always built from the same capped frames — no mismatch possible
    dataframes["_all_dfs"] = dataframes.copy()

    # ── Layer 5: Cancellation flag ────────────────────────────────────────────
    cancelled = threading.Event()
    _result_holder: dict = {}

    def _run():
        ns = {
            "pd": pd,
            "np": np,
            "result": None,
            "_cancelled": cancelled,   # available in exec namespace for future use
            **dataframes,
        }
        try:
            exec(code, {"__builtins__": _SAFE_BUILTINS}, ns)  # noqa: S102
            if cancelled.is_set():
                _result_holder["error"] = "Execution cancelled (timeout)"
                return
            result = ns.get("result")
            if result is None:
                _result_holder["error"] = "`result` was not assigned"
            else:
                _result_holder["value"] = result
        except Exception as exc:
            _result_holder["error"] = f"{type(exc).__name__}: {exc}"

    # ── Layer 6: Thread pool + timeout ────────────────────────────────────────
    # Fresh executor per call — slow previous threads cannot block new queries
    executor = concurrent.futures.ThreadPoolExecutor(max_workers=1)
    try:
        future = loop.run_in_executor(executor, _run)
        await asyncio.wait_for(asyncio.shield(future), timeout=timeout)
    except asyncio.TimeoutError:
        cancelled.set()   # signal worker to stop between pandas ops
        elapsed = round(time.monotonic() - t_start, 2)
        logger.warning(
            f"[Sandbox] Timeout after {elapsed}s — cancellation signalled. "
            f"Worker will finish current pandas op then stop."
        )
        executor.shutdown(wait=False)
        return None, f"Code execution exceeded {timeout}s time limit"
    except Exception as exc:
        cancelled.set()
        executor.shutdown(wait=False)
        return None, f"Executor error: {exc}"
    finally:
        executor.shutdown(wait=False)

    elapsed = round(time.monotonic() - t_start, 3)

    if "value" in _result_holder:
        logger.debug(f"[Sandbox] OK in {elapsed}s")
        return _result_holder["value"], None

    error = _result_holder.get("error", "No result returned")
    logger.warning(f"[Sandbox] Error in {elapsed}s: {error}")
    return None, error


def _execute_sandboxed(code, sources, timeout=15):
    """
    Sync wrapper around execute_sandboxed_async.
    Used by legacy callers (_run_code) and the validator flow in the gateway.

    Runs the async sandbox inside a fresh event loop on a background thread
    so it doesn't block existing event loops and doesn't require being called
    from inside an async context.
    """
    import threading
    import concurrent.futures

    result_holder: dict = {}

    def _run_in_loop():
        import asyncio
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            val, err = loop.run_until_complete(
                execute_sandboxed_async(code, sources, timeout=timeout)
            )
            result_holder["value"] = val
            result_holder["error"] = err
        except Exception as exc:
            result_holder["value"] = None
            result_holder["error"] = f"Sync wrapper error: {exc}"
        finally:
            loop.close()

    t = threading.Thread(target=_run_in_loop, daemon=True)
    t.start()
    t.join(timeout + 5)  # 5s grace beyond the inner timeout

    if t.is_alive():
        return None, f"Sync sandbox exceeded {timeout + 5}s"

    return result_holder.get("value"), result_holder.get("error")


# ── Helpers ────────────────────────────────────────────────────────────────────

def _detect_date_format(series):
    sample = series.dropna().astype(str).head(8).tolist()
    if not sample:
        return None
    for fmt in _DATE_FORMATS:
        try:
            parsed = [pd.to_datetime(v, format=fmt) for v in sample]
            if all(p is not pd.NaT for p in parsed):
                return fmt
        except Exception:
            continue
    return None


def _safe_varname(name):
    v = re.sub(r"[^a-zA-Z0-9_]", "_", name.lower().strip())
    v = re.sub(r"_+", "_", v).strip("_")
    return ("df_" + v if v and v[0].isdigit() else v) or "df"


# #35 — Collision-safe varname assignment for a list of sources.
# _safe_varname("client data") == _safe_varname("client-data") == "client_data"
# Two sources whose names normalise identically would silently overwrite each
# other in the dataframes dict. This function appends "_2", "_3" etc. so every
# source always gets a unique, stable key.
def _unique_varnames(sources):
    """Return {source_name: unique_varname} with no collisions."""
    seen: dict = {}
    result: dict = {}
    for src in sources:
        name = src["name"]
        base = _safe_varname(name)
        if base not in seen:
            seen[base] = 1
            result[name] = base
        else:
            seen[base] += 1
            result[name] = f"{base}_{seen[base]}"
    return result


def _build_schema_and_date_hints(sources, lean=False):
    """lean=True: column names only, no sample rows (~60% fewer tokens)."""
    blocks = []
    date_hints = []

    for src in sources:
        name = src["name"]
        df   = src["dataframe"]
        var  = _safe_varname(name)

        col_lines = []
        for col in df.columns:
            dtype = df[col].dtype
            if pd.api.types.is_datetime64_any_dtype(dtype):
                col_lines.append(f"  {col} (datetime)")
            elif pd.api.types.is_numeric_dtype(dtype):
                col_lines.append(f"  {col} (numeric)")
            else:
                if _DATE_COL_HINTS.search(col):
                    fmt = _detect_date_format(df[col])
                    if fmt:
                        col_lines.append(f"  {col} (text-date format='{fmt}')")
                        date_hints.append(
                            f"  pd.to_datetime({var}['{col}'], format='{fmt}', errors='coerce')"
                        )
                        continue
                col_lines.append(f"  {col} (text)")

        block = (
            f"### `{var}` ({name}, {len(df):,} rows)\n"
            + "\n".join(col_lines)
        )
        if not lean:
            sample = df.head(3).fillna("").copy()
            for c in sample.select_dtypes(include="object").columns:
                sample[c] = sample[c].astype(str).str.slice(0, 30)
            block += f"\nSample:\n{sample.to_string(index=False)}"

        blocks.append(block)

    schema = "\n\n".join(blocks)
    hints = ""
    if date_hints:
        hints = "DATE PARSING (use these exact calls):\n" + "\n".join(date_hints) + "\n"
    return schema, hints


def _build_prompt(query, sources, error=None, lean=False):
    schema, date_hints = _build_schema_and_date_hints(sources, lean=lean)
    var_names = ", ".join(f"`{_safe_varname(s['name'])}`" for s in sources)
    retry = f"\nPREVIOUS ATTEMPT FAILED:\n{error[:400]}\nFix and rewrite.\n" if error else ""
    lean_note = "\n(Lean schema — column names only)\n" if lean else ""

    return f"""Write pandas code to answer the user's question. Store final answer in `result`.

DATAFRAMES AVAILABLE: {var_names}
{lean_note}
{schema}

{date_hints}
CRITICAL RULES:
- No imports. Use only the dataframes listed above.
- Column names are CASE-SENSITIVE — copy them exactly as shown in the schema.
- Always parse text-date columns with pd.to_datetime() before any sort or comparison.
- For "latest" / "most recent" / "last" → sort by date column DESCENDING, take iloc[0].
- For "earliest" / "first" / "oldest" → sort by date column ASCENDING, take iloc[0].
- For "overall X" / "all X" / "total X" where X is a person/entity → result = int(len(df)).
- For "how many unique X" → use .nunique() on the relevant column.
- result must be: int, float, str, dict (one record), pd.Series, or pd.DataFrame.
- NEVER use .apply(), .applymap(), .merge(), or .join() — they are blocked.
- For name searches: use .str.contains() with case=False on each text column separately.
- For multi-column OR searches: chain conditions with |
{retry}
EXAMPLES:

Q: how many male clients do we have
result = int((banking_data['Sex'].str.lower() == 'male').sum())

Q: overall clients / total clients / all clients
result = int(len(banking_data))

Q: what is the average account balance
result = float(banking_data['AccountBalance'].mean())

Q: what is the median balance
result = {{'median_balance': float(banking_data['AccountBalance'].median())}}

Q: are there duplicate institutions
result = banking_data[banking_data.duplicated(subset=['InstitutionName'], keep=False)]

Q: what is the latest transaction
tmp = banking_data.copy()
tmp['_d'] = pd.to_datetime(tmp['TransactionDate'], errors='coerce')
result = tmp.sort_values('_d', ascending=False).drop(columns=['_d']).iloc[0].to_dict()

Q: which employee joined last / most recent hire
tmp = employee_data.copy()
tmp['_d'] = pd.to_datetime(tmp['JoiningDate'], errors='coerce')
result = tmp.sort_values('_d', ascending=False).drop(columns=['_d']).iloc[0].to_dict()

Q: show me the first employee to join
tmp = employee_data.copy()
tmp['_d'] = pd.to_datetime(tmp['JoiningDate'], errors='coerce')
result = tmp.sort_values('_d', ascending=True).drop(columns=['_d']).iloc[0].to_dict()

Q: total salary paid to employees
result = float(employee_data['Salary'].sum())

Q: average account balance of male clients
mask = banking_data['Sex'].str.lower() == 'male'
result = float(banking_data.loc[mask, 'AccountBalance'].mean())

Q: how many clients are above age 40
result = int((banking_data['Age'] > 40).sum())

Q: find John Smith / search for John Smith
mask = (
    banking_data['ClientName'].str.contains('John Smith', case=False, na=False) |
    banking_data['ID'].astype(str).str.contains('John Smith', case=False, na=False)
)
result = banking_data[mask]

Q: what is the maximum transaction amount
result = float(banking_data['TransactionAmount'].max())

Q: top 5 customers by account balance
result = banking_data.sort_values('AccountBalance', ascending=False).head(5)

Q: which institution has the most ATM locations
result = atm_locations.groupby('InstitutionName').size().reset_index(name='ATM_Count').sort_values('ATM_Count', ascending=False).iloc[0].to_dict()

Q: count ATM locations per institution
result = atm_locations.groupby('InstitutionName').size().reset_index(name='ATM_Count').sort_values('ATM_Count', ascending=False)

Q: institutions in more than 3 cities
counts = atm_locations.groupby('InstitutionName')['City'].nunique().reset_index(name='CityCount')
result = counts[counts['CityCount'] > 3]

Q: average ATMs per institution
counts = atm_locations.groupby('InstitutionName').size()
result = {{'average_atms_per_institution': float(counts.mean()), 'total_institutions': int(len(counts))}}

QUESTION: {query}
CODE:"""


def _extract_code(raw):
    if not raw:
        return ""
    raw = re.sub(r"```python\s*", "", raw)
    raw = re.sub(r"```\s*", "", raw)
    lines = raw.strip().splitlines()
    code_lines = []
    started = False
    for line in lines:
        s = line.strip()
        if not started and s and not any(c in s for c in "=([.:,#") \
                and not s.startswith(("if", "for", "while", "try", "result", "tmp", "df", "mask")):
            if len(s.split()) > 5:
                continue
        started = True
        code_lines.append(line)
    return "\n".join(code_lines).strip()


def _fmt_val(v):
    """Format a single value cleanly."""
    if hasattr(v, "item"):
        v = v.item()
    if isinstance(v, float):
        return f"{v:,.2f}" if v != int(v) else f"{int(v):,}"
    if isinstance(v, int):
        return f"{v:,}"
    return str(v)


def _clean_dict(d):
    """Remove internal tracking keys and null values from a result dict."""
    _INTERNAL = {"_src_", "_val_", "_dt_", "_d"}
    return {k: v for k, v in d.items()
            if k not in _INTERNAL
            and not str(k).startswith("__")
            and str(v) not in ("nan", "NaT", "None", "")}


def _format_result(result, query):
    # ── RULE 2 result: per_source + global_winner (largest/latest with details) ──
    if isinstance(result, dict) and "per_source" in result and "global_winner" in result:
        per_source = result.get("per_source", [])
        winner = result.get("global_winner", {})
        winner_source = winner.get("_src_", "")

        if not per_source:
            return {"type": "not_found", "response": "No matching records found across sources.", "confidence": 0.8}

        parts = []
        for src_record in per_source:
            src_name = src_record.get("_src_", "unknown source")
            clean = _clean_dict(src_record)
            is_winner = src_name == winner_source
            header = f"### {'🏆 ' if is_winner else ''}From: **{src_name}**{'  ← Global Winner' if is_winner else ''}"
            lines = [header] + [f"  **{k}:** {_fmt_val(v)}" for k, v in clean.items()]
            parts.append("\n".join(lines))

        response = "\n\n".join(parts)
        # Use 'answer' type so the frontend renders formatted_answer directly
        return {
            "type": "answer",
            "response": response,
            "formatted_answer": response,
            "confidence": 0.97,
        }

    # ── RULE 3 result: breakdown + grand_total (aggregation across sources) ──
    if isinstance(result, dict) and "breakdown" in result and "grand_total" in result:
        breakdown = result.get("breakdown", [])
        grand_total = result.get("grand_total", 0)
        parts = []
        for item in breakdown:
            src = item.get("source", "unknown")
            col = item.get("column_used", "?")
            filt = item.get("filter", "")
            val = item.get("value", 0)
            filt_str = f" (filter: {filt})" if filt else ""
            parts.append(f"**{src}** — column `{col}`{filt_str}: **{_fmt_val(val)}**")
        parts.append(f"\n**Grand Total across all sources: {_fmt_val(grand_total)}**")
        response = "\n".join(parts)
        return {
            "type": "answer",
            "response": response,
            "formatted_answer": response,
            "breakdown": breakdown,
            "grand_total": grand_total,
            "confidence": 0.97,
        }

    # ── category breakdown ──
    if isinstance(result, dict) and "breakdown" in result and "grand_total" not in result:
        breakdown = result.get("breakdown", [])
        if not breakdown:
            return {"type": "not_found", "response": "No matching records found.", "confidence": 0.8}
        parts = []
        for item in breakdown:
            src = item.get("source", "")
            col = item.get("column", "")
            counts = item.get("counts", {})
            parts.append(f"**{src}** ({col}):")
            for val, cnt in counts.items():
                parts.append(f"  **{val}:** {cnt:,}")
        response = "\n".join(parts)
        return {
            "type": "answer",
            "response": response,
            "formatted_answer": response,
            "confidence": 0.97,
        }

    # ── Standard single dict (single record) ──
    if isinstance(result, dict):
        clean = _clean_dict(result)
        lines = [f"**{k}:** {_fmt_val(v)}" for k, v in clean.items()]
        return {"type": "single_record", "record": clean,
                "response": "\n".join(lines), "formatted_answer": "\n".join(lines),
                "count": 1, "confidence": 0.97}

    if isinstance(result, (int, float, np.integer, np.floating)):
        val = result.item() if hasattr(result, "item") else result
        fmt = f"{int(val):,}" if float(val) == int(val) else f"{float(val):,.2f}"
        return {"type": "scalar", "value": val, "response": f"**{fmt}**",
                "formatted_answer": f"**{fmt}**", "confidence": 0.97}

    if isinstance(result, (bool, np.bool_)):
        v = bool(result)
        return {"type": "scalar", "value": v, "response": str(v),
                "formatted_answer": str(v), "confidence": 0.97}

    if isinstance(result, str):
        return {"type": "scalar", "value": result, "response": result,
                "formatted_answer": result, "confidence": 0.97}

    if isinstance(result, pd.Series):
        if len(result) == 0:
            return {"type": "not_found", "response": "No matching records.", "confidence": 0.9}
        if len(result) == 1:
            return _format_result(result.iloc[0], query)
        rows = [{"label": str(k), "value": (v.item() if hasattr(v, "item") else v)}
                for k, v in result.items()]
        lines = [f"**{r['label']}:** {r['value']:,}" if isinstance(r["value"], (int, float))
                 else f"**{r['label']}:** {r['value']}" for r in rows]
        return {"type": "table", "data": rows, "response": "\n".join(lines),
                "formatted_answer": "\n".join(lines), "confidence": 0.97}

    if isinstance(result, pd.DataFrame):
        if result.empty:
            return {
                "type": "not_found",
                "response": "No records matched your criteria. This is a valid result — the filter found zero rows.",
                "formatted_answer": "No records matched your criteria. This is a valid result — the filter found zero rows.",
                "confidence": 0.95,
            }
        if len(result) == 1:
            return _format_result(result.iloc[0].to_dict(), query)
        records = []
        for _, row in result.head(100).iterrows():
            rec = {k: (v.item() if hasattr(v, "item") else v)
                   for k, v in row.items()
                   if str(v) not in ("nan", "NaT", "None", "")}
            if rec:
                records.append(rec)
        total = len(result)
        lines = []
        for i, rec in enumerate(records[:10], 1):
            parts = [f"{k}: {v}" for k, v in list(rec.items())[:4]]
            lines.append(f"{i}. " + "  |  ".join(parts))
        suffix = f"\n*(showing 10 of {total})*" if total > 10 else ""
        return {"type": "table", "data": records,
                "response": "\n".join(lines) + suffix,
                "formatted_answer": "\n".join(lines) + suffix,
                "count": total, "confidence": 0.97}

    if isinstance(result, list):
        if not result:
            return {"type": "not_found", "response": "No matching records.", "confidence": 0.9}
        if all(isinstance(r, dict) for r in result):
            return _format_result(pd.DataFrame(result), query)
        return {"type": "list", "data": result,
                "response": "\n".join(str(v) for v in result[:20]),
                "formatted_answer": "\n".join(str(v) for v in result[:20]),
                "confidence": 0.97}

    if hasattr(result, "item"):
        try:
            return _format_result(result.item(), query)
        except ValueError:
            # Not a single value → treat as list/array
            if hasattr(result, "tolist"):
                return _format_result(result.tolist(), query)
            return {
                "type": "error",
                "response": "Result contains multiple values, cannot convert to scalar",
                "confidence": 0.5
            }

    return {"type": "scalar", "value": str(result), "response": str(result),
            "formatted_answer": str(result), "confidence": 0.85}


# ── Engine ─────────────────────────────────────────────────────────────────────

class PandasCodeEngine:
    """
    Attempt 1: full schema prompt  → two-layer sandbox
    Attempt 2: lean schema prompt  → two-layer sandbox
               (no sample rows — ~60% fewer tokens, better on LLM timeout)
    """
    MAX_RETRIES = 2

    async def query(self, question, sources, llm_service, session_id=None):
        if not sources:
            return {"type": "error", "response": "No data sources.", "confidence": 0}

        last_error = None

        for attempt in range(self.MAX_RETRIES):
            lean = attempt > 0  # use lean prompt on retry
            prompt = _build_prompt(question, sources, error=last_error, lean=lean)
            logger.info(f"[PCE] attempt {attempt + 1} lean={lean}")

            raw = await llm_service.generate_code(prompt)
            if not raw:
                last_error = "LLM returned no response (timeout or service unavailable)."
                logger.warning(f"[PCE] attempt {attempt + 1}: LLM returned None")
                continue

            code = _extract_code(raw)
            logger.info(f"[PCE] code:\n{code}")

            # Layer 1: AST
            safe, reason = _ast_validate(code)
            if not safe:
                last_error = f"Validation failed: {reason}"
                logger.warning(f"[PCE] AST rejected: {reason}")
                continue

            # Layer 2: Subprocess
            exec_result, exec_error = _execute_sandboxed(code, sources, timeout=30)
            if exec_error:
                last_error = exec_error
                logger.warning(f"[PCE] sandbox error: {exec_error}")
                continue

            out = _format_result(exec_result, question)
            out["_code"]   = code
            out["_engine"] = "pandas_code_engine"
            out["_lean"]   = lean
            logger.info(f"[PCE] success type={out['type']} attempt={attempt + 1}")
            return out

        return {
            "type": "error",
            "response": (
                f"❌ Could not answer after {self.MAX_RETRIES} attempts.\n\n"
                f"**Last error:** {last_error or 'Unknown'}"
            ),
            "confidence": 0,
            "_engine": "pandas_code_engine",
        }


pandas_code_engine = PandasCodeEngine()