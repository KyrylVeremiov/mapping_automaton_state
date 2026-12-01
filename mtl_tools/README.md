# mtl_tools — MTL formula → finite automaton for `state_mapper`

Two small command-line programs (pure Python 3.8+, **no dependencies**, work on Windows/Linux/macOS):

```
FRET requirements (.json) ──fret2mtl.py──▶ formula file (.mtl) ──mtl2aut.py──▶ automaton (.dot / .aut / .json / .att / .jff) ──▶ state_mapper
```

| program | does | knows FRET? |
|---|---|---|
| `mtl2aut.py` | **MTL formula → deterministic finite automaton.** Future-time *or* past-time formulas; reads several formula notations (one is primary), writes several automaton formats (one is primary). | no — fully standalone |
| `fret2mtl.py` | **FRET `.json` → formula file** in the primary notation (future-time `ftExpanded` by default, past-time `ptExpanded` with `--field past`). | only the JSON layout |

Put the folder next to `state_mapper/`; nothing is imported from it (only the tests and `examples/run_demo.py` use it, if they find it).

## Quick start

```bash
# runtime-verification route: past-time formula (pt) -> automaton with atomic letters
python fret2mtl.py examples/fretRequirements.json --field past     # -> examples/fretRequirements.mtl
python mtl2aut.py  examples/fretRequirements.mtl                   # -> one .dot per formula (R1, R1_0, R1_1, R1_2)
python mtl2aut.py  -e "G (ask -> F[0,5] open)" -f aut -o monitor.aut

# old / new version of a requirement, ready for state_mapper (ONE run = one shared alphabet)
python fret2mtl.py fret_old.json --field past --select R1_0 -o R1_0_old.mtl
python fret2mtl.py fret_new.json --field past --select R1_0 -o R1_0_new.mtl
python mtl2aut.py  R1_0_old.mtl R1_0_new.mtl                       # -> R1_0_old.dot, R1_0_new.dot
python ../state_mapper/map_state.py R1_0_old.dot R1_0_new.dot --all-states
```

`python examples/run_demo.py` runs this whole pipeline on the example data (results in `examples/out/`, including
pictures); `python tests/run_tests.py` runs the tests.

## What you get

`R1_0` ("whenever `ask & !underdressed`, `open` within 5 seconds") over the **atomic alphabet** `ask, open, underdressed, tick`:
`s0` = nothing pending, `s1…s5` = "a request is waiting, k time steps elapsed"; `open` at any moment cancels the request; missing the
deadline has no transition (the formula is violated). `m1…m7` are states *inside* a time step. See `examples/out/R1_0_old.png`:

```
s0 -ask-> m1          # ask arrived in this step
m1 -tick-> s1         # the step ended: a request is now waiting (1 step elapsed)
s1 -tick-> s2 -tick-> s3 -tick-> s4 -tick-> s5      # ... 5 steps
s1 -open-> m2         # open arrived: the request is satisfied;  m2 -tick-> s0
s5 -tick->            # (missing) deadline missed
```

## 1. Which field of the FRET file?

| field | what it is | used? |
|---|---|---|
| **`ftExpanded`** | future-time MTL over **finite** traces, `LAST` = last step, numeric bounds `F[0,5]`, release written `V` | **default** (`--field auto`) |
| `ft` | the same, bounds as written in the requirement (`F[<=5]`, `F[<5]`) | fallback (parsed too) |
| `ftInfAUExpanded` | future-time MTL for **infinite** traces, no `LAST`: shortest, `G (c -> F[0,5] open)` | `--field ftInfAUExpanded` |
| **`ptExpanded`**, `pt` | **past-time** MTL (`H`, `O[a,b]`, `S`, `Y`, `Z`): the value at the last step of the history | `--field past` (or by name) |
| `pctl`, `CoCoSpecCode` | probabilistic CTL; Lustre code | no (not MTL) |

For runtime verification the past-time form is the natural one (the verdict is available at every step, nothing is pending).
On finite traces it defines **the same automaton** as `ftExpanded`: for R1_0, R1_1, R1_2 the two automata are identical (checked by the tests,
both alphabets). A parent requirement (`R1`, whose `semantics` is a list of sentences) gets the **conjunction of its children**
(`--parents skip` to omit it).

## 2. Formula formats

**Primary (what `fret2mtl.py` writes):** the ASCII notation shared by Spot, TLSF, NuSMV/nuXmv and FRET with MTL
intervals `[a,b]`. The output is unambiguous (every compound operand of a binary operator is parenthesised).

```
G ((ask & !underdressed) -> ((F[0,5] open) | (F[0,4] LAST)))                      future time
H ((O[5,5] ((ask & !underdressed) & !open)) -> (O[0,4] (FIRST | open)))           past time
! & | -> <-> xor      X (weak next)  X[!] (strong next)  X[n] X[n!]
F G U R W M           F[a,b] G[a,b]  a U[a,b] b  a R[a,b] b    b may be inf        LAST   true false
Y Z O H S T           Y/Z yesterday (strong/weak)  O[a,b] once  H[a,b] historically  a S b since  a T b trigger     FIRST
```

A formula is either future-time or past-time (mixing is rejected). A future-time formula holds on a trace if it holds at the first step;
a past-time formula if it holds at the last step of the trace read so far.

**Also read** (one tolerant parser, no switches needed):

| notation | example |
|---|---|
| FRET / NuSMV / nuXmv | `(LAST V ((ask & (! u)) -> ((F[<=5] o) \| (F[<5] LAST))))`, `(H ((O[=5] c) -> (O[<5] ((Z FALSE) \| o))))` |
| Spot / TLSF / LTLf | `G(a -> F[2:5] b) && X[!] c`, `a <-> b`, `1`, `0` |
| words (RTAMT / PSL flavour) | `always[0,5](a implies eventually[0,3] b)`, `historically(a implies once b)`, `not`, `next`, `since` |
| Unicode / textbook | `□(a → ◇_[0,5] b)`, `G_[0,5] a`, `[](a -> <>_[0,5] b)` |

Intervals: `[a,b] [a:b] [a..b] [a,inf] [a,] [<=b] [<b] [=n] [>=a] [>a] [n]` (integers). A proposition named like an operator or keyword
(`next`, `F`, `H`, `O`, `S`, `Y`, `Z`, `T`, …) is written in quotes: `"H"`.

**Formula files:** text, one formula per line, optional `id: formula`, comments `#` / `//`; or `.json` (a list of strings,
a list of `{"id":…, "formula":…}`, or `{id: formula}`); `-` = stdin; `-e FORMULA` on the command line.

## 3. Automaton formats

| format | `-f` | notes |
|---|---|---|
| **Graphviz DOT** | `dot` (**primary**) | the most widespread way to describe and draw automata (Spot, MONA, LTLf2DFA, JFLAP, libraries); `dot -Tpng` draws it; start = arrow from an invisible point, accepting = double circle |
| native | `aut` | `s0 -ask-> m1` |
| JSON | `json` | `{"start", "transitions": [[src, label, dst]], …}` + the formula and the meaning of every state |
| AT&T / OpenFst | `att` | `src dst label`; not possible for an unsatisfiable formula |
| JFLAP | `jff` | one transition per letter |

All of them are read back by `state_mapper` (checked by the tests, atomic and valuation alphabets). `-f dot,aut` or `-f all` writes several at
once. Every file begins with comments: the formula, the alphabet, and the **meaning of each state** (pending obligation, or a shortest
history that leads to it).

## 4. What exactly the automaton is

* **Time** is discrete: one time step = one time unit; `F[0,5]` / `O[0,5]` = "within 5 steps". (FRET's "5 seconds" is 5 steps; if your
  sampling period differs, scale the bounds.) **Traces are finite**; `LAST` / `FIRST` hold at the last / first step.
* **Letters — atomic by default.** One letter per proposition (`ask`, `underdressed`, … = the *event* "this proposition is true in the
  current step") plus **`tick`**, which ends a time step. The events between two ticks form the valuation of that step, in any
  order, repeats allowed: `ask underdressed tick` is one step with both true; `ask tick underdressed tick` is two steps. The alphabet has
  **n+1 letters** however many propositions there are; propositions that the formula does not mention are self-loops.
  *Why a `tick` is unavoidable:* FRET propositions are conditions that hold **simultaneously** (`ask & underdressed & distressed`);
  without a separator "ask and underdressed in one step" cannot be told from "ask in one step, underdressed in the next". Without it
  (`--alphabet one-hot`, one event = one step) simultaneous conditions are impossible and R1_1/R1_2 degenerate to one state.
* **States.** `s0, s1, …` are the states **between steps** (they are the states of the valuation automaton, same names); `m1, m2, …` are
  **inside a step** (the state before the step + the events seen so far). Accepting states are only the `s…` states ("the history up to the last tick satisfies the formula").
  The price of atomic letters is more states (R1_0: 13 instead of 6).
* **Other alphabets** (`--alphabet`): `valuations` — a letter is the set of true propositions, `ask+open`, `none` = nothing true (2^n letters,
  fewer states: R1_0 has 6); `one-hot` / `at-most-one` — event style, one proposition per step (like your `bc` / `emails` examples).
* **Both automata that are compared must have the same propositions**: in a formula a proposition that is not mentioned is irrelevant,
  in `state_mapper` a letter that an automaton lacks means "forbidden". Give all formulas to one `mtl2aut` run (the alphabet is their union) or add `--aps a,b,c`.
* **Minimal** (Moore) and **trimmed**: the rejecting sink is dropped — "no transition" means "the formula can no longer be satisfied", which
  `state_mapper` reports as STUCK (strict) or skips (lenient). `--complete` keeps an explicit sink `dead`; `--no-minimize` keeps raw states.
* **Empty trace**: its verdict is a convention, so it is a *don't care*: the smaller automaton is chosen (usually the start state then coincides
  with the "idle" state). `--empty-trace reject` gives the LTLf standard.
* Operator semantics on a finite trace: `F`/`U`/`O`/`S`/`Y` are strong (a witness must exist), `G`/`R`/`H`/`Z` weak (vacuously true beyond the
  ends), plain `X` is weak (Spot/TLSF convention; `--next strong` to change). `LAST R f` ≡ `G f`.

**How a past-time formula becomes an automaton.** A history `w` satisfies the formula at its last step iff the reversed history satisfies its
*mirror image* (`Y→X, Z→weak X, O→F, H→G, S→U`) at the first step. So: automaton of the mirror formula (progression, as for future time) →
reverse it → determinise (subset construction) → minimise. This is exact and scales with the windows (`H (a -> O[0,60] b)` is
instant), unlike simulating the monitor's memory (2^window bit vectors).

Caveats: (1) `ftInfAUExpanded` formulas are *interpreted on finite traces* too, so a trace that ends inside a window is rejected (the transitions
are the same, only acceptance differs). (2) Spot's own `F[n:m]` is sugar for *weak* `X`s; here a bounded `F` is strong as in FRET/MTL.
(3) Only integer, discrete-time bounds; dense-time MITL would need timed automata.

## 5. Size, speed, and `state_mapper`

The translation itself is not the bottleneck: 65 536 valuation letters build in under a second, a window of 60 steps gives 61 states instantly.
The cost is in `state_mapper`: its default "simple" definition searches simple histories (coNP-complete), which grows steeply with the **alphabet and
the number of states**. Measured here (old/new versions of FRET's R1):

| automata | letters / states | `map_state` default | `--definition strong` |
|---|---|---|---|
| R1_0, valuation letters | 8 / 6–8 | 0.2 s | — |
| R1_0, **atomic** | 4 / 13–17 | 0.1 s | 0.1 s |
| R1_1, R1_2, atomic | 5 / 6–15 | 0.1 s | 0.1 s |
| R1 (all three), valuation letters | 32 / 12–16 | exceeds its 2M-node limit (10 s) | 0.1 s |
| R1 (all three), atomic | 6 / 66–102 | exceeds its 2M-node limit (3 s) | 0.1 s |

So: map **requirements one at a time** (R1_0, R1_1, R1_2 each as its own automaton) — the conjunction is a product of independent monitors and is
heavy for the default definition — or use `--definition strong` for big automata. `--max-letters` (default 4096) only guards the `valuations`
alphabet; the atomic alphabet has no such problem.

## 6. Why not Spot?

Spot was the first candidate, and its **syntax** is supported. But as the engine it does not fit: its conda package exists for Linux and macOS only (your
project runs on Windows), it works with ω-automata — its LTLf support reduces a finite-trace formula to an infinite-word LTL formula with an extra
`alive` proposition and gives no DFA —, and it has no bounded `U[a,b]`. So the translation is a small self-contained implementation:
formula progression with a canonical DNF of "next-step obligations" (finitely many states), implication-based pruning (so `G (a -> F[0,60] b)`
has 61 states, not 2^60), then Moore minimisation.

## 7. Options

`fret2mtl.py JSON [-o FILE | --split DIR] [--select ID…] [--field auto|past|ftExpanded|ft|ftInfAUExpanded|ptExpanded|pt] [--parents conj|skip] [--simplify] [--next weak|strong] [--list]`

`mtl2aut.py [INPUT…] [-e FORMULA] [-f FMT] [-o FILE | --out-dir DIR] [--aps A,B] [--alphabet atomic|valuations|one-hot|at-most-one] [--tick tick] [--semantics auto|future|past] [--complete] [--no-minimize] [--empty-trace dont-care|reject|accept] [--compact] [--next weak|strong] [--last-name LAST] [--empty-letter none] [--max-states N] [--max-letters N] [--show] [-q]`

Output names: a file with one formula → `<name>.<ext>`; with several → `<name>_<id>.<ext>`. `--compact` writes the biggest group of letters of a
state as `*` / `!x,y` (shorter, but then both automata must have exactly the same propositions). `--simplify` rewrites `LAST R f` to `G f`.
`--semantics` forces the reading (a formula without temporal operators is read at the first step unless `--semantics past`).
Exit code 0 = success, 2 = error.

## 8. Checks

`python tests/run_tests.py` (31 tests, ~20 s). The central ones compare the automata with a direct transcription of the semantics
(`mtl_formula.holds`) on **all** words up to length 4–7 for hundreds of random future-time and past-time formulas under five build modes, and — for
the atomic alphabet — on random words serialised into events in random order with repeats; a separate test checks the soundness of the
implication pruning; the past-time automata of FRET's `ptExpanded` are checked to be identical to the `ftExpanded` ones; the written files
are read back with the `state_mapper` loaders (both alphabets, all formats).
