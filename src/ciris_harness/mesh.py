"""The bodies of the reusable workflow's `gate` and `mesh` jobs, each writing one record. (The `platform` job is
platform_leg.py's: `ciris-harness platform ...`.)

    ciris-harness mesh --kind gate --records records [--target new_id]
    ciris-harness mesh --kind mesh --chunk '{"chunk": "all", "mode": "suite", "spec": "..."}' --records records --work "$W"

WHAT RUNS. The gate job runs the consumer's destinations check and plans the target when the manifest has cards (a
consumer without cards has nothing to gate, and writes no gate record). When the cards come from a bundle
(`cards_bundle`, cards_bundle.py) the card gate is the PRODUCER's, run in the producer's CI at the bundle's commit:
it is not run again here (the full gate needs the producer's whole tree, which the bundle does not carry). The
record is then the bundle's provenance (repo, version, commit, sha256), `pass` because resolving it verified every
file (one that does not verify never gets this far: `error`), with `gated_by: producer`; a target is still planned.
Either way, a consumer's OWN gate runs too: a `consumer_gate(cfg, target)` in its adapters module, returning
{"verdict": one of the four, "failure": why or None, ...}; its verdict joins the job's. The mesh job runs the built-in provider,
`native_provider`, over the chunk `resolve` emitted:

  mode suite    the run spec's suites (suite.py, H4), each against the components install.py put on this runner;
                the suite starts its own nodes (`ciris-harness server` does), so the harness starts none
  kind suite    one LANE of a suite run that starts no node (lanes.py, H13): the same suites, under the no-node cap
                (capped.SUITE_CAP_MINUTES), with `{lane}`, `{lanes}` and each suite's `{slice}`; the record's
                command is `suite` and its `lane` member names the lane, the lane count and the slices. The suites'
                `{work}/evidence/` is the lane's evidence artifact, and nothing of it is copied beside the record.
  mode roll     the long jump (roll.py, H5): the spec's `roll:`
  run, dial ... a topology booted by the native provider (native.py, H7), the `schedule:` run on it (H19 minimal),
                a dial's `platform: api` devices driven on its nodes (api_device), then the suites, with `{nodes}`
                naming what was started
  run, case     the spec's `scenario:` (or the target `seat_peer_memory`): the native provider's built-in case,
                peer_churn.py, on its own seat and throwaway peers; the record's `scenario` member

What the chunk asks and the provider cannot do is `unimplemented` by name, never a pass.

THE LOG GATE (log_gate.py). After the suites or the topology, and after a roll or the built-in case, the logs the
consumer's gate names for that place (`mesh:` or `roll:`) are read for deny lines; the record's `log_gate` member
is its row, and its verdict joins the job's (a deny line `fail`, a log it could not read `error`).

THE CLOCK. The provider calls `MeshClock.start()` as its first node (or suite, or boot) starts, starts every node
with the identity TTL derived at that moment, and then arms `clock.watchdog(teardown)`, which ends the mesh at the
deadline. The record's `mesh` member is `clock.as_record()`; the job summary prints the seconds held against the cap.

THE LINE AND THE SUMMARY. The job ends with one line, `mesh <chunk>: <verdict> (<why>); <the clock>`, which is also
the job summary's. Its `why` names every suite that is not a pass with that suite's own reason, and a native
suite's reason names what broke and what failed together (suite.py). Above the line, and under it in the summary,
every scenario of a native suite that is not a pass is listed with its first failing step (suite.not_passing_lines).

LOCAL RUNS may name binaries instead of the resolved components: `HARNESS_SERVER_BIN`, and for a roll's
from-version `HARNESS_FROM_BIN`. Each is recorded as `local`, never as the resolved release.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import time
from pathlib import Path
from typing import Callable, Optional

from ciris_harness import capped
from ciris_harness import cards_bundle as cb
from ciris_harness import components as comp
from ciris_harness import fixture as fxm
from ciris_harness import harness_config as hc
from ciris_harness import install as inst
from ciris_harness import lanes as ln
from ciris_harness import log_gate as lg
from ciris_harness import native
from ciris_harness import peer_churn as pc
from ciris_harness import roll as rl
from ciris_harness import run_record as rr
from ciris_harness import run_spec
from ciris_harness import suite as su
from ciris_harness import teardown as td
from ciris_harness import with_ai

#: What each mesh-holding kind is waiting on, by build-order item, when no provider takes it.
UNIMPLEMENTED = {
    "mesh": "no provider is registered for the mesh job",
}
NOTHING_TO_DO = ("the run spec gives the mesh job nothing it can do: no `suites:`, no `roll:` in roll mode, and no "
                 "topology for the native provider to boot (suite mode boots none)")
#: A provider registered by a consumer or a later engine: kind -> (chunk, clock, work) -> record fields.
PROVIDERS: dict[str, Callable] = {}
#: Where a provider leaves redacted logs; `main` copies them beside the job's record.
EVIDENCE = "evidence"
LOCAL_SERVER_ENV = "HARNESS_SERVER_BIN"
LOCAL_FROM_ENV = "HARNESS_FROM_BIN"


def register(kind: str, fn: Callable) -> None:
    PROVIDERS[kind] = fn


def _record(kind: str, verdict: str, why: Optional[str], extra: dict) -> dict:
    doc = {"command": kind, "started": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "verdict": verdict,
           "ok": verdict == "pass", "failure": why}
    comps = comp.from_env()
    if comps is not None:
        doc["components"] = comps
    bundle = hc.bundle_named()
    if bundle is not None:
        doc["cards_bundle"] = bundle
    doc.update(extra)
    return doc


def consumer_gate(cfg: hc.HarnessConfig, target: str) -> Optional[dict]:
    """The consumer's own gate: `consumer_gate(cfg, target)` in its adapters module, as a row
    {verdict, failure, ...}; None when it declares none. One that raises or answers outside the four verdicts is
    `error` by name."""
    if not cfg.adapters:
        return None
    fn = getattr(hc.import_adapters(cfg), "consumer_gate", None)
    if fn is None:
        return None
    try:
        row = fn(cfg, target)
    except Exception as e:  # noqa: BLE001 - the consumer's check raised: the row says what
        return {"verdict": "error", "failure": f"consumer_gate raised {type(e).__name__}: {e}"}
    if not isinstance(row, dict) or row.get("verdict") not in su.ORDER:
        return {"verdict": "error", "failure": f"consumer_gate answered {row!r}, not {{verdict: one of "
                                               f"{list(su.ORDER)}, failure}}"}
    return {**row, "failure": row.get("failure")}


def _with_own(doc: dict, own: Optional[dict]) -> dict:
    """The gate record with the consumer's own gate's row joined: the worse verdict, both reasons."""
    if own is None:
        return doc
    doc["consumer_gate"] = own
    v = su.worst([doc["verdict"], own["verdict"]])
    if own["verdict"] != "pass":
        doc["failure"] = "; ".join(x for x in (doc.get("failure"), f"consumer_gate: {own.get('failure')}") if x)
    doc.update(verdict=v, ok=v == "pass")
    return doc


def gate(target: str = "", cfg: Optional[hc.HarnessConfig] = None, model: Optional[str] = None) -> Optional[dict]:
    """The consumer's card gate: the destinations check, then the target's plan; with cards from a bundle, the
    bundle's provenance instead of the producer's gate. The consumer's own gate joins either. None when it has no
    cards and no gate of its own. The target is planned with the texts the platform legs type for the run's `model`
    (with_ai.plan_texts; `model` None: $HARNESS_MODEL, else `mock`), the key as a placeholder."""
    cfg = cfg or hc.current()
    model = os.environ.get("HARNESS_MODEL", with_ai.MOCK) if model is None else model
    own = consumer_gate(cfg, target)
    if cfg.cards is None:
        return None if own is None else _with_own(_record("gate", "pass", None, {}), own)
    from ciris_harness import card_plan as cp  # noqa: PLC0415
    j = cp.Journey(cfg=cfg)
    extra: dict = {}
    if cfg.cards_bundle:
        b = hc.bundle_named(cfg)
        extra.update(cards_bundle=b, gated_by="producer",
                     gate=f"the cards were gated by their producer, {b['repo']}, at commit {b['commit']} (the card "
                          f"bundle for client {b['version']}, zip sha256 {b['sha256']}, every file verified); the "
                          "producer's gate is not run again here")
    else:
        r = cp.check_exits(j)
        extra.update(problems=r.problems, reached=r.reached)
        if r.problems:
            return _with_own(_record("gate", "fail", "; ".join(r.problems[:5]), extra), own)
    if target and target in j.ov.destinations:
        try:
            from ciris_harness.first_run import DEFAULT_TEXTS  # noqa: PLC0415
            extra["plan"] = cp.plan(j, target, texts=with_ai.plan_texts(model, DEFAULT_TEXTS)).as_dict()
        except cp.PlanError as e:
            return _with_own(_record("gate", "fail", f"{target}: {e}", extra), own)
    return _with_own(_record("gate", "pass", None, extra), own)


# ── the built-in mesh provider ───────────────────────────────────────────────

def _local(env: dict, work: Optional[Path] = None) -> dict:
    """The local binaries this run uses: HARNESS_SERVER_BIN, else what a previous `ciris-harness install
    --server-bin` recorded as `local` in <work>/installed.json (CIRISServer's first local use: install recorded
    the binary and the mesh call ignored it, so every suite was `unimplemented`)."""
    if env.get(LOCAL_SERVER_ENV):
        return {"server": env[LOCAL_SERVER_ENV]}
    if work is not None:
        try:
            state = json.loads((Path(work) / inst.STATE).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return {name: row["bin"] for name, row in state.items()
                if isinstance(row, dict) and row.get("status") == inst.LOCAL and row.get("bin")}
    return {}


def run_dial(spec: dict, devices: dict, mesh: native.NativeMesh, root: Path, run_id: str,
             coordinator: Optional[Callable] = None) -> dict:
    """A dial whose devices are all `platform: api`, driven on the native nodes (api_device), one device per node:
    `api: <node id>` names it, else the device's own name. Each device starts with its node's owner session."""
    from ciris_harness import api_device  # noqa: PLC0415
    from ciris_harness import card_coordinator as cc  # noqa: PLC0415
    from ciris_harness import card_dial as cd  # noqa: PLC0415
    from ciris_harness import card_plan as cp  # noqa: PLC0415
    doc = {"dial": spec.get("run") or spec.get("dial") or "run", "texts": spec.get("texts") or {},
           "assert": spec.get("assert") or [], "reach": "local",
           "devices": {d: {k: v for k, v in b.items() if k in cd.DEVICE_KEYS} for d, b in devices.items()}}
    nodes = {d: (b.get("api") or d) for d, b in devices.items()}
    missing = {d: n for d, n in nodes.items() if n not in mesh.nodes}
    if missing:
        return {"verdict": "error", "failure": f"device(s) {missing} name no node of the topology "
                                               f"({sorted(mesh.nodes)})"}
    try:
        plan = cd.resolve(cd.parse_dial(doc), cp.Journey())
    except (cp.PlanError, hc.HarnessError) as e:
        return {"verdict": "error", "failure": f"the dial cannot be planned: {type(e).__name__}: {e}"}
    ex = {}
    for d in plan.order:
        n = mesh.nodes[nodes[d]]
        ex[d] = api_device.from_spec(d, {"api": n.url, "bindings": devices[d].get("bindings")}, plan.texts[d],
                                     run=run_id, base=root)
        ex[d]._token = n.token or None                 # the owner session the native claim made
    rep = (coordinator or cc.Coordinator)(ex).run(plan.steps)
    return {"verdict": "pass" if rep.ok else "fail", "failure": rep.failure, "steps": rep.steps,
            "devices": {d: nodes[d] for d in plan.order}}


def native_provider(chunk: dict, clock: capped.MeshClock, work: Path, *, root: Optional[Path] = None,
                    env: Optional[dict] = None, installer: Callable = inst.install,
                    coordinator: Optional[Callable] = None) -> dict:
    """The mesh job's body: suites, a roll, or a native topology with its schedule, dial and suites."""
    env = dict(os.environ if env is None else env)
    root = Path(root or Path.cwd()).resolve()
    work = Path(work).resolve()
    work.mkdir(parents=True, exist_ok=True)
    spec = run_spec.load(root / chunk["spec"]) if chunk.get("spec") else {}
    if chunk.get("cross"):                    # one node of a dial across runners (crossdial.py)
        from ciris_harness import crossdial  # noqa: PLC0415
        return crossdial.node_chunk(chunk, spec, clock, work, root, env, installer, coordinator=coordinator)
    mode, target = chunk.get("mode", "run"), str(chunk.get("target") or "")
    strictness = chunk.get("strictness", "strict")
    idents = comp.from_env(env) or {}
    local = _local(env, work)
    watchdog: list = []

    def arm() -> None:
        if not watchdog:
            watchdog.append(clock.watchdog(lambda: td.teardown(work, grace=10)))

    if mode == "roll":
        doc = spec.get("roll")
        if not doc:
            return {"verdict": "error", "failure": "mode roll needs `roll:` in the run spec"}
        if rl.in_place(doc):
            return {"verdict": "unimplemented", "failure": "an in-place roll (`roll.upgrade`) runs on a platform "
                    "leg, whose host runs the from-version: name the leg with the `platforms` input"}
        name = doc.get("component", "server")
        installed = installer(idents, work, local=local)
        frm = None
        if "from" in doc:
            if env.get(LOCAL_FROM_ENV):
                b = str(Path(env[LOCAL_FROM_ENV]).resolve())
                frm = inst.Installed(name, inst.LOCAL, inst.version_of(b), b, note="a local from-binary")
            elif isinstance(chunk.get("roll_from"), dict):
                frm = inst.install_one(chunk["roll_from"], work / "from")
            else:
                return {"verdict": "error", "failure": "resolve did not decide the roll's from-version"}
        out = rl.run(doc, work=work, root=root, clock=clock, to=installed.get(name), frm=frm, target=target,
                     repo=env.get("GITHUB_REPOSITORY", ""), env=env, arm=arm)
        out["installed"] = {k: v.as_dict() for k, v in installed.items()}
        if frm is not None:
            out["installed"]["from"] = frm.as_dict()
        rw = work / "roll"
        _gate_into(out, gate_row(spec, root, env, "roll", {**gate_values(work, target, chunk), "roll": str(rw),
                                                             "home": str(rw / "home")}, rr.env_secrets(env)))
        _fixture_into(out, spec, work, env)
        _evidence(work, [work / "roll"], ())
        return out

    suites = su.from_spec(spec)
    # ONE SUITE BY NAME, for iteration: `suite` in the chunk (or HARNESS_SUITE) runs only that suite and what it
    # `needs`. CIRISServer iterating one scenario ran its roll rehearsal every time, doubling the wall time.
    only = str(chunk.get("suite") or env.get("HARNESS_SUITE") or "").strip()
    if only:
        by = {x.name: x for x in suites}
        if only not in by:
            return {"verdict": "error", "failure": f"suite {only!r} is not a mesh suite of the run spec ({sorted(by)})"}
        keep, todo = set(), [only]
        while todo:
            n = todo.pop()
            if n not in keep:
                keep.add(n)
                todo.extend(by[n].needs)
        suites = [x for x in suites if x.name in keep]
    try:
        case = pc.from_spec(spec, target) if mode != "suite" else None
    except pc.ChurnError as e:
        return {"verdict": "error", "failure": f"ChurnError: {e}"}
    if case is not None:
        out = run_case(case, spec, chunk, clock, work, root, env, installer(idents, work, local=local), arm)
        _gate_into(out, gate_row(spec, root, env, "mesh", gate_values(work, target, chunk), rr.env_secrets(env)))
        return out
    topo_src = chunk.get("topology") or spec.get("topology")
    boots = mode != "suite" and bool(topo_src)
    if not suites and not boots:
        return {"verdict": "unimplemented", "failure": NOTHING_TO_DO}
    installed = installer(idents, work, local=local)
    server = installed.get("server")
    agent = installed.get("agent")

    def slot(i: Optional[inst.Installed], what: str):
        if i is not None and i.usable and what == "wheel":
            if i.detail.get("wheel"):
                return i.detail["wheel"]
            return su.Unavailable(f"the {i.name} is not a wheel build (kind: wheel)")
        if i is not None and i.usable and getattr(i, what):
            return getattr(i, what)
        if i is not None and i.usable and i.detail.get("kind") == "wheel":
            return su.Unavailable(f"the {i.name} is the wheel its build made ({i.detail.get('filename')}), not "
                                  f"installed by the harness: a suite installs it from {{{i.name}_wheel}}")
        return su.Unavailable(f"the {i.name if i else 'component'} is {i.status if i else 'missing'}"
                              + (f" ({i.note})" if i and i.note else ""))
    values = {"target": target or "all", "server_bin": slot(server, "bin"), "server_python": slot(server, "python"),
              "agent_bin": slot(agent, "bin"), "agent_python": slot(agent, "python"),
              "server_wheel": slot(server, "wheel"), "agent_wheel": slot(agent, "wheel"),
              "topology": topo_src if isinstance(topo_src, str) else "",
              "known_red_flag": "--include-known-red" if chunk.get("include_known_red") else "",
              "seed": str(chunk.get("seed") or ""), "port_lo": "", "port_hi": "",
              "model": str(chunk.get("model") or env.get("HARNESS_MODEL") or "mock"),
              "lane": str(chunk.get("lane") or 1), "lanes": str(chunk.get("lanes") or 1),
              "nodes": su.Unavailable("the native provider started no nodes in this run")}
    out: dict = {"installed": {k: v.as_dict() for k, v in installed.items()}, "suites": [], "unimplemented": []}
    slices = chunk.get("slices") if isinstance(chunk.get("slices"), dict) else {}
    if chunk.get("lane"):
        out["lane"] = {"lane": chunk["lane"], "lanes": chunk.get("lanes"),
                       "slices": {k: {"names": v.get("names"), "sha256": v.get("sha256"), "cases": v.get("cases"),
                                      "cases_sha256": v.get("cases_sha256")} for k, v in slices.items()}}
    verdicts: list = []
    mesh = sched = None
    secrets: list = []
    try:
        if boots:
            t = native.load_topology(topo_src, root)
            out["topology"] = t
            bad, later = native.check_schedule(spec.get("schedule"), t)
            out["unimplemented"] += native.unimplemented(t) + later
            devices = spec.get("devices") or {}
            not_api = sorted(d for d, b in devices.items() if (b or {}).get("platform") != "api")
            if not_api:
                out["unimplemented"].append(f"device(s) {not_api} are app platforms: the platform job's legs, "
                                            "not the mesh job's")
            if bad:
                verdicts.append("error")
                out["failure"] = "; ".join(bad)
            elif native.unimplemented(t):
                verdicts.append("unimplemented")
            elif server is None or not server.usable:
                verdicts.append("unimplemented" if server is None or server.status != inst.FAILED else "error")
                out["unimplemented"].append(f"the server to boot is {server.status if server else 'missing'}: "
                                            f"{server.note if server else ''}")
            else:
                mesh = native.NativeMesh(server.bin, work, clock,
                                         native.PortPlan(avoid={s.name: s.port_range for s in suites}),
                                         state=work, env=env, on_first_start=arm)
                mesh.boot(t)
                secrets = [n.token for n in mesh.nodes.values() if n.token]
                values["nodes"] = str(mesh.write_state(work / "nodes.json"))
                sched = native.Scheduler(mesh, spec.get("schedule"))
                sched.start()
                api = {d: b for d, b in devices.items() if (b or {}).get("platform") == "api"}
                if api and not not_api:
                    out["dial"] = run_dial(spec, api, mesh, root, env.get("GITHUB_RUN_ID", "local"), coordinator)
                    verdicts.append(out["dial"]["verdict"])
        passed: set = set()
        for s in suites:
            unmet = [n for n in s.needs if n not in passed]
            if unmet:
                out["suites"].append({"suite": s.name, "verdict": "error", "why": f"not run: it needs {unmet}, "
                                                                                   "which did not pass"})
                verdicts.append("error")
                continue
            if s.port_range:
                values["port_lo"], values["port_hi"] = str(s.port_range[0]), str(s.port_range[1])
            sl = slices.get(s.name)
            bad = ln.check_slice(root, s.name, sl) if sl is not None else ""
            if bad:
                out["suites"].append({"suite": s.name, "verdict": "error", "why": f"not run: {bad}"})
                verdicts.append("error")
                continue
            r = su.run(s, values, clock, work, root, env=env, strictness=strictness, state_work=work,
                       secrets=secrets, on_start=arm, slice_names=sl.get("names") if sl is not None else None)
            out["suites"].append(r)
            verdicts.append(r["verdict"])
            if r["verdict"] == "pass":
                passed.add(s.name)
        if sched is not None:
            sched.finish(clock.remaining_s())
            out["schedule"] = sched.log
            failed = [r for r in sched.log if not r.get("ok")]
            if failed:
                verdicts.append("fail")
                out["failure"] = "; ".join(f"schedule[{r['i']}] {r['op']} {r['node']}: {r['result']}" for r in failed)
    except (native.NativeError, native.TopologyError) as e:
        verdicts.append("error")
        out["failure"] = f"{type(e).__name__}: {e}"
    finally:
        if sched is not None:
            sched.stopped.set()
        if mesh is not None:
            out["nodes"] = mesh.state_doc()
            out["events"] = mesh.events
            mesh.stop_all()
            secrets = [n.token for n in mesh.nodes.values() if n.token] or secrets
        _evidence(work, [work / "nodes", work / "suites"], secrets)
    row = gate_row(spec, root, env, "mesh", gate_values(work, target, chunk), [*secrets, *rr.env_secrets(env)])
    if row is not None:
        out["log_gate"] = row
        verdicts.append(row["verdict"])
    if out["unimplemented"]:
        verdicts.append("unimplemented")
    v = su.worst(verdicts) if verdicts else "pass"
    out["verdict"] = v
    _fixture_into(out, spec, work, env)
    v = out.pop("verdict")
    if not out.get("failure"):
        out["failure"] = "; ".join([f"suite {r['suite']}: {r['verdict']} ({r['why']})" for r in out["suites"]
                                    if r["verdict"] != "pass" and r.get("why")]
                                   + ([f"dial: {out['dial'].get('failure')}"] if out.get("dial", {}).get("failure")
                                      else [])
                                   + ([f"log gate: {row['detail']}"] if row and row["verdict"] != "pass" else [])
                                   + out["unimplemented"]) or None
    return rr.scrub({**out, "verdict": v}, secrets)


def gate_values(work: Path, target: str, chunk: dict) -> dict:
    """The slots a mesh's log gate paths may name."""
    return {"work": str(work), "target": target or "all", "seed": str(chunk.get("seed") or "")}


def gate_row(spec: dict, root: Path, env: dict, place: str, values: dict, secrets=()) -> Optional[dict]:
    """The log gate's row for this place (log_gate.scan), None when the run has no gate there; a gate that cannot
    be loaded here is an `error` row, never a skipped gate."""
    try:
        try:
            manifest_gate = hc.HarnessConfig.resolve(cwd=root, env=dict(env)).log_gate
        except cb.BundleError as e:       # never a skipped gate because the card bundle could not be taken
            return {"name": lg.NAME, "verdict": "error", "detail": str(e), "place": place}
        except hc.HarnessError:
            manifest_gate = None
        gate = lg.for_run(manifest_gate, spec, root)
    except lg.LogGateError as e:
        return {"name": lg.NAME, "verdict": "error", "detail": f"the log gate cannot be read: {e}", "place": place}
    return lg.scan(gate, place, values, secrets=secrets)


def _gate_into(out: dict, row: Optional[dict]) -> None:
    """A roll's or a case's record fields with the gate's row joined: its member, its verdict, its reason."""
    if row is None:
        return
    out["log_gate"] = row
    v = su.worst([out.get("verdict") or "error", row["verdict"]])
    if row["verdict"] != "pass":
        out["failure"] = "; ".join(x for x in (out.get("failure"), f"log gate: {row['detail']}") if x)
    out["verdict"] = v


def _fixture_into(out: dict, spec: dict, work: Path, env: dict) -> None:
    """The spec's `fixture_out` (fixture.py): the named home packed when the job so far is a pass; a home the run
    did not create, or one that cannot be packed, is an `error` by name."""
    want = spec.get("fixture_out")
    if not want:
        return
    if out.get("verdict") != "pass":
        out["fixture_out"] = {"status": "not packed", "why": f"the run is {out.get('verdict')}; a fixture is made "
                                                            "only from a run that passed"}
        return
    meta = {"home": want["home"], "components": comp.from_env(env), "commit": env.get("GITHUB_SHA") or None,
            "repository": env.get("GITHUB_REPOSITORY") or None, "run": env.get("GITHUB_RUN_ID") or None}
    try:
        named = {n: p for r in out.get("suites") or [] for n, p in (r.get("homes") or {}).items()}
        doc = fxm.pack(fxm.home_of(work, want["home"], named), work / "fixture", want["name"],
                       created=td.registered_homes(work), work=work,
                       exclude=want.get("exclude", list(fxm.DEFAULT_EXCLUDE)), meta=meta)
        out["fixture_out"] = {"status": "packed", **doc}
    except (fxm.FixtureError, OSError) as e:
        out["fixture_out"] = {"status": "error", "why": str(e)}
        out["verdict"] = "error"
        out["failure"] = "; ".join(x for x in (out.get("failure"), f"fixture_out: {e}") if x)


def run_case(case: dict, spec: dict, chunk: dict, clock: capped.MeshClock, work: Path, root: Path, env: dict,
             installed: dict, arm: Callable[[], None]) -> dict:
    """The native provider's built-in case (peer_churn.py): its own seat on loopback, its throwaway peers, its
    readings, with the consumer's known-red marks (the spec's `known_red:` and the manifest's file). Under
    `reach: canonical` no seat is booted and none is read: the peers dial the production canonical and the seat's
    readings are attached to the record afterwards (`ciris-harness churn attach`)."""
    out: dict = {"installed": {k: v.as_dict() for k, v in installed.items()}}
    server = installed.get("server")
    if server is None or not server.usable:
        status = server.status if server else "missing"
        return {**out, "verdict": "error" if status == inst.FAILED else "unimplemented",
                "failure": f"{pc.NAME}: the server to boot is {status}" + (f": {server.note}" if server else "")}
    try:
        cfg = hc.HarnessConfig.resolve(cwd=root, env=dict(env))
        manifest_red = cfg.known_red
    except cb.BundleError as e:           # never a run without its known-red marks because the bundle failed
        return {**out, "verdict": "error", "failure": f"BundleError: {e}"}
    except hc.HarnessError:
        manifest_red = None
    try:
        marks = pc.known_red_entries(spec, manifest_red, root)
    except pc.ChurnError as e:
        return {**out, "verdict": "error", "failure": f"ChurnError: {e}"}
    version = server.version or inst.version_of(server.bin)
    mesh = native.NativeMesh(server.bin, work, clock, native.PortPlan(), state=work, env=env, on_first_start=arm)
    secrets: list = []
    try:
        rec = pc.run(case, mesh, version=version, known_red=marks,
                     include_known_red=bool(chunk.get("include_known_red")),
                     strictness=chunk.get("strictness", "strict"))
        out.update(scenario=rec, verdict=rec["verdict"], failure=rec["why"] or None)
    except (native.NativeError, native.TopologyError, OSError) as e:
        out.update(verdict="error", failure=f"{pc.NAME}: {type(e).__name__}: {e}")
    finally:
        secrets = [n.token for n in mesh.nodes.values() if n.token]
        out["nodes"] = mesh.state_doc()
        mesh.stop_all()
        _evidence(work, [work / "nodes", work / "churn"], secrets)
    return rr.scrub(out, secrets)


def _evidence(work: Path, dirs: list, secrets) -> None:
    """Every .log under `dirs`, redacted (the node tokens by value, any bearer by pattern), into <work>/evidence. A
    suite's own `{work}/evidence/` (suites/<name>/evidence) is not: it is the lane's evidence artifact, never a log
    copied beside the record."""
    ev = work / EVIDENCE
    for d in dirs:
        for p in sorted(Path(d).rglob("*.log")) if Path(d).is_dir() else []:
            parts = p.relative_to(work).parts
            if len(parts) > 3 and parts[0] == "suites" and parts[2] == ln.EVIDENCE_DIR:
                continue
            rel = p.relative_to(work).as_posix().replace("/", "__")
            ev.mkdir(parents=True, exist_ok=True)
            text = p.read_text(encoding="utf-8", errors="replace")
            (ev / rel).write_text(rr.scrub_text(text, secrets), encoding="utf-8")


#: The providers this engine has of its own; a registered one (PROVIDERS) takes precedence.
BUILTIN: dict[str, Callable] = {"mesh": native_provider, "suite": native_provider}


def hold(kind: str, chunk: dict, clock: capped.MeshClock, work: Path) -> dict:
    """One mesh-holding job. A provider does the work; with none, `unimplemented` by name."""
    fn = PROVIDERS.get(kind) or BUILTIN.get(kind)
    if kind == "suite" and (chunk.get("mode") != "suite" or not chunk.get("no_node") or not chunk.get("lane")):
        clock.end("not a lane")
        return _record(kind, "error", "a `suite` job runs one lane of a suite run that starts no node (resolve's "
                                      "`lanes` output: mode suite, no_node, lane); this chunk is not one",
                       {"chunk": chunk, "mesh": clock.as_record()})
    if fn is None:
        clock.end("no provider")
        return _record(kind, "unimplemented", UNIMPLEMENTED.get(kind, f"no provider is registered for a {kind} job"),
                       {"chunk": chunk, "mesh": clock.as_record()})
    try:
        fields = fn(chunk, clock, work) or {}
        verdict = fields.pop("verdict", None)
        why = fields.pop("failure", None)
        if verdict is None:          # four verdicts and no default: saying nothing is not passing
            verdict, why = "error", f"the {kind} provider returned no verdict" + (f" ({why})" if why else "")
    except (run_spec.SpecError, su.SuiteError, rl.RollError, hc.HarnessError, comp.ResolveError) as e:
        verdict, why, fields = "error", f"{type(e).__name__}: {e}", {}
    except Exception as e:  # noqa: BLE001 — the record says what broke, then the job is red
        verdict, why, fields = "error", f"{type(e).__name__}: {e}", {}
    clock.end("done")
    return _record(kind, verdict, why, {"chunk": chunk, "mesh": clock.as_record(), **fields})


def _say(text: str, out: Callable = print) -> None:
    """Print a line that holds a report's own words (what a step means, what a node said), which may be more than
    this console can encode (a Windows runner's redirected output is not UTF-8): as it is, else with what cannot be
    encoded replaced. The job's line is never lost to a character."""
    try:
        out(text)
    except UnicodeEncodeError:
        out(text.encode("ascii", "replace").decode("ascii"))


def main(argv: Optional[list] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--kind", choices=("gate", "mesh", "suite"), required=True)
    ap.add_argument("--chunk", default="{}")
    ap.add_argument("--target", default="")
    ap.add_argument("--model", default=os.environ.get("HARNESS_MODEL", "mock"),
                    help="gate: the run's model input, so the target is planned with the texts the legs type")
    ap.add_argument("--records", default="records")
    ap.add_argument("--work", default=os.environ.get("RUNNER_TEMP", ".") + "/harness")
    ap.add_argument("--summary", type=Path, default=os.environ.get("GITHUB_STEP_SUMMARY") or None)
    args = ap.parse_args(argv)
    out = Path(args.records)
    out.mkdir(parents=True, exist_ok=True)
    if args.kind == "gate":
        try:
            doc = gate(args.target, model=args.model)
        except hc.HarnessError as e:
            doc = _record("gate", "error", f"HarnessError: {e}", {})
        if doc is None:
            print("gate: the manifest names no cards; nothing to gate")
            return 0
        # The gate job has the caller's token in its environment, and a consumer's own gate command may echo it.
        doc = rr.scrub(doc, rr.env_secrets(os.environ))
        name, line = "gate.json", f"gate: {doc['verdict']}" + (f" ({doc['failure']})" if doc["failure"] else "")
    else:
        chunk = json.loads(args.chunk or "{}")
        clock = capped.MeshClock.from_env(no_node=args.kind == "suite")
        doc = hold(args.kind, chunk, clock, Path(args.work))
        tag = ("roll" if chunk.get("mode") == "roll" else chunk.get("chunk")) or "all"
        tag = re.sub(r"[^A-Za-z0-9._-]+", "_", str(tag))[:60]      # an artifact path takes no `:` or `/`
        name = f"{args.kind}-{tag}.json"
        line = f"{args.kind} {tag}: {doc['verdict']}" + (f" ({doc['failure']})" if doc["failure"] else "") \
            + f"; {clock.summary()}"
        ev = Path(args.work) / EVIDENCE
        if ev.is_dir() and args.kind != "suite":      # a lane's logs go in its evidence artifact, not its records
            shutil.copytree(ev, out / f"{args.kind}-{tag}-logs", dirs_exist_ok=True)
    (out / name).write_text(json.dumps(doc, indent=1, sort_keys=True, default=str) + "\n", encoding="utf-8")
    # EVERY SCENARIO THAT IS NOT A PASS, with its first failing step, above the line the job ends with and under it
    # in the summary (suite.not_passing_lines, from the reports the record holds): the line names what broke and
    # what failed, and this says which scenario each belongs to.
    scenarios = su.not_passing_lines(doc.get("suites") or [])
    for head, rows in scenarios:
        _say(head)
        for row in rows:
            _say(f"  {row}")
    _say(line)
    if args.summary:
        with Path(args.summary).open("a", encoding="utf-8") as fh:
            fh.write(f"- {line}\n" + "".join(f"  - {head}\n" + "".join(f"    - {row}\n" for row in rows)
                                             for head, rows in scenarios))
    return 0 if doc["verdict"] in ("pass", "unimplemented") else 1


if __name__ == "__main__":
    raise SystemExit(main())
