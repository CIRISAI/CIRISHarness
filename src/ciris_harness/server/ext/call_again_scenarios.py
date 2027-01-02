"""A second call in a room, right after the first.

`call_again` proves that pressing call after a call ended rings. It does not
prove that the second call carries anything: on edge 47.4.4 a media link held
from the first call is not taken into the next one, and no leg comes up until
it closes, about 15 s later (CIRISEdge#1148; Client 12-18: 12 of 15 second
calls stayed silent).

- `call_again_talks`: A rings, B answers, both hear each other, both hang up;
  AGAIN_AFTER_S later A rings again and B answers: both must hear each other
  within HEARD_WITHIN_S, three times in a row.
- `call_again_after_ring`: a room of three, all in a call, all hang up. 3 s later A
  calls again: it must ring at B and C (A went back into the old call, and nothing
  rang). B answers, which ends the ring at C; then C presses call: C must land in the
  new call, and A and B must stay in it (C went back into the old one, and the others
  followed). Once after a call they talked in, once after one they hung up at once
  (CIRISServer#935).
"""
from __future__ import annotations

import time
from typing import Dict, List, Optional, Tuple

from ciris_harness.server.ext import call_split_scenarios as cs
from ciris_harness.server.mesh import MeshError, Node, wait_for
from ciris_harness.server.scenarios import Ctx, _people, _ringing

AGAIN_AFTER_S = 3.0
ROUNDS = 3
# Well under the 15 s a held link takes to close by itself.
HEARD_WITHIN_S = 10.0
RINGS_WITHIN_S = 15.0
FORGOTTEN_AFTER_S = 22.0


def stage_call_again_talks(ctx: Ctx) -> None:
    room = ctx.values.get("room")
    if not room:
        raise MeshError("call_again_talks follows a chat stage")
    a, b = _people(ctx, 2)
    cs.VIDEO["on"] = True
    for i in range(ROUNDS + 1):
        tag = f"again:{i}"
        cs._ring_answer(ctx, tag, a, [b], room)
        if not cs._same_call(ctx, tag, [a, b], room, 30):
            cs._all_leave(ctx, [a, b], room)
            continue
        t0 = time.monotonic()
        arrive = ctx.args.arrive_wait
        ctx.args.arrive_wait = HEARD_WITHIN_S if i else arrive
        try:
            ok = cs._talk(ctx, tag, [a, b], room)
        finally:
            ctx.args.arrive_wait = arrive
        ctx.step(f"{tag}:heard_in", proves="both hear each other" + (" in a call right after the last" if i else ""),
                 ok=ok, secs=round(time.monotonic() - t0, 1), round=i)
        for n in (a, b):
            cs._hang_up(ctx, n, room)
        time.sleep(AGAIN_AFTER_S)


def stage_call_again_after_ring(ctx: Ctx) -> None:
    """Once after a call they talked in, and once after one they hung up at once."""
    room = ctx.values.get("room3")
    if not room:
        raise MeshError("call_again_after_ring follows codes_room3")
    a, b, c = _people(ctx, 3)
    cs.VIDEO["on"] = False
    for tag, talk in (("talked", True), ("at_once", False)):
        before = cs._ring_answer(ctx, f"{tag}:first", a, [b, c], room)
        cs._same_call(ctx, f"{tag}:first", [a, b, c], room, cs.SAME_CALL_WITHIN_S)
        if talk:
            cs._talk(ctx, f"{tag}:first", [a, b, c], room)
        cs._all_leave(ctx, [a, b, c], room)
        _again_with_three(ctx, tag, a, b, c, room, before)
        cs._all_leave(ctx, [a, b, c], room)
        # A call left longer ago than this is asked about before it is joined, and the next round starts from nothing.
        time.sleep(FORGOTTEN_AFTER_S)


def _again_with_three(ctx: Ctx, tag: str, a: Node, b: Node, c: Node, room: str, before: Optional[str]) -> None:
    st, j = cs._join(ctx, a, room)
    again = j.get("call_id")
    ctx.step(f"{tag}:calls_again", proves="calling again after everybody hung up opens a new call", status=st,
             call_id=cs._short(again), old_call=again == before)
    if st != 200 or not again or again == before:
        ctx.step.fail(f"{tag}:new_call_NOT", "who called again sits in the call everybody had left", [a, b, c],
                      r"call: ", got=cs._short(again), left_before=cs._short(before))
    t0 = time.monotonic()
    for n in (b, c):
        try:
            wait_for(f"{n.name} to hear the ring", lambda n=n: _ringing(n, room), RINGS_WITHIN_S, every=0.2)
        except MeshError:
            ctx.step.fail(f"{tag}:rings_NOT:{n.name}", "somebody calls again, and nothing rings", [a, n], r"ring|call: ")
            return
    ctx.step(f"{tag}:rings", proves="it rings at both of the others", secs=round(time.monotonic() - t0, 1))
    st, j = cs._join(ctx, b, room, alert=None)
    ctx.step(f"{tag}:second_answers", status=st, same_call=j.get("call_id") == again)
    try:
        wait_for("the ring to end at the third member", lambda: not _ringing(c, room), RINGS_WITHIN_S, every=0.2)
    except MeshError:
        ctx.step.fail(f"{tag}:ring_over_NOT", "somebody answered, and it goes on ringing at the third member", [c], r"ring")
    st, j = cs._join(ctx, c, room)
    got = j.get("call_id")
    ctx.step(f"{tag}:third_presses", proves="who presses after the ring was answered joins that call", status=st,
             same_call=got == again, old_call=got == before)
    if got != again:
        ctx.step.fail(f"{tag}:third_presses_NOT", "the third member went into another call than the one just answered",
                      [a, b, c], r"call: |ringing over|gives way", got=cs._short(got), want=cs._short(again),
                      left_before=cs._short(before))
    at = cs._same_call(ctx, tag, [a, b, c], room, cs.SAME_CALL_WITHIN_S)
    if at and at != again:
        ctx.step.fail(f"{tag}:stays_NOT", "the two who were in the new call were taken out of it", [a, b, c],
                      r"call: |gives way", now=cs._short(at), was=cs._short(again))
    cs._talk(ctx, tag, [a, b, c], room)


STAGES = {"call_again_talks": stage_call_again_talks, "call_again_after_ring": stage_call_again_after_ring}
SCENARIOS: Dict[str, Tuple[str, List[str]]] = {
    "call_again_talks": ("pair-codes-only", ["boot", "claim", "codes", "codes_chat", "call_again_talks"]),
    "call_again_after_ring": ("trio-codes-only", ["boot", "claim", "codes", "codes_room3", "call_again_after_ring"]),
}
PLANS = {
    "call_again_talks": "a call, both hang up, and 3 s later a new call in the same room: both hear each other within "
                        "10 s, three times in a row",
    "call_again_after_ring": "room of three, all in a call, all hang up; A calls again and it rings at both, B answers, "
                             "then C presses call: C lands in the new call and the other two stay in it. After a call "
                             "they talked in, and after one they hung up at once",
}
