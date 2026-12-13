"""A scene across runners: resolve lays the scene over the legs (a coordinator, workers), the mailbox is opened and
closed by the workflow with a named secret, each leg waits at a barrier before its mesh clock, the coordinator
drives the remote device through the mailbox and the worker takes its own stills. Fakes: the card planner, the
host, the apps, the subprocesses; the mailbox is MemoryRendezvous / DirRendezvous (the GitHub issue mailbox is
card_coordinator's, unchanged)."""

from __future__ import annotations

import json
import re
import subprocess
import threading
import urllib.request
from pathlib import Path

import pytest
import yaml

from ciris_harness import capped
from ciris_harness import card_coordinator as cc
from ciris_harness import card_plan as cp
from ciris_harness import crossrun as xr
from ciris_harness import harness_ports as ports
from ciris_harness import platform_leg as pl
from ciris_harness import resolve as r
from ciris_harness import scene
from ciris_harness import stills

from test_platform_leg import FakeCommand, FakeHost
from test_scene import READS, Exec, Shooter, steps_for

ROOT = Path(__file__).resolve().parents[1]
WF = ROOT / ".github" / "workflows" / "harness.yml"
SPEC = {"harness_run": 1, "scene": "call",
        "devices": {"a": {"platform": "android", "destination": "new_id", "answers": {"visible": False}},
                    "b": {"platform": "ios", "destination": "add_device", "of": "a", "answers": {"visible": False}}},
        "beats": [{"name": "a_ready", "device": "a", "through": "apply"},
                  {"name": "b_joins", "device": "b", "to": "add_device"}],
        "stills": [{"name": "joined", "device": "b"}]}
PLAN = steps_for(("a", "press", "start"), ("a", "press", "apply"), ("b", "press", "join"), ("b", "edit", "code"),
                 ("a", "confirm", "approve"), ("b", "press", "finish"))


def planner(doc):
    from types import SimpleNamespace
    return SimpleNamespace(steps=[cp.Step(**s.__dict__) for s in PLAN], devices={"a": {}, "b": {}},
                           texts={"a": {}, "b": {}})


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    ports.reset()

    def refuse(*a, **k):
        raise AssertionError("a test reached the network")
    monkeypatch.setattr(urllib.request, "urlopen", refuse)
    monkeypatch.setattr(subprocess, "run", refuse)
    yield
    ports.reset()


@pytest.fixture()
def consumer(tmp_path):
    (tmp_path / "runs").mkdir()
    (tmp_path / "ciris-harness.json").write_text(json.dumps({"harness": 2, "host": "CIRISClient", "runs": "runs"}),
                                                 encoding="utf-8")
    (tmp_path / "runs" / "call.yaml").write_text(yaml.safe_dump(SPEC), encoding="utf-8")
    return tmp_path


def go(consumer, secret=True, **inputs):
    env = {"GITHUB_SHA": "1" * 40, "GITHUB_RUN_ID": "4881", "GITHUB_RUN_ATTEMPT": "2",
           xr.SET_ENV: "true" if secret else "false"}
    return r.resolve(r.inputs_from(json.dumps({"mode": "scene", "spec": "call", "platforms": "android ios", **inputs})),
                     consumer, env=env, reads=READS,
                     pins={"server": ("v0.6.7", "bbbb0067"), "client": ("0.6.9", "c" * 40)}, scene_planner=planner)


# ─── resolve ─────────────────────────────────────────────────────────────────

def test_a_two_device_scene_is_laid_over_two_legs_as_coordinator_and_worker(consumer, tmp_path):
    out = go(consumer)
    roles = {p["platform"]: (p["cross"]["device"], p["cross"]["role"], p["cross"]["run"]) for p in out["platform"]}
    assert roles == {"android": ("a", "coordinator", "4881-2"), "ios": ("b", "worker", "4881-2")}
    assert not out["unimplemented"] and out["scene"]["cross"]["devices"] == {"a": "android", "b": "ios"}
    f = tmp_path / "o"
    r.write_outputs(f, out)
    assert json.loads(next(x[6:] for x in f.read_text(encoding="utf-8").splitlines() if x.startswith("cross=")))


def test_without_the_secret_it_is_unimplemented_naming_it(consumer, tmp_path):
    out = go(consumer, secret=False)
    assert any(xr.TOKEN_ENV in u for u in out["unimplemented"]) and "cross" not in out["platform"][0]
    r.write_outputs(tmp_path / "o", out)
    assert "cross=\n" in (tmp_path / "o").read_text(encoding="utf-8")


@pytest.mark.parametrize("platforms, want", [
    ("android", "the beats drive ['b'], and no leg runs them (their platforms {'b': 'ios'}; add those legs)"),
    ("android ios linux", "leg linux drives no device of the scene's beats"),
])
def test_legs_that_do_not_match_the_scene_are_refused_by_name(consumer, platforms, want):
    with pytest.raises(r.ResolveFailure, match=re.escape(want)):
        go(consumer, platforms=platforms)


def test_each_a_b_arm_is_its_own_group_on_the_mailbox(consumer):
    out = go(consumer, ab_variant="CIRIS_VARIANT_CALL=new")
    runs = {(p["name"], p["cross"]["run"]) for p in out["platform"]}
    assert runs == {("android-a", "4881-2-a"), ("android-b", "4881-2-b"), ("ios-a", "4881-2-a"),
                    ("ios-b", "4881-2-b")}


# ─── the mailbox and the barrier ─────────────────────────────────────────────

def test_the_barrier_waits_for_every_device_and_names_who_never_came(places):
    places("b").put("r/b/ready", {"device": "b"})
    rv = places("a")
    assert "every device ready" in xr.barrier(rv, "r", "a", ["a", "b"], 5, poll_s=0.01)
    with pytest.raises(TimeoutError, match=r"\['c'\] not ready within 0 s"):
        xr.barrier(rv, "r", "a", ["a", "b", "c"], 0.05, poll_s=0.01)


def test_the_mailbox_address_and_its_open_and_close(tmp_path):
    assert xr.address({"repo": "o/r", "issue": 7}) == "github:o/r#7"
    assert xr.address({"dir": str(tmp_path)}) == str(tmp_path)
    with pytest.raises(xr.CrossError):
        xr.address({})
    opened = []

    class Rv:
        issue = 812

        def close(self):
            opened.append("closed")
    assert xr.open_mailbox("o/r", "4881-2", "t", opener=lambda repo, tok, title: opened.append(title) or Rv()) == \
        {"repo": "o/r", "issue": 812}
    xr.close_mailbox({"repo": "o/r", "issue": 812}, "t", rv=Rv())
    assert opened == ["harness rendezvous 4881-2", "closed"]


def test_the_rendezvous_command_refuses_without_the_token(monkeypatch, capsys):
    monkeypatch.delenv(xr.TOKEN_ENV, raising=False)
    assert xr.main(["open", "--repo", "o/r"]) == 1 and xr.TOKEN_ENV in capsys.readouterr().err


# ─── the legs ────────────────────────────────────────────────────────────────

def leg(tmp_path, platform, role, places, cmd=None, peers_ready=True):
    (tmp_path / "runs").mkdir(exist_ok=True)
    (tmp_path / "runs" / "call.yaml").write_text(yaml.safe_dump(SPEC), encoding="utf-8")
    device = "a" if platform == "android" else "b"
    cross = {"run": "r1", "coordinator": "a", "devices": {"a": "android", "b": "ios"}, "device": device, "role": role}
    if peers_ready:
        peer = "b" if device == "a" else "a"
        places(peer).put(f"r1/{peer}/ready", {})
    rv = places(device)
    host = FakeHost()
    req = pl.Request(mode="scene", capture="stills", spec="runs/call.yaml", device=device, cross=cross)
    run = pl.LegRun(host, pl.Leg(platform, tmp_path / "w" / platform, tmp_path / "e" / platform), req,
                    tmp_path / "records", capped.MeshClock(capped.clamp(20)), root=tmp_path,
                    command=cmd or FakeCommand(), capture_dir=tmp_path / "capture",
                    rendezvous=rv, address={"repo": "o/r", "issue": 7})
    return host, run, run.run()


def test_the_barrier_comes_after_install_and_before_the_mesh_clock(tmp_path, monkeypatch, places):
    monkeypatch.setattr(pl.capped, "BRINGUP_MINUTES", 45)
    cmd = FakeCommand()
    host, run, doc = leg(tmp_path, "android", "coordinator", places, cmd)
    names = [s["name"] for s in doc["steps"]]
    assert names[:4] == ["boot", "install", "barrier", "node"] and doc["steps"][2]["outcome"] == "pass"
    assert doc["mesh"]["started"] and places("b").get("r1/a/ready", 1) is not None, "the other leg can read it"
    argv = cmd.argvs[0]
    assert argv[2:5] == ["ciris_harness", "scene", "run"] and argv[argv.index("--remote") + 1] == "b"
    assert argv[argv.index("--rendezvous") + 1] == "github:o/r#7" and argv[argv.index("--run") + 1] == "r1"
    assert argv[argv.index("--token-env") + 1] == xr.TOKEN_ENV and "scene (coordinator)" in doc["board"]


def test_a_peer_that_never_comes_is_an_error_and_starts_no_clock(tmp_path, monkeypatch, places):
    monkeypatch.setattr(pl.capped, "BRINGUP_MINUTES", 0.002)
    host, run, doc = leg(tmp_path, "android", "coordinator", places, peers_ready=False)
    bar = next(s for s in doc["steps"] if s["name"] == "barrier")
    assert bar["status"] == "error" and "['b'] not ready" in bar["detail"]
    assert "node" not in host.calls and doc["mesh"]["started"] is None and doc["verdict"] == "error"


def test_a_worker_leg_runs_the_worker_with_its_stills_and_record(tmp_path, places):
    cmd = FakeCommand()
    _, _, doc = leg(tmp_path, "ios", "worker", places, cmd)
    argv = cmd.argvs[0]
    assert argv[2:4] == ["ciris_harness", "worker"] and argv[argv.index("--device") + 1] == "b"
    assert argv[argv.index("--spec") + 1] == "runs/call.yaml" and argv[argv.index("--capture") + 1] == "stills"
    assert argv[argv.index("--record") + 1].endswith("worker-ios.json") and "--remote" not in argv
    assert "scene (worker)" in doc["board"]


# ─── the engine end to end, over a mailbox ───────────────────────────────────

class Driver:
    """A worker's DeviceDriver, faked: performs a step by answering it."""
    name = "b"

    def __init__(self):
        self.done = []

    def do(self, step, values):
        self.done.append(step.n)
        return {}


def test_the_coordinator_drives_the_remote_device_through_the_mailbox_and_the_worker_shoots_its_own(tmp_path, places):
    drv = Driver()
    cam = stills.Camera(tmp_path / "worker" / "stills", stills.moments(SPEC), {"b": Shooter()}, default="b")
    worker = cc.Worker(places("b"), "r1", "b", drv, poll=0.01)
    result = {}
    t = threading.Thread(target=lambda: result.update(stopped=worker.serve(idle_timeout=10, after_step=cam.after_step)))
    t.start()
    ports.register("h", display_name=lambda d, s, n: True)
    sp = scene.plan(SPEC, planner)
    ex = {"a": Exec(), "b": cc.RemoteExecutor(places("a"), "r1", "b", timeout=10, resend=1)}
    doc = scene.run(sp, SPEC, ex, {"a": Shooter()}, tmp_path / "coord", tmp_path / "scene.json", tmp_path / "m",
                    "stills", sleep=lambda s: None, only="a")
    t.join(10)
    assert doc["verdict"] == "pass" and result["stopped"] is True
    assert drv.done == [3, 4, 6] and ex["a"].done == [1, 2, 5]
    assert [b["verdict"] for b in doc["beats"]] == ["pass", "pass", "pass"]
    taken = cam.finish()
    assert taken[0]["status"] == "pass" and taken[0]["step"] == 6, "the worker took its own device's still"


def test_a_worker_whose_coordinator_never_stops_it_says_so(tmp_path, places):
    assert cc.Worker(places("b"), "r", "b", Driver(), poll=0.01).serve(idle_timeout=0.1) is False


# ─── the workflow ────────────────────────────────────────────────────────────

def test_the_workflow_opens_and_closes_the_mailbox_with_the_named_secret_only_where_it_is_used():
    text = WF.read_text(encoding="utf-8")
    wf = yaml.safe_load(text)
    assert wf[True]["workflow_call"]["secrets"][xr.TOKEN_ENV] == {"required": False}
    assert "issues: write" not in text, "the workflow keeps contents: read; the token is a named secret"
    res = wf["jobs"]["resolve"]
    assert res["env"][xr.SET_ENV] == "${{ secrets.HARNESS_RENDEZVOUS_TOKEN != '' }}"
    assert res["outputs"]["rendezvous"] == "${{ steps.rv.outputs.rendezvous }}"
    opener = next(s for s in res["steps"] if s.get("id") == "rv")
    assert opener["if"] == "steps.r.outputs.cross != ''" and xr.TOKEN_ENV in opener["env"]
    plat = wf["jobs"]["platform"]
    assert xr.TOKEN_ENV not in plat["env"] and plat["env"][xr.ADDRESS_ENV] == "${{ needs.resolve.outputs.rendezvous }}"
    holders = [s for j in wf["jobs"].values() for s in j.get("steps") or [] if xr.TOKEN_ENV in (s.get("env") or {})]
    assert sorted(s.get("name") or s.get("id") for s in holders) == [
        "Bring the leg up and run it (the clock starts at the first node)", "Close the rendezvous",
        "Hold the mesh (the clock starts at the first node)", "Open the rendezvous for a scene across runners"]
    close = next(s for s in wf["jobs"]["verdict"]["steps"] if s.get("name") == "Close the rendezvous")
    assert close["if"] == "always() && needs.resolve.outputs.rendezvous != ''"
    assert not any("${{" in str(s.get("run", "")) for s in holders)


# ─── the artifact mailbox on a leg (artifact_mailbox.py; fake_results.py) ────

def test_a_leg_whose_mailbox_cannot_be_read_is_an_error_naming_the_http_status_and_starts_no_clock(tmp_path):
    from fake_results import FakeResults
    svc = FakeResults()
    svc.fail("ListArtifacts", 401, times=10 ** 6)
    host, run, doc = leg(tmp_path, "android", "coordinator", lambda place: svc.mailbox(place, box="r1"),
                         peers_ready=False)
    bar = next(s for s in doc["steps"] if s["name"] == "barrier")
    assert bar["status"] == "error" and "cannot be read: ListArtifacts: HTTP 401" in bar["detail"]
    assert "node" not in host.calls and doc["mesh"]["started"] is None and doc["verdict"] == "error"


def test_a_leg_given_an_artifact_address_runs_its_role_with_it_and_keeps_one_mailbox(tmp_path, monkeypatch):
    from ciris_harness import artifact_mailbox as am
    from fake_results import ORIGIN, FakeResults
    svc = FakeResults()
    svc.mailbox("b", box="r1").put("r1/b/ready", {})
    monkeypatch.setattr(urllib.request, "urlopen", svc.open)
    monkeypatch.setenv(am.TOKEN_ENV, svc.token("job-android"))
    monkeypatch.setenv(am.URL_ENV, ORIGIN + "/")
    (tmp_path / "runs").mkdir(exist_ok=True)
    (tmp_path / "runs" / "call.yaml").write_text(yaml.safe_dump(SPEC), encoding="utf-8")
    cross = {"run": "r1", "coordinator": "a", "devices": {"a": "android", "b": "ios"}, "device": "a",
             "role": "coordinator", "mailbox": "artifacts"}
    cmd = FakeCommand()
    run = pl.LegRun(FakeHost(), pl.Leg("android", tmp_path / "w", tmp_path / "e"),
                    pl.Request(mode="scene", capture="stills", spec="runs/call.yaml", device="a", cross=cross),
                    tmp_path / "records", capped.MeshClock(capped.clamp(20)), root=tmp_path, command=cmd,
                    capture_dir=tmp_path / "capture", address={"artifacts": "r1"})
    doc = run.run()
    assert next(s for s in doc["steps"] if s["name"] == "barrier")["status"] == "pass"
    argv = cmd.argvs[0]
    assert argv[argv.index("--rendezvous") + 1] == "artifacts:r1"
    assert isinstance(run.rendezvous, am.ArtifactMailbox) and run.rendezvous.sender.startswith("a-")
    assert run._exchange() is run.rendezvous, "one mailbox for the leg: it counts the job's writes"
    assert len([n for n in svc.names() if ".a-" in n]) == 1, "one ready mark"
