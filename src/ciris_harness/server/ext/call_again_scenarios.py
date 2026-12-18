"""A second call in a room, right after the first.

`call_again` proves that pressing call after a call ended rings. It does not
prove that the second call carries anything: on edge 47.4.4 a media link held
from the first call is not taken into the next one, and no leg comes up until
it closes, about 15 s later (CIRISEdge#1148; Client 12-18: 12 of 15 second
calls stayed silent).

- `call_again_talks`: A rings, B answers, both hear each other, both hang up;
  AGAIN_AFTER_S later A rings again and B answers: both must hear each other
  within HEARD_WITHIN_S, three times in a row.
"""
from __future__ import annotations

import time
from typing import Dict, List, Tuple

from ciris_harness.server.ext import call_split_scenarios as cs
from ciris_harness.server.mesh import MeshError
from ciris_harness.server.scenarios import Ctx, _people

AGAIN_AFTER_S = 3.0
ROUNDS = 3
# Well under the 15 s a held link takes to close by itself.
HEARD_WITHIN_S = 10.0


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


STAGES = {"call_again_talks": stage_call_again_talks}
SCENARIOS: Dict[str, Tuple[str, List[str]]] = {
    "call_again_talks": ("pair-codes-only", ["boot", "claim", "codes", "codes_chat", "call_again_talks"]),
}
PLANS = {
    "call_again_talks": "a call, both hang up, and 3 s later a new call in the same room: both hear each other within "
                        "10 s, three times in a row",
}
