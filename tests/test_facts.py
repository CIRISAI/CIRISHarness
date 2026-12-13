"""A device's own facts answer the plan. A card can declare an input that is a fact of the device and not a choice
of the person (CIRISClient's `device.on_device`: a phone offers a model on the device, a desktop does not), and the
plan differs by it. The host's optional `facts` part says it, once per device, after the app is up and before the
plan; it answers under every explicit answer; the record says what was said, what was used, what was overridden,
and where each planned answer came from; and a replay plans from the facts its record holds. A platform leg also
hands the first run the run spec's own answers for its device. Fakes throughout: the host part, the cards, the
planner, the app, the drive and the first run's subprocess."""

from __future__ import annotations

import json
import subprocess
import urllib.request
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from ciris_harness import capped
from ciris_harness import card_dial as cd
from ciris_harness import card_plan as cp
from ciris_harness import components as c
from ciris_harness import facts as fx
from ciris_harness import first_run as fr
from ciris_harness import harness_config as hc
from ciris_harness import harness_ports as ports
from ciris_harness import platform_leg as pl
from ciris_harness import resolve as r
from ciris_harness import run_record as rr
from ciris_harness import scene

from test_platform_leg import FakeHost

ROOT = Path(__file__).resolve().parents[1]
#: The inputs the fake cards declare, as `--answers` takes them.
NAMES = ["age", "claim", "device.on_device", "provider", "visibility"]
PHONE = {"device.on_device": True}


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    ports.reset()

    def refuse(*a, **k):
        raise AssertionError("a test reached the network")
    monkeypatch.setattr(urllib.request, "urlopen", refuse)
    monkeypatch.setattr(subprocess, "run", refuse)
    yield
    ports.reset()


# ─── the host part ───────────────────────────────────────────────────────────

def test_a_host_registers_a_facts_part_and_a_misspelt_one_is_refused():
    part = lambda device, screen: PHONE  # noqa: E731
    assert ports.register("h", facts=part).facts is part and ports.register("h").facts is None
    with pytest.raises(hc.HarnessError, match=r"unknown part\(s\) \['fact'\]"):
        ports.register("h", fact=part)


def test_the_part_is_asked_with_the_device_and_its_screen_and_what_it_says_is_kept():
    seen = []
    screen = object()
    said = fx.read("phone", screen, lambda d, s: seen.append((d, s)) or {"device.on_device": True, "locale": "am"})
    assert seen == [("phone", screen)]
    assert said == {"status": "read", "said": {"device.on_device": True, "locale": "am"}, "why": ""}
    ports.register("h", facts=lambda d, s: PHONE)
    assert fx.read("phone", screen)["said"] == PHONE, "the registered host's part, when none is handed in"


def test_without_the_part_nothing_is_asked_and_nothing_changes():
    ports.register("h")
    assert fx.read("phone", object()) == {"status": "absent", "said": {}, "why": ""} == fx.absent()


def boom(device, screen):
    raise OSError("the test server answered 503")


@pytest.mark.parametrize("part, want", [
    (boom, "the host's `facts` part raised OSError for device phone: the test server answered 503"),
    (lambda d, s: ["device.on_device"], "the host's `facts` part answered ['device.on_device'] for device phone, "
                                        "not a mapping of input name to a string or true or false"),
    (lambda d, s: None, "the host's `facts` part answered None for device phone, not a mapping"),
    (lambda d, s: {"device.on_device": 1}, "answered 'device.on_device' for device phone with something that is "
                                           "not a string or true or false"),
    (lambda d, s: {"claim": ["failed", "done"]}, "answered 'claim' for device phone with something that is not"),
    (lambda d, s: {"": "x"}, "(or under a name that is not one)"),
    (lambda d, s: {7: "x"}, "answered 7 for device phone"),
])
def test_a_part_that_raises_or_answers_nonsense_is_an_error_naming_it(part, want):
    said = fx.read("phone", object(), part)
    assert said["status"] == "error" and said["said"] == {} and want in said["why"]


def test_a_key_the_cards_do_not_declare_is_named_with_the_inputs_there_are():
    assert fx.undeclared({"device.on_device": True, "provider": "local"}, NAMES) == ""
    assert fx.undeclared({"device.onDevice": True, "locale": "am"}, NAMES) == (
        "the host's `facts` part names ['device.onDevice', 'locale'], which the cards do not declare; the inputs "
        "there are: age, claim, device.on_device, provider, visibility")
    assert fx.undeclared({"x": "y"}, []).endswith("the inputs there are: (none)")


# ─── where an answer comes from ──────────────────────────────────────────────

def test_a_later_source_wins_and_each_answer_says_where_it_came_from():
    answers, sources = fx.layer(fact={"a": "fact", "b": "fact", "c": "fact", "d": "fact"},
                                observed={"b": "observed", "c": "observed", "d": "observed"},
                                spec={"c": "spec", "d": "spec"}, asked={"d": "asked"})
    assert answers == {"a": "fact", "b": "observed", "c": "spec", "d": "asked"}
    assert sources == {"a": "fact", "b": "observed", "c": "spec", "d": "asked"}
    assert fx.SOURCES == ("default", "fact", "observed", "spec", "asked"), "weakest first"
    assert fx.layer() == ({}, {}) and fx.layer(fact=None, asked={"x": 1}) == ({"x": 1}, {"x": "asked"})
    said = fx.planned({"e": "the destination's own", **answers}, sources)
    assert said["e"] == {"value": "the destination's own", "from": "default"}
    assert said["a"] == {"value": "fact", "from": "fact"} and said["d"]["from"] == "asked"


def test_the_record_says_what_was_said_what_was_used_and_what_an_explicit_answer_overrode():
    host = {"status": "read", "said": {"device.on_device": True, "provider": "local"}, "why": ""}
    answers, sources = fx.layer(fact=host["said"], spec={"provider": "openai"})
    assert fx.record(host, answers, sources) == {
        "status": "read", "why": "", "said": {"device.on_device": True, "provider": "local"},
        "used": {"device.on_device": True},
        "overridden": {"provider": {"fact": "local", "value": "openai", "by": "spec"}}}
    assert fx.record(fx.absent(), {}, {}) == {"status": "absent", "why": "", "said": {}, "used": {},
                                              "overridden": {}}


# ─── a run spec's own answers for a device ───────────────────────────────────

SPEC = {"harness_run": 1, "run": "with_ai",
        "devices": {"phone": {"platform": "android", "destination": "new_id_with_agent",
                              "answers": {"device.on_device": True, "age": "adult", "visible": False,
                                          "name": "Maya Okafor", "username": "maya"}},
                    "desk": {"platform": "linux", "destination": "new_id_with_agent"}}}


def test_a_device_s_answers_are_read_as_a_dial_reads_them():
    answers, texts = fx.spec_answers(SPEC, "phone")
    assert answers == {"device.on_device": True, "age": "adult", "visibility": "only_added"}, \
        "the dial's words become the cards' names"
    assert texts == {"person_name": "Maya Okafor", "username": "maya"}, "and the words that are texts are texts"
    assert fx.spec_answers(SPEC, "desk") == ({}, {}) == fx.spec_answers(SPEC, "tablet")
    assert fx.spec_answers(None, "phone") == ({}, {}) == fx.spec_answers(SPEC, None)
    bad = {"devices": {"phone": {"answers": {"visible": "sometimes"}}}}
    with pytest.raises(cd.DialError, match="device `phone`: `visible` is one of .*, not 'sometimes'"):
        fx.spec_answers(bad, "phone")


# ─── the inputs there are ────────────────────────────────────────────────────

def graph(**kw):
    m = SimpleNamespace(locals=kw.get("locals", []), takes=kw.get("takes", []), reads=kw.get("reads", []),
                        writes=kw.get("writes", []), kind=kw.get("kind", {}))
    return SimpleNamespace(m=m)


def journey(section=None):
    graphs = {"CSD-083": graph(locals=["provider", "age", "handed"], takes=["handed"], reads=["device"],
                               kind={"device.on_device": "carry", "provider": "local"}),
              "CSD-147": graph(writes=["claim"], reads=["anchor"]),
              "CSD-093": graph(locals=["code"])}
    dest = SimpleNamespace(origins={"CSD-083": [{"mode": "agent"}]}, section=section)
    return SimpleNamespace(ov=SimpleNamespace(destinations={"new_id": dest}), graph=lambda card: graphs[card],
                           handoff=lambda card: ("CSD-147", {}, []) if card == "CSD-083" else None)


def test_the_names_answers_takes_are_the_wizard_s_its_chain_s_and_its_section_s():
    assert cp.answer_names(journey(), "new_id") == ["age", "anchor", "claim", "device", "device.on_device",
                                                    "provider"], "not `handed`, which the card takes from another"
    assert "code" in cp.answer_names(journey({"card": "CSD-093"}), "new_id", "CSD-083")
    with pytest.raises(cp.PlanError, match="no exit `nowhere`"):
        cp.answer_names(journey(), "nowhere")
    with pytest.raises(cp.PlanError, match="is reached from .'CSD-083'., not CSD-005"):
        cp.answer_names(journey(), "new_id", "CSD-005")


# ─── the run command ─────────────────────────────────────────────────────────

STEPS = [cp.Step(i, "CSD-083", "press", f"press {x}", inst=x, device=None) for i, x in
         enumerate(("start", "next", "apply"), 1)]


@pytest.fixture()
def run_cmd(tmp_path, monkeypatch):
    """`ciris-harness run new_id_with_agent ...` with the cards, the app and the drive faked. The fake planner
    keeps the answers it was given and adds the destination's own (`visibility`), as the real one does.
    go(*argv, part=<the host's facts part>, observed=<what the app drew>) -> (rc, the record or None, the events)."""
    events: list = []

    def plan(j, dest, answers=None, texts=None, **kw):
        events.append(("plan", dict(answers or {})))
        full = {"visibility": "only_added", **(answers or {})}
        return SimpleNamespace(exit=dest, steps=STEPS, answers=full,
                               as_dict=lambda: {"exit": dest, "answers": full, "steps": len(STEPS)})
    monkeypatch.setattr(fr.cp, "Journey", lambda: SimpleNamespace())
    monkeypatch.setattr(fr.cp, "plan", plan)
    monkeypatch.setattr(fr.cp, "answer_names", lambda j, dest, origin=None: list(NAMES))
    monkeypatch.setattr(fr, "_screen", lambda url: SimpleNamespace(url=url))
    monkeypatch.setattr(rr.Recorder, "provenance", lambda self, j, dial=None: None)
    box: dict = {}
    monkeypatch.setattr(fr, "observe", lambda j, drv: (events.append(("observe",)), {
        "drawn": "btn_apple" if box.get("observed") else None, "says": "the app drew Apple's button",
        "answers": dict(box.get("observed") or {})})[1])

    def drive(t, drv, texts, node_url, *a, after_step=None, **kw):
        events.append(("drive", dict(texts)))
        return {"steps": [{"n": s.n} for s in t.steps], "holds": []}
    monkeypatch.setattr(fr, "drive_trace", drive)

    def go(*argv, part=None, observed=None, record="r.json"):
        events.clear()
        box["observed"] = observed
        ports.reset()
        if part is not None:
            def asked(device, screen):
                events.append(("facts", device, screen.url))
                return part(device, screen)
            ports.register("CIRISAgent", facts=asked)
        else:
            ports.register("CIRISAgent")
        (tmp_path / record).unlink(missing_ok=True)
        rc = fr.main(["run", "new_id_with_agent", "--record", str(tmp_path / record), "--test-url", "http://app",
                      *argv])
        p = tmp_path / record
        return rc, (json.loads(p.read_text(encoding="utf-8")) if p.is_file() else None), list(events)
    return go


def test_a_phone_s_fact_answers_the_plan_and_the_record_says_it_came_from_the_device(run_cmd):
    rc, rec, events = run_cmd("--device", "phone", part=lambda d, s: PHONE)
    assert rc == 0 and rec["ok"] is True
    assert [e[0] for e in events] == ["facts", "observe", "plan", "drive"], \
        "asked once, after the app is up and before the plan and any step"
    assert events[0] == ("facts", "phone", "http://app") and events[2] == ("plan", {"device.on_device": True})
    assert rec["facts"] == {"status": "read", "why": "", "said": PHONE, "used": PHONE, "overridden": {}}
    assert rec["answers"] == {"device.on_device": {"value": True, "from": "fact"},
                              "visibility": {"value": "only_added", "from": "default"}}
    assert rec["request"]["facts"] == PHONE and rec["request"]["spec_answers"] == {}


def test_without_the_part_the_plan_is_the_one_it_always_was(run_cmd):
    rc, rec, events = run_cmd()
    assert rc == 0 and [e[0] for e in events] == ["observe", "plan", "drive"] and events[1] == ("plan", {})
    assert rec["facts"]["status"] == "absent" and rec["facts"]["said"] == {}
    assert rec["answers"] == {"visibility": {"value": "only_added", "from": "default"}}


def test_an_answer_asked_on_the_command_line_wins_and_the_record_says_the_fact_was_overridden(run_cmd, capsys):
    rc, rec, events = run_cmd("--answers", "device.on_device=false,provider=openai", part=lambda d, s: PHONE)
    assert rc == 0 and events[2] == ("plan", {"device.on_device": "false", "provider": "openai"})
    assert rec["facts"]["said"] == PHONE and rec["facts"]["used"] == {}
    assert rec["facts"]["overridden"] == {"device.on_device": {"fact": True, "value": "false", "by": "asked"}}
    assert rec["answers"]["device.on_device"] == {"value": "false", "from": "asked"}
    assert rec["answers"]["provider"]["from"] == "asked"
    assert ("the device's fact device.on_device=True is overridden by the asked answer false"
            in capsys.readouterr().out)


def test_the_spec_s_answers_for_the_device_win_over_a_fact_and_lose_to_what_is_asked(run_cmd, tmp_path):
    doc = {**SPEC, "devices": {"phone": {"platform": "android", "answers": {"device.on_device": False,
                                                                           "age": "adult", "provider": "local"}}}}
    (tmp_path / "s.yaml").write_text(yaml.safe_dump(doc), encoding="utf-8")
    rc, rec, events = run_cmd("--spec", str(tmp_path / "s.yaml"), "--device", "phone", "--capture", "none",
                              "--answers", "provider=openai", part=lambda d, s: {**PHONE, "age": "minor"})
    assert rc == 0 and events[2] == ("plan", {"device.on_device": False, "age": "adult", "provider": "openai"})
    assert {k: v["from"] for k, v in rec["answers"].items()} == {
        "device.on_device": "spec", "age": "spec", "provider": "asked", "visibility": "default"}
    assert rec["facts"]["overridden"] == {"device.on_device": {"fact": True, "value": False, "by": "spec"},
                                          "age": {"fact": "minor", "value": "adult", "by": "spec"}}
    assert rec["request"]["spec_answers"] == {"device.on_device": False, "age": "adult", "provider": "local"}


def test_what_the_app_drew_wins_over_a_fact_and_loses_to_the_spec(run_cmd, tmp_path):
    (tmp_path / "s.yaml").write_text(yaml.safe_dump(SPEC), encoding="utf-8")
    rc, rec, events = run_cmd("--spec", str(tmp_path / "s.yaml"), "--device", "phone", "--capture", "none",
                              part=lambda d, s: {"provider": "local", "claim": "done"},
                              observed={"provider": "apple", "age": "minor"})
    assert events[2][1] == {"provider": "apple", "claim": "done", "age": "adult", "device.on_device": True,
                            "visibility": "only_added"}
    assert {k: v["from"] for k, v in rec["answers"].items()} == {
        "provider": "observed", "claim": "fact", "age": "spec", "device.on_device": "spec", "visibility": "spec"}
    assert rec["facts"]["overridden"] == {"provider": {"fact": "local", "value": "apple", "by": "observed"}}


def test_a_part_that_raises_is_an_error_before_the_plan_and_before_any_step(run_cmd, capsys):
    rc, rec, events = run_cmd("--device", "phone", part=boom)
    assert rc == 1 and [e[0] for e in events] == ["facts"], "no observation, no plan, no step"
    assert rec["ok"] is False and rec["verdict"] == "error"
    assert rec["failure"] == ("facts: the host's `facts` part raised OSError for device phone: the test server "
                              "answered 503")
    assert rec["facts"]["status"] == "error" and rec["facts"]["why"] in rec["failure"]
    assert "FAIL facts: the host's `facts` part raised OSError" in capsys.readouterr().out


def test_a_fact_the_cards_do_not_declare_is_refused_by_name_with_the_inputs_there_are(run_cmd):
    rc, rec, events = run_cmd(part=lambda d, s: {"device.onDevice": True})
    assert rc == 1 and "plan" not in [e[0] for e in events] and "drive" not in [e[0] for e in events]
    assert rec["verdict"] == "error" and rec["facts"]["status"] == "error"
    assert rec["failure"] == ("facts: the host's `facts` part names ['device.onDevice'], which the cards do not "
                              "declare; the inputs there are: age, claim, device.on_device, provider, visibility")
    assert rec["facts"]["said"] == {"device.onDevice": True}, "what the host said is still in the record"


def test_a_device_with_no_name_on_the_command_line_is_the_spec_s_first_or_app(run_cmd, tmp_path):
    rc, rec, events = run_cmd(part=lambda d, s: {})
    assert events[0][1] == "app" and rec["facts"] == {"status": "read", "why": "", "said": {}, "used": {},
                                                      "overridden": {}}
    (tmp_path / "s.yaml").write_text(yaml.safe_dump(SPEC, sort_keys=False), encoding="utf-8")
    rc, rec, events = run_cmd("--spec", str(tmp_path / "s.yaml"), "--capture", "none", part=lambda d, s: {})
    assert events[0][1] == "phone"


def test_the_spec_s_texts_are_typed_unless_the_command_line_gives_them_and_a_password_is_redacted(run_cmd,
                                                                                                  tmp_path):
    doc = {**SPEC, "devices": {"phone": {"answers": {"username": "maya", "password": "Sp3c!password",
                                                     "name": "Maya Okafor"}}}}
    (tmp_path / "s.yaml").write_text(yaml.safe_dump(doc), encoding="utf-8")
    rc, rec, events = run_cmd("--spec", str(tmp_path / "s.yaml"), "--device", "phone", "--capture", "none")
    typed = events[-1][1]
    assert (typed["username"], typed["password"], typed["person_name"]) == ("maya", "Sp3c!password", "Maya Okafor")
    assert events[1] == ("plan", {}), "a text is not an answer"
    assert "Sp3c!password" not in json.dumps(rec) and rec["request"]["texts"]["password"] == rr.REDACTED
    rc, rec, events = run_cmd("--spec", str(tmp_path / "s.yaml"), "--device", "phone", "--capture", "none",
                              "--username", "qa2", "--text", "person_name=Sam")
    typed = events[-1][1]
    assert (typed["username"], typed["person_name"], typed["password"]) == ("qa2", "Sam", "Sp3c!password")


def test_a_word_of_the_spec_s_given_a_value_it_does_not_take_fails_by_name(run_cmd, tmp_path, capsys):
    doc = {**SPEC, "devices": {"phone": {"answers": {"visible": "sometimes"}}}}
    (tmp_path / "s.yaml").write_text(yaml.safe_dump(doc), encoding="utf-8")
    rc, rec, events = run_cmd("--spec", str(tmp_path / "s.yaml"), "--device", "phone", "--capture", "none")
    assert rc == 1 and events == [] and "FAIL device `phone`: `visible` is one of" in capsys.readouterr().out


def test_a_dry_run_asks_no_host_and_still_plans_with_the_spec_s_answers(run_cmd, tmp_path, monkeypatch):
    monkeypatch.setattr(fr, "_print_trace", lambda *a, **k: None)
    (tmp_path / "s.yaml").write_text(yaml.safe_dump(SPEC), encoding="utf-8")
    rc, rec, events = run_cmd("--spec", str(tmp_path / "s.yaml"), "--device", "phone", "--dry", part=boom)
    assert rc == 0 and rec is None and [e[0] for e in events] == ["plan"]
    assert events[0][1] == {"device.on_device": True, "age": "adult", "visibility": "only_added"}


# ─── replay ──────────────────────────────────────────────────────────────────

@pytest.fixture()
def replayable(run_cmd, monkeypatch):
    monkeypatch.setattr(fr.rr, "provenance", lambda j, dial=None: {})
    monkeypatch.setattr(fr.rr, "drift", lambda record, now: [])
    monkeypatch.setattr(rr.Recorder, "provenance", lambda self, j, dial=None: self.doc.update(
        harness={"record": rr.RECORD_VERSION, "version": "test"}))
    return run_cmd


def test_a_replay_plans_from_the_facts_its_record_holds(replayable, tmp_path):
    rc, rec, _ = replayable("--device", "phone", "--answers", "provider=openai", part=lambda d, s: PHONE)
    assert rec["plan"]["answers"] == {"visibility": "only_added", "device.on_device": True, "provider": "openai"}
    ok, notes = fr.replay_check(rec)
    assert ok, notes
    plan, _ = fr.replan(rec)
    assert plan["answers"]["device.on_device"] is True, "the fact the host said then, not asked of any device now"
    # the planted defect: a record that had lost its facts would replay a desktop's plan, and the replay says so
    lost = {**rec, "request": {**rec["request"], "facts": {}}}
    ok, notes = fr.replay_check(lost)
    assert not ok and any("first difference" in n and "device.on_device" in n for n in notes)


def test_a_driven_replay_does_not_ask_the_device_again(replayable, tmp_path):
    rc, rec, _ = replayable("--device", "phone", part=lambda d, s: PHONE)
    assert rc == 0
    again: list = []
    ports.reset()
    ports.register("CIRISAgent", facts=lambda d, s: again.append(d) or {"device.on_device": False})
    rc = fr.main(["replay", str(tmp_path / "r.json"), "--test-url", "http://app", "--record",
                  str(tmp_path / "again.json"), "--text", "password=QaAdmin!2345"])
    doc = json.loads((tmp_path / "again.json").read_text(encoding="utf-8"))
    assert rc == 0 and again == [], "the device may say something else today; the replay is of what it said then"
    assert doc["facts"]["status"] == "recorded" and doc["facts"]["used"] == PHONE
    assert doc["plan"]["answers"]["device.on_device"] is True
    assert doc["answers"]["device.on_device"] == {"value": True, "from": "fact"}


def test_a_record_from_before_there_were_facts_replays_as_it_did(replayable, tmp_path):
    rc, rec, _ = replayable()
    old = {**rec, "request": {k: v for k, v in rec["request"].items() if k not in ("facts", "spec_answers")}}
    ok, notes = fr.replay_check(old)
    assert ok, notes


# ─── a dial's and a scene's devices ──────────────────────────────────────────

DEVICES = {"a": {"platform": "android", "destination": "new_id", "answers": {"visible": False, "age": "adult"}},
           "b": {"platform": "ios", "destination": "add_device", "of": "a", "answers": {"visible": False}},
           "n": {"platform": "api"}}


def names_of(d):
    return list(NAMES)


def test_each_device_this_process_drives_is_asked_and_a_remote_one_is_said_not_to_be_read():
    seen = []
    said = fx.for_devices(DEVICES, {"a": "screen a"}, names_of,
                          lambda d, s: seen.append((d, s)) or {**PHONE, "age": "minor"})
    assert seen == [("a", "screen a")]
    assert said["a"] == {"status": "read", "why": "", "said": {**PHONE, "age": "minor"}, "used": PHONE,
                         "overridden": {"age": {"fact": "minor", "value": "adult", "by": "spec"}}}
    assert said["b"]["status"] == "not read" and said["b"]["why"] == (
        "device b is driven by a worker on another runner, so its facts do not reach the plan, which this process "
        "makes; give them in the spec (devices.b.answers)")
    assert "n" not in said, "a bare node has no destination and no app to ask"
    planned = fx.under(DEVICES, said)
    assert planned["a"]["answers"] == {"device.on_device": True, "visible": False, "age": "adult"}, \
        "a fact goes under the device's own answers"
    assert planned["b"] is DEVICES["b"] and fx.problems(said) == []


def test_a_dial_s_word_and_the_card_s_name_for_it_are_one_answer():
    said = fx.for_devices(DEVICES, {"a": 1}, names_of, lambda d, s: {"visibility": "visible"})
    assert said["a"]["used"] == {} and said["a"]["overridden"]["visibility"]["by"] == "spec"
    assert "visibility" not in fx.under(DEVICES, said)["a"]["answers"]


def test_a_dial_device_s_part_that_breaks_or_names_an_input_there_is_not_is_that_device_s_error():
    said = fx.for_devices(DEVICES, {"a": 1, "b": 2}, names_of,
                          lambda d, s: boom(d, s) if d == "a" else {"locale": "am"})
    assert [said[d]["status"] for d in ("a", "b")] == ["error", "error"]
    assert fx.problems(said) == [
        "the host's `facts` part raised OSError for device a: the test server answered 503",
        "device b: the host's `facts` part names ['locale'], which the cards do not declare; the inputs there "
        "are: age, claim, device.on_device, provider, visibility"]
    assert fx.under(DEVICES, said) == DEVICES, "nothing of a broken part reaches the plan"


@pytest.fixture()
def dial_cmd(tmp_path, monkeypatch):
    """`ciris-harness dial run ...` with the cards, the planner, the apps and the coordinator faked.
    go(part) -> (rc, the record, the answers each device was planned with, whether anything was driven)."""
    from ciris_harness import card_coordinator as cc
    box: dict = {}

    def resolve(dial, j):
        box["planned"] = {d: dict(b.get("answers") or {}) for d, b in dial.devices.items()}
        return SimpleNamespace(dial="pair", order=[], steps=[], texts={}, as_dict=lambda: {}, lines=lambda: [])
    monkeypatch.setattr(cd, "load_dial", lambda p: cd.Dial("pair", {d: dict(b) for d, b in DEVICES.items()
                                                                    if d != "n"}, [], {}))
    monkeypatch.setattr(cd, "resolve", resolve)
    monkeypatch.setattr(cd, "_origin_ctx", lambda ov, dest, mode: ("CSD-083", {}))
    monkeypatch.setattr(fr.cp, "Journey", lambda: SimpleNamespace(ov=None))
    monkeypatch.setattr(fr.cp, "answer_names", lambda j, dest, origin=None: list(NAMES))
    monkeypatch.setattr(fr, "_screen", lambda url: SimpleNamespace(url=url))
    monkeypatch.setattr(rr.Recorder, "provenance", lambda self, j, dial=None: None)
    monkeypatch.setattr(cc.Coordinator, "run", lambda self, steps, after_step=None: (
        box.setdefault("driven", True), SimpleNamespace(steps=[], observations={}, ok=True, failure=None,
                                                        seconds=0, as_dict=lambda: {}))[1])
    (tmp_path / "devices.json").write_text(json.dumps({"a": {"test_url": "http://a"}, "b": {"remote": True}}),
                                           encoding="utf-8")
    (tmp_path / "pair.yaml").write_text("{}", encoding="utf-8")

    def go(part=None):
        box.clear()
        ports.reset()
        ports.register("h", **({"facts": part} if part else {}))
        rc = fr.main(["dial", "run", str(tmp_path / "pair.yaml"), "--devices", str(tmp_path / "devices.json"),
                      "--record", str(tmp_path / "d.json")])
        return rc, json.loads((tmp_path / "d.json").read_text(encoding="utf-8")), box.get("planned"), \
            bool(box.get("driven"))
    return go


def test_dial_run_asks_each_local_device_before_it_plans_and_records_what_each_said(dial_cmd):
    rc, rec, planned, driven = dial_cmd(lambda d, s: PHONE if s.url == "http://a" else {})
    assert rc == 0 and driven
    assert planned == {"a": {"device.on_device": True, "visible": False, "age": "adult"}, "b": {"visible": False}}
    assert rec["facts"]["a"]["used"] == PHONE and rec["facts"]["b"]["status"] == "not read"


def test_dial_run_without_the_part_plans_as_it_always_did(dial_cmd):
    rc, rec, planned, driven = dial_cmd()
    assert rc == 0 and driven and rec["facts"] == {}
    assert planned == {"a": {"visible": False, "age": "adult"}, "b": {"visible": False}}


def test_dial_run_with_a_part_that_breaks_drives_nothing_and_is_an_error(dial_cmd, capsys):
    rc, rec, planned, driven = dial_cmd(boom)
    assert rc == 1 and not driven and rec["ok"] is False and rec["verdict"] == "error"
    assert rec["failure"] == "facts: the host's `facts` part raised OSError for device a: the test server answered 503"
    assert "FAIL facts: the host's `facts` part raised OSError" in capsys.readouterr().out


def test_a_scene_asks_its_devices_before_it_plans_and_one_that_breaks_drives_nothing(tmp_path, monkeypatch):
    from test_scene import DATA, SPEC as SCENE, Exec, Shooter, planner
    seen: dict = {}
    (tmp_path / "runs").mkdir()
    (tmp_path / "ciris-harness.json").write_text(json.dumps({"harness": 2, "host": "X", "runs": "runs"}),
                                                 encoding="utf-8")
    (tmp_path / "runs" / "meet.yaml").write_text(yaml.safe_dump(SCENE), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    hc.use(None)
    real_plan, real_run = scene.plan, scene.run
    monkeypatch.setattr(scene, "plan", lambda spec, pl_=None: (
        seen.setdefault("planned", spec["devices"]["a"]["answers"]), real_plan(spec, planner()))[1])
    monkeypatch.setattr(fr, "_screen", lambda url: Shooter())
    monkeypatch.setattr(fr.cp, "Journey", lambda cfg=None: SimpleNamespace(ov=None))
    monkeypatch.setattr(fr.cp, "answer_names", lambda j, dest, origin=None: list(NAMES))
    monkeypatch.setattr(cd, "_origin_ctx", lambda ov, dest, mode: ("CSD-083", {}))
    monkeypatch.setattr(scene, "run", lambda sp, spec, ex, screens, *a, **kw: (
        seen.update(facts=kw["facts"]), {"verdict": "pass"})[1])
    try:
        ports.register("h", facts=lambda d, s: PHONE)
        rc = scene.main(["run", "meet", "--device", "a", "--test-url", "http://a", "--capture", "none"])
    finally:
        hc.use(None)
    assert rc == 0 and seen["planned"] == {"device.on_device": True, "visible": False}
    assert seen["facts"]["a"]["used"] == PHONE
    # and the scene itself: facts that are an error drive nothing
    broken = {"a": {"status": "error", "why": "the host's `facts` part raised OSError for device a: 503",
                    "said": {}, "used": {}, "overridden": {}}}
    ex = Exec(None)
    doc = real_run(real_plan(SCENE, planner()), SCENE, {"a": ex}, {"a": Shooter()}, tmp_path / "cap",
                   tmp_path / "rec" / "scene.json", tmp_path / "media", "stills", fetch=lambda u, n: DATA,
                   sleep=lambda s: None, facts=broken)
    assert doc["verdict"] == "error" and doc["facts"] == broken and not doc.get("steps")
    assert doc["failure"] == "facts: the host's `facts` part raised OSError for device a: 503"


# ─── the leg ─────────────────────────────────────────────────────────────────

class RunCommand:
    """The first run's subprocess, faked: writes the record the real one would."""

    def __init__(self, doc=None, rc=0):
        self.argvs, self.doc, self.rc = [], doc, rc

    def __call__(self, argv, cwd, limit, log, env=None):
        self.argvs.append(argv)
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text("ran\n", encoding="utf-8")
        if "--record" in argv and self.doc is not None:
            p = Path(argv[argv.index("--record") + 1])
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps({"command": "run", "ok": self.rc == 0, **self.doc}), encoding="utf-8")
        return self.rc, "" if self.rc == 0 else "it went red"


def leg(tmp_path, cmd, device="phone", doc=SPEC, platform="android", req=None):
    (tmp_path / "runs").mkdir(exist_ok=True)
    (tmp_path / "runs" / "with_ai.yaml").write_text(yaml.safe_dump(doc), encoding="utf-8")
    req = req or pl.Request(mode="run", target="new_id_with_agent", spec="runs/with_ai.yaml", device=device)
    run = pl.LegRun(FakeHost(), pl.Leg(platform, tmp_path / "w", tmp_path / "e"), req, tmp_path / "records",
                    capped.MeshClock(capped.clamp(20)), root=tmp_path, command=cmd, capture_dir=tmp_path / "capture")
    return run.run()


USED = {"status": "read", "why": "", "said": PHONE, "used": PHONE, "overridden": {}}
FROM = {"device.on_device": {"value": True, "from": "fact"}}


def test_the_leg_hands_the_first_run_the_spec_and_its_device_so_the_device_s_answers_reach_the_plan(tmp_path):
    cmd = RunCommand({"facts": USED, "answers": FROM})
    doc = leg(tmp_path, cmd)
    (argv,) = cmd.argvs
    assert argv[argv.index("--spec") + 1] == "runs/with_ai.yaml" and argv[argv.index("--device") + 1] == "phone"
    assert argv[argv.index("--capture") + 1] == "none" and "--answers" not in argv, \
        "the first run reads the device's answers from the spec, so it can say which were the spec's"
    assert doc["facts"] == USED and doc["answers"] == FROM and doc["verdict"] == "pass"
    assert [m["name"] for m in doc["mode"]] == ["first run new_id_with_agent"], "facts that were read add no row"


def test_a_leg_whose_device_has_no_answers_hands_over_nothing_and_still_records_the_facts(tmp_path):
    cmd = RunCommand({"facts": USED, "answers": FROM})
    doc = leg(tmp_path, cmd, device="desk", platform="linux")
    assert "--spec" not in cmd.argvs[0] and doc["facts"] == USED
    cmd = RunCommand({})
    doc = leg(tmp_path, cmd, device="")
    assert "--spec" not in cmd.argvs[0] and "facts" not in doc and "answers" not in doc


def test_a_facts_part_that_broke_is_the_leg_s_error_by_name(tmp_path):
    why = "the host's `facts` part raised OSError for device phone: the test server answered 503"
    cmd = RunCommand({"facts": {"status": "error", "why": why, "said": {}, "used": {}, "overridden": {}}}, rc=1)
    doc = leg(tmp_path, cmd)
    row = next(m for m in doc["mode"] if m["name"] == "facts")
    assert (row["verdict"], row["detail"]) == ("error", why)
    assert doc["verdict"] == "error" and f"facts: {why}" in doc["failure"] and "facts ERROR" in doc["board"]
    assert next(m for m in doc["mode"] if m["name"].startswith("first run"))["verdict"] == "fail"


def test_a_dial_s_or_scene_s_record_gives_the_leg_each_device_s_facts(tmp_path):
    run = pl.LegRun(FakeHost(), pl.Leg("android", tmp_path / "w", tmp_path / "e"), pl.Request(mode="run"),
                    tmp_path / "records", capped.MeshClock(capped.clamp(20)), root=tmp_path)
    p = tmp_path / "scene.json"
    p.write_text(json.dumps({"command": "scene", "facts": {
        "a": USED, "b": {"status": "error", "why": "device b: the host's `facts` part names ['locale']"}}}),
        encoding="utf-8")
    run._read_facts(p)
    assert run.facts_doc["facts"]["a"] == USED
    assert run.mode == [{"name": "facts", "verdict": "error", "seconds": 0,
                         "detail": "device b: the host's `facts` part names ['locale']"}]
    quiet = pl.LegRun(FakeHost(), pl.Leg("android", tmp_path / "w", tmp_path / "e"), pl.Request(mode="run"),
                      tmp_path / "records", capped.MeshClock(capped.clamp(20)), root=tmp_path)
    for doc in ({"command": "scene", "facts": {}}, {"command": "run"}):
        p.write_text(json.dumps(doc), encoding="utf-8")
        quiet._read_facts(p)
    quiet._read_facts(tmp_path / "missing.json")
    assert quiet.facts_doc is None and quiet.mode == []


def test_the_leg_command_finds_the_device_whose_answers_are_its_own(tmp_path, monkeypatch):
    (tmp_path / "legs.yaml").write_text("harness_legs: 1\nlegs:\n  android: {build: null, why: hook}\n"
                                        "  linux: {build: null, why: hook}\n", encoding="utf-8")
    (tmp_path / hc.MANIFEST_NAME).write_text(json.dumps({"harness": 2, "host": "T", "platform_legs": "legs.yaml",
                                                         "runs": "runs"}), encoding="utf-8")
    (tmp_path / "runs").mkdir()
    (tmp_path / "runs" / "with_ai.yaml").write_text(yaml.safe_dump(SPEC), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv(capped.DEADLINE_ENV, "20")
    hc.use(None)
    try:
        for platform, device, handed in (("android", "phone", True), ("linux", "desk", False)):
            cmd = RunCommand({})
            ports.reset()
            ports.register("T", platform=lambda p: FakeHost())
            monkeypatch.setattr(pl, "run_command", cmd)
            rc = pl.main(["run", "--leg", json.dumps({"platform": platform, "mode": "run", "target": "new_id"}),
                          "--spec", "with_ai", "--records", "records", "--evidence", "ev", "--work", "w"])
            doc = json.loads((tmp_path / "records" / f"platform-{platform}.json").read_text(encoding="utf-8"))
            assert rc == 0 and doc["request"]["device"] == device, doc["failure"]
            assert ("--spec" in cmd.argvs[0]) is handed, "a device that names a platform is that leg's, and only its"
    finally:
        hc.use(None)


# ─── resolve ─────────────────────────────────────────────────────────────────

READS = c.Reads(tags=lambda repo: [("v0.6.7", "bbbb0067")], is_release=lambda repo, t: t == "v0.6.7",
                latest=lambda repo: "v0.6.7", commit=lambda repo, ref: "e" * 40, pypi=lambda n, v: None,
                fetch=lambda u: b"")
PINS = {"server": ("v0.6.7", "bbbb0067"), "client": ("0.6.9", "c" * 40)}


@pytest.fixture()
def consumer(tmp_path):
    (tmp_path / "runs").mkdir()
    (tmp_path / "ciris-harness.json").write_text(json.dumps({"harness": 2, "host": "X", "runs": "runs",
                                                             "adapters": "x.adapters"}), encoding="utf-8")
    (tmp_path / "runs" / "with_ai.yaml").write_text(yaml.safe_dump(SPEC), encoding="utf-8")
    return tmp_path


def go(consumer, run_steps=lambda target, answers=None: 21, manifest=None, **inputs):
    if manifest is not None:
        (consumer / "ciris-harness.json").write_text(json.dumps(manifest), encoding="utf-8")
    base = {"spec": "with_ai", "target": "new_id_with_agent", "platforms": "android linux"}
    return r.resolve(r.inputs_from(json.dumps({**base, **inputs})), consumer, env={"GITHUB_SHA": "1" * 40},
                     reads=READS, pins=PINS, run_steps=run_steps)


def test_the_summary_says_the_plan_on_a_leg_may_differ_by_the_device_s_facts(consumer):
    out = go(consumer)
    assert out["facts_note"] == r.FACTS_NOTE
    assert ("- facts: this plan is made with the spec's answers and the cards' defaults; the plan on a leg may "
            "differ by the device's facts, when the host registers `facts`") in r.summary(out)
    assert "every estimate here is for the plan made here" in r.summary(out)


def test_a_run_with_no_legs_or_no_adapters_or_no_plan_is_not_told_so(consumer):
    assert go(consumer, platforms="none")["facts_note"] == ""
    assert go(consumer, mode="suite")["facts_note"] == "", "a suite run plans nothing from the cards"
    out = go(consumer, manifest={"harness": 2, "host": "X", "runs": "runs"})
    assert out["facts_note"] == "" and "- facts:" not in r.summary(out), "no adapters module, so no host part"


def test_a_paced_run_s_holds_are_counted_with_the_answers_the_spec_gives_each_leg_s_device(consumer):
    asked = []

    def steps(target, answers=None):
        asked.append(answers)
        return 30 if answers else 21
    doc = {**SPEC, "pace": {"step_s": 2}}
    (consumer / "runs" / "paced.yaml").write_text(yaml.safe_dump({**doc, "run": "paced"}), encoding="utf-8")
    out = go(consumer, run_steps=steps, spec="paced", capture="clips")
    assert asked == [None, {"device.on_device": True, "age": "adult", "visibility": "only_added"}], \
        "the desk leg plans by default, the phone leg with its own answers"
    assert out["pace"]["steps"] == 30 and out["pace"]["holds_s"] == 60.0, "the longer of the plans resolve can see"
    asked.clear()
    assert go(consumer, run_steps=steps, spec="paced", capture="clips", platforms="android")["pace"]["steps"] == 30
    assert asked == [{"device.on_device": True, "age": "adult", "visibility": "only_added"}], \
        "with only the phone's leg, no plan by default is counted"


def test_a_spec_whose_device_answer_is_a_value_its_word_does_not_take_is_refused_by_name(consumer):
    doc = {**SPEC, "run": "bad", "pace": {"step_s": 2},
           "devices": {"phone": {"platform": "android", "answers": {"age": "old"}}}}
    (consumer / "runs" / "bad.yaml").write_text(yaml.safe_dump(doc), encoding="utf-8")
    with pytest.raises(r.ResolveFailure, match="devices.phone.answers: device `phone`: `age` is one of .*, not 'old'"):
        go(consumer, spec="bad", capture="clips", platforms="android")
    assert r.leg_answers(SPEC, ["android", "linux", "ios"]) == {
        "android": {"device.on_device": True, "age": "adult", "visibility": "only_added"}}


def test_the_default_count_plans_with_the_answers_it_is_given(monkeypatch):
    seen = []

    def plan(j, target, answers=None, texts=None, context=None, **k):
        seen.append((context["mode"], answers))
        return SimpleNamespace(steps=[object()] * (30 if answers else 21))
    monkeypatch.setattr(fr.cp, "Journey", lambda cfg=None: SimpleNamespace(cfg=cfg))
    monkeypatch.setattr(fr.cp, "plan", plan)
    assert fr.planned_steps("CFG", "new_id") == 21 and fr.planned_steps("CFG", "new_id", answers=PHONE) == 30
    assert seen == [("node", None), ("agent", None), ("node", PHONE), ("agent", PHONE)]
    assert r.card_run_steps("CFG")("new_id", PHONE) == (30, 30)


# ─── what a reader is told ───────────────────────────────────────────────────

def test_the_reference_the_docs_and_the_changelog_name_the_part(capsys):
    from ciris_harness import __main__ as entry
    assert entry.main(["--help"]) == 0
    assert "the host's `facts` part says of the device" in " ".join(capsys.readouterr().out.split())
    with pytest.raises(SystemExit):
        fr.main(["run", "--help"])
    text = " ".join(capsys.readouterr().out.split())
    assert "the host's `facts` part" in text and "its device's `answers` answer the plan" in text
    ref = (ROOT / "docs" / "reference.md").read_text(encoding="utf-8")
    assert "| `facts` |" in ref and "`(device, screen) -> {input name: str | bool}`" in ref
    legs = (ROOT / "docs" / "platform-legs.md").read_text(encoding="utf-8")
    for word in ("## A device's own facts", "facts(device, screen)", "device.on_device", "`overridden`",
                 "asked", "observed", "have run against fakes only", "not read"):
        assert word in legs, word
    for source in fx.SOURCES:
        assert f"`{source}`" in legs, f"the source {source} is not in docs/platform-legs.md"
    assert "facts" in hc.ENGINE_MODULES
    # The changelog names the part in SOME section. Not "under Unreleased": a release renames that heading, and
    # this test failed the v0.9.0 release PR for exactly that (an IndexError on the split).
    assert "`facts`" in (ROOT / "CHANGELOG.md").read_text(encoding="utf-8"), "the changelog names the part"
