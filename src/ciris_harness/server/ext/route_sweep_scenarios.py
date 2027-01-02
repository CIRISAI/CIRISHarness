"""Every readable route of a node with a group, files, a contact and two devices' worth of rows, asked as its owner:
which one answers with an error of the store, and which questions Persist's own store says "not yet" to
(`CIRIS_CEG_NOT_YET`: one line for each, also where the caller makes an empty answer of it)."""
from __future__ import annotations

import base64
import collections
import os
import re
import time
from pathlib import Path
from typing import Any, Dict, List

from ciris_harness.server.ext import private_group_scenarios as pg
from ciris_harness.server.mesh import MeshError
from ciris_harness.server.scenarios import Ctx

# The server's own list of its routes (`python/ciris_server/routes.tsv` in its repository and its wheel).
ROUTES = os.environ.get("HARNESS_ROUTES", "")
# What holds the line open, or goes out to somebody else's server.
NOT_ASKED = re.compile(r"/events|/stream|/watch|/oauth|/callback|/login|/ws$|/media$|registry/v1/|/v1/builds")


def _noted(n: Any) -> Dict[str, int]:
    f = Path(str(n.home)) / "not-yet.txt"
    return dict(collections.Counter(x.split("\t")[0] for x in f.read_text().splitlines())) if f.exists() else {}


def stage_route_sweep(ctx: Ctx) -> None:
    if not Path(ROUTES).is_file():
        raise MeshError("set HARNESS_ROUTES to the server's routes.tsv: without it nothing is asked")
    people = [n for n in ctx.mesh.people if n.token][:3]
    for n in people:
        n.env = {**(n.env or {}), "CIRIS_CEG_NOT_YET": str(Path(str(n.home)) / "not-yet.txt")}
    pg.stage_private_group(ctx)  # starts each of them again, with that
    a, b = people[0], people[1]
    rooms = (a.api("GET", "/v1/communities")[1] or {}).get("communities") or []
    room = next(r["community_id"] for r in rooms if not r.get("is_notes_room"))
    st, f = a.api("POST", f"/v1/chat/{room}/files", {"name": "a.bin", "format": "application/octet-stream", "data_base64": base64.b64encode(os.urandom(60_000)).decode()})
    ids = {"file": (f or {}).get("attestation_id", "00" * 32)}
    ctx.step("sweep:before", file=st, living=_noted(a))
    node = (a.api("GET", "/v1/federation/identity")[1] or {}).get("data", {}).get("signer_key_id", "")
    msgs = (a.api("GET", f"/v1/chat/{room}/messages")[1] or {}).get("messages") or [{}]
    fill = lambda p: (room if re.search(r"room|community|group", p) else ids["file"] if re.search(r"attestation|file|item|message|^id$", p) else node if "node" in p else b.person)  # noqa: E731
    bad: List[str] = []
    by_route: Dict[str, List[str]] = {}
    asked = 0
    for line in Path(ROUTES).read_text().splitlines():
        verb, _, path = line.partition("\t")
        if verb != "GET" or NOT_ASKED.search(path):
            continue
        url = re.sub(r"\{\*?([a-z_0-9]+)\}", lambda m: fill(m.group(1)), path)
        if path == "/v1/self/occurrences":
            url += f"?identity_key_id={a.person}&include_revoked=true"
        was = _noted(a)
        try:
            st, j = a.api("GET", url)
        except Exception as e:  # noqa: BLE001  no JSON, or held open
            st, j = -1, str(e)[:120]
        asked += 1
        now = _noted(a)
        new = sorted(k for k in now if now[k] > was.get(k, 0))
        if new:
            by_route[path] = new
        said = str(j)
        if st >= 500 and st not in (501,) or "not yet: " in said or "this store keeps no" in said:
            bad.append(f"{path} {st} {said[:160]}")
    time.sleep(70)  # a minute of its loops
    ctx.step("sweep:after", asked=asked, messages=len(msgs), noted_by_route=by_route, noted_in_all={n.name: _noted(n) for n in people}, store=str([str(p.name) for p in Path(str(a.home)).rglob("*.db*")]), proves="which questions the store has no answer to")
    if asked < 80:
        ctx.step.fail("sweep:asked_NOT", f"only {asked} routes were asked", [a], r"ERROR")
    if bad:
        ctx.step.fail("sweep:answers_NOT", f"{len(bad)}: {bad}", [a], r"not yet|keeps no|ERROR")


STAGES = {"route_sweep": stage_route_sweep}
TOPOLOGIES = {"sweep-codes": pg.TOPOLOGIES["pgroup-codes"]}
SCENARIOS = {"route_sweep": ("sweep-codes", ["boot", "claim", "route_sweep"])}
PLANS = {"route_sweep": "every readable route of a node with rooms, files and contacts answers on this store"}
