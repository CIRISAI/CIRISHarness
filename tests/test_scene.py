"""Mode `scene` (#4 item 3): beats cut from the cards' plan (never reordered), pace and waits held and counted against
the cap, content checked, media fetched by URL and sha256 before the clock, display names through the host's
optional part. Fakes: the card planner (a dial plan of cp.Steps, as card_dial.resolve returns), the executors,
the media fetch, the host parts. The real planner over real cards runs only in a consumer (CIRISClient)."""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import urllib.request
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from ciris_harness import ab
from ciris_harness import capped
from ciris_harness import capture as cap
from ciris_harness import card_plan as cp
from ciris_harness import components as c
from ciris_harness import harness_ports as ports
from ciris_harness import platform_leg as pl
from ciris_harness import resolve as r
from ciris_harness import run_spec
from ciris_harness import scene

from test_platform_leg import FakeCommand, FakeHost

DATA = b"\x89PNG avatar"
SHA = hashlib.sha256(DATA).hexdigest()
SPEC = {"harness_run": 1, "scene": "meet",
        "devices": {"a": {"platform": "android", "destination": "new_id", "answers": {"visible": False},
                          "display_name": "Maya"}},
        "content": {"person_name": "Maya Okafor"}, "pace": {"step_s": 1.0, "beat_s": 2.0},
        "media": [{"name": "avatar", "url": "https://media.example/a.png", "sha256": SHA, "media_type": "image/png",
                   "device": "a"}],
        "beats": [{"name": "opens", "device": "a", "through": "welcome_next"}, {"name": "hold", "wait": 3},
                  {"name": "done", "device": "a", "to": "new_id"}],
        "stills": [{"name": "opened", "device": "a", "after": 2}]}


def steps_for(*rows):
    """(device, kind, inst) rows to numbered cp.Steps."""
    return [cp.Step(i, "CSD-083", k, f"{k} {inst}", inst=inst, device=d) for i, (d, k, inst) in enumerate(rows, 1)]


PLAN = steps_for(("a", "press", "start"), ("a", "press", "welcome_next"), ("a", "edit", "name_field"),
                 ("a", "press", "apply"), ("a", "signout", None))


def planner(steps=PLAN, fail=None):
    def go(doc):
        if fail:
            raise cp.PlanError(fail)
        assert doc["texts"] == SPEC["content"] or "texts" in doc
        return SimpleNamespace(steps=[cp.Step(**{**s.__dict__}) for s in steps],
                               devices={d: {"platform": b["platform"]} for d, b in doc["devices"].items()},
                               texts={d: {} for d in doc["devices"]})
    return go


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    ports.reset()

    def refuse(*a, **k):
        raise AssertionError("a test reached the network")
    monkeypatch.setattr(urllib.request, "urlopen", refuse)
    monkeypatch.setattr(subprocess, "run", refuse)
    yield
    ports.reset()


# ─── the spec ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("patch, want", [
    ({"beats": None}, "a scene names its `beats`"),
    ({"beats": [{"name": "x", "device": "a", "through": "y", "camera": 1}]}, "unknown member(s) ['camera']"),
    ({"beats": [{"name": "end", "wait": 1}]}, "a lower-case id other than `end`"),
    ({"beats": [{"name": "x", "wait": 1}, {"name": "x", "wait": 2}]}, "the beat 'x' is named twice"),
    ({"beats": [{"name": "x", "device": "a", "through": "y", "to": "new_id"}]}, "exactly one of"),
    ({"beats": [{"name": "x", "wait": 0}]}, "`wait` is seconds above 0 and at most 120"),
    ({"beats": [{"name": "x", "wait": 121}]}, "`wait` is seconds above 0"),
    ({"beats": [{"name": "x", "wait": 2, "device": "a"}]}, "a wait is on no device"),
    ({"beats": [{"name": "x", "device": "z", "to": "new_id"}]}, "device 'z' is not one of the spec's devices"),
    ({"pace": {"step_s": 31}}, "pace.step_s is seconds from 0 to 30"),
    ({"pace": {"fps": 2}}, "`pace` is {step_s, beat_s, end_s}"),
    ({"content": {"Name": "x"}}, "is not a lower-case text name"),
    ({"content": {"name": "x" * 2001}}, "at most 2000 characters"),
    ({"content": {"name": "a\x07b"}}, "content.name has a control character"),
    ({"media": [{**SPEC["media"][0], "url": "http://media.example/a.png"}]}, "`url` is https://"),
    ({"media": [{**SPEC["media"][0], "sha256": "abc"}]}, "`sha256` is 64 lower-case hex"),
    ({"media": [SPEC["media"][0], SPEC["media"][0]]}, "`name` is a lower-case id, once"),
    ({"media": [{**SPEC["media"][0], "device": "z"}]}, "device 'z' is not one of the spec's devices"),
    ({"media": [{**SPEC["media"][0], "media_type": "png"}]}, "`media_type` is type/subtype"),
    ({"media": [{**SPEC["media"][0], "colour": 1}]}, "unknown member(s) ['colour']"),
    ({"media": [dict(SPEC["media"][0], name=f"m{i}") for i in range(21)]}, "at most 20"),
])
def test_each_scene_member_is_refused_by_name_when_malformed(patch, want):
    doc = {**SPEC, **patch}
    if patch.get("beats") is None and "beats" in patch:
        del doc["beats"]
    with pytest.raises(run_spec.SpecError, match=re.escape(want)):
        run_spec.validate(doc)


def test_the_example_scene_validates_and_no_scene_key_is_merely_admitted():
    assert run_spec.validate(dict(SPEC)) and not run_spec.unused(SPEC)


# ─── the plan ────────────────────────────────────────────────────────────────

def test_beats_cut_the_cards_plan_and_the_rest_is_the_end_beat():
    sp = scene.plan(SPEC, planner())
    got = [(b.name, b.kind, b.first, b.last, b.steps) for b in sp.beats]
    assert got == [("opens", "through", 1, 2, 2), ("hold", "wait", None, None, 0), ("done", "to", 3, 4, 2),
                   ("end", "end", 5, 5, 1)]
    assert sp.holds_s() == 5 * 1.0 + 3 * 2.0 + 3
    assert "beat opens (a through welcome_next): steps 1-2" in sp.lines()


@pytest.mark.parametrize("beats, want", [
    ([{"name": "x", "device": "a", "through": "nope"}],
     "beat x: 'nope' is not a step of a's plan to new_id (its steps act on ['apply', 'name_field', 'start', "
     "'welcome_next'])"),
    ([{"name": "x", "device": "a", "through": "apply"}, {"name": "y", "device": "a", "through": "start"}],
     "beat y: a's step on 'start' comes before the previous beat's cut; a scene does not reorder the cards"),
    ([{"name": "x", "device": "a", "to": "add_device"}], "beat x: a is taken to 'new_id', not 'add_device'"),
])
def test_a_beat_the_cards_cannot_give_is_refused_by_name(beats, want):
    with pytest.raises(scene.SceneError, match=re.escape(want)):
        scene.plan({**SPEC, "beats": beats}, planner())


def test_a_plan_error_of_the_cards_is_a_scene_error():
    with pytest.raises(scene.SceneError, match="the cards cannot plan its devices: no start in mode"):
        scene.plan(SPEC, planner(fail="no start in mode x"))


def test_holds_that_reach_the_cap_are_refused():
    sp = scene.plan({**SPEC, "pace": {"step_s": 30, "beat_s": 30}}, planner())
    assert scene.fit_problems(sp, 20) == []
    assert scene.fit_problems(sp, 4) == ["scene meet: its pace and waits alone hold 243 s, not less than the mesh's "
                                         "4 min"]
    many = steps_for(*[("a", "press", f"s{i}") for i in range(60)])
    sp = scene.plan({**SPEC, "beats": [{"name": "x", "wait": 1}], "pace": {"step_s": 30}}, planner(many))
    assert "its pace and waits alone hold 1801 s, not less than the mesh's 20 min" in scene.fit_problems(sp, 20)[0]


# ─── resolve ─────────────────────────────────────────────────────────────────

READS = c.Reads(tags=lambda repo: [("v0.6.7", "bbbb0067")], is_release=lambda repo, t: t == "v0.6.7",
                latest=lambda repo: "v0.6.7", commit=lambda repo, ref: "e" * 40, pypi=lambda n, v: None,
                fetch=lambda u: b"")
PINS = {"server": ("v0.6.7", "bbbb0067"), "client": ("0.6.9", "c" * 40)}


@pytest.fixture()
def consumer(tmp_path):
    (tmp_path / "runs").mkdir()
    (tmp_path / "ciris-harness.json").write_text(json.dumps({"harness": 2, "host": "CIRISClient", "runs": "runs"}),
                                                 encoding="utf-8")
    (tmp_path / "runs" / "meet.yaml").write_text(yaml.safe_dump(SPEC), encoding="utf-8")
    return tmp_path


def go(consumer, spec="meet", steps=PLAN, **inputs):
    return r.resolve(r.inputs_from(json.dumps({"mode": "scene", "spec": spec, **inputs})), consumer,
                     env={"GITHUB_SHA": "1" * 40}, reads=READS, pins=PINS, scene_planner=planner(steps))


def test_a_scene_on_its_device_s_leg_resolves_and_says_its_beats(consumer):
    out = go(consumer, platforms="android")
    assert out["scene"]["steps"] == 5 and out["scene"]["holds_s"] == 14.0 and not out["unimplemented"]
    assert out["platform"][0]["mode"] == "scene" and "- scene `meet`: 5 steps" in r.summary(out)


def test_where_a_scene_cannot_run_is_unimplemented_by_name(consumer):
    assert any("a scene drives apps, on platform legs" in u for u in go(consumer)["unimplemented"])
    two = {**SPEC, "devices": {**SPEC["devices"], "b": {"platform": "ios", "destination": "add_device", "of": "a",
                                                         "answers": {"visible": False}}},
           "beats": SPEC["beats"] + [{"name": "joins", "device": "b", "to": "add_device"}]}
    (consumer / "runs" / "two.yaml").write_text(yaml.safe_dump(two), encoding="utf-8")
    steps = PLAN[:4] + steps_for(("b", "press", "join"))[0:1]
    steps[-1].n = 5
    out = go(consumer, spec="two", steps=steps, platforms="android ios")
    assert any("mode scene across runners (its beats drive ['a', 'b']): unimplemented: a run across runners "
               "needs a mailbox, and this run has none" in u for u in out["unimplemented"])


def test_a_scene_resolve_refuses_by_name(consumer):
    with pytest.raises(r.ResolveFailure, match="mode scene: leg linux: no device of the run spec is on linux"):
        go(consumer, platforms="linux")
    (consumer / "runs" / "bad.yaml").write_text(yaml.safe_dump({**SPEC, "beats": [
        {"name": "x", "device": "a", "through": "nope"}]}), encoding="utf-8")
    with pytest.raises(r.ResolveFailure, match="beat x: 'nope' is not a step"):
        go(consumer, spec="bad", platforms="android")
    (consumer / "runs" / "slow.yaml").write_text(yaml.safe_dump({**SPEC, "pace": {"step_s": 30, "beat_s": 30}}),
                                                 encoding="utf-8")
    with pytest.raises(r.ResolveFailure, match="its pace and waits alone hold"):
        go(consumer, spec="slow", platforms="android", duration_minutes=4)
    (consumer / "runs" / "plain.yaml").write_text(yaml.safe_dump({"harness_run": 1, "run": "plain"}),
                                                  encoding="utf-8")
    with pytest.raises(r.ResolveFailure, match="mode scene needs a run spec named with `scene:`"):
        go(consumer, spec="plain", platforms="android")


# ─── media ───────────────────────────────────────────────────────────────────

def test_media_is_fetched_and_its_sha256_checked_and_kept(tmp_path):
    calls = []

    def fetch(url, limit):
        calls.append(url)
        return DATA
    rows = scene.fetch_media(SPEC, tmp_path, fetch)
    assert rows[0]["status"] == "pass" and (tmp_path / "avatar").read_bytes() == DATA
    rows = scene.fetch_media(SPEC, tmp_path, fetch)
    assert len(calls) == 1 and rows[0]["why"] == "already fetched, sha256 checked"


@pytest.mark.parametrize("fetch, want", [
    (lambda u, n: b"other bytes", "sha256 "),
    (lambda u, n: (_ for _ in ()).throw(OSError("no route")), "fetch failed: OSError: no route"),
    (lambda u, n: b"x" * (n + 1), "larger than"),
])
def test_media_that_cannot_be_trusted_is_an_error_naming_the_entry(tmp_path, monkeypatch, fetch, want):
    monkeypatch.setattr(scene, "MEDIA_MAX_BYTES", 64)
    (row,) = scene.fetch_media(SPEC, tmp_path, fetch)
    assert row["status"] == "error" and want in row["why"] and not (tmp_path / "avatar").exists()


def test_media_is_handed_to_its_device_through_inject_file_or_named(tmp_path):
    rows = scene.fetch_media(SPEC, tmp_path, lambda u, n: DATA)
    got = []
    screen = SimpleNamespace(inject_file=lambda name, mt, data, target="files": got.append((name, mt, data, target)))
    assert scene.hand_media(SPEC, rows, {"a": screen})[0]["status"] == "pass"
    assert got == [("avatar", "image/png", DATA, "files")]
    (row,) = scene.hand_media(SPEC, rows, {"a": object()})
    assert row["status"] == "unimplemented" and "has no inject_file" in row["why"]


# ─── display names ───────────────────────────────────────────────────────────

def test_display_names_go_through_the_host_s_part_or_are_unimplemented_by_name():
    screens = {"a": object()}
    got = cap.apply_display_names(SPEC, screens, part=None)
    assert got["a"]["status"] == "unimplemented" and "registers no `display_name` part" in got["a"]["why"]
    seen = []
    ports.register("h", display_name=lambda d, s, n: seen.append((d, n)) or True)
    assert cap.apply_display_names(SPEC, screens)["a"]["status"] == "pass" and seen == [("a", "Maya")]
    assert cap.apply_display_names(SPEC, screens, part=lambda d, s, n: False)["a"]["status"] == "error"
    boom = cap.apply_display_names(SPEC, screens, part=lambda d, s, n: 1 / 0)["a"]
    assert boom["status"] == "error" and "ZeroDivisionError" in boom["why"]
    assert cap.apply_display_names(SPEC, {}, part=lambda d, s, n: True) == {}


# ─── running it ──────────────────────────────────────────────────────────────

class Clock:
    def __init__(self):
        self.t = 0.0
        self.slept = []

    def now(self):
        return self.t

    def sleep(self, s):
        self.slept.append(s)
        self.t += s


def test_the_director_holds_the_pace_runs_the_waits_and_cuts_the_beats():
    sp = scene.plan(SPEC, planner())
    clk = Clock()
    tl = cap.Timeline(now=clk.now)
    d = scene.Director(sp, tl, sleep=clk.sleep, now=clk.now)
    d.start()
    for s in sp.steps:
        d.after_step(s)
    res = d.finish(None)
    assert [(x["name"], x["verdict"], x["steps"]) for x in res] == [("opens", "pass", 2), ("hold", "pass", 0),
                                                                    ("done", "pass", 2), ("end", "pass", 1)]
    assert sum(clk.slept) == sp.holds_s()
    starts = {c["name"]: c["t"] for c in tl.cuts if c.get("edge") == "start"}
    assert starts == {"opens": 0.0, "hold": 4.0, "done": 7.0, "end": 11.0}


def test_holds_stop_at_the_mesh_deadline_and_beats_not_reached_fail_by_name():
    sp = scene.plan(SPEC, planner())
    clk = Clock()
    d = scene.Director(sp, cap.Timeline(now=clk.now), sleep=clk.sleep, now=clk.now, deadline=2.5)
    d.start()
    d.after_step(sp.steps[0])
    d.after_step(sp.steps[1])
    assert clk.t == 2.5, "a hold went past the deadline"
    res = d.finish("step 3: the app drew nothing")
    assert [x["verdict"] for x in res] == ["pass", "pass", "fail", "fail"]
    assert res[-1]["why"] == "not reached: step 3: the app drew nothing"


class Exec:
    def __init__(self, fail_at=None):
        self.fail_at, self.done = fail_at, []

    def hello(self, timeout):
        return {}

    def execute(self, step, values, op="do"):
        if step.n == self.fail_at:
            return {"ok": False, "failure": f"step {step.n}: not drawn"}
        self.done.append(step.n)
        return {"ok": True, "read": {}}

    def stop(self):
        pass


class Shooter:
    def screenshot(self, path):
        Path(path).write_bytes(b"png")
        return True

    def inject_file(self, name, media_type, data, target="files"):
        self.injected = (name, data)


def run_scene(tmp_path, spec=SPEC, fail_at=None, fetch=lambda u, n: DATA, part=lambda d, s, n: True):
    if part is not None:
        ports.register("h", display_name=part)
    screen = Shooter()
    doc = scene.run(scene.plan(spec, planner()), spec, {"a": Exec(fail_at)}, {"a": screen}, tmp_path / "cap",
                    tmp_path / "rec" / "scene.json", tmp_path / "media", "stills", fetch=fetch, sleep=lambda s: None)
    return doc, screen


def test_a_scene_runs_its_beats_takes_its_stills_and_writes_its_cut_list(tmp_path):
    doc, screen = run_scene(tmp_path)
    assert doc["verdict"] == "pass" and [b["verdict"] for b in doc["beats"]] == ["pass"] * 4
    assert screen.injected == ("avatar", DATA) and doc["display_names"]["a"]["status"] == "pass"
    cuts = json.loads((tmp_path / "cap" / cap.CUTS).read_text(encoding="utf-8"))["cuts"]
    assert {(x["name"], x["kind"]) for x in cuts} >= {("opens", "beat"), ("hold", "beat"), ("opened", "still")}
    m = json.loads((tmp_path / "cap" / "stills" / "manifest.json").read_text(encoding="utf-8"))
    assert m["status"] == "pass" and m["stills"][0]["step"] == 2
    rec = json.loads((tmp_path / "rec" / "scene.json").read_text(encoding="utf-8"))
    assert rec["command"] == "scene" and rec["verdict"] == "pass" and rec["plan"]["scene"] == "meet"


def test_media_that_fails_its_check_stops_the_scene_before_any_step_as_an_error(tmp_path):
    doc, screen = run_scene(tmp_path, fetch=lambda u, n: b"tampered")
    assert doc["verdict"] == "error" and "media: avatar: sha256" in doc["failure"] and not doc["steps"]
    assert all(b["verdict"] == "fail" for b in doc["beats"])


def test_a_host_without_the_display_name_part_leaves_the_scene_unimplemented(tmp_path):
    doc, _ = run_scene(tmp_path, part=None)
    assert doc["verdict"] == "unimplemented" and "registers no `display_name` part" in doc["failure"]


def test_a_step_that_fails_fails_the_scene_and_names_the_beats_it_never_reached(tmp_path):
    doc, _ = run_scene(tmp_path, fail_at=3)
    assert doc["verdict"] == "fail" and [b["verdict"] for b in doc["beats"]] == ["pass", "pass", "fail", "fail"]


# ─── on a leg ────────────────────────────────────────────────────────────────

def leg(tmp_path, fetch, cmd=None):
    (tmp_path / "runs").mkdir(exist_ok=True)
    (tmp_path / "runs" / "meet.yaml").write_text(yaml.safe_dump(SPEC), encoding="utf-8")
    host = FakeHost()
    req = pl.Request(mode="scene", capture="stills", spec="runs/meet.yaml", device="a")
    run = pl.LegRun(host, pl.Leg("android", tmp_path / "w", tmp_path / "e"), req, tmp_path / "records",
                    capped.MeshClock(capped.clamp(20)), root=tmp_path, command=cmd or FakeCommand(),
                    capture_dir=tmp_path / "capture", media_fetch=fetch)
    return host, run.run()


def test_a_leg_fetches_the_media_before_bring_up_and_runs_the_scene_on_its_device(tmp_path):
    cmd = FakeCommand()
    host, doc = leg(tmp_path, lambda u, n: DATA, cmd)
    assert doc["mode"][0]["name"] == "media" and doc["mode"][0]["verdict"] == "pass"
    assert (tmp_path / "w" / "media" / "avatar").read_bytes() == DATA and host.calls[0] == "boot"
    argv = cmd.argvs[0]
    assert argv[2:5] == ["ciris_harness", "scene", "run"] and argv[argv.index("--device") + 1] == "a"
    assert argv[argv.index("--media-dir") + 1] == str(tmp_path / "w" / "media")
    assert argv[argv.index("--record") + 1].endswith("scene-android.json")


def test_media_that_fails_on_a_leg_brings_nothing_up(tmp_path):
    host, doc = leg(tmp_path, lambda u, n: b"tampered")
    assert doc["verdict"] == "error" and "avatar: sha256" in doc["failure"]
    assert host.calls == ["teardown"] and doc["mesh"]["started"] is None


def test_an_a_b_comparison_of_scenes_reports_each_arm_s_beats(tmp_path):
    for arm in ab.ARMS:
        d = tmp_path / "records" / f"harness-records-platform-android-{arm}"
        d.mkdir(parents=True)
        (d / "platform-android.json").write_text(json.dumps({
            "platform": "android", "arm": arm, "leg": f"android-{arm}", "verdict": "pass",
            "mode": [{"name": "scene", "verdict": "pass", "seconds": 40}]}), encoding="utf-8")
        (d / "scene-android.json").write_text(json.dumps({
            "command": "scene", "ok": True, "plan": {"scene": "meet", "steps": []}, "steps": [{"seconds": 2}],
            "beats": [{"name": "opens", "verdict": "pass", "steps": 1, "seconds": 2 if arm == "a" else 5}]}),
            encoding="utf-8")
    doc = ab.compare(ab.discover(tmp_path / "records", tmp_path / "capture"), stills_wanted=False, lib=())
    b = doc["platforms"]["android"]["arms"]["b"]["destination"]
    assert b["name"] == "meet" and b["wall_seconds"] == 40 and b["beats"][0]["seconds"] == 5


def test_a_still_after_an_answer_the_plan_never_gives_is_refused_before_the_run():
    """CIRISHarness#82: a still named by the node's answer to an act is found in the plan, or the scene is refused,
    by name, before any node starts."""
    rows = PLAN[:2] + [cp.Step(3, "CSD-083", "answer", "answer room", member="room", settle=True, device="a")] + [
        cp.Step(n + 1, s.card, s.kind, s.label, inst=s.inst, device=s.device) for n, s in enumerate(PLAN[2:], 3)]
    ok = {**SPEC, "stills": [{"name": "opened", "device": "a",
                              "after": {"act": "welcome_next", "answered": True, "answer": "room"}}]}
    scene.plan(ok, planner(rows))
    bad = {**SPEC, "stills": [{"name": "opened", "device": "a", "after": {"act": "apply", "answered": True}}]}
    with pytest.raises(scene.SceneError, match=re.escape(
            "scene meet: still opened: no settled answer follows act apply (step 5); the answers after it: none in "
            "device a's plan")):
        scene.plan(bad, planner(rows))
