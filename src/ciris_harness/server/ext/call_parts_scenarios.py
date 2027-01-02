"""`call_scale` on several machines: each machine runs a PART of the mesh, and the parts are one room and one call.

    HARNESS_PARTS=6,4,4 HARNESS_PART=0 HARNESS_RENDEZVOUS='{"artifacts": "<run>-<attempt>"}' HARNESS_PARTS_REACH=canonical \\
        ciris-harness server call_part --binary <ciris-server> --work W0          # the same on every machine, PART 0..2
    ciris-harness server call_parts_merge --records DIR                            # afterwards, over every W<i>

One machine holds a call of about eight people before it is the machine that is measured and not the call
(call_scale_scenarios.py). A part is a share of the people on a machine of its own, Linux, macOS or Windows; the
members are named `p00`, `p01`, ... across the parts in order, and part 0 holds the founder and leads.

HOW THE PARTS MEET. Their nodes need a node every one of them can dial, and a runner takes no inbound connection.
    HARNESS_PARTS_REACH=canonical   the nodes start as a shipped install starts, with no `--bootstrap`, and meet on
                                    the production mesh, each with an identity that expires. A measuring build may
                                    join it too (the owner, 2027-01-02: "They can join production, that is fine"),
                                    so a run that sets CIRIS_TEST_CALL_PEOPLE is let through and said in the record.
                                    Such a build still goes to no package index and into nobody's real home. Tell the
                                    Bridge session, which runs the canonical, the run's size before the first run.
    HARNESS_PARTS_BOOTSTRAP=host:port[,...]  a meeting point of the run's own, which every part can dial (one machine,
                                    one network, or a scratch canonical). HARNESS_PARTS_FORWARDERS names its node
                                    key(s), which carry the parts' sealed mail.
One of the two is required: a part does not reach the production mesh unless it is told to.

HOW THE PARTS TALK. Through the run's mailbox (crossrun.py: the run's own artifacts on GitHub, a directory on one
machine), in few and large messages, because a message takes a second or more and a job may write 450:
    hello/<part>    its members: name, person, contact code, and the system it runs on
    codes/<part>    its members have added the others by contact code
    room            the room, from the founder's part
    room/<part>     how many members each of its nodes reads in the room, written when that changes
    seated          how many people the room holds, and how long each took
    cell/<c>        a call: its cell, when each member presses call, when the media starts and stops
    done/<c>/<part> this part's half of the call is recorded
The clocks are each machine's own. The presses and the media start at times of day, so the machines need the time
of day right to within a second or so, and a latency between two machines has the difference of their clocks in it.
What arrived, what could be decoded and what froze do not depend on the clocks.

WHAT A PART RECORDS, in `<work>/parts/`: `setup.json` (its members, the codes, and from part 0 the room), and for
each call `c<NN>/part.json` (its joins, what its nodes cost, each node's `call/numbers`) beside each member's own
record `c<NN>/<name>.json`. `call_parts_merge` reads every part's and prints what `call_scale` prints: SETUP, a
SCALE line and a table row per call, and TARGET for a shape.

    HARNESS_PARTS            how many members each part holds, in order ("6,4,4")
    HARNESS_PART             which part this machine is (0: the founder's)
    HARNESS_RENDEZVOUS       the mailbox's address, as crossrun.py writes it
    HARNESS_PARTS_RUN        the name the parts' messages are filed under ("scale")
    HARNESS_PARTS_MINUTES    how long the mesh is held once every part said hello (45; 60 at most). Every node's
                             identity expires that long, and a margin, after it starts
    HARNESS_PARTS_WAIT       seconds a part waits for the others to come up (2700)
    HARNESS_SCALE_PACE       seconds between one member's press and the next (6)
and call_scale's own: HARNESS_SCALE_CELLS, _SECS, _WARM, _SETTLE, _CODES, _VIDEO_PEOPLE, _CLIPS. The clips must be
the same files on every part (a picture is checked against its sender's clip), so they are made once and handed to
each part in HARNESS_SCALE_CLIPS.
"""
from __future__ import annotations

import json
import os
import platform
import re
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from ciris_harness.capped import IDENTITY_TTL_ENV, identity_ttl_s
from ciris_harness.server import mesh_report
from ciris_harness.server.ext import call_scale_scenarios as cs
from ciris_harness.server.mesh import MeshError, Node
from ciris_harness.server.scenarios import Ctx, _invited

LAYOUT = os.environ.get("HARNESS_PARTS", "1")
PART = int(os.environ.get("HARNESS_PART") or 0)
RUN = os.environ.get("HARNESS_PARTS_RUN", "scale")
REACH = os.environ.get("HARNESS_PARTS_REACH", "")
BOOTSTRAP = os.environ.get("HARNESS_PARTS_BOOTSTRAP", "")
FORWARDERS = os.environ.get("HARNESS_PARTS_FORWARDERS", "")
MINUTES = min(60.0, float(os.environ.get("HARNESS_PARTS_MINUTES") or 45))
WAIT_S = float(os.environ.get("HARNESS_PARTS_WAIT") or 2700)
PACE_S = float(os.environ.get("HARNESS_SCALE_PACE") or 6)
#: A message is read within a few seconds; a call's first press is this far ahead of the message that plans it.
AHEAD_S = 45.0
#: A member whose node is in no call this long after its press presses again.
AGAIN_S = 40.0
TEST_SWITCH = "CIRIS_TEST_CALL_PEOPLE"


def layout_of(text: str) -> List[int]:
    try:
        sizes = [int(x) for x in text.split(",")]
    except ValueError:
        sizes = []
    if not sizes or min(sizes) < 1:
        raise MeshError(f"HARNESS_PARTS is how many members each part holds, as 6,4,4, and not {text!r}")
    return sizes


def names_of(sizes: List[int]) -> List[List[str]]:
    """Each part's members: `p00`, `p01`, ... across the parts in order."""
    out, g = [], 0
    for k in sizes:
        out.append([f"p{i:02d}" for i in range(g, g + k)])
        g += k
    return out


def reach_of(reach: str, bootstrap: str, env: Dict[str, str]) -> Tuple[bool, List[str]]:
    """(the production mesh, the addresses to dial). Refuses by name: neither said, both said, and a word that is
    not `canonical`."""
    if reach and bootstrap:
        raise MeshError("HARNESS_PARTS_REACH and HARNESS_PARTS_BOOTSTRAP are two ways for the parts to meet: say one")
    if bootstrap:
        return False, [x.strip() for x in bootstrap.split(",") if x.strip()]
    if reach != "canonical":
        raise MeshError("the parts need a node all of them can dial: HARNESS_PARTS_REACH=canonical (the production "
                        "mesh, for a released build) or HARNESS_PARTS_BOOTSTRAP=host:port (a meeting point of the "
                        f"run's own){f', and not HARNESS_PARTS_REACH={reach!r}' if reach else ''}")
    return True, []


class Box:
    """The run's mailbox, with this run's name before every key. A part that ends says so (`gone/<part>`), and a
    wait that another part's ending makes pointless ends at once, naming that part."""

    def __init__(self, rv: Any, run: str, parts: int = 0, me: int = 0) -> None:
        self.rv, self.run, self.parts, self.me = rv, run, parts, me

    def gone(self) -> None:
        """Say this part ended. Said at the end of every part, so it is only read by a part that still waits."""
        try:
            self.put(f"gone/{self.me}", {"part": self.me})
        except Exception:  # noqa: BLE001 - a part that cannot say it ended has ended all the same
            pass

    def others_here(self) -> None:
        for i in range(self.parts):
            if i != self.me and self.get(f"gone/{i}") is not None:
                raise MeshError(f"part {i} ended before this part had what it waited for: its own log says why")

    def put(self, key: str, doc: Dict[str, Any]) -> None:
        self.rv.put(f"{self.run}/{key}", doc)

    def get(self, key: str) -> Optional[Dict[str, Any]]:
        return self.rv.get(f"{self.run}/{key}", 0)

    def wait(self, key: str, within_s: float, what: str, every: float = 2.0) -> Dict[str, Any]:
        end = time.monotonic() + within_s
        while True:
            doc = self.get(key)
            if doc is not None:
                return doc
            if time.monotonic() >= end:
                raise MeshError(f"{what} did not come within {within_s:.0f} s (mailbox key {self.run}/{key})")
            self.others_here()
            time.sleep(every)

    def wait_all(self, keys: List[str], within_s: float, what: str) -> List[Dict[str, Any]]:
        end, got = time.monotonic() + within_s, {}
        while True:
            for k in keys:
                if k not in got:
                    doc = self.get(k)
                    if doc is not None:
                        got[k] = doc
            if len(got) == len(keys):
                return [got[k] for k in keys]
            if time.monotonic() >= end:
                raise MeshError(f"{what}: {[k for k in keys if k not in got]} did not come within {within_s:.0f} s")
            self.others_here()
            time.sleep(2.0)


def open_box() -> Box:
    from ciris_harness.crossrun import ADDRESS_ENV, mailbox  # noqa: PLC0415
    raw = os.environ.get(ADDRESS_ENV, "")
    if not raw:
        raise MeshError(f"the parts talk through a mailbox, and {ADDRESS_ENV} names none")
    import atexit  # noqa: PLC0415
    box = Box(mailbox(json.loads(raw), place=f"part{PART}"), RUN, parts=len(layout_of(LAYOUT)), me=PART)
    atexit.register(box.gone)
    return box


# ── a part comes up ─────────────────────────────────────────────────────────


def stage_part_boot(ctx: Ctx) -> None:
    """This part's nodes, each claimed by a person of its own, dialing what the parts meet on."""
    sizes = layout_of(LAYOUT)
    if not 0 <= PART < len(sizes):
        raise MeshError(f"HARNESS_PART is {PART}, and HARNESS_PARTS names parts 0 to {len(sizes) - 1}")
    production, dial = reach_of(REACH, BOOTSTRAP, dict(os.environ))
    ttl = str(identity_ttl_s(MINUTES + WAIT_S / 60))
    for name in names_of(sizes)[PART]:
        n = ctx.mesh.add(name, start=False)
        n.production_mesh, n.dial = production, dial
        n.env[IDENTITY_TTL_ENV] = ttl
        if FORWARDERS and not production:
            n.env["CIRIS_MAIL_FORWARDERS"] = FORWARDERS
        secs = n.start(health_timeout=ctx.args.ready_wait)
        n.claim()
        ctx.step(f"part:boot:{name}", proves="the node is up, claimed, and dials what the parts meet on",
                 secs=secs, reach="the production mesh" if production else dial, person=n.person,
                 test_switch=os.environ.get(TEST_SWITCH) or None)
    ctx.values.update(part_sizes=sizes, part_box=open_box())


def stage_part_hello(ctx: Ctx) -> None:
    """Say who this part's members are, and read every other part's."""
    box, sizes = ctx.values["part_box"], ctx.values["part_sizes"]
    mine = {}
    for n in ctx.mesh.people:
        node = n.node_code().get("key_id")
        n.api("POST", "/v1/federation/announce", {})
        code = (n.api("GET", "/v1/self/contact-code")[1] or {}).get("code")
        if not code:
            raise MeshError(f"{n.name} has no contact code")
        mine[n.name] = {"person": n.person, "code": code, "node": node}
    box.put(f"hello/{PART}", {"part": PART, "system": f"{platform.system()} {platform.machine()}", "members": mine})
    t0 = time.monotonic()
    hellos = box.wait_all([f"hello/{i}" for i in range(len(sizes))], WAIT_S, "the other parts' hello")
    members: Dict[str, Dict[str, Any]] = {}
    for h, want in zip(hellos, names_of(sizes)):
        if sorted(h["members"]) != sorted(want):
            raise MeshError(f"part {h['part']} holds {sorted(h['members'])}, and HARNESS_PARTS gives it {want}")
        for name, m in h["members"].items():
            members[name] = {**m, "part": h["part"], "system": h["system"]}
    order = [x for part in names_of(sizes) for x in part]
    ctx.values.update(part_members=members, part_order=order, part_end=time.monotonic() + MINUTES * 60)
    ctx.step("part:hello", proves="every part is up and said who its members are", parts=len(sizes),
             people=len(order), waited_s=round(time.monotonic() - t0, 1),
             systems=sorted({m["system"] for m in members.values()}))
    setup(ctx).update(part=PART, system=f"{platform.system()} {platform.machine()}", layout=sizes,
                      members={k: {"part": v["part"], "system": v["system"], "node": v.get("node")}
                               for k, v in members.items()},
                      reach=REACH or "own", build=server_build(ctx.mesh.people[0]))
    save_setup(ctx)


def server_build(n: Node) -> str:
    """What the server calls itself, for the report's second line."""
    try:
        got = subprocess.run([str(n.binary), "--version"], capture_output=True, text=True, timeout=60)
        return (got.stdout.strip().splitlines() or [""])[0][:80]
    except (OSError, subprocess.SubprocessError):
        return ""


def save_links(ctx: Ctx) -> None:
    """The direct links this part's nodes logged, for the picture of the mesh itself."""
    out = ctx.mesh.work / "parts"
    out.mkdir(parents=True, exist_ok=True)
    said = {n.name: mesh_report.links_in(n.log_path.read_text(encoding="utf-8", errors="replace"))
            for n in ctx.mesh.people if n.log_path.exists()}
    (out / "mesh_links.json").write_text(json.dumps(said), encoding="utf-8")


def setup(ctx: Ctx) -> Dict[str, Any]:
    return ctx.values.setdefault("part_setup", {})


def save_setup(ctx: Ctx) -> None:
    out = ctx.mesh.work / "parts"
    out.mkdir(parents=True, exist_ok=True)
    (out / "setup.json").write_text(json.dumps(setup(ctx)), encoding="utf-8")


def left(ctx: Ctx, at_most: float) -> float:
    """Seconds this part may still wait: `at_most`, or what is left of the time the mesh is held."""
    return max(5.0, min(at_most, ctx.values["part_end"] - time.monotonic()))


def pairs_to_add(order: List[str], mine: List[str], every_pair: bool) -> List[Tuple[str, str]]:
    """(one of this part's members, the member it adds). Every pair adds each other, or every member and the
    founder do."""
    out = []
    for a in mine:
        for b in order:
            if a != b and (every_pair or order[0] in (a, b)):
                out.append((a, b))
    return out


def stage_part_codes(ctx: Ctx) -> None:
    """This part's members add the others by contact code; the others add them from their own parts."""
    box, members, order = ctx.values["part_box"], ctx.values["part_members"], ctx.values["part_order"]
    nodes = {n.name: n for n in ctx.mesh.people}
    secs, failed = [], []
    for a, b in pairs_to_add(order, list(nodes), cs.CODES == "all"):
        t, end, st, body = time.monotonic(), time.monotonic() + left(ctx, 180), 0, None
        while True:
            st, body = nodes[a].api("POST", "/v1/contacts", {"key_id": members[b]["code"]})
            if st in (200, 201) and (body or {}).get("device_rows_addressed"):
                secs.append(round(time.monotonic() - t, 1))
                break
            if time.monotonic() >= end:
                failed.append(f"{a}+{b}: {st}")
                ctx.step.fail(f"part:add_NOT:{a}+{b}", "the add must address this person's device rows",
                              [nodes[a]], r"contact|dial", status=st, body=str(body)[:300])
                break
            time.sleep(2)
    box.put(f"codes/{PART}", {"part": PART, "added": len(secs), "failed": failed})
    box.wait_all([f"codes/{i}" for i in range(len(ctx.values["part_sizes"]))], left(ctx, 900), "the other parts' codes")
    ctx.step("part:codes", proves="this part's members added the others by code", added=len(secs), failed=failed,
             slowest_s=max(secs, default=None))
    setup(ctx)["codes"] = {"added": len(secs), "failed": failed, "secs_each": secs}
    save_setup(ctx)
    if failed:
        raise MeshError(f"{len(failed)} adds did not address the other person's device: {failed[:6]}")


# ── the room ────────────────────────────────────────────────────────────────


def _count(n: Node, room: str) -> int:
    st, row = n.api("GET", f"/v1/communities/{room}")
    if st != 200 or not isinstance(row, dict):
        return 0
    row = row if row.get("community_id") else row.get("data", {})
    return int(row.get("member_count") or 0)


def gap_after(writes: int) -> float:
    """Seconds a part waits after a write of its counts before the next. A job may write 450 messages to the run's
    mailbox, and a room of hundreds changes hundreds of times: the first sixty changes are said at once, and the
    later ones less often, so a part says about 330 in the 45 minutes a mesh is held."""
    return 1.0 if writes < 60 else 4.0 if writes < 150 else 12.0 if writes < 300 else 30.0


class Keeper(threading.Thread):
    """This part's share of seating a room, until told to stop: a member who holds the invitation accepts it, a
    seated member voices what is pending, and how many members each node reads is written when it changes."""

    def __init__(self, box: Box, nodes: List[Node], room: str) -> None:
        super().__init__(daemon=True)
        self.box, self.nodes, self.room = box, nodes, room
        self.done, self.accepted, self.counts = threading.Event(), set(), {}
        self.said: Optional[Dict[str, int]] = None
        self.errors: List[str] = []
        self.writes, self.wrote_at = 0, 0.0

    def once(self) -> Dict[str, int]:
        for n in self.nodes:
            if n.name not in self.accepted and _count(n, self.room) == 0 and _invited(n, self.room):
                st, _ = n.api("POST", f"/v1/self/invites/{self.room}/accept", {})
                if st in (200, 201, 202):
                    self.accepted.add(n.name)
        counts = {}
        for n in self.nodes:
            k = _count(n, self.room)
            if not k:
                continue
            counts[n.name] = k
            n.api("GET", "/v1/self/invites")
            st, pend = n.api("GET", f"/v1/chat/{self.room}/pending")
            for p in (pend or {}).get("pending", []) if isinstance(pend, dict) else []:
                pid = p.get("attestation_id") or p.get("row") or p.get("id")
                if pid and p.get("may_voice"):
                    n.api("POST", f"/v1/chat/{self.room}/pending/{pid}/voice", {})
        return counts

    def run(self) -> None:
        while not self.done.is_set():
            try:
                self.counts = self.once()
                if self.counts != self.said and time.monotonic() - self.wrote_at >= gap_after(self.writes):
                    self.box.put(f"room/{PART}", {"part": PART, "counts": self.counts})
                    self.said, self.writes, self.wrote_at = dict(self.counts), self.writes + 1, time.monotonic()
            except Exception as e:  # noqa: BLE001 - one bad pass does not end the room
                self.errors.append(repr(e)[:200])
            self.done.wait(1.0)


def room_view(n: Node, room: str) -> Dict[str, Any]:
    """What one node says of the room and of its mesh, for a room that did not seat: the room as it reads it, the
    invitations it holds, what is pending before it, how many peers it knows, and its mesh counters that moved."""
    def ask(path: str) -> Tuple[int, Any]:
        try:
            return n.api("GET", path, timeout=10)
        except Exception as e:  # noqa: BLE001 - a view is what could be read
            return 0, repr(e)[:160]
    st, got = ask(f"/v1/communities/{room}")
    out: Dict[str, Any] = {"room": [st, str(got)[:400]]}
    st, got = ask("/v1/self/invites")
    out["invites"] = [st, str(got)[:300]]
    st, got = ask(f"/v1/chat/{room}/pending")
    pend = (got or {}).get("pending", []) if isinstance(got, dict) else []
    out["pending"] = [st, len(pend), [bool(p.get("may_voice")) for p in pend][:20]]
    st, got = ask("/v1/federation/peers")
    peers = (got or {}).get("data") if isinstance(got, dict) else None
    peers = peers.get("peers") if isinstance(peers, dict) else peers if isinstance(peers, list) else (got or {}).get("peers") if isinstance(got, dict) else None
    out["peers"] = [st, len(peers) if isinstance(peers, list) else str(got)[:200]]
    st, got = ask("/v1/federation/metrics")
    data = (got or {}).get("data") if isinstance(got, dict) else None
    if isinstance(data, dict):
        out["mesh"] = {k: v for k, v in data.items()
                       if isinstance(v, (int, float, bool)) and v and re.search(r"direct|link|mail|forward|row|want|peer", k)}
    return out


def save_room_views(ctx: Ctx, room: str, keeper: "Keeper") -> None:
    out = ctx.mesh.work / "parts"
    out.mkdir(parents=True, exist_ok=True)
    doc = {"part": PART, "accepted": sorted(keeper.accepted), "errors": keeper.errors[-10:], "counts": keeper.counts,
           "nodes": {n.name: room_view(n, room) for n in ctx.mesh.people}}
    (out / "room_views.json").write_text(json.dumps(doc), encoding="utf-8")


def seated_everywhere(counts: Dict[str, int], order: List[str], want: int) -> bool:
    """Every one of the first `want` members reads the room with `want` members."""
    return all(counts.get(name) == want for name in order[:want])


def stage_part_room(ctx: Ctx) -> None:
    """One private room of everybody, founded by the first member, each other admitted in turn. Part 0 invites and
    waits; every part accepts and voices for its own members."""
    box, members, order = ctx.values["part_box"], ctx.values["part_members"], ctx.values["part_order"]
    sizes, nodes = ctx.values["part_sizes"], {n.name: n for n in ctx.mesh.people}
    if PART == 0:
        founder = nodes[order[0]]
        st, made = founder.api("POST", "/v1/communities", {"name": "scale room", "private": True})
        room = (made or {}).get("community_id") if isinstance(made, dict) else None
        if not room:
            raise MeshError(f"no room: {st} {made}")
        box.put("room", {"room": room})
    else:
        room = box.wait("room", left(ctx, 600), "the room")["room"]
    keeper = Keeper(box, list(nodes.values()), room)
    keeper.start()
    ctx.values.update(part_room=room, part_keeper=keeper)
    if PART != 0:
        seated = box.wait("seated", left(ctx, MINUTES * 60), "the room's seating")
        ctx.step("part:room", proves="the room is seated as far as the founder's part took it", **seated)
        ctx.values["part_seated"] = int(seated["people"])
        if int(seated["people"]) < len(order):
            save_room_views(ctx, room, keeper)
        return
    secs, people, t_all = [], 1, time.monotonic()
    for want, name in enumerate(order[1:], 2):
        t = time.monotonic()
        st, body = founder.api("POST", f"/v1/communities/{room}/members", {"key_id": members[name]["person"]})
        if st not in (200, 201, 202):
            ctx.step.fail(f"part:invite_NOT:{name}", "the invitation did not leave", [founder],
                          r"invit|binding|fetch|route|dial", status=st, body=str(body)[:200])
            break
        end = time.monotonic() + left(ctx, ctx.args.arrive_wait)
        while True:
            counts = dict(keeper.counts)
            for i in range(1, len(sizes)):
                counts.update((box.get(f"room/{i}") or {}).get("counts") or {})
            if seated_everywhere(counts, order, want):
                break
            if time.monotonic() >= end:
                break
            time.sleep(1.0)
        if not seated_everywhere(counts, order, want):
            ctx.step.fail(f"part:seated_NOT:{name}", f"not every node reads {want} members", [founder],
                          r"room|widening|accept|proposal|binding|deliver",
                          reads={k: counts.get(k) for k in order[:want]})
            break
        secs.append(round(time.monotonic() - t, 1))
        people = want
        ctx.step(f"part:seated:{name}", proves=f"every node reads the room with {want} members", secs=secs[-1],
                 part=members[name]["part"])
    seated = {"people": people, "secs_each": secs, "room_secs": round(time.monotonic() - t_all, 1)}
    if people < len(order):
        seated["time_up"] = time.monotonic() >= ctx.values["part_end"] - 5
        save_room_views(ctx, room, keeper)
    box.put("seated", seated)
    ctx.values["part_seated"] = people
    setup(ctx)["room"] = {**seated, "asked": len(order)}
    save_setup(ctx)
    print("SETUP " + json.dumps({"room_people": people, "asked": len(order), **seated}), flush=True)


# ── a call ──────────────────────────────────────────────────────────────────


def schedule(plan: cs.Plan, now: float, pace_s: float, settle_s: float, warm_s: float, secs: float) -> Dict[str, Any]:
    """When each member presses, and when the media starts and stops, as times of day."""
    first = now + AHEAD_S
    start = first + plan.people * pace_s + settle_s
    return {"cell": plan.cell, "first_press": first, "pace_s": pace_s, "start_ns": int(start * 1e9),
            "stop_ns": int((start + warm_s + secs) * 1e9), "warm_s": warm_s}


def connected(view: Any) -> int:
    """How many others this node says are connected in its call (-1: it is in no call)."""
    joined = (view or {}).get("joined") or {} if isinstance(view, dict) else {}
    if not joined:
        return -1
    return sum(1 for p in (joined.get("in_call") or {}).get("people") or [] if p.get("connected"))


def local_call(ctx: Ctx, index: int, plan: cs.Plan, doc: Dict[str, Any], sleep: Callable[[float], None] = time.sleep,
               now: Callable[[], float] = time.time) -> Dict[str, Any]:
    """This part's half of one call: its members press at their times, press again when their node is in no call,
    send and receive from `start_ns` to `stop_ns`, and what its nodes cost is read over the measured part."""
    room, order, members = ctx.values["part_room"], ctx.values["part_order"], ctx.values["part_members"]
    names = order[:plan.people]
    mine = [(g, n) for g, name in enumerate(names) for n in ctx.mesh.people if n.name == name]
    work = ctx.mesh.work / "parts" / f"c{index:02d}"
    work.mkdir(parents=True, exist_ok=True)
    rec: Dict[str, Any] = {"part": PART, "cell": plan.cell, "names": [n.name for _, n in mine], "joins": {},
                           "schedule": doc}
    start, stop, t0 = doc["start_ns"] / 1e9, doc["stop_ns"] / 1e9, doc["start_ns"] / 1e9 + doc["warm_s"]
    last_press = doc["first_press"] + (plan.people - 1) * doc["pace_s"]
    pressed: Dict[str, float] = {}
    try:
        while now() < start - 8:
            for g, n in mine:
                j = rec["joins"].setdefault(n.name, {"status": None, "again": [], "all_s": None, "in_s": None})
                due = doc["first_press"] + g * doc["pace_s"]
                if n.name not in pressed:
                    if now() < due:
                        continue
                    st, _ = n.api("POST", f"/v1/chat/{room}/call", cs.join_body(plan.video, plan.relay[g]))
                    j["status"], pressed[n.name] = st, now()
                    continue
                k = connected(n.api("GET", f"/v1/chat/{room}/call")[1])
                if k < 0 and now() - pressed[n.name] > AGAIN_S:
                    st, _ = n.api("POST", f"/v1/chat/{room}/call", cs.join_body(plan.video, plan.relay[g]))
                    j["again"].append(f"{now() - due:.0f}s:{st}")
                    pressed[n.name] = now()
                if k >= 0 and j["in_s"] is None:
                    j["in_s"] = round(now() - due, 1)
                if k >= plan.people - 1 and j["all_s"] is None and now() >= last_press:
                    j["all_s"] = round(now() - last_press, 1)
            sleep(1.0)
        asked = [n.api("POST", f"/v1/chat/{room}/call/layers", {"member": members[names[m]]["person"],
                                                                 "policy": "audio_only"})[0]
                 for g, n in mine for v, m in plan.sound_only if v == g]
        if plan.sound_only:
            rec["sound_only_asked"] = {"asked": len(asked), "taken": sum(1 for st in asked if st in (200, 204))}
        clips = os.environ.get("HARNESS_SCALE_CLIPS") or str(ctx.mesh.work / "clips")
        tags = {name: (name.encode() + b"\0" * 8)[:8].hex() for name in names}
        procs = []
        for g, n in mine:
            video = plan.send[g] if plan.send[g] != "audio" else None
            job = {"url": n.url, "room": room, "name": n.name, "tag": tags[n.name],
                   "tags": {v: k for k, v in tags.items()}, "clips": clips, "video": video,
                   "video_of": {names[t]: plan.send[t] for t in plan.senders if plan.send[t] != "audio"},
                   "start_ns": doc["start_ns"], "stop_ns": doc["stop_ns"], "phase_s": g * 0.137,
                   "send": g in plan.senders, "out": str(work / f"{n.name}.json")}
            (work / f"{n.name}.job").write_text(json.dumps(job))
            procs.append(subprocess.Popen([sys.executable, "-m", "ciris_harness.server.av_member",
                                           str(work / f"{n.name}.job")], env={**os.environ, "AV_TOKEN": n.token},
                                          stderr=open(work / f"{n.name}.err", "wb")))
        sleep(max(0.0, t0 - now()))
        c0, w0 = [cs.cpu_seconds(n.proc.pid) for _, n in mine], time.monotonic()
        host0 = cs._host() if Path("/proc/stat").exists() else None
        numbers = cs.Numbers([n for _, n in mine], room).start()
        sleep(max(0.0, stop - now()))
        c1, span = [cs.cpu_seconds(n.proc.pid) for _, n in mine], max(time.monotonic() - w0, 1e-9)
        host1 = cs._host() if host0 else None
        numbers.end()
        for p in procs:
            try:
                p.wait(timeout=30)
            except subprocess.TimeoutExpired:
                p.kill()
        rec["cores"] = {n.name: (None if a is None or b is None else round((b - a) / span, 2))
                        for (_, n), a, b in zip(mine, c0, c1)}
        if host0 and host1:
            rec["host_cpu_pct"] = round(100 * (1 - (host1[1] - host0[1]) / max(1, host1[0] - host0[0])), 1)
        rec["numbers"] = None if numbers.absent else numbers.rows
        rec["where"] = {m["node"]: [name, m["part"]] for name, m in ctx.values["part_members"].items() if m.get("node")}
        rec["not_in"], rec["died"] = [], {}
        for _, n in mine:
            if (work / f"{n.name}.json").exists():
                continue
            said = (work / f"{n.name}.err").read_text(errors="replace")[-300:]
            if cs.not_let_in(said):
                rec["not_in"].append(n.name)
            else:
                rec["died"][n.name] = said
    finally:
        for _, n in mine:
            n.api("DELETE", f"/v1/chat/{room}/call")
    (work / "part.json").write_text(json.dumps(rec), encoding="utf-8")
    return rec


def stage_part_calls(ctx: Ctx) -> None:
    """The calls, one after another. Part 0 plans each and says when; every part runs its half and says it is done."""
    box, sizes, seated = ctx.values["part_box"], ctx.values["part_sizes"], ctx.values["part_seated"]
    plans = cs.plans_of(cs.CELLS)
    try:
        c = 0
        while True:
            if PART == 0:
                if c >= len(plans) or ctx.values["part_end"] - time.monotonic() < 120:
                    box.put(f"cell/{c}", {"end": True, "planned": len(plans), "run": c})
                    break
                plan = plans[c]
                if plan.people > seated:
                    doc: Dict[str, Any] = {"skip": f"{plan.people} people, and the room seated {seated}",
                                           "cell": plan.cell}
                else:
                    doc = schedule(plan, time.time(), PACE_S, cs.SETTLE_S, cs.WARM_S, cs.SECS)
                box.put(f"cell/{c}", doc)
            else:
                doc = box.wait(f"cell/{c}", left(ctx, MINUTES * 60), f"call {c}")
                if doc.get("end"):
                    break
            if doc.get("skip"):
                ctx.step.skip(f"part:call:{c}", doc["skip"])
                setup(ctx).setdefault("not_run", []).append({"cell": doc["cell"], "why": doc["skip"]})
                save_setup(ctx)
            else:
                plan, = cs.plans_of(doc["cell"])
                rec = local_call(ctx, c, plan, doc)
                box.put(f"done/{c}/{PART}", {"part": PART, "not_in": rec["not_in"], "died": sorted(rec["died"])})
                ctx.step(f"part:call:{c}", proves="this part's half of the call is recorded", cell=doc["cell"],
                         members=rec["names"], not_in=rec["not_in"], died=rec["died"],
                         again={k: v["again"] for k, v in rec["joins"].items() if v["again"]})
                if PART == 0:
                    box.wait_all([f"done/{c}/{i}" for i in range(len(sizes))],
                                 left(ctx, cs.SECS + cs.WARM_S + 300), f"call {c}: the other parts")
                    time.sleep(5)
            c += 1
    finally:
        ctx.values["part_keeper"].done.set()
        save_links(ctx)


# ── every part's records, as one ────────────────────────────────────────────


def merge(records: Path) -> List[Dict[str, Any]]:
    """Every part's records under `records`, as the rows `call_scale` prints. Prints SETUP, SCALE and TARGET lines."""
    setups = [json.loads(p.read_text()) for p in sorted(records.rglob("parts/setup.json"))]
    if not setups:
        raise MeshError(f"no part's records under {records} (a part writes <work>/parts/setup.json)")
    lead = next((s for s in setups if s.get("part") == 0), setups[0])
    sizes = lead["layout"]
    order = [x for part in names_of(sizes) for x in part]
    missing = sorted(set(range(len(sizes))) - {s["part"] for s in setups})
    print("SETUP " + json.dumps({"parts": len(sizes), "people": len(order), "parts_without_a_record": missing,
                                 "systems": {str(s["part"]): s.get("system") for s in setups}}), flush=True)
    if lead.get("room"):
        print("SETUP " + json.dumps({"room_people": lead["room"]["people"], "room_asked": lead["room"]["asked"],
                                     "room_secs": lead["room"]["room_secs"],
                                     "seated_secs_each": lead["room"]["secs_each"]}), flush=True)
    codes = [x for s in setups for x in (s.get("codes") or {}).get("secs_each") or []]
    if codes:
        print("SETUP " + json.dumps({"adds": len(codes), "add_secs_mid": cs._mid(codes), "add_secs_most": max(codes)}),
              flush=True)
    rows: List[Dict[str, Any]] = []
    cells = sorted({p.parent.name for p in records.rglob("parts/c*/part.json")})
    for cell in cells:
        parts = [json.loads(p.read_text()) for p in sorted(records.rglob(f"parts/{cell}/part.json"))]
        plan, = cs.plans_of(parts[0]["cell"])
        doc, names = parts[0]["schedule"], order[:plan.people]
        row: Dict[str, Any] = {"people": plan.people, "profile": "+".join(plan.profiles) or "audio",
                               "senders": len(plan.senders), "cell": plan.cell,
                               "parts": sorted(p["part"] for p in parts)}
        if plan.shape:
            row.update(shape=plan.shape, target=plan.target, counted=plan.counted)
        recs, found = {}, {p.stem: p for p in records.rglob(f"parts/{cell}/p*.json") if p.stem in names}
        not_in = sorted({x for p in parts for x in p.get("not_in") or []} | (set(names) - set(found)))
        for name in names:
            recs[name] = (json.loads(found[name].read_text()) if name in found
                          else {"name": name, "sent": [], "got": {}})
        if not_in:
            row["not_in"] = not_in
        died = {k: v for p in parts for k, v in (p.get("died") or {}).items()}
        if died:
            row["died"] = {k: v[-160:] for k, v in died.items()}
        joins = {k: v for p in parts for k, v in p["joins"].items()}
        alls = [joins.get(name, {}).get("all_s") for name in names]
        row["everybody_connected_s"] = None if None in alls else max(alls)
        row["in_s"] = [joins.get(name, {}).get("in_s") for name in names]
        row["pressed_again"] = sorted(f"{k}@{a}" for k, v in joins.items() for a in v["again"])
        t0, t1 = doc["start_ns"] + int(doc["warm_s"] * 1e9), doc["stop_ns"]
        cs.media_figures(row, plan, names, recs, doc["start_ns"], t0, t1)
        cores = {k: v for p in parts for k, v in (p.get("cores") or {}).items()}
        numbers = {k: v for p in parts for k, v in (p.get("numbers") or {}).items()}
        cs.role_figures(row, plan, names, [cores.get(name) for name in names], cs.by_node_of(numbers))
        where = {k: v for p in parts for k, v in (p.get("where") or {}).items()}
        if numbers:
            row["numbers"] = cs.numbers_of(numbers)
            row["links"] = links_of(numbers, where)
        row.update(cs._cores([cores.get(name) for name in names]))
        hosts = [p["host_cpu_pct"] for p in parts if p.get("host_cpu_pct") is not None]
        row["host_cpu_pct_most"] = max(hosts, default=None)
        asked = [p["sound_only_asked"] for p in parts if p.get("sound_only_asked")]
        if asked:
            row["sound_only_asked"] = {k: sum(a[k] for a in asked) for k in ("asked", "taken")}
        print("SCALE " + json.dumps(row), flush=True)
        row["mesh"] = mesh_report.call_mesh(names, plan.roles, machines_of(setups), {k: v[0] for k, v in where.items()},
                                            recs, numbers, t0, t1, not_in)
        rows.append(row)
    print(table(rows), flush=True)
    for shape in dict.fromkeys(r["shape"] for r in rows if r.get("shape")):
        mine = [r for r in rows if r.get("shape") == shape]
        best = max(mine, key=lambda r: r.get("reached", 0))
        print("TARGET " + json.dumps({"shape": shape, "target": best["target"], "reached": best.get("reached", 0),
                                      "in_a_call_of": best["people"], "largest_asked": max(r["people"] for r in mine)}),
              flush=True)
    return rows


def links_of(numbers: Dict[str, List[Any]], where: Dict[str, List[Any]]) -> Dict[str, Any]:
    """Each node's legs at its last sample, by where the other end is (this machine, another machine, or a node no
    part named) and by whether the leg is direct or goes through another node. With what each kind carried. The
    point of a mesh on the production mesh: the canonical introduces the nodes, and the media goes direct."""
    part_of = {name: part for name, part in where.values()}
    out: Dict[str, Dict[str, float]] = {}
    for name, got in numbers.items():
        if not got:
            continue
        for leg in (got[-1][1] or {}).get("legs") or []:
            other = where.get(str(leg.get("member")))
            if other is None:
                place = "unknown"
            else:
                place = "same_machine" if other[1] == part_of.get(name) else "other_machine"
            # `Direct` is a punched path and `Neighbour` one hop over a shared interface: nobody is in between.
            kind = ("direct" if mesh_report.kind_of(leg.get("path")) in (mesh_report.DIRECT, mesh_report.NEAR)
                    else "through_another")
            slot = out.setdefault(place, {"direct": 0, "through_another": 0, "direct_kbps": 0.0, "through_another_kbps": 0.0})
            slot[kind] += 1
            slot[kind + "_kbps"] = round(slot[kind + "_kbps"] + (leg.get("send_bps") or 0) / 1000, 1)
    return out


def _direct(r: Dict[str, Any]) -> str:
    """`5/6`: the legs between machines that are direct, of all the legs between machines."""
    far = (r.get("links") or {}).get("other_machine")
    return "-" if not far else f"{far['direct']}/{far['direct'] + far['through_another']}"


def table(rows: List[Dict[str, Any]]) -> str:
    out = ["| cell | people | senders | everybody connected s | not let in | video arrived | decodable | frozen | "
           "late | p50/p95 ms | audio arrived | cores/node | busiest machine | direct between machines |",
           "|" + "---|" * 14]
    for r in rows:
        v, a = r.get("video") or {}, r.get("audio") or {}
        g = lambda k: v.get(k, "-")  # noqa: E731
        m = v or a
        cores = (r.get("cpu_cores") or {}).get("mean", "-")
        out.append(f"| {r['cell']} | {r['people']} | {r['senders']} | {r.get('everybody_connected_s')} | "
                   f"{len(r.get('not_in') or [])} | {g('arrived_pct')} | {g('decodable_pct')} | {g('frozen_pct')} | "
                   f"{m.get('late_pct')} | {m.get('p50_ms')}/{m.get('p95_ms')} | {a.get('arrived_pct')} | {cores} | "
                   f"{r.get('host_cpu_pct_most')} | {_direct(r)} |")
    return "\n".join(out)


def machines_of(setups: List[Dict[str, Any]]) -> Dict[str, Tuple[int, str]]:
    """name -> (its part, that part's system), from the layout: a part that ended early named no members."""
    system = {s["part"]: s.get("system") or "" for s in setups}
    for s in setups:
        system.update({m["part"]: m["system"] for m in (s.get("members") or {}).values() if m.get("system")})
    return {name: (i, system.get(i, "")) for i, part in enumerate(names_of(setups[0]["layout"])) for name in part}


def run_of(records: Path) -> Dict[str, Any]:
    """What the report says above the calls: who met where, the room, the mesh the devices formed, what was not run."""
    setups = [json.loads(p.read_text()) for p in sorted(records.rglob("parts/setup.json"))]
    lead = next(s for s in setups if s.get("part") == 0) if any(s.get("part") == 0 for s in setups) else setups[0]
    machines = machines_of(setups)
    names = [x for part in names_of(lead["layout"]) for x in part]
    where = {m["node"]: name for name, m in (lead.get("members") or {}).items() if m.get("node")}
    for p in records.rglob("parts/c*/part.json"):
        where.update({k: v[0] for k, v in (json.loads(p.read_text()).get("where") or {}).items()})
    said: Dict[str, List[Dict[str, Any]]] = {}
    for p in records.rglob("parts/mesh_links.json"):
        said.update(json.loads(p.read_text()))
    for p in records.rglob("*.node.log"):                 # records from before a part wrote its links down
        said.setdefault(p.name.split(".")[0], mesh_report.links_in(p.read_text(encoding="utf-8", errors="replace")))
    boxes: Dict[int, List[str]] = {}
    for name in names:
        boxes.setdefault(machines[name][0], []).append(mesh_report.system_words(machines[name][1]))
    met = {"canonical": "met on the production mesh", "own": "met on a node of the run's own"}.get(lead.get("reach") or "", "")
    each: Dict[str, int] = {}
    for v in boxes.values():
        each[v[0]] = each.get(v[0], 0) + len(v)
    about = (f"{len(names)} people on {len(boxes)} machines: " + ", ".join(f"{k} on {system}" for system, k in each.items())
             + "." + (f" They {met}." if met else "") + (f" Server: {lead['build']}." if lead.get("build") else ""))
    before = mesh_report.links_before(names, machines, where, said) if any(said.values()) else None
    if before and lead.get("room"):
        for p in before["people"][lead["room"]["people"]:]:
            p["not_in"] = "not in the room"
    return {"title": "One call on several machines", "about": about, "room": lead.get("room"), "not_run": lead.get("not_run"),
            "before": before}


def merge_main(argv: List[str]) -> int:
    import argparse  # noqa: PLC0415
    ap = argparse.ArgumentParser(prog="ciris-harness server call_parts_merge", description=merge.__doc__)
    ap.add_argument("--records", type=Path, required=True, help="a directory that holds every part's --work")
    ap.add_argument("--out", type=Path, help="write the rows here as JSON")
    ap.add_argument("--report", type=Path, help="write report.html, report.md and a picture of each call in this folder")
    a = ap.parse_args(argv)
    try:
        rows = merge(a.records)
        if a.report:
            print(f"REPORT {mesh_report.write(a.report, run_of(a.records), rows)}", flush=True)
    except MeshError as e:
        print(f"call_parts_merge: {e}", file=sys.stderr)
        return 2
    if a.out:
        a.out.write_text(json.dumps(rows), encoding="utf-8")
    return 0


def _part_names() -> List[str]:
    try:
        return names_of(layout_of(LAYOUT))[PART]
    except (MeshError, IndexError):
        return ["p00"]


STAGES = {"part_boot": stage_part_boot, "part_hello": stage_part_hello, "part_codes": stage_part_codes,
          "part_room": stage_part_room, "part_calls": stage_part_calls}
SCENARIOS = {"call_part": ("scale-part", ["part_boot", "part_hello", "part_codes", "part_room", "part_calls"])}
PLANS = {"part_boot": "this part's nodes, claimed, dialing what the parts meet on",
         "part_hello": "every part says who its members are",
         "part_codes": "this part's members add the others by contact code",
         "part_room": "one private room of everybody, across the parts",
         "part_calls": "one call per cell across the parts, each part recording its half"}
TOPOLOGIES = {"scale-part": {"nodes": [{"id": x} for x in _part_names()]}}
