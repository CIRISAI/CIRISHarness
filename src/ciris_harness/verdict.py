"""The `verdict` job: every job's record merged into one, with one of four statuses and no partial credit.

    ciris-harness verdict --merge records/ --out run-record.json --github-output "$GITHUB_OUTPUT"

Four statuses go out (CIRISGrace's gate rules): `pass`, `fail`, `unimplemented`, `error`. The worst wins, in the
order error > fail > unimplemented > pass: an `unimplemented` job is never a pass, and a run with no record at all
is `error` (nothing ran, or nothing said what it did). A record states `verdict`, or the card runner's `ok`.
A job that ended anything but `success` or `skipped` without a red record of its own (`--job-result build=failure`:
a runner that died, a job timeout; `build=abandoned`: a job that never got a runner) is an `error` row by name, so a
build that never wrote its record cannot read as a pass. The two results that are fine are listed, never the ones
that are not: a result this engine had not heard of once read as a pass (CIRISAgent run 51049503369).
The same holds for gate, mesh and platform: a matrix leg whose runner was lost leaves its job `failure` and no record.
Each platform LEG resolve planned must have a record (named by its leg, so an A/B run's two legs on one platform are
two), and an A/B run (`--planned ab=<resolve's ab>`) its comparison record; a missing one is an `error` by name.
THE LEGS A RUN ASKED FOR are the ones resolve planned: the `platforms` input narrows them, and a run with none
(`platforms: none`, a spec or components that need no leg) plans an empty matrix and is asked for none. When the
platform job was skipped and its legs were planned, they did not run, and one `error` row names them: "no platform
leg ran: 3 skipped (linux, windows, ios), after the build job ended abandoned". Asked for and not run is `error`, the
status of a run that broke and of a record that is missing: the product was never asked, so it is not `fail`, and the
engine could have run them, so it is not `unimplemented`.
A job resolve planned (`--planned mesh=<its matrix>`) that was skipped although every job it needs ended as it should
is an `error` too. A legitimate skip is not: `platforms: none`, a mode that holds no mesh, no build asked for (each an
empty matrix), and a mesh or platform job after a failed build whose own record is red (that record says why, the
run's verdict is the build's, and what waited for it adds no row).
LANES (lanes.py, H13): each lane of a suite run that starts no node (`--planned suite=<resolve's lanes>`) must have a
record of command `suite` naming it; a planned lane with no record is an `error` by name, and a `suite` job that
ended neither `success` nor `skipped`, with no red record, is one too. For every suite with `cases`, the union of the
test names the lanes' reports name must be the cases list exactly, each from its own lane: each missing, duplicate,
extra or misplaced name is an `error`, named; a skipped case is present but `unimplemented`. (Without `--planned`,
the lanes and the deal come from the resolve record.) Only `harness-records-*` are merged; a lane's evidence is an
artifact of its own.
The merged record is redacted by key as well as by value before it is written (a node's report carries bearer
tokens), and its sha256 is an output, so a caller can name exactly the record it got.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Optional

from ciris_harness import lanes as ln
from ciris_harness import run_record as rr
from ciris_harness import suite as su

STATUSES = ("pass", "fail", "unimplemented", "error")
#: worst first
ORDER = ("error", "fail", "unimplemented", "pass")
ARTIFACT = "harness-record"


def status_of(doc: dict) -> tuple[str, str]:
    v = doc.get("verdict")
    if v in STATUSES:
        return v, str(doc.get("failure") or "")
    if v is not None:
        return "error", f"verdict {v!r} is not one of {list(STATUSES)}"
    if "ok" in doc:
        return ("pass", "") if doc["ok"] else ("fail", str(doc.get("failure") or ""))
    return "error", "the record states no verdict"


def worst(statuses) -> str:
    s = set(statuses)
    if not s:
        return "error"
    return next(x for x in ORDER if x in s)


def redact_keys(value):
    """By key and by value (run_record.scrub): a secret-named member is hidden whole, and its string is hidden
    wherever else it appears in the record."""
    return rr.scrub(value)


#: How a job ends when it did what it was for: it ran and succeeded, or its `if:` left it out. Every other result
#: is a job that did not do its work: `failure`, `cancelled`, and whatever else GitHub says (a job that never got a
#: runner ended `abandoned`, CIRISAgent run 51049503369). This names the two that are fine and not the ones that are
#: not, so a result this engine has not heard of is never a pass.
ENDED_WELL = ("success", "skipped")
#: What each job needs to have ended for it to run: when these held and resolve planned the job, a skip is not a
#: legitimate one (the workflow's `if:` conditions, written as data). `resolve` is always planned.
RUNS_WHEN = {
    "gate": {"resolve": ("success",)},
    "build": {"resolve": ("success",)},
    "mesh": {"resolve": ("success",), "build": ("success", "skipped")},
    "platform": {"resolve": ("success",), "build": ("success", "skipped")},
    "suite": {"resolve": ("success",), "build": ("success", "skipped")},
}


def is_planned(value) -> bool:
    """`--planned` takes resolve's matrix output (a JSON list: planned when not empty) or true/false."""
    if isinstance(value, bool):
        return value
    text = str(value).strip()
    if text.lower() in ("true", "false"):
        return text.lower() == "true"
    try:
        doc = json.loads(text) if text else []
    except ValueError:
        return True                  # a matrix output that does not parse: assume the job was meant to run
    return bool(doc)


def _unexpected_skip(job: str, results: dict, planned: dict) -> bool:
    if results.get(job) != "skipped" or job not in planned or not is_planned(planned[job]):
        return False
    return all(results.get(dep, "success") in ok for dep, ok in RUNS_WHEN.get(job, {}).items())


def _not_done(job: str, results: dict) -> list:
    """The jobs `job` needs that did not end as it needs them to, as a row says them: `the build job ended
    abandoned`."""
    return [f"the {dep} job ended {results[dep]}" for dep, ok in RUNS_WHEN.get(job, {}).items()
            if results.get(dep, "success") not in ok]


def _said_why(job: str, results: dict, docs: dict) -> bool:
    """Whether a skip of `job` is on the record already: a job it needs did not end as it should, and that job's own
    record is red. A failed build says why nothing after it ran; a build that vanished says nothing."""
    return any(results.get(dep, "success") not in ok
               and any(d.get("command") == dep and status_of(d)[0] in ("fail", "error") for d in docs.values())
               for dep, ok in RUNS_WHEN.get(job, {}).items())


def _legs_skipped(legs: list, seen: set, results: dict, docs: dict) -> list:
    """The legs resolve planned, when the platform job was skipped: one `error` row that names the ones with no
    record. None when a job it needs left a red record of its own (`_said_why`): that record is the run's verdict.
    CIRISAgent run 51049503369: three legs planned, a build that never got a runner, every leg skipped, and a run
    that read `pass` on the four records that did come back."""
    missing = [leg for leg in legs if leg not in seen]
    if not missing or _said_why("platform", results, docs):
        return []
    what = (f"no platform leg ran: {len(missing)} skipped" if len(missing) == len(legs) else
            f"{len(missing)} of {len(legs)} platform legs did not run: skipped")
    after = _not_done("platform", results)
    return [{"file": "(platform legs)", "command": "platform", "verdict": "error",
             "why": f"{what} ({', '.join(missing)})" + (f", after {' and '.join(after)}" if after else "")}]


def _legs(value) -> list:
    """The leg names in resolve's platform matrix: `name` (an A/B arm's `android-b`), else the platform."""
    try:
        doc = json.loads(str(value or "").strip() or "[]")
    except ValueError:
        return []
    return [str(e.get("name") or e.get("platform")) for e in doc if isinstance(e, dict)] if isinstance(doc, list) else []


def _entries(value) -> list:
    """A matrix output (resolve's `lanes` or `mesh`) as a list of its entries."""
    if isinstance(value, list):
        return [e for e in value if isinstance(e, dict)]
    try:
        doc = json.loads(str(value or "").strip() or "[]")
    except ValueError:
        return []
    return [e for e in doc if isinstance(e, dict)] if isinstance(doc, list) else []


def _plan_of(job: str, planned: dict, docs: dict) -> list:
    """What resolve planned for `job` (`suite`: its lanes; `mesh`: its chunks): `--planned`, else the resolve
    record's."""
    if job in planned:
        return _entries(planned[job])
    res = next((d.get("resolved") for d in docs.values() if d.get("command") == "resolve"), None) or {}
    return _entries(res.get("lanes" if job == "suite" else job))


def _lanes_rows(docs: dict, results: dict, planned: dict) -> list:
    """A record for every planned lane, and completeness over every suite with `cases` (lanes.py)."""
    out = []
    lanes = _plan_of("suite", planned, docs)
    if results.get("suite") not in ("skipped",):
        seen = {(d.get("chunk") or {}).get("lane") for d in docs.values()
                if d.get("command") == "suite" and isinstance(d.get("chunk"), dict)}
        for e in lanes:
            if e.get("lane") not in seen:
                out.append({"file": f"(lane {e.get('lane')})", "command": "suite", "verdict": "error",
                            "why": f"resolve planned lane {e.get('lane')} of {e.get('lanes')} and no record of it "
                                   "came back"})
    ran = [e for job, entries in (("suite", lanes), ("mesh", _plan_of("mesh", planned, docs)))
           if results.get(job) != "skipped" for e in entries if e.get("slices")]
    return out + ln.completeness(ran, docs)


def _cross_chunks(value) -> list:
    """The names of the mesh chunks that are nodes of a dial across runners (they carry `cross`)."""
    try:
        doc = json.loads(str(value or "").strip() or "[]")
    except ValueError:
        return []
    return [str(e["chunk"]) for e in doc if isinstance(e, dict) and e.get("cross")] if isinstance(doc, list) else []


def _unaccounted(docs: dict, results: dict, planned: dict) -> list:
    """Each platform leg resolve planned has a record, and an A/B run its comparison. A leg whose runner was lost
    leaves the job `failure`, and another leg's red record would otherwise stand in for it; in an A/B run two legs
    share a platform, so a leg is known by its name. A platform job that was skipped ran no leg: the legs it was
    planned are named in one row (`_legs_skipped`), unless a red record already says why (a failed build)."""
    out = []
    seen = {str(d.get("leg") or d.get("platform")) for d in docs.values() if d.get("command") == "platform"}
    if results.get("platform") == "skipped":
        out += _legs_skipped(_legs(planned.get("platform")), seen, results, docs)
    elif results.get("platform") is not None:
        for leg in _legs(planned.get("platform")):
            if leg not in seen:
                out.append({"file": f"(leg {leg})", "command": "platform", "verdict": "error",
                            "why": f"resolve planned the leg {leg} and no record of it came back"})
    if results.get("mesh") not in (None, "skipped"):
        # a dial across runners' node chunks (crossdial.py): one runner each, known by the chunk's name
        seen = {str((d.get("chunk") or {}).get("chunk")) for d in docs.values()
                if d.get("command") == "mesh" and isinstance(d.get("chunk"), dict)}
        for c in _cross_chunks(planned.get("mesh")):
            if c not in seen:
                out.append({"file": f"(chunk {c})", "command": "mesh", "verdict": "error",
                            "why": f"resolve planned the node chunk {c} and no record of it came back"})
    try:
        joint = json.loads(str(planned.get("joint") or "").strip() or "[]")
    except ValueError:
        joint = []
    seen = {str(d.get("name")) for d in docs.values() if d.get("command") == "joint"}
    for name in joint if isinstance(joint, list) else []:
        if str(name) not in seen and "spec" not in seen:
            out.append({"file": f"(joint {name})", "command": "joint", "verdict": "error",
                        "why": f"resolve planned the joint check {name} and no record of it came back"})
    if is_planned(planned.get("ab", "false")) and results.get("platform") not in (None, "skipped") and not any(
            d.get("command") == "ab" for d in docs.values()):
        out.append({"file": "(ab comparison)", "command": "ab", "verdict": "error",
                    "why": "resolve planned an A/B run and no comparison record came back (`ab compare`)"})
    return out


def merge(records: Path, job_results: Optional[dict] = None, planned: Optional[dict] = None) -> dict:
    rows, docs = [], {}
    for p in sorted(Path(records).rglob("*.json")):
        try:
            doc = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            rows.append({"file": p.as_posix(), "verdict": "error", "why": f"unreadable: {e}"})
            continue
        if not isinstance(doc, dict):
            rows.append({"file": p.as_posix(), "verdict": "error", "why": "not a JSON object"})
            continue
        st, why = status_of(doc)
        rel = p.relative_to(records).as_posix()
        rows.append({"file": rel, "command": doc.get("command"), "verdict": st, "why": why})
        docs[rel] = doc
    for job, result in (job_results or {}).items():
        if result not in ENDED_WELL and not any(
                r.get("command") == job and r["verdict"] in ("fail", "error") for r in rows):
            rows.append({"file": f"(job {job})", "command": job, "verdict": "error",
                         "why": f"the {job} job ended {result} and left no record saying why"})
        elif _unexpected_skip(job, job_results or {}, planned or {}) and not any(
                r.get("command") == job for r in rows):
            rows.append({"file": f"(job {job})", "command": job, "verdict": "error",
                         "why": f"resolve planned the {job} job and it was skipped, with every job it needs done"})
    rows += _unaccounted(docs, job_results or {}, planned or {})
    rows += _lanes_rows(docs, job_results or {}, planned or {})
    verdict = worst(r["verdict"] for r in rows)
    comps = next((d.get("components") for d in docs.values() if d.get("components")), None)
    meshes = {k: d["mesh"] for k, d in docs.items() if isinstance(d.get("mesh"), dict)}
    why = "no record was written by any job" if not rows else "; ".join(
        f"{r['file']}: {r['verdict']} ({r['why']})" for r in rows if r["verdict"] != "pass" and r["why"])
    return redact_keys({"verdict": verdict, "why": why, "jobs": rows, "components": comps, "mesh": meshes,
                        "known_red": su.known_red(list(docs.values())),
                        "records": docs})


def main(argv: Optional[list] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--merge", required=True, help="the directory of job records")
    ap.add_argument("--out", default="run-record.json")
    ap.add_argument("--github-output", type=Path)
    ap.add_argument("--summary", type=Path)
    ap.add_argument("--job-result", action="append", default=[],
                    help="<job>=<result> (needs.<job>.result): a job that ended anything but success or skipped, "
                         "with no red record, is error")
    ap.add_argument("--planned", action="append", default=[],
                    help="<job>=<resolve's matrix output, or true/false>: a planned job skipped while every job it "
                         "needs ended as it should is error, and so are planned platform legs that did not run")
    args = ap.parse_args(argv)
    results = dict(kv.partition("=")[::2] for kv in args.job_result if kv.partition("=")[2])
    planned = dict(kv.partition("=")[::2] for kv in args.planned if kv.partition("=")[1])
    doc = merge(Path(args.merge), results, planned)
    data = (json.dumps(doc, indent=1, sort_keys=True, default=str) + "\n").encode("utf-8")
    Path(args.out).write_bytes(data)
    sha = hashlib.sha256(data).hexdigest()
    if args.github_output:
        with args.github_output.open("a", encoding="utf-8") as fh:
            fh.write(f"verdict={doc['verdict']}\nrecord={ARTIFACT}\nsha={sha}\n"
                     f"known_red={json.dumps(doc['known_red'], separators=(',', ':'), sort_keys=True)}\n")
    line = f"verdict: {doc['verdict']}" + (f" ({doc['why']})" if doc["why"] else "")
    for k, m in doc["mesh"].items():
        line += f"\n- {k}: mesh held {m.get('held_s')} s of a {m.get('cap_s')} s cap"
    if args.summary:
        with args.summary.open("a", encoding="utf-8") as fh:
            fh.write("## harness: verdict\n\n" + line + "\n")
    print(line, file=sys.stderr if doc["verdict"] != "pass" else sys.stdout)
    return 0 if doc["verdict"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
