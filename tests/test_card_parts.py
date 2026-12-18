"""A card explored in parts (`csd:parts`) is planned through its parts, and the plan is the whole card's (CIRISHarness#73).

`CardGraph` refused such a card ("a trace needs the whole card"), so a journey could not cross a card once it was
split. CIRISClient's People (CSD-005) is two halves that share no value, and walked whole it sits near the card
model's ceiling; split, it is a tenth of that. Now the card is still one model, the model's soundness check decides
whether its parts may be walked apart, and a journey's mark walks only the parts it needs and holds the others.

The card here is People in two parts (split_card.py), built under the engine's own CardGraph. Each rule of
`parts_for` is shown to be needed: without it the walk is not the whole card's.
"""

from __future__ import annotations

import dataclasses
import json
import os
import shutil
from pathlib import Path

import pytest
import yaml

from ciris_harness import card_plan as cp
from ciris_harness import cards_bundle as cb
from ciris_harness import csd_engine
from ciris_harness import harness_config as hc
from ciris_harness import journey as jr
import journey_fakes as jf
import split_card as sc


def labels(hops) -> list:
    return [h.edge.label for h in hops]


def through(act):
    return lambda s, e: e.inst == act


# ─── the card ────────────────────────────────────────────────────────────────

def test_a_card_explored_in_parts_is_planned_through_and_not_refused(monkeypatch):
    g = sc.graph(monkeypatch)
    assert sorted(g.split.parts) == ["contacts", "groups"] and g.split.crossings == set()
    assert g.split.owner[("i", "filter")] == ("groups",) and g.split.changes[("v", "pick_filter")] == {"filter"}
    g = sc.graph(monkeypatch, chat_needs_filter=True)
    assert g.split.crossings == {"filter"} and g.split.owner[("i", "filter")] == ("contacts", "groups")


def test_a_card_explored_whole_walks_every_transition(monkeypatch):
    g = sc.graph(monkeypatch, parts=None)
    assert g.split is None and g.parts_for(acts=["chat"]) is None
    assert g.takes(cp.Edge("press open_group", "press", (), inst="open_group"), {"contacts"})


def test_a_split_the_card_model_finds_unsound_is_refused_with_its_first_problem(monkeypatch):
    with pytest.raises(cp.PlanError, match=r"CSD-005: its `csd:parts` is not sound, so a walk of some of its parts "
                                           r"would not be the whole card's: Parts CSD-005: input `groups` is in no "
                                           r"part \(and 1 more\)"):
        sc.graph(monkeypatch, unsound=["Parts CSD-005: input `groups` is in no part",
                                       "Parts CSD-005: crossing `filter` is omitted from part `groups`"])


def test_a_card_model_without_the_parts_functions_refuses_a_split_card_by_name(monkeypatch):
    m = sc.Model()
    sc.install(monkeypatch, m, functions={})
    with pytest.raises(cp.PlanError, match=r"the card is explored in parts \(`csd:parts`\), and the card model has no "
                                           r"\['parse_parts', 'check_parts', 'part_elements'\]"):
        cp.CardGraph("CSD-005", {}, reg={"registry": True},
                     cfg=type("Cfg", (), {"card_files": staticmethod(lambda c: ["CSD-005-people.md"]),
                                          "registry": None})())


def test_the_parts_functions_are_optional_names_of_the_card_model(tmp_path):
    # A card model that predates them still loads (every first run and journey through whole cards plans as before);
    # only a card that needs them asks, and is refused by name (above).
    base = "\n".join(f"{n} = None" for n in csd_engine.EXPORTS + tuple(csd_engine.RENAMED.values()))
    (tmp_path / "parts_old_card_model.py").write_text(base + "\n", encoding="utf-8")
    (tmp_path / "parts_new_card_model.py").write_text(
        base + "\ndef parse_parts(m):\n    return {}, set(), []\n", encoding="utf-8")
    (tmp_path / "cards").mkdir()
    (tmp_path / "reg.json").write_text("{}", encoding="utf-8")

    def cfg(model):
        p = tmp_path / f"{model}.json"
        p.write_text(json.dumps({"harness": 2, "host": "h", "cards": "cards", "registry": "reg.json",
                                 "card_model": f"{model}.py"}), encoding="utf-8")
        return hc.HarnessConfig.resolve(manifest=p, env={})
    old, new = cfg("parts_old_card_model"), cfg("parts_new_card_model")
    assert csd_engine.optional("parse_parts", old) is None
    assert csd_engine.optional("parse_parts", new)(None) == ({}, set(), [])
    with pytest.raises(AttributeError, match=r"`Model` is not one"):
        csd_engine.optional("Model", new)
    was = hc.use(old)
    try:
        with pytest.raises(AttributeError, match=r"the card model predates `check_parts`"):
            csd_engine.check_parts  # noqa: B018 — the facade's attribute, asked of a model without it
    finally:
        hc.use(was)


def test_an_answer_belongs_to_its_read_and_an_act_to_its_instance(monkeypatch):
    g = sc.graph(monkeypatch)
    answer = cp.Edge("groups answered (any=true)", "answer", (), member="groups", outcome="ok")
    assert g.takes(answer, {"groups"}) and not g.takes(answer, {"contacts"})
    assert g.takes(cp.Edge("press chat", "press", (), inst="chat"), {"contacts"})
    assert not g.takes(cp.Edge("pick pick_filter.mine", "pick", (), inst="pick_filter", value="mine"), {"contacts"})


# ─── which parts a walk takes ────────────────────────────────────────────────

def test_the_parts_of_a_walk_are_those_its_acts_guards_and_answers_name(monkeypatch):
    g = sc.graph(monkeypatch, extra={})                     # no act of the app's own: only what is named
    assert g.parts_for(acts=["chat"]) == {"contacts"}
    assert g.parts_for(acts=["open_group"]) == {"groups"}
    assert g.parts_for(guards=["has_groups"]) == {"groups"}                   # a def, opened
    assert g.parts_for(guards=["contacts.rows = true"]) == {"contacts"}       # a carried value is its read's
    assert g.parts_for(guards=["window = compact"]) == {"groups"}
    assert g.parts_for(guards=["filter = mine"]) == {"groups"}
    assert g.parts_for(wants=cp.Wants(seqs={"groups": ["failed"]})) == {"groups"}
    assert g.parts_for(wants=cp.Wants(carries={"contacts.rows": "false"})) == {"contacts"}
    assert g.parts_for(wants=cp.Wants(locals={"filter": "mine"})) == {"groups"}
    g = sc.graph(monkeypatch, extra={}, chat_needs_filter=True)
    assert g.parts_for(guards=["filter = mine"]) == {"contacts", "groups"}    # a crossing: every part that lists it


def test_a_name_no_part_lists_or_a_guard_that_does_not_read_walks_every_part(monkeypatch):
    g = sc.graph(monkeypatch, extra={})
    assert g.parts_for(guards=["sheet = none"]) == {"contacts", "groups"}    # `sheet` is listed by no part here
    assert g.parts_for(guards=["((groups = ok"]) == {"contacts", "groups"}
    assert g.parts_for(acts=["no_such_act"]) == {"contacts", "groups"}


def test_a_walk_through_chat_takes_the_contacts_part_and_the_whole_card_s_path(monkeypatch):
    g = sc.graph(monkeypatch)
    parts = g.parts_for(acts=["chat"])
    assert parts == {"contacts"}
    start = g.start({})
    whole = cp.search(g, [start], cp.Wants(), goal_edge=through("chat"))
    split = cp.search(g, [start], cp.Wants(), goal_edge=through("chat"), parts=parts)
    assert labels(split) == labels(whole) == ["press load", "contacts answered (rows=true)", "press chat"]
    assert [(h.before, h.after) for h in split] == [(h.before, h.after) for h in whole]


def test_the_app_s_own_act_in_another_part_walks_that_part_too(monkeypatch):
    # While an act the app performs by itself is possible the person does nothing, so the whole card takes the
    # groups' own `load_groups` before `chat`: its part is walked, or the path would not be the whole card's.
    g = sc.graph(monkeypatch, extra={"auto": ["load", "load_groups"]})
    start = g.start({})
    whole = cp.search(g, [start], cp.Wants(), goal_edge=through("chat"))
    assert "press load_groups" in labels(whole)
    assert g.parts_for(acts=["chat"]) == {"contacts", "groups"}
    assert labels(cp.search(g, [start], cp.Wants(), goal_edge=through("chat"),
                            parts=g.parts_for(acts=["chat"]))) == labels(whole)
    # the red path: the contacts part alone gives another path, one the whole card does not take
    assert labels(cp.search(g, [start], cp.Wants(), goal_edge=through("chat"), parts={"contacts"})) != labels(whole)


def test_a_part_that_changes_a_crossing_the_walk_reads_is_walked_too(monkeypatch):
    # `chat` needs the crossing `filter` on `mine`, and only `pick_filter`, in the groups part, sets it.
    g = sc.graph(monkeypatch, chat_needs_filter=True)
    start = g.start({})
    whole = cp.search(g, [start], cp.Wants(), goal_edge=through("chat"))
    assert labels(whole) == ["press load", "contacts answered (rows=true)", "pick pick_filter.mine", "press chat"]
    assert g.parts_for(acts=["chat"]) == {"contacts", "groups"}
    assert labels(cp.search(g, [start], cp.Wants(), goal_edge=through("chat"),
                            parts=g.parts_for(acts=["chat"]))) == labels(whole)
    # the red path: a split that did not say who changes the crossing walks the contacts part alone, and finds no way
    g.split = dataclasses.replace(g.split, changes={**g.split.changes, ("v", "pick_filter"): frozenset()})
    assert g.parts_for(acts=["chat"]) == {"contacts"}
    assert cp.search(g, [start], cp.Wants(), goal_edge=through("chat"), parts={"contacts"}) is None


def test_a_sheet_an_earlier_mark_left_open_walks_its_part_too(monkeypatch):
    # While a sheet is open the card does nothing but close it (and answer what it asked), so a walk that starts with
    # one open, as an earlier mark left it (`through: leave_group`), walks the sheet's part, which closes it.
    g = sc.graph(monkeypatch, sheet=True)
    start = g.start({})
    at = cp.search(g, [start], cp.Wants(), goal_edge=through("leave_group"))[-1].after
    assert at[g.ex.sheet_i] == "leave_sheet"
    whole = cp.search(g, [at], cp.Wants(), goal_edge=through("chat"))
    assert labels(whole) == ["contacts answered (rows=true)", "confirm leave_sheet", "press chat"]
    assert g.parts_for(acts=["chat"], at=at) == {"contacts", "groups"}
    assert labels(cp.search(g, [at], cp.Wants(), goal_edge=through("chat"),
                            parts=g.parts_for(acts=["chat"], at=at))) == labels(whole)
    # the red path: with no sheet open the walk takes the contacts part alone; from an open one that has no way
    assert g.parts_for(acts=["chat"]) == g.parts_for(acts=["chat"], at=start) == {"contacts"}
    assert cp.search(g, [at], cp.Wants(), goal_edge=through("chat"), parts={"contacts"}) is None


# ─── a journey through the card ──────────────────────────────────────────────

OVERLAY = {
    "needs": "owned",
    "cards": {"CSD-005": {"auto": ["load"], "poll": ["list_poll"]}},
    "node": {"CSD-005": {"contacts": {"rows": True}, "groups": {"any": True}}},
    "destinations": {
        "open_chat": {"path": [{"card": "CSD-005", "to": [{"through": "chat"}]}], "ends": "has_rows"},
        "groups_then_chat": {"path": [{"card": "CSD-005", "to": [{"until": "has_groups"}, {"through": "chat"}]}],
                             "ends": "has_rows and has_groups"},
    },
}


def journeys(tmp_path, monkeypatch, parts=sc.DECLARED, overlay=None, **model_kw):
    p = tmp_path / "people.yaml"
    p.write_text(yaml.safe_dump(overlay or OVERLAY, sort_keys=False), encoding="utf-8")
    g = sc.graph(monkeypatch, parts=parts, **model_kw)
    ov = cp.load_overlay(p)
    return jf.FakeJourney(ov, {"CSD-005": g})


def plan(j, name):
    return jr.plan(j, jr.load(j, name), {"screen": "Contacts"}, False, "wide", "node")


def test_a_journey_through_a_split_card_plans_what_the_whole_card_plans_and_says_which_parts(tmp_path, monkeypatch):
    whole = {n: plan(journeys(tmp_path, monkeypatch, parts=None), n) for n in OVERLAY["destinations"]}
    split = {n: plan(journeys(tmp_path, monkeypatch), n) for n in OVERLAY["destinations"]}
    for n in OVERLAY["destinations"]:
        a, b = whole[n].as_dict(), split[n].as_dict()
        assert "parts" not in a                         # a journey through whole cards plans as it did
        assert {k: v for k, v in b.items() if k != "parts"} == a, n
        assert split[n].counts() == whole[n].counts()
    assert [s.label for s in split["open_chat"].steps] == ["press load", "contacts answered (rows=true)", "press chat"]
    assert split["open_chat"].parts == [{"card": "CSD-005", "mark": 0, "walked": ["contacts"], "held": ["groups"],
                                         "at_entry": ["groups"], "leg": 0}]
    marks = split["groups_then_chat"].parts
    assert [(m["walked"], m["held"], m["at_entry"]) for m in marks] == [
        (["contacts", "groups"], [], []), (["contacts"], ["groups"], [])]
    # the held groups are drawn as the first mark left them, on every step of the second
    second = [s for s in split["groups_then_chat"].steps if s.n > 3]
    assert second and all(s.states.get("groups_block", {}).get("state") == "populated" for s in second)


def test_a_mark_that_starts_with_a_sheet_open_walks_the_sheet_s_part(tmp_path, monkeypatch):
    overlay = {**OVERLAY, "destinations": {"leave_then_chat": {
        "path": [{"card": "CSD-005", "to": [{"through": "leave_group"}, {"through": "chat"}]}], "ends": "has_rows"}}}
    whole = plan(journeys(tmp_path, monkeypatch, parts=None, overlay=overlay, sheet=True), "leave_then_chat")
    split = plan(journeys(tmp_path, monkeypatch, overlay=overlay, sheet=True), "leave_then_chat")
    assert {k: v for k, v in split.as_dict().items() if k != "parts"} == whole.as_dict()
    assert [s.label for s in split.steps][-3:] == ["contacts answered (rows=true)", "confirm leave_sheet", "press chat"]
    assert [m["walked"] for m in split.parts] == [["contacts", "groups"], ["contacts", "groups"]]


def test_the_printed_plan_names_the_parts_walked_and_held(tmp_path, monkeypatch):
    j = journeys(tmp_path, monkeypatch)
    out: list = []
    jr.print_plan(plan(j, "open_chat"), out=out.append)
    assert ("CSD-005 is explored in parts: path[0] to[0] walks contacts; holds groups as at entry (no step there; "
            "drawn as it stood)") in out
    out.clear()
    jr.print_plan(plan(j, "groups_then_chat"), out=out.append)
    assert [x for x in out if "explored in parts" in x] == [
        "CSD-005 is explored in parts: path[0] to[0] walks contacts, groups",
        "CSD-005 is explored in parts: path[0] to[1] walks contacts; holds groups as an earlier mark left it (no step "
        "there; drawn as it stood)"]
    assert json.loads(json.dumps(plan(j, "open_chat").as_dict()))["parts"][0]["walked"] == ["contacts"]


# ─── a real card: CIRISClient's Chats list (CSD-110), split in two ───────────

#: CIRISClient 0.6.15's card bundle (CIRISClient#431): the card model, CSD-110 and the journey that walks it.
REAL = {"repo": "CIRISAI/CIRISClient", "version": "0.6.15",
        "sha256": "2bdc6d4ddc53bb370acce701e4996ed2d881bf32f1ca0baee6ce6ade81e6ac68"}
#: CSD-110's parts as that card model derives them (`check_csd5.py --parts CSD-110`): the chats, and the assistant's
#: row, sharing the context key `mode`.
CSD110_PARTS = """
```yaml csd:parts
crossings: [mode]
parts:
  contacts:
    inputs: [contacts, devices, filter, founding, inbox, mode, notes, picking, rooms, sheet, start, start_result]
    instances: [device, device_scope, devices, filter, filter_empty, found_cancel, found_open, founding, inbox, invite,
      invite_scope, list_empty, new_chat, new_chat_close, not_a_contact, note, note_scope, notes, open_device, open_invite,
      open_note, open_pair, open_room, people, people_retry, person, person_unknown, pick_new, pick_open, refresh, room,
      room_scope, room_time, rooms, start, start_refused, start_unknown, waiting, waiting_count]
  agent:
    inputs: [agent, mode]
    instances: [agent, agent_ai, agent_row, agent_scope, load_agent, open_agent, screen]
```
"""
#: A journey whose first mark needs only the assistant's part and whose second only the chats'.
AGENT_THEN_CHAT = {
    "needs": "owned",
    "cards": {"CSD-110": {"poll": ["refresh", "load_agent"]}},
    "node": {"CSD-110": {"rooms": {"kind": "listed", "any": True, "pair": True, "contact": True},
                         "notes": {"any": False}, "inbox": {"waiting": False}, "devices": {"waiting": False},
                         "contacts": {"rows": True}}},
    "destinations": {"agent_then_chat": {
        "path": [{"card": "CSD-110", "to": [{"until": "agent = ok"}, {"through": "open_pair"}]}],
        "ends": "agent = ok"}},
}


def _online() -> bool:
    import socket
    try:
        socket.create_connection(("github.com", 443), timeout=5).close()
        return True
    except OSError:
        return False


@pytest.mark.network
@pytest.mark.filterwarnings("ignore::DeprecationWarning")      # the producer's own code, not this engine's
def test_a_real_card_split_in_two_plans_what_it_plans_whole(tmp_path):
    if not os.environ.get("CI") and not _online():
        pytest.skip("no network (this test is never skipped in CI)")
    root = tmp_path / "consumer"
    root.mkdir()
    (root / hc.MANIFEST_NAME).write_text(json.dumps({"harness": 2, "host": "h", "cards_bundle": {
        "repo": REAL["repo"], "version": REAL["version"]}}), encoding="utf-8")
    got = hc.HarnessConfig.resolve(manifest=root / hc.MANIFEST_NAME, env={cb.CACHE_ENV: str(tmp_path / "cache")})
    assert got.cards_bundle["sha256"] == REAL["sha256"]
    # The cache is verified on every resolve, so the card is split in a copy, never in the cache.
    work = tmp_path / "client"
    shutil.copytree(Path(got.cards_bundle["root"]), work)
    overlays = work / "overlays"
    overlays.mkdir()
    shutil.copy(work / "testing/gate/case_overlays/destinations/chat_with_person.yaml", overlays)
    (overlays / "agent_then_chat.yaml").write_text(yaml.safe_dump(AGENT_THEN_CHAT, sort_keys=False), encoding="utf-8")
    (work / hc.MANIFEST_NAME).write_text(json.dumps({
        "harness": 2, "host": "h", "cards": "FSD/CSD", "registry": "packaging/csd5/ui_primitives.json",
        "card_model": "packaging/check_csd5.py", "destinations": "overlays"}), encoding="utf-8")
    cfg = hc.HarnessConfig.resolve(manifest=work / hc.MANIFEST_NAME, env={})
    card = next((work / "FSD/CSD").glob("CSD-110-*.md"))
    text = card.read_text(encoding="utf-8")
    acts_end = text.index("```\n", text.index("```yaml csd:acts")) + 4
    runs = [("chat_with_person_destinations", "node"), ("chat_with_person_destinations", "agent"),
            ("agent_then_chat", "agent")]

    def plans() -> dict:
        j = cp.Journey(cfg=cfg)
        return {(n, mode): jr.plan(j, jr.load(j, n), {"screen": "CommunityChats"}, mode == "agent", "wide", mode)
                for n, mode in runs}
    was = hc.use(cfg)
    try:
        whole = plans()
        card.write_text(text[:acts_end] + CSD110_PARTS + text[acts_end:], encoding="utf-8")
        split = plans()
        # the red path: a part that leaves out one of the card's instances is not sound, and is refused by name
        card.write_text(text[:acts_end] + CSD110_PARTS.replace(" open_agent, screen]", " open_agent]")
                        + text[acts_end:], encoding="utf-8")
        with pytest.raises(cp.PlanError, match=r"CSD-110: its `csd:parts` is not sound.*instance `screen` is in no "
                                               r"part"):
            plans()
    finally:
        hc.use(was)
    for k in runs:
        a, b = whole[k].as_dict(), split[k].as_dict()
        assert "parts" not in a and {x: y for x, y in b.items() if x != "parts"} == a, k
    assert whole[runs[0]].counts() == {"steps": 8, "person": 3, "navigation": 0, "app": 2, "node": 3}
    assert [(p["walked"], p["held"], p["at_entry"]) for p in split[runs[0]].parts] == [(["contacts"], ["agent"],
                                                                                        ["agent"])]
    assert [(p["walked"], p["held"], p["at_entry"]) for p in split[runs[2]].parts] == [
        (["agent"], ["contacts"], ["contacts"]), (["contacts"], ["agent"], [])]
    assert [s.label for s in split[runs[2]].steps][:2] == ["press load_agent", "agent answered ()"]
