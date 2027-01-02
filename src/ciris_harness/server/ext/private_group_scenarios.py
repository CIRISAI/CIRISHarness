"""Three people who all chose "only people I add": the first one knows the other two, those two do not know each other. A group of all three, and everybody reads everybody."""
from __future__ import annotations

import os
import time
from typing import Any, Dict

from ciris_harness.server.ext.media_scenarios import found_room
from ciris_harness.server.scenarios import Ctx


def stage_private_group(ctx: Ctx) -> None:
    people = [n for n in ctx.mesh.people if n.token][:3]
    for n in people:
        n.api("POST", "/v1/setup/options", {"announce": False, "shaping": os.environ.get("HARNESS_SHAPING", "off")})
        n.stop()
        n.env = {**(n.env or {}), "CIRIS_DEVICE_CLASS": os.environ.get("HARNESS_CLASS", "laptop")}
        n.start()
    time.sleep(4)
    codes = {}
    for n in people:
        st, c = n.api("GET", "/v1/self/contact-code")
        codes[n.name] = (c or {}).get("code")
        ctx.step(f"pgroup:code:{n.name}", announced=[x.get("announced") for x in (c or {}).get("available_nodes") or []])
    a = people[0]
    for b in people[1:]:
        ctx.step(f"pgroup:add:{b.name}", there=a.api("POST", "/v1/contacts", {"key_id": codes[b.name]})[0], back=b.api("POST", "/v1/contacts", {"key_id": codes[a.name]})[0])
        t0 = time.monotonic()
        while time.monotonic() - t0 < 60:
            rows = [(n.api("GET", "/v1/contacts")[1] or {}).get("contacts") or [] for n in (a, b)]
            if all(any(r.get("mutual") is True and o in (r.get("identity"), r.get("key_id")) for r in c) for c, o in zip(rows, (b.person, a.person))):
                break
            time.sleep(0.5)
    t0 = time.monotonic()
    room = found_room(ctx, "pgroup", people)
    made = round(time.monotonic() - t0, 1)
    said = {n.name: n.say(room, f"word of {n.name}")[0] for n in people}
    read: Dict[str, float] = {}
    t0 = time.monotonic()
    want = [(x, y) for x in people for y in people if x is not y]
    while time.monotonic() - t0 < 90 and len(read) < len(want):
        for x in people:
            has: Any = str(x.messages(room))
            for y in people:
                if x is not y and f"word of {y.name}" in has:
                    read.setdefault(f"{x.name}<{y.name}", round(time.monotonic() - t0, 1))
        time.sleep(0.5)
    missing = [f"{x.name}<{y.name}" for x, y in want if f"{x.name}<{y.name}" not in read]
    ctx.step("pgroup:read", proves="everybody in the group reads everybody", ok=not missing, made_in=made, said=said, secs=read, missing=missing)
    if missing:
        ctx.step.fail("pgroup_NOT", "a group of private people does not carry", people, r"binding|propos|accept|refus|WARN|epoch|seat")


STAGES = {"private_group": stage_private_group}
_P = [{"id": f"p{i}"} for i in range(3)]
TOPOLOGIES = {
    "pgroup-codes": {"nodes": _P},
    "pgroup-hub": {"nodes": [{"id": "canonical", "canonical": True, "claim": True}, *[{**n, "hidden": True} for n in _P]]},
}
SCENARIOS = {"private_group": ("pgroup-codes", ["boot", "claim", "private_group"]), "private_group_hub": ("pgroup-hub", ["boot", "claim", "private_group"])}
PLANS = {k: "a group of three private people, two of them strangers to each other" for k in SCENARIOS}
