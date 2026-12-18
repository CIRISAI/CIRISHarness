"""One person, two devices, one call.

A person's phone and computer are two nodes with one voice in the room. Each
rings, and each can be in the call by itself.

- `call_second_device`: the other person rings. Both devices of the person hear
  it; the computer answers, the phone stops ringing. Then the phone joins the
  running call too: all three nodes are in one call, every node hears both
  others, and the other person sees one member, not two. The computer leaves:
  the person is still in the call by the phone.
- `call_own_second_device`: the person with two devices opens the call on the
  computer, the other person answers, and the phone joins the call its own
  person opened. Before that the phone must not ring: it is watched from
  before the call opens, so a ring the answer clears is still seen.
- `call_decline_one_device`: the other person rings; the phone declines, the
  computer stops ringing, and the caller hears one decline.
"""
from __future__ import annotations

import json
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

from ciris_harness.server.ext import call_split_scenarios as cs
from ciris_harness.server.mesh import MeshError, Node, wait_for
from ciris_harness.server.scenarios import Ctx, _ringing

LOG = r"call|ring|mls"
# A ring that is answered or declined on one device ends on the other within:
QUIET_WITHIN_S = 10.0
# How long after the answer the phone is still watched for a ring of its own person's call.
WATCH_S = 12.0
# How often the watch reads the phone's ringing list.
WATCH_EVERY_S = 0.2


def _nodes(ctx: Ctx) -> Tuple[Node, Node, Node, str]:
    """(computer, phone, the other person's node, the room they share)."""
    phone, computer, room = ctx.values.get("device_new"), ctx.values.get("device_owner"), ctx.values.get("room")
    if not (phone and computer and room):
        raise MeshError("the two-device call stages follow add_device and a chat both devices read")
    other = next(p for p in ctx.mesh.people if p.token and p is not computer and p is not phone)
    return computer, phone, other, room


def _ring(ctx: Ctx, tag: str, opener: Node, hear: List[Node], room: str) -> str:
    st, j = cs._join(ctx, opener, room)
    cid = j.get("call_id")
    ctx.step(f"{tag}:open", proves=f"{opener.name} opens a call that rings the room", status=st, call_id=cs._short(cid))
    if st != 200 or not cid:
        ctx.step.fail(f"{tag}:open_NOT", "the call did not open", [opener], LOG, body=str(j)[:300])
        raise MeshError("no call")
    t0 = time.monotonic()
    heard: Dict[str, float] = {}

    def all_ring() -> Optional[bool]:
        for n in hear:
            if n.name not in heard and _ringing(n, room):
                heard[n.name] = round(time.monotonic() - t0, 1)
        return len(heard) == len(hear) or None

    try:
        wait_for("every device to ring", all_ring, min(ctx.args.arrive_wait, 60), every=0.5)
        ctx.step(f"{tag}:rings", proves="the ring reaches every device of the person it is for", heard_s=heard)
    except MeshError:
        ctx.step.fail(f"{tag}:rings_NOT", "a device of the person rung never rang", [opener, *hear], LOG, heard_s=heard)
    return str(cid)


def _quiet(ctx: Ctx, tag: str, n: Node, room: str, why: str) -> None:
    t0 = time.monotonic()
    try:
        wait_for(f"{n.name} to stop ringing", lambda: not _ringing(n, room) or None, QUIET_WITHIN_S, every=0.5)
        ctx.step(f"{tag}:stops_ringing:{n.name}", proves=why, secs=round(time.monotonic() - t0, 1))
    except MeshError:
        ctx.step.fail(f"{tag}:stops_ringing_NOT:{n.name}", f"not so: {why}", [n], LOG)


def _answer(ctx: Ctx, tag: str, n: Node, room: str, cid: str, who: List[Node]) -> None:
    st, j = cs._join(ctx, n, room, alert=None)
    same = st == 200 and j.get("call_id") == cid
    ctx.step(f"{tag}:joins:{n.name}", proves="the device lands in the running call", status=st, same_call=same)
    if not same:
        ctx.step.fail(f"{tag}:joins_NOT:{n.name}", "the device did not land in the running call", [n, *who], LOG,
                      got=cs._short(j.get("call_id")), want=cs._short(cid), body=str(j)[:300])


class _RingWatch:
    """Whether a node rang for a room at ANY moment while this was open, read from its ringing list every
    WATCH_EVERY_S on a thread of its own, so a ring that came and was cleared while the stage was busy elsewhere is
    still seen. A ring shorter than the gap between two reads can be missed: this narrows the hole, it does not
    close it. `looks` counts the reads the node answered and `unread` the ones it did not: a ring can come and go
    in a read that was not answered, so a watch with any of those, or with no read at all, did not see the whole
    window, which is the caller's to say."""

    def __init__(self, n: Node, room: str, every: float = WATCH_EVERY_S) -> None:
        self.n, self.room, self.every = n, room, every
        self.t0 = time.monotonic()
        self.looks = self.unread = 0
        self.rang_at: Optional[float] = None
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name=f"ring-watch-{n.name}", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while not self._stop.is_set():
            st, body = self.n.api("GET", "/v1/calls/ringing", timeout=10)
            if st == 200:
                self.looks += 1
                if self.rang_at is None and self.room in json.dumps(body):
                    self.rang_at = round(time.monotonic() - self.t0, 1)
            else:
                self.unread += 1
            self._stop.wait(self.every)

    def hold(self, seconds: float) -> None:
        """Keep watching for `seconds` more, or until it rang."""
        end = time.monotonic() + seconds
        while time.monotonic() < end and self.rang_at is None:
            time.sleep(0.1)

    def stop(self) -> Dict[str, Any]:
        self._stop.set()
        self._thread.join(timeout=15)
        return {"rang": self.rang_at is not None, "rang_at_s": self.rang_at, "looks": self.looks,
                "unread": self.unread}


def _own_call_leaves_phone_quiet(ctx: Ctx, tag: str, computer: Node, phone: Node, other: Node, room: str) -> str:
    """The computer opens a call, the other person answers, and the person's phone must not ring at any point from
    before the call exists until WATCH_S after the answer. The call's id.

    The phone is watched from BEFORE the call is opened. It used to be read only after the answer: a phone that
    rang when the call opened and went quiet when the answer cleared the ring was then quiet at every read, and the
    step passed."""
    watch = _RingWatch(phone, room)
    try:
        cid = _ring(ctx, tag, computer, [other], room)
        _answer(ctx, tag, other, room, cid, [computer])
        watch.hold(WATCH_S)
    finally:
        seen = watch.stop()
    ctx.step(f"{tag}:own_phone_quiet", proves="a person's own call does not ring their other device, from before "
             "the call opens until after it is answered", **seen)
    if seen["rang"]:
        ctx.step.fail(f"{tag}:own_phone_quiet_NOT", "the phone rang for a call its own person opened",
                      [phone, computer], LOG, **seen)
    elif not seen["looks"]:
        ctx.step.fail(f"{tag}:own_phone_quiet_NOT", "the phone's ringing list was never read, so nothing says it "
                      "stayed quiet", [phone], LOG, **seen)
    elif seen["unread"]:
        # Quiet at every read that was answered is not quiet throughout: a ring can come and go in the gap.
        ctx.step.fail(f"{tag}:own_phone_quiet_NOT", f"the phone did not answer {seen['unread']} of "
                      f"{seen['looks'] + seen['unread']} reads of its ringing list, so it was not watched for the "
                      "whole window and nothing says it stayed quiet", [phone], LOG, **seen)
    return cid


def _people_seen(n: Node, room: str) -> List[Dict[str, Any]]:
    """Who `n` says is in its call beside itself: one entry per person."""
    return list(((cs._joined(n, room).get("in_call") or {}).get("people")) or [])


def _one_person(ctx: Ctx, tag: str, seen_by: Node, room: str, nodes: int) -> None:
    """The person with two devices is one entry with `nodes` nodes, connected."""
    def right() -> Optional[List[Dict[str, Any]]]:
        p = _people_seen(seen_by, room)
        return p if len(p) == 1 and len(p[0].get("nodes") or []) == nodes and p[0].get("connected") else None

    try:
        wait_for("one person, by each device in the call", right, 20, every=0.5)
        ctx.step(f"{tag}:one_person", proves=f"{seen_by.name} sees one person in the call, on {nodes} device(s)")
    except MeshError:
        got = [{"nodes": len(p.get("nodes") or []), "connected": p.get("connected")} for p in _people_seen(seen_by, room)]
        ctx.step.fail(f"{tag}:one_person_NOT", "the person's devices in the call are counted wrong", [seen_by], LOG,
                      want_nodes=nodes, people=got)


def stage_call_second_device(ctx: Ctx) -> None:
    computer, phone, other, room = _nodes(ctx)
    cs.VIDEO["on"] = False
    tag = "second_device"
    cid = _ring(ctx, tag, other, [computer, phone], room)
    _answer(ctx, tag, computer, room, cid, [other])
    _quiet(ctx, tag, phone, room, "a ring answered on one device ends on the person's other one")
    if not cs._same_call(ctx, f"{tag}:two", [other, computer], room, 30):
        raise MeshError("the call of two never formed")
    cs._talk(ctx, f"{tag}:two", [other, computer], room)
    _one_person(ctx, f"{tag}:two", other, room, 1)
    _answer(ctx, tag, phone, room, cid, [other, computer])
    if cs._same_call(ctx, f"{tag}:both", [other, computer, phone], room, 30):
        cs._talk(ctx, f"{tag}:both", [other, computer, phone], room, hold=15)
        _one_person(ctx, f"{tag}:both", other, room, 2)
    cs._hang_up(ctx, computer, room)
    _one_person(ctx, f"{tag}:one_left", other, room, 1)
    cs._talk(ctx, f"{tag}:one_left", [other, phone], room, hold=5)
    cs._all_leave(ctx, [other, phone], room)


def stage_call_own_second_device(ctx: Ctx) -> None:
    computer, phone, other, room = _nodes(ctx)
    cs.VIDEO["on"] = False
    tag = "own_second_device"
    cid = _own_call_leaves_phone_quiet(ctx, tag, computer, phone, other, room)
    cs._talk(ctx, f"{tag}:two", [computer, other], room)
    _answer(ctx, tag, phone, room, cid, [computer, other])
    if cs._same_call(ctx, f"{tag}:both", [computer, other, phone], room, 30):
        cs._talk(ctx, f"{tag}:both", [computer, other, phone], room, hold=15)
        _one_person(ctx, f"{tag}:both", other, room, 2)
    cs._all_leave(ctx, [computer, other, phone], room)


def stage_call_decline_one_device(ctx: Ctx) -> None:
    computer, phone, other, room = _nodes(ctx)
    cs.VIDEO["on"] = False
    tag = "decline_one_device"
    _ring(ctx, tag, other, [computer, phone], room)
    st, said = phone.api("POST", f"/v1/chat/{room}/call/decline", {"reason": "declined"})
    told = isinstance(said, dict) and said.get("declined") is True and said.get("caller_told") is True
    ctx.step(f"{tag}:declines", proves="the phone declines and the caller is told", status=st, caller_told=told)
    if st != 200 or not told:
        ctx.step.fail(f"{tag}:declines_NOT", "the decline did not reach the caller", [phone, other], LOG,
                      body=str(said)[:300])
    _quiet(ctx, tag, computer, room, "a ring declined on one device ends on the person's other one")
    s = cs._socks(ctx).get(other.name)

    def declines() -> List[Dict[str, Any]]:
        return [e for e in (s.events if s else []) if e.get("type") == "declined"]

    try:
        wait_for("the caller to hear the decline", lambda: declines() or None, 20, every=0.5)
        time.sleep(3)
        ctx.step(f"{tag}:heard_once", proves="the caller hears one decline for the person, not one per device",
                 declines=len(declines()))
        if len(declines()) != 1:
            ctx.step.fail(f"{tag}:heard_once_NOT", "the caller heard more than one decline", [other], LOG)
    except MeshError:
        ctx.step.fail(f"{tag}:heard_once_NOT", "the caller never heard the decline", [other, phone], LOG,
                      events=[e.get("type") for e in (s.events if s else [])][-12:])
    cs._all_leave(ctx, [other], room)


STAGES = {
    "call_second_device": stage_call_second_device,
    "call_own_second_device": stage_call_own_second_device,
    "call_decline_one_device": stage_call_decline_one_device,
}
_BEFORE = ["boot", "claim", "codes", "add_device", "codes_chat", "later_chat"]
SCENARIOS: Dict[str, Tuple[str, List[str]]] = {k: ("pair-plus-device", [*_BEFORE, k]) for k in STAGES}
PLANS = {
    "call_second_device": "a ring reaches both devices of a person; one answers, the other goes quiet and then joins the "
                          "same call; everyone hears everyone, and the person is one member",
    "call_own_second_device": "a person opens a call on one device and joins it on their other one, which did not ring",
    "call_decline_one_device": "a ring declined on one device ends on the person's other one, and the caller hears it once",
}
