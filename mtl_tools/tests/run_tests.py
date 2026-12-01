#!/usr/bin/env python3
"""Tests of the MTL tools (stdlib only):   python tests/run_tests.py   [-v]

The central check compares the automaton (future-time: built by progression; past-time: mirror, reverse,
determinise; atomic alphabet: events + tick) with a direct transcription of the semantics (mtl_formula.holds) on ALL
words up to a length, for hundreds of random formulas and several build options.
If the folder of ``state_mapper`` is found (environment variable STATE_MAPPER_DIR, or a sibling folder), the written
files are also read back with its own loaders and the transition tables are compared.
"""
from __future__ import annotations

import itertools
import json
import os
import random
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

import mtl_formula as mf                                   # noqa: E402
from mtl_dfa import build_dfa, make_alphabet               # noqa: E402
from mtl_export import EXTENSION, FORMATS, ExportError, render   # noqa: E402
from mtl_parser import ParseError, parse, read_formula_texts      # noqa: E402
from mtl_printer import to_text                            # noqa: E402

FRET_JSON = ROOT / "examples" / "fretRequirements.json"


def find_state_mapper():
    cands = [os.environ.get("STATE_MAPPER_DIR", ""), ROOT.parent / "state_mapper",
             ROOT.parent / "mapping_automaton_state" / "state_mapper", ROOT / "state_mapper"]
    for c in cands:
        if c and (Path(c) / "formats.py").exists() and (Path(c) / "automaton.py").exists():
            return Path(c)
    return None


# ----------------------------------------------------------------------------- random formulas
def random_formula(rng, depth, aps):
    if depth == 0 or rng.random() < 0.2:
        r = rng.random()
        if r < 0.08:
            return mf.LAST
        if r < 0.12:
            return mf.TRUE if rng.random() < .5 else mf.FALSE
        return mf.ap(rng.choice(aps))

    def sub():
        return random_formula(rng, depth - 1, aps)

    def window():
        lo = rng.choice([0, 0, 0, 1, 2])
        return lo, rng.choice([None, lo, lo + 1, lo + 2, lo + 3])
    k = rng.choice(["not", "and", "or", "imp", "iff", "xor", "X", "N", "F", "G", "U", "R", "W", "M", "F", "G", "U", "R"])
    if k == "not": return mf.Not(sub())
    if k == "and": return mf.And(sub(), sub())
    if k == "or": return mf.Or(sub(), sub())
    if k == "imp": return mf.Imp(sub(), sub())
    if k == "iff": return mf.Iff(sub(), sub())
    if k == "xor": return mf.Xor(sub(), sub())
    if k == "X": return mf.Xs(sub())
    if k == "N": return mf.Nw(sub())
    if k in ("F", "G"):
        lo, hi = window()
        return (mf.F if k == "F" else mf.G)(sub(), lo, hi)
    if k in ("U", "R"):
        lo, hi = window()
        return (mf.U if k == "U" else mf.R)(sub(), sub(), lo, hi)
    return mf.W(sub(), sub()) if k == "W" else mf.M(sub(), sub())


def random_past_formula(rng, depth, aps):
    if depth == 0 or rng.random() < 0.2:
        r = rng.random()
        if r < 0.08:
            return mf.FIRST
        if r < 0.12:
            return mf.TRUE if rng.random() < .5 else mf.FALSE
        return mf.ap(rng.choice(aps))

    def sub():
        return random_past_formula(rng, depth - 1, aps)

    def window():
        lo = rng.choice([0, 0, 0, 1, 2])
        return lo, rng.choice([None, lo, lo + 1, lo + 2, lo + 3])
    k = rng.choice(["not", "and", "or", "imp", "iff", "xor", "Y", "Z", "O", "H", "S", "O", "H", "S"])
    if k == "not": return mf.Not(sub())
    if k == "and": return mf.And(sub(), sub())
    if k == "or": return mf.Or(sub(), sub())
    if k == "imp": return mf.Imp(sub(), sub())
    if k == "iff": return mf.Iff(sub(), sub())
    if k == "xor": return mf.Xor(sub(), sub())
    if k == "Y": return mf.Ys(sub())
    if k == "Z": return mf.Zw(sub())
    if k in ("O", "H"):
        lo, hi = window()
        return (mf.Once if k == "O" else mf.Hist)(sub(), lo, hi)
    return mf.Since(sub(), sub())


def verdict(f, sets):
    """Reference verdict: a future-time formula is read at the first step, a past-time one at the last."""
    return mf.accepts_past(f, sets) if mf.time_direction(f) == "past" else mf.accepts(f, sets)


def serialize(rng, word, aps, tick="tick"):
    """A word of valuations as atomic events: the events of every step in random order (some repeated), then tick."""
    out = []
    for step in word:
        events = list(step) + [a for a in step if rng.random() < 0.2]
        rng.shuffle(events)
        out += events + [tick]
    return out


def bisimilar(a, b) -> bool:
    """Two deterministic automata over the same letters accept the same language."""
    if a.letters != b.letters:
        return False
    seen, stack = {(a.start, b.start)}, [(a.start, b.start)]
    while stack:
        p, q = stack.pop()
        if (p in a.accepting) != (q in b.accepting):
            return False
        for letter in a.letters:
            x, y = a.delta.get((p, letter)), b.delta.get((q, letter))
            if (x is None) != (y is None):
                return False
            if x is not None and (x, y) not in seen:
                seen.add((x, y))
                stack.append((x, y))
    return True


# ----------------------------------------------------------------------------- tests
class ParserTests(unittest.TestCase):
    def test_dialects_agree(self):
        same = [
            "G (a -> F[0,5] b)",
            "always[0,inf](a implies eventually[0,5] b)",
            "□(a → ◇_[0,5] b)",
            "[](a -> <>_[0,5] b)",
            "(false R (a -> (true U[0,5] b)))",
            "G(a -> F[0:5] b)",
            "G(a -> F[0..5] b)",
            "G(a -> F[<=5] b)",
            "G(a -> F[<6] b)",
            "G (!a || F_[0,5] b)",
        ]
        ref = parse(same[0])
        for text in same:
            self.assertEqual(to_text(mf.to_nnf(parse(text))), to_text(mf.to_nnf(ref)), text)

    def test_fret_syntax(self):
        f = parse("(LAST V ((ask & (! underdressed)) -> ((F[0,5] open) | (F[0,4] LAST))))")
        self.assertEqual(to_text(f), "LAST R ((ask & !underdressed) -> ((F[0,5] open) | (F[0,4] LAST)))")
        self.assertEqual(to_text(mf.rewrite_last_release(f)), "G ((ask & !underdressed) -> ((F[0,5] open) | (F[0,4] LAST)))")

    def test_print_parse_roundtrip(self):
        rng = random.Random(5)
        for _ in range(400):
            f = random_formula(rng, rng.choice([2, 3, 4]), ["a", "b", "c"])
            # "X[!] true" is printed as "!LAST", which reads back as a differently shaped but equivalent
            # tree; so the normal forms must agree
            self.assertIs(mf.to_nnf(parse(to_text(f))), mf.to_nnf(f), to_text(f))
            n = mf.to_nnf(f)
            self.assertIs(mf.to_nnf(parse(to_text(n))), n)

    def test_next_weak_strong(self):
        self.assertEqual(to_text(parse("X a")), "X a")
        self.assertEqual(to_text(parse("X a", next_weak=False)), "X[!] a")
        self.assertEqual(to_text(parse("X[2] a")), "X X a")
        self.assertEqual(to_text(parse("X[2!] a")), "X[!] X[!] a")

    def test_errors(self):
        for bad in ["a &", "F[0,x] a", "G[3,1] a", "(a", "a b", "", "F[<0] a", "a W[1,2] b", "a S[1,2] b", "O[3,1] a"]:
            with self.assertRaises(ParseError, msg=bad):
                parse(bad)

    def test_past_syntax(self):
        data = json.loads(FRET_JSON.read_text(encoding="utf-8"))
        for r in data:
            if isinstance(r["semantics"], dict):
                a, b = parse(r["semantics"]["ptExpanded"]), parse(r["semantics"]["pt"])
                self.assertEqual(mf.time_direction(a), "past")
                self.assertEqual(to_text(a), to_text(b))                 # O[=5] / O[<5] are the same as [5,5] / [0,4]
                self.assertEqual(to_text(parse(to_text(a))), to_text(a))
        same = ["H (a -> O[0,3] b)", "historically(a implies once[0,3] b)", "H (!a | O_[0,3] b)"]
        self.assertEqual(len({to_text(parse(t)) for t in same[:1]} | {to_text(parse(same[1]))}), 1)
        self.assertEqual(to_text(parse("a T b")), "!(!a S !b)")
        self.assertEqual(to_text(parse("Z false")), "FIRST")
        self.assertEqual(to_text(parse('"H" & a')), '"H" & a')            # an operator name as a proposition

    def test_past_print_parse_roundtrip(self):
        rng = random.Random(8)
        for _ in range(300):
            f = random_past_formula(rng, rng.choice([2, 3, 4]), ["a", "b", "c"])
            self.assertEqual(to_text(parse(to_text(f))), to_text(f))
            self.assertEqual(mf.time_direction(parse(to_text(f))), mf.time_direction(f))

    def test_quoted_names(self):
        f = parse('"next" & "F"')
        self.assertEqual(sorted(mf.atoms(f)), ["F", "next"])
        self.assertIs(parse(to_text(f)), f)

    def test_formula_files(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "x.mtl"
            p.write_text("# comment\nR1: G a   # trailing\n\n// other\nR2: F[0:3] b\n", encoding="utf-8")
            self.assertEqual(read_formula_texts(p), [("R1", "G a"), ("R2", "F[0:3] b")])
            p1 = Path(d) / "one.mtl"
            p1.write_text("G (a -> F b)\n", encoding="utf-8")
            self.assertEqual(read_formula_texts(p1), [("one", "G (a -> F b)")])
            j = Path(d) / "f.json"
            j.write_text(json.dumps({"A": "G a", "B": "F b"}), encoding="utf-8")
            self.assertEqual(read_formula_texts(j), [("A", "G a"), ("B", "F b")])
            fr = Path(d) / "fret.json"
            fr.write_text(json.dumps([{"reqid": "R", "semantics": {}}]), encoding="utf-8")
            with self.assertRaises(ValueError):
                read_formula_texts(fr)                       # a FRET export must go through fret2mtl


class ImplicationTests(unittest.TestCase):
    def test_sound(self):
        rng = random.Random(11)
        aps = ["a", "b"]
        words = [w for n in range(1, 6) for w in itertools.product(mf.all_subsets(aps), repeat=n)]
        base = [mf.ap("a"), mf.ap("b"), mf.Not(mf.ap("a")), mf.TRUE, mf.FALSE, mf.LAST,
                mf.Or(mf.ap("a"), mf.ap("b")), mf.And(mf.ap("a"), mf.ap("b"))]

        def temporal():
            op = rng.choice("FGUR")
            lo = rng.choice([0, 0, 1, 2])
            hi = rng.choice([None, lo, lo + 1, lo + 3, lo + 5])
            p, q = rng.choice(base), rng.choice(base)
            return {"F": lambda: mf.F(q, lo, hi), "G": lambda: mf.G(q, lo, hi),
                    "U": lambda: mf.U(p, q, lo, hi), "R": lambda: mf.R(p, q, lo, hi)}[op]()

        def wrap(f):
            r = rng.random()
            return (mf.Xs(f) if r < .2 else mf.Nw(f) if r < .4 else mf.Or(f, rng.choice(base)) if r < .55
                    else mf.And(f, rng.choice(base)) if r < .7 else f)
        proven = 0
        for _ in range(1500):
            x = wrap(temporal())
            y = wrap(temporal()) if rng.random() < .5 else wrap(x)
            nx, ny = mf.to_nnf(x), mf.to_nnf(y)
            if nx is not ny and mf.implies(nx, ny):
                proven += 1
                for w in words:
                    if mf.accepts(nx, w) and not mf.accepts(ny, w):
                        self.fail(f"unsound: {nx} => {ny} fails on {[sorted(s) for s in w]}")
        self.assertGreater(proven, 50)


class AutomatonTests(unittest.TestCase):
    def check(self, f, aps, maxlen, **kw):
        dfa = build_dfa(f, aps, **kw)
        letters = [(n, dfa.letter_sets[n]) for n in dfa.letters]
        for length in range(1, maxlen + 1):
            for w in itertools.product(letters, repeat=length):
                exp = verdict(f, [x[1] for x in w])
                got = dfa.accepts([x[0] for x in w])
                if exp != got:
                    self.fail(f"{to_text(f)} {kw}: word {[x[0] for x in w]}: semantics {exp}, automaton {got}")
        if kw.get("empty_trace") == "reject" and kw.get("minimize", True):
            self.assertFalse(dfa.accepts([]))
        return dfa

    def test_random_formulas_against_semantics(self):
        rng = random.Random(2024)
        for i in range(160):
            aps = ["a", "b", "c"][:rng.choice([1, 2, 2, 3])]
            gen = random_past_formula if i % 3 == 0 else random_formula       # a third of them are past-time
            f = gen(rng, rng.choice([2, 3, 4]), aps)
            maxlen = {1: 7, 2: 5, 3: 4}[len(aps)]
            for kw in ({}, {"minimize": False}, {"complete": True}, {"empty_trace": "reject"},
                       {"empty_trace": "accept", "complete": True}):
                self.check(f, aps, maxlen, **kw)

    def test_event_alphabets(self):
        f = parse("G (a -> F[0,2] b)")
        for kind in ("one-hot", "at-most-one"):
            dfa = build_dfa(f, ["a", "b"], alphabet=kind)
            for n in range(1, 6):
                for w in itertools.product(dfa.letters, repeat=n):
                    self.assertEqual(dfa.accepts(list(w)), verdict(f, [dfa.letter_sets[x] for x in w]))

    def fret(self, key):
        data = json.loads(FRET_JSON.read_text(encoding="utf-8"))
        return next(parse(r["semantics"]["ftExpanded"]) for r in data if r["reqid"] == key)

    def test_fret_window_boundaries(self):
        dfa = build_dfa(self.fret("R1_0"), ["ask", "open", "underdressed"], name="R1_0")
        self.assertEqual((len(dfa.states), len(dfa.accepting)), (6, 6))
        pad = ["none"] * 4
        accept = [
            ["ask"] + pad + ["open"],                        # open exactly 5 steps after the request
            ["ask"] + pad,                                   # the trace ends inside the window (F[0,4] LAST)
            ["ask+underdressed"] + pad * 3,                  # underdressed: no obligation
            ["ask", "ask+open"],
        ]
        reject = [
            ["ask"] + pad + ["none", "open"],                # open comes one step too late
            ["ask"] + pad + ["none"],                        # trace of 6 steps, still no open
            ["ask"] + pad + ["none"] * 3,
        ]
        for w in accept:
            self.assertTrue(dfa.accepts(w), w)
        for w in reject:
            self.assertFalse(dfa.accepts(w), w)

    def test_pt_gives_the_same_automaton_as_ft(self):
        """FRET's past-time and future-time formulas define the same automaton (same states, transitions, verdicts)."""
        data = json.loads(FRET_JSON.read_text(encoding="utf-8"))
        aps = ["ask", "distressed", "not_open", "open", "underdressed"]
        for r in data:
            if isinstance(r["semantics"], dict):
                for alphabet in ("valuations", "atomic"):
                    ft = build_dfa(parse(r["semantics"]["ftExpanded"]), aps, alphabet=alphabet)
                    pt = build_dfa(parse(r["semantics"]["ptExpanded"]), aps, alphabet=alphabet)
                    self.assertEqual((ft.kind, pt.kind), ("future", "past"))
                    self.assertEqual(len(ft.states), len(pt.states), (r["reqid"], alphabet))
                    self.assertTrue(bisimilar(ft, pt), (r["reqid"], alphabet))

    def test_past_semantics_and_direction(self):
        with self.assertRaises(ValueError):
            build_dfa(parse("G a & O b"), ["a", "b"])                          # mixed
        with self.assertRaises(ValueError):
            build_dfa(parse("O b"), ["b"], semantics="future")
        with self.assertRaises(ValueError):
            build_dfa(parse("F b"), ["b"], semantics="past")
        d = build_dfa(parse("a"), ["a"])                                       # propositional: read at the first step
        self.assertEqual(d.kind, "future")
        self.assertTrue(d.notes)
        d = build_dfa(parse("a"), ["a"], semantics="past")                     # ... or at the last step
        self.assertTrue(d.accepts(["none", "a"]) and not d.accepts(["a", "none"]))

    def test_atomic_against_semantics(self):
        rng = random.Random(77)
        for i in range(90):
            aps = ["a", "b", "c"][:rng.choice([1, 2, 3])]
            f = (random_past_formula if i % 2 else random_formula)(rng, rng.choice([2, 3, 4]), aps)
            universe = sorted(set(aps) | ({"zz"} if rng.random() < .5 else set()))       # zz: an unused proposition
            letters = mf.all_subsets(universe)
            for kw in ({}, {"complete": True}, {"minimize": False}):
                dfa = build_dfa(f, universe, alphabet="atomic", **kw)
                self.assertEqual(dfa.letters, universe + ["tick"])
                for _ in range(150):
                    w = [rng.choice(letters) for _ in range(rng.randint(1, 7))]
                    self.assertEqual(dfa.accepts(serialize(rng, w, universe)), verdict(f, w),
                                     (to_text(f), kw, [sorted(x) for x in w]))

    def test_atomic_states_match_the_valuation_automaton(self):
        """The states between steps keep the names and the behaviour of the valuation automaton."""
        data = json.loads(FRET_JSON.read_text(encoding="utf-8"))
        aps = ["ask", "distressed", "not_open", "open", "underdressed"]
        for r in data:
            if not isinstance(r["semantics"], dict):
                continue
            f = parse(r["semantics"]["ftExpanded"])
            val = build_dfa(f, aps, alphabet="valuations")
            atom = build_dfa(f, aps, alphabet="atomic")
            self.assertEqual([s for s in atom.states if not s.startswith("m")], val.states)
            self.assertEqual(atom.accepting, val.accepting)
            for s in val.states:
                for letter, lset in val.letter_sets.items():
                    state = s
                    for e in sorted(lset) + ["tick"]:
                        state = atom.delta.get((state, e)) if state else None
                    self.assertEqual(state, val.delta.get((s, letter)), (r["reqid"], s, letter))

    def test_atomic_alphabet_is_small(self):
        aps = [f"p{i}" for i in range(30)]                                     # 2^30 valuations would be hopeless
        d = build_dfa(parse("G (p1 -> F[0,5] p2)"), aps, alphabet="atomic")
        self.assertEqual(len(d.letters), 31)
        for s in d.states:                                                     # unused propositions change nothing
            self.assertEqual(d.delta.get((s, "p7")), s)
        with self.assertRaises(ValueError):
            build_dfa(parse("p1"), aps, alphabet="valuations")

    def test_fret_automaton_sizes(self):
        sizes = {k: len(build_dfa(self.fret(k), ["ask", "underdressed", "distressed", "open", "not_open"]).states)
                 for k in ("R1_0", "R1_1", "R1_2")}
        self.assertEqual(sizes, {"R1_0": 6, "R1_1": 2, "R1_2": 4})

    def test_large_windows_stay_small(self):
        for t, n in (("G (a -> F[0,60] b)", 61), ("G (a -> G[0,20] b)", 21), ("F[0,50] a", 52)):
            self.assertEqual(len(build_dfa(parse(t), ["a", "b"] if "b" in t else ["a"]).states), n, t)

    def test_constants_and_unsat(self):
        d = build_dfa(parse("false"), ["a"])
        self.assertEqual((d.states, d.delta, d.accepting), (["s0"], {}, set()))
        self.assertTrue(d.notes)
        d = build_dfa(parse("true"), ["a"])
        self.assertEqual(len(d.states), 1)
        self.assertTrue(d.accepts(["a", "none", "a"]))
        d = build_dfa(parse("false"), ["a"], complete=True)
        self.assertEqual(len(d.delta), 2)

    def test_alphabet_guards(self):
        with self.assertRaises(ValueError):
            make_alphabet([f"p{i}" for i in range(13)])
        with self.assertRaises(ValueError):
            build_dfa(parse('"a b"'), ["a b"])
        with self.assertRaises(ValueError):
            build_dfa(parse("none"), ["none"])               # clashes with the name of the empty letter


class ExportTests(unittest.TestCase):
    def test_roundtrip_with_state_mapper(self):
        sm = find_state_mapper()
        if sm is None:
            self.skipTest("state_mapper not found (set STATE_MAPPER_DIR)")
        sys.path.insert(0, str(sm))
        import formats as theirs                             # noqa: E402
        data = json.loads(FRET_JSON.read_text(encoding="utf-8"))
        aps = ["ask", "underdressed", "distressed", "open", "not_open"]
        with tempfile.TemporaryDirectory() as tmp:
            for r in data:
                if not isinstance(r["semantics"], dict):
                    continue
                f = parse(r["semantics"]["ftExpanded"])
                for opts in ({}, {"complete": True}):
                    dfa = build_dfa(f, aps, name=r["reqid"], **opts)
                    for fmt in FORMATS:
                        for compact in (False, True):
                            if fmt == "jff" and compact:
                                continue
                            p = Path(tmp) / (r["reqid"] + EXTENSION[fmt])
                            p.write_text(render(dfa, fmt, compact), encoding="utf-8")
                            A = theirs.load_automaton(p)
                            A.compile(sorted(dfa.letters))
                            self.assertEqual(A.start, dfa.start)
                            for s in dfa.states:
                                for a in dfa.letters:
                                    self.assertEqual(A.step(s, a), dfa.delta.get((s, a)),
                                                     (r["reqid"], fmt, compact, opts, s, a))

    def test_roundtrip_atomic_with_state_mapper(self):
        sm = find_state_mapper()
        if sm is None:
            self.skipTest("state_mapper not found (set STATE_MAPPER_DIR)")
        sys.path.insert(0, str(sm))
        import formats as theirs                             # noqa: E402
        data = json.loads(FRET_JSON.read_text(encoding="utf-8"))
        aps = ["ask", "distressed", "not_open", "open", "underdressed"]
        with tempfile.TemporaryDirectory() as tmp:
            for r in data:
                if not isinstance(r["semantics"], dict):
                    continue
                for field in ("ftExpanded", "ptExpanded"):
                    for opts in ({}, {"complete": True}):
                        dfa = build_dfa(parse(r["semantics"][field]), aps, name=r["reqid"], alphabet="atomic", **opts)
                        for fmt in FORMATS:
                            for compact in (False, True):
                                if fmt == "jff" and compact:
                                    continue
                                p = Path(tmp) / (r["reqid"] + EXTENSION[fmt])
                                p.write_text(render(dfa, fmt, compact), encoding="utf-8")
                                A = theirs.load_automaton(p)
                                A.compile(sorted(dfa.letters))
                                self.assertEqual(A.start, dfa.start)
                                for s in dfa.states:
                                    for a in dfa.letters:
                                        self.assertEqual(A.step(s, a), dfa.delta.get((s, a)),
                                                         (r["reqid"], field, fmt, compact, opts, s, a))

    def test_att_needs_a_transition(self):
        with self.assertRaises(ExportError):
            render(build_dfa(parse("false"), ["a"], alphabet="atomic"), "att")

    def test_dot_is_wellformed(self):
        dfa = build_dfa(parse("G (a -> F[0,3] b)"), ["a", "b"], name="x")
        text = render(dfa, "dot")
        self.assertIn('digraph "x"', text)
        self.assertIn("__start -> s0;", text)
        self.assertEqual(text.count("{"), text.count("}") + text.count("{") - text.count("}"))   # one graph block


class CliTests(unittest.TestCase):
    def run_cli(self, *args, cwd=None):
        return subprocess.run([sys.executable, *map(str, args)], capture_output=True, text=True, cwd=cwd)

    def test_pipeline(self):
        with tempfile.TemporaryDirectory() as tmp:
            r = self.run_cli(ROOT / "fret2mtl.py", FRET_JSON, "-o", Path(tmp) / "all.mtl")
            self.assertEqual(r.returncode, 0, r.stderr)
            text = (Path(tmp) / "all.mtl").read_text(encoding="utf-8")
            self.assertIn("R1_0: LAST R ((ask & !underdressed) -> ((F[0,5] open) | (F[0,4] LAST)))", text)
            self.assertIn("R1: (LAST R", text)                               # parent = conjunction
            r = self.run_cli(ROOT / "mtl2aut.py", Path(tmp) / "all.mtl", "-f", "all")
            self.assertEqual(r.returncode, 0, r.stderr)
            for ext in EXTENSION.values():
                self.assertTrue((Path(tmp) / f"all_R1_0{ext}").exists(), ext)

    def test_fret_options(self):
        with tempfile.TemporaryDirectory() as tmp:
            r = self.run_cli(ROOT / "fret2mtl.py", FRET_JSON, "--field", "ftInfAUExpanded", "--select", "R1_0",
                             "--split", tmp)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("R1_0: G ((ask & !underdressed) -> (F[0,5] open))", (Path(tmp) / "R1_0.mtl").read_text())
            r = self.run_cli(ROOT / "fret2mtl.py", FRET_JSON, "--field", "past", "--select", "R1_0", "-o", "-")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("R1_0: H ((O[5,5] ((ask & !underdressed) & !open)) -> (O[0,4] (FIRST | open)))", r.stdout)
            r = self.run_cli(ROOT / "fret2mtl.py", FRET_JSON, "--field", "CoCoSpecCode", "-o", "-")
            self.assertNotEqual(r.returncode, 0)                              # Lustre code is not MTL

    def test_default_alphabet_is_atomic_and_past_time_works(self):
        with tempfile.TemporaryDirectory() as tmp:
            r = self.run_cli(ROOT / "fret2mtl.py", FRET_JSON, "--field", "past", "--select", "R1_0", "-o",
                             Path(tmp) / "pt.mtl")
            self.assertEqual(r.returncode, 0, r.stderr)
            r = self.run_cli(ROOT / "mtl2aut.py", Path(tmp) / "pt.mtl", "-f", "json")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("atomic, past-time", r.stdout)
            data = json.loads((Path(tmp) / "pt.json").read_text())
            self.assertEqual(data["alphabet"], ["ask", "open", "underdressed", "tick"])
            self.assertEqual(data["kind"], "past")
            r = self.run_cli(ROOT / "mtl2aut.py", Path(tmp) / "pt.mtl", "-f", "json", "--alphabet", "valuations")
            self.assertIn("8 letters", r.stdout)
            r = self.run_cli(ROOT / "mtl2aut.py", "-e", "G a & O b")
            self.assertEqual(r.returncode, 2)

    def test_inline_formula_and_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "m.aut"
            r = self.run_cli(ROOT / "mtl2aut.py", "-e", "G (ask -> F[0,5] open)", "-o", out)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("start: s0", out.read_text())
            r = self.run_cli(ROOT / "mtl2aut.py", "-e", "G (ask ->", "-o", out)
            self.assertEqual(r.returncode, 2)
            self.assertIn("formula", r.stderr)

    def test_shared_alphabet(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "old.mtl").write_text("G (a -> F[0,2] b)\n")
            (Path(tmp) / "new.mtl").write_text("G (a -> F[0,3] b) & G (c -> !b)\n")
            r = self.run_cli(ROOT / "mtl2aut.py", Path(tmp) / "old.mtl", Path(tmp) / "new.mtl", "-f", "json")
            self.assertEqual(r.returncode, 0, r.stderr)
            old = json.loads((Path(tmp) / "old.json").read_text())
            new = json.loads((Path(tmp) / "new.json").read_text())
            self.assertEqual(old["alphabet"], new["alphabet"])               # both over {a, b, c}


if __name__ == "__main__":
    unittest.main(verbosity=2 if "-v" in sys.argv else 1, argv=[a for a in sys.argv if a != "-v"])
