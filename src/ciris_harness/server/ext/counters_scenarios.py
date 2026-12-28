"""Edge 47.6.3 checks: device lists reach a contact; shaped links between serve nodes (fork measurement)."""
import time
from typing import Dict

from ciris_harness.server.scenarios import Ctx, stage_add_device


def _totals(n) -> Dict[str, int]:
    st, body = n.api("GET", "/v1/federation/metrics", token=None)
    data = (body or {}).get("data") or {} if st == 200 and isinstance(body, dict) else {}
    tot = data.get("metrics_totals") or {}
    return {k: int(v) for k, v in tot.items() if isinstance(v, (int, float)) and not isinstance(v, bool)}


def _pick(tot: Dict[str, int], prefix: str) -> Dict[str, int]:
    return {k: v for k, v in sorted(tot.items()) if k.startswith(prefix) and v}


def _live(ctx: Ctx):
    return [n for n in ctx.mesh.nodes.values() if n.proc is not None]


def stage_count_devlist(ctx: Ctx) -> None:
    """Every node's device-list counters, as they stand, with how the read went."""
    table = {}
    for n in _live(ctx):
        st, body = n.api("GET", "/v1/federation/metrics", token=None)
        tot = _totals(n)
        table[n.name] = {"status": st, "counters_read": len(tot), "device_list": _pick(tot, "mesh_device_list_"),
                         "dial_and_promoted": {k: v for k, v in sorted(tot.items()) if k.startswith("mesh_node_dial_") or k == "mesh_peer_promoted"}}
    ctx.step("count:device_list", table=table)


def stage_count_shape(ctx: Ctx) -> None:
    """Every node's shaping counters, their rate over a minute, and its shaping log lines."""
    nodes = _live(ctx)
    a = {n.name: _totals(n) for n in nodes}
    t0 = time.monotonic()
    time.sleep(60)
    b = {n.name: _totals(n) for n in nodes}
    dt = time.monotonic() - t0
    table = {}
    for n in nodes:
        rate = {}
        for k, v in b[n.name].items():
            d = v - a[n.name].get(k, 0)
            if k.startswith("mesh_shape_cells_") and d:
                rate[k] = round(d / dt, 2)
        lines = [l[-240:] for l in n.grep(r"shaping: a link is shaped|shaping=|shaping:")][-6:]
        table[n.name] = {"totals": _pick(b[n.name], "mesh_shape_"), "per_s": rate, "lines": lines}
    ctx.step("count:shape", secs=round(dt, 1), table=table)


def stage_add_device_counted(ctx: Ctx) -> None:
    """The built-in add-device stage; whatever its end, every node's request, pairing and link counters are recorded."""
    err = None
    try:
        stage_add_device(ctx)
    except BaseException as e:  # noqa: BLE001  (recorded, then raised again)
        err = e
    table = {}
    for n in _live(ctx):
        tot = _totals(n)
        table[n.name] = {k: v for k, v in sorted(tot.items())
                         if k.startswith(("mesh_request_", "mesh_pairing_", "mesh_link_")) and v}
    ctx.step("count:request", failed=err is not None, table=table)
    if err is not None:
        raise err


STAGES = {"count_devlist": stage_count_devlist, "count_shape": stage_count_shape,
          "add_device_counted": stage_add_device_counted}
SCENARIOS = {
    "adc_count": ("pair-plus-device", ["boot", "claim", "add_device", "later_contact", "count_devlist"]),
    "contact_count": ("pair-via-canonical", ["boot", "claim", "contact_request", "codes_chat", "count_devlist"]),
    "three_shape": ("pair", ["boot", "claim", "contact_request", "chat", "count_shape", "count_devlist"]),
    "add_device_counted": ("new-device", ["boot", "claim", "add_device_counted"]),
}
