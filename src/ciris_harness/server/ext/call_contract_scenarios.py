"""What a node SAYS about a call: the words an app is written against.

`call` and its relatives prove that a ring is listed, that an answer lands in
the ringing call and that frames cross. An app does not poll for those: it
listens. It reads how a ring ENDED on `GET /v1/calls/events`, that a call is
live in a room it is not in on that stream and on `GET /v1/communities`, and
that a link dropped and came back on its call socket. These stages hold a
scripted owner on each node to those words. Two people, a pair room, no media.

- `call_ring_answered`: the ring comes on the callee's event stream naming
  the caller's call id; the answer ends it `answered`; each call socket says
  `leg_up` for the other's node.
- `call_ring_declined`: the decline ends the ring `declined` on the callee's
  stream. (`call` already proves the caller's socket hears the decline.)
- `call_ring_cancelled`: the caller leaves before an answer: the ring ends
  `cancelled`.
- `call_ring_timeout`: nobody answers: the ring ends `timeout`, and the
  caller's socket says `call_ended {ended: no_answer}`.
- `call_join_live`: a call opened with no ring. The other node's room list
  says it is live, not joined here, and who opened it; it did not ring; its
  stream's last word on the room is `call_live`; pressing call joins THAT
  call (`attendee_joined` on the opener's socket, `joined_here` on the list);
  once the two are linked both leave, and the stream says `call_over`. It
  never rang, asked again at the end.
- `call_live_minute`: 70 s into a call that goes on, what the other node's
  list and stream say of it, and that pressing call still joins it. A node
  that stops listing a live call is CIRISServer#1019, a known red: the step
  reports what it read and fails only under `--include-known-red`.
- `call_link_drops`: one node's process is stopped and continued. The other's
  call socket says `leg_down {cause: link_closed}` for it and, once it is
  back, `leg_up` again.
- `call_contract`: all seven on one pair, then the three it cannot make,
  each skipped by name with the reason (`call_contract_not_run`).

A wait that runs out is a failed step that names what was waited for and what
came instead. After every stage both people leave and the room stops being
live, so the next stage's call is a new one. No session or ticket is written:
a recorded event keeps its words and the last six characters of each key.
"""
from __future__ import annotations

import json
import signal
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

from ciris_harness.server.call_events import EventStream, StreamError
from ciris_harness.server.ext import call_split_scenarios as cs
from ciris_harness.server.ext.call_attendee_scenarios import _signal
from ciris_harness.server.mesh import MeshError, Node
from ciris_harness.server.scenarios import KNOWN_RED, Ctx, _people

#: How long the callee's stream may take to carry a ring.
RING_HEARD_S = 45.0
#: A ring nobody answers ends after 45 s on the node (CIRISServer 0.5.255); the wait has room over it.
RING_TIMEOUT_WAIT_S = 75.0
#: How long a stopped node stays stopped at most. On ciris-server 0.7.1 (edge 47.4.4) the other node said
#: `link_closed` 15 s after the stop, and `attendee_left {left: lost}` 5 s after that.
STOP_S = 45.0
#: How long after `leg_down` the node stays stopped, so a `lost` it says is on the record.
AFTER_DOWN_S = 8.0
#: How long a node that is not in a call lists it as live (ciris-server 0.7.1, `LIVE_WINDOW_MS`).
LIVE_WINDOW_S = 60.0

KNOWN_RED.setdefault(
    "CIRISServer#1019",
    "a node that is not in a call lists it as live only for the 60 s after it opened, though the call goes on")

NOT_RUN: Dict[str, str] = {
    "link_replaced": "nothing on two idle nodes makes edge replace a link, so no node here says `leg_down {cause: "
                     "replaced}`; putting that frame in front of an app needs a tap on its call socket, which "
                     "this package does not have yet (CIRISHarness#67)",
    "second_call": "needs a second keyed room between the same two people; these stages have one room",
    "second_device": "needs a second node of the same person, and these stages have two people with one node each; "
                     "`call_second_device`, `call_own_second_device` and `call_decline_one_device` run it, on a "
                     "node that has it (ciris-server 0.7.2)",
}


class _Not(Exception):
    """A step did not see what it names: the step's name, what that means, and what was seen instead."""

    def __init__(self, step: str, means: str, **seen: Any) -> None:
        super().__init__(means)
        self.step, self.means, self.seen = step, means, seen


def brief(e: Dict[str, Any]) -> Dict[str, Any]:
    """One socket event as a record keeps it: its words, and the last six characters of each key."""
    keep = ("type", "cause", "path", "up_for_ms", "ended", "left", "why", "member_linked", "state", "reason", "_t")
    out = {k: e[k] for k in keep if k in e}
    for k in ("node", "member"):
        if isinstance(e.get(k), str):
            out[k] = e[k][-6:]
    return out


def _said(sock: Any, since: int = 0) -> List[Dict[str, Any]]:
    """The socket's last words, without the frames every call starts with."""
    return [brief(e) for e in list(sock.events)[since:] if e.get("type") not in ("connecting", "video_allowed")][-8:]


def _stream(ctx: Ctx, n: Node) -> EventStream:
    """The node's event stream, opened once and kept: a later stage reads what an earlier one left on it."""
    streams = ctx.values.setdefault("call_streams", {})
    s = streams.get(n.name)
    if s is None or s.ended:
        try:
            s = EventStream(n.url, n.token)
        except StreamError as e:
            raise MeshError(f"{n.name}: {e}") from None
        streams[n.name] = s
    return s


def _stream_said(stream: EventStream, after: int = 0) -> List[Any]:
    return [(e["event"], (e["data"] or {}).get("why") if isinstance(e["data"], dict) else None)
            for e in stream.seen(after=after)][-10:]


def _wait(what: str, read: Callable[[], Any], timeout: float, step: str, every: float = 1.0, **seen: Any) -> Any:
    deadline = time.monotonic() + timeout
    while True:
        got = read()
        if got:
            return got
        if time.monotonic() >= deadline:
            raise _Not(step, f"waited {timeout:.0f} s for {what}", **seen)
        time.sleep(every)


def _on_socket(sock: Any, what: str, pred: Callable[[Dict[str, Any]], bool], timeout: float, step: str,
               since: int = 0) -> Tuple[Dict[str, Any], int]:
    """The first event from index `since` on that `pred` accepts, and its index."""
    deadline = time.monotonic() + timeout
    while True:
        events = list(sock.events)
        for i in range(since, len(events)):
            if pred(events[i]):
                return events[i], i
        if time.monotonic() >= deadline or not sock.alive:
            raise _Not(step, f"waited {timeout:.0f} s for {what} on the call socket"
                       + ("" if sock.alive else " (the socket closed)"), socket_said=_said(sock, since))
        time.sleep(0.1)


def _room_row(n: Node, room: str) -> Dict[str, Any]:
    st, body = n.api("GET", "/v1/communities")
    rows = body.get("communities") if isinstance(body, dict) else body
    row = next((r for r in rows or [] if isinstance(r, dict) and r.get("community_id") == room), None)
    if row is None:
        raise MeshError(f"{n.name}: GET /v1/communities ({st}) does not list the room")
    return row


def _room_call(n: Node, room: str) -> Optional[Dict[str, Any]]:
    """The room's `call` member on `GET /v1/communities`: what the room list knows of a live call."""
    call = _room_row(n, room).get("call")
    return call if isinstance(call, dict) else None


def _me(ctx: Ctx, n: Node, room: str, answer: Optional[Dict[str, Any]] = None) -> Dict[str, str]:
    """This person's key in the room and their node's key, as the call's frames name them."""
    known = ctx.values.setdefault("call_me", {}).setdefault(n.name, {})
    me = ((answer or {}).get("in_call") or {}).get("me") or {}
    for k in ("room_key", "node"):
        if me.get(k):
            known[k] = me[k]
    if not known.get("room_key"):
        known["room_key"] = _room_row(n, room).get("my_key_id") or ""
    return known


def _press(ctx: Ctx, n: Node, room: str, step: str, alert: Optional[str]) -> Tuple[Dict[str, Any], Any]:
    """Press call as a client does (the join, then the call socket held open): the answer and the socket."""
    st, j = cs._join(ctx, n, room, alert=alert)
    if st != 200 or not j.get("call_id"):
        raise _Not(step, f"{n.name}'s POST call answered {st}", body=str(j)[:240])
    sock = cs._socks(ctx).get(n.name)
    if sock is None:
        raise _Not(step, f"{n.name}'s call socket did not open")
    _me(ctx, n, room, j)
    return j, sock


def _settle(ctx: Ctx, a: Node, b: Node, room: str) -> None:
    """Both out of the call, their sockets closed, and the room no longer joined on either node."""
    for n in (b, a):
        cs._hang_up(ctx, n, room)
    deadline = time.monotonic() + 30
    while any((_room_call(n, room) or {}).get("joined_here") for n in (a, b)):
        if time.monotonic() >= deadline:
            ctx.step.fail("call_contract:settle_NOT", "30 s after both left, a node still says it is in the call",
                          [a, b], r"call: (joined|left)|live call")
            break
        time.sleep(1)
    time.sleep(2)


def _stage(name: str, body: Callable[[Ctx, Node, Node, str], Dict[str, Any]], proves: str) -> Callable[[Ctx], None]:
    def run(ctx: Ctx) -> None:
        room = ctx.values.get("room")
        if not room:
            raise MeshError(f"{name} follows a chat stage")
        a, b = _people(ctx, 2)
        cs.VIDEO["on"] = False
        t0 = time.monotonic()
        try:
            seen = body(ctx, a, b, room)
            ctx.step(name, proves=proves, secs=round(time.monotonic() - t0, 1), **seen)
        except _Not as e:
            ctx.step.fail(f"{e.step}_NOT", e.means, [a, b],
                          r"call: (joined|joining|left|ringing)|ringing over|LegUp|LegDown|live call", **e.seen)
        finally:
            _settle(ctx, a, b, room)
    run.__doc__ = proves
    return run


# ── a ring, and how it ends ─────────────────────────────────────────────────


def _ring(ctx: Ctx, a: Node, b: Node, room: str, tag: str) -> Tuple[Dict[str, Any], Any, EventStream, int, Dict[str, Any]]:
    """A opens with a ring; B's stream carries it. The answer, A's socket, B's stream, the mark, the ring."""
    sb = _stream(ctx, b)
    mark = sb.mark()
    t0 = time.monotonic()
    answer, sock = _press(ctx, a, room, f"{tag}:open", "ring")
    ring = sb.wait("call_ringing", lambda d: isinstance(d, dict) and d.get("room") == room, RING_HEARD_S, mark)
    ctx.values["call_ring_heard_s"] = round(time.monotonic() - t0, 1)
    if ring is None:
        raise _Not(f"{tag}:ring", f"the callee's event stream had no call_ringing {RING_HEARD_S:.0f} s after the "
                   "caller opened with alert=ring", stream_said=_stream_said(sb, mark))
    if (ring["data"] or {}).get("call_id") != answer.get("call_id"):
        raise _Not(f"{tag}:ring", "the ring names another call id than the caller's join answer")
    return answer, sock, sb, mark, ring


def _ring_end(stream: EventStream, room: str, why: str, timeout: float, after: int, tag: str) -> Dict[str, Any]:
    got = stream.wait("call_ring_ended", lambda d: isinstance(d, dict) and d.get("room") == room, timeout, after)
    if got is None:
        raise _Not(f"{tag}:ring_end", f"waited {timeout:.0f} s for call_ring_ended on the callee's stream",
                   stream_said=_stream_said(stream, after))
    said = (got["data"] or {}).get("why")
    if said != why:
        raise _Not(f"{tag}:ring_end", f"the ring ended `{said}`, not `{why}`", stream_said=_stream_said(stream, after))
    return got


def _ring_answered(ctx: Ctx, a: Node, b: Node, room: str) -> Dict[str, Any]:
    tag = "call_ring_answered"
    answer, sock_a, sb, mark, ring = _ring(ctx, a, b, room, tag)
    theirs, sock_b = _press(ctx, b, room, f"{tag}:answer", None)
    if theirs.get("call_id") != answer.get("call_id"):
        raise _Not(f"{tag}:answer", "the answer joined another call id than the one that rang")
    _ring_end(sb, room, "answered", 20.0, mark, tag)
    me_a, me_b = _me(ctx, a, room), _me(ctx, b, room)
    up_a, _ = _on_socket(sock_a, "leg_up for the callee's node",
                         lambda e: e.get("type") == "leg_up" and e.get("node") == me_b.get("node"), 30.0, f"{tag}:leg_up")
    up_b, _ = _on_socket(sock_b, "leg_up for the caller's node",
                         lambda e: e.get("type") == "leg_up" and e.get("node") == me_a.get("node"), 30.0, f"{tag}:leg_up")
    return {"ring_heard_s": ctx.values["call_ring_heard_s"], "ring_ended": "answered", "leg_up_paths": [up_a.get("path"), up_b.get("path")],
            "leg_up_names_member": up_a.get("member") == me_b.get("room_key")}


def _ring_declined(ctx: Ctx, a: Node, b: Node, room: str) -> Dict[str, Any]:
    tag = "call_ring_declined"
    _, sock_a, sb, mark, _ = _ring(ctx, a, b, room, tag)
    st, body = b.api("POST", f"/v1/chat/{room}/call/decline", {"reason": "declined"})
    if st != 200:
        raise _Not(f"{tag}:decline", f"the decline answered {st}", body=str(body)[:240])
    _ring_end(sb, room, "declined", 20.0, mark, tag)
    # Recorded, not judged here: `call` holds the caller's side.
    deadline = time.monotonic() + 20
    heard = None
    while heard is None and time.monotonic() < deadline:
        heard = next((e for e in list(sock_a.events) if "declined" in json.dumps(e)), None)
        time.sleep(0.2)
    return {"decline_status": st, "ring_ended": "declined", "caller_socket_heard": brief(heard) if heard else None}


def _ring_cancelled(ctx: Ctx, a: Node, b: Node, room: str) -> Dict[str, Any]:
    tag = "call_ring_cancelled"
    _, _, sb, mark, _ = _ring(ctx, a, b, room, tag)
    cs._hang_up(ctx, a, room)
    _ring_end(sb, room, "cancelled", 30.0, mark, tag)
    return {"ring_ended": "cancelled"}


def _ring_timeout(ctx: Ctx, a: Node, b: Node, room: str) -> Dict[str, Any]:
    tag = "call_ring_timeout"
    _, sock_a, sb, mark, ring = _ring(ctx, a, b, room, tag)
    ended = _ring_end(sb, room, "timeout", RING_TIMEOUT_WAIT_S, mark, tag)
    over, _ = _on_socket(sock_a, "call_ended on the caller's socket", lambda e: e.get("type") == "call_ended", 30.0,
                         f"{tag}:call_ended")
    if over.get("ended") != "no_answer":
        raise _Not(f"{tag}:call_ended", f"the caller's call ended `{over.get('ended')}`, not `no_answer`",
                   socket_said=_said(sock_a))
    return {"ring_ended": "timeout", "ring_lasted_s": round(ended["_t"] - ring["_t"]), "caller_call_ended": "no_answer"}


# ── a call already in progress ──────────────────────────────────────────────


def _stream_says_live(stream: EventStream, room: str) -> Optional[Dict[str, Any]]:
    """The data of the stream's last `call_live` for the room, or None when its last word is `call_over` or it has
    said neither."""
    last = next((e for e in reversed(stream.seen()) if e["event"] in ("call_live", "call_over")
                 and isinstance(e["data"], dict) and e["data"].get("room") == room), None)
    return last["data"] if last and last["event"] == "call_live" else None


def _listed_live(n: Node, room: str) -> Optional[Dict[str, Any]]:
    call = _room_call(n, room)
    return call if call and call.get("live") else None


def _never_rang(said: Any, room: str, mark: int, tag: str) -> None:
    """The stream has not said `call_ringing` for the room since `mark`, up to now."""
    rings = [e for e in said.seen("call_ringing", mark) if (e.get("data") or {}).get("room") == room]
    if rings:
        raise _Not(f"{tag}:no_ring", "a call opened with alert=open rang the other node",
                   rang_at_s=[e.get("_t") for e in rings], stream_said=_stream_said(said, mark))


def _join_live(ctx: Ctx, a: Node, b: Node, room: str) -> Dict[str, Any]:
    tag = "call_join_live"
    sb = _stream(ctx, b)
    mark = sb.mark()
    answer, sock_a = _press(ctx, a, room, f"{tag}:open", "open")
    t0 = time.monotonic()
    listed = _wait("the other node's GET /v1/communities to say the room's call is live",
                   lambda: _listed_live(b, room), 30.0, f"{tag}:listed")
    listed_s = round(time.monotonic() - t0, 1)
    me_a = _me(ctx, a, room)
    if listed.get("joined_here") is not False or listed.get("opened_by") != me_a.get("room_key"):
        raise _Not(f"{tag}:listed", "the room list must say joined_here false and opened_by the opener's room key",
                   listed={k: listed.get(k) for k in ("live", "joined_here", "people")},
                   opened_by_is_opener=listed.get("opened_by") == me_a.get("room_key"))
    _never_rang(sb, room, mark, tag)
    # The stream says a room's state when it CHANGES between the node's reads (every 5 s), so a call opened within
    # seconds of one that ended may bring no new `call_live`: what is asked is the stream's last word on the room.
    live = _wait("the other node's stream to say the room has a live call", lambda: _stream_says_live(sb, room), 30.0,
                 f"{tag}:stream_live", stream_said=_stream_said(sb, mark))
    theirs, sock_b = _press(ctx, b, room, f"{tag}:join", None)
    if theirs.get("call_id") != answer.get("call_id"):
        raise _Not(f"{tag}:join", "pressing call in a room with a live call opened a second call")
    me_b = _me(ctx, b, room)
    _on_socket(sock_a, "attendee_joined for the joiner",
               lambda e: e.get("type") == "attendee_joined" and e.get("member") == me_b.get("room_key"), 30.0,
               f"{tag}:attendee_joined")
    if (_room_call(b, room) or {}).get("joined_here") is not True:
        raise _Not(f"{tag}:joined_here", "after joining, the joiner's room list does not say joined_here")
    # Nobody leaves before the two are linked, as two people in a call are. Left 0.3 s after the join, the joiner
    # was gone before its leg came up on the opener's node: on ciris-server 0.7.1 that leg then counted a person
    # who had left, the opener "left a call others are still in", and the stream said `call_live` for the rest of
    # the minute (2026-12-18, one run of two). That is a leave before the link, and not what this stage asks.
    _on_socket(sock_a, "leg_up for the joiner's node",
               lambda e: e.get("type") == "leg_up" and e.get("node") == me_b.get("node"), 30.0, f"{tag}:leg_up")
    _on_socket(sock_b, "leg_up for the opener's node",
               lambda e: e.get("type") == "leg_up" and e.get("node") == me_a.get("node"), 30.0, f"{tag}:leg_up")
    for n in (b, a):
        cs._hang_up(ctx, n, room)
    _wait("the stream to say call_over after both left", lambda: _stream_says_live(sb, room) is None, 45.0,
          f"{tag}:call_over", stream_said=_stream_said(sb, mark))
    # Asked again at the end: a ring may come late, while the stage waits for the stream, joins or leaves.
    _never_rang(sb, room, mark, tag)
    return {"listed_live_after_s": listed_s, "listed_people": listed.get("people"), "stream_people": live.get("people"),
            "rang": False, "same_call": True, "call_over_after_both_left": True}


def _live_minute(ctx: Ctx, a: Node, b: Node, room: str) -> Dict[str, Any]:
    tag = "call_live_minute"
    sb = _stream(ctx, b)
    answer, _ = _press(ctx, a, room, f"{tag}:open", "open")
    _wait("the other node's list to say the call is live", lambda: _listed_live(b, room), 30.0, f"{tag}:listed")
    time.sleep(LIVE_WINDOW_S + 10.0)
    listed = _room_call(b, room)
    still = bool(listed and listed.get("live"))
    stream_live = _stream_says_live(sb, room) is not None
    # CIRISServer#1019: not run by default; with --include-known-red it fails while the node stops listing.
    ctx.step.known_red(f"{tag}:still_listed", "CIRISServer#1019",
                       lambda: (still, {"listed_live": still, "stream_says_live": stream_live}), [b], r"call|live")
    theirs, _ = _press(ctx, b, room, f"{tag}:join", None)
    if theirs.get("call_id") != answer.get("call_id"):
        raise _Not(f"{tag}:join", "the call was no longer listed, and pressing call opened a second call instead of "
                   "joining it", listed_live=still)
    return {"after_s": LIVE_WINDOW_S + 10.0, "listed_live": still, "stream_says_live": stream_live,
            "pressing_call_joined_the_same_call": True}


# ── a link that drops ───────────────────────────────────────────────────────


def _link_drops(ctx: Ctx, a: Node, b: Node, room: str) -> Dict[str, Any]:
    tag = "call_link_drops"
    if not hasattr(signal, "SIGSTOP"):
        raise _Not(f"{tag}:stop", "this stage stops a node's process, and this platform has no SIGSTOP")
    _, sock_a = _press(ctx, a, room, f"{tag}:open", "open")
    # B joins once it lists the call, as a person pressing Join does. Pressing call before that opens a second call,
    # which then gives way: another stage's subject.
    _wait("the second node's list to say the call is live", lambda: _listed_live(b, room), 30.0, f"{tag}:listed")
    _press(ctx, b, room, f"{tag}:join", None)
    me_b = _me(ctx, b, room)
    node_b = me_b.get("node")
    _on_socket(sock_a, "leg_up before the drop", lambda e: e.get("type") == "leg_up" and e.get("node") == node_b, 30.0,
               f"{tag}:leg_up_before")
    before = len(list(sock_a.events))
    _signal(b, signal.SIGSTOP)
    try:
        down, at = _on_socket(sock_a, "leg_down for the stopped node",
                              lambda e: e.get("type") == "leg_down" and e.get("node") == node_b, STOP_S,
                              f"{tag}:leg_down", since=before)
        time.sleep(AFTER_DOWN_S)
    finally:
        _signal(b, signal.SIGCONT)
    if down.get("cause") != "link_closed":
        raise _Not(f"{tag}:leg_down", f"the stopped node's leg went down with cause `{down.get('cause')}`, not "
                   "`link_closed`", socket_said=_said(sock_a, before))
    up, up_at = _on_socket(sock_a, "leg_up for the node after it continued",
                           lambda e: e.get("type") == "leg_up" and e.get("node") == node_b, 60.0, f"{tag}:leg_up_after",
                           since=at + 1)
    after = list(sock_a.events)[at:]
    return {"leg_down_cause": "link_closed", "up_for_ms": down.get("up_for_ms"),
            "leg_down_names_member": down.get("member") == me_b.get("room_key"),
            "member_linked": down.get("member_linked"),
            "attendee_left_lost_in_between": any(e.get("type") == "attendee_left" and e.get("left") == "lost"
                                                 for e in after),
            "leg_up_path": up.get("path"), "leg_up_after_s": round(up["_t"] - down["_t"]),
            "attendee_joined_after_it": any(e.get("type") == "attendee_joined" for e in list(sock_a.events)[up_at:])}


def stage_call_contract_not_run(ctx: Ctx) -> None:
    """What these stages cannot make on two idle nodes, each skipped by name: not run is never a pass."""
    for name, why in NOT_RUN.items():
        ctx.step.skip(f"call_contract:{name}", why)


STAGES = {
    "call_ring_answered": _stage("call_ring_answered", _ring_answered,
                                 "the ring comes on the callee's stream, the answer ends it `answered`, and each "
                                 "call socket says leg_up for the other's node"),
    "call_ring_declined": _stage("call_ring_declined", _ring_declined,
                                 "the decline ends the ring `declined` on the callee's stream"),
    "call_ring_cancelled": _stage("call_ring_cancelled", _ring_cancelled,
                                  "the caller leaves before an answer and the ring ends `cancelled`"),
    "call_ring_timeout": _stage("call_ring_timeout", _ring_timeout,
                                "an unanswered ring ends `timeout` and the caller's call ends `no_answer`"),
    "call_join_live": _stage("call_join_live", _join_live,
                             "a call opened with no ring is listed live on the other node and said on its stream; "
                             "pressing call joins that call; the stream says call_over after both left"),
    "call_live_minute": _stage("call_live_minute", _live_minute,
                               "70 s into a call that goes on, pressing call on the other node still joins it"),
    "call_link_drops": _stage("call_link_drops", _link_drops,
                              "a stopped node's leg goes down `link_closed` on the other's call socket, and up "
                              "again once it continues"),
    "call_contract_not_run": stage_call_contract_not_run,
}

_PAIR = ["boot", "claim", "codes", "codes_chat"]
_ALL = ["call_ring_answered", "call_ring_declined", "call_ring_cancelled", "call_join_live", "call_link_drops",
        "call_ring_timeout", "call_live_minute"]

SCENARIOS: Dict[str, Tuple[str, List[str]]] = {
    **{name: ("pair-codes-only", _PAIR + [name]) for name in _ALL},
    "call_contract": ("pair-codes-only", _PAIR + _ALL + ["call_contract_not_run"]),
}

PLANS = {
    "call_ring_answered": "A rings: B's event stream says call_ringing with A's call id; B answers: the stream says "
                          "call_ring_ended answered, and each call socket says leg_up for the other's node",
    "call_ring_declined": "A rings, B declines: B's stream says call_ring_ended declined",
    "call_ring_cancelled": "A rings and leaves before an answer: B's stream says call_ring_ended cancelled",
    "call_ring_timeout": "A rings and nobody answers: B's stream says call_ring_ended timeout, and A's call socket "
                         "says call_ended no_answer",
    "call_join_live": "A opens a call with no ring: B's room list says it is live, not joined here, opened by A; B "
                      "is not rung; B's stream says call_live; B presses call and joins the same call; after both "
                      "leave the stream says call_over",
    "call_live_minute": "A opens a call; 70 s later B's list and stream are read (not listing it is known red "
                        "CIRISServer#1019) and B presses call: it joins the same call",
    "call_link_drops": "A and B in a call; B's node is stopped: A's call socket says leg_down link_closed; B's node "
                       "continues: A's socket says leg_up again",
    "call_contract_not_run": "link_replaced, second_call and second_device are skipped by name, with the reason",
    "call_contract": "the seven call-contract stages on one pair, then the three that cannot be made here",
}
