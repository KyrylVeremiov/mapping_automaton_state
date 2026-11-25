#!/usr/bin/env python3
"""Tests of state_mapper.   Run:  python tests/run_tests.py   (python tests/run_tests.py -v for details)

The core is checked against an independent brute force: all words up to a sufficient length are
enumerated, the run of A and of B is simulated letter by letter, and the endings of the (simple)
histories are collected without any of the algorithms of mapping.py.
"""
import contextlib
import io
import itertools
import json
import os
import random
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import casefile                                                    # noqa: E402
import environment                                                 # noqa: E402
import formats                                                     # noqa: E402
import map_state                                                   # noqa: E402
import mapping                                                     # noqa: E402
import run_examples                                                # noqa: E402
import visualize                                                   # noqa: E402
from automaton import (Automaton, AutomatonError, load_pair, parse_automaton)    # noqa: E402
from mapping import (AMBIGUOUS, BOT, CASCADE_ORDER, EVERY, EXISTENCE, LENIENT, SIMPLE, STRICT, STRONG,    # noqa: E402
                     STUCK, UNIQUE, UNREACHABLE, Mapper, check_relations, euler_region, run_cascade)

HAVE_DOT = environment.find_dot() is not None


def quiet(fn, *a, **k):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        return fn(*a, **k), buf.getvalue()


def write(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


# ------------------------------------------------------------------ brute force oracle
def make_automaton(states, sigma, start, delta):
    a = Automaton("test")
    a.states, a.start, a.sigma, a.delta = list(states), start, list(sigma), dict(delta)
    return a


def random_automaton(rng, prefix, n, sigma, density):
    states = [f"{prefix}{i}" for i in range(n)]
    delta = {(s, c): rng.choice(states) for s in states for c in sigma if rng.random() < density}
    return make_automaton(states, sigma, states[0], delta)


def brute_all(A, B, policy, max_len):
    """{q: (endings of all histories, endings of the simple histories, parts on simple histories)}.

    The endings are {B end or None: shortlex-first word}; the parts are sets (A states, A edges, B states,
    B edges) of the union of all simple histories.  All words up to max_len are generated level by level (so in
    shortlex order) and the runs of A and B are simulated letter by letter; nothing of mapping.py is used."""
    per_q = {}
    level = [((), (A.start,), (B.start,))]
    for L in range(max_len + 1):
        nxt = []
        for w, run, brun in level:
            strong, simple, parts = per_q.setdefault(run[-1], ({}, {}, (set(), set(), set(), set())))
            b = brun[-1]
            strong.setdefault(b, w)
            if len(set(run)) == len(run):
                simple.setdefault(b, w)
                a_states, a_edges, b_states, b_edges = parts
                a_states.update(run)
                b_states.update(x for x in brun if x is not None)
                for i, c in enumerate(w):
                    a_edges.add((run[i], c, run[i + 1]))
                    if brun[i] is not None and brun[i + 1] is not None and B.delta.get((brun[i], c)) == brun[i + 1]:
                        b_edges.add((brun[i], c, brun[i + 1]))
            if L == max_len:
                continue
            for c in A.sigma:
                t = A.delta.get((run[-1], c))
                if t is None:
                    if policy != LENIENT:
                        continue
                    t = run[-1]
                if b is None:
                    b2 = None
                else:
                    tb = B.delta.get((b, c))
                    b2 = tb if tb is not None else (b if policy == LENIENT else None)
                nxt.append((w + (c,), run + (t,), brun + (b2,)))
        level = nxt
    return per_q


def decide(ends, mode):
    """The decision rule of the formal text, written independently of mapping.py."""
    states = sorted(y for y in ends if y is not None)
    if mode == EVERY and None in ends:
        return STUCK, None
    if not states:
        return STUCK, None
    return (UNIQUE, states) if len(states) == 1 else (AMBIGUOUS, states)


class TestAgainstBruteForce(unittest.TestCase):
    def test_random_automata(self):
        rng = random.Random(20241117)
        checked, regions_seen = 0, set()
        for it in range(120):
            na, nb = rng.randint(2, 4), rng.randint(1, 3)
            sigma = ["a", "b"]
            A = random_automaton(rng, "p", na, sigma, rng.choice([0.5, 0.75, 1.0]))
            B = random_automaton(rng, "r", nb, sigma, rng.choice([0.4, 0.7, 1.0]))
            bound = na * (nb + 1) - 1                     # enough to see every reachable pair of the product
            mapper = Mapper(A, B)
            for policy in (STRICT, LENIENT):
                brute = brute_all(A, B, policy, bound)
                for q in A.states:
                    strong, simple, parts = brute.get(q, ({}, {}, None))
                    if not strong:
                        r = mapper.analyze(q, STRONG, EVERY, policy)
                        self.assertEqual(r.verdict, UNREACHABLE, (it, q))
                        continue
                    per = {}
                    for d, ends in ((STRONG, strong), (SIMPLE, simple)):
                        for m in (EVERY, EXISTENCE):
                            r = mapper.analyze(q, d, m, policy)
                            per[(d, m)] = r
                            exp_v, exp_states = decide(ends, m)
                            self.assertEqual(r.verdict, exp_v, (it, q, policy, d, m))
                            self.assertEqual(sorted(r.candidates), sorted(y for y in ends if y is not None))
                            if exp_v == UNIQUE:
                                self.assertEqual(r.p, exp_states[0])
                            self.assertEqual(set(r.endings), set(ends), (it, q, policy, d, m))
                            for y, w in ends.items():     # shortest, lexicographically smallest witness
                                self.assertEqual(r.endings[y], w, (it, q, policy, d, m, y))
                            for wit in r.witnesses + r.ignored_stuck:     # a witness really is a history
                                self.assertEqual(wit.a_trace.end, q)
                                self.assertEqual(wit.b_trace.end, wit.b_state)
                            # the same analysis without the picture data must agree
                            fast = Mapper(A, B).analyze(q, d, m, policy, need_live=False)
                            self.assertEqual(fast.signature(), r.signature())
                            self.assertEqual(fast.endings, r.endings)
                            if d == SIMPLE:                       # exactly the union of all simple histories
                                self.assertEqual((r.live.a_states, r.live.a_edges, r.live.b_states, r.live.b_edges),
                                                 parts, (it, q, policy))
                            # every witness lies on the "live" part used for the pictures
                            for wit in r.witnesses:
                                for s, c, t, skip in wit.a_trace.steps:
                                    if not skip:
                                        self.assertIn((s, c, t), r.live.a_edges)
                                for s, c, t, skip in wit.b_trace.steps:
                                    if not skip:
                                        self.assertIn((s, c, t), r.live.b_edges)
                    self.assertEqual(check_relations(per), [], (it, q, policy))
                    region = euler_region(per)
                    self.assertIn(region, range(7), (it, q, policy))        # one of the six regions, or outside
                    regions_seen.add(region)
                    casc = run_cascade(per, policy)
                    order = [per[dm] for dm in CASCADE_ORDER]
                    first = next((r for r in order if r.verdict == UNIQUE), None)
                    if first:
                        self.assertEqual((casc.verdict, casc.p, casc.decided_by), (UNIQUE, first.p, first.criterion))
                    else:
                        self.assertEqual((casc.verdict, casc.decided_by), (order[-1].verdict, None))
                    checked += 1
        self.assertGreater(checked, 500)
        self.assertTrue({0, 1, 2, 3}.issubset(regions_seen), regions_seen)

    def test_all_states_enumeration_equals_per_state_search(self):
        rng = random.Random(7)
        for _ in range(60):
            sigma = ["a", "b", "c"]
            A, B = random_automaton(rng, "p", 5, sigma, 0.6), random_automaton(rng, "r", 4, sigma, 0.7)
            for policy in (STRICT, LENIENT):
                m1, m2 = Mapper(A, B), Mapper(A, B)
                for q in A.states:
                    for d in (STRONG, SIMPLE):
                        a = m1.analyze(q, d, EVERY, policy, need_live=False)
                        b = m2.analyze(q, d, EVERY, policy, need_live=True)
                        self.assertEqual(a.endings, b.endings)
                        self.assertEqual(a.signature(), b.signature())


class TestCascadeOrder(unittest.TestCase):
    def test_order_of_the_formal_text(self):
        self.assertEqual(CASCADE_ORDER, ((STRONG, EVERY), (SIMPLE, EVERY), (STRONG, EXISTENCE), (SIMPLE, EXISTENCE)))
        self.assertEqual(mapping.CRITERIA, ("strong_every", "simple_every", "strong_existence", "simple_existence"))
        self.assertEqual(casefile.EXPECT_KEYS[:4], ("strong_every/strict", "simple_every/strict",
                                                    "strong_existence/strict", "simple_existence/strict"))

    def test_relations_detect_violations(self):
        """check_relations is not vacuous: fabricated results that contradict the formal text are reported."""
        A, B = load_pair(ROOT / "examples/02_tricky_ambiguous/tricky_old.json",
                         ROOT / "examples/02_tricky_ambiguous/tricky_new.json")
        m = Mapper(A, B)
        per = {dm: m.analyze("S2", dm[0], dm[1], STRICT) for dm in CASCADE_ORDER}
        self.assertEqual(check_relations(per), [])
        import copy
        fake = copy.deepcopy(per)
        fake[(SIMPLE, EXISTENCE)].verdict, fake[(SIMPLE, EXISTENCE)].p = UNIQUE, "e"          # another unique state
        self.assertTrue(check_relations(fake))
        fake = copy.deepcopy(per)
        fake[(STRONG, EXISTENCE)].verdict, fake[(STRONG, EXISTENCE)].p = UNIQUE, "s2"       # C3 = {p} but C4 ...
        fake[(SIMPLE, EXISTENCE)].verdict = AMBIGUOUS                                        # ... is ambiguous
        self.assertTrue(any("simple_existence" in p for p in check_relations(fake)))
        fake = copy.deepcopy(per)
        fake[(STRONG, EVERY)].verdict, fake[(STRONG, EVERY)].p = UNIQUE, "s2"               # U1 not inside U3
        self.assertTrue(check_relations(fake))
        fake = copy.deepcopy(per)
        fake[(SIMPLE, EVERY)].verdict, fake[(SIMPLE, EVERY)].candidates = AMBIGUOUS, ["s2", "e"]
        self.assertTrue(check_relations(fake))                                               # C2 ambiguous, C4 unique

    def test_every_region_of_the_euler_diagram_has_an_example(self):
        """'Each of the six regions is non-empty': the examples of the project realise all of them."""
        wanted = {"02_tricky_ambiguous": (STRICT, 3), "15_existence_ignores_stuck": (STRICT, 4),
                  "cascade/16_strong_existence_decides": (STRICT, 6), "cascade/20_region1_all_unique": (STRICT, 1),
                  "cascade/21_region2_stuck_only_on_cycles": (STRICT, 2),
                  "cascade/22_region5_only_simple_existence": (STRICT, 5), "11_merge_split": (STRICT, 0)}
        examples = {e.rel.as_posix(): e for e in casefile.discover_examples(ROOT / "examples")[0]}
        for name, (policy, region) in wanted.items():
            ex = examples[name]
            A, B = load_pair(ex.old, ex.new)
            m = Mapper(A, B)
            q = casefile.load_case(ex.case).state
            per = {dm: m.analyze(q, dm[0], dm[1], policy) for dm in CASCADE_ORDER}
            self.assertEqual(euler_region(per), region, name)
            self.assertEqual(run_cascade(per, policy).region, region, name)
            self.assertEqual(check_relations(per), [], name)

    def test_unreachable_has_no_region(self):
        A, B = load_pair(ROOT / "examples/05_unreachable/unreachable_old.jff", ROOT / "examples/05_unreachable/unreachable_new.jff")
        per = {dm: Mapper(A, B).analyze("x", dm[0], dm[1], STRICT) for dm in CASCADE_ORDER}
        self.assertIsNone(euler_region(per))
        self.assertEqual(run_cascade(per, STRICT).verdict, UNREACHABLE)
        self.assertEqual(check_relations(per), [])


class TestKnownCases(unittest.TestCase):
    def pair(self, old, new):
        return load_pair(write(self.tmp / "o.aut", old), write(self.tmp / "n.aut", new))

    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)

    def tearDown(self):
        self._td.cleanup()

    def results(self, A, B, q):
        m = Mapper(A, B)
        return {(d, mo, p): m.analyze(q, d, mo, p) for p in (STRICT, LENIENT)
                for d, mo in CASCADE_ORDER}

    def test_tricky(self):          # example 02: cycle in A makes the strong criteria ambiguous
        A, B = load_pair(ROOT / "examples/02_tricky_ambiguous/tricky_old.json",
                         ROOT / "examples/02_tricky_ambiguous/tricky_new.json")
        res = self.results(A, B, "S2")
        sig = {k: r.signature() for k, r in res.items()}
        self.assertEqual(sig[(STRONG, EVERY, STRICT)], "AMBIGUOUS e s2")
        self.assertEqual(sig[(SIMPLE, EVERY, STRICT)], "UNIQUE s2")
        self.assertEqual(sig[(SIMPLE, EXISTENCE, STRICT)], "UNIQUE s2")
        self.assertEqual(sig[(STRONG, EXISTENCE, STRICT)], "AMBIGUOUS e s2")
        self.assertEqual(res[(STRONG, EVERY, STRICT)].endings["s2"], ("a", "a"))
        self.assertEqual(res[(STRONG, EVERY, STRICT)].endings["e"], ("a", "a", "a", "b", "a", "a"))

    def test_table_of_the_formal_text(self):
        """The example of the formal text (monitors forbidding 4 / 3 consecutive a's): the table of the paper
        and the sentence 'in the cascade, S3 and E are decided by the first criterion and S0, S1, S2 by the second'."""
        A, B = load_pair(ROOT / "examples/02_tricky_ambiguous/tricky_old.json",
                         ROOT / "examples/02_tricky_ambiguous/tricky_new.json")
        m = Mapper(A, B)
        cand = {"S0": {"s0", "e"}, "S1": {"s1", "e"}, "S2": {"s2", "e"}, "S3": {"e"}, "E": {"e"}}
        simple = {"S0": {"s0"}, "S1": {"s1"}, "S2": {"s2"}, "S3": {"e"}, "E": {"e"}}
        for policy in (STRICT, LENIENT):
            for q in A.states:
                self.assertEqual(set(m.analyze(q, STRONG, EXISTENCE, policy).candidates), cand[q], q)
                self.assertEqual(set(m.analyze(q, SIMPLE, EXISTENCE, policy).candidates), simple[q], q)
                per = {dm: m.analyze(q, dm[0], dm[1], policy) for dm in CASCADE_ORDER}
                for dm in CASCADE_ORDER:                        # bottom is unreachable: existence = every
                    self.assertEqual(per[dm].signature(), per[(dm[0], EVERY)].signature())
                c = run_cascade(per, policy)
                self.assertEqual(c.decided_by, "strong_every" if q in ("S3", "E") else "simple_every")
                self.assertEqual(c.p, {"S0": "s0", "S1": "s1", "S2": "s2", "S3": "e", "E": "e"}[q])

    def test_strong_existence_decides(self):
        A, B = load_pair(ROOT / "examples/cascade/16_strong_existence_decides/chain_old.aut",
                         ROOT / "examples/cascade/16_strong_existence_decides/chain_new.json")
        m = Mapper(A, B)
        per = {(d, mo): m.analyze("s1", d, mo, STRICT) for d, mo in CASCADE_ORDER}
        # strong_every, simple_every, strong_existence, simple_existence
        self.assertEqual([per[dm].verdict for dm in CASCADE_ORDER], [STUCK, STUCK, UNIQUE, STUCK])
        c = run_cascade(per, STRICT)
        self.assertEqual((c.verdict, c.p, c.decided_by), (UNIQUE, "t3", "strong_existence"))

    def test_policies(self):
        A, B = self.pair("start: s0\ns0 -a-> s1\ns1 -c-> s1\n", "start: t0\nt0 -a-> t1\nt1 -b-> t2\n")
        strict = Mapper(A, B).analyze("s1", STRONG, EVERY, STRICT)
        self.assertEqual(strict.verdict, STUCK)                    # c: B has no transition in t1
        self.assertEqual(strict.witnesses[0].b_trace.stuck, (1, "t1", "c"))
        # lenient: A skips 'b' too, so 'a b' is a history of s1 and takes B to t2; B skips 'c' (and 'b' in t0)
        lenient = Mapper(A, B).analyze("s1", STRONG, EVERY, LENIENT)
        self.assertEqual((lenient.verdict, sorted(lenient.candidates)), (AMBIGUOUS, ["t1", "t2"]))
        self.assertEqual(lenient.endings["t2"], ("a", "b"))
        simple = Mapper(A, B).analyze("s1", SIMPLE, EVERY, LENIENT)           # skipped letters repeat a state: not simple
        self.assertEqual((simple.verdict, simple.p), (UNIQUE, "t1"))

    def test_unreachable_and_start(self):
        A, B = self.pair("start: s0\nstates: x\ns0 -a-> s0\nx -a-> x\n", "start: t0\nt0 -a-> t0\n")
        self.assertEqual(Mapper(A, B).analyze("x", SIMPLE, EVERY, STRICT).verdict, UNREACHABLE)
        r = Mapper(A, B).analyze("s0", SIMPLE, EVERY, STRICT)           # the empty word is a (simple) history
        self.assertEqual((r.verdict, r.p, r.witnesses[0].word), (UNIQUE, "t0", ()))
        with self.assertRaises(ValueError):
            Mapper(A, B).analyze("nope", SIMPLE, EVERY, STRICT)

    def test_node_limit_parameter(self):
        n = 6
        old = "start: s0\n" + "".join(f"s{i} -a,b-> s{i + 1}\n" for i in range(n))
        A, B = self.pair(old, "start: t0\nt0 -*-> t0\n")
        q = f"s{n}"
        self.assertEqual(Mapper(A, B).max_simple_nodes, mapping.DEFAULT_MAX_SIMPLE_NODES)       # 2,000,000 by default
        self.assertEqual(mapping.DEFAULT_MAX_SIMPLE_NODES, 2_000_000)
        with self.assertRaises(mapping.TooManyHistories) as ctx:
            Mapper(A, B, max_simple_nodes=10).analyze(q, SIMPLE, EVERY, STRICT)
        self.assertIn("--max-simple-nodes", str(ctx.exception))
        self.assertIn("10", str(ctx.exception))
        # the limit is on the nodes of one enumeration: exactly 2^(n+1)-1 nodes are needed here
        need = 2 ** (n + 1) - 1
        self.assertEqual(Mapper(A, B, max_simple_nodes=need).analyze(q, SIMPLE, EVERY, STRICT).n_histories, 2 ** n)
        with self.assertRaises(mapping.TooManyHistories):
            Mapper(A, B, max_simple_nodes=need - 1).analyze(q, SIMPLE, EVERY, STRICT)
        self.assertEqual(Mapper(A, B, max_simple_nodes=0).analyze(q, SIMPLE, EVERY, STRICT).n_histories, 2 ** n)
        self.assertEqual(Mapper(A, B, max_simple_nodes=None).analyze(q, SIMPLE, EVERY, STRICT).n_histories, 2 ** n)
        with self.assertRaises(ValueError):
            Mapper(A, B, max_simple_nodes=-5)
        # the strong criteria never use it
        self.assertEqual(Mapper(A, B, max_simple_nodes=1).analyze(q, STRONG, EVERY, STRICT).verdict, UNIQUE)

    def test_simple_budget(self):
        n = 9
        old = "start: s0\n" + "".join(f"s{i} -a,b-> s{i + 1}\n" for i in range(n))
        A, B = self.pair(old, "start: t0\nt0 -*-> t0\n")
        with self.assertRaises(mapping.TooManyHistories):
            Mapper(A, B, max_simple_nodes=100).analyze(f"s{n}", SIMPLE, EVERY, STRICT)
        r = Mapper(A, B).analyze(f"s{n}", SIMPLE, EVERY, STRICT)
        self.assertEqual(r.n_histories, 2 ** n)


class TestLabelsAndCompile(unittest.TestCase):
    def compile(self, text, sigma):
        a = parse_automaton(text, "t")
        a.compile(sigma)
        return a

    def test_label_kinds_and_priority(self):
        a = self.compile("start: s\ns -a-> x\ns -!a,b-> y\ns -*-> z\n", ["a", "b", "c", "d"])
        self.assertEqual([a.delta[("s", c)] for c in "abcd"], ["x", "z", "y", "y"])    # explicit > ! > *
        a = self.compile("start: s\ns -a,b-> x\n", ["a", "b", "c"])
        self.assertNotIn(("s", "c"), a.delta)

    def test_conflicts_are_errors(self):
        for text in ("start: s\ns -a-> x\ns -a-> y\n",                  # same letter, two targets
                     "start: s\ns -*-> x\ns -*-> y\n",
                     "start: s\ns -!a-> x\ns -!b-> y\n"):                # both cover 'c'
            with self.assertRaises(AutomatonError):
                self.compile(text, ["a", "b", "c"])
        self.compile("start: s\ns -a-> x\ns -a-> x\n", ["a"])            # the same transition twice is fine
        # '!a' and '!b' do not overlap inside the alphabet {a, b}: no conflict there
        self.compile("start: s\ns -!a-> x\ns -!b-> y\n", ["a", "b"])
        # a letter that has an explicit transition is not a conflict
        self.compile("start: s\ns -c-> z\ns -!a-> x\ns -!b-> y\n", ["a", "b", "c"])

    def test_bad_lines(self):
        for text in ("s -a-> t\n", "start: s\nthis is not a line\n", "start: s\ns -!-> t\n", "start: s\ns --> t\n",
                     "start: s\ns -a b-> t\n", "start: s\ns -*,a-> t\n"):
            with self.assertRaises(AutomatonError, msg=text):
                parse_automaton(text, "t")

    def test_common_alphabet(self):
        td = tempfile.TemporaryDirectory()
        t = Path(td.name)
        write(t / "o.aut", "alphabet: z\nstart: s\ns -a-> s\n")
        write(t / "n.aut", "start: u\nu -!q-> u\n")
        A, B = load_pair(t / "o.aut", t / "n.aut")
        self.assertEqual(A.sigma, ["a", "q", "z"])                       # declared + encountered, one alphabet
        self.assertEqual(B.sigma, A.sigma)
        self.assertEqual(sorted(c for (s, c) in B.delta), ["a", "z"])
        write(t / "e.aut", "start: s\ns -*-> s\n")
        with self.assertRaises(AutomatonError):
            load_pair(t / "e.aut", t / "e.aut")                           # no letter at all
        td.cleanup()


# ------------------------------------------------------------------------------ formats
class TestFormats(unittest.TestCase):
    TRANS = {("s0", "a"): "s1", ("s1", "a,b"): "s1", ("s0", "!a"): "s2", ("s2", "*"): "s2"}

    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)

    def tearDown(self):
        self._td.cleanup()

    def signature(self, path, fmt="auto"):
        a = formats.load_automaton(path, fmt)
        a.compile(["a", "b", "c"])
        return a.start, sorted(a.delta.items())

    def expected(self):
        a = parse_automaton("start: s0\ns0 -a-> s1\ns1 -a,b-> s1\ns0 -!a-> s2\ns2 -*-> s2\n", "x")
        a.compile(["a", "b", "c"])
        return a.start, sorted(a.delta.items())

    def test_every_format(self):
        T = self.tmp
        files = {
            "x.aut": "start: s0\ns0 -a-> s1\ns1 -a,b-> s1\ns0 -!a-> s2\ns2 -*-> s2\n",
            "x.json": json.dumps({"start": "s0", "transitions": [["s0", "a", "s1"], ["s1", ["a", "b"], "s1"],
                                                               ["s0", "!a", "s2"], ["s2", "*", "s2"]]}),
            "d.json": json.dumps({"initial_state": "s0", "input_symbols": ["a", "b", "c"], "transitions": {
                "s0": {"a": "s1", "!a": "s2"}, "s1": {"a,b": "s1"}, "s2": {"*": "s2"}}}),
            "o.json": json.dumps({"initial": "s0", "transitions": [
                {"from": "s0", "symbol": "a", "to": "s1"}, {"from": "s1", "symbol": "a,b", "to": "s1"},
                {"from": "s0", "symbol": "!a", "to": "s2"}, {"from": "s2", "symbol": "*", "to": "s2"}]}),
            "x.dot": 'digraph G {\n rankdir=LR;\n node [shape=circle];\n __start [shape=point];\n __start -> s0;\n'
                     ' s0 -> s1 [label="a"];\n s1 -> s1 [label="a, b"];\n s0 -> s2 [label="!a"];\n s2 -> s2 [label="*"];\n}\n',
            "y.gv": 'digraph { "" [shape=none]; "" -> "s0"; "s0" -> "s1" [label=a]; "s1" -> "s1" [label="a\\nb"]; '
                    '"s0" -> "s2" [label="!a"]; "s2" -> "s2" [label="*"]; }',
            "x.jff": '<?xml version="1.0"?><structure><type>fa</type><automaton>'
                     '<state id="0" name="s0"><initial/></state><state id="1" name="s1"><final/></state>'
                     '<state id="2" name="s2"/>'
                     '<transition><from>0</from><to>1</to><read>a</read></transition>'
                     '<transition><from>1</from><to>1</to><read>a,b</read></transition>'
                     '<transition><from>0</from><to>2</to><read>!a</read></transition>'
                     '<transition><from>2</from><to>2</to><read>*</read></transition></automaton></structure>',
            "x.xml": '<automaton><states><state id="s0" initial="true"/><state id="s1"/><state id="s2"/></states>'
                     '<transitions><transition from="s0" to="s1" label="a"/><transition from="s1" to="s1" label="a,b"/>'
                     '<transition from="s0" to="s2" label="!a"/><transition from="s2" to="s2" label="*"/>'
                     '</transitions></automaton>',
            "x.att": "0 1 a\n1 1 a,b\n0 2 !a\n2 2 *\n1\n",
            "x.fsm": "0 1 a 1.5\n1 1 a,b 0\n0 2 !a\n2 2 *\n",
            "x.fst": "0 1 a a\n1 1 a,b a,b\n0 2 !a !a\n2 2 * *\n2 0.5\n",
        }
        names = {"0": "s0", "1": "s1", "2": "s2"}
        want = self.expected()
        for name, text in files.items():
            p = write(T / name, text)
            start, delta = self.signature(p)
            if name.endswith((".att", ".fsm", ".fst")):
                start, delta = names[start], [((names[s], c), names[t]) for (s, c), t in delta]
                delta.sort()
            self.assertEqual((start, delta), want, name)
            fmt = {"d.json": "json", "o.json": "json", "y.gv": "gv"}.get(name, name.rsplit(".", 1)[1])
            self.assertEqual(formats.load_automaton(p, fmt).start, formats.load_automaton(p).start)   # --format works

    def test_detection_without_extension(self):
        T = self.tmp
        cases = {"j": '{"start": "a", "transitions": [["a","x","a"]]}', "d": "digraph{ s [shape=point]; s -> a; a -> a [label=x] }",
                 "x": '<automaton><state id="a" initial="true"/><transition from="a" to="a" label="x"/></automaton>',
                 "n": "start: a\na -x-> a\n", "t": "0 0 x\n"}
        for name, text in cases.items():
            a = formats.load_automaton(write(T / name, text))
            self.assertEqual(len(a.raw), 1, name)

    def test_errors(self):
        T = self.tmp
        bad = {"no_start.json": '{"transitions": [["a","x","b"]]}',
               "bad.json": "{not json", "eps.dot": "digraph{ s [shape=point]; s->a; a->a [label=eps] }",
               "nolabel.dot": "digraph{ s [shape=point]; s->a; a->b }", "two_starts.dot":
               "digraph{ s [shape=point]; t [shape=point]; s->a; t->b; a->b [label=x] }",
               "eps.att": "0 1 <eps>\n", "eps.jff": '<structure><type>fa</type><automaton><state id="0"><initial/></state>'
               '<transition><from>0</from><to>0</to><read/></transition></automaton></structure>',
               "tm.jff": "<structure><type>turing</type><automaton/></structure>", "empty.att": "\n"}
        for name, text in bad.items():
            with self.assertRaises(AutomatonError, msg=name):
                formats.load_automaton(write(T / name, text))
        with self.assertRaises(AutomatonError):
            formats.load_automaton(T / "missing.json")
        with self.assertRaises(AutomatonError):
            formats.load_automaton(write(T / "x.aut", "start: s\n"), "nonsense")

    def test_accepting_states_are_ignored(self):
        T = self.tmp
        A = formats.load_automaton(write(T / "a.aut", "start: s\naccept: t\ns -a-> t\n"))
        B = formats.load_automaton(write(T / "b.aut", "start: u\nu -a-> v\n"))
        self.assertEqual(A.declared_accepting, ["t"])
        A.compile(["a"]), B.compile(["a"])
        r = Mapper(A, B).analyze("s", STRONG, EVERY, STRICT)           # s is not accepting, but it is mapped
        self.assertEqual((r.verdict, r.p), (UNIQUE, "u"))

    def test_state_order_follows_the_file(self):
        a = formats.load_automaton(write(self.tmp / "x.att", "0 1 a\n1 2 b\n2\n"))
        self.assertEqual(a.states, ["0", "1", "2"])


# ------------------------------------------------------------------------------ case files
class TestCaseFiles(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)

    def tearDown(self):
        self._td.cleanup()

    def load(self, text):
        return casefile.load_case(write(self.tmp / "case.json", text))

    def test_valid(self):
        c = self.load(json.dumps({"current_state_in_old_automaton": 3, "title": "t", "expect": {
            "strong_every/strict": {"verdict": "ambiguous", "possible_states": ["e", "s2"]},
            "cascade/lenient": {"verdict": "UNIQUE", "possible_states": ["x"], "decided_by": "simple_every"}}}))
        self.assertEqual((c.state, c.title), ("3", "t"))
        self.assertEqual(c.expect["strong_every/strict"].verdict, "AMBIGUOUS")
        self.assertTrue(c.expect["cascade/lenient"].has_decided_by)
        self.assertEqual(self.load('{"current_state_in_old_automaton": "S2"}').expect, {})

    def test_invalid(self):
        bad = ["", "  \n", "{}", "[]", "{bad", '{"title": "x"}', '{"current_state_in_old_automaton": ""}',
               '{"current_state_in_old_automaton": true}', '{"current_state_in_old_automaton": null}',
               '{"current_state_in_old_automaton": "s", "expect": []}',
               '{"current_state_in_old_automaton": "s", "expect": {"strong/strict": {"verdict": "UNIQUE"}}}',
               '{"current_state_in_old_automaton": "s", "expect": {"strong_every/strict": {"verdict": "MAYBE"}}}',
               '{"current_state_in_old_automaton": "s", "expect": {"strong_every/strict": {}}}',
               '{"current_state_in_old_automaton": "s", "expect": {"strong_every/strict": {"verdict": "UNIQUE", "possible_states": ["a","b"]}}}',
               '{"current_state_in_old_automaton": "s", "expect": {"strong_every/strict": {"verdict": "AMBIGUOUS", "possible_states": ["a"]}}}',
               '{"current_state_in_old_automaton": "s", "expect": {"strong_every/strict": {"verdict": "UNIQUE", "decided_by": "x"}}}',
               '{"current_state_in_old_automaton": "s", "expect": {"cascade/strict": {"verdict": "UNIQUE", "decided_by": "nope"}}}',
               '{"current_state_in_old_automaton": "s", "expect": {"strong_every/strict": "UNIQUE a"}}']
        for text in bad:
            with self.assertRaises(casefile.CaseError, msg=text):
                self.load(text)
        with self.assertRaises(casefile.CaseError):
            casefile.load_case(self.tmp / "nothing.json")

    def test_unknown_top_level_key_is_a_warning(self):
        c = self.load('{"current_state_in_old_automaton": "s", "color": 1}')
        self.assertEqual(len(c.warnings), 1)

    def test_check_expectations(self):
        A, B = load_pair(ROOT / "examples/02_tricky_ambiguous/tricky_old.json",
                         ROOT / "examples/02_tricky_ambiguous/tricky_new.json")
        m = Mapper(A, B)
        results = {(d, mo, p): m.analyze("S2", d, mo, p) for p in (STRICT, LENIENT) for d, mo in CASCADE_ORDER}
        cascades = {p: run_cascade({(d, mo): r for (d, mo, pp), r in results.items() if pp == p}, p)
                    for p in (STRICT, LENIENT)}
        c = self.load(json.dumps({"current_state_in_old_automaton": "S2", "expect": {
            "strong_every/strict": {"verdict": "AMBIGUOUS", "possible_states": ["e", "s2"]},
            "simple_every/strict": {"verdict": "UNIQUE", "possible_states": ["s2"]},
            "strong_existence/lenient": {"verdict": "AMBIGUOUS"},
            "cascade/strict": {"verdict": "UNIQUE", "possible_states": ["s2"], "decided_by": "simple_every"}}}))
        checks = casefile.check_expectations(c, results, cascades)
        self.assertEqual(len(checks), 4)
        self.assertTrue(all(ch.ok for ch in checks))
        c = self.load(json.dumps({"current_state_in_old_automaton": "S2", "expect": {
            "strong_every/strict": {"verdict": "AMBIGUOUS", "possible_states": ["e", "zz"]},
            "simple_every/strict": {"verdict": "AMBIGUOUS"},
            "cascade/strict": {"verdict": "UNIQUE", "decided_by": "strong_every"}}}))
        self.assertEqual([ch.ok for ch in casefile.check_expectations(c, results, cascades)], [False, False, False])
        # only the combinations that were run are checked
        only = {k: v for k, v in results.items() if k[2] == STRICT}
        self.assertEqual(len(casefile.check_expectations(
            self.load(json.dumps({"current_state_in_old_automaton": "S2", "expect": {
                "strong_every/lenient": {"verdict": "UNIQUE"}}})), only, {})), 0)


class TestExampleFolders(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.root = Path(self._td.name) / "examples"

    def tearDown(self):
        self._td.cleanup()

    def make(self, rel, files=("x_old.aut", "x_new.aut", "case.json")):
        for f in files:
            write(self.root / rel / f, "start: s\ns -a-> s\n" if f.endswith(".aut") else '{"current_state_in_old_automaton": "s"}')

    def test_nested_discovery(self):
        self.make("01_a")
        self.make("group/02_b")
        self.make("group/deeper/more/03_c", ("p_old.json", "q_new.json", "case.json"))
        ex, errors = casefile.discover_examples(self.root)
        self.assertEqual(errors, [])
        self.assertEqual([e.rel.as_posix() for e in ex], ["01_a", "group/02_b", "group/deeper/more/03_c"])
        self.assertEqual((ex[2].old.name, ex[2].new.name), ("p_old.json", "q_new.json"))

    def test_problems_are_errors(self):
        self.make("no_case", ("x_old.aut", "x_new.aut"))
        self.make("no_old", ("x_new.aut", "case.json"))
        self.make("two_new", ("x_old.aut", "x_new.aut", "y_new.aut", "case.json"))
        (self.root / "empty_leaf").mkdir()
        self.make("fine")
        ex, errors = casefile.discover_examples(self.root)
        self.assertEqual([e.rel.name for e in ex], ["fine"])
        text = "\n".join(errors)
        for name in ("no_case", "no_old", "two_new", "empty_leaf"):
            self.assertIn(name, text)
        with self.assertRaises(casefile.CaseError):
            casefile.discover_examples(self.root / "missing")

    def test_select(self):
        for r in ("01_a", "group/02_b", "group/03_c"):
            self.make(r)
        ex, _ = casefile.discover_examples(self.root)
        names = lambda f: [e.rel.as_posix() for e in casefile.select_examples(ex, f)]       # noqa: E731
        self.assertEqual(names([]), ["01_a", "group/02_b", "group/03_c"])
        self.assertEqual(names(["02"]), ["group/02_b"])
        self.assertEqual(names(["group"]), ["group/02_b", "group/03_c"])
        self.assertEqual(names(["01_a", "group/03_c"]), ["01_a", "group/03_c"])
        with self.assertRaises(casefile.CaseError):
            casefile.select_examples(ex, ["zzz"])


# ------------------------------------------------------------------------ environment
class TestEnvironment(unittest.TestCase):
    def test_requirements_parsing_and_versions(self):
        reqs = environment.parse_requirements("# c\nPillow>=9.0.0  # x\n\n-r other.txt\nfoo == 1.2\nbar\n")
        self.assertEqual([(r.name, r.op, r.version) for r in reqs], [("Pillow", ">=", "9.0.0"), ("foo", "==", "1.2"), ("bar", "", "")])
        cmp = environment._cmp
        self.assertEqual(cmp((9, 0), (9, 0, 0)), 0)
        self.assertEqual(cmp((10, 1), (9, 5)), 1)
        self.assertEqual(cmp((9, 2), (9, 10)), -1)
        self.assertFalse(environment.satisfied(environment.Requirement("no-such-package-xyz", "", "", "no-such-package-xyz")))

    def test_ensure_requirements(self):
        td = tempfile.TemporaryDirectory()
        t = Path(td.name)
        req = write(t / "requirements.txt", "somepkg>=1.0\n")
        msgs, calls = [], []
        # already satisfied: no installation
        self.assertTrue(environment.ensure_requirements(req, out=msgs.append, check=lambda r: True,
                                                        runner=lambda c: calls.append(c) or True, vendor=t / "v"))
        self.assertEqual(calls, [])
        # missing and the normal installation works
        state = {"ok": False}
        def runner(cmd):
            calls.append(cmd)
            state["ok"] = True
            return True
        self.assertTrue(environment.ensure_requirements(req, out=msgs.append, check=lambda r: state["ok"], runner=runner, vendor=t / "v"))
        self.assertEqual(len(calls), 1)
        self.assertIn("somepkg>=1.0", calls[0])
        # the normal installation fails, --target into the vendor folder works
        calls.clear(); state["ok"] = False
        def runner2(cmd):
            calls.append(cmd)
            if "--target" in cmd:
                state["ok"] = True
                return True
            return False
        self.assertTrue(environment.ensure_requirements(req, out=msgs.append, check=lambda r: state["ok"], runner=runner2, vendor=t / "v"))
        self.assertEqual(len(calls), 2)
        self.assertIn(str(t / "v"), calls[1])
        # everything fails: no exception, only a warning, result False
        msgs.clear()
        self.assertFalse(environment.ensure_requirements(req, out=msgs.append, check=lambda r: False,
                                                         runner=lambda c: False, vendor=t / "v"))
        self.assertTrue(any("could not install" in m for m in msgs))
        # automatic installation switched off
        calls.clear(); msgs.clear()
        self.assertFalse(environment.ensure_requirements(req, skip=True, out=msgs.append, check=lambda r: False,
                                                         runner=lambda c: calls.append(c) or True, vendor=t / "v"))
        self.assertEqual(calls, [])
        td.cleanup()

    def test_find_dot(self):
        td = tempfile.TemporaryDirectory()
        t = Path(td.name)
        pf = t / "Program Files"
        for sub in ("Graphviz 2.38", "Graphviz", "Graphviz 12.2.1"):
            write(pf / sub / "bin" / "dot.exe", "")
        env = {"ProgramFiles": str(pf)}
        found = environment.find_dot(env, "win32", which=lambda n: None)
        self.assertEqual(Path(found).parent.parent.name, "Graphviz")              # the unversioned folder first
        # PATH wins over the standard folders; GRAPHVIZ_DOT wins over everything
        self.assertEqual(environment.find_dot(env, "win32", which=lambda n: "C:/x/dot.exe"), "C:/x/dot.exe")
        mine = write(t / "mine" / "dot.exe", "")
        self.assertEqual(environment.find_dot({**env, "GRAPHVIZ_DOT": str(mine)}, "win32", which=lambda n: "C:/x/dot.exe"), str(mine))
        self.assertEqual(environment.find_dot_with_source(env, "win32", which=lambda n: None)[1], "standard install folder")
        # versioned folders only: the newest one
        for sub in ("Graphviz", ):
            os.remove(pf / sub / "bin" / "dot.exe")
        found = environment.find_dot(env, "win32", which=lambda n: None)
        self.assertEqual(Path(found).parent.parent.name, "Graphviz 12.2.1")
        self.assertIn("winget", environment.install_hint("win32"))
        self.assertIn("brew", environment.install_hint("darwin"))
        td.cleanup()

    @unittest.skipUnless(HAVE_DOT, "Graphviz is not installed")
    def test_report(self):
        lines = []
        environment.environment_report(lines.append)
        text = "\n".join(lines)
        for key in ("Python", "Graphviz", "package"):
            self.assertIn(key, text)


# ------------------------------------------------------------------------ pictures & CLI
class TestPicturesAndCli(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)
        self.ex = ROOT / "examples" / "02_tricky_ambiguous"

    def tearDown(self):
        self._td.cleanup()

    def cli(self, *args):
        (code, text) = quiet(map_state.main, list(args) + ["--no-install"])
        return code, text

    def test_grid_layout(self):
        xs, ys, w, h = visualize.grid_layout([100, 100, 100, 100], [50, 60], 30, 40, 20, margin=10, gap=5,
                                             groups=[2, 2], group_gap=25)
        self.assertEqual(xs, [10 + 30 + 5, 10 + 30 + 5 + 105, 10 + 30 + 5 + 210 + 20, 10 + 30 + 5 + 315 + 20])
        self.assertEqual(ys[0], 10 + 40 + 5 + 20 + 5)
        self.assertEqual(w, xs[-1] + 100 + 10)
        self.assertEqual(h, ys[-1] + 60 + 10)
        with self.assertRaises(ValueError):
            visualize.grid_layout([1, 2], [1], 0, 0, 0, groups=[3])

    def test_grid_mode_order(self):
        self.assertEqual(visualize.GRID_MODE_ORDER, (EVERY, EXISTENCE))

    def test_modes_caption(self):
        from mapping import CRITERIA
        U = [(c, p) for c in CRITERIA for p in (STRICT, LENIENT)]
        self.assertEqual(visualize._modes_caption(U, U), "all modes")
        self.assertEqual(visualize._modes_caption([(c, p) for c in CRITERIA[:2] for p in (STRICT, LENIENT)], U),
                         "strong_every + simple_every, both policies")
        self.assertEqual(visualize._modes_caption([("strong_every", STRICT)], U), "strict: strong_every")
        self.assertEqual(visualize._modes_caption([(c, STRICT) for c in CRITERIA], U), "strict: all criteria")

    def test_parse_visualize(self):
        pv = map_state.parse_visualize
        self.assertEqual(pv("all"), map_state.PICTURE_KINDS)
        self.assertEqual(pv("none"), ())
        self.assertEqual(pv("grid,separate"), ("separate", "grid"))
        with self.assertRaises(Exception):
            pv("pictures")

    def test_combos(self):
        self.assertEqual(len(map_state.combos()), 8)
        self.assertEqual(map_state.combos("strong", "every", "strict"), [("strong", "every", "strict")])
        self.assertEqual(map_state.combos("simple", "all", "lenient"),
                         [("simple", "every", "lenient"), ("simple", "existence", "lenient")])
        self.assertEqual([c[:2] for c in map_state.combos("all", "all", "strict")], list(CASCADE_ORDER))

    def test_cli_text(self):
        code, text = self.cli(str(self.ex / "tricky_old.json"), str(self.ex / "tricky_new.json"), "S2",
                              "--visualize", "none")
        self.assertEqual(code, 0)
        for s in ("[strong_every/strict]", "[simple_existence/lenient]", "[cascade/strict]", "decided by simple_every",
                  "Summary for state 'S2'", '"a a a b a a"'):
            self.assertIn(s, text)
        code, text = self.cli(str(self.ex / "tricky_old.json"), str(self.ex / "tricky_new.json"), "S2",
                              "--visualize", "none", "--definition", "strong", "--mode", "every", "--policy", "strict")
        self.assertIn("[strong_every/strict]", text)
        self.assertNotIn("simple_every", text)
        self.assertNotIn("cascade", text)                  # the cascade needs all four criteria
        code, text = self.cli(str(self.ex / "tricky_old.json"), str(self.ex / "tricky_new.json"), "Nope", "--visualize", "none")
        self.assertEqual(code, 2)

    def test_cli_case_file_and_expectations(self):
        old, new = self.ex / "tricky_old.json", self.ex / "tricky_new.json"
        case = write(self.tmp / "case.json", json.dumps({"current_state_in_old_automaton": "S2", "expect": {
            "strong_every/strict": {"verdict": "UNIQUE"}}}))
        code, text = self.cli(str(old), str(new), str(case), "--visualize", "none")
        self.assertEqual(code, 1)
        self.assertIn("MISMATCH [strong_every/strict]", text)
        code, text = self.cli(str(old), str(new), str(self.tmp / "missing.json"), "--visualize", "none")
        self.assertEqual(code, 2)

    def test_all_states(self):
        code, text = self.cli(str(self.ex / "tricky_old.json"), str(self.ex / "tricky_new.json"), "--all-states")
        self.assertEqual(code, 0)
        self.assertIn("all states of A", text)
        for st in ("S0", "S1", "S2", "S3", "E"):
            self.assertIn(f"\n  {st} ", text)
        for name in ("state", "strong_every", "simple_every", "simple_existence", "strong_existence", "cascade"):
            self.assertIn(name, text)

    def test_max_simple_nodes_option(self):
        n = 8
        old = write(self.tmp / "ladder_old.aut", "start: s0\n" + "".join(f"s{i} -a,b-> s{i + 1}\n" for i in range(n)))
        new = write(self.tmp / "ladder_new.aut", "start: t0\nt0 -*-> t0\n")
        base = [str(old), str(new), f"s{n}", "--visualize", "none", "--definition", "simple"]
        code, text = self.cli(*base)                                      # default limit: fine
        self.assertEqual(code, 0, text)
        code, text = self.cli(*base, "--max-simple-nodes", "50")          # too small: a clear error
        self.assertEqual(code, 2)
        self.assertIn("exceeded the limit of 50 search nodes", text)
        self.assertIn("--max-simple-nodes", text)
        code, text = self.cli(*base, "--max-simple-nodes", "0")           # 0 = no limit
        self.assertEqual(code, 0, text)
        code, text = self.cli(*base, "--max-simple-nodes", "1,000")       # a thousand separator is fine
        self.assertEqual(code, 0, text)
        code, text = self.cli(old and str(old), str(new), "--all-states", "--definition", "simple",
                              "--max-simple-nodes", "50")
        self.assertEqual(code, 2)
        for bad in ("-1", "many"):
            with self.assertRaises(SystemExit):
                self.cli(*base, "--max-simple-nodes", bad)

    def test_check_env(self):
        code, text = self.cli("--check-env")
        self.assertIn("Python", text)
        self.assertIn(code, (0, 1))

    def test_missing_graphviz_is_not_fatal(self):
        """No Graphviz: the text result is complete, the pictures are replaced by .dot files and one message."""
        old_find = visualize.find_dot
        visualize.find_dot = lambda: None
        try:
            out = self.tmp / "images"
            code, text = self.cli(str(self.ex / "tricky_old.json"), str(self.ex / "tricky_new.json"), "S2",
                                  "--images-dir", str(out), "--visualize", "separate,combined")
        finally:
            visualize.find_dot = old_find
        self.assertEqual(code, 0, text)
        self.assertEqual(text.count("[no image]"), 1)                  # reported once, not for every picture
        self.assertIn("Graphviz was not found", text)
        self.assertIn("Summary for state 'S2'", text)
        self.assertTrue(list((out / "tricky_old_to_tricky_new").glob("*.dot")))

    def test_missing_pillow_skips_only_the_table_picture(self):
        old_import = visualize._import_pillow

        def broken():
            raise visualize.PillowMissing("the table picture needs the Pillow package")
        visualize._import_pillow = broken
        try:
            out = self.tmp / "images"
            code, text = self.cli(str(self.ex / "tricky_old.json"), str(self.ex / "tricky_new.json"), "S2",
                                  "--images-dir", str(out), "--visualize", "combined,grid")
        finally:
            visualize._import_pillow = old_import
        self.assertEqual(code, 0, text)
        self.assertIn("[no image] the table picture needs the Pillow package", text)
        names = [p.name for p in (out / "tricky_old_to_tricky_new").iterdir()]
        if HAVE_DOT:
            self.assertIn("tricky_old_to_tricky_new_S2__all.png", names)     # the other pictures are still made
        self.assertFalse(any("__grid" in n for n in names))

    @unittest.skipUnless(HAVE_DOT, "Graphviz is not installed")
    def test_pictures(self):
        out = self.tmp / "images"
        code, text = self.cli(str(self.ex / "tricky_old.json"), str(self.ex / "tricky_new.json"), "S2",
                              "--images-dir", str(out))
        self.assertEqual(code, 0, text)
        folder = out / "tricky_old_to_tricky_new"
        files = sorted(p.name for p in folder.iterdir())
        self.assertEqual(len([f for f in files if "__strong_every_" in f or "__simple_" in f or "__strong_existence_" in f]), 8)
        self.assertIn("tricky_old_to_tricky_new_S2__all.png", files)
        self.assertIn("tricky_old_to_tricky_new_S2__grid.png", files)
        self.assertIn("tricky_old_to_tricky_new_S2__report.txt", files)
        for f in files:
            if f.endswith(".png"):
                self.assertEqual((folder / f).read_bytes()[:8], b"\x89PNG\r\n\x1a\n")
        # a selection that is not "everything" gets its own names
        out2 = self.tmp / "images2"
        self.cli(str(self.ex / "tricky_old.json"), str(self.ex / "tricky_new.json"), "S2", "--images-dir", str(out2),
                 "--definition", "simple", "--visualize", "grid,combined")
        names = sorted(p.name for p in (out2 / "tricky_old_to_tricky_new").iterdir())
        self.assertTrue(any("__grid_simple_every+simple_existence_strict+lenient" in n for n in names), names)
        self.assertTrue(any("__combined_" in n for n in names), names)

    @unittest.skipUnless(HAVE_DOT, "Graphviz is not installed")
    def test_every_example_renders_in_all_modes(self):
        """Every example of the project: every mode draws (also unreachable / stuck / skip / wildcard cases)."""
        out = self.tmp / "images"
        code, text = quiet(run_examples.main, ["--images-dir", str(out), "--no-install"])
        self.assertEqual(code, 0, text[-3000:])
        n_examples = len(casefile.discover_examples(ROOT / "examples")[0])
        reports = list(out.rglob("*__report.txt"))
        self.assertEqual(len(reports), n_examples)
        self.assertEqual(len(list(out.rglob("*__grid.png"))), n_examples)
        self.assertEqual(len(list(out.rglob("*__all.png"))), n_examples)
        self.assertIn("expectations passed", text)


class TestRunExamples(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)
        self.examples = self.tmp / "examples"

    def tearDown(self):
        self._td.cleanup()

    def make(self, rel, state="s", expect=None, old="start: s\ns -a-> t\n", new="start: u\nu -a-> v\n"):
        d = self.examples / rel
        write(d / "x_old.aut", old)
        write(d / "x_new.aut", new)
        case = {"current_state_in_old_automaton": state}
        if expect is not None:
            case["expect"] = expect
        write(d / "case.json", json.dumps(case))
        return d

    def run_all(self, *args):
        return quiet(run_examples.main, ["--examples-dir", str(self.examples), "--images-dir", str(self.tmp / "images"),
                                         "--visualize", "none", "--no-install", *args])

    def test_structure_of_the_results_is_the_same(self):
        self.make("a/b/01_deep", "t", {"simple_every/strict": {"verdict": "UNIQUE", "possible_states": ["v"]}})
        self.make("02_flat", "s")
        code, text = self.run_all()
        self.assertEqual(code, 0, text)
        self.assertTrue((self.tmp / "images/a/b/01_deep/01_deep__report.txt").is_file())
        self.assertTrue((self.tmp / "images/02_flat/02_flat__report.txt").is_file())
        self.assertIn("2 example(s): 2 ok", text)

    def test_mismatch_gives_exit_code_1(self):
        self.make("01", "t", {"strong_every/strict": {"verdict": "STUCK"}})
        code, text = self.run_all()
        self.assertEqual(code, 1)
        self.assertIn("MISMATCH", text)

    def test_errors(self):
        self.make("01_ok")
        (self.examples / "02_bad").mkdir()
        write(self.examples / "02_bad/x_old.aut", "start: s\n")
        code, text = self.run_all()                               # missing files: nothing is run
        self.assertEqual(code, 2)
        self.assertIn("02_bad", text)
        self.assertIn("no file <name>_new.<ext>", text)
        self.assertFalse((self.tmp / "images").exists())

    def test_empty_case_is_an_error(self):
        d = self.make("01_ok")
        write(d / "case.json", "")
        code, text = self.run_all()
        self.assertEqual(code, 2)
        self.assertIn("empty", text)

    def test_state_not_in_automaton_is_an_error(self):
        self.make("01_ok", "zzz")
        self.make("02_ok", "s")
        code, text = self.run_all()
        self.assertEqual(code, 2)
        self.assertIn("zzz", text)
        self.assertTrue((self.tmp / "images/02_ok/02_ok__report.txt").is_file())   # the others are still run

    def test_filter_and_all_states(self):
        self.make("01_x")
        self.make("g/02_y")
        code, text = self.run_all("g")
        self.assertIn("1 example(s)", text)
        code, text = self.run_all("--all-states")
        self.assertEqual(code, 0)
        self.assertTrue((self.tmp / "images/g/02_y/02_y__all_states.txt").is_file())

    def test_folder_name_filter(self):
        self.make("target")
        self.make("nested/target")
        self.make("target_extra")
        code, text = self.run_all("--folder_name", "target")
        self.assertEqual(code, 0, text)
        self.assertIn("2 example(s): 2 ok", text)
        self.assertTrue((self.tmp / "images/target/target__report.txt").is_file())
        self.assertTrue((self.tmp / "images/nested/target/target__report.txt").is_file())
        self.assertFalse((self.tmp / "images/target_extra/target_extra__report.txt").exists())

    def test_folder_path_filter_with_examples_prefix(self):
        self.make("discussed_at_meetings/00_Mahrokh")
        self.make("discussed_at_meetings/00_bc")
        self.make("Generated_0/01_other")
        code, text = self.run_all("--folder_name", "examples/discussed_at_meetings")
        self.assertEqual(code, 0, text)
        self.assertIn("2 example(s): 2 ok", text)
        self.assertTrue((self.tmp / "images/discussed_at_meetings/00_Mahrokh/00_Mahrokh__report.txt").is_file())
        self.assertFalse((self.tmp / "images/Generated_0/01_other/01_other__report.txt").exists())


if __name__ == "__main__":
    unittest.main(verbosity=1)
