"""The consumer's own build (build.py): the manifest member `build` (each refusal named and shown red), resolve's
`build` matrix (declared, not declared, `build:<sha>`), the build itself (a stub build that writes a stub
executable), the install of what it uploaded, the verdict of a build job that left no record, and the workflow's
`build` job checked statically, each rule planted red once."""

from __future__ import annotations

import copy
import hashlib
import json
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from ciris_harness import build as b
from ciris_harness import components as c
from ciris_harness import harness_config as hc
from ciris_harness import install as inst
from ciris_harness import resolve as r
from ciris_harness import verdict as v

ROOT = Path(__file__).resolve().parents[1]
WF = ROOT / ".github" / "workflows" / "harness.yml"
CMD = "cargo build --profile harness --bin ciris-server"
OUT = "target/harness/ciris-server"
SHA = "1" * 40


def _manifest(tmp: Path, build, version: int = 2) -> Path:
    p = tmp / hc.MANIFEST_NAME
    p.write_text(json.dumps({"harness": version, "host": "CIRISServer", "build": build}), encoding="utf-8")
    return p


def _action(tmp: Path) -> None:
    d = tmp / ".github" / "actions" / "harness-build-setup"
    d.mkdir(parents=True, exist_ok=True)
    (d / "action.yml").write_text("runs: {using: composite, steps: []}\n", encoding="utf-8")


# ── the manifest ─────────────────────────────────────────────────────────────

def test_a_build_with_every_key_loads_as_written(tmp_path):
    _action(tmp_path)
    full = {"cmd": CMD, "output": OUT, "runs_on": "ubuntu-24.04", "setup_action": hc.SETUP_ACTION,
            "timeout_minutes": 75}
    cfg = hc.HarnessConfig.resolve(manifest=_manifest(tmp_path, {"server": full}), env={})
    assert cfg.build == {"server": full} and cfg.origin["build"] == "manifest"
    assert cfg.as_dict()["build"] == {"server": full}


def test_a_build_of_cmd_and_output_gets_the_defaults(tmp_path):
    cfg = hc.HarnessConfig.resolve(manifest=_manifest(tmp_path, {"server": {"cmd": CMD, "output": OUT}}), env={})
    assert cfg.build["server"] == {"cmd": CMD, "output": OUT, "runs_on": "ubuntu-latest", "setup_action": "",
                                   "timeout_minutes": hc.BUILD_DEFAULT_MINUTES}


def test_the_environment_fills_the_build_as_json(tmp_path):
    (tmp_path / hc.MANIFEST_NAME).write_text(json.dumps({"harness": 2, "host": "h"}), encoding="utf-8")
    cfg = hc.HarnessConfig.resolve(cwd=tmp_path, env={"CIRIS_HARNESS_BUILD": json.dumps({"agent": {
        "cmd": "make agent", "output": "dist/ciris-agent"}})})
    assert cfg.build["agent"]["cmd"] == "make agent" and cfg.origin["build"] == "environment"
    with pytest.raises(hc.HarnessError, match=r"member `build` \(\$CIRIS_HARNESS_BUILD\) is not JSON"):
        hc.HarnessConfig.resolve(cwd=tmp_path, env={"CIRIS_HARNESS_BUILD": "{nope"})


GOOD = {"cmd": CMD, "output": OUT}


@pytest.mark.parametrize("build, want", [
    ({}, r"maps a component \(server, agent\) to its build"),
    (["server"], r"maps a component"),
    ({"client": GOOD}, r"names 'client'; a consumer builds server or agent"),
    ({"server": "cargo build"}, r"`build.server` .* is an object"),
    ({"server": {**GOOD, "env": {"X": "1"}}}, r"`build.server` .*unknown key\(s\) \['env'\]"),
    ({"server": {"output": OUT}}, r"`build.server` .*`cmd` is required"),
    ({"server": {"cmd": CMD}}, r"`build.server` .*`output` is required"),
    ({"server": {**GOOD, "cmd": "   "}}, r"`cmd` is required, a non-empty string"),
    ({"server": {**GOOD, "cmd": "cargo build && strip x"}}, r"run without a shell; it contains \['&'\]"),
    ({"server": {**GOOD, "cmd": "cargo build | tee log"}}, r"it contains \['\|'\]"),
    ({"server": {**GOOD, "cmd": "echo $(id)"}}, r"it contains \['\$\('\]"),
    ({"server": {**GOOD, "cmd": "cargo 'build"}}, r"`cmd` does not split into words"),
    ({"server": {**GOOD, "output": "/usr/bin/ciris-server"}}, r"`output` is a path relative to the consumer's root"),
    ({"server": {**GOOD, "output": "../elsewhere/ciris-server"}}, r"`output` is a path relative"),
    ({"server": {**GOOD, "runs_on": "ubuntu latest"}}, r"`runs_on` is one runner label"),
    ({"server": {**GOOD, "runs_on": ["self-hosted"]}}, r"`runs_on` is one runner label"),
    ({"server": {**GOOD, "setup_action": "./ci/setup"}},
     r"`setup_action` is './.github/actions/harness-build-setup' \(a workflow's `uses:` takes no expression"),
    ({"server": {**GOOD, "setup_action": hc.SETUP_ACTION}}, r"has no action.yml"),
    ({"server": {**GOOD, "timeout_minutes": 0}}, r"`timeout_minutes` is a whole number from 1 to 90"),
    ({"server": {**GOOD, "timeout_minutes": 91}}, r"`timeout_minutes` is a whole number from 1 to 90"),
    ({"server": {**GOOD, "timeout_minutes": True}}, r"`timeout_minutes` is a whole number"),
    ({"server": {**GOOD, "timeout_minutes": "60"}}, r"`timeout_minutes` is a whole number"),
])
def test_every_refusal_is_named(tmp_path, build, want):
    with pytest.raises(hc.HarnessError, match=want):
        hc.HarnessConfig.resolve(manifest=_manifest(tmp_path, build), env={})


def test_build_in_a_version_1_manifest_says_to_bump_it(tmp_path):
    p = tmp_path / hc.MANIFEST_NAME
    p.write_text(json.dumps({"harness": 1, "host": "h", "build": {"server": GOOD}}), encoding="utf-8")
    with pytest.raises(hc.HarnessError, match=r"\['build'\] are manifest version 2 members"):
        hc.load_manifest(p)


def test_the_server_example_declares_its_build_with_the_template_setup_action(tmp_path):
    doc = hc.load_manifest(ROOT / "examples" / "server" / "ciris-harness.json")
    assert doc["build"]["server"] == {"cmd": CMD, "output": OUT, "setup_action": hc.SETUP_ACTION}
    src = ROOT / "examples" / "server" / "harness-build-setup" / "action.yml"
    tpl = yaml.safe_load(src.read_text(encoding="utf-8"))
    assert tpl["runs"]["using"] == "composite" and "component" in tpl["inputs"]
    # the example validates as the server will hold it: the template copied to the fixed path
    with pytest.raises(hc.HarnessError, match="has no action.yml"):
        hc.builds_of(doc["build"], tmp_path, "example")
    dst = tmp_path / ".github" / "actions" / "harness-build-setup"
    dst.mkdir(parents=True)
    (dst / "action.yml").write_text(src.read_text(encoding="utf-8"), encoding="utf-8")
    assert hc.builds_of(doc["build"], tmp_path, "example")["server"]["setup_action"] == hc.SETUP_ACTION


# ── resolve ──────────────────────────────────────────────────────────────────

READS = c.Reads(tags=lambda repo: [("v0.6.7", "bbbb0067")], is_release=lambda repo, t: t == "v0.6.7",
                latest=lambda repo: "v0.6.7", commit=lambda repo, ref: {"main": "f" * 40, "abc1234": "a" * 40}[ref],
                pypi=lambda n, v: None, fetch=lambda u: b"")


@pytest.fixture()
def consumer(tmp_path):
    (tmp_path / "runs").mkdir()
    _action(tmp_path)
    (tmp_path / "runs" / "native.yaml").write_text(
        "harness_run: 1\nrun: native\nsuites: {native: {cmd: x, report: r.json, format: native}}\n", encoding="utf-8")
    return tmp_path


def _go(root: Path, build, **inputs):
    doc = {"harness": 2, "host": "CIRISServer", "runs": "runs"}
    if build is not None:
        doc["build"] = build
    (root / hc.MANIFEST_NAME).write_text(json.dumps(doc), encoding="utf-8")
    return r.resolve(r.inputs_from(json.dumps({"spec": "native", "mode": "suite", **inputs})), root,
                     env={"GITHUB_SHA": SHA, "GITHUB_REPOSITORY": "CIRISAI/CIRISServer"}, reads=READS,
                     pins={"server": ("v0.6.7", "bbbb0067")})


def test_server_build_is_the_consumers_commit_and_one_build_entry(consumer):
    out = _go(consumer, {"server": {"cmd": CMD, "output": OUT, "setup_action": hc.SETUP_ACTION}}, server="build")
    s = out["components"]["server"]
    assert (s["form"], s["status"], s["commit"]) == ("build", c.RESOLVED, SHA)
    assert (s["detail"]["ref"], s["detail"]["cmd"], s["detail"]["output"]) == (SHA, CMD, OUT)
    assert out["build"] == [{"component": "server", "ref": SHA, "cmd": CMD, "output": OUT, "runs_on": "ubuntu-latest",
                             "setup_action": hc.SETUP_ACTION, "timeout_minutes": 60}]
    assert out["unimplemented"] == [] and "- build server at `111111111111`" in r.summary(out)


def test_build_of_a_sha_builds_the_consumer_at_that_commit(consumer):
    out = _go(consumer, {"server": {"cmd": CMD, "output": OUT}}, server="build:abc1234")
    assert [(x["component"], x["ref"]) for x in out["build"]] == [("server", "a" * 40)]


def test_a_build_the_manifest_does_not_declare_is_unimplemented_and_builds_nothing(consumer):
    for spec in ("build", "build:abc1234"):
        out = _go(consumer, None, server=spec)
        assert out["build"] == [] and out["components"]["server"]["status"] == c.UNIMPLEMENTED
        assert any("declares no `build.server`" in u for u in out["unimplemented"]), spec


def test_a_release_run_and_a_plan_build_nothing(consumer):
    declared = {"server": {"cmd": CMD, "output": OUT}}
    assert _go(consumer, declared, server="v0.6.7")["build"] == []
    assert _go(consumer, declared, server="build", mode="plan", spec="")["build"] == []


def test_the_build_matrix_is_an_output(consumer, tmp_path):
    out = _go(consumer, {"server": {"cmd": CMD, "output": OUT}}, server="build")
    gho = tmp_path / "gho"
    r.write_outputs(gho, out)
    got = dict(line.split("=", 1) for line in gho.read_text(encoding="utf-8").splitlines())
    assert json.loads(got["build"])[0]["ref"] == SHA


# ── the build ────────────────────────────────────────────────────────────────

MAKE = """import os, sys
os.makedirs("target/harness", exist_ok=True)
p = "target/harness/ciris-server"
open(p, "w").write("#!/bin/sh\\necho 'ciris-server 0.6.9'\\n")
if "--no-exec" not in sys.argv:
    os.chmod(p, 0o755)
"""


@pytest.fixture()
def repo(tmp_path):
    root = tmp_path / "consumer"
    root.mkdir()
    (root / "make.py").write_text(MAKE, encoding="utf-8")
    return root


def entry(**kw) -> dict:
    return {"component": "server", "ref": SHA, "cmd": f"{sys.executable} make.py", "output": OUT,
            "runs_on": "ubuntu-latest", "setup_action": "", "timeout_minutes": 5, **kw}


def test_a_build_runs_checks_hashes_and_stages_its_output(repo, tmp_path):
    doc = b.run_build(entry(), repo, tmp_path / "stage")
    assert doc["verdict"] == "pass" and doc["command"] == "build", doc["failure"]
    got = doc["build"]
    data = (repo / OUT).read_bytes()
    assert got["sha256"] == hashlib.sha256(data).hexdigest() and got["version"] == "0.6.9"
    assert (got["ref"], got["cmd"], got["output"]) == (SHA, f"{sys.executable} make.py", OUT)
    assert isinstance(got["duration_s"], float) and got["attempts"] == [{"n": 1, "rc": 0, "matched": ""}]
    staged = json.loads((tmp_path / "stage" / b.STATE).read_text(encoding="utf-8"))
    assert staged == got and (tmp_path / "stage" / "ciris-server").read_bytes() == data


@pytest.mark.parametrize("cmd, want", [
    ("{py} -c pass", "the build passed and `target/harness/ciris-server` is not a file it produced"),
    ("{py} make.py --no-exec", "`target/harness/ciris-server` is not executable"),
    ("{py} -c \"import sys; print('error[E0425]: cannot find value'); sys.exit(101)\"", "the build failed (exit 101)"),
    ("no-such-tool-anywhere --flag", "the build failed (exit 127)"),
])
def test_a_build_that_did_not_produce_a_runnable_output_fails_by_name(repo, tmp_path, cmd, want):
    doc = b.run_build(entry(cmd=cmd.format(py=sys.executable)), repo, tmp_path / "stage")
    assert doc["verdict"] == "fail" and want in doc["failure"], doc["failure"]
    assert not (tmp_path / "stage" / b.STATE).exists()


def test_a_compile_error_is_never_retried_and_a_fetch_failure_is(repo, tmp_path):
    doc = b.run_build(entry(cmd=f"{sys.executable} -c \"print('error: aborting'); raise SystemExit(1)\""), repo,
                      tmp_path / "a", sleep=lambda s: None)
    assert len(doc["build"]["attempts"]) == 1
    answers = iter([(1, "error: failed to get `ciris-edge`\nCould not resolve host: github.com\n"), (0, "")])
    calls = []

    def runner(cmd, cwd, out):
        calls.append(cmd)
        rc, text = next(answers)
        if rc == 0:
            subprocess.run([sys.executable, "make.py"], cwd=cwd, check=True)
        return rc, text
    doc = b.run_build(entry(), repo, tmp_path / "b", runner=runner, sleep=lambda s: None)
    assert doc["verdict"] == "pass" and [a["rc"] for a in doc["build"]["attempts"]] == [1, 0] and len(calls) == 2


def test_a_hung_build_is_ended_at_its_limit(tmp_path, capsys):
    rc, text = b.timed(0.5)([sys.executable, "-c", "import time; time.sleep(30)"], str(tmp_path), sys.stdout)
    assert rc == b.TIMED_OUT and "ran past its" in text and "limit and was ended" in text


def test_a_checkout_at_another_commit_is_not_built(repo, tmp_path):
    g = ["git", "-c", "user.email=t@t", "-c", "user.name=t"]
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run([*g, "add", "."], cwd=repo, check=True)
    subprocess.run([*g, "commit", "-qm", "x"], cwd=repo, check=True)
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True).stdout.strip()
    doc = b.run_build(entry(), repo, tmp_path / "s")
    assert doc["verdict"] == "fail" and "and the build was resolved at 111111111111" in doc["failure"]
    assert b.run_build(entry(ref=head), repo, tmp_path / "t")["verdict"] == "pass"


@pytest.mark.parametrize("raw, want", [
    ("", r"\$HARNESS_BUILD is not JSON"),
    ("[]", r"is a JSON object"),
    (json.dumps({**entry(), "cmd": ""}), r"has no `cmd`"),
    (json.dumps({**entry(), "ref": "main"}), r"ref 'main' is not a full commit"),
    (json.dumps({**entry(), "cmd": "make && make install"}), r"run without a shell"),
    (json.dumps({**entry(), "component": "client"}), r"a consumer builds server or agent"),
])
def test_every_bad_entry_is_named(raw, want):
    with pytest.raises(b.BuildError, match=want):
        b.entry_from(raw)


def test_the_command_writes_its_record_and_fails_a_failed_build(repo, tmp_path, monkeypatch):
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    recs = tmp_path / "recs"
    assert b.main(["--entry", json.dumps(entry()), "--root", str(repo), "--records", str(recs),
                   "--out", str(tmp_path / "o")]) == 0
    doc = json.loads((recs / "build-server.json").read_text(encoding="utf-8"))
    assert doc["verdict"] == "pass" and doc["build"]["version"] == "0.6.9"
    (repo / OUT).unlink()                                   # the next build produces nothing
    assert b.main(["--entry", json.dumps(entry(cmd=f"{sys.executable} -c pass")), "--root", str(repo),
                   "--records", str(recs), "--out", str(tmp_path / "p")]) == 1
    assert json.loads((recs / "build-server.json").read_text(encoding="utf-8"))["verdict"] == "fail"
    assert b.main(["--entry", "{}", "--records", str(recs)]) == 1
    assert json.loads((recs / "build-unknown.json").read_text(encoding="utf-8"))["verdict"] == "error"


# ── the install of what the build job uploaded ───────────────────────────────

@pytest.fixture()
def downloaded(repo, tmp_path):
    """The artifact as the mesh job has it: under <work>/builds/harness-build-server/, execute bit dropped."""
    work = tmp_path / "work"
    stage = work / "builds" / (b.ARTIFACT_PREFIX + "server")
    assert b.run_build(entry(), repo, stage)["verdict"] == "pass"
    f = stage / "ciris-server"
    f.chmod(f.stat().st_mode & ~(stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH))
    return work


def built(**kw) -> dict:
    return c.Component(**{"name": "server", "spec": "build", "form": "build", "version": SHA[:12], "commit": SHA,
                          "source": "build", "detail": {"ref": SHA, "cmd": "x", "output": OUT}, **kw}).as_dict()


def test_the_built_binary_is_installed_as_form_build(downloaded):
    got = inst.install_one(built(), downloaded)
    assert got.status == inst.INSTALLED and got.usable and got.version == "0.6.9", got.note
    assert got.bin.endswith("harness-build-server/ciris-server") and os.access(got.bin, os.X_OK)
    assert (got.detail["form"], got.detail["ref"], got.detail["says"]) == ("build", SHA, "0.6.9")


def test_an_install_that_cannot_trust_the_build_fails_by_name(downloaded, tmp_path):
    assert "no build of server under" in inst.install_one(built(), tmp_path / "empty").note
    other = inst.install_one(built(commit="2" * 40, detail={"ref": "2" * 40}), downloaded)
    assert other.status == inst.FAILED and "and the run resolved 222222222222" in other.note
    stage = downloaded / "builds" / "harness-build-server"
    state = json.loads((stage / b.STATE).read_text(encoding="utf-8"))
    (stage / b.STATE).write_text(json.dumps({**state, "version": "0.6.8"}), encoding="utf-8")
    says = inst.install_one(built(), downloaded)
    assert says.status == inst.FAILED and "says 0.6.9 to --version here" in says.note and "and said 0.6.8 on the build's runner" in says.note
    (stage / b.STATE).write_text(json.dumps(state), encoding="utf-8")
    (stage / "ciris-server").write_text("#!/bin/sh\necho tampered\n", encoding="utf-8")
    sha = inst.install_one(built(), downloaded)
    assert sha.status == inst.FAILED and "the build recorded" in sha.note


def test_two_builds_of_one_component_are_refused(downloaded):
    import shutil
    shutil.copytree(downloaded / "builds" / "harness-build-server", downloaded / "builds" / "again")
    got = inst.install_one(built(), downloaded)
    assert got.status == inst.FAILED and "2 builds of server" in got.note


def test_harness_builds_names_another_download_directory(downloaded, tmp_path):
    moved = tmp_path / "elsewhere"
    (downloaded / "builds").rename(moved)
    assert inst.install_built(built(), downloaded, env={}).status == inst.FAILED
    assert inst.install_built(built(), downloaded, env={inst.BUILDS_ENV: str(moved)}).status == inst.INSTALLED


def test_the_platform_jobs_install_takes_only_the_build_and_exports_it(downloaded, tmp_path, monkeypatch):
    rel = c.Component("agent", "v2.21.0-stable", "tag", version="v2.21.0-stable").as_dict()
    monkeypatch.setenv(c.ENV, json.dumps({"server": built(), "agent": rel}))
    genv = tmp_path / "genv"
    assert inst.main(["--work", str(downloaded), "--built-only", "--github-env", str(genv)]) == 0
    lines = genv.read_text(encoding="utf-8").splitlines()
    assert lines[0].startswith("HARNESS_SERVER_BIN=") and lines[0].endswith("/ciris-server")
    assert lines[1] == f"HARNESS_SERVER_BUILT={SHA}"
    state = json.loads((downloaded / inst.STATE).read_text(encoding="utf-8"))
    assert set(state) == {"server"} and state["server"]["status"] == inst.INSTALLED


# ── the verdict of a build job that left no record ───────────────────────────

def test_a_failed_build_job_without_a_record_is_an_error_never_a_pass(tmp_path):
    recs = tmp_path / "r"
    recs.mkdir()
    (recs / "resolve.json").write_text(json.dumps({"command": "resolve", "verdict": "pass"}), encoding="utf-8")
    assert v.merge(recs)["verdict"] == "pass"
    for result in ("failure", "cancelled", "abandoned"):       # `abandoned`: a build that never got a runner
        got = v.merge(recs, {"build": result})
        assert got["verdict"] == "error" and f"the build job ended {result}" in got["why"]
    assert v.merge(recs, {"build": "skipped"})["verdict"] == "pass"
    assert v.merge(recs, {"build": "success"})["verdict"] == "pass"
    (recs / "build-server.json").write_text(json.dumps({"command": "build", "verdict": "fail",
                                                        "failure": "exit 101"}), encoding="utf-8")
    got = v.merge(recs, {"build": "failure"})
    assert got["verdict"] == "fail" and len([j for j in got["jobs"] if j["command"] == "build"]) == 1


# ── the workflow's build job ─────────────────────────────────────────────────

def load(p: Path) -> dict:
    doc = yaml.safe_load(p.read_text(encoding="utf-8"))
    doc["on"] = doc.pop(True, doc.get("on"))
    return doc


#: what a build's artifacts are named by: a build per platform's `name` (<component>-<os>), else the component
BUILD_NAME = "${{ matrix.build.name || matrix.build.component }}"


@pytest.fixture(scope="module")
def wf() -> dict:
    return load(WF)


def build_problems(wf: dict) -> list[str]:
    """Every rule the build job, and the jobs that take its output, break, by name."""
    out = []
    jobs = wf.get("jobs") or {}
    job = jobs.get("build")
    if job is None:
        return ["there is no build job"]
    if "build" not in str((jobs["resolve"].get("outputs") or {}).get("build")):
        out.append("resolve does not output the build matrix")
    if job.get("needs") not in ("resolve", ["resolve"]):
        out.append("the build job does not run after resolve")
    cond = str(job.get("if", ""))
    if "needs.resolve.outputs.build != '[]'" not in cond or "needs.resolve.result == 'success'" not in cond:
        out.append("the build job does not run only when a component resolved to a build")
    if "needs.resolve.outputs.build" not in str(((job.get("strategy") or {}).get("matrix") or {}).get("build")):
        out.append("the build job's matrix is not resolve's build output")
    if job.get("runs-on") != "${{ matrix.build.runs_on }}":
        out.append("the build job does not run on the manifest's runner")
    if job.get("timeout-minutes") != b.JOB_TIMEOUT_MIN:
        out.append(f"the build job's timeout-minutes is {job.get('timeout-minutes')}, not build.JOB_TIMEOUT_MIN")
    steps = job.get("steps") or []
    limits = [s.get("timeout-minutes") for s in steps]
    if not all(isinstance(x, int) and not isinstance(x, bool) for x in limits):
        out.append("a build step has no literal timeout-minutes")
    elif sum(limits) > b.JOB_TIMEOUT_MIN:
        out.append("the build steps' limits add up to more than the job's")
    if "matrix.build" not in str((job.get("env") or {}).get(b.ENV)):
        out.append("the build entry does not reach the step through the environment")
    if any("${{" in str(s.get("run", "")) for s in steps):
        out.append("the build job splices an expression into a shell line")
    if "secrets." in json.dumps(job) or "inherit" in str(job.get("secrets", "")):
        out.append("the build job carries a secret")
    co = next((s for s in steps if "actions/checkout" in str(s.get("uses", ""))), None)
    w = (co or {}).get("with") or {}
    if co is None or "matrix.build.ref" not in str(w.get("ref")) or \
            "needs.resolve.outputs.repository" not in str(w.get("repository")):
        out.append("the build job does not check the consumer out at the build's ref")
    setup = [s for s in steps if str(s.get("uses", "")).startswith("./")]
    if len(setup) != 1 or setup[0]["uses"] != hc.SETUP_ACTION or "matrix.build.setup_action" not in str(
            setup[0].get("if")):
        out.append("the setup action is not the manifest's fixed path, run only when declared")
    run = [s for s in steps if "ciris-harness build" in str(s.get("run", ""))]
    if len(run) != 1:
        out.append("the build job has no single `ciris-harness build` step")
    else:
        if not isinstance(run[0].get("timeout-minutes"), int) or run[0]["timeout-minutes"] <= hc.BUILD_MAX_MINUTES:
            out.append("the build step's limit is not above the engine's own")
        if setup and steps.index(setup[0]) > steps.index(run[0]):
            out.append("the setup action runs after the build")
    ups = [s for s in steps if "upload-artifact" in str(s.get("uses", ""))]
    art = [s for s in ups if (s.get("with") or {}).get("name") == f"harness-build-{BUILD_NAME}"]
    if not art or "harness-build" not in str(art[0]["with"].get("path")) or \
            art[0]["with"].get("retention-days") != 14:
        out.append("the build job does not upload the binary as harness-build-<name or component>, kept 14 days")
    recs = [s for s in ups if str((s.get("with") or {}).get("name", "")).startswith("harness-records-build")]
    if not recs:
        out.append("the build job does not upload its record")
    elif recs[0]["with"]["name"] != f"harness-records-build-{BUILD_NAME}":
        out.append("the build job's record is not named per platform (harness-records-build-<name or component>)")
    homes = {"mesh": next((str((s.get("env") or {}).get("HARNESS_WORK")) for s in jobs["mesh"]["steps"]
                           if "--kind mesh" in str(s.get("run", ""))), ""),
             "platform": str((wf.get("env") or {}).get("HARNESS_WORK"))}
    for j in ("mesh", "platform"):
        jj = jobs[j]
        if "build" not in (jj.get("needs") or []):
            out.append(f"job {j} does not wait for the build")
        cond = str(jj.get("if", ""))
        if "needs.build.result == 'success'" not in cond or "needs.build.result == 'skipped'" not in cond:
            out.append(f"job {j} starts on a failed build")
        dl = [s for s in jj.get("steps") or [] if "download-artifact" in str(s.get("uses", ""))]
        if not dl or (dl[0].get("with") or {}).get("pattern") != b.ARTIFACT_PREFIX + "*" or \
                "needs.build.result == 'success'" not in str(dl[0].get("if")):
            out.append(f"job {j} does not download the build")
        elif str(dl[0]["with"].get("path")) != homes[j] + "/builds":
            out.append(f"job {j} downloads the build where install does not look")
    if not any("--built-only" in str(s.get("run", "")) for s in jobs["platform"].get("steps") or []):
        out.append("the platform job does not install the build")
    ver = jobs["verdict"]
    vstep = next((s for s in ver.get("steps") or [] if "ciris-harness verdict" in str(s.get("run", ""))), {})
    if "build" not in (ver.get("needs") or []) or '--job-result "build=$BUILD_RESULT"' not in str(vstep.get("run")) \
            or "needs.build.result" not in str((vstep.get("env") or {}).get("BUILD_RESULT")):
        out.append("the verdict does not hear a build job that left no record")
    return out


def test_the_build_job_breaks_no_rule(wf):
    assert build_problems(wf) == []


def test_each_build_rule_is_shown_red_once(wf):
    def plant(fn, want):
        w = copy.deepcopy(wf)
        fn(w)
        got = build_problems(w)
        assert any(want in p for p in got), (want, got)

    def bstep(w, text):
        return next(s for s in w["jobs"]["build"]["steps"] if text in str(s.get("run", "")) + str(s.get("uses", "")))
    plant(lambda w: w["jobs"].pop("build"), "there is no build job")
    plant(lambda w: w["jobs"]["resolve"]["outputs"].pop("build"), "resolve does not output the build matrix")
    plant(lambda w: w["jobs"]["build"].update(needs="gate"), "does not run after resolve")
    plant(lambda w: w["jobs"]["build"].update({"if": "always()"}), "run only when a component resolved")
    plant(lambda w: w["jobs"]["build"]["strategy"]["matrix"].update(build=["x"]), "matrix is not resolve's")
    plant(lambda w: w["jobs"]["build"].update({"runs-on": "ubuntu-latest"}), "not run on the manifest's runner")
    plant(lambda w: w["jobs"]["build"].update({"timeout-minutes": "${{ 200 }}"}), "not build.JOB_TIMEOUT_MIN")
    plant(lambda w: bstep(w, "ciris-harness build").pop("timeout-minutes"), "no literal timeout-minutes")
    plant(lambda w: bstep(w, "ciris-harness build").update({"timeout-minutes": 400}), "add up to more than the job")
    plant(lambda w: w["jobs"]["build"]["env"].pop(b.ENV), "does not reach the step through the environment")
    plant(lambda w: bstep(w, "ciris-harness build").update(run="ciris-harness build --cmd '${{ matrix.build.cmd }}'"),
          "splices an expression into a shell line")
    plant(lambda w: w["jobs"]["build"]["env"].update(K="${{ secrets.ANTHROPIC_API_KEY }}"), "carries a secret")
    plant(lambda w: bstep(w, "actions/checkout")["with"].update(ref="${{ github.sha }}"),
          "check the consumer out at the build's ref")
    plant(lambda w: bstep(w, "harness-build-setup").update(uses="./ci/setup"), "not the manifest's fixed path")
    plant(lambda w: bstep(w, "harness-build-setup").pop("if"), "run only when declared")
    plant(lambda w: bstep(w, "ciris-harness build").update(run="make"), "no single `ciris-harness build` step")
    plant(lambda w: bstep(w, "ciris-harness build").update({"timeout-minutes": 90}), "not above the engine's own")
    plant(lambda w: w["jobs"]["build"]["steps"].reverse(), "the setup action runs after the build")
    plant(lambda w: next(s for s in w["jobs"]["build"]["steps"] if (s.get("with") or {}).get("name", "").startswith(
        "harness-build-"))["with"].update({"retention-days": 3}), "upload the binary as harness-build-<name")
    plant(lambda w: next(s for s in w["jobs"]["build"]["steps"] if (s.get("with") or {}).get("name", "").startswith(
        "harness-build-"))["with"].update(name="harness-build-${{ matrix.build.component }}"),
        "upload the binary as harness-build-<name")
    plant(lambda w: w["jobs"]["build"]["steps"][-1]["with"].update(name="harness-records-build-${{ "
                                                                    "matrix.build.component }}"),
          "not named per platform")
    plant(lambda w: w["jobs"]["build"]["steps"].pop(), "does not upload its record")
    for j in ("mesh", "platform"):
        def dl(w, j=j):
            return next(s for s in w["jobs"][j]["steps"] if "download-artifact" in str(s.get("uses", "")))
        plant(lambda w, j=j: w["jobs"][j]["needs"].remove("build"), f"job {j} does not wait for the build")
        plant(lambda w, j=j: w["jobs"][j].update({"if": "always()"}), f"job {j} starts on a failed build")
        plant(lambda w, j=j: dl(w).pop("if"), f"job {j} does not download the build")
        plant(lambda w, j=j: dl(w)["with"].update(path="builds"), f"job {j} downloads the build where install")
    plant(lambda w: next(s for s in w["jobs"]["platform"]["steps"] if "--built-only" in str(s.get("run", ""))).update(
        run="true"), "the platform job does not install the build")
    plant(lambda w: w["jobs"]["verdict"]["needs"].remove("build"), "the verdict does not hear a build job")


def test_the_examples_test_the_servers_own_build_on_a_pull_request():
    (job,) = load(ROOT / "examples" / "server" / "harness-caller.yml")["jobs"].values()
    assert "'build'" in job["with"]["server"] and "inputs.server" in job["with"]["server"]
