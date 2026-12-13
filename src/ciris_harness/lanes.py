"""Lanes (H13): one suite run spread over several runners, for a run that starts no node.

A run is NO-NODE when, as workflow INPUTS, mode is `suite`, `server` is `none` and `topology` is empty, and its
resolved plan starts nothing either (no spec topology, no spec server, no schedule, no faults, no `scenario:`, no
platform legs). Such a run holds no mesh: the workflow gives it a concurrency group of its own run (the expression
is evaluated from the inputs alone, so the inputs are what count), its time is capped at capped.SUITE_CAP_MINUTES,
and its suites run on `lanes: <n>` runners at once (1..MAX_LANES) in the workflow's `suite` job. Every other run
keeps one mesh per repository, and `lanes` other than 1 is `unimplemented` for it. `pool:<n>` is H13b.

THE DEAL. A suite may declare `cases: <path>`, relative to the consumer's checkout: a JSON list of
`{"name": str, "weight": number}` (weight optional, default 1, > 0; names non-empty and unique; no other member).
`resolve` reads it and deals the names over the lanes: sorted by weight descending, ties by the sha256 of the name
(hex, ascending), each to the lane with the least total weight so far (ties: the lowest lane number). Lanes are
numbered from 1. More lanes than cases is refused, naming how many would be used: no empty lane ever runs. Each lane
writes its slice (a JSON list of names, exactly the bytes slice_bytes gives) into the suite's work directory and
hands its path to the command as `{slice}`; `{lane}` and `{lanes}` are always filled (1 and 1 outside lanes).

COMPLETENESS. At the verdict merge, for each suite with `cases`, the names the lanes' reports name must be the
cases list exactly, each from the lane it was dealt to: a missing name, a duplicate (two lanes, or twice in one), an
extra name or a name reported by another lane than its own is an `error`, named;
a case reported as skipped is present but `unimplemented`, never a pass. A planned lane with no record is an
`error` by name (verdict.py).
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from pathlib import Path
from typing import Optional

#: The most lanes one run may ask for.
MAX_LANES = 32
#: The most bytes of JSON a plan carrying the deal may be: GitHub caps a job's outputs at 1 MB, and the verdict
#: job's command line carries the plan again (`--planned`).
MAX_PLAN_BYTES = 64 * 1024
#: Report formats that list every test they ran, passing ones included: a suite with `cases` needs one.
CASE_FORMATS = ("json", "junit", "agent")
CASE_KEYS = {"name", "weight"}
#: The file a lane writes its slice to, inside the suite's own work directory.
SLICE_FILE = "slice.json"
#: The directory, inside the suite's own work directory (`{work}/evidence/`), whose files a lane uploads as its
#: evidence artifact (harness-evidence-suite-<lane>), never into its records.
EVIDENCE_DIR = "evidence"


class LanesError(ValueError):
    """A cases file or a lane count the run cannot deal; the message names it."""


def name_sha(name: str) -> str:
    return hashlib.sha256(name.encode("utf-8")).hexdigest()


def slice_bytes(names: list) -> bytes:
    """The exact bytes of a slice file: its sha256 is the slice's."""
    return json.dumps(list(names), separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def slice_sha256(names: list) -> str:
    return hashlib.sha256(slice_bytes(names)).hexdigest()


def parse_cases(raw: bytes, where: str) -> tuple[list[dict], list[str]]:
    """([{name, weight}], the names whose weight defaulted to 1) from a cases file's bytes; LanesError naming the
    first thing wrong."""
    try:
        doc = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as e:
        raise LanesError(f"{where}: not JSON ({e})") from None
    if not isinstance(doc, list) or not doc:
        raise LanesError(f"{where}: a non-empty JSON list of {{\"name\": str, \"weight\": number}}")
    out, defaulted, seen = [], [], set()
    for i, c in enumerate(doc):
        if not isinstance(c, dict):
            raise LanesError(f"{where}[{i}]: an object {{\"name\": str, \"weight\": number}}, not {c!r}")
        bad = sorted(set(c) - CASE_KEYS)
        if bad:
            raise LanesError(f"{where}[{i}]: unknown member(s) {bad}; a case has {sorted(CASE_KEYS)}")
        name = c.get("name")
        if not isinstance(name, str) or not name.strip():
            raise LanesError(f"{where}[{i}]: `name` is a non-empty string, not {name!r}")
        if name in seen:
            raise LanesError(f"{where}[{i}]: the name {name!r} is given twice; names are unique")
        seen.add(name)
        if "weight" in c:
            w = c["weight"]
            if isinstance(w, bool) or not isinstance(w, (int, float)) or not w > 0 or w != w or w == float("inf"):
                raise LanesError(f"{where}[{i}] ({name}): `weight` is a number above 0, not {w!r}")
        else:
            w = 1
            defaulted.append(name)
        out.append({"name": name, "weight": w})
    return out, defaulted


def cases_path(root: Path, rel: str, where: str) -> Path:
    """The cases file, inside the consumer's checkout (an absolute path or `..` out of it is refused)."""
    root = Path(root).resolve()
    p = (root / rel).resolve()
    if Path(rel).is_absolute() or not p.is_relative_to(root):
        raise LanesError(f"{where}: {rel!r} is a path inside the consumer's checkout")
    if not p.is_file():
        raise LanesError(f"{where}: {rel!r} is not a file in the consumer's checkout")
    return p


def load_cases(root: Path, rel: str, where: str) -> tuple[list[dict], list[str], str]:
    """(cases, defaulted names, sha256 of the file's bytes)."""
    raw = cases_path(root, rel, where).read_bytes()
    cases, defaulted = parse_cases(raw, where)
    return cases, defaulted, hashlib.sha256(raw).hexdigest()


def deal(cases: list[dict], lanes: int, where: str = "cases") -> list[list[str]]:
    """The names dealt over `lanes` lanes (index 0 is lane 1), deterministically: weight descending, ties by
    sha256(name) ascending, each to the lane with the least total so far, ties to the lowest lane."""
    if not isinstance(lanes, int) or lanes < 1:
        raise LanesError(f"{where}: lanes is a whole number from 1, not {lanes!r}")
    if lanes > len(cases):
        raise LanesError(f"{where}: {lanes} lanes for {len(cases)} cases would leave a lane empty; at most "
                         f"{len(cases)} lanes would be used (ask for lanes: {len(cases)} or fewer)")
    order = sorted(cases, key=lambda c: (-c["weight"], name_sha(c["name"])))
    out: list[list[str]] = [[] for _ in range(lanes)]
    total = [0.0] * lanes
    for c in order:
        i = min(range(lanes), key=lambda k: (total[k], k))
        out[i].append(c["name"])
        total[i] += c["weight"]
    return out


def plan(root: Path, suites: list, lanes: int, where: str = "run spec") -> dict:
    """{suite name: the deal} for every suite with `cases`: the file, its sha256, the names that defaulted, and
    each lane's names, total weight and slice sha256. Every suite's deal is over the same `lanes`."""
    out = {}
    for s in suites:
        if not getattr(s, "cases", ""):
            continue
        w = f"{where}: suites.{s.name}.cases"
        if s.format not in CASE_FORMATS:
            raise LanesError(f"{w}: completeness needs a report that lists every test it ran, passing ones too "
                             f"(format {' | '.join(CASE_FORMATS)}); format {s.format} does not")
        cases, defaulted, sha = load_cases(root, s.cases, w)
        weight = {c["name"]: c["weight"] for c in cases}
        dealt = deal(cases, lanes, w)
        out[s.name] = {"cases": s.cases, "cases_sha256": sha, "count": len(cases), "defaulted": defaulted,
                       "lanes": [{"lane": i + 1, "names": names, "weight": sum(weight[n] for n in names),
                                  "sha256": slice_sha256(names)} for i, names in enumerate(dealt)]}
    return out


def slices_for(deal_doc: dict, lane: int) -> dict:
    """The `slices` member of lane `lane`'s chunk: {suite: {names, sha256, cases, cases_sha256}}."""
    out = {}
    for suite, d in (deal_doc or {}).items():
        row = d["lanes"][lane - 1]
        out[suite] = {"names": row["names"], "sha256": row["sha256"], "cases": d["cases"],
                      "cases_sha256": d["cases_sha256"]}
    return out


def entries(chunk: dict, lanes: int, deal_doc: dict) -> list[dict]:
    """The `suite` job's matrix: the mesh chunk once per lane, named `lane-<n>`, with its lane, the lane count and
    its slices."""
    return [{**chunk, "chunk": f"lane-{n}", "lane": n, "lanes": lanes, "no_node": True,
             "slices": slices_for(deal_doc, n)} for n in range(1, lanes + 1)]


def plan_json(entries_: list) -> str:
    """A plan as resolve writes it to its output (resolve.write_outputs)."""
    return json.dumps(entries_, separators=(",", ":"), sort_keys=True)


def plan_too_big(what: str, entries_: list) -> str:
    """Why a plan cannot be handed on ("" when it can)."""
    n = len(plan_json(entries_).encode("utf-8"))
    if n <= MAX_PLAN_BYTES:
        return ""
    return (f"the {what} plan is {n} bytes of JSON, over the {MAX_PLAN_BYTES} a plan carrying the deal may be "
            "(GitHub caps a job's outputs at 1 MB, and the verdict's command line carries the plan again): fewer "
            "cases, or shorter names")


def check_slice(root: Path, suite: str, sl: dict) -> str:
    """Why this lane's slice cannot be trusted ("" when it can): the cases file in this lane's checkout must be the
    bytes resolve dealt, and the slice's names the bytes of its sha256."""
    try:
        raw = cases_path(root, sl["cases"], f"suites.{suite}.cases").read_bytes()
    except LanesError as e:
        return str(e)
    got = hashlib.sha256(raw).hexdigest()
    if got != sl.get("cases_sha256"):
        return (f"suites.{suite}.cases {sl['cases']!r} has sha256 {got} in this lane's checkout, not the "
                f"{sl.get('cases_sha256')} resolve dealt")
    if slice_sha256(sl.get("names") or []) != sl.get("sha256"):
        return f"suites.{suite}: this lane's slice is not the one resolve dealt (sha256 differs)"
    return ""


# ── completeness, at the verdict merge ───────────────────────────────────────

def expected(entries_: list) -> dict:
    """{suite: [names]} over every planned entry's slices, in deal order."""
    out: dict = {}
    for e in entries_ or []:
        if not isinstance(e, dict):
            continue
        for suite, sl in (e.get("slices") or {}).items():
            out.setdefault(suite, []).extend(sl.get("names") or [])
    return out


def _label(chunk: dict) -> str:
    return f"lane {chunk['lane']}" if chunk.get("lane") else f"chunk {chunk.get('chunk')}"


def completeness(planned: list, docs: dict) -> list[dict]:
    """The verdict rows for every suite with `cases`: each missing, duplicate or extra name an `error`, and each
    name reported by a lane it was not dealt to; a skipped case `unimplemented`, else one `pass` row. `docs` are the
    job records by file; a record counts when it is a lane's or a mesh chunk's and its chunk carries slices."""
    want = expected(planned)
    rows = []
    for suite, names in sorted(want.items()):
        dealt_to = {n: _label(e) for e in planned or [] if isinstance(e, dict)
                    for n in ((e.get("slices") or {}).get(suite) or {}).get("names") or []}
        misplaced: dict = {}
        seen: list = []
        where: dict = {}
        skipped: list = []
        for f, d in sorted(docs.items()):
            chunk = d.get("chunk") if isinstance(d.get("chunk"), dict) else {}
            if d.get("command") not in ("suite", "mesh") or suite not in (chunk.get("slices") or {}):
                continue
            label = _label(chunk)
            for r in d.get("suites") or []:
                if not isinstance(r, dict) or r.get("suite") != suite:
                    continue
                for t in r.get("tests") or []:
                    n = t.get("name") if isinstance(t, dict) else t
                    n = n if isinstance(n, str) else json.dumps(n, default=str)
                    seen.append(n)
                    where.setdefault(n, []).append(label)
                    if n in dealt_to and dealt_to[n] != label:
                        misplaced.setdefault(n, []).append(label)
                    if isinstance(t, dict) and t.get("verdict") == "unimplemented":
                        skipped.append(n)
        count = Counter(seen)
        known = set(names)
        missing = [n for n in names if n not in count]
        dups = sorted((n for n, k in count.items() if k > 1), key=str)
        extra = sorted((n for n in count if n not in known), key=str)
        tag = f"(cases {suite})"
        if missing:
            rows.append({"file": tag, "command": "cases", "verdict": "error",
                         "why": f"suite {suite}: {len(missing)} of {len(names)} case(s) no lane reported: "
                                + ", ".join(map(str, missing))})
        if dups:
            rows.append({"file": tag, "command": "cases", "verdict": "error",
                         "why": f"suite {suite}: case(s) reported more than once: "
                                + ", ".join(f"{n} ({', '.join(where[n])})" for n in dups)})
        if extra:
            rows.append({"file": tag, "command": "cases", "verdict": "error",
                         "why": f"suite {suite}: name(s) reported that are not in its cases: "
                                + ", ".join(map(str, extra))})
        if misplaced:
            rows.append({"file": tag, "command": "cases", "verdict": "error",
                         "why": f"suite {suite}: case(s) reported outside their lane's slice: "
                                + ", ".join(f"{n} (by {', '.join(misplaced[n])}, dealt to {dealt_to[n]})"
                                            for n in sorted(misplaced, key=str))})
        if not (missing or dups or extra or misplaced):
            if skipped:
                rows.append({"file": tag, "command": "cases", "verdict": "unimplemented",
                             "why": f"suite {suite}: every case was reported; skipped (not a pass): "
                                    + ", ".join(map(str, sorted(set(skipped), key=str)))})
            else:
                rows.append({"file": tag, "command": "cases", "verdict": "pass", "why": ""})
    return rows


def lane_count(value) -> Optional[int]:
    """`lanes` as a number, or None for `pool:<n>` (H13b)."""
    s = str(value)
    return None if s.startswith("pool:") else int(s)
