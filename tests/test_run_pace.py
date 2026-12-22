"""A filmed run can be paced (CIRISHarness#38). Mode `run` drives at machine speed: CIRISClient's first filming run
drove 21 steps in 4.8 s, so its one correct clip (Android) cannot be watched. A run spec's `pace: {step_s}` is held
after each step when the run films (capture `clips`), stops at the mesh deadline as a scene's holds do, and is
refused in `resolve` when its holds alone reach the mesh's minutes. `beat_s` is a scene's. Fakes: the clock, the
sleep, the recorder, the planner, and the drive."""

from __future__ import annotations

import json
import subprocess
import urllib.request
from types import SimpleNamespace

import pytest
import yaml

from ciris_harness import capture as cap
from ciris_harness import card_plan as cp
from ciris_harness import components as c
from ciris_harness import first_run as fr
from ciris_harness import harness_ports as ports
from ciris_harness import resolve as r
from ciris_harness import run_record as rr
from ciris_harness import run_spec as rs

from test_clips import recorder

RUN = {"harness_run": 1, "run": "film", "devices": {"app": {}}}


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

def test_a_run_spec_may_set_a_step_pace():
    for pace in ({"step_s": 0.8}, {"step_s": 0}, {"step_s": 30}, {}):
        rs.validate({**RUN, "pace": pace})
    assert "pace" not in rs.unused({**RUN, "pace": {"step_s": 0.8}})


@pytest.mark.parametrize("doc, want", [
    ({**RUN, "pace": {"step_s": 0.8, "beat_s": 2}}, "pace.beat_s is a scene's .* a `run:` spec has no beats"),
    ({**RUN, "pace": {"beat_s": 0}}, "pace.beat_s is a scene's"),
    ({"harness_run": 1, "dial": "five", "pace": {"beat_s": 2}}, "a `dial:` spec has no beats"),
    ({**RUN, "pace": {"step_s": 31}}, "pace.step_s is seconds from 0 to 30, not 31"),
    ({**RUN, "pace": {"step_s": -1}}, "pace.step_s is seconds from 0 to 30, not -1"),
    ({**RUN, "pace": {"step_s": "slow"}}, "pace.step_s is seconds from 0 to 30"),
    ({**RUN, "pace": {"step_s": True}}, "pace.step_s is seconds from 0 to 30"),
    ({**RUN, "pace": {"fps": 2}}, "`pace` is {step_s, beat_s, end_s}"),
    ({**RUN, "pace": 0.8}, "`pace` is {step_s, beat_s, end_s}"),
])
def test_a_pace_a_run_cannot_hold_is_refused_by_name(doc, want):
    with pytest.raises(rs.SpecError, match=want):
        rs.validate(doc)


def test_a_scene_keeps_its_beat_pace():
    from test_scene import SPEC as SCENE
    assert SCENE["pace"]["beat_s"] == 2.0
    rs.validate(dict(SCENE))


# ─── when it is held ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("spec, value, want", [
    ({"pace": {"step_s": 0.8}}, "clips", {"step_s": 0.8, "end_s": 1.6, "held": True, "why": ""}),
    ({"pace": {"step_s": 0.8}}, "marketing", {"step_s": 0.8, "end_s": 1.6, "held": True, "why": ""}),
    ({"pace": {"step_s": 0.8}}, "stills", {"step_s": 0.8, "end_s": 0.0, "held": False,
                                           "why": "a run is paced only when it films (capture `clips`); this one "
                                                  "captures 'stills'"}),
    ({"pace": {"step_s": 0.8}}, None, {"step_s": 0.8, "end_s": 0.0, "held": False,
                                       "why": "a run is paced only when it films (capture `clips`); this one "
                                              "captures 'none'"}),
    ({"pace": {"step_s": 0}}, "clips", None),
    ({"pace": {}}, "clips", None), ({}, "clips", None), (None, "clips", None),
])
def test_a_run_is_paced_only_when_it_films(spec, value, want):
    assert cap.run_pace(spec, value) == want


class Clock:
    def __init__(self):
        self.t, self.slept = 50.0, []

    def now(self):
        return self.t

    def sleep(self, s):
        self.slept.append(round(s, 3))
        self.t += s


def test_the_pace_holds_after_each_step_and_stops_at_the_mesh_deadline():
    k = Clock()
    p = cap.Pace(1.5, deadline=k.t + 2.0, sleep=k.sleep, now=k.now)
    for _ in range(4):
        p.after_step(object())
    assert k.slept == [1.5, 0.5], "the second hold is cut at the deadline and nothing is held past it"
    assert p.as_dict() == {"step_s": 1.5, "held": True, "why": "", "holds": 2, "held_s": 2.0}
    free = Clock()
    p = cap.Pace(0.8, sleep=free.sleep, now=free.now)
    for _ in range(3):
        p.after_step()
    assert free.slept == [0.8, 0.8, 0.8] and p.held_s == 2.4


def test_the_first_run_s_deadline_is_the_clip_s_limit_from_now():
    k = Clock()
    args = SimpleNamespace(capture="clips", clip_limit_s=2.0)
    pace, said = fr._pace({"pace": {"step_s": 1.5}}, args, sleep=k.sleep, now=k.now)
    assert pace.deadline == 52.0 and said["held"] is True
    assert fr._pace({"pace": {"step_s": 1.5}}, SimpleNamespace(capture="stills"))[0] is None
    assert fr._pace({}, args) == (None, None) and fr._pace(None, args) == (None, None)


# ─── the run command ─────────────────────────────────────────────────────────

STEPS = [cp.Step(i, "CSD-083", "press", f"press {x}", inst=x, device="app") for i, x in
         enumerate(("start", "next", "apply"), 1)]


@pytest.fixture()
def run_cmd(tmp_path, monkeypatch):
    """`ciris-harness run new_id ...` with the cards, the app and the drive faked: the drive calls `after_step` once
    per planned step, as card_drive does. Returns go(*argv) -> (rc, the record, the sleeps, the order of events)."""
    slept, order = [], []
    trace = SimpleNamespace(exit="new_id", steps=STEPS, answers={},
                            as_dict=lambda: {"exit": "new_id", "steps": len(STEPS)})
    monkeypatch.setattr(fr.cp, "Journey", lambda: SimpleNamespace())
    monkeypatch.setattr(fr.cp, "plan", lambda *a, **k: trace)
    monkeypatch.setattr(fr, "observe", lambda j, drv: {"drawn": None, "says": "", "answers": {}})
    monkeypatch.setattr(fr, "_screen", lambda url: object())
    monkeypatch.setattr(rr.Recorder, "provenance", lambda self, j, dial=None: None)

    def drive(t, drv, texts, node_url, *a, after_step=None, **k):
        for st in t.steps:
            if after_step is not None:
                after_step(st)
        return {"steps": [{"n": s.n} for s in t.steps], "holds": []}
    monkeypatch.setattr(fr, "drive_trace", drive)
    real_pace, real_cut = fr._pace, cap.Clips.after_step
    monkeypatch.setattr(fr, "_pace", lambda spec, args: real_pace(
        spec, args, sleep=lambda s: (slept.append(s), order.append("hold"))))
    monkeypatch.setattr(cap.Clips, "after_step", lambda self, st: (order.append("cut"), real_cut(self, st))[1])
    ports.register("h", record=recorder())
    (tmp_path / "film.yaml").write_text(yaml.safe_dump({**RUN, "pace": {"step_s": 0.8}}), encoding="utf-8")
    (tmp_path / "plain.yaml").write_text(yaml.safe_dump(RUN), encoding="utf-8")

    def go(*argv):
        slept.clear()
        order.clear()
        rc = fr.main(["run", "new_id", "--record", str(tmp_path / "r.json"), "--capture-dir", str(tmp_path / "cap"),
                      "--device", "app", *argv])
        return rc, json.loads((tmp_path / "r.json").read_text(encoding="utf-8")), list(slept), list(order)
    return go


def test_a_filmed_run_holds_its_pace_after_each_step_and_records_it(run_cmd, tmp_path):
    rc, rec, slept, order = run_cmd("--spec", str(tmp_path / "film.yaml"), "--capture", "clips")
    assert rc == 0 and slept == [0.8, 0.8, 0.8]
    assert order == ["cut", "hold"] * 3, "the cut is marked at the step's end, then the screen is held"
    assert rec["pace"] == {"step_s": 0.8, "held": True, "why": "", "holds": 3, "held_s": 2.4}
    assert rec["clips"]["status"] == "pass" and rec["clips"]["verified"] == 0


def test_a_run_that_does_not_film_is_not_paced_and_says_so(run_cmd, tmp_path):
    rc, rec, slept, _ = run_cmd("--spec", str(tmp_path / "film.yaml"), "--capture", "stills")
    assert rc == 0 and slept == []
    assert rec["pace"]["held"] is False and "paced only when it films" in rec["pace"]["why"]
    rc, rec, slept, _ = run_cmd("--spec", str(tmp_path / "plain.yaml"), "--capture", "clips")
    assert rc == 0 and slept == [] and "pace" not in rec, "a spec with no pace films at machine speed"


def test_a_first_run_applies_the_spec_s_display_name_unless_it_is_told_not_to(run_cmd, tmp_path):
    """A leg's first run before a journey is told `--no-display-name`: the journey applies the name once the app is
    owned (CIRISHarness#95), so the name is applied once on the leg and after everything the first run types."""
    seen = []
    ports.register("h", record=recorder(), display_name=lambda d, s, n: seen.append((d, n)) or True)
    (tmp_path / "named.yaml").write_text(yaml.safe_dump({**RUN, "devices": {"app": {"display_name": "Maya Chen"}}}),
                                         encoding="utf-8")
    rc, rec, _, _ = run_cmd("--spec", str(tmp_path / "named.yaml"), "--capture", "none")
    assert rc == 0 and seen == [("app", "Maya Chen")] and rec["display_names"]["app"]["status"] == "pass"
    rc, rec, _, _ = run_cmd("--spec", str(tmp_path / "named.yaml"), "--capture", "none", "--no-display-name")
    assert rc == 0 and seen == [("app", "Maya Chen")], "not applied again"
    assert rec["display_names"]["app"] == {"display_name": "Maya Chen", "status": "unimplemented",
                                           "why": cap.DISPLAY_NAME_NOT_HERE}


# ─── resolve ─────────────────────────────────────────────────────────────────

READS = c.Reads(tags=lambda repo: [("v0.6.7", "bbbb0067")], is_release=lambda repo, t: t == "v0.6.7",
                latest=lambda repo: "v0.6.7", commit=lambda repo, ref: "e" * 40, pypi=lambda n, v: None,
                fetch=lambda u: b"")
PINS = {"server": ("v0.6.7", "bbbb0067"), "client": ("0.6.9", "c" * 40)}


@pytest.fixture()
def consumer(tmp_path):
    (tmp_path / "runs").mkdir()
    (tmp_path / "ciris-harness.json").write_text(json.dumps({"harness": 2, "host": "X", "runs": "runs"}),
                                                 encoding="utf-8")
    for name, pace in (("slow", {"step_s": 30}), ("film", {"step_s": 0.8}), ("plain", None)):
        (tmp_path / "runs" / f"{name}.yaml").write_text(yaml.safe_dump(
            {**RUN, "run": name, **({"pace": pace} if pace else {})}), encoding="utf-8")
    return tmp_path


def never(target):
    raise AssertionError("a run that holds no pace was planned to count its holds")


def go(consumer, steps=21, **inputs):
    run_steps = steps if callable(steps) else (lambda target: steps)
    base = {"spec": "slow", "target": "new_id", "platforms": "android", "capture": "clips"}
    return r.resolve(r.inputs_from(json.dumps({**base, **inputs})), consumer, env={"GITHUB_SHA": "1" * 40},
                     reads=READS, pins=PINS, run_steps=run_steps)


def test_a_paced_run_is_counted_from_its_plan_and_said_in_the_summary(consumer):
    out = go(consumer, duration_minutes=11)
    assert out["pace"] == {"step_s": 30.0, "end_s": 30.0, "held": True, "why": "", "steps": 21, "held_steps": 21,
                           "holds_s": 630.0}, "a counter that gives one number counts every step as held"
    assert ("- pace: 30 s held after each step the person takes; 21 of 21 planned steps hold 630 s (none after the "
            "app's own steps or the node's answers)") in r.summary(out)
    assert not out["unimplemented"] and out["platform"][0]["capture"] == "clips"


def test_a_paced_run_whose_holds_alone_reach_the_mesh_s_minutes_is_refused(consumer):
    with pytest.raises(r.ResolveFailure, match="pace: the run to new_id plans 21 steps, 21 of them the person's, "
                                               "and 30 s held after each of those is 630 s of holds alone, not "
                                               "less than the mesh's 10 min"):
        go(consumer, duration_minutes=10)
    with pytest.raises(r.ResolveFailure, match="600 s of holds alone, not less than the mesh's 10 min"):
        go(consumer, steps=20, duration_minutes=10)            # exactly the mesh's minutes is refused, as a scene's is
    assert go(consumer, steps=19, duration_minutes=10)["pace"]["holds_s"] == 570.0


def test_a_paced_run_whose_holds_reach_the_first_run_s_own_limit_is_refused(consumer):
    """A leg cuts its first run at 30 minutes whatever the mesh holds, so an hour's mesh does not save it."""
    with pytest.raises(r.ResolveFailure, match=r"1800 s of holds alone, not less than the first run's limit on a "
                                               r"leg \(30 min\)"):
        go(consumer, steps=60, duration_minutes=60)
    assert go(consumer, steps=59, duration_minutes=60)["pace"]["holds_s"] == 1770.0


def test_a_paced_run_the_cards_cannot_plan_is_refused(consumer):
    def cannot(target):
        raise cp.PlanError("no destination 'nowhere'")
    with pytest.raises(r.ResolveFailure, match="pace: a paced run's holds are counted from its plan, and the cards "
                                               "cannot plan 'nowhere': no destination 'nowhere'"):
        go(consumer, steps=cannot, target="nowhere")


def test_a_run_that_does_not_film_is_not_counted_and_the_summary_says_it_is_not_held(consumer):
    out = go(consumer, steps=never, capture="none")
    assert out["pace"]["held"] is False and "- pace: not held (a run is paced only when it films" in r.summary(out)
    out = go(consumer, steps=never, platforms="none")
    assert out["pace"] == {"step_s": 30.0, "end_s": 0.0, "held": False,
                           "why": "a run is filmed on platform legs, and this run has no `platforms`"}
    assert r.pace_checks({"mode": "scene", "capture": "clips", "target": "new_id"},
                         {"scene": "meet", "pace": {"step_s": 30}}, ["android"], 1, never) is None, \
        "a scene's pace is the scene's (scene.fit_problems)"
    assert r.pace_checks({"mode": "dial", "capture": "clips", "target": ""}, {"pace": {"step_s": 30}}, ["android"],
                         1, never) is None


def test_an_unpaced_filmed_run_is_said_to_be_a_record_not_footage(consumer):
    out = go(consumer, steps=never, spec="plain")
    assert out["pace"] is None
    assert "- clips: this run is not paced (the spec sets no `pace: {step_s}`), so each clip is a record of the " \
        "run at machine speed, not footage" in r.summary(out)
    assert "not paced" not in r.summary(go(consumer, spec="film")), "a paced run is not told it is unpaced"
    assert "not paced" not in r.summary(go(consumer, steps=never, spec="plain", capture="none"))


def test_the_default_count_is_the_cards_plan_at_its_longest_over_the_card_modes(consumer, monkeypatch):
    plans = {"node": 21, "agent": 23}

    def plan(j, target, texts=None, context=None, **k):
        n = plans[context["mode"]]
        if isinstance(n, str):
            raise cp.PlanError(n)
        return SimpleNamespace(steps=[object()] * n)
    monkeypatch.setattr(fr.cp, "Journey", lambda cfg=None: SimpleNamespace(cfg=cfg))
    monkeypatch.setattr(fr.cp, "plan", plan)
    assert fr.planned_steps("CFG", "new_id") == 23
    plans["agent"] = "the agent step is not on this card"
    assert fr.planned_steps("CFG", "new_id") == 21, "a mode the cards cannot plan is not the count"
    plans["node"] = "no destination"
    with pytest.raises(cp.PlanError, match="mode node: no destination; mode agent: the agent step"):
        fr.planned_steps("CFG", "new_id")
    plans.update(node=4, agent=3)
    out = r.resolve(r.inputs_from(json.dumps({"spec": "film", "target": "new_id", "platforms": "android",
                                              "capture": "clips"})), consumer, env={"GITHUB_SHA": "1" * 40},
                    reads=READS, pins=PINS)
    assert out["pace"]["steps"] == 4 and out["pace"]["holds_s"] == 3.2, "resolve counts with the cards by default"
