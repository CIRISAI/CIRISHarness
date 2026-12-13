"""Cycles on a platform leg (CIRISHarness#47): an app is sent to the background, held there, brought back, and
judged to have RESUMED and not restarted. The run spec names the cycle and what must hold; the host's optional
`lifecycle` part does the sending and answers what the engine reads; the engine owns the order, the clock, the
verdict and the row. Fakes throughout: the app behind the part, both clocks, the sleep, the Screen, the cards, the
drive, the first run's subprocess and the legs' records. Nothing here has run against a real app."""

from __future__ import annotations

import json
import subprocess
import urllib.request
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from ciris_harness import ab
from ciris_harness import capped
from ciris_harness import capture as cap
from ciris_harness import card_drive as dr
from ciris_harness import card_plan as cp
from ciris_harness import components as c
from ciris_harness import cycles as cy
from ciris_harness import first_run as fr
from ciris_harness import harness_config as hc
from ciris_harness import harness_ports as ports
from ciris_harness import platform_leg as pl
from ciris_harness import resolve as r
from ciris_harness import run_record as rr
from ciris_harness import run_spec as rs
from ciris_harness import stills

from test_platform_leg import FakeHost

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples" / "agent" / "sleep_resume.yaml"
#: The wall clock when a fake cycle begins (a wall-clock epoch, as `since_s` is).
EPOCH = 1_797_000_000.0
EXPECT = {"background_line": "LIFECYCLE background", "foreground_line": "LIFECYCLE foreground",
          "absent": ["runtime starting"], "same_process": True, "session": True, "probes": ["node_api", "mesh"]}
CYCLE = {"name": "sleep_resume", "kind": "background", "device": "app", "after": "end", "hold_s": 45,
         "resume_within_s": 20, "expect": EXPECT}
RUN = {"harness_run": 1, "run": "sleep", "devices": {"app": {"destination": "new_id"}}, "cycles": [CYCLE]}
BEFORE = {"pid": 4211, "started": "2026-12-13T10:00:01Z"}
AFTER = {"pid": 4780, "started": "2026-12-13T10:04:22Z"}


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    ports.reset()

    def refuse(*a, **k):
        raise AssertionError("a test reached the network")
    monkeypatch.setattr(urllib.request, "urlopen", refuse)
    monkeypatch.setattr(subprocess, "run", refuse)
    yield
    ports.reset()


def spec(**over) -> dict:
    """RUN with its one cycle changed: `expect=` replaces the expectations, any other member the cycle's."""
    return {**RUN, "cycles": [{**CYCLE, **over}]}


class Clock:
    """The engine's two clocks and its sleep, as one fake: `now` is monotonic, `wall` is the epoch."""

    def __init__(self):
        self.t, self.slept, self.reads = 0.0, [], 0

    def now(self):
        self.reads += 1
        assert self.reads < 50_000, "the engine reads the clock in a loop and never sleeps: time does not pass"
        return 5000.0 + self.t

    def wall(self):
        return EPOCH + self.t

    def sleep(self, s):
        assert s > 0, "the engine slept for nothing"
        self.slept.append(round(s, 3))
        self.t = round(self.t + s, 6)


class App:
    """A fake app behind the host's `lifecycle` part. It writes its background line `bg_after` seconds after it was
    sent back and its foreground line `fg_after` seconds after it returned (None: never), its mesh probe turns true
    `probes_after` seconds after the return, and `log` answers the lines whose own time is at or after `since_s`,
    as a host mapping a wall-clock epoch would. `restart`: the return starts a second process. `second_start`: the
    return logs the line a start writes. `raises` maps a method to the call (1 is the first) that raises;
    `declines` names methods that answer false; `answers` replaces a method's answer."""

    def __init__(self, clock: Clock, bg_after=0.2, fg_after=1.0, probes_after=2.0, restart=False,
                 second_start=False, sessions=(True, True), raises=None, declines=(), answers=None, order=None):
        self.k, self.bg_after, self.fg_after, self.probes_after = clock, bg_after, fg_after, probes_after
        self.restart, self.second_start, self.sessions = restart, second_start, list(sessions)
        self.raises, self.declines, self.answers = raises or {}, declines, answers or {}
        self.calls: list = [] if order is None else order
        self.since: list = []
        self.proc = dict(BEFORE)
        self.out_at = self.back_at = None
        self.extra: list = []                 # (wall time, line) the test adds

    def _called(self, name):
        self.calls.append(name)
        if self.raises.get(name) == self.calls.count(name):
            raise RuntimeError(f"{name} broke")

    def background(self, device, screen):
        self._called("background")
        self.out_at = self.k.wall()
        return "background" not in self.declines

    def foreground(self, device, screen):
        self._called("foreground")
        self.back_at = self.k.wall()
        if self.restart:
            self.proc = dict(AFTER)
        return "foreground" not in self.declines

    def process(self, device, screen):
        self._called("process")
        return self.answers.get("process", dict(self.proc))

    def log(self, device, screen, since_s):
        self._called("log")
        self.since.append(since_s)
        if "log" in self.answers:
            return self.answers["log"]
        lines = [(EPOCH - 600, "I/ciris: runtime starting (the first start, long before the cycle)"), *self.extra]
        if self.out_at is not None and self.bg_after is not None:
            lines.append((self.out_at + self.bg_after, "I/ciris: LIFECYCLE background"))
        if self.back_at is not None and self.fg_after is not None:
            lines.append((self.back_at + self.fg_after, "I/ciris: LIFECYCLE foreground"))
        if self.back_at is not None and self.second_start:
            lines.append((self.back_at + 0.3, "I/ciris: runtime starting"))
        return (line for at, line in sorted(lines) if since_s <= at <= self.k.wall())

    def session(self, device, screen):
        self._called("session")
        return self.sessions.pop(0)

    def probe(self, device, screen):
        self._called("probe")
        if "probe" in self.answers:
            return self.answers["probe"]
        back = self.back_at is not None
        return {"node_api": back, "mesh": back and self.probes_after is not None
                and self.k.wall() >= self.back_at + self.probes_after, "unasked": False}


def play(doc=None, runner_kw=None, **app_kw):
    """One cycle of `doc` (RUN by default) against a fake app, after step 21: (its row, the app, the clock)."""
    app = app_kw.pop("app", None)
    k = app_kw.pop("clock", None) or getattr(app, "k", None) or Clock()      # the app's own clock is the engine's
    app = app or App(k, **app_kw)
    (wanted,) = cy.from_spec(rs.validate(doc or RUN))
    run = cy.Runner([wanted], {"app": object()}, default="app", part=app, sleep=k.sleep, now=k.now, wall=k.wall,
                    **(runner_kw or {}))
    return run.run(wanted, 21), app, k


# ─── the spec ────────────────────────────────────────────────────────────────

def test_a_run_spec_names_its_cycles_and_the_engine_acts_on_them():
    doc = rs.validate(spec())
    (one,) = cy.from_spec(doc)
    assert (one.name, one.kind, one.device, one.after, one.hold_s, one.resume_within_s) == (
        "sleep_resume", "background", "app", "end", 45, 20)
    assert one.needs() == list(cy.METHODS) and one.waits_s == 65.0
    assert "cycles" not in rs.unused(doc), "a key the engine acts on is not listed as unused"
    assert cy.from_spec(doc, "other") == [] and cy.from_spec({}) == [] and cy.from_spec(None) == []
    rs.validate(spec(after=3, hold_s=0, resume_within_s=0.5, expect={"session": True}))
    rs.validate({**RUN, "cycles": []})


@pytest.mark.parametrize("over, want", [
    ({"kind": "kill"}, r"cycles\[0\] \(sleep_resume\): `kind` is one of \['background'\], not 'kill' \(killing the "
                       "app is a restart, which `chaos` owns"),
    ({"kind": None}, r"`kind` is one of \['background'\], not None"),
    ({"device": "phone"}, r"cycles\[0\] \(sleep_resume\): device 'phone' is not one of the spec's devices \['app'\]"),
    ({"name": "Sleep Resume"}, r"cycles\[0\]: `name` is a lower-case id, not 'Sleep Resume'"),
    ({"after": 0}, "`after` is a step number .1 or more. or `end`, not 0"),
    ({"after": "start"}, "`after` is a step number .1 or more. or `end`, not 'start'"),
    ({"after": True}, "`after` is a step number"),
    ({"hold_s": -1}, "`hold_s` is the seconds the app stays in the background, from 0 to 3600, not -1"),
    ({"hold_s": 3601}, "`hold_s` is the seconds .* from 0 to 3600, not 3601"),
    ({"hold_s": "long"}, "`hold_s` is the seconds .* not 'long'"),
    ({"hold_s": True}, "`hold_s` is the seconds .* not True"),
    ({"hold_s": None}, "`hold_s` is the seconds .* not None"),
    ({"resume_within_s": 0}, "`resume_within_s` is the seconds the app has to resume, more than 0 and at most "
                             "3600, not 0"),
    ({"resume_within_s": 3601}, "`resume_within_s` is .* not 3601"),
    ({"resume_within_s": None}, "`resume_within_s` is .* not None"),
    ({"grace_s": 30}, r"cycles\[0\]: unknown member\(s\) \['grace_s'\]; a cycle has"),
    ({"expect": {}}, "`expect` has nothing in it, so the cycle would judge nothing"),
    ({"expect": {"same_process": False, "session": False, "absent": [], "probes": []}},
     "`expect` has nothing in it"),
    ({"expect": ["session"]}, "`expect` is a mapping of what must hold"),
    ({"expect": {"pid": True}}, r"expect has unknown member\(s\) \['pid'\]"),
    ({"expect": {"background_line": "LIFECYCLE (background"}},
     r"expect.background_line 'LIFECYCLE \(background' is not a regex \(missing \), unterminated subpattern"),
    ({"expect": {"foreground_line": "[a-"}}, r"expect.foreground_line '\[a-' is not a regex"),
    ({"expect": {"absent": ["runtime starting", "*boot"]}}, r"expect.absent\[1\] '\*boot' is not a regex"),
    ({"expect": {"background_line": ""}}, "expect.background_line is a regex over the host's log lines"),
    ({"expect": {"foreground_line": 3}}, "expect.foreground_line is a regex over the host's log lines .* not 3"),
    ({"expect": {"absent": "runtime starting"}}, "expect.absent is a list of regexes, not 'runtime starting'"),
    ({"expect": {"same_process": "yes"}}, "expect.same_process is true or false, not 'yes'"),
    ({"expect": {"session": 1}}, "expect.session is true or false, not 1"),
    ({"expect": {"probes": "mesh"}}, "expect.probes is a list of the names the host's probe answers, not 'mesh'"),
    ({"expect": {"probes": ["mesh", ""]}}, "expect.probes is a list of the names"),
    ({"expect": {"probes": ["mesh", "mesh"]}}, "expect.probes names a probe twice"),
])
def test_a_cycle_the_engine_cannot_run_is_refused_by_name(over, want):
    with pytest.raises(rs.SpecError, match=want):
        rs.validate(spec(**over))


@pytest.mark.parametrize("doc, want", [
    ({**RUN, "cycles": {"sleep_resume": CYCLE}}, "`cycles` is a list of {name, kind, device, after, hold_s"),
    ({**RUN, "cycles": ["sleep_resume"]}, r"cycles\[0\] is a mapping"),
    ({**RUN, "cycles": [CYCLE, CYCLE]}, r"cycles\[1\] \(sleep_resume\): 'sleep_resume' is named twice"),
    ({**RUN, "cycles": [{k: v for k, v in CYCLE.items() if k != "expect"}]},
     "`expect` says what must hold after the return; a cycle has one"),
    ({**RUN, "stills": [{"name": "sleep_resume_after", "device": "app"}]},
     "the still sleep_resume_after on app is this cycle's own moment; name the still something else"),
    ({"harness_run": 1, "dial": "five", "devices": {"app": {}}, "cycles": [CYCLE]},
     "`cycles` run inside a `run:` spec's first run, and this is a `dial:` spec; a cycle in a dial is not built"),
])
def test_a_malformed_list_or_a_clash_with_a_still_is_refused_by_name(doc, want):
    with pytest.raises(rs.SpecError, match=want):
        rs.validate(doc)


def test_cycles_in_a_scene_are_refused_by_name():
    from test_scene import SPEC as SCENE
    with pytest.raises(rs.SpecError, match="this is a `scene:` spec; a cycle in a scene is not built"):
        rs.validate({**SCENE, "cycles": [{**CYCLE, "device": "a"}]})
    rs.validate(dict(SCENE))


def test_a_cycle_calls_only_the_host_methods_its_expectations_need():
    def needs(**expect):
        return cy.from_spec(spec(expect=expect))[0].needs()
    assert needs(session=True) == ["background", "foreground", "session"]
    assert needs(same_process=True) == ["background", "foreground", "process"]
    assert needs(absent=["boot"]) == needs(foreground_line="x") == ["background", "foreground", "log"]
    assert needs(probes=["mesh"]) == ["background", "foreground", "probe"]


# ─── the host part ───────────────────────────────────────────────────────────

def test_a_host_registers_a_lifecycle_part_and_a_misspelt_one_is_refused():
    part = SimpleNamespace(background=lambda d, s: True, foreground=lambda d, s: True)
    assert ports.register("h", lifecycle=part).lifecycle is part
    assert ports.register("h").lifecycle is None
    with pytest.raises(hc.HarnessError, match=r"unknown part\(s\) \['lifecycles'\]"):
        ports.register("h", lifecycles=part)


# ─── a good resume ───────────────────────────────────────────────────────────

def test_a_good_resume_passes_and_its_row_says_how_long_each_thing_took():
    row, app, k = play()
    assert row == {
        "name": "sleep_resume", "kind": "background", "device": "app", "after": "end", "step": 21,
        "status": "pass", "why": "", "hold_s": 45, "resume_within_s": 20, "held_s": 45.0,
        "background_line_s": 0.5, "foreground_line_s": 1.0, "probes_s": 2.0,
        "process_before": BEFORE, "process_after": BEFORE, "probes": ["node_api", "mesh"],
        "background_at": EPOCH, "foreground_at": EPOCH + 45, "seconds": 47.0}


def test_the_engine_s_order_is_read_send_hold_return_wait_then_judge():
    _, app, k = play()
    assert app.calls == [
        "process", "session",                                   # 1. what it is before
        "background", "log", "log",                             # 2. sent back; the log read until the line is there
        "foreground", "log", "probe", "log", "probe", "log", "probe", "probe", "probe",   # 3. until line and probes
        "process",                                              # 4. the same process
        "log",                                                  # 5. nothing that says a second start
        "session"]                                              # 6. the session still works
    assert k.slept == [0.5, 44.5, 0.5, 0.5, 0.5, 0.5], \
        "the log is read every half second until the line is seen, then the rest of the hold is one sleep"
    assert sum(k.slept[:2]) == 45, "the app stays in the background for hold_s"


def test_since_s_is_a_wall_clock_epoch_read_before_each_of_the_two_calls():
    row, app, k = play()
    assert app.since == [EPOCH, EPOCH, EPOCH + 45, EPOCH + 45, EPOCH + 45, EPOCH], \
        "the background line and the absent lines since `background`, the foreground line since `foreground`"
    assert (app.out_at, app.back_at) == (row["background_at"], row["foreground_at"]) == (EPOCH, EPOCH + 45)
    assert all(isinstance(s, float) and s > 1.7e9 for s in app.since), "an epoch a host can hand to its log, not " \
                                                                       "the engine's monotonic clock"
    assert k.now() < 6000, "the fake's monotonic clock is nowhere near the epoch, so the two cannot be mixed up"


# ─── what is judged, each shown red ──────────────────────────────────────────

def test_a_restart_is_a_fail_that_names_both_pids():
    row, app, _ = play(restart=True)
    assert row["status"] == "fail"
    assert row["why"] == ("restarted: pid 4211 → 4780 (started 2026-12-13T10:00:01Z → 2026-12-13T10:04:22Z)")
    assert (row["process_before"], row["process_after"]) == (BEFORE, AFTER)
    assert row["foreground_line_s"] == 1.0, "what did resume is still timed"


def test_the_same_pid_with_another_start_is_a_restart_too_and_the_same_process_is_not():
    assert cy.restarted({"pid": 7, "started": "a"}, {"pid": 7, "started": "b"}) == \
        "restarted: pid 7 → 7 (started a → b)"
    assert cy.restarted({"pid": 7, "started": "a"}, {"pid": 8, "started": "a"}) == "restarted: pid 7 → 8"
    assert cy.restarted({"pid": 7, "started": "a"}, {"pid": 7, "started": "a"}) == ""
    row, _, _ = play(spec(expect={"session": True}), restart=True)
    assert row["status"] == "pass" and row["process_before"] is None, \
        "a cycle that does not ask for the same process does not read it"


def test_a_foreground_line_never_logged_is_a_fail_naming_the_line_and_how_long_it_waited():
    row, app, k = play(fg_after=None)
    assert row["status"] == "fail"
    assert row["why"] == ("foreground_line /LIFECYCLE foreground/ was not seen in the log within 20 s of the return "
                          "(waited 20.0 s)")
    assert row["foreground_line_s"] is None and row["probes_s"] == 2.0 and row["background_line_s"] == 0.5
    assert k.t == 65.0, "it waited resume_within_s after the hold and no longer"
    assert app.calls[-3:] == ["process", "log", "session"], "the rest is still judged"


def test_a_background_line_never_logged_is_a_fail_naming_the_line_and_the_hold():
    row, app, k = play(bg_after=None)
    assert row["status"] == "fail" and row["background_line_s"] is None
    assert row["why"] == ("background_line /LIFECYCLE background/ was not seen in the log in the 45 s the app was "
                          "in the background")
    assert app.calls.count("foreground") == 1 and row["held_s"] == 45.0, "the app is brought back all the same"
    late, _, _ = play(bg_after=44.9)
    assert late["status"] == "pass" and late["background_line_s"] == 45.0, "the log is read once more as the hold ends"


def test_a_probe_that_never_turns_true_is_a_fail_naming_it_and_its_last_answer():
    row, _, k = play(probes_after=None)
    assert row["status"] == "fail" and row["probes_s"] is None and row["foreground_line_s"] == 1.0
    assert row["why"] == ("probe(s) ['mesh'] were not true within 20 s of the return (waited 20.0 s; last answer "
                          '{"mesh": false, "node_api": true})')
    slow, _, _ = play(probes_after=19.5)
    assert slow["status"] == "pass" and slow["probes_s"] == 19.5


def test_a_line_that_must_be_absent_is_a_fail_quoting_it():
    row, app, _ = play(second_start=True)
    assert row["status"] == "fail"
    assert row["why"] == ("absent[0] /runtime starting/ matched a line logged after the app went to the "
                          "background: 'I/ciris: runtime starting'")
    assert app.since[-1] == EPOCH, "the lines read are those since the background call: the first start, ten " \
                                   "minutes before the cycle, is not this cycle's"
    quiet, _, _ = play()
    assert quiet["status"] == "pass", "the first start alone is not a second one"


def test_a_second_start_logged_while_the_app_is_in_the_background_is_seen_too():
    k = Clock()
    app = App(k)
    app.extra.append((EPOCH + 31.0, "I/ciris: runtime starting"))
    row, _, _ = play(app=app)
    assert row["status"] == "fail" and "absent[0] /runtime starting/" in row["why"]


def test_a_quoted_line_is_scrubbed_and_cut():
    k = Clock()
    app = App(k)
    app.extra.append((EPOCH + 1, "runtime starting with token=abcdef0123456789 and password hunter2secret "
                                 + "x" * 400))
    row, _, _ = play(app=app, runner_kw={"secrets": ("hunter2secret",)})
    quoted = row["why"].split("background: ", 1)[1]
    assert "abcdef0123456789" not in quoted and "hunter2secret" not in quoted and "[redacted]" in quoted
    assert quoted.endswith(" ...'") and len(quoted) <= cy.QUOTE_MAX + 8, "a log line can be any length; a row is not"


def test_a_session_dead_after_the_return_is_a_fail():
    row, _, _ = play(sessions=(True, False))
    assert row["status"] == "fail" and row["why"] == ("the host's lifecycle.session answered false after the "
                                                      "return: the session the first run made no longer works")


def test_a_session_dead_before_the_cycle_is_an_error_and_the_app_is_never_sent_back():
    row, app, k = play(sessions=(False, True))
    assert row["status"] == "error"
    assert row["why"] == ("the host's lifecycle.session answered false before the cycle: the session was already "
                          "dead, so the cycle cannot judge a resume")
    assert "background" not in app.calls and k.slept == [] and row["background_at"] is None


def test_every_failure_found_is_in_the_row_and_the_status_is_the_worst():
    row, _, _ = play(restart=True, second_start=True, fg_after=None, sessions=(True, False))
    assert row["status"] == "fail"
    for part in ("foreground_line /LIFECYCLE foreground/ was not seen", "restarted: pid 4211 → 4780",
                 "absent[0] /runtime starting/ matched", "lifecycle.session answered false after the return"):
        assert part in row["why"], part


# ─── the part: missing, partial, raising, declining, answering nonsense ──────

def test_a_host_without_the_part_leaves_the_cycle_unimplemented_by_name():
    ports.register("h")
    k = Clock()
    (wanted,) = cy.from_spec(RUN)
    row = cy.Runner([wanted], {"app": object()}, default="app", sleep=k.sleep, now=k.now, wall=k.wall).run(wanted, 3)
    assert row["status"] == "unimplemented" and "the host registers no `lifecycle` part" in row["why"]
    assert "harness_ports.register(lifecycle=...)" in row["why"] and k.slept == []


def test_the_part_is_the_registered_host_s_when_none_is_handed_in():
    k = Clock()
    app = App(k)
    ports.register("h", lifecycle=app)
    (wanted,) = cy.from_spec(RUN)
    row = cy.Runner([wanted], {"app": object()}, default="app", sleep=k.sleep, now=k.now, wall=k.wall).run(wanted, 3)
    assert row["status"] == "pass" and app.calls[2] == "background"


def test_a_part_without_a_method_the_cycle_needs_is_unimplemented_naming_the_method():
    k = Clock()
    app = App(k)
    part = SimpleNamespace(background=app.background, foreground=app.foreground, session=app.session)
    row, _, _ = play(app=part, clock=k)
    assert row["status"] == "unimplemented"
    assert row["why"] == ("the host's `lifecycle` part has no ['process', 'log', 'probe'], which this cycle's "
                          "`expect` needs (it calls ['background', 'foreground', 'process', 'log', 'session', "
                          "'probe'])")
    assert app.calls == [], "nothing is sent to the background by a part that cannot say what happened"
    row, _, _ = play(spec(expect={"session": True}), app=part, clock=k)
    assert row["status"] == "pass", "a host implements what its specs ask, and no more"


def test_a_device_this_process_does_not_drive_is_unimplemented():
    k = Clock()
    (wanted,) = cy.from_spec(RUN)
    row = cy.Runner([wanted], {}, part=App(k), sleep=k.sleep, now=k.now, wall=k.wall).run(wanted, 3)
    assert row["status"] == "unimplemented" and row["why"] == "device app is not driven by this process"


@pytest.mark.parametrize("method, nth, sent, last", [
    ("process", 1, 0, "process"), ("session", 1, 0, "session"),          # before the app is sent anywhere
    ("background", 1, 1, "foreground"),                                   # where the app is then is not known
    ("log", 1, 1, "foreground"), ("log", 2, 1, "foreground"),             # while it is in the background
    ("foreground", 1, 1, "foreground"),                                   # the way back itself: not called again
    ("probe", 1, 1, "probe"), ("process", 2, 1, "process"), ("log", 6, 1, "log"), ("session", 2, 1, "session"),
])
def test_a_host_method_that_raises_is_an_error_with_the_method_s_name(method, nth, sent, last):
    row, app, _ = play(raises={method: nth})
    assert row["status"] == "error"
    assert row["why"] == f"the host's lifecycle.{method} raised RuntimeError: {method} broke"
    assert app.calls.count("background") == app.calls.count("foreground") == sent, \
        "an app that was sent to the background is brought back exactly once, whatever broke"
    assert app.calls[-1] == last, "and nothing else is asked of the host after the error"


def test_a_part_that_declines_is_an_error_and_a_declined_background_is_not_brought_back():
    row, app, k = play(declines=("background",))
    assert row["status"] == "error" and "lifecycle.background declined (it answered false)" in row["why"]
    assert "foreground" not in app.calls and k.slept == []
    row, app, _ = play(declines=("foreground",))
    assert row["status"] == "error"
    assert "lifecycle.foreground declined (it answered false): the app was left in the background" in row["why"]
    assert app.calls.count("foreground") == 1


@pytest.mark.parametrize("answers, status, want", [
    ({"process": {"pid": "4211", "started": "x"}}, "error",
     "lifecycle.process answered {'pid': '4211', 'started': 'x'}, not {\"pid\": int, \"started\": str}"),
    ({"process": {"pid": True, "started": "x"}}, "error", "lifecycle.process answered"),
    ({"process": {"pid": 4211}}, "error", "lifecycle.process answered {'pid': 4211}"),
    ({"process": 4211}, "error", "lifecycle.process answered 4211"),
    ({"log": None}, "error", "lifecycle.log answered NoneType, not the log's lines"),
    ({"log": "LIFECYCLE background"}, "error", "lifecycle.log answered str, not the log's lines"),
    ({"log": 7}, "error", "lifecycle.log answered int, not the log's lines"),
    ({"probe": ["node_api", "mesh"]}, "error",
     "lifecycle.probe answered ['node_api', 'mesh'], not a mapping of probe name to true or false"),
    ({"probe": {"node_api": True}}, "unimplemented",
     "the host's lifecycle.probe answers no ['mesh'] (it answers ['node_api'])"),
])
def test_an_answer_of_the_wrong_shape_names_the_method(answers, status, want):
    row, _, _ = play(answers=answers)
    assert row["status"] == status and want in row["why"]


def test_a_log_that_breaks_while_its_lines_are_read_is_an_error_naming_it():
    def lines():
        yield "I/ciris: LIFECYCLE background"
        raise OSError("adb: device offline")
    k = Clock()
    app = App(k)
    app.log = lambda device, screen, since_s: lines()
    row, _, _ = play(app=app)
    assert row["status"] == "error"
    assert row["why"] == "the host's lifecycle.log raised OSError as its lines were read: adb: device offline"
    assert app.calls[-1] == "foreground", "the app was in the background by then, and is brought back"


def test_a_probe_answer_that_is_not_true_is_not_true():
    row, _, _ = play(answers={"probe": {"node_api": "up", "mesh": 1}})
    assert row["status"] == "fail" and "probe(s) ['node_api', 'mesh'] were not true" in row["why"]


# ─── the mesh deadline ───────────────────────────────────────────────────────

def test_the_hold_stops_at_the_mesh_deadline_and_the_cycle_is_an_error_not_a_verdict_on_the_app():
    k = Clock()
    row, app, _ = play(app=App(k), runner_kw={"deadline": k.now() + 10.0})
    assert row["status"] == "error"
    assert row["why"] == "the mesh deadline cut the hold at 10 s of 45 s; the cycle was not judged"
    assert k.slept == [0.5, 9.5] and k.t == 10.0, "nothing is held past the deadline"
    assert row["held_s"] == 10.0 and app.calls[-1] == "foreground", "and the app is brought back"


def test_the_wait_for_the_resume_stops_at_the_mesh_deadline_too():
    k = Clock()
    row, app, _ = play(app=App(k, fg_after=None), runner_kw={"deadline": k.now() + 48.2})
    assert row["status"] == "error"
    assert row["why"] == "the mesh deadline cut the wait for the resume at 3.2 s of 20 s; the cycle was not judged"
    assert k.t == 48.2 and app.calls.count("foreground") == 1 and "process" not in app.calls[3:]
    k = Clock()
    row, _, _ = play(app=App(k), runner_kw={"deadline": k.now() + 48.2})
    assert row["status"] == "pass", "a resume that is whole before the deadline is judged as usual"


def test_the_run_s_deadline_is_the_clip_limit_from_now_as_the_pace_s_is():
    k = Clock()
    assert fr._deadline(SimpleNamespace(clip_limit_s=120.0), k.now) == k.now() + 120.0
    assert fr._deadline(SimpleNamespace(), k.now) is None
    run = fr._cycles(RUN, SimpleNamespace(clip_limit_s=30.0), {"app": object()}, "app", now=k.now)
    assert run.deadline == k.now() + 30.0 and [w.name for w in run.wanted] == ["sleep_resume"]
    assert fr._cycles({**RUN, "cycles": []}, SimpleNamespace(), {}, "app") is None
    assert fr._cycles(RUN, SimpleNamespace(), {}, "app", only="other") is None, "another leg's cycles are not ours"
    assert fr._cycles(None, SimpleNamespace(), {}, "app") is None


def test_a_row_s_arrow_does_not_break_a_console_that_cannot_encode_it():
    said: list = []

    def cp1252(line):
        line.encode("cp1252")
        said.append(line)
    fr._say("cycle sleep_resume on app: fail (restarted: pid 4211 → 4780)", out=cp1252)
    fr._say("cycle sleep_resume on app: pass", out=cp1252)
    assert said == ["cycle sleep_resume on app: fail (restarted: pid 4211 ? 4780)", "cycle sleep_resume on app: pass"]
    with pytest.raises(UnicodeEncodeError):
        cp1252("pid 4211 → 4780")


# ─── when a cycle runs ───────────────────────────────────────────────────────

def step(n, device="app"):
    return cp.Step(n, "CSD-083", "press", f"press {n}", inst=f"i{n}", device=device)


def runner(doc, **kw):
    k = Clock()
    app = App(k, sessions=[True] * 8)
    return cy.Runner(cy.from_spec(rs.validate(doc)), {"app": object()}, default="app", part=app, sleep=k.sleep,
                     now=k.now, wall=k.wall, **kw), app, k


def test_a_cycle_runs_after_its_step_on_its_device_and_an_end_cycle_when_the_first_run_passed():
    doc = {**RUN, "cycles": [{**CYCLE, "name": "mid", "after": 2}, CYCLE]}
    run, app, _ = runner(doc)
    run.after_step(step(1))
    run.after_step(step(2, device="other"))
    assert run.rows == [] and app.calls == []
    run.after_step(step(2))
    assert [(x["name"], x["step"], x["status"]) for x in run.rows] == [("mid", 2, "pass")]
    run.after_step(step(2))
    run.after_step(step(3))
    assert len(run.rows) == 1, "a cycle runs once"
    rows = run.finish(True)
    assert [(x["name"], x["step"], x["status"]) for x in rows] == [("mid", 2, "pass"), ("sleep_resume", 3, "pass")]
    assert run.finish(False, "later") == rows and len(rows) == 2, "a second call changes nothing"


def test_a_step_with_no_device_is_the_run_s_only_device_s():
    run, _, _ = runner(spec(after=1))
    run.after_step(SimpleNamespace(n=1, device=None))
    assert [x["status"] for x in run.rows] == ["pass"]


def test_a_cycle_after_a_failed_first_run_is_not_attempted_and_says_so():
    doc = {**RUN, "cycles": [{**CYCLE, "name": "mid", "after": 1}, {**CYCLE, "name": "late", "after": 9}, CYCLE]}
    run, app, k = runner(doc)
    run.after_step(step(1))
    calls = list(app.calls)
    rows = run.finish(False, "step 2: the app drew no input_setup_you_name")
    assert [(x["name"], x["status"]) for x in rows] == [("mid", "pass"), ("late", "fail"), ("sleep_resume", "fail")]
    assert rows[2]["why"] == ("not attempted: the first run did not pass (step 2: the app drew no "
                              "input_setup_you_name), so there is no resume to judge")
    assert app.calls == calls and rows[2]["background_at"] is None, "the host is not asked anything"


def test_a_cycle_whose_step_never_ran_in_a_run_that_passed_is_an_error_by_name():
    doc = {**RUN, "cycles": [{**CYCLE, "after": 40}]}
    run, app, _ = runner(doc)
    for n in (1, 2, 3):
        run.after_step(step(n))
    (row,) = run.finish(True)
    assert (row["status"], row["why"]) == ("error", "step 40 never ran on device app") and app.calls == []
    run, _, _ = runner(RUN)
    assert run.finish(True)[0]["why"] == "device app ran no step"


# ─── stills and the cut list ─────────────────────────────────────────────────

class Shooter:
    """A Screen with `screenshot`, saying into `order` when it was asked."""

    def __init__(self, order):
        self.order = order

    def screenshot(self, path):
        self.order.append("shot")
        Path(path).write_bytes(b"\x89PNG\r\n\x1a\n" + b"the same screen")
        return True


def filmed(tmp_path, doc=RUN, **app_kw):
    order: list = []
    k = Clock()
    app = App(k, order=order, **app_kw)
    screen = Shooter(order)
    camera = stills.Camera(tmp_path / "stills", [], {"app": screen}, default="app", frames=2, interval_s=0.4,
                           sleep=lambda s: order.append("frame wait"))
    tl = cap.Timeline(now=k.now)
    run = cy.Runner(cy.from_spec(doc), {"app": screen}, default="app", part=app, camera=camera, timeline=tl,
                    sleep=k.sleep, now=k.now, wall=k.wall)
    return run, camera, tl, order


def test_with_a_camera_a_still_is_taken_before_the_background_and_one_after_the_return(tmp_path):
    run, camera, tl, order = filmed(tmp_path)
    run.after_step(step(21))
    run.finish(True)
    shot = ["shot", "frame wait", "shot"]
    assert order[:2] == ["process", "session"] and order[2:5] == shot and order[5] == "background"
    assert order[-4:] == ["session", *shot], "the second still is taken once the cycle is judged"
    before, after = camera.taken
    assert (before["name"], after["name"]) == ("sleep_resume_before", "sleep_resume_after")
    for s in (before, after):
        assert (s["status"], s["device"], s["step"], s["after"]) == ("pass", "app", 21, "end")
        assert len(s["frames"]) == 1 and s["floor"] == 0.0, "the same Camera: a second frame and a noise floor"
        assert (tmp_path / "stills" / s["path"]).is_file()
    assert before["caption"] == "cycle sleep_resume: before the app goes to the background"
    manifest = json.loads(camera.write_manifest().read_text(encoding="utf-8"))
    assert [s["name"] for s in manifest["stills"]] == ["sleep_resume_before", "sleep_resume_after"]
    assert manifest["status"] == "pass"


def test_the_cut_list_marks_when_the_app_went_back_and_when_it_returned(tmp_path):
    run, _, tl, _ = filmed(tmp_path)
    run.after_step(step(21))
    run.finish(True)
    assert [(x["name"], x["kind"], x["device"], x["edge"], x["t"]) for x in tl.cuts] == [
        ("cycle sleep_resume", "cycle", "app", "background", 0.0),
        ("cycle sleep_resume", "cycle", "app", "foreground", 45.0)]


def test_a_cycle_that_did_not_run_leaves_both_moments_in_the_manifest_as_errors(tmp_path):
    run, camera, _, order = filmed(tmp_path, sessions=(False,))
    run.after_step(step(21))
    run.finish(True)
    assert "shot" not in order
    assert [(s["name"], s["status"]) for s in camera.taken] == [("sleep_resume_before", "error"),
                                                               ("sleep_resume_after", "error")]
    assert camera.taken[0]["why"].startswith("cycle sleep_resume did not run: the host's lifecycle.session "
                                             "answered false before the cycle")
    run, camera, _, order = filmed(tmp_path / "red")
    run.finish(False, "step 2 went red")
    assert [s["status"] for s in camera.taken] == ["error", "error"] and "shot" not in order
    assert "not attempted: the first run did not pass (step 2 went red)" in camera.taken[1]["why"]


def test_a_cycle_that_broke_after_its_first_still_still_takes_the_second(tmp_path):
    run, camera, _, order = filmed(tmp_path, raises={"probe": 1})
    run.after_step(step(21))
    (row,) = run.finish(True)
    assert row["status"] == "error" and [s["status"] for s in camera.taken] == ["pass", "pass"], \
        "what the app showed when the cycle ended is evidence"


# ─── the run command, on the agent's example ─────────────────────────────────

STEPS = [cp.Step(i, "CSD-083", "press", f"press {x}", inst=x, device="app") for i, x in
         enumerate(("start", "next", "apply"), 1)]


@pytest.fixture()
def run_cmd(tmp_path, monkeypatch):
    """`ciris-harness run new_id --spec <the agent's sleep_resume.yaml> ...` with the cards, the app, the drive and
    the clocks faked, and a fake app registered as the host's `lifecycle` part. go(app_kw, *argv, red=<a failure the
    drive raises after its first step>) -> (rc, the record, the app, the order of events)."""
    order: list = []
    trace = SimpleNamespace(exit="new_id", steps=STEPS, answers={},
                            as_dict=lambda: {"exit": "new_id", "steps": len(STEPS)})
    monkeypatch.setattr(fr.cp, "Journey", lambda: SimpleNamespace())
    monkeypatch.setattr(fr.cp, "plan", lambda *a, **k: trace)
    monkeypatch.setattr(fr, "observe", lambda j, drv: {"drawn": None, "says": "", "answers": {}})
    monkeypatch.setattr(fr, "_screen", lambda url: Shooter(order))
    monkeypatch.setattr(rr.Recorder, "provenance", lambda self, j, dial=None: None)
    box: dict = {}

    def drive(t, drv, texts, node_url, *a, after_step=None, **kw):
        for st in t.steps:
            order.append(f"step {st.n}")
            if after_step is not None:
                after_step(st)
            if box.get("red"):
                raise dr.DriveFailure(box["red"])
        return {"steps": [{"n": s.n} for s in t.steps], "holds": []}
    monkeypatch.setattr(fr, "drive_trace", drive)
    real = fr._cycles
    monkeypatch.setattr(fr, "_cycles", lambda *a, **kw: real(*a, **kw, sleep=box["k"].sleep, now=box["k"].now,
                                                             wall=box["k"].wall))
    doc = yaml.safe_load(EXAMPLE.read_text(encoding="utf-8"))
    (tmp_path / "sleep_resume.yaml").write_text(yaml.safe_dump({**doc, "stills_floor": {"interval_s": 0}}),
                                                encoding="utf-8")
    box["doc"] = doc

    def go(app_kw=None, *argv, red=None, spec_doc=None, parts=None, seen=None):
        order.clear()
        box["k"], box["red"] = Clock(), red
        app = App(box["k"], order=order, **(app_kw or {}))
        if seen is not None:
            seen["app"] = app
        ports.reset()
        ports.register("CIRISAgent", lifecycle=app, **(parts or {}))
        if spec_doc is not None:
            (tmp_path / "sleep_resume.yaml").write_text(yaml.safe_dump(spec_doc), encoding="utf-8")
        rc = fr.main(["run", "new_id", "--record", str(tmp_path / "r.json"), "--spec",
                      str(tmp_path / "sleep_resume.yaml"), "--device", "app", "--capture-dir",
                      str(tmp_path / "cap"), *argv])
        return rc, json.loads((tmp_path / "r.json").read_text(encoding="utf-8")), app, list(order)
    go.doc = doc
    return go


def test_the_agent_s_example_is_a_spec_the_engine_takes():
    doc = rs.load(EXAMPLE)
    (one,) = cy.from_spec(doc)
    assert (one.name, one.device, one.after, one.hold_s, one.resume_within_s) == ("sleep_resume", "app", "end", 45,
                                                                                 20)
    assert one.expect == EXPECT, "the agent's lines: LIFECYCLE background, LIFECYCLE foreground"
    assert one.hold_s > 30, "longer than the node's 30 s grace, or the sleep is never reached"
    assert "NOT WIRED IN CIRISAgent" in EXAMPLE.read_text(encoding="utf-8")


def test_the_example_plays_a_good_resume(run_cmd, capsys):
    rc, rec, app, order = run_cmd()
    assert rc == 0 and rec["ok"] is True
    (row,) = rec["cycles"]
    assert (row["status"], row["why"], row["step"]) == ("pass", "", 3)
    assert (row["background_line_s"], row["foreground_line_s"], row["probes_s"]) == (0.5, 1.0, 2.0)
    assert row["process_before"] == row["process_after"] == BEFORE and row["probes"] == ["node_api", "mesh"]
    assert order[:5] == ["step 1", "step 2", "step 3", "process", "session"], \
        "an `end` cycle runs once the first run has passed, not during it"
    assert "cycle sleep_resume on app: pass" in capsys.readouterr().out


def test_the_example_plays_a_restart(run_cmd, capsys):
    rc, rec, app, _ = run_cmd({"restart": True, "second_start": True})
    (row,) = rec["cycles"]
    assert row["status"] == "fail" and row["why"].startswith("restarted: pid 4211 → 4780")
    assert "absent[0] /runtime starting/ matched a line" in row["why"]
    assert (row["process_before"], row["process_after"]) == (BEFORE, AFTER)
    assert rc == 0 and rec["ok"] is True, "the exit code and `ok` are the first run's; the leg reads the cycles"
    assert "cycle sleep_resume on app: fail (restarted: pid 4211 → 4780" in capsys.readouterr().out


def test_the_example_plays_a_resume_that_never_logs_the_foreground_line(run_cmd):
    rc, rec, app, _ = run_cmd({"fg_after": None})
    (row,) = rec["cycles"]
    assert row["status"] == "fail" and row["foreground_line_s"] is None and row["probes_s"] == 2.0
    assert row["why"] == ("foreground_line /LIFECYCLE foreground/ was not seen in the log within 20 s of the return "
                          "(waited 20.0 s)")


def test_a_first_run_that_went_red_leaves_its_cycles_not_attempted(run_cmd):
    rc, rec, app, order = run_cmd(red="step 1: the app drew no btn_start")
    assert rc == 1 and rec["ok"] is False
    (row,) = rec["cycles"]
    assert row["status"] == "fail" and row["why"].startswith("not attempted: the first run did not pass (step 1: ")
    assert order == ["step 1"], "nothing was sent to the background"


def test_a_cycle_named_after_a_step_runs_between_that_step_and_the_next(run_cmd):
    doc = {**run_cmd.doc, "cycles": [{**run_cmd.doc["cycles"][0], "after": 2}]}
    rc, rec, app, order = run_cmd(spec_doc=doc)
    assert rc == 0 and rec["cycles"][0]["step"] == 2 and rec["cycles"][0]["status"] == "pass"
    assert order.index("step 2") < order.index("background") < order.index("foreground") < order.index("step 3")


def test_with_capture_stills_the_cycle_s_two_moments_are_in_the_manifest_after_the_run_s_own(run_cmd, tmp_path):
    doc = {**run_cmd.doc, "stills_floor": {"interval_s": 0},
           "stills": [{"name": "done", "device": "app", "caption": "where the first run ends"}]}
    rc, rec, app, order = run_cmd(None, "--capture", "stills", spec_doc=doc)
    manifest = json.loads((tmp_path / "cap" / "stills" / "manifest.json").read_text(encoding="utf-8"))
    assert [(s["name"], s["status"], s["step"]) for s in manifest["stills"]] == [
        ("done", "pass", 3), ("sleep_resume_before", "pass", 3), ("sleep_resume_after", "pass", 3)]
    assert all(len(s["frames"]) == 1 and s["floor"] == 0.0 for s in manifest["stills"])
    assert order.index("step 3") < order.index("shot") < order.index("background"), \
        "the run's own `end` still is taken at the last step, before the app is sent away"
    assert rec["stills"]["taken"] == 3 and rec["stills"]["status"] == "pass"
    cuts = json.loads((tmp_path / "cap" / "cuts.json").read_text(encoding="utf-8"))["cuts"]
    assert [(x["kind"], x.get("edge")) for x in cuts if x["kind"] == "cycle"] == [("cycle", "background"),
                                                                                  ("cycle", "foreground")]
    assert {x["name"] for x in cuts if x["kind"] == "still"} == {"done", "sleep_resume_before", "sleep_resume_after"}


def test_capture_stills_on_a_spec_with_cycles_and_no_stills_still_has_a_camera(run_cmd, tmp_path):
    rc, rec, _, order = run_cmd(None, "--capture", "stills")
    manifest = json.loads((tmp_path / "cap" / "stills" / "manifest.json").read_text(encoding="utf-8"))
    assert [s["name"] for s in manifest["stills"]] == ["sleep_resume_before", "sleep_resume_after"]
    rc, rec, _, order = run_cmd(None, "--capture", "none")
    assert "shot" not in order and "stills" not in rec and rec["cycles"][0]["status"] == "pass"


def test_a_clip_keeps_running_across_the_cycle(run_cmd, tmp_path):
    from test_clips import recorder
    part = recorder()
    seen: dict = {}

    def record(device, screen, path):
        rec_ = part(device, screen, path)
        stop = rec_.stop

        def stopped():
            seen["cycle rows when the clip stopped"] = len(seen["app"].calls)
            return stop()
        rec_.stop = stopped
        return rec_
    rc, rec, app, order = run_cmd(None, "--capture", "clips", parts={"record": record}, seen=seen)
    assert rc == 0 and rec["clips"]["status"] == "pass" and rec["cycles"][0]["status"] == "pass"
    assert len(part.made) == 1, "one clip for the device, not one before the cycle and one after"
    assert seen["cycle rows when the clip stopped"] == len(app.calls) and app.calls[-1] == "session", \
        "the clip is stopped after the cycle's last read"
    cuts = json.loads((tmp_path / "cap" / "cuts.json").read_text(encoding="utf-8"))["cuts"]
    kinds = [(x["kind"], x.get("edge")) for x in cuts if x["kind"] in ("clip", "cycle")]
    assert kinds == [("clip", "start"), ("cycle", "background"), ("cycle", "foreground"), ("clip", "stop")]


def test_dial_run_runs_no_cycles_and_says_so(tmp_path, monkeypatch):
    from ciris_harness import card_coordinator as cc
    from ciris_harness import card_dial as cd
    plan = SimpleNamespace(dial="five", order=[], steps=[], texts={}, as_dict=lambda: {}, lines=lambda: [])
    monkeypatch.setattr(cd, "load_dial", lambda p: SimpleNamespace(devices={}))
    monkeypatch.setattr(cd, "resolve", lambda dial, j: plan)
    monkeypatch.setattr(fr.cp, "Journey", lambda: SimpleNamespace())
    monkeypatch.setattr(rr.Recorder, "provenance", lambda self, j, dial=None: None)
    monkeypatch.setattr(cc.Coordinator, "run", lambda self, steps, after_step=None: SimpleNamespace(
        steps=[], observations={}, ok=True, failure=None, seconds=0, as_dict=lambda: {}))
    (tmp_path / "devices.json").write_text("{}", encoding="utf-8")
    (tmp_path / "s.yaml").write_text(yaml.safe_dump(RUN), encoding="utf-8")
    (tmp_path / "five.yaml").write_text("{}", encoding="utf-8")
    assert fr.main(["dial", "run", str(tmp_path / "five.yaml"), "--devices", str(tmp_path / "devices.json"),
                    "--spec", str(tmp_path / "s.yaml"), "--capture", "none", "--record",
                    str(tmp_path / "d.json")]) == 0
    (row,) = json.loads((tmp_path / "d.json").read_text(encoding="utf-8"))["cycles"]
    assert row == {"name": "sleep_resume", "device": "app", "status": "unimplemented",
                   "why": "`dial run` runs no cycles; a cycle runs inside `run` (a leg's first run)"}


# ─── the leg ─────────────────────────────────────────────────────────────────

def good_row(**over):
    return {"name": "sleep_resume", "kind": "background", "device": "app", "after": "end", "step": 21,
            "status": "pass", "why": "", "hold_s": 45, "resume_within_s": 20, "held_s": 45.0,
            "background_line_s": 0.5, "foreground_line_s": 1.0, "probes_s": 2.0, "process_before": BEFORE,
            "process_after": BEFORE, "probes": ["node_api", "mesh"], "background_at": EPOCH,
            "foreground_at": EPOCH + 45, "seconds": 47.0, **over}


class CyclingCommand:
    """The first run's subprocess, faked: writes the record the real one would, with these cycle rows."""

    def __init__(self, rows=None, rc=0):
        self.argvs, self.rows, self.rc = [], rows, rc

    def __call__(self, argv, cwd, limit, log, env=None):
        self.argvs.append(argv)
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text("ran\n", encoding="utf-8")
        if "--record" in argv and "run" in argv[:4]:
            doc = {"command": "run", "ok": self.rc == 0}
            if self.rows is not None:
                doc["cycles"] = self.rows
            p = Path(argv[argv.index("--record") + 1])
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps(doc), encoding="utf-8")
        return self.rc, "" if self.rc == 0 else "it went red"


def leg(tmp_path, cmd, req=None, doc=RUN):
    (tmp_path / "runs").mkdir(exist_ok=True)
    (tmp_path / "runs" / "sleep.yaml").write_text(yaml.safe_dump(doc), encoding="utf-8")
    req = req or pl.Request(mode="run", target="new_id", spec="runs/sleep.yaml", device="app")
    run = pl.LegRun(FakeHost(), pl.Leg("android", tmp_path / "w", tmp_path / "e"), req, tmp_path / "records",
                    capped.MeshClock(capped.clamp(20)), root=tmp_path, command=cmd,
                    capture_dir=tmp_path / "capture")
    return run.run()


def test_the_leg_hands_the_first_run_the_spec_its_device_and_the_mesh_clock_and_reads_the_row_back(tmp_path):
    cmd = CyclingCommand([good_row()])
    doc = leg(tmp_path, cmd)
    (argv,) = cmd.argvs
    assert argv[argv.index("--spec") + 1] == "runs/sleep.yaml" and argv[argv.index("--device") + 1] == "app"
    assert argv[argv.index("--capture") + 1] == "none", "no capture was asked for, so the spec's stills are not taken"
    assert 1100 < float(argv[argv.index("--clip-limit-s") + 1]) <= 1200, "what is left of the mesh's 20 minutes"
    row = next(m for m in doc["mode"] if m["name"] == "cycles")
    assert row["verdict"] == "pass" and row["cycles"] == [good_row()] and row["seconds"] == 47.0
    assert row["detail"] == ("1 of 1 cycle(s) resumed; sleep_resume: resumed (background line after 0.5 s, "
                             "foreground line after 1 s, probes true after 2 s)")
    assert doc["verdict"] == "pass" and "cycles PASS 47s" in doc["board"]
    assert [m["name"] for m in doc["mode"]] == ["first run new_id", "cycles"]


def test_a_cycle_that_failed_fails_the_leg_though_the_first_run_passed(tmp_path):
    bad = good_row(status="fail", why="restarted: pid 4211 → 4780", process_after=AFTER)
    doc = leg(tmp_path, CyclingCommand([bad]))
    row = next(m for m in doc["mode"] if m["name"] == "cycles")
    assert row["verdict"] == "fail" and doc["verdict"] == "fail"
    assert row["detail"] == ("0 of 1 cycle(s) resumed; sleep_resume: fail (restarted: pid 4211 → 4780)")
    assert doc["failure"] == f"cycles: {row['detail']}" and "cycles FAIL" in doc["board"]
    assert next(m for m in doc["mode"] if m["name"].startswith("first run"))["verdict"] == "pass"


@pytest.mark.parametrize("status", ["error", "unimplemented"])
def test_the_leg_s_verdict_takes_the_worst_cycle(tmp_path, status):
    two = {**RUN, "cycles": [CYCLE, {**CYCLE, "name": "again"}]}
    doc = leg(tmp_path, CyclingCommand([good_row(), good_row(name="again", status=status, why="the part")]), doc=two)
    row = next(m for m in doc["mode"] if m["name"] == "cycles")
    assert row["verdict"] == status == doc["verdict"] and "1 of 2 cycle(s) resumed" in row["detail"]
    assert pl.board_line(doc).count(f"cycles {status.upper()}") == 1


def test_a_first_run_that_passed_and_left_no_row_for_a_cycle_is_an_error_by_name(tmp_path):
    for rows in (None, []):
        doc = leg(tmp_path, CyclingCommand(rows))
        row = next(m for m in doc["mode"] if m["name"] == "cycles")
        assert row["verdict"] == "error" == doc["verdict"]
        assert ("the first run passed, and its record (first_run-android.json) has no row for cycle sleep_resume"
                in row["detail"])
        assert row["cycles"][0]["status"] == "error" and row["cycles"][0]["name"] == "sleep_resume"


def test_a_first_run_that_failed_and_left_no_row_is_not_attempted_and_keeps_the_fail(tmp_path):
    doc = leg(tmp_path, CyclingCommand(None, rc=1))
    row = next(m for m in doc["mode"] if m["name"] == "cycles")
    assert row["verdict"] == "fail" == doc["verdict"]
    assert "not attempted: the first run ended fail and left no row for this cycle" in row["detail"]


def test_a_row_with_a_status_that_is_not_one_of_the_four_is_an_error(tmp_path):
    doc = leg(tmp_path, CyclingCommand([good_row(status="ok")]))
    assert next(m for m in doc["mode"] if m["name"] == "cycles")["verdict"] == "error"


def test_a_leg_whose_device_has_no_cycle_passes_nothing_and_has_no_row(tmp_path):
    cmd = CyclingCommand([])
    doc = leg(tmp_path, cmd, pl.Request(mode="run", target="new_id", spec="runs/sleep.yaml", device="other"))
    assert "--spec" not in cmd.argvs[0] and [m["name"] for m in doc["mode"]] == ["first run new_id"]
    cmd = CyclingCommand([])
    doc = leg(tmp_path, cmd, pl.Request(mode="run", target="new_id", spec="runs/sleep.yaml", device=""))
    assert "--spec" not in cmd.argvs[0] and doc["verdict"] == "pass"


def test_with_capture_the_spec_is_handed_over_once_and_the_cycle_s_stills_count_as_the_leg_s_moments(tmp_path):
    cmd = CyclingCommand([good_row()])
    req = pl.Request(mode="run", target="new_id", spec="runs/sleep.yaml", device="app", capture="stills")
    doc = leg(tmp_path, cmd, req)
    (argv,) = cmd.argvs
    assert argv.count("--spec") == 1 and argv[argv.index("--capture") + 1] == "stills"
    names = [m["name"] for m in doc["mode"]]
    assert names[:3] == ["first run new_id", "cycles", "stills"], "a spec with cycles has moments: the stills row is read"


def test_the_leg_command_finds_the_device_its_cycles_are_on(tmp_path, monkeypatch):
    (tmp_path / "legs.yaml").write_text("harness_legs: 1\nlegs:\n  android: {build: null, why: hook}\n",
                                        encoding="utf-8")
    (tmp_path / hc.MANIFEST_NAME).write_text(json.dumps({"harness": 2, "host": "T", "platform_legs": "legs.yaml",
                                                         "runs": "runs"}), encoding="utf-8")
    (tmp_path / "runs").mkdir()
    two = {**RUN, "devices": {"app": {"platform": "android"}, "desk": {"platform": "linux"}}}
    (tmp_path / "runs" / "sleep.yaml").write_text(yaml.safe_dump(two), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv(capped.DEADLINE_ENV, "20")
    hc.use(None)
    cmd = CyclingCommand([good_row()])
    try:
        ports.register("T", platform=lambda p: FakeHost())
        monkeypatch.setattr(pl, "run_command", cmd)
        rc = pl.main(["run", "--leg", json.dumps({"platform": "android", "mode": "run", "target": "new_id"}),
                      "--spec", "sleep", "--records", "records", "--evidence", "ev", "--work", "w"])
    finally:
        hc.use(None)
    doc = json.loads((tmp_path / "records" / "platform-android.json").read_text(encoding="utf-8"))
    assert rc == 0 and doc["request"]["device"] == "app", doc["failure"]
    assert cmd.argvs[0][cmd.argvs[0].index("--device") + 1] == "app"
    assert next(m for m in doc["mode"] if m["name"] == "cycles")["verdict"] == "pass"


# ─── resolve ─────────────────────────────────────────────────────────────────

READS = c.Reads(tags=lambda repo: [("v0.6.7", "bbbb0067")], is_release=lambda repo, t: t == "v0.6.7",
                latest=lambda repo: "v0.6.7", commit=lambda repo, ref: "e" * 40, pypi=lambda n, v: None,
                fetch=lambda u: b"")
PINS = {"server": ("v0.6.7", "bbbb0067"), "client": ("0.6.9", "c" * 40)}


@pytest.fixture()
def consumer(tmp_path):
    (tmp_path / "runs").mkdir()
    (tmp_path / "ciris-harness.json").write_text(json.dumps({"harness": 2, "host": "CIRISAgent", "runs": "runs"}),
                                                 encoding="utf-8")
    doc = yaml.safe_load(EXAMPLE.read_text(encoding="utf-8"))
    doc["components"]["agent"] = "none"                    # the fake reads know no agent build
    (tmp_path / "runs" / "sleep_resume.yaml").write_text(yaml.safe_dump(doc), encoding="utf-8")
    return tmp_path


def put(consumer, name, doc):
    (consumer / "runs" / f"{name}.yaml").write_text(yaml.safe_dump({**doc, "run": name}), encoding="utf-8")
    return name


def go(consumer, steps=21, **inputs):
    base = {"spec": "sleep_resume", "target": "new_id", "platforms": "android ios"}
    return r.resolve(r.inputs_from(json.dumps({**base, **inputs})), consumer, env={"GITHUB_SHA": "1" * 40},
                     reads=READS, pins=PINS, run_steps=lambda target: steps)


def test_the_example_resolves_onto_every_leg_and_the_summary_says_what_each_cycle_holds(consumer):
    out = go(consumer)
    assert out["cycles"] == {
        "cycles": [{"name": "sleep_resume", "kind": "background", "device": "app", "after": "end", "hold_s": 45,
                    "resume_within_s": 20}],
        "legs": {"android": {"device": "app", "cycles": ["sleep_resume"], "waits_s": 65.0},
                 "ios": {"device": "app", "cycles": ["sleep_resume"], "waits_s": 65.0}}}
    assert not out["unimplemented"] and [p["platform"] for p in out["platform"]] == ["android", "ios"]
    assert ("- cycle `sleep_resume` (background) on device app after its last step: 45 s in the background, then "
            "at most 20 s to resume (legs: android, ios)") in r.summary(out)
    assert go(consumer, spec=put(consumer, "plain", {k: v for k, v in RUN.items() if k != "cycles"}))["cycles"] \
        is None


@pytest.mark.parametrize("doc, inputs, want", [
    (RUN, {"mode": "suite"}, "cycles: a cycle runs inside a platform leg's first run .mode run., and mode suite "
                             "has none"),
    (RUN, {"mode": "chaos"}, "and mode chaos has none; run the spec in mode run, or drop its `cycles`"),
    (RUN, {"platforms": "none"}, r"cycles\[0\] \(sleep_resume\) is on device app, which no leg of this run drives "
                                 r"\(this run has no `platforms`\)"),
    ({**RUN, "devices": {"app": {"platform": "ios"}}}, {"platforms": "android"},
     r"cycles\[0\] \(sleep_resume\) is on device app \(platform ios\), and the run has no ios leg"),
    ({**RUN, "devices": {"app": {"platform": "ios"}, "b": {"platform": "ios"}}}, {"platforms": "ios"},
     r"cycles: leg ios: devices \['app', 'b'\] are all on ios; a leg drives one app"),
])
def test_a_cycle_no_leg_can_run_is_refused_by_name(consumer, doc, inputs, want):
    with pytest.raises(r.ResolveFailure, match=want):
        go(consumer, spec=put(consumer, "bad", doc), **inputs)


def test_a_mode_that_holds_no_mesh_is_not_asked_whether_its_cycles_fit(consumer):
    assert go(consumer, mode="plan", platforms="none")["cycles"] is None
    assert go(consumer, mode="gate", platforms="none")["cycles"] is None


def test_cycles_that_alone_reach_the_mesh_s_minutes_are_refused(consumer):
    long = put(consumer, "long", spec(hold_s=580, resume_within_s=20))
    with pytest.raises(r.ResolveFailure, match=r"cycles: leg android \(device app\): sleep_resume hold and wait "
                                               r"600 s \(hold_s plus resume_within_s of each\) alone, not less "
                                               "than the mesh's 10 min; the first run itself comes before them"):
        go(consumer, spec=long, duration_minutes=10)
    assert go(consumer, spec=put(consumer, "fits", spec(hold_s=579, resume_within_s=20)),
              duration_minutes=10)["cycles"]["legs"]["android"]["waits_s"] == 599.0
    two = {**RUN, "cycles": [{**CYCLE, "hold_s": 300}, {**CYCLE, "name": "again", "hold_s": 260}]}
    with pytest.raises(r.ResolveFailure, match="sleep_resume, again hold and wait 600 s"):
        go(consumer, spec=put(consumer, "two", two), duration_minutes=10)


def test_cycles_are_counted_together_with_the_pace_s_holds(consumer):
    paced = put(consumer, "paced", {**spec(hold_s=380, resume_within_s=20), "pace": {"step_s": 10}})
    with pytest.raises(r.ResolveFailure, match=r"hold and wait 400 s \(hold_s plus resume_within_s of each\), and "
                                               "the pace holds 210 s more: 610 s alone, not less than the mesh's "
                                               "10 min"):
        go(consumer, spec=paced, duration_minutes=10, capture="clips")
    assert go(consumer, spec=paced, duration_minutes=10, capture="none")["cycles"]["legs"]["ios"]["waits_s"] == 400.0, \
        "a pace that is not held (the run does not film) is not counted"
    assert go(consumer, spec=paced, duration_minutes=11, capture="clips")["pace"]["holds_s"] == 210.0


def test_cycles_that_reach_the_first_run_s_own_limit_on_a_leg_are_refused(consumer):
    """A leg cuts its first run at 30 minutes whatever the mesh holds, and the cycles run inside it."""
    with pytest.raises(r.ResolveFailure, match=r"hold and wait 1800 s .* alone, not less than the first run's "
                                               r"limit on a leg \(30 min\)"):
        go(consumer, spec=put(consumer, "hour", spec(hold_s=1780, resume_within_s=20)), duration_minutes=60)


def test_capture_stills_with_cycles_and_no_stills_of_its_own_is_not_refused(consumer):
    out = go(consumer, capture="stills")
    assert out["capture"] == "stills" and not out["unimplemented"]
    with pytest.raises(r.ResolveFailure, match="the run spec names none"):
        go(consumer, spec=put(consumer, "bare", {k: v for k, v in RUN.items() if k != "cycles"}), capture="stills")
    assert cap.stills_problems({"devices": {"app": {}}, "cycles": [CYCLE]}, ["linux"]) == []


# ─── A/B: each arm's cycle, side by side ─────────────────────────────────────

def arm(root: Path, platform: str, which: str, rows, verdict="pass"):
    rd = root / "records" / f"harness-records-platform-{platform}-{which}"
    rd.mkdir(parents=True)
    row = cy.leg_row(rd / "none.json", [], "pass")
    mode = [{"name": "first run new_id", "verdict": "pass", "seconds": 12.5}]
    if rows is not None:
        mode.append({**row, "verdict": verdict, "cycles": rows})
    (rd / f"platform-{platform}.json").write_text(json.dumps({
        "command": "platform", "platform": platform, "arm": which, "leg": f"{platform}-{which}", "verdict": verdict,
        "failure": None, "client": {"spec": "pin", "version": "0.6.9"}, "variant": {}, "seed": "7", "mode": mode}),
        encoding="utf-8")


def test_the_comparison_shows_each_arm_s_cycle_with_its_timings(tmp_path):
    arm(tmp_path, "android", "a", [good_row()])
    arm(tmp_path, "android", "b", [good_row(status="fail", why="restarted: pid 4211 → 4780 <b>", probes_s=7.5,
                                            foreground_line_s=None)], verdict="fail")
    doc = ab.compare(ab.discover(tmp_path / "records", tmp_path / "capture"), stills_wanted=False, lib=())
    arms = doc["platforms"]["android"]["arms"]
    assert arms["a"]["cycles"] == [{"name": "sleep_resume", "device": "app", "status": "pass", "why": "",
                                    "background_line_s": 0.5, "foreground_line_s": 1.0, "probes_s": 2.0,
                                    "held_s": 45.0}]
    assert (arms["b"]["cycles"][0]["status"], arms["b"]["cycles"][0]["probes_s"]) == ("fail", 7.5)
    assert doc["verdict"] == "fail", "the worse arm, as ever"
    page = ab.page(doc, tmp_path / "ab")
    assert "<h3>Cycles</h3>" in page and "<td>sleep_resume (app)</td><td>A</td>" in page
    assert "<td>0.5</td><td>1.0</td><td>2.0</td>" in page and "<td>0.5</td><td></td><td>7.5</td>" in page
    assert "restarted: pid 4211 → 4780 &lt;b&gt;" in page, "what a row quotes is escaped"


def test_an_arm_with_no_such_cycle_is_said_and_a_run_with_no_cycles_has_no_table(tmp_path):
    arm(tmp_path, "ios", "a", [good_row()])
    arm(tmp_path, "ios", "b", None)
    doc = ab.compare(ab.discover(tmp_path / "records", tmp_path / "capture"), stills_wanted=False, lib=())
    assert doc["platforms"]["ios"]["arms"]["b"]["cycles"] == []
    assert "arm b's record has no such cycle" in ab.page(doc, tmp_path / "ab")
    assert ab.cycles_table({"a": {"cycles": []}, "b": {}}) == ""
    assert cy.for_ab(None) == [] and cy.for_ab({"mode": [{"name": "stills"}]}) == []


# ─── what a reader is told ───────────────────────────────────────────────────

def test_the_help_the_reference_and_the_docs_name_what_is_new(capsys):
    from ciris_harness import __main__ as entry
    assert entry.main(["--help"]) == 0
    text = " ".join(capsys.readouterr().out.split())
    assert "`cycles`" in text and "`lifecycle`" in text and "resumed and not restarted" in text
    with pytest.raises(SystemExit) as done:
        fr.main(["run", "--help"])
    text = " ".join(capsys.readouterr().out.split())
    assert done.value.code == 0 and "`lifecycle` part" in text and "its `cycles` run" in text
    assert "no pace or cycle is held past it" in text
    ref = (ROOT / "docs" / "reference.md").read_text(encoding="utf-8")
    assert "| `cycles` |" in ref and "| `lifecycle` |" in ref and "since_s" in ref
    legs = (ROOT / "docs" / "platform-legs.md").read_text(encoding="utf-8")
    for word in ("## Cycles", "background(device, screen)", "log(device, screen, since_s)", "wall-clock epoch",
                 "Cycles have run against fakes only", "restarted: pid"):
        assert word in legs, word
    proven = (ROOT / "docs" / "capture-and-ab.md").read_text(encoding="utf-8").split(
        "## Proven by tests, and proven only against fakes", 1)[1]
    assert "cycles" in proven and "have run against fakes only" in proven and "`lifecycle`" in proven
    assert "Proven against fakes only" in (ROOT / "README.md").read_text(encoding="utf-8")
    for member in good_row():
        assert f"`{member}`" in legs, f"the row's member {member} is not in docs/platform-legs.md"
    assert "cycles" in hc.ENGINE_MODULES
    assert "sleep_resume.yaml" in legs and "(CIRISHarness#47)" in (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
