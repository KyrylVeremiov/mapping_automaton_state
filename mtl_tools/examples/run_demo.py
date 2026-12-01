#!/usr/bin/env python3
"""Demo of the whole pipeline on the example requirements.

    FRET json  --fret2mtl-->  .mtl formula  --mtl2aut-->  automaton (.dot/.aut/.json)  --state_mapper-->  state mapping

The "old" requirement R1_0 says "open within 5 seconds", the "new" one (fretRequirements_new.json) says "within 7
seconds".  The runtime-verification route is used: the PAST-time formula (ptExpanded) -> an automaton over the atomic
alphabet {ask, open, underdressed, tick}.  Both automata are built in ONE mtl2aut run, so they share the alphabet.
Everything is written to out/.  If the folder of state_mapper is found (STATE_MAPPER_DIR or a sibling folder), its
map_state.py is run as well.
"""
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
OUT = HERE / "out"
OUT.mkdir(exist_ok=True)


def run(*args, **kw):
    print("$", " ".join(str(a) for a in args))
    r = subprocess.run([sys.executable, *map(str, args)], capture_output=True, text=True, **kw)
    sys.stdout.write(r.stdout)
    sys.stderr.write(r.stderr)
    if r.returncode:
        sys.exit(r.returncode)
    return r


# 1. FRET json -> formulas: all requirements (future-time ftExpanded and past-time ptExpanded), then R1_0 old / new
run(ROOT / "fret2mtl.py", HERE / "fretRequirements.json", "-o", OUT / "fretRequirements.mtl")
run(ROOT / "fret2mtl.py", HERE / "fretRequirements.json", "--field", "past", "-o", OUT / "fretRequirements_pt.mtl")
run(ROOT / "fret2mtl.py", HERE / "fretRequirements.json", "--field", "past", "--select", "R1_0", "-o", OUT / "R1_0_old.mtl")
run(ROOT / "fret2mtl.py", HERE / "fretRequirements_new.json", "--field", "past", "--select", "R1_0", "-o", OUT / "R1_0_new.mtl")

# 2. formulas -> automata (dot is the primary format, the alphabet is atomic); one run = one shared alphabet
run(ROOT / "mtl2aut.py", OUT / "R1_0_old.mtl", OUT / "R1_0_new.mtl", "-f", "dot,aut,json")
run(ROOT / "mtl2aut.py", OUT / "fretRequirements_pt.mtl", "-f", "dot,aut", "-q")      # all requirements, past time
run(ROOT / "mtl2aut.py", OUT / "fretRequirements.mtl", "-f", "dot", "-q")             # ... and future time: same automata

# 3. pictures (optional: needs Graphviz)
for name in ("R1_0_old", "R1_0_new"):
    try:
        subprocess.run(["dot", "-Tpng", str(OUT / f"{name}.dot"), "-o", str(OUT / f"{name}.png")], check=True)
        print(f"drew {OUT / (name + '.png')}")
    except (OSError, subprocess.CalledProcessError):
        print("Graphviz 'dot' not found: no pictures")
        break

# 4. state mapping with state_mapper, if it is there
cands = [os.environ.get("STATE_MAPPER_DIR", ""), ROOT.parent / "state_mapper",
         ROOT.parent / "mapping_automaton_state" / "state_mapper"]
sm = next((Path(c) for c in cands if c and (Path(c) / "map_state.py").exists()), None)
if sm:
    r = run(sm / "map_state.py", OUT / "R1_0_old.dot", OUT / "R1_0_new.dot", "--all-states",
            "--visualize", "none", "--no-install", cwd=str(sm))
    (OUT / "state_mapping.txt").write_text(r.stdout, encoding="utf-8")
else:
    print("state_mapper not found (set STATE_MAPPER_DIR): skipping the state mapping step")
