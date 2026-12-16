"""What each node still holds after a person withdraws what they wrote.

`withdraw_own_copy` (two people, one of them with a later device): a message, a
small file (its bytes ride in its row), a file kept as one blob and a file kept
in chunks are written on the person's first device, read on all three nodes and
withdrawn on that device. Each node's store is read (read-only) before and
after: the words and the file bytes are counted apart.

CC 2.4.1.1: the person's own devices keep their copy; everybody else's is cut.
"""
from __future__ import annotations

import base64
import os
import sqlite3
import time
from typing import Any, Dict, List, Optional, Set, Tuple

from ciris_harness.server.mesh import MeshError, Node, wait_for
from ciris_harness.server.scenarios import Ctx

PATTERNS = r"withdraw|cut|blob|chunk|file"
#: How long the cut may take after the withdrawal reads as one.
SETTLE_S = 12
FILES = (("small_file", 8_000), ("blob_file", 200_000), ("chunked_file", 3_000_000))


def _store(n: Node) -> Dict[str, Set[Tuple[str, int]]]:
    """The node's content blobs (with the bytes really stored, not the size a
    manifest records for its whole file), its rows, and its file receipts."""
    db = next(p for p in n.home.rglob("ciris_engine.db"))
    c = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=10)
    try:
        blobs = {(r[0].hex() if isinstance(r[0], bytes) else str(r[0]), int(r[1] or 0))
                 for r in c.execute("select sha256, length(bytes_inline) from federation_blobs")}
        rows = {(str(r[0].hex() if isinstance(r[0], bytes) else r[0]), 0)
                for r in c.execute("select distinct row_id from ceg_statements")}
        receipts = {(str(r[0].hex() if isinstance(r[0], bytes) else r[0]), 0)
                    for r in c.execute("select distinct row_id from ceg_statements where family = 'custody:.kind'")}
    finally:
        c.close()
    return {"blobs": blobs, "rows": rows, "receipts": receipts}


def stage_withdraw_own_copy(ctx: Ctx) -> None:
    new, owner, room = ctx.values.get("device_new"), ctx.values.get("device_owner"), ctx.values.get("room")
    if not (new and owner and room):
        raise MeshError("withdraw_own_copy follows add_device and a chat both devices read")
    peer = next(p for p in ctx.mesh.people if p.token and p is not owner and p is not new)
    nodes: List[Node] = [owner, new, peer]
    own = {owner.name, new.name}
    wait = max(ctx.args.arrive_wait, 120)

    def message() -> Tuple[Optional[str], Any]:
        text = f"own copy {os.urandom(3).hex()}"
        owner.say(room, text, seating_wait=wait)

        def seen(n: Node) -> Optional[str]:
            m = next((m for m in n.messages(room) if m.get("body") == text), None)
            return m.get("attestation_id") if m else None
        return wait_for("the author to read the message", lambda: seen(owner), wait), seen

    def file(label: str, size: int) -> Tuple[Optional[str], Any]:
        data = os.urandom(size)
        st, up = owner.api("POST", f"/v1/chat/{room}/files",
                           {"name": f"{label}.bin", "data_base64": base64.b64encode(data).decode()})
        fid = (up or {}).get("attestation_id") if isinstance(up, dict) else None
        ctx.step(f"own_copy:{label}:written", status=st, size=size, bytes_in_row=(up or {}).get("bytes_in_row"),
                 answer=None if fid else str(up)[:200])

        def seen(n: Node) -> Optional[str]:
            s, back = n.api("GET", f"/v1/chat/{room}/files/{fid}")
            same = s == 200 and base64.b64decode((back or {}).get("data_base64") or "") == data
            return fid if same else None
        return fid, seen

    for label, size in (("message", 0),) + FILES:
        before = {n.name: _store(n) for n in nodes}
        row, seen = message() if label == "message" else file(label, size)
        if not row:
            ctx.step.fail(f"own_copy:{label}:written_NOT", "the author's device did not take it", [owner], PATTERNS)
            continue
        for n in nodes:
            try:
                wait_for(f"{n.name} to open the {label}", lambda n=n: seen(n), wait, every=2)
            except MeshError:
                ctx.step(f"own_copy:{label}:not_opened:{n.name}")
        held = {n.name: _store(n) for n in nodes}
        ctx.step(f"own_copy:{label}:receipts", proves="how many file receipts this one item made",
                 new={n.name: len(held[n.name]["receipts"] - before[n.name]["receipts"]) for n in nodes})
        url = f"/v1/chat/{room}/messages/{row}/withdraw"
        st, body = owner.api("POST", url, {}) if label == "message" else owner.api("DELETE", f"/v1/files/{row}")
        ctx.step(f"own_copy:{label}:withdrawn", status=st, answer=str(body)[:200])
        if st != 200:
            ctx.step.fail(f"own_copy:{label}:withdrawn_NOT", "the author's device refused the withdrawal", [owner], PATTERNS)
            continue
        time.sleep(SETTLE_S)
        for n in nodes:
            after = _store(n)
            gained = held[n.name]["blobs"] - before[n.name]["blobs"]
            left = gained & after["blobs"]
            ctx.step(f"own_copy:{label}:{n.name}", own_device=n.name in own,
                     held_blobs=len(gained), held_bytes=sum(s for _, s in gained),
                     left_blobs=len(left), left_bytes=sum(s for _, s in left),
                     row_held=(row, 0) in held[n.name]["rows"], row_left=(row, 0) in after["rows"])
            kept = bool(gained) and left == gained and (row, 0) in after["rows"]
            cut = not left
            if n.name in own and not kept:
                ctx.step.fail(f"own_copy:{label}:kept_NOT:{n.name}", "the person's own device lost their own copy",
                              [n], PATTERNS)
            if n.name not in own and not cut:
                ctx.step.fail(f"own_copy:{label}:cut_NOT:{n.name}", "another person's node still holds what was "
                              "withdrawn", [n], PATTERNS)


STAGES = {"withdraw_own_copy": stage_withdraw_own_copy}
SCENARIOS: Dict[str, Tuple[str, List[str]]] = {
    "withdraw_own_copy": ("pair-plus-device", ["boot", "claim", "codes", "add_device", "codes_chat", "later_chat",
                                               "withdraw_own_copy"]),
}
PLANS = {"withdraw_own_copy": "after a person withdraws a message and files, their own devices keep their copy and "
                              "the other person's node holds none"}
