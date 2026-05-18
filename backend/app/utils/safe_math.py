"""
safe_math.py — Secure Math Expression Evaluator
=================================================
FIX: Replaces the dangerous `eval()` call in query_service._general_qa()

The original code:
    result = eval(expr, {"__builtins__": {}})

This is NOT safe. Restricting __builtins__ is a well-known incomplete
sandbox. Crafted inputs can still escape it and execute arbitrary code.

This module uses a proper recursive-descent parser that only understands
arithmetic — no Python objects, no attributes, no function calls,
nothing except numbers and operators.

Usage:
    from app.utils.safe_math import safe_eval_math
    result = safe_eval_math("(2 + 3) * 4 / 2")   # → 10.0
    result = safe_eval_math("__import__('os')")    # → None  (safely rejected)
"""

import re
from typing import Optional


def safe_eval_math(expression: str) -> Optional[float]:
    """
    Safely evaluate a pure arithmetic expression.
    Returns float result or None if the expression is invalid/unsafe.
    Supports: +  -  *  /  //  **  %  (  )  and numeric literals.
    Does NOT support: variables, function calls, strings, or any Python.
    """
    expr = expression.strip()
    if not expr:
        return None

    # Whitelist gate: reject anything that isn't a math expression
    # before even attempting to parse it.
    if not re.fullmatch(r"[\d\s\+\-\*\/\(\)\.\%\^]+", expr):
        return None

    # Normalise ^ to ** for people who write "2^8"
    expr = expr.replace("^", "**")

    try:
        return _parse_expr(expr)
    except (ValueError, ZeroDivisionError, OverflowError):
        return None


# ── Recursive-descent parser ──────────────────────────────────────────────────

def _parse_expr(expr: str) -> float:
    tokens = _tokenize(expr)
    result, pos = _expr(tokens, 0)
    if pos != len(tokens):
        raise ValueError("Unexpected tokens after expression")
    return result


def _tokenize(expr: str):
    token_re = re.compile(r"\d+\.?\d*|\.\d+|[+\-*/%()**]")
    tokens = token_re.findall(expr.replace("//", "÷").replace("**", "^"))
    # Re-expand shorthands
    result = []
    for tok in tokens:
        if tok == "÷":
            result += ["//"]
        elif tok == "^":
            result += ["**"]
        else:
            result.append(tok)
    return result


def _expr(tokens, pos):
    left, pos = _term(tokens, pos)
    while pos < len(tokens) and tokens[pos] in ("+", "-"):
        op  = tokens[pos]
        pos += 1
        right, pos = _term(tokens, pos)
        left = left + right if op == "+" else left - right
    return left, pos


def _term(tokens, pos):
    left, pos = _power(tokens, pos)
    while pos < len(tokens) and tokens[pos] in ("*", "/", "//", "%"):
        op  = tokens[pos]
        pos += 1
        right, pos = _power(tokens, pos)
        if op == "*":    left = left * right
        elif op == "/":  left = left / right
        elif op == "//": left = left // right
        elif op == "%":  left = left % right
    return left, pos


def _power(tokens, pos):
    base, pos = _unary(tokens, pos)
    if pos < len(tokens) and tokens[pos] == "**":
        pos  += 1
        exp, pos = _power(tokens, pos)
        if exp > 1000 or base > 1e15:
            raise OverflowError("Exponent too large")
        base = base ** exp
    return base, pos


def _unary(tokens, pos):
    if pos < len(tokens) and tokens[pos] == "-":
        val, pos = _primary(tokens, pos + 1)
        return -val, pos
    if pos < len(tokens) and tokens[pos] == "+":
        return _primary(tokens, pos + 1)
    return _primary(tokens, pos)


def _primary(tokens, pos):
    if pos >= len(tokens):
        raise ValueError("Unexpected end of expression")
    tok = tokens[pos]
    if tok == "(":
        val, pos = _expr(tokens, pos + 1)
        if pos >= len(tokens) or tokens[pos] != ")":
            raise ValueError("Missing closing parenthesis")
        return val, pos + 1
    try:
        return float(tok), pos + 1
    except ValueError:
        raise ValueError(f"Unexpected token: {tok!r}")
