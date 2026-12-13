"""A wheel-shaped build (`kind: wheel`, CIRISAgent#1452): the manifest's refusals, resolve's matrix, the build
(the glob matches exactly one wheel, its name and METADATA agree, its version and tags recorded, pure Python said
so), the install that hands the wheel to the host instead of running it (HARNESS_<NAME>_WHEEL, the leg's
`builds`, a suite's `{<name>_wheel}`), and a platform wheel on another OS `unimplemented` by name. Each refusal is
planted red once; an executable build is shown unchanged."""

from __future__ import annotations

import hashlib
import json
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

SHA = "1" * 40
WHEEL = "dist/*.whl"
PURE = "ciris_agent-2.9.1-py3-none-any.whl"
PLAT = "ciris_agent-2.9.1-cp312-cp312-manylinux_2_28_x86_64.whl"

MAKE = """import os, sys, zipfile
names = sys.argv[1:] or [{pure!r}]
os.makedirs("dist", exist_ok=True)
for name in names:
    meta_version = os.environ.get("META_VERSION") or name.split("-")[1]
    if name.endswith(".notzip.whl"):
        open("dist/" + name, "w").write("not a zip")
        continue
    with zipfile.ZipFile("dist/" + name, "w") as z:
        z.writestr("ciris_agent/__init__.py", "")
        z.writestr("ciris_agent-x.dist-info/METADATA",
                   "Metadata-Version: 2.1\\nName: ciris-agent\\nVersion: " + meta_version + "\\n\\nbody\\n")
""".format(pure=PURE)


def _manifest(tmp: Path, build) -> Path:
    p = tmp / hc.MANIFEST_NAME
    p.write_text(json.dumps({"harness": 2, "host": "CIRISAgent", "build": build}), encoding="utf-8")
    return p


# ── the manifest ─────────────────────────────────────────────────────────────

def test_a_wheel_build_loads_with_its_kind_and_an_executable_build_is_written_as_before(tmp_path):
    cfg = hc.HarnessConfig.resolve(manifest=_manifest(tmp_path, {
        "agent": {"cmd": "python -m build --wheel", "output": WHEEL, "kind": "wheel"},
        "server": {"cmd": "cargo build", "output": "target/ciris-server"}}), env={})
    assert cfg.build["agent"]["kind"] == "wheel" and cfg.build["agent"]["output"] == WHEEL
    assert "kind" not in cfg.build["server"]                         # the default kind is not written
    explicit = hc.builds_of({"server": {"cmd": "x", "output": "y", "kind": "executable"}}, tmp_path, "t")
    assert explicit == hc.builds_of({"server": {"cmd": "x", "output": "y"}}, tmp_path, "t")


@pytest.mark.parametrize("body, want", [
    ({"kind": "sdist"}, r"`build.agent` .*`kind` is one of \['executable', 'wheel'\]"),
    ({"kind": "wheel", "output": "dist/ciris-agent"}, r"a `kind: wheel` build's `output` is a glob ending in `.whl`"),
    ({"kind": "wheel", "output": "../dist/*.whl"}, r"`output` is a path relative to the consumer's root"),
    ({"kind": "wheel", "component": "server"}, r"`build.server` .*`kind: wheel` is for agent .* the server is booted "
                                               r"by the harness itself"),
])
def test_every_wheel_refusal_is_named(tmp_path, body, want):
    name = body.pop("component", "agent")
    with pytest.raises(hc.HarnessError, match=want):
        hc.builds_of({name: {"cmd": "make", "output": WHEEL, **body}}, tmp_path, "t")


def test_resolve_puts_the_kind_in_the_build_matrix(tmp_path):
    (tmp_path / "runs").mkdir()
    (tmp_path / "runs" / "s.yaml").write_text("harness_run: 1\nrun: s\nsuites: {x: {cmd: x, report: r.json, format: native}}\n", encoding="utf-8")
    (tmp_path / hc.MANIFEST_NAME).write_text(json.dumps({
        "harness": 2, "host": "CIRISAgent", "runs": "runs",
        "build": {"agent": {"cmd": "make wheel", "output": WHEEL, "kind": "wheel"}}}), encoding="utf-8")
    reads = c.Reads(tags=lambda repo: [("v0.6.7", "bbbb0067")], is_release=lambda repo, t: t == "v0.6.7",
                    latest=lambda repo: "v0.6.7", commit=lambda repo, ref: SHA, pypi=lambda n, v: None,
                    fetch=lambda u: b"")
    out = r.resolve(r.inputs_from(json.dumps({"spec": "s", "mode": "suite", "agent": "build"})), tmp_path,
                    env={"GITHUB_SHA": SHA}, reads=reads, pins={"server": ("v0.6.7", "bbbb0067")})
    (e,) = out["build"]
    assert (e["component"], e["kind"], e["output"]) == ("agent", "wheel", WHEEL)
    assert out["components"]["agent"]["detail"]["kind"] == "wheel"
    assert b.entry_from(json.dumps(e))["kind"] == "wheel"


# ── the build ────────────────────────────────────────────────────────────────

@pytest.fixture()
def repo(tmp_path):
    root = tmp_path / "agent"
    root.mkdir()
    (root / "make_wheel.py").write_text(MAKE, encoding="utf-8")
    return root


def entry(*names, **kw) -> dict:
    return {"component": "agent", "ref": SHA, "cmd": " ".join([sys.executable, "make_wheel.py", *names]),
            "output": WHEEL, "kind": "wheel", "runs_on": "ubuntu-latest", "setup_action": "", "timeout_minutes": 5,
            **kw}


def test_a_wheel_build_records_the_wheel_s_own_version_and_says_it_is_pure_python(repo, tmp_path):
    doc = b.run_build(entry(), repo, tmp_path / "stage")
    assert doc["verdict"] == "pass", doc["failure"]
    got = doc["build"]
    data = (repo / "dist" / PURE).read_bytes()
    assert got["kind"] == "wheel" and got["file"] == PURE and got["version"] == "2.9.1"
    assert got["sha256"] == hashlib.sha256(data).hexdigest() and got["os"] == b.runner_os()
    w = got["wheel"]
    assert (w["dist"], w["version"], w["tags"], w["any_os"]) == (
        "ciris_agent", "2.9.1", {"python": "py3", "abi": "none", "platform": "any"}, True)
    assert "usable on a runner of any OS" in w["any_os_says"]
    assert (tmp_path / "stage" / PURE).read_bytes() == data
    assert json.loads((tmp_path / "stage" / b.STATE).read_text(encoding="utf-8")) == got


def test_a_platform_wheel_is_recorded_as_usable_only_on_its_own_os(repo, tmp_path):
    got = b.run_build(entry(PLAT), repo, tmp_path / "stage")["build"]
    assert got["wheel"]["any_os"] is False and got["wheel"]["tags"]["platform"] == "manylinux_2_28_x86_64"
    assert f"usable only on a {b.runner_os()} runner" in got["wheel"]["any_os_says"]


@pytest.mark.parametrize("names, env, want", [
    (["--none"], {}, "`dist/*.whl` matched no file; a wheel build makes exactly one wheel"),
    ([PURE, PLAT], {}, "`dist/*.whl` matched 2 files (['dist/" + PLAT + "', 'dist/" + PURE + "'])"),
    (["ciris_agent-2.9.1.whl"], {}, "`ciris_agent-2.9.1.whl` is not a wheel's file name"),
    ([PURE], {"META_VERSION": "2.9.0"}, "is version 2.9.1 by its name, and its METADATA says 2.9.0"),
    (["ciris_agent-2.9.1-py3-none-any.notzip.whl"], {}, "is not a zip archive"),
])
def test_a_wheel_build_that_did_not_make_one_good_wheel_fails_by_name(repo, tmp_path, monkeypatch, names, env, want):
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    if names == ["--none"]:
        e = entry(cmd=f"{sys.executable} -c pass")
    else:
        e = entry(*names)
    doc = b.run_build(e, repo, tmp_path / "stage")
    assert doc["verdict"] == "fail" and want in doc["failure"], doc["failure"]
    assert not (tmp_path / "stage" / b.STATE).exists()


# ── the install: handed to the host, never run ───────────────────────────────

def built(**kw) -> dict:
    return c.Component(**{"name": "agent", "spec": "build", "form": "build", "version": SHA[:12], "commit": SHA,
                          "source": "build", "detail": {"ref": SHA, "cmd": "x", "output": WHEEL, "kind": "wheel"},
                          **kw}).as_dict()


def downloaded(repo, tmp_path, *names) -> Path:
    work = tmp_path / "work"
    stage = work / "builds" / (b.ARTIFACT_PREFIX + "agent")
    assert b.run_build(entry(*names), repo, stage)["verdict"] == "pass"
    return work


def test_a_wheel_is_handed_over_by_path_not_installed_and_not_asked_for_a_version(repo, tmp_path, monkeypatch):
    work = downloaded(repo, tmp_path)

    def no_run(*a, **k):
        raise AssertionError("a wheel is not run (--version) or pip-installed by the harness")
    got = inst.install_one(built(), work, run=no_run)
    assert got.status == inst.INSTALLED and got.usable and got.bin == "" and got.version == "2.9.1", got.note
    assert got.detail["wheel"].endswith(f"harness-build-agent/{PURE}") and got.detail["any_os"] is True
    assert "a pure-Python wheel, usable on any OS" in got.note and "the host installs it" in got.note


def test_a_pure_python_wheel_is_usable_on_a_runner_of_another_os(repo, tmp_path, monkeypatch):
    work = downloaded(repo, tmp_path)
    monkeypatch.setattr(b, "runner_os", lambda: "Plan9")
    got = inst.install_one(built(), work)
    assert got.status == inst.INSTALLED and got.detail["built_on"] != "Plan9", got.note


def test_a_platform_wheel_on_another_os_is_unimplemented_by_name(repo, tmp_path, monkeypatch):
    work = downloaded(repo, tmp_path, PLAT)
    assert inst.install_one(built(), work).status == inst.INSTALLED            # same OS: usable
    monkeypatch.setattr(b, "runner_os", lambda: "Plan9")
    got = inst.install_one(built(), work)
    assert got.status == inst.UNIMPLEMENTED and not got.usable
    assert f"is {PLAT}, a manylinux_2_28_x86_64 wheel built on {b._platform.system()}" in got.note
    assert "this runner is Plan9" in got.note


def test_a_tampered_wheel_is_refused_by_its_sha256(repo, tmp_path):
    work = downloaded(repo, tmp_path)
    (work / "builds" / "harness-build-agent" / PURE).write_bytes(b"tampered")
    got = inst.install_one(built(), work)
    assert got.status == inst.FAILED and "the build recorded" in got.note


def test_the_platform_job_exports_the_wheel_and_the_leg_reads_it(repo, tmp_path, monkeypatch):
    work = downloaded(repo, tmp_path)
    monkeypatch.setenv(c.ENV, json.dumps({"agent": built()}))
    genv = tmp_path / "genv"
    assert inst.main(["--work", str(work), "--built-only", "--github-env", str(genv)]) == 0
    lines = genv.read_text(encoding="utf-8").splitlines()
    assert lines[0].startswith("HARNESS_AGENT_WHEEL=") and lines[0].endswith(f"/{PURE}")
    assert lines[1] == f"HARNESS_AGENT_BUILT={SHA}" and not any("_BIN=" in x for x in lines)
    builds = pl.builds_installed(work)
    assert builds["agent"]["kind"] == "wheel" and builds["agent"]["wheel"].endswith(PURE)
    assert builds["agent"]["any_os"] is True and builds["agent"]["version"] == "2.9.1"


class Host:
    def __init__(self):
        self.calls, self.seen = [], {}

    def _ok(self, name, leg):
        self.calls.append(name)
        if name == "install":
            self.seen = dict(leg.builds)
        if name == "launch":
            leg.test_url = "http://127.0.0.1:9091"
        return f"{name} ok"

    def __getattr__(self, name):
        if name in (*pl.STEPS, pl.TEARDOWN):
            return lambda leg, t: self._ok(name, leg)
        raise AttributeError(name)


def _run(tmp_path, builds, suites=None):
    cmds = []
    run = pl.LegRun(Host(), pl.Leg("linux", tmp_path / "w", tmp_path / "e", builds=builds),
                    pl.Request(mode="suite", suites=suites or {"probe": {"cmd": "{python} -m probe {agent_wheel}",
                                                                         "legs": "all"}}),
                    tmp_path / "records", capped.MeshClock(capped.clamp(20)), root=tmp_path,
                    command=lambda argv, cwd, limit, log, env=None: (cmds.append(argv), (0, ""))[1])
    return run, run.run(), cmds


def test_the_leg_hands_the_wheel_to_the_host_and_to_its_suites(repo, tmp_path, monkeypatch):
    work = downloaded(repo, tmp_path)
    monkeypatch.setenv(c.ENV, json.dumps({"agent": built()}))
    inst.install(c.from_env(), work, built_only=True)
    run, doc, cmds = _run(tmp_path, pl.builds_installed(work))
    assert doc["verdict"] == "pass", doc["failure"]
    assert run.host.seen["agent"]["wheel"].endswith(PURE)
    assert cmds[0][-1].endswith(PURE)
    assert doc["builds"]["agent"]["version"] == "2.9.1" and doc["builds"]["agent"]["any_os"] is True


def test_a_wheel_this_runner_cannot_use_stops_the_leg_before_bring_up(repo, tmp_path, monkeypatch):
    work = downloaded(repo, tmp_path, PLAT)
    monkeypatch.setattr(b, "runner_os", lambda: "Plan9")
    monkeypatch.setenv(c.ENV, json.dumps({"agent": built()}))
    inst.install(c.from_env(), work, built_only=True)
    run, doc, cmds = _run(tmp_path, pl.builds_installed(work))
    assert doc["verdict"] == "unimplemented" and "build agent: the built agent is " + PLAT in doc["failure"]
    assert run.host.calls == ["teardown"] and cmds == []


def test_a_leg_without_a_build_has_no_builds(tmp_path):
    assert pl.builds_installed(tmp_path) == {}
    run, doc, _ = _run(tmp_path, {}, suites={"probe": {"cmd": "{python} -c pass", "legs": "all"}})
    assert doc["verdict"] == "pass" and doc["builds"] is None
