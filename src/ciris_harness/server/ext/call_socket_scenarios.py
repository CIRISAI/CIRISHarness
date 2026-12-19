"""A call's frames socket is for one call (CIRISServer#1036).

Two people press call at once. One node gives way: it leaves its own call and
joins the other's. On the socket opened for the call that gave way, the node
says `call_replaced`, then `call_ended {ended: replaced}` and a Close frame. A
client closes that socket and opens a new one on the call the node is in now.

On server 0.7.3 a client that kept the old socket had a socket that half
worked: it still published into the call that replaced its own, and it
received that call's frames or not by timing. The scenarios here went on with
that socket (`Sock` counted it usable until the connection failed), so the same
run passed or showed one-sided media depending on how busy the machine was.

- `both_press_again`: a call, both hang up, then three times: both press call
  at once, the two nodes land in one call, and each hears the other. The
  sockets are the ones a client holds: `_sock` gives the socket of the call the
  node is in now.
- `stale_socket`: both press call at once, and the stage KEEPS the socket of
  the call that gave way, as a client that ignores the Close would. Frames
  pushed on it reach nobody, the node ends the connection itself, and a new
  socket carries media both ways.
"""
from __future__ import annotations

import threading
import time
from typing import Dict, List, Tuple

from ciris_harness.server.ext import call_split_scenarios as cs
from ciris_harness.server.scenarios import Ctx, _people

ROUNDS = 3
BETWEEN_S = 3.0
# The node says the call's last word within a quarter second of leaving it.
LAST_WORD_WITHIN_S = 10.0
# The node gives a client 2 s to answer its Close frame, then ends the socket.
ENDED_WITHIN_S = 8.0


def _press_together(ctx: Ctx, nodes: List, room: str) -> None:
    ts = [threading.Thread(target=cs._join, args=(ctx, n, room)) for n in nodes]
    for t in ts:
        t.start()
    for t in ts:
        t.join()


def stage_both_press_again(ctx: Ctx) -> None:
    room = ctx.values.get("room")
    if not room:
        ctx.step.fail("both:no_room_NOT", "this stage follows a chat both people are seated in", [])
        return
    a, b = _people(ctx, 2)
    cs.VIDEO["on"] = True
    cs._ring_answer(ctx, "before", a, [b], room)
    cs._same_call(ctx, "before", [a, b], room, 30)
    cs._talk(ctx, "before", [a, b], room)
    cs._all_leave(ctx, [a, b], room)
    for i in range(ROUNDS):
        time.sleep(BETWEEN_S)
        _press_together(ctx, [a, b], room)
        cid = cs._same_call(ctx, f"both:{i}", [a, b], room, 20)
        if cid:
            cs._talk(ctx, f"both:{i}", [a, b], room)
        cs._all_leave(ctx, [a, b], room)


def stage_stale_socket(ctx: Ctx) -> None:
    room = ctx.values.get("room")
    if not room:
        ctx.step.fail("stale:no_room_NOT", "this stage follows a chat both people are seated in", [])
        return
    a, b = _people(ctx, 2)
    cs.VIDEO["on"] = True
    _press_together(ctx, [a, b], room)
    old = dict(cs._socks(ctx))  # the sockets opened right after each press
    if not cs._same_call(ctx, "stale", [a, b], room, 20):
        return
    gave = [n for n in (a, b) if n.name in old and any(e.get("type") == "call_replaced" for e in old[n.name].events)]
    ctx.step("stale:who_gave_way", ok=len(gave) == 1, gave_way=[n.name for n in gave],
             proves="one node gave way to the other's call")
    if len(gave) != 1:
        ctx.step.fail("stale:who_gave_way_NOT", "both pressed call and no single node gave way", [a, b],
                      r"gives way|joined the other call")
        return
    g = gave[0]
    o = b if g is a else a
    s_old, s_other = old[g.name], old[o.name]
    end = time.monotonic() + LAST_WORD_WITHIN_S
    while time.monotonic() < end and not any(e.get("type") == "call_ended" for e in s_old.events):
        time.sleep(0.2)
    said = [e.get("type") for e in s_old.events][-6:]
    ctx.step("stale:last_word", ok="call_ended" in said, events=said,
             proves="the node tells the old socket its call is over")
    if "call_ended" not in said:
        ctx.step.fail("stale:last_word_NOT", "the socket of the call that gave way was never told it ended", [g],
                      r"call|socket", events=said)

    # Frames pushed on the old socket reach nobody.
    base = s_other.frames_from(s_old)
    for _ in range(25):
        s_old.send()
        time.sleep(0.2)
    leaked = s_other.frames_from(s_old) - base
    ctx.step("stale:no_publish", ok=leaked == 0, heard_by_other=leaked,
             proves="a socket whose call gave way publishes into no call")
    if leaked:
        ctx.step.fail("stale:no_publish_NOT", "frames pushed on the old socket reached the other member through "
                      "the call that replaced it", [g, o], r"call|socket|frame", heard_by_other=leaked)

    # The node ends the old socket itself: this client never answered the Close.
    end = time.monotonic() + ENDED_WITHIN_S
    while time.monotonic() < end and s_old.alive:
        s_old.send()
        time.sleep(0.3)
    ctx.step("stale:ended_by_node", ok=not s_old.alive, proves="the node ends a socket whose call is over")
    if s_old.alive:
        ctx.step.fail("stale:ended_by_node_NOT", "the old socket is still open after its call ended", [g],
                      r"call|socket")

    # A new socket on the call that replaced it carries media both ways.
    cs._drop_sock(ctx, g)
    cs._talk(ctx, "stale:new", [a, b], room)
    cs._all_leave(ctx, [a, b], room)


_PAIR = ["boot", "claim", "codes", "codes_chat"]
STAGES = {"both_press_again": stage_both_press_again, "stale_socket": stage_stale_socket}
SCENARIOS: Dict[str, Tuple[str, List[str]]] = {
    "both_press_again": ("pair-codes-only", _PAIR + ["both_press_again"]),
    "stale_socket": ("pair-codes-only", _PAIR + ["stale_socket"]),
}
PLANS = {
    "both_press_again": "after a call, both press call at once three times: one call each time, and each hears "
                        "the other on the socket of the call the node is in",
    "stale_socket": "both press call at once; the socket of the call that gave way publishes into no call and is "
                    "ended by the node, and a new socket carries media both ways",
}
