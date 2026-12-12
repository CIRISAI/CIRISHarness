"""A joint check: one consumer command over every place's evidence, after the legs and chunks, in the verdict job.
"A sent, B decoded", "one punched link on both sides, and only after mutual": a claim no single place can judge.

    joint:
      direct_links:
        cmd: "python3 tools/qa_runner/check_direct_links.py --records {records} --evidence {evidence} --out {work}/r.json"
        format: json                          # how its report is read, as a suite's (suite.py); `exit`: the exit code
        report: "{work}/r.json"
        needs: [a, b]                         # each device's place passed; or {a: "suite meet", b: "suite meet"}

    ciris-harness joint --spec runs/nat_pair.yaml --records records --evidence evidence --out records/joint

WHAT IT IS GIVEN. `{records}`: the directory of every job's downloaded records (a node chunk's node logs are under
it, `mesh-node-<device>-logs/`). `{evidence}`: the platform legs' evidence. `{work}`: its own directory. The command
is an argv (split like a shell, run without one, in the consumer's checkout), bounded by `timeout_minutes` (10).

WHAT IT NEEDS. A joint check names the devices whose places must have got far enough. A list: each device's record
must say `pass`. A mapping: that device's record must hold that row (`suite meet`, `dial (worker)`, `nat`) as
`pass`. A device whose record is missing is an `error`, by name. A device whose record says it did not get there
makes the joint check `unimplemented`, by name, and the command is not run: a check over evidence that was never
made cannot pass, and it is not a fail of the thing checked either. (CIRISAgent's chat step records `not_run` and
exits 0 there: a skip that reads as green. This does not.)

THE VERDICT is the report's, read like a suite's (`native`, `agent`, `junit`, `json`, `exit`), redacted, in
`joint-<name>.json` under the records, which the verdict merge counts. A joint check resolve planned that left no
record is an `error` (verdict.py).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Optional

from ciris_harness import run_record as rr
from ciris_harness import suite as su

KEYS = {"cmd", "format", "report", "needs", "timeout_minutes", "redact", "says"}
NAME_RE = re.compile(r"^[a-z][a-z0-9_]*$")
DEFAULT_MINUTES = 10
MAX_MINUTES = 30


class JointError(ValueError):
    """A joint check is malformed; the message names it."""


def validate(doc: dict, where: str = "run spec") -> None:
    joint = doc.get("joint")
    if joint is None:
        return
    if not isinstance(joint, dict) or not joint:
        raise JointError(f"{where}: `joint` maps a check's name to {{cmd, format, report, needs}}")
    devices = set((doc.get("devices") or {}).keys())
    for name, j in joint.items():
        w = f"{where}: joint.{name}"
        if not isinstance(name, str) or not NAME_RE.match(name):
            raise JointError(f"{w}: a check's name is a lower-case id")
        if not isinstance(j, dict):
            raise JointError(f"{w}: a mapping")
        bad = sorted(set(j) - KEYS)
        if bad:
            raise JointError(f"{w}: unknown member(s) {bad}; a joint check has {sorted(KEYS)}")
        if not isinstance(j.get("cmd"), str) or not j["cmd"].strip():
            raise JointError(f"{w}: `cmd` is a command line")
        if j.get("format") not in su.MESH_FORMATS:
            raise JointError(f"{w}: `format` is one of {list(su.MESH_FORMATS)}, not {j.get('format')!r}")
        if j["format"] != su.EXIT and not (isinstance(j.get("report"), str) and j["report"].strip()):
            raise JointError(f"{w}: format {j['format']} reads a report; name it (`report:`)")
        needs = j.get("needs")
        if isinstance(needs, list):
            names = needs
        elif isinstance(needs, dict) and all(isinstance(v, str) and v for v in needs.values()):
            names = list(needs)
        else:
            raise JointError(f"{w}: `needs` lists the devices it reads, or maps each to the row it needs")
        if not names or set(names) - devices:
            raise JointError(f"{w}: needs {names}; the spec's devices are {sorted(devices)}")
        tm = j.get("timeout_minutes", DEFAULT_MINUTES)
        if isinstance(tm, bool) or not isinstance(tm, (int, float)) or not 0 < tm <= MAX_MINUTES:
            raise JointError(f"{w}: `timeout_minutes` is above 0 and at most {MAX_MINUTES}, not {tm!r}")


def names(spec: dict) -> list:
    return sorted((spec.get("joint") or {}).keys())


# ─── what each device's place left ──────────────────────────────────────────

def _load(p: Path) -> Optional[dict]:
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return doc if isinstance(doc, dict) else None


def place_records(spec: dict, records: Path) -> dict:
    """device -> its place's record (a platform leg's, or its node chunk's), from the downloaded records."""
    from ciris_harness import crossdial  # noqa: PLC0415
    where = crossdial.places(spec)
    out: dict = {}
    for p in sorted(Path(records).rglob("*.json")):
        doc = _load(p)
        if not doc:
            continue
        if doc.get("command") == "platform":
            key = str(doc.get("leg") or doc.get("platform"))
        elif doc.get("command") == "mesh" and isinstance(doc.get("chunk"), dict):
            key = str(doc["chunk"].get("chunk"))
        else:
            continue
        for d, place in where.items():
            if place == key:
                out[d] = doc
    return out


def _rows(doc: dict) -> dict:
    """name -> verdict of every row a place's record holds (a leg's steps and mode rows; a chunk's rows, suites)."""
    rows = {}
    for r in (doc.get("steps") or []) + (doc.get("mode") or []) + (doc.get("rows") or []):
        if isinstance(r, dict) and r.get("name"):
            rows[str(r["name"])] = r.get("status") or r.get("verdict")
    for s in doc.get("suites") or []:
        if isinstance(s, dict) and s.get("suite"):
            rows[f"suite {s['suite']}"] = s.get("verdict")
    return rows


def reached(j: dict, recs: dict) -> tuple[str, list]:
    """("pass" | "unimplemented" | "error", reasons): whether every needed device got far enough."""
    needs = j["needs"] if isinstance(j["needs"], dict) else {d: None for d in j["needs"]}
    errors, short = [], []
    for d, row in needs.items():
        doc = recs.get(d)
        if doc is None:
            errors.append(f"device {d}: its place left no record")
            continue
        if row is None:
            if doc.get("verdict") != "pass":
                short.append(f"device {d}: its place ended {doc.get('verdict')} ({doc.get('failure')})")
            continue
        got = _rows(doc).get(row)
        if got is None:
            short.append(f"device {d}: its record has no row {row!r} (it never got there)")
        elif got != "pass":
            short.append(f"device {d}: {row} ended {got}")
    if errors:
        return "error", errors + short
    return ("unimplemented", short) if short else ("pass", [])


# ─── running one ─────────────────────────────────────────────────────────────

def run_one(name: str, j: dict, spec: dict, records: Path, evidence: Path, work: Path, root: Path,
            env: Optional[dict] = None, command=None) -> dict:
    from ciris_harness import platform_leg as pl  # noqa: PLC0415
    env = dict(os.environ if env is None else env)
    t0 = time.monotonic()
    doc = {"command": "joint", "name": name, "started": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
           "needs": j["needs"], "format": j["format"], "cmd": j["cmd"]}
    st, why = reached(j, place_records(spec, records))
    if st != "pass":
        doc.update(verdict=st, ok=False, failure="not run: " + "; ".join(why), reasons=why)
        return doc
    jw = Path(work) / name
    jw.mkdir(parents=True, exist_ok=True)
    values = {"records": str(Path(records).resolve()), "evidence": str(Path(evidence).resolve()), "work": str(jw)}
    try:
        argv = pl.expand(j["cmd"], values)
        pattern = pl.expand(j["report"], values)[0] if j.get("report") else ""
    except pl.DeclarationError as e:
        doc.update(verdict="error", ok=False, failure=str(e))
        return doc
    log = jw / "joint.log"
    limit = float(j.get("timeout_minutes", DEFAULT_MINUTES)) * 60
    rc, _tail = (command or pl.run_command)(argv, Path(root), limit, log, None)
    stdout = log.read_text(encoding="utf-8", errors="replace") if log.is_file() else ""
    if rc is None:
        got = {"verdict": "error", "why": f"TIMEOUT: no exit within {limit:.0f} s", "tests": []}
    elif rc == 127:
        got = {"verdict": "error", "why": f"exit 127: {su.last_lines(stdout)}", "tests": []}
    else:
        got = su.read_report(j["format"], pattern, stdout, rc)
    doc.update(verdict=got["verdict"], ok=got["verdict"] == "pass", failure=got.get("why") or None, rc=rc,
               tests=got.get("tests") or [], report=got.get("report_path"), seconds=round(time.monotonic() - t0, 1),
               log=str(log))
    return rr.scrub(doc, rr.env_secrets(env), j.get("redact") or ())  # type: ignore[return-value]


def run_all(spec: dict, records: Path, evidence: Path, work: Path, root: Path, out: Path,
            env: Optional[dict] = None, command=None) -> list:
    Path(out).mkdir(parents=True, exist_ok=True)
    docs = []
    for name, j in (spec.get("joint") or {}).items():
        doc = run_one(name, j, spec, records, evidence, work, root, env, command)
        (Path(out) / f"joint-{name}.json").write_text(json.dumps(doc, indent=1, sort_keys=True, default=str) + "\n",
                                                      encoding="utf-8")
        docs.append(doc)
    return docs


def main(argv: Optional[list] = None) -> int:
    from ciris_harness import harness_config as hc  # noqa: PLC0415
    from ciris_harness import run_spec  # noqa: PLC0415
    ap = argparse.ArgumentParser(prog="ciris-harness joint", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--spec", default=os.environ.get("HARNESS_SPEC", ""))
    ap.add_argument("--records", default="records")
    ap.add_argument("--evidence", default="evidence")
    ap.add_argument("--work", default=os.environ.get("RUNNER_TEMP", ".") + "/harness-joint")
    ap.add_argument("--out", default="records/joint")
    ap.add_argument("--summary", default=os.environ.get("GITHUB_STEP_SUMMARY") or None)
    args = ap.parse_args(argv)
    out = Path(args.out)
    try:
        cfg = hc.current()
        spec = run_spec.load(run_spec.find(args.spec, cfg.runs, Path.cwd()))
    except (run_spec.SpecError, hc.HarnessError) as e:
        out.mkdir(parents=True, exist_ok=True)
        (out / "joint-spec.json").write_text(json.dumps({"command": "joint", "name": "spec", "verdict": "error",
                                                         "ok": False, "failure": f"{type(e).__name__}: {e}"}),
                                             encoding="utf-8")
        print(f"joint: error ({e})", file=sys.stderr)
        return 0
    docs = run_all(spec, Path(args.records), Path(args.evidence), Path(args.work), Path.cwd(), out)
    lines = [f"- joint {d['name']}: {d['verdict']}" + (f" ({d['failure']})" if d.get("failure") else "") for d in docs]
    print("\n".join(lines))
    if args.summary:
        with open(args.summary, "a", encoding="utf-8") as fh:
            fh.write("## harness: joint checks\n\n" + "\n".join(lines) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
