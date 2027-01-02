"""A person answered "only people I add" and started again. One who holds their code adds them; they see a request and say yes. Then both are
contacts and can chat. Somebody else on the same hub, who holds no code, learns nothing of whose device that is.
"""
from __future__ import annotations

import glob
import os
import time
from typing import Any, List

from ciris_harness.server import store_rows as sr
from ciris_harness.server.scenarios import Ctx


def _names(n: Any, person: str) -> List[Any]:
    """What in this node's store names the person."""
    return sorted([str(r["family"]), str(r["placement"])] for r in sr.statements(n.home) if person.encode() in r["bytes"])


def _until(what: Any, secs: float) -> Any:
    t0 = time.monotonic()
    while time.monotonic() - t0 < secs:
        v = what()
        if v:
            return round(time.monotonic() - t0, 1), v
        time.sleep(0.4)
    return None, None


def _row(n: Any, person: str) -> Any:
    st, c = n.api("GET", "/v1/contacts")
    return next((r for r in (c or {}).get("contacts") or [] if person in (r.get("identity"), r.get("key_id"))), None)


def stage_private_person(ctx: Ctx) -> None:
    a, b, stranger = [n for n in ctx.mesh.people if n.token][:3]
    hub = next((n for n in ctx.mesh.nodes.values() if n not in (a, b, stranger)), None)
    bad = []
    for n in (a, b, stranger):
        n.api("POST", "/v1/setup/options", {"announce": False, "shaping": os.environ.get("HARNESS_SHAPING", "off")})
        n.stop()
        # A person's computer: a server offers to hide its traffic, at 7 KB a second on each link.
        n.env = {**(n.env or {}), "CIRIS_DEVICE_CLASS": os.environ.get("HARNESS_CLASS", "laptop")}
        n.start()
    time.sleep(4)
    st, code = a.api("GET", "/v1/self/contact-code")
    offered = [[x.get("announced"), x.get("this_node")] for x in (code or {}).get("available_nodes") or []]
    named = (code or {}).get("included_nodes") or []
    ctx.step("private:code", proves="the private device is offered for the code and is in it, said to be private", offered=offered, named=len(named), reachable=(code or {}).get("reachable_without_directory"))
    if offered != [[False, True]] or len(named) != 1:
        bad.append("the private device is not offered as private")
    node = (code or {}).get("available_nodes", [{}])[0].get("node_key_id") if offered else None
    st1, chosen = a.api("GET", f"/v1/self/contact-code?nodes={node}")
    st2, without = a.api("GET", "/v1/self/contact-code?nodes=none")
    st3, other = a.api("GET", "/v1/self/contact-code?nodes=urn:ietf:params:oauth:ckt:sha-256:AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA")
    ctx.step("private:choice", proves="the person chooses which devices are in it", chosen=[st1, len((chosen or {}).get("included_nodes") or [])], none=[st2, len((without or {}).get("included_nodes") or [])], somebody_elses=[st3, (other or {}).get("reason_id")])
    if [st1, st2, st3] != [200, 200, 400] or len((chosen or {}).get("included_nodes") or []) != 1 or (without or {}).get("included_nodes"):
        bad.append("the choice does not hold")
    t0 = time.monotonic()
    st, said = b.api("POST", "/v1/contacts", {"key_id": code["code"]})
    ctx.step("private:added", proves="who holds the code adds the person", status=st, secs=round(time.monotonic() - t0, 1), reason=(said or {}).get("reason_id"))

    def request() -> Any:
        st, r = a.api("GET", "/v1/self/invites")
        return next((x for x in (r or {}).get("contact_requests") or [] if x.get("requester_key_id") == b.person), None)

    secs, req = _until(request, 60)
    ctx.step("private:request", proves="the person sees who asks", secs=secs, seen=str(req)[:200])
    if st != 200 or not req:
        bad.append("the request did not come")
    before = {"row": {k: (_row(b, a.person) or {}).get(k) for k in ("mutual", "display_name", "name", "device_count")}, "names": _names(b, a.person)}
    ctx.step("private:before_a_yes", proves="what the asker has until then", **before)
    if (before["row"] or {}).get("mutual"):
        bad.append("the asker is a contact before the yes")
    acc = (req or {}).get("accept") or {}
    st, _ = a.api(acc.get("method", "POST"), acc.get("path", "/v1/contacts"), acc.get("body") or {"key_id": b.person})
    both, _ = _until(lambda: all((_row(n, o) or {}).get("mutual") is True for n, o in ((a, b.person), (b, a.person))), 60)
    ctx.step("private:both", proves="after the yes each reads the other as mutual", status=st, secs=both)
    if both is None:
        bad.append("no contact after the yes")
    st, chat = b.api("POST", "/v1/chat", {"key_id": a.person})
    # The node goes on by itself where the other's key is not here yet: what counts is when the invitation is with the person.
    secs, _ = _until(lambda: any((x.get("group_id") or x.get("community_id")) == (chat or {}).get("community_id") for x in ((a.api("GET", "/v1/self/invites")[1] or {}).get("invites") or [])) or (_row(a, b.person) or {}).get("chat_community_id"), 60)
    ctx.step("private:chat", proves="and the chat reaches the other", status=st, room=bool((chat or {}).get("community_id")), secs=secs, at_first=((chat or {}).get("invitation_refused") or {}).get("reason_id"))
    if st not in (200, 201, 202) or secs is None:
        ist, inv = a.api("GET", "/v1/self/invites")
        ctx.step("private:chat_seen", proves="what the other one's node lists instead", asked=(chat or {}).get("community_id"), status=ist, invites=str((inv or {}).get("invites"))[:900], keys=sorted((inv or {}).keys()), row=str(_row(a, b.person))[:700])
        bad.append("no chat")
    for n in (stranger, hub):
        if n is not None:
            seen = {o: _names(n, p) for o, p in (("a", a.person), ("b", b.person))}
            ctx.step(f"private:stranger:{n.name}", proves="who holds no code has nothing that names them", names=seen)
            if any(seen.values()):
                bad.append(f"{n.name} holds what names a private person")
    if bad:
        ctx.step.fail("private_NOT", f"{bad}", [a, b, stranger], r"CONTACT|contact|connect request|owner|refus|WARN")


STAGES = {"private_person": stage_private_person}
_P = [{"id": f"p{i}"} for i in range(3)]
TOPOLOGIES = {
    "private-codes": {"nodes": _P},
    "private-hub": {"nodes": [{"id": "canonical", "canonical": True, "claim": True}, *[{**n, "hidden": True} for n in _P]]},
}
SCENARIOS = {"private_person": ("private-codes", ["boot", "claim", "private_person"]), "private_person_hub": ("private-hub", ["boot", "claim", "private_person"])}
PLANS = {k: "a private person is added by their code, sees the request and says yes; a stranger learns nothing" for k in SCENARIOS}
