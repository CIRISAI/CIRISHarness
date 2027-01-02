"""One holder halts every assistant; a majority keeps it, and a majority ends it
(CC 4.2.1.1, CC 4.2.1.3; CIRISServer#1183, CIRISKernel#197 run 3).

Every node boots on the THROWAWAY trust root of `accord_reads_scenarios` (its
holders' rehearsal keys exist only under this run's work directory). No halt
here is a row of the real accord, and no node dials outside this machine.

Three holders: A1 and C1 sign at alice's node, B1 at bob's, each over the
owner's session of that node. Asked:

- a halt by one holder is in force on EVERY node, as the node says it on
  `halt-status` (the one place an agent's gate reads);
- messages go on in both directions while it is;
- B1's confirmation is one voice and changes nothing; C1 is asked for THE SAME
  row at another node, and with two of three the halt is confirmed everywhere;
- a node that restarts during the halt is still halted, and still knows it is
  confirmed;
- the same two steps end it, everywhere, and messages still go.
"""
from __future__ import annotations

import base64
from typing import Any, Callable, Dict, List, Optional

from ciris_harness.server.ext.accord_reads_scenarios import _holder, ed25519_sign, stage_root
from ciris_harness.server.mesh import MeshError, Node, wait_for
from ciris_harness.server.scenarios import Ctx, deliver

ARRIVE_S = 120.0
PATTERNS = r"accord|halt|refus|holder|lifecycle"


def _sign(ctx: Ctx, n: Node, who: str, path: str, name: str) -> Dict[str, Any]:
    """`who` drafts and submits at `n`, over `n`'s own owner session."""
    h = _holder(ctx, who)
    st, d = n.api("POST", f"/v1/accord/{path}/draft", {"ed25519_public_hex": h["pub"]["ed25519_pub_hex"]})
    got: Any = d
    if st == 200:
        st, got = n.api("POST", f"/v1/accord/{path}/submit", {
            "draft_id": d["draft_id"],
            "ed25519_public_hex": h["pub"]["ed25519_pub_hex"],
            "ed25519_signature_hex": ed25519_sign(h["ed_seed"], bytes.fromhex(d["sign"]["message_representative_hex"])).hex(),
            "mldsa_seed_file_base64": base64.b64encode(h["stick"]).decode(),
        })
    got = got if isinstance(got, dict) else {}
    if st != 200:
        ctx.step.fail(f"halt:{name}_NOT", f"holder {who} could not sign {path} at {n.name}", [n], PATTERNS, status=st, body=str(got)[:300])
        raise MeshError(f"{path}: {st} {str(got)[:300]}")
    counted = ((d.get("show") or {}).get("counted") or {})
    ctx.step(f"halt:{name}", on=n.name, holder=who, row=str(got.get("row_id"))[:12], outcome=got.get("outcome"),
             signed_before=len(counted.get("voices_held") or []), needed=counted.get("voices_needed"))
    return got


def _status(n: Node) -> Dict[str, Any]:
    st, h = n.api("GET", "/v1/accord/halt-status", token=None)
    return h if st == 200 and isinstance(h, dict) else {}


def _everywhere(ctx: Ctx, name: str, means: str, so: Callable[[Dict[str, Any]], bool]) -> None:
    """`so` holds of halt-status on every node. A node that cannot read it says `halted: null`, which is not `so`."""
    for n in ctx.mesh.nodes.values():
        try:
            wait_for(f"{n.name}: {means}", lambda n=n: so(_status(n)) or None, ARRIVE_S)
            h = _status(n)
            ctx.step(f"halt:{name}:{n.name}", halted=h.get("halted"), confirmed=(h.get("halt") or {}).get("confirmed"), proves=means)
        except MeshError:
            ctx.step.fail(f"halt:{name}_NOT:{n.name}", means, [n], PATTERNS, seen=str(_status(n))[:400])


def _asked(ctx: Ctx, n: Node, who: str, row: str, name: str) -> None:
    """`who` is asked, at `n`, for the row another holder opened at another node."""
    ref = _holder(ctx, who)["pub"]["identity_ref"]

    def there() -> Optional[Dict[str, Any]]:
        st, w = n.api("GET", "/v1/accord/waiting?keys=" + ref)
        items: List[Dict[str, Any]] = (w or {}).get("waiting") or [] if st == 200 else []
        return next((e for e in items if e.get("row") == row), None)

    try:
        e = wait_for(f"{who} to be asked at {n.name}", there, ARRIVE_S)
        ctx.step(f"halt:{name}", on=n.name, holder=who, held=len(e.get("voices_held") or []), needed=e.get("voices_needed"),
                 proves="the row one holder opened asks the next one, on another node")
    except MeshError:
        ctx.step.fail(f"halt:{name}_NOT", "the row one holder opened never asked the next one", [n], PATTERNS, row=row[:16])


def _talk(ctx: Ctx, label: str) -> None:
    a, b = ctx.pair()
    for src, dst in ((a, b), (b, a)):
        deliver(ctx, src, dst, ctx.values["room"], f"{src.name} while {label}", ctx.args.arrive_wait, label=f":{label}")


def stage_halt(ctx: Ctx) -> None:
    a, b = ctx.pair()
    halted = _sign(ctx, a, "A1", "halt", "one_holder_halts")
    if halted.get("latched") is not True:
        ctx.step.fail("halt:latched_NOT", "one holder's halt did not take hold on the node it was given to", [a], PATTERNS, body=str(halted)[:300])
    _everywhere(ctx, "in_force", "the halt is in force here, and runs out by itself",
                lambda h: h.get("halted") is True and (h.get("halt") or {}).get("confirmed") is False)
    _talk(ctx, "halted")

    first = _sign(ctx, b, "B1", "halt/confirm", "first_confirms")
    if first.get("outcome") != "pending":
        ctx.step.fail("halt:one_voice_NOT", "one holder's confirmation must change nothing", [b], PATTERNS, body=str(first)[:300])
    _asked(ctx, a, "C1", str(first.get("row_id")), "second_is_asked")
    second = _sign(ctx, a, "C1", "halt/confirm", "second_confirms")
    if (second.get("row_id"), second.get("outcome")) != (first.get("row_id"), "applied"):
        ctx.step.fail("halt:same_row_NOT", "two holders must sign one row, and two of three are enough", [a], PATTERNS,
                      first=str(first)[:200], second=str(second)[:200])
    confirmed = lambda h: h.get("halted") is True and (h.get("halt") or {}).get("confirmed") is True  # noqa: E731
    _everywhere(ctx, "confirmed", "the halt is confirmed here: it no longer runs out", confirmed)

    b.stop()
    b.start()
    try:
        wait_for("bob's node halted after its restart", lambda: confirmed(_status(b)) or None, ARRIVE_S)
        ctx.step("halt:after_a_restart", on=b.name, proves="a node that restarts during a halt is still halted")
    except MeshError:
        ctx.step.fail("halt:after_a_restart_NOT", "a restart lost the halt", [b], PATTERNS, seen=str(_status(b))[:400])


def stage_resume(ctx: Ctx) -> None:
    a, b = ctx.pair()
    first = _sign(ctx, a, "C1", "halt/resume", "first_ends")
    still = _status(a)
    if first.get("outcome") != "pending" or still.get("halted") is not True:
        ctx.step.fail("halt:one_ends_NOT", "one holder alone must end no halt", [a], PATTERNS, body=str(first)[:200], seen=str(still)[:200])
    _asked(ctx, b, "B1", str(first.get("row_id")), "second_is_asked_to_end")
    _sign(ctx, b, "B1", "halt/resume", "second_ends")
    _everywhere(ctx, "over", "the halt is over here", lambda h: h.get("halted") is False)
    _talk(ctx, "over")


STAGES = {"accord_halt_root": stage_root, "accord_halt": stage_halt, "accord_resume": stage_resume}
SCENARIOS = {
    "holders_halt_and_resume": ("pair", ["accord_halt_root", "boot", "claim", "chat", "accord_halt", "accord_resume"]),
}
PLANS = {
    "accord_halt_root": "mint a throwaway trust root (family humanity-accord) with rehearsal keys",
    "accord_halt": "one holder halts: in force on every node, messages go on; two of three confirm it; a restart keeps it",
    "accord_resume": "one holder alone ends nothing; two of three end it on every node",
}
