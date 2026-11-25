#!/usr/bin/env python3
"""Find the state of the NEW automaton B that corresponds to a state of the OLD automaton A.

    python map_state.py OLD NEW STATE [options]         # one state of A
    python map_state.py OLD NEW case.json [options]     # the state (and title, expectations) from a case file
    python map_state.py OLD NEW --all-states [options]  # every state of A, all criteria side by side
    python map_state.py --check-env                     # what is installed (Python, packages, Graphviz)
    python run_examples.py                              # all examples from the folder examples/

Four criteria = definition x mode, each under two policies:
  --definition strong | simple | all      strong: all histories (cycles allowed)
                                          simple: only simple histories (no repeated state of A)
  --mode       existence | every | all    every: all the considered histories must lead B to one state, a
                                                 history on which B gets stuck gives STUCK
                                          existence: stuck histories are ignored, the others must agree
  --policy     strict | lenient | all     what to do with a letter that has no transition.
                                          strict: the automaton gets stuck (STUCK)
                                          lenient: the letter is skipped, the state does not change
  --visualize  separate | combined | grid | all   (several kinds: separate,grid; none: no pictures)
                  separate  one picture per mode
                  combined  ONE picture with all the paths of all modes
                  grid      ONE table of pictures: a 2x2 block (strong/simple x existence/every) for
                            strict and next to it a 2x2 block for lenient
  --format     auto | aut | json | dot | gv | jff | xml | att | fsm | fst   (default: detected)
  --all-states instead of one state: a table for all states of A (STATE is not needed, no pictures)
  --check-env  prints what is installed (Python, packages, versions, Graphviz) and exits
  --max-simple-nodes N   limit of the search nodes of ONE enumeration of simple histories (default 2000000,
               0 = no limit); the simple criteria are exponential in the worst case, and a search that
               exceeds the limit stops with an error instead of running for ever
The default is  --definition all --mode all --policy all --visualize all.
With all four criteria the CASCADE strong_every -> simple_every -> strong_existence -> simple_existence is
reported as well: the first criterion that gives UNIQUE decides.

Answers: UNIQUE <p> | AMBIGUOUS <candidates> | STUCK | UNREACHABLE.  Every answer comes with witness words.
Pictures go to  images/<old>_to_<new>/  (or  images/<folder of case.json>/).
"""
from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

import environment
import visualize
from automaton import AutomatonError, load_pair
from casefile import CaseError, check_expectations, load_case
from formats import FORMATS
from mapping import (CASCADE_ORDER, DEFAULT_MAX_SIMPLE_NODES, DEFINITION_NAMES, MODE_NAMES, POLICY_NAMES, Mapper,
                     TooManyHistories, check_relations, criterion_name, run_cascade)
from report import format_cascade, format_result, format_state_table, format_summary

DEFINITIONS = {"strong": ["strong"], "simple": ["simple"], "all": list(DEFINITION_NAMES)}
MODES = {"existence": ["existence"], "every": ["every"], "all": list(MODE_NAMES)}
POLICIES = {"strict": ["strict"], "lenient": ["lenient"], "all": list(POLICY_NAMES)}
PICTURE_KINDS = ("separate", "combined", "grid")
RULE = "=" * 78


def parse_visualize(text) -> tuple:
    """'all', 'none' or a comma separated list of separate/combined/grid -> tuple of picture kinds."""
    if not isinstance(text, str):
        text = ",".join(text) or "none"
    names = [x.strip().lower() for x in text.split(",") if x.strip()]
    if names == ["none"]:
        return ()
    if "all" in names:
        return PICTURE_KINDS
    bad = [n for n in names if n not in PICTURE_KINDS]
    if bad or not names:
        raise argparse.ArgumentTypeError(
            f"invalid picture kind(s) {bad or [text]}; use all, none, or a comma separated list of "
            f"{', '.join(PICTURE_KINDS)}")
    return tuple(k for k in PICTURE_KINDS if k in names)


def node_limit(text) -> int:
    """argparse type of --max-simple-nodes: an integer >= 0 (0 = no limit); 2_000_000 and 2,000,000 are fine."""
    try:
        value = int(str(text).replace(",", ""))
    except ValueError:
        raise argparse.ArgumentTypeError(f"invalid number {text!r}") from None
    if value < 0:
        raise argparse.ArgumentTypeError("the limit must be >= 0 (0 = no limit)")
    return value


def add_limit_option(ap) -> None:
    ap.add_argument("--max-simple-nodes", type=node_limit, default=DEFAULT_MAX_SIMPLE_NODES, metavar="N",
                    help="limit of the search nodes of one enumeration of simple histories "
                         f"(default {DEFAULT_MAX_SIMPLE_NODES}; 0 = no limit)")


def combos(definition="all", mode="all", policy="all") -> list:
    """[(definition, mode, policy)] for the selection, grouped by policy, in cascade order."""
    return [(d, m, p) for p in POLICIES[policy] for (d, m) in CASCADE_ORDER
            if d in DEFINITIONS[definition] and m in MODES[mode]]


def _safe(name: str) -> str:
    """A state name made safe for a file name."""
    return re.sub(r"[^\w.\-]+", "_", str(name)).strip("_") or "state"


class Tee:
    """print() that also remembers the lines (they are saved to report.txt)."""

    def __init__(self, out=print):
        self.out, self.lines = out, []

    def __call__(self, text=""):
        self.lines.append(str(text))
        self.out(text)

    def text(self) -> str:
        return "\n".join(self.lines) + "\n"


@dataclass
class Solved:
    A: object
    B: object
    state: str
    results: dict = field(default_factory=dict)        # (definition, mode, policy) -> Result
    cascades: dict = field(default_factory=dict)       # policy -> Cascade
    problems: list = field(default_factory=list)       # violated facts of the formal text (bugs)
    checks: list = field(default_factory=list)         # casefile.Check
    images: list = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems and all(c.ok for c in self.checks)


def _header(out, A, B, old_path, new_path, state, title, description):
    out(RULE)
    out(title or "State mapping: old automaton A -> new automaton B")
    if description:
        out(f"  {description}")
    out(f"  old: {Path(old_path).name} ({len(A.states)} states, start '{A.start}')   "
        f"new: {Path(new_path).name} ({len(B.states)} states, start '{B.start}')")
    out(f"  alphabet: {' '.join(A.sigma)}" + (f"   |   current state of A: {state}" if state is not None else ""))
    if A.declared_accepting or B.declared_accepting:
        out("  note: accepting/final states declared in the files are ignored: every state is admissible "
            "(M_A = Q_A, M_B = Q_B)")


def solve(old_path, new_path, state, definition="all", mode="all", policy="all", visualize_="all",
          images_dir="images", label=None, title=None, description=None, fmt="auto", out=print,
          case=None, max_simple_nodes=DEFAULT_MAX_SIMPLE_NODES) -> Solved:
    """Run the selected criteria and policies for one state; print the results; make the pictures.

    visualize_: 'all', 'none' or a comma separated list of separate / combined / grid (or a tuple of kinds).
    case      : casefile.Case; its expectations are checked (title / description may come from it too).
    max_simple_nodes: limit of the search nodes of one enumeration of simple histories (0 = no limit).
    With a single selected mode only its own picture is made."""
    A, B = load_pair(old_path, new_path, fmt)
    selection = combos(definition, mode, policy)
    kinds = parse_visualize(visualize_)
    label = label or f"{Path(old_path).stem}_to_{Path(new_path).stem}_{_safe(state)}"
    if case is not None:
        title, description = title or case.title, description or case.description
    if state not in A.states:
        raise ValueError(f"state '{state}' does not exist in the old automaton (states: {', '.join(A.states)})")
    mapper = Mapper(A, B, max_simple_nodes)
    solved = Solved(A, B, state)
    _header(out, A, B, old_path, new_path, state, title, description)

    for d, m, p in selection:
        r = mapper.analyze(state, d, m, p)
        solved.results[(d, m, p)] = r
        out("-" * 78)
        out(format_result(r, A, B))
    out("-" * 78)

    for p in POLICIES[policy]:                                   # relations and the cascade, per policy
        per = {(d, m): r for (d, m, pp), r in solved.results.items() if pp == p}
        solved.problems += [f"[{p}] {msg}" for msg in check_relations(per)]
        if all(dm in per for dm in CASCADE_ORDER):
            solved.cascades[p] = run_cascade(per, p)
            out(format_cascade(solved.cascades[p]))
    if solved.cascades:
        out("")
    for msg in solved.problems:
        out(f"INCONSISTENT (this is a bug): {msg}")

    out(format_summary(state, solved.results, solved.cascades, POLICIES[policy]))

    if kinds:
        _make_pictures(out, solved, selection, kinds, images_dir, label, title)

    if case is not None and case.expect:
        solved.checks = check_expectations(case, solved.results, solved.cascades)
        out("")
        bad = [c for c in solved.checks if not c.ok]
        out(f"expectations from {case.path.name}: {len(solved.checks) - len(bad)}/{len(solved.checks)} passed")
        for c in bad:
            out(f"  !! MISMATCH [{c.key}]: expected {c.expected}, got {c.actual}")
    return solved


def _make_pictures(out, solved, selection, kinds, images_dir, label, title):
    A, B = solved.A, solved.B
    results = [solved.results[k] for k in selection]
    multi = len(selection) > 1
    warned = set()
    out("")
    out("pictures:")

    def warn(key, message):
        if key not in warned:                        # each kind of problem is reported once
            warned.add(key)
            out(f"    [no image] {message}")

    def attempt(key, make, path, what):
        try:
            make()
            solved.images.append(path)
            out(f"    {what}: {path}")
        except visualize.PillowMissing as e:
            warn("pillow", e)
        except visualize.GraphvizMissing as e:
            warn("dot", e)
        except RuntimeError as e:
            warn("dot-failed", e)

    folder = Path(images_dir)
    everything = len(selection) == len(DEFINITION_NAMES) * len(MODE_NAMES) * len(POLICY_NAMES)
    if not multi or "separate" in kinds:
        for (d, m, p), r in solved.results.items():
            path = folder / f"{label}__{criterion_name(d, m)}_{p}.png"
            attempt("separate", lambda r=r, path=path: visualize.render(A, B, r, path, title=title), path,
                    f"{criterion_name(d, m)}/{p}")
    if multi and "combined" in kinds:
        path = folder / (f"{label}__all.png" if everything else f"{label}__combined_{_selection_name(selection)}.png")
        attempt("combined", lambda: visualize.render_combined(A, B, results, path, title=title,
                                                              cascades=solved.cascades), path,
                "all modes on one picture")
    if multi and "grid" in kinds:
        path = folder / (f"{label}__grid.png" if everything else f"{label}__grid_{_selection_name(selection)}.png")
        attempt("grid", lambda: visualize.render_grid(A, B, results, path, title=title, cascades=solved.cascades),
                path, "table of pictures")


def _selection_name(selection) -> str:
    """'strong_every+simple_every_strict' style name for a selection that is not 'everything'."""
    pols = list(dict.fromkeys(p for _, _, p in selection))
    crits = list(dict.fromkeys(criterion_name(d, m) for d, m, _ in selection))
    return "+".join(crits) + "_" + "+".join(pols)


def solve_all_states(old_path, new_path, definition="all", mode="all", policy="all", fmt="auto", out=print,
                     title=None, max_simple_nodes=DEFAULT_MAX_SIMPLE_NODES) -> Solved:
    """Every state of A at once: all selected criteria side by side (one table per policy)."""
    A, B = load_pair(old_path, new_path, fmt)
    mapper = Mapper(A, B, max_simple_nodes)
    sel = combos(definition, mode, policy)
    criteria = [criterion_name(d, m) for (d, m) in CASCADE_ORDER
                if d in DEFINITIONS[definition] and m in MODES[mode]]
    with_cascade = len(criteria) == len(CASCADE_ORDER)
    solved = Solved(A, B, "")
    _header(out, A, B, old_path, new_path, None, title, "")
    for p in POLICIES[policy]:
        rows = []
        for q in A.states:
            per = {(d, m): mapper.analyze(q, d, m, p, need_live=False) for (d, m, pp) in sel if pp == p}
            casc = run_cascade(per, p) if with_cascade else None
            probs = check_relations(per)
            solved.problems += [f"[{p}] {q}: {x}" for x in probs]
            for (d, m), r in per.items():
                solved.results[(q, d, m, p)] = r
            rows.append((q, per, casc, probs))
        out("")
        out(format_state_table(rows, p, criteria, with_cascade, "A (the old automaton)"))
    return solved


def _positive_exit(solved) -> int:
    return 0 if solved.ok else 1


def main(argv=None) -> int:
    try:                                          # file and state names may contain any character
        sys.stdout.reconfigure(errors="replace")
        sys.stderr.reconfigure(errors="replace")
    except (AttributeError, ValueError):
        pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("old", nargs="?", help="file with the old automaton A")
    ap.add_argument("new", nargs="?", help="file with the new automaton B")
    ap.add_argument("state", nargs="?", metavar="STATE|case.json",
                    help="current state of A, or a case.json file (not needed with --all-states)")
    ap.add_argument("--definition", choices=list(DEFINITIONS), default="all")
    ap.add_argument("--mode", choices=list(MODES), default="all")
    ap.add_argument("--policy", choices=list(POLICIES), default="all")
    ap.add_argument("--visualize", type=parse_visualize, default=PICTURE_KINDS, metavar="KINDS",
                    help="all (default), none, or a comma separated list of: separate, combined, grid")
    ap.add_argument("--format", choices=FORMATS, default="auto", dest="fmt")
    ap.add_argument("--all-states", action="store_true",
                    help="table: every criterion for every state of A (no pictures)")
    ap.add_argument("--check-env", action="store_true",
                    help="print what is installed (Python, packages, Graphviz) and exit")
    ap.add_argument("--no-install", action="store_true",
                    help="do not install missing Python packages automatically")
    ap.add_argument("--images-dir", default="images", help="folder for the pictures (default: images)")
    add_limit_option(ap)
    args = ap.parse_args(argv)

    if args.check_env:
        return 0 if environment.environment_report() else 1
    if not args.old or not args.new:
        ap.error("OLD and NEW automaton files are required")
    if not args.all_states and args.state is None:
        ap.error("STATE (or a case.json file) is required, or use --all-states")
    environment.ensure_requirements(skip=True if args.no_install else None)    # before every run

    try:
        case = None
        if args.state is not None and args.state.lower().endswith(".json"):
            case = load_case(args.state)
        if args.all_states:
            if args.state is not None:
                print("note: STATE is ignored with --all-states", file=sys.stderr)
            solved = solve_all_states(args.old, args.new, args.definition, args.mode, args.policy, args.fmt,
                                      title=case.title if case else None,
                                      max_simple_nodes=args.max_simple_nodes)
            return _positive_exit(solved)
        state = case.state if case else args.state
        if case:
            for w in case.warnings:
                print(f"warning: {w}", file=sys.stderr)
            folder_name = case.path.resolve().parent.name or f"{Path(args.old).stem}_to_{Path(args.new).stem}"
            label = folder_name
        else:
            folder_name = f"{Path(args.old).stem}_to_{Path(args.new).stem}"
            label = f"{folder_name}_{_safe(state)}"
        images_dir = Path(args.images_dir) / folder_name
        tee = Tee()
        solved = solve(args.old, args.new, state, args.definition, args.mode, args.policy, args.visualize,
                       images_dir, label=label, fmt=args.fmt, out=tee, case=case,
                       max_simple_nodes=args.max_simple_nodes)
        if args.visualize:                       # the pictures have a folder: the text report goes there, too
            images_dir.mkdir(parents=True, exist_ok=True)
            (images_dir / f"{label}__report.txt").write_text(tee.text(), encoding="utf-8")
        return _positive_exit(solved)
    except (AutomatonError, CaseError, ValueError, TooManyHistories) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
