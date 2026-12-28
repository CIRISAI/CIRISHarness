"""A hold follows a step the person takes, never the app's own.

The first paced run on real apps (CIRISClient run 49151365763, harness v0.8.0, `pace: {step_s: 1.0}`, five
platforms) failed its last step on every leg while every clip passed: "step 28 on app (CSD-147 press auto_open):
the card says `apply` is drawn here ...; the app drew: btn_contact_code_open, ... contacts_empty". Steps 16 to 28
are the app's own acts and the node's answers. The app runs that chain by itself in real time, and with a second
held after every one of them it had finished and opened People while the engine was still holding.

Two rules, both here against a fake app that advances its own chain on a clock the engine does not control:

  1. the pace is held only after a step the person takes (capture.held_after), so the chain is never slowed from
     outside, and resolve counts only those holds;
  2. the one end of a chain the app can overtake, its own act that leaves the screen, is accepted when the app has
     already left, and the step says it was observed and not driven. Unpaced runs passed that check by being
     quick; on a slow runner they would not have.

Fakes: the app, the clock (the driver's and the pace's), the cards' plan."""

from __future__ import annotations

import json
import subprocess
import urllib.request
from types import SimpleNamespace

import pytest
import yaml

from ciris_harness import capture as cap
from ciris_harness import card_drive as dr
from ciris_harness import card_plan as cp
from ciris_harness import components as c
from ciris_harness import first_run as fr
from ciris_harness import resolve as r
from ciris_harness import scene

#: What the card draws on the Apply screen, and what the app draws on People once it has opened.
APPLY = {"apply": ["row_setup_apply"], "review": ["step_setup_review"]}
PEOPLE = ["btn_contact_code_open", "contacts_empty", "nav_people"]


def step(n, kind, label, inst=None, tags=(), drawn=None, states=None, leaves=False):
    return cp.Step(n, "CSD-147", kind, label, inst=inst, tags=list(tags), drawn=dict(drawn or {}),
                   states=dict(states or {}), leaves=leaves)


def first_run_plan():
    """A first run in small: three steps the person takes, then the app's own chain (its acts and the node's
    answers), ending in the app's own act that leaves the screen. Settle is marked as the planner marks it."""
    done = {"identity": {"state": "done", "tags": ["row_identity__done"]}}
    steps = [
        step(1, "press", "press start", "start", ["btn_start"], {"name": ["input_name"]}),
        step(2, "edit", "edit name", "name", ["input_name"], {"name": ["input_name"]}),
        step(3, "press", "press apply", "apply_btn", ["btn_apply"], APPLY),
        step(4, "auto", "press run_identity", "run_identity", [], APPLY),
        step(5, "answer", "identity is done", None, [], APPLY),
        step(6, "auto", "press run_claim", "run_claim", [], APPLY),
        step(7, "answer", "claim is done", None, [], APPLY),
        step(8, "auto", "press auto_open", "auto_open", [], {**APPLY, "identity": ["row_identity"]},
             done, leaves=True),
    ]
    steps[1].text_key = "name"
    cp.mark_settle(steps)
    return steps


class Clock:
    """The one clock of a test: the driver's `time`, the pace's sleep, and the app's own timer."""

    def __init__(self):
        self.t, self.slept = 0.0, []

    def monotonic(self):
        return self.t

    def sleep(self, s):
        self.slept.append(round(s, 3))
        self.t = round(self.t + s, 6)


class App:
    """A fake app. It waits for the person on Welcome and on the form. Once Apply is pressed it runs its own chain
    on ITS timer, whatever the engine does: the rows `chain_s` long, then every row done for `done_s`, then it
    opens People by itself. `stuck`: the claim fails and the app stays on Apply. `read_s`: how long one read of
    the tree takes (a slow runner)."""

    def __init__(self, clock: Clock, chain_s=3.0, done_s=1.0, stuck=False, read_s=0.0, blank_s=0.0):
        self.k, self.chain_s, self.done_s, self.stuck, self.read_s, self.blank_s = clock, chain_s, done_s, stuck, \
            read_s, blank_s
        self.at, self.applied_at, self.typed, self.clicks = "welcome", None, {}, []

    def _tags(self) -> dict:
        if self.at == "welcome":
            return {"btn_start": ""}
        if self.at == "form":
            return {"input_name": self.typed.get("input_name", ""), "btn_apply": ""}
        since = self.k.t - self.applied_at
        if since < self.chain_s or self.stuck:
            state = "failed" if self.stuck and since >= self.chain_s else "running"
            return {"row_setup_apply": "", "step_setup_review": "", "row_identity": state}
        if since < self.chain_s + self.done_s:
            return {"row_setup_apply": "", "step_setup_review": "", "row_identity": "done"}
        if since < self.chain_s + self.done_s + self.blank_s:
            return {}                                  # between two screens nothing is drawn
        return {t: "" for t in PEOPLE}

    def tree(self):
        self.k.t = round(self.k.t + self.read_s, 6)
        return [SimpleNamespace(test_tag=t, text=v, input_value=None) for t, v in self._tags().items()]

    def click(self, tag):
        assert tag in self._tags(), f"the engine pressed {tag}, which is not drawn"
        self.clicks.append(tag)
        if tag == "btn_start":
            self.at = "form"
        elif tag == "btn_apply":
            self.at, self.applied_at = "apply", self.k.t

    def input(self, tag, text):
        assert tag in self._tags()
        self.typed[tag] = text

    def screen(self):
        return "People" if set(PEOPLE) <= set(self._tags()) else "Setup"


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("a test reached the network")
    monkeypatch.setattr(urllib.request, "urlopen", refuse)
    monkeypatch.setattr(subprocess, "run", refuse)


def drive(monkeypatch, app: App, pace=None, steps=None, timeout=30.0):
    """The real driver over the fake app, on the app's clock. Returns (the report, where each hold fell)."""
    k = app.k
    monkeypatch.setattr(dr, "time", SimpleNamespace(monotonic=k.monotonic, sleep=k.sleep))
    held: list = []
    hook = None
    if pace is not None:
        def hook(st):
            before = len(k.slept)
            pace.after_step(st)
            held.extend([st.n] * (len(k.slept) - before))
    d = dr.DeviceDriver(app, timeout=timeout, texts={"name": "QA Owner"}, log=lambda line: None)
    d.run(steps or first_run_plan(), after_step=hook)
    return d.report, held


def paced(k: Clock, step_s=1.0):
    return cap.Pace(step_s, sleep=k.sleep, now=k.monotonic)


# ─── 1. where the pace is held ───────────────────────────────────────────────

def test_a_hold_follows_a_step_the_person_takes_and_none_follows_the_app_s_own_or_the_node_s():
    kinds = {k: cap.held_after(SimpleNamespace(kind=k)) for k in
             ("press", "pick", "edit", "confirm", "cancel", "auto", "poll", "answer", "handoff", "navigate", "read")}
    assert [k for k, held in kinds.items() if not held] == ["auto", "poll", "answer", "handoff"] == list(cp.OWN)
    assert set(cp.PERSON) <= {k for k, held in kinds.items() if held}
    assert cap.held_after(None) and cap.held_after(object()), "a hook called with no step holds, as it did"


def test_a_paced_run_holds_only_after_the_person_s_steps_and_reaches_the_end_in_time(monkeypatch):
    app = App(Clock())
    pace = paced(app.k)
    report, held = drive(monkeypatch, app, pace)
    assert report.ok and held == [1, 2, 3], "one hold after each of the three steps the person took, and no other"
    assert pace.as_dict() == {"step_s": 1.0, "held": True, "why": "", "holds": 3, "held_s": 3.0}
    last = report.steps[-1]
    assert last["n"] == 8 and "observed" not in last, \
        "the engine was at the last step while the app still showed it: the chain was not slowed from outside"
    assert app.clicks == ["btn_start", "btn_apply"] and app.screen() == "Setup"


def test_a_hold_after_every_step_lets_the_app_finish_its_chain_and_leave_before_the_engine_arrives(monkeypatch):
    """The planted defect: the pace as it was in v0.8.0, a hold after every step. Five holds fall inside the app's
    own chain, which takes four seconds, so the app is on People when the engine reaches step 8."""
    app = App(Clock())

    class EveryStep(cap.Pace):
        def after_step(self, st=None):
            self.sleep(self.step_s)
    report, held = drive(monkeypatch, app, EveryStep(1.0, sleep=app.k.sleep, now=app.k.monotonic))
    assert held == [1, 2, 3, 4, 5, 6, 7, 8]
    assert report.steps[-1].get("observed") == "left", "the engine no longer saw the last screen: it was overtaken"
    with pytest.raises(AssertionError):
        assert held == [1, 2, 3] and "observed" not in report.steps[-1]      # what the test above requires


def test_an_unpaced_run_on_the_same_app_passes_and_holds_nothing(monkeypatch):
    app = App(Clock())
    report, held = drive(monkeypatch, app)
    assert report.ok and held == [] and "observed" not in report.steps[-1]
    assert sum(app.k.slept) <= 3.3 + 0.01, "the engine waited for the app's chain and no longer"


def test_a_scene_holds_its_step_pace_under_the_same_rule():
    steps = first_run_plan()
    sp = scene.ScenePlan(scene="film", devices={}, steps=steps, pace={"step_s": 2.0, "beat_s": 5.0},
                         beats=[scene.Beat("all", "to", "app", "new_id", 1, 8, 8)])
    assert sp.holds_s() == 3 * 2.0 + 5.0, "three steps are the person's; the beat's own hold is the spec's"
    slept: list = []
    tl = cap.Timeline(now=lambda: 0.0)
    d = scene.Director(sp, tl, sleep=slept.append)
    d.start()
    for st in steps:
        d.after_step(st)
    assert slept == [2.0, 2.0, 2.0, 5.0]


# ─── 2. the end of a chain the app can overtake ──────────────────────────────

def test_a_slow_runner_that_misses_the_last_screen_sees_the_app_has_left_and_says_it_observed_it(monkeypatch):
    """Unpaced, and still overtaken: the app shows its finished rows for 0.2 s, and one read of the tree takes
    0.5 s on this runner. Before, this run failed exactly as the paced one did."""
    app = App(Clock(), done_s=0.2, read_s=0.5)
    logged: list = []
    k = app.k
    monkeypatch.setattr(dr, "time", SimpleNamespace(monotonic=k.monotonic, sleep=k.sleep))
    d = dr.DeviceDriver(app, timeout=30.0, texts={"name": "QA Owner"}, log=logged.append)
    d.run(first_run_plan())
    last = d.report.steps[-1]
    assert d.report.ok and (last["n"], last["observed"], last["screen"]) == (8, "left", "People")
    assert all("observed" not in s for s in d.report.steps[:-1])
    assert logged == ["  step 8 on app (press auto_open): the app had already left this screen for People; "
                      "observed done, not driven"]


def test_an_app_still_on_the_card_s_screen_in_the_wrong_state_fails_as_before(monkeypatch):
    app = App(Clock(), stuck=True)
    with pytest.raises(dr.DriveFailure, match=r"step 8 on app \(CSD-147 press auto_open\): the card says StateBlock "
                                              r"`identity` is `done` here .*the app drew: row_identity, "
                                              r"row_setup_apply, step_setup_review"):
        drive(monkeypatch, app, timeout=10.0)
    assert app.k.t >= 10.0, "it waited its whole limit for the state the card says"


def test_a_screen_that_draws_nothing_is_not_a_screen_the_app_left_to(monkeypatch):
    """Between two screens a tree can be empty. An empty tree is not People: the engine keeps reading."""
    steps = first_run_plan()
    blank = App(Clock(), done_s=0.0, read_s=0.2, blank_s=1000.0)
    with pytest.raises(dr.DriveFailure, match="the app drew: <nothing>"):
        drive(monkeypatch, blank, steps=steps, timeout=5.0)
    d = dr.DeviceDriver(blank)
    assert d._left(steps[-1], {}) is False and d._left(steps[-1], {"contacts_empty": ""}) is True
    assert d._left(steps[-1], {"contacts_empty": "", "step_setup_review": ""}) is False, \
        "part of the card's screen is still drawn: the app has not left"


def test_one_read_of_another_screen_is_not_enough(monkeypatch):
    """A single read in the middle of a transition can draw anything; the engine takes two running."""
    steps = first_run_plan()
    app = App(Clock())
    reads = iter([{"contacts_empty": ""}, {"row_setup_apply": "", "step_setup_review": "", "row_identity": "done"}])
    d = dr.DeviceDriver(app, timeout=5.0)
    monkeypatch.setattr(dr, "time", SimpleNamespace(monotonic=app.k.monotonic, sleep=app.k.sleep))
    monkeypatch.setattr(d, "screen_tags", lambda: next(reads))
    assert d.settle(steps[-1]) is None, "the second read drew the card's own last screen: in time after all"


def test_only_the_app_s_own_leaving_act_can_be_overtaken_never_a_step_the_person_takes(monkeypatch):
    """The same screens, and the last step is a press the PERSON makes: the control must be drawn, and after it
    the card's screen. People in its place is a failure, as it always was."""
    for kind, label in (("press", "press open"), ("confirm", "confirm open")):
        steps = first_run_plan()
        steps[-1] = step(8, kind, label, "open", ["btn_open"], steps[-1].drawn, steps[-1].states, leaves=True)
        cp.mark_settle(steps)
        with pytest.raises(dr.DriveFailure, match=r"step 8 on app .*`open` can be pressed here \(btn_open\); the app "
                                                  "drew: btn_contact_code_open, contacts_empty, nav_people"):
            drive(monkeypatch, App(Clock()), steps=steps, timeout=6.0)
    d = dr.DeviceDriver(App(Clock()), timeout=2.0)
    k = d.drv.k
    monkeypatch.setattr(dr, "time", SimpleNamespace(monotonic=k.monotonic, sleep=k.sleep))
    monkeypatch.setattr(d, "screen_tags", lambda: {t: "" for t in PEOPLE})
    for kind, leaves in (("press", True), ("answer", True), ("auto", False)):
        st = step(8, kind, "x", "open", ["btn_open"], APPLY, leaves=leaves)
        with pytest.raises(dr.DriveFailure, match="`apply` is drawn here"):
            d.settle(st)
    assert d.settle(step(8, "auto", "press auto_open", "auto_open", [], APPLY, leaves=True)) == "left"
    assert d.settle(step(8, "poll", "press poll_open", "poll_open", [], APPLY, leaves=True)) == "left"


def test_a_step_before_which_the_person_acts_next_is_checked_as_before(monkeypatch):
    """The app waits for the person there, so that check cannot be overtaken and is not loosened: a control the
    card says is drawn and the app does not draw fails the run."""
    steps = first_run_plan()
    steps[0].drawn = {"name": ["input_name"], "terms": ["chk_terms"]}
    with pytest.raises(dr.DriveFailure, match=r"step 1 on app \(CSD-147 press start\): the card says `terms` is "
                                              r"drawn here \(chk_terms\)"):
        drive(monkeypatch, App(Clock()), steps=steps, timeout=3.0)


# ─── resolve counts the holds there are ──────────────────────────────────────

READS = c.Reads(tags=lambda repo: [("v0.6.7", "bbbb0067")], is_release=lambda repo, t: t == "v0.6.7",
                latest=lambda repo: "v0.6.7", commit=lambda repo, ref: "e" * 40, pypi=lambda n, v: None,
                fetch=lambda u: b"")
PINS = {"server": ("v0.6.7", "bbbb0067"), "client": ("0.6.9", "c" * 40)}


@pytest.fixture()
def consumer(tmp_path):
    (tmp_path / "runs").mkdir()
    (tmp_path / "ciris-harness.json").write_text(json.dumps({"harness": 2, "host": "X", "runs": "runs"}),
                                                 encoding="utf-8")
    (tmp_path / "runs" / "film.yaml").write_text(yaml.safe_dump({
        "harness_run": 1, "run": "film", "devices": {"app": {}}, "pace": {"step_s": 1.0}}), encoding="utf-8")
    return tmp_path


def go(consumer, counts, **inputs):
    base = {"spec": "film", "target": "new_id", "platforms": "android", "capture": "clips"}
    return r.resolve(r.inputs_from(json.dumps({**base, **inputs})), consumer, env={"GITHUB_SHA": "1" * 40},
                     reads=READS, pins=PINS, run_steps=lambda target, answers=None: counts)


def test_resolve_counts_only_the_steps_that_hold_and_says_so(consumer):
    out = go(consumer, (28, 15))
    assert out["pace"] == {"step_s": 1.0, "end_s": 2.0, "held": True, "why": "", "steps": 28, "held_steps": 15,
                           "holds_s": 15.0}
    assert ("- pace: 1 s held after each step the person takes; 15 of 28 planned steps hold 15 s (none after the "
            "app's own steps or the node's answers)") in r.summary(out)


def test_a_run_refused_for_its_holds_is_refused_for_the_holds_it_has(consumer):
    assert go(consumer, (700, 599), duration_minutes=10)["pace"]["holds_s"] == 599.0, \
        "700 steps, and only 599 of them hold: under the mesh's ten minutes"
    with pytest.raises(r.ResolveFailure, match="pace: the run to new_id plans 700 steps, 600 of them the person's, "
                                               "and 1 s held after each of those is 600 s of holds alone, not less "
                                               "than the mesh's 10 min"):
        go(consumer, (700, 600), duration_minutes=10)


def test_the_default_count_tells_the_person_s_steps_from_the_app_s_own(monkeypatch):
    plans = {"node": first_run_plan(), "agent": first_run_plan() + [step(9, "press", "press agent", "a", ["b"])]}
    monkeypatch.setattr(fr.cp, "Journey", lambda cfg=None: SimpleNamespace(cfg=cfg))
    monkeypatch.setattr(fr.cp, "plan", lambda j, target, answers=None, texts=None, context=None, **kw:
                        SimpleNamespace(steps=plans[context["mode"]]))
    assert fr.planned_counts("CFG", "new_id") == (9, 4), "the longer plan, and the most steps that hold"
    assert fr.planned_counts("CFG", "new_id", modes=("node",)) == (8, 3)
    assert fr.planned_steps("CFG", "new_id") == 9
    assert r.card_run_steps("CFG")("new_id") == (9, 4)
    assert r._counts(21) == (21, 21) and r._counts((28, 15)) == (28, 15)


def test_a_with_ai_run_s_holds_are_counted_with_the_texts_its_leg_types(monkeypatch):
    """CIRISClient run 52377202096: a paced film of `new_id_with_agent` on `mock:llm` was refused in `resolve`, because
    the count planned with DEFAULT_TEXTS alone ("the trace types into ['model'], texts the model does not hold"),
    while the leg and the gate job plan with the provider's texts (with_ai.plan_texts)."""
    seen = []

    def plan(j, target, answers=None, texts=None, context=None, **kw):
        seen.append(texts)
        if "model" not in texts:
            raise fr.cp.PlanError("the trace types into ['model'], texts the model does not hold")
        return SimpleNamespace(steps=first_run_plan())
    monkeypatch.setattr(fr.cp, "Journey", lambda cfg=None: SimpleNamespace(cfg=cfg))
    monkeypatch.setattr(fr.cp, "plan", plan)
    assert r.card_run_steps("CFG", "mock:llm")("new_id_with_agent") == (8, 3)
    assert seen[-1]["model"] == "llm" and seen[-1]["api_key"] == "mock"
    assert all(seen[-1][k] == v for k, v in fr.DEFAULT_TEXTS.items()), "beside the run's own texts, not instead"
    for node_only in ("mock", ""):
        with pytest.raises(fr.cp.PlanError, match="texts the model does not hold"):
            r.card_run_steps("CFG", node_only)("new_id_with_agent")
    assert "model" not in fr.DEFAULT_TEXTS, "the count leaves the defaults as they are"
