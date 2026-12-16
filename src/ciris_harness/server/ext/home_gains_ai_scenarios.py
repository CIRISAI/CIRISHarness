"""A home that ran without an AI stays the same node when one is added.

`home_gains_ai` claims a home on the binary, adds a contact and chats. The home
then starts the way agent 3.0 starts it (`fold_node.py`), on the same folder.
Its node must keep its id: contacts, the owner's binding, the room's seat and
the address peers dial all name that id. A message must still pass each way.
Last the AI goes again and the home starts bare once more.

`home_loses_ai` is the other way round: a home born with an AI starts bare,
then with the AI again. `home_set_up_without_ai` does that the way agent 3.0's
setup does when the person picks "Run without AI": the binary is started with
`--key-id ciris-agent-bootstrap`.

`home_switched_before` and `home_switched_before_plain` switch the home on the OLD
build, where it became a node without an owner, then move it to the new one
(`CIRIS_HARNESS_ROLL_TO`, and `CIRIS_HARNESS_ROLL_TO_FOLD_PYTHON` for its wheel):
its first start there, with the AI or plain, must bring the owner's node back
with nobody claiming again. `home_lost_ai_before` is the same for a home born
with an AI.

`--fold-python` names a Python whose `ciris_server` is the wheel under test; the
binary and the wheel should be the same build.
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Tuple

from ciris_harness.server.mesh import MeshError, Node, wait_for
from ciris_harness.server.scenarios import Ctx, _linked_to, deliver

PATTERNS = r"split|node key|ACTOR|owner|binding|pubkey_swap|ML-DSA"


def _who(n: Node) -> Dict[str, Any]:
    out = n.identity()
    ident = n.home / "identity"
    out["alias"] = (ident / "node_alias").read_text().strip() if (ident / "node_alias").exists() else None
    out["files"] = sorted(p.name for p in ident.iterdir() if p.is_file())
    return out


def _again(ctx: Ctx, label: str, a: Node, b: Node, before: Dict[str, Any], room: str) -> None:
    secs = a.start(health_timeout=ctx.args.ready_wait)
    now = _who(a)
    st, me = a.api("GET", "/v1/auth/me")
    same = now["node_key_id"] == before["node_key_id"]
    ctx.step(f"gains_ai:{label}:up", health_secs=secs, before=before, now=now, same_node=same, old_session=st)
    if not same:
        ctx.step.fail(f"gains_ai:{label}:node_NOT", "the same home must stay the same node: contacts, the owner and "
                      "the rooms all name its id", [a], PATTERNS)
    if st != 200:
        a.login()
    owned = a.setup_status()
    ctx.step(f"gains_ai:{label}:owner", person_kept=a.whoami() == a.person, setup={k: owned.get(k) for k in
             ("is_first_run", "claimed", "owner_bound", "has_owner") if k in owned})
    t0 = time.monotonic()
    for x, y in ((a, b), (b, a)):
        try:
            wait_for(f"{x.name} to be linked to {y.name}", lambda x=x, y=y: _linked_to(x, y), ctx.args.arrive_wait)
        except MeshError:
            ctx.step.fail(f"gains_ai:{label}:linked_NOT:{x.name}", "the two nodes never linked again", [a, b],
                          r"contact|dial|link|code")
    ctx.step(f"gains_ai:{label}:linked", secs=round(time.monotonic() - t0, 1))
    for src, dst in ((a, b), (b, a)):
        deliver(ctx, src, dst, room, f"{src.name} to {dst.name} {label} {os.urandom(3).hex()}", ctx.args.arrive_wait,
                label=f":{label}")


def _toggle(ctx: Ctx, born_with: bool, key_id: str = "") -> None:
    room = ctx.values.get("room")
    if not room:
        raise MeshError("this stage follows codes_chat")
    a, b = [p for p in ctx.mesh.people if p.token][:2]
    python = ctx.mesh.fold_python or os.environ.get("HARNESS_FOLD_PYTHON") or sys.executable
    before = _who(a)
    for fold in (not born_with, born_with):
        a.stop()
        a.fold, a.fold_python, a.key_id = fold, python, "" if fold else key_id
        _again(ctx, "with_ai" if fold else "bare", a, b, before, room)


def _switched(ctx: Ctx, born_with: bool, repaired_by_ai: bool) -> None:
    room, to = ctx.values.get("room"), os.environ.get("CIRIS_HARNESS_ROLL_TO", "")
    to_python = os.environ.get("CIRIS_HARNESS_ROLL_TO_FOLD_PYTHON", "")
    if not (room and to and to_python):
        raise MeshError("this stage follows codes_chat and needs CIRIS_HARNESS_ROLL_TO and "
                        "CIRIS_HARNESS_ROLL_TO_FOLD_PYTHON")
    a, b = [p for p in ctx.mesh.people if p.token][:2]
    before = _who(a)
    a.stop()
    a.fold, a.fold_python = not born_with, ctx.mesh.fold_python or os.environ.get("HARNESS_FOLD_PYTHON") or sys.executable
    a.start(health_timeout=ctx.args.ready_wait)
    other = _who(a)
    ctx.step("gains_ai:switched_on_old", before=before, now=other,
             was_broken=other["node_key_id"] != before["node_key_id"],
             proves="the old build made the home another node, so there is something to repair")
    a.stop()
    for n in (a, b):
        if n is b:
            n.stop()
        n.binary = Path(to).resolve()
    b.start(health_timeout=ctx.args.ready_wait)
    if b.api("GET", "/v1/auth/me")[0] != 200:
        b.login()
    a.fold_python = to_python
    for fold in (repaired_by_ai, not repaired_by_ai):
        a.stop()
        a.fold = fold
        _again(ctx, "with_ai" if fold else "bare", a, b, before, room)


def stage_home_switched_before(ctx: Ctx) -> None:
    _switched(ctx, born_with=False, repaired_by_ai=True)


def stage_home_switched_before_plain(ctx: Ctx) -> None:
    _switched(ctx, born_with=False, repaired_by_ai=False)


def stage_home_lost_ai_before(ctx: Ctx) -> None:
    _switched(ctx, born_with=True, repaired_by_ai=False)


def stage_home_gains_ai(ctx: Ctx) -> None:
    _toggle(ctx, born_with=False)


def stage_home_loses_ai(ctx: Ctx) -> None:
    _toggle(ctx, born_with=True)


def stage_home_set_up_without_ai(ctx: Ctx) -> None:
    _toggle(ctx, born_with=True, key_id="ciris-agent-bootstrap")


STAGES = {"home_gains_ai": stage_home_gains_ai, "home_loses_ai": stage_home_loses_ai,
          "home_set_up_without_ai": stage_home_set_up_without_ai, "home_switched_before": stage_home_switched_before,
          "home_switched_before_plain": stage_home_switched_before_plain,
          "home_lost_ai_before": stage_home_lost_ai_before}
SCENARIOS: Dict[str, Tuple[str, List[str]]] = {
    "home_gains_ai": ("pair-codes-only", ["boot", "claim", "codes", "codes_chat", "home_gains_ai"]),
    "home_loses_ai": ("fold-codes-only", ["boot", "claim", "codes", "codes_chat", "home_loses_ai"]),
    "home_set_up_without_ai": ("fold-codes-only", ["boot", "claim", "codes", "codes_chat", "home_set_up_without_ai"]),
    "home_switched_before": ("pair-codes-only", ["boot", "claim", "codes", "codes_chat", "home_switched_before"]),
    "home_switched_before_plain": ("pair-codes-only", ["boot", "claim", "codes", "codes_chat",
                                                       "home_switched_before_plain"]),
    "home_lost_ai_before": ("fold-codes-only", ["boot", "claim", "codes", "codes_chat", "home_lost_ai_before"]),
}
PLANS = {"home_gains_ai": "a home without an AI keeps its node id, owner, contact and chat when an AI is added",
         "home_loses_ai": "a home born with an AI keeps them when it starts without it",
         "home_set_up_without_ai": "the agent's own hand-over to run without AI keeps them",
         "home_switched_before": "a home the old build split gets its owner's node back, started with the AI",
         "home_switched_before_plain": "the same, started without the AI first",
         "home_lost_ai_before": "a home born with an AI that the old build split gets its owner's node back"}
