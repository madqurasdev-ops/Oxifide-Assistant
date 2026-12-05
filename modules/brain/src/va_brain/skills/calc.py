"""Safe calculator: Russian operator words -> expression -> ast walk (no eval)."""
from __future__ import annotations

import ast
import math
import operator
import random
import re

from . import phrases as P
from .base import SkillReply
from .ru_numbers import format_number, number_to_words

MAX_EXPR_LEN = 120
MAX_ABS = 1e15
MAX_EXP = 64

_TRIGGER = re.compile(
    r"^(?:(?:а\s+)?(?:скажи\s+)?сколько(?:\s+будет)?|посчитай(?:\s+мне)?|подсчитай|вычисли|реши|"
    r"сосчитай)\s+(?P<expr>.+?)$")

# Order matters: longer phrases first.
_OPS = [
    (r"умноженное\s+на|умножить\s+на|помножить\s+на|умножь\s+на|умножить|умножь|помножить|умножено\s+на", " * "),
    (r"разделенное\s+на|разделить\s+на|поделить\s+на|делить\s+на|деленное\s+на|раздели\s+на|поделенное\s+на|"
     r"разделить|поделить|делить|разделено\s+на", " / "),
    (r"плюс|прибавить|сложить\s+с", " + "),
    (r"минус|отнять|вычесть", " - "),
    (r"в\s+квадрате", " ** 2 "),
    (r"в\s+кубе", " ** 3 "),
    (r"в\s+степени", " ** "),
    (r"открыть\s+скобку|открой\s+скобку|скобка\s+открывается", " ( "),
    (r"закрыть\s+скобку|закрой\s+скобку|скобка\s+закрывается", " ) "),
]
_OPS_RX = [(re.compile(rf"\b(?:{p})\b"), r) for p, r in _OPS]
_ALLOWED_CHARS = re.compile(r"^[\d\s.+\-*/()]+$")

_BIN = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
        ast.Pow: operator.pow, ast.Mod: operator.mod, ast.FloorDiv: operator.floordiv}
_UNARY = {ast.UAdd: operator.pos, ast.USub: operator.neg}


class CalcError(ValueError):
    pass


class TooBig(CalcError):
    pass


def to_expression(norm: str) -> str | None:
    """'2 плюс 2 умножить на 3' -> '2 + 2 * 3'. None if anything but numbers/operators remains."""
    s = norm.replace("^", " ** ")
    for rx, rep in _OPS_RX:
        s = rx.sub(rep, s)
    s = re.sub(r"\s+", " ", s).strip().rstrip("=").strip()
    if not s or len(s) > MAX_EXPR_LEN or not _ALLOWED_CHARS.match(s):
        return None
    if not re.search(r"\d", s) or not re.search(r"\d\s*(?:[+\-*/]|\*\*)\s*[\d(\-]|\*\*", s):
        return None  # a lone number is not a calculation
    return s


def _check(v: float | int) -> float | int:
    if isinstance(v, float) and (math.isnan(v) or math.isinf(v)):
        raise TooBig("overflow")
    if abs(v) > MAX_ABS:
        raise TooBig("too big")
    return v


def _eval(node: ast.AST) -> float | int:
    if isinstance(node, ast.Expression):
        return _eval(node.body)
    if isinstance(node, ast.Constant) and type(node.value) in (int, float):
        return _check(node.value)
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY:
        return _check(_UNARY[type(node.op)](_eval(node.operand)))
    if isinstance(node, ast.BinOp) and type(node.op) in _BIN:
        left, right = _eval(node.left), _eval(node.right)
        if isinstance(node.op, ast.Pow):
            if abs(right) > MAX_EXP or (abs(left) > 1e6 and abs(right) > 2):
                raise TooBig("exponent")
            if left == 0 and right < 0:
                raise ZeroDivisionError
        try:
            r = _BIN[type(node.op)](left, right)
        except OverflowError as e:
            raise TooBig("overflow") from e
        if isinstance(r, complex):
            raise CalcError("complex result")
        return _check(r)
    raise CalcError(f"unsupported: {type(node).__name__}")


def safe_eval(expr: str) -> float | int:
    """Evaluate +, -, *, /, //, %, ** over numeric literals only. Raises CalcError/ZeroDivisionError."""
    if len(expr) > MAX_EXPR_LEN:
        raise CalcError("too long")
    try:
        tree = ast.parse(expr, mode="eval")
    except (SyntaxError, ValueError) as e:
        raise CalcError("syntax") from e
    return _eval(tree)


def detect(norm: str) -> str | None:
    m = _TRIGGER.match(norm)
    candidate = m.group("expr") if m else norm
    expr = to_expression(candidate)
    if expr is None:
        return None
    try:
        ast.parse(expr, mode="eval")
    except SyntaxError:
        return None
    return expr


def _round(v: float | int) -> float | int:
    if isinstance(v, float):
        r = round(v, 3)
        return int(r) if r.is_integer() else r
    return v


def answer(expr: str, rng: random.Random | None = None) -> SkillReply:
    pretty = re.sub(r"\s*(\*\*|[+\-*/])\s*", r" \1 ", expr).replace("**", "^").replace("*", "×")
    pretty = re.sub(r"\s+", " ", pretty).strip().replace(".", ",")
    try:
        v = _round(safe_eval(expr))
    except ZeroDivisionError:
        return SkillReply("calc", P.pick(P.CALC_DIV_ZERO, rng))
    except TooBig:
        t = P.pick(P.CALC_TOO_BIG, rng)
        return SkillReply("calc", t)
    except CalcError:
        return SkillReply("calc", "Не разобрал выражение. Скажи ещё раз, помедленнее.")
    words = number_to_words(v)
    approx = isinstance(v, float) and abs(safe_eval(expr) - v) > 1e-12
    words_full = ("примерно " if approx else "") + words
    tpl = P.pick(P.CALC, rng)
    text = tpl.format(r=words_full, R=P.cap(words_full))
    shown = ("≈ " if approx else "= ") + format_number(v)
    return SkillReply("calc", text, f"{pretty} {shown}")
