"""`call_own_second_device`: the phone of the person who opened the call is watched from before the call exists.

The planted defect is a phone that rings when its own person opens a call and goes quiet when the other person
answers. Read only after the answer, as the stage used to, that phone is quiet at every read."""

from __future__ import annotations

import time
from types import SimpleNamespace

import pytest

from ciris_harness.server import scenarios as sc
from ciris_harness.server.ext import call_devices_scenarios as cd

ROOM = "group-r"


class Phone:
    """A phone as the stage reads it: its ringing list. `ringing` is what a test makes true and false."""

    name = "phone"

    def __init__(self, answers: bool = True, unanswered=()) -> None:
        self.ringing, self.answers, self.reads, self.unanswered = False, answers, 0, set(unanswered)

    def api(self, method, path, body=None, **kw):
        assert (method, path) == ("GET", "/v1/calls/ringing")
        self.reads += 1
        if not self.answers or self.reads in self.unanswered:
            return 0, {"detail": "refused"}
        return 200, {"ringing": [{"room": ROOM, "call_id": "c1"}] if self.ringing else []}

    def grep(self, pattern, since_start=False):
        return []


def a_call(monkeypatch, phone: Phone, rings_own_phone: bool):
    """The stage's two moves, faked: opening the call (which, with the defect, rings the opener's own phone for
    most of a second) and the other person's answer (which clears that ring)."""
    def ring(ctx, tag, opener, hear, room):
        phone.ringing = rings_own_phone
        time.sleep(0.8)
        return "c1"

    def answer(ctx, tag, n, room, cid, who):
        phone.ringing = False

    monkeypatch.setattr(cd, "_ring", ring)
    monkeypatch.setattr(cd, "_answer", answer)
    monkeypatch.setattr(cd, "WATCH_S", 0.6)
    return ring, answer


def ctx_of():
    return sc.Ctx(SimpleNamespace(people=[]), SimpleNamespace(arrive_wait=5), sc.Steps("a test"))


def read_after_the_answer(ctx, phone, ring, answer) -> bool:
    """The stage's order before this change, word for word: the call is opened and answered, and only then is the
    phone read. Whether it saw the phone ring."""
    cid = ring(ctx, "t", None, [], ROOM)
    end, rang = time.monotonic() + cd.WATCH_S, False
    answer(ctx, "t", None, ROOM, cid, [])
    while time.monotonic() < end and not rang:
        rang = bool(sc._ringing(phone, ROOM))
        time.sleep(0.5)
    return rang


def test_a_ring_the_answer_cleared_passed_the_old_order_and_fails_the_new_one(monkeypatch):
    phone = Phone()
    ring, answer = a_call(monkeypatch, phone, rings_own_phone=True)
    # the old order on the planted defect: quiet at every read, so the step passed
    assert read_after_the_answer(ctx_of(), phone, ring, answer) is False
    # the new one, on the same phone
    ctx = ctx_of()
    assert cd._own_call_leaves_phone_quiet(ctx, "own_second_device", SimpleNamespace(name="computer", grep=phone.grep),
                                           phone, SimpleNamespace(name="other"), ROOM) == "c1"
    assert [f["step"] for f in ctx.step.failures] == ["own_second_device:own_phone_quiet_NOT"]
    failed = ctx.step.failures[0]
    assert failed["means"] == "the phone rang for a call its own person opened"
    assert failed["rang"] is True and failed["rang_at_s"] < 0.8, "it rang before the answer, and that is when it was seen"
    assert ctx.step.verdict() == "FAIL"


def test_a_phone_that_stays_quiet_is_one_green_step_that_says_how_often_it_was_read(monkeypatch):
    phone = Phone()
    a_call(monkeypatch, phone, rings_own_phone=False)
    ctx = ctx_of()
    t0 = time.monotonic()
    cd._own_call_leaves_phone_quiet(ctx, "own_second_device", SimpleNamespace(name="computer"), phone,
                                    SimpleNamespace(name="other"), ROOM)
    assert time.monotonic() - t0 >= 0.8 + 0.6, "quiet is only known after the whole window"
    assert ctx.step.verdict() == "PASS"
    step = ctx.step.log[-1]
    assert step["step"] == "own_second_device:own_phone_quiet" and step["rang"] is False and step["rang_at_s"] is None
    assert step["looks"] >= 4 and step["unread"] == 0, "read before the answer and after it"


def test_a_phone_that_was_never_read_is_not_a_quiet_phone(monkeypatch):
    phone = Phone(answers=False)
    a_call(monkeypatch, phone, rings_own_phone=True)
    ctx = ctx_of()
    cd._own_call_leaves_phone_quiet(ctx, "own_second_device", SimpleNamespace(name="computer"), phone,
                                    SimpleNamespace(name="other"), ROOM)
    assert [f["step"] for f in ctx.step.failures] == ["own_second_device:own_phone_quiet_NOT"]
    assert "never read" in ctx.step.failures[0]["means"] and ctx.step.failures[0]["looks"] == 0
    assert ctx.step.failures[0]["unread"] >= 1


def test_one_read_the_phone_did_not_answer_is_a_gap_and_the_step_fails(monkeypatch):
    """The planted defect: the phone answers every read but one, and is quiet at each it answers. A ring can come
    and go in the read that was not answered, so `rang: false` over that window is not known."""
    phone = Phone(unanswered={3})
    a_call(monkeypatch, phone, rings_own_phone=False)
    ctx = ctx_of()
    cd._own_call_leaves_phone_quiet(ctx, "own_second_device", SimpleNamespace(name="computer"), phone,
                                    SimpleNamespace(name="other"), ROOM)
    assert [f["step"] for f in ctx.step.failures] == ["own_second_device:own_phone_quiet_NOT"]
    failed = ctx.step.failures[0]
    assert failed["unread"] == 1 and failed["looks"] >= 3 and failed["rang"] is False
    assert f"did not answer 1 of {failed['looks'] + 1} reads" in failed["means"] and ctx.step.verdict() == "FAIL"
    # the same phone answering every read is the green step of the test above: it is the one read that makes it red
    assert Phone().unanswered == set()


def test_the_watch_ends_when_the_stage_breaks_off(monkeypatch):
    phone = Phone()
    a_call(monkeypatch, phone, rings_own_phone=False)
    monkeypatch.setattr(cd, "_answer", lambda *a, **k: (_ for _ in ()).throw(sc.MeshError("no call")))
    with pytest.raises(sc.MeshError):
        cd._own_call_leaves_phone_quiet(ctx_of(), "t", SimpleNamespace(name="computer"), phone,
                                        SimpleNamespace(name="other"), ROOM)
    reads = phone.reads
    time.sleep(0.6)
    assert phone.reads == reads, "no thread goes on reading the phone after the stage has gone"


def test_the_stage_watches_the_phone_this_way():
    """The stage itself: the watch is its first move, before the call is opened."""
    import inspect
    body = inspect.getsource(cd.stage_call_own_second_device)
    assert "_own_call_leaves_phone_quiet(ctx, tag, computer, phone, other, room)" in body
    helper = inspect.getsource(cd._own_call_leaves_phone_quiet)
    assert helper.index("_RingWatch(phone, room)") < helper.index("_ring(ctx") < helper.index("_answer(ctx")
