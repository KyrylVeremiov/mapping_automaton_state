"""Writers of the automaton file formats that ``state_mapper`` reads (and that other tools understand too).

    dot   Graphviz DOT   PRIMARY.  The de-facto standard for describing and drawing automata: Spot, MONA, LTLf2DFA,
                         JFLAP and most libraries export it, ``dot -Tpng`` draws it.  Start state = arrow from an
                         invisible point, accepting states = double circle.
    aut   the native text format of state_mapper        ``s0 -ask+open,none-> s1``
    json  {"start": .., "transitions": [[src, label, dst], ..]}  (machine friendly)
    att   AT&T / OpenFst text   ``src dst label``, final states on their own lines
    jff   JFLAP 7 (XML)         one transition per letter

A transition label is a letter, a comma separated list of letters, ``*`` (any letter) or ``!a,b`` (any letter except
a and b).  By default every letter is listed explicitly: that is always correct.  With ``compact=True`` the biggest
group of letters of a state is written as ``*`` / ``!...``; this is shorter but assumes that BOTH automata that are
compared use the same set of propositions (letters that exist only in the other automaton would be covered too).
"""
from __future__ import annotations

import json
from xml.sax.saxutils import escape

from mtl_dfa import Dfa

FORMATS = ("dot", "aut", "json", "att", "jff")
PRIMARY_FORMAT = "dot"
EXTENSION = {"dot": ".dot", "aut": ".aut", "json": ".json", "att": ".att", "jff": ".jff"}


class ExportError(ValueError):
    pass


def describe(d: Dfa) -> list:
    """Comment lines that explain the automaton (formula, alphabet, meaning of every state)."""
    when = ("a trace satisfies the formula if it holds at the first step (future-time formula)" if d.kind == "future"
            else "the verdict is the value of the formula at the last step of the trace read so far (past-time formula)")
    lines = [f"{d.name}: automaton of an MTL formula (finite traces, discrete time, one time step = one time unit)",
             f"formula: {d.formula}",
             when,
             f"propositions: {', '.join(d.aps) if d.aps else '(none)'}"]
    if d.alphabet_kind == "atomic":
        lines += [f"letters ({len(d.letters)}): one letter per proposition = the event 'this proposition is true in the "
                  f"current step', and '{d.tick}' = the end of a step (one time unit)",
                  "the events of a step may come in any order and may repeat; the set of events between two ticks is "
                  "the valuation of the step",
                  "states sN are between steps, states mN are inside a step (they remember the events of that step)"]
    else:
        lines.append(f"letters ({len(d.letters)}): a letter lists the propositions that are true in one step, joined "
                     f"by '+'; 'none' = no proposition is true")
    lines.append("accepting state = the trace read so far satisfies the formula; "
                 + ("'dead' = the formula can no longer be satisfied" if d.complete else
                    "a missing transition = the formula can no longer be satisfied"))
    if d.kind == "future":
        lines.append("every state = the invariant (if any) and the pending obligations; a pending obligation is a "
                     "condition on the next steps, LAST = the trace ends here")
        if d.invariant:
            lines.append(f"invariant (part of every state): {d.invariant}")
    else:
        lines.append("every state is listed with a shortest history that leads to it")
    for s in d.states:
        flag = "accepting" if s in d.accepting else "         "
        lines.append(f"  {s:<6} {flag}  {d.legend(s)}")
    lines += [f"note: {n}" for n in d.notes]
    return lines


def label_groups(d: Dfa, state: str, compact: bool = False) -> list:
    """[(label, target)] for one state; labels follow the syntax of state_mapper."""
    groups = d.groups(state)
    out = []
    big = max(groups, key=lambda g: len(g[1])) if (compact and groups) else None
    for target, letters in groups:
        if big is not None and (target, letters) == big and len(d.letters) - len(letters) < len(letters):
            rest = [a for a in d.letters if a not in set(letters)]
            out.append(("!" + ",".join(rest) if rest else "*", target))
        else:
            out.append((",".join(letters), target))
    return out


def _chunks(label: str, width: int = 44) -> str:
    """A long label as lines separated by \\n (a DOT line break; state_mapper reads it as a comma)."""
    head = ""
    if label.startswith("!"):
        head, label = "!", label[1:]
    rows, cur = [], ""
    for part in label.split(","):
        if cur and len(cur) + 1 + len(part) > width:
            rows.append(cur)
            cur = part
        else:
            cur = part if not cur else cur + "," + part
    rows.append(cur)
    return head + "\\n".join(rows)


def _q(s: str) -> str:
    """A DOT quoted string.  Only the double quote is escaped: ``\\n`` must stay a DOT line break."""
    return '"' + s.replace('"', '\\"') + '"'


# ----------------------------------------------------------------------------- dot
def to_dot(d: Dfa, compact: bool = False) -> str:
    out = [f"// {line}" for line in describe(d)]
    out += [f"digraph {_q(d.name)} {{", "  __start [shape=point];"]
    for s in d.states:
        out.append(f"  {s} [shape={'doublecircle' if s in d.accepting else 'circle'}];")
    out.append(f"  __start -> {d.start};")
    for s in d.states:
        for label, t in label_groups(d, s, compact):
            out.append(f"  {s} -> {t} [label={_q(_chunks(label))}];")
    out.append("}")
    return "\n".join(out) + "\n"


# ----------------------------------------------------------------------------- aut
def to_aut(d: Dfa, compact: bool = False) -> str:
    out = [f"# {line}" for line in describe(d)]
    out += [f"name: {d.name}", f"alphabet: {' '.join(d.letters)}", f"start: {d.start}",
            f"states: {' '.join(d.states)}"]
    if d.accepting:
        out.append(f"accept: {' '.join(s for s in d.states if s in d.accepting)}")
    for s in d.states:
        for label, t in label_groups(d, s, compact):
            out.append(f"{s} -{label}-> {t}")
    return "\n".join(out) + "\n"


# ----------------------------------------------------------------------------- json
def to_json(d: Dfa, compact: bool = False) -> str:
    data = {
        "name": d.name,
        "formula": d.formula,
        "propositions": d.aps,
        "start": d.start,
        "accepting": [s for s in d.states if s in d.accepting],
        "alphabet": d.letters,
        "states": d.states,
        "transitions": [[s, label, t] for s in d.states for label, t in label_groups(d, s, compact)],
        "kind": d.kind,
        "alphabet_kind": d.alphabet_kind,
        "tick": d.tick,
        "invariant": d.invariant,
        "legend": {s: d.legend(s) for s in d.states},
    }
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"


# ----------------------------------------------------------------------------- att
def to_att(d: Dfa, compact: bool = False) -> str:
    rows = [(s, t, label) for s in d.states for label, t in label_groups(d, s, compact)]
    if not rows or rows[0][0] != d.start:
        raise ExportError("the AT&T format takes the start state from the first arc, but the start state has no "
                          "transitions (the formula is unsatisfiable); use another format")
    out = [f"# {line}" for line in describe(d)]
    out += [f"{s} {t} {label}" for s, t, label in rows]
    out += [s for s in d.states if s in d.accepting]
    return "\n".join(out) + "\n"


# ----------------------------------------------------------------------------- jff (JFLAP)
def to_jff(d: Dfa, compact: bool = False) -> str:
    ids = {s: i for i, s in enumerate(d.states)}
    out = ['<?xml version="1.0" encoding="UTF-8" standalone="no"?>', "<structure>", "  <type>fa</type>",
           "  <automaton>"]
    out += [f"    <!-- {escape(line).replace('--', '- -')} -->" for line in describe(d)]
    for s in d.states:
        i = ids[s]
        flags = ("<initial/>" if s == d.start else "") + ("<final/>" if s in d.accepting else "")
        out.append(f'    <state id="{i}" name="{escape(s)}"><x>{80 + 120 * (i % 6)}</x><y>{80 + 120 * (i // 6)}</y>'
                   f"{flags}</state>")
    for s in d.states:
        for letter in d.letters:                         # JFLAP: one transition per letter (no lists, no * or !)
            t = d.delta.get((s, letter))
            if t is not None:
                out.append(f"    <transition><from>{ids[s]}</from><to>{ids[t]}</to><read>{escape(letter)}</read>"
                           f"</transition>")
    out += ["  </automaton>", "</structure>"]
    return "\n".join(out) + "\n"


WRITERS = {"dot": to_dot, "aut": to_aut, "json": to_json, "att": to_att, "jff": to_jff}


def render(d: Dfa, fmt: str, compact: bool = False) -> str:
    if fmt not in WRITERS:
        raise ExportError(f"unknown automaton format {fmt!r}; choose from {', '.join(FORMATS)}")
    return WRITERS[fmt](d, compact)
