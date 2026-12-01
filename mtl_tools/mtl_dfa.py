"""MTL formula (finite traces, discrete time)  ->  deterministic finite automaton.

Construction (Brzozowski-style derivatives / formula progression for LTLf, extended with metric bounds)

* The alphabet is the set of valuations of the atomic propositions: a letter is the set of propositions that are
  true at one time step.  Letters are named by their true propositions joined with ``+`` (``ask+open``), the empty
  valuation is ``none``.
* A state is a Boolean combination (a canonical DNF) of the "next-step obligations"  X f  (strong) and  N f  (weak).
  ``prog(f, v)`` consumes one letter v: it expands every temporal operator of f at the current step and leaves what
  must hold from the next step on, e.g.   F[0,3] q  --v-->  q  |  X F[0,2] q ;   G p --v--> p & N G p.
* The initial state is  X f  (a first step must exist).  A state accepts the trace read so far if its obligations are
  satisfied when the trace ends here: strong obligations X f fail, weak ones N f hold.
* States are kept in canonical form (minimal DNF over the obligations, so there are finitely many of them), then the automaton is minimised (Moore) and, by default, trimmed (the rejecting sink is removed).
"""
from __future__ import annotations

import re
from collections import deque
from dataclasses import dataclass, field

import mtl_formula as mf
from mtl_formula import FALSE, FormulaError, Node, TRUE, n_and, n_N, n_or, n_U, n_X


class TooBig(FormulaError):
    pass


# ----------------------------------------------------------------------------- progression
# A state is a Boolean combination of "next-step obligations" X f (strong) / N f (weak), kept as a DNF:
# a frozenset of cubes, a cube being a frozenset of atoms (atoms are NOT merged, so they all come from a finite set).
# FALSE = no cube; TRUE = one empty cube.  For monotone functions the minimal DNF is unique, which makes the
# states canonical (and their number finite); cubes are reduced with the sound implication test of mtl_formula.
C_TRUE = frozenset([frozenset()])
C_FALSE = frozenset()


def lift(node: Node):
    """State of a single atom (or of a constant)."""
    if node is TRUE:
        return C_TRUE
    if node is FALSE:
        return C_FALSE
    return frozenset([frozenset([node])])


def _reduce_cube(cube):
    """Drop atoms implied by other atoms of the cube; None if the cube is contradictory (LAST and a strong next)."""
    atoms = sorted(cube, key=str)
    if mf.LAST in cube and any(a.op == "X" for a in atoms):
        return None
    kept: list = []
    for a in atoms:
        if any(mf.implies(k, a) for k in kept):
            continue
        kept = [k for k in kept if not mf.implies(a, k)] + [a]
    return frozenset(kept)


def _cube_implies(c2, c1) -> bool:
    """The conjunction c2 implies the conjunction c1."""
    return all(any(mf.implies(b, a) for b in c2) for a in c1)


def _minimize(cubes):
    reduced = []
    for c in cubes:
        r = _reduce_cube(c)
        if r is not None:
            reduced.append(r)
    reduced = list(dict.fromkeys(reduced))
    reduced.sort(key=lambda c: (len(c), tuple(sorted(str(a) for a in c))))
    kept: list = []
    for c in reduced:                                    # an OR needs only the weakest cubes
        if any(_cube_implies(c, k) for k in kept):
            continue
        kept = [k for k in kept if not _cube_implies(k, c)] + [c]
    return frozenset(kept)


def c_and(A, B):
    if not A or not B:
        return C_FALSE
    return _minimize({a | b for a in A for b in B})


def c_or(A, B):
    return _minimize(A | B)


_PROG: dict = {}


def prog(f: Node, v: frozenset):
    """State describing what must hold from the next step on, if ``f`` must hold now and the letter is ``v``."""
    key = (f, v)
    r = _PROG.get(key)
    if r is None:
        r = _PROG[key] = _prog(f, v)
    return r


def _dec(hi):
    return None if hi is None else hi - 1


def _prog(f: Node, v: frozenset):
    op = f.op
    if op == "true":
        return C_TRUE
    if op == "false":
        return C_FALSE
    if op == "ap":
        return C_TRUE if f.name in v else C_FALSE
    if op == "nap":
        return C_FALSE if f.name in v else C_TRUE
    if op == "and":
        r = C_TRUE
        for c in f.args:
            r = c_and(r, prog(c, v))
        return r
    if op == "or":
        r = C_FALSE
        for c in f.args:
            r = c_or(r, prog(c, v))
        return r
    if op in ("X", "N"):
        return lift(f)                                   # an obligation for the next step: keep it
    if op == "U":                                        # a U[lo,hi] b
        a, b = f.args
        if f.lo > 0:                                     # b is needed at k >= lo >= 1, so a must hold now
            return c_and(prog(a, v), lift(n_X(n_U(a, b, f.lo - 1, _dec(f.hi)))))
        if f.hi == 0:
            return prog(b, v)
        later = c_and(prog(a, v), lift(n_X(n_U(a, b, 0, _dec(f.hi)))))
        return c_or(prog(b, v), later)
    if op == "R":                                        # a R[lo,hi] b
        a, b = f.args
        if f.lo > 0:
            return c_or(prog(a, v), lift(n_N(mf.n_R(a, b, f.lo - 1, _dec(f.hi)))))
        if f.hi == 0:
            return prog(b, v)
        later = c_or(prog(a, v), lift(n_N(mf.n_R(a, b, 0, _dec(f.hi)))))
        return c_and(prog(b, v), later)
    raise FormulaError(f"progression is defined for NNF formulas only, got {op!r}")


def step(state, v: frozenset):
    """Next state of a state on the letter ``v``: every obligation is evaluated at the new step."""
    out = set()
    for cube in state:
        cur = C_TRUE
        for atom in cube:
            cur = c_and(cur, prog(atom.args[0], v))
            if not cur:
                break
        out |= cur
    return _minimize(out)


def accepting(state) -> bool:
    """Is the trace accepted if it ends in this state?  (X f fails, N f holds.)"""
    return any(all(a.op == "N" for a in cube) for cube in state)


def state_to_node(state) -> Node:
    """The state as a formula (for display)."""
    cubes = sorted(state, key=lambda c: (len(c), tuple(sorted(str(a) for a in c))))
    return n_or([n_and(sorted(c, key=str)) for c in cubes])


# ----------------------------------------------------------------------------- alphabet
def letter_name(true_aps, aps, empty="none") -> str:
    names = [a for a in aps if a in true_aps]
    return "+".join(names) if names else empty


SAFE_NAME = re.compile(r"^[A-Za-z0-9_.$@:~]+$")


def make_alphabet(aps, kind="valuations", empty="none", max_letters=4096):
    """[(name, frozenset of true APs)] in a fixed order."""
    aps = list(aps)
    bad = [a for a in aps if not SAFE_NAME.match(a)]
    if bad:
        raise FormulaError(f"proposition names {bad} cannot be used in letter names (allowed characters: letters, "
                           f"digits and _ . $ @ : ~); rename them")
    if kind in ("all", "valuations"):
        if len(aps) > 20 or 2 ** len(aps) > max_letters:
            raise TooBig(f"{len(aps)} propositions give {2 ** min(len(aps), 60)} letters (limit {max_letters}); "
                         f"use --alphabet atomic (n+1 letters), fewer --aps, or raise --max-letters")
        sets = mf.all_subsets(aps)
    elif kind == "one-hot":
        sets = [frozenset([a]) for a in aps]
    elif kind == "at-most-one":
        sets = [frozenset()] + [frozenset([a]) for a in aps]
    else:
        raise FormulaError(f"unknown alphabet kind {kind!r}")
    letters = [(letter_name(s, aps, empty), s) for s in sets]
    names = [n for n, _ in letters]
    if len(set(names)) != len(names) or any(a == empty for a in aps):
        raise FormulaError(f"the name {empty!r} for the empty letter clashes with a proposition; use --empty-letter")
    return letters


# ----------------------------------------------------------------------------- the automaton
@dataclass
class Dfa:
    name: str
    formula: str
    aps: list
    letters: list                       # letter names, in order
    letter_sets: dict                   # name -> frozenset of true propositions
    states: list                        # state ids, the start state first
    start: str
    accepting: set
    delta: dict                         # (state, letter) -> state ; missing = no transition (the trace is rejected)
    info: dict = field(default_factory=dict)       # state -> pending obligation (future) / a history reaching it (past)
    notes: list = field(default_factory=list)
    complete: bool = False
    invariant: str = ""                 # obligation that is part of every state (text), may be empty
    kind: str = "future"                # 'future': the formula holds on the whole trace; 'past': at its last step
    alphabet_kind: str = "valuations"   # 'valuations', 'atomic', 'one-hot', 'at-most-one'
    tick: str = ""                      # the end-of-step letter of an atomic alphabet

    def legend(self, state: str) -> str:
        """One line that says what a state means."""
        t = self.info.get(state, "")
        if self.kind == "past":
            return f"after: {t}"
        return t if t.startswith("inside a step") else f"pending: {t}"

    def run(self, word):
        """State after reading ``word`` (a list of letter names) or None if the automaton gets stuck."""
        s = self.start
        for a in word:
            s = self.delta.get((s, a))
            if s is None:
                return None
        return s

    def accepts(self, word) -> bool:
        s = self.run(word)
        return s is not None and s in self.accepting

    def groups(self, state):
        """[(target, [letters])] for a state, targets in order of first letter."""
        out: dict = {}
        for a in self.letters:
            t = self.delta.get((state, a))
            if t is not None:
                out.setdefault(t, []).append(a)
        return list(out.items())


def _bfs_formulas(start: Node, letters, relevant, max_states):
    """Reachable formula states and their transition rows (one target per letter, in alphabet order)."""
    index = {start: 0}
    order = [start]
    rows = []
    q = 0
    while q < len(order):
        s = order[q]
        q += 1
        by_proj = {}
        row = []
        for _, lset in letters:
            p = lset & relevant          # letters that differ only in irrelevant propositions behave alike
            t = by_proj.get(p)
            if t is None:
                t = by_proj[p] = step(s, p)
            j = index.get(t)
            if j is None:
                j = index[t] = len(order)
                order.append(t)
                if len(order) > max_states:
                    raise TooBig(f"more than {max_states} states while building the automaton (raise --max-states)")
            row.append(j)
        rows.append(row)
    return order, rows


def _moore(delta, acc):
    """Coarsest partition of the states of a complete DFA into language-equivalent classes (Moore)."""
    n = len(delta)
    part = [1 if a else 0 for a in acc]
    count = len(set(part))
    while True:
        sig, new = {}, []
        for s in range(n):
            new.append(sig.setdefault((part[s], tuple(part[t] for t in delta[s])), len(sig)))
        if len(sig) == count:
            return new
        part, count = new, len(sig)


def _co_reachable(delta, acc):
    """States from which an accepting state can be reached."""
    rev = [[] for _ in delta]
    for s, row in enumerate(delta):
        for t in row:
            rev[t].append(s)
    live = {i for i, a in enumerate(acc) if a}
    q = deque(live)
    while q:
        t = q.popleft()
        for s in rev[t]:
            if s not in live:
                live.add(s)
                q.append(s)
    return live


class _Variant:
    """One candidate automaton (a choice for the acceptance of the empty trace)."""

    def __init__(self, rows, acc, minimize, init_acc, complete):
        n = len(rows)
        if minimize:
            # the initial state is a fresh copy of state 0: it is "the empty history", whose acceptance
            # (does the empty trace satisfy the formula?) is a convention, so it may differ from state 0
            delta, a, self.init = rows + [list(rows[0])], acc + [init_acc], n
            part = _moore(delta, a)
        else:
            delta, a, self.init = rows, acc, 0
            part = list(range(n))
        k = max(part) + 1
        self.delta, self.acc = [None] * k, [False] * k
        self.members = [[] for _ in range(k)]                       # raw state indices of every class
        for s, c in enumerate(part):
            if self.delta[c] is None:
                self.delta[c] = [part[t] for t in delta[s]]
                self.acc[c] = a[s]
            self.members[c].append(s)
        self.init = part[self.init]
        self.live = set(range(k)) if complete else _co_reachable(self.delta, self.acc)
        self.unsat = self.init not in _co_reachable(self.delta, self.acc)
        if self.unsat:                                    # nothing can be accepted: a lone start state
            self.live = {self.init} if complete else set()
        self.reach = {self.init}
        q = deque([self.init])
        while q:
            s = q.popleft()
            for t in self.delta[s]:
                if t in self.live and t not in self.reach:
                    self.reach.add(t)
                    q.append(t)


def _inner(atom: Node) -> Node:
    """The condition of an obligation atom (X f / N f -> f); the atom ``LAST`` stays ``LAST`` (the trace ends)."""
    return atom if atom is mf.LAST else atom.args[0]


def _cube_node(atoms) -> Node:
    return n_and([_inner(a) for a in sorted(atoms, key=str)])


def pending_text(state, invariant) -> str:
    """What a state still requires, without the invariant: ``none`` if nothing, else a condition on the next steps."""
    from mtl_printer import to_text
    cubes = [frozenset(c - invariant) for c in state]
    if not cubes:
        return "false"
    if any(not c for c in cubes):
        return "none"
    return to_text(n_or([_cube_node(c) for c in sorted(cubes, key=lambda c: sorted(str(a) for a in c))]))


def witness_words(d: Dfa) -> dict:
    """state -> a shortest word (list of letters) that leads from the start state to it."""
    words = {d.start: []}
    q = deque([d.start])
    while q:
        s = q.popleft()
        for a in d.letters:
            t = d.delta.get((s, a))
            if t is not None and t not in words:
                words[t] = words[s] + [a]
                q.append(t)
    return words


def history_legend(d: Dfa) -> dict:
    return {s: (" ".join(w) if w else "start (empty history)") for s, w in witness_words(d).items()}


def resolve_semantics(raw: Node, semantics: str):
    """('future' | 'past', notes) for a formula and the requested reading (auto / future / past)."""
    direction = mf.time_direction(raw)
    if direction == "mixed":
        raise FormulaError("the formula mixes future-time and past-time operators; this is not supported")
    notes = []
    if semantics == "auto":
        if direction == "past":
            return "past", notes
        if direction == "none":
            notes.append("the formula has no temporal operators: it is read at the FIRST step "
                         "(use --semantics past to read it at the last step of the trace)")
        return "future", notes
    if semantics not in ("future", "past"):
        raise FormulaError(f"unknown semantics {semantics!r}")
    if direction == "past" and semantics == "future":
        raise FormulaError("the formula has past-time operators; use --semantics past (or auto)")
    if direction == "future" and semantics == "past":
        raise FormulaError("the formula has future-time operators; use --semantics future (or auto)")
    return semantics, notes


def _past_rows(raw: Node, letters, relevant, max_states):
    """Raw DFA (rows, acc) of a PAST-time formula over the given letters: the language of traces whose last step
    satisfies it.  A trace w satisfies the formula iff the reversed trace satisfies its mirror image (a future-time
    formula), so:  automaton of the mirror -> reverse it -> determinise (subset construction)."""
    nnf = mf.to_nnf(mf.mirror(raw))
    order, rows = _bfs_formulas(lift(n_X(nnf)), letters, relevant, max_states)
    acc = [accepting(s) for s in order]
    v = _Variant(rows, acc, True, False, True)           # minimal and complete; the empty trace is not accepted
    k = len(v.delta)
    proj_of = [lset & relevant for _, lset in letters]
    first_of = {}
    for li, p in enumerate(proj_of):
        first_of.setdefault(p, li)
    pre = {}                                             # projection -> (target state -> its predecessors)
    for p, li in first_of.items():
        table = [[] for _ in range(k)]
        for q in range(k):
            table[v.delta[q][li]].append(q)
        pre[p] = table
    start = frozenset(q for q in range(k) if v.acc[q])
    idx, subsets, rows_s = {start: 0}, [start], []
    i = 0
    while i < len(subsets):
        X = subsets[i]
        i += 1
        by_proj, row = {}, []
        for p in proj_of:
            t = by_proj.get(p)
            if t is None:
                acc_set = set()
                for q in X:
                    acc_set.update(pre[p][q])
                t = by_proj[p] = frozenset(acc_set)
            j = idx.get(t)
            if j is None:
                j = idx[t] = len(subsets)
                subsets.append(t)
                if len(subsets) > max_states:
                    raise TooBig(f"more than {max_states} states while reversing the automaton (raise --max-states)")
            row.append(j)
        rows_s.append(row)
    return rows_s, [v.init in X for X in subsets]


def _name_states(v, complete):
    """Name the classes of a variant in BFS order: s0, s1, ...; rejecting sinks are called ``dead``."""
    co = _co_reachable(v.delta, v.acc)
    ids, counter, queue, order_ids = {v.init: "s0"}, 1, deque([v.init]), [v.init]
    n_dead = sum(1 for s in v.reach if s not in co) if complete else 0
    while queue:
        s = queue.popleft()
        for t in v.delta[s]:
            if t in v.reach and t not in ids:
                if t in v.live and (not complete or t in co):
                    ids[t] = f"s{counter}"
                    counter += 1
                else:
                    ids[t] = "dead" if n_dead <= 1 else f"dead{len(order_ids)}"
                order_ids.append(t)
                queue.append(t)
    return ids, order_ids


def _best_variant(rows, acc, minimize, empty_trace, complete):
    if not minimize or empty_trace == "reject":
        choices = [False]
    elif empty_trace == "accept":
        choices = [True]
    else:
        choices = [False, True]
    best = None
    for c in choices:
        v = _Variant(rows, acc, minimize, c, complete)
        if best is None or len(v.reach) < len(best.reach):
            best = v
    return best


def _check_names(aps, extra=()):
    bad = [a for a in list(aps) + list(extra) if not SAFE_NAME.match(a)]
    if bad:
        raise FormulaError(f"proposition names {bad} cannot be used in letter names (allowed characters: letters, "
                           f"digits and _ . $ @ : ~); rename them")


def _valuation_dfa(raw: Node, aps, kind, notes, *, name, alphabet, empty_letter, minimize, complete, empty_trace,
                   max_states, max_letters) -> Dfa:
    """The DFA over an alphabet of valuations (letters = sets of true propositions)."""
    from mtl_printer import to_text
    nnf = mf.to_nnf(raw) if kind == "future" else None
    used = mf.atoms(nnf if nnf is not None else raw)
    missing = [a for a in used if a not in aps]
    if missing:
        raise FormulaError(f"propositions {missing} occur in the formula but are not in the alphabet")
    letters = make_alphabet(aps, alphabet, empty_letter, max_letters)
    relevant = frozenset(used)
    if kind == "future":
        order, rows = _bfs_formulas(lift(n_X(nnf)), letters, relevant, max_states)
        acc = [accepting(s) for s in order]
    else:
        order = None
        rows, acc = _past_rows(raw, letters, relevant, max_states)
    v = _best_variant(rows, acc, minimize, empty_trace, complete)
    ids, order_ids = _name_states(v, complete)
    delta = {}
    for s in order_ids:
        for (lname, _), t in zip(letters, v.delta[s]):
            if t in ids and (t in v.live or complete):
                delta[(ids[s], lname)] = ids[t]
    info, inv_text = {}, ""
    if kind == "future":                                  # meaning of a state = invariant + pending obligations
        raw_of = {s: [order[i if i < len(order) else 0] for i in v.members[s]] for s in order_ids}
        cubes_all = [c for states in raw_of.values() for st in states for c in st]
        candidates = {a for c in cubes_all for a in c}
        # an obligation is an invariant if every cube implies it (a cube like {LAST} implies N(inv) without containing it)
        invariant = frozenset(a for a in candidates if all(any(mf.implies(b, a) for b in c) for c in cubes_all))
        for s in order_ids:
            info[ids[s]] = min((pending_text(st, invariant) for st in raw_of[s]), key=lambda t: (len(t), t))
        inv_text = to_text(_cube_node(invariant)) if invariant else ""
    notes = list(notes)
    if v.unsat:
        notes.append("the formula is unsatisfiable on non-empty finite traces: no run is accepting")
    dfa = Dfa(name=name, formula=to_text(raw), aps=list(aps), letters=[x for x, _ in letters],
              letter_sets={x: s for x, s in letters}, states=[ids[s] for s in order_ids], start="s0",
              accepting={ids[s] for s in order_ids if v.acc[s]}, delta=delta, info=info, notes=notes,
              complete=complete, invariant=inv_text, kind=kind, alphabet_kind=alphabet)
    if kind == "past":
        dfa.info = history_legend(dfa)
    return dfa


def _atomic_dfa(raw: Node, aps, kind, notes, *, name, tick, empty_letter, minimize, complete, empty_trace,
                max_states, max_letters) -> Dfa:
    """The DFA over an ATOMIC alphabet: one letter per proposition (an event: "this proposition is true in the current
    step") plus ``tick`` that ends the step.  Within a step the events may come in any order and may repeat; the set of
    events between two ticks is the valuation of that step.  States: the original states (``s0``, ...) between steps
    and ``m1``, ... in the middle of a step (original state + the events seen so far in this step)."""
    from mtl_printer import to_text
    _check_names(aps, [tick])
    if tick in aps:
        raise FormulaError(f"the name {tick!r} of the end-of-step letter clashes with a proposition; use --tick")
    used = set(mf.atoms(raw))
    missing = [a for a in used if a not in aps]
    if missing:
        raise FormulaError(f"propositions {missing} occur in the formula but are not in the alphabet")
    rel = sorted(a for a in aps if a in used)
    M = _valuation_dfa(raw, rel, kind, notes, name=name, alphabet="valuations", empty_letter=empty_letter,
                       minimize=minimize, complete=True, empty_trace=empty_trace, max_states=max_states,
                       max_letters=max_letters)
    lname = {lset: n for n, lset in M.letter_sets.items()}
    events = list(aps) + [tick]
    rel_set = set(rel)
    DEAD = "\0dead"                                       # only if M lost its sink (an unsatisfiable formula)
    start = (M.start, frozenset())
    idx, raw_states, rows = {start: 0}, [start], []
    i = 0
    while i < len(raw_states):
        q, S = raw_states[i]
        i += 1
        row = []
        for e in events:
            if q == DEAD:
                nxt = (DEAD, frozenset())
            elif e == tick:
                t = M.delta.get((q, lname[S]))
                nxt = (t if t is not None else DEAD, frozenset())
            elif e in rel_set:
                nxt = (q, S | {e})
            else:
                nxt = (q, S)
            j = idx.get(nxt)
            if j is None:
                j = idx[nxt] = len(raw_states)
                raw_states.append(nxt)
                if len(raw_states) > max_states:
                    raise TooBig(f"more than {max_states} states in the atomic automaton (raise --max-states)")
            row.append(j)
        rows.append(row)
    acc = [(not S) and q in M.accepting for q, S in raw_states]
    v = _Variant(rows, acc, minimize, acc[0], complete)

    def raw_of(i):
        return raw_states[i if i < len(raw_states) else 0]
    boundary = {}                                          # class -> name of the original state, for between-steps
    for c, mem in enumerate(v.members):
        for i in mem:
            q, S = raw_of(i)
            if not S:
                boundary.setdefault(c, "dead" if q == DEAD else q)
    names, counter, queue, order_ids = {}, 0, deque([v.init]), [v.init]
    names[v.init] = boundary.get(v.init, "m1")
    mid = 0
    if v.init not in boundary:
        mid = 1
    while queue:
        c = queue.popleft()
        for t in v.delta[c]:
            if t in v.reach and t not in names:
                if t in boundary:
                    names[t] = boundary[t]
                else:
                    mid += 1
                    names[t] = f"m{mid}"
                order_ids.append(t)
                queue.append(t)
    delta = {}
    for c in order_ids:
        for e, t in zip(events, v.delta[c]):
            if t in names and (t in v.live or complete):
                delta[(names[c], e)] = names[t]
    info = {}
    for c in order_ids:
        if c in boundary:
            info[names[c]] = M.info.get(boundary[c], "")
        else:
            q, S = min((raw_of(i) for i in v.members[c]), key=lambda x: (len(x[1]), sorted(x[1]), str(x[0])))
            info[names[c]] = f"inside a step that started in {q}; events so far: {', '.join(sorted(S))}"
    dfa = Dfa(name=name, formula=M.formula, aps=list(aps), letters=events, letter_sets={},
              states=[names[c] for c in order_ids], start=names[v.init],
              accepting={names[c] for c in order_ids if v.acc[c]}, delta=delta, info=info, notes=list(M.notes),
              complete=complete, invariant=M.invariant, kind=kind, alphabet_kind="atomic", tick=tick)
    if kind == "past":
        dfa.info = history_legend(dfa)
    return dfa


def build_dfa(raw_formula: Node, aps, *, name="automaton", alphabet="valuations", empty_letter="none", tick="tick",
              minimize=True, complete=False, empty_trace="dont-care", semantics="auto",
              max_states=200000, max_letters=4096) -> Dfa:
    """Build the DFA of a formula over the propositions ``aps``.

    alphabet     'valuations' (a letter = the set of propositions true in one step, ``ask+open``; 2^n letters),
                 'atomic' (a letter per proposition + ``tick`` for the end of a step; n+1 letters),
                 'one-hot' / 'at-most-one' (event style: exactly / at most one proposition per step).
    semantics    'future': the trace satisfies the formula if it holds at the first step (FRET ft*);
                 'past': if it holds at the LAST step of the trace read so far (FRET pt*);
                 'auto' (default): decided by the operators in the formula.
    minimize     merge language-equivalent states.
    complete     keep the rejecting sink (named ``dead``) so that every state has a transition on every letter;
                 by default the sink is dropped: a trace that can no longer satisfy the formula "gets stuck".
    empty_trace  the empty trace carries no information, so its verdict is a convention: ``reject`` (LTLf standard),
                 ``accept``, or ``dont-care`` (default: whichever gives the smaller automaton; ties -> reject).
                 Without minimisation the empty trace is always rejected.
    """
    aps = list(aps)
    kind, notes = resolve_semantics(raw_formula, semantics)
    _check_names(aps)
    if alphabet == "all":
        alphabet = "valuations"
    common = dict(name=name, empty_letter=empty_letter, minimize=minimize, complete=complete,
                  empty_trace=empty_trace, max_states=max_states, max_letters=max_letters)
    if alphabet == "atomic":
        return _atomic_dfa(raw_formula, aps, kind, notes, tick=tick, **common)
    return _valuation_dfa(raw_formula, aps, kind, notes, alphabet=alphabet, **common)
