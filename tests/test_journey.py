"""Journeys (journey.py): a task across cards, from an owned app, measured in the steps a person takes.

CIRISClient asked for it in testing/gate/EXTRACTION.md section 12 (rows J1 to J10): its UX refactor's tasks "find a
chat with a person" and "add someone to a group" start on a signed-in app, cross the shell and two cards, and are
judged on a room a seed made. Version 0.9.1 could load such a destination and not plan it. Each test here names the
row it shows. Fakes: two cards as graphs (journey_fakes.py), the host's shell and seed, an app, a node reader.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from ciris_harness import capture as cap
from ciris_harness import card_drive as dr
from ciris_harness import card_plan as cp
from ciris_harness import first_run as fr
from ciris_harness import harness_ports as ports
from ciris_harness import journey as jr
from ciris_harness import run_record as rr
import journey_fakes as jf


@pytest.fixture
def journey(tmp_path, monkeypatch):
    jf.fake_card_model(monkeypatch)
    ov = cp.load_overlay(jf.write_overlay(tmp_path))
    j = jf.FakeJourney(ov, jf.two_cards())
    return j, jr.load(j, "chat")


# ─── J1: a path over cards, in order ─────────────────────────────────────────

def test_j1_a_path_over_two_cards_has_each_card_s_steps_in_order_and_the_same_plan_twice(journey):
    j, jd = journey
    p = jr.plan(j, jd, {"screen": "Contacts"}, False, "wide", "node", shell=jf.Shell())
    assert [(s.card, s.label) for s in p.steps] == [
        ("CSD-001", "press load"), ("CSD-001", "press chat"),
        ("CSD-002", "press load"), ("CSD-002", "type body"), ("CSD-002", "press send")]
    assert [s.n for s in p.steps] == [1, 2, 3, 4, 5]
    again = jr.plan(j, jd, {"screen": "Contacts"}, False, "wide", "node", shell=jf.Shell())
    assert again.as_dict() == p.as_dict()
    assert p.trace.cards == ["CSD-001", "CSD-002"]


def test_j1_a_through_that_names_no_act_is_a_plan_error_naming_the_mark(tmp_path, monkeypatch):
    jf.fake_card_model(monkeypatch)
    doc = json.loads(json.dumps(jf.OVERLAY))
    doc["destinations"]["chat"]["path"][1]["to"] = [{"through": "chta"}]
    j = jf.FakeJourney(cp.load_overlay(jf.write_overlay(tmp_path, doc)), jf.two_cards())
    with pytest.raises(cp.PlanError, match=r"chat path\[1\] to\[0\]: `through: chta` is no instance of CSD-001"):
        jr.plan(j, jr.load(j, "chat"), {"screen": "Contacts"}, False, "wide", "node", shell=jf.Shell())


def test_j1_a_path_whose_end_does_not_hold_is_refused(tmp_path, monkeypatch):
    jf.fake_card_model(monkeypatch)
    doc = json.loads(json.dumps(jf.OVERLAY))
    doc["destinations"]["chat"]["ends"] = "at = open"
    j = jf.FakeJourney(cp.load_overlay(jf.write_overlay(tmp_path, doc)), jf.two_cards())
    with pytest.raises(cp.PlanError, match=r"`ends:` \(at = open\) does not hold"):
        jr.plan(j, jr.load(j, "chat"), {"screen": "Contacts"}, False, "wide", "node", shell=jf.Shell())


@pytest.mark.parametrize("bad, want", [
    ({"needs": "fresh"}, "`needs:` is one of"),
    ({"path": [{"reach": "Contacts"}]}, "ends on a `reach:`"),
    ({"path": [{"card": "CSD-001", "to": [{"through": "x", "until": "y"}]}]}, "a mark is `through"),
    ({"holds": [{"read": "GET", "pick": "x"}]}, "a hold is"),
    ({"ends_on": {"text": "x"}}, "`ends_on:` is a tag"),
    ({"bogus": 1}, "unknown member"),
])
def test_a_journey_s_members_are_checked_by_name(tmp_path, monkeypatch, bad, want):
    jf.fake_card_model(monkeypatch)
    doc = json.loads(json.dumps(jf.OVERLAY))
    doc["destinations"]["chat"].update(bad)
    j = jf.FakeJourney(cp.load_overlay(jf.write_overlay(tmp_path, doc)), jf.two_cards())
    with pytest.raises(cp.PlanError, match=want):
        jr.load(j, "chat")


def test_a_journey_is_not_planned_as_one_card_and_says_where_it_is_planned(journey):
    j, _ = journey
    with pytest.raises(cp.PlanError, match="is a journey"):
        cp.plan(j, "chat")


# ─── J2: reaching a screen through the shell ─────────────────────────────────

def test_j2_each_tag_the_shell_names_is_a_press_the_person_takes_counted_as_navigation(journey):
    j, jd = journey
    shell = jf.Shell()
    p = jr.plan(j, jd, shell.opening(False), False, "compact", "node", shell=shell)
    nav = [s for s in p.steps if s.other.get("navigation")]
    assert [(s.kind, s.tags, s.by) for s in nav] == [("press", ["tab_people"], "person"),
                                                    ("press", ["nav_contacts"], "person")]
    assert all(cap.held_after(s) for s in nav) and not any(s.settle for s in nav)
    assert nav[-1].other["arrive"] == "Contacts" and "arrive" not in nav[0].other
    assert "you  press tab_people (on the way to Contacts)" in nav[0].line()
    assert shell.asked == [({"screen": "Interact", "tab": "chats"}, "Contacts", False, "compact")]
    assert p.counts() == {"steps": 7, "person": 5, "navigation": 2, "app": 2, "node": 0}


def test_j2_no_way_there_is_a_plan_error_and_without_a_shell_the_reach_is_said_not_expanded(journey):
    j, jd = journey
    with pytest.raises(cp.PlanError, match="reach Contacts: the host's shell has no way there"):
        jr.plan(j, jd, {"screen": "Interact"}, False, "wide", "node", shell=jf.Shell(hops={}))
    p = jr.plan(j, jd, {"screen": ""}, False, "wide", "node", shell=None)
    assert p.unexpanded == ["Contacts"] and p.counts()["navigation"] == 0


# ─── J3: from an owned app; `mode` only to a card that declares it ───────────

def test_j3_the_run_s_mode_reaches_a_card_that_declares_mode_and_window_one_that_declares_window(journey):
    j, jd = journey
    jr.plan(j, jd, {"screen": "Contacts"}, True, "compact", "agent", shell=jf.Shell())
    assert j.graphs["CSD-001"].started_with[-1] == {"mode": "agent"}
    assert j.graphs["CSD-002"].started_with[-1] == {"window": "compact"}


def test_j3_owned_by_is_per_build_else_the_leg_s_target(journey):
    j, jd = journey
    assert jd.owned_by_for("node") == "first" and jd.owned_by_for("agent") == "first_with_agent"
    assert jr.owned_by_of(j.ov, "chat", "agent", "new_id") == "first_with_agent"
    jd.owned_by = None
    assert jd.owned_by_for("node", "new_id") == "new_id"
    with pytest.raises(cp.PlanError, match="neither its `owned_by:`"):
        jd.owned_by_for("node", "chat")


# ─── J4: several overlay files ───────────────────────────────────────────────

def test_j4_a_directory_of_overlays_finds_a_destination_of_each_file_and_plans_each_with_its_own_cards(
        tmp_path, monkeypatch):
    jf.fake_card_model(monkeypatch)
    jf.write_overlay(tmp_path, {"cards": {"CSD-083": {"auto": ["a"]}},
                                "destinations": {"new_id": {"from": {"CSD-083": [{}]}, "ends": "x = y"}}},
                     "first_run.yaml")
    jf.write_overlay(tmp_path)
    ov = cp.load_overlay(tmp_path)
    assert sorted(ov.destinations) == ["chat", "new_id"]
    assert [p.name for p in ov.files] == ["chat.yaml", "first_run.yaml"]
    assert ov.part_of("new_id").card_extra("CSD-083") == {"auto": ["a"]}
    assert ov.part_of("chat").card_extra("CSD-083") == {} and ov.destinations["chat"].journey
    listed = cp.load_overlay([tmp_path / "first_run.yaml", tmp_path / "chat.yaml"])
    assert sorted(listed.destinations) == ["chat", "new_id"]
    # files that merge cleanly are one overlay: a first run planned from the merged one keeps its card's members
    assert ov.conflicts == [] and ov.card_extra("CSD-083") == {"auto": ["a"]} and "seed" not in ov.doc


def test_j4_two_files_that_give_one_card_differently_are_planned_and_checked_each_with_its_own(tmp_path,
                                                                                                monkeypatch):
    jf.fake_card_model(monkeypatch)
    jf.write_overlay(tmp_path, {"cards": {"CSD-005": {"auto": ["load"]}}, "observe": [{"drawn": "x", "answers": {}}],
                                "destinations": {"one": {"from": {"CSD-005": [{}]}, "ends": "a = b"}}}, "a.yaml")
    jf.write_overlay(tmp_path, {"cards": {"CSD-005": {"auto": ["load", "list_poll"]}},
                                "observe": [{"drawn": "y", "answers": {}}],
                                "destinations": {"two": {"from": {"CSD-005": [{}]}, "ends": "a = b"}}}, "b.yaml")
    ov = cp.load_overlay(tmp_path)
    assert ov.conflicts == ["cards.CSD-005 (b.yaml)"]
    assert ov.part_of("two").card_extra("CSD-005") == {"auto": ["load", "list_poll"]}
    assert [r["drawn"] for r in ov.observations()] == ["x", "y"]        # what the app shows: every file's rows


def test_j4_the_same_destination_in_two_files_is_refused_naming_both(tmp_path, monkeypatch):
    jf.fake_card_model(monkeypatch)
    jf.write_overlay(tmp_path, name="a.yaml")
    jf.write_overlay(tmp_path, name="b.yaml")
    with pytest.raises(cp.PlanError, match=r"`chat` is named in .*a\.yaml and in .*b\.yaml"):
        cp.load_overlay(tmp_path)


def test_j4_the_manifest_s_destinations_may_be_a_directory_or_a_list(tmp_path):
    from ciris_harness import harness_config as hc
    (tmp_path / "d").mkdir()
    (tmp_path / "d" / "a.yaml").write_text("destinations: {}\n")
    (tmp_path / "ciris-harness.json").write_text(json.dumps({"harness": 2, "host": "h", "destinations": "d"}))
    assert hc.HarnessConfig.resolve(cwd=tmp_path, env={}).destinations == tmp_path / "d"
    (tmp_path / "ciris-harness.json").write_text(json.dumps({"harness": 2, "host": "h",
                                                             "destinations": ["d/a.yaml", "d"]}))
    cfg = hc.HarnessConfig.resolve(cwd=tmp_path, env={})
    assert cfg.destinations == (tmp_path / "d" / "a.yaml", tmp_path / "d")
    assert cfg.as_dict()["destinations"] == ["d/a.yaml", "d"]
    (tmp_path / "ciris-harness.json").write_text(json.dumps({"harness": 2, "host": "h", "destinations": ["nope"]}))
    with pytest.raises(hc.HarnessError, match="does not exist"):
        hc.HarnessConfig.resolve(cwd=tmp_path, env={})


# ─── J5: holds with values, selectors and other hosts ────────────────────────

def test_j5_a_route_with_a_value_a_pick_by_value_and_a_hold_on_the_peer():
    read = []
    docs = {"http://node/v1/chat/r1/messages": {"messages": [{"body": "hi", "status": "live", "mine": False},
                                                              {"body": "See you at ten.", "status": "live"}]},
            "http://peer/v1/chat/r1/messages": {"messages": [{"body": "See you at ten.", "status": "held"}]}}

    def get(url, token):
        read.append((url, token))
        return 200, docs[url]
    holds = [{"read": "GET /v1/chat/{room_id}/messages", "auth": "owner", "pick": "messages[body={draft}].status",
              "is": "live"},
             {"read": "GET /v1/chat/{room_id}/messages", "host": "peer", "auth": "owner",
              "pick": "messages[body={draft}].status", "is": "live"},
             {"read": "GET /v1/chat/{nope}/messages", "pick": "x"},
             {"read": "GET /v1/x", "host": "relay", "pick": "x"}]
    rows = jr.check_holds(holds, {"room_id": "r1", "draft": "See you at ten."},
                          {"node": ("http://node", "t1"), "peer": ("http://peer", "t2")}, get)
    assert [r["result"] for r in rows] == ["pass", "fail", "unreadable", "unreadable"]
    assert rows[1]["host"] == "peer" and "got 'held'" in rows[1]["why"]
    assert read == [("http://node/v1/chat/r1/messages", "t1"), ("http://peer/v1/chat/r1/messages", "t2")]
    assert "names no value" in rows[2]["why"] and "no relay" in rows[3]["why"]


def test_j5_pick_takes_a_value_selector_with_a_dot_in_it_and_keeps_the_old_true_selector():
    doc = {"m": [{"body": "a. b", "s": 1, "mine": True}, {"body": "c", "s": 2, "ok": False}]}
    assert dr.pick(doc, "m[body=a. b].s") == 1 and dr.pick(doc, "m[mine].s") == 1
    assert dr.pick(doc, "m[ok=false].s") == 2 and dr.pick(doc, "m[body=zz].s") is None


def test_j5_then_is_a_call_and_its_holds_recorded_apart_and_a_failed_call_makes_them_unreadable():
    calls = []

    class Reader:
        def call(self, verb, url, token, body):
            calls.append((verb, url, token, body))
            return (200, {"ok": True}) if "good" in url else (409, None)

        def get(self, url, token):
            return 200, {"member_count": 2}
    then = [{"says": "accepts", "do": {"call": "POST /v1/good/{cid}", "host": "peer"},
             "holds": [{"read": "GET /v1/c/{cid}", "auth": "owner", "pick": "member_count", "is": 2}]},
            {"says": "refused", "do": {"call": "POST /v1/bad", "host": "peer"},
             "holds": [{"read": "GET /v1/c", "pick": "member_count", "is": 2}]}]
    rows = jr.then_rows(then, {"cid": "c1"}, {"node": ("http://n", "t"), "peer": ("http://p", "tp")}, Reader(), 0)
    assert calls[0] == ("POST", "http://p/v1/good/c1", "tp", None)
    assert rows[0]["did"]["result"] == "pass" and rows[0]["holds"][0]["result"] == "pass"
    assert rows[1]["did"]["result"] == "fail" and rows[1]["holds"][0]["result"] == "unreadable"


# ─── who takes each step (every plan, not only journeys) ─────────────────────

def test_who_takes_a_step_is_on_the_step_its_driven_row_and_its_cut_and_counted():
    steps = [cp.Step(1, "C", "auto", "press load", inst="load"), cp.Step(2, "C", "answer", "rows answered"),
             cp.Step(3, "C", "press", "press go", inst="go", tags=["btn_go"]),
             cp.Step(4, "shell", "press", "press tab", inst="tab", tags=["tab"], other={"navigation": True}),
             cp.Step(5, "C", "handoff", "hands off")]
    assert [s.by for s in steps] == ["app", "node", "person", "person", "app"]
    assert cp.counts(steps) == {"steps": 5, "person": 2, "navigation": 1, "app": 2, "node": 1}
    assert cp.counts([{"kind": "auto"}, {"kind": "press", "other": {"navigation": True}}])["navigation"] == 1
    assert "app  press load" in steps[0].line() and "node rows answered" in steps[1].line()

    class App:
        def tree(self):
            return [SimpleNamespace(test_tag=t, text="", input_value=None) for t in ("btn_go", "tab")]

        def click(self, tag):
            pass
    d = dr.DeviceDriver(App(), timeout=0.2, poll=0.01)
    for s in steps[:4]:
        d.do(s)
    assert [(r["by"], r["kind"], r.get("navigation", False)) for r in d.report.steps] == [
        ("app", "auto", False), ("node", "answer", False), ("person", "press", False), ("person", "press", True)]
    tl = cap.Timeline()
    clips = cap.Clips(Path("unused"), {}, None)
    clips.tl = tl
    for s in steps:
        clips.after_step(s)
    assert [(c["by"], c.get("navigation", False)) for c in tl.cuts] == [
        ("app", False), ("node", False), ("person", False), ("person", True), ("app", False)]


def test_a_record_cut_before_who_and_the_counts_existed_still_replays():
    old = {"steps": [{"n": 1, "kind": "press"}]}
    new = {"steps": [{"n": 1, "kind": "press", "by": "person"}], "counts": {"steps": 1}}
    assert rr.first_difference(old, new) is None
    assert rr.first_difference(new, old) is not None     # a member the record has and the plan of now lacks


# ─── item 3: a filmed run ends on the screen the person lands on ─────────────

class Clock:
    def __init__(self):
        self.t, self.slept = 0.0, []

    def now(self):
        return self.t

    def sleep(self, s):
        self.slept.append(s)
        self.t += s


def test_the_run_waits_for_the_screen_the_person_lands_on_then_holds_the_end():
    clock = Clock()
    drawn_at = 3.0

    class App:
        def tree(self):
            if clock.t < drawn_at:
                return [SimpleNamespace(test_tag="startup", text="")]
            return [SimpleNamespace(test_tag="chat_msg_7", text="See you at ten.")]
    assert dr.wait_drawn(App(), "chat_msg_*", "See you at ten.", 10, clock.sleep, clock.now) is None
    assert clock.t >= drawn_at
    late = Clock()
    got = dr.wait_drawn(SimpleNamespace(tree=lambda: [SimpleNamespace(test_tag="chat_msg_1", text="other")]),
                        "chat_msg_*", "See you", 2, late.sleep, late.now)
    assert got == "drawn saying 'other'"
    assert cap.end_hold({"pace": {"step_s": 1.0}}) == 2.0 and cap.end_hold({"pace": {"step_s": 1, "end_s": 99}}) == 30
    assert cap.run_pace({"pace": {"step_s": 1.0, "end_s": 4}}, "clips")["end_s"] == 4


def test_a_first_run_waits_for_its_ends_on_and_holds_the_end_before_its_clip_stops(monkeypatch):
    slept, said = [], {}
    j = SimpleNamespace(ov=SimpleNamespace(destinations={"new_id": SimpleNamespace(
        body={"ends_on": "contacts_list"})}))
    rec = SimpleNamespace(doc={})
    monkeypatch.setattr(dr, "wait_drawn", lambda drv, tag, text, s: said.update(tag=tag) or None)
    args = SimpleNamespace(timeout=5.0, capture="clips")
    fr._land(j, "new_id", object(), args, rec, {"pace": {"step_s": 1.0, "end_s": 3}}, None, slept.append)
    assert said == {"tag": "contacts_list"} and slept == [3] and rec.doc["ends_on"]["drawn"] is True
    monkeypatch.setattr(dr, "wait_drawn", lambda drv, tag, text, s: "not drawn")
    with pytest.raises(dr.DriveFailure, match="the run ends on `contacts_list`; .* not drawn"):
        fr._land(j, "new_id", object(), args, rec, None)


def test_pace_end_s_is_a_run_s_and_refused_in_a_scene():
    from ciris_harness import run_spec
    run_spec.validate({"harness_run": 1, "run": "r", "pace": {"step_s": 1, "end_s": 2}})
    with pytest.raises(run_spec.SpecError, match="pace.end_s is a run's"):
        run_spec.validate({"harness_run": 1, "scene": "s", "pace": {"step_s": 1, "end_s": 2}, "devices": {},
                           "beats": []})
    with pytest.raises(run_spec.SpecError, match="seconds from 0 to"):
        run_spec.validate({"harness_run": 1, "run": "r", "pace": {"step_s": 1, "end_s": 31}})


# ─── J9: a still after an act ────────────────────────────────────────────────

def test_j9_a_still_after_an_act_lands_on_the_same_act_in_two_plans_of_different_lengths(tmp_path):
    from ciris_harness import stills
    taken = {}

    class Screen:
        def screenshot(self, path):
            open(path, "wb").write(b"png")
            return True
    plans = {"a": [cp.Step(n, "CSD-091", "press", f"press s{n}", inst=f"s{n}") for n in range(1, 4)]
             + [cp.Step(4, "CSD-091", "press", "press send", inst="send")],
             "b": [cp.Step(1, "CSD-091", "press", "press send", inst="send")]}
    for arm, steps in plans.items():
        cam = stills.Camera(tmp_path / arm, [stills.Moment("sent", "app", "send"),
                                             stills.Moment("sent2", "app", "CSD-091.send"),
                                             stills.Moment("never", "app", "CSD-005.send")],
                            {"app": Screen()}, default="app", frames=1)
        for s in steps:
            cam.after_step(s)
        taken[arm] = {e["name"]: e for e in cam.finish()}
    assert taken["a"]["sent"]["step"] == 4 and taken["b"]["sent"]["step"] == 1
    assert taken["a"]["sent2"]["step"] == 4 and taken["a"]["never"]["status"] == "error"
    from ciris_harness.stills import after_matches
    answered = cp.Step(5, "CSD-091", "answer", "room answered", member="room")
    assert after_matches("CSD-091.room", answered) and after_matches("room", answered)
    assert not after_matches("CSD-005.room", answered) and not after_matches("end", answered)
    assert "no step on act CSD-005.send never ran" in taken["a"]["never"]["why"]
    from ciris_harness import run_spec
    run_spec.validate({"harness_run": 1, "run": "r", "devices": {"app": {}},
                       "stills": [{"name": "x", "device": "app", "after": "CSD-091.send"}]})
    with pytest.raises(run_spec.SpecError, match="an act"):
        run_spec.validate({"harness_run": 1, "run": "r", "devices": {"app": {}},
                           "stills": [{"name": "x", "device": "app", "after": "Send!"}]})


# ─── driving a journey ───────────────────────────────────────────────────────

class ChatApp:
    """The app: opens on Interact (or wherever `at` says), draws People after its two presses, a chat after `chat`,
    and the message after `send`. `wrong_tab`: the row press lands on another screen."""

    def __init__(self, at="Interact", wrong_tab=False):
        self.at, self.wrong_tab, self.typed, self.clicks = at, wrong_tab, "", []

    def screen(self):
        return self.at

    def state(self):
        return {"screen": self.at}

    def tree(self):
        tags = {"Interact": ["tab_people"], "People": ["nav_contacts"], "Other": ["other"],
                "Contacts": ["contacts_list", "btn_csd-001_chat", "contact_sam"],
                "Chat": ["chat_room", "input_body", "btn_csd-002_send"],
                "Sent": ["chat_room", "chat_msg_1"]}[self.at]
        return [SimpleNamespace(test_tag=t, text="See you at ten." if t == "chat_msg_1" else "Sam" if
                                t == "contact_sam" else "", input_value=None) for t in tags]

    def click(self, tag):
        self.clicks.append(tag)
        self.at = {"tab_people": "People", "nav_contacts": "Other" if self.wrong_tab else "Contacts",
                   "btn_csd-001_chat": "Chat", "btn_csd-002_send": "Sent"}.get(tag, self.at)

    def input(self, tag, text):
        self.typed = text


@pytest.fixture
def drive(tmp_path, monkeypatch):
    """`jr.cmd_run` against the fakes: the host's screen, shell, seed and node reader registered."""
    jf.fake_card_model(monkeypatch)
    graphs = jf.two_cards()
    graphs["CSD-002"].by_id["body"]["primitive"] = "Field"
    graphs["CSD-002"]._draws[("open",)]["body"] = ["input_body"]
    graphs["CSD-002"]._draws[("typed",)]["body"] = ["input_body"]
    ov = cp.load_overlay(jf.write_overlay(tmp_path))
    monkeypatch.setattr(cp, "Journey", lambda *a, **k: jf.FakeJourney(ov, graphs))
    monkeypatch.setattr(rr.Recorder, "provenance", lambda self, j, dial=None: None)
    monkeypatch.setattr(jr, "SEED_SHOWN_S", 1.0)
    monkeypatch.setattr(jr, "OPENING_S", 1.0)
    events: list = []

    class Seed:
        def check(self, seeds):
            return [] if seeds == [{"peer": {"name": "Sam"}}] else [f"unknown seed {seeds}"]

        def make(self, seeds, run):
            events.append(("seed", seeds, run))
            return SimpleNamespace(values={"room_id": "r1"}, sessions={"node": ("http://n", "t"),
                                                                       "peer": ("http://p", "PEER-SESSION")},
                                   shown_by=[("Interact", "tab_people", "")], notes=["peer up"],
                                   down=lambda: events.append(("down",)))

    class Reader:
        def get(self, url, token):
            return 200, {"messages": [{"body": "See you at ten.", "status": "live"}]}

        def login(self, *a):
            return "t"

        def call(self, *a):
            return 200, {}

    def go(app, *extra, seed=True, shell=None, **more):
        ports.reset()
        parts = {"screen": lambda url: app, "shell": shell or jf.Shell(hops={"Contacts": ["tab_people",
                                                                                          "nav_contacts"]}),
                 "node_reader": Reader(), **more}
        if seed:
            parts["seed"] = Seed()
        ports.register("test", **parts)
        record = tmp_path / "journey.json"
        argv = ["run", "chat", "--test-url", "http://app", "--mode", "node", "--record", str(record),
                "--timeout", "1", "--settle", "0", *extra]
        rc = fr.main(argv)
        return rc, json.loads(record.read_text())
    yield go, events
    ports.reset()


def test_a_journey_is_seeded_planned_from_where_the_app_opens_driven_and_read(drive):
    go, events = drive
    app = ChatApp()
    rc, rec = go(app)
    assert rc == 0, rec.get("failure")
    assert rec["verdict"] == "pass" and rec["request"]["journey"] is True
    assert app.clicks == ["tab_people", "nav_contacts", "btn_csd-001_chat", "btn_csd-002_send"]
    assert app.typed == "See you at ten."
    assert rec["counts"] == {"steps": 7, "person": 5, "navigation": 2, "app": 2, "node": 0}
    assert [s["by"] for s in rec["steps"]] == ["person", "person", "app", "person", "app", "person", "person"]
    assert rec["start"]["at_opening"] is True and rec["seed"]["values"] == {"room_id": "r1"}
    assert rec["ends_on"]["drawn"] is True and rec["holds"][0]["result"] == "pass"
    assert rec["then"][0]["holds"][0]["result"] == "pass" and rec["then"][0]["holds"][0]["host"] == "peer"
    assert events[0][0] == "seed" and events[-1] == ("down",)
    assert "PEER-SESSION" not in json.dumps(rec)                 # an owner session is never written


def test_j2_a_press_that_lands_on_another_screen_fails_naming_the_screen(drive):
    go, _ = drive
    rc, rec = go(ChatApp(wrong_tab=True))
    assert rc == 1 and rec["verdict"] == "fail"
    assert "step 2 (press nav_contacts (on the way to Contacts)): the press reaches Contacts; the app is on Other" \
        in rec["failure"]


def test_j3_an_app_that_does_not_stand_where_it_opens_is_refused_by_name_before_the_seed(drive):
    go, events = drive
    rc, rec = go(ChatApp(at="Chat"))
    assert rc == 1 and rec["verdict"] == "error" and "the app stands on {'screen': 'Chat'}" in rec["failure"]
    assert not events


def test_a_journey_that_seeds_and_a_host_with_no_seed_part_is_unimplemented_by_name(drive):
    go, _ = drive
    rc, rec = go(ChatApp(), seed=False)
    assert rc == 1 and rec["verdict"] == "unimplemented" and "no `seed` part" in rec["failure"]


def test_a_journey_plan_prints_its_counts_from_the_host_s_opening(drive, capsys):
    go, _ = drive
    ports.reset()
    ports.register("test", shell=jf.Shell())
    assert fr.main(["plan", "chat", "--mode", "node"]) == 0
    out = capsys.readouterr().out
    assert "journey: chat   starts on: Interact" in out
    assert "counts: 7 steps; 5 the person takes, 2 of them navigation; 2 the app's own; 0 answers of the node" in out
    assert "<- draft='See you at ten.'" in out


class SizedChatApp(ChatApp):
    """ChatApp whose elements carry their window-clipped size, as an app's /tree does; nothing scrolls. `below` is
    a tag drawn on Contacts below the fold (CIRISClient 0.6.15: a request under the add card, in nothing that
    scrolls)."""

    def __init__(self, below=None, **kw):
        super().__init__(**kw)
        self.below = below

    def tree(self):
        out = []
        for e in super().tree():
            e.x, e.y, e.width, e.height = 0, 100, 200, 40
            out.append(e)
        if self.below and self.at == "Contacts":
            out.append(SimpleNamespace(test_tag=self.below, text="", input_value=None, x=0, y=800, width=200,
                                       height=0))
        return out

    def scroll_to(self, tag, direction="down", container=None):
        raise RuntimeError("POST /scroll -> HTTP 404: nothing on screen can scroll")


def test_scroll_reach_a_journey_whose_screens_are_all_on_screen_passes_and_records_the_sweep(drive):

    go, _ = drive
    rc, rec = go(SizedChatApp(), "--scroll-reach")
    assert rc == 0, rec.get("failure")
    assert rec["scroll_reach"]["verdict"] == "pass"
    assert set(rec["scroll_reach"]["screens"]) >= {"Interact", "Contacts", "Chat"}


def test_scroll_reach_a_tag_below_a_fold_that_does_not_scroll_fails_the_journey_naming_it(drive):
    go, _ = drive
    rc, rec = go(SizedChatApp(below="btn_contact_request_accept_g1"), "--scroll-reach")
    assert rc == 1 and rec["verdict"] == "fail"
    assert "btn_contact_request_accept_g1" in rec["failure"] and "Contacts" in rec["failure"]
    # without the option the same journey passes: nothing it presses is out of reach
    rc, rec = go(SizedChatApp(below="btn_contact_request_accept_g1"))
    assert rc == 0 and "scroll_reach" not in rec


def test_scroll_reach_an_app_that_reports_no_size_is_an_error_not_a_pass(drive):
    go, _ = drive
    rc, rec = go(ChatApp(), "--scroll-reach")
    assert rc == 1 and rec["verdict"] == "error"
    assert "neither `visible` nor a width and a height" in rec["failure"]


# ─── a run spec's display name, applied by the journey (CIRISHarness#95) ─────────────────────────────────────────

FILM = {"app": {"destination": "chat", "display_name": "Maya Chen"}}
MAYA = {"display_name": "Maya Chen", "status": "pass", "why": ""}


def film(tmp_path, devices=None) -> str:
    """A run spec whose device names the journey and the name the app is to show (CIRISClient's marketing_group.yaml,
    whose filmed journey showed its owner as the first run's test label)."""
    path = tmp_path / "film.yaml"
    path.write_text(yaml.safe_dump({"harness_run": 1, "run": "film", "devices": devices or FILM}), encoding="utf-8")
    return str(path)


def test_a_journey_applies_the_spec_s_display_name_once_before_its_first_step(drive, tmp_path):
    """On 0.14.3 the host's part was never called by a journey, and the record said so itself: `unimplemented`,
    "not applied by the spec: a run that drives the device applies it ...". A first run of the same spec said
    `pass`."""
    go, events = drive
    app, seen = ChatApp(), []

    def display_name(device, screen, name):
        seen.append((device, screen is app, name, list(app.clicks), [e[0] for e in events]))
        return True
    rc, rec = go(app, "--spec", film(tmp_path), display_name=display_name)
    assert rc == 0, rec.get("failure")
    # once; this run's device and its screen; after the seed, before any press
    assert seen == [("app", True, "Maya Chen", [], ["seed"])]
    assert rec["display_names"] == {"app": MAYA}
    assert app.clicks == ["tab_people", "nav_contacts", "btn_csd-001_chat", "btn_csd-002_send"]


def test_the_name_is_applied_before_the_clip_starts(drive, tmp_path):
    from test_clips import recorder
    go, _ = drive
    order = []
    record = recorder()

    def filming(device, screen, path):
        order.append("the clip starts")
        return record(device, screen, path)

    def display_name(device, screen, name):
        order.append("the name is applied")
        return True
    app = ChatApp()
    real = app.click
    app.click = lambda tag: (order.append("a step"), real(tag))[1]
    rc, rec = go(app, "--spec", film(tmp_path), "--capture", "clips", "--capture-dir", str(tmp_path / "cap"),
                 display_name=display_name, record=filming)
    assert rc == 0, rec.get("failure")
    assert order[:3] == ["the name is applied", "the clip starts", "a step"] and order.count("the name is applied") == 1
    assert rec["display_names"] == {"app": MAYA} and rec["clips"]["status"] == "pass"


def test_a_part_that_fails_is_recorded_in_its_own_words_and_a_host_without_one_by_name(drive, tmp_path):
    go, _ = drive

    def refused(device, screen, name):
        raise RuntimeError("POST /display-name answered 500")
    rc, rec = go(ChatApp(), "--spec", film(tmp_path), display_name=refused)
    assert rc == 0, "a run records the name and is not judged by it, as a first run is not"
    assert rec["display_names"]["app"] == {"display_name": "Maya Chen", "status": "error",
                                           "why": "RuntimeError: POST /display-name answered 500"}
    rc, rec = go(ChatApp(), "--spec", film(tmp_path), display_name=lambda d, s, n: False)
    assert rec["display_names"]["app"]["status"] == "error" and "declined" in rec["display_names"]["app"]["why"]
    rc, rec = go(ChatApp(), "--spec", film(tmp_path))
    assert rc == 0 and rec["display_names"]["app"]["status"] == "unimplemented"
    assert rec["display_names"]["app"]["why"] == cap.DISPLAY_NAME_NO_PART


def test_the_name_goes_to_the_device_this_run_drives_and_to_no_other(drive, tmp_path):
    go, _ = drive
    seen = []
    two = {"a": {"platform": "android", "destination": "chat", "display_name": "Maya Chen"},
           "b": {"platform": "ios", "destination": "chat", "display_name": "Sam Rivera"}}
    rc, rec = go(ChatApp(), "--spec", film(tmp_path, two), "--device", "b",
                 display_name=lambda d, s, n: seen.append((d, n)) or True)
    assert rc == 0 and seen == [("b", "Sam Rivera")]
    assert rec["display_names"]["b"]["status"] == "pass"
    assert rec["display_names"]["a"]["status"] == "unimplemented", "the other leg's device: not this run's to apply"


def test_a_journey_told_not_to_apply_the_name_applies_none_and_says_so(drive, tmp_path):
    go, _ = drive
    seen = []
    rc, rec = go(ChatApp(), "--spec", film(tmp_path), "--no-display-name",
                 display_name=lambda d, s, n: seen.append(n) or True)
    assert rc == 0 and seen == []
    assert rec["display_names"] == {"app": {"display_name": "Maya Chen", "status": "unimplemented",
                                            "why": cap.DISPLAY_NAME_NOT_HERE}}
