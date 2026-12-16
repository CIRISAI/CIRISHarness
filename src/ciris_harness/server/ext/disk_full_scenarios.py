"""A node that runs out of disk space steps back, says so, and recovers.

`disk_full` gives one node a cap of 1 GB (`retention.max_disk_gb`), then grows
a sparse file in its home until the space left crosses each limit. The file
takes no real disk space, but the node counts it, as it counts its database,
its write-ahead log and its logs.

With no room left the node must refuse a file by name, report itself degraded,
and still send and receive messages, withdraw a file and start again. Once the
file is gone it must take files again without a restart.

This tests the node's own cap. It does not test a disk that is really full
(writes failing with ENOSPC): that needs a small mounted disk.
"""
from __future__ import annotations

import base64
import os
import sqlite3
import time
from typing import Any, Dict, List, Optional, Tuple

from ciris_harness.server.mesh import MeshError, Node
from ciris_harness.server.scenarios import Ctx, deliver

PATTERNS = r"disk:|disk_full|storage|degraded|retention\.max_disk"
CAP_GB = 1
MB = 1_000_000
# The node looks every 15 s and walks its files every 60 s.
LOOKS = 100
# Space left for each level, between the limits of a 1 GB cap
# (402, 268 and 134 MB).
LEFT_AT = (("low", 335 * MB), ("very_low", 200 * MB), ("full", 60 * MB))


def _disk(n: Node) -> Dict[str, Any]:
    st, body = n.api("GET", "/v1/node/state")
    body = body if isinstance(body, dict) else {}
    disk = body.get("disk") or (body.get("data") or {}).get("disk")
    return disk if st == 200 and isinstance(disk, dict) else {"status": st, "body": str(body)[:200]}


def _warning(n: Node) -> Tuple[Optional[str], Optional[str]]:
    """Health's status, and its word about the disk."""
    _, body = n.api("GET", "/v1/health")
    data = (body or {}).get("data") or {} if isinstance(body, dict) else {}
    said = next((w for w in data.get("warnings") or [] if w.get("code") == "resource.disk_space"), None)
    return data.get("status"), (said or {}).get("message")


def _until(n: Node, level: str, wait: float = LOOKS) -> Tuple[Dict[str, Any], float]:
    t0 = time.monotonic()
    disk = _disk(n)
    while disk.get("level") != level and time.monotonic() - t0 < wait:
        time.sleep(3)
        disk = _disk(n)
    return disk, round(time.monotonic() - t0, 1)


def _send_file(n: Node, room: str, name: str, size: int) -> Tuple[int, Any]:
    data = base64.b64encode(os.urandom(size)).decode()
    return n.api("POST", f"/v1/chat/{room}/files", {"name": name, "data_base64": data})


def _blob_bytes(n: Node) -> int:
    db = next(p for p in n.home.rglob("ciris_engine.db"))
    c = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=10)
    try:
        return int(c.execute("select coalesce(sum(length(bytes_inline)), 0) from federation_blobs").fetchone()[0])
    finally:
        c.close()


def _refused(answer: Any) -> bool:
    return "files.disk_full" in str(answer)


def _levels(ctx: Ctx, a: Node, filler: Any) -> bool:
    base = _disk(a).get("footprint_bytes")
    if not isinstance(base, int) or base > 500 * MB:
        ctx.step.fail("disk:footprint_NOT", "the node must report what it keeps on disk, and a new node keeps little",
                      [a], PATTERNS, footprint_bytes=base)
        return False
    for level, left in LEFT_AT:
        with open(filler, "wb") as f:
            f.truncate(CAP_GB * 1000 * MB - base - left)
        disk, secs = _until(a, level)
        status, words = _warning(a)
        ctx.step(f"disk:{level}", proves="the node sees the space go, whatever takes it", secs=secs, disk=disk,
                 health=status, words=words)
        if disk.get("level") != level:
            ctx.step.fail(f"disk:{level}_NOT", f"with {left // MB} MB left under its cap the node must be at {level}",
                          [a], PATTERNS)
            return False
        if bool(words) != (level != "low"):
            ctx.step.fail(f"disk:{level}:words_NOT", "health names the disk from very_low on, not before", [a], PATTERNS)
    if status != "degraded":
        ctx.step.fail("disk:degraded_NOT", "a node that refuses files is degraded", [a], PATTERNS, health=status)
    return True


def stage_disk_full(ctx: Ctx) -> None:
    people: List[Node] = [p for p in ctx.mesh.people if p.token][:2]
    room = ctx.values.get("room")
    if len(people) < 2 or not room:
        raise MeshError("disk_full follows a chat between two people")
    a, b = people
    wait = ctx.args.arrive_wait
    st, kept = _send_file(a, room, "before.bin", 200_000)
    st_cap, said = a.api("POST", "/v1/config", {"key": "retention.max_disk_gb", "value": CAP_GB})
    t0 = time.monotonic()
    while not _disk(a).get("cap_bytes") and time.monotonic() - t0 < 60:
        time.sleep(2)
    disk, _ = _until(a, "normal", 5)
    ctx.step("disk:capped", file_before=st, config=st_cap, disk=disk)
    if st not in (200, 201) or not disk.get("cap_bytes") or disk.get("level") != "normal":
        ctx.step.fail("disk:capped_NOT", "a running node must take up its cap and have room under it", [a], PATTERNS,
                      answer=str(said)[:200])
        return
    filler = a.home / "filler.bin"
    if not _levels(ctx, a, filler):
        return

    st, answer = _send_file(a, room, "refused.bin", 200_000)
    ctx.step("disk:full:file", proves="a file is refused by name", status=st, answer=str(answer)[:200])
    if st != 507 or not _refused(answer):
        ctx.step.fail("disk:full:file_NOT", "a full node must refuse a file with files.disk_full", [a], PATTERNS)
    for src, dst in ((a, b), (b, a)):
        deliver(ctx, src, dst, room, f"disk full, {src.name} {os.urandom(3).hex()}", wait, label=":disk_full")
    held = _blob_bytes(a)
    st_b, sent = _send_file(b, room, "from_b.bin", 3_000_000)
    time.sleep(45)
    ctx.step("disk:full:arriving", proves="recorded, not judged: whether a file nobody opened is still fetched "
             "(CIRISEdge 47.4.4 has no call to hold it)", status=st_b, stored_bytes=_blob_bytes(a) - held)
    row = (kept or {}).get("attestation_id") if isinstance(kept, dict) else None
    st, answer = a.api("DELETE", f"/v1/files/{row}")
    ctx.step("disk:full:withdraw", status=st, answer=str(answer)[:160])
    if st not in (200, 202, 204):
        ctx.step.fail("disk:full:withdraw_NOT", "a full node must still let its person withdraw a file", [a], PATTERNS)
    code = a.stop()
    secs = a.start(health_timeout=ctx.args.ready_wait)
    if a.api("GET", "/v1/auth/me")[0] != 200:
        a.login()
    disk, seen = _until(a, "full")
    ctx.step("disk:full:restart", proves="a full node still starts", exit_code=code, health_secs=secs, level_secs=seen,
             level=disk.get("level"))
    if disk.get("level") != "full":
        ctx.step.fail("disk:full:restart_NOT", "a full node must know it after a restart", [a], PATTERNS)
    deliver(ctx, b, a, room, f"disk full, restarted {os.urandom(3).hex()}", max(wait, 120), label=":disk_full_restart")

    pid = a.proc.pid if a.proc else None
    filler.unlink()
    disk, secs = _until(a, "normal")
    status, words = _warning(a)
    st, answer = _send_file(a, room, "after.bin", 200_000)
    ctx.step("disk:room_again", proves="space returns and the node goes on by itself", secs=secs, disk=disk,
             health=status, words=words, file=st, same_process=bool(a.proc and a.proc.pid == pid))
    if disk.get("level") != "normal" or words or st not in (200, 201):
        ctx.step.fail("disk:room_again_NOT", "with space again the node must take files without a restart", [a],
                      PATTERNS, answer=str(answer)[:200])
    t0 = time.monotonic()
    while _blob_bytes(a) - held < 3_000_000 and time.monotonic() - t0 < 180:
        time.sleep(3)
    ctx.step("disk:room_again:arrived", proves="recorded, not judged: the file sent meanwhile",
             secs=round(time.monotonic() - t0, 1), stored_bytes=_blob_bytes(a) - held, sent=str(sent)[:80])


STAGES = {"disk_full": stage_disk_full}
SCENARIOS: Dict[str, Tuple[str, List[str]]] = {
    "disk_full": ("pair-codes-only", ["boot", "claim", "codes", "codes_chat", "disk_full"]),
}
PLANS = {
    "disk_full": "a node at its disk cap refuses files by name, keeps its messages going, starts again, and takes "
                 "files again once there is room",
}
