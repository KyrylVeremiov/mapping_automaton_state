#!/usr/bin/env python3
"""Translate two MTL formula files and map the old automaton's start state.

Usage:
    python map_mtl_formulas.py old.mtl new.mtl

Add -all_states to map every old-automaton state in a table.
Add --visualize to save images for every mapping criterion under
images/<old>_to_<new>/, relative to this script.
"""
import argparse
import json
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parent
MTL2AUT = ROOT / "mtl_tools" / "mtl2aut.py"
MAP_STATE = ROOT / "state_mapper" / "map_state.py"


def resolve_input(path):
    path = path.expanduser()
    if path.is_absolute():
        return path.resolve()

    working_directory_path = path.resolve()
    if working_directory_path.is_file():
        return working_directory_path
    return (ROOT / path).resolve()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("old_formula", type=Path, help="old MTL formula file (one formula)")
    parser.add_argument("new_formula", type=Path, help="new MTL formula file (one formula)")
    parser.add_argument(
        "--out-dir",
        type=Path,
        help="automata output directory (default: generated_automata/<old>_to_<new>)",
    )
    parser.add_argument(
        "--images-dir",
        type=Path,
        help="base directory for mapping images (default: images next to this script)",
    )
    parser.add_argument(
        "--visualize",
        action="store_true",
        help="save images for all mapping criteria",
    )
    parser.add_argument(
        "-all_states",
        "--all-states",
        action="store_true",
        help="print a table mapping every state of the old automaton",
    )
    args = parser.parse_args()

    old_formula = resolve_input(args.old_formula)
    new_formula = resolve_input(args.new_formula)
    for path in (old_formula, new_formula):
        if not path.is_file():
            parser.error(f"formula file not found: {path}")
    if old_formula.stem == new_formula.stem:
        parser.error("input files must have different file names (stems)")

    out_dir = (
        args.out_dir.resolve()
        if args.out_dir
        else ROOT / "generated_automata" / f"{old_formula.stem}_to_{new_formula.stem}"
    )
    images_dir = args.images_dir.resolve() if args.images_dir else ROOT / "images"
    out_dir.mkdir(parents=True, exist_ok=True)

    command = [
        sys.executable,
        str(MTL2AUT),
        str(old_formula),
        str(new_formula),
        "-f",
        "json",
        "--out-dir",
        str(out_dir),
    ]
    result = subprocess.run(command, cwd=ROOT)
    if result.returncode:
        return result.returncode

    old_automaton = out_dir / f"{old_formula.stem}.json"
    new_automaton = out_dir / f"{new_formula.stem}.json"
    if not old_automaton.is_file() or not new_automaton.is_file():
        parser.error(
            "expected one formula per input file; generated automata were not found "
            f"in {out_dir}"
        )

    if args.all_states:
        print(f"Mapping all states from {old_automaton.name} to {new_automaton.name}", flush=True)
        map_command = [
            sys.executable,
            str(MAP_STATE),
            str(old_automaton),
            str(new_automaton),
            "--all-states",
            "--no-install",
        ]
        return subprocess.run(map_command, cwd=ROOT).returncode

    try:
        data = json.loads(old_automaton.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        parser.error(f"cannot read generated automaton {old_automaton}: {exc}")

    state = data.get("start")
    if not isinstance(state, str) or state not in data.get("states", []):
        parser.error(f"generated automaton has no valid start state: {old_automaton}")

    print(f"Mapping state {state!r} from {old_automaton.name} to {new_automaton.name}")
    map_command = [
        sys.executable,
        str(MAP_STATE),
        str(old_automaton),
        str(new_automaton),
        state,
        "--visualize",
        "all" if args.visualize else "none",
    ]
    if args.visualize:
        map_command.extend(["--images-dir", str(images_dir)])
    else:
        map_command.append("--no-install")
    return subprocess.run(map_command, cwd=ROOT).returncode


if __name__ == "__main__":
    sys.exit(main())
