"""Pure, bounded deterministic computation before any model or vault access."""
from __future__ import annotations

import ast
from fractions import Fraction
import operator
import re
import time


_CHARS = re.compile(r"[0-9.+\-*/%() \t]+\Z", re.ASCII)
_NUMBER = re.compile(r"(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)\Z", re.ASCII)
_DATE = re.compile(r"(?:[0-9]{4}[-/][0-9]{1,2}[-/][0-9]{1,2}|[0-9]{1,2}/[0-9]{1,2}/[0-9]{4})\Z")
_MAX_LENGTH = 256
_MAX_NODES = 128
_MAX_BITS = 4096
_MAX_EXPONENT = 64
_OPS = {ast.Add: operator.add, ast.Sub: operator.sub,
        ast.Mult: operator.mul, ast.Div: operator.truediv,
        ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod}


def expression_of(question: str) -> str | None:
    """Only route complete numeric expressions; never infer a formula from prose."""
    text = question.strip()
    prefix = re.match(r"(?:calculate|compute|what is)\s+", text, re.I)
    if prefix:
        text = text[prefix.end():].rstrip("?").strip()
    if (not text or not _CHARS.fullmatch(text) or not re.search(r"[0-9]", text)
            or not re.search(r"[+*/%\-]", text)):
        return None
    # A date without an explicit arithmetic instruction is not a calculation.
    if _DATE.fullmatch(text) and (not prefix or prefix.group().casefold().startswith("what")):
        return None
    return text


def _bounded(value: Fraction) -> Fraction:
    value = Fraction(value)
    if max(value.numerator.bit_length(), value.denominator.bit_length()) > _MAX_BITS:
        raise ValueError("Calculation exceeds the numeric size limit.")
    return value


def calculate(expression: str) -> Fraction:
    """Evaluate an allowlisted arithmetic tree exactly, without eval or tools."""
    expression = expression.strip()
    if not expression or len(expression) > _MAX_LENGTH:
        raise ValueError(f"Use an arithmetic expression of 1–{_MAX_LENGTH} characters.")
    if not _CHARS.fullmatch(expression):
        raise ValueError("Use numbers, parentheses and +, -, *, /, //, %, or **.")
    try:
        tree = ast.parse(expression, mode="eval")
    except (SyntaxError, RecursionError) as exc:
        raise ValueError("Invalid arithmetic expression.") from exc
    if sum(1 for _ in ast.walk(tree)) > _MAX_NODES:
        raise ValueError("Calculation exceeds the expression complexity limit.")

    def visit(node: ast.AST) -> Fraction:
        if isinstance(node, ast.Constant) and type(node.value) in {int, float}:
            # Read decimal literals from their original spelling, not binary floats.
            literal = ast.get_source_segment(expression, node) or ""
            if not _NUMBER.fullmatch(literal):
                raise ValueError("Invalid numeric literal.")
            return _bounded(Fraction(literal))
        if isinstance(node, ast.UnaryOp) and type(node.op) in {ast.UAdd, ast.USub}:
            value = visit(node.operand)
            return value if isinstance(node.op, ast.UAdd) else -value
        if isinstance(node, ast.BinOp):
            if type(node.op) not in _OPS and not isinstance(node.op, ast.Pow):
                raise ValueError("Unsupported arithmetic operator.")
            left, right = visit(node.left), visit(node.right)
            if isinstance(node.op, ast.Pow):
                if right.denominator != 1 or abs(right.numerator) > _MAX_EXPONENT:
                    raise ValueError(f"Use integer exponents between -{_MAX_EXPONENT} and {_MAX_EXPONENT}.")
                return _bounded(left ** right.numerator)
            return _bounded(_OPS[type(node.op)](left, right))
        raise ValueError("Unsupported arithmetic expression.")

    try:
        return visit(tree.body)
    except ZeroDivisionError as exc:
        raise ValueError("Division by zero is undefined.") from exc


def report(expression: str, *, explicit: bool = False) -> dict:
    """Return a deterministic, provenance-labelled result or a bounded error."""
    started = time.perf_counter_ns()
    result = {"suggestions": [], "claims": [], "used": [], "gaps": [],
              "saved_memories": [], "workspace": None, "evidence": None,
              "routing": {"mode": "calc", "by": "explicit" if explicit else "rule"},
              "knowledge_origin": "deterministic",
              "limits": {"reason": "calculation", "model_used": False, "model_calls": 0}}
    try:
        value = calculate(expression)
    except ValueError as exc:
        result["summary"] = str(exc)
        result["limits"]["reason"] = "calculation_error"
    else:
        result["summary"] = f"{expression.strip()} = {value}"
        result["calculation"] = {"numerator": str(value.numerator),
                                 "denominator": str(value.denominator)}
    result["limits"]["compute_ms"] = (time.perf_counter_ns() - started) / 1_000_000
    return result
