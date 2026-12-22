"""H3 + H18: the reusable workflow, checked statically. It parses; it takes at most 25 inputs, and the same inputs
as `resolve` reads; every job has `timeout-minutes`; every mesh-holding job's literal is capped.JOB_TIMEOUT_MIN
(bring-up + cap + teardown) and sets the TTL and the mesh minutes from `resolve`; teardown and the record uploads
run under `always()`, kept 14 days; one mesh per repository, queued; secrets named, never `secrets: inherit`; no
input spliced into a shell line. The examples are checked against it. Each check is planted red once."""

from __future__ import annotations

import ast
import copy
import json
import re
from pathlib import Path

import pytest
import yaml

import ciris_harness
from ciris_harness import __main__ as cli
from ciris_harness import capped
from ciris_harness import harness_config as hc
from ciris_harness import resolve as r
from ciris_harness import run_spec

ROOT = Path(__file__).resolve().parents[1]
WF = ROOT / ".github" / "workflows" / "harness.yml"
EXAMPLES = ROOT / "examples"
SRC = ROOT / "src" / "ciris_harness"
MESH_JOBS = ("mesh", "platform")
#: The model keys the mesh step's suites read (named one by one; the platform job has the same three).
MODEL_KEYS = ("OPENROUTER_API_KEY", "ANTHROPIC_API_KEY", "DEEPINFRA_API_KEY")
RETENTION_DAYS = 14


def load(p: Path) -> dict:
    doc = yaml.safe_load(p.read_text(encoding="utf-8"))
    doc["on"] = doc.pop(True, doc.get("on"))         # YAML 1.1 reads the key `on` as True
    return doc


@pytest.fixture(scope="module")
def wf() -> dict:
    return load(WF)


def problems(wf: dict, text: str) -> list[str]:
    """Every rule the workflow breaks, by name (the planted reds below go through this same function)."""
    out = []
    call, disp = wf["on"].get("workflow_call") or {}, wf["on"].get("workflow_dispatch") or {}
    for name, trig in (("workflow_call", call), ("workflow_dispatch", disp)):
        n = len(trig.get("inputs") or {})
        if n > r.MAX_INPUTS:
            out.append(f"{name} has {n} inputs (at most {r.MAX_INPUTS})")
    if re.search(r"^\s*secrets:\s*inherit", text, re.M):
        out.append("secrets: inherit")
    for jname, job in (wf.get("jobs") or {}).items():
        if "timeout-minutes" not in job:
            out.append(f"job {jname} has no timeout-minutes")
        for step in job.get("steps") or []:
            if "${{ inputs." in str(step.get("run", "")):
                out.append(f"job {jname} splices an input into a shell line: {step.get('name') or step['run'][:40]}")
            if "upload-artifact" in str(step.get("uses", "")):
                if "always()" not in str(step.get("if", "")):
                    out.append(f"job {jname} uploads its records only on success")
                if (step.get("with") or {}).get("retention-days") != RETENTION_DAYS:
                    out.append(f"job {jname} keeps its records other than {RETENTION_DAYS} days")
        if "concurrency" in job and "strategy" in job:
            out.append(f"job {jname} puts a concurrency group on a matrix (pending legs cancel each other)")
    for jname in MESH_JOBS:
        if jname not in (wf.get("jobs") or {}):
            continue                                     # a caller holds no mesh itself
        job = wf["jobs"][jname]
        if job.get("timeout-minutes") != capped.JOB_TIMEOUT_MIN:
            out.append(f"job {jname} timeout-minutes is {job.get('timeout-minutes')}, not capped.JOB_TIMEOUT_MIN")
        env = job.get("env") or {}
        if "needs.resolve.outputs.ttl_s" not in str(env.get(capped.IDENTITY_TTL_ENV)):
            out.append(f"job {jname} does not set {capped.IDENTITY_TTL_ENV} from resolve")
        if "needs.resolve.outputs.minutes" not in str(env.get(capped.DEADLINE_ENV)):
            out.append(f"job {jname} does not set {capped.DEADLINE_ENV} from resolve")
        tear = [s for s in job.get("steps") or [] if "ciris-harness teardown" in str(s.get("run", ""))]
        if not tear or any(s.get("if") != "always()" for s in tear):
            out.append(f"job {jname} has no teardown under if: always()")
    job = (wf.get("jobs") or {}).get("suite")
    if job is not None:                                   # the lanes of a suite run that starts no node (H13)
        if job.get("timeout-minutes") != capped.SUITE_JOB_TIMEOUT_MIN:
            out.append(f"job suite timeout-minutes is {job.get('timeout-minutes')}, not capped.SUITE_JOB_TIMEOUT_MIN")
        env = job.get("env") or {}
        for k, src in ((capped.IDENTITY_TTL_ENV, "ttl_s"), (capped.DEADLINE_ENV, "minutes")):
            if f"needs.resolve.outputs.{src}" not in str(env.get(k)):
                out.append(f"job suite does not set {k} from resolve")
        tear = [s for s in job.get("steps") or [] if "ciris-harness teardown" in str(s.get("run", ""))]
        if not tear or any(s.get("if") != "always()" for s in tear):
            out.append("job suite has no teardown under if: always()")
    conc = wf.get("concurrency") or {}
    if "github.repository" not in str(conc.get("group")) or conc.get("cancel-in-progress") is not False:
        out.append("no per-repository, queued concurrency group")
    return out


def test_it_parses_and_breaks_no_rule(wf):
    assert problems(wf, WF.read_text(encoding="utf-8")) == []


def test_each_rule_is_shown_red_once(wf):
    text = WF.read_text(encoding="utf-8")
    plants = []
    w = copy.deepcopy(wf)
    w["on"]["workflow_dispatch"]["inputs"].update({f"extra{i}": {"type": "string"} for i in range(2)})
    plants.append((w, text, "workflow_dispatch has 26 inputs"))
    plants.append((wf, text + "\n    secrets: inherit\n", "secrets: inherit"))
    w = copy.deepcopy(wf)
    del w["jobs"]["verdict"]["timeout-minutes"]
    plants.append((w, text, "job verdict has no timeout-minutes"))
    w = copy.deepcopy(wf)
    w["jobs"]["mesh"]["timeout-minutes"] = 75
    plants.append((w, text, "job mesh timeout-minutes is 75"))
    w = copy.deepcopy(wf)
    next(s for s in w["jobs"]["platform"]["steps"] if "ciris-harness teardown" in str(s.get("run")))["if"] = "success()"
    plants.append((w, text, "job platform has no teardown under if: always()"))
    w = copy.deepcopy(wf)
    del w["jobs"]["mesh"]["env"][capped.IDENTITY_TTL_ENV]
    plants.append((w, text, f"job mesh does not set {capped.IDENTITY_TTL_ENV}"))
    w = copy.deepcopy(wf)
    w["jobs"]["gate"]["steps"][-2]["run"] = "ciris-harness mesh --kind gate --target ${{ inputs.target }}"
    plants.append((w, text, "job gate splices an input into a shell line"))
    w = copy.deepcopy(wf)
    w["jobs"]["platform"]["concurrency"] = {"group": "x"}
    plants.append((w, text, "puts a concurrency group on a matrix"))
    w = copy.deepcopy(wf)
    w["concurrency"]["cancel-in-progress"] = True
    plants.append((w, text, "no per-repository, queued concurrency group"))
    w = copy.deepcopy(wf)
    w["jobs"]["suite"]["timeout-minutes"] = capped.JOB_TIMEOUT_MIN
    plants.append((w, text, "job suite timeout-minutes is 120, not capped.SUITE_JOB_TIMEOUT_MIN"))
    w = copy.deepcopy(wf)
    del w["jobs"]["suite"]["env"][capped.DEADLINE_ENV]
    plants.append((w, text, f"job suite does not set {capped.DEADLINE_ENV}"))
    w = copy.deepcopy(wf)
    next(s for s in w["jobs"]["suite"]["steps"] if "teardown" in str(s.get("run")))["if"] = "success()"
    plants.append((w, text, "job suite has no teardown under if: always()"))
    w = copy.deepcopy(wf)
    w["jobs"]["resolve"]["steps"][-1]["with"]["retention-days"] = 90
    plants.append((w, text, "keeps its records other than 14 days"))
    for w, t, want in plants:
        got = problems(w, t)
        assert any(want in p for p in got), (want, got)


def test_the_inputs_are_the_ones_resolve_reads_with_the_same_defaults(wf):
    call = wf["on"]["workflow_call"]["inputs"]
    disp = wf["on"]["workflow_dispatch"]["inputs"]
    assert set(disp) == set(call) | {"consumer"} and set(disp) == set(r.DEFAULTS)
    assert len(disp) == 24 and len(call) == 23
    for k, spec in call.items():
        assert spec["default"] == r.DEFAULTS[k], k
    assert disp["consumer"]["required"] is True
    assert disp["mode"]["options"] == list(r.MODES) and disp["capture"]["options"] == list(r.CAPTURE)
    assert call["duration_minutes"] == {"type": "number", "default": capped.DEFAULT_MINUTES}


def test_the_jobs_outputs_and_secrets(wf):
    assert set(wf["jobs"]) == {"resolve", "gate", "build", "mesh", "suite", "platform", "verdict"}
    assert wf["jobs"]["verdict"]["if"] == "always()"
    assert set(wf["jobs"]["verdict"]["needs"]) == {"resolve", "gate", "build", "mesh", "suite", "platform"}
    assert set(wf["on"]["workflow_call"]["outputs"]) == {"verdict", "record", "record_sha256", "known_red"}
    assert all(s == {"required": False} for s in wf["on"]["workflow_call"]["secrets"].values())
    assert wf["permissions"] == {"contents": "read"}


def test_the_job_literal_is_the_engines_and_bounds_bring_up_mesh_and_teardown(wf):
    assert capped.job_timeout_holds()
    assert all(wf["jobs"][j]["timeout-minutes"] == capped.JOB_TIMEOUT_MIN for j in MESH_JOBS)
    # the lanes of a suite run that starts no node: their own literal, held to capped.SUITE_JOB_TIMEOUT_MIN
    assert capped.suite_job_timeout_holds() and wf["jobs"]["suite"]["timeout-minutes"] == 360 == \
        capped.SUITE_JOB_TIMEOUT_MIN


def test_the_workflow_installs_the_engine_it_was_released_with(wf):
    assert wf["env"]["HARNESS_VERSION"] == ciris_harness.__version__


# ── the examples ─────────────────────────────────────────────────────────────

CALLERS = sorted(EXAMPLES.glob("*/harness-caller.yml"))


def test_there_is_a_caller_for_each_consumer():
    assert [p.parent.name for p in CALLERS] == ["agent", "client", "edge", "ratchet", "server"]


@pytest.mark.parametrize("path", CALLERS, ids=lambda p: p.parent.name)
def test_each_caller_uses_the_workflow_with_known_inputs_and_named_secrets(wf, path):
    text = path.read_text(encoding="utf-8")
    doc = load(path)
    assert problems({"on": {}, "jobs": {}, "concurrency": {"group": "github.repository", "cancel-in-progress": False}},
                    text) == []
    (job,) = doc["jobs"].values()
    assert job["uses"] == f"CIRISAI/CIRISHarness/.github/workflows/harness.yml@v{__import__('ciris_harness').__version__}"
    assert "permissions" in job and job["permissions"]["contents"] == "read"
    assert set(job["with"]) <= set(wf["on"]["workflow_call"]["inputs"]), set(job["with"])
    secrets = job.get("secrets")
    assert secrets is None or (isinstance(secrets, dict)
                               and set(secrets) <= set(wf["on"]["workflow_call"]["secrets"]))


@pytest.mark.parametrize("path", sorted(EXAMPLES.glob("*/ciris-harness.json")), ids=lambda p: p.parent.name)
def test_each_manifest_is_a_version_2_manifest_the_engine_reads(path):
    doc = hc.load_manifest(path)
    assert doc["harness"] == 2 and (doc["host"].startswith("CIRIS") or doc["host"] == "RATCHET")


@pytest.mark.parametrize("path", sorted(EXAMPLES.glob("*/*.yaml")), ids=lambda p: p.name)
def test_each_run_spec_validates(path):
    run_spec.validate(yaml.safe_load(path.read_text(encoding="utf-8")), str(path))


def test_the_client_example_is_this_repos_manifest():
    mine = ROOT.parent / "ciris-harness.json"
    if mine.is_file():
        assert json.loads(mine.read_text(encoding="utf-8")) == \
            json.loads((EXAMPLES / "client" / "ciris-harness.json").read_text(encoding="utf-8"))


# ── the mesh job does the work (H4, H5, H7, H19) ─────────────────────────────

def mesh_problems(wf: dict) -> list[str]:
    """The mesh job runs the engine's provider in the consumer's checkout, before teardown, on one work directory
    under the runner temp that teardown is then pointed at; it reads release assets and fixtures with the caller's
    token and no secret; the verdict job publishes the known reds the suites reported."""
    out = []
    job = wf["jobs"]["mesh"]
    steps = job.get("steps") or []
    hold = [s for s in steps if "ciris-harness mesh --kind mesh" in str(s.get("run", ""))]
    tear = [s for s in steps if "ciris-harness teardown" in str(s.get("run", ""))]
    if len(hold) != 1:
        return ["the mesh job has no single `ciris-harness mesh --kind mesh` step"]
    h = hold[0]
    if "matrix.chunk" not in str((h.get("env") or {}).get("CHUNK")):
        out.append("the mesh step is not given its matrix chunk")
    work = str((h.get("env") or {}).get("HARNESS_WORK"))
    if "runner.temp" not in work:
        out.append("the mesh step's homes are not under the runner temp")
    if tear and str((tear[0].get("env") or {}).get("HARNESS_WORK")) != work:
        out.append("teardown is pointed at another work directory than the mesh step")
    if tear and steps.index(tear[0]) < steps.index(h):
        out.append("teardown runs before the mesh step")
    if not any("actions/checkout" in str(s.get("uses", "")) for s in steps[:steps.index(h)]):
        out.append("the mesh step does not run in the consumer's checkout")
    if "github.token" not in str((job.get("env") or {}).get("GH_TOKEN")):
        out.append("the mesh job has no GH_TOKEN for release assets and fixtures")
    if any("secrets." in str(v) for v in (job.get("env") or {}).values()):
        out.append("the mesh job carries a secret")
    for s in steps:
        if s is not h and "secrets." in json.dumps(s):
            out.append(f"a mesh step other than the suites' carries a secret: {s.get('name') or s.get('uses')}")
    henv = h.get("env") or {}
    named = {k: v for k, v in henv.items() if "secrets." in str(v)}
    for k in MODEL_KEYS:
        if str(named.get(k)).replace(" ", "") != f"${{{{secrets.{k}}}}}":
            out.append(f"the mesh step does not receive {k} as its own named secret")
    # the mailbox token of a dial across runners (crossdial.py), as its own named secret, is the one other allowed
    if "HARNESS_RENDEZVOUS_TOKEN" in named and str(named["HARNESS_RENDEZVOUS_TOKEN"]).replace(" ", "") != \
            "${{secrets.HARNESS_RENDEZVOUS_TOKEN}}":
        out.append("the mesh step does not receive HARNESS_RENDEZVOUS_TOKEN as its own named secret")
    extra = sorted(set(named) - set(MODEL_KEYS) - {"HARNESS_RENDEZVOUS_TOKEN"})
    if extra:
        out.append(f"the mesh step receives secrets other than the model keys: {extra}")
    if "steps.v.outputs.known_red" not in str((wf["jobs"]["verdict"].get("outputs") or {}).get("known_red")):
        out.append("the verdict job does not publish known_red")
    return out


def install_problems(wf: dict) -> list[str]:
    """Every job installs the engine through the one shared snippet, and the snippet is the only place that names
    the release: four copies of an install drift (one used the consumer's harness/, three did not). The snippet
    installs the release at HARNESS_VERSION and nothing from the consumer's checkout: no consumer carries the engine
    (CIRISClient did, under harness/), so a directory in a checkout cannot swap the engine a run uses."""
    out = []
    snippet = str((wf.get("env") or {}).get("HARNESS_INSTALL", ""))
    if "CIRISHarness@v${HARNESS_VERSION}" not in snippet:
        out.append("HARNESS_INSTALL does not install the release at HARNESS_VERSION")
    if re.search(r"pip install[^;]*\s\.{0,2}/", snippet) or "pyproject.toml" in snippet:
        out.append("HARNESS_INSTALL installs an engine from the consumer's checkout")
    for jname, job in (wf.get("jobs") or {}).items():
        runs = [str(s.get("run", "")) for s in job.get("steps") or []]
        if not any(r.strip() == 'eval "$HARNESS_INSTALL"' for r in runs):
            out.append(f"job {jname} does not install through HARNESS_INSTALL")
        if any("pip install" in r and "ciris-harness" in r for r in runs):
            out.append(f"job {jname} installs the engine its own way")
    return out


def test_every_job_installs_the_engine_one_way(wf):
    assert install_problems(wf) == []
    w = copy.deepcopy(wf)
    next(x for x in w["jobs"]["verdict"]["steps"] if x.get("name") == "Install the harness")["run"] = 'python3 -m pip install "ciris-harness @ git+https://x@v1"'
    got = install_problems(w)
    assert "job verdict does not install through HARNESS_INSTALL" in got and \
        "job verdict installs the engine its own way" in got
    w = copy.deepcopy(wf)
    w["env"]["HARNESS_INSTALL"] = 'python3 -m pip install "ciris-harness @ git+https://x@v${HARNESS_VERSION}"'
    assert install_problems(w) == ["HARNESS_INSTALL does not install the release at HARNESS_VERSION"]
    w["env"]["HARNESS_INSTALL"] = ("if [ -f harness/pyproject.toml ]; then python3 -m pip install --quiet ./harness; "
                                   "else " + wf["env"]["HARNESS_INSTALL"] + "; fi")
    assert install_problems(w) == ["HARNESS_INSTALL installs an engine from the consumer's checkout"]


def test_the_mesh_job_runs_the_provider_and_hands_teardown_its_work(wf):
    assert mesh_problems(wf) == []


def test_each_mesh_job_rule_is_shown_red_once(wf):
    def plant(fn, want):
        w = copy.deepcopy(wf)
        fn(w)
        got = mesh_problems(w)
        assert any(want in p for p in got), (want, got)

    def step(w, text):
        return next(s for s in w["jobs"]["mesh"]["steps"] if text in str(s.get("run", "")))
    plant(lambda w: step(w, "--kind mesh")["env"].update(HARNESS_WORK="/home/runner/harness"),
          "homes are not under the runner temp")
    plant(lambda w: step(w, "teardown")["env"].update(HARNESS_WORK="${{ runner.temp }}/other"),
          "teardown is pointed at another work directory")
    plant(lambda w: w["jobs"]["mesh"]["steps"].reverse(), "teardown runs before the mesh step")
    plant(lambda w: w["jobs"]["mesh"]["env"].pop("GH_TOKEN"), "no GH_TOKEN")
    plant(lambda w: w["jobs"]["mesh"]["env"].update(K="${{ secrets.OPENROUTER_API_KEY }}"), "carries a secret")
    plant(lambda w: step(w, "teardown")["env"].update(K="${{ secrets.ANTHROPIC_API_KEY }}"),
          "a mesh step other than the suites' carries a secret: Teardown")
    plant(lambda w: step(w, "--kind mesh")["env"].pop("DEEPINFRA_API_KEY"),
          "does not receive DEEPINFRA_API_KEY as its own named secret")
    plant(lambda w: step(w, "--kind mesh")["env"].update(ANTHROPIC_API_KEY="${{ secrets.OPENROUTER_API_KEY }}"),
          "does not receive ANTHROPIC_API_KEY as its own named secret")
    plant(lambda w: step(w, "--kind mesh")["env"].update(MEDIA_TOKEN="${{ secrets.MEDIA_TOKEN }}"),
          "receives secrets other than the model keys: ['MEDIA_TOKEN']")
    plant(lambda w: step(w, "--kind mesh")["env"].update(CHUNK="{}"), "not given its matrix chunk")
    plant(lambda w: w["jobs"]["verdict"]["outputs"].update(known_red="[]"), "does not publish known_red")
    plant(lambda w: w["jobs"]["mesh"]["steps"].pop(0), "does not run in the consumer's checkout")


def suite_problems(wf: dict) -> list[str]:
    """The `suite` job runs one lane per runner from resolve's `lanes`, through `--kind suite`, in the consumer's
    checkout, with the three model keys on that step alone; its records and its evidence are separate artifacts
    named by lane; the mesh job does not run its plan; the verdict hears the job and its plan."""
    out = []
    job = wf["jobs"]["suite"]
    steps = job.get("steps") or []
    if "needs.resolve.outputs.lanes" not in str((job.get("strategy") or {}).get("matrix", {}).get("lane")):
        out.append("the suite job's matrix is not resolve's lanes")
    if "needs.resolve.outputs.lanes != '[]'" not in str(job.get("if")):
        out.append("the suite job runs without a lane plan")
    if job.get("runs-on") != "ubuntu-latest":
        out.append("the suite job is not on ubuntu-latest")
    if "needs.resolve.outputs.mesh != '[]'" not in str(wf["jobs"]["mesh"].get("if")):
        out.append("the mesh job runs without its own plan (it would also run a lane plan)")
    hold = [s for s in steps if "ciris-harness mesh --kind suite" in str(s.get("run", ""))]
    if len(hold) != 1:
        return out + ["the suite job has no single `ciris-harness mesh --kind suite` step"]
    h = hold[0]
    if "matrix.lane" not in str((h.get("env") or {}).get("LANE")):
        out.append("the suite step is not given its lane")
    if not any("actions/checkout" in str(s.get("uses", "")) for s in steps[:steps.index(h)]):
        out.append("the suite step does not run in the consumer's checkout")
    named = {k: v for k, v in (h.get("env") or {}).items() if "secrets." in str(v)}
    for k in MODEL_KEYS:
        if str(named.get(k)).replace(" ", "") != f"${{{{secrets.{k}}}}}":
            out.append(f"the suite step does not receive {k} as its own named secret")
    if sorted(set(named) - set(MODEL_KEYS)):
        out.append(f"the suite step receives secrets other than the model keys: {sorted(set(named) - set(MODEL_KEYS))}")
    tear = [s for s in steps if "ciris-harness teardown" in str(s.get("run", "")) and "--gate" not in str(s["run"])]
    if len(tear) != 1 or steps.index(tear[0]) < steps.index(h):
        return out + ["the suite job has no single teardown after its lane step"]
    t = tear[0]
    tnamed = {k: v for k, v in (t.get("env") or {}).items() if "secrets." in str(v)}
    # teardown scrubs the evidence before the always() upload, so it has the lane's three keys, and no other secret
    for k in MODEL_KEYS:
        if str(tnamed.get(k)).replace(" ", "") != f"${{{{secrets.{k}}}}}":
            out.append(f"the suite job's teardown cannot scrub the evidence: it does not receive {k}")
    if sorted(set(tnamed) - set(MODEL_KEYS)):
        out.append(f"the suite job's teardown receives secrets other than the model keys: "
                   f"{sorted(set(tnamed) - set(MODEL_KEYS))}")
    ev_up = [s for s in steps if "harness-evidence-suite" in str((s.get("with") or {}).get("name"))]
    if ev_up and steps.index(ev_up[0]) < steps.index(t):
        out.append("the suite job uploads its evidence before teardown scrubs it")
    if any("secrets." in json.dumps(s) for s in steps if s is not h and s is not t) or \
            "secrets." in json.dumps(job.get("env")):
        out.append("a suite step other than the lane's and teardown carries a secret")
    ups = {str((s.get("with") or {}).get("name")): s for s in steps if "upload-artifact" in str(s.get("uses", ""))}
    rec = ups.get("harness-records-suite-${{ matrix.lane.lane }}")
    if rec is None or str(rec["with"].get("path")) != "records/":
        out.append("the suite job does not upload records/ as harness-records-suite-<lane>")
    ev = ups.get("harness-evidence-suite-${{ matrix.lane.lane }}")
    if ev is None:
        out.append("the suite job does not upload harness-evidence-suite-<lane>")
    else:
        if ev["with"].get("if-no-files-found") != "warn":
            out.append("the suite job's evidence upload does not warn when there is none")
        if "/suites/*/evidence/" not in str(ev["with"].get("path")) or "records" in str(ev["with"].get("path")):
            out.append("the suite job's evidence is not each suite's {work}/evidence/ (and only that and the logs)")
    vstep = next(s for s in wf["jobs"]["verdict"]["steps"] if "ciris-harness verdict" in str(s.get("run", "")))
    if '--job-result "suite=$' not in vstep["run"] or "needs.suite.result" not in str(vstep.get("env")):
        out.append("the verdict does not hear the suite job's result")
    if '--planned "suite=$' not in vstep["run"] or "needs.resolve.outputs.lanes" not in str(vstep.get("env")):
        out.append("the verdict is not given the lane plan")
    if "suite" not in (wf["jobs"]["verdict"].get("needs") or []):
        out.append("the verdict job does not need the suite job")
    if "steps.r.outputs.lanes" not in str((wf["jobs"]["resolve"].get("outputs") or {}).get("lanes")):
        out.append("resolve does not output its lanes")
    return out


def test_the_suite_job_runs_one_lane_per_runner(wf):
    assert suite_problems(wf) == []


def test_each_suite_job_rule_is_shown_red_once(wf):
    def plant(fn, want):
        w = copy.deepcopy(wf)
        fn(w)
        got = suite_problems(w)
        assert any(want in p for p in got), (want, got)

    def step(w, text):
        return next(s for s in w["jobs"]["suite"]["steps"] if text in str(s.get("run", "")))

    def upload(w, name):
        return next(s for s in w["jobs"]["suite"]["steps"] if name in str((s.get("with") or {}).get("name")))
    plant(lambda w: w["jobs"]["suite"]["strategy"]["matrix"].update(lane="[1]"), "matrix is not resolve's lanes")
    plant(lambda w: w["jobs"]["suite"].update({"if": "always()"}), "runs without a lane plan")
    plant(lambda w: w["jobs"]["mesh"].update({"if": "always()"}), "the mesh job runs without its own plan")
    plant(lambda w: step(w, "--kind suite")["env"].update(LANE="{}"), "not given its lane")
    plant(lambda w: step(w, "--kind suite")["env"].pop("OPENROUTER_API_KEY"),
          "does not receive OPENROUTER_API_KEY as its own named secret")
    plant(lambda w: step(w, "--kind suite")["env"].update(MEDIA_TOKEN="${{ secrets.MEDIA_TOKEN }}"),
          "receives secrets other than the model keys")
    plant(lambda w: step(w, "teardown")["env"].update(K="${{ secrets.MEDIA_TOKEN }}"),
          "the suite job's teardown receives secrets other than the model keys: ['K']")
    plant(lambda w: step(w, "teardown")["env"].pop("DEEPINFRA_API_KEY"),
          "the suite job's teardown cannot scrub the evidence: it does not receive DEEPINFRA_API_KEY")
    plant(lambda w: w["jobs"]["suite"]["steps"][2].update(env={"K": "${{ secrets.MEDIA_TOKEN }}"}),
          "a suite step other than the lane's and teardown carries a secret")

    def evidence_first(w):
        st = w["jobs"]["suite"]["steps"]
        ev = next(s for s in st if "harness-evidence-suite" in str((s.get("with") or {}).get("name")))
        st.remove(ev)
        st.insert(next(i for i, s in enumerate(st) if "teardown" in str(s.get("run", ""))), ev)
    plant(evidence_first, "uploads its evidence before teardown scrubs it")
    plant(lambda w: upload(w, "harness-records-suite")["with"].update(name="harness-records-mesh-x"),
          "does not upload records/ as harness-records-suite-<lane>")
    plant(lambda w: upload(w, "harness-evidence-suite")["with"].update({"if-no-files-found": "ignore"}),
          "evidence upload does not warn")
    plant(lambda w: upload(w, "harness-evidence-suite")["with"].update(path="records/"),
          "the suite job's evidence is not each suite's")
    plant(lambda w: w["jobs"]["verdict"]["needs"].remove("suite"), "the verdict job does not need the suite job")
    plant(lambda w: w["jobs"]["resolve"]["outputs"].pop("lanes"), "resolve does not output its lanes")
    plant(lambda w: w["jobs"]["suite"]["steps"].pop(0), "does not run in the consumer's checkout")


def test_the_server_and_agent_examples_are_suite_and_roll_callers_whose_specs_the_engine_reads():
    server = load(EXAMPLES / "server" / "harness-caller.yml")["jobs"]
    assert {j["with"]["mode"] for j in server.values()} == {"suite"}
    for p in (EXAMPLES / "server" / "native.yaml", EXAMPLES / "server" / "longjump.yaml",
              EXAMPLES / "agent" / "longjump.yaml"):
        spec = run_spec.load(p)
        assert spec.get("suites") or spec.get("roll"), p
    native_case = run_spec.load(EXAMPLES / "server" / "seat-peer-memory.yaml")
    assert native_case["scenario"]["name"] == "seat_peer_memory"
    assert native_case["known_red"][0]["versions"] == ["0.6.7"]
    via_suite = run_spec.load(EXAMPLES / "server" / "seat-peer-memory-suite.yaml")
    assert "ciris_harness server seat_peer_memory" in via_suite["suites"]["seat_peer_memory"]["cmd"]
    for p in (EXAMPLES / "server" / "longjump-caller.yml", EXAMPLES / "agent" / "harness-caller.yml"):
        (job,) = load(p)["jobs"].values()
        # contents read only: the reusable workflow's token is contents read whatever a caller grants
        assert job["with"]["mode"] == "roll" and job["permissions"] == {"contents": "read"}


def test_a_run_that_holds_no_mesh_does_not_queue_behind_the_repository_s_mesh(wf):
    """Issue #13 decision 6: the modes outside MESH_MODES take a group of their own run; every mesh mode (and an
    empty or unknown mode) keeps the one queued group per repository."""
    group = str(wf["concurrency"]["group"])
    m = re.search(r"contains\(fromJSON\('(\[[^']*\])'\), inputs\.mode\)", group)
    assert m, group
    assert set(json.loads(m.group(1))) == set(r.MODES) - set(r.MESH_MODES) == {"gate", "plan"}
    assert "format('harness-mesh-{0}', github.repository)" in group and group.rstrip("} ").endswith(
        "format('harness-mesh-{0}', github.repository)")
    own, _, mesh = group.rpartition("||")
    assert "github.run_id" in own and "github.run_attempt" in own and "github.run_id" not in mesh


NO_NODE_CLAUSE = ("(inputs.mode == 'suite' && inputs.server == 'none' && inputs.topology == '' "
                  "&& inputs.reach != 'canonical')")


def test_a_suite_run_that_starts_no_node_takes_a_group_of_its_own_run_from_the_inputs_alone(wf):
    """H13: mode suite, server none and no topology, as INPUTS, take the per-run group (GitHub keeps one pending run
    per group and cancels the queued ones, CIRISHarness#23), unless reach is canonical (case c: the network suite
    holds the repository's mesh group, one at a time); resolve.own_group_inputs is the same condition."""
    group = str(wf["concurrency"]["group"])
    cond, _, rest = group.partition("&& format('harness-nomesh-")
    assert NO_NODE_CLAUSE in cond and "github.run_id" in rest.split("||")[0]
    i = lambda **k: r.inputs_from(json.dumps(k))                           # noqa: E731
    assert r.own_group_inputs(i(mode="suite", server="none", topology=""))
    for k in ({"mode": "run", "server": "none"}, {"mode": "suite", "server": "pin"},
              {"mode": "suite", "server": "none", "topology": "pair"},
              {"mode": "suite", "server": "none", "reach": "canonical"}):       # case (c) holds the mesh group
        assert not r.own_group_inputs(i(**k)), k
    # the spec cannot reach the group: no `spec`, no step output, only inputs
    assert "spec" not in cond and "steps." not in cond and "needs." not in cond


def test_the_ratchet_example_is_a_network_no_node_suite_over_five_lanes(tmp_path):
    """examples/ratchet: the caller passes mode suite, server none, an empty topology and reach canonical as inputs
    (case c: its agents' nodes dial the canonical, so it holds the repository's mesh group); its spec, resolved in a
    checkout laid out as its manifest says, declares nodes_at_once, holds no mesh and deals its cases over five
    lanes."""
    from ciris_harness import components as c
    (job,) = load(EXAMPLES / "ratchet" / "harness-caller.yml")["jobs"].values()
    w = job["with"]
    assert (w["mode"], w["server"], w["topology"], w["agent"], w["client"], w["reach"]) == (
        "suite", "none", "", "v3.0.3", "none", "canonical")
    assert set(job["secrets"]) == {"OPENROUTER_API_KEY"}
    (tmp_path / "harness" / "runs").mkdir(parents=True)
    (tmp_path / "ciris-harness.json").write_bytes((EXAMPLES / "ratchet" / "ciris-harness.json").read_bytes())
    (tmp_path / "harness" / "runs" / "m4-battery.yaml").write_bytes((EXAMPLES / "ratchet" / "m4-battery.yaml")
                                                                    .read_bytes())
    (tmp_path / "harness" / "m4-cases.json").write_text(
        json.dumps([{"name": f"ep-{i:03d}", "weight": 1 + i % 5} for i in range(158)]), encoding="utf-8")
    inputs = {k: v for k, v in w.items() if "${{" not in str(v)} | {"model": "openrouter:qwen/x", "lanes": "5"}
    reads = c.Reads(tags=lambda repo: [], is_release=lambda repo, t: False, latest=lambda repo: "v3.0.3",
                    commit=lambda repo, ref: "f" * 40, pypi=lambda n, v: {"info": {"version": v, "requires_dist": ["ciris-server==0.6.2"]}},
                    fetch=lambda u: b"")
    out = r.resolve(r.inputs_from(json.dumps(inputs)), tmp_path, env={}, reads=reads, pins={})
    assert r.no_node_inputs(r.inputs_from(json.dumps(inputs)))
    assert not r.own_group_inputs(r.inputs_from(json.dumps(inputs)))         # the mesh group, one at a time
    assert (out["network"], out["group"], out["nodes_at_once"]) == (True, "mesh", 20)
    assert r.summary(out).splitlines()[2] == ("- this run puts up to 20 nodes on the canonical for up to 150 minutes "
                                             "from 5 runners")
    assert out["mesh"] == [] and len(out["lanes"]) == 5 and out["minutes"] == 150 and out["unimplemented"] == []
    assert {k: x["status"] for k, x in out["components"].items()} == {
        "server": c.UNUSED, "client": c.UNUSED, "edge": c.UNUSED, "agent": c.RESOLVED}
    assert sum(len(e["slices"]["m4"]["names"]) for e in out["lanes"]) == 158


# ── the caller's token, wherever a command can read the GitHub API ───────────

#: The card runner's own commands (`run`, `plan`, `dial run`, ...), which are none of the tools: first_run.py.
CARD_RUNNER = "(the card runner)"
#: The tools whose command resolves the consumer's configuration with its card bundle. With `client: preview-<tag>`
#: the bundle is found through the GitHub API (cards_bundle.preview_asset), and that read needs the caller's token:
#: without one it is counted against the runner's address and refused once that is used up. Read off the source
#: (takes_the_cards); a test holds this to it.
TAKES_THE_CARDS = {"resolve", "mesh", "platform", "joint", "scene", "call-matrix", CARD_RUNNER}


def config_calls(module: str) -> list[int]:
    """The lines of an engine module that resolve the consumer's configuration with its card bundle: a call of
    `harness_config.current()`, or of `HarnessConfig.resolve(...)` that does not say `bundle=False`."""
    tree = ast.parse((SRC / (module.replace(".", "/") + ".py")).read_text(encoding="utf-8"))
    names = {a.asname or a.name for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)
             and node.module == "ciris_harness" for a in node.names if a.name == "harness_config"}
    out = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
            continue
        f = node.func
        if f.attr == "current" and isinstance(f.value, ast.Name) and f.value.id in names:
            out.append(node.lineno)
        elif f.attr == "resolve" and isinstance(f.value, ast.Attribute) and f.value.attr == "HarnessConfig" \
                and not any(k.arg == "bundle" and isinstance(k.value, ast.Constant) and k.value.value is False
                            for k in node.keywords):
            out.append(node.lineno)
    return sorted(out)


def takes_the_cards() -> set:
    return {tool for tool, module in {**cli.TOOLS, CARD_RUNNER: "first_run"}.items() if config_calls(module)}


def tools_run(run: str) -> list[str]:
    """The harness tools a step's `run:` starts, in order (`ciris-harness <tool>`, `python3 -m ciris_harness
    <tool>`); a first word that is no tool is a command of the card runner."""
    words = re.findall(r"(?:ciris-harness|-m ciris_harness)\s+([A-Za-z][\w-]*)", run)
    return [w if w in cli.TOOLS else CARD_RUNNER for w in words]


def token_problems(wf: dict) -> list[str]:
    """Every step that starts a tool which takes the cards sees the caller's token: `GH_TOKEN` (or `GITHUB_TOKEN`)
    from `github.token`, in the workflow's `env`, its job's, or its own."""
    def token(env) -> bool:
        return any("github.token" in str((env or {}).get(k)) for k in ("GH_TOKEN", "GITHUB_TOKEN"))
    out, seen = [], set()
    for jname, job in (wf.get("jobs") or {}).items():
        for step in job.get("steps") or []:
            for tool in tools_run(str(step.get("run", ""))):
                seen.add(tool)
                if tool in TAKES_THE_CARDS and not (token(wf.get("env")) or token(job.get("env"))
                                                    or token(step.get("env"))):
                    out.append(f"job {jname}: `{step.get('name') or step['run'][:40]}` runs `ciris-harness {tool}`, "
                               "which can fetch a client's cards, with no GH_TOKEN")
    if not seen:
        out.append("no step of the workflow runs a harness tool")
    return out


def test_the_tools_that_take_the_cards_are_the_ones_the_source_says():
    """The table is read off the source, tool by tool: a tool whose module starts to resolve the configuration fails
    here until the table has it, and then the workflow's rule asks for its token. (It sees a call in the tool's own
    module; a tool that reached the configuration only through another module's function would not be seen.)"""
    assert takes_the_cards() == TAKES_THE_CARDS
    # the gate is `mesh --kind gate`, and the joint check reads the manifest for `runs`: both take the cards
    assert config_calls("mesh") and config_calls("joint")
    # the other tools the verdict job runs do not
    assert not any(config_calls(cli.TOOLS[t]) for t in ("verdict", "ab", "rendezvous", "teardown", "install", "build"))
    # `resolve` reads `runs` before the run's client is known, with `bundle=False`: that call is not one
    text = (SRC / "resolve.py").read_text(encoding="utf-8")
    assert text.count("HarnessConfig.resolve(") == 2 and len(config_calls("resolve")) == 1


def test_every_step_that_can_fetch_a_client_s_cards_has_the_caller_s_token(wf):
    """CIRISAgent runs 51058427649 and 51113576957 (`client: preview-<tag>`): the gate job had no `GH_TOKEN`, so its
    read of the preview release was sent without one, GitHub answered "HTTP Error 403: rate limit exceeded", and the
    run read red on a gate that never looked at the cards. resolve, mesh, suite and platform had the token."""
    assert token_problems(wf) == []
    # what the workflow's steps run, as this test reads them: a parser that found nothing would pass anything
    ran = {t for job in wf["jobs"].values() for s in job["steps"] for t in tools_run(str(s.get("run", "")))}
    assert ran == {"resolve", "rendezvous", "mesh", "build", "teardown", "install", "platform", "joint", "ab",
                   "verdict"}
    assert tools_run('REQ="$(python3 -m ciris_harness ab pillow-requirements)"\nciris-harness run new_id') == [
        "ab", CARD_RUNNER]


def test_each_token_rule_is_shown_red_once(wf):
    def plant(fn, *want) -> list:
        w = copy.deepcopy(wf)
        fn(w)
        got = token_problems(w)
        for x in want:
            assert any(x in p for p in got), (x, got)
        return got

    def step(w, job, text):
        return next(s for s in w["jobs"][job]["steps"] if text in str(s.get("run", "")))

    def as_0_14_3(w):                       # the gate job and the joint step with no token
        w["jobs"]["gate"]["env"].pop("GH_TOKEN")
        step(w, "verdict", "ciris-harness joint")["env"].pop("GH_TOKEN")
    assert plant(as_0_14_3) == [
        "job gate: `The consumer's card gate` runs `ciris-harness mesh`, which can fetch a client's cards, with no "
        "GH_TOKEN",
        "job verdict: `Joint checks over every place's evidence` runs `ciris-harness joint`, which can fetch a "
        "client's cards, with no GH_TOKEN"]
    plant(lambda w: w["jobs"]["mesh"]["env"].pop("GH_TOKEN"), "job mesh: `Hold the mesh")
    plant(lambda w: w["jobs"]["suite"]["env"].pop("GH_TOKEN"), "job suite: `Run this lane's suites")
    assert len(plant(lambda w: w["jobs"]["resolve"]["env"].pop("GH_TOKEN"), "job resolve: ")) == 2
    # declare, build, run and teardown of the leg
    assert len(plant(lambda w: w["jobs"]["platform"]["env"].pop("GH_TOKEN"), "job platform: ")) == 4
    # a token that is not the caller's own is not it
    plant(lambda w: w["jobs"]["gate"]["env"].update(GH_TOKEN="${{ secrets.SOMETHING }}"), "job gate: ")
    # on the step itself is enough, as the joint check has it
    w = copy.deepcopy(wf)
    step(w, "gate", "--kind gate").setdefault("env", {})["GH_TOKEN"] = w["jobs"]["gate"]["env"].pop("GH_TOKEN")
    assert token_problems(w) == []
    w = copy.deepcopy(wf)
    for job in w["jobs"].values():
        for s in job["steps"]:
            s.pop("run", None)
    assert token_problems(w) == ["no step of the workflow runs a harness tool"]
