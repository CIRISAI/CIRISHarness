"""What the members of a private room decide about what is in it (CIRISServer#665, #873; Constitution CC 4.5.13).

| scenario | the point |
|---|---|
| `members_decide` | any member reports a message, everybody is asked, a vote can be changed, and a moderator's word settles it; once more than half of the others object, what a moderator did is over (the message stays behind a curtain each reader may open) |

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


STAGES = {"members_decide": stage_members_decide}
SCENARIOS = {"members_decide": ("trio-codes-only", ["boot", "claim", "codes", "codes_room3", "members_decide"])}
PLANS = {"members_decide": "a member's report asks the room, votes are counted and can be changed, a moderator settles it; "
                           "two members lift what the moderator held back"}
