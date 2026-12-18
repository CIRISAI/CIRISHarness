"""The call-contract stages' judgement, with no node: a fake socket, a fake stream, a fake pair of people.

What is pinned, each on a planted defect: a ring that ended another way than the stage names is a failed step; a wait
that runs out is a failed step that says what was waited for and what came; a failed stage still leaves the call, so
the next stage runs; what cannot be made here is skipped by name and never passed; a record keeps no ticket."""

from __future__ import annotations

import time
from types import SimpleNamespace

import pytest

from ciris_harness.server import scenarios as sc
from ciris_harness.server.ext import call_contract_scenarios as cc

NAMES = ["call_ring_answered", "call_ring_declined", "call_ring_cancelled", "call_ring_timeout", "call_join_live",
         "call_live_minute", "call_link_drops"]


class Stream:
    """An event stream that has already said what a test gives it."""

    def __init__(self, *events):
        self.events = [{"event": n, "data": d, "_t": float(i)} for i, (n, d) in enumerate(events)]
        self.ended = False

    def seen(self, name=None, after=0):
        return [e for e in self.events[after:] if name is None or e["event"] == name]

    def mark(self):
        return len(self.events)

    def wait(self, name, pred=lambda _d: True, timeout=30.0, after=0):
        return next((e for e in self.seen(name, after) if pred(e["data"])), None)


def test_every_stage_is_a_scenario_and_the_seven_run_together():
    for name in NAMES:
        assert sc.SCENARIOS[name] == ("pair-codes-only", ["boot", "claim", "codes", "codes_chat", name])
        assert name in sc.PLANS and sc.STAGES[name].__doc__
    topology, stages = sc.SCENARIOS["call_contract"]
    assert topology == "pair-codes-only" and set(NAMES) < set(stages) and stages[-1] == "call_contract_not_run"
    assert "CIRISServer#1019" in sc.KNOWN_RED


def test_a_ring_that_ended_another_way_is_a_failed_step():
    said = Stream(("call_ringing", {"room": "r"}), ("call_ring_ended", {"room": "r", "why": "cancelled"}))
    assert cc._ring_end(said, "r", "cancelled", 1, 0, "t")["data"]["why"] == "cancelled"
    # the planted defect: the node ends an answered ring `cancelled` (the field's 2026-12-14 ring with no route)
    with pytest.raises(cc._Not) as e:
        cc._ring_end(said, "r", "answered", 1, 0, "t")
    assert e.value.step == "t:ring_end" and e.value.means == "the ring ended `cancelled`, not `answered`"
    assert e.value.seen["stream_said"] == [("call_ringing", None), ("call_ring_ended", "cancelled")]


def test_a_ring_end_that_never_comes_is_a_failed_step_not_the_one_from_before():
    said = Stream(("call_ring_ended", {"room": "r", "why": "answered"}), ("call_ringing", {"room": "r"}))
    with pytest.raises(cc._Not, match="waited 1 s for call_ring_ended on the callee's stream"):
        cc._ring_end(said, "r", "answered", 1, after=1, tag="t")
    with pytest.raises(cc._Not, match="waited 1 s for call_ring_ended"):
        cc._ring_end(said, "another-room", "answered", 1, after=0, tag="t")


def test_a_wait_on_the_call_socket_that_runs_out_says_what_was_waited_for_and_what_came():
    sock = SimpleNamespace(alive=True, events=[{"type": "connecting"}, {"type": "leg_up", "node": "urn:node-abcdef",
                                                                       "frames_ticket": "never-kept"}])
    got, at = cc._on_socket(sock, "leg_up", lambda e: e.get("type") == "leg_up", 1, "t:leg_up")
    assert (got["node"], at) == ("urn:node-abcdef", 1)
    t0 = time.monotonic()
    with pytest.raises(cc._Not) as e:
        cc._on_socket(sock, "leg_down for the stopped node", lambda e: e.get("type") == "leg_down", 0.4, "t:leg_down")
    assert 0.3 < time.monotonic() - t0 < 5
    assert e.value.means == "waited 0 s for leg_down for the stopped node on the call socket"
    assert e.value.seen["socket_said"] == [{"type": "leg_up", "node": "abcdef"}], "its words; the last six of a key"
    # an event from before the mark does not answer a wait for the next one
    with pytest.raises(cc._Not):
        cc._on_socket(sock, "leg_up again", lambda e: e.get("type") == "leg_up", 0.2, "t:leg_up_after", since=2)
    # and a socket that closed ends the wait at once, saying so
    sock.alive = False
    t0 = time.monotonic()
    with pytest.raises(cc._Not, match=r"\(the socket closed\)"):
        cc._on_socket(sock, "call_ended", lambda e: e.get("type") == "call_ended", 30, "t:call_ended")
    assert time.monotonic() - t0 < 5


def test_the_streams_last_word_on_a_room_decides_whether_it_is_live():
    said = Stream(("call_live", {"room": "r", "people": 1}), ("call_live", {"room": "other"}),
                  ("call_over", {"room": "other"}))
    assert cc._stream_says_live(said, "r") == {"room": "r", "people": 1}
    assert cc._stream_says_live(said, "other") is None
    assert cc._stream_says_live(Stream(), "r") is None, "a stream that said nothing did not say live"


def test_a_ring_that_comes_late_in_a_call_opened_without_one_is_a_failed_step():
    """The planted defect: the room did not ring when the stage first asked, and rang while it waited for the
    stream. Asked once, at the start, that is `rang: False`."""
    import inspect
    said = Stream(("call_live", {"room": "r"}))
    mark = 0
    cc._never_rang(said, "r", mark, "call_join_live")              # the first ask: quiet so far
    said.events.append({"event": "call_ringing", "data": {"room": "another"}, "_t": 3.0})
    cc._never_rang(said, "r", mark, "call_join_live")              # another room's ring is not this room's
    said.events.append({"event": "call_ringing", "data": {"room": "r"}, "_t": 9.5})
    with pytest.raises(cc._Not) as e:
        cc._never_rang(said, "r", mark, "call_join_live")
    assert e.value.step == "call_join_live:no_ring" and e.value.seen["rang_at_s"] == [9.5]
    # and the stage asks again after everything else it waits for
    body = inspect.getsource(cc._join_live)
    assert body.count("_never_rang(sb, room, mark, tag)") == 2
    assert body.rindex("_never_rang(") > body.index("call_over after both left")


def test_a_record_keeps_an_events_words_and_no_ticket():
    kept = cc.brief({"type": "leg_down", "cause": "link_closed", "up_for_ms": 9, "node": "urn:x:node-123456",
                     "member": "urn:x:key-abcdef", "frames_ticket": "t", "access_token": "s", "_t": 1.5})
    assert kept == {"type": "leg_down", "cause": "link_closed", "up_for_ms": 9, "node": "123456", "member": "abcdef",
                    "_t": 1.5}


# ── a stage, run: the step it records, and that it always leaves the call ────

class Person:
    """A node as a stage reads it: it answers the room list and takes a leave."""

    def __init__(self, name):
        self.name, self.token, self.left = name, "t", 0

    def api(self, method, path, body=None, **kw):
        if method == "DELETE":
            self.left += 1
            return 200, {}
        if path == "/v1/communities":
            return 200, {"communities": [{"community_id": "r", "my_key_id": f"key-{self.name}", "call": None}]}
        return 200, {}

    def grep(self, pattern, since_start=False):
        return []


def ctx_of(a, b):
    steps = sc.Steps("a test")
    ctx = sc.Ctx(SimpleNamespace(people=[a, b]), SimpleNamespace(arrive_wait=5), steps)
    ctx.values["room"] = "r"
    return ctx


def test_a_stage_that_did_not_see_what_it_names_is_a_failed_step_and_still_leaves_the_call(monkeypatch):
    monkeypatch.setattr(cc.time, "sleep", lambda _s: None)
    a, b = Person("alice"), Person("bob")
    ctx = ctx_of(a, b)

    def body(ctx, a, b, room):
        raise cc._Not("call_ring_answered:ring_end", "the ring ended `timeout`, not `answered`", stream_said=[1])

    cc._stage("call_ring_answered", body, "the ring ends answered")(ctx)
    assert [f["step"] for f in ctx.step.failures] == ["call_ring_answered:ring_end_NOT"]
    assert ctx.step.failures[0]["means"] == "the ring ended `timeout`, not `answered`"
    assert ctx.step.failures[0]["stream_said"] == [1] and ctx.step.verdict() == "FAIL"
    assert (a.left, b.left) == (1, 1), "both leave, so the next stage's call is a new one"
    # the same stage seeing what it names is one green step, with what it observed
    ctx = ctx_of(a, b)
    cc._stage("call_ring_answered", lambda *_: {"ring_ended": "answered"}, "the ring ends answered")(ctx)
    assert ctx.step.verdict() == "PASS" and ctx.step.log[-1]["ring_ended"] == "answered"
    assert (a.left, b.left) == (2, 2)


def test_what_cannot_be_made_here_is_skipped_by_name_and_never_passed():
    ctx = ctx_of(Person("alice"), Person("bob"))
    cc.stage_call_contract_not_run(ctx)
    assert [s["step"] for s in ctx.step.skipped] == [
        "call_contract:link_replaced", "call_contract:second_call", "call_contract:second_device"]
    assert all(s["verdict"] == "SKIPPED" and s["why"] for s in ctx.step.skipped)
    assert not set(cc.NOT_RUN) & {n.removeprefix("call_") for n in NAMES}


def test_a_call_no_longer_listed_is_known_red_and_fails_only_when_asked_to(monkeypatch):
    """`call_live_minute` on a node that stops listing a live call: green by default with the issue named, red with
    --include-known-red, and `fixed` on a node that keeps listing it."""
    def read(included, listed):
        monkeypatch.setattr(sc, "INCLUDE_KNOWN_RED", included)
        ctx = ctx_of(Person("alice"), Person("bob"))
        ctx.step.known_red("call_live_minute:still_listed", "CIRISServer#1019",
                           lambda: (listed, {"listed_live": listed}), [])
        return ctx.step

    by_default = read(False, False)
    assert by_default.verdict() == "PASS" and by_default.known_reds[0]["issue"] == "CIRISServer#1019"
    asked = read(True, False)
    assert asked.verdict() == "FAIL" and "CIRISServer#1019" in asked.failures[0]["means"]
    fixed = read(True, True)
    assert fixed.verdict() == "PASS" and fixed.log[-1]["verdict"] == "FIXED"
