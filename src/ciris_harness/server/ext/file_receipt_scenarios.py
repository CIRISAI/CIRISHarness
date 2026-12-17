"""A file nobody opens still arrives, and everybody says so.

A file's bytes move only between two nodes that each hold the other's signed
receipt (`custody:ack:v1`). In a private room the receipt is signed by the
node's room key, so the server signs it when edge asks. A node that stores a
file and signs nothing is counted as not having it: the sender never sees the
delivery, and nobody can fetch the file from that node.

`files_unopened` (two people, one of them with a later device) writes a file
kept as one blob and a file kept in chunks and opens neither. Every node must
come to hold every stored object, and the WRITER's store must come to hold
exactly one `here` per object from each of the three room keys. Repeats are
counted: each is a row every member keeps. Then the chunked file is withdrawn
while the other person's node is off: once it is back, its last word on every
object must be `none`, or the others go on asking it. Whether that word reaches
the others is recorded only.

`files_unopened_roll` writes them on the OLD binary, then moves every node to
CIRIS_HARNESS_ROLL_TO: whatever receipts are missing must be signed after the
upgrade, without anybody opening a file.

`file_to_both_devices` turns the direction round: the person with ONE device
writes, and both devices of the other person must store each file, say so, and
open it with the bytes that were written. The later device counts as its
person's only through the binding it signed itself, so a node that does not
read that binding leaves it out, and only that device misses the file.
"""
from __future__ import annotations

import base64
import os
import sqlite3
import time
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

from ciris_harness.server.mesh import MeshError, Node
from ciris_harness.server.scenarios import Ctx

PATTERNS = r"receipt|blob|chunk|file"
FILES = (("blob_file", 200_000), ("chunked_file", 3_000_000))
# A file that has not arrived is waited for this long: edge's own retries run to
# two minutes, so a shorter wait cannot tell slow from stuck.
SETTLE_S = 360
# While it waits, how often the nodes' state is recorded.
TIMELINE_S = 30


def _db(n: Node) -> sqlite3.Connection:
    db = next(p for p in n.home.rglob("ciris_engine.db"))
    return sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=10)


def _blobs(n: Node) -> Set[bytes]:
    c = _db(n)
    try:
        return {bytes(r[0]) if isinstance(r[0], bytes) else bytes.fromhex(r[0])
                for r in c.execute("select sha256 from federation_blobs where bytes_inline is not null")}
    finally:
        c.close()


def _receipts(n: Node, objects: Set[bytes]) -> Dict[bytes, Dict[str, int]]:
    """For each object, how many receipts of each signing key `n` holds."""
    c = _db(n)
    try:
        held = [(bytes(k).hex(), bytes(b)) for k, b in
                c.execute("select kid, bytes from ceg_statements where family = 'custody:.kind' group by row_id")]
    finally:
        c.close()
    out: Dict[bytes, Dict[str, int]] = {o: {} for o in objects}
    for kid, b in held:
        for o in objects:
            if o in b:
                out[o][kid] = out[o].get(kid, 0) + 1
    return out


def _last_words(n: Node, objects: Set[bytes], row: str) -> Dict[str, Dict[bytes, str]]:
    """The newest `here` / `none` per object of each person but the writer of
    the file `row` (`iss`)."""
    c = _db(n)
    try:
        held = [(str(i), bytes(k), int(t), bytes(b)) for i, k, t, b in
                c.execute("select iss, kid, asserted_at_ms, bytes from ceg_statements "
                          "where family = 'custody:.kind' group by row_id order by asserted_at_ms")]
        writer = {str(r[0]) for r in c.execute("select iss from ceg_statements where row_id = ?", (bytes.fromhex(row),))}
    finally:
        c.close()
    out: Dict[str, Dict[bytes, str]] = {}
    for iss, _, _, b in held:
        if iss in writer:
            continue
        for o in objects:
            if o in b:
                at = b.find(b"custody_state") + len(b"custody_state") + 1
                out.setdefault(iss, {})[o] = b[at:at + 4].decode("latin-1")
    return out


def _counters(n: Node) -> Dict[str, int]:
    """Edge's own counts of this node's file plane."""
    st, body = n.api("GET", "/v1/federation/metrics")
    flat: Dict[str, int] = {}

    def walk(v: object) -> None:
        for k, x in (v.items() if isinstance(v, dict) else enumerate(v) if isinstance(v, list) else ()):
            if isinstance(x, (dict, list)):
                walk(x)
            elif isinstance(x, int) and x and isinstance(k, str) and ("blob" in k or "receipt" in k):
                flat[k] = x
    walk(body)
    return flat or {f"status_{st}": 1}


def _nodes(ctx: Ctx) -> Tuple[Node, Node, Node, str]:
    new, owner, room = ctx.values.get("device_new"), ctx.values.get("device_owner"), ctx.values.get("room")
    if not (new and owner and room):
        raise MeshError("files_unopened follows add_device and a chat both devices read")
    return owner, new, next(p for p in ctx.mesh.people if p.token and p is not owner and p is not new), room


def _settle(ctx: Ctx, label: str, nodes: List[Node], objects: Set[bytes], judged: bool, wait: float) -> None:
    """Wait until the writer holds one receipt of each key for each object."""
    owner, t0 = nodes[0], time.monotonic()
    arrived: Dict[str, float] = {}
    complete = None
    timeline: List[Dict[str, object]] = []
    while time.monotonic() - t0 < wait:
        for n in nodes:
            if n.name not in arrived and objects <= _blobs(n):
                arrived[n.name] = round(time.monotonic() - t0, 1)
        got = _receipts(owner, objects)
        if len(arrived) == len(nodes) and all(len(k) >= len(nodes) for k in got.values()):
            complete = round(time.monotonic() - t0, 1)
            break
        if time.monotonic() - t0 >= TIMELINE_S * (len(timeline) + 1):
            timeline.append({"s": round(time.monotonic() - t0), "stored": {n.name: len(objects & _blobs(n)) for n in nodes},
                             "counters": {n.name: _counters(n) for n in nodes}})
        time.sleep(2)
    if timeline:
        ctx.step(f"unopened:{label}:timeline", objects=len(objects), every_s=TIMELINE_S, at=timeline,
                 proves="recorded only: which node stood still, and since when")
    time.sleep(8)   # a repeat is written right after the first
    got = _receipts(owner, objects)
    keys = sorted({k for per in got.values() for k in per})
    per_key = {k[:8]: sum(1 for per in got.values() if k in per) for k in keys}
    rows = sum(c for per in got.values() for c in per.values())
    ctx.step(f"unopened:{label}:receipts", objects=len(objects), arrived_s=arrived, complete_s=complete,
             objects_receipted_by_key=per_key, receipt_rows=rows, expected_rows=len(objects) * len(nodes),
             proves="what the writer's own store says about who holds the file")
    ctx.step(f"unopened:{label}:counters", **{n.name: _counters(n) for n in nodes})
    if not judged:
        return
    for n in nodes:
        if n.name not in arrived:
            ctx.step.fail(f"unopened:{label}:arrived_NOT:{n.name}", "the file nobody opened is not stored here",
                          [n], PATTERNS)
    if complete is None:
        ctx.step.fail(f"unopened:{label}:receipted_NOT", "the writer does not hold a receipt from every node that "
                      "stores the file", nodes, PATTERNS)
    if rows > len(objects) * len(nodes):
        ctx.step.fail(f"unopened:{label}:repeated", f"{rows} receipts for {len(objects)} objects on {len(nodes)} "
                      "nodes", nodes, PATTERNS)


def _withdrawn_while_off(ctx: Ctx, owner: Node, peer: Node, row: str, objects: Set[bytes]) -> None:
    before = _last_words(peer, objects, row)
    ctx.step("unopened:withdraw:before", proves="what the other person's node said before",
             said=[sorted(w.values()) for w in before.values()])
    # It owes a `none` for what it said it holds, and for nothing else.
    objects = {o for words in before.values() for o, w in words.items() if w == "here"}
    if not objects:
        ctx.step("unopened:withdraw:skipped", proves="that node never said it holds the file, so it owes no `none`")
        return
    code = peer.stop()
    st, _ = owner.api("DELETE", f"/v1/files/{row}")
    time.sleep(5)
    secs = peer.start(health_timeout=ctx.args.ready_wait)
    if peer.token and peer.api("GET", "/v1/auth/me")[0] != 200:
        peer.login()
    t0, said = time.monotonic(), []
    while time.monotonic() - t0 < 180 and not _all_none(said, objects):
        time.sleep(2)
        said = [sorted(w.values()) for w in _last_words(peer, objects, row).values()]
    ctx.step("unopened:withdraw:after", status=st, exit_code=code, health_secs=secs,
             waited_s=round(time.monotonic() - t0, 1), said=said, still_stored=len(objects & _blobs(peer)))
    if not _all_none(said, objects):
        ctx.step.fail("unopened:withdraw:none_NOT", "the node that was off never said that it no longer holds the "
                      "withdrawn file", [peer], PATTERNS)
    time.sleep(10)
    heard = [sorted(w.values()) for w in _last_words(owner, objects, row).values()]
    ctx.step("unopened:withdraw:heard", said=heard, reached_the_others=_all_none(heard, objects),
             proves="recorded, not judged: persist 62.10.0 finds a chunked file's receipts by its manifest, which the "
                    "withdrawal deletes, so this word reaches nobody")


def _all_none(said: List[List[str]], objects: Set[bytes]) -> bool:
    return len(said) == 1 and len(said[0]) == len(objects) and set(said[0]) == {"none"}


def _write(ctx: Ctx, owner: Node, room: str, label: str, size: int, data: Optional[bytes] = None) -> Set[bytes]:
    before = _blobs(owner)
    data = os.urandom(size) if data is None else data
    st, up = owner.api("POST", f"/v1/chat/{room}/files",
                       {"name": f"{label}.bin", "data_base64": base64.b64encode(data).decode()})
    # A row's blind words are kept as a small blob too and get no receipt: the
    # file's objects are the ones the writer's own node receipted.
    objects = {o for o, per in _receipts(owner, _blobs(owner) - before).items() if per}
    ctx.values[f"unopened:{label}"] = (up or {}).get("attestation_id") if isinstance(up, dict) else None
    ctx.step(f"unopened:{label}:written", status=st, size=size, objects=len(objects),
             answer=None if st in (200, 201) else str(up)[:200])
    if st not in (200, 201) or len(objects) < (1 if size <= 1_000_000 else 2):
        ctx.step.fail(f"unopened:{label}:written_NOT", "the writer's node did not take it", [owner], PATTERNS)
        return set()
    return objects


def stage_files_unopened(ctx: Ctx) -> None:
    owner, new, peer, room = _nodes(ctx)
    for label, size in FILES:
        objects = _write(ctx, owner, room, label, size)
        if objects:
            _settle(ctx, label, [owner, new, peer], objects, True, max(ctx.args.arrive_wait, SETTLE_S))
        if objects and label == "chunked_file":
            _withdrawn_while_off(ctx, owner, peer, ctx.values[f"unopened:{label}"], objects)


def stage_file_unopened_alone(ctx: Ctx) -> None:
    """Only the file kept as one blob: nothing else is in the room to fetch."""
    owner, new, peer, room = _nodes(ctx)
    label, size = FILES[0]
    objects = _write(ctx, owner, room, label, size)
    if objects:
        _settle(ctx, label, [owner, new, peer], objects, True, max(ctx.args.arrive_wait, SETTLE_S))


def _opens(ctx: Ctx, n: Node, room: str, label: str, data: bytes) -> None:
    fid, t0, last = ctx.values.get(f"unopened:{label}"), time.monotonic(), (0, None)
    while time.monotonic() - t0 < ctx.args.arrive_wait:
        last = n.api("GET", f"/v1/chat/{room}/files/{fid}")
        if last[0] == 200:
            break
        time.sleep(2)
    body = last[1] if isinstance(last[1], dict) else {}
    same = last[0] == 200 and base64.b64decode(body.get("data_base64") or "") == data
    ctx.step(f"both_devices:{label}:opens:{n.name}", status=last[0], same=same,
             waited_s=round(time.monotonic() - t0, 1), proves="this device opens the bytes that were written")
    if not same:
        ctx.step.fail(f"both_devices:{label}:opens_NOT:{n.name}", "this device does not open the file as written",
                      [n], PATTERNS, status=last[0], answer=str({k: v for k, v in body.items() if k != "data_base64"})[:300])


def stage_file_to_both_devices(ctx: Ctx) -> None:
    """The other person writes; both devices of the first must get it. Nothing
    is opened before the receipts are judged."""
    owner, new, peer, room = _nodes(ctx)
    for label, size in FILES:
        data = os.urandom(size)
        objects = _write(ctx, peer, room, label, size, data)
        if not objects:
            continue
        _settle(ctx, label, [peer, owner, new], objects, True, max(ctx.args.arrive_wait, SETTLE_S))
        for n in (owner, new):
            _opens(ctx, n, room, label, data)
    ctx.step("both_devices:end:counters", **{n.name: _counters(n) for n in (peer, owner, new)},
             proves="recorded only: every node's file counters when the scenario ends")


def stage_files_unopened_roll(ctx: Ctx) -> None:
    to = os.environ.get("CIRIS_HARNESS_ROLL_TO", "").strip()
    if not to or not Path(to).is_file():
        ctx.step.fail("unopened:setup_NOT", "this stage needs CIRIS_HARNESS_ROLL_TO", [], "")
        return
    owner, new, peer, room = _nodes(ctx)
    nodes = [owner, new, peer]
    written = {label: _write(ctx, owner, room, label, size) for label, size in FILES}
    for label, objects in written.items():
        # On the OLD binary: recorded, not judged.
        _settle(ctx, f"{label}:old", nodes, objects, False, 90)
    for n in nodes:
        code = n.stop()
        n.binary = Path(to).resolve()
        secs = n.start(health_timeout=ctx.args.ready_wait)
        if n.token and n.api("GET", "/v1/auth/me")[0] != 200:
            n.login()
        ctx.step(f"unopened:rolled:{n.name}", exit_code=code, health_secs=secs)
    for label, objects in written.items():
        # An OLD node's repeats are already rows; only what is missing is judged.
        _settle(ctx, f"{label}:new", nodes, objects, False, max(ctx.args.arrive_wait, SETTLE_S))
        got = _receipts(owner, objects)
        if not objects or any(len(per) < len(nodes) for per in got.values()):
            ctx.step.fail(f"unopened:{label}:repaired_NOT", "after the upgrade the writer still lacks a receipt from "
                          "a node that stores the file", nodes, PATTERNS)


STAGES = {"files_unopened": stage_files_unopened, "file_unopened_alone": stage_file_unopened_alone,
          "files_unopened_roll": stage_files_unopened_roll, "file_to_both_devices": stage_file_to_both_devices}
_BEFORE = ["boot", "claim", "codes", "add_device", "codes_chat", "later_chat"]
SCENARIOS: Dict[str, Tuple[str, List[str]]] = {
    "files_unopened": ("pair-plus-device", [*_BEFORE, "files_unopened"]),
    "file_unopened_alone": ("pair-plus-device", [*_BEFORE, "file_unopened_alone"]),
    "files_unopened_roll": ("pair-plus-device", [*_BEFORE, "files_unopened_roll"]),
    "file_to_both_devices": ("pair-plus-device", [*_BEFORE, "file_to_both_devices"]),
}
PLANS = {
    "files_unopened": "two files nobody opens reach every node, and the writer holds one receipt per stored object "
                      "from each node",
    "file_unopened_alone": "one file nobody opens reaches every node, with no other file in the room",
    "files_unopened_roll": "files received on the OLD binary are receipted after the upgrade to CIRIS_HARNESS_ROLL_TO",
    "file_to_both_devices": "two files from the other person reach, and open on, both devices of a person with two",
}
