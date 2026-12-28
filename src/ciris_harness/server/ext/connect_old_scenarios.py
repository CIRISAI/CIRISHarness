"""0.7.7: an HONEST person on 0.7.6 adds somebody on 0.7.7. Does the invitation
become proven to be from them, and when?

Bob runs 0.7.6; everybody else runs the new program. Start it with
`--binary <mixed.sh>` and OLD_NODES=bob OLD_BIN=... NEW_BIN=... MIXED_LOG=...
Nobody here lies: `inviter_proven: null` is recorded, never a failure by itself.

What proves it at the receiver is Bob's rows (his node's key, and whose node it
is). A 0.7.6 add sends them sealed, twice at most, and only where the contact's
key is here by then. So there are two cases, and both are shown:

- the add went well: the rows arrive beside the invitation;
- the add was LOST: Bob added somebody whose key could not be found yet, his node
  gave up, and he opened the chat later. Only the invitation arrives. This is what
  a slow phone does; here the other person announces after Bob's node gave up.

`connect_from_old` (Bob is not updated):
- a: Bob, not announced, adds Alice and opens a chat. Alice never adds him.
- b: the add was lost; Carol then adds Bob by his code.
- c: Bob announces, then adds Frank, who never adds him. And Dora, whose add was
  lost before he announced: she never adds him either.

`connect_from_old_updated`:
- e: the add was lost; Erin accepts by hand while it is unproven, then Bob updates.
- d: the add was lost; Bob updates, and Dave does nothing.

A FAIL is: an honest Bob who is not proven in b, c, d or e, neither by itself nor
after he opens the chat again (in c and d); or one who reads `false`. The last
step, `connect_old:answers`, holds the five answers in one place.

The receivers announce: a 0.7.6 node finds no key of a stranger who did not, and no
invitation leaves. A lost add takes Bob's node up to eight minutes to give up on.
"""
from __future__ import annotations

import os
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from ciris_harness.server.mesh import MeshError, Node, wait_for
from ciris_harness.server.scenarios import Ctx

LINES = r"connect request|proven|contacts: |an invitation arrived|carried row|envelope read kind=rows"
SAYS = ("inviter_proven", "claims_to_be", "chat_with")
# The add of 0.7.6 asks six times over two minutes, and each ask may wait half a
# minute on a dial that finds no way.
GIVES_UP = 480.0
WATCH = 180.0


def _the_old_one(ctx: Ctx) -> Node:
    """Bob, who must really run the old program."""
    if "bob" not in os.environ.get("OLD_NODES", "").split() or not Path(os.environ.get("NEW_BIN", "")).is_file():
        raise MeshError("run this with --binary mixed.sh, OLD_NODES=bob, OLD_BIN, NEW_BIN and MIXED_LOG set")
    return ctx.mesh.nodes["bob"]


def _keep(ctx: Ctx, which: str, **what: Any) -> None:
    ctx.values.setdefault("old_answers", {}).setdefault(which, {}).update(what)


def _code(n: Node) -> str:
    return n.must("GET", "/v1/self/contact-code")["code"]


def _announce(ctx: Ctx, n: Node, why: str) -> None:
    st, body = n.api("POST", "/v1/federation/announce", {})
    ctx.step(f"connect_old:announce:{n.name}", proves=why, status=st)
    if st not in (200, 201):
        raise MeshError(f"announce {st}: {body}")


def _adds(ctx: Ctx, tag: str, n: Node, other: Node) -> None:
    st, body = n.api("POST", "/v1/contacts", {"key_id": _code(other)}, timeout=90)
    ctx.step(f"{tag}:add", proves=f"{n.name} adds {other.name} by {other.name}'s code", status=st)
    if st not in (200, 201):
        ctx.step.fail(f"{tag}:add_NOT", "the add by code was refused", [n], r"contact|code", seen=str(body)[:300])
        raise MeshError(f"add {st}")


def _opens(ctx: Ctx, tag: str, b: Node, a: Node, wait: float = 240.0) -> str:
    """`b` opens a chat with `a`, and presses again until an invitation leaves."""
    t0 = time.monotonic()
    pressed = 0
    while True:
        st, v = b.api("POST", "/v1/chat", {"key_id": a.person}, timeout=90)
        v = v if isinstance(v, dict) else {}
        pressed += 1
        if v.get("community_id") and v.get("invitation_id"):
            ctx.step(f"{tag}:open", proves=f"{b.name}'s invitation to {a.name} left", room=v["community_id"], pressed=pressed,
                     secs=round(time.monotonic() - t0, 1))
            return v["community_id"]
        if time.monotonic() - t0 > wait:
            ctx.step.fail(f"{tag}:open_NOT", "no invitation ever left, so this stage shows nothing", [b, a],
                          r"chat|invit|binding|fetch|contacts: ", status=st, seen=str(v)[:400])
            raise MeshError(f"no invitation: {st} {str(v)[:200]}")
        time.sleep(5)


def _listed(n: Node, room: str) -> Optional[Dict[str, Any]]:
    """The invitation into `room` as `n`'s list has it."""
    st, body = n.api("GET", "/v1/self/invites")
    rows = (body or {}).get("invites") if st == 200 and isinstance(body, dict) else None
    return next((i for i in (rows or []) if i.get("group_id") == room), None)


def _arrives(ctx: Ctx, tag: str, a: Node, b: Node, room: str) -> None:
    try:
        first = wait_for(f"{a.name} to hold {b.name}'s invitation", lambda: _listed(a, room),
                         max(ctx.args.arrive_wait, 120), every=0.5)
    except MeshError:
        ctx.step.fail(f"{tag}:arrived_NOT", "the invitation never arrived", [a, b], LINES)
        raise
    ctx.step(f"{tag}:arrived", proves=f"what {a.name}'s list says the moment it is there", entry=first)


def _rows_sent(b: Node, a: Node) -> int:
    """How often Bob's log says his rows for `a` were sealed and sent (both
    programs say it in the same words)."""
    return len(b.grep(rf"contact rows for {re.escape(a.person)}: \d+ row statement\(s\) sealed"))


def _watch(ctx: Ctx, tag: str, a: Node, b: Node, room: str, secs: float, proves: str) -> Optional[float]:
    """`a`'s list for `secs`, or until the invitation is proven: every change of
    what it says, the entry as it was last, and the seconds it took."""
    t0 = time.monotonic()
    changes: List[Dict[str, Any]] = []
    last: Dict[str, Any] = {}
    took: Optional[float] = None
    while took is None and time.monotonic() - t0 < secs:
        entry = _listed(a, room)
        if entry is not None:
            said = {k: entry.get(k, "absent") for k in SAYS}
            if not changes or {k: changes[-1][k] for k in SAYS} != said:
                changes.append({"at_s": round(time.monotonic() - t0, 1), **said})
            last = entry
            if entry.get("inviter_proven") is True:
                took = round(time.monotonic() - t0, 1)
                break
        time.sleep(1)
    ctx.step(tag, proves=proves, proven_after_s=took, watched_s=round(time.monotonic() - t0, 1), changes=changes, entry=last,
             bobs_rows_sent=_rows_sent(b, a), log=[x[-260:] for x in a.grep(r"NOT proven|is proven")[-3:]])
    if last.get("inviter_proven") is False:
        ctx.step.fail(f"{tag}:false", f"an honest {b.name} reads as NOT the one it is from", [a, b], LINES, entry=last)
    return took


# ── a ───────────────────────────────────────────────────────────────────────


def stage_old_a(ctx: Ctx) -> None:
    b, a = _the_old_one(ctx), ctx.mesh.nodes["alice"]
    b.node_code()
    _announce(ctx, a, "Alice can be found; Bob is NOT announced")
    time.sleep(10)
    _adds(ctx, "connect_old_a", b, a)
    room = _opens(ctx, "connect_old_a", b, a)
    _arrives(ctx, "connect_old_a", a, b, room)
    took = _watch(ctx, "connect_old_a:watch", a, b, room, WATCH, "a: Bob on 0.7.6, not announced; Alice never adds him")
    _keep(ctx, "a", proven=took is not None, after_s=took, bobs_rows_sent=_rows_sent(b, a))


# ── the add that was lost ───────────────────────────────────────────────────


def _lost(ctx: Ctx, names: List[str]) -> None:
    """Bob adds each of `names` while nobody can find their key, his node gives
    up, they announce, and he opens a chat with each."""
    b = _the_old_one(ctx)
    b.node_code()
    people = [ctx.mesh.nodes[n] for n in names]
    for a in people:
        _adds(ctx, f"connect_old_lost:{a.name}", b, a)
    t0 = time.monotonic()

    def gave_up() -> bool:
        return all(b.grep(rf"contact's rows.*{re.escape(a.person)}.*attempt=6\b") for a in people)

    try:
        wait_for("Bob's node to give up on the adds", gave_up, GIVES_UP, every=3)
    except MeshError:
        ctx.step("connect_old_lost:still_asking", note="the sixth ask is not in the log; it goes on after the wait",
                 log=[x[-300:] for x in b.grep(r"contacts: ")[-6:]])
    # It tries to send once more, three seconds after the last ask.
    time.sleep(12)
    ctx.step("connect_old_lost:gave_up", proves="Bob's node gave up on sending his rows; nobody's key was to be found",
             secs=round(time.monotonic() - t0, 1), bobs_rows_sent={a.name: _rows_sent(b, a) for a in people})
    for a in people:
        _announce(ctx, a, f"{a.name} can be found from now on")
    time.sleep(10)
    for a in people:
        tag = f"connect_old_lost:{a.name}"
        room = _opens(ctx, tag, b, a)
        ctx.values.setdefault("old_rooms", {})[a.name] = room
        _arrives(ctx, tag, a, b, room)
    for a in people:
        took = _watch(ctx, f"connect_old_lost:{a.name}:watch", a, b, ctx.values["old_rooms"][a.name], 45,
                      "only the invitation arrived: is it proven all the same?")
        _keep(ctx, f"a_lost:{a.name}", proven=took is not None, after_s=took, bobs_rows_sent=_rows_sent(b, a))


def stage_old_lost(ctx: Ctx) -> None:
    _lost(ctx, ["carol", "dora"])


def stage_old_lost_before_update(ctx: Ctx) -> None:
    _lost(ctx, ["dave", "erin"])


def _proven_now(n: Node, room: str) -> bool:
    return (_listed(n, room) or {}).get("inviter_proven") is True


# ── b ───────────────────────────────────────────────────────────────────────


def stage_old_b(ctx: Ctx) -> None:
    b, a = _the_old_one(ctx), ctx.mesh.nodes["carol"]
    room = ctx.values["old_rooms"]["carol"]
    before = _listed(a, room) or {}
    if before.get("inviter_proven") is True:
        ctx.step("connect_old_b:already", note="it was proven before Carol added Bob: this run does not show b", entry=before)
        _keep(ctx, "b", proven=True, already=True)
        return
    _adds(ctx, "connect_old_b", a, b)
    took = _watch(ctx, "connect_old_b:watch", a, b, room, WATCH, "b: Carol adds Bob; the SAME waiting invitation")
    after = _listed(a, room) or {}
    _keep(ctx, "b", proven=took is not None, after_s=took, same_invitation=before.get("proposed_at") == after.get("proposed_at"))
    if took is None:
        ctx.step.fail("connect_old_b:proven_NOT", "Carol added Bob by his code and his invitation is still not proven",
                      [a, b], LINES, entry=after)


# ── c ───────────────────────────────────────────────────────────────────────


def stage_old_c(ctx: Ctx) -> None:
    b, a, d = _the_old_one(ctx), ctx.mesh.nodes["frank"], ctx.mesh.nodes["dora"]
    room_d = ctx.values["old_rooms"]["dora"]
    waited = not _proven_now(d, room_d)
    _announce(ctx, a, "Frank can be found")
    _announce(ctx, b, "c: Bob, on 0.7.6, is announced from now on")
    time.sleep(10)
    _adds(ctx, "connect_old_c", b, a)
    room = _opens(ctx, "connect_old_c", b, a)
    _arrives(ctx, "connect_old_c", a, b, room)
    took = _watch(ctx, "connect_old_c:watch", a, b, room, WATCH, "c: Bob announced; Frank never adds him")
    _keep(ctx, "c", proven=took is not None, after_s=took, bobs_rows_sent=_rows_sent(b, a))
    if took is None:
        ctx.step.fail("connect_old_c:proven_NOT", "Bob is announced and his invitation is never proven", [a, b], LINES)
    if not waited:
        ctx.step("connect_old_c_lost:already", note="Dora's was proven before Bob announced: this run does not show it")
        _keep(ctx, "c_lost", proven=True, already=True)
        return
    took = _watch(ctx, "connect_old_c_lost:watch", d, b, room_d, WATCH,
                  "c, the add was lost: Bob's rows are to be had since he announced; does Dora's node come by them?")
    by_itself = took is not None
    if not by_itself:
        _opens(ctx, "connect_old_c_lost:again", b, d)
        took = _watch(ctx, "connect_old_c_lost:again:watch", d, b, room_d, 90, "Bob opens the chat again, still on 0.7.6")
    _keep(ctx, "c_lost", proven=took is not None, by_itself=by_itself, after_s=took, bobs_rows_sent=_rows_sent(b, d))
    if took is None:
        ctx.step.fail("connect_old_c_lost:proven_NOT", "Bob's rows are public, and Dora's node never asks for them: an honest "
                      "Bob stays unproven until she adds him", [d, b], LINES, entry=_listed(d, room_d))


# ── e, first half ───────────────────────────────────────────────────────────


def _room(n: Node, room: str) -> Dict[str, Any]:
    st, v = n.api("GET", f"/v1/communities/{room}")
    row = v if isinstance(v, dict) and "community_id" in v else ((v or {}).get("data") or {})
    return row if st == 200 else {}


def _their_chat(ctx: Ctx, tag: str, a: Node, b: Node, room: str, secs: float, proves: str) -> Optional[float]:
    """Seconds until `room` reads as `a`'s chat with `b`."""
    t0 = time.monotonic()
    changes: List[Dict[str, Any]] = []
    took: Optional[float] = None
    while took is None and time.monotonic() - t0 < secs:
        row = _room(a, room)
        said = {k: row.get(k, "absent") for k in ("member_count", "is_pair_room", "chat_with")}
        if not changes or {k: changes[-1][k] for k in said} != said:
            changes.append({"at_s": round(time.monotonic() - t0, 1), **said})
        if row.get("chat_with") == b.person:
            took = round(time.monotonic() - t0, 1)
            break
        time.sleep(1)
    ctx.step(tag, proves=proves, chat_with_bob_after_s=took, watched_s=round(time.monotonic() - t0, 1), changes=changes,
             log=[x[-260:] for x in a.grep(r"accepted earlier|NOT proven")[-3:]])
    return took


def stage_old_e_accept(ctx: Ctx) -> None:
    b, a = _the_old_one(ctx), ctx.mesh.nodes["erin"]
    room = ctx.values["old_rooms"]["erin"]
    entry = _listed(a, room) or {}
    st, body = a.api("POST", f"/v1/self/invites/{room}/accept", {})
    ctx.step("connect_old_e:accept", proves="Erin says yes by hand", status=st, inviter_proven=entry.get("inviter_proven", "absent"))
    if st not in (200, 201, 202):
        ctx.step.fail("connect_old_e:accept_NOT", "an unproven invitation could not be accepted by hand", [a], LINES,
                      seen=str(body)[:300])
        return
    took = _their_chat(ctx, "connect_old_e:before_update", a, b, room, WATCH,
                       "e: accepted while unproven; does the room become the chat with Bob while he is still on 0.7.6?")
    _keep(ctx, "e", was_proven=entry.get("inviter_proven"), before_update=took is not None, after_s=took)


# ── the update, d, and e's second half ──────────────────────────────────────


def stage_old_updated(ctx: Ctx) -> None:
    b, d = _the_old_one(ctx), ctx.mesh.nodes["dave"]
    room = ctx.values["old_rooms"]["dave"]
    before = _listed(d, room) or {}
    was = b.identity()
    code = b.stop()
    b.binary = Path(os.environ["NEW_BIN"]).resolve()
    secs = b.start(health_timeout=ctx.args.ready_wait)
    same = b.identity() == was
    st, _ = b.api("GET", "/v1/auth/me")
    if st != 200:
        b.login()
    ctx.step("connect_old:updated", proves="Bob's node runs the new program on the same home", exit_code=code, start_secs=secs,
             same_identity=same, session_kept=st == 200)
    if not same:
        ctx.step.fail("connect_old:updated_NOT", "the update changed who Bob's node is", [b], r"identity|key|seed")
        raise MeshError("another identity after the update")

    if before.get("inviter_proven") is True:
        ctx.step("connect_old_d:already", note="it was proven before the update: this run does not show d", entry=before)
        _keep(ctx, "d", proven=True, already=True)
        return
    took = _watch(ctx, "connect_old_d:watch", d, b, room, 240, "d: Bob updated and nobody pressed anything")
    by_itself = took is not None
    if not by_itself:
        _opens(ctx, "connect_old_d:again", b, d)
        took = _watch(ctx, "connect_old_d:again:watch", d, b, room, WATCH, "Bob opens the chat again on the new program")
    _keep(ctx, "d", proven=took is not None, by_itself=by_itself, after_s=took, bobs_rows_sent=_rows_sent(b, d))
    if took is None:
        ctx.step.fail("connect_old_d:proven_NOT", "Bob updated and opened the chat again, and is still not proven", [d, b],
                      LINES, entry=_listed(d, room))


def stage_old_e_updated(ctx: Ctx) -> None:
    b, a = _the_old_one(ctx), ctx.mesh.nodes["erin"]
    if "e" not in ctx.values.get("old_answers", {}):
        return  # her yes was refused, and that is said already
    took = _their_chat(ctx, "connect_old_e:after_update", a, b, ctx.values["old_rooms"]["erin"], WATCH,
                       "e: after Bob's update the room is Erin's chat with him")
    _keep(ctx, "e", after_update=took is not None)
    if took is None:
        ctx.step.fail("connect_old_e:chat_NOT", "a room accepted from an honest Bob never becomes the chat with him", [a, b],
                      LINES + r"|binding|accepted earlier")


def stage_old_answers(ctx: Ctx) -> None:
    ctx.step("connect_old:answers", proves="the answers of this run in one place", **ctx.values.get("old_answers", {}))


STAGES = {
    "old_a": stage_old_a,
    "old_lost": stage_old_lost,
    "old_b": stage_old_b,
    "old_c": stage_old_c,
    "old_lost_before_update": stage_old_lost_before_update,
    "old_e_accept": stage_old_e_accept,
    "old_updated": stage_old_updated,
    "old_e_updated": stage_old_e_updated,
    "old_answers": stage_old_answers,
}


def _people(*names: str) -> Dict[str, Any]:
    """Phones: nobody can dial another, all are linked through the canonical."""
    return {"nodes": [{"id": "canonical", "canonical": True, "claim": True}, *({"id": n, "hidden": True} for n in names)]}


TOPOLOGIES = {
    "old-and-four": _people("alice", "bob", "carol", "dora", "frank"),
    "old-and-two": _people("bob", "dave", "erin"),
}

SCENARIOS = {
    "connect_from_old": ("old-and-four", ["boot", "claim", "old_a", "old_lost", "old_b", "old_c", "old_answers"]),
    "connect_from_old_updated": ("old-and-two", ["boot", "claim", "old_lost_before_update", "old_e_accept", "old_updated",
                                                 "old_e_updated", "old_answers"]),
}

PLANS = {
    "old_a": "a: Bob on 0.7.6, not announced, adds Alice and opens a chat; she never adds him; is he proven, and when",
    "old_lost": "Bob adds Carol and Dora while nobody can find their key; his node gives up; they announce; he opens the chats",
    "old_b": "b: Carol adds Bob by his code; the same waiting invitation must become proven",
    "old_c": "c: Bob announces; Frank never adds him and must read him as proven; so must Dora, whose add was lost",
    "old_lost_before_update": "the same lost add, for Dave and Erin",
    "old_e_accept": "e: Erin accepts by hand while it is unproven; does the room become her chat with Bob",
    "old_updated": "d: Bob's node is updated on the same home; Dave's waiting invitation must become proven, by itself or "
                   "when Bob opens the chat again",
    "old_e_updated": "e: after the update the room is Erin's chat with Bob",
    "old_answers": "the answers in one place",
}
