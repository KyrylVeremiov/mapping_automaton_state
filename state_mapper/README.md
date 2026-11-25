# state_mapper

Given an **old** automaton A, a **new** automaton B and a state `q` of A, find the state `p` of B that
corresponds to `q` - or explain why there is none. Every answer comes with **witness words** (shortest
histories) and with pictures.

This is the implementation of the formal text (`17_11_new_existence_curr.tex`): four criteria, two
policies, and the cascade of the criteria.

## Quick start

```
python map_state.py old.json new.json S2             # one state of A
python map_state.py old.json new.json case.json      # state, title and expectations from a case file
python map_state.py old.json new.json --all-states   # a table for all states of A (no pictures)
python map_state.py --check-env                      # what is installed (Python, packages, Graphviz)
python run_examples.py                               # every example from the folder examples/
python run_examples.py --folder_name 02_c03_parity   # only examples in folders with this exact name
python tests/run_tests.py                            # the tests
```

Python 3.8 or newer. Pictures need Graphviz (the `dot` program). Python packages are installed
automatically (see *Environment*).

## Options

| option | values | meaning |
|---|---|---|
| `--definition` | `strong` \| `simple` \| `all` | **strong**: all histories (cycles allowed). **simple**: only simple histories (the run of A visits no state twice) |
| `--mode` | `existence` \| `every` \| `all` | **every**: all considered histories must lead B to one state, a history on which B gets stuck gives STUCK. **existence**: stuck histories are ignored, the others must agree |
| `--policy` | `strict` \| `lenient` \| `all` | a letter without a transition. **strict**: the automaton gets stuck (STUCK). **lenient**: the letter is skipped, the state does not change |
| `--visualize` | `separate` \| `combined` \| `grid` \| `all` \| `none` (or a list: `separate,grid`) | pictures, see below |
| `--format` | `auto` \| `aut` \| `json` \| `dot` \| `gv` \| `jff` \| `xml` \| `att` \| `fsm` \| `fst` | file format, detected automatically by default |
| `--all-states` | | instead of one state: a table for all states of A, all selected criteria side by side (STATE is not needed, no pictures) |
| `--check-env` | | prints what is installed (Python, packages, versions, Graphviz) |
| `--no-install` | | do not install missing Python packages automatically |
| `--images-dir` | folder | where the pictures go (default `images`) |
| `--max-simple-nodes` | `N` (default `2000000`; `0` = no limit) | limit of the search nodes of **one** enumeration of simple histories (one state and one policy; with `--all-states` the whole enumeration of a policy). A search that exceeds it stops with an error; the strong criteria are not affected |

The default is `--definition all --mode all --policy all --visualize all`, i.e. 4 criteria x 2 policies = 8 modes.

`definition` x `mode` give the four **criteria**: `strong_every`, `simple_every`, `strong_existence`,
`simple_existence` (this is also the order of the cascade, from the strongest guarantee to the weakest).

## What is computed

* `Cand(q)` - the states of `B` (or "stuck") in which B can be after a word that brings A to `q`;
  `Cand^simple(q)` - the same for words with a simple run of A.
* Outcome of a criterion for a reachable `q`: **UNIQUE `p`** (one candidate), **STUCK** (B gets stuck: on
  some considered history for `every`, on all of them for `existence`), **AMBIGUOUS** (>= 2 candidates).
  A state that cannot be reached in A gives **UNREACHABLE** (no history exists; not to be confused with STUCK).
* **Cascade** (reported when all four criteria are selected): `strong_every` -> `simple_every` ->
  `strong_existence` -> `simple_existence`. The first criterion that gives UNIQUE decides; if none does, the
  outcome of the last one (`simple_existence`) is reported. An unreachable state does not start the cascade.
  All UNIQUE results coincide, so the order decides which criterion (which guarantee) is credited with the state.
  The report also names the **region of the Euler diagram** of the formal text (1-6, or 0 = nobody is UNIQUE)
  and explains why a stronger criterion failed where a weaker one succeeded.
* Facts of the formal text are checked on every run: `C2` is a subset of `C1`, `C3 = C1 \ {stuck}`,
  `C4 = C2 \ {stuck}`; `strong_every` UNIQUE implies that all the others give the same state; `simple_every`
  UNIQUE implies `simple_existence` UNIQUE; if `strong_existence` is UNIQUE, `simple_existence` is UNIQUE or STUCK,
  never AMBIGUOUS; two criteria never give different unique states. A violation is reported as `INCONSISTENT`
  (it would be a bug).
* **Witness words**: for UNIQUE the shortest history; for AMBIGUOUS one shortest history per candidate; for
  STUCK the shortest history on which B gets stuck and the place where it gets stuck; for UNREACHABLE the closed set
  of reachable states. Among equally short words the lexicographically smallest is taken.

Algorithms: `strong` is a breadth-first search in the product of A and B completed with a sink (at most
`|Q_A|(|Q_B|+1)` pairs, polynomial). `simple` enumerates all simple runs of A depth-first; it is exponential in
the worst case (the problem is coNP-complete), so the enumeration has a **limit of search nodes**, set with
`--max-simple-nodes N` (default 2,000,000, which takes a few seconds; `0` = no limit; in Python:
`Mapper(A, B, max_simple_nodes=N)` or the argument of `solve()`). It counts the steps of the search, not seconds, so
the outcome does not depend on the speed of the machine. A search that exceeds the limit stops with an error that
suggests raising the limit, `--definition strong` or a smaller automaton; with `run_examples.py` the example is
reported as an error and the other examples still run.

Accepting/final states are read from files that have them, but ignored: all states of both automata are
admissible (M_A = Q_A, M_B = Q_B), as in the formal text.

## Automata files

A transition label is, in **every** format: a letter, a list `a,b`, `*` (any letter) or `!a` (any letter except
`a`; `!a,b` - except `a` and `b`). One alphabet is used for both automata: the union of the declared and the
encountered letters. Overlapping transitions: explicit letter > `!` > `*`. Two transitions of the same priority
that cover one letter with different targets, and epsilon transitions, are errors. A complete automaton is just
a partial one that is defined everywhere.

| format | extensions | notes |
|---|---|---|
| native | `.aut` | `start: s0`, `alphabet: a b`, `states: ...`, lines `s0 -a,b-> s1`; `#` comments |
| JSON | `.json` | `{"start": "S0", "transitions": [["S0","a","S1"], ...]}`; also dict style `{"initial_state": .., "input_symbols": [..], "transitions": {"q0": {"a": "q1"}}}` and objects `{"from","symbol","to"}` |
| Graphviz | `.dot`, `.gv` | edges with `label`; the start state is the target of an unlabelled arrow from an invisible (`shape=point/none`) node |
| JFLAP / XML | `.jff`, `.xml` | JFLAP finite automata; `.xml` also accepts `<state id=".." initial="true"/>` and `<transition from=".." to=".." label=".."/>` |
| AT&T / OpenFst text | `.att`, `.fsm`, `.fst` | `src dst label [olabel] [weight]`; final states on their own lines; the start state is the state of the first line |

## case.json

Only `current_state_in_old_automaton` is required.

```json
{
  "title": "State mapping: old automaton A -> new automaton B",
  "description": "Example description",
  "current_state_in_old_automaton": "S2",
  "expect": {
    "strong_every/strict":  {"verdict": "AMBIGUOUS", "possible_states": ["e", "s2"]},
    "simple_every/lenient": {"verdict": "UNIQUE",    "possible_states": ["s2"]},
    "cascade/strict":       {"verdict": "UNIQUE",    "possible_states": ["s2"], "decided_by": "simple_every"}
  }
}
```

`expect` keys: `<criterion>/<policy>` (8 of them) and `cascade/<policy>`. `verdict`: `UNIQUE`, `AMBIGUOUS`, `STUCK`,
`UNREACHABLE`. `possible_states` is compared as a set for UNIQUE and AMBIGUOUS (it is not compared for STUCK and
UNREACHABLE). Only the modes that were run are checked. A mismatch gives exit code 1. An unknown `expect` key, a bad
verdict, an empty file or a missing required field is an error (exit code 2).

## Examples: `run_examples.py`

`examples/` holds example folders, nested to any depth. The program goes down to the folders that contain the three
files `<name>_old.<ext>`, `<name>_new.<ext>` and `case.json`. A missing, doubled or empty file, an invalid
`case.json` or an empty folder is an error: all problems are listed and nothing is run. Results go to
`images/` with **the same folder structure** (`examples/cascade/16_x` -> `images/cascade/16_x/`).

```
python run_examples.py                      # all examples
python run_examples.py 02 cascade           # only examples whose path or folder name matches
python run_examples.py --folder_name 02_c03_parity  # exact folder name; all matching paths
python run_examples.py --visualize grid     # the options of map_state.py work here too
python run_examples.py --examples-dir DIR --images-dir DIR
```

`--folder_name NAME_OR_PATH` (also `--folder-name NAME_OR_PATH`) runs examples matching a folder name or path.
Paths may be relative to the examples directory or include its name (for example, `examples/discussed_at_meetings`).
If several nested folders have the same name, all of them run. Without this option, the default remains all examples.

The examples in `cascade/` (and some others) realise the six regions of the Euler diagram of the formal text (strict policy): `20_region1_all_unique` -> region 1, `21_region2_stuck_only_on_cycles` -> 2, `02_tricky_ambiguous` (the example of the formal text) -> 3, `15_existence_ignores_stuck` -> 4, `22_region5_only_simple_existence` -> 5, `16_strong_existence_decides` -> 6; `11_merge_split` and `12_simple_exact_search`: nobody gives UNIQUE. The tests check that every region is realised.

`map_state.py` saves to `images/<old>_to_<new>/` (or `images/<folder of case.json>/`) relative to the current folder; the file names contain the state, so several states of one pair do not overwrite each other. `run_examples.py` saves to `images/` next to the script (`--images-dir` changes it); it also writes `<folder>__report.txt` (or `<folder>__all_states.txt` with `--all-states`) for every example.

## Pictures

File names: `<label>__<criterion>_<policy>.png` (separate), `<label>__all.png` (combined), `<label>__grid.png`;
`<label>__report.txt` is the text output. A selection that is not "everything" gets its own names, e.g.
`<label>__grid_simple_every+simple_existence_strict+lenient.png`.

* **separate** - one picture per mode: A (current state gold) above, B below, thick coloured paths are the
  witness histories, grey parts lie on no history, a red box is "B gets stuck", a dashed self-loop is a skipped letter.
* **combined** - one picture with the paths of all modes; every correspondence arrow is labelled with the modes
  that produce it; a table at the top lists all results and the cascade.
* **grid** - one table of pictures: a 2x2 block (rows `strong`/`simple`, columns `every`/`existence`) for
  `strict` and, next to it, the same 2x2 block for `lenient`. Needs Pillow.

With a single selected mode only its own picture is made.

## Environment

* Python packages (`requirements.txt`, currently Pillow) are checked before every run and installed with pip when
  missing or too old. If a normal installation is impossible (no permission, an "externally managed" system
  Python), they are installed into the folder `.vendor` inside the project and used from there; the system is not
  touched. If the installation fails the program still works; only the table picture (`grid`) is skipped, with a
  message that says what to do. `--no-install` or `STATE_MAPPER_SKIP_INSTALL=1` switches the installation off.
* Graphviz (`dot`) is searched in `GRAPHVIZ_DOT`, the `PATH`, and the standard install folders (Windows:
  `C:\Program Files\Graphviz*\bin`, `Program Files (x86)`, `%LOCALAPPDATA%\Programs`, Chocolatey, Scoop; macOS and
  Linux: Homebrew, MacPorts, `/usr/bin`). It is a program, not a Python package, so it is never installed
  silently; if it is missing the message says how to install it and the `.dot` source of each picture is saved.
* `python map_state.py --check-env` shows the result of all these checks.

## Exit codes

`0` everything is fine - `1` an `expect` of a case file failed or an inconsistency was found - `2` an error
(bad input, missing files, ...).

## Files

```
map_state.py     command line, solve(), the table for all states
run_examples.py  the examples runner
mapping.py       algorithms: strong (product), simple (DFS), the four criteria, cascade, consistency checks
automaton.py     partial DFAs, labels (letter, a,b, *, !a), determinism
formats.py       readers: aut, json, dot/gv, jff/xml, att/fsm/fst
casefile.py      case.json validation, example folders, expectations
report.py        text reports with witness words
visualize.py     pictures (separate, combined, grid)
environment.py   packages, Graphviz detection, --check-env
tests/run_tests.py   tests (a brute-force check of the algorithms against enumeration of words)
examples/        the examples (this layout is also the layout of the results)
```
