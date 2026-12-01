"""Writer of the PRIMARY ("standard") text form of an MTL formula.

The primary form is the ASCII notation shared by Spot / TLSF / NuSMV / nuXmv / FRET, with the usual MTL
intervals written ``[a,b]``:

    !  &  |  ->  <->  xor                 Boolean operators
    X  X[!]  X[n]  X[n!]                  next: weak (default), strong, n-fold
    Y  Z  O[a,b]  H[a,b]  a S b           PAST time: yesterday (strong, weak), once, historically, since
    FIRST                                 the first step (= Z false)
    F  G  U  R  W  M                      eventually, always, until, release (= V in NuSMV/FRET), weak until, strong release
    F[a,b] G[a,b] a U[a,b] b a R[a,b] b   metric versions, a and b are integers (steps); b may be ``inf``
    LAST                                  the last step of the finite trace   (= X 0,  !X[!] 1)
    true false

The output is unambiguous in every tool: every compound operand of a binary operator is parenthesised,
a unary operator binds to the (atom, parenthesised formula or other unary expression) after it.

    G ((ask & !underdressed) -> ((F[0,5] open) | (F[0,4] LAST)))
"""
from __future__ import annotations

import re

from mtl_formula import FormulaError, LAST, Node, TRUE, FALSE, is_first, is_last, is_not_last

IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_$.]*$")

# words that are operators or constants for the parser: an atomic proposition with such a name is quoted
KEYWORDS = {
    "true", "false", "TRUE", "FALSE", "True", "False", "LAST", "last", "FIRST", "first",
    "not", "and", "or", "implies", "iff", "xor",
    "always", "globally", "eventually", "finally", "next", "until", "release", "weak_until", "inf", "infinity", "oo",
    "yesterday", "prev", "previous", "once", "historically", "since",
    "X", "F", "G", "U", "R", "W", "M", "V", "Y", "Z", "O", "H", "S", "T",
}

BINARY_SYMBOL = {"and": "&", "or": "|", "imp": "->", "iff": "<->", "xor": "xor"}


def quote_name(name: str) -> str:
    if IDENT.match(name) and name not in KEYWORDS:
        return name
    return '"' + name.replace("\\", "\\\\").replace('"', '\\"') + '"'


def interval_text(lo: int, hi) -> str:
    if lo == 0 and hi is None:
        return ""
    return f"[{lo},{'inf' if hi is None else hi}]"


def _tight(n: Node) -> bool:
    """Needs no parentheses as the operand of a binary operator."""
    if n.op == "not":                                    # !a  !LAST  !true : negation of something tight
        return _tight(n.args[0])
    return (n.op in ("true", "false", "ap", "nap") or is_last(n) or is_first(n) or is_not_last(n))


def _unary_like(n: Node) -> bool:
    if n.op in ("not", "X", "N", "F", "G", "Y", "Z", "O", "H"):
        return True
    return (n.op == "U" and n.args[0] is TRUE) or (n.op == "R" and n.args[0] is FALSE)


def _bare_for_unary(n: Node) -> bool:
    return _tight(n) or _unary_like(n)


def _wrap(n: Node, ok) -> str:
    s = to_text(n)
    return s if ok(n) else "(" + s + ")"


def to_text(n: Node) -> str:
    """The primary text form of a raw or NNF formula."""
    op = n.op
    if op == "true":
        return "true"
    if op == "false":
        return "false"
    if op == "ap":
        return quote_name(n.name)
    if op == "nap":
        return "!" + quote_name(n.name)
    if is_last(n):
        return "LAST"
    if is_first(n):
        return "FIRST"
    if is_not_last(n):
        return "!LAST"
    if op == "not":
        return "!" + _wrap(n.args[0], _bare_for_unary)
    if op == "X":
        return "X[!] " + _wrap(n.args[0], _bare_for_unary)
    if op == "N":
        return "X " + _wrap(n.args[0], _bare_for_unary)
    if op in ("Y", "Z"):
        return op + " " + _wrap(n.args[0], _bare_for_unary)
    if op in ("F", "G", "O", "H"):
        return op + interval_text(n.lo, n.hi) + " " + _wrap(n.args[0], _bare_for_unary)
    if op == "U" and n.args[0] is TRUE:                  # true U b  is written F b
        return "F" + interval_text(n.lo, n.hi) + " " + _wrap(n.args[1], _bare_for_unary)
    if op == "R" and n.args[0] is FALSE:                 # false R b is written G b
        return "G" + interval_text(n.lo, n.hi) + " " + _wrap(n.args[1], _bare_for_unary)
    if op in ("and", "or", "imp", "iff", "xor"):
        sym = BINARY_SYMBOL[op]
        return f" {sym} ".join(_wrap(c, _tight) for c in n.args)
    if op in ("U", "R"):
        return f"{_wrap(n.args[0], _tight)} {op}{interval_text(n.lo, n.hi)} {_wrap(n.args[1], _tight)}"
    if op in ("W", "M", "S"):
        return f"{_wrap(n.args[0], _tight)} {op} {_wrap(n.args[1], _tight)}"
    raise FormulaError(f"cannot print operator {op!r}")
