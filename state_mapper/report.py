"""Text reports: one explained block per result, the cascade, a summary with witness words, the table
for all states.  Every result comes with witness words (shortest histories)."""
from __future__ import annotations

from mapping import (AMBIGUOUS, CASCADE_ORDER, CRITERIA, EULER_REGION_TEXT, EVERY, EXISTENCE, LENIENT, SIMPLE,
                     STRICT, STRONG, STUCK, UNIQUE, UNREACHABLE, criterion_name, run_word)

DEF_TEXT = {
    STRONG: "strong - ALL words w with delta_A*(a0, w) = q count as histories (cycles allowed)",
    SIMPLE: "simple - only the SIMPLE histories count (the run of A visits no state twice)",
}
MODE_TEXT = {
    EVERY: "every - all the considered histories must lead B to one and the same state;\n"
           "              a history on which B gets stuck breaks it (STUCK)",
    EXISTENCE: "existence - the candidates are the states of B that SOME history leads to; a history on\n"
               "              which B gets stuck leads nowhere and is ignored (no candidate at all = STUCK)",
}
POLICY_TEXT = {
    STRICT: "strict  - a letter without a transition => the automaton is STUCK "
            "(in A: such a word is no history)",
    LENIENT: "lenient - a letter without a transition is skipped (the state stays)",
}


TABLE_CANDIDATES = 6          # candidates shown in a cell of the table for all states


def fmt_word(w) -> str:
    return '"' + " ".join(w) + '"' if w else '"" (empty word)'


def fmt_trace(t) -> str:
    parts = [t.start]
    for _, c, dst, skip in t.steps:
        parts += [f"-{c}[skipped]->" if skip else f"-{c}->", dst]
    if t.stuck is not None:
        parts.append(f"-{t.stuck[2]}-> X")
    return " ".join(parts)


def _tag(r) -> str:
    return f"[{r.criterion}/{r.policy}]"


def _stuck_info(w) -> str:
    i, s, c = w.b_trace.stuck
    return f"B has no transition on '{c}' in state '{s}' (letter #{i + 1} of the history)"


def _braces(items) -> str:
    return "{" + ", ".join(map(str, items)) + "}"


def short_verdict(r, limit=None) -> str:
    """'UNIQUE s2' | 'AMBIGUOUS {e, s2}' | 'STUCK' | 'UNREACHABLE' (works for Result and Cascade).
    ``limit``: show at most that many candidates (for the narrow cells of a table)."""
    if r.verdict == UNIQUE:
        return f"UNIQUE {r.p}"
    if r.verdict == AMBIGUOUS:
        c = list(r.candidates)
        if limit is not None and len(c) > limit:
            return "AMBIGUOUS " + _braces(c[:limit] + [f"... +{len(c) - limit}"])
        return "AMBIGUOUS " + _braces(c)
    return r.verdict


def witness_text(r) -> str:
    """The witness words of a result on one line."""
    if r.verdict == UNREACHABLE:
        reach = ", ".join(r.reach_words)
        return f"none: the states {{{reach}}} reachable from the start are closed under all transitions"
    if r.verdict == UNIQUE:
        return fmt_word(r.witnesses[0].word)
    if r.verdict == AMBIGUOUS:
        return "; ".join(f"{w.b_state}: {fmt_word(w.word)}" for w in r.witnesses)
    stuck = r.witnesses[0]
    where = _stuck_info(stuck)
    extra = [w for w in r.witnesses[1:] if w.b_state is not None]
    text = f"{fmt_word(stuck.word)}: {where}"
    if extra:
        text += "; other histories: " + "; ".join(f"{w.b_state}: {fmt_word(w.word)}" for w in extra)
    return text


# ---------------------------------------------------------------------- explain
def _outcome_block(w, lines, indent="      "):
    target = "STUCK" if w.b_state is None else w.b_state
    lines.append(f"  -> B ends in {target}; shortest such history: {fmt_word(w.word)}")
    lines.append(f"{indent}A: {fmt_trace(w.a_trace)}")
    lines.append(f"{indent}B: {fmt_trace(w.b_trace)}")


def format_result(r, A, B) -> str:
    """Step-by-step explanation of one result."""
    ex = r.mode == EXISTENCE
    L = [f"{_tag(r)} current state of A: '{r.q}'",
         f"  definition: {DEF_TEXT[r.definition]}",
         f"  mode      : {MODE_TEXT[r.mode]}",
         f"  policy    : {POLICY_TEXT[r.policy]}", ""]

    L.append("Step 1. Is the state reachable in A?")
    if r.verdict == UNREACHABLE:
        L.append(f"  No. States reachable from '{A.start}' (shortest word to each):")
        for s, w in r.reach_words.items():
            L.append(f"    {s:<12}{fmt_word(w)}")
        L.append(f"  This set is closed under all transitions of A and does not contain '{r.q}',")
        L.append("  so no word leads A from its start state to it: there are no histories.")
        L += ["", "Verdict: UNREACHABLE.  Witness: none (the closed set above is the certificate)."]
        return "\n".join(L)
    w0 = r.reach_words[r.q]
    L.append(f"  Yes. Shortest word: {fmt_word(w0)}")
    L.append(f"    A: {fmt_trace(run_word(A, w0, r.policy))}")

    L += ["", "Step 2. Collect the histories of the state"]
    if r.definition == STRONG:
        L.append(f"  Searched the product A x B from ({A.start}, {B.start}): "
                 f"{r.n_pairs} reachable pairs (state of A, state of B).")
        L.append(f"  Pairs whose A-component is '{r.q}' (X = B stuck), i.e. all possible endings of a history:")
        for a, b in r.pairs_with_q:
            L.append(f"    ({a}, {'X' if b is None else b})")
        L.append("  (the set of histories may be infinite; the product covers all of them)")
    else:
        L.append(f"  Enumerated all simple histories (runs of A without a repeated state): {r.n_histories} found.")
        for w, b in r.histories[:12]:
            L.append(f"      {fmt_word(w):<24} -> B: {'X (stuck)' if b is None else b}")
        if r.n_histories > 12:
            L.append(f"      ... and {r.n_histories - 12} more")
        ignored = [b for b in (r.all_endings or {}) if b not in r.endings]
        if ignored:
            L.append("  Histories that repeat a state of A lead B also to (ignored by simple):")
            for b in ignored:
                L.append(f"      {'X (stuck)' if b is None else b}: e.g. {fmt_word(r.all_endings[b])}")

    L += ["", "Step 3. Which states of B can a history lead to?" if ex else
          "Step 3. Where do the histories end in B?"]
    for w in r.witnesses:
        _outcome_block(w, L)
    if r.ignored_stuck:
        L.append("  Histories on which B gets stuck lead nowhere, so they give no candidate (ignored):")
        _outcome_block(r.ignored_stuck[0], L)

    L.append("")
    if r.verdict == UNIQUE:
        L.append(f"Verdict: UNIQUE.  State '{r.q}' of A corresponds to state '{r.p}' of B.")
        if ex:
            L.append(f"  '{r.p}' is the only state of B that a{'' if r.definition == STRONG else ' simple'} "
                     f"history of '{r.q}' can lead to.")
        else:
            L.append(f"  Every{'' if r.definition == STRONG else ' simple'} history ends in '{r.p}'.")
        L.append(f"  Witness: {fmt_word(r.witnesses[0].word)}.")
    elif r.verdict == AMBIGUOUS:
        L.append(f"Verdict: AMBIGUOUS.  Candidates: {', '.join(r.candidates)}.")
        L.append("  Different histories of the same state of A lead B to different states,")
        L.append("  so no single state of B corresponds to it. Witnesses:")
        for w in r.witnesses:
            L.append(f"    {w.b_state}: {fmt_word(w.word)}")
    else:                                                        # STUCK
        stuck = r.witnesses[0]
        if ex:
            L.append("Verdict: STUCK.  Every history makes B stuck: no history leads B to any state.")
        else:
            L.append("Verdict: STUCK.  B gets stuck on a history of the state.")
        L.append(f"  {_stuck_info(stuck)}.")
        L.append(f"  Witness history: {fmt_word(stuck.word)}.  (Use the lenient policy to skip such letters instead.)")
    return "\n".join(L)


# ----------------------------------------------------------------------- cascade
def _step_reason(prev, nxt) -> str:
    """Why the next criterion of the cascade may give another answer than the previous one."""
    pair = ((prev.definition, prev.mode), (nxt.definition, nxt.mode))
    if pair == ((STRONG, EVERY), (SIMPLE, EVERY)):
        ign = [b for b in prev.endings if b not in nxt.endings]
        if ign:
            return ("simple_every ignores the histories that repeat a state of A: "
                    + "; ".join(f"{'STUCK' if b is None else b} via {fmt_word(prev.endings[b])}" for b in ign))
        return "simple_every sees the same endings"
    if pair == ((SIMPLE, EVERY), (STRONG, EXISTENCE)):
        parts = []
        if None in prev.endings:
            parts.append("strong_existence ignores the histories on which B gets stuck")
        more = [b for b in nxt.endings if b is not None and b not in prev.endings]
        if more:
            parts.append("it takes the histories with cycles into account again: "
                         + "; ".join(f"{b} via {fmt_word(nxt.endings[b])}" for b in more))
        return "; ".join(parts) if parts else "strong_existence sees the same endings"
    if pair == ((STRONG, EXISTENCE), (SIMPLE, EXISTENCE)):
        dropped = [b for b in prev.candidates if b not in nxt.candidates]
        if nxt.verdict == STUCK:
            return "simple_existence: B cannot read any simple history of the state"
        if dropped:
            return ("simple_existence keeps only the candidates reached by simple histories; dropped: "
                    + ", ".join(dropped))
        return "simple_existence sees the same candidates"
    return ""


def format_cascade(c) -> str:
    """The cascade of one policy: which criterion decided and why the earlier ones did not."""
    if c.verdict == UNREACHABLE:
        return (f"[cascade/{c.policy}] UNREACHABLE: '{c.q}' cannot be reached from the start state of A; "
                "the cascade is not started")
    chain = " -> ".join(f"{r.criterion} {short_verdict(r)}" for r in c.steps)
    head = f"[cascade/{c.policy}] {chain}"
    if c.decided_by:
        out = [head, f"    => {short_verdict(c)}, decided by {c.decided_by}"]
    else:
        out = [head, f"    => no criterion gives UNIQUE; the outcome of the last one is reported: {short_verdict(c)}"]
    for prev, nxt in zip(c.steps, c.steps[1:]):
        if prev.verdict != UNIQUE:
            why = _step_reason(prev, nxt)
            if why:
                out.append(f"    {prev.criterion} -> {nxt.criterion}: {why}")
    if c.region is not None:
        out.append(f"    Euler diagram of the formal text, region {c.region}: {EULER_REGION_TEXT[c.region]}")
    return "\n".join(out)


# ----------------------------------------------------------------------- summary
def format_summary(q, results, cascades, policies) -> str:
    """Table of results with witness words: criteria x policies.  results: {(def, mode, policy): Result}."""
    out = [f"Summary for state '{q}' of A  (witness words are shortest histories)"]
    for pol in policies:
        rows = [(r.criterion, short_verdict(r), witness_text(r))
                for dm in CASCADE_ORDER for r in [results.get((dm[0], dm[1], pol))] if r is not None]
        c = cascades.get(pol)
        if c is not None:
            rows.append(("cascade", short_verdict(c),
                         f"decided by {c.decided_by}" if c.decided_by else
                         ("the cascade is not started" if c.verdict == UNREACHABLE else "no criterion gives UNIQUE")))
        if not rows:
            continue
        w1 = max(len("criterion"), *(len(r[0]) for r in rows))
        w2 = max(len("result"), *(len(r[1]) for r in rows))
        out.append(f"  policy {pol}")
        out.append(f"    {'criterion':<{w1}} | {'result':<{w2}} | witness words")
        out.append("    " + "-" * (w1 + w2 + 20))
        for name, res, wit in rows:
            out.append(f"    {name:<{w1}} | {res:<{w2}} | {wit}")
    return "\n".join(out)


# --------------------------------------------------------------- all-states table
def format_state_table(rows, policy, criteria, with_cascade, A_name="A") -> str:
    """rows: [(q, {(definition, mode): Result}, Cascade|None, [problems])] for all states of A."""
    names = [criterion_name(*dm) for dm in CASCADE_ORDER if criterion_name(*dm) in criteria]
    keys = [dm for dm in CASCADE_ORDER if criterion_name(*dm) in criteria]
    header = ["state"] + names + (["cascade"] if with_cascade else [])
    table = []
    for q, res, casc, _problems in rows:
        cells = [q] + [short_verdict(res[dm], TABLE_CANDIDATES) for dm in keys]
        if with_cascade:
            cells.append(short_verdict(casc, TABLE_CANDIDATES) + (f" ({casc.decided_by})" if casc.decided_by else ""))
        table.append(cells)
    widths = [max(len(header[i]), *(len(r[i]) for r in table)) for i in range(len(header))]
    line = lambda cells: "  " + " | ".join(f"{c:<{w}}" for c, w in zip(cells, widths)).rstrip()   # noqa: E731
    out = [f"all states of {A_name}, policy {policy}", line(header), "  " + "-" * (sum(widths) + 3 * (len(widths) - 1))]
    out += [line(r) for r in table]
    counts = ", ".join(f"{n} {sum(res[dm].verdict == UNIQUE for _, res, _, _ in rows)}/{len(rows)}"
                       for n, dm in zip(names, keys))
    out.append(f"  states with a unique counterpart: {counts}")
    if with_cascade:
        out.append(f"  cascade: unique for {sum(c.verdict == UNIQUE for _, _, c, _ in rows)}/{len(rows)} states")
    bad = [(q, p) for q, _, _, probs in rows for p in probs]
    if bad:
        out.append("  INCONSISTENT (this is a bug): " + "; ".join(f"{q}: {p}" for q, p in bad))
    return "\n".join(out)
