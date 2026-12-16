"""A person removes one of their devices (lost or stolen). Two people; alice
has a later device ("phone"). Alice removes it from her first device, by the
device route and by the node route. Then: is it out of her roster, what did
the routes answer, and does the phone still open a message bob writes after?

FAILS on every server up to 0.7.1: no route removes a device there. The fix
comes with persist 63.1.
"""
from __future__ import annotations

import json
import os
import time
from typing import Any, Dict, List, Tuple

from ciris_harness.server.mesh import MeshError, Node
from ciris_harness.server.scenarios import Ctx

PATTERNS = r"evict|withdraw|revoc|awaits_persist|not_your_device|release"


def _roster(n: Node, person: str) -> Any:
    return n.api("GET", f"/v1/self/occurrences?identity_key_id={person}&include_revoked=true")


def stage_remove_device(ctx: Ctx) -> None:
    new, owner, room = ctx.values.get("device_new"), ctx.values.get("device_owner"), ctx.values.get("room")
    if not (new and owner and room):
        raise MeshError("remove_device follows add_device and a chat both devices read")
    peer = next(p for p in ctx.mesh.people if p.token and p is not owner and p is not new)
    st, roster = _roster(owner, owner.person)
    ctx.step("remove_device:roster_before", status=st, roster=json.dumps(roster)[:1500])
    phone_node = new.node_code().get("key_id")
    st, nodes = owner.api("GET", "/v1/self/nodes")
    ctx.step("remove_device:nodes_before", status=st, phone_node=phone_node, nodes=json.dumps(nodes)[:900])
    found: List[str] = []

    def walk(x: Any) -> None:
        if isinstance(x, dict):
            k = x.get("occurrence_key_id")
            if isinstance(k, str) and k not in found:
                found.append(k)
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
    walk(roster)
    st, mine = new.api("GET", "/v1/federation/identity", token=None)
    ctx.step("remove_device:phone_identity", status=st, body=json.dumps(mine)[:500], occurrences=found)
    ok = False
    for occ in dict.fromkeys(found + [phone_node]):
        st, body = owner.api("POST", "/v1/self/occurrence/revoke",
                             {"identity_key_id": owner.person, "occurrence_key_id": occ, "reason": "harness: lost"})
        ctx.step("remove_device:revoke", occurrence=occ[-12:], status=st, answer=json.dumps(body)[:900])
        ok = ok or (st == 200 and isinstance(body, dict) and (body.get("revoked") or body.get("held")))
    st, body = owner.api("POST", f"/v1/self/nodes/{phone_node}/release", {})
    ctx.step("remove_device:release", status=st, answer=json.dumps(body)[:900])
    ok = ok or st == 200
    if not ok:
        ctx.step.fail("remove_device:removed_NOT", "neither route removed the device", [owner], PATTERNS)
    time.sleep(20)
    st, roster = _roster(owner, owner.person)
    ctx.step("remove_device:roster_after", status=st, roster=json.dumps(roster)[:1500])
    text = f"after the removal {os.urandom(3).hex()}"
    st, _ = peer.say(room, text)
    seen: Dict[str, bool] = {}
    end = time.monotonic() + 60
    while time.monotonic() < end and not all(seen.get(n.name) for n in (owner, new)):
        for n in (owner, new):
            seen[n.name] = seen.get(n.name) or any(m.get("body") == text for m in n.messages(room))
        time.sleep(2)
    ctx.step("remove_device:message_after", status=st, opened_on=seen)
    if seen.get(new.name):
        ctx.step.fail("remove_device:still_reads_NOT", "the removed device opened a message written after its removal",
                      [owner, peer, new], PATTERNS)


STAGES = {"remove_device": stage_remove_device}
SCENARIOS: Dict[str, Tuple[str, List[str]]] = {
    "remove_device": ("pair-plus-device", ["boot", "claim", "codes", "add_device", "codes_chat", "later_chat", "remove_device"]),
}
PLANS = {"remove_device": "a person removes a device: it leaves the roster and opens nothing written after"}
