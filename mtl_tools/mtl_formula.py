"""Metric temporal logic (MTL) over FINITE traces in DISCRETE time: formulas, normal form, semantics.

Time model
    A trace is a finite non-empty word  v_0 v_1 ... v_{n-1};  every letter v_i is the set of atomic
    propositions that are true at step i.  One step = one time unit, so  F[0,5]  means "within the
    next 5 steps".  This is the model of FRET's finite-trace formulas (``ftExpanded``, with ``LAST``).

Operators (the raw syntax tree, as written by the user)
    true false  ap(name)
    not and or imp iff xor
    X   strong next   (a next step must exist and satisfy the operand)
    N   weak next     (true at the last step, otherwise the next step satisfies the operand)
    F[lo,hi] G[lo,hi] U[lo,hi] R[lo,hi]        hi = None means "no upper bound"
    W (weak until)  M (strong release)          unbounded only
    LAST  is the formula N(false): it holds exactly at the last step of the trace.
  past-time mirror images (the formula is then evaluated at the LAST step of the trace read so far):
    Y   strong yesterday  (there is a previous step and it satisfies the operand)
    Z   weak yesterday    (true at the first step)
    O[lo,hi] a   once:        some j in [i-hi, i-lo], j >= 0, satisfies a
    H[lo,hi] a   historically: every j in [i-hi, i-lo], j >= 0, satisfies a   (vacuously true if none exists)
    a S b        since:  some j <= i satisfies b and a holds at j+1..i          (a T b = !(!a S !b), trigger)
    FIRST  is the formula Z(false): it holds exactly at the first step.

Semantics at position i of a trace of length n (positions i..n-1 exist)
    F[lo,hi] a    some j in [i+lo, i+hi], j < n, satisfies a            (strong: a witness must exist)
    G[lo,hi] a    every j in [i+lo, i+hi], j < n, satisfies a           (weak: vacuously true)
    a U[lo,hi] b  some k in [i+lo, i+hi], k < n, satisfies b and a holds at i..k-1
    a R[lo,hi] b  dual of U:  for every k in [i+lo, i+hi], k < n:  b holds at k or a holds at some j in i..k-1
                  (R is the operator written V in NuSMV / FRET)
    a W b = (a U b) | G a        a M b = b U (a & b)
    A trace satisfies a formula iff the formula holds at position 0.  The empty trace satisfies nothing.

The module has two layers that share one node class:
    * raw nodes (not, imp, iff, xor, F, G, W, M, ...) produced by the parser and kept as written;
    * NNF nodes (true false ap nap and or X N U R), produced by ``to_nnf``, used to build automata.
      ``and`` / ``or`` are built by simplifying constructors (flattening, sorting, duplicate and
      complement removal, pruning by a sound syntactic implication test).
"""
from __future__ import annotations

import sys
from functools import lru_cache
from itertools import combinations

sys.setrecursionlimit(max(sys.getrecursionlimit(), 3000))


class FormulaError(ValueError):
    """Raised for formulas that are malformed or outside the supported fragment."""


# ----------------------------------------------------------------------------- nodes
class Node:
    """An immutable, interned formula node (equal structure <=> the same object)."""
    __slots__ = ("op", "args", "lo", "hi", "name", "_str", "__weakref__")

    def __init__(self, op, args, lo, hi, name):
        self.op, self.args, self.lo, self.hi, self.name, self._str = op, args, lo, hi, name, None

    def __repr__(self):
        return f"<{self}>"

    def __str__(self):
        if self._str is None:
            from mtl_printer import to_text            # lazy: the printer imports this module
            self._str = to_text(self)
        return self._str


_TABLE: dict = {}


def make(op: str, args: tuple = (), lo: int = 0, hi=None, name=None) -> Node:
    key = (op, args, lo, hi, name)
    node = _TABLE.get(key)
    if node is None:
        node = _TABLE[key] = Node(op, args, lo, hi, name)
    return node


TRUE = make("true")
FALSE = make("false")
RAW_BOOL = ("not", "and", "or", "imp", "iff", "xor")
FUTURE_OPS = ("X", "N", "F", "G", "U", "R", "W", "M")
PAST_OPS = ("Y", "Z", "O", "H", "S")
RAW_TEMPORAL = FUTURE_OPS + PAST_OPS
UNARY_TEMPORAL = ("X", "N", "F", "G", "Y", "Z", "O", "H")
_MIRROR = {"Y": "X", "Z": "N", "O": "F", "H": "G", "S": "U"}


# ----------------------------------------------------------------------------- raw constructors
def ap(name: str) -> Node:
    return make("ap", (), 0, None, name)


def Not(a): return make("not", (a,))
def And(*a): return make("and", tuple(a))
def Or(*a): return make("or", tuple(a))
def Imp(a, b): return make("imp", (a, b))
def Iff(a, b): return make("iff", (a, b))
def Xor(a, b): return make("xor", (a, b))
def Xs(a): return make("X", (a,))                       # strong next
def Nw(a): return make("N", (a,))                       # weak next


def _interval(lo, hi):
    if not isinstance(lo, int) or lo < 0:
        raise FormulaError(f"the lower bound of an interval must be an integer >= 0, got {lo!r}")
    if hi is not None and (not isinstance(hi, int) or hi < lo):
        raise FormulaError(f"bad interval [{lo},{hi}]: the upper bound must be an integer >= the lower bound")
    return lo, hi


def F(a, lo=0, hi=None): lo, hi = _interval(lo, hi); return make("F", (a,), lo, hi)
def G(a, lo=0, hi=None): lo, hi = _interval(lo, hi); return make("G", (a,), lo, hi)
def U(a, b, lo=0, hi=None): lo, hi = _interval(lo, hi); return make("U", (a, b), lo, hi)
def R(a, b, lo=0, hi=None): lo, hi = _interval(lo, hi); return make("R", (a, b), lo, hi)
def W(a, b): return make("W", (a, b))
def M(a, b): return make("M", (a, b))


def Ys(a): return make("Y", (a,))                       # strong yesterday
def Zw(a): return make("Z", (a,))                       # weak yesterday
def Once(a, lo=0, hi=None): lo, hi = _interval(lo, hi); return make("O", (a,), lo, hi)
def Hist(a, lo=0, hi=None): lo, hi = _interval(lo, hi); return make("H", (a,), lo, hi)
def Since(a, b): return make("S", (a, b))


LAST = make("N", (FALSE,))                              # weak next of false: only the last step
FIRST = make("Z", (FALSE,))                             # weak yesterday of false: only the first step


def is_last(n) -> bool:
    return n is LAST


def is_first(n) -> bool:
    return n is FIRST


def is_not_last(n) -> bool:
    return n.op == "X" and n.args[0] is TRUE            # strong next of true = "there is a next step"


# ----------------------------------------------------------------------------- queries
def atoms(n: Node) -> list:
    """Atomic propositions of a formula, in order of first occurrence."""
    seen, out = set(), []

    def go(x):
        if x.op in ("ap", "nap"):
            if x.name not in seen:
                seen.add(x.name)
                out.append(x.name)
            return
        for c in x.args:
            go(c)
    go(n)
    return out


def size(n: Node) -> int:
    seen = set()

    def go(x):
        if x in seen:
            return
        seen.add(x)
        for c in x.args:
            go(c)
    go(n)
    return len(seen)


def time_direction(n: Node) -> str:
    """'future' (only future operators, LAST included), 'past' (only past operators), 'none' (purely
    propositional) or 'mixed'."""
    seen = set()
    stack = [n]
    visited = set()
    while stack:
        x = stack.pop()
        if x in visited:
            continue
        visited.add(x)
        if x.op in FUTURE_OPS:
            seen.add("future")
        elif x.op in PAST_OPS:
            seen.add("past")
        stack.extend(x.args)
    if len(seen) == 2:
        return "mixed"
    return next(iter(seen)) if seen else "none"


def mirror(n: Node) -> Node:
    """Past-time formula -> the future-time formula of the reversed trace:  Y->X, Z->N, O->F, H->G, S->U.
    A trace w satisfies the past formula at its last step iff the reversed trace satisfies the mirror at its first."""
    op = n.op
    if op in ("true", "false", "ap", "nap"):
        return n
    args = tuple(mirror(c) for c in n.args)
    if op in _MIRROR:
        return make(_MIRROR[op], args, n.lo, n.hi, n.name)
    if op in FUTURE_OPS:
        raise FormulaError("the formula mixes future-time and past-time operators; this is not supported")
    return make(op, args, n.lo, n.hi, n.name)


# ----------------------------------------------------------------------------- NNF: smart constructors
def _key(n: Node) -> str:
    return str(n)


def n_ap(name): return make("ap", (), 0, None, name)
def n_nap(name): return make("nap", (), 0, None, name)


def n_X(a: Node) -> Node:
    return FALSE if a is FALSE else make("X", (a,))


def n_N(a: Node) -> Node:
    return TRUE if a is TRUE else make("N", (a,))


def n_U(a: Node, b: Node, lo: int = 0, hi=None) -> Node:
    if hi is not None and hi < lo:
        return FALSE
    if b is FALSE:
        return FALSE
    if lo == 0 and b is TRUE:
        return TRUE
    if a is FALSE:                                       # only k = 0 can work, and only if lo == 0
        return b if lo == 0 else FALSE
    if lo == 0 and hi == 0:
        return b
    return make("U", (a, b), lo, hi)


def n_R(a: Node, b: Node, lo: int = 0, hi=None) -> Node:
    if hi is not None and hi < lo:
        return TRUE
    if b is TRUE:
        return TRUE
    if a is TRUE:                                        # a holds at 0, which releases every k >= 1
        return b if lo == 0 else TRUE
    if lo == 0 and hi == 0:
        return b
    return make("R", (a, b), lo, hi)


def _window_inside(lo1, hi1, lo2, hi2) -> bool:
    """[lo1,hi1] is a subset of [lo2,hi2]   (hi = None is infinity)."""
    if lo1 < lo2:
        return False
    return hi2 is None or (hi1 is not None and hi1 <= hi2)


_IMPLIES_MEMO: dict = {}


def implies(x: Node, y: Node) -> bool:
    """Sound but incomplete syntactic test of  x => y  (True means the implication really holds)."""
    if x is y or x is FALSE or y is TRUE:
        return True
    key = (x, y)
    r = _IMPLIES_MEMO.get(key)
    if r is None:
        r = _IMPLIES_MEMO[key] = _implies(x, y)
    return r


def _implies(x: Node, y: Node) -> bool:
    if x.op == "or":
        return all(implies(c, y) for c in x.args)
    if y.op == "and":
        return all(implies(x, c) for c in y.args)
    if x.op == "and" and any(implies(c, y) for c in x.args):
        return True
    if y.op == "or" and any(implies(x, c) for c in y.args):
        return True
    if x.op in ("X", "N") and y.op in ("X", "N"):
        if x.op == "N" and y.op == "X":
            return False                                 # a weak next does not imply a strong one
        return implies(x.args[0], y.args[0])
    if x.op == "U" and y.op == "U":                      # a smaller window / stronger operands imply
        return (_window_inside(x.lo, x.hi, y.lo, y.hi)
                and implies(x.args[0], y.args[0]) and implies(x.args[1], y.args[1]))
    if x.op == "R" and y.op == "R":                      # a bigger window / stronger operands imply
        return (_window_inside(y.lo, y.hi, x.lo, x.hi)
                and implies(x.args[0], y.args[0]) and implies(x.args[1], y.args[1]))
    return False


def _complementary(items) -> bool:
    pos = {c.name for c in items if c.op == "ap"}
    return any(c.op == "nap" and c.name in pos for c in items)


def _prune(items, conj: bool) -> list:
    """Keep an antichain: in a conjunction drop what is implied by another member, in a disjunction
    drop what implies another member."""
    kept: list = []
    for c in sorted(items, key=_key):
        if conj:
            if any(implies(k, c) for k in kept):
                continue
            kept = [k for k in kept if not implies(c, k)] + [c]
        else:
            if any(implies(c, k) for k in kept):
                continue
            kept = [k for k in kept if not implies(k, c)] + [c]
    return kept


def n_and(items) -> Node:
    flat = []
    for x in items:
        if x is FALSE:
            return FALSE
        if x is TRUE:
            continue
        flat.extend(x.args if x.op == "and" else (x,))
    uniq = list(dict.fromkeys(flat))
    if _complementary(uniq):
        return FALSE
    kept = _prune(uniq, True)
    if not kept:
        return TRUE
    if len(kept) == 1:
        return kept[0]
    return make("and", tuple(kept))


def n_or(items) -> Node:
    flat = []
    for x in items:
        if x is TRUE:
            return TRUE
        if x is FALSE:
            continue
        flat.extend(x.args if x.op == "or" else (x,))
    uniq = list(dict.fromkeys(flat))
    if _complementary(uniq):
        return TRUE
    kept = _prune(uniq, False)
    if not kept:
        return FALSE
    if len(kept) == 1:
        return kept[0]
    return make("or", tuple(kept))


# ----------------------------------------------------------------------------- raw -> NNF
@lru_cache(maxsize=None)
def to_nnf(n: Node, neg: bool = False) -> Node:
    """Negation normal form of a raw (or already normalised) formula; ``neg`` negates it."""
    op = n.op
    if op == "true":
        return FALSE if neg else TRUE
    if op == "false":
        return TRUE if neg else FALSE
    if op == "ap":
        return n_nap(n.name) if neg else n_ap(n.name)
    if op == "nap":
        return n_ap(n.name) if neg else n_nap(n.name)
    if op == "not":
        return to_nnf(n.args[0], not neg)
    if op in ("and", "or"):
        parts = [to_nnf(c, neg) for c in n.args]
        return n_and(parts) if (op == "and") != neg else n_or(parts)
    if op == "imp":
        a, b = n.args
        return to_nnf(Or(Not(a), b), neg)
    if op == "iff":
        a, b = n.args
        return to_nnf(And(Imp(a, b), Imp(b, a)), neg)
    if op == "xor":
        a, b = n.args
        return to_nnf(Or(And(a, Not(b)), And(Not(a), b)), neg)
    if op == "X":
        return n_N(to_nnf(n.args[0], True)) if neg else n_X(to_nnf(n.args[0]))
    if op == "N":
        return n_X(to_nnf(n.args[0], True)) if neg else n_N(to_nnf(n.args[0]))
    if op == "F":
        return n_R(FALSE, to_nnf(n.args[0], True), n.lo, n.hi) if neg else n_U(TRUE, to_nnf(n.args[0]), n.lo, n.hi)
    if op == "G":
        return n_U(TRUE, to_nnf(n.args[0], True), n.lo, n.hi) if neg else n_R(FALSE, to_nnf(n.args[0]), n.lo, n.hi)
    if op == "U":
        a, b = n.args
        if neg:
            return n_R(to_nnf(a, True), to_nnf(b, True), n.lo, n.hi)
        return n_U(to_nnf(a), to_nnf(b), n.lo, n.hi)
    if op == "R":
        a, b = n.args
        if neg:
            return n_U(to_nnf(a, True), to_nnf(b, True), n.lo, n.hi)
        return n_R(to_nnf(a), to_nnf(b), n.lo, n.hi)
    if op == "W":                                        # a W b = (a U b) | G a
        a, b = n.args
        return to_nnf(Or(U(a, b), G(a)), neg)
    if op == "M":                                        # a M b = b U (a & b)
        a, b = n.args
        return to_nnf(U(b, And(a, b)), neg)
    if op in PAST_OPS:
        raise FormulaError("past-time operators must be mirrored (mirror()) before the normal form is built")
    raise FormulaError(f"unknown operator {op!r}")


def rewrite_last_release(n: Node) -> Node:
    """Cosmetic simplification of a raw formula:  LAST R f  ->  G f   (equal on finite traces),
    and  true U f -> F f,  false R f -> G f.  Nothing else is changed."""
    if not n.args:
        return n
    args = tuple(rewrite_last_release(c) for c in n.args)
    if n.op == "R" and n.lo == 0 and n.hi is None and (args[0] is LAST or args[0] is FALSE):
        return G(args[1])
    if n.op == "U" and args[0] is TRUE:
        return F(args[1], n.lo, n.hi)
    if n.op == "R" and args[0] is FALSE:
        return G(args[1], n.lo, n.hi)
    return make(n.op, args, n.lo, n.hi, n.name)


# ----------------------------------------------------------------------------- reference semantics
def holds(f: Node, word, i: int = 0, _memo=None) -> bool:
    """Does position ``i`` of the finite ``word`` (a sequence of sets of true APs) satisfy ``f``?
    Direct transcription of the definitions in the module docstring; it works on RAW formulas, so it
    is an independent oracle for the automaton construction."""
    memo = {} if _memo is None else _memo
    n = len(word)

    def h(x: Node, i: int) -> bool:
        key = (x, i)
        r = memo.get(key)
        if r is None:
            r = memo[key] = go(x, i)
        return r

    def window(x: Node, i: int):
        hi = n - 1 if x.hi is None else min(i + x.hi, n - 1)
        return range(i + x.lo, hi + 1)

    def go(x: Node, i: int) -> bool:
        op = x.op
        if op == "true":
            return True
        if op == "false":
            return False
        if op == "ap":
            return x.name in word[i]
        if op == "nap":
            return x.name not in word[i]
        if op == "not":
            return not h(x.args[0], i)
        if op == "and":
            return all(h(c, i) for c in x.args)
        if op == "or":
            return any(h(c, i) for c in x.args)
        if op == "imp":
            return (not h(x.args[0], i)) or h(x.args[1], i)
        if op == "iff":
            return h(x.args[0], i) == h(x.args[1], i)
        if op == "xor":
            return h(x.args[0], i) != h(x.args[1], i)
        if op == "X":
            return i + 1 < n and h(x.args[0], i + 1)
        if op == "N":
            return i + 1 >= n or h(x.args[0], i + 1)
        if op == "F":
            return any(h(x.args[0], j) for j in window(x, i))
        if op == "G":
            return all(h(x.args[0], j) for j in window(x, i))
        if op == "U":
            a, b = x.args
            return any(h(b, k) and all(h(a, j) for j in range(i, k)) for k in window(x, i))
        if op == "R":
            a, b = x.args
            return all(h(b, k) or any(h(a, j) for j in range(i, k)) for k in window(x, i))
        if op == "W":
            a, b = x.args
            return (any(h(b, k) and all(h(a, j) for j in range(i, k)) for k in range(i, n))
                    or all(h(a, j) for j in range(i, n)))
        if op == "M":
            a, b = x.args
            return any(h(a, k) and h(b, k) and all(h(b, j) for j in range(i, k)) for k in range(i, n))
        if op == "Y":
            return i > 0 and h(x.args[0], i - 1)
        if op == "Z":
            return i == 0 or h(x.args[0], i - 1)
        if op in ("O", "H"):
            first = 0 if x.hi is None else max(0, i - x.hi)
            js = range(first, i - x.lo + 1)
            return any(h(x.args[0], j) for j in js) if op == "O" else all(h(x.args[0], j) for j in js)
        if op == "S":
            a, b = x.args
            return any(h(b, j) and all(h(a, k) for k in range(j + 1, i + 1)) for j in range(i + 1))
        raise FormulaError(f"unknown operator {op!r}")

    return h(f, i)


def accepts(f: Node, word) -> bool:
    """A finite trace satisfies a future-time f iff f holds at position 0; the empty trace satisfies nothing."""
    return len(word) > 0 and holds(f, word, 0)


def accepts_past(f: Node, word) -> bool:
    """A finite trace satisfies a past-time f iff f holds at its LAST position; the empty trace satisfies nothing."""
    return len(word) > 0 and holds(f, word, len(word) - 1)


def all_subsets(names) -> list:
    names = list(names)
    return [frozenset(c) for r in range(len(names) + 1) for c in combinations(names, r)]
