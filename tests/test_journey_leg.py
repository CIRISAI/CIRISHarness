"""A journey on a platform leg, a journey's A/B, and the planner's three rules a journey needed (J3, J6 to J8, J10).

J3   the leg first takes the app to the destination that makes it owned, unfilmed and recorded apart, then runs
     the journey with the capture; the journey's row is its record's verdict
J6   a Choice claimed by a keyed `was:` family gives the family to the pick
J7   a write is sent with a text blank when the act's own guard weighs it blank, or the overlay says so
J8   an instance a declared code gap says the code does not draw is not asked of the app, and a gap the card no
     longer declares is a plan error
J10  a leg suite may name `{capture}` and `{capture_dir}`; `ab compare` reads a journey's counts and states the
     difference in the person's steps and in navigation, for two plans of different lengths
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from ciris_harness import ab
from ciris_harness import capped
from ciris_harness import card_plan as cp
from ciris_harness import harness_config as hc
from ciris_harness import platform_leg as pl
import journey_fakes as jf
from test_platform_leg import FakeCommand, FakeHost

SPEC = {"harness_run": 1, "run": "ux_before_chat", "devices": {"app": {"destination": "chat"}},
        "pace": {"step_s": 1.0}}


class JourneyCommand(FakeCommand):
    """The engine's subprocess runner: a journey's run writes its record, with the verdict and counts it is given."""

    def __init__(self, verdict="pass", rcs=None):
        super().__init__(rcs)
        self.verdict = verdict

    def __call__(self, argv, cwd, limit, log, env=None):
        rc, tail = super().__call__(argv, cwd, limit, log, env)
        if "--leg-values" in argv:
            rec = Path(argv[argv.index("--record") + 1])
            rec.write_text(json.dumps({"verdict": self.verdict, "failure": None if self.verdict == "pass" else
                                       "the host registers no `seed` part",
                                       "counts": {"steps": 8, "person": 3, "navigation": 0, "app": 2, "node": 3}}))
            return (0 if self.verdict == "pass" else 1), tail
        return rc, tail


@pytest.fixture
def leg(tmp_path, monkeypatch):
    jf.fake_card_model(monkeypatch)
    overlay = jf.write_overlay(tmp_path)
    old = hc.use(hc.HarnessConfig(host="t", destinations=overlay))
    (tmp_path / "spec.yaml").write_text(yaml.safe_dump(SPEC), encoding="utf-8")

    def go(capture="clips", command=None, target="new_id", spec="spec.yaml", suites=None, device="app"):
        clock = capped.MeshClock(capped.clamp(20))
        host = FakeHost()
        host.clock = clock
        lg = pl.Leg("android", tmp_path / "work" / "android", tmp_path / "evidence" / "android")
        req = pl.Request(mode="run", target=target, capture=capture, spec=spec, device=device, suites=suites or {})
        cmd = command or JourneyCommand()
        run = pl.LegRun(host, lg, req, tmp_path / "records", clock, root=tmp_path, command=cmd)
        return run, run.run(), cmd
    yield go
    hc.use(old)


def test_j3_the_leg_makes_the_app_owned_unfilmed_then_films_the_journey(leg, tmp_path):
    run, doc, cmd = leg()
    first, journey = [a for a in cmd.argvs if "ciris_harness" in a]
    assert first[first.index("run") + 1] == "first" and "--capture" not in first     # owned_by: {node: first}
    assert journey[journey.index("run") + 1] == "chat" and journey[journey.index("--capture") + 1] == "clips"
    assert journey[journey.index("--window") + 1] == "compact" and journey[journey.index("--mode") + 1] == "node"
    assert Path(journey[journey.index("--record") + 1]).name == "journey-android.json"
    values = json.loads(Path(journey[journey.index("--leg-values") + 1]).read_text())
    assert values["node_binary"] == "/n/ciris-server" and values["capture"] == "clips"
    names = [m["name"] for m in doc["mode"]]
    assert names[:2] == ["first run first", "journey chat"] and "clips" in names
    row = doc["mode"][1]
    assert row["verdict"] == "pass" and row["counts"]["person"] == 3


def test_j3_a_journey_whose_record_says_unimplemented_is_that_on_the_leg_and_a_failed_prelude_runs_no_journey(leg):
    _, doc, _ = leg(command=JourneyCommand(verdict="unimplemented"))
    row = next(m for m in doc["mode"] if m["name"] == "journey chat")
    assert row["verdict"] == "unimplemented" and "no `seed` part" in row["detail"]
    _, doc, cmd = leg(command=FailingFirst())
    row = next(m for m in doc["mode"] if m["name"] == "journey chat")
    assert row["verdict"] == "fail" and "the app is not owned" in row["detail"]
    assert not any("--leg-values" in a for a in cmd.argvs)


class FailingFirst(JourneyCommand):
    def __call__(self, argv, cwd, limit, log, env=None):
        if "--leg-values" not in argv and "first" in argv:
            super().__call__(argv, cwd, limit, log, env)
            return 1, "first run failed"
        return super().__call__(argv, cwd, limit, log, env)


def test_on_a_leg_the_display_name_is_the_journey_s_to_apply_once_the_app_is_owned(leg, tmp_path):
    """CIRISHarness#95. The first run that makes the app owned is told not to apply the spec's display name, also
    when it is handed the spec (for the device's own answers, or a cycle): the journey applies it, so the leg
    applies it once, and after everything the first run types."""
    named = {**SPEC, "devices": {"app": {"destination": "chat", "display_name": "Maya Chen",
                                         "answers": {"visible": False}}}}
    (tmp_path / "named.yaml").write_text(yaml.safe_dump(named), encoding="utf-8")
    _, _, cmd = leg(spec="named.yaml")
    first, journey = [a for a in cmd.argvs if "ciris_harness" in a]
    assert first[first.index("run") + 1] == "first" and "--spec" in first and "--no-display-name" in first
    assert journey[journey.index("run") + 1] == "chat" and "--no-display-name" not in journey
    assert journey[journey.index("--spec") + 1] == "named.yaml" and journey[journey.index("--device") + 1] == "app"
    # a first run that is the leg's own run (no journey after it) is told nothing of the kind
    plain = {**named, "devices": {"app": {"destination": "new_id", "display_name": "Maya Chen",
                                          "answers": {"visible": False}}}}
    (tmp_path / "plain_named.yaml").write_text(yaml.safe_dump(plain), encoding="utf-8")
    _, _, cmd = leg(spec="plain_named.yaml", capture="none")
    (only,) = [a for a in cmd.argvs if "ciris_harness" in a]
    assert "--spec" in only and "--no-display-name" not in only


def test_a_leg_tells_its_journey_which_device_it_is_or_to_apply_no_name(leg, tmp_path):
    """With no capture, no cycle and no answers the leg had not worked out which of the spec's devices it is, and
    the journey would take the spec's first: its display name, on another device's app."""
    two = {**SPEC, "devices": {"desk": {"platform": "linux", "destination": "chat", "display_name": "Sam Rivera"},
                               "phone": {"platform": "android", "destination": "chat", "display_name": "Maya Chen"}}}
    (tmp_path / "two.yaml").write_text(yaml.safe_dump(two), encoding="utf-8")
    _, _, cmd = leg(spec="two.yaml", capture="none", target="chat", device="")
    journey = next(a for a in cmd.argvs if "--leg-values" in a)
    assert journey[journey.index("--device") + 1] == "phone" and "--no-display-name" not in journey
    # a leg that is none of the spec's devices (this one is on android): no name is its own
    other = {**SPEC, "devices": {"desk": {"platform": "linux", "destination": "chat", "display_name": "Sam Rivera"}}}
    (tmp_path / "other.yaml").write_text(yaml.safe_dump(other), encoding="utf-8")
    _, _, cmd = leg(spec="other.yaml", capture="none", target="chat", device="")
    journey = next(a for a in cmd.argvs if "--leg-values" in a)
    assert "--device" not in journey and "--no-display-name" in journey


def test_a_leg_whose_device_names_no_journey_runs_its_first_run_filmed_as_before(leg, tmp_path):
    (tmp_path / "plain.yaml").write_text(yaml.safe_dump({**SPEC, "devices": {"app": {"destination": "new_id"}}}))
    _, doc, cmd = leg(spec="plain.yaml")
    runs = [a for a in cmd.argvs if "ciris_harness" in a]
    assert len(runs) == 1 and runs[0][runs[0].index("run") + 1] == "new_id" and "--capture" in runs[0]


def test_j10_a_leg_suite_may_name_the_leg_s_capture_and_its_directory(leg, tmp_path):
    suites = {"look": {"legs": "all", "cmd": "{python} look.py --capture {capture} --dir {capture_dir}"}}
    _, doc, cmd = leg(suites=suites)
    look = next(a for a in cmd.argvs if "look.py" in a)
    assert look[look.index("--capture") + 1] == "clips" and look[look.index("--dir") + 1].endswith("capture")


# ─── J6, J7, J8: the planner's rules, on a CardGraph over a stand-in model ────

def graph(monkeypatch, instances, extra=None, gaps=()):
    jf.fake_card_model(monkeypatch, {"CSD-103-x.md": list(gaps)})
    g = object.__new__(cp.CardGraph)
    g.id, g.path = "CSD-103", Path("CSD-103-x.md")
    by_id = {i["id"]: i for i in instances}
    walk = lambda effs: list(effs)  # noqa: E731
    g.m = SimpleNamespace(instances=instances, _walk=walk, surface="community_roster",
                          tags=lambda inst: [("", f"btn_community_roster_{inst['id']}")],
                          prefix_of=lambda inst: "opt")
    g.by_id, g.drawn_by = by_id, {}
    g.sends_text = {"invite": ["add_key"]}
    g.blank_ok = g._blank_ok((extra or {}).get("blank_ok") or {})
    g.not_drawn = g._not_drawn((extra or {}).get("not_drawn") or {})
    return g


INSTANCES = [
    {"id": "add_contact", "primitive": "Choice", "was": "row_community_add_contact_$key"},
    {"id": "add_key", "primitive": "Field"},
    {"id": "add_submit_invite", "primitive": "Action", "enabled": "add_key != blank or picked = contact",
     "effect": [{"open": "invite"}]},
    {"id": "invite", "primitive": "ConfirmSheet"},
    {"id": "counter", "primitive": "FieldRow"},
]


def test_j6_a_pick_on_a_choice_claimed_by_a_keyed_family_carries_the_family(monkeypatch):
    g = graph(monkeypatch, INSTANCES)
    assert g.tags_of("add_contact", option="contact") == ["opt_community_roster_add_contact.contact",
                                                          "row_community_add_contact_$key"]


def test_j7_the_act_s_own_guard_lets_the_write_go_with_the_text_blank(monkeypatch):
    g = graph(monkeypatch, INSTANCES)
    assert g.blank_ok == {"invite": {"add_key"}}
    plain = [dict(i) for i in INSTANCES]
    plain[2]["enabled"] = "picked = contact"
    assert graph(monkeypatch, plain).blank_ok == {}
    assert graph(monkeypatch, plain, {"blank_ok": {"invite": ["add_key"]}}).blank_ok == {"invite": {"add_key"}}
    with pytest.raises(cp.PlanError, match="`invite` may send `nope` blank"):
        graph(monkeypatch, plain, {"blank_ok": {"invite": ["nope"]}})


def test_j7_the_confirm_is_reached_with_the_text_blank_only_where_it_may_be():
    fg = jf.FakeGraph("CSD-103", ["at", "sheet", "add_key"], {
        ("picked", "invite", "blank"): [("confirm invite", "confirm", ("done", "none", "blank"), "invite", False)]},
        {}, start=lambda ctx: ("picked", "invite", "blank"), texts={"invite": ["add_key"]})
    s = ("picked", "invite", "blank")
    assert cp.allowed_edges(fg, s) == []
    fg.blank_ok = {"invite": {"add_key"}}
    assert [e.label for e, _ in cp.allowed_edges(fg, s)] == ["confirm invite"]


def test_j8_an_instance_a_declared_gap_says_is_not_drawn_is_not_asked_and_the_step_says_why(monkeypatch):
    g = graph(monkeypatch, INSTANCES, {"not_drawn": {"counter": "counter-past-half"}}, gaps=["counter-past-half"])
    assert g.not_drawn == {"counter": ("counter-past-half", None)}
    with pytest.raises(cp.PlanError, match="declares no such gap .*the gap closed"):
        graph(monkeypatch, INSTANCES, {"not_drawn": {"counter": "closed-gap"}}, gaps=["other"])
    with pytest.raises(cp.PlanError, match="`under: add_key` is no ConfirmSheet"):
        graph(monkeypatch, INSTANCES, {"not_drawn": {"counter": {"gap": "g", "under": "add_key"}}}, gaps=["g"])
    fg = jf.FakeGraph("CSD-091", ["at"], {("start",): [("press send", "press", ("sent",), "send", False)]},
                      {("sent",): {"room": ["chat_room"], "counter": ["txt_counter"]}},
                      not_drawn={"counter": ("counter-past-half", None)})
    j = SimpleNamespace(graph=lambda card: fg)
    steps, _ = cp.steps_of(j, [cp.Hop("CSD-091", fg.edges(("start",))[0], ("start",), ("sent",))], {}, real=True)
    assert "counter" not in steps[0].drawn and steps[0].other["not_asked"] == {"counter": "counter-past-half"}


# ─── item 4: `ab compare` over two journeys of different lengths ─────────────

def journey_arm(root: Path, arm: str, nav: int, verdict="pass"):
    leg = f"linux-{arm}"
    rd = root / "records" / f"harness-records-platform-{leg}"
    rd.mkdir(parents=True)
    (rd / "platform-linux.json").write_text(json.dumps({
        "command": "platform", "platform": "linux", "arm": arm, "leg": leg, "verdict": verdict, "failure": None,
        "client": {"spec": "pin"}, "variant": {}, "seed": "7",
        "mode": [{"name": "first run new_id", "verdict": "pass", "seconds": 40},
                 {"name": "journey chat", "verdict": verdict, "seconds": 9.5}]}))
    (rd / "first_run-linux.json").write_text(json.dumps({"command": "run", "ok": True,
                                                         "request": {"destination": "new_id"},
                                                         "plan": {"steps": [{"kind": "press"}] * 28}}))
    steps = [{"kind": "press", "card": "shell", "inst": f"tab{i}", "by": "person", "other": {"navigation": True}}
             for i in range(nav)] + [{"kind": "auto", "card": "CSD-005", "inst": "load", "by": "app"},
                                     {"kind": "press", "card": "CSD-005", "inst": "chat", "by": "person"},
                                     {"kind": "answer", "card": "CSD-091", "by": "node"}]
    (rd / "journey-linux.json").write_text(json.dumps({
        "command": "run", "ok": verdict == "pass", "request": {"destination": "chat", "journey": True},
        "plan": {"exit": "chat", "steps": steps, "counts": cp.counts(steps)},
        "steps": [{"n": i + 1, "seconds": 0.5} for i in range(len(steps))], "timing": {"steps_s": 0.5 * len(steps)}}))


def test_item4_ab_compare_reads_each_arm_s_journey_and_states_the_difference_in_the_person_s_steps(tmp_path):
    journey_arm(tmp_path, "a", nav=2)
    journey_arm(tmp_path, "b", nav=0)
    doc = ab.compare(ab.discover(tmp_path / "records", tmp_path / "capture"), stills_wanted=False, lib=None)
    p = doc["platforms"]["linux"]
    a, b = (p["arms"][x]["destination"] for x in ("a", "b"))
    assert a["name"] == b["name"] == "chat" and a["journey"] and a["steps"] == 5 and b["steps"] == 3
    assert a["counts"] == {"steps": 5, "person": 3, "navigation": 2, "app": 1, "node": 1}
    assert a["prelude"] == {"name": "new_id", "ok": True} and a["wall_seconds"] == 9.5
    assert p["plan"]["same"] is False and (p["plan"]["a_steps"], p["plan"]["b_steps"]) == (5, 3)
    assert p["plan"]["difference"] == {"steps": -2, "person": -2, "navigation": -2, "app": 0, "node": 0}
    assert p["plan"]["says"] == ("Arm B: 2 fewer steps the person takes (1 against 3); 2 fewer of them navigation "
                                 "(0 against 2); 3 steps against 5 in all.")
    assert any("(navigation)" in line for line in p["plan"]["diff"])
    page = ab.page(doc, tmp_path)
    assert "<th>the person's</th><th>navigation</th>" in page and "2 fewer of them navigation" in page
    assert "first run to new_id (passed); that run is not counted" in page
