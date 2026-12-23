"""How long the first message takes after a node's restart (CIRISEdge#1211).

Seen by the Client on 2026-12-23: 19.3 s for the first message after a restart,
3 to 4 s for the next ones; and by the Agent when two people send at the same
instant. 20 s is how long a node waits for a row before it asks again.

`first_after_restart`: `CIRIS_HARNESS_TIMES` (8) times the sender's node, then
the reader's, then neither (both send at once) and each message is timed. Of
each message the record holds: when it was sent, when it was read, and what
the mesh counters of both nodes moved by in between. It judges only against
`CIRIS_HARNESS_FIRST_S` (15 s).
"""
from __future__ import annotations

import os
import threading
import time
from typing import Any, Dict, List, Tuple

from ciris_harness.server.mesh import Node
from ciris_harness.server.scenarios import Ctx, _reads

PATTERNS = r"link|want|restart|mesh started|room key|grant|epoch"


def _counters(n: Node) -> Dict[str, float]:
    st, b = n.api("GET", "/v1/federation/metrics")
    out: Dict[str, float] = {}

    def walk(o: Any) -> None:
        if isinstance(o, dict):
            for k, v in o.items():
                if isinstance(v, (int, float)) and not isinstance(v, bool) and str(k).startswith("mesh_"):
                    out[str(k)] = max(out.get(str(k), 0), v)
                else:
                    walk(v)
    walk((b or {}).get("data") if isinstance(b, dict) else None)
    return out


def _moved(a: Dict[str, float], b: Dict[str, float]) -> Dict[str, float]:
    return {k: v - a.get(k, 0) for k, v in sorted(b.items()) if v != a.get(k, 0)}


def _one(ctx: Ctx, src: Node, dst: Node, room: str, text: str, limit: float = 90.0) -> Dict[str, Any]:
    before = (_counters(src), _counters(dst))
    sent_at = time.strftime("%H:%M:%S", time.gmtime()) + f".{int(time.time() * 1000) % 1000:03d}Z"
    t0 = time.monotonic()
    st, body = src.api("POST", f"/v1/chat/{room}/messages", {"body": text})
    posted = time.monotonic() - t0
    while _reads(dst, room, text) is None:
        if time.monotonic() - t0 > limit:
            break
        time.sleep(0.2)
    took = round(time.monotonic() - t0, 1)
    return {"from": src.name, "to": dst.name, "status": st, "sent_at": sent_at, "post_s": round(posted, 1), "secs": took,
            "read": _reads(dst, room, text) is not None,
            "sender_moved": _moved(before[0], _counters(src)), "reader_moved": _moved(before[1], _counters(dst))}


def stage_first(ctx: Ctx) -> None:
    a, b = ctx.pair()
    room = ctx.values["room"]
    times, bar = int(os.environ.get("CIRIS_HARNESS_TIMES", "8")), float(os.environ.get("CIRIS_HARNESS_FIRST_S", "15"))
    all_: List[Tuple[str, Dict[str, Any]]] = []
    for i in range(times):
        for label, down, src, dst in (("sender_restarted", a, a, b), ("reader_restarted", b, a, b)):
            down.stop()
            up = down.start(health_timeout=ctx.args.ready_wait)
            got = _one(ctx, src, dst, room, f"{label} {i}")
            all_.append((label, got))
            ctx.step(f"first:{label}:{i}", up_secs=up, **got)
        got2: List[Dict[str, Any]] = []
        both = [threading.Thread(target=lambda s=s, d=d: got2.append(_one(ctx, s, d, room, f"both {i} {s.name}"))) for s, d in ((a, b), (b, a))]
        [t.start() for t in both]
        [t.join() for t in both]
        for g in got2:
            all_.append(("both_at_once", g))
            ctx.step(f"first:both:{i}:{g['from']}", **g)
    table = {k: sorted(g["secs"] for l, g in all_ if l == k) for k in ("sender_restarted", "reader_restarted", "both_at_once")}
    ctx.step("first:table", proves="seconds from the send to the read, sorted", **table)
    slow = [(l, g["sent_at"], g["from"], g["secs"]) for l, g in all_ if g["secs"] > bar]
    if slow:
        ctx.step.fail("first:slow", f"a message took longer than {bar:.0f} s", [a, b], PATTERNS, slow=slow)


STAGES = {"first_after_restart": stage_first}
SCENARIOS: Dict[str, Tuple[str, List[str]]] = {
    "first_after_restart": ("pair-via-canonical", ["boot", "claim", "contact_request", "codes_chat", "first_after_restart"]),
    "first_after_restart_hidden": ("pair-hidden-via-canonical", ["boot", "claim", "contact_request", "codes_chat", "first_after_restart"]),
}
PLANS = {"first_after_restart": "the first message after either side's restart, and two sent at once, timed with the counters of both nodes"}
