"""The suite port (H4): a consumer's own test command, run against the components this run pinned, inside the capped
mesh window, its report ingested into the run record.

A run spec declares suites by name:

    suites:
      native:
        cmd: "python3 -m ciris_harness server {target} --binary {server_bin} --work {work} {known_red_flag}"
        report: "{work}/report.json"         # a glob is allowed: the newest match is read
        format: native                        # native | junit | json | agent | exit (no report: exit 0 is pass)
        redact: [token]                       # member names redacted by key, beside the ones every record redacts
        ports: [4600, 4799]                   # the ports the suite itself takes (native: this is its default)
        setup: ["python3 -m pip install -r requirements.txt"]   # before the mesh clock: bring-up does not count
        env: {RUST_LOG: info}
        cwd: "."                              # relative to the consumer's checkout
        timeout_minutes: 40                   # the suite's own limit inside the mesh window (an `error` past it)
        needs: [other]                        # run only when these suites (declared before it) passed
        containers: [qa-postgres, "label=ciris.qa=1"]   # docker containers it starts: stopped and removed after it
        homes: {agent: "{work}/home"}         # the homes it creates, by name: the run's, for fixture_out and teardown
        cases: harness/m4-cases.json          # its cases, dealt over lanes (lanes.py): {slice} names this lane's

A suite with `legs:` is a PLATFORM suite (platform_leg.py runs it on the app legs, with the same `cmd`, `report`,
`says`, `timeout_minutes`, `needs`); the mesh job runs only the suites without `legs`.

THE COMMAND is split like a shell line (`shlex`) and run with no shell. `{name}` slots are filled from the run:
`target`, `model` (the run's `model` input: `mock` or `<provider>:<model id>`; the model keys OPENROUTER_API_KEY,
ANTHROPIC_API_KEY and DEEPINFRA_API_KEY are in the suite's environment when the caller passed them), `work` (the
suite's own empty directory), `server_bin`, `server_python`, `agent_bin`, `agent_python`
(from components.install), `server_wheel`, `agent_wheel` (the path of a `kind: wheel` build, which the suite
installs itself), `topology`, `known_red_flag` (`--include-known-red` when the run asked for it, else
nothing), `port_lo`, `port_hi`, `seed`, and `nodes` (a JSON file of the nodes the native provider started, when it
started any), `lane` and `lanes` (this lane's number from 1, and how many; 1 and 1 outside lanes), and `slice` (a
suite with `cases:` only: the path of a JSON list of the case names this lane runs, lanes.py). A slot the run has
no value for is an error naming it; a slot whose component could not be installed
makes the suite `unimplemented`, naming why. The process runs in its own process group, registered for teardown,
with `CIRIS_NODE_IDENTITY_TTL_S` set from the mesh clock (the job's value, from resolve, kept when set; derived from
the time left otherwise, as for a mesh's nodes; the record's `identity_ttl_s` names it: a network suite's agents'
nodes carry identities that lapse by it), and is stopped at the mesh deadline (an `error`).

HOMES. A suite that creates a node's home (the agent's qa_runner with `env: {CIRIS_HOME: "{work}/home"}`) names it
in `homes:`, a name per path, with the suite's slots. Each must be inside the job's work directory (refused by name
otherwise). It is registered with the run before the suite starts, so teardown removes it and `fixture_out: {home:
<name>}` may pack it. A declared home that does not exist after the suite is an `error`. A name is used once across
the spec's suites, and `roll` is the roll's.

CONTAINERS. A suite that starts docker containers itself (the agent's qa_runner starts postgres) names them in
`containers:`, by name or as `label=<key>[=<value>]`. They are registered for teardown before the suite's setup
runs, removed (`docker rm -f`) as soon as the suite ends however it ends, and again by teardown at the deadline or
in the job's `always()` step. A suite that declares containers on a runner with no `docker` is an `error` by name,
and does not run.

THE VERDICT (requirements §2.6). native: PASS pass, SKIPPED unimplemented (with its reason), FAIL fail, BROKEN and
CRASH error, UNREALIZABLE (exit 2) error; exit: exit 0 pass, anything else fail (a check that writes no report,
such as a pin comparison; `report` may then be left out, and a named one is located, not read); a FIXED step is `fail` under `strict` (take the known_red mark off), and
KNOWN_RED steps are listed by issue, never counted as a pass of the step. agent (tools/qa_runner `--json`): a
result whose status says PASS is pass, SKIP is unimplemented, anything else fail; its incidents gate "CANNOT
CERTIFY" (the log was unreadable) is error, and a failed gate is fail. junit: testcase with <failure> fail,
<error> error, <skipped> unimplemented. json: {"verdict": ...} and/or {"tests": [{"name", "status"}]}. A report
with nothing in it is `error`: a parser that finds nothing where a report should be fails loudly.

WHAT A NATIVE SUITE'S `why` NAMES. What broke and the steps that failed, together: a BROKEN report says both
(`1 broken, 2 failed. BROKEN: add_device: ...; failed: add_device/add_device:held_NOT, ...`), the counts first when
it has both, so a scenario that FAILED is not hidden behind one that is BROKEN. At most NAMED of each are named and
the rest are counted (`and 4 more`); when the failed steps are more than that, each scenario's first comes before
any scenario's second. The mesh job's line and the verdict's line are made of this `why`.
`not_passing` reads a report into its scenarios that are not a pass, each with its first failing step, and
`not_passing_lines` is what the mesh job prints of them above its line and under it in its summary. Neither adds a
member to the record: both read the `report` it already holds.

EVIDENCE. A suite may leave files in `{work}/evidence/` (its own work directory's): in a lane of a no-node suite run
the workflow uploads them as the lane's evidence artifact, `harness-evidence-suite-<lane>` (lanes.py), never into
its records. After the suite ends, every secret-named environment value in those files is replaced by `[redacted]`
(nothing else is changed: they are the consumer's raw logs); the suite's record member `evidence` counts them. The
directory is registered for teardown first, with the names of the secrets in the suite's environment, so a lane
cancelled or a harness killed mid-suite is scrubbed by teardown before the upload (teardown.py).

REDACTION. Everything ingested goes through run_record.scrub: by KEY (token, secret, password, authorization, api
key, ... and the suite's own `redact:` names) and by VALUE (every string found under such a key, and the value of
every secret-named environment variable, wherever else it appears). CIRISServer#977 is why: a report.json carried
each node's bearer under `nodes.<n>.token`.
"""

from __future__ import annotations

import glob
import json
import os
import re
import shlex
import signal
import subprocess
import threading
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from ciris_harness import capped
from ciris_harness import lanes as ln
from ciris_harness import run_record as rr
from ciris_harness import teardown as td

FORMATS = ("native", "junit", "json", "agent")
#: The exit code is the verdict: a check that writes no report.
EXIT = "exit"
MESH_FORMATS = (*FORMATS, EXIT)
SUITE_KEYS = {"cmd", "report", "format", "redact", "env", "setup", "cwd", "ports", "says", "timeout_minutes", "needs",
              "containers", "homes", "outputs", "inputs", "cases"}
HOME_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")
#: A container a suite starts: a docker name, or every container carrying a label.
CONTAINER_RE = re.compile(r"^(?:[A-Za-z0-9][A-Za-z0-9_.-]{0,127}|label=[A-Za-z0-9][A-Za-z0-9_./-]*(?:=[^\s=]+)?)$")
#: The ports `ciris-harness server` takes for its own nodes (server/mesh.py PORT_LO, PORT_HI).
NATIVE_PORTS = (4600, 4799)
STATUSES = ("pass", "fail", "unimplemented", "error")
ORDER = ("error", "fail", "unimplemented", "pass")
NATIVE = {"PASS": "pass", "SKIPPED": "unimplemented", "FAIL": "fail", "BROKEN": "error", "CRASH": "error",
          "UNREALIZABLE": "error"}
SETUP_TIMEOUT_S = 1800
TAIL = 60
#: How many names a native suite's `why` gives of each kind (what broke, the steps that failed) before it counts the
#: rest: nothing is left out without being counted. `not_passing_lines` lists five times as many scenarios.
NAMED = 12
#: The characters a native suite's `why` gives to what broke, shared among the broken scenarios it names.
BROKEN_CHARS = 600


class SuiteError(ValueError):
    """A suite declaration or a slot the run cannot fill; the message names it."""


class Unavailable(str):
    """A slot value that does not exist in this run, carrying why (an install that is unimplemented)."""


def worst(statuses) -> str:
    s = set(statuses)
    return next((x for x in ORDER if x in s), "error")


@dataclass
class Suite:
    name: str
    cmd: str
    report: str
    format: str
    redact: tuple = ()
    env: dict = field(default_factory=dict)
    setup: tuple = ()
    cwd: str = "."
    ports: Optional[tuple] = None
    timeout_minutes: Optional[float] = None
    needs: tuple = ()
    containers: tuple = ()
    homes: dict = field(default_factory=dict)
    #: names of values carried between runners (crossdial.py): published after the suite, waited for before it
    outputs: tuple = ()
    inputs: tuple = ()
    #: the suite's cases file, relative to the consumer's checkout (lanes.py), or ""
    cases: str = ""

    @property
    def port_range(self) -> Optional[tuple]:
        if self.ports:
            return tuple(self.ports)
        return NATIVE_PORTS if self.format == "native" else None


def validate(name: str, body, where: str = "run spec") -> Suite:
    """One `suites:` entry, strictly: an unknown member, a wrong shape, an unknown format each fail by name."""
    w = f"{where}: suites.{name}"
    if not isinstance(body, dict):
        raise SuiteError(f"{w}: a mapping with cmd, report and format")
    bad = sorted(set(body) - SUITE_KEYS)
    if bad:
        raise SuiteError(f"{w}: unknown member(s) {bad}; a suite has {sorted(SUITE_KEYS)}")
    for k in ("cmd", "format") + (("report",) if body.get("format") != EXIT or "report" in body else ()):
        if not isinstance(body.get(k), str) or not body[k].strip():
            raise SuiteError(f"{w}: `{k}` is a non-empty string")
    if body["format"] not in MESH_FORMATS:
        raise SuiteError(f"{w}: format is one of {list(MESH_FORMATS)}, not {body['format']!r}")
    red = body.get("redact") or []
    if not isinstance(red, list) or not all(isinstance(x, str) and x for x in red):
        raise SuiteError(f"{w}: `redact` is a list of member names")
    env = body.get("env") or {}
    if not isinstance(env, dict) or not all(isinstance(v, (str, int, float)) for v in env.values()):
        raise SuiteError(f"{w}: `env` maps names to strings")
    setup = body.get("setup") or []
    if not isinstance(setup, list) or not all(isinstance(x, str) and x.strip() for x in setup):
        raise SuiteError(f"{w}: `setup` is a list of commands")
    ports = body.get("ports")
    if ports is not None and not (isinstance(ports, list) and len(ports) == 2
                                  and all(isinstance(p, int) and not isinstance(p, bool) for p in ports)
                                  and 1024 <= ports[0] <= ports[1] <= 65535):
        raise SuiteError(f"{w}: `ports` is [lo, hi], 1024 <= lo <= hi <= 65535, not {ports!r}")
    tm = body.get("timeout_minutes")
    if tm is not None and (isinstance(tm, bool) or not isinstance(tm, (int, float)) or tm <= 0):
        raise SuiteError(f"{w}: `timeout_minutes` is a positive number, not {tm!r}")
    needs = body.get("needs") or []
    if not isinstance(needs, list) or not all(isinstance(x, str) for x in needs):
        raise SuiteError(f"{w}: `needs` is a list of suite names")
    ctrs = body.get("containers") or []
    if not isinstance(ctrs, list) or not all(isinstance(x, str) and CONTAINER_RE.match(x) for x in ctrs):
        raise SuiteError(f"{w}: `containers` is a list of docker container names or `label=<key>[=<value>]`, "
                         f"not {ctrs!r}")
    homes = body.get("homes") or {}
    if not isinstance(homes, dict) or not all(isinstance(k, str) and HOME_NAME_RE.match(k) and k != "roll"
                                              and isinstance(v, str) and v.strip() for k, v in homes.items()):
        raise SuiteError(f"{w}: `homes` maps a name ({HOME_NAME_RE.pattern}, not `roll`) to a path under {{work}}, "
                         f"not {homes!r}")
    cases = body.get("cases")
    if cases is not None and (not isinstance(cases, str) or not cases.strip()):
        raise SuiteError(f"{w}: `cases` is the path of a JSON list of cases in the consumer's checkout, not {cases!r}")
    uses_slice = any("{slice}" in str(x) for x in [body["cmd"], body.get("report") or "", *setup, *env.values(),
                                                    *homes.values()])
    if uses_slice and not cases:
        raise SuiteError(f"{w}: `{{slice}}` is this lane's share of the suite's `cases`, and the suite declares no "
                         "`cases`")
    return Suite(name, body["cmd"], body.get("report") or "", body["format"], tuple(red),
                 {k: str(v) for k, v in env.items()}, tuple(setup), str(body.get("cwd") or "."),
                 tuple(ports) if ports else None, float(tm) if tm else None, tuple(needs), tuple(ctrs), dict(homes),
                 tuple(body.get("outputs") or ()), tuple(body.get("inputs") or ()), str(cases or ""))


def from_spec(spec: dict, where: str = "run spec") -> list[Suite]:
    """The mesh job's suites: those without `legs:` (a suite with `legs` is a platform leg's, platform_leg.py)."""
    suites = spec.get("suites") or {}
    if not isinstance(suites, dict):
        raise SuiteError(f"{where}: `suites` maps a suite name to {{cmd, report, format}}")
    out = [validate(str(n), b, where) for n, b in suites.items() if not (isinstance(b, dict) and "legs" in b)]
    names = [x.name for x in out]
    seen: dict = {}
    for x in out:
        for h in x.homes:
            if h in seen:
                raise SuiteError(f"{where}: suites.{x.name}.homes names {h!r}, which suites.{seen[h]} names too")
            seen[h] = x.name
    for x in out:
        bad = [n for n in x.needs if n not in names[:names.index(x.name)]]
        if bad:
            raise SuiteError(f"{where}: suites.{x.name}.needs names {bad}, not mesh suites declared before it")
    return out


def expand(template: str, values: dict, what: str, quote: bool = True) -> str:
    """`{slot}` filled from `values`, each value shell-quoted (`quote`, for a command line); `{{` and `}}` are a
    literal brace (`find ... -exec cp {{}} ...`). An empty value is `''` on a command line, so `--baseline {baseline}`
    still passes an argument, except a slot named `*_flag`, which vanishes. An unknown slot fails by name; an
    Unavailable one raises UnavailableSlot carrying its reason (the caller makes that `unimplemented`)."""
    out, i, n = [], 0, len(template)
    while i < n:
        ch = template[i]
        if ch in "{}" and template[i:i + 2] in ("{{", "}}"):
            out.append(ch)
            i += 2
            continue
        if ch == "}":
            raise SuiteError(f"{what}: a lone `}}` in {template!r} (write `}}}}` for a literal one)")
        if ch != "{":
            out.append(ch)
            i += 1
            continue
        k = template.find("}", i)
        if k < 0:
            raise SuiteError(f"{what}: an unclosed `{{` in {template!r}")
        slot = template[i + 1:k]
        if slot not in values:
            raise SuiteError(f"{what}: `{{{slot}}}` is not a value this run has ({', '.join(sorted(values))})")
        v = values[slot]
        if isinstance(v, Unavailable):
            raise UnavailableSlot(slot, str(v))
        if not quote:
            out.append(str(v))
        elif str(v) == "":
            out.append("" if slot.endswith("_flag") else "''")
        else:
            out.append(shlex.quote(str(v)))
        i = k + 1
    return "".join(out)


class UnavailableSlot(SuiteError):
    def __init__(self, slot: str, why: str):
        super().__init__(f"`{{{slot}}}`: {why}")
        self.slot, self.why = slot, why


# ── ingest ────────────────────────────────────────────────────────────────────


def last_lines(output: str, n: int = 8, width: int = 300) -> str:
    """The suite's own last words, for a `why` that would otherwise say only "exit 2" (CIRISServer's first caller
    run: argparse's usage line sat in the log artifact, not in the summary). Redaction runs over the record later."""
    lines = [ln.rstrip()[:width] for ln in (output or "").splitlines() if ln.strip()]
    return " | ".join(lines[-n:])

def _decode_tail(text: str, marker: str) -> Optional[dict]:
    """The JSON object after the last `marker` in `text` (a native suite prints `═══ VERDICT {...}` when it wrote
    no report: a SKIPPED fold, an UNREALIZABLE topology)."""
    dec = json.JSONDecoder()
    at = text.rfind(marker) if marker else -1
    starts = [text.find("{", at)] if at >= 0 else []
    starts += [i for i in range(len(text)) if text.startswith('{"verdict"', i)]
    for s in reversed([x for x in starts if x >= 0]):
        try:
            doc, _ = dec.raw_decode(text[s:])
        except ValueError:
            continue
        if isinstance(doc, dict) and "verdict" in doc:
            return doc
    return None


def named(names, bound: int = NAMED, sep: str = ", ") -> str:
    """Up to `bound` of `names`, then how many more there are: `a, b, and 3 more`."""
    names = [str(n) for n in names]
    rest = len(names) - bound
    return sep.join(names[:bound] + ([f"and {rest} more"] if rest > 0 else []))


def _native_lines(doc: dict) -> tuple:
    """(a native report's steps, its one line per scenario). A list's report (server/list_run.py) has a line for each
    scenario, with `scenario_verdict`, before that scenario's deciding steps, which are named `<scenario>/<step>`;
    the report of one scenario has none."""
    steps = doc.get("steps")
    steps = [x for x in steps if isinstance(x, dict)] if isinstance(steps, list) else []
    return steps, [x for x in steps if "scenario_verdict" in x]


def _native_said(doc: dict) -> str:
    """What a native report says broke it: its `broken.error`, else its `error`."""
    broken = doc.get("broken")
    return str((broken.get("error") if isinstance(broken, dict) else None) or doc.get("error") or "")


def native_broken(doc: dict) -> list:
    """What a native report says broke, as (scenario, error): each BROKEN or CRASH scenario of a list, by its own
    line; for the report of one scenario, that one, with no name (`broken.error`, else `error`)."""
    lines = [x for x in _native_lines(doc)[1] if x.get("verdict") == "BROKEN"]
    if lines:
        return [(str(x.get("step")), str(x.get("error") or "")) for x in lines]
    return [("", _native_said(doc))]


def _broken_text(broken: list) -> str:
    """`a: its error; b: its error`, for up to NAMED of them, and the rest counted. Together the errors get the
    BROKEN_CHARS one error had, so a long first error cannot push the others off the line."""
    shown, rest = broken[:NAMED], len(broken) - NAMED
    if sum(len(e) for _n, e in shown) > BROKEN_CHARS:
        each = max(80, BROKEN_CHARS // len(shown))
        shown = [(n, e[:each]) for n, e in shown]
    return "; ".join([f"{n}: {e}" if n else e for n, e in shown] + ([f"and {rest} more"] if rest > 0 else []))


def _failed_text(failed: list) -> str:
    """`failed: a/x, a/y, b/z`, the failed steps in the report's order. When there are more than NAMED, each
    scenario's first failed step comes before any scenario's second, so as many of the scenarios that failed as fit
    are named before the rest are counted."""
    if len(failed) > NAMED:
        seen, first, later = set(), [], []
        for f in failed:
            scenario = f.split("/", 1)[0] if "/" in f else ""
            (later if scenario in seen else first).append(f)
            seen.add(scenario)
        failed = first + later
    return "failed: " + named(failed)


def not_passing(doc) -> list:
    """Every scenario of a native report that is not a pass, in the report's order, each with its first failing
    step: [{scenario, verdict, step, means, error}]. `verdict` is the scenario's own word (FAIL, BROKEN, CRASH,
    SKIPPED); `step` is its first FAIL step (else the first of its `failures`, else None) and `means` what that step
    says it means; `error` is what broke it, or why it was skipped. A list's report gives one row per such scenario;
    the report of one scenario gives one row, named by its `verb`. [] for anything that is not a native report. It
    is read when a job prints its line, after the record is written, so it takes a report of any shape and never
    raises: a member that is not what a native report has is read as absent."""
    if not isinstance(doc, dict):
        return []
    steps, lines = _native_lines(doc)
    failures = [str(f) for f in doc["failures"]] if isinstance(doc.get("failures"), list) else []

    def row(name: str, verdict: str, own: list, own_failures: list, error) -> dict:
        first = next((x for x in own if x.get("verdict") == "FAIL"), None)
        return {"scenario": name, "verdict": verdict,
                "step": str(first.get("step")) if first else (own_failures[0] if own_failures else None),
                "means": (first.get("means") or first.get("why") or first.get("note")) if first else None,
                "error": error or None}
    if not lines:                                     # the report of one scenario
        verdict = str(doc.get("verdict"))
        if verdict == "PASS" or verdict not in NATIVE:
            return []
        error = _native_said(doc) or (doc.get("why") if verdict == "SKIPPED" else None)
        return [row(str(doc.get("verb") or ""), verdict, steps, failures, error)]
    out = []
    for x in lines:
        name, verdict = str(x.get("step")), str(x.get("scenario_verdict"))
        if verdict == "PASS":
            continue
        at = len(name) + 1                            # its steps and failures are named <scenario>/<step>
        own = [{**y, "step": str(y.get("step"))[at:]} for y in steps if str(y.get("step")).startswith(name + "/")]
        out.append(row(name, verdict, own, [f[at:] for f in failures if f.startswith(name + "/")],
                       x.get("error") or x.get("why")))
    return out


def not_passing_lines(suites: list, bound: int = NAMED * 5, width: int = 300) -> list:
    """What a job's summary says under its line, for the native suites of its record (`suites`: the record's
    members): per suite with a scenario that is not a pass, (a heading, one line per such scenario). Read from the
    report the record already holds (`report`), so the record's own shape is as it was."""
    out = []
    for r in suites or []:
        r = r if isinstance(r, dict) else {}
        doc = r.get("report")
        rows = not_passing(doc) if r.get("format") == "native" else []
        if not rows:
            continue
        total = len(_native_lines(doc)[1])
        head = (f"suite {r.get('suite')}: {len(rows)} of {total} scenarios did not pass" if total else
                f"suite {r.get('suite')} did not pass")
        said = []
        for x in rows[:bound]:
            first = (f"first failing step {x['step']}" + (f" ({str(x['means'])[:width]})" if x["means"] else "")
                     if x["step"] else "")
            what = "; ".join(y for y in (str(x["error"])[:width] if x["error"] else "", first) if y)
            said.append(f"{x['verdict']} {x['scenario']}".rstrip() + (f": {what}" if what else ""))
        if len(rows) > bound:
            said.append(f"and {len(rows) - bound} more")
        out.append((head, said))
    return out


def ingest_native(doc: Optional[dict], stdout: str, exit_code: Optional[int], strictness: str) -> dict:
    src = "report"
    if doc is None:
        doc, src = _decode_tail(stdout, "═══ VERDICT"), "stdout"
    if doc is None:
        return {"verdict": "error", "why": f"no report and no verdict printed (exit {exit_code})", "tests": []}
    top = str(doc.get("verdict"))
    v = NATIVE.get(top)
    steps = [s for s in doc.get("steps") or [] if isinstance(s, dict)]
    tests = [{"name": s.get("step"), "status": s.get("verdict"),
              "verdict": {"FAIL": "fail", "FIXED": "fail" if strictness == "strict" else "pass",
                          "KNOWN_RED": "known_red", "SKIPPED": "unimplemented", "BROKEN": "error"}[s["verdict"]],
              "why": s.get("means") or s.get("why") or s.get("note") or s.get("error") or s.get("issue")}
             for s in steps if s.get("verdict") in ("FAIL", "FIXED", "KNOWN_RED", "SKIPPED", "BROKEN")]
    fixed = [{"step": s.get("step"), "issue": s.get("issue")} for s in steps if s.get("verdict") == "FIXED"]
    known = [{"step": k.get("step"), "issue": k.get("issue")} for k in doc.get("known_red") or []
             if isinstance(k, dict)]
    if v is None:
        return {"verdict": "error", "why": f"native verdict {top!r} is none of {sorted(NATIVE)}", "tests": tests,
                "known_red": known, "fixed": fixed, "source": src}
    # FAIL AND BROKEN TOGETHER (CIRISHarness#102). A BROKEN report used to say only what broke, so the steps that
    # FAILED in the same suite were on no line a person reads (CIRISServer run 50974137255: `BROKEN: add_device: ...`
    # while `add_device_then_contact/later_contact:invitation_listed_NOT` had failed too). Both are named now, the
    # counts first when there are both, and what is past NAMED is counted.
    failed = [str(f) for f in doc.get("failures") or []]
    broken = native_broken(doc) if v == "error" else []
    why = {"pass": "", "unimplemented": str(doc.get("why") or "SKIPPED (no reason given)"),
           "fail": _failed_text(failed),
           "error": (f"{len(broken)} broken, {len(failed)} failed. " if failed else "") + f"{top}: "
                    + _broken_text(broken) + (f"; {_failed_text(failed)}" if failed else "")}[v]
    if fixed and strictness == "strict":
        v = worst([v, "fail"])
        why = "; ".join(x for x in (why, "FIXED (take the known_red mark off): "
                                    + ", ".join(f"{f['step']} ({f['issue']})" for f in fixed)) if x)
    if exit_code not in (None, 0) and v in ("pass", "unimplemented"):
        v, why = "error", f"the suite exited {exit_code} with a {top} verdict"
    return {"verdict": v, "why": why, "tests": tests, "known_red": known, "fixed": fixed, "source": src,
            "native_verdict": top, "skipped": doc.get("skipped") or []}


def ingest_agent(doc: Optional[dict], exit_code: Optional[int]) -> dict:
    if not isinstance(doc, dict):
        return {"verdict": "error", "why": f"no qa_runner JSON report (exit {exit_code})", "tests": []}
    results = doc.get("results") or {}
    tests = []
    for name, r in results.items() if isinstance(results, dict) else ():
        st = str((r or {}).get("status") or "")
        v = "pass" if "PASS" in st else "unimplemented" if "SKIP" in st else "fail"
        if v == "pass" and (r or {}).get("success") is False:
            v = "fail"
        tests.append({"name": name, "status": st, "verdict": v, "why": (r or {}).get("error")})
    gate = doc.get("incidents_gate") or {}
    if gate.get("unverifiable"):
        return {"verdict": "error", "why": "the incidents gate CANNOT CERTIFY (the incidents log was not readable)",
                "tests": tests, "incidents": gate}
    if not tests:
        return {"verdict": "error", "why": "the qa_runner report holds no result", "tests": [], "incidents": gate}
    v = worst([t["verdict"] for t in tests] + (["fail"] if gate.get("failed") else []))
    bad = [t["name"] for t in tests if t["verdict"] != "pass"]
    why = "; ".join(x for x in (("not passing: " + named(bad)) if bad else "",
                                "the incidents gate failed" if gate.get("failed") else "") if x)
    if exit_code not in (None, 0) and v == "pass":
        v, why = "error", f"qa_runner exited {exit_code} with every result passing"
    return {"verdict": v, "why": why, "tests": tests, "incidents": gate}


def ingest_junit(path: Optional[Path], exit_code: Optional[int]) -> dict:
    if path is None:
        return {"verdict": "error", "why": f"no JUnit report (exit {exit_code})", "tests": []}
    try:
        root = ET.parse(path).getroot()
    except (ET.ParseError, OSError) as e:
        return {"verdict": "error", "why": f"the JUnit report is not XML ({e})", "tests": []}
    tests = []
    for tc in root.iter("testcase"):
        name = ".".join(x for x in (tc.get("classname"), tc.get("name")) if x)
        kinds = {c.tag: (c.get("message") or (c.text or "").strip()[:300]) for c in tc}
        v = "error" if "error" in kinds else "fail" if "failure" in kinds else \
            "unimplemented" if "skipped" in kinds else "pass"
        tests.append({"name": name, "verdict": v, "why": kinds.get("error") or kinds.get("failure")
                      or kinds.get("skipped") or ""})
    if not tests:
        return {"verdict": "error", "why": "the JUnit report holds no testcase", "tests": []}
    v = worst(t["verdict"] for t in tests)
    if exit_code not in (None, 0) and v == "pass":
        v = "error"
    return {"verdict": v, "why": ", ".join(t["name"] for t in tests if t["verdict"] != "pass")[:600], "tests": tests}


GENERIC = {"pass": "pass", "passed": "pass", "ok": "pass", "fail": "fail", "failed": "fail", "error": "error",
           "skip": "unimplemented", "skipped": "unimplemented", "unimplemented": "unimplemented"}


def ingest_json(doc, exit_code: Optional[int]) -> dict:
    if not isinstance(doc, dict):
        return {"verdict": "error", "why": f"no JSON report (exit {exit_code})", "tests": []}
    tests = []
    for t in doc.get("tests") or []:
        st = str((t or {}).get("status", "")).lower()
        tests.append({"name": (t or {}).get("name"), "status": st, "verdict": GENERIC.get(st, "error"),
                      "why": (t or {}).get("why") or ("" if st in GENERIC else f"status {st!r} is not known")})
    top = doc.get("verdict")
    if top is None and not tests:
        return {"verdict": "error", "why": "the JSON report has neither `verdict` nor `tests`", "tests": []}
    vs = [t["verdict"] for t in tests] + ([GENERIC.get(str(top).lower(), "error")] if top is not None else [])
    v = worst(vs)
    if exit_code not in (None, 0) and v == "pass":
        v = "error"
    return {"verdict": v, "why": str(doc.get("why") or ", ".join(str(t["name"]) for t in tests
                                                               if t["verdict"] != "pass"))[:600], "tests": tests}


def find_report(pattern: str) -> Optional[Path]:
    hits = [Path(p) for p in glob.glob(pattern)] if any(c in pattern for c in "*?[") else \
        ([Path(pattern)] if Path(pattern).is_file() else [])
    hits = [h for h in hits if h.is_file()]
    return max(hits, key=lambda p: p.stat().st_mtime) if hits else None


def ingest(fmt: str, report: Optional[Path], stdout: str, exit_code: Optional[int], strictness: str = "strict") -> dict:
    def load():
        if report is None:
            return None
        try:
            return json.loads(report.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
    if fmt == "native":
        out = ingest_native(load(), stdout, exit_code, strictness)
    elif fmt == "agent":
        out = ingest_agent(load(), exit_code)
    elif fmt == "junit":
        out = ingest_junit(report, exit_code)
    elif fmt == "json":
        out = ingest_json(load(), exit_code)
    elif fmt == EXIT:
        return {"verdict": "pass" if exit_code == 0 else "fail" if exit_code is not None else "error",
                "why": "" if exit_code == 0 else f"exit {exit_code}: {last_lines(stdout)}".rstrip(": "), "tests": []}
    else:
        return {"verdict": "error", "why": f"format {fmt!r} is none of {list(MESH_FORMATS)}", "tests": []}
    # A suite that left no report says why in its own words: the last lines it printed go into `why`.
    if out.get("verdict") == "error" and str(out.get("why", "")).startswith("no ") and exit_code not in (None, 0):
        tail = last_lines(stdout)
        if tail:
            out["why"] = f"{out['why']}; it said: {tail}"
    return out


def read_report(fmt: str, pattern: str, stdout: str, exit_code: Optional[int], strictness: str = "strict") -> dict:
    """The report at `pattern` (a glob: the newest match), ingested by `fmt`: {verdict, why, tests, ...,
    report_path, report}. `report_path` is None when nothing matched; `report` is the parsed JSON (None for junit).
    The mesh's suites and the platform legs' suites both read their reports through this one function."""
    report = find_report(pattern) if pattern else None
    got = ingest(fmt, report, stdout, exit_code, strictness)
    raw = None
    if report is not None and fmt not in ("junit", EXIT):
        try:
            raw = json.loads(report.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raw = None
    return {**got, "report_path": str(report) if report else None, "report": raw}


# ── run ───────────────────────────────────────────────────────────────────────

def _stop_group(proc: subprocess.Popen, grace: float = 10.0) -> None:
    td.stop_group(proc, signal.SIGTERM, grace=grace)


def run(s: Suite, values: dict, clock, work: Path, root: Path, *, env: Optional[dict] = None,
        strictness: str = "strict", secrets=(), state_work: Optional[Path] = None,
        on_start: Optional[Callable[[], None]] = None, docker: Optional[Callable] = None,
        slice_names: Optional[list] = None) -> dict:
    """Run one suite and return its record member (already redacted). `values` fill the slots (`work` is set
    here); `clock` is the mesh clock (started when the command starts, unless already running); `state_work` is
    where teardown's state lives; `slice_names` is this lane's share of the suite's cases, written to
    `{work}/slice.json` for the `{slice}` slot (lanes.py)."""
    sw = Path(work) / "suites" / s.name
    if sw.exists():
        import shutil  # noqa: PLC0415
        shutil.rmtree(sw)
    sw.mkdir(parents=True)
    vals = {**values, "work": str(sw)}
    slice_rec = None
    if slice_names is not None:
        data = ln.slice_bytes(slice_names)
        (sw / ln.SLICE_FILE).write_bytes(data)
        vals["slice"] = str(sw / ln.SLICE_FILE)
        slice_rec = {"path": vals["slice"], "count": len(slice_names), "sha256": ln.slice_sha256(slice_names)}
    base_env = dict(os.environ if env is None else env)
    secrets = tuple(secrets) + rr.env_secrets(base_env)
    rec: dict = {"suite": s.name, "format": s.format, "cmd": s.cmd, "started": None, "seconds": None,
                 "exit": None, "ports": list(s.port_range) if s.port_range else None}
    if slice_rec:
        rec["slice"] = slice_rec

    registered: list = []

    def done(v: str, why: str, **more) -> dict:
        rec.update({"verdict": v, "why": why, **more})
        if registered:                                   # however the suite ended, its containers go now
            rec["containers"] = td.remove_containers(registered, docker)
        return rr.scrub(rec, secrets, s.redact)  # type: ignore[return-value]
    try:
        argv = shlex.split(expand(s.cmd, vals, f"suites.{s.name}.cmd"))
        report_glob = expand(s.report, vals, f"suites.{s.name}.report", quote=False) if s.report else ""
        setups = [shlex.split(expand(c, vals, f"suites.{s.name}.setup")) for c in s.setup]
        cenv = {k: expand(v, vals, f"suites.{s.name}.env.{k}", quote=False) for k, v in s.env.items()}
        homes = {k: Path(expand(v, vals, f"suites.{s.name}.homes.{k}", quote=False)).resolve()
                 for k, v in s.homes.items()}
    except UnavailableSlot as e:
        return done("unimplemented", f"suite {s.name}: {e}")
    except SuiteError as e:
        return done("error", str(e))
    if not argv:
        return done("error", f"suite {s.name}: the command is empty")
    outside = {k: str(p) for k, p in homes.items() if not p.is_relative_to(Path(work).resolve())}
    if outside:
        return done("error", f"suite {s.name}: homes {outside} are outside the work directory {work}; a home the "
                             "run registers lives under it")
    for p in homes.values():                             # the run's from now on: teardown removes it
        td.register_home(state_work or Path(work), p)
    rec["homes"] = {k: str(p) for k, p in homes.items()}
    if s.containers:
        if docker is None and not td.docker_present(base_env.get("PATH")):
            return done("error", f"suite {s.name} declares containers {list(s.containers)}, and docker is not on "
                                 "this runner")
        td.register_containers(state_work or Path(work), s.containers)
        registered.extend(s.containers)
    td.register_evidence(state_work or Path(work), sw / ln.EVIDENCE_DIR, rr.env_secret_names(base_env))
    cwd = (Path(root) / s.cwd).resolve()
    log = sw.parent / f"{s.name}.log"
    out_env = {**base_env, **cenv, "HARNESS_SUITE": s.name, "HARNESS_SUITE_WORK": str(sw)}
    if s.port_range:
        out_env.update({"HARNESS_SUITE_PORT_LO": str(s.port_range[0]), "HARNESS_SUITE_PORT_HI": str(s.port_range[1])})
    with log.open("wb") as fh:
        for cmd in setups:                     # bring-up: before the clock
            fh.write(f"=== harness: setup {' '.join(cmd)}\n".encode("utf-8"))
            fh.flush()
            try:
                got = subprocess.run(cmd, cwd=cwd, env=out_env, stdout=fh, stderr=subprocess.STDOUT,
                                     timeout=SETUP_TIMEOUT_S)
            except (OSError, subprocess.TimeoutExpired) as e:
                return done("error", f"suite {s.name}: setup {cmd[0]} did not run ({type(e).__name__}: {e})")
            if got.returncode != 0:
                return done("error", f"suite {s.name}: setup `{' '.join(cmd)[:120]}` exited {got.returncode}",
                            log_tail=_tail(log, secrets))
        clock.start()
        out_env = clock.node_env(out_env)
        ttl = str(out_env.get(capped.IDENTITY_TTL_ENV, ""))
        rec["identity_ttl_s"] = int(ttl) if ttl.isdigit() else ttl or None
        rec["started"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        fh.write(f"=== harness: run {' '.join(argv)}\n".encode("utf-8"))
        fh.flush()
        t0 = time.monotonic()
        try:
            proc = subprocess.Popen(argv, cwd=cwd, env=out_env, stdout=fh, stderr=subprocess.STDOUT,
                                    start_new_session=True)
        except OSError as e:
            return done("error", f"suite {s.name}: {argv[0]} did not start ({e})")
        if hasattr(os, "getpgid"):
            td.register_process(state_work or Path(work), proc.pid)
        if on_start:
            on_start()
        timed_out = own = False
        limit = clock.remaining_s()
        if s.timeout_minutes and s.timeout_minutes * 60 < limit:
            limit, own = s.timeout_minutes * 60, True
        with Live(s.name, log, fh.tell(), secrets):
            try:
                proc.wait(timeout=max(1.0, limit))
            except subprocess.TimeoutExpired:
                timed_out = True
                _stop_group(proc)
        rec["seconds"], rec["exit"] = round(time.monotonic() - t0, 1), proc.returncode
    # The scrub never raises for one file (it removes and names what it cannot scrub); anything else it raises, or a
    # scrub that left something it could not scrub, deletes the evidence: never left raw for the upload. Only a scrub
    # that succeeded is marked, so teardown removes evidence it then lacks the secrets for.
    try:
        ev = td.scrub_evidence(sw / ln.EVIDENCE_DIR, secrets)
    except Exception as e:  # noqa: BLE001 — whatever broke, the evidence goes
        why = td._remove(sw / ln.EVIDENCE_DIR)
        ev = {"dir": str(sw / ln.EVIDENCE_DIR), "ok": False,
              "result": f"removed: the scrub raised ({td._why(e)})" + ("" if why is None else
                                                                      f"; could not remove ({why})")}
    if ev is not None and not ev.get("ok") and "result" not in ev:
        why = td._remove(sw / ln.EVIDENCE_DIR)
        ev["result"] = "removed: the scrub left what it could not scrub" + ("" if why is None else
                                                                           f"; could not remove ({why})")
    if ev is not None:
        rec["evidence"] = ev
    if ev is not None and ev.get("ok"):
        td.mark_evidence_scrubbed(state_work or Path(work), sw / ln.EVIDENCE_DIR)
    stdout = log.read_text(encoding="utf-8", errors="replace")
    tail = _tail(log, secrets)
    if timed_out and own:
        return done("error", f"suite {s.name}: TIMEOUT, still running after its {s.timeout_minutes:g} min; stopped",
                    log_tail=tail)
    if timed_out:
        return done("error", f"suite {s.name} was still running at the mesh deadline ({clock.cap.minutes} min); "
                    "stopped", log_tail=tail)
    got = read_report(s.format, report_glob, stdout, proc.returncode, strictness)
    v, why = got.pop("verdict"), got.pop("why")
    missing = sorted(k for k, p in homes.items() if not p.is_dir())
    if missing:
        v = worst([v, "error"])
        why = "; ".join(x for x in (why, f"declared home(s) {missing} do not exist after the suite") if x)
    return done(v, why, log_tail=tail, **got)


class Live:
    """A suite's output on this job's own log while the suite runs (CIRISHarness#75). The suite writes to its file;
    this reads the file as it grows and prints each whole line, scrubbed as `log_tail` is, behind `  | `, so a line
    that looks like a workflow command (`::error::`) is only text. When nothing was printed for `beat_s`, it says that
    the suite still runs and for how long. What it prints is a help to whoever watches: nothing here fails a suite."""

    def __init__(self, name: str, log: Path, start: int, secrets=(), *, say: Callable[[str], None] = None,
                 beat_s: float = 60.0, poll_s: float = 0.5) -> None:
        self.name, self.log, self.at, self.secrets = name, log, start, secrets
        self.say, self.beat_s, self.poll_s = say or (lambda x: print(x, flush=True)), beat_s, poll_s
        self.rest, self.t0 = b"", time.monotonic()
        self.last = self.t0
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self._follow, name=f"live-{name}", daemon=True)

    def __enter__(self) -> "Live":
        self.thread.start()
        return self

    def __exit__(self, *_) -> None:
        self.stop.set()
        self.thread.join(timeout=10)

    def _line(self, raw: bytes) -> None:
        text = rr.scrub_text(raw.decode("utf-8", "replace").rstrip("\r"), self.secrets)
        try:
            self.say(f"  | {text}")
        except UnicodeEncodeError:              # a Windows console's code page
            self.say(f"  | {text.encode('ascii', 'replace').decode('ascii')}")
        self.last = time.monotonic()

    def _read(self, last: bool = False) -> None:
        with self.log.open("rb") as fh:
            fh.seek(self.at)
            got = fh.read()
        self.at += len(got)
        *lines, self.rest = (self.rest + got).split(b"\n")
        for raw in lines:
            self._line(raw)
        if last and self.rest:
            self._line(self.rest)

    def _follow(self) -> None:
        try:
            while not self.stop.wait(self.poll_s):
                self._read()
                now = time.monotonic()
                if now - self.last >= self.beat_s:
                    self.say(f"  | ({self.name} is still running, {(now - self.t0) / 60:.0f} min; nothing said for "
                             f"{now - self.last:.0f} s)")
                    self.last = now
            self._read(last=True)
        except (OSError, ValueError):           # the file or the console is gone: the record still has the output
            return


def _tail(log: Path, secrets=()) -> list:
    try:
        lines = log.read_text(encoding="utf-8", errors="replace").splitlines()[-TAIL:]
    except OSError:
        return []
    return [rr.scrub_text(x, secrets) for x in lines]


def known_red(records: list) -> dict:
    """{still_red: [...], fixed: [...]} over the suite members (and a native case's `scenario` member, peer_churn) of
    job records: the workflow's `known_red` output."""
    still, fixed = [], []
    for r in records:
        for s in ((r or {}).get("suites") or []) + ([r["scenario"]] if isinstance((r or {}).get("scenario"), dict)
                                                     else []):
            name = s.get("suite") or s.get("name")
            still += [{"suite": name, **k} for k in s.get("known_red") or []]
            fixed += [{"suite": name, **k} for k in s.get("fixed") or []]
    return {"still_red": still, "fixed": fixed}
