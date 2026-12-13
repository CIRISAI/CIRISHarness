"""A dial across runners: each device of a run spec on its own runner, apps on platform legs and bare nodes on mesh
chunks of their own, meeting through the run's mailbox (crossrun.py). What CIRISAgent's cross-nat-pair.yml and the
linux-android chat of its five-platform run do, with the harness's verdicts.

    harness_run: 1
    dial: nat_pair
    devices:
      a: {platform: api}                       # a node on a runner of its own (a mesh chunk `node-a`)
      b: {platform: api}
      phone: {platform: android, destination: new_id, answers: {visible: false}}   # an app on the android leg
    suites:
      peer: {cmd: "python3 -m tools.qa_runner.nat_peer --node {node_url} --me {device} --in {inputs} --out {outputs}",
             format: json, report: "{work}/result.json", outputs: [contact], inputs: [contact]}
    joint:
      links: {cmd: "python3 tools/check_direct_links.py {records}", format: exit, needs: [a, b]}
    nat: {claim: direct}

WHERE EACH DEVICE RUNS. A device whose `platform` is an app platform runs on that platform's leg (one device per
leg; a leg with no device is refused). A device with `platform: api` runs on a mesh chunk of its own, named
`node-<device>`, on its own runner: one node, started as a shipped install starts (no `--bootstrap`), so it dials the
canonical and meets the others across their NATs. Its owner session is the node's console claim.

WHAT THE DEVICES DO. Either the cards plan the dial (every device names a `destination`; card_dial.py): the first
device in the dial's order is the COORDINATOR and walks the plan, every other device is a WORKER that performs its
own steps, through the mailbox (an api device through api_device, an app through its automation server). Or no
device names a destination: there is no plan, and each place runs the spec's suites with its own `{device}`,
`{node_url}`, `{inputs}` and `{outputs}`. A spec mixes the two by having no destination at all, or all of them.

THE BARRIER. Every place says it is ready and waits for every other before its mesh clock starts (crossrun.barrier):
a leg after `install`, a node chunk before its node boots. A place that never comes is `error`, and that place
starts no node.

VALUES BETWEEN RUNNERS (`outputs:` / `inputs:` on a suite). Two nodes on two runners must learn each other's contact
code or address. A suite that names `outputs: [contact]` writes one file per name into `{outputs}`; after it ends,
each value is checked and published to the mailbox under the run. A suite that names `inputs: [contact]` waits,
before it starts, for each name another device published, and finds it as a file in `{inputs}` (a name two devices
publish is one file per device: `{inputs}/contact.<device>`, and `contact` holds the first). A value is at most
VALUE_MAX bytes of text, its name a lower-case id, and it is never a secret: a name the redaction rules call secret,
or a value they would redact, is refused by name and not published. Every value published and consumed is in both
places' records.

NAT FACTS (`nat:`). After the run each node is asked how it reached the others: `GET /v1/federation/metrics`
(`data.host.direct_links`, a count), and its own log's lines (`direct link ESTABLISHED`, `stays on the relay`). No
route says per peer whether a link is direct, so the record says what the node said and where. With
`nat: {claim: direct}` the claim "the nodes reached each other directly" is `pass` only when every node itself reports
a direct link (a count of at least one, or an ESTABLISHED line), `fail` when a node reports none, and `unimplemented`
when a node said nothing either way.
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Callable, Optional

from ciris_harness import artifact_mailbox as am
from ciris_harness import capture as cap
from ciris_harness import crossrun as xr
from ciris_harness import run_record as rr

NODE_PREFIX = "node-"
API = "api"
VALUE_MAX = 4096
NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
#: How long a suite waits for an input another device has not published yet, at most (bounded again by the clock).
INPUT_WAIT_S = 900.0
NAT_KEYS = {"claim"}
NAT_CLAIMS = ("direct",)
LOG_DIRECT = re.compile(r"direct link ESTABLISHED", re.I)
LOG_RELAYED = re.compile(r"stays on the relay", re.I)


class DialAcross(ValueError):
    """The dial cannot be laid over these runners; the message names the device, the leg or the value."""


# ─── the spec ────────────────────────────────────────────────────────────────

def validate(doc: dict, where: str = "run spec") -> None:
    """`nat:` and suites' `outputs` / `inputs` (their other members are suite.py's and platform_leg.py's)."""
    nat = doc.get("nat")
    if nat is not None:
        if not isinstance(nat, dict) or set(nat) - NAT_KEYS or nat.get("claim") not in NAT_CLAIMS:
            raise DialAcross(f"{where}: `nat` is {{claim: direct}}, not {nat!r}")
    for name, s in (doc.get("suites") or {}).items():
        if not isinstance(s, dict):
            continue
        for k in ("outputs", "inputs"):
            v = s.get(k)
            if v is None:
                continue
            if not isinstance(v, list) or not all(isinstance(x, str) and NAME_RE.match(x) for x in v):
                raise DialAcross(f"{where}: suites.{name}.{k} is a list of lower-case names, not {v!r}")
            bad = [x for x in v if rr.SECRET_KEY_RE.search(x) or rr.ENV_SECRET_SUFFIX_RE.search(x)]
            if bad:
                raise DialAcross(f"{where}: suites.{name}.{k}: {bad} are named like secrets; a value carried between "
                                 "runners is never a secret")


def places(spec: dict) -> dict:
    """device -> where it runs: its app platform (a leg), or `node-<device>` (a mesh chunk)."""
    out = {}
    for d, b in (spec.get("devices") or {}).items():
        p = (b or {}).get("platform") if isinstance(b, dict) else None
        out[d] = f"{NODE_PREFIX}{d}" if p == API else p
    return out


def has_plan(spec: dict) -> bool:
    """True when the cards plan the dial (every device names a destination); False when none does."""
    dests = [bool((b or {}).get("destination")) for b in (spec.get("devices") or {}).values() if isinstance(b, dict)]
    if any(dests) and not all(dests):
        raise DialAcross("a dial across runners names a destination for every device (the cards plan it) or for "
                         "none (the suites do the work); this one mixes them")
    return bool(dests) and all(dests)


def order(spec: dict) -> list:
    """The dial's device order (card_dial._order: one approved by another comes after it, ties by name)."""
    from ciris_harness import card_dial as cd  # noqa: PLC0415
    return cd._order(spec.get("devices") or {})


def plan(spec: dict, legs: list, env: dict) -> dict:
    """The dial laid over the runners: {run, coordinator, devices: {device: place}, plan: bool}. Raises DialAcross."""
    where = places(spec)
    if not where:
        raise DialAcross("the run spec names no devices")
    unknown = {d: p for d, p in where.items() if not p}
    if unknown:
        raise DialAcross(f"device(s) {sorted(unknown)} name no `platform` (an app platform, or `api` for a node)")
    apps = {d: p for d, p in where.items() if not p.startswith(NODE_PREFIX)}
    by_leg: dict = {}
    for d, p in apps.items():
        by_leg.setdefault(p, []).append(d)
    two = {p: ds for p, ds in by_leg.items() if len(ds) > 1}
    if two:
        raise DialAcross(f"two devices on one leg ({two}); a leg runs one app")
    no_leg = {d: p for d, p in apps.items() if p not in legs}
    if no_leg:
        raise DialAcross(f"device(s) {no_leg} run on platforms this run has no leg for (add them to `platforms`)")
    idle = [p for p in legs if p not in by_leg]
    if idle:
        raise DialAcross(f"leg(s) {idle} run no device of the dial")
    return {"run": xr.run_id(env), "coordinator": order(spec)[0], "devices": where, "plan": has_plan(spec)}


def role_of(cross: dict, device: str) -> dict:
    return {**cross, "device": device, "role": "coordinator" if device == cross["coordinator"] else "worker"}


def leg_cross(cross: dict, platform: str) -> dict:
    return role_of(cross, next(d for d, p in cross["devices"].items() if p == platform))


def node_chunks(base: dict, cross: dict) -> list:
    """The mesh matrix: one chunk per node device, each on its own runner."""
    return [{**base, "chunk": p, "topology": "", "cross": role_of(cross, d)}
            for d, p in sorted(cross["devices"].items()) if p.startswith(NODE_PREFIX)]


def dial_doc(spec: dict) -> dict:
    """The run spec's dial as card_dial.parse_dial takes it."""
    from ciris_harness import card_dial as cd  # noqa: PLC0415
    return {"dial": spec.get("dial") or spec.get("run") or "dial", "texts": dict(spec.get("texts") or {}),
            "assert": list(spec.get("assert") or []),
            "devices": {d: {k: v for k, v in (b or {}).items() if k in cd.DEVICE_KEYS}
                        for d, b in (spec.get("devices") or {}).items()}}


def card_planner(cfg=None) -> Callable[[dict], object]:
    def go(doc: dict):
        from ciris_harness import card_dial as cd  # noqa: PLC0415
        from ciris_harness import card_plan as cp  # noqa: PLC0415
        j = cp.Journey(cfg=cfg)
        return cd.resolve(cd.parse_dial(doc, ov=j.ov), j)
    return go


# ─── values between runners ──────────────────────────────────────────────────

def check_value(name: str, value: str, secrets=()) -> Optional[str]:
    """Why this value may not travel, or None."""
    if not NAME_RE.match(name):
        return f"{name!r} is not a lower-case name"
    if rr.SECRET_KEY_RE.search(name) or rr.ENV_SECRET_SUFFIX_RE.search(name):
        return f"{name!r} is named like a secret"
    if len(value.encode("utf-8")) > VALUE_MAX:
        return f"{name}: {len(value.encode('utf-8'))} bytes, more than {VALUE_MAX}"
    if any(ord(c) < 32 and c not in "\n\t" for c in value):
        return f"{name}: a control character"
    if rr.scrub({"v": value}, secrets) != {"v": value}:
        return f"{name}: the value looks like a secret (the redaction rules would hide it)"
    return None


def publish(rv, run: str, device: str, out_dir: Path, names: list, secrets=()) -> tuple[dict, list]:
    """Each named file in out_dir, checked and put on the mailbox. ({name: value} published, [problems])."""
    done, bad = {}, []
    for n in names:
        p = Path(out_dir) / n
        if not p.is_file():
            bad.append(f"output {n}: the suite wrote no {p}")
            continue
        try:
            v = p.read_text(encoding="utf-8").strip()
        except (OSError, UnicodeDecodeError) as e:
            bad.append(f"output {n}: unreadable ({type(e).__name__})")
            continue
        why = check_value(n, v, secrets)
        if why:
            bad.append(f"output {why}; not published")
            continue
        try:
            rv.put(f"{run}/value/{n}/{device}", {"name": n, "value": v, "from": device, "t": time.time()})
        except am.MailboxError as e:           # said by name; the suite's row becomes an error
            bad.append(f"output {n}: not published: {e}")
            continue
        done[n] = v
    return done, bad


def collect(rv, run: str, names: list, devices: list, me: str, in_dir: Path, timeout_s: float,
            poll_s: float = 2.0, now: Callable[[], float] = time.monotonic,
            sleep: Callable[[float], None] = time.sleep) -> tuple[dict, list]:
    """Wait for each name from any other device; write `<name>` (the first device's, by name) and `<name>.<device>`
    into in_dir. ({name: {device: value}}, [names never published]). A mailbox that cannot be read ends the wait,
    and each missing name then says so (`contact (the mailbox ... HTTP 403 ...)`)."""
    in_dir = Path(in_dir)
    in_dir.mkdir(parents=True, exist_ok=True)
    others = [d for d in devices if d != me]
    got: dict = {}
    end = now() + timeout_s
    broke = None
    while True:
        try:
            for n in names:
                for d in others:
                    if d in got.get(n, {}):
                        continue
                    doc = rv.get(f"{run}/value/{n}/{d}", 0)
                    if doc is not None and check_value(n, str(doc.get("value", ""))) is None:
                        got.setdefault(n, {})[d] = str(doc["value"])
        except am.MailboxError as e:
            broke = str(e)
        missing = [n for n in names if not got.get(n)]
        if not missing or broke or now() >= end:
            break
        sleep(min(poll_s, max(0.0, end - now())))
    if broke:
        missing = [f"{n} ({broke})" for n in missing]
    for n, by in got.items():
        for d, v in sorted(by.items()):
            (in_dir / f"{n}.{d}").write_text(v, encoding="utf-8")
        (in_dir / n).write_text(by[sorted(by)[0]], encoding="utf-8")
    return got, missing


# ─── NAT facts ───────────────────────────────────────────────────────────────

def nat_facts(device: str, node_url: Optional[str], token: Optional[str] = None, log_path: Optional[Path] = None,
              reader: Optional[Callable] = None) -> dict:
    """What one node said about how it reached the others: the API's count, and its log's lines. Never a guess."""
    from ciris_harness import card_reach  # noqa: PLC0415
    count = None
    if node_url:
        try:
            count = (reader or card_reach.direct_links)(node_url, token)
        except Exception:  # noqa: BLE001 — an API that does not answer says nothing; it is recorded as unknown
            count = None
    est = rel = None
    if log_path is not None and Path(log_path).is_file():
        text = Path(log_path).read_text(encoding="utf-8", errors="replace")
        est, rel = len(LOG_DIRECT.findall(text)), len(LOG_RELAYED.findall(text))
    if (count or 0) >= 1 or (est or 0) >= 1:
        link = "direct"
    elif count == 0 or (est == 0 and rel):
        link = "relayed"
    else:
        link = "unknown"
    return {"device": device, "direct_links": count,
            "api": "GET /v1/federation/metrics data.host.direct_links" if count is not None else "no answer",
            "log": ({"direct_established": est, "stays_on_relay": rel} if est is not None else "no node log here"),
            "link": link}


def nat_row(facts: list, claim: Optional[str]) -> Optional[dict]:
    """The claim over every node's facts: pass only when every node itself reports a direct link."""
    if not claim:
        return None
    links = {f["device"]: f["link"] for f in facts}
    if not facts:
        return {"name": "nat", "verdict": "error", "seconds": 0, "detail": "no node's NAT facts were read"}
    if all(v == "direct" for v in links.values()):
        v, why = "pass", f"every node reports a direct link ({links})"
    elif any(v == "relayed" for v in links.values()):
        v, why = "fail", f"a node reports no direct link ({links})"
    else:
        v, why = "unimplemented", (f"a node said nothing about its links ({links}): no direct-link count from its API "
                                   "and no log line; the claim cannot be judged")
    return {"name": "nat", "verdict": v, "seconds": 0, "detail": why, "facts": facts}


def leg_device(spec: dict, platform: str) -> Optional[str]:
    d, _ = cap.leg_device(spec, platform)
    return d


# ─── a node chunk: one node of the dial on a runner of its own ──────────────

def node_chunk(chunk: dict, spec: dict, clock, work: Path, root: Path, env: dict, installer: Callable, *,
               rendezvous=None, planner: Optional[Callable] = None, coordinator: Optional[Callable] = None,
               worker_factory: Optional[Callable] = None, nat_reader: Optional[Callable] = None,
               mesh_factory: Optional[Callable] = None, barrier_s: Optional[float] = None) -> dict:
    """The mesh job's body for `node-<device>`: install, the barrier (before the clock), one shipped node, its part
    of the dial (coordinator or worker), the suites with their values, the NAT facts, the log gate. A record of it,
    whatever happened."""
    from ciris_harness import api_device  # noqa: PLC0415
    from ciris_harness import capped  # noqa: PLC0415
    from ciris_harness import card_coordinator as cc  # noqa: PLC0415
    from ciris_harness import components as comp  # noqa: PLC0415
    from ciris_harness import mesh as ms  # noqa: PLC0415
    from ciris_harness import native  # noqa: PLC0415
    from ciris_harness import suite as su  # noqa: PLC0415
    from ciris_harness import teardown as td  # noqa: PLC0415
    x = chunk["cross"]
    d = x["device"]
    out: dict = {"device": d, "role": x["role"], "cross": x, "rows": [], "suites": [], "exchange": {}}
    rows = out["rows"]

    def done() -> dict:
        vs = [r["verdict"] for r in rows] + [r["verdict"] for r in out["suites"]]
        out["verdict"] = su.worst(vs) if vs else "error"
        out["failure"] = "; ".join(f"{r.get('name') or r.get('suite')}: {r['verdict']} ({r.get('detail') or r.get('why')})"
                                   for r in rows + out["suites"] if r["verdict"] != "pass") or None
        return out
    try:
        rv = rendezvous or xr.mailbox(json.loads(env.get(xr.ADDRESS_ENV) or "{}"), env.get(xr.TOKEN_ENV), env, d)
    except (ValueError, KeyError, TypeError) as e:
        rows.append({"name": "mailbox", "verdict": "error", "detail": f"{xr.ADDRESS_ENV} is not a mailbox address: {e}"})
        return done()
    except am.MailboxError as e:
        rows.append({"name": "mailbox", "verdict": "error", "detail": str(e)})
        return done()
    out["mailbox"] = getattr(rv, "kind", type(rv).__name__)
    installed = installer(comp.from_env(env) or {}, work, local=ms._local(env, work))
    out["installed"] = {k: v.as_dict() for k, v in installed.items()}
    server = installed.get("server")
    if server is None or not server.usable:
        rows.append({"name": "server", "verdict": "unimplemented" if server is None or server.status != "failed"
                     else "error", "detail": f"the server to boot is {server.status if server else 'missing'}"})
        return done()
    t0 = time.monotonic()
    try:
        said = xr.barrier(rv, x["run"], d, sorted(x["devices"]),
                          barrier_s if barrier_s is not None else capped.BRINGUP_MINUTES * 60)
        rows.append({"name": "barrier", "verdict": "pass", "detail": said, "seconds": round(time.monotonic() - t0, 1)})
    except (TimeoutError, am.MailboxError) as e:
        rows.append({"name": "barrier", "verdict": "error", "detail": str(e), "seconds": round(time.monotonic() - t0, 1)})
        return done()
    watchdog: list = []

    def arm() -> None:
        if not watchdog:
            watchdog.append(clock.watchdog(lambda: td.teardown(work, grace=10)))
    mesh = (mesh_factory or native.NativeMesh)(server.bin, work, clock, native.PortPlan(), state=work, env=env,
                                               on_first_start=arm)
    secrets: list = []
    try:
        node = mesh.add({"id": d, "claim": True}, shipped=True)
        secrets = [node.token] if node.token else []
        rows.append({"name": "node", "verdict": "pass", "detail": f"{d} up at {node.url}, shipped (dials the canonical)"})
        body = (spec.get("devices") or {}).get(d) or {}
        if x.get("plan"):
            # both roles plan: the coordinator walks it; a worker types this device's texts from it
            dp = (planner or card_planner())(dial_doc(spec))
            texts = dict((getattr(dp, "texts", {}) or {}).get(d, {}))
            mine = api_device.from_spec(d, {"api": node.url, "bindings": body.get("bindings")}, texts, run=x["run"],
                                        base=root)
            mine._token = node.token or None
            t1 = time.monotonic()
            if x["role"] == "coordinator":
                ex = {o: (mine if o == d else cc.RemoteExecutor(rv, x["run"], o)) for o in x["devices"]}
                rep = (coordinator or cc.Coordinator)(ex).run(dp.steps)
                out["dial"] = {"steps": rep.steps, "observations": rep.observations}
                rows.append({"name": "dial (coordinator)", "verdict": "pass" if rep.ok else "fail",
                             "detail": rep.failure or f"{len(rep.steps)} step(s)", "seconds": round(time.monotonic() - t1, 1)})
            else:
                w = (worker_factory or cc.Worker)(rv, x["run"], d, None, executor=mine)
                stopped = w.serve(idle_timeout=max(1.0, clock.remaining_s()))
                rows.append({"name": "dial (worker)", "verdict": "pass" if stopped else "error",
                             "detail": "the coordinator said stop" if stopped else
                             "the coordinator never said stop before the mesh deadline",
                             "seconds": round(time.monotonic() - t1, 1)})
        if all(r["verdict"] == "pass" for r in rows):
            values = {"target": str(chunk.get("target") or ""), "server_bin": server.bin, "device": d,
                      "node_url": node.url, "model": str(chunk.get("model") or "mock"),
                      "seed": str(chunk.get("seed") or ""), "nodes": str(mesh.write_state(work / "nodes.json")),
                      "server_python": su.Unavailable("not in a dial across runners"),
                      "agent_bin": su.Unavailable("not in a dial across runners"),
                      "agent_python": su.Unavailable("not in a dial across runners"),
                      "server_wheel": su.Unavailable("not in a dial across runners"),
                      "agent_wheel": su.Unavailable("not in a dial across runners"), "topology": "",
                      "known_red_flag": "", "port_lo": "", "port_hi": ""}
            passed: set = set()
            for s in su.from_spec(spec):
                if [n for n in s.needs if n not in passed]:
                    out["suites"].append({"suite": s.name, "verdict": "error", "why": "not run: a suite it needs did not pass"})
                    continue
                box = work / "exchange" / s.name
                (box / "out").mkdir(parents=True, exist_ok=True)
                vals = {**values, "inputs": str(box / "in"), "outputs": str(box / "out")}
                got, missing = ({}, [])
                if s.inputs:
                    got, missing = collect(rv, x["run"], list(s.inputs), sorted(x["devices"]), d, box / "in",
                                           min(INPUT_WAIT_S, clock.remaining_s()))
                if missing:
                    out["suites"].append({"suite": s.name, "verdict": "error", "consumed": got,
                                          "why": f"not run: input(s) {missing} were never published by another device"})
                    continue
                r = su.run(s, vals, clock, work, root, env=env, secrets=secrets, on_start=arm)
                if got:
                    r["consumed"] = got
                if s.outputs:
                    pub, bad = publish(rv, x["run"], d, box / "out", list(s.outputs), [*secrets, *rr.env_secrets(env)])
                    r["published"] = pub
                    if bad:
                        r["verdict"] = su.worst([r["verdict"], "error"])
                        r["why"] = "; ".join([x_ for x_ in (r.get("why"), *bad) if x_])
                out["suites"].append(r)
                out["exchange"][s.name] = {"published": r.get("published") or {}, "consumed": got}
                if r["verdict"] == "pass":
                    passed.add(s.name)
        claim = (spec.get("nat") or {}).get("claim")
        if claim:
            row = nat_row([nat_facts(d, node.url, node.token or None, node.log_path, nat_reader)], claim)
            out["nat"] = row["facts"] if row and "facts" in row else None
            rows.append(row)
    except native.NativeError as e:
        rows.append({"name": "node", "verdict": "error", "detail": f"NativeError: {e}"})
    except am.MailboxError as e:               # the mailbox stopped answering mid-run: an error, by name and status
        rows.append({"name": "mailbox", "verdict": "error", "detail": str(e)})
    finally:
        out["nodes"] = mesh.state_doc()
        mesh.stop_all()
        ms._evidence(work, [work / "nodes", work / "suites"], secrets)
    row = ms.gate_row(spec, root, env, "mesh", ms.gate_values(work, str(chunk.get("target") or ""), chunk),
                      [*secrets, *rr.env_secrets(env)])
    if row is not None:
        out["log_gate"] = row
        rows.append({**row, "name": row.get("name", "log gate")})
    return done()
