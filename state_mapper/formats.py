"""Readers for popular automaton file formats.  The format is detected automatically.

  .json          JSON, several common dialects (see ``_json_to_parts``):
                   {"start": "S0", "transitions": [["S0", "a", "S1"], ...]}
                   {"initial_state": "q0", "input_symbols": [...],
                    "transitions": {"q0": {"a": "q1"}, ...}}              (python 'automata-lib' style)
                   {"transitions": [{"from": "q0", "symbol": "a", "to": "q1"}, ...], ...}
  .dot / .gv     Graphviz: edges with ``label``; the start state is the target of an unlabelled arrow
                 from an invisible node (``shape=point/none``)
  .jff / .xml    JFLAP (XML) finite automata; ``.xml`` also accepts a simple generic XML layout
                 (<state id=".." initial="true"/>, <transition from=".." to=".." label=".."/>)
  .att/.fsm/.fst AT&T / OpenFst text format: ``src dst label [olabel] [weight]`` per arc, final states
                 on their own lines; the start state is the state of the first line
  .aut           the project's own text format (see automaton.py)

In every format a transition label may be a letter, a list ``a,b``, ``*`` (any letter) or ``!a`` (any
letter except a).  Final / accepting states are read where the format has them, but they are ignored:
the formal text has no accepting states (every state is admissible).
"""
from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path

from automaton import (_KEYVAL, _TRANSITION, EPSILON_NAMES, Automaton, AutomatonError, build_automaton,
                       parse_automaton)

# values of the --format option; gv = dot, xml = jff (JFLAP and generic XML), fsm = fst = att
FORMATS = ("auto", "aut", "json", "dot", "gv", "jff", "xml", "att", "fsm", "fst")
_PARSER_OF = {"aut": "aut", "json": "json", "dot": "dot", "gv": "dot", "jff": "xml", "xml": "xml",
              "att": "att", "fsm": "att", "fst": "att"}
_EXTENSIONS = {".aut": "aut", ".json": "json", ".dot": "dot", ".gv": "gv", ".jff": "jff", ".jflap": "jff",
               ".xml": "xml", ".fsm": "fsm", ".att": "att", ".fst": "fst"}


# ------------------------------------------------------------------- detection
def _strip_dot_comments(text: str) -> str:
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    text = re.sub(r"(?m)^\s*#.*$", "", text)
    return re.sub(r"//[^\n]*", "", text)


def detect_format(path: Path, text: str) -> str:
    """Name of the format of a file: by extension, otherwise by content."""
    fmt = _EXTENSIONS.get(path.suffix.lower())
    if fmt:
        return fmt
    s = text.lstrip("\ufeff \t\r\n")
    if s.startswith(("{", "[")):
        return "json"
    if s.startswith("<"):
        return "xml"
    if re.search(r"\b(?:di)?graph\b[^{]*\{", _strip_dot_comments(text)):
        return "dot"
    lines = [ln.split("#", 1)[0].strip() for ln in text.splitlines()]
    lines = [ln for ln in lines if ln]
    if any(_KEYVAL.match(ln) or _TRANSITION.match(ln) for ln in lines):
        return "aut"
    if lines and all(1 <= len(ln.split()) <= 5 for ln in lines) and any(len(ln.split()) >= 3 for ln in lines):
        return "att"
    raise AutomatonError(f"{path}: cannot detect the file format; use --format {{{','.join(FORMATS[1:])}}}")


# ------------------------------------------------------------------------ JSON
def _pick(d: dict, keys):
    low = {str(k).lower(): v for k, v in d.items()}
    for k in keys:
        if k.lower() in low:
            return low[k.lower()], True
    return None, False


def _scalar(x, what, source):
    if isinstance(x, (list, tuple)):
        if len(x) != 1:
            raise AutomatonError(f"{source}: {what} must be a single value, got {x!r}")
        x = x[0]
    if isinstance(x, (dict, bool)) or x is None:
        raise AutomatonError(f"{source}: bad {what}: {x!r}")
    return str(x)


def _label_of(x, source) -> str:
    if isinstance(x, (list, tuple)):
        return ",".join(_scalar(i, "letter", source) for i in x)
    return _scalar(x, "letter", source)


def _json_to_parts(data, source):
    if isinstance(data, list):
        data = {"transitions": data}
    if not isinstance(data, dict):
        raise AutomatonError(f"{source}: JSON must be an object (or a list of transitions)")

    start, has = _pick(data, ("start", "initial", "initial_state", "start_state", "init", "q0",
                              "initial_states", "start_states"))
    start = _scalar(start, "start state", source) if has else None
    acc, has = _pick(data, ("accept", "accepting", "accepting_states", "accept_states", "final",
                            "finals", "final_states", "F", "accepted"))
    accepting = [_scalar(x, "accepting state", source) for x in acc] if has and isinstance(acc, list) else (
        [_scalar(acc, "accepting state", source)] if has and acc is not None else [])
    alpha, has = _pick(data, ("alphabet", "input_symbols", "sigma", "symbols"))
    alphabet = [_scalar(x, "letter", source) for x in alpha] if has and isinstance(alpha, list) else []

    states = []
    st, has = _pick(data, ("states", "Q"))
    if has and isinstance(st, list):
        for item in st:
            if isinstance(item, dict):
                name, ok = _pick(item, ("name", "id", "label", "state"))
                if not ok:
                    raise AutomatonError(f"{source}: state object without a name: {item!r}")
                name = _scalar(name, "state name", source)
                states.append(name)
                init, _ = _pick(item, ("initial", "start", "is_initial"))
                fin, _ = _pick(item, ("final", "accepting", "accept", "is_final"))
                if init is True and start is None:
                    start = name
                if fin is True:
                    accepting.append(name)
            else:
                states.append(_scalar(item, "state name", source))

    trs = []
    tr, has = _pick(data, ("transitions", "delta", "edges", "arcs"))
    if not has:
        raise AutomatonError(f"{source}: no 'transitions' in the JSON file")
    if isinstance(tr, dict):                               # {"q0": {"a": "q1"}}
        for src, row in tr.items():
            if not isinstance(row, dict):
                raise AutomatonError(f"{source}: transitions of '{src}' must be an object letter -> state")
            for letter, dst in row.items():
                for d in (dst if isinstance(dst, list) else [dst]):
                    trs.append((str(src), str(letter), _scalar(d, "target state", source)))
    elif isinstance(tr, list):
        for item in tr:
            if isinstance(item, (list, tuple)) and len(item) == 3:       # ["S0", "a", "S1"]
                trs.append((_scalar(item[0], "source state", source), _label_of(item[1], source),
                            _scalar(item[2], "target state", source)))
            elif isinstance(item, dict):                                  # {"from":..,"symbol":..,"to":..}
                src, o1 = _pick(item, ("from", "src", "source", "state", "current", "origin"))
                let, o2 = _pick(item, ("symbol", "letter", "label", "input", "on", "char", "read", "sym", "event"))
                dst, o3 = _pick(item, ("to", "dst", "target", "next", "next_state", "dest", "destination"))
                if not (o1 and o2 and o3):
                    raise AutomatonError(f"{source}: transition object needs from/symbol/to: {item!r}")
                trs.append((_scalar(src, "source state", source), _label_of(let, source),
                            _scalar(dst, "target state", source)))
            else:
                raise AutomatonError(f"{source}: cannot read transition {item!r}")
    else:
        raise AutomatonError(f"{source}: 'transitions' must be a list or an object")
    name, _ = _pick(data, ("name", "title"))
    return dict(name=str(name) if name else "", start=start, transitions=trs, states=states,
                accepting=accepting, alphabet=alphabet)


def parse_json(text: str, source: str) -> Automaton:
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        raise AutomatonError(f"{source}: invalid JSON: {e}") from e
    parts = _json_to_parts(data, source)
    if parts["start"] is None:
        raise AutomatonError(f"{source}: no start state (expected key 'start' or 'initial_state')")
    return build_automaton(source, **parts)


# ------------------------------------------------------------------------- DOT
_ID = r'"(?:[^"\\]|\\.)*"|[^\s"\[\]=;,{}]+'


def _unquote(x: str) -> str:
    x = x.strip()
    if len(x) >= 2 and x[0] == '"' and x[-1] == '"':
        x = x[1:-1].replace('\\"', '"')
    if x.startswith("<") and x.endswith(">"):           # HTML-like label: drop the tags
        x = re.sub(r"<[^>]*>", "", x[1:-1])
    return x.strip()


def _dot_statements(text: str):
    """Split DOT text into statements (braces, ';' and newlines outside quotes/brackets separate)."""
    out, cur, quote, depth = [], [], False, 0
    i = 0
    while i < len(text):
        ch = text[i]
        if quote:
            cur.append(ch)
            if ch == "\\" and i + 1 < len(text):
                cur.append(text[i + 1])
                i += 1
            elif ch == '"':
                quote = False
        elif ch == '"':
            quote = True
            cur.append(ch)
        elif ch == "[":
            depth += 1
            cur.append(ch)
        elif ch == "]":
            depth = max(0, depth - 1)
            cur.append(ch)
        elif depth == 0 and ch in "{};\n":
            out.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
        i += 1
    out.append("".join(cur))
    return [s.strip() for s in out if s.strip()]


def _dot_attrs(s: str) -> dict:
    return {m.group(1).lower(): _unquote(m.group(2))
            for m in re.finditer(r'(\w+)\s*=\s*("(?:[^"\\]|\\.)*"|<[^>]*>|[^,;\s\]]+)', s)}


def _dot_node_id(raw: str) -> str:
    """Name of a node in an edge statement: a quoted name is taken as it is, a ':port' suffix is dropped."""
    raw = raw.strip()
    if not raw.startswith('"'):
        raw = re.sub(r":\w+(?::\w+)?$", "", raw)
    return _unquote(raw)


def _dot_label(label: str) -> str:
    """Line breaks inside a DOT label (\\n, \\l, \\r) separate letters like a comma does."""
    return re.sub(r"\\[nlr]", ",", label).replace("\n", ",").strip(" ,")


def parse_dot(text: str, source: str) -> Automaton:
    nodes, edges = {}, []                      # name -> attrs ; (src, dst, attrs)
    shape, gname = "ellipse", ""

    def touch(n):
        if n not in nodes:
            nodes[n] = {"shape": shape}
        return nodes[n]

    for stmt in _dot_statements(_strip_dot_comments(text)):
        m = re.match(r"^(?:strict\s+)?(?:di)?graph\b\s*(.*)$", stmt, re.I | re.S)
        if m:
            gname = _unquote(m.group(1)) if m.group(1) else ""
            continue
        if re.match(r"^subgraph\b", stmt, re.I) or re.match(r"^\w+\s*=\s*[^\[]+$", stmt):
            continue
        br = stmt.find("[")
        head, attrs = (stmt[:br], _dot_attrs(stmt[br:])) if br >= 0 else (stmt, {})
        head = head.strip()
        low = head.lower()
        if low in ("node", "edge", "graph"):
            if low == "node":
                shape = attrs.get("shape", shape)
            continue
        if "->" in head or "--" in head:
            ids = [_dot_node_id(x) for x in re.split(r"->|--", head)]
            for n in ids:
                touch(n)
            for u, v in zip(ids, ids[1:]):
                edges.append((u, v, attrs))
        else:
            for tok in re.findall(_ID, head):
                node = touch(_unquote(tok))
                if "shape" in attrs:
                    node["shape"] = attrs["shape"]

    incoming = {v for _, v, _ in edges}

    def unlabeled(e) -> bool:
        return not e[2].get("label", "").strip()

    entry = set()                              # invisible nodes that only mark the start state
    for n, a in nodes.items():
        outs = [e for e in edges if e[0] == n]
        if n in incoming or not outs:
            continue
        if a["shape"] in ("point", "none", "plaintext", "plain") or all(unlabeled(e) for e in outs):
            entry.add(n)
    start, real = [], []
    for u, v, a in edges:
        if u in entry and not a.get("label", "").strip():
            start.append(v)
        elif u in entry:
            raise AutomatonError(f"{source}: node '{u}' looks like a start marker but has a labelled edge")
        else:
            real.append((u, v, a))
    if len(set(start)) != 1:
        raise AutomatonError(f"{source}: need exactly one start arrow (an unlabelled edge from an invisible "
                             f"'point' node); found {len(set(start))}")
    trs = []
    for u, v, a in real:
        label = _dot_label(a.get("label", ""))
        if not label:
            raise AutomatonError(f"{source}: edge {u} -> {v} has no label")
        if label.lower() in EPSILON_NAMES:
            raise AutomatonError(f"{source}: epsilon transitions are not supported (edge {u} -> {v})")
        trs.append((u, label, v))
    states = [n for n in nodes if n not in entry]
    return build_automaton(source, gname, start[0], trs, states)


# -------------------------------------------------------------------- JFLAP / XML
def _local(tag) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _child(el, *names):
    for ch in el:
        if _local(ch.tag).lower() in names:
            return ch
    return None


def _attr_or_child(el, names):
    """Value of the first attribute / child element of ``el`` with one of the names; (None) if absent."""
    low = {k.lower(): v for k, v in el.attrib.items()}
    for n in names:
        if n in low:
            return low[n]
    ch = _child(el, *names)
    if ch is not None:
        return (ch.text or "").strip()
    return None


def parse_xml(text: str, source: str) -> Automaton:
    """JFLAP (.jff) finite automata, or a simple generic XML layout."""
    try:
        root = ET.fromstring(text)
    except ET.ParseError as e:
        raise AutomatonError(f"{source}: invalid XML: {e}") from e
    auto = root if _local(root.tag) == "automaton" else next(
        (e for e in root.iter() if _local(e.tag) == "automaton"), root)
    kind = next((e.text or "" for e in root.iter() if _local(e.tag) == "type"), None)
    if kind is not None and kind.strip() not in ("", "fa"):
        raise AutomatonError(f"{source}: only finite automata (<type>fa</type>) are supported, got '{kind.strip()}'")

    states = [e for e in auto.iter() if _local(e.tag) == "state"]
    trans = [e for e in auto.iter() if _local(e.tag) == "transition"]
    names, order, start, accepting = {}, [], [], []
    for st in states:
        sid = st.get("id", st.get("name"))
        if sid is None:
            raise AutomatonError(f"{source}: <state> without id")
        nm = st.get("name")
        if nm is None:
            nm = f"q{sid}" if sid.isdigit() else sid
        names[sid] = nm
    if len(set(names.values())) != len(names):                  # names must be unique
        names = {k: f"{v}#{k}" for k, v in names.items()}
    for st in states:
        sid = st.get("id", st.get("name"))
        n = names[sid]
        order.append(n)
        flag = (st.get("initial") or "").lower() in ("true", "1", "yes")
        if flag or _child(st, "initial") is not None:
            start.append(n)
        fin = (st.get("final") or st.get("accepting") or "").lower() in ("true", "1", "yes")
        if fin or _child(st, "final") is not None:
            accepting.append(n)
    declared_start = auto.get("initial") or auto.get("start")
    if declared_start and not start:
        start.append(names.get(declared_start, declared_start))
    if len(set(start)) != 1:
        raise AutomatonError(f"{source}: expected exactly one initial state (<initial/>), found {len(set(start))}")

    def resolve(ref, what):
        if ref in names:
            return names[ref]
        if not states:                                  # no <state> elements: states come from the transitions
            return ref
        raise AutomatonError(f"{source}: transition refers to an unknown state {what} '{ref}'")

    trs = []
    for tr in trans:
        f = _attr_or_child(tr, ("from", "source", "src"))
        t = _attr_or_child(tr, ("to", "target", "dst", "dest"))
        letter = _attr_or_child(tr, ("read", "label", "symbol", "letter", "input", "on"))
        if f is None or t is None:
            raise AutomatonError(f"{source}: <transition> needs 'from' and 'to'")
        if not letter or letter.strip().lower() in EPSILON_NAMES:
            raise AutomatonError(f"{source}: epsilon (lambda) transitions are not supported")
        trs.append((resolve(f, "id"), letter.strip(), resolve(t, "id")))
    inside = {id(x) for tr in trans for x in tr.iter()}           # <symbol> inside a transition is a label
    alphabet = [(e.text or "").strip() for e in auto.iter()
                if _local(e.tag) in ("symbol", "letter") and id(e) not in inside and (e.text or "").strip()]
    return build_automaton(source, auto.get("name", ""), start[0], trs, order, accepting, alphabet)


# ----------------------------------------------------------- AT&T / OpenFst text
def parse_att(text: str, source: str) -> Automaton:
    start, trs, finals = None, [], []
    for n, raw in enumerate(text.splitlines(), 1):
        t = raw.split("#", 1)[0].split()
        if not t:
            continue
        if len(t) >= 3:
            if len(t) > 5:
                raise AutomatonError(f"{source}:{n}: cannot parse line {raw.strip()!r}")
            if t[2].lower() in EPSILON_NAMES:
                raise AutomatonError(f"{source}:{n}: epsilon transitions are not supported")
            start = start if start is not None else t[0]
            trs.append((t[0], t[2], t[1]))
        else:                                         # "state [weight]": a final state
            start = start if start is not None else t[0]
            finals.append(t[0])
    if start is None:
        raise AutomatonError(f"{source}: the file is empty")
    return build_automaton(source, "", start, trs, accepting=finals)


# ------------------------------------------------------------------------ driver
def load_automaton(path, fmt: str = "auto") -> Automaton:
    path = Path(path)
    if fmt not in FORMATS:
        raise AutomatonError(f"unknown format '{fmt}' (choose from {', '.join(FORMATS)})")
    try:
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as e:
        raise AutomatonError(f"cannot read {path}: {e}") from e
    kind = detect_format(path, text) if fmt == "auto" else fmt
    parser = {"aut": parse_automaton, "json": parse_json, "dot": parse_dot,
              "xml": parse_xml, "att": parse_att}[_PARSER_OF[kind]]
    a = parser(text, str(path))
    if not a.name:
        a.name = path.stem
    return a
