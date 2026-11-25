#!/usr/bin/env python3
"""Run all the examples from the folder ``examples/``.

    python run_examples.py                     # every example, everything (all criteria, policies, pictures)
    python run_examples.py 02 cascade          # only the examples whose folder name / path matches
    python run_examples.py --folder_name 02_c03_parity  # exact folder name (all matching paths)
    python run_examples.py --visualize grid    # the same options as map_state.py
    python run_examples.py --all-states        # the table for all states of A instead of one state

An example is a folder with exactly three files:
    <name>_old.<ext>    the old automaton A
    <name>_new.<ext>    the new automaton B
    case.json           the description (see casefile.py); only "current_state_in_old_automaton" is required
Folders may be nested to any depth: the program goes down to the folders that hold these files.
A wrong example (an empty or invalid case.json, a missing or a doubled file, an empty folder, ...) is an
error: all such problems are listed and nothing is run.

The results are saved to  images/<the same path as in examples/>/  :
the pictures and the text report  <folder>__report.txt  (or <folder>__all_states.txt).
Exit code: 0 all good, 1 an expectation of a case.json failed (or an inconsistency was found), 2 error.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import environment
from automaton import AutomatonError
from casefile import CaseError, discover_examples, load_case, select_examples
from formats import FORMATS
from map_state import (DEFINITIONS, MODES, PICTURE_KINDS, POLICIES, Tee, add_limit_option, parse_visualize,
                       solve, solve_all_states)
from mapping import TooManyHistories

ROOT = Path(__file__).resolve().parent
EXAMPLES_DIR = ROOT / "examples"
IMAGES_DIR = ROOT / "images"


def run_example(example, images_root, args, out=print):
    """Run one example folder.  Returns (Solved, report text); raises on errors in the example."""
    case = load_case(example.case)
    for w in case.warnings:
        out(f"warning: {w}")
    folder = Path(images_root) / example.rel
    label = example.path.name
    tee = Tee(out)
    if args.all_states:
        solved = solve_all_states(example.old, example.new, args.definition, args.mode, args.policy,
                                  args.fmt, out=tee, title=case.title or None,
                                  max_simple_nodes=args.max_simple_nodes)
        report = folder / f"{label}__all_states.txt"
    else:
        solved = solve(example.old, example.new, case.state, args.definition, args.mode, args.policy,
                       args.visualize, folder, label=label, fmt=args.fmt, out=tee, case=case,
                       max_simple_nodes=args.max_simple_nodes)
        report = folder / f"{label}__report.txt"
    folder.mkdir(parents=True, exist_ok=True)
    report.write_text(tee.text(), encoding="utf-8")
    return solved


def main(argv=None) -> int:
    try:
        sys.stdout.reconfigure(errors="replace")
        sys.stderr.reconfigure(errors="replace")
    except (AttributeError, ValueError):
        pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("filters", nargs="*", metavar="EXAMPLE",
                    help="run only the examples whose path or folder name matches (default: all)")
    ap.add_argument("--folder_name", "--folder-name", dest="folder_name", metavar="NAME_OR_PATH",
                    help="run examples in folders matching this name or path (default: all)")
    ap.add_argument("--definition", choices=list(DEFINITIONS), default="all")
    ap.add_argument("--mode", choices=list(MODES), default="all")
    ap.add_argument("--policy", choices=list(POLICIES), default="all")
    ap.add_argument("--visualize", type=parse_visualize, default=PICTURE_KINDS, metavar="KINDS",
                    help="all (default), none, or a comma separated list of: separate, combined, grid")
    ap.add_argument("--format", choices=FORMATS, default="auto", dest="fmt")
    ap.add_argument("--all-states", action="store_true", help="table for all states of A instead of one state")
    ap.add_argument("--examples-dir", default=str(EXAMPLES_DIR), help="folder with the examples")
    ap.add_argument("--images-dir", default=str(IMAGES_DIR), help="folder for the results")
    ap.add_argument("--no-install", action="store_true", help="do not install missing Python packages")
    add_limit_option(ap)
    args = ap.parse_args(argv)
    if args.all_states:
        args.visualize = ()

    environment.ensure_requirements(skip=True if args.no_install else None)    # before every run
    try:
        examples, errors = discover_examples(args.examples_dir)
        if errors:
            print(f"error: {len(errors)} problem(s) in {args.examples_dir}:", file=sys.stderr)
            for e in errors:
                print(f"  - {e}", file=sys.stderr)
            return 2
        if not examples:
            print(f"error: no examples found in {args.examples_dir}", file=sys.stderr)
            return 2
        if args.folder_name is not None:
            folder_filter = args.folder_name.replace("\\", "/").strip("/")
            if not folder_filter:
                raise CaseError("--folder_name needs a non-empty folder name or path")
            root_name = Path(args.examples_dir).name
            root_prefix = root_name + "/"
            if folder_filter.lower().startswith(root_prefix.lower()):
                folder_filter = folder_filter[len(root_prefix):]
            exact_name = [ex for ex in examples if ex.path.name == folder_filter]
            if exact_name and "/" not in folder_filter:
                examples = exact_name
            else:
                examples = select_examples(examples, [folder_filter])
        examples = select_examples(examples, args.filters)
    except CaseError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2

    failed, errored, checked, passed = [], [], 0, 0
    for i, ex in enumerate(examples, 1):
        print(f"\n######## [{i}/{len(examples)}] {ex.rel.as_posix()}")
        try:
            solved = run_example(ex, args.images_dir, args)
        except (AutomatonError, CaseError, ValueError, TooManyHistories) as e:
            print(f"error in {ex.rel.as_posix()}: {e}", file=sys.stderr)
            errored.append(ex.rel.as_posix())
            continue
        checked += len(solved.checks)
        passed += sum(c.ok for c in solved.checks)
        if not solved.ok:
            failed.append(ex.rel.as_posix())

    print("\n" + "=" * 78)
    print(f"{len(examples)} example(s): {len(examples) - len(failed) - len(errored)} ok, "
          f"{len(failed)} with mismatches, {len(errored)} with errors; "
          f"expectations passed: {passed}/{checked}")
    for name in failed:
        print(f"  MISMATCH: {name}")
    for name in errored:
        print(f"  ERROR   : {name}")
    if not args.all_states:
        print(f"results are in: {Path(args.images_dir)}")
    return 2 if errored else (1 if failed else 0)


if __name__ == "__main__":
    sys.exit(main())
