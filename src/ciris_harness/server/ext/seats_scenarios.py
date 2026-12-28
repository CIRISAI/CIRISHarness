"""What one serve node holds reaches the other serve nodes, history included.

Field, 2026-12-23: canonical-1 held about 32,600 rows, the two registries about
1,900 each. On server 0.7.6 (persist 63.2.1) a node that accepted version 1 of
the trust root counts version 1, whose one seat is itself, after version 2
seated the others; so it offered them what an ordinary node needs and no more.

Three serve nodes and one ordinary node, seated under a throwaway root as in
`registry_scenarios`:

1. `seats_stock` (before the claim: 0.7.6 does not start its mesh again under
   a throwaway root once an owner accepted it): serve-1 is stopped, `CIRIS_HARNESS_MADE_ROWS` (a sqlite file
   of made-up strangers' key, device and ownership rows, all placed at
   `federation`) goes into its store, and it starts again: rows only it holds.
2. `registry_seat`: the successor that seats all three, imported by each.
3. `seats_before_roll` (only with `CIRIS_HARNESS_ROLL_TO`): what the others
   hold of the stock after 90 s on the old program is recorded, not judged;
   then the three are moved to the new program, serve-1 first, on their homes.
4. `seats_fill`: serve-2 and serve-3 hold all of the stock within
   `CIRIS_HARNESS_FILL_S` (1200 s), nobody pressing anything.
"""
from __future__ import annotations

import os
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from typing import Dict, List, Set, Tuple

from ciris_harness.server.ext import registry_scenarios as REG
from ciris_harness.server.mesh import MeshError, Node
from ciris_harness.server.scenarios import Ctx

PATTERNS = r"seat|reach|walk|trust root|replicat|advert"

# `ceg_changes` is left out: the triggers of `ceg_statements` write it, and rows
# of another store in it run ahead of the counter; the next plain UPDATE then ends
# at `UNIQUE constraint failed: ceg_changes.seq` (2026-12-23).
TABLES = ("ceg_statements", "ceg_row_names", "federation_keys")


def _store(n: Node) -> Path:
    return next(p for p in (Path(n.home) / "data" / "ciris_engine.db", Path(n.home) / "ciris.db") if p.exists())


def _columns(db: sqlite3.Connection, schema: str, table: str) -> List[sqlite3.Row]:
    return list(db.execute(f"pragma {schema}.table_info({table})"))


def _put(store: Path, rows: Path) -> Tuple[int, int]:
    count = "select count(*) from main.ceg_statements"
    with closing(sqlite3.connect(store)) as db:
        db.execute("attach ? as s", (str(rows),))
        before = db.execute(count).fetchone()[0]
        held = {r[0] for r in db.execute("select name from s.sqlite_master where type='table'")}
        for t in TABLES:
            if t not in held or not _columns(db, "main", t):
                continue
            there = {c[1] for c in _columns(db, "s", t)}
            # A single integer key numbers the rows of a store: its own numbers them anew.
            pk = [c for c in _columns(db, "main", t) if c[5]]
            own = {pk[0][1]} if len(pk) == 1 and str(pk[0][2]).upper() == "INTEGER" else set()
            names = ", ".join(c[1] for c in _columns(db, "main", t) if c[1] in there and c[1] not in own)
            order = f" order by {next(iter(own))}" if own and own <= there else ""
            db.execute(f"insert or ignore into main.{t} ({names}) select {names} from s.{t}{order}")  # noqa: S608  (names of the store's own columns)
        db.commit()
        after = db.execute(count).fetchone()[0]
        db.execute("pragma wal_checkpoint(truncate)")
    return int(before), int(after)


def _ids(store: Path) -> Set[bytes]:
    with closing(sqlite3.connect(f"file:{store}?mode=ro", uri=True, timeout=30)) as db:
        return {r[0] for r in db.execute("select statement_id from ceg_statements")}


def _start(ctx: Ctx, n: Node) -> float:
    """Start `n` on a full store. On 0.7.6 the mesh of a store of this size is
    up only after minutes; the harness gives it 20 s."""
    kept = n.check_mesh_up
    n.check_mesh_up = lambda settle=900.0: kept(settle=900.0)  # type: ignore[method-assign]
    try:
        return n.start(health_timeout=max(ctx.args.ready_wait, 600))
    finally:
        n.check_mesh_up = kept  # type: ignore[method-assign]


def _made(ctx: Ctx) -> Path:
    p = Path(os.environ.get("CIRIS_HARNESS_MADE_ROWS", ""))
    if not p.is_file():
        raise MeshError("set CIRIS_HARNESS_MADE_ROWS to the sqlite file of made-up rows")
    return p


def _held(ctx: Ctx) -> Dict[str, int]:
    want: Set[bytes] = ctx.values["seats_made"]
    return {n.name: len(want & _ids(_store(n))) for n in REG._serve(ctx)}


def stage_stock(ctx: Ctx) -> None:
    first, made = REG._serve(ctx)[0], _made(ctx)
    ctx.values["seats_made"] = _ids(made)
    first.stop()
    before, after = _put(_store(first), made)
    secs = _start(ctx, first)
    ctx.step("seats:stock", proves="serve-1 alone holds the history", before=before, after=after, start_secs=secs, held=_held(ctx))


def stage_before_roll(ctx: Ctx) -> None:
    # A node that becomes a seat while it runs holds two route rows of its own
    # with none in force, and no link to it comes up until its next start names
    # both. The field's nodes were restarted since; so are these.
    to = os.environ.get("CIRIS_HARNESS_ROLL_TO", "")
    if not to:
        for n in REG._serve(ctx):
            n.stop()
            ctx.step(f"seats:restarted:{n.name}", secs=_start(ctx, n))
        return
    time.sleep(90)
    ctx.step("seats:old_program", proves="recorded, not judged: what arrived in 90 s on the old program", held=_held(ctx))
    for n in REG._serve(ctx):
        n.stop()
        n.binary = Path(to).resolve()
        ctx.step(f"seats:rolled:{n.name}", secs=_start(ctx, n))


def stage_fill(ctx: Ctx) -> None:
    want, t0 = len(ctx.values["seats_made"]), time.monotonic()
    limit = float(os.environ.get("CIRIS_HARNESS_FILL_S", "1200"))
    curve: List[Tuple[int, Dict[str, int]]] = []
    while True:
        held = _held(ctx)
        curve.append((round(time.monotonic() - t0), held))
        if min(held.values()) >= want or time.monotonic() - t0 > limit:
            break
        time.sleep(5)
    ctx.values["seats_curve"] = [[s, h] for s, h in curve]
    done = min(held.values()) >= want
    ctx.step("seats:fill", proves="what serve-1 held alone is on every serve node", want=want, held=held,
             secs=curve[-1][0], curve=[f"{s}s {'/'.join(str(v) for v in h.values())}" for s, h in curve[:: max(1, len(curve) // 14)] + curve[-1:]])
    if not done:
        ctx.step.fail("seats:fill_NOT", "a serve node still lacks what another holds: the serve nodes do not converge",
                      REG._serve(ctx), PATTERNS, held=held, want=want)
        return
    all_ids = [_ids(_store(n)) for n in REG._serve(ctx)]
    ctx.step("seats:sizes", sizes=[len(x) for x in all_ids], lacking_from_first=[len(all_ids[0] - x) for x in all_ids[1:]],
             the_first_lacks=[len(x - all_ids[0]) for x in all_ids[1:]])


STAGES = {"seats_stock": stage_stock, "seats_before_roll": stage_before_roll, "seats_fill": stage_fill}
SCENARIOS: Dict[str, Tuple[str, List[str]]] = {
    "seats_converge": (REG.TOPOLOGY, ["registry_root", "boot", "seats_stock", "claim", "registry_seat", "seats_before_roll", "seats_fill"]),
}
PLANS = {
    "seats_stock": "serve-1 is given a history no other node holds",
    "seats_before_roll": "with CIRIS_HARNESS_ROLL_TO: what the others got on the old program, then all three are updated",
    "seats_fill": "the other serve nodes hold all of it within the bound",
}
