"""Pictures in the style of the reference images (needs the Graphviz ``dot`` program).

render()           one picture per mode: OLD automaton A with the current state (gold) above, NEW automaton B
                   with the result below.  Thick coloured paths are the witness histories, grey parts lie on
                   no history of the current state.
render_combined()  ONE picture for several modes: A and B are drawn once, every correspondence arrow is
                   labelled with the modes that produce it, and a table at the top lists the result of every
                   mode (and of the cascade).
render_grid()      ONE picture with a table of pictures: a block of cells per policy (strict, lenient) side
                   by side; in a block rows = definitions (strong, simple), columns = modes (every,
                   existence).  Needs Pillow (see requirements.txt) to put the cells together.

All functions take ``results``: a list of mapping.Result objects.
"""
from __future__ import annotations

import html
import io
import subprocess
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from environment import dot_environment, find_dot, install_hint, use_vendor
from mapping import (AMBIGUOUS, CASCADE_ORDER, CRITERIA, DEFINITION_NAMES, EVERY, EXISTENCE, LENIENT, POLICY_NAMES,
                     SIMPLE, STRICT, STRONG, STUCK, UNIQUE, UNREACHABLE, Live, Trace, criterion_name)

FONT = "Helvetica"
GREEN, RED = "#2ca25f", "#d62728"
PALETTE = ["#e07b00", "#1f77b4", "#8e44ad", "#16a085", "#a0522d", "#c2185b"]
GOLD, GOLD_DARK = "#ffd54a", "#8a6d00"
GRAY_FILL, GRAY_LINE, GRAY_TEXT = "#f2f2f2", "#bbbbbb", "#999999"
BG_A, BORDER_A = "#fdf9e7", "#c9a227"
BG_B, BORDER_B = "#eff4fc", "#4a74b4"
DEFAULT_TITLE = "State mapping: old automaton A -> new automaton B"


class GraphvizMissing(RuntimeError):
    pass


class PillowMissing(RuntimeError):
    pass


def esc(x) -> str:
    return html.escape(str(x), quote=True)


def _mix(color: str, t: float = 0.8) -> str:
    r, g, b = (int(color[i:i + 2], 16) for i in (1, 3, 5))
    return "#%02x%02x%02x" % tuple(round(v + (255 - v) * t) for v in (r, g, b))


def _word(w) -> str:
    return " ".join(w) if w else "(empty word)"


def _label(letters, sigma) -> str:
    if len(sigma) >= 3 and set(letters) == set(sigma):
        return "*"
    return ", ".join(sorted(letters, key=sigma.index))


# ------------------------------------------------------------------ description
@dataclass
class Group:
    """One witness history: coloured paths in A and B and (maybe) an arrow q -> target."""
    color: str
    head: str                       # bold caption of the arrow
    target: Optional[str]           # state of B the arrow points to (None: no arrow)
    word: tuple
    a_trace: Trace
    b_trace: Optional[Trace]
    caption: str = ""               # which modes give this arrow (combined picture)


@dataclass
class Spec:
    q: str
    unreachable: bool
    live: Live
    groups: list
    roles: dict                     # state of B -> (colour, tag)
    result_text: str
    title: str
    subtitle: str
    note: str
    legend: list
    table_html: str = ""
    compact: bool = False           # caption chip instead of a big title (cells of the table picture)
    chip_text: str = ""
    chip_color: str = ""


def _result_text(r) -> str:
    if r.verdict == UNIQUE:
        return f"UNIQUE -> '{r.p}'"
    if r.verdict == AMBIGUOUS:
        return "AMBIGUOUS -> {" + ", ".join(f"'{c}'" for c in r.candidates) + "}"
    return r.verdict


def _verdict_color(r) -> str:
    return {UNIQUE: GREEN, AMBIGUOUS: PALETTE[0]}.get(r.verdict, RED)


def _subtitle(r) -> str:
    q = r.q
    sim = "simple " if r.definition == SIMPLE else ""
    if r.verdict == UNREACHABLE:
        return f"UNREACHABLE: state '{q}' cannot be reached from the start state of A"
    if r.verdict == STUCK:
        i, s, c = r.witnesses[0].b_trace.stuck
        if r.mode == EXISTENCE:
            return (f"STUCK: every {sim}history of '{q}' makes B stuck "
                    f"(e.g. no transition on '{c}' in state '{s}', history: {_word(r.witnesses[0].word)})")
        return f"STUCK: B has no transition on '{c}' in state '{s}' (history: {_word(r.witnesses[0].word)})"
    if r.mode == EXISTENCE and r.verdict == UNIQUE:
        return f"UNIQUE: the only state of B that a {sim}history of '{q}' can lead to is '{r.p}'"
    if r.mode == EXISTENCE:
        return (f"AMBIGUOUS: {sim}histories of '{q}' can lead B to (candidates): "
                + ", ".join(f"'{c}'" for c in r.candidates))
    if r.verdict == UNIQUE:
        return (f"UNIQUE: state '{q}' of A corresponds to state '{r.p}' of B "
                f"(every {sim}history of '{q}' ends there)")
    return (f"AMBIGUOUS: {sim}histories of '{q}' lead B to different states: "
            + ", ".join(f"'{c}'" for c in r.candidates))


def _legend(r) -> list:
    cur = (GOLD, "current state of A")
    gray = (GRAY_FILL, "not on any simple history of the current state"
            if r.definition == SIMPLE else "not on any history of the current state")
    if r.verdict == UNIQUE:
        what = ("the only candidate state of B (green path = its history)" if r.mode == EXISTENCE
                else "corresponding state of B (green path = its history)")
        return [cur, (_mix(GREEN), what), gray]
    if r.verdict == AMBIGUOUS:
        return [cur, (_mix(PALETTE[0]), "candidate state of B (same-colour path = its history)"), gray]
    if r.verdict == STUCK:
        return [cur, (_mix(RED), "state where B gets stuck (red path = the history)"), gray]
    return [(GOLD, "current state of A (unreachable)"), ("#ffffff", "reachable from the start state"),
            (GRAY_FILL, "not reachable")]


DEF_SHORT = {STRONG: "all histories", SIMPLE: "only simple histories (no repeated state of A)"}
MODE_SHORT = {EVERY: "every history must lead B to one state", EXISTENCE: "some history may lead there; stuck ones are ignored"}
POLICY_SHORT = {STRICT: "missing transition = STUCK", LENIENT: "missing transition is skipped"}


def _spec_single(A, B, r, title, compact=False) -> Spec:
    cols, k = [], 0
    for w in r.witnesses:
        if r.verdict == UNIQUE:
            cols.append(GREEN)
        elif r.verdict == STUCK and w.b_state is None:
            cols.append(RED)
        else:
            cols.append(PALETTE[k % len(PALETTE)])
            k += 1
    head_of = {UNIQUE: "corresponds to", AMBIGUOUS: "possible match", STUCK: "possible match"}
    tag_of = {UNIQUE: "match", AMBIGUOUS: "candidate", STUCK: "candidate"}
    groups, roles = [], {}
    for w, col in zip(r.witnesses, cols):
        if w.b_state is None:
            s = w.b_trace.stuck[1]
            groups.append(Group(col, "B gets stuck", s, w.word, w.a_trace, w.b_trace))
            roles.setdefault(s, (col, "stuck here"))
        else:
            groups.append(Group(col, head_of[r.verdict], w.b_state, w.word, w.a_trace, w.b_trace))
    for g in groups:
        if g.b_trace is not None and g.b_trace.stuck is None:
            roles.setdefault(g.target, (g.color, tag_of[r.verdict]))
    ignored = (f"B also gets stuck on e.g. '{_word(r.ignored_stuck[0].word)}' (ignored by the existence mode)"
               if r.ignored_stuck else "")
    if compact:
        return Spec(r.q, False, r.live, groups, roles, "result: " + _result_text(r),
                    f"{r.criterion} / {r.policy}", _subtitle(r), ignored, _legend(r),
                    compact=True, chip_text=_result_text(r), chip_color=_verdict_color(r))
    note = f"definition: {r.definition}   |   mode: {r.mode}   |   policy: {r.policy}"
    if ignored:
        note += "   |   " + ignored
    return Spec(r.q, r.verdict == UNREACHABLE, r.live, groups, roles, "result: " + _result_text(r),
                title or DEFAULT_TITLE, _subtitle(r), note, _legend(r))


# --------------------------------------------------------------- combined picture
def _modes_caption(modes, universe) -> str:
    """Short description of a set of (criterion, policy) modes: 'all modes', 'strong_every + simple_every, both policies'..."""
    modes, universe = set(modes), set(universe)
    if modes == universe:
        return "all modes" if len(modes) > 1 else ""
    pols = [p for p in POLICY_NAMES if any(u[1] == p for u in universe)]
    crit = [c for c in CRITERIA if any(u[0] == c for u in universe)]
    by_pol = {p: [c for c in crit if (c, p) in modes] for p in pols}

    def crit_text(cs):
        return "all criteria" if list(cs) == crit and len(crit) > 1 else " + ".join(cs)

    sets = {tuple(v) for v in by_pol.values()}
    if len(sets) == 1 and all(by_pol.values()):
        return f"{crit_text(next(iter(sets)))}, " + ("both policies" if len(pols) > 1 else pols[0])
    return "; ".join(f"{p}: {crit_text(by_pol[p])}" for p in pols if by_pol[p])


def _union(results, attr):
    sets = [getattr(r.live, attr) for r in results]
    if any(x is None for x in sets):
        return None
    out = set()
    for x in sets:
        out |= x
    return out


def _mode_table(results, cascades) -> str:
    pols = [p for p in POLICY_NAMES if any(r.policy == p for r in results)]
    crits = [criterion_name(*dm) for dm in CASCADE_ORDER if any(r.criterion == criterion_name(*dm) for r in results)]
    cell = {(r.criterion, r.policy): r for r in results}
    head = '<TD BGCOLOR="#eeeeee"> </TD>' + "".join(
        f'<TD BGCOLOR="#eeeeee"><B>policy: {esc(p)}</B></TD>' for p in pols)
    rows = [f"<TR>{head}</TR>"]
    for c in crits:
        tds = f'<TD BGCOLOR="#eeeeee" ALIGN="LEFT"><B>{esc(c)}</B></TD>'
        for p in pols:
            r = cell.get((c, p))
            tds += ("<TD>-</TD>" if r is None else
                    f'<TD ALIGN="LEFT"><FONT COLOR="{_verdict_color(r)}"><B>{esc(_result_text(r))}</B></FONT></TD>')
        rows.append(f"<TR>{tds}</TR>")
    if cascades:
        tds = '<TD BGCOLOR="#e4e4e4" ALIGN="LEFT"><B>cascade</B></TD>'
        for p in pols:
            c = cascades.get(p)
            if c is None:
                tds += "<TD>-</TD>"
            else:
                by = f"  ({esc(c.decided_by)})" if c.decided_by else ""
                tds += (f'<TD BGCOLOR="#f6f6f6" ALIGN="LEFT"><FONT COLOR="{_verdict_color(c)}"><B>'
                        f'{esc(_result_text(c))}</B></FONT>{by}</TD>')
        rows.append(f"<TR>{tds}</TR>")
    return ('<TABLE BORDER="0" CELLBORDER="1" CELLSPACING="0" CELLPADDING="5" COLOR="#999999">'
            + "".join(rows) + "</TABLE>")


def _spec_combined(A, B, results, title, cascades=None) -> Spec:
    q = results[0].q
    universe = [(r.criterion, r.policy) for r in results]
    kind_of = {UNIQUE: "match", AMBIGUOUS: "candidate", STUCK: "candidate"}
    head_of = {"match": "corresponds to", "candidate": "possible match", "stuck": "B gets stuck"}
    tag_of = {"match": "match", "candidate": "candidate", "stuck": "stuck here"}
    items = {}                                   # (kind, target, word) -> [modes, a_trace, b_trace]
    for r in results:
        for w in r.witnesses:
            if w.b_state is None:
                kind, target = "stuck", w.b_trace.stuck[1]
            else:
                kind, target = kind_of[r.verdict], w.b_state
            it = items.setdefault((kind, target, w.word), [[], w.a_trace, w.b_trace])
            it[0].append((r.criterion, r.policy))
    match_targets = {t for (k, t, _) in items if k == "match"}
    color_of, pi = {}, 0
    for kind, target, _ in items:
        if (kind, target) in color_of:
            continue
        if kind == "stuck":
            color_of[(kind, target)] = RED
        elif kind == "match" and len(match_targets) == 1:
            color_of[(kind, target)] = GREEN
        else:
            color_of[(kind, target)] = PALETTE[pi % len(PALETTE)]
            pi += 1
    groups, roles = [], {}
    for (kind, target, word), (modes, at, bt) in items.items():
        col = color_of[(kind, target)]
        groups.append(Group(col, head_of[kind], target, word, at, bt, _modes_caption(modes, universe)))
        tag, prev = tag_of[kind], roles.get(target)
        if prev is None:
            roles[target] = (col, tag)
        elif tag not in prev[1]:
            roles[target] = (prev[0], f"{prev[1]} / {tag}")
    unreachable = all(r.verdict == UNREACHABLE for r in results)
    verdicts = {r.verdict for r in results}
    legend = [(GOLD, "current state of A (unreachable)" if unreachable else "current state of A")]
    if unreachable:
        legend += [("#ffffff", "reachable from the start state"), (GRAY_FILL, "not reachable")]
    else:
        if UNIQUE in verdicts:
            legend.append((_mix(GREEN), "UNIQUE: corresponding state of B"))
        if AMBIGUOUS in verdicts:
            legend.append((_mix(PALETTE[0]), "AMBIGUOUS: candidate states of B (one colour per candidate)"))
        if STUCK in verdicts:
            legend.append((_mix(RED), "STUCK: B gets stuck (red path)"))
        legend.append((GRAY_FILL, "not on any history of the current state"))
    live = Live(_union(results, "a_states"), _union(results, "a_edges"),
                _union(results, "b_states"), _union(results, "b_edges"))
    return Spec(q, unreachable, live, groups, roles, "results: see the table above", title or DEFAULT_TITLE,
                f"Results of all {len(results)} modes on one picture",
                "every arrow is labelled with the modes that produce it", legend,
                _mode_table(results, cascades))


# ----------------------------------------------------------------- dot building
def _node(nid, label, fill="white", color="#444444", fontcolor="black", pen=1.2, peri=1):
    return (f'    {nid} [label=<{label}>, fillcolor="{fill}", color="{color}", '
            f'fontcolor="{fontcolor}", penwidth={pen}, peripheries={peri}];')


def _edge_colors(traces_and_colors):
    colors, skips = defaultdict(list), []
    for t, col in traces_and_colors:
        if t is None:
            continue
        for src, c, dst, skip in t.steps:
            if skip:
                skips.append((src, c, col))
            elif col not in colors[(src, c, dst)]:
                colors[(src, c, dst)].append(col)
    return colors, skips


def _edges(M, ids, colors, skips, live_edges):
    groups = defaultdict(lambda: defaultdict(list))
    for (s, c), d in M.delta.items():
        cols = tuple(colors.get((s, c, d), ()))
        live = cols != () or live_edges is None or (s, c, d) in live_edges
        groups[(s, d)][(cols, live)].append(c)
    out = []
    for (s, d), parts in groups.items():
        for (cols, live), letters in parts.items():
            lab = esc(_label(letters, M.sigma))
            if cols:
                a = f'color="{":".join(cols)}", fontcolor="{cols[0]}", penwidth=3.2'
            elif live:
                a = ""
            else:
                a = f'color="{GRAY_LINE}", fontcolor="{GRAY_TEXT}"'
            out.append(f'    {ids[s]} -> {ids[d]} [label="{lab}"{", " + a if a else ""}];')
    by_state = defaultdict(list)
    for s, c, col in skips:
        by_state[(s, col)].append(c)
    for (s, col), letters in by_state.items():
        lab = esc(_label(sorted(set(letters)), M.sigma)) + " (skip)"
        out.append(f'    {ids[s]} -> {ids[s]} [label="{lab}", style=dashed, color="{col}", '
                   f'fontcolor="{col}", penwidth=2.4];')
    return out


def _dot(A, B, sp: Spec) -> str:
    ida = {s: f"A{i}" for i, s in enumerate(A.states)}
    idb = {s: f"B{i}" for i, s in enumerate(B.states)}
    a_col, a_skip = _edge_colors([(g.a_trace, g.color) for g in sp.groups])
    b_col, b_skip = _edge_colors([(g.b_trace, g.color) for g in sp.groups])
    la, lb = sp.live.a_states, sp.live.b_states

    L = ["digraph G {",
         '  graph [fontname="%s", rankdir=LR, pad="0.35", nodesep="0.55", ranksep="0.85", newrank=true, bgcolor="white"];' % FONT,
         f'  node [fontname="{FONT}", fontsize=15, shape=ellipse, style=filled, fillcolor=white, '
         f'color="#444444", penwidth=1.2];',
         f'  edge [fontname="{FONT}", fontsize=13, color="#444444", fontcolor="#333333", arrowsize=0.8];']

    CA = ["  subgraph cluster_A {",
          f'    label=<<B>OLD automaton A</B>  (current state: {esc(sp.q)})>; labeljust=l; labelloc=t; '
          f'fontsize=18; style="rounded,filled"; fillcolor="{BG_A}"; color="{BORDER_A}"; margin=20;',
          '    A_init [shape=point, width=0.14, label="", fillcolor="#444444"];',
          f'    A_init -> {ida[A.start]};']
    for s in A.states:
        if s == sp.q:
            border = RED if sp.unreachable else GOLD_DARK
            extra = "unreachable" if sp.unreachable else "current"
            CA.append(_node(ida[s], f"{esc(s)}<BR/>({extra})", GOLD, border, "black", 3.2, 2))
        elif la is not None and s not in la:
            CA.append(_node(ida[s], esc(s), GRAY_FILL, GRAY_LINE, GRAY_TEXT, 1.2))
        else:
            CA.append(_node(ida[s], esc(s)))
    CA += _edges(A, ida, a_col, a_skip, sp.live.a_edges)
    CA.append("  }")

    CB = ["  subgraph cluster_B {",
          f'    label=<<B>NEW automaton B</B>  ({esc(sp.result_text)})>; labeljust=l; labelloc=b; '
          f'fontsize=18; style="rounded,filled"; fillcolor="{BG_B}"; color="{BORDER_B}"; margin=20;',
          '    B_init [shape=point, width=0.14, label="", fillcolor="#444444"];',
          f'    B_init -> {idb[B.start]};']
    for s in B.states:
        if s in sp.roles:
            col, tag = sp.roles[s]
            CB.append(_node(idb[s], f"{esc(s)}<BR/>({esc(tag)})", _mix(col, 0.82), col, "black", 3.6))
        elif lb is not None and s not in lb:
            CB.append(_node(idb[s], esc(s), GRAY_FILL, GRAY_LINE, GRAY_TEXT, 1.2))
        else:
            CB.append(_node(idb[s], esc(s)))
    CB += _edges(B, idb, b_col, b_skip, sp.live.b_edges)
    seen = set()
    for k, g in enumerate(sp.groups):
        if g.b_trace is not None and g.b_trace.stuck is not None:
            _, s, c = g.b_trace.stuck
            if (s, c) in seen:
                continue
            seen.add((s, c))
            CB.append(f'    BX{k} [shape=box, style="filled,dashed", fillcolor="{_mix(RED, .88)}", color="{RED}", '
                      f'fontcolor="{RED}", label=<<B>STUCK</B><BR/>no transition>];')
            CB.append(f'    {idb[s]} -> BX{k} [label="{esc(c)}", style=dashed, color="{RED}", '
                      f'fontcolor="{RED}", penwidth=2.4];')
    CB.append("  }")

    has_arrow = any(g.target is not None for g in sp.groups)
    # without a correspondence arrow dot stacks the two components in reverse order
    L += (CA + CB) if has_arrow else (CB + CA)
    # invisible arrow A -> B (same form as the visible ones): keeps A above B
    L.append(f'  {ida[sp.q]} -> {idb[B.start]} [style=invis, constraint=false];')

    arrows = {}                                   # (target, word) -> [groups]; same endpoints share one arrow
    for g in sp.groups:
        if g.target is not None:
            arrows.setdefault((g.target, g.word), []).append(g)
    for (target, word), gs in arrows.items():
        colors = list(dict.fromkeys(g.color for g in gs))
        rows = ""
        for g in gs:
            rows += f'<TR><TD><FONT COLOR="{g.color}"><B>{esc(g.head)}</B></FONT></TD></TR>'
            if g.caption:
                rows += f'<TR><TD><FONT COLOR="{g.color}" POINT-SIZE="11"><I>{esc(g.caption)}</I></FONT></TD></TR>'
        lab = ('<<TABLE BORDER="0" CELLBORDER="0" CELLSPACING="0" CELLPADDING="2" BGCOLOR="white">'
               f'{rows}<TR><TD><FONT COLOR="{colors[0]}">history: {esc(_word(word))}</FONT></TD></TR></TABLE>>')
        L.append(f'  {ida[sp.q]} -> {idb[target]} [style=dashed, penwidth=3, color="{":".join(colors)}", '
                 f'constraint=false, label={lab}];')

    cells = ""
    for fill, text in sp.legend:
        cells += (f'<TD BGCOLOR="{fill}" BORDER="1" WIDTH="22" HEIGHT="22" FIXEDSIZE="TRUE"> </TD>'
                  f'<TD ALIGN="LEFT">{esc(text)}</TD><TD WIDTH="10"> </TD>')
    table = f'<TR><TD ALIGN="LEFT">{sp.table_html}</TD></TR>' if sp.table_html else ""
    if sp.compact:
        note = (f'<TR><TD ALIGN="LEFT"><FONT POINT-SIZE="12" COLOR="#777777">{esc(sp.note)}</FONT></TD></TR>'
                if sp.note else "")
        header = ('<TABLE BORDER="0" CELLBORDER="0" CELLSPACING="0" CELLPADDING="3">'
                  '<TR><TD ALIGN="LEFT"><TABLE BORDER="0" CELLBORDER="0" CELLSPACING="0" CELLPADDING="7"><TR>'
                  f'<TD BGCOLOR="#333333"><FONT COLOR="white" POINT-SIZE="22"><B>{esc(sp.title)}</B></FONT></TD>'
                  f'<TD BGCOLOR="{sp.chip_color}"><FONT COLOR="white" POINT-SIZE="20"><B>{esc(sp.chip_text)}</B>'
                  '</FONT></TD></TR></TABLE></TD></TR>'
                  f'<TR><TD ALIGN="LEFT"><FONT POINT-SIZE="15">{esc(sp.subtitle)}</FONT></TD></TR>'
                  f'{note}'
                  f'<TR><TD ALIGN="LEFT"><TABLE BORDER="0" CELLBORDER="0" CELLSPACING="3" CELLPADDING="2">'
                  f'<TR>{cells}</TR></TABLE></TD></TR></TABLE>')
    else:
        header = ('<TABLE BORDER="0" CELLBORDER="0" CELLSPACING="0" CELLPADDING="4">'
                  f'<TR><TD ALIGN="LEFT"><FONT POINT-SIZE="26"><B>{esc(sp.title)}</B></FONT></TD></TR>'
                  f'<TR><TD ALIGN="LEFT"><FONT POINT-SIZE="17">{esc(sp.subtitle)}</FONT></TD></TR>'
                  f'<TR><TD ALIGN="LEFT"><FONT POINT-SIZE="13" COLOR="#777777">{esc(sp.note)}</FONT></TD></TR>'
                  f'{table}'
                  f'<TR><TD ALIGN="LEFT"><TABLE BORDER="0" CELLBORDER="0" CELLSPACING="3" CELLPADDING="2">'
                  f'<TR>{cells}</TR></TABLE></TD></TR></TABLE>')
    # set last, so that the clusters do not inherit this label
    L.append(f'  graph [label=<{header}>, labelloc=t, labeljust=l];')
    L.append("}")
    return "\n".join(L)


def build_dot(A, B, r, title=None) -> str:
    return _dot(A, B, _spec_single(A, B, r, title))


def build_combined_dot(A, B, results, title=None, cascades=None) -> str:
    return _dot(A, B, _spec_combined(A, B, results, title, cascades))


# ----------------------------------------------------------------------- render
def _dot_bytes(dot_text, fmt="png", dpi=100) -> bytes:
    """Run Graphviz on the text and return the picture; dot is searched with environment.find_dot()."""
    exe = find_dot()
    if exe is None:
        raise GraphvizMissing(install_hint())
    try:
        proc = subprocess.run([exe, f"-T{fmt}", f"-Gdpi={dpi}"], input=dot_text.encode("utf-8"),
                              capture_output=True, env=dot_environment(exe))
    except OSError as e:
        raise RuntimeError(f"cannot run {exe}: {e}") from e
    if proc.returncode != 0 or not proc.stdout:
        raise RuntimeError("dot failed: " + proc.stderr.decode("utf-8", "replace"))
    return proc.stdout


def _render_dot(dot_text, out_path, fmt, dpi) -> Path:
    """Write the picture; if that is impossible the .dot source is saved next to ``out_path``."""
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        data = _dot_bytes(dot_text, fmt, dpi)
    except RuntimeError as e:                      # GraphvizMissing is a RuntimeError, too
        dot_file = out_path.with_suffix(".dot")
        dot_file.write_text(dot_text, encoding="utf-8")
        if isinstance(e, GraphvizMissing):
            raise GraphvizMissing(f"{e} The DOT source was saved to {dot_file}") from None
        raise
    out_path.write_bytes(data)
    return out_path


def render(A, B, r, out_path, title=None, fmt="png", dpi=100) -> Path:
    """One mode.  On failure the .dot source is saved next to ``out_path``."""
    return _render_dot(build_dot(A, B, r, title), out_path, fmt, dpi)


def render_combined(A, B, results, out_path, title=None, cascades=None, fmt="png", dpi=100) -> Path:
    """Several modes on one picture.  results = [Result, ...]; cascades = {policy: Cascade} (optional)."""
    return _render_dot(build_combined_dot(A, B, results, title, cascades), out_path, fmt, dpi)


# ------------------------------------------------------------------ table picture (grid)
GRID_MARGIN, GRID_GAP, GRID_PAD = 24, 16, 10      # outer margin, gap between cells, padding inside a cell
GRID_GROUP_GAP = 44                               # gap between the blocks of different policies
GRID_MODE_ORDER = (EVERY, EXISTENCE)              # columns of a block, left to right
GRID_DEF_ORDER = (STRONG, SIMPLE)                 # rows of a block
GRID_COLUMN_TEXT = {EVERY: "every history must lead B to one state",
                    EXISTENCE: "some history may lead there; stuck ones are ignored"}
GRID_ROW_TEXT = {STRONG: "all histories (cycles allowed)",
                 SIMPLE: "only simple histories"}
GRID_POLICY_TEXT = {STRICT: "missing transition = STUCK", LENIENT: "missing transition is skipped"}


def grid_layout(col_w, row_h, left, head_h, top, margin=GRID_MARGIN, gap=GRID_GAP, groups=None,
                group_gap=GRID_GROUP_GAP):
    """Geometry of the table picture (pure function, so it can be tested).

    col_w, row_h : widths of the columns / heights of the rows of the cells
    left         : width of the column with the row captions (0: none)
    head_h       : height of the title banner at the top (0: none)
    top          : height of the rows with the captions of the columns (0: none)
    groups       : numbers of columns of the blocks side by side (sum = len(col_w)); between two blocks
                   the gap is ``group_gap`` instead of ``gap``
    Returns (x of every column, y of every row, total width, total height)."""
    groups = list(groups) if groups else [len(col_w)]
    if sum(groups) != len(col_w):
        raise ValueError("the sizes of the groups must add up to the number of columns")
    ends, n = set(), 0
    for g in groups[:-1]:
        n += g
        ends.add(n - 1)                                   # index of the last column of a block
    x0 = margin + (left + gap if left else 0)
    y0 = margin + (head_h + gap if head_h else 0) + (top + gap if top else 0)
    xs, x = [], x0
    for j, w in enumerate(col_w):
        xs.append(x)
        x += w + (group_gap if j in ends else gap)
    ys, y = [], y0
    for h in row_h:
        ys.append(y)
        y += h + gap
    return xs, ys, x - gap + margin, y - gap + margin


def _banner_dot(inner_html: str) -> str:
    return (f'digraph G {{ graph [bgcolor="white", pad="0.05"]; node [shape=plaintext, margin=0, '
            f'fontname="{FONT}"]; n [label=<{inner_html}>]; }}')


def _import_pillow():
    use_vendor()                                   # packages installed into .vendor by environment.py
    try:
        from PIL import Image, ImageDraw
    except ImportError as e:
        raise PillowMissing("the table picture needs the Pillow package; install it with: "
                            "python -m pip install -r requirements.txt") from e
    return Image, ImageDraw


def _caption_html(lines, size=22) -> str:
    """A grey caption box: first line bold, the others small."""
    rest = "".join(f'<BR/><FONT POINT-SIZE="14" COLOR="#555555">{esc(t)}</FONT>' for t in lines[1:])
    return ('<TABLE BORDER="0" CELLBORDER="1" CELLSPACING="0" CELLPADDING="7" BGCOLOR="#eeeeee" COLOR="#999999">'
            f'<TR><TD><FONT POINT-SIZE="{size}"><B>{esc(lines[0])}</B></FONT>{rest}</TD></TR></TABLE>')


def render_grid(A, B, results, out_path, title=None, cascades=None, dpi=80) -> Path:
    """ONE picture with a table of pictures.

    One block per policy, side by side (strict, lenient).  In a block rows = definitions (strong, simple)
    and columns = modes (every, existence): a 2x2 block for all modes.  With fewer modes the blocks are
    smaller.  Every cell is the picture of one mode with its verdict.  The cells are put together with
    Pillow; Graphviz draws every cell and every caption."""
    Image, ImageDraw = _import_pillow()
    pols = [p for p in POLICY_NAMES if any(r.policy == p for r in results)]
    defs = [d for d in GRID_DEF_ORDER if any(r.definition == d for r in results)]
    modes = [m for m in GRID_MODE_ORDER if any(r.mode == m for r in results)]
    cell = {(r.definition, r.mode, r.policy): r for r in results}
    q = results[0].q
    columns = [(p, m) for p in pols for m in modes]               # left to right: block of strict, block of lenient

    def to_image(dot_text):
        return Image.open(io.BytesIO(_dot_bytes(dot_text, "png", dpi))).convert("RGB")

    panels = {k: to_image(_dot(A, B, _spec_single(A, B, r, None, compact=True))) for k, r in cell.items()}
    pol_heads = {p: to_image(_banner_dot(_caption_html([f"policy: {p}", GRID_POLICY_TEXT[p]]))) for p in pols}
    col_heads = [to_image(_banner_dot(_caption_html([f"mode: {m}", GRID_COLUMN_TEXT[m]], 20))) for _, m in columns]
    row_heads = [to_image(_banner_dot(_caption_html([f"definition: {d}", GRID_ROW_TEXT[d]]))) for d in defs]
    cascade_line = ""
    if cascades:
        cascade_line = "   |   ".join(
            f"cascade, {p}: {_result_text(cascades[p])}" + (f" ({cascades[p].decided_by})" if cascades[p].decided_by else "")
            for p in pols if p in cascades)
    cascade_row = (f'<TR><TD ALIGN="LEFT"><FONT POINT-SIZE="15"><B>{esc(cascade_line)}</B></FONT></TD></TR>'
                   if cascade_line else "")
    header = to_image(_banner_dot(
        '<TABLE BORDER="0" CELLBORDER="0" CELLSPACING="0" CELLPADDING="4">'
        f'<TR><TD ALIGN="LEFT"><FONT POINT-SIZE="26"><B>{esc(title or DEFAULT_TITLE)}</B></FONT></TD></TR>'
        f'<TR><TD ALIGN="LEFT"><FONT POINT-SIZE="17">Current state of A: {esc(q)}   -   all {len(results)} '
        f'modes in one table</FONT></TD></TR>{cascade_row}'
        '<TR><TD ALIGN="LEFT"><FONT POINT-SIZE="13" COLOR="#777777">blocks: policies, rows: definitions, '
        'columns: modes; every cell is the picture of one mode (thick coloured paths are the witness '
        'histories, grey parts lie on no history)</FONT></TD></TR></TABLE>'))

    col_w = []
    for j, (p, m) in enumerate(columns):
        wp = [panels[(d, m, p)].width + 2 * GRID_PAD for d in defs if (d, m, p) in panels]
        col_w.append(max(wp + [col_heads[j].width]))
    row_h = [max(panels[(d, m, p)].height for (p, m) in columns if (d, m, p) in panels) + 2 * GRID_PAD
             for d in defs]
    left = max(b.width for b in row_heads)
    pol_h, col_h = max(b.height for b in pol_heads.values()), max(b.height for b in col_heads)
    top = pol_h + GRID_GAP // 2 + col_h
    xs, ys, width, height = grid_layout(col_w, row_h, left, header.height, top,
                                        groups=[len(modes)] * len(pols))
    width = max(width, 2 * GRID_MARGIN + header.width)

    canvas = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(canvas)
    canvas.paste(header, (GRID_MARGIN, GRID_MARGIN))
    pol_y = GRID_MARGIN + header.height + GRID_GAP
    col_y = pol_y + pol_h + GRID_GAP // 2
    for bi, p in enumerate(pols):                      # banner of a block, centred above its columns
        first, last = bi * len(modes), bi * len(modes) + len(modes) - 1
        x_a, x_b = xs[first], xs[last] + col_w[last]
        img = pol_heads[p]
        canvas.paste(img, (x_a + (x_b - x_a - img.width) // 2, pol_y))
    for j, img in enumerate(col_heads):
        canvas.paste(img, (xs[j] + (col_w[j] - img.width) // 2, col_y))
    for i, img in enumerate(row_heads):
        canvas.paste(img, (GRID_MARGIN, ys[i]))
    for j, (p, m) in enumerate(columns):
        for i, d in enumerate(defs):
            if (d, m, p) in panels:                    # centred horizontally, aligned to the top of the cell
                img = panels[(d, m, p)]
                canvas.paste(img, (xs[j] + (col_w[j] - img.width) // 2, ys[i] + GRID_PAD))
    for j in range(len(columns)):                      # the borders go last, on top of the cell pictures
        for i in range(len(defs)):
            draw.rectangle([xs[j], ys[i], xs[j] + col_w[j] - 1, ys[i] + row_h[i] - 1],
                           outline=(150, 150, 150), width=2)
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_path, "PNG")
    return out_path
