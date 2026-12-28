"""What somebody who was removed as a contact can still do (0.7.7).

A and B are contacts of each other and have a chat. B removes A. Then:
1. A still lists B, not as mutual; the chat they share works both ways.
2. A asks to connect again (`POST /v1/contacts` with `connect_request`): does a
   request show at B, and how soon?
3. B accepts: both are mutual again.
"""
from __future__ import annotations

import time
from typing import Dict, List, Tuple

from ciris_harness.server.ext import contacts_scenarios as C
from ciris_harness.server.mesh import MeshError
from ciris_harness.server.scenarios import Ctx, deliver, wait_for

def stage_removed(ctx: Ctx) -> None:
    a, b = ctx.pair()
    room, wait = ctx.values["room"], 120
    row = lambda n, p: C._row_for(n, p) or {}  # noqa: E731
    for n, p in ((a, b), (b, a)):
        n.api("POST", "/v1/contacts", {"key_id": p.person, "connect_request": True})
    try:
        wait_for("both to be mutual", lambda: row(a, b.person).get("mutual") is True and row(b, a.person).get("mutual") is True, wait, every=2)
    except MeshError:
        ctx.step("removed:mutual_before", a=str(row(a, b.person))[:300], b=str(row(b, a.person))[:300])
        raise
    st, gone = b.api("DELETE", f"/v1/contacts/{a.person}")
    ctx.step("removed:delete", status=st, answer=str(gone)[:500])
    wait_for("A to read B as no longer mutual", lambda: row(a, b.person).get("mutual") is not True, wait, every=1)
    ctx.step("removed:at_a", proves="A still lists B, not as mutual", listed=bool(row(a, b.person)), mutual=row(a, b.person).get("mutual"),
             b_lists_a=bool(row(b, a.person)), request_at_b=bool(C._request_of(b, a.person)))
    for s, d in ((a, b), (b, a)):
        deliver(ctx, s, d, room, f"still here {s.name}", wait, label=":removed")
    t0 = time.monotonic()
    st, asked = a.api("POST", "/v1/contacts", {"key_id": b.person, "connect_request": True})
    seen, shown = None, []
    while time.monotonic() - t0 < wait:
        r = C._request_of(b, a.person)
        now = (bool(r), row(b, a.person).get("mutual"), bool(row(b, a.person)))
        if now != seen:
            shown.append((round(time.monotonic() - t0), {"request": now[0], "mutual": now[1], "listed": now[2]}))
            seen = now
        if r:
            break
        time.sleep(2)
    ctx.step("removed:asks_again", proves="what B sees when A asks to connect again", status=st, answer=str(asked)[:300], at_b=shown, request=str(C._request_of(b, a.person))[:300])


STAGES = {"removed": stage_removed}
SCENARIOS: Dict[str, Tuple[str, List[str]]] = {"removed_asks_again": ("pair-codes-only", ["boot", "claim", "codes", "codes_chat", "removed"])}
PLANS = {"removed": "after B removed A: what A lists, that the shared chat works, and whether A's new request shows at B"}
