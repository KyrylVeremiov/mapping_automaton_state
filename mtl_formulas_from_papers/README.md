# MTL formulas from two documents

**Sources**

- `carwehl2023_seams/` — M. Carwehl, T. Vogel, G. N. Rodrigues, L. Grunske, *Runtime Verification of Self-Adaptive Systems with Changing Requirements*, SEAMS 2023 (arXiv:2303.16530v1).
- `thesis_proposal/` — K. Veremiov, *Runtime Verification of Autonomous Self-Adaptive Systems under Dynamically Changing Requirements*, Doctoral Thesis Research Proposal, GSSI, September 2026.

**File format.** One formula per `.txt` file, a single line, no comments, so a file can be passed to a tool as is. Syntax (ASCII, LTL-style with intervals):

| operator | syntax |
|---|---|
| not / and / or / implies | `!`  `&`  `\|`  `->` |
| always / eventually (unbounded) | `G`  `F` |
| bounded eventually | `F[a,b]` |
| until (infix), unbounded / bounded | `U`  `U[a,b]` |

Atoms: spaces in the sources are replaced by `_`; the prime in `route_relay_buoy'` is spelled `route_relay_buoy_prime`. `U` binds tighter than `&`, `&` tighter than `->`; parentheses are explicit anyway.

**Versions.** Formulas that are versions of one requirement share a folder and are numbered `_v0`, `_v1`, …; every formula appears exactly once.

- BSN (`bsn_changes/`): a chain. `v0` is the initial requirement, each next version is the previous one after one change, so an old/new pair is `vN` → `vN+1`. In step 5 the chain is split into two properties, `v5a` and `v5b`.
- Thesis examples (`appendixA/exampleK_*/`): `v0` is the original requirement, `v1` and `v2` are two alternative new versions of it (not a chain): `v1` is a change that is possible with the current Property Adaptation Patterns (PAP), `v2` one that is impossible. The pairs are `v0` → `v1` and `v0` → `v2`.

## Layout and version map

```
carwehl2023_seams/
  templates/
    response_timed.txt                       Sec. II-B, timed Response pattern
    response_chain_between.txt               Eq. (1), Timed Response Chain, scope Between
  bsn_changes/                               Table II
    bsn_v0_initial.txt                       row 0 = Eq. (2)
    bsn_v1_adding_response.txt               row 1   (v0 -> v1: Adding a Response to the Chain)
    bsn_v2_updating_time_guard.txt           row 2   (v1 -> v2: Updating a Time Guard)
    bsn_v3_removing_response.txt             row 3   (v2 -> v3: Removing a Response from the Chain)
    bsn_v4_updating_event.txt                row 4   (v3 -> v4: Updating an Event)
    bsn_v5a_splitting_pulse_reply.txt        row 5   (v4 -> v5a + v5b: Splitting the Response Chain)
    bsn_v5b_splitting_glucose_reply_implied.txt   second property of row 5 (not printed, see notes)
thesis_proposal/
  sec2_1_1_operator_examples/                F(0,5) phi, G(0,100) phi (phi is a metavariable)
  appendixA/
    example1_response_between_window/        Fig. A.1 (v0), A.2 (v1), A.3 (v2)
    example2_response_chain/                 Fig. A.4 (v0), A.5 (v1), A.6 (v2)
    example3_until/                          Fig. A.7 (v0), A.8 (v1), A.9 (v2)
```

## Notes

- **Templates:** placeholders `P, Q, R, S, S1, S2` are written in lower case (`p, q, r, s, s1, s2`) because `R` and similar capitals are reserved operators in many LTL/MTL parsers; `t, t1, t2` stay symbolic time bounds.
- **`bsn_v5b_…_implied.txt`** is not printed in the paper (it only says "and a similar property for glucose_reply"); it is written by analogy with `bsn_v5a_…`.
- **Possible inconsistencies in Table II of the paper (formulas are reproduced exactly as printed):** in row 1 (`v1`) `glucose_reply` is a conjunct next to `pulse_reply`, not nested after it (not an ordered chain); in row 3 (`v3`) the `!cycle_ending U[0,3] (...)` wrapper of rows 0–2 and 4 is missing. So the steps `v2 -> v3` and `v3 -> v4` each change more than the single thing their PAP name says.
