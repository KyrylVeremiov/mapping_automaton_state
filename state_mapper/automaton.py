"""Deterministic finite automata with *partial* transition functions.

A complete automaton is simply a partial one that happens to be defined everywhere.

Native text format (``*.aut``), one item per line, ``#`` starts a comment::

    name: optional human readable title
    alphabet: a b c          # optional, letters are also collected from the transitions
    start: s0                # required
    states: s0 s1 s2 trap    # optional; only needed for states without transitions
    accept: s1 s2            # optional; read for compatibility but IGNORED (see below)
    s0 -a-> s1               # a single letter
    s0 -a,b-> s1             # several letters
    s0 -*-> s2               # any letter
    s0 -!a-> s2              # any letter except a   (also  -!a,b->  = except a and b)

Transition labels (the same in EVERY file format)
    ``a``      a letter           ``a,b``  a list of letters
    ``*``      any letter         ``!a``   any letter except a  (``!a,b``: except a and b)

Alphabet
    One alphabet is used for both automata: the union of the declared letters and of all
    letters that occur in the transitions of either file.  ``*`` and ``!`` are expanded
    over this union.

Determinism with overlapping transitions
    explicit letter  >  ``!``-transition  >  ``*``-transition.
    Two transitions of the same priority that cover the same letter with different
    targets are an error, and so are epsilon transitions.

Accepting states
    The formal text has no accepting states: every state of both automata is admissible
    (M_A = Q_A, M_B = Q_B).  Accepting/final states found in a file are remembered
    (``declared_accepting``) but have no influence on the result.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

LETTERS, NOT, ANY = "letters", "not", "any"

# textual names of the empty word in the file formats (epsilon transitions are not supported)
EPSILON_NAMES = {"<eps>", "eps", "epsilon", "\u03b5", "\u03bb", "lambda"}

_TRANSITION = re.compile(r"^(\S+)\s+-\s*(.*?)\s*->\s*(\S+)$")
_KEYVAL = re.compile(r"^(name|title|alphabet|start|accept|states)\s*:\s*(.*)$", re.IGNORECASE)


class AutomatonError(ValueError):
    """Raised for malformed or non-deterministic automata."""


@dataclass(frozen=True)
class RawTransition:
    """A transition as written in the file (before ``*`` and ``!`` are expanded)."""
    src: str
    kind: str          # LETTERS / NOT / ANY
    letters: tuple     # letters (LETTERS) or the excluded letters (NOT); empty for ANY
    dst: str
    line: int          # line / item number, for error messages


class Automaton:
    """A deterministic automaton (Q, Sigma, delta, start) with a partial function delta."""

    def __init__(self, source: str = "<automaton>"):
        self.source = source
        self.name = ""
        self.states: list = []
        self.start = None
        self.declared_alphabet: list = []
        self.declared_accepting: list = []      # informational only, never used by the algorithms
        self.raw: list = []
        # filled in by compile():
        self.sigma: list = []
        self.delta: dict = {}                   # (state, letter) -> state

    # ---------------------------------------------------------------- building
    def add_state(self, s: str) -> None:
        if s not in self.states:
            self.states.append(s)

    def letters(self) -> set:
        """All letters mentioned in the file (declared, or in a transition label)."""
        out = set(self.declared_alphabet)
        for t in self.raw:
            out.update(t.letters)
        return out

    # ---------------------------------------------------------------- compiling
    def compile(self, sigma) -> None:
        """Expand ``*`` / ``!`` over ``sigma`` and build the partial table ``delta``."""
        self.sigma = list(sigma)
        by_src: dict = {}
        for t in self.raw:
            by_src.setdefault(t.src, []).append(t)

        delta = {}
        for q in self.states:
            explicit, nots, anys = {}, [], []
            for t in by_src.get(q, []):
                if t.kind == LETTERS:
                    for c in t.letters:
                        if c in explicit and explicit[c][0] != t.dst:
                            raise AutomatonError(
                                f"{self.source}: state '{q}' has two different transitions on "
                                f"'{c}' (items {explicit[c][1]} and {t.line}): not deterministic")
                        explicit[c] = (t.dst, t.line)
                elif t.kind == NOT:
                    nots.append(t)
                else:
                    anys.append(t)
            # '*' covers every letter, so two '*' with different targets always conflict
            if len({t.dst for t in anys}) > 1:
                raise AutomatonError(f"{self.source}: state '{q}' has several different '*' transitions")
            for c in self.sigma:
                if c in explicit:                                   # priority 1: explicit letter
                    delta[(q, c)] = explicit[c][0]
                    continue
                hit = [t for t in nots if c not in t.letters]       # priority 2: '!'
                if hit:
                    if len({t.dst for t in hit}) > 1:
                        raise AutomatonError(
                            f"{self.source}: state '{q}': the '!' transitions of items "
                            f"{hit[0].line} and {hit[1].line} both cover the letter '{c}' "
                            "with different targets: not deterministic")
                    delta[(q, c)] = hit[0].dst
                elif anys:                                          # priority 3: '*'
                    delta[(q, c)] = anys[0].dst
        self.delta = delta

    # ---------------------------------------------------------------- queries
    def step(self, q, c):
        """One-step partial transition function; None if undefined."""
        return self.delta.get((q, c))

    def is_complete(self) -> bool:
        return all((q, c) in self.delta for q in self.states for c in self.sigma)


# -------------------------------------------------------------------- parsing
def _split_list(text: str) -> list:
    return [x for x in re.split(r"[\s,]+", text.strip()) if x]


def parse_label(label: str, source: str, line) -> tuple:
    """``'a'``, ``'a,b'``, ``'*'``, ``'!a'`` or ``'!a,b'`` -> (kind, letters)."""
    label = label.strip()
    if label == "*":
        return ANY, ()
    kind = LETTERS
    if label.startswith("!"):
        kind, label = NOT, label[1:]
    letters = tuple(x.strip() for x in label.split(",") if x.strip())
    if not letters:
        raise AutomatonError(f"{source}: item {line}: empty transition label"
                             if kind == LETTERS else f"{source}: item {line}: '!' needs at least one letter")
    for c in letters:
        if re.search(r"\s", c) or c == "*" or c.startswith("!"):
            raise AutomatonError(f"{source}: item {line}: bad letter {c!r} in the label")
    return kind, letters


def parse_automaton(text: str, source: str = "<string>") -> Automaton:
    """Parse the native ``.aut`` text format."""
    a = Automaton(source)
    for lineno, raw in enumerate(text.splitlines(), 1):
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        m = _KEYVAL.match(line)
        if m:
            key, value = m.group(1).lower(), m.group(2).strip()
            if key in ("name", "title"):
                a.name = value
            elif key == "alphabet":
                a.declared_alphabet += _split_list(value)
            elif key == "start":
                if not value or len(value.split()) != 1:
                    raise AutomatonError(f"{source}:{lineno}: 'start' needs exactly one state")
                a.start = value
                a.add_state(value)
            elif key == "accept":
                for s in _split_list(value):
                    a.declared_accepting.append(s)
                    a.add_state(s)
            elif key == "states":
                for s in _split_list(value):
                    a.add_state(s)
            continue
        m = _TRANSITION.match(line)
        if not m:
            raise AutomatonError(f"{source}:{lineno}: cannot parse line: {raw.strip()!r}")
        src, label, dst = m.groups()
        kind, letters = parse_label(label, source, lineno)
        a.add_state(src)
        a.add_state(dst)
        a.raw.append(RawTransition(src, kind, letters, dst, lineno))
    if a.start is None:
        raise AutomatonError(f"{source}: no 'start:' line")
    return a


def build_automaton(source, name, start, transitions, states=(), accepting=None, alphabet=()) -> Automaton:
    """Common constructor for all file formats.

    transitions: iterable of (src, label, dst); label is a letter, 'a,b', '*' or '!a'.
    accepting  : remembered for information only (it has no influence on the result).
    """
    a = Automaton(source)
    a.name = name or ""
    a.declared_alphabet = [str(x) for x in alphabet]
    if start is None or str(start) == "":
        raise AutomatonError(f"{source}: no start state")
    a.start = str(start)
    a.add_state(a.start)
    for s in states:
        a.add_state(str(s))
    for i, (src, label, dst) in enumerate(transitions, 1):
        kind, letters = parse_label(str(label), source, i)
        a.add_state(str(src))
        a.add_state(str(dst))
        a.raw.append(RawTransition(str(src), kind, letters, str(dst), i))
    if accepting:
        a.declared_accepting = [str(x) for x in accepting]
        for x in a.declared_accepting:
            a.add_state(x)
    return a


def load_automaton(path, fmt: str = "auto") -> Automaton:
    """Load one automaton (``fmt``: see formats.FORMATS; ``auto`` = by extension / content)."""
    from formats import load_automaton as _load     # imported lazily: formats imports this module
    return _load(path, fmt)


def common_alphabet(A: Automaton, B: Automaton) -> list:
    """The alphabet shared by both automata: declared letters + letters that occur in transitions."""
    sigma = sorted(A.letters() | B.letters())
    if not sigma:
        raise AutomatonError(
            "the alphabet is empty: neither file contains a single letter. Declare the alphabet "
            "(\"alphabet\" in .aut / .json files) or write at least one explicit letter")
    return sigma


def load_pair(old_path, new_path, fmt: str = "auto"):
    """Load A (old) and B (new) and compile both over the common alphabet."""
    A, B = load_automaton(old_path, fmt), load_automaton(new_path, fmt)
    sigma = common_alphabet(A, B)
    A.compile(sigma)
    B.compile(sigma)
    return A, B
