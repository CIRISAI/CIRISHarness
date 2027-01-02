"""How long it takes until each person is in a room that grows (`room_seats`, CIRISServer#1121), and in a call that
grows (`call_let_in`, CIRISEdge#1322).

`room_seats` founds a private room and lets one person in after another. Each has a time from the invitation until every
node reads the room one larger. No seat may take longer than the bound, and the last three together not more than three
times as long as the third to the fifth: the work for one more person may grow with the room, not with its square.

    HARNESS_LET_IN_PEOPLE   how many people (8)
    HARNESS_SEAT_BOUND      the longest one seat may take, seconds (30)

In `call_let_in` no picture and no sound is sent: it is only about getting in, which is the first limit of a larger
call. People join one at a time, each once everybody before them is connected to everybody; then again on the same
room, a second and a half apart. Every wait is printed, with what the nodes say about the Commit that let the person in.

    HARNESS_LET_IN_BOUND    the longest anybody may wait, seconds (20)

The nodes have to allow that many: `CIRIS_TEST_CALL_PEOPLE` in the environment, and a program built with `test-anchor`.
Run it with `--rust-log info,ciris_edge::mesh::wire::mls=debug` to have the Commits' times.
"""
from __future__ import annotations

import json
import os
import re
import time
from typing import Any, Dict, List, Optional

from ciris_harness.server.ext.media_scenarios import admit
from ciris_harness.server.mesh import MeshError, Node, _strip_ansi
from ciris_harness.server.scenarios import Ctx

PEOPLE = int(os.environ.get("HARNESS_LET_IN_PEOPLE") or 8)
BOUND_S = float(os.environ.get("HARNESS_LET_IN_BOUND") or 20)
SEAT_BOUND_S = float(os.environ.get("HARNESS_SEAT_BOUND") or 30)
#: Edge gives up on a person it can't let in after a minute.
GIVE_UP_S = 75.0
COMMIT = re.compile(r"a Commit, and how long it took.*")
FIELD = re.compile(r"(\w+)=(\d+|true|false)")


def connected(n: Node, room: str) -> Optional[int]:
    """How many others this node says are connected to it; `None` when it is in no call."""
    joined = (n.api("GET", f"/v1/chat/{room}/call")[1] or {}).get("joined")
    if not joined:
        return None
    return sum(1 for p in (joined.get("in_call") or {}).get("people") or [] if p.get("connected"))


def commits_of(n: Node, at: int) -> List[Dict[str, Any]]:
    """The Commits this node made since byte `at` of its log, with their times."""
    with open(n.log_path, "rb") as f:
        f.seek(at)
        text = _strip_ansi(f.read().decode("utf-8", "replace"))
    out = []
    for line in COMMIT.findall(text):
        row: Dict[str, Any] = {"by": n.name}
        for k, v in FIELD.findall(line):
            row[k] = v == "true" if v in ("true", "false") else int(v)
        out.append(row)
    return out


def grow(ctx: Ctx, room: str, people: List[Node], gap: Optional[float]) -> List[Dict[str, Any]]:
    """Everybody joins in turn; `gap` seconds apart, or once the ones before are all connected."""
    marks = {n.name: n.log_path.stat().st_size for n in people}
    pressed: Dict[str, float] = {}
    let_in: Dict[str, Optional[float]] = {}
    left: Dict[str, float] = {}

    def look(inside: List[Node]) -> bool:
        now, whole = time.monotonic(), True
        have = {n.name: connected(n, room) for n in inside}
        for i, n in enumerate(inside):
            if n.name in let_in or n.name in left:
                continue
            if have[n.name] is None and now - pressed[n.name] > 5:
                left[n.name] = round(now - pressed[n.name], 1)   # its call ended without it
            elif i == 0 or (have[n.name] or 0) >= max(1, sum(1 for m in inside[:i] if m.name in let_in)):
                let_in[n.name] = round(now - pressed[n.name], 1)
            else:
                whole = False
        return whole

    try:
        for i, n in enumerate(people):
            st, j = n.api("POST", f"/v1/chat/{room}/call", {"video": False})
            pressed[n.name] = time.monotonic()
            if st != 200:
                if st:
                    raise MeshError(f"{n.name} could not join: {st} {str(j)[:200]}")
                left[n.name] = -1.0   # the node gave no answer at all in the client's time
                continue
            if gap is not None:
                time.sleep(gap)
                look(people[:i + 1])
                continue
            while not look(people[:i + 1]) and time.monotonic() - pressed[n.name] < GIVE_UP_S:
                time.sleep(0.25)
        while not look(people) and time.monotonic() - pressed[people[-1].name] < GIVE_UP_S:
            time.sleep(0.25)
        at_end = {n.name: connected(n, room) for n in people}
    finally:
        for n in people:
            n.api("DELETE", f"/v1/chat/{room}/call")
    made = [c for n in people for c in commits_of(n, marks[n.name])]
    print("COMMITS " + json.dumps({"gap": gap, "commits": made}), flush=True)
    return [{"place": i + 1, "person": n.name, "secs": let_in.get(n.name), "ended_after": left.get(n.name),
             "connected_at_the_end": at_end[n.name]} for i, n in enumerate(people)]


def stage_let_in(ctx: Ctx) -> None:
    room, people = ctx.values["scale_room"], [n for n in ctx.mesh.people if n.token][:PEOPLE]
    for name, gap in (("one_by_one", None), ("close_together", 1.5)):
        rows = grow(ctx, room, people, gap)
        print("LET_IN " + json.dumps({"how": name, "rows": rows}), flush=True)
        late = [r for r in rows[1:] if r["secs"] is None or r["secs"] > BOUND_S]
        short = [r["person"] for r in rows if (r["connected_at_the_end"] or 0) < len(people) - 1]
        secs = [r["secs"] for r in rows]
        if late or short:
            ctx.step.fail(f"let_in:{name}_NOT", f"everybody is in the call within {BOUND_S:.0f} s", people,
                          r"let in|vouch|Commit|join attendees", secs=secs, late=late, not_with_everybody=short)
        else:
            ctx.step(f"let_in:{name}", proves=f"everybody is in the call within {BOUND_S:.0f} s", secs=secs)
        time.sleep(8)


def stage_seats(ctx: Ctx) -> None:
    people = [n for n in ctx.mesh.people if n.token][:PEOPLE]
    st, made = people[0].api("POST", "/v1/communities", {"name": "seats room", "private": True})
    room = (made or {}).get("community_id") if isinstance(made, dict) else None
    ctx.step("seats:found", status=st, room=room)
    if not room:
        raise MeshError(f"no room: {made}")
    secs = [admit(ctx, "seats", room, people[0], n, people[:i]) for i, n in enumerate(people[1:], 1)]
    print("SEATS " + json.dumps({"people": len(people), "secs": secs}), flush=True)
    slow = {n.name: s for n, s in zip(people[1:], secs) if s > SEAT_BOUND_S}
    early, late = sum(secs[1:4]), sum(secs[-3:])
    steep = len(secs) >= 7 and late > 3 * max(early, 15.0)
    if slow or steep:
        ctx.step.fail("seats:each_NOT", f"each person is seated within {SEAT_BOUND_S:.0f} s, and the last not "
                      "much later than the first", people, r"a slow mail pass", secs=secs, slow=slow,
                      third_to_fifth=early, last_three=late)
    else:
        ctx.step("seats:each", proves=f"each person is seated within {SEAT_BOUND_S:.0f} s", secs=secs)


STAGES = {"let_in": stage_let_in, "seats": stage_seats}
SCENARIOS = {"call_let_in": ("let-in-codes-only", ["boot", "claim", "scale_codes", "scale_room", "let_in"]),
             "room_seats": ("let-in-codes-only", ["boot", "claim", "scale_codes", "seats"])}
PLANS = {"let_in": "a call that grows one person at a time, then one every second and a half: when is each one in",
         "seats": "a private room that grows one person at a time: how long does each one wait for a seat"}
TOPOLOGIES = {"let-in-codes-only": {"nodes": [{"id": f"p{i:02d}"} for i in range(PEOPLE)]}}
