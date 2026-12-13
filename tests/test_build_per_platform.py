"""A build per platform (CIRISAgent#1452: its wheel is platform-tagged, so its macOS and Windows legs each need a
build on their own OS): `build.<component>.runs_on` may map a runner OS to a label. resolve emits one build entry
per OS the run's jobs need, and only those; each is built on its own runner (a runner of another OS fails by name),
named per platform, recorded with its platform, runner and sha256; each leg installs the build for ITS OS, and a leg
whose OS the map does not name is `unimplemented` by name before bring-up. The one-label form is unchanged. Each
refusal is planted red once."""

from __future__ import annotations

import json
import re
import shutil
import sys
from pathlib import Path

import pytest

from ciris_harness import build as b
from ciris_harness import capped
from ciris_harness import components as c
from ciris_harness import harness_config as hc
from ciris_harness import install as inst
from ciris_harness import platform_leg as pl
from ciris_harness import resolve as r

from test_build import WF, load

SHA = "1" * 40
WHEEL = "dist/*.whl"
MAP = {"linux": "ubuntu-latest", "macos": "macos-15", "windows": "windows-latest"}
#: one wheel per OS, as a platform-tagged build makes (the file name says which; the content is the same here)
WHEELS = {"linux": "ciris_agent-2.9.1-cp312-cp312-manylinux_2_28_x86_64.whl",
          "macos": "ciris_agent-2.9.1-cp312-cp312-macosx_14_0_arm64.whl",
          "windows": "ciris_agent-2.9.1-cp312-cp312-win_amd64.whl"}
SYSTEM = hc.OS_SYSTEM

MAKE = """import os, sys, zipfile
name = sys.argv[1]
os.makedirs("dist", exist_ok=True)
with zipfile.ZipFile("dist/" + name, "w") as z:
    z.writestr("ciris_agent/__init__.py", "")
    z.writestr("ciris_agent-x.dist-info/METADATA", "Metadata-Version: 2.1\\nName: ciris-agent\\nVersion: 2.9.1\\n\\n")
"""


# ── the manifest ─────────────────────────────────────────────────────────────

def test_runs_on_may_map_each_runner_os_to_a_label_and_one_label_is_unchanged(tmp_path):
    got = hc.builds_of({"agent": {"cmd": "make", "output": WHEEL, "kind": "wheel",
                                  "runs_on": {"windows": "windows-latest", "linux": "ubuntu-latest"}}}, tmp_path, "t")
    assert got["agent"]["runs_on"] == {"linux": "ubuntu-latest", "windows": "windows-latest"}   # BUILD_OSES order
    one = hc.builds_of({"server": {"cmd": "make", "output": "out", "runs_on": "ubuntu-24.04"}}, tmp_path, "t")
    assert one["server"]["runs_on"] == "ubuntu-24.04"
    assert hc.builds_of({"server": {"cmd": "make", "output": "out"}}, tmp_path, "t")["server"]["runs_on"] == \
        hc.BUILD_RUNS_ON


@pytest.mark.parametrize("runs_on, want", [
    ({}, r"`runs_on` is one runner label, or a non-empty map of runner OS to label \(linux, macos, windows\)"),
    (["ubuntu-latest"], r"`runs_on` is one runner label, or a non-empty map"),
    ({"android": "ubuntu-latest"}, r"`runs_on` names 'android'; its keys are the runner OSes \['linux', 'macos', "
                                   r"'windows'\]; a android leg runs on a linux runner and takes the `linux` build"),
    ({"ios": "macos-15"}, r"a ios leg runs on a macos runner and takes the `macos` build"),
    ({"plan9": "x"}, r"`runs_on` names 'plan9'; its keys are the runner OSes \['linux', 'macos', 'windows'\]$"),
    ({"macos": "macos 15"}, r"`runs_on.macos` is one runner label, not 'macos 15'"),
    ({"macos": ["macos-15"]}, r"`runs_on.macos` is one runner label"),
    ("ubuntu latest", r"`runs_on` is one runner label, or a map of runner OS to label"),
])
def test_every_per_platform_refusal_is_named(tmp_path, runs_on, want):
    with pytest.raises(hc.HarnessError, match=want):
        hc.builds_of({"agent": {"cmd": "make", "output": WHEEL, "kind": "wheel", "runs_on": runs_on}}, tmp_path, "t")


# ── resolve: one entry per OS the run's jobs need, and only those ─────────────

def comp_of(runs_on=None, name="agent") -> c.Component:
    return c.Component(name, "build", "build", version=SHA[:12], commit=SHA, source="build",
                       detail={"ref": SHA, "cmd": "make", "output": WHEEL, "kind": "wheel",
                               "runs_on": MAP if runs_on is None else runs_on, "setup_action": "",
                               "timeout_minutes": 30})


def legs(*names) -> list:
    return [{"platform": p, "name": p, "runs_on": r.RUNS_ON[p]} for p in names]


def test_resolve_emits_one_entry_per_os_the_legs_need_and_names_it(tmp_path):
    oses = r.build_oses(legs("windows", "ios", "android"), mesh=False)
    assert oses == ["linux", "macos", "windows"]
    out = r.builds_of({"agent": comp_of()}, oses)
    assert [(e["name"], e["platform"], e["runs_on"]) for e in out] == [
        ("agent-linux", "linux", "ubuntu-latest"), ("agent-macos", "macos", "macos-15"),
        ("agent-windows", "windows", "windows-latest")]
    assert all(e["cmd"] == "make" and e["kind"] == "wheel" and e["ref"] == SHA for e in out)  # one declaration
    assert [b.entry_from(json.dumps(e))["name"] for e in out] == ["agent-linux", "agent-macos", "agent-windows"]


def test_a_costly_runner_is_built_on_only_when_a_leg_runs_on_it():
    out = r.builds_of({"agent": comp_of()}, r.build_oses(legs("linux"), mesh=False))
    assert [e["platform"] for e in out] == ["linux"]                  # no macOS runner, no Windows runner
    out = r.builds_of({"agent": comp_of()}, r.build_oses([], mesh=True))
    assert [e["platform"] for e in out] == ["linux"]                  # the mesh and suite jobs run on Linux


def test_a_one_label_build_s_entry_is_as_it_always_was():
    (e,) = r.builds_of({"agent": comp_of("ubuntu-latest")}, ["macos", "windows"])
    assert "name" not in e and "platform" not in e and e["runs_on"] == "ubuntu-latest"


def test_an_os_the_legs_need_and_the_map_lacks_is_said_by_name():
    plan = legs("macos", "windows")
    oses = r.build_oses(plan, mesh=False)
    only_mac = comp_of({"macos": "macos-15"})
    assert [e["name"] for e in r.builds_of({"agent": only_mac}, oses)] == ["agent-macos"]
    (why,) = r.builds_missing({"agent": only_mac}, oses, plan)
    assert why == ("build agent: `build.agent.runs_on` builds on ['macos'], not windows, so the leg(s) windows on a "
                   "windows runner have no build of it")
    assert r.builds_missing({"agent": comp_of()}, oses, plan) == []


@pytest.fixture()
def consumer(tmp_path):
    (tmp_path / "runs").mkdir()
    (tmp_path / "runs" / "s.yaml").write_text(
        "harness_run: 1\nrun: s\nsuites: {x: {cmd: x, legs: all}}\n", encoding="utf-8")
    (tmp_path / hc.MANIFEST_NAME).write_text(json.dumps({
        "harness": 2, "host": "CIRISAgent", "runs": "runs",
        "build": {"agent": {"cmd": "python -m build --wheel", "output": WHEEL, "kind": "wheel",
                            "runs_on": {"linux": "ubuntu-latest", "macos": "macos-15"}}}}), encoding="utf-8")
    return tmp_path


def _resolve(root, **inputs):
    reads = c.Reads(tags=lambda repo: [("v0.6.7", "bbbb0067")], is_release=lambda repo, t: t == "v0.6.7",
                    latest=lambda repo: "v0.6.7", commit=lambda repo, ref: SHA, pypi=lambda n, v: None,
                    fetch=lambda u: b"")
    return r.resolve(r.inputs_from(json.dumps({"spec": "s", "mode": "suite", "agent": "build", **inputs})), root,
                     env={"GITHUB_SHA": SHA}, reads=reads, pins={"server": ("v0.6.7", "bbbb0067"),
                                                                 "client": ("v0.6.8", "cccc0068")})


def test_resolve_end_to_end_builds_for_the_legs_and_says_what_is_missing(consumer):
    out = _resolve(consumer, platforms="macos windows")
    assert [(e["name"], e["runs_on"]) for e in out["build"]] == [("agent-macos", "macos-15")]
    assert any("not windows, so the leg(s) windows on a windows runner have no build of it" in u
               for u in out["unimplemented"])
    assert "- build agent for macos at `111111111111` on macos-15" in r.summary(out)
    assert out["components"]["agent"]["detail"]["runs_on"] == {"linux": "ubuntu-latest", "macos": "macos-15"}
    out = _resolve(consumer, platforms="android")
    assert [e["name"] for e in out["build"]] == ["agent-linux"] and out["unimplemented"] == []


# ── the build: on its own runner, recorded with its platform ─────────────────

@pytest.fixture()
def repo(tmp_path):
    root = tmp_path / "agent"
    root.mkdir()
    (root / "make_wheel.py").write_text(MAKE, encoding="utf-8")
    return root


def entry(os_: str) -> dict:
    return {"component": "agent", "name": f"agent-{os_}", "platform": os_, "ref": SHA,
            "cmd": f"{sys.executable} make_wheel.py {WHEELS[os_]}", "output": WHEEL, "kind": "wheel",
            "runs_on": MAP[os_], "setup_action": "", "timeout_minutes": 5}


def test_each_platform_s_build_records_its_platform_runner_and_sha256(repo, tmp_path, monkeypatch):
    monkeypatch.setattr(b, "runner_os", lambda: SYSTEM["macos"])
    records, stage = tmp_path / "records", tmp_path / "stage"
    assert b.main(["--entry", json.dumps(entry("macos")), "--root", str(repo), "--records", str(records),
                   "--out", str(stage)]) == 0
    doc = json.loads((records / "build-agent-macos.json").read_text(encoding="utf-8"))
    got = doc["build"]
    assert doc["verdict"] == "pass", doc["failure"]
    assert (got["platform"], got["runs_on"], got["os"], got["file"]) == ("macos", "macos-15", "Darwin",
                                                                          WHEELS["macos"])
    assert len(got["sha256"]) == 64
    assert json.loads((stage / b.STATE).read_text(encoding="utf-8"))["platform"] == "macos"


def test_a_platform_s_build_on_a_runner_of_another_os_fails_by_name(repo, tmp_path, monkeypatch):
    monkeypatch.setattr(b, "runner_os", lambda: "Linux")
    doc = b.run_build(b.entry_from(json.dumps(entry("windows"))), repo, tmp_path / "stage")
    assert doc["verdict"] == "fail" and not (tmp_path / "stage" / b.STATE).exists()
    assert doc["failure"] == ("agent: the windows build ran on a Linux runner (windows-latest); "
                              "`build.agent.runs_on.windows` names a runner that is not Windows")


@pytest.mark.parametrize("change, want", [
    ({"platform": "android"}, r"platform 'android' is not one of \['linux', 'macos', 'windows'\]"),
    ({"runs_on": MAP}, r"runs_on is the one label of this entry's runner"),
])
def test_a_build_entry_that_is_not_one_platform_s_is_refused(change, want):
    with pytest.raises(b.BuildError, match=want):
        b.entry_from(json.dumps({**entry("linux"), **change}))


# ── the install: each leg takes the build for its own OS ─────────────────────

def built(runs_on=None) -> dict:
    return comp_of(runs_on).as_dict()


def downloaded(repo, tmp_path, monkeypatch, *oses) -> Path:
    """The platform job's download: every platform's artifact, each in its own directory."""
    work = tmp_path / "work"
    for o in oses:
        monkeypatch.setattr(b, "runner_os", lambda o=o: SYSTEM[o])
        shutil.rmtree(repo / "dist", ignore_errors=True)          # each runner's checkout is its own
        stage = work / "builds" / f"{b.ARTIFACT_PREFIX}agent-{o}"
        assert b.run_build(entry(o), repo, stage)["verdict"] == "pass"
    return work


@pytest.mark.parametrize("here", ["linux", "macos", "windows"])
def test_each_runner_installs_the_build_of_its_own_os(repo, tmp_path, monkeypatch, here):
    work = downloaded(repo, tmp_path, monkeypatch, "linux", "macos", "windows")
    monkeypatch.setattr(b, "runner_os", lambda: SYSTEM[here])
    got = inst.install_one(built(), work)
    assert got.status == inst.INSTALLED, got.note
    assert got.detail["filename"] == WHEELS[here] and got.detail["platform"] == here
    assert got.detail["runs_on"] == MAP[here]


def test_a_runner_whose_os_the_map_does_not_name_is_unimplemented_never_another_os_s_build(repo, tmp_path,
                                                                                          monkeypatch):
    work = downloaded(repo, tmp_path, monkeypatch, "linux", "macos")
    monkeypatch.setattr(b, "runner_os", lambda: "Windows")
    got = inst.install_one(built({"linux": "ubuntu-latest", "macos": "macos-15"}), work)
    assert got.status == inst.UNIMPLEMENTED and not got.usable
    assert got.note == ("`build.agent.runs_on` builds agent on ['linux', 'macos'], and this runner is windows: there "
                        "is no build of agent for it")


def test_a_named_os_whose_build_was_not_downloaded_fails_naming_its_artifact(repo, tmp_path, monkeypatch):
    work = downloaded(repo, tmp_path, monkeypatch, "macos")
    monkeypatch.setattr(b, "runner_os", lambda: "Linux")
    got = inst.install_one(built(), work)
    assert got.status == inst.FAILED and "no build of agent for linux" in got.note
    assert "harness-build-agent-linux" in got.note


def test_a_one_label_build_installs_as_before(repo, tmp_path, monkeypatch):
    work = tmp_path / "work"
    monkeypatch.setattr(b, "runner_os", lambda: "Linux")
    e = {k: v for k, v in entry("linux").items() if k not in ("name", "platform")}
    assert b.run_build(b.entry_from(json.dumps(e)), repo, work / "builds" / "harness-build-agent")["verdict"] == "pass"
    got = inst.install_one(built("ubuntu-latest"), work)
    assert got.status == inst.INSTALLED and "platform" not in got.detail, got.note


# ── the leg: unimplemented before bring-up when its OS has no build ──────────

class Host:
    def __init__(self):
        self.calls = []

    def __getattr__(self, name):
        if name in (*pl.STEPS, pl.TEARDOWN):
            def step(leg, t):
                self.calls.append(name)
                if name == "launch":
                    leg.test_url = "http://127.0.0.1:9091"
                return f"{name} ok"
            return step
        raise AttributeError(name)


def _leg(tmp_path, platform, builds, monkeypatch, runs_on=None):
    monkeypatch.setenv(c.ENV, json.dumps({"agent": built(runs_on)}))
    cmds = []
    run = pl.LegRun(Host(), pl.Leg(platform, tmp_path / "w", tmp_path / "e", builds=builds),
                    pl.Request(mode="suite", suites={"probe": {"cmd": "{python} -m probe {agent_wheel}",
                                                               "legs": "all"}}),
                    tmp_path / "records", capped.MeshClock(capped.clamp(20)), root=tmp_path,
                    command=lambda argv, cwd, limit, log, env=None: (cmds.append(argv), (0, ""))[1])
    return run, run.run(), cmds


def test_a_leg_whose_os_the_map_lacks_is_unimplemented_before_bring_up_even_with_no_build_job(tmp_path, monkeypatch):
    # only Windows legs were asked and the map builds on macOS: no build job ran, nothing was installed
    run, doc, cmds = _leg(tmp_path, "windows", {}, monkeypatch, runs_on={"macos": "macos-15"})
    assert doc["verdict"] == "unimplemented" and run.host.calls == ["teardown"] and cmds == []
    assert ("build agent: `build.agent.runs_on` builds agent on ['macos'], and the windows leg runs on a windows "
            "runner: there is no build of agent for it") in doc["failure"]


def test_an_android_leg_takes_the_linux_build_and_brings_up(repo, tmp_path, monkeypatch):
    work = downloaded(repo, tmp_path, monkeypatch, "linux", "macos")
    monkeypatch.setattr(b, "runner_os", lambda: "Linux")
    monkeypatch.setenv(c.ENV, json.dumps({"agent": built()}))
    inst.install(c.from_env(), work, built_only=True)
    builds = pl.builds_installed(work)
    assert builds["agent"]["platform"] == "linux" and builds["agent"]["wheel"].endswith(WHEELS["linux"])
    run, doc, cmds = _leg(tmp_path, "android", builds, monkeypatch)
    assert doc["verdict"] == "pass", doc["failure"]
    assert cmds[0][-1].endswith(WHEELS["linux"]) and doc["builds"]["agent"]["platform"] == "linux"


# ── the workflow: the build job reads only what resolve's entries carry ──────

def matrix_problems(wf: dict, entries: list) -> list:
    """Every `matrix.build.<key>` the build job reads is in each entry resolve emits, except a key read only behind
    `|| matrix.build.<other>` (a one-label build has no `name`); and the artifacts are named per platform."""
    out = []
    job = json.dumps(wf["jobs"]["build"])
    read = set(re.findall(r"matrix\.build\.([A-Za-z_]+)", job))
    guarded = set(re.findall(r"matrix\.build\.([A-Za-z_]+) \|\| matrix\.build\.", job))
    for e in entries:
        missing = sorted(k for k in read - guarded if k not in e)
        if missing:
            out.append(f"entry {e.get('name') or e.get('component')} lacks {missing}, which the build job reads")
    for s in wf["jobs"]["build"]["steps"]:
        if "upload-artifact" not in str(s.get("uses", "")):
            continue
        names = [expand(s["with"]["name"], e) for e in entries]
        if len(set(names)) != len(names):
            out.append(f"two entries upload the same artifact: {names}")
    return out


def expand(template: str, e: dict) -> str:
    """The workflow's `${{ matrix.build.a || matrix.build.b }}`, as GitHub evaluates it for the entry `e`."""
    def one(m):
        for part in m.group(1).split("||"):
            got = e.get(part.strip().removeprefix("matrix.build."))
            if got:
                return str(got)
        return ""
    return re.sub(r"\$\{\{\s*(.*?)\s*\}\}", one, template)


def test_the_build_job_s_matrix_shape_holds_for_both_forms():
    wf = load(WF)
    per = r.builds_of({"agent": comp_of()}, list(hc.BUILD_OSES))
    one = r.builds_of({"server": comp_of("ubuntu-latest", name="server")}, list(hc.BUILD_OSES))
    assert matrix_problems(wf, per + one) == []
    assert wf["jobs"]["build"]["runs-on"] == "${{ matrix.build.runs_on }}"
    # planted: an entry without its runner, and per-platform entries all named by the component
    bad = [{k: v for k, v in per[0].items() if k != "runs_on"}]
    assert matrix_problems(wf, bad) == ["entry agent-linux lacks ['runs_on'], which the build job reads"]
    same = [{k: v for k, v in e.items() if k != "name"} for e in per]
    assert "two entries upload the same artifact" in matrix_problems(wf, same)[0]
    old = load(WF)          # the artifacts named by the component alone: every platform's build would collide
    for s in old["jobs"]["build"]["steps"]:
        if "upload-artifact" in str(s.get("uses", "")):
            s["with"]["name"] = s["with"]["name"].replace("matrix.build.name || ", "")
    assert len(matrix_problems(old, per)) == 2
    assert [expand("harness-build-${{ matrix.build.name || matrix.build.component }}", e) for e in per + one] == ["harness-build-agent-linux", "harness-build-agent-macos",
                                    "harness-build-agent-windows", "harness-build-server"]


def test_the_agent_example_builds_its_wheel_per_platform():
    root = Path(__file__).resolve().parents[1] / "examples" / "agent"
    doc = json.loads((root / hc.MANIFEST_NAME).read_text(encoding="utf-8"))
    got = hc.builds_of(doc["build"], root, "examples/agent")["agent"]
    assert got["kind"] == "wheel" and got["runs_on"] == MAP
