"""Two people let into one room shortly after each other: A founds a room and
invites B and C while it is alone in it; both accept within
`CIRIS_HARNESS_GAP_S` seconds. The first is in at once. With two in the room a
majority is both, so the other waits for B's yes, and B's node must say so
(`GET /v1/chat/{room}/pending`: `may_voice`). Once B says it, all three are in
on every node, and every member's message opens on the other two.
"""
from __future__ import annotations

import os
import time
from typing import Dict, List, Optional, Tuple

from ciris_harness.server.mesh import MeshError, Node
from ciris_harness.server.scenarios import Ctx, _invited, _people, deliver, wait_for

PATTERNS = r"let in|let_in|widen|seat|roster|voice|head|invit|accept"


def _count(n: Node, room: str) -> Optional[int]:
    st, row = n.api("GET", f"/v1/communities/{room}")
    row = row if isinstance(row, dict) and row.get("community_id") else (row or {}).get("data", {}) if isinstance(row, dict) else {}
    return row.get("member_count") if st == 200 else None


def stage_together(ctx: Ctx) -> None:
    a, b, c = _people(ctx, 3)
    wait, gaps = max(ctx.args.arrive_wait, 150), [float(x) for x in os.environ.get("CIRIS_HARNESS_GAP_S", "0,2").split(",")]
    for g, gap in enumerate(gaps):
        made = a.must("POST", "/v1/communities", {"name": f"together {g}", "private": True})
        room = made["community_id"]
        for p in (b, c):
            st, body = a.api("POST", f"/v1/communities/{room}/members", {"key_id": p.person})
            if st not in (200, 201, 202):
                raise MeshError(f"invite {p.name} {st}: {body}")
        for p in (b, c):
            wait_for(f"{p.name} to hold the invitation", lambda p=p: _invited(p, room), wait)
        st1, b1 = b.api("POST", f"/v1/self/invites/{room}/accept", {})
        time.sleep(gap)
        st2, b2 = c.api("POST", f"/v1/self/invites/{room}/accept", {})
        ctx.step(f"together:{g}:accepted", proves=f"B says yes, and C {gap:.0f} s later", b=st1, c=st2, answers=[str(b1)[:200], str(b2)[:200]])
        t0, seen, curve = time.monotonic(), {}, []
        while time.monotonic() - t0 < wait:
            now = {n.name: _count(n, room) for n in (a, b, c)}
            if now != seen:
                curve.append((round(time.monotonic() - t0, 1), dict(now)))
                seen = now
            if all(v == 3 for v in now.values()):
                break
            for n in (a, b, c):
                n.api("GET", "/v1/self/invites")
            for m, other in ((b, c), (c, b)):
                st, pend = m.api("GET", f"/v1/chat/{room}/pending")
                for p in (pend or {}).get("pending", []) if st == 200 and isinstance(pend, dict) else []:
                    if p.get("may_voice"):
                        vs, vb = m.api("POST", f"/v1/chat/{room}/pending/{p.get('row')}/voice", {})
                        ctx.step(f"together:{g}:voice:{m.name}", proves="the member the room waits for is told, and says yes",
                                 waiting_on_you=pend.get("waiting_on_you"), status=vs, body=str(vb)[:160])
            time.sleep(1)
        ok = all(v == 3 for v in seen.values())
        ctx.step(f"together:{g}:three", proves="both are in, on every node", gap_s=gap, ok=ok, counts=seen, curve=curve)
        if not ok:
            pend = {n.name: n.api("GET", f"/v1/chat/{room}/pending")[1] for n in (a, b)}
            ctx.step.fail(f"together:{g}:three_NOT", "a person who said yes is not in the room", [a, b, c], PATTERNS, counts=seen, pending=str(pend)[:900])
            continue
        for src in (a, b, c):
            for dst in (a, b, c):
                if dst is not src:
                    deliver(ctx, src, dst, room, f"{src.name} to {dst.name} {os.urandom(3).hex()}", wait, label=f":together{g}")


STAGES = {"together": stage_together}
SCENARIOS: Dict[str, Tuple[str, List[str]]] = {
    "room3_accept_together": ("trio-codes-only", ["boot", "claim", "codes", "together"]),
}
PLANS = {"together": "two people accept into one room within seconds of each other; the second needs the first one's yes, and then all three are in"}
