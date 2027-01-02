"""What the members of a private room decide about what is in it, and who moderates it (CIRISServer#665, #873, #910, #1183; Constitution CC 4.5.13, 4.5.5).

| scenario | the point |
|---|---|
| `members_decide` | any member reports a message, everybody is asked, a vote can be changed, and a moderator's word settles it; once more than half of the others object, what a moderator did is over (the message stays behind a curtain each reader may open) |
| `moderator_removes` | a moderator removes a message for everybody; its author appeals, who removed it can't decide that, and the other moderator brings it back for everybody |
| `group_elects` | a moderator stops and stays a member; the room takes nothing new, everybody is asked to vote, the winner says yes, and the room goes on; the two others can take the duty back |

A room of three, and the first is its moderator. What needs two days (nobody answers a report, and the message is taken
away) can't be waited for here: the Server's own suite `members_decide_v62` runs it on a later clock.
"""
from __future__ import annotations

import os
from typing import Any, Callable, Dict, List, Optional

from ciris_harness.server.ext.flags_scenarios import _held, _message
from ciris_harness.server.mesh import MeshError, Node, wait_for
from ciris_harness.server.scenarios import Ctx, _people

PATTERNS = r"moderation|report|ballot|objection|window|flag|WARN"


def _reports(n: Node, room: str) -> Optional[List[Dict[str, Any]]]:
    st, body = n.api("GET", f"/v1/chat/{room}/reports")
    return body.get("reports") if st == 200 and isinstance(body, dict) else None


def _act(n: Node, room: str, item: str, act: str) -> Dict[str, Any]:
    st, body = n.api("GET", f"/v1/chat/{room}/items/{item}/moderation")
    acts = (body.get("acts") or []) if st == 200 and isinstance(body, dict) else []
    return next((a for a in acts if a.get("act_id") == act), {})


def _all(ctx: Ctx, name: str, means: str, nodes: List[Node], so: Callable[[Node], Any], see: Callable[[Node], Any],
         wait: float) -> bool:
    """`so` holds on every node in time; else the step fails with what each one sees."""
    late = []
    for n in nodes:
        try:
            wait_for(f"{n.name}: {name}", lambda n=n: so(n), wait)
        except MeshError:
            late.append(n)
    if late:
        ctx.step.fail(f"members:{name}_NOT", means, late, PATTERNS, sees={n.name: str(see(n))[:400] for n in late})
        return False
    ctx.step(f"members:{name}", proves=means, on=[n.name for n in nodes])
    return True


def _written(ctx: Ctx, name: str, n: Node, path: str, body: Dict[str, Any]) -> Optional[str]:
    st, ans = n.api("POST", path, body)
    rows = ans.get("written") if isinstance(ans, dict) else None
    if st != 200 or not rows:
        ctx.step.fail(f"members:{name}_NOT", f"{n.name} could not do it", [n], PATTERNS, status=st, answer=str(ans)[:300])
        return None
    ctx.step(f"members:{name}", proves=f"{n.name} does it", status=st)
    return rows[-1]


def _say(ctx: Ctx, who: Node, nodes: List[Node], room: str, wait: float) -> str:
    st, body = who.say(room, f"members {who.name} {os.urandom(3).hex()}", seating_wait=wait)
    item = body.get("attestation_id") if isinstance(body, dict) else None
    if st >= 300 or not item:
        raise MeshError(f"{who.name} could not write in the room: {st} {str(body)[:200]}")
    for n in nodes:
        wait_for(f"{n.name} to read the message", lambda n=n: (_message(n, room, item) or {}).get("body"), wait)
    return item


def stage_members_decide(ctx: Ctx) -> None:
    room = ctx.values.get("room3")
    if not room:
        raise MeshError("members_decide follows codes_room3 (a room of three that everybody reads)")
    nodes = _people(ctx, 3)
    moderator, bob, carol = nodes
    wait = max(ctx.args.arrive_wait, 90)

    # A report, by somebody who moderates nothing, of the moderator's own message.
    item = _say(ctx, moderator, nodes, room, wait)
    report = _written(ctx, "report", bob, f"/v1/chat/{room}/items/{item}/flag", {"class": "reported"})
    if not report:
        return

    def mine(n: Node) -> Dict[str, Any]:
        return next((r for r in _reports(n, room) or [] if r.get("report_id") == report), {})

    _all(ctx, "asked", "everybody in the room is asked about the report", nodes,
         lambda n: mine(n).get("item_attestation_id") == item, lambda n: _reports(n, room), wait)
    if _held(_message(carol, room, item)):
        ctx.step.fail("members:reported_hides", "a report alone hid the message", [carol], PATTERNS)
    answer = f"/v1/chat/{room}/reports/{report}/answer"
    _written(ctx, "vote", carol, answer, {"answer": "remove"})
    _written(ctx, "vote_changed", carol, answer, {"answer": "keep"})
    _all(ctx, "one_vote", "the changed vote is one vote, and everybody counts it", nodes,
         lambda n: mine(n).get("votes") == 1, mine, wait)
    if mine(carol).get("my_vote") != "keep":
        ctx.step.fail("members:my_vote_NOT", "the member's own vote is not the last one they gave", [carol], PATTERNS,
                      sees=mine(carol))
    _written(ctx, "moderator_keeps", moderator, answer, {"answer": "keep"})
    _all(ctx, "settled", "a moderator's word settles the report for everybody", nodes,
         lambda n: _reports(n, room) is not None and not mine(n), mine, wait)
    st, late = bob.api("POST", answer, {"answer": "remove"})
    if st != 409:
        ctx.step.fail("members:late_vote", "a report that is settled took another vote", [bob], PATTERNS, status=st,
                      answer=str(late)[:200])

    # What the moderator holds back, the two others can bring back.
    item = _say(ctx, carol, nodes, room, wait)
    act = _written(ctx, "held_back", moderator, f"/v1/chat/{room}/items/{item}/flag", {"class": "infohazard"})
    if not act:
        return
    _all(ctx, "held", "what a moderator holds back is held for everybody", nodes,
         lambda n: _held(_message(n, room, item)), lambda n: _message(n, room, item), wait)
    _written(ctx, "bob_objects", bob, f"/v1/chat/{room}/acts/{act}/object", {"why": "nothing is wrong with it"})
    _all(ctx, "one_is_not_enough", "one objection is counted and lifts nothing", nodes,
         lambda n: (_act(n, room, item, act).get("objections"), _act(n, room, item, act).get("standing")) == (1, "stands"),
         lambda n: _act(n, room, item, act), wait)
    _written(ctx, "carol_objects", carol, f"/v1/chat/{room}/acts/{act}/object", {})
    _all(ctx, "lifted", "with more than half of the others against it, it is over", nodes,
         lambda n: _act(n, room, item, act).get("standing") == "lifted", lambda n: _act(n, room, item, act), wait)
    # CC 4.5.13: after that it is behind a curtain and never in plain view; who wants to read it does.
    st, ans = bob.api("POST", f"/v1/chat/{room}/items/{item}/reveal", {})
    ctx.step("members:bob_opens_it", status=st, answer=str(ans)[:200])
    _all(ctx, "read_by_choice", "who chooses to see it reads it", [bob],
         lambda n: (_message(n, room, item) or {}).get("body"), lambda n: _message(n, room, item), wait)


def _ask(ctx: Ctx, name: str, n: Node, method: str, path: str, body: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
    """The call has to work; what it answers."""
    st, ans = n.api(method, path, body) if body is not None else n.api(method, path)
    if st != 200 or not isinstance(ans, dict):
        ctx.step.fail(f"members:{name}_NOT", f"{n.name} could not do it", [n], PATTERNS, status=st, answer=str(ans)[:300])
        return None
    ctx.step(f"members:{name}", proves=f"{n.name} does it", status=st)
    return ans


def _refused(ctx: Ctx, name: str, n: Node, path: str, body: Dict[str, Any], why: str) -> None:
    st, ans = n.api("POST", path, body)
    got = ans.get("reason_id") if isinstance(ans, dict) else None
    if got != why:
        ctx.step.fail(f"members:{name}_NOT", f"expected {why}", [n], PATTERNS, status=st, answer=str(ans)[:300])
    else:
        ctx.step(f"members:{name}", proves=f"{n.name} is refused: {why}", status=st)


def _moderators(n: Node, room: str) -> Dict[str, Any]:
    st, body = n.api("GET", f"/v1/communities/{room}/moderators")
    return body if st == 200 and isinstance(body, dict) else {}


def _vote(n: Node, room: str) -> Dict[str, Any]:
    st, body = n.api("GET", f"/v1/communities/{room}/election")
    return (body.get("election") or {}) if st == 200 and isinstance(body, dict) else {}


def _asked_for(n: Node, what: str) -> bool:
    st, body = n.api("GET", "/v1/self/to-sign")
    return st == 200 and any(w.get("what") == what for w in body.get("waiting") or [])


def _room_of_three(ctx: Ctx, scene: str) -> str:
    room = ctx.values.get("room3")
    if not room:
        raise MeshError(f"{scene} follows codes_room3 (a room of three that everybody reads)")
    return room


def _key_in(n: Node, room: str) -> str:
    st, body = n.api("GET", f"/v1/communities/{room}")
    key = body.get("my_key_id") if st == 200 and isinstance(body, dict) else None
    if not key:
        raise MeshError(f"{n.name}: the room doesn't say which key is theirs: {st} {str(body)[:200]}")
    return key


def stage_moderator_removes(ctx: Ctx) -> None:
    room = _room_of_three(ctx, "moderator_removes")
    nodes = _people(ctx, 3)
    moderator, bob, carol = nodes
    wait = max(ctx.args.arrive_wait, 90)
    body = lambda n, item: (_message(n, room, item) or {}).get("body")  # noqa: E731

    # Bob moderates, too: an appeal needs somebody else than who removed it.
    bob_key = _key_in(bob, room)
    offer = _ask(ctx, "bob_is_asked", moderator, "POST", f"/v1/communities/{room}/moderators", {"key_id": bob_key})
    if not offer:
        return
    path = f"/v1/communities/{room}/moderators/{offer['attestation_id']}/accept"

    def takes(n: Node) -> bool:
        st, ans = bob.api("POST", path, {"adult": True})
        return st == 200 and bool(ans.get("i_moderate"))
    if not _all(ctx, "bob_moderates", "the second moderator accepts and holds the duty", [bob], takes,
                lambda n: _moderators(n, room), wait):
        return
    _all(ctx, "two_moderate", "everybody reads two moderators", nodes,
         lambda n: len(_moderators(n, room).get("moderators") or []) == 2, lambda n: _moderators(n, room), wait)

    item = _say(ctx, carol, nodes, room, wait)
    other = _say(ctx, carol, nodes, room, wait)
    one = f"/v1/chat/{room}/items/{item}"
    _refused(ctx, "carol_cannot_remove", carol, f"{one}/remove", {}, "community.not_a_moderator")
    if not _written(ctx, "removed", moderator, f"{one}/remove", {"why": "insulting"}):
        return
    _all(ctx, "gone", "what a moderator removed is gone for everybody, and what stands beside it is not", nodes,
         lambda n: not body(n, item) and body(n, other), lambda n: _message(n, room, item), wait)
    if not _written(ctx, "appeal", carol, f"{one}/appeal", {}):
        return
    _all(ctx, "bob_hears", "the other moderator is asked to look again", [bob], lambda n: _asked_for(n, "appeal"),
         lambda n: n.api("GET", "/v1/self/to-sign"), wait)
    _refused(ctx, "own_act", moderator, f"{one}/appeal/decide", {"bring_back": False}, "moderation.not_yours_to_decide")
    _written(ctx, "brought_back", bob, f"{one}/appeal/decide", {"bring_back": True})
    _all(ctx, "there_again", "what the other moderator brought back is there again for everybody", nodes,
         lambda n: body(n, item), lambda n: _message(n, room, item), wait)


def stage_group_elects(ctx: Ctx) -> None:
    room = _room_of_three(ctx, "group_elects")
    nodes = _people(ctx, 3)
    first, bob, carol = nodes
    wait = max(ctx.args.arrive_wait, 90)
    keys = {n.name: _key_in(n, room) for n in nodes}
    at = f"/v1/communities/{room}"

    if not _ask(ctx, "lays_down", first, "POST", f"{at}/moderators/lay-down", {}):
        return
    _all(ctx, "asked_to_vote", "nobody moderates, and everybody is asked to vote", nodes,
         lambda n: _vote(n, room).get("voters") == 3 and _asked_for(n, "moderator_vote"), lambda n: _vote(n, room), wait)
    _refused(ctx, "nothing_new", carol, f"/v1/chat/{room}/messages", {"body": "hello?"}, "community.locked")
    for n, ranks in ((first, [first, bob]), (bob, [bob]), (carol, [carol, bob])):
        _ask(ctx, f"{n.name}_votes", n, "POST", f"{at}/election/vote", {"ranks": [keys[r.name] for r in ranks]})
    # Three first choices and no majority: the second choices decide.
    _all(ctx, "bob_won", "the count is over, and the winner is asked", [bob],
         lambda n: _vote(n, room).get("i_won") and _asked_for(n, "moderator_won"), lambda n: _vote(n, room), wait)
    _ask(ctx, "bob_accepts", bob, "POST", f"{at}/election/accept", {"adult": True})
    _all(ctx, "bob_is_it", "everybody reads the new moderator", nodes,
         lambda n: _moderators(n, room).get("moderators") == [keys["bob"]], lambda n: _moderators(n, room), wait)
    _say(ctx, carol, nodes, room, wait)
    ctx.step("members:goes_on", proves="the room takes new messages again, and everybody reads them")

    take = f"{at}/moderators/{keys['bob']}/recall"
    _ask(ctx, "one_recalls", first, "POST", take, {})
    _all(ctx, "carol_hears", "the others hear that the duty is to be taken, and it isn't yet", [carol],
         lambda n: _asked_for(n, "moderator_recall") and _moderators(n, room).get("moderators") == [keys["bob"]],
         lambda n: _moderators(n, room), wait)
    _ask(ctx, "two_recall", carol, "POST", take, {})
    _all(ctx, "taken", "with more than two thirds of the others the duty is taken, and there is a vote again", nodes,
         lambda n: _vote(n, room).get("voters") == 3, lambda n: _moderators(n, room), wait)


STAGES = {"members_decide": stage_members_decide, "moderator_removes": stage_moderator_removes, "group_elects": stage_group_elects}
SCENARIOS = {name: ("trio-codes-only", ["boot", "claim", "codes", "codes_room3", name]) for name in STAGES}
PLANS = {"members_decide": "a member's report asks the room, votes are counted and can be changed, a moderator settles it; "
                           "two members lift what the moderator held back",
         "moderator_removes": "a moderator removes a message for everybody; its author appeals, and the other moderator brings it back",
         "group_elects": "a moderator stops; the members vote, the winner says yes, and the others can take the duty back"}
