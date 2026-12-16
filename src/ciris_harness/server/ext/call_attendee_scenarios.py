"""Who a node counts as in its call.

- `call_split_ring_bob_first`: `call_split_ring` with A's node paused until B
  has answered C's ring, so C learns of the live call from B. B and C were
  never introduced: only A can name C's node.
- `call_leave_stays_gone`: a room of three in one call; C leaves and does not
  come back. A and B keep hearing each other and never list C again.
- `call_introducer_leaves`: a room of three in one call; A, the only member
  both others were introduced to, leaves. B and C must still hear each other.
"""
from __future__ import annotations

import os
import signal
import time
from typing import List

from ciris_harness.server.ext import call_split_scenarios as cs
from ciris_harness.server.mesh import MeshError, Node, wait_for
from ciris_harness.server.scenarios import Ctx, _people, _ringing

GONE_FOR_S = 45.0


def _attendees(n: Node, room: str) -> List[str]:
    return list(cs._joined(n, room).get("attendees") or [])


def _signal(n: Node, sig: int) -> None:
    if not n.proc or n.proc.poll() is not None:
        raise MeshError(f"{n.name} is not running")
    os.killpg(n.proc.pid, sig)


def stage_call_split_ring_bob_first(ctx: Ctx) -> None:
    room = ctx.values.get("room3")
    if not room:
        raise MeshError("call_split_ring_bob_first follows codes_room3")
    a, b, c = _people(ctx, 3)
    cs.VIDEO["on"] = False
    wait = min(ctx.args.arrive_wait, 60)
    st, j = cs._join(ctx, a, room)
    cid = j.get("call_id")
    ctx.step("bob_first:open", status=st, call_id=cs._short(cid))
    for n in (b, c):
        wait_for(f"{n.name} to hear the ring", lambda n=n: _ringing(n, room), wait, every=0.5)
    c.api("POST", f"/v1/chat/{room}/call/decline", {"reason": "declined"})
    cs._join(ctx, b, room, alert=None)
    if not cs._same_call(ctx, "bob_first:pair", [a, b], room, 30):
        raise MeshError("the call of two never formed")
    cs._talk(ctx, "bob_first:pair", [a, b], room)
    time.sleep(5)
    moved = r"a member is in the room's live call"
    before = len(c.grep(moved))
    _signal(a, signal.SIGSTOP)
    t0 = time.monotonic()
    try:
        st, jc = cs._join(ctx, c, room)
        wait_for("C to hear from B which call is live", lambda: len(c.grep(moved)) > before or None, 12, every=0.05)
    finally:
        _signal(a, signal.SIGCONT)
    ctx.step("bob_first:c_moved", proves="C learned of the live call while A's node was paused, so from B",
             a_paused_s=round(time.monotonic() - t0, 2), status=st, opened=jc.get("opened"))
    if cs._same_call(ctx, "bob_first", [a, b, c], room, cs.SAME_CALL_WITHIN_S + 15):
        cs._talk(ctx, "bob_first", [a, b, c], room, hold=20)
    else:
        cs._talk(ctx, "bob_first:split", [a, b, c], room, hold=0)
    ctx.step("bob_first:attendees", listed={n.name: len(_attendees(n, room)) for n in (a, b, c)})
    cs._all_leave(ctx, [a, b, c], room)


def stage_call_leave_stays_gone(ctx: Ctx) -> None:
    room = ctx.values.get("room3")
    if not room:
        raise MeshError("call_leave_stays_gone follows codes_room3")
    a, b, c = _people(ctx, 3)
    cs.VIDEO["on"] = False
    wait = min(ctx.args.arrive_wait, 60)
    cs._join(ctx, a, room)
    for n in (b, c):
        wait_for(f"{n.name} to hear the ring", lambda n=n: _ringing(n, room), wait, every=0.5)
    for n in (b, c):
        cs._join(ctx, n, room, alert=None)
    if not cs._same_call(ctx, "stays_gone:three", [a, b, c], room, 30):
        raise MeshError("the call of three never formed")
    cs._talk(ctx, "stays_gone:three", [a, b, c], room, hold=5)
    # C's room key: the one member A and B both hold a link to.
    both = set(cs._joined(a, room).get("legs") or []) & set(cs._joined(b, room).get("legs") or [])
    if len(both) != 1:
        raise MeshError(f"A and B share {len(both)} linked members, not just C")
    key = both.pop()
    had = {n.name: key in _attendees(n, room) for n in (a, b)}
    ctx.step("stays_gone:listed", proves="C is listed while it is in the call", listed=had)
    if not had[a.name]:
        ctx.step.fail("stays_gone:listed_NOT", "A never listed C, so the rest proves nothing", [a], r"call: attendee")
    cs._hang_up(ctx, c, room)
    left = time.monotonic()
    try:
        wait_for("A and B to drop C", lambda: not any(key in _attendees(n, room) for n in (a, b)) or None, 20, every=0.5)
        ctx.step("stays_gone:dropped", secs=round(time.monotonic() - left, 1))
    except MeshError:
        ctx.step.fail("stays_gone:dropped_NOT", "C is still listed 20 s after it left", [a, b], r"call: attendee")
    back = []
    while time.monotonic() - left < GONE_FOR_S:
        back += [[n.name, round(time.monotonic() - left, 1)] for n in (a, b) if key in _attendees(n, room)]
        time.sleep(1)
    ctx.step("stays_gone:watched", watched_s=GONE_FOR_S, seen_back=len(back))
    if back:
        ctx.step.fail("stays_gone:back_NOT", "C is listed again without coming back", [a, b],
                      r"call: attendee|call reach|LegUp|LegDown", first=back[:3])
    cs._talk(ctx, "stays_gone:pair", [a, b], room)
    cs._all_leave(ctx, [a, b], room)


def stage_call_introducer_leaves(ctx: Ctx) -> None:
    room = ctx.values.get("room3")
    if not room:
        raise MeshError("call_introducer_leaves follows codes_room3")
    a, b, c = _people(ctx, 3)
    cs.VIDEO["on"] = False
    wait = min(ctx.args.arrive_wait, 60)
    cs._join(ctx, a, room)
    for n in (b, c):
        wait_for(f"{n.name} to hear the ring", lambda n=n: _ringing(n, room), wait, every=0.5)
    for n in (b, c):
        cs._join(ctx, n, room, alert=None)
    if not cs._same_call(ctx, "introducer:three", [a, b, c], room, 30):
        raise MeshError("the call of three never formed")
    cs._talk(ctx, "introducer:three", [a, b, c], room, hold=10)
    ctx.step("introducer:before", listed={n.name: len(_attendees(n, room)) for n in (a, b, c)},
             legs={n.name: cs._joined(n, room).get("legs") for n in (a, b, c)})
    cs._hang_up(ctx, a, room)
    time.sleep(20)
    ctx.step("introducer:after", listed={n.name: len(_attendees(n, room)) for n in (b, c)},
             legs={n.name: cs._joined(n, room).get("legs") for n in (b, c)})
    cs._talk(ctx, "introducer:left", [b, c], room)
    cs._all_leave(ctx, [b, c], room)


STAGES = {
    "call_split_ring_bob_first": stage_call_split_ring_bob_first,
    "call_leave_stays_gone": stage_call_leave_stays_gone,
    "call_introducer_leaves": stage_call_introducer_leaves,
}
SCENARIOS = {k: ("trio-codes-only", cs._TRIO + [k]) for k in STAGES}
PLANS = {
    "call_split_ring_bob_first": "room of three: A and B in a call, A's node paused; C presses call and hears from B "
                                 "which call is live: one call id and frames every way",
    "call_leave_stays_gone": "room of three in a call; C leaves: A and B drop it, never list it again in 45 s, and "
                             "still hear each other",
    "call_introducer_leaves": "room of three in a call; the member both others were introduced to leaves: the other "
                              "two still hear each other 20 s later",
}
