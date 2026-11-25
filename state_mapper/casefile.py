"""case.json: the description of one example, and the folders that contain examples.

case.json (only ``current_state_in_old_automaton`` is required)::

    {
      "title": "State mapping: old automaton A -> new automaton B",
      "description": "free text",
      "current_state_in_old_automaton": "S2",
      "expect": {
        "strong_every/strict":      {"verdict": "AMBIGUOUS", "possible_states": ["e", "s2"]},
        "simple_every/lenient":     {"verdict": "UNIQUE",    "possible_states": ["s2"]},
        "strong_existence/strict":  {"verdict": "STUCK"},
        "cascade/strict":           {"verdict": "UNIQUE", "possible_states": ["s2"], "decided_by": "simple_every"}
      }
    }

``expect`` keys are ``<criterion>/<policy>`` for the 4 criteria x 2 policies, and ``cascade/<policy>``.
``verdict`` is UNIQUE, AMBIGUOUS, STUCK or UNREACHABLE.  ``possible_states`` (optional) is compared as a
set for UNIQUE (the corresponding state) and AMBIGUOUS (the candidates); it is not compared for STUCK
and UNREACHABLE.  ``decided_by`` (cascade only, optional) is the criterion that gave UNIQUE, or null.

An example folder holds exactly three files:  <name>_old.<ext>,  <name>_new.<ext>  and  case.json.
Folders may be nested; every folder that contains any of these files is an example.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from mapping import CRITERIA, POLICY_NAMES, VERDICTS, split_criterion

CASE_NAME = "case.json"
TOP_KEYS = ("title", "description", "current_state_in_old_automaton", "expect")
EXPECT_KEYS = tuple(f"{c}/{p}" for p in POLICY_NAMES for c in CRITERIA) + tuple(f"cascade/{p}" for p in POLICY_NAMES)
_OLD = re.compile(r"^(?P<name>.+)_old\.(?P<ext>[^.]+)$", re.IGNORECASE)
_NEW = re.compile(r"^(?P<name>.+)_new\.(?P<ext>[^.]+)$", re.IGNORECASE)
_SKIP_DIRS = ("__pycache__",)


class CaseError(ValueError):
    """A case file or an example folder is wrong."""


@dataclass
class Expect:
    verdict: str
    possible_states: Optional[list] = None
    has_decided_by: bool = False
    decided_by: Optional[str] = None


@dataclass
class Case:
    path: Path
    state: str
    title: str = ""
    description: str = ""
    expect: dict = field(default_factory=dict)          # "strong_every/strict" -> Expect
    warnings: list = field(default_factory=list)


@dataclass
class ExampleFolder:
    path: Path
    rel: Path                  # path relative to the examples root (the same structure is used for the results)
    old: Path
    new: Path
    case: Path


# ---------------------------------------------------------------------- case.json
def _text(value, what, path):
    if value is None:
        return ""
    if not isinstance(value, str):
        raise CaseError(f"{path}: '{what}' must be a string")
    return value


def _state_names(value, what, path) -> list:
    if not isinstance(value, list):
        raise CaseError(f"{path}: {what} must be a list of state names")
    out = []
    for x in value:
        if isinstance(x, bool) or not isinstance(x, (str, int)) or str(x) == "":
            raise CaseError(f"{path}: {what} must contain state names (strings), got {x!r}")
        out.append(str(x))
    return out


def _parse_expect(key, value, path) -> Expect:
    where = f"{path}: expect['{key}']"
    if not isinstance(value, dict):
        raise CaseError(f"{where} must be an object like {{\"verdict\": \"UNIQUE\", \"possible_states\": [\"p\"]}}")
    allowed = {"verdict", "possible_states"} | ({"decided_by"} if key.startswith("cascade/") else set())
    extra = sorted(set(value) - allowed)
    if extra:
        raise CaseError(f"{where}: unknown field(s) {', '.join(extra)} (allowed: {', '.join(sorted(allowed))})")
    verdict = value.get("verdict")
    if not isinstance(verdict, str) or verdict.upper() not in VERDICTS:
        raise CaseError(f"{where}: 'verdict' must be one of {', '.join(VERDICTS)}, got {verdict!r}")
    verdict = verdict.upper()
    states = None
    if value.get("possible_states") is not None:
        states = _state_names(value["possible_states"], f"{where}.possible_states", path)
        if verdict == "UNIQUE" and len(set(states)) != 1:
            raise CaseError(f"{where}: UNIQUE needs exactly one state in 'possible_states', got {states}")
        if verdict == "AMBIGUOUS" and len(set(states)) < 2:
            raise CaseError(f"{where}: AMBIGUOUS needs at least two states in 'possible_states', got {states}")
    exp = Expect(verdict, states)
    if "decided_by" in value:
        d = value["decided_by"]
        if d is not None:
            if not isinstance(d, str):
                raise CaseError(f"{where}: 'decided_by' must be a criterion name or null")
            try:
                split_criterion(d)
            except ValueError as e:
                raise CaseError(f"{where}: {e}") from None
        exp.has_decided_by, exp.decided_by = True, d
    return exp


def load_case(path) -> Case:
    """Read and validate a case file; raises CaseError with a clear message."""
    path = Path(path)
    if not path.is_file():
        raise CaseError(f"case file not found: {path}")
    try:
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as e:
        raise CaseError(f"cannot read {path}: {e}") from e
    if not text.strip():
        raise CaseError(f"{path} is empty (it needs at least \"current_state_in_old_automaton\")")
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        raise CaseError(f"{path}: invalid JSON: {e}") from e
    if not isinstance(data, dict):
        raise CaseError(f"{path}: the top level must be a JSON object")
    if not data:
        raise CaseError(f"{path} is empty (it needs at least \"current_state_in_old_automaton\")")
    if "current_state_in_old_automaton" not in data:
        raise CaseError(f"{path}: the required field 'current_state_in_old_automaton' is missing")
    st = data["current_state_in_old_automaton"]
    if isinstance(st, bool) or not isinstance(st, (str, int)) or str(st).strip() == "":
        raise CaseError(f"{path}: 'current_state_in_old_automaton' must be a non-empty state name, got {st!r}")
    case = Case(path, str(st).strip(), _text(data.get("title"), "title", path),
                _text(data.get("description"), "description", path))
    unknown = sorted(set(data) - set(TOP_KEYS))
    if unknown:
        case.warnings.append(f"{path}: unknown field(s) ignored: {', '.join(unknown)}")
    expect = data.get("expect")
    if expect is not None:
        if not isinstance(expect, dict):
            raise CaseError(f"{path}: 'expect' must be an object")
        for key, value in expect.items():
            if key not in EXPECT_KEYS:
                raise CaseError(f"{path}: unknown key '{key}' in 'expect'; allowed keys: {', '.join(EXPECT_KEYS)}")
            case.expect[key] = _parse_expect(key, value, path)
    return case


# ----------------------------------------------------------------- expectations
@dataclass
class Check:
    key: str
    ok: bool
    expected: str
    actual: str


def _describe(verdict, states, decided_by=None, has_decided_by=False) -> str:
    text = verdict + (" {" + ", ".join(states) + "}" if states else "")
    if has_decided_by:
        text += f" (decided by {decided_by})"
    return text


def check_expectations(case: Case, results: dict, cascades: dict) -> list:
    """Compare the results with ``case.expect``; only the combinations that were run are checked.

    results : {(definition, mode, policy): Result};  cascades : {policy: Cascade}"""
    by_key = {f"{r.criterion}/{r.policy}": r for r in results.values()}
    checks = []
    for key, exp in case.expect.items():
        if key.startswith("cascade/"):
            r = cascades.get(key.split("/", 1)[1])
        else:
            r = by_key.get(key)
        if r is None:
            continue
        if r.verdict == "UNIQUE":
            got_states = [r.p]
        elif r.verdict == "AMBIGUOUS":
            got_states = list(r.candidates)
        else:
            got_states = []
        ok = exp.verdict == r.verdict
        if ok and exp.possible_states is not None and r.verdict in ("UNIQUE", "AMBIGUOUS"):
            ok = set(exp.possible_states) == set(got_states)
        decided = getattr(r, "decided_by", None)
        if ok and exp.has_decided_by:
            ok = exp.decided_by == decided
        shown = exp.possible_states if r.verdict in ("UNIQUE", "AMBIGUOUS") else None
        expected = _describe(exp.verdict, shown if shown is not None else None, exp.decided_by, exp.has_decided_by)
        actual = _describe(r.verdict, got_states, decided, exp.has_decided_by)
        checks.append(Check(key, ok, expected, actual))
    return checks


# ------------------------------------------------------------------- the folders
def _classify(name: str):
    if name.lower() == CASE_NAME:
        return "case"
    if _OLD.match(name):
        return "old"
    if _NEW.match(name):
        return "new"
    return None


def discover_examples(root) -> tuple:
    """Walk ``root`` down to the folders that hold an example.

    Returns (examples, errors): a list of ExampleFolder (sorted by path) and a list of messages about
    folders that are not valid examples (a missing or ambiguous file, an empty folder, ...).
    A folder that holds none of the example files and has subfolders is just a container."""
    root = Path(root)
    if not root.is_dir():
        raise CaseError(f"examples folder not found: {root}")
    examples, errors = [], []

    def visit(folder: Path):
        entries = sorted(folder.iterdir(), key=lambda p: p.name.lower())
        files = [p for p in entries if p.is_file()]
        subdirs = [p for p in entries if p.is_dir() and not p.name.startswith(".") and p.name not in _SKIP_DIRS]
        kinds = {"old": [], "new": [], "case": []}
        for f in files:
            k = _classify(f.name)
            if k:
                kinds[k].append(f)
        rel = folder.relative_to(root) if folder != root else Path(root.name)
        if any(kinds.values()):
            problems = []
            for k, label in (("old", "<name>_old.<ext>"), ("new", "<name>_new.<ext>"), ("case", CASE_NAME)):
                if not kinds[k]:
                    problems.append(f"no file {label}")
                elif len(kinds[k]) > 1:
                    problems.append(f"several files {label}: {', '.join(f.name for f in kinds[k])}")
            if problems:
                errors.append(f"{rel.as_posix()}: " + "; ".join(problems))
            else:
                examples.append(ExampleFolder(folder, rel, kinds["old"][0], kinds["new"][0], kinds["case"][0]))
        elif not subdirs:
            errors.append(f"{rel.as_posix()}: the folder contains no example files and no subfolders "
                          f"(expected <name>_old.<ext>, <name>_new.<ext> and {CASE_NAME})")
        for d in subdirs:
            visit(d)

    visit(root)
    examples.sort(key=lambda e: e.rel.as_posix().lower())
    return examples, errors


def select_examples(examples: list, filters: list) -> list:
    """Examples whose path matches a filter: the whole relative path, a folder of it, the name of the
    example folder, a prefix of that name or a part of the path."""
    if not filters:
        return list(examples)
    chosen = []
    for f in filters:
        f = f.replace("\\", "/").strip("/")
        hits = [e for e in examples
                if e.rel.as_posix() == f or e.rel.as_posix().startswith(f + "/") or e.path.name == f
                or e.path.name.startswith(f) or f in e.rel.as_posix()]
        if not hits:
            raise CaseError(f"no example matches '{f}'")
        chosen += [e for e in hits if e not in chosen]
    return chosen
