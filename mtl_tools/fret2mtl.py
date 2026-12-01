#!/usr/bin/env python3
"""fret2mtl - take the MTL formulas out of a FRET requirements export (.json) and write them to a text file
in the standard MTL notation (see mtl_printer.py); the result is the input of ``mtl2aut.py``.

    python fret2mtl.py fretRequirements.json                      # -> fretRequirements.mtl  (all requirements)
    python fret2mtl.py fretRequirements.json --select R1_0 -o R1_0.mtl
    python fret2mtl.py fretRequirements.json --split out_dir/     # one file per requirement
    python fret2mtl.py fretRequirements.json --list               # what is in the file

Which field?  A FRET requirement carries several formalisations in ``semantics``:

    ftExpanded       future-time MTL over FINITE traces: ``LAST`` marks the last step, bounds are numeric [0,5]   <- default
    ft               the same with the bounds as written in the requirement: F[<=5], F[<5]
    ftInfAUExpanded  future-time MTL for INFINITE traces (no LAST): the shortest and most readable one
    ptExpanded, pt   PAST-time MTL (H, O[a,b], S, Y, Z): the value at the last step of the trace read so far; the
                     natural form for runtime monitors.  On finite traces it defines the same automaton as ftExpanded.
    pctl, CoCoSpecCode   probabilistic CTL and Lustre code (not MTL, not used)

``--field auto`` (default) takes ftExpanded, then ft, then ftInfAUExpanded; ``--field past`` takes ptExpanded, then pt;
``--field NAME`` forces one.
A parent requirement (``semantics`` is a list of sentences) gets the conjunction of its children's formulas.
Only the JSON layout is used; nothing of FRET itself is needed.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import mtl_formula as mf
from mtl_parser import ParseError, parse
from mtl_printer import to_text

FIELDS = ("ftExpanded", "ft", "ftInfAUExpanded")          # future time, tried in this order by --field auto
PAST_FIELDS = ("ptExpanded", "pt")                       # past time, tried in this order by --field past
UNSUPPORTED = ("pctl", "CoCoSpecCode")
HEADER = ("# MTL formulas, discrete time (1 step = 1 time unit), finite traces.\n"
          "# Future time (read at the first step): X X[!] F G U R W M, F[a,b] G[a,b] a U[a,b] b a R[a,b] b, LAST\n"
          "# Past time (the value at the last step of the trace read so far): Y Z O[a,b] H[a,b] a S b, FIRST\n"
          "# Boolean: ! & | -> <-> xor, true false.  One formula per line, optionally  id: formula.  Read by mtl2aut.py.")


class FretError(ValueError):
    pass


def load_requirements(path: Path) -> list:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError as e:
        raise FretError(f"{path}: invalid JSON: {e}") from e
    if isinstance(data, dict):
        for key in ("requirements", "reqs", "items"):
            if isinstance(data.get(key), list):
                data = data[key]
                break
        else:
            data = [data]
    if not isinstance(data, list) or not all(isinstance(r, dict) for r in data):
        raise FretError(f"{path}: expected a JSON list of requirement objects")
    for r in data:
        if not r.get("reqid"):
            raise FretError(f"{path}: a requirement without 'reqid': {str(r)[:80]}")
    return data


def formula_text(req: dict, field: str):
    """(field_used, text) of the formula of a requirement, or (None, None) if it has none."""
    sem = req.get("semantics")
    if not isinstance(sem, dict):
        return None, None
    tried = FIELDS if field == "auto" else PAST_FIELDS if field == "past" else (field,)
    for f in tried:
        v = sem.get(f)
        if isinstance(v, str) and v.strip():
            return f, v.strip()
    return None, None


def one_line(text: str) -> str:
    return " ".join(str(text).split())


def collect(reqs, field, select, parents, next_weak, simplify):
    """[(id, Node, field_used, fulltext, kind)] in file order."""
    by_id = {r["reqid"]: r for r in reqs}
    children: dict = {}
    for r in reqs:
        if r.get("parent_reqid"):
            children.setdefault(r["parent_reqid"], []).append(r["reqid"])
    cache: dict = {}
    warnings: list = []

    def build(rid):
        if rid in cache:
            return cache[rid]
        r = by_id[rid]
        used, text = formula_text(r, field)
        res = None
        if text is not None:
            try:
                node = parse(text, next_weak=next_weak)
            except ParseError as e:
                raise FretError(f"{rid}: cannot parse the {used} formula: {e}") from e
            res = (node, used, "formula")
        elif rid in children and parents == "conj":
            parts = [build(c) for c in children[rid]]
            parts = [p for p in parts if p is not None]
            if parts:
                used = ",".join(sorted({p[1] for p in parts}))
                res = (mf.And(*[p[0] for p in parts]), used, "conjunction of " + ", ".join(
                    c for c in children[rid] if cache.get(c) is not None))
        if res is None:
            why = "no formula in " + (f"field {field!r}" if field not in ("auto", "past") else
                                      "/".join(FIELDS if field == "auto" else PAST_FIELDS))
            if isinstance(r.get("semantics"), dict) and any(k in r["semantics"] for k in UNSUPPORTED):
                why += " (the other fields present are not MTL)"
            warnings.append(f"{rid}: skipped, {why}")
        cache[rid] = res
        return res

    out = []
    for r in reqs:
        rid = r["reqid"]
        if select and rid not in select:
            continue
        if rid in children and parents == "skip" and not formula_text(r, field)[1]:
            continue
        res = build(rid)
        if res is not None:
            node = mf.rewrite_last_release(res[0]) if simplify else res[0]
            out.append((rid, node, res[1], r.get("fulltext", ""), res[2]))
    if select:
        for s in select:
            if s not in by_id:
                warnings.append(f"{s}: no such requirement in the file")
    return out, warnings


def render(items, source: str, field: str) -> str:
    lines = [f"# generated by fret2mtl.py from {source}   (field: {field})", HEADER, ""]
    for rid, node, used, fulltext, kind in items:
        lines.append(f"# {rid}  [{used}{'; ' + kind if kind != 'formula' else ''}]  {one_line(fulltext)}")
        lines.append(f"{rid}: {to_text(node)}")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Extract MTL formulas from a FRET requirements JSON export.")
    ap.add_argument("json", help="FRET requirements export (.json)")
    ap.add_argument("-o", "--output", help="output file (default: <json name>.mtl next to the input); '-' = stdout")
    ap.add_argument("--split", metavar="DIR", help="write one <reqid>.mtl file per requirement into DIR")
    ap.add_argument("--select", nargs="+", metavar="REQID", help="only these requirements")
    ap.add_argument("--field", default="auto", choices=("auto", "past") + FIELDS + PAST_FIELDS,
                    help="which formalisation to take: auto = ftExpanded, ft, ftInfAUExpanded (default); "
                         "past = ptExpanded, pt; or a field name")
    ap.add_argument("--parents", choices=("conj", "skip"), default="conj",
                    help="parent requirements: conjunction of the children's formulas (default) or skip them")
    ap.add_argument("--simplify", action="store_true",
                    help="cosmetic rewriting: 'LAST R f' -> 'G f' (equal on finite traces)")
    ap.add_argument("--next", choices=("weak", "strong"), default="weak", dest="next_kind",
                    help="meaning of a plain X in the input: weak (Spot/TLSF convention, default) or strong")
    ap.add_argument("--list", action="store_true", help="list the requirements and the formula fields they have")
    args = ap.parse_args(argv)

    src = Path(args.json)
    try:
        reqs = load_requirements(src)
        if args.list:
            for r in reqs:
                sem = r.get("semantics")
                have = [k for k in FIELDS + PAST_FIELDS + UNSUPPORTED if isinstance(sem, dict) and sem.get(k)]
                kind = "parent" if not isinstance(sem, dict) else "      "
                print(f"{r['reqid']:<12} {kind}  parent={r.get('parent_reqid') or '-':<8} "
                      f"fields={','.join(have) or '-'}")
                print(f"{'':<12}         {one_line(r.get('fulltext', ''))[:110]}")
            return 0
        items, warnings = collect(reqs, args.field, set(args.select or ()), args.parents,
                                  args.next_kind == "weak", args.simplify)
    except FretError as e:
        print(f"fret2mtl: {e}", file=sys.stderr)
        return 2
    for w in warnings:
        print(f"fret2mtl: warning: {w}", file=sys.stderr)
    if not items:
        print("fret2mtl: no formulas found", file=sys.stderr)
        return 2
    for rid, node, *_ in items:                          # the written text must read back as the same formula
        text = to_text(node)
        if to_text(parse(text, next_weak=args.next_kind == "weak")) != text:
            print(f"fret2mtl: internal error: the formula of {rid} does not survive printing", file=sys.stderr)
            return 2

    if args.split:
        outdir = Path(args.split)
        outdir.mkdir(parents=True, exist_ok=True)
        for item in items:
            p = outdir / f"{item[0]}.mtl"
            p.write_text(render([item], src.name, args.field), encoding="utf-8")
            print(f"{item[0]:<8} -> {p}")
        return 0
    text = render(items, src.name, args.field)
    if args.output == "-":
        sys.stdout.write(text)
        return 0
    out = Path(args.output) if args.output else src.with_suffix(".mtl")
    out.write_text(text, encoding="utf-8")
    print(f"{len(items)} formula(s) -> {out}   ({', '.join(i[0] for i in items)})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
