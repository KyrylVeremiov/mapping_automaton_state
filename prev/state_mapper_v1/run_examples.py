#!/usr/bin/env python3
"""Run the examples from the ``examples`` folder.

    python run_examples.py                       # all examples; the default is the same as for map_state.py:
                                                 #   --definition all --policy all --mode explain --visualize
    python run_examples.py 02 07                 # only examples whose name starts with / contains this
    python run_examples.py my_tests/             # every pair found in this folder (and in the folders below it)
    python run_examples.py --definition simple --policy strict --mode short   # a quick, compact run
    python run_examples.py --picture grid        # only the 3x2 table picture per example
    python run_examples.py --no-visualize
    python run_examples.py 02 --all-states       # table: strong | simple | existence for every state of A
    python run_examples.py my_tests/ --state S2  # the current state of A, for pairs that do not name it

WHAT IS AN EXAMPLE.  Every folder below ``examples`` (at any depth) is read.  Two files whose names END with
``_old.<ext>`` and ``_new.<ext>`` with the same text before the suffix form an example, whatever that text and
the extensions are (the formats of the two files may differ):

    parity_old.json  +  parity_new.dot          a pair called "parity"
    my-test_old.jff  +  my-test_new.aut         a pair called "my-test"
    old.json         +  new.json                the plain names work as well

A folder may hold several pairs.  The example is called ``<folder>`` (plain names) or ``<folder>/<text>``;
select it by that name, by the beginning of it, or by a part of it.

THE CURRENT STATE and the optional title / description / expected results come from a JSON file:
    {"title": "...", "description": "...", "state": "<current state of A>",
     "expect": {"strong/strict": "UNIQUE odd", "simple/lenient": "AMBIGUOUS e s2",
                "existence/strict": "AMBIGUOUS e s2", ...}}                         (all fields but state optional)
It is ``<text>_case.json`` next to the pair (``case.json`` for the plain names).  A folder with a single pair
may use ``case.json`` for it, whatever the pair is called.  ``"old"`` / ``"new"`` in a case file name the two
automaton files explicitly.  If no state is known (no case file, no --state), the table for EVERY state of A is
printed instead of a single query.

Programmatic use:  run_one_example("02_tricky_ambiguous")     # the same defaults as above
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import environment
from automaton import AutomatonError
from formats import KNOWN_EXTENSIONS
from map_state import DEFINITIONS, MODES, PICTURE_KINDS, POLICIES, parse_pictures, solve, solve_all_states
from mapping import INCONSISTENT, TooManyHistories

ROOT = Path(__file__).resolve().parent
EXAMPLES_DIR = ROOT / "examples"
IMAGES_DIR = ROOT / "images"

# <anything>_old.<ext> / <anything>_new.<ext>, or just old.<ext> / new.<ext>   (case-insensitive)
PAIR_FILE = re.compile(r"^(?:(?P<prefix>.+)_)?(?P<kind>old|new)\.(?P<ext>[^.]+)$", re.IGNORECASE)
NOT_AUTOMATA = {"png", "jpg", "jpeg", "gif", "bmp", "svg", "pdf", "md", "html", "zip"}   # pictures of automata etc.


@dataclass(frozen=True)
class Example:
    name: str                      # '01_c03_parity' or 'group/sub/prefix'
    label: str                     # file-name-safe form of the name, used for the pictures
    folder: Path
    prefix: str                    # '' for old.<ext> / new.<ext>
    old: Path
    new: Path
    case_file: Optional[Path]


def _pick(candidates, what, problems):
    """One file out of the candidates with the same name; ambiguity is reported, not guessed."""
    if len(candidates) == 1:
        return candidates[0]
    known = [c for c in candidates if c.suffix.lower() in KNOWN_EXTENSIONS]
    if len(known) == 1:
        return known[0]
    problems.append(f"{what}: several candidates ({', '.join(c.name for c in candidates)}); "
                    "keep one file per name")
    return None


def discover(examples_dir=EXAMPLES_DIR, top=None):
    """Read ALL folders below ``examples_dir``; returns (examples sorted by name, problems).

    ``top`` is put in front of every name (used when a folder is chosen by its path, so that pairs of
    different folders with the same file names get different names and picture files).

    ``problems`` are human readable warnings (unpaired files, ambiguous names, broken case files): such pairs
    are skipped, but never silently."""
    root = Path(examples_dir)
    examples, problems = [], []
    for folder, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d != "__pycache__")
        folder = Path(folder)
        rel = folder.relative_to(root).parts
        found = {}                                       # prefix -> {"old": [...], "new": [...]}
        for fname in sorted(files):
            m = PAIR_FILE.match(fname)
            if m and m.group("ext").lower() not in NOT_AUTOMATA:
                found.setdefault(m.group("prefix") or "", {"old": [], "new": []})[m.group("kind").lower()] \
                    .append(folder / fname)
        pairs = {}                                       # prefix -> (old, new)
        for prefix in sorted(found):
            shown = f"{prefix}_" if prefix else ""
            where = "/".join(rel + (f"{shown}old.*",))
            olds, news = found[prefix]["old"], found[prefix]["new"]
            if not olds or not news:
                problems.append(f"{where if olds else '/'.join(rel + (shown + 'new.*',))}: no matching "
                                f"{shown}{'new' if olds else 'old'}.<ext> file, the pair is skipped")
                continue
            old, new = _pick(olds, where, problems), _pick(news, "/".join(rel + (f"{shown}new.*",)), problems)
            if old and new:
                pairs[prefix] = (old, new)
        # case files: case.json (plain names) and <prefix>_case.json; they may name the automata explicitly
        cases = {}
        for fname in sorted(files):
            if fname == "case.json":
                cases[""] = folder / fname
            elif fname.endswith("_case.json"):
                cases[fname[: -len("_case.json")]] = folder / fname
        loaded = {}
        for prefix, path in cases.items():
            try:
                loaded[prefix] = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as e:
                problems.append(f"{path.relative_to(root)}: cannot read the case file ({e}); the pair is skipped")
                pairs.pop(prefix, None)
        cases = {k: v for k, v in cases.items() if k in loaded}        # a broken case file is not used at all
        for prefix, case in loaded.items():
            if isinstance(case, dict) and case.get("old") and case.get("new"):      # explicit file names win
                pairs[prefix] = (folder / case["old"], folder / case["new"])
        only_case_file = cases.get("")
        if only_case_file is not None and not pairs and "" in loaded:
            problems.append(f"{only_case_file.relative_to(root)}: no pair of files named <name>_old.<ext> and "
                            "<name>_new.<ext> next to it")
        for prefix, (old, new) in sorted(pairs.items()):
            case_file = cases.get(prefix)
            if case_file is None and len(pairs) == 1 and "" in cases:       # one pair: case.json is its case
                case_file = cases[""]
            parts = ([top] if top else []) + list(rel) + ([prefix] if prefix else [])
            name = "/".join(parts) or (root.name or "examples")
            label = re.sub(r"[^\w.\-]+", "_", "__".join(parts) or (root.name or "examples"))
            examples.append(Example(name, label, folder, prefix, old, new, case_file))
    return sorted(examples, key=lambda e: e.name), problems


def list_examples(examples_dir=EXAMPLES_DIR) -> list:
    return discover(examples_dir)[0]


def find_examples(name, examples_dir=EXAMPLES_DIR) -> list:
    """The examples a name stands for.  Order of the rules: the exact name (or file label); a FOLDER, i.e. all
    examples below it (so the name of a folder with several pairs runs all of them); a unique beginning of a
    name; a unique part of a name."""
    if isinstance(name, Example):
        return [name]
    items = list_examples(examples_dir)
    key = name.strip("/\\")
    exact = [e for e in items if key in (e.name, e.label)]
    below = [e for e in items if e.name.startswith(key + "/")]
    if exact or below:                  # a pair called like its folder, plus the other pairs of that folder
        return exact + below
    for pred in (lambda e: e.name.startswith(key), lambda e: key in e.name):
        hits = [e for e in items if pred(e)]
        if len(hits) == 1:
            return hits
        if len(hits) > 1:
            raise ValueError(f"'{name}' is ambiguous: {', '.join(e.name for e in hits)}")
    raise ValueError(f"no example '{name}' in {examples_dir}")


def find_example(name, examples_dir=EXAMPLES_DIR) -> Example:
    """Exactly one example (see find_examples)."""
    hits = find_examples(name, examples_dir)
    if len(hits) != 1:
        raise ValueError(f"'{name}' stands for {len(hits)} examples: {', '.join(e.name for e in hits)}")
    return hits[0]


def select_examples(names, examples_dir=EXAMPLES_DIR):
    """The examples to run: all of them, or by name, or every pair found in a folder given by its path."""
    if not names:
        return discover(examples_dir)
    chosen, problems = [], []
    for n in names:
        try:
            chosen += find_examples(n, examples_dir)
        except ValueError:
            if not Path(n).is_dir():
                raise
            found, probs = discover(n, top=Path(n).resolve().name)
            if not found:
                raise ValueError(f"no pair of files named <name>_old.<ext> and <name>_new.<ext> in {n}")
            chosen += found
            problems += probs
    return list(dict.fromkeys(chosen)), problems


def _load_case(ex: Example) -> dict:
    if ex.case_file is None:
        return {}
    return json.loads(ex.case_file.read_text(encoding="utf-8"))


def _norm(expected: str) -> str:
    head, *rest = expected.split()
    return " ".join([head.upper()] + sorted(rest))


def run_one_example(name, definition="all", policy="all", mode="explain", visualize=True,
                    examples_dir=EXAMPLES_DIR, images_dir=IMAGES_DIR, out=print, picture="all",
                    all_states=False, state=None) -> dict:
    """Run one example (a name, or an Example found by discover()).

    definition: strong | simple | existence | strong_and_simple | all
    policy    : strict | lenient | strict_and_lenient | all
    mode      : short | explain          (visualize: save pictures to images_dir)
    picture   : 'all' or a comma separated list of separate, combined, grid (with several modes:
                one picture per mode / one picture with all modes / one table of pictures)
    all_states: print the table "strong | simple | existence" for every state of A instead of the query
    state     : the current state of A; overrides the one of the case file.  If there is none at all, the
                table for every state of A is printed
    Returns {"example", "checks": [(combo, signature, expected|None, ok|None)],
             "relations": number of comparisons of the definitions, "inconsistent": how many of them failed}.
    With several definitions "relation" blocks are printed (strong UNIQUE p implies simple UNIQUE p;
    every state a simple history leads to is a candidate of existence; never the other way round).
    """
    ex = find_example(name, examples_dir)
    case = _load_case(ex)
    state = state or case.get("state")
    out("=" * 78)
    out(f"Example {ex.name}: {case.get('title', '')}")
    if case.get("description"):
        out(f"  {case['description']}")
    out(f"  old: {ex.old.name}   new: {ex.new.name}   current state of A: "
        f"{state if state is not None else '(not given)'}")
    rels = []
    summary = lambda checks: {"example": ex.name, "checks": checks, "relations": len(rels),
                              "inconsistent": sum(r.kind == INCONSISTENT for r in rels)}
    if all_states or state is None:
        if state is None and not all_states:
            where = ex.case_file.name if ex.case_file else f"{ex.prefix + '_' if ex.prefix else ''}case.json"
            out(f"  no current state is given for this pair: showing the table for EVERY state of A "
                f"(add \"state\" to {where}, or use --state)")
        solve_all_states(ex.old, ex.new, policy, mode, out=out, relations=rels)
        return summary([])
    results = solve(ex.old, ex.new, state, definition, policy, mode, visualize, images_dir,
                    label=ex.label, title=case.get("title"), out=out, picture=picture, relations=rels)
    checks = []
    for d, p, r, _image in results:
        combo = f"{d}/{p}"
        expected = case.get("expect", {}).get(combo)
        ok = None if expected is None else (_norm(expected) == r.signature())
        checks.append((combo, r.signature(), expected, ok))
        if ok is False:
            out(f"    !! MISMATCH [{combo}]: expected '{_norm(expected)}', got '{r.signature()}'")
    return summary(checks)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("examples", nargs="*",
                    help="examples to run: a name, the beginning or a part of it, or the path of a folder "
                         "(default: all examples)")
    ap.add_argument("--definition", choices=DEFINITIONS, default="all")
    ap.add_argument("--policy", choices=POLICIES, default="all")
    ap.add_argument("--mode", choices=MODES, default="explain")
    ap.add_argument("--visualize", dest="visualize", action="store_true", default=True)
    ap.add_argument("--no-visualize", dest="visualize", action="store_false")
    ap.add_argument("--picture", type=parse_pictures, default=PICTURE_KINDS, metavar="KINDS",
                    help="all (default) or a comma separated list of: separate, combined, grid")
    ap.add_argument("--all-states", action="store_true",
                    help="for every example: table strong | simple | existence for all states of A (no pictures)")
    ap.add_argument("--state", default=None, metavar="STATE",
                    help="current state of A for the pairs whose case file does not name one")
    ap.add_argument("--no-install", action="store_true",
                    help="do not install missing Python packages automatically")
    ap.add_argument("--examples-dir", default=str(EXAMPLES_DIR))
    ap.add_argument("--images-dir", default=str(IMAGES_DIR))
    args = ap.parse_args(argv)
    if args.visualize and not args.all_states:      # the packages are only needed for pictures
        environment.ensure_requirements(skip=True if args.no_install else None)

    try:
        chosen, problems = select_examples(args.examples, args.examples_dir)
        for text in problems:
            print(f"warning: {text}", file=sys.stderr)
        if not chosen:
            raise ValueError(f"no examples found in {args.examples_dir}: look for pairs of files named "
                             "<name>_old.<ext> and <name>_new.<ext> (or old.<ext> and new.<ext>)")
        runs = [run_one_example(ex, args.definition, args.policy, args.mode, args.visualize,
                                args.examples_dir, args.images_dir, picture=args.picture,
                                all_states=args.all_states, state=args.state) for ex in chosen]
    except (AutomatonError, ValueError, TooManyHistories) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    checks = [c for run in runs for c in run["checks"] if c[3] is not None]
    bad = [c for c in checks if not c[3]]
    print("=" * 78)
    n_rel, n_bad_rel = sum(r["relations"] for r in runs), sum(r["inconsistent"] for r in runs)
    print(f"{len(runs)} example(s) run; {len(checks) - len(bad)}/{len(checks)} checks against 'expect' passed."
          + (f"  ({len(problems)} warning(s), see above)" if problems else ""))
    if n_rel:
        print(f"relations strong -> simple -> existence: {n_rel - n_bad_rel}/{n_rel} comparisons consistent "
              "(strong UNIQUE p => simple UNIQUE p => p is a candidate of existence).")
    return 1 if (bad or n_bad_rel) else 0


if __name__ == "__main__":
    sys.exit(main())
