"""Core algorithms: which state p of the NEW automaton B corresponds to the state q of the OLD automaton A?

Notation (see the formal text)
  W_A(q)        words that lead A from its start state to q ("histories" of q); cycles allowed
  W_A^simple(q) the histories whose run in A visits no state twice ("simple histories")
  B^bot         B completed with a sink state bot: bot is the state of "B is stuck"
  Cand(q)       { delta_B^bot*(b0, w) : w in W_A(q) }              endings of all histories
  Cand^s(q)     the same for the simple histories only

Four criteria (definition x mode); C is the candidate set of the criterion
  strong_every      C = Cand(q)                 all histories
  simple_every      C = Cand^s(q)               simple histories only
  strong_existence  C = Cand(q)   \\ {bot}       all histories, stuck histories are ignored
  simple_existence  C = Cand^s(q) \\ {bot}       simple histories only, stuck histories are ignored
Outcome of a criterion (for a reachable q)
  UNIQUE     C = {p}, p a state of B
  STUCK      bot in C or C is empty   ("every": B gets stuck on some history;
                                       "existence": B gets stuck on ALL histories)
  AMBIGUOUS  otherwise, i.e. C consists of >= 2 states of B
  UNREACHABLE (instead of all of them) if q cannot be reached from the start state of A.

Cascade (the order of decreasing strength of the guarantee):
  C1 strong_every, C2 simple_every, C3 strong_existence, C4 simple_existence.
The first criterion that gives UNIQUE decides; if none does, the outcome of the last one (simple_existence)
is reported.  Facts about the candidate sets: C2 is a subset of C1, C3 = C1 \\ {bot}, C4 = C2 \\ {bot}
(so C4 is a subset of C3).  Hence, with U_i = the states for which criterion i gives UNIQUE:
  U1 is a subset of U2, U3 and U4;  U2 is a subset of U4 (but not of U3);  if C3 = {p} then C4 is {p} or
  empty (simple_existence is then UNIQUE or STUCK, never AMBIGUOUS);  all UNIQUE results coincide.
Only 7 patterns of (U1, U2, U3, U4) are possible: the six regions of the Euler diagram of the formal
text and "none" (see euler_region()).

Policies for a letter without a transition (in A and in B alike)
  strict  : the automaton gets STUCK (the run is undefined; in A such a word is no history at all)
  lenient : the letter is skipped, the state does not change
            (i.e. the transition function is replaced by its total extension with self-loops).

How it is computed   n = |Q_A|, m = |Q_B|, k = |alphabet|
  strong  (Algorithm 1): breadth-first search in the product A x B^bot, at most n(m+1) pairs.
          Cand(q) = { y : (q, y) reachable }.  O(n*m*k) time.  Polynomial.
  simple  (Algorithm 2): depth-first enumeration of all simple runs of A, carrying the state of B^bot.
          Exponential in the worst case (the problem is coNP-complete); a limit on the number of
          search nodes of ONE enumeration (Mapper(max_simple_nodes=...), default
          DEFAULT_MAX_SIMPLE_NODES = 2,000,000, 0 = no limit) turns a runaway search into a clear error.
Witness words are shortest histories (and, among equally short ones, the lexicographically smallest).
"""
from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import dataclass, field
from typing import Optional

STRONG, SIMPLE = "strong", "simple"
EVERY, EXISTENCE = "every", "existence"
STRICT, LENIENT = "strict", "lenient"
DEFINITION_NAMES = (STRONG, SIMPLE)
MODE_NAMES = (EVERY, EXISTENCE)
POLICY_NAMES = (STRICT, LENIENT)

# the cascade: from the strongest guarantee to the weakest one (C1, C2, C3, C4 of the formal text)
CASCADE_ORDER = ((STRONG, EVERY), (SIMPLE, EVERY), (STRONG, EXISTENCE), (SIMPLE, EXISTENCE))

UNIQUE, AMBIGUOUS, STUCK, UNREACHABLE = "UNIQUE", "AMBIGUOUS", "STUCK", "UNREACHABLE"
VERDICTS = (UNIQUE, AMBIGUOUS, STUCK, UNREACHABLE)

BOT = None                      # the state "B is stuck" (delta_B* undefined) = the sink of B^bot
# DEFAULT_MAX_SIMPLE_NODES = 2_000_000    # default limit: search nodes of one enumeration of simple histories
DEFAULT_MAX_SIMPLE_NODES = 5_000_000    # default limit: search nodes of one enumeration of simple histories
MAX_SIMPLE_NODES = DEFAULT_MAX_SIMPLE_NODES     # (old name)
KEEP_HISTORIES = 1000           # simple histories kept in a Result for the report (all of them are counted)


def criterion_name(definition: str, mode: str) -> str:
    """('strong', 'every') -> 'strong_every'."""
    return f"{definition}_{mode}"


CRITERIA = tuple(criterion_name(d, m) for d, m in CASCADE_ORDER)     # in cascade order


def split_criterion(name: str) -> tuple:
    """'strong_every' -> ('strong', 'every'); ValueError for anything else."""
    d, _, m = name.partition("_")
    if d not in DEFINITION_NAMES or m not in MODE_NAMES:
        raise ValueError(f"unknown criterion '{name}' (expected one of {', '.join(CRITERIA)})")
    return d, m


class TooManyHistories(RuntimeError):
    """The enumeration of simple histories exceeded the limit of search nodes (max_simple_nodes)."""


# ----------------------------------------------------------------- data classes
@dataclass
class Trace:
    """Run of an automaton on a word.  steps = [(src, letter, dst, skipped)]."""
    start: str
    steps: list
    stuck: Optional[tuple] = None        # (letter_index, state, letter) if the run is undefined

    @property
    def end(self):
        if self.stuck is not None:
            return None
        return self.steps[-1][2] if self.steps else self.start


@dataclass
class Witness:
    word: tuple
    a_trace: Trace
    b_trace: Optional[Trace]
    b_state: Optional[str]               # None => B is stuck on this word


@dataclass
class Live:
    """Parts of the automata lying on some history of q (None = everything)."""
    a_states: Optional[set] = None
    a_edges: Optional[set] = None        # (src, letter, dst)
    b_states: Optional[set] = None
    b_edges: Optional[set] = None


@dataclass
class Result:
    definition: str
    mode: str
    policy: str
    q: str
    verdict: str
    p: Optional[str] = None
    candidates: list = field(default_factory=list)       # states of B (without bot), shortest witness first
    witnesses: list = field(default_factory=list)        # Witness objects shown for this verdict
    ignored_stuck: list = field(default_factory=list)    # existence: stuck histories that were ignored
    endings: dict = field(default_factory=dict)          # B state / BOT -> shortest history (this criterion)
    all_endings: Optional[dict] = None                   # simple: the same for ALL histories (strong)
    reach_words: dict = field(default_factory=dict)      # state of A -> shortest word (reachable states)
    live: Live = field(default_factory=Live)
    n_pairs: Optional[int] = None                        # strong: reachable pairs of the product
    pairs_with_q: list = field(default_factory=list)     # strong: reachable pairs (q, y)
    histories: list = field(default_factory=list)        # simple: [(word, b_end)]
    n_histories: Optional[int] = None                    # simple

    @property
    def criterion(self) -> str:
        return criterion_name(self.definition, self.mode)

    def signature(self) -> str:
        """Compact comparable form, e.g. 'UNIQUE odd' or 'AMBIGUOUS e s2'."""
        if self.verdict == UNIQUE:
            return f"UNIQUE {self.p}"
        if self.verdict == AMBIGUOUS:
            return "AMBIGUOUS " + " ".join(sorted(self.candidates))
        return self.verdict


@dataclass
class Cascade:
    """Outcome of the cascade for one state and one policy."""
    policy: str
    q: str
    verdict: str
    p: Optional[str] = None
    candidates: list = field(default_factory=list)
    decided_by: Optional[str] = None                     # criterion name, None if nobody gave UNIQUE
    steps: list = field(default_factory=list)            # the Results that were examined, in order
    region: Optional[int] = None                         # region of the Euler diagram, see euler_region()

    def signature(self) -> str:
        if self.verdict == UNIQUE:
            return f"UNIQUE {self.p}"
        if self.verdict == AMBIGUOUS:
            return "AMBIGUOUS " + " ".join(sorted(self.candidates))
        return self.verdict


# ------------------------------------------------------------------ primitives
def run_word(M, word, policy) -> Trace:
    """Run automaton M on word under the given policy."""
    q, steps = M.start, []
    for i, c in enumerate(word):
        t = M.delta.get((q, c))
        if t is None:
            if policy == LENIENT:
                steps.append((q, c, q, True))
                continue
            return Trace(M.start, steps, (i, q, c))
        steps.append((q, c, t, False))
        q = t
    return Trace(M.start, steps, None)


def _a_next(A, a, c, policy):
    """(next state, skipped) or None when A is stuck (strict): the word is not a history."""
    t = A.delta.get((a, c))
    if t is not None:
        return t, False
    return (a, True) if policy == LENIENT else None


def _b_next(B, b, c, policy):
    """(next state | BOT, skipped)."""
    if b is BOT:
        return BOT, False
    t = B.delta.get((b, c))
    if t is not None:
        return t, False
    return (b, True) if policy == LENIENT else (BOT, False)


def reachable_words(A) -> dict:
    """Shortest (then lexicographically smallest) word to every reachable state of A."""
    words = {A.start: ()}
    dq = deque([A.start])
    while dq:
        a = dq.popleft()
        for c in A.sigma:
            t = A.delta.get((a, c))
            if t is not None and t not in words:
                words[t] = words[a] + (c,)
                dq.append(t)
    return words


def is_simple_run(trace: Trace) -> bool:
    """True if the run visits no state twice (the initial and the final state included)."""
    seq = [trace.start] + [s[2] for s in trace.steps]
    return len(set(seq)) == len(seq)


# ---------------------------------------------------------------- strong: product
class Product:
    """Reachable part of the product automaton A x B^bot (Algorithm 1)."""

    def __init__(self, A, B, policy):
        start = (A.start, B.start)
        self.parent = {start: None}
        self.edges = []                                  # (u, letter, v, a_skipped, b_skipped)
        dq = deque([start])
        while dq:
            u = dq.popleft()
            a, b = u
            for c in A.sigma:
                na = _a_next(A, a, c, policy)
                if na is None:
                    continue
                a2, a_skip = na
                b2, b_skip = _b_next(B, b, c, policy)
                v = (a2, b2)
                self.edges.append((u, c, v, a_skip, b_skip))
                if v not in self.parent:
                    self.parent[v] = (u, c)
                    dq.append(v)
        self.rev = defaultdict(list)
        for u, _c, v, _, _ in self.edges:
            self.rev[v].append(u)
        self.by_a = defaultdict(list)                    # state of A -> reachable pairs with that state
        for n in self.parent:
            self.by_a[n[0]].append(n)

    def word_of(self, node) -> tuple:
        w = []
        while self.parent[node] is not None:
            node, c = self.parent[node]
            w.append(c)
        return tuple(reversed(w))

    def endings(self, q) -> dict:
        """B state / BOT -> shortest history, over all histories of q."""
        return {n[1]: self.word_of(n) for n in self.by_a.get(q, [])}


# ------------------------------------------------------------------------- Mapper
@dataclass
class _Analysis:
    """Everything the two modes (every / existence) of one definition have in common."""
    definition: str
    policy: str
    q: str
    endings: dict
    live: Live
    n_pairs: Optional[int] = None
    pairs_with_q: list = field(default_factory=list)
    histories: list = field(default_factory=list)
    n_histories: Optional[int] = None


class Mapper:
    """Analyses of one pair (A, B); the expensive parts are computed once and cached."""

    def __init__(self, A, B, max_simple_nodes: Optional[int] = DEFAULT_MAX_SIMPLE_NODES):
        """max_simple_nodes: limit of the search nodes of ONE enumeration of simple histories (one state and
        one policy, or the whole all-states enumeration); 0 or None = no limit."""
        self.A, self.B = A, B
        if max_simple_nodes is not None and max_simple_nodes < 0:
            raise ValueError("max_simple_nodes must be >= 0 (0 = no limit)")
        self.max_simple_nodes = max_simple_nodes or None
        self.b_order = {s: i for i, s in enumerate(B.states)}
        self._reach = None
        self._products = {}
        self._simple_all = {}
        self._analyses = {}

    # --------------------------------------------------------------- shared pieces
    @property
    def reach_words(self) -> dict:
        if self._reach is None:
            self._reach = reachable_words(self.A)
        return self._reach

    def product(self, policy) -> Product:
        if policy not in self._products:
            self._products[policy] = Product(self.A, self.B, policy)
        return self._products[policy]

    def _can_reach(self, target) -> set:
        """States of A from which `target` can be reached (backward search)."""
        rev = defaultdict(list)
        for (s, _c), t in self.A.delta.items():
            rev[t].append(s)
        can, stack = {target}, [target]
        while stack:
            v = stack.pop()
            for u in rev[v]:
                if u not in can:
                    can.add(u)
                    stack.append(u)
        return can

    # ---------------------------------------------------------------- strong
    def _strong(self, q, policy, need_live) -> _Analysis:
        prod = self.product(policy)
        targets = prod.by_a.get(q, [])
        endings = {n[1]: prod.word_of(n) for n in targets}
        pairs = sorted(targets, key=lambda n: (len(prod.word_of(n)), self.b_order.get(n[1], -1)))
        live = Live()
        if need_live:
            co, stack = set(targets), list(targets)           # pairs from which a pair (q, *) is reachable
            while stack:
                v = stack.pop()
                for u in prod.rev[v]:
                    if u not in co:
                        co.add(u)
                        stack.append(u)
            live = Live(set(), set(), set(), set())
            for u, c, v, a_skip, b_skip in prod.edges:
                if v not in co:
                    continue
                live.a_states.update((u[0], v[0]))
                if not a_skip:
                    live.a_edges.add((u[0], c, v[0]))
                if u[1] is not BOT:
                    live.b_states.add(u[1])
                if v[1] is not BOT:
                    live.b_states.add(v[1])
                    if u[1] is not BOT and not b_skip:
                        live.b_edges.add((u[1], c, v[1]))
            if self.A.start == q:                              # the empty word
                live.a_states.add(q)
                live.b_states.add(self.B.start)
        return _Analysis(STRONG, policy, q, endings, live, n_pairs=len(prod.parent), pairs_with_q=pairs)

    # ---------------------------------------------------------------- simple
    def _simple_dfs(self, policy, target=None):
        """Algorithm 2: depth-first enumeration of all simple runs of A (iterative).

        target=None: records Cand^s(x) for EVERY state x -> returns {x: {y: shortest word}}.
        target=q   : only the runs that end in q (a simple run stops at its first visit of q, and
                     states that cannot reach q are not entered)
                     -> endings, live parts, the first KEEP_HISTORIES histories, the number of histories."""
        A, B = self.A, self.B
        sigma = A.sigma
        can = self._can_reach(target) if target is not None else None
        ends = defaultdict(dict)
        histories, n_histories = [], 0
        live = Live(set(), set(), set(), set())
        word, path = [], []                    # path: (a, letter, a2, b, b2, b_skipped)
        marked = 0                             # path[:marked] is already in `live`
        visited = {A.start}
        nodes, limit = 1, self.max_simple_nodes
        if target is None or A.start == target:
            ends[A.start][B.start] = ()
            if target is not None:
                histories.append(((), B.start))
                n_histories = 1
                live.a_states.add(target)
                live.b_states.add(B.start)
        stack = [[A.start, B.start, 0]]
        while stack:
            frame = stack[-1]
            a, b, i = frame
            if i >= len(sigma) or (target is not None and a == target):
                stack.pop()
                visited.discard(a)
                if path:
                    path.pop()
                    word.pop()
                    if marked > len(path):
                        marked = len(path)
                continue
            frame[2] = i + 1
            c = sigma[i]
            a2 = A.delta.get((a, c))
            # in the lenient policy a skipped letter is a self-loop, i.e. a repeated state: never simple
            if a2 is None or a2 in visited or (can is not None and a2 not in can):
                continue
            b2, b_skip = _b_next(B, b, c, policy)
            nodes += 1
            if limit is not None and nodes > limit:
                raise TooManyHistories(
                    f"the enumeration of simple histories exceeded the limit of {limit:,} search nodes "
                    "(deciding the simple criteria is coNP-complete, the search is exponential in the worst "
                    "case); raise the limit with --max-simple-nodes (0 = no limit), use --definition strong "
                    "or a smaller automaton")
            word.append(c)
            path.append((a, c, a2, b, b2, b_skip))
            visited.add(a2)
            stack.append([a2, b2, 0])
            if target is None or a2 == target:
                d = ends[a2]
                old = d.get(b2, None)
                if old is None or len(word) < len(old):
                    d[b2] = tuple(word)
                if target is not None:
                    n_histories += 1
                    if len(histories) < KEEP_HISTORIES:
                        histories.append((tuple(word), b2))
                    for (pa, pc, pa2, pb, pb2, pskip) in path[marked:]:      # only the part not yet marked
                        live.a_states.add(pa)
                        live.a_states.add(pa2)
                        live.a_edges.add((pa, pc, pa2))
                        if pb is not BOT:
                            live.b_states.add(pb)
                            if pb2 is not BOT:
                                live.b_states.add(pb2)
                                if not pskip:
                                    live.b_edges.add((pb, pc, pb2))
                    marked = len(path)
                    live.b_states.add(B.start)
        if target is None:
            return ends
        return dict(ends.get(target, {})), live, histories, n_histories

    def simple_endings_all(self, policy) -> dict:
        """Cand^s(x) with shortest words for every state x of A (one enumeration, cached)."""
        if policy not in self._simple_all:
            self._simple_all[policy] = self._simple_dfs(policy, None)
        return self._simple_all[policy]

    def _simple(self, q, policy, need_live) -> _Analysis:
        if need_live:
            endings, live, histories, count = self._simple_dfs(policy, q)
            return _Analysis(SIMPLE, policy, q, endings, live, histories=histories, n_histories=count)
        endings = dict(self.simple_endings_all(policy).get(q, {}))
        return _Analysis(SIMPLE, policy, q, endings, Live())

    # ---------------------------------------------------------------- results
    def analysis(self, q, definition, policy, need_live=True) -> _Analysis:
        key = (q, definition, policy)
        an = self._analyses.get(key)
        if an is None or (need_live and an.live.a_states is None):
            an = (self._strong if definition == STRONG else self._simple)(q, policy, need_live)
            self._analyses[key] = an
        return an

    def analyze(self, q, definition=SIMPLE, mode=EVERY, policy=STRICT, need_live=True) -> Result:
        """Result of one criterion (definition, mode) under one policy for the state q of A."""
        if definition not in DEFINITION_NAMES or mode not in MODE_NAMES or policy not in POLICY_NAMES:
            raise ValueError("definition must be strong|simple, mode must be every|existence, "
                             "policy must be strict|lenient")
        A, B = self.A, self.B
        if q not in A.states:
            raise ValueError(f"state '{q}' does not exist in the old automaton "
                             f"(states: {', '.join(A.states)})")
        words = self.reach_words
        res = Result(definition, mode, policy, q, UNREACHABLE, reach_words=words)
        if q not in words:                                     # W_A(q) is empty: the cascade is not started
            reach = set(words)
            res.live = Live(a_states=reach,
                            a_edges={(s, c, t) for (s, c), t in A.delta.items() if s in reach})
            return res

        an = self.analysis(q, definition, policy, need_live)
        res.endings, res.live = an.endings, an.live
        res.n_pairs, res.pairs_with_q = an.n_pairs, an.pairs_with_q
        res.histories, res.n_histories = an.histories, an.n_histories
        if definition == SIMPLE:                               # what the simple definition leaves out
            res.all_endings = self.product(policy).endings(q)
        assert an.endings, "q is reachable, so it has a simple history and a history"

        def witness(b_end):
            w = an.endings[b_end]
            return Witness(w, run_word(A, w, policy), run_word(B, w, policy), b_end)

        states = sorted((k for k in an.endings if k is not BOT),
                        key=lambda k: (len(an.endings[k]), self.b_order[k]))
        stuck = [witness(BOT)] if BOT in an.endings else []
        res.candidates = list(states)
        if mode == EXISTENCE:                  # C = Cand \ {bot}: stuck histories lead nowhere
            if not states:
                res.verdict, res.witnesses = STUCK, stuck
                return res
            res.witnesses, res.ignored_stuck = [witness(k) for k in states], stuck
        else:                                  # C = Cand: a history that makes B stuck breaks it
            res.witnesses = stuck + [witness(k) for k in states]
            if stuck:
                res.verdict = STUCK
                return res
        if len(states) >= 2:
            res.verdict = AMBIGUOUS
        else:
            res.verdict, res.p = UNIQUE, states[0]
        return res

    def analyze_many(self, q, definitions=DEFINITION_NAMES, modes=MODE_NAMES, policies=POLICY_NAMES,
                     need_live=True) -> dict:
        """{(definition, mode, policy): Result} for all requested combinations."""
        return {(d, m, p): self.analyze(q, d, m, p, need_live)
                for p in policies for d in definitions for m in modes}


def analyze(A, B, q, definition=SIMPLE, mode=EVERY, policy=STRICT) -> Result:
    """One-off convenience wrapper around Mapper.analyze."""
    return Mapper(A, B).analyze(q, definition, mode, policy)


# ---------------------------------------------------------------------- cascade
# Regions of the Euler diagram of the formal text: the pattern of the criteria that give UNIQUE
# (indices = positions in the cascade: 1 strong_every, 2 simple_every, 3 strong_existence, 4 simple_existence).
EULER_REGIONS = {
    frozenset((1, 2, 3, 4)): 1,
    frozenset((2, 3, 4)): 2,
    frozenset((2, 4)): 3,
    frozenset((3, 4)): 4,
    frozenset((4,)): 5,
    frozenset((3,)): 6,
    frozenset(): 0,
}
EULER_REGION_TEXT = {
    1: "all four criteria give UNIQUE",
    2: "all criteria but strong_every give UNIQUE: B gets stuck only on histories with cycles",
    3: "simple_every and simple_existence give UNIQUE, strong_existence is AMBIGUOUS",
    4: "strong_existence and simple_existence give UNIQUE, simple_every does not: B gets stuck on some "
       "simple history, and all histories that B can read lead to the same state",
    5: "only simple_existence gives UNIQUE: B gets stuck on some simple histories, and histories with "
       "cycles lead B to other states",
    6: "only strong_existence gives UNIQUE: B cannot read any simple history of the state, so the "
       "answer rests on histories with cycles only",
    0: "no criterion gives UNIQUE (outside all circles of the Euler diagram)",
}


def euler_region(results: dict) -> Optional[int]:
    """Region (1..6, or 0 = outside) of the Euler diagram of the formal text for ONE state and ONE policy.

    ``results`` maps (definition, mode) -> Result and must contain all four criteria.  None for an
    unreachable state, and None for a pattern that the formal text proves impossible (a bug)."""
    if any(dm not in results for dm in CASCADE_ORDER):
        raise ValueError("the Euler region needs all four criteria")
    if results[CASCADE_ORDER[0]].verdict == UNREACHABLE:
        return None
    pattern = frozenset(i for i, dm in enumerate(CASCADE_ORDER, 1) if results[dm].verdict == UNIQUE)
    return EULER_REGIONS.get(pattern)


def run_cascade(results: dict, policy: str = None) -> Cascade:
    """The cascade strong_every -> simple_every -> strong_existence -> simple_existence.

    ``results`` maps (definition, mode) -> Result for ONE state and ONE policy and must contain
    all four criteria.  The first criterion with the outcome UNIQUE decides; if there is none, the
    outcome of the last criterion (simple_existence) is reported.  An unreachable state gets
    UNREACHABLE at once (the cascade is not started)."""
    missing = [criterion_name(*dm) for dm in CASCADE_ORDER if dm not in results]
    if missing:
        raise ValueError(f"the cascade needs all four criteria, missing: {', '.join(missing)}")
    first = results[CASCADE_ORDER[0]]
    policy = policy or first.policy
    if first.verdict == UNREACHABLE:
        return Cascade(policy, first.q, UNREACHABLE)
    region = euler_region(results)
    steps = []
    for dm in CASCADE_ORDER:
        r = results[dm]
        steps.append(r)
        if r.verdict == UNIQUE:
            return Cascade(policy, r.q, UNIQUE, r.p, [r.p], r.criterion, steps, region)
    last = steps[-1]
    return Cascade(policy, last.q, last.verdict, None, list(last.candidates), None, steps, region)


# ------------------------------------------------- relations between the criteria
def _states_of(r: Result) -> set:
    return set(r.candidates)


def check_relations(results: dict) -> list:
    """Facts from the formal text that must hold for the results of ONE state and ONE policy.

    ``results``: {(definition, mode): Result} (any subset of the four criteria).  Returns the list of
    violated facts (empty = consistent); a non-empty list means a bug.  With C1..C4 the candidate sets of
    strong_every, simple_every, strong_existence, simple_existence and U_i the states for which criterion i
    gives UNIQUE:
      * C2 is a subset of C1;  C3 = C1 \\ {bot};  C4 = C2 \\ {bot}  (hence C4 is a subset of C3);
      * U1 is a subset of U2, U3, U4  (strong_every UNIQUE p => every other criterion gives UNIQUE p);
      * U2 is a subset of U4  (simple_every UNIQUE p => simple_existence UNIQUE p);
      * C3 = {p}  =>  C4 is {p} or empty: simple_existence is UNIQUE p or STUCK, never AMBIGUOUS;
      * simple_every AMBIGUOUS  =>  simple_existence AMBIGUOUS with the same states and strong_existence
        AMBIGUOUS; simple_existence AMBIGUOUS  =>  strong_existence AMBIGUOUS;
      * all UNIQUE results coincide: two criteria never give different states;
      * the pattern of UNIQUE criteria is one of the six regions of the Euler diagram, or empty."""
    bad = []
    rs = {r.criterion: r for r in results.values()}
    c1, c2 = rs.get("strong_every"), rs.get("simple_every")
    c3, c4 = rs.get("strong_existence"), rs.get("simple_existence")
    if any(r.verdict == UNREACHABLE for r in rs.values()):
        if any(r.verdict != UNREACHABLE for r in rs.values()):
            bad.append("some criteria say UNREACHABLE and others do not")
        return bad
    ends = lambda r: set(r.endings)                                                      # noqa: E731
    no_bot = lambda r: {y for y in r.endings if y is not BOT}                            # noqa: E731
    if c1 and c2 and not ends(c2) <= ends(c1):
        bad.append("C2 is not a subset of C1: simple histories lead B to endings that no history leads to")
    if c1 and c3 and (no_bot(c1) != _states_of(c3) or ends(c1) != ends(c3)):
        bad.append("C3 differs from C1 without the sink")
    if c2 and c4 and (no_bot(c2) != _states_of(c4) or ends(c2) != ends(c4)):
        bad.append("C4 differs from C2 without the sink")
    if c3 and c4 and not _states_of(c4) <= _states_of(c3):
        bad.append("C4 is not a subset of C3")

    uniq = {r.criterion: r.p for r in rs.values() if r.verdict == UNIQUE}
    if len(set(uniq.values())) > 1:
        bad.append("two criteria give different unique states: "
                   + ", ".join(f"{c} -> {p}" for c, p in uniq.items()))
    if c1 and c1.verdict == UNIQUE:
        for r in rs.values():
            if r.verdict != UNIQUE or r.p != c1.p:
                bad.append(f"strong_every says UNIQUE {c1.p}, but {r.criterion} says {r.signature()}")
    if c2 and c4 and c2.verdict == UNIQUE and (c4.verdict != UNIQUE or c4.p != c2.p):
        bad.append(f"simple_every says UNIQUE {c2.p}, but simple_existence says {c4.signature()}")
    if c3 and c4 and c3.verdict == UNIQUE and c4.verdict not in (UNIQUE, STUCK):
        bad.append(f"strong_existence says UNIQUE {c3.p}, but simple_existence says {c4.signature()}")
    if c2 and c2.verdict == AMBIGUOUS:
        if c4 and (c4.verdict != AMBIGUOUS or _states_of(c4) != _states_of(c2)):
            bad.append(f"simple_every says {c2.signature()}, but simple_existence says {c4.signature()}")
        if c3 and c3.verdict != AMBIGUOUS:
            bad.append(f"simple_every is AMBIGUOUS, but strong_existence says {c3.signature()}")
    if c3 and c4 and c4.verdict == AMBIGUOUS and c3.verdict != AMBIGUOUS:
        bad.append(f"simple_existence is AMBIGUOUS, but strong_existence says {c3.signature()}")
    if all(dm in results for dm in CASCADE_ORDER) and euler_region(results) is None:
        bad.append("the pattern of UNIQUE criteria is not one of the regions of the Euler diagram")
    return bad
