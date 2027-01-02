"""A private person erases their device (or starts over, HARNESS_START_OVER=1). Does the end of the ownership tell a stranger whose device it was, and does the contact learn that it is gone?"""
from __future__ import annotations

import os
import time
from typing import Any, List

from ciris_harness.server.ext import private_person_scenarios as pp
from ciris_harness.server.scenarios import Ctx


def stage_erase_tells(ctx: Ctx) -> None:
    pp.stage_private_person(ctx)
    a, b, stranger = [n for n in ctx.mesh.people if n.token][:3]
    hub = next(n for n in ctx.mesh.nodes.values() if n not in (a, b, stranger))
    person, who = a.person, (hub, stranger, b)
    names = lambda: {n.name: pp._names(n, person) for n in who}  # noqa: E731
    before = names()
    ctx.step("erase:before", hub=before[hub.name], stranger=before[stranger.name], contact=len(before[b.name]))
    if not before[b.name]:
        ctx.step.fail("erase:control_NOT", "the contact's store names the person nowhere, so this scene sees nothing and proves nothing", [b], r"owner binding")
    over = bool(os.environ.get("HARNESS_START_OVER"))
    st, ans = a.api("POST", "/v1/system/data/" + ("reset-account" if over else "wipe-signing-key"), {"confirm": True, "confirm_key_loss": True})
    ctx.step("erase:done", act="start over" if over else "erase everything", status=st, answer=str(ans)[:300])
    time.sleep(6)
    try:
        a.stop()
    except Exception as e:  # noqa: BLE001  it stops by itself
        ctx.step("erase:stopped_itself", said=str(e)[:100])
    a.start()
    t0, seen = time.monotonic(), {}  # type: ignore[var-annotated]
    while time.monotonic() - t0 < 90:
        now = names()
        for n in who:
            new: List[Any] = [x for x in now[n.name] if x not in before[n.name] or now[n.name].count(x) > before[n.name].count(x)]
            if new and n.name not in seen:
                seen[n.name] = round(time.monotonic() - t0, 1)
        time.sleep(3)
    now = names()
    fresh = {n.name: [x for x in now[n.name] if now[n.name].count(x) > before[n.name].count(x)] for n in who}
    ctx.step("erase:after", proves="what each has got since that names the person", new=fresh, first_after=seen, contacts_row=str(pp._row(b, person))[:300])
    if not fresh[b.name]:
        ctx.step.fail("erase:contact_NOT", "the contact never learned that the device is gone", [a, b], r"owner binding ends|refus")
    if fresh[hub.name] or fresh[stranger.name]:
        ctx.step.fail("erase:tells_NOT", f"the erase told strangers whose device it was: {fresh[hub.name]} {fresh[stranger.name]}", [a, hub, stranger], r"owner binding ends|refus")


STAGES = {"erase_tells": stage_erase_tells}
TOPOLOGIES = {"private-hub-erase": pp.TOPOLOGIES["private-hub"]}
SCENARIOS = {"erase_tells": ("private-hub-erase", ["boot", "claim", "erase_tells"])}
PLANS = {"erase_tells": "a private person erases their device; strangers learn nothing, the contact learns it is gone"}
