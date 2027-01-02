"""What a person's OTHER devices do and get, and who is taken off: one scenario for each open point of CIRISServer's
next release (CIRISServer#1180).

| scenario | the point |
|---|---|
| `device_writes_alone` | CIRISServer#1178: the person's first device is off, somebody leaves the group; their other device still writes there |
| `yes_reaches_all` | CIRISServer#1176: a friend's yes can reach the other device than the one that asked; they are let in all the same |
| `block_all_devices` | CIRISServer#1112: a block made on one device holds on the others, and so does its end |
| `device_given_away` | CIRISServer#1167: a device goes from one person to another who is in the same private room; it gets that room's messages |
| `device_signs_stop` | CIRISServer#1171: a device added by code signs the owner's stop |
| `start_over_again` | CIRISServer#1161: a device is started over and taken back by the same person; their two devices find each other |
| `removed_writes_on` | CIRISServer#1134: somebody is removed while their device is off, and writes before it learns of it; nobody is shown that |
| `config_beside_node` | CIRISServer#1163: `config get` beside a running node answers, or says in plain words why not |

Every one checks first that what it is about worked BEFORE (each device reads the room, an invitation arrives), and ends
as an error, not a pass, where it did not.
"""
from __future__ import annotations

import os
import re
import subprocess
import time
from typing import Any, Callable, Dict, List, Optional

from ciris_harness.server.ext.media_scenarios import (
    _key_of,
    _member_count,
    add_device_lean,
    found_room,
    voice_pending,
)
from ciris_harness.server.mesh import MeshError, Node, wait_for
from ciris_harness.server.scenarios import Ctx, _invited

WAIT = 120.0
# How long nothing may arrive before "it does not arrive" is said.
QUIET = 60.0


def _within(what: Callable[[], Any], secs: float, every: float = 1.0) -> Optional[float]:
    """Seconds until `what` is true, or None."""
    t0 = time.monotonic()
    while time.monotonic() - t0 < secs:
        if what():
            return round(time.monotonic() - t0, 1)
        time.sleep(every)
    return None


def _know(*people: Node) -> None:
    """Everybody is announced and everybody's contact."""
    for x in people:
        x.api("POST", "/v1/federation/announce", {})
    codes = {x.name: (x.api("GET", "/v1/self/contact-code")[1] or {}).get("code") for x in people}
    for x in people:
        for y in people:
            if x is not y:
                x.api("POST", "/v1/contacts", {"key_id": codes[y.name]})
    time.sleep(12)


def _took(node: Node, row: str) -> bool:
    """Whether the node's log says that it took this message."""
    said = re.sub(r"\x1b\[[0-9;]*m", "", node.log_path.read_text(errors="replace"))
    return any("content row admitted" in line and f"row={row}" in line for line in said.splitlines())


def _read_by(ctx: Ctx, name: str, room: str, frm: Node, text: str, readers: List[Node], secs: float = WAIT) -> List[str]:
    """`frm` writes `text`; who of `readers` does not show it within `secs`."""
    st, ans = frm.say(room, text)
    t0, got = time.monotonic(), {}
    while st in (200, 201) and time.monotonic() - t0 < secs and len(got) < len(readers):
        for n in readers:
            if n.name not in got and any(text in str(m.get("body", m)) for m in n.messages(room)):
                got[n.name] = round(time.monotonic() - t0, 1)
        time.sleep(1)
    left = [n.name for n in readers if n.name not in got]
    ctx.step(name, proves=f"{frm.name} writes, and who reads it", status=st, read_after=got, not_read=left,
             **({} if st in (200, 201) else {"answer": str(ans)[:240]}))
    return left


def _premise(left: List[str], what: str) -> None:
    if left:
        raise MeshError(f"{what}: {', '.join(left)} did not read the room before, so this run proves nothing")


def _start_over(ctx: Ctx, x: Node, tag: str) -> None:
    st, ans = x.api("POST", "/v1/system/data/reset-account", {"confirm": True})
    ctx.step(f"{tag}:start_over", status=st, answer=str(ans)[:200])
    time.sleep(3)
    x.stop()
    x.token = ""
    x.start()
    first = x.setup_status().get("is_first_run")
    ctx.step(f"{tag}:is_nobodys", first_run=first)
    if not first:
        raise MeshError("after Start over the device still has an owner")


def stage_device_writes_alone(ctx: Ctx) -> None:
    n = ctx.mesh.nodes
    a, b, c, t = n["alice"], n["bob"], n["carol"], n["tablet"]
    _know(a, b, c)
    add_device_lean(ctx, a, t)
    room = found_room(ctx, "alone", [a, b, c])
    _premise(_read_by(ctx, "alone:before", room, t, "the tablet, with everybody there", [a, b, c]), "alone")
    a.stop()
    st, ans = c.api("POST", f"/v1/communities/{room}/leave", {})
    left = _within(lambda: _member_count(b, room) == 2 and _member_count(t, room) == 2, 90)
    ctx.step("alone:carol_left", status=st, secs=left, first_device="off")
    if st != 200 or left is None:
        raise MeshError(f"carol's leave was not read by the others: {st} {str(ans)[:160]}")
    gone = _read_by(ctx, "alone:tablet_writes", room, t, "the tablet, alone", [b])
    a.start()
    late = _read_by(ctx, "alone:first_is_back", room, a, "the first device is back", [t, b])
    seen = _within(lambda: any("the tablet, alone" in str(m) for m in a.messages(room)), WAIT)
    ctx.step("alone:first_reads_it", proves="the first device reads what was written while it was off", secs=seen)
    if gone or late or seen is None:
        ctx.step.fail("alone:NOT", "with the person's first device off and somebody gone from the group, their other device "
                      "cannot write there, or the two do not read each other afterwards", [t, a, b],
                      r"seating|epoch|grant|own name|WARN")


def stage_yes_reaches_all(ctx: Ctx) -> None:
    n = ctx.mesh.nodes
    a, b, t = n["alice"], n["bob"], n["tablet"]
    _know(a, b)
    add_device_lean(ctx, a, t)
    _premise(_read_by(ctx, "yes:before", found_room(ctx, "yes1", [a, b]), b, "the first room", [a, t]), "yes")
    # The friend's device has a link of its own to the tablet: that is where the yes can go astray.
    linked = _within(lambda: t.node_key_id and t.node_key_id in str(b.api("GET", "/v1/federation/peers")[1]), 90)
    ctx.step("yes:linked_to_the_tablet", secs=linked)
    st, made = a.api("POST", "/v1/communities", {"name": "yes again", "private": True})
    room = (made or {}).get("community_id")
    if not room:
        raise MeshError(f"no room: {st} {made}")
    # Only a device that is in the room already answers to the person's name there, and can be given the yes.
    there = _within(lambda: _member_count(t, room) == 1 and t.api("POST", f"/v1/chat/{room}/messages", {"body": "me too"})[0] == 200, WAIT)
    ctx.step("yes:tablet_is_in", secs=there)
    if there is None:
        raise MeshError("the second device never got into the new room: proves nothing about the yes")
    a.api("POST", f"/v1/communities/{room}/members", {"key_id": b.person})
    wait_for("bob to hold the invitation", lambda: _invited(b, room), WAIT, every=0.5)
    st, ans = b.api("POST", f"/v1/self/invites/{room}/accept", {})
    secs = _within(lambda: _member_count(a, room) == 2 and _member_count(b, room) == 2, WAIT)
    ctx.step("yes:second_room", proves="the friend said yes and is in", accept=st, secs=secs, counts={x.name: _member_count(x, room) for x in (a, b, t)})
    if secs is None:
        ctx.step.fail("yes:NOT", "the friend said yes and is never let in: the yes went to the other device of whoever asked",
                      [t, a, b], r"envelope|no longer holds|pass_on|let in|WARN")
    elif linked is None:
        ctx.step.skip("yes:tablet_link", "the friend had no link to the second device, so the yes could not go there")
    elif _read_by(ctx, "yes:after", room, b, "the second room", [a, t]):
        ctx.step.fail("yes:after_NOT", "the friend is in, and not every device reads them", [a, t, b], r"epoch|grant|WARN")


def _asks_in(ctx: Ctx, frm: Node, to: Node, on: List[Node], name: str, secs: float) -> Dict[str, Optional[float]]:
    """`frm` founds a room and invites `to`'s person: on which of their devices does the invitation show?"""
    st, made = frm.api("POST", "/v1/communities", {"name": name, "private": True})
    room = (made or {}).get("community_id")
    st, ans = frm.api("POST", f"/v1/communities/{room}/members", {"key_id": to.person})
    t0, got = time.monotonic(), {x.name: None for x in on}
    while time.monotonic() - t0 < secs and None in got.values():
        for x in on:
            if got[x.name] is None and _invited(x, room):
                got[x.name] = round(time.monotonic() - t0, 1)
        time.sleep(1)
    ctx.step(f"block:invited:{name}", status=st, shown_after=got)
    return got


def stage_block_all_devices(ctx: Ctx) -> None:
    n = ctx.mesh.nodes
    a, b, t = n["alice"], n["bob"], n["tablet"]
    _know(a, b)
    add_device_lean(ctx, a, t)
    if None in _asks_in(ctx, b, a, [a, t], "before", WAIT).values():
        raise MeshError("an invitation did not show on both devices before the block, so this run proves nothing")
    st, ans = a.api("PUT", f"/v1/federation/peers/{b.person}/trust", {"trust": "blocked", "refuse": True})
    ctx.step("block:made", on=a.name, status=st, answer=str(ans)[:200])
    time.sleep(30)
    shown = [k for k, v in _asks_in(ctx, b, a, [a, t], "while blocked", QUIET).items() if v is not None]
    if shown:
        ctx.step.fail("block:NOT", f"blocked on one device, and the invitation still shows on: {', '.join(shown)}", [t, a],
                      r"refus|block|invit")
    st, ans = t.api("PUT", f"/v1/federation/peers/{b.person}/trust", {"trust": "trusted"})
    ctx.step("block:ended", on=t.name, status=st, answer=str(ans)[:200])
    time.sleep(30)
    missing = [k for k, v in _asks_in(ctx, b, a, [a, t], "after the end", WAIT).items() if v is None]
    if missing:
        ctx.step.fail("block:end_NOT", f"the block was ended on the other device, and the invitation does not show on: {', '.join(missing)}",
                      [a, t], r"refus|block|invit")


def stage_device_given_away(ctx: Ctx) -> None:
    n = ctx.mesh.nodes
    a, b, c, t = n["alice"], n["bob"], n["carol"], n["tablet"]
    _know(a, b, c)
    add_device_lean(ctx, a, t)
    room = found_room(ctx, "given", [a, b, c])
    _premise(_read_by(ctx, "given:before", room, c, "while it is alice's", [a, b, t]), "given")
    _start_over(ctx, t, "given")
    add_device_lean(ctx, b, t)
    ctx.step("given:is_bobs", person_is_bob=t.whoami() == b.person)
    left = _read_by(ctx, "given:after", room, c, "now it is bob's", [a, b, t])
    wrote = _read_by(ctx, "given:writes", room, t, "bob, from the tablet", [a, b, c]) if "tablet" not in left else ["not asked"]
    if left or wrote:
        ctx.step.fail("given:NOT", "a device went from one member of a private room to another, and that room does not work on it",
                      [t, b, a], r"binding|occurrence|device list|grant|WARN")


def stage_device_signs_stop(ctx: Ctx) -> None:
    a, t = ctx.mesh.nodes["alice"], ctx.mesh.nodes["tablet"]
    add_device_lean(ctx, a, t)
    said = {}
    for x in (a, t):
        st, ans = x.api("POST", "/v1/self/emergency-shutdown/compose", {"reason": "a try"})
        said[x.name] = (st, (ans or {}).get("reason_id") if isinstance(ans, dict) else None)
        ctx.step(f"stop:{x.name}", proves="a device of the owner's signs the stop (the order is made, and sent nowhere)", status=st,
                 reason=said[x.name][1], signer=str((ans or {}).get("command", ans))[:160])
    if said[a.name][0] != 200:
        raise MeshError(f"the first device does not sign the stop either: {said}")
    if said[t.name][0] != 200:
        ctx.step.fail("stop:NOT", "the device added by code cannot sign the owner's stop", [t], r"signer|emergency|WARN")


def _nodes(x: Node) -> int:
    return len((x.api("GET", "/v1/self/contact-code")[1] or {}).get("available_nodes") or [])


def _note_reaches(a: Node, b: Node, word: str, secs: float = WAIT) -> Optional[float]:
    a.api("POST", "/v1/notes", {"body": word})
    return _within(lambda: word in str(b.api("GET", "/v1/notes")[1]), secs)


def stage_start_over_again(ctx: Ctx) -> None:
    a, t = ctx.mesh.nodes["alice"], ctx.mesh.nodes["tablet"]
    add_device_lean(ctx, a, t)
    before = (_note_reaches(a, t, "first to tablet"), _note_reaches(t, a, "tablet to first"))
    ctx.step("again:before", first_to_tablet=before[0], tablet_to_first=before[1])
    if None in before:
        raise MeshError("the two devices did not read each other's notes before, so this run proves nothing")
    person = a.person
    _start_over(ctx, a, "again")
    a.claim()
    met = _within(lambda: _nodes(a) == 2 and _nodes(t) == 2, 180, every=2)
    ctx.step("again:lists", proves="each is on the other's list again", same_person=a.person == person, secs=met,
             lists={x.name: _nodes(x) for x in (a, t)})
    there, back = _note_reaches(t, a, "after, from the tablet"), _note_reaches(a, t, "after, from the first")
    old = "tablet to first" in str(a.api("GET", "/v1/notes")[1])
    ctx.step("again:notes", tablet_to_first=there, first_to_tablet=back, old_notes_are_back=old)
    if None in (met, there, back) or not old:
        ctx.step.fail("again:NOT", "after Start over and a new claim by the same person their two devices do not find each other",
                      [a, t], r"owner|binding|claim|device list|refus|WARN")


def stage_removed_writes_on(ctx: Ctx) -> None:
    n = ctx.mesh.nodes
    a, b, c, d, hub = n["alice"], n["bob"], n["carol"], n["dave"], n["canonical"]
    _know(a, b, c, d)
    room = found_room(ctx, "removed", [a, b, c, d])
    _premise(_read_by(ctx, "removed:before", room, d, "dave, while a member", [a, b, c]), "removed")
    d.stop()
    st, ans = a.api("DELETE", f"/v1/communities/{room}/members/{_key_of(a, room, d.person)}")

    def out() -> bool:
        voice_pending(ctx, "removed", room, [b, c])
        return all(_member_count(x, room) == 3 for x in (a, b, c))

    secs = _within(out, WAIT)
    ctx.step("removed:taken_off", status=st, answer=str(ans)[:160], secs=secs)
    if secs is None:
        raise MeshError("the removal did not conclude, so this run proves nothing")
    for x in (a, b, c, hub):
        x.stop()
    d.start()
    st, ans = d.say(room, "dave, after the removal", 0)
    ctx.step("removed:writes_on", proves="with nobody to tell them, the removed person's device takes what they write", status=st)
    if st not in (200, 201):
        raise MeshError(f"the removed person's device did not take the message: {st} {str(ans)[:160]}")
    item = (ans or {}).get("attestation_id")
    for x in (hub, a, b, c):
        x.start()
    # Held is not shown: the log says that a node took the row, whatever its list shows.
    came = _within(lambda: all(_took(x, item) for x in (a, b, c)), WAIT)
    ctx.step("removed:came", proves="what the removed person's device wrote reached everybody who is in the room", secs=came)
    told = _within(lambda: d.api("GET", f"/v1/chat/{room}/messages")[0] == 404, WAIT)
    ctx.step("removed:is_told", proves="the removed person's device learns of it", secs=told)
    shown: Dict[str, Any] = {}
    t0 = time.monotonic()
    while time.monotonic() - t0 < QUIET:
        for x in (a, b, c):
            # A message that can't be read is listed as well, without its text.
            hit = [m for m in x.messages(room) if item in str(m) or "dave, after the removal" in str(m)]
            if hit and x.name not in shown:
                shown[x.name] = {"secs": round(time.monotonic() - t0, 1), "readable": "dave, after the removal" in str(hit)}
        time.sleep(2)
    lost = [x.name for x in (a, b, c) if "dave, while a member" not in str(x.messages(room))]
    ctx.step("removed:shown", proves="what was written after the removal is shown to nobody, what came before it stays", shown=shown, lost=lost)
    if shown or lost:
        ctx.step.fail("removed:NOT", "a message written after the removal is shown, or one from before is gone", [a, b, c],
                      r"remov|content_out|roster|WARN")
    elif came is None:
        raise MeshError("what was written after the removal reached nobody, so this run does not prove that it would be hidden")


def stage_config_beside_node(ctx: Ctx) -> None:
    a = ctx.mesh.nodes["alice"]
    cmd = [str(a.binary), "config", "get", "transport.port_mapping", "--home", str(a.home), *a.key_args()]
    got = subprocess.run(cmd, capture_output=True, text=True, timeout=120, env={**os.environ, **a.env})
    said = (got.stdout + got.stderr).strip()
    st, _ = a.api("GET", "/v1/auth/me")
    ctx.step("config:beside", proves="the command answers, or says why not, and the node goes on", exit=got.returncode, said=said[-400:], node=st)
    plain = got.returncode == 0 or "running" in said.lower()
    if not plain or "panicked" in said or st != 200:
        ctx.step.fail("config:NOT", "`config get` beside a running node neither answers nor says that the node is running", [a], r"lock|store|WARN")


STAGES = {
    "device_writes_alone": stage_device_writes_alone,
    "yes_reaches_all": stage_yes_reaches_all,
    "block_all_devices": stage_block_all_devices,
    "device_given_away": stage_device_given_away,
    "device_signs_stop": stage_device_signs_stop,
    "start_over_again": stage_start_over_again,
    "removed_writes_on": stage_removed_writes_on,
    "config_beside_node": stage_config_beside_node,
}
_HUB = {"id": "canonical", "canonical": True, "claim": True}
TOPOLOGIES = {
    "own-devices": {"nodes": [_HUB, {"id": "alice"}, {"id": "bob"}, {"id": "carol"}, {"id": "tablet", "claim": False}]},
    "own-two-people": {"nodes": [_HUB, {"id": "alice"}, {"id": "bob"}, {"id": "tablet", "claim": False}]},
    "own-two-devices": {"nodes": [_HUB, {"id": "alice"}, {"id": "tablet", "claim": False}]},
    "four-in-a-room": {"nodes": [_HUB, {"id": "alice"}, {"id": "bob"}, {"id": "carol"}, {"id": "dave"}]},
}
_WHERE = {
    "device_writes_alone": "own-devices",
    "yes_reaches_all": "own-two-people",
    "block_all_devices": "own-two-people",
    "device_given_away": "own-devices",
    "device_signs_stop": "own-two-devices",
    "start_over_again": "own-two-devices",
    "removed_writes_on": "four-in-a-room",
    "config_beside_node": "own-two-devices",
}
SCENARIOS = {k: (where, ["boot", "claim", k]) for k, where in _WHERE.items()}
PLANS = {
    "device_writes_alone": "a person's first device is off and somebody leaves the group: the other device still writes",
    "yes_reaches_all": "a friend's yes reaches the other device than the one that asked, and they are let in",
    "block_all_devices": "a block made on one device holds on the person's other device, and its end too",
    "device_given_away": "a device goes from one member of a private room to another",
    "device_signs_stop": "a device added by code signs the owner's stop",
    "start_over_again": "a device is started over and claimed again by the same person: the two find each other",
    "removed_writes_on": "somebody removed while their device was off writes on: nobody is shown it",
    "config_beside_node": "`config get` beside a running node",
}
