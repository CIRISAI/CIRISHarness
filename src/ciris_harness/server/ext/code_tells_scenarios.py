"""What does somebody learn who has a private person's code and adds them, before that person says yes? The person (p1) has a contact already (p2). Nothing at p0 may name p2 or p2's node."""
from __future__ import annotations

import os
import sqlite3
import time
from pathlib import Path
from typing import Any, List

from ciris_harness.server import store_rows as sr
from ciris_harness.server.scenarios import Ctx


def _hits(n: Any, words: List[str]) -> List[str]:
    """Where in the node's store one of the words stands."""
    out = []
    for db in sr.stores(Path(str(n.log_path)).parent):
        if db.is_dir():
            for r in sr.statements(n.home):
                out += [f"statement {r['family']}" for w in words if w.encode() in r["bytes"]]
            # What is no statement: sealed or plain, the bytes of the other files.
            for f in sorted(db.iterdir()):
                if f.is_file() and not f.name.startswith("log-"):
                    b = f.read_bytes()
                    out += [f"file {f.name}" for w in words if w.encode() in b]
            continue
        c = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=5)
        for (t,) in c.execute("select name from sqlite_master where type='table'").fetchall():
            for col in [r[1] for r in c.execute(f'pragma table_info("{t}")')]:
                for w in words:
                    k = c.execute(f'select count(*) from "{t}" where instr(cast("{col}" as blob), cast(? as blob)) > 0', (w,)).fetchone()[0]  # noqa: S608  (names read from sqlite_master)
                    if k:
                        out.append(f"{t}.{col}: {k}")
    return sorted(set(out))


def stage_code_tells(ctx: Ctx) -> None:
    p0, p1, p2 = [n for n in ctx.mesh.people if n.token][:3]
    for n in (p0, p1, p2):
        n.api("POST", "/v1/setup/options", {"announce": False, "shaping": "off"})
        n.stop()
        n.env = {**(n.env or {}), "CIRIS_DEVICE_CLASS": "laptop"}
        n.start()
    time.sleep(4)
    code = {n.name: (n.api("GET", "/v1/self/contact-code")[1] or {}).get("code") for n in (p1, p2)}
    p1.api("POST", "/v1/contacts", {"key_id": code["p2"]})
    time.sleep(15)
    mine = [p2.person.rsplit(":", 1)[-1], str((p2.api("GET", "/v1/federation/identity")[1] or {}).get("data", {}).get("signer_key_id", "")).rsplit(":", 1)[-1]]
    ctx.step("tells:control", proves="the test sees the contact where they're known", at_p1=_hits(p1, mine)[:6], at_p0_before=_hits(p0, mine))
    st, _ = p0.api("POST", "/v1/contacts", {"key_id": code["p1"]})
    time.sleep(float(os.environ.get("HARNESS_ONCE_WAIT", "25")))
    seen = any(r.get("requester_key_id") == p0.person for r in ((p1.api("GET", "/v1/self/invites")[1] or {}).get("contact_requests") or []))
    for n in (p0, p1):
        _m = n.api("GET", "/v1/federation/metrics")[1] or {}
        tot = (_m.get("data") or _m).get("metrics_totals") or {}
        ctx.step(f"tells:counts:{n.name}", counts={k: v for k, v in sorted(tot.items()) if any(w in k for w in ("owner_rows", "person_rows", "refused", "unsolicited", "not_for", "withheld"))})
    p0.stop()
    got = _hits(p0, mine)
    about = _hits(p0, [p1.person.rsplit(":", 1)[-1]])
    ctx.step("tells:p0", proves="who holds the code learns nothing of the person's contact", ok=not got, added=st, request_seen=seen, names_the_contact=got, knows_the_person=about[:6])
    if got:
        ctx.step.fail("tells_NOT", f"the code told who a contact is: {got}", [p1], r"owner|refus")


STAGES = {"code_tells": stage_code_tells}
TOPOLOGIES = {"tells-codes": {"nodes": [{"id": f"p{i}"} for i in range(3)]}}
SCENARIOS = {"code_tells": ("tells-codes", ["boot", "claim", "code_tells"])}
PLANS = {"code_tells": "somebody with a private person's code, before the yes"}
