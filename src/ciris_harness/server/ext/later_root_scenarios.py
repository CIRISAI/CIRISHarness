"""A later trust root (bundle v2) arrives in a mesh that runs on the first one.

Every node boots on a THROWAWAY trust root minted by `tools/genesis-ceremony
dry-run` (its holders' keys exist only in that process), through the
test-anchor hook CIRIS_TEST_GENESIS_BUNDLE. The real trust root is in no
store here and no node dials outside this machine.

  CIRIS_HARNESS_CEREMONY_TOOL   the genesis-ceremony binary
  CIRIS_HARNESS_ROLL_TO         optional: the NEW server; the node that will
                                hold v2 rolls to it before the import

- `later_root_seat`: the canonical holds v2; the people's nodes dial it.
- `later_root_dialler`: alice's node holds v2; it dials the canonical, and
  bob's node dials it.

Every node that did not roll is OLD. Asked of each OLD node: does it hold
v2, does it restart with its mesh up, and does chat cross after that.

On persist up to 62.10.0 a node that holds v2 restarts with no mesh;
`later_root_recover` shows that and then starts NEW on its store.
"""
from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path
from typing import Any, Dict, List, Tuple

from ciris_harness.server import scenarios as sc
from ciris_harness.server.mesh import MeshError, Node
from ciris_harness.server.scenarios import Ctx

SPREAD_S = 120.0
RELINKS = 4
RELINK_WATCH_S = 30.0
PATTERNS = r"own_route_waiting|undecided|several bundles|mesh.*(refus|not start|fail)|THROWAWAY|throwaway|trust root"


def _bundles(n: Node) -> Dict[str, Any]:
    st, b = n.api("GET", "/v1/trust-root", token=None)
    b = b if isinstance(b, dict) else {}
    st2, h = n.api("GET", "/v1/trust-root/lineage-head", token=None)
    h = h if isinstance(h, dict) else {}
    return {"status": st, "held": b.get("held"), "valid": b.get("valid"), "head_status": st2,
            "heads": [str(x.get("object_id"))[:12] for x in h.get("heads") or []], "error": b.get("reason_id")}


def _holds(n: Node, oid: str) -> bool:
    return oid[:12] in _bundles(n)["heads"]


def stage_root(ctx: Ctx) -> None:
    """Mint v1 and v2 and point every node of this run at v1."""
    tool = os.environ.get("CIRIS_HARNESS_CEREMONY_TOOL", "")
    if not Path(tool).is_file():
        raise MeshError("set CIRIS_HARNESS_CEREMONY_TOOL to the genesis-ceremony binary")
    out = Path(ctx.mesh.work) / "root"
    got = subprocess.run([tool, "dry-run", "--out", str(out), "--seat", "canonical-1=127.0.0.1:9",
                          "--amend-add-scope", "sub_delegation"], capture_output=True, text=True, timeout=120)
    if got.returncode != 0:
        raise MeshError(f"dry-run exited {got.returncode}: {got.stderr[-600:]}")
    pkg, amend = out / "package", out / "amend"
    rows = [p.read_bytes().hex() for p in sorted(pkg.glob("*.cose"))]
    voices = [p.read_bytes().hex() for p in sorted(amend.glob("voice-*.cose"))]
    root = next(out.glob("*.der")).read_bytes().hex()
    v1 = out / "v1.json"
    terms = json.loads((amend / "terms.json").read_text())
    v1.write_text(json.dumps({"statements": rows, "attestation_root": root, "object_id": terms["prev"]}))
    ctx.values["later_root_v2"] = terms["bundle_object_id"]
    ctx.values["later_root_body"] = {"statements": rows + voices, "confirm_later_bundle": True}
    os.environ["CIRIS_TESTING_MODE"] = "true"
    os.environ["CIRIS_TEST_GENESIS_BUNDLE"] = str(v1)
    ctx.step("later_root:mint", proves="a throwaway trust root and a signed successor of it",
             v2=ctx.values["later_root_v2"][:12], rows=len(rows), voices=len(voices))


def _import_on(ctx: Ctx, n: Node) -> None:
    oid = ctx.values["later_root_v2"]
    for x in ctx.mesh.nodes.values():
        b = _bundles(x)
        ctx.step(f"later_root:before:{x.name}", proves="one bundle held everywhere", **b)
        if b["valid"] != 1:
            ctx.step.fail(f"later_root:before_NOT:{x.name}", "the run must start with exactly one bundle held", [x], PATTERNS)
    new = os.environ.get("CIRIS_HARNESS_ROLL_TO", "").strip()
    if new:
        n.stop()
        n.binary = Path(new).resolve()
        secs = n.start(health_timeout=ctx.args.ready_wait)
        if n.token and n.api("GET", "/v1/auth/me")[0] != 200:
            n.login()
        ctx.step(f"later_root:rolled:{n.name}", health_secs=secs, proves="the node that will hold v2 runs NEW")
    st, body = n.api("POST", "/v1/trust-root/import", ctx.values.pop("later_root_body"))
    ok = st == 200 and _holds(n, oid)
    ctx.step(f"later_root:import:{n.name}", ok=ok, status=st, body=str(body)[:300], after=_bundles(n))
    if not ok:
        raise MeshError(f"{n.name} did not take v2: {st} {str(body)[:300]}")
    ctx.values["later_root_holder"] = n.name


def stage_import_seat(ctx: Ctx) -> None:
    _import_on(ctx, ctx.mesh.canonicals[0])


def stage_import_dialler(ctx: Ctx) -> None:
    _import_on(ctx, ctx.pair()[0])


def _others(ctx: Ctx) -> List[Node]:
    return [n for n in ctx.mesh.nodes.values() if n.name != ctx.values["later_root_holder"]]


def stage_spread(ctx: Ctx) -> None:
    """Does v2 reach an OLD node? Watched on live links, then on fresh ones."""
    oid = ctx.values["later_root_v2"]
    got: Dict[str, str] = {}

    def watch(label: str, secs: float) -> None:
        end = time.monotonic() + secs
        while time.monotonic() < end and len(got) < len(_others(ctx)):
            for n in _others(ctx):
                if n.name not in got and _holds(n, oid):
                    got[n.name] = label
            time.sleep(2)

    watch("on the live link", SPREAD_S / 4)
    ctx.step("later_root:spread:live", received=dict(got))
    # Fresh links while the holder's mesh is up: each OLD node restarts once.
    for turn in range(1, RELINKS + 1):
        for n in _others(ctx):
            if n.name in got:
                continue  # it holds v2 already: a restart would only show the other finding
            before = _bundles(n)
            n.stop()
            secs = n.start(health_timeout=ctx.args.ready_wait)
            if n.token and n.api("GET", "/v1/auth/me")[0] != 200:
                n.login()
            ctx.step(f"later_root:relink:{n.name}", turn=turn, health_secs=secs, before=before,
                     proves="its links come up again")
        watch(f"after reconnect {turn}", RELINK_WATCH_S)
    for n in _others(ctx):
        b = _bundles(n)
        ctx.step(f"later_root:old:{n.name}", received=got.get(n.name), **b)
        if n.name in got:
            ctx.step.fail(f"later_root:held_back_NOT:{n.name}", "an OLD node was given v2", [n], PATTERNS, how=got[n.name])


def stage_restart_old(ctx: Ctx) -> None:
    for n in [*_others(ctx), ctx.mesh.nodes[ctx.values["later_root_holder"]]]:
        n.stop()
        try:
            secs = n.start(health_timeout=ctx.args.ready_wait)
        except MeshError as e:
            ctx.step.fail(f"later_root:restart_NOT:{n.name}", f"{n.name} did not restart with its mesh up", [n],
                          PATTERNS, error=str(e)[:300], after=_bundles(n))
            continue
        if n.token and n.api("GET", "/v1/auth/me")[0] != 200:
            n.login()
        ctx.step(f"later_root:restart:{n.name}", health_secs=secs, after=_bundles(n),
                 proves="the node restarts with its mesh up")


def _keeps(n: Node, room: str) -> Dict[str, Any]:
    """What a person would miss: who they are, whom they know, what they said."""
    st, c = n.api("GET", "/v1/contacts")
    c = c if isinstance(c, dict) else {}
    contacts = c.get("contacts") or (c.get("data") or {}).get("contacts") or []
    return {"identity": n.identity(), "person": n.person, "contacts_status": st, "contacts": len(contacts),
            "messages": sorted(str(m.get("body")) for m in n.messages(room) if m.get("body"))}


def stage_recover(ctx: Ctx) -> None:
    """A person's OLD node takes v2 and can't restart its mesh; NEW starts on
    the same store with nothing lost. Without CIRIS_HARNESS_ROLL_TO the
    upgrade leg is skipped."""
    a, b = ctx.pair()
    room, new = ctx.values["room"], os.environ.get("CIRIS_HARNESS_ROLL_TO", "").strip()
    before = _keeps(a, room)
    st, body = a.api("POST", "/v1/trust-root/import", ctx.values.pop("later_root_body"))
    if st != 200 or not _holds(a, ctx.values["later_root_v2"]):
        raise MeshError(f"{a.name} did not take v2: {st} {str(body)[:300]}")
    a.stop()
    try:
        a.start(health_timeout=ctx.args.ready_wait)
        ctx.step.fail("later_root:stuck_NOT", "the OLD node restarted with its mesh up, so this run recovers nothing", [a], PATTERNS)
    except MeshError as e:
        ctx.step(f"later_root:stuck:{a.name}", proves="the OLD node holding v1 and v2 has no mesh", error=str(e)[:200])
    a.stop()
    if not new:
        ctx.step.skip("later_root:recover", "set CIRIS_HARNESS_ROLL_TO to upgrade the stuck node")
        return
    a.binary = Path(new).resolve()
    secs = a.start(health_timeout=ctx.args.ready_wait)
    if a.api("GET", "/v1/auth/me")[0] != 200:
        a.login()
    after = _keeps(a, room)
    same = {k: before[k] == after[k] for k in before}
    ctx.step(f"later_root:recover:{a.name}", health_secs=secs, same=same, after=_bundles(a), contacts=after["contacts"],
             messages=len(after["messages"]), proves="the upgraded node starts on the same store with nothing lost")
    if not all(same.values()):
        ctx.step.fail("later_root:recover_NOT", "the upgraded node lost something", [a], PATTERNS, same=same,
                      contacts_before=before["contacts"], contacts_after=after["contacts"])
    for src, dst in ((a, b), (b, a)):
        sc.deliver(ctx, src, dst, room, f"recovered {src.name} {os.urandom(3).hex()}", ctx.args.arrive_wait, label="@recovered")


def stage_chat_after(ctx: Ctx) -> None:
    a, b = ctx.pair()
    room = ctx.values["room"]
    for src, dst in ((a, b), (b, a)):
        sc.deliver(ctx, src, dst, room, f"after v2 {src.name} {os.urandom(3).hex()}", ctx.args.arrive_wait, label="@after-v2")


STAGES = {
    "later_root": stage_root,
    "later_root_import_seat": stage_import_seat,
    "later_root_import_dialler": stage_import_dialler,
    "later_root_spread": stage_spread,
    "later_root_restart_old": stage_restart_old,
    "later_root_chat": stage_chat_after,
    "later_root_recover": stage_recover,
}
_TAIL = ["later_root_spread", "later_root_restart_old", "later_root_chat"]
SCENARIOS: Dict[str, Tuple[str, List[str]]] = {
    "later_root_seat": ("pair", ["later_root", "boot", "claim", "chat", "later_root_import_seat"] + _TAIL),
    "later_root_dialler": ("pair", ["later_root", "boot", "claim", "chat", "later_root_import_dialler"] + _TAIL),
    "later_root_recover": ("pair", ["later_root", "boot", "claim", "chat", "later_root_recover"]),
}
PLANS = {
    "later_root": "mint a throwaway trust root and a signed successor (v2)",
    "later_root_import_seat": "the canonical (rolled to NEW when given) imports v2",
    "later_root_import_dialler": "alice's node (rolled to NEW when given) imports v2",
    "later_root_spread": "no OLD node receives v2, on live links or after they come up again",
    "later_root_restart_old": "every OLD node restarts with its mesh up",
    "later_root_recover": "a person's OLD node holding v2 has no mesh after a restart; NEW starts on its store, nothing lost",
    "later_root_chat": "a message crosses each way afterwards",
}
