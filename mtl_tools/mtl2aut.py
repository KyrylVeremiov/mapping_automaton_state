#!/usr/bin/env python3
"""mtl2aut - translate MTL formulas into deterministic finite automata that ``state_mapper`` reads.

    python mtl2aut.py R1_0.mtl                           # -> R1_0.dot  (Graphviz, the primary format)
    python mtl2aut.py R1_0.mtl -f aut,json               # -> R1_0.aut and R1_0.json
    python mtl2aut.py -e "G (ask -> F[0,5] open)" -o monitor.dot
    python mtl2aut.py old.mtl new.mtl -f aut             # the two automata share one alphabet

Input   a text file with one formula per line (optionally ``id: formula``; ``#`` and ``//`` start comments),
        a .json file with formulas, ``-`` for stdin, or ``-e FORMULA``.  Several notations are understood
        (Spot/TLSF, NuSMV/nuXmv/FRET, words like ``always``, Unicode); the primary one is described in mtl_printer.py.
Time    discrete: one letter = one time step; F[0,5] = "within the next 5 steps".  Traces are finite; ``LAST`` is the
        last step of a trace.  A formula that came from FRET's ``ftExpanded`` field works as it is.
Letters by default ATOMIC: one letter per proposition (ask, underdressed, ... = "this proposition is true in the
        current step") plus ``tick`` that ends a time step; the events between two ticks form the valuation of the
        step, in any order.  Alternative: --alphabet valuations (a letter = the set of true propositions, ``ask+open``,
        2^n letters), one-hot, at-most-one.  Both automata of a comparison must use the same propositions: give all
        formulas in ONE run (or use --aps) so that they get the same alphabet.
Formulas  future-time (FRET ft/ftExpanded: the trace satisfies the formula at its first step) or past-time (FRET
        pt/ptExpanded: the value of the formula at the last step of the trace read so far); decided by the operators,
        or forced with --semantics.
Output  per formula one file per requested format: dot (primary), aut, json, att, jff.  The accepting states
        mark the prefixes that satisfy the formula; a missing transition means "the formula can no longer hold"
        (use --complete to keep an explicit sink state ``dead``).  The states are minimal (Moore).
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

import mtl_formula as mf
from mtl_dfa import TooBig, build_dfa
from mtl_export import EXTENSION, FORMATS, PRIMARY_FORMAT, ExportError, render
from mtl_parser import ParseError, parse, read_formula_texts
from mtl_printer import to_text

_EXT_TO_FORMAT = dict({v: k for k, v in EXTENSION.items()}, **{".gv": "dot"})


def safe(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.+-]", "_", name)


def parse_formats(spec: str) -> list:
    names = [x.strip().lower() for x in spec.split(",") if x.strip()]
    if names == ["all"]:
        return list(FORMATS)
    for n in names:
        if n not in FORMATS:
            raise ValueError(f"unknown format {n!r}; choose from {', '.join(FORMATS)} or 'all'")
    return names or [PRIMARY_FORMAT]


def output_path(args, fmt: str, n_formats: int, stem: str, folder: Path) -> Path:
    """Where to write one format of one formula."""
    if args.output:
        p = Path(args.output)
        if n_formats == 1 and _EXT_TO_FORMAT.get(p.suffix.lower()) == fmt:
            return p                                     # -o name.aut
        return p.with_name(p.name + EXTENSION[fmt])      # -o name  ->  name.dot, name.aut, ...
    return (Path(args.out_dir) if args.out_dir else folder) / (stem + EXTENSION[fmt])


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="MTL formula -> finite automaton (dot, aut, json, att, jff).",
                                 formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    ap.add_argument("inputs", nargs="*", help="formula files (.mtl/.txt/.json) or '-' for stdin")
    ap.add_argument("-e", "--formula", action="append", default=[], metavar="FORMULA",
                    help="a formula given on the command line (repeatable)")
    ap.add_argument("-f", "--format", default=None, metavar="FMT",
                    help="output format(s), comma separated or 'all': dot (default), aut, json, att, jff")
    ap.add_argument("-o", "--output", help="output file (only for a single formula); '-' = stdout")
    ap.add_argument("--out-dir", help="output directory (default: next to the input file, or the current directory)")
    ap.add_argument("--aps", default="", metavar="A,B,..",
                    help="extra atomic propositions of the alphabet (to share one alphabet between separate runs)")
    ap.add_argument("--alphabet", choices=("atomic", "valuations", "all", "one-hot", "at-most-one"), default="atomic",
                    help="atomic (default): a letter per proposition + 'tick' ends a step; valuations: a letter per "
                         "set of true propositions (2^n letters); one-hot / at-most-one: one event per step")
    ap.add_argument("--tick", default="tick", help="name of the end-of-step letter of the atomic alphabet")
    ap.add_argument("--semantics", choices=("auto", "future", "past"), default="auto",
                    help="how to read the formula: from the first step (future-time), from the last step (past-time); "
                         "auto = by its operators")
    ap.add_argument("--complete", action="store_true",
                    help="keep the rejecting sink 'dead' (default: drop it, a violation = no transition)")
    ap.add_argument("--no-minimize", action="store_true", help="skip the minimisation (raw progression states)")
    ap.add_argument("--empty-trace", choices=("dont-care", "reject", "accept"), default="dont-care",
                    help="verdict for the empty trace; dont-care (default) picks the smaller automaton")
    ap.add_argument("--compact", action="store_true",
                    help="write the biggest group of letters of a state as * / !x,y (shorter; needs equal alphabets)")
    ap.add_argument("--next", choices=("weak", "strong"), default="weak", dest="next_kind",
                    help="meaning of a plain X: weak (Spot/TLSF convention, default) or strong")
    ap.add_argument("--last-name", default="LAST", help="name of the last-step proposition (default LAST)")
    ap.add_argument("--empty-letter", default="none", help="name of the letter without true propositions")
    ap.add_argument("--max-states", type=int, default=200000)
    ap.add_argument("--max-letters", type=int, default=4096, help="limit for the valuations alphabet")
    ap.add_argument("--show", action="store_true", help="print the states and transitions")
    ap.add_argument("-q", "--quiet", action="store_true")
    args = ap.parse_args(argv)

    explicit = args.format is not None
    try:
        formats = parse_formats(args.format or PRIMARY_FORMAT)
    except ValueError as e:
        print(f"mtl2aut: {e}", file=sys.stderr)
        return 2
    if args.output and args.output != "-" and not explicit:       # -o name.aut implies the format
        ext = _EXT_TO_FORMAT.get(Path(args.output).suffix.lower())
        if ext:
            formats = [ext]
    # ---- collect formulas: (output stem, id, text, directory)
    entries = []
    for i, text in enumerate(args.formula, 1):
        entries.append(("formula" if len(args.formula) == 1 and not args.inputs else f"formula_{i}",
                        f"formula_{i}", text, Path(".")))
    try:
        for inp in args.inputs:
            found = read_formula_texts(inp)
            base = Path("formula") if inp == "-" else Path(inp)
            for ident, text in found:
                stem = base.stem if len(found) == 1 else f"{base.stem}_{safe(ident)}"
                entries.append((stem, ident, text, base.parent if inp != "-" else Path(".")))
    except (OSError, ValueError) as e:
        print(f"mtl2aut: {e}", file=sys.stderr)
        return 2
    if not entries:
        ap.error("give a formula file or -e FORMULA")

    # ---- parse
    parsed = []
    for stem, ident, text, folder in entries:
        try:
            parsed.append((stem, ident, parse(text, next_weak=args.next_kind == "weak",
                                              last_names=(args.last_name,) + (("last",) if args.last_name == "LAST" else ()))))
        except ParseError as e:
            print(f"mtl2aut: formula {ident!r}: {e}", file=sys.stderr)
            return 2
    # ---- one alphabet for everything: sorted, so that letter names do not depend on the order of appearance
    names = set(x.strip() for x in args.aps.split(",") if x.strip())
    for _, _, node in parsed:
        names.update(mf.atoms(node))
    aps = sorted(names)

    if args.output and (len(parsed) != 1):
        print("mtl2aut: -o works for a single formula only; use --out-dir", file=sys.stderr)
        return 2
    targets = {}
    status = 0
    for (stem, ident, node), (_, _, _, folder) in zip(parsed, entries):
        try:
            dfa = build_dfa(node, aps, name=ident, alphabet=args.alphabet, empty_letter=args.empty_letter,
                            tick=args.tick, semantics=args.semantics, minimize=not args.no_minimize,
                            complete=args.complete, empty_trace=args.empty_trace,
                            max_states=args.max_states, max_letters=args.max_letters)
        except (TooBig, mf.FormulaError) as e:
            print(f"mtl2aut: formula {ident!r}: {e}", file=sys.stderr)
            return 2
        written = []
        for fmt in formats:
            try:
                text = render(dfa, fmt, args.compact)
            except ExportError as e:
                print(f"mtl2aut: {ident}: {fmt}: {e}", file=sys.stderr)
                status = 2
                continue
            if args.output == "-":
                sys.stdout.write(text)
                continue
            p = output_path(args, fmt, len(formats), stem, folder)
            if p in targets and targets[p] != ident:
                print(f"mtl2aut: both {targets[p]!r} and {ident!r} would be written to {p}; "
                      f"rename the input files or use --out-dir", file=sys.stderr)
                return 2
            targets[p] = ident
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text, encoding="utf-8")
            written.append(p)
        if not args.quiet:
            sink = " (complete, with a 'dead' sink)" if args.complete else ""
            print(f"{ident}: {len(aps)} propositions, {len(dfa.letters)} letters ({dfa.alphabet_kind}, "
                  f"{dfa.kind}-time) -> {len(dfa.states)} states, {len(dfa.accepting)} accepting{sink}" + (f" -> {', '.join(map(str, written))}" if written else ""))
            for n in dfa.notes:
                print(f"  note: {n}")
        if args.show:
            print(f"  formula: {to_text(node)}")
            if dfa.invariant:
                print(f"  invariant: {dfa.invariant}")
            for s in dfa.states:
                print(f"  {s}{'*' if s in dfa.accepting else ' '} {dfa.legend(s)}")
                for t, letters in dfa.groups(s):
                    print(f"      -> {t:<6} on {', '.join(letters)}")
    return status


if __name__ == "__main__":
    sys.exit(main())
