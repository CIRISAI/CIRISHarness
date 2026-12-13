"""A dial across runners (issue #13 build step 6: D1-D3, D5, B18): resolve lays the devices over runners (apps on
their legs, `platform: api` nodes on mesh chunks of their own); each place waits at the barrier before its clock;
a node chunk boots one shipped node and plays its role; values travel between runners through the mailbox,
checked and recorded on both sides; each node's NAT facts are what the node said. Fakes: the mailbox
(MemoryRendezvous), the node (a fake NativeMesh), the planner, the host, the leg's subprocesses. Two real runners
behind two NATs have not been tried."""

from __future__ import annotations

import json
import re
import subprocess
import sys
import threading
import urllib.request
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from ciris_harness import capped
from ciris_harness import card_coordinator as cc
from ciris_harness import card_plan as cp
from ciris_harness import crossdial as xd
from ciris_harness import crossrun as xr
from ciris_harness import install as inst
from ciris_harness import platform_leg as pl
from ciris_harness import resolve as r
from ciris_harness import run_spec
from ciris_harness import verdict as v

from test_platform_leg import FakeCommand, FakeHost

READS = __import__("test_scene").READS
PINS = {"server": ("v0.6.7", "bbbb0067"), "client": ("0.6.9", "c" * 40)}
PY = sys.executable
PAIR = {"harness_run": 1, "dial": "nat_pair", "devices": {"a": {"platform": "api"}, "b": {"platform": "api"}},
        "suites": {
            "announce": {"cmd": f"{PY} -c \"import sys; open(sys.argv[1] + '/contact', 'w').write('code-' + sys.argv[2])\""
                                " {outputs} {device}", "format": "exit", "outputs": ["contact"]},
            "meet": {"cmd": f"{PY} -c \"import sys; assert open(sys.argv[1] + '/contact').read().startswith('code-')\""
                            " {inputs}", "format": "exit", "inputs": ["contact"], "needs": ["announce"]}},
        "nat": {"claim": "direct"}}


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("a test reached the network")
    monkeypatch.setattr(urllib.request, "urlopen", refuse)


@pytest.fixture()
def consumer(tmp_path, monkeypatch):
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(AssertionError("network")))
    (tmp_path / "runs").mkdir()
    (tmp_path / "ciris-harness.json").write_text(json.dumps({"harness": 2, "host": "CIRISAgent", "runs": "runs"}),
                                                 encoding="utf-8")
    (tmp_path / "runs" / "pair.yaml").write_text(yaml.safe_dump(PAIR), encoding="utf-8")
    return tmp_path


def go(consumer, spec="pair", secret=True, planner=None, probe=None, **inputs):
    """`probe`: what the resolve job's probe step found about the run's own artifacts ((ok, sentence)); None: it
    did not run."""
    env = {"GITHUB_SHA": "1" * 40, "GITHUB_RUN_ID": "77", "GITHUB_RUN_ATTEMPT": "1",
           xr.SET_ENV: "true" if secret else "false"}
    if probe is not None:
        env[xr.PROBE_ENV] = json.dumps({"ok": probe[0], "said": probe[1]})
    return r.resolve(r.inputs_from(json.dumps({"mode": "dial", "spec": spec, **inputs})), consumer, env=env,
                     reads=READS, pins=PINS, dial_planner=planner or (lambda doc: None))


def write(consumer, name, doc):
    (consumer / "runs" / f"{name}.yaml").write_text(yaml.safe_dump({"harness_run": 1, "dial": name, **doc}),
                                                    encoding="utf-8")
    return name


# ─── resolve ─────────────────────────────────────────────────────────────────

def test_two_nodes_get_a_runner_each_as_mesh_chunks(consumer, tmp_path):
    out = go(consumer)
    assert [(c["chunk"], c["cross"]["device"], c["cross"]["role"]) for c in out["mesh"]] == [
        ("node-a", "a", "coordinator"), ("node-b", "b", "worker")]
    assert out["mesh"][0]["cross"]["run"] == "77-1" and out["platform"] == [] and not out["unimplemented"]
    assert "dial across runners: {'a': 'node-a', 'b': 'node-b'} (coordinator a; no destinations" in r.summary(out)
    r.write_outputs(tmp_path / "o", out)
    assert json.loads(next(x[6:] for x in (tmp_path / "o").read_text(encoding="utf-8").splitlines()
                           if x.startswith("cross=")))["devices"] == {"a": "node-a", "b": "node-b"}


def test_an_app_and_a_node_meet_across_a_leg_and_a_chunk(consumer):
    name = write(consumer, "chat", {"devices": {"phone": {"platform": "android"}, "desk": {"platform": "api"}}})
    out = go(consumer, spec=name, platforms="android")
    assert out["platform"][0]["cross"]["device"] == "phone" and out["mesh"][0]["chunk"] == "node-desk"
    assert {out["platform"][0]["cross"]["role"], out["mesh"][0]["cross"]["role"]} == {"coordinator", "worker"}


def test_without_a_mailbox_it_is_unimplemented_saying_why_and_naming_the_secret(consumer):
    out = go(consumer, secret=False, probe=(False, "ListArtifacts: HTTP 404 (no handler)"))
    said = [u for u in out["unimplemented"] if "mode dial across runners" in u]
    assert len(said) == 1 and "ListArtifacts: HTTP 404 (no handler)" in said[0] and xr.TOKEN_ENV in said[0]
    assert not any("cross" in c for c in out["mesh"]) and out["mailbox"]["kind"] is None
    assert any(xr.TOKEN_ENV in u for u in go(consumer, secret=False)["unimplemented"]), "nor when no probe ran"


def test_with_the_run_s_own_artifacts_a_dial_across_runners_needs_no_secret(consumer, tmp_path):
    out = go(consumer, secret=False, probe=(True, "the results service answered ListArtifacts (1 artifact(s))"))
    assert out["unimplemented"] == [] and [c["chunk"] for c in out["mesh"]] == ["node-a", "node-b"]
    assert {c["cross"]["mailbox"] for c in out["mesh"]} == {"artifacts"}, "each place's record names the mailbox"
    assert out["mailbox"]["kind"] == "artifacts" and "the job's own credential" in out["mailbox"]["why"]
    f = tmp_path / "o"
    r.write_outputs(f, out)
    assert "mailbox=artifacts\n" in f.read_text(encoding="utf-8")
    assert "- mailbox: artifacts: the run's own artifacts" in r.summary(out)
    assert r.record(out, None, {})["resolved"]["mailbox"]["kind"] == "artifacts"


def test_the_issue_is_only_the_fallback(consumer, tmp_path):
    out = go(consumer, secret=True, probe=(True, "ok"))
    assert out["mailbox"]["kind"] == "artifacts", "the secret is set, and the artifacts still come first"
    out = go(consumer, secret=True, probe=(False, "ListArtifacts: HTTP 503 after 3 attempt(s); gave up (x)"))
    assert out["mailbox"]["kind"] == "issue" and "HTTP 503" in out["mailbox"]["why"] and out["unimplemented"] == []
    assert {c["cross"]["mailbox"] for c in out["mesh"]} == {"issue"}
    f = tmp_path / "o"
    r.write_outputs(f, out)
    assert "mailbox=issue\n" in f.read_text(encoding="utf-8")


def test_a_run_that_is_not_across_runners_names_no_mailbox(consumer, tmp_path):
    out = go(consumer, topology="pair", probe=(True, "ok"))
    f = tmp_path / "o"
    r.write_outputs(f, out)
    assert out["mailbox"] is None and "mailbox=\n" in f.read_text(encoding="utf-8")


@pytest.mark.parametrize("doc, platforms, want", [
    ({"devices": {"a": {"platform": "linux"}, "b": {"platform": "linux"}}}, "linux", "two devices on one leg"),
    ({"devices": {"a": {"platform": "ios"}, "b": {"platform": "api"}}}, "none", "{'a': 'ios'} run on platforms this run has"),
    ({"devices": {"a": {"platform": "api"}, "b": {"platform": "api"}}}, "linux", "leg(s) ['linux'] run no device"),
    ({"devices": {"a": {"platform": "api", "destination": "new_id"}, "b": {"platform": "api"}}}, "none",
     "names a destination for every device"),
    ({"devices": {"a": {}, "b": {"platform": "api"}}}, "none", "name no `platform`"),
])
def test_what_cannot_be_laid_over_runners_is_refused_by_name(consumer, doc, platforms, want):
    with pytest.raises(r.ResolveFailure, match=re.escape(want)):
        go(consumer, spec=write(consumer, "bad", doc), platforms=platforms)


def test_a_dial_the_cards_cannot_plan_is_refused_before_anything_starts(consumer):
    name = write(consumer, "carded", {"devices": {"a": {"platform": "api", "destination": "new_id"},
                                                  "b": {"platform": "api", "destination": "new_id"}}})

    def planner(doc):
        raise cp.PlanError("no start in mode node")
    with pytest.raises(r.ResolveFailure, match="the cards cannot plan it: no start in mode node"):
        go(consumer, spec=name, planner=planner)
    assert go(consumer, spec=name)["mesh"][0]["cross"]["plan"] is True


def test_a_dial_with_a_topology_stays_the_one_runner_mesh(consumer):
    name = write(consumer, "local", {"topology": "pair", "devices": {"a": {"platform": "api"}}})
    out = go(consumer, spec=name)
    assert out["dial"] is None and len(out["mesh"]) == 1 and "cross" not in out["mesh"][0]


@pytest.mark.parametrize("patch, want", [
    ({"nat": {"claim": "fast"}}, "`nat` is {claim: direct}"),
    ({"suites": {"s": {"cmd": "x", "format": "exit", "outputs": ["api_token"]}}}, "named like secrets"),
    ({"suites": {"s": {"cmd": "x", "format": "exit", "inputs": ["Contact"]}}}, "a list of lower-case names"),
])
def test_the_spec_s_new_members_are_checked(patch, want):
    with pytest.raises(run_spec.SpecError, match=re.escape(want)):
        run_spec.validate({**PAIR, **patch})


# ─── values between runners ──────────────────────────────────────────────────

@pytest.mark.parametrize("name, value, want", [
    ("contact", "Bearer abcdefghijklmnopqrst", "looks like a secret"),
    ("contact", "x" * (xd.VALUE_MAX + 1), "more than"),
    ("contact", "a\x00b", "control character"),
    ("room_token", "r1", "named like a secret"),
    ("Room", "r1", "not a lower-case name"),
])
def test_a_value_that_may_not_travel_is_refused_by_name(name, value, want):
    assert want in (xd.check_value(name, value) or "")
    assert xd.check_value("contact", "ciris:node:5f2a9c1e0b7d") is None


def test_values_are_published_and_collected_by_name_from_every_other_device(tmp_path, places):
    (tmp_path / "out").mkdir()
    (tmp_path / "out" / "contact").write_text("code-a\n", encoding="utf-8")
    (tmp_path / "out" / "room").write_text("Bearer abcdefghijklmnopqrst", encoding="utf-8")
    done, bad = xd.publish(places("a"), "r", "a", tmp_path / "out", ["contact", "room", "missing"])
    assert done == {"contact": "code-a"} and len(bad) == 2 and "looks like a secret" in bad[0] + bad[1]
    got, missing = xd.collect(places("b"), "r", ["contact", "room"], ["a", "b"], "b", tmp_path / "in", 0.05,
                              poll_s=0.01)
    assert got == {"contact": {"a": "code-a"}} and missing == ["room"]
    assert (tmp_path / "in" / "contact").read_text() == "code-a" == (tmp_path / "in" / "contact.a").read_text()


# ─── NAT facts ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize("count, log, link, verdict", [
    (1, None, "direct", "pass"),
    (0, None, "relayed", "fail"),
    (None, "x\nmesh: direct link ESTABLISHED with b\n", "direct", "pass"),
    (None, "mesh: link to b stays on the relay\n", "relayed", "fail"),
    (None, None, "unknown", "unimplemented"),
])
def test_the_direct_claim_is_what_the_node_itself_said(tmp_path, count, log, link, verdict):
    lp = None
    if log is not None:
        lp = tmp_path / "node.log"
        lp.write_text(log, encoding="utf-8")
    f = xd.nat_facts("a", "http://n", log_path=lp, reader=lambda url, tok: count)
    assert f["link"] == link
    assert xd.nat_row([f], "direct")["verdict"] == verdict
    assert xd.nat_row([f], None) is None


# ─── a node chunk ────────────────────────────────────────────────────────────

class FakeNode:
    def __init__(self, name, work):
        self.name, self.url, self.token = name, f"http://127.0.0.1:9{len(name)}01", f"tok-{name}-0123456789"
        self.log_path = work / "nodes" / name / "node.log"
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self.log_path.write_text("boot\n", encoding="utf-8")


class FakeMesh:
    made: list = []

    def __init__(self, binary, work, clock, ports, state=None, env=None, on_first_start=None):
        self.work, self.clock, self.on_first_start, self.nodes, self.shipped = Path(work), clock, on_first_start, {}, None
        FakeMesh.made.append(self)

    def add(self, spec, claim=None, shipped=False):
        self.clock.start()
        self.shipped = shipped
        n = FakeNode(spec["id"], self.work)
        self.nodes[spec["id"]] = n
        return n

    def write_state(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{}", encoding="utf-8")
        return path

    def state_doc(self):
        return {"nodes": {k: {"url": n.url} for k, n in self.nodes.items()}}

    def stop_all(self):
        pass


def installer(*a, **k):
    return {"server": inst.Installed("server", inst.LOCAL, "0.6.8", "/bin/true")}


def chunk_for(spec, device, role, plan=False):
    cross = {"run": "r1", "coordinator": "a", "devices": {d: f"node-{d}" for d in spec["devices"]}, "plan": plan,
             "device": device, "role": role}
    return {"chunk": f"node-{device}", "mode": "dial", "spec": "runs/pair.yaml", "cross": cross}


def run_chunk(tmp_path, spec, device, role, rv, **kw):
    work = tmp_path / f"work-{device}"
    kw.setdefault("nat_reader", lambda url, tok: 1)
    return xd.node_chunk(chunk_for(spec, device, role, kw.pop("plan", False)), spec,
                         capped.MeshClock(capped.clamp(20)), work, tmp_path, {}, installer, rendezvous=rv,
                         mesh_factory=FakeMesh, **kw)


def test_two_node_chunks_meet_through_the_mailbox_and_trade_their_contacts(tmp_path, places):
    got = {}
    threads = [threading.Thread(target=lambda d=d, role=role: got.update({d: run_chunk(tmp_path, PAIR, d, role,
                                                                                         places(d))}))
               for d, role in (("a", "coordinator"), ("b", "worker"))]
    [t.start() for t in threads]
    [t.join(60) for t in threads]
    for d, other in (("a", "b"), ("b", "a")):
        doc = got[d]
        assert doc["verdict"] == "pass", doc["failure"]
        assert [x["name"] for x in doc["rows"]][:2] == ["barrier", "node"]
        assert doc["exchange"]["announce"]["published"] == {"contact": f"code-{d}"}
        assert doc["exchange"]["meet"]["consumed"] == {"contact": {other: f"code-{other}"}}
        assert doc["nat"][0]["link"] == "direct" and doc["rows"][-1]["name"] == "nat"
        assert doc["mailbox"] in ("artifacts", "MemoryRendezvous"), "the record names the mailbox it used"
    assert all(m.shipped for m in FakeMesh.made[-2:]), "a node across runners starts as a shipped install"


def test_a_peer_that_never_comes_is_an_error_and_boots_no_node(tmp_path, places):
    FakeMesh.made.clear()
    doc = run_chunk(tmp_path, PAIR, "a", "coordinator", places("a"), barrier_s=0.05)
    assert doc["verdict"] == "error" and "['b'] not ready" in doc["failure"] and FakeMesh.made == []


def test_an_input_nobody_published_is_an_error_naming_it(tmp_path, monkeypatch, places):
    monkeypatch.setattr(xd, "INPUT_WAIT_S", 0.05)
    places("b").put("r1/b/ready", {})
    doc = run_chunk(tmp_path, PAIR, "a", "coordinator", places("a"))
    meet = next(s for s in doc["suites"] if s["suite"] == "meet")
    assert doc["verdict"] == "error" and "input(s) ['contact'] were never published" in meet["why"]


def test_a_node_that_reports_no_direct_link_fails_the_claim(tmp_path, places):
    places("b").put("r1/b/ready", {})
    places("b").put("r1/value/contact/b", {"value": "code-b"})
    doc = run_chunk(tmp_path, PAIR, "a", "coordinator", places("a"), nat_reader=lambda url, tok: 0)
    assert doc["verdict"] == "fail" and "a node reports no direct link" in doc["failure"]


def test_a_carded_dial_has_the_node_coordinate_through_remote_executors(tmp_path):
    rv = cc.MemoryRendezvous()
    rv.put("r1/b/ready", {})
    spec = {**PAIR, "suites": {}, "nat": None}
    seen = {}

    class Coord:
        def __init__(self, ex):
            seen.update(ex)

        def run(self, steps):
            return SimpleNamespace(ok=True, failure=None, steps=[{"n": 1}], observations={})
    plan = SimpleNamespace(steps=[cp.Step(1, "CSD-083", "press", "go", device="a")], texts={"a": {"username": "u"}})
    doc = run_chunk(tmp_path, spec, "a", "coordinator", rv, plan=True, planner=lambda d: plan, coordinator=Coord)
    assert doc["verdict"] == "pass" and isinstance(seen["b"], cc.RemoteExecutor) and seen["a"].texts["username"] == "u"
    assert seen["a"]._token == "tok-a-0123456789"


def test_a_worker_node_that_is_never_stopped_is_an_error(tmp_path):
    rv = cc.MemoryRendezvous()
    rv.put("r1/a/ready", {})
    spec = {**PAIR, "suites": {}, "nat": None}

    class W:
        def __init__(self, *a, executor=None):
            self.executor = executor

        def serve(self, idle_timeout):
            return False
    doc = run_chunk(tmp_path, spec, "b", "worker", rv, plan=True,
                    planner=lambda d: SimpleNamespace(steps=[], texts={}), worker_factory=W)
    assert doc["verdict"] == "error" and "never said stop" in doc["failure"]


def test_the_mesh_job_hands_a_cross_chunk_to_the_node_body(tmp_path, monkeypatch):
    from ciris_harness import mesh
    called = {}
    monkeypatch.setattr(xd, "node_chunk", lambda chunk, *a, **k: called.update(chunk=chunk) or {"verdict": "pass"})
    (tmp_path / "runs").mkdir()
    (tmp_path / "runs" / "pair.yaml").write_text(yaml.safe_dump(PAIR), encoding="utf-8")
    out = mesh.native_provider(chunk_for(PAIR, "a", "coordinator"), capped.MeshClock(capped.clamp(20)),
                               tmp_path / "w", root=tmp_path, env={}, installer=installer)
    assert out == {"verdict": "pass"} and called["chunk"]["cross"]["device"] == "a"


# ─── the legs ────────────────────────────────────────────────────────────────

class ExchangeCommand(FakeCommand):
    """A leg suite's process, faked: writes `contact` into the {outputs} dir it was given."""

    def __call__(self, argv, cwd, limit, log, env=None):
        for a in argv:
            if a.endswith("/out"):
                Path(a).mkdir(parents=True, exist_ok=True)
                (Path(a) / "contact").write_text("code-phone", encoding="utf-8")
        return super().__call__(argv, cwd, limit, log, env)


def leg(tmp_path, cross, suites=None, rv=None, cmd=None, nat=None, reader=None):
    (tmp_path / "runs").mkdir(exist_ok=True)
    spec = {"harness_run": 1, "dial": "chat", "devices": {"phone": {"platform": "android"},
                                                         "desk": {"platform": "api"}}}
    if nat:
        spec["nat"] = nat
    (tmp_path / "runs" / "chat.yaml").write_text(yaml.safe_dump(spec), encoding="utf-8")
    req = pl.Request(mode="dial", spec="runs/chat.yaml", device="phone", cross=cross, suites=suites or {})
    rv = rv or cc.MemoryRendezvous()
    rv.put("r1/desk/ready", {})
    run = pl.LegRun(FakeHost(), pl.Leg("android", tmp_path / "w", tmp_path / "e"), req, tmp_path / "records",
                    capped.MeshClock(capped.clamp(20)), root=tmp_path, command=cmd or FakeCommand(),
                    rendezvous=rv, address={"repo": "o/r", "issue": 5}, nat_reader=reader)
    return run.run(), rv


CROSS = {"run": "r1", "coordinator": "phone", "devices": {"phone": "android", "desk": "node-desk"}, "plan": True,
         "device": "phone", "role": "coordinator"}


def test_a_dial_on_a_leg_without_a_place_across_runners_is_unimplemented(tmp_path):
    doc, _ = leg(tmp_path, {})
    assert doc["verdict"] == "unimplemented" and "resolve planned no mailbox for this run" in doc["failure"]


def test_the_coordinator_leg_runs_the_dial_with_the_others_remote(tmp_path):
    cmd = FakeCommand()
    doc, _ = leg(tmp_path, CROSS, cmd=cmd)
    argv = cmd.argvs[0]
    assert argv[2:5] == ["ciris_harness", "dial", "run"] and argv[argv.index("--rendezvous") + 1] == "github:o/r#5"
    devices = json.loads(Path(argv[argv.index("--devices") + 1]).read_text(encoding="utf-8"))
    assert devices["desk"] == {"remote": True} and devices["phone"]["test_url"] == "http://127.0.0.1:9091"
    assert json.loads(Path(argv[5]).read_text(encoding="utf-8"))["dial"] == "chat"
    assert [s["name"] for s in doc["steps"]][:3] == ["boot", "install", "barrier"] and doc["verdict"] == "pass"


def test_a_worker_leg_serves_its_steps(tmp_path):
    cmd = FakeCommand()
    doc, _ = leg(tmp_path, {**CROSS, "coordinator": "desk", "role": "worker"}, cmd=cmd)
    assert cmd.argvs[0][2:4] == ["ciris_harness", "worker"] and "dial (worker)" in doc["board"]


def test_a_leg_with_no_plan_trades_values_through_its_suites(tmp_path):
    rv = cc.MemoryRendezvous()
    rv.put("r1/value/contact/desk", {"value": "code-desk"})
    suites = {"announce": {"cmd": "{python} x {outputs}", "legs": "all", "format": "exit", "outputs": ["contact"]},
              "meet": {"cmd": "{python} y {inputs}", "legs": "all", "format": "exit", "inputs": ["contact"],
                       "needs": ["announce"]}}
    doc, rv = leg(tmp_path, {**CROSS, "plan": False}, suites=suites, rv=rv, cmd=ExchangeCommand())
    rows = {m["name"]: m for m in doc["mode"]}
    assert rows["suite announce"]["published"] == {"contact": "code-phone"}
    assert rows["suite meet"]["consumed"] == {"contact": {"desk": "code-desk"}} and doc["verdict"] == "pass"
    assert rv.get("r1/value/contact/phone", 0)["value"] == "code-phone"


def test_a_leg_records_what_its_node_said_about_its_links(tmp_path):
    doc, _ = leg(tmp_path, {**CROSS, "plan": False}, nat={"claim": "direct"}, reader=lambda url, tok: None)
    row = next(m for m in doc["mode"] if m["name"] == "nat")
    assert row["verdict"] == "unimplemented" and row["facts"][0]["direct_links"] is None


# ─── the verdict ─────────────────────────────────────────────────────────────

def test_a_planned_node_chunk_with_no_record_is_an_error_by_name(tmp_path):
    d = tmp_path / "harness-records-mesh-0"
    d.mkdir()
    (d / "mesh-node-a.json").write_text(json.dumps({"command": "mesh", "verdict": "pass",
                                                     "chunk": {"chunk": "node-a"}}), encoding="utf-8")
    plan = json.dumps([{"chunk": "node-a", "cross": {"device": "a"}}, {"chunk": "node-b", "cross": {"device": "b"}}])
    got = v.merge(tmp_path, {"resolve": "success", "mesh": "failure", "platform": "skipped"},
                  {"mesh": plan, "platform": "[]"})
    assert got["verdict"] == "error" and "(chunk node-b): error (resolve planned the node chunk node-b" in got["why"]


# ─── the agent's examples ────────────────────────────────────────────────────

EX = Path(__file__).resolve().parents[1] / "examples" / "agent"


@pytest.mark.parametrize("spec, platforms, chunks, legs", [
    ("cross_nat_pair", "none", ["node-a", "node-b"], []),
    ("linux_android_chat", "linux android", [], ["linux", "android"]),
])
def test_the_agent_s_examples_resolve_across_runners(consumer, spec, platforms, chunks, legs):
    doc = yaml.safe_load((EX / f"{spec}.yaml").read_text(encoding="utf-8"))
    doc["components"]["agent"] = "none"                    # the fake reads know no agent release
    (consumer / "runs" / f"{spec}.yaml").write_text(yaml.safe_dump(doc), encoding="utf-8")
    out = go(consumer, spec=spec, platforms=platforms)
    assert [c["chunk"] for c in out["mesh"]] == chunks and [p["platform"] for p in out["platform"]] == legs
    assert out["joint"] and not out["unimplemented"]


def test_the_agent_s_cross_nat_caller_uses_known_inputs_and_passes_no_secret():
    """Two nodes on two runners, and the caller grants `contents: read` and passes nothing: the mailbox is the
    run's own artifacts."""
    wf = yaml.safe_load((Path(__file__).resolve().parents[1] / ".github" / "workflows" / "harness.yml").read_text())
    text = (EX / "cross-nat-pair-caller.yml").read_text(encoding="utf-8")
    (job,) = yaml.safe_load(text)["jobs"].values()
    assert job["permissions"] == {"contents": "read"} and set(job["with"]) <= set(wf[True]["workflow_call"]["inputs"])
    assert "secrets" not in job and "secrets." not in text
    assert wf[True]["workflow_call"]["secrets"][xr.TOKEN_ENV] == {"required": False}, "the fallback stays optional"
    assert job["uses"].endswith(f"@v{__import__('ciris_harness').__version__}")


# ─── a mailbox that stops answering (the artifact mailbox; fake_results.py) ──

def test_a_mailbox_that_refuses_the_credential_is_an_error_naming_the_status_and_boots_no_node(tmp_path):
    from fake_results import FakeResults
    svc = FakeResults()
    FakeMesh.made.clear()
    svc.fail("ListArtifacts", 403, times=10 ** 6)
    doc = run_chunk(tmp_path, PAIR, "a", "coordinator", svc.mailbox("a", box="r1"))
    assert doc["verdict"] == "error" and doc["rows"][0]["name"] == "barrier" and FakeMesh.made == []
    assert "cannot be read: ListArtifacts: HTTP 403" in doc["failure"]


def test_a_mailbox_that_stops_mid_run_is_an_error_row_by_name_and_the_node_is_still_stopped(tmp_path, monkeypatch):
    from fake_results import FakeResults
    svc = FakeResults()
    svc.mailbox("b", box="r1").put("r1/b/ready", {})
    rv = svc.mailbox("a", box="r1")
    real = rv.put

    def put(key, doc):
        if "/value/" in key:
            svc.fail("CreateArtifact", 401, times=10 ** 6)
        return real(key, doc)
    rv.put = put
    monkeypatch.setattr(xd, "INPUT_WAIT_S", 0.05)
    doc = run_chunk(tmp_path, PAIR, "a", "coordinator", rv)
    announce = next(s for s in doc["suites"] if s["suite"] == "announce")
    assert doc["verdict"] == "error" and announce["verdict"] == "error"
    assert "output contact: not published" in announce["why"] and "CreateArtifact: HTTP 401" in announce["why"]


def test_values_that_cannot_be_read_are_missing_and_say_why(tmp_path):
    from fake_results import FakeResults
    svc = FakeResults()
    svc.fail("ListArtifacts", 404, times=10 ** 6)
    got, missing = xd.collect(svc.mailbox("b", box="r1"), "r", ["contact"], ["a", "b"], "b", tmp_path / "in", 30,
                              poll_s=0.01)
    assert got == {} and len(missing) == 1 and missing[0].startswith("contact (") and "HTTP 404" in missing[0]


def test_a_node_chunk_takes_the_artifact_mailbox_from_its_address_and_says_when_the_credential_is_missing(tmp_path):
    env = {xr.ADDRESS_ENV: json.dumps({"artifacts": "77-1"})}
    doc = xd.node_chunk(chunk_for(PAIR, "a", "coordinator"), PAIR, capped.MeshClock(capped.clamp(20)),
                        tmp_path / "w", tmp_path, env, installer, mesh_factory=FakeMesh)
    assert doc["verdict"] == "error" and doc["rows"][0]["name"] == "mailbox"
    assert "was not given ACTIONS_RUNTIME_TOKEN" in doc["failure"] and "runtime-env action" in doc["failure"]
