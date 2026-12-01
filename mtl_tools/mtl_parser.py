"""Reader of MTL formulas.  One tolerant parser understands several notations at once (they do not clash):

  primary (Spot/TLSF/NuSMV style)  G ((a & !b) -> (F[0,5] c | F[0,4] LAST))      a U[1,3] b     X[!] a   X[2] a
  FRET / NuSMV / nuXmv             (LAST V ((ask & (! u)) -> ((F[<=5] o) | (F[<5] LAST))))     V = release, TRUE/FALSE
  Spot / TLSF / LTLf               a && b || c   a <-> b   G(a -> F[2:5] b)   X[!]  W  M  1  0     (see README: F[n:m] is strong here)
  words (RTAMT / PSL flavour)      always[0,5](a implies eventually[0,3] b)   a until[0,5] b   not a   next a
  Unicode / textbook               □(a → ◇_[0,5] b)    G_[0,5] a    [](a -> <>_[0,5] b)     ¬ ∧ ∨ → ↔ ⊤ ⊥

  past time (FRET pt/ptExpanded)  (H ((O[=5] (c & !open)) -> (O[<5] ((Z FALSE) | open))))    ((! n) S ((! n) & c))
                                   Y yesterday (strong)  Z (weak)  O once  H historically  S since  T trigger  FIRST

Intervals (discrete time, integers): [a,b]  [a:b]  [a..b]  [a,inf]  [a,]  [<=b]  [<b]  [=n]  [>=a]  [>a]  [n].
Precedence, from the weakest:  <->   ->(right)   xor   |   &   U R V W M S T (right)   unary (! X F G Y Z O H ...).
A formula must not mix future-time and past-time operators.  An atomic proposition whose name collides with a
keyword (e.g. ``next``, ``F``, ``H``) can be written in double quotes: "H".
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import mtl_formula as mf
from mtl_formula import FormulaError, Node
from mtl_printer import IDENT

_WORD_OPS = {
    "not": "NOT", "and": "AND", "or": "OR", "implies": "IMP", "iff": "IFF", "xor": "XOR",
    "always": "G", "globally": "G", "eventually": "F", "finally": "F", "next": "X",
    "until": "U", "release": "R", "weak_until": "W",
    "yesterday": "Y", "prev": "Y", "previous": "Y", "once": "O", "historically": "H", "since": "S",
    "true": "TRUE", "TRUE": "TRUE", "True": "TRUE", "false": "FALSE", "FALSE": "FALSE", "False": "FALSE",
}
_LETTER_OPS = {"X": "X", "F": "F", "G": "G", "U": "U", "R": "R", "V": "R", "W": "W", "M": "M",
               "Y": "Y", "Z": "Z", "O": "O", "H": "H", "S": "S", "T": "T"}
_FIRST_NAMES = ("FIRST", "first")
_SYMBOLS = [   # longest first
    ("<->", "IFF"), ("<=>", "IFF"), ("&&", "AND"), ("||", "OR"), ("->", "IMP"), ("=>", "IMP"),
    ("/\\", "AND"), ("\\/", "OR"), ("<>", "F"), ("..", ".."), ("<=", "<="), (">=", ">="),
    ("!", "NOT"), ("~", "NOT"), ("&", "AND"), ("|", "OR"), ("^", "XOR"),
    ("¬", "NOT"), ("∧", "AND"), ("∨", "OR"), ("→", "IMP"), ("⇒", "IMP"), ("↔", "IFF"), ("⇔", "IFF"),
    ("□", "G"), ("◇", "F"), ("○", "X"), ("⊤", "TRUE"), ("⊥", "FALSE"),
    ("(", "("), (")", ")"), ("[", "["), ("]", "]"), (",", ","), (":", ":"), ("<", "<"), (">", ">"), ("=", "="),
]
_INF = {"inf", "infinity", "oo", "∞"}


class ParseError(FormulaError):
    def __init__(self, msg, text="", pos=None):
        if pos is not None and text:
            msg = f"{msg}\n    {text}\n    {' ' * pos}^"
        super().__init__(msg)


class Tok:
    __slots__ = ("kind", "val", "pos")

    def __init__(self, kind, val, pos):
        self.kind, self.val, self.pos = kind, val, pos

    def __repr__(self):
        return f"Tok({self.kind},{self.val!r})"


def tokenize(text: str, last_names=("LAST", "last")):
    toks, i, n = [], 0, len(text)
    while i < n:
        ch = text[i]
        if ch.isspace():
            i += 1
            continue
        if ch == '"':
            j = i + 1
            buf = []
            while j < n and text[j] != '"':
                if text[j] == "\\" and j + 1 < n:
                    j += 1
                buf.append(text[j])
                j += 1
            if j >= n:
                raise ParseError("unterminated quoted name", text, i)
            toks.append(Tok("AP", "".join(buf), i))
            i = j + 1
            continue
        if ch.isdigit():
            j = i
            while j < n and text[j].isdigit():
                j += 1
            toks.append(Tok("NUM", int(text[i:j]), i))
            i = j
            continue
        if ch == "∞":
            toks.append(Tok("AP", "inf", i))
            i += 1
            continue
        if ch.isalpha() or ch == "_":
            m = re.compile(r"[A-Za-z_][A-Za-z0-9_$.]*").match(text, i)
            if not m:
                raise ParseError(f"unexpected character {ch!r}", text, i)
            word, j = m.group(0), m.end()
            if word == "_" and j < n and text[j] == "[":          # the separator in  G_[0,5]  or  []_[0,5]
                i = j
                continue
            if len(word) == 2 and word[1] == "_" and word[0] in _LETTER_OPS and j < n and text[j] == "[":
                toks.append(Tok(_LETTER_OPS[word[0]], word[0], i))
                i = j
                continue
            if word in last_names:
                toks.append(Tok("LAST", word, i))
            elif word in _FIRST_NAMES:
                toks.append(Tok("FIRST", word, i))
            elif word in _LETTER_OPS:
                toks.append(Tok(_LETTER_OPS[word], word, i))
            elif word in _WORD_OPS:
                toks.append(Tok(_WORD_OPS[word], word, i))
            else:
                toks.append(Tok("AP", word, i))
            i = j
            continue
        for sym, kind in _SYMBOLS:
            if text.startswith(sym, i):
                toks.append(Tok(kind, sym, i))
                i += len(sym)
                break
        else:
            raise ParseError(f"unexpected character {ch!r}", text, i)
    toks.append(Tok("END", "", n))
    return toks


class _Parser:
    def __init__(self, text, next_weak=True, last_names=("LAST", "last")):
        self.text, self.next_weak = text, next_weak
        self.toks = tokenize(text, last_names)
        self.i = 0

    # -- helpers
    @property
    def tok(self):
        return self.toks[self.i]

    def peek(self, k=1):
        return self.toks[min(self.i + k, len(self.toks) - 1)]

    def eat(self, kind=None):
        t = self.tok
        if kind is not None and t.kind != kind:
            raise ParseError(f"expected {kind!r} but found {t.val!r}" if t.kind != "END"
                             else f"expected {kind!r} but the formula ended", self.text, t.pos)
        self.i += 1
        return t

    def fail(self, msg, tok=None):
        raise ParseError(msg, self.text, (tok or self.tok).pos)

    # -- intervals
    def at_interval(self):
        return self.tok.kind == "[" and self.peek().kind != "]"

    def _num(self):
        t = self.tok
        if t.kind != "NUM":
            self.fail("an integer was expected in the interval (time is discrete)")
        self.i += 1
        return t.val

    def interval(self):
        """Parse [...] and return (lo, hi); hi is None for 'no upper bound'."""
        self.eat("[")
        t = self.tok
        if t.kind in ("<=", "<", "=", ">=", ">"):
            self.i += 1
            v = self._num()
            lo, hi = {"<=": (0, v), "<": (0, v - 1), "=": (v, v), ">=": (v, None), ">": (v + 1, None)}[t.kind]
            if hi is not None and hi < 0:
                self.fail("the interval [<0] is empty", t)
        else:
            lo = self._num()
            if self.tok.kind in (",", ":", ".."):
                self.i += 1
                if self.tok.kind == "]":
                    hi = None
                elif self.tok.kind == "AP" and self.tok.val in _INF:
                    self.i += 1
                    hi = None
                else:
                    hi = self._num()
            else:
                hi = lo                                           # [n] means exactly n
        self.eat("]")
        try:
            return mf._interval(lo, hi)
        except FormulaError as e:
            self.fail(str(e), t)

    def next_operator(self, strong_default=False):
        """X, X[!], X[n], X[n!]"""
        t = self.eat("X")
        strong, count = not self.next_weak, 1
        if self.tok.kind == "[":
            self.i += 1
            if self.tok.kind == "NUM":
                count = self.tok.val
                self.i += 1
            if self.tok.kind == "NOT":                            # the '!' of  X[!]  and  X[n!]
                strong = True
                self.i += 1
            self.eat("]")
        return (mf.Xs if strong else mf.Nw), count, t

    # -- grammar
    def parse(self):
        if self.tok.kind == "END":
            self.fail("empty formula")
        f = self.iff()
        if self.tok.kind != "END":
            self.fail(f"unexpected {self.tok.val!r}")
        return f

    def iff(self):
        left = self.imp()
        while self.tok.kind == "IFF":
            self.i += 1
            left = mf.Iff(left, self.imp())
        return left

    def imp(self):
        left = self.xor()
        if self.tok.kind == "IMP":
            self.i += 1
            return mf.Imp(left, self.imp())
        return left

    def xor(self):
        left = self.or_()
        while self.tok.kind == "XOR":
            self.i += 1
            left = mf.Xor(left, self.or_())
        return left

    def or_(self):
        items = [self.and_()]
        while self.tok.kind == "OR":
            self.i += 1
            items.append(self.and_())
        return items[0] if len(items) == 1 else mf.Or(*items)

    def and_(self):
        items = [self.binary()]
        while self.tok.kind == "AND":
            self.i += 1
            items.append(self.binary())
        return items[0] if len(items) == 1 else mf.And(*items)

    def binary(self):
        left = self.unary()
        t = self.tok
        if t.kind in ("U", "R", "W", "M", "S", "T"):
            self.i += 1
            lo, hi = (0, None)
            if self.at_interval():
                if t.kind in ("W", "M", "S", "T"):
                    self.fail(f"{t.val} has no metric version; use U or R (future) or O / H (past) with an interval", t)
                lo, hi = self.interval()
            right = self.binary()                                 # right associative
            if t.kind == "U":
                return mf.U(left, right, lo, hi)
            if t.kind == "R":
                return mf.R(left, right, lo, hi)
            if t.kind == "S":
                return mf.Since(left, right)
            if t.kind == "T":                                     # a T b = !(!a S !b)
                return mf.Not(mf.Since(mf.Not(left), mf.Not(right)))
            return mf.W(left, right) if t.kind == "W" else mf.M(left, right)
        return left

    def unary(self):
        t = self.tok
        k = t.kind
        if k == "NOT":
            self.i += 1
            return mf.Not(self.unary())
        if k == "X":
            ctor, count, _ = self.next_operator()
            f = self.unary()
            for _ in range(count):
                f = ctor(f)
            return f
        if k in ("Y", "Z"):
            self.i += 1
            f = self.unary()
            return mf.Ys(f) if k == "Y" else mf.Zw(f)
        if k in ("F", "G", "O", "H"):
            self.i += 1
            lo, hi = (0, None)
            if self.at_interval():
                lo, hi = self.interval()
            f = self.unary()
            ctor = {"F": mf.F, "G": mf.G, "O": mf.Once, "H": mf.Hist}[k]
            return ctor(f, lo, hi)
        if k == "[" and self.peek().kind == "]":                  # [] = always
            self.i += 2
            lo, hi = (0, None)
            if self.at_interval():
                lo, hi = self.interval()
            return mf.G(self.unary(), lo, hi)
        return self.primary()

    def primary(self):
        t = self.tok
        k = t.kind
        if k == "(":
            self.i += 1
            f = self.iff()
            self.eat(")")
            return f
        if k == "AP":
            self.i += 1
            return mf.ap(t.val)
        if k == "TRUE":
            self.i += 1
            return mf.TRUE
        if k == "FALSE":
            self.i += 1
            return mf.FALSE
        if k == "LAST":
            self.i += 1
            return mf.LAST
        if k == "FIRST":
            self.i += 1
            return mf.FIRST
        if k == "NUM" and t.val in (0, 1):
            self.i += 1
            return mf.TRUE if t.val == 1 else mf.FALSE
        if k == "END":
            self.fail("the formula ended unexpectedly")
        self.fail(f"unexpected {t.val!r}")


def parse(text: str, next_weak: bool = True, last_names=("LAST", "last")) -> Node:
    """Parse one formula.  ``next_weak``: whether a plain ``X`` is the weak next (Spot/TLSF convention)."""
    return _Parser(text, next_weak, tuple(last_names)).parse()


# ----------------------------------------------------------------------------- formula files
_LABEL = re.compile(r"^\s*([A-Za-z0-9_][A-Za-z0-9_.\-]*)\s*:(?!:)\s*(.*)$")


def _strip_comment(line: str) -> str:
    in_quote = False
    for i, ch in enumerate(line):
        if ch == '"':
            in_quote = not in_quote
        elif not in_quote and (ch == "#" or line.startswith("//", i)):
            return line[:i]
    return line


def read_formula_texts(path):
    """Read a formula file and return [(id, text)].

    * text file (any extension but .json): one formula per line, optionally ``id: formula``;
      empty lines and comments (``# ...`` and ``// ...``) are ignored;  ``-`` reads standard input.
    * .json: a list of strings, a list of objects with a formula under "formula"/"mtl"/"ltl" (and an id under
      "id"/"name"/"reqid"), or an object {id: formula}.
    """
    if str(path) == "-":
        import sys
        raw = sys.stdin.read()
        stem = "formula"
    else:
        p = Path(path)
        raw = p.read_text(encoding="utf-8-sig")
        stem = p.stem
    out = []
    if str(path).lower().endswith(".json"):
        data = json.loads(raw)
        if isinstance(data, dict):
            data = [{"id": k, "formula": v} for k, v in data.items()]
        if not isinstance(data, list):
            raise FormulaError("a JSON formula file must hold a list or an object")
        for i, item in enumerate(data):
            if isinstance(item, str):
                out.append((f"{stem}_{i + 1}" if len(data) > 1 else stem, item))
            elif isinstance(item, dict):
                text = next((item[k] for k in ("formula", "mtl", "ltl") if isinstance(item.get(k), str)), None)
                if text is None:
                    if "reqid" in item and "semantics" in item:
                        raise FormulaError("this looks like a FRET export; extract the formulas first with fret2mtl.py")
                    raise FormulaError(f"item {i + 1} of the JSON file has no 'formula' field")
                ident = next((str(item[k]) for k in ("id", "name", "reqid") if item.get(k)), None)
                out.append((ident or (f"{stem}_{i + 1}" if len(data) > 1 else stem), text))
            else:
                raise FormulaError(f"item {i + 1} of the JSON file is neither a string nor an object")
        return out
    lines = []
    for lineno, line in enumerate(raw.splitlines(), 1):
        line = _strip_comment(line).strip()
        if line:
            lines.append((lineno, line))
    for k, (lineno, line) in enumerate(lines, 1):
        m = _LABEL.match(line)
        if m and not re.match(r"^\d+$", m.group(1)):
            out.append((m.group(1), m.group(2)))
        else:
            out.append((stem if len(lines) == 1 else f"{stem}_{k}", line))
    return out
