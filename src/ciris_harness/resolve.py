"""The reusable workflow's `resolve` job: inputs, manifest and spec checked; components resolved; the cap clamped;
the matrices emitted. Everything later jobs need comes out of here, once.

    ciris-harness resolve consumer --inputs "$INPUTS" --github-output "$GITHUB_OUTPUT"   # repo and ref to check out
    ciris-harness resolve --inputs "$INPUTS" --records records --github-output "$GITHUB_OUTPUT" \
        --summary "$GITHUB_STEP_SUMMARY"

`--inputs` (or `$INPUTS`) is the workflow's `toJSON(inputs)`. Workflow-call inputs have no `choice` type, so every
choice is checked here, naming the input. A refusal writes a record with the verdict `error` and exits 1; nothing
later runs on a run that could not be resolved.

PRECEDENCE. An input beats the run spec, except an input left at its default, which the spec may set (a caller
that never passes `duration_minutes` gets the spec's, not 20). The cap (capped.py) is applied after.

BUILDS. A component given as `build` or `build:<ref>` is the consumer's own build (its manifest member `build`):
the output `build` lists one entry per such component (component, ref, cmd, output, runs_on, setup_action,
timeout_minutes), the workflow's `build` job runs each, and the mesh and platform jobs install what it uploaded. A
build per platform (`runs_on` a map of runner OS to label) is one entry per OS the run's jobs need and the map names
(`platform`, `name` `<component>-<os>`), and only those; an OS a leg needs and the map lacks is said by name.

PINS. A component's `pin` is the consumer's. The manifest member `pins` says it as data, `{component:
"<path>:<regex>"}`: the X.Y.Z read from that file is the release tag vX.Y.Z, looked up to its commit. Without it,
the adapters module (the manifest's `adapters`) may define `pins()` returning {component: (label, commit)};
CIRISClient's returns its VENDORING.md §1 server pin and its own commit.

NO-NODE SUITE RUNS AND LANES (lanes.py, H13). As workflow INPUTS, mode `suite`, `server: none` and an empty
`topology` make a suite run that starts no node of its own (no_node_inputs); one whose plan would start a node anyway
(a `server` or `topology` in the spec, a `schedule`, `faults`, a `scenario`, platform legs) is refused by name. Two
cases, told apart by the input `reach` (the workflow's expression reads inputs only; own_group_inputs is the same
condition here, and a mismatch either way is refused):
  (a) PRIVATE, `reach` not `canonical`: a concurrency group of the run's own. A no-node suite's nodes must stay
      private (no network reach): a resolved reach other than `local` is refused.
  (c) NETWORK, input `reach: canonical`: the episodes' agents are nodes that dial the canonical. It takes the
      repository's mesh group (one at a time), must declare `nodes_at_once` (the peak number of network nodes it puts
      up; the summary says it first), and a spec `reach` other than `canonical` is refused.
Both hold no mesh: its cap is capped.SUITE_CAP_MINUTES, the output `lanes` is the `suite` job's matrix (one entry per
lane, `lanes: <n>`, 1..32), and `mesh` is empty. A spec that says `server: none` while the input is left at `pin`
keeps the repository's mesh group: it runs as a mesh run (one runner, the mesh cap, `lanes` 1). In mode `suite` a
`server: none` (input or spec) is not used, and neither is `edge`, which is the server's own pin; with platform legs
it is refused by name (a leg brings its app up against the run's server).

THE ADAPTERS MODULE IS IMPORTED HERE FOR ONE THING ONLY: `pins()`, and only when the run needs a pin (a used `server`
or `client` given as `pin`) that the manifest's `pins` does not give. This job has only the harness and PyYAML
installed, so a consumer whose adapters import its own dependencies declares `pins` and resolve never imports it.
The platform list is the `platforms` input; nothing else here reads the adapters (the jobs that drive do).

REACH. The record's `reach` is the reach something reads. A run with no platform legs starts its nodes itself, so
it is the input's, else the spec's, else `local`. A platform leg's node is started by the host's bring-up, which
the engine hands no reach: with legs, `reach` is what was asked (or empty), and `reach_why` says no leg reads it.

A PACED RUN (mode `run`, capture `clips`, `pace: {step_s}` in the spec) is planned here from the cards, to count
its holds. A hold follows a step the person takes, never the app's own or the node's, and only those are counted.
One whose holds alone reach the mesh's minutes, or the first run's own limit on a leg, is refused by name.

FACTS (facts.py). Resolve plans before any app exists, so it plans with the spec's answers and the cards' defaults.
A host's `facts` part can change the plan on a leg. Resolve does not import the adapters, so it cannot tell whether
the host registers one: when the manifest names an adapters module and the run plans on legs, the summary says the
plan on a leg may differ by the device's facts. A paced run's holds are counted for the plan made here, with the
answers the spec gives each leg's device.

CYCLES (cycles.py). A run spec's `cycles` run inside a leg's first run, in mode `run`. Refused here, by name: a mode
that holds a mesh and is not `run`; a cycle on a device no leg of this run drives; and a leg whose cycles' `hold_s`
plus `resume_within_s`, with any pace holds, alone reach the mesh's minutes or the first run's own limit on a leg.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import sys
import time
from pathlib import Path
from typing import Callable, Optional

from ciris_harness import ab
from ciris_harness import capped
from ciris_harness import capture as cap
from ciris_harness import components as comp
from ciris_harness import crossdial as xd
from ciris_harness import crossrun as xr
from ciris_harness import cycles as cy
from ciris_harness import harness_config as hc
from ciris_harness import joint as jt
from ciris_harness import lanes as ln
from ciris_harness import fixture as fxm
from ciris_harness import native
from ciris_harness import peer_churn as pc
from ciris_harness import roll as rl
from ciris_harness import log_gate as lg
from ciris_harness import run_spec
from ciris_harness import scene as sc
from ciris_harness import suite as su

#: The inputs of the reusable workflow and their defaults (requirements §2.2); `consumer` is dispatch-only.
DEFAULTS = {
    "consumer": "", "spec": "", "mode": "run", "target": "", "topology": "", "platforms": "none", "reach": "",
    "client": "pin", "server": "pin", "agent": "none", "edge": "pin", "model": "mock", "faults": "", "seed": "",
    "duration_minutes": capped.DEFAULT_MINUTES, "lanes": "1", "record": "", "strictness": "strict",
    "include_known_red": False, "attest": False, "evidence": "logs", "capture": "none", "ab": "", "ab_variant": "",
}
#: GitHub's hard limit on workflow_dispatch inputs.
MAX_INPUTS = 25
MODES = ("gate", "plan", "run", "cover", "chaos", "dial", "scene", "suite", "roll", "replay")
PLATFORMS = ("linux", "windows", "macos", "android", "ios")
STRICTNESS = ("strict", "lenient", "report")
EVIDENCE = ("minimal", "logs", "full")
CAPTURE = cap.VALUES
#: The runner each platform leg takes.
RUNS_ON = {"linux": "ubuntu-latest", "android": "ubuntu-latest", "windows": "windows-latest",
           "macos": "macos-15", "ios": "macos-15"}
#: Modes that hold a mesh (start nodes); the others plan or gate only.
MESH_MODES = ("run", "cover", "chaos", "dial", "scene", "suite", "roll", "replay")
LANES_RE = re.compile(r"^(?:pool:)?[1-9][0-9]*$")
MODEL_RE = re.compile(r"^(?:mock|[a-z0-9_-]+:\S+)$")
REACH_RE = re.compile(r"^[a-z][a-z0-9_-]*$")
CONSUMER_RE = re.compile(r"^(?P<repo>[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)(?:@(?P<ref>[A-Za-z0-9._/-]+))?$")
#: A hand dispatch runs the named repository's code with this repository's token and secrets, so it may name only a
#: repository of this organisation. (A caller is not limited: it runs in its own repository with its own secrets.)
DISPATCH_OWNER = "CIRISAI"


class ResolveFailure(ValueError):
    """The run cannot be resolved; the message names the input, the spec key or the component."""


def inputs_from(raw: str, caller_inputs: str = "") -> dict:
    """The harness's inputs from `toJSON(inputs)`. Inside a reusable workflow whose CALLER was dispatched by hand,
    GitHub's `inputs` also carries the caller's own dispatch inputs (CIRISClient's first real call, run 48819072857:
    `first_run`). Those are named by `caller_inputs` (`toJSON(github.event.inputs)`) and dropped; any other unknown
    key is still refused, so a misspelt harness input cannot pass silently."""
    try:
        doc = json.loads(raw or "{}")
    except ValueError as e:
        raise ResolveFailure(f"the inputs are not JSON ({e})") from None
    if not isinstance(doc, dict):
        raise ResolveFailure("the inputs are a JSON object (toJSON(inputs))")
    if len(doc) > MAX_INPUTS:
        raise ResolveFailure(f"{len(doc)} inputs; workflow_dispatch takes at most {MAX_INPUTS}")
    try:
        caller = json.loads(caller_inputs or "{}") or {}
    except ValueError:
        caller = {}
    doc = {k: v for k, v in doc.items() if k in DEFAULTS or k not in caller}
    unknown = sorted(set(doc) - set(DEFAULTS))
    if unknown:
        raise ResolveFailure(f"unknown input(s) {unknown}; the harness takes {sorted(DEFAULTS)}")
    return {**DEFAULTS, **{k: v for k, v in doc.items() if v is not None}}


def consumer(inputs: dict, env: Optional[dict] = None) -> tuple[str, str]:
    """(repo, ref) to check out: `consumer` on a hand dispatch, else the calling repository at its commit."""
    env = os.environ if env is None else env
    c = str(inputs.get("consumer") or "").strip()
    if not c:
        return env.get("GITHUB_REPOSITORY", ""), env.get("GITHUB_SHA", "")
    m = CONSUMER_RE.match(c)
    if not m:
        raise ResolveFailure(f"consumer {c!r} is <owner>/<repo>[@<ref>]")
    owner = m.group("repo").split("/", 1)[0]
    if owner.lower() != DISPATCH_OWNER.lower():
        raise ResolveFailure(f"consumer {c!r}: a hand dispatch runs only a {DISPATCH_OWNER} repository "
                             f"({DISPATCH_OWNER}/<repo>[@<ref>]), not one of {owner!r}")
    return m.group("repo"), m.group("ref") or ""


def check_choices(i: dict) -> None:
    def one(name, allowed):
        if i[name] not in allowed:
            raise ResolveFailure(f"input `{name}` is one of {list(allowed)}, not {i[name]!r}")
    one("mode", MODES)
    one("strictness", STRICTNESS)
    one("evidence", EVIDENCE)
    one("capture", CAPTURE)
    p = str(i["platforms"]).split()
    if p not in (["none"], ["all"]) and (not p or set(p) - set(PLATFORMS)):
        raise ResolveFailure(f"input `platforms` is none, all, or a space-separated subset of {list(PLATFORMS)}, "
                             f"not {i['platforms']!r}")
    if not LANES_RE.match(str(i["lanes"])):
        raise ResolveFailure(f"input `lanes` is <n> or pool:<n>, not {i['lanes']!r}")
    if not MODEL_RE.match(str(i["model"])):
        raise ResolveFailure(f"input `model` is mock, mock:<name> or <provider>:<model id>, not {i['model']!r}")
    if i["reach"] and not REACH_RE.match(str(i["reach"])):
        raise ResolveFailure(f"input `reach` is canonical, local or a registered provider's name, not {i['reach']!r}")
    for b in ("include_known_red", "attest"):
        if not isinstance(i[b], bool):
            raise ResolveFailure(f"input `{b}` is a boolean, not {i[b]!r}")
    if i["mode"] in ("dial", "scene", "suite", "roll") and not i["spec"]:
        raise ResolveFailure(f"mode {i['mode']} needs a run spec (input `spec`)")


def platforms_of(value: str) -> list[str]:
    p = str(value).split()
    return [] if p == ["none"] else list(PLATFORMS) if p == ["all"] else [x for x in PLATFORMS if x in p]


def pick(i: dict, spec: dict, name: str, spec_value):
    """The input, unless it is at its default and the spec sets the value."""
    if spec_value is not None and i.get(name) == DEFAULTS[name]:
        return spec_value
    return i.get(name)


#: The components whose `pin` the consumer says (the manifest's `pins`, else the adapters' `pins()`).
PINNED_BY_HOST = hc.PINNABLE


#: Inputs this engine accepts and validates but cannot act on yet: input -> (is it asked for, why not).
NOT_YET = {
    "attest": (lambda v: v is True, "Sigstore provenance over the record is H12"),
    "faults": (lambda v: bool(v), "fault schedules are H8"),
    "lanes": (lambda v: str(v).startswith("pool:"), "H13b (claim pool; needs a write token)"),
    "record": (lambda v: bool(v), "replay of a record by the workflow is not wired yet (first_run replay is)"),
}


LANES_ON_A_MESH = ("lanes run in parallel only for a suite run that starts no node: pass `mode: suite`, "
                   "`server: none` and no `topology` as workflow inputs; a mesh over lanes is not built")


def not_yet(inputs: dict, no_node: bool = False) -> list[str]:
    """Each input that asks for what this engine cannot do yet, by name: the run's verdict is then at best
    `unimplemented`, never a pass that did not do what was asked. `lanes: <n>` other than 1 is built for a no-node
    suite run only (`no_node`)."""
    out = [f"{k}={inputs[k]!r}: unimplemented ({why})" for k, (asked, why) in NOT_YET.items() if asked(inputs[k])]
    n = ln.lane_count(inputs["lanes"])
    if n is not None and n != 1 and not no_node:
        out.append(f"lanes={inputs['lanes']!r}: unimplemented ({LANES_ON_A_MESH})")
    return out


def no_node_inputs(inputs: dict) -> bool:
    """A suite run that starts no node of its own, from the inputs alone, as GitHub compares (ignoring case):
    `inputs.mode == 'suite' && inputs.server == 'none' && inputs.topology == ''`. Cases (a) and (c) both."""
    return (str(inputs.get("mode") or "").lower() == "suite" and str(inputs.get("server") or "").lower() == "none"
            and str(inputs.get("topology") or "") == "")


def own_group_inputs(inputs: dict) -> bool:
    """The workflow's condition for a no-node suite's group of its own (case a): no_node_inputs and
    `inputs.reach != 'canonical'`. A network no-node suite (case c) takes the repository's mesh group."""
    return no_node_inputs(inputs) and str(inputs.get("reach") or "").lower() != "canonical"


def node_starters(inputs: dict, spec: dict) -> list[str]:
    """What in a run's plan would start a node, by name: a run that took the no-node group must have none."""
    out = []
    server = (spec.get("components") or {}).get("server")
    if server is not None and str(server) != "none":
        out.append(f"the spec's components.server is {server!r}")
    if spec.get("topology"):
        out.append("the spec names a topology")
    if spec.get("schedule"):
        out.append("the spec has a schedule")
    if spec.get("scenario"):
        out.append("the spec names a scenario (the native provider's built-in case)")
    if inputs.get("faults") or spec.get("faults"):
        out.append("faults are asked for")
    if platforms_of(inputs["platforms"]):
        out.append(f"platforms {inputs['platforms']!r} (platform legs start an app and a node)")
    return out


def no_node_reach(inputs: dict, spec: dict, network: bool) -> None:
    """The group a no-node suite took, from its inputs, against the reach its plan has: refused when they differ."""
    if network:
        if spec.get("reach") not in (None, "canonical"):
            raise ResolveFailure(f"the spec's reach {spec['reach']!r} is not the input's 'canonical': this run took "
                                 "the repository's mesh group as a network suite; say one reach")
        if spec.get("nodes_at_once") is None:
            raise ResolveFailure("a network suite (reach canonical, server none) declares `nodes_at_once` in its "
                                 "spec: the peak number of network nodes it puts up on the canonical")
        return
    reach = inputs["reach"] or spec.get("reach") or "local"
    if reach != "local":
        raise ResolveFailure(f"a no-node suite's nodes must stay private (no network reach): this run took a "
                             f"concurrency group of its own, and its reach is {reach!r}. To put its nodes on the "
                             "canonical, pass `reach: canonical` as a workflow INPUT (it then takes the "
                             "repository's mesh group) and declare `nodes_at_once`")


def lanes_asked(inputs: dict, no_node: bool) -> int:
    """How many lanes this run deals over: `lanes: <n>` for a no-node suite run (1..MAX_LANES, more refused by
    name), else 1 (other values are `unimplemented`, by not_yet)."""
    n = ln.lane_count(inputs["lanes"])
    if n is None or not no_node:
        return 1
    if n > ln.MAX_LANES:
        raise ResolveFailure(f"input `lanes` is at most {ln.MAX_LANES}, not {n}")
    return n


def host_pins(cfg: hc.HarnessConfig, need=PINNED_BY_HOST, reads: Optional[comp.Reads] = None) -> dict:
    """{component: (label, commit)} for the components in `need` whose `pin` the run uses. The manifest's `pins`
    (data, read from a file) first; the adapters module's `pins()` only for a component still missing, and not
    imported at all when nothing is (module docstring: this job has the harness and PyYAML, nothing else)."""
    need = [n for n in need if n in PINNED_BY_HOST]
    out: dict = {}
    for name in need:
        pin = (cfg.pins or {}).get(name)
        if pin is None:
            continue
        version = hc.pinned_version(name, pin)
        tag = f"v{version}"
        try:
            sha = (reads or comp.Reads()).commit(comp.REPOS[name], tag)
        except Exception as e:  # noqa: BLE001 — the lookup's own failure, named
            raise ResolveFailure(f"pins.{name}: {pin['from']!r} names {version}, and the tag {tag} of "
                                 f"{comp.REPOS[name]} could not be looked up ({type(e).__name__}: {e})") from None
        if not sha:
            raise ResolveFailure(f"pins.{name}: {pin['from']!r} names {version}, and {comp.REPOS[name]} has no tag "
                                 f"{tag}")
        out[name] = (tag, sha)
    if not cfg.adapters or all(n in out for n in need):
        return out
    mod = hc.import_adapters(cfg)
    fn = getattr(mod, "pins", None)
    return {**(dict(fn()) if fn is not None else {}), **out}


def pins_needed(specs: dict, used: list) -> list:
    """The components whose `pin` this run resolves and the consumer says (server, client): given as `pin` and
    used (resolve_all records an unused one without resolving it)."""
    return [n for n in PINNED_BY_HOST if n in used and comp.form_of(n, str(specs.get(n) or ""))[0] == "pin"]


def resolve(inputs: dict, root: Path, env: Optional[dict] = None, reads: Optional[comp.Reads] = None,
            pins: Optional[dict] = None, scene_planner=None, dial_planner=None, run_steps=None) -> dict:
    """Everything the later jobs read. Raises ResolveFailure (or a HarnessError / SpecError / CapError /
    ResolveError, each naming what it refuses)."""
    env = os.environ if env is None else env
    check_choices(inputs)
    spec: dict = {}
    spec_path = None
    if inputs["spec"]:          # `runs` is read before the card bundle is taken: the spec may name the client
        spec_path = run_spec.find(inputs["spec"], hc.HarnessConfig.resolve(cwd=root, env=dict(env),
                                                                            bundle=False).runs, root)
        spec = run_spec.load(spec_path)
    # The card bundle is the run's client's: a `preview-<tag>` client, from the input or the spec, takes that
    # release's own bundle (cards_bundle.py, "A PREVIEW CLIENT").
    client = str(pick(inputs, spec, "client", (spec.get("components") or {}).get("client")) or "")
    cfg = hc.HarnessConfig.resolve(cwd=root, env=dict(env), client=client)
    no_node = no_node_inputs(inputs)
    network = no_node and not own_group_inputs(inputs)
    if no_node:
        starts = node_starters(inputs, spec)
        if starts:
            raise ResolveFailure(("this run took the repository's mesh group as a network suite that starts no node "
                                  if network else "this run took a concurrency group of its own ")
                                 + "(mode suite, server none and no topology as workflow inputs: a run that starts "
                                   "no node), and its plan would start one: " + "; ".join(starts))
        no_node_reach(inputs, spec, network)
    n_lanes = lanes_asked(inputs, no_node)
    cap = capped.clamp(pick(inputs, spec, "duration_minutes", spec.get("duration_minutes")), no_node=no_node)
    late = capped.schedule_after_deadline(spec.get("schedule"), cap.minutes)
    if late:
        raise ResolveFailure("; ".join(late))
    mode = inputs["mode"]
    try:                                          # the log gate is refused here, by name, not at the run's end
        gate = lg.for_run(cfg.log_gate, spec, root)
    except lg.LogGateError as e:
        raise ResolveFailure(f"log gate: {e}") from None
    engine = mesh_checks(inputs, spec, root)
    case = case_checks(inputs, spec, cap.minutes)
    legs = platforms_of(inputs["platforms"])
    inputs = {**inputs, "capture": pick(inputs, spec, "capture", spec.get("capture"))}
    shots = capture_checks(inputs, spec, legs)
    chosen: dict = {}

    def mailbox() -> tuple:
        """The run's mailbox, chosen once and only when the run goes across runners (crossrun.choose)."""
        if not chosen:
            kind, why = xr.choose(dict(env))
            chosen.update(kind=kind, why=why)
        return chosen["kind"], chosen["why"]
    pace = pace_checks(inputs, spec, legs, cap.minutes, run_steps or card_run_steps(cfg, inputs["model"]))
    facts_note = FACTS_NOTE if (legs and cfg.adapters and mode in ("run", "scene", "dial")) else ""
    cycles = cycle_checks(inputs, spec, legs, cap.minutes, pace)
    scene_out, scene_later = scene_checks(inputs, spec, legs, cap.minutes, scene_planner or sc.card_planner(cfg),
                                          env, mailbox)
    dial_out, dial_later = dial_checks(inputs, spec, legs, dial_planner or xd.card_planner(cfg), env, mailbox)
    spec_comps = spec.get("components") or {}
    specs = {n: pick(inputs, spec, n, spec_comps.get(n)) for n in comp.COMPONENTS}
    used = [] if mode not in MESH_MODES else [n for n in comp.COMPONENTS if n != "client" or legs]
    if mode == "roll":                      # a long jump uses the component that rolls, and nothing else
        used = [engine["roll_component"]]
    if mode == "suite" and str(specs.get("server") or "") == "none":   # no server; edge is the server's own pin
        if legs:
            raise ResolveFailure(f"server none with platform legs ({' '.join(legs)}): a leg brings its app up against "
                                 "the run's server, so it needs one; give `server` a form, or drop `platforms`")
        used = [n for n in used if n not in ("server", "edge")]
    consumer_commit = "" if inputs.get("consumer") else env.get("GITHUB_SHA", "")
    consumer_repo, consumer_ref = consumer(inputs, env)
    # a hand dispatch without @ref checks out the default branch, which `HEAD` names
    consumer_ref = consumer_ref or ("HEAD" if inputs.get("consumer") else "")
    pins = host_pins(cfg, pins_needed(specs, used), reads) if pins is None else pins
    resolved = comp.resolve_all(specs, reads, pins,
                                # GITHUB_SHA is the consumer's only when it called; a hand dispatch names a ref
                                consumer_commit=consumer_commit, used=used, builds=cfg.build,
                                consumer_repo=consumer_repo, consumer_ref=consumer_ref)
    holds_mesh = mode in MESH_MODES
    roll_from = None
    if mode == "roll" and engine["roll_from"]:
        roll_from = comp.resolve_component(engine["roll_component"], engine["roll_from"], reads or comp.Reads(),
                                           pins, consumer_commit).as_dict()
    chunk = {"chunk": inputs["target"] or "all", "mode": mode,
             "spec": str(spec_path.relative_to(root)) if spec_path else "", "target": inputs["target"],
             "topology": inputs["topology"], "strictness": inputs["strictness"],
             "include_known_red": inputs["include_known_red"], "seed": inputs["seed"], "model": inputs["model"]}
    if roll_from:
        chunk["roll_from"] = roll_from
    deal = None
    if holds_mesh and mode != "roll":
        try:
            deal = ln.plan(root, su.from_spec(spec), n_lanes) or None
        except ln.LanesError as e:
            raise ResolveFailure(str(e)) from None
    if deal and not no_node:                # one chunk runs every case: the deal over one lane
        chunk["slices"] = ln.slices_for(deal, 1)
    # a roll the workflow cannot lay a home down for runs nothing: its `unimplemented` is the record's verdict
    mesh = [chunk] if holds_mesh and not legs and not engine["roll_blocked"] else []
    platform = [{"platform": p, "name": p, "runs_on": RUNS_ON[p], "mode": mode, "target": inputs["target"],
                 "capture": inputs["capture"], **({"roll_from": roll_from} if roll_from else {})}
                for p in legs] if holds_mesh else []
    cross = (scene_out or {}).get("cross") or (dial_out or {}).get("cross")
    if cross:
        platform = [{**e, "cross": xr.leg_cross(cross, e["platform"])} for e in platform]
    if (dial_out or {}).get("cross"):                  # each node device on a runner of its own
        mesh = xd.node_chunks(chunk, dial_out["cross"])
    ab_plan = None
    if ab.asked(inputs, spec):
        seed = str(inputs["seed"] or spec.get("seed") or secrets.randbelow(2 ** 31))
        chunk["seed"] = seed
        try:
            ab_plan = ab.arms(inputs, spec, legs, cap.minutes, resolved["client"].as_dict(),
                              lambda s: comp.resolve_component("client", s, reads or comp.Reads(), pins,
                                                               consumer_commit).as_dict(), seed)
        except ab.AbError as e:
            raise ResolveFailure(str(e)) from None
        platform = ab.leg_entries(platform, ab_plan)
    lanes_plan = []
    if no_node:                             # no mesh: the `suite` job runs one lane per runner
        lanes_plan, mesh = ln.entries(chunk, n_lanes, deal or {}), []
    if deal:
        big = ln.plan_too_big("lane", lanes_plan) if no_node else ln.plan_too_big("mesh", mesh)
        if big:
            raise ResolveFailure(big)
    oses = build_oses(platform, bool(mesh or lanes_plan))
    build = builds_of(resolved, oses) if holds_mesh and not engine["roll_blocked"] else []
    build_later = builds_missing(resolved, oses, platform) if holds_mesh and not engine["roll_blocked"] else []
    reach, reach_why = reach_of(inputs, spec, platform)
    return {
        "host": cfg.host, "manifest_version": cfg.version, "cards_bundle": hc.bundle_named(cfg), "mode": mode, "target": inputs["target"],
        "spec": str(spec_path.relative_to(root)) if spec_path else "", "reach": reach, "reach_why": reach_why,
        "pace": pace, "cycles": cycles, "facts_note": facts_note,
        "cap": cap.as_dict(), "minutes": cap.minutes, "ttl_s": cap.ttl_s,
        "components": comp.identities(resolved), "mesh": mesh, "platform": platform, "build": build,
        "no_node": no_node, "network": network, "nodes_at_once": spec.get("nodes_at_once"),
        "group": "own" if mode not in MESH_MODES or own_group_inputs(inputs) else "mesh",
        "lanes": lanes_plan, "deal": deal,
        "unused_spec_keys": run_spec.unused(spec), "display_names": run_spec.display_names(spec),
        "strictness": inputs["strictness"], "capture": inputs["capture"], "evidence": inputs["evidence"],
        "roll_from": roll_from, "case": case, "ab": ab_plan, "scene": scene_out, "dial": dial_out,
        # a run across runners: which mailbox it uses and why (crossrun.choose); None for every other run
        "mailbox": dict(chosen) or None,
        "joint": jt.names(spec) if holds_mesh else [],
        "log_gate": gate.as_dict() if gate else None,
        "unimplemented": not_yet(inputs, no_node) + shots + scene_later + dial_later
        + (engine["unimplemented"] if holds_mesh and not legs and not dial_out else [])
        + [f"component {c.name}: {c.note}" for c in resolved.values() if c.status == comp.UNIMPLEMENTED]
        + build_later,
    }


#: Why a run with platform legs has no reach of the plan's.
REACH_ON_LEGS = ("each platform leg's node is started by the host's bring-up (its `node` part), and the engine hands "
                 "it no reach")


def reach_of(inputs: dict, spec: dict, platform: list) -> tuple[str, str]:
    """(reach, why): the reach this run's plan has, and why when the plan decides none. With no platform legs the
    run's nodes are the engine's own (a mesh on one runner, a suite's): the input's, else the spec's, else `local`.
    With platform legs nothing reads a reach: what was asked is recorded as asked, an unasked one is empty, and the
    why says so either way. (It used to be `canonical` for two legs or more and `local` for one, a guess by leg
    count that no leg read; an A/B run on one platform, two legs, was told `local`.)"""
    asked = str(inputs["reach"] or spec.get("reach") or "")
    if not platform:
        return asked or "local", ""
    return asked, REACH_ON_LEGS + (f"; {asked!r} is recorded as asked, and no leg reads it" if asked else "")


#: What the summary says of a host's `facts` part, which resolve cannot see.
FACTS_NOTE = ("this plan is made with the spec's answers and the cards' defaults; the plan on a leg may differ by "
              "the device's facts, when the host registers `facts` (resolve does not import the adapters, so it "
              "cannot tell), and every estimate here is for the plan made here")


def card_run_steps(cfg, model: str = "mock") -> Callable:
    """The default count of a run's planned steps: the consumer's cards, through first_run.planned_steps, with the
    answers the spec gives a leg's device when it gives any, and on a with-AI run the texts its `model` types
    (with_ai.plan_texts: what the leg types, and the gate job plans with). Looked up only when a paced run asks."""
    def count(target: str, answers: Optional[dict] = None) -> tuple:
        from ciris_harness import first_run, with_ai  # noqa: PLC0415
        if model in ("", "mock"):
            return first_run.planned_counts(cfg, target, answers=answers)
        return first_run.planned_counts(cfg, target, answers=answers,
                                        texts=with_ai.plan_texts(model, first_run.DEFAULT_TEXTS))
    return count


def _counts(v) -> tuple:
    """(steps, held) from what a step counter answers: the pair, or one number from a counter that cannot tell
    which steps hold (every step is then counted as held, the longer estimate)."""
    if isinstance(v, (tuple, list)):
        return int(v[0]), int(v[1])
    return int(v), int(v)


def leg_answers(spec: dict, legs: list) -> dict:
    """leg -> the answers the run spec gives that leg's device (facts.spec_answers), for the legs it gives any. A
    word given a value it does not take is refused by name."""
    from ciris_harness import card_plan as cp  # noqa: PLC0415
    from ciris_harness import facts as fx  # noqa: PLC0415
    out = {}
    for p in legs:
        d = cap.leg_device(spec, p)[0]
        try:
            answers = fx.spec_answers(spec, d)[0] if d else {}
        except cp.PlanError as e:
            raise ResolveFailure(f"devices.{d}.answers: {e}") from None
        if answers:
            out[p] = answers
    return out


def _journey_of(spec: dict, legs: list) -> Optional[str]:
    """The journey a leg's device names as its destination (journey.py), or None: no such device, no overlay to
    read, or a destination of one card."""
    from ciris_harness import card_plan as cp  # noqa: PLC0415
    names = [((spec.get("devices") or {}).get(cap.leg_device(spec, p)[0]) or {}).get("destination") for p in legs]
    names = [n for n in names if n]
    if not names:
        return None
    try:
        ov = cp.load_overlay()
    except (cp.PlanError, hc.HarnessError):
        return None
    return next((n for n in names if getattr(ov.destinations.get(n), "journey", False)), None)


def pace_checks(inputs: dict, spec: dict, legs: list, minutes: int, run_steps) -> Optional[dict]:
    """A `run:` spec's `pace` in mode `run` (capture.run_pace): {step_s, held, why}, and when it is held (the run
    films, on platform legs) the planned `steps` and the `holds_s` they add up to. None with no pace. A paced run
    whose holds alone reach the mesh's minutes, or the first run's own limit on a leg, is refused by name, as a
    scene's are; so is one the cards cannot plan, because its holds cannot be counted."""
    if inputs["mode"] != "run" or spec.get("scene"):
        return None
    said = cap.run_pace(spec, inputs["capture"])
    if said is None:
        return None
    if said["held"] and not legs:
        said = {**said, "held": False, "end_s": 0.0,
                "why": "a run is filmed on platform legs, and this run has no `platforms`"}
    if not said["held"] or not inputs["target"]:      # a leg with no target says so itself (platform_leg)
        return said
    from ciris_harness import card_plan as cp  # noqa: PLC0415
    from ciris_harness import platform_leg as pl  # noqa: PLC0415
    target, step_s = inputs["target"], said["step_s"]
    # A leg whose device's destination is a journey films the journey, not the first run that makes the app owned
    # before it (platform_leg.run_journey): its holds are the journey's.
    target = _journey_of(spec, legs) or target
    try:
        # the longest plan over the legs: each leg's device may be given answers of its own, which change its plan
        by_leg = leg_answers(spec, legs)
        given = list({json.dumps(a, sort_keys=True, default=str): a for a in by_leg.values()}.values())
        plain = len(by_leg) < len(legs)                        # a leg with no answers of its own plans by default
        plans = ([_counts(run_steps(target))] if plain else []) + [_counts(run_steps(target, a)) for a in given]
        n, held = max(p[0] for p in plans), max(p[1] for p in plans)
    except cp.PlanError as e:
        raise ResolveFailure(f"pace: a paced run's holds are counted from its plan, and the cards cannot plan "
                             f"{target!r}: {e}") from None
    # a hold follows a step the person takes, never the app's own or the node's (capture.held_after)
    holds = round(held * step_s, 3)
    for limit, name in ((minutes * 60, f"the mesh's {minutes} min"),
                        (pl.FIRST_RUN_LIMIT_S, f"the first run's limit on a leg ({pl.FIRST_RUN_LIMIT_S // 60} min)")):
        if holds >= limit:
            raise ResolveFailure(f"pace: the run to {target} plans {n} steps, {held} of them the person's, and "
                                 f"{step_s:g} s held after each of those is {holds:.0f} s of holds alone, not less "
                                 f"than {name}")
    return {**said, "steps": n, "held_steps": held, "holds_s": holds}


def cycle_checks(inputs: dict, spec: dict, legs: list, minutes: int, pace: Optional[dict]) -> Optional[dict]:
    """A run spec's `cycles` (cycles.py), checked before anything starts: {cycles, legs}, each leg with its device
    and the seconds its cycles hold and wait. None with no cycles, or in a mode that holds no mesh (`gate`, `plan`:
    nothing runs). Refused by name: a mode other than `run`; two devices on one leg; a cycle on a device no leg
    drives; and a leg whose `hold_s` plus `resume_within_s` over its cycles, with the pace's holds, alone reach the
    mesh's minutes or the first run's own limit on a leg."""
    wanted = cy.from_spec(spec)
    if not wanted or inputs["mode"] not in MESH_MODES:
        return None
    if inputs["mode"] != "run":
        raise ResolveFailure(f"cycles: a cycle runs inside a platform leg's first run (mode run), and mode "
                             f"{inputs['mode']} has none; run the spec in mode run, or drop its `cycles`")
    from ciris_harness import platform_leg as pl  # noqa: PLC0415
    by_leg = {}
    for p in legs:
        d, why = cap.leg_device(spec, p)
        if d is None and why.startswith("devices "):
            raise ResolveFailure(f"cycles: leg {p}: {why}")
        by_leg[p] = d
    covered = {d for d in by_leg.values() if d}
    for i, c in enumerate(wanted):
        if c.device not in covered:
            plat = ((spec.get("devices") or {}).get(c.device) or {}).get("platform")
            raise ResolveFailure(f"cycles[{i}] ({c.name}) is on device {c.device}"
                                 + (f" (platform {plat}), and the run has no {plat} leg" if plat else
                                    ", which no leg of this run drives")
                                 + ("" if legs else " (this run has no `platforms`)"))
    paced = float((pace or {}).get("holds_s") or 0) if (pace or {}).get("held") else 0.0
    out = {}
    for p, d in by_leg.items():
        mine = [c for c in wanted if c.device == d]
        if not mine:
            continue
        waits = round(sum(c.waits_s for c in mine), 3)
        for limit, name in ((minutes * 60, f"the mesh's {minutes} min"),
                            (pl.FIRST_RUN_LIMIT_S, f"the first run's limit on a leg ({pl.FIRST_RUN_LIMIT_S // 60} "
                                                   "min)")):
            if waits + paced >= limit:
                raise ResolveFailure(
                    f"cycles: leg {p} (device {d}): {', '.join(c.name for c in mine)} hold and wait {waits:g} s "
                    "(hold_s plus resume_within_s of each)"
                    + (f", and the pace holds {paced:g} s more: {waits + paced:g} s" if paced else "")
                    + f" alone, not less than {name}; the first run itself comes before them")
        out[p] = {"device": d, "cycles": [c.name for c in mine], "waits_s": waits}
    return {"cycles": [{"name": c.name, "kind": c.kind, "device": c.device, "after": c.after, "hold_s": c.hold_s,
                        "resume_within_s": c.resume_within_s} for c in wanted], "legs": out}


def build_oses(platform: list, mesh: bool) -> list:
    """The runner OSes this run's jobs install a build on: each leg's (hc.PLATFORM_OS: an Android leg is on a Linux
    runner, an iOS leg on a macOS one), and Linux when a mesh or suite job runs. In BUILD_OSES order."""
    want = {hc.PLATFORM_OS[e["platform"]] for e in platform if e.get("platform") in hc.PLATFORM_OS}
    if mesh:
        want.add(hc.MESH_OS)
    return [o for o in hc.BUILD_OSES if o in want]


def _built(resolved: dict) -> list:
    return [c for c in resolved.values() if c.form == "build" and c.status == comp.RESOLVED]


def builds_of(resolved: dict, oses: Optional[list] = None) -> list:
    """The `build` job's matrix: one entry per component that resolved to the consumer's own build, and for a build
    per platform (`runs_on` a map) one per OS in `oses` that the map names, and only those: a macOS runner is built
    on only when a leg runs on one. A build per platform's entry has `platform` and `name` `<component>-<os>`, which
    its artifacts are called by; a one-label build's entry is as it always was (the workflow names its artifacts by
    `name || component`)."""
    out = []
    for c in _built(resolved):
        d = c.detail
        runs_on = d.get("runs_on") or hc.BUILD_RUNS_ON
        base = {"component": c.name, "ref": c.commit, "cmd": d["cmd"], "output": d["output"],
                "setup_action": d.get("setup_action") or "",
                "timeout_minutes": d.get("timeout_minutes") or hc.BUILD_DEFAULT_MINUTES,
                **({"kind": d["kind"]} if d.get("kind") else {})}
        if isinstance(runs_on, str):
            out.append({**base, "runs_on": runs_on})        # as before a build per platform: no name, no platform
            continue
        for o in oses if oses is not None else hc.BUILD_OSES:
            if o in runs_on:
                out.append({**base, "name": f"{c.name}-{o}", "platform": o, "runs_on": runs_on[o]})
    return out


def builds_missing(resolved: dict, oses: list, platform: list) -> list:
    """For a build per platform: each OS a job of this run needs and the map does not name, by name. The leg on that
    OS is `unimplemented` before bring-up (platform_leg.decide_builds); this is the resolve summary's line."""
    out = []
    for c in _built(resolved):
        runs_on = c.detail.get("runs_on")
        if not isinstance(runs_on, dict):
            continue
        for o in oses:
            if o in runs_on:
                continue
            who = [e.get("name") or e["platform"] for e in platform if hc.PLATFORM_OS.get(e.get("platform")) == o]
            out.append(f"build {c.name}: `build.{c.name}.runs_on` builds on {sorted(runs_on)}, not {o}, so "
                       + (f"the leg(s) {', '.join(who)} on a {o} runner" if who else f"the {o} mesh job")
                       + " have no build of it")
    return out


ROLL_ARTIFACT_WHY = (
    "roll.fixture: unimplemented in the reusable workflow ({what}). Laying that home down means downloading an "
    "artifact of another run, and the workflow's token is `contents: read`: GitHub refuses an artifact download "
    "without `actions: read`, and a called workflow that asks for `actions: read` fails to start for every caller "
    "that grants only `contents: read`. What would work: a released from-version (`from:`), a fixture by "
    "`{{url, sha256}}`, or a run outside the reusable workflow whose token has `actions: read` on the repository.")


def artifact_fixture(roll: dict, target: str) -> str:
    """Why a roll's fixture cannot be laid down by the reusable workflow, or "" when it can (`from:`, or a URL)."""
    fx = roll.get("fixture")
    if not isinstance(fx, dict) or fxm.url_target(target):        # a URL named by the input needs no artifact
        return ""
    if fx.get("artifact"):
        return ROLL_ARTIFACT_WHY.format(what=f"the `artifact` form names {fx['artifact']!r}")
    if fx.get("pick"):
        return ROLL_ARTIFACT_WHY.format(what="the `pick` form picks an artifact from the repository's listing")
    if target:
        return ROLL_ARTIFACT_WHY.format(what=f"the `target` input {target!r} names an artifact")
    return ""


def capture_checks(inputs: dict, spec: dict, legs: list) -> list[str]:
    """What `capture` asks, checked before anything starts (capture.py). Stills are taken on platform legs, after
    card steps: a run with no leg, or a mode with no card steps, is `unimplemented` by name; a still no leg can take
    (its device on a platform the run has no leg for, two devices on one leg, a spec with no stills) is refused."""
    value = inputs["capture"]
    if value == "none":
        return []
    if not legs:
        return [f"capture={value!r}: unimplemented (stills and clips are taken on platform legs, of an app's "
                "screen; this run has no `platforms`)"]
    if inputs["mode"] not in cap.CAPTURE_MODES:
        return [f"capture={value!r}: unimplemented (a leg captures around card steps, in modes "
                f"{list(cap.CAPTURE_MODES)}; mode {inputs['mode']} runs none)"]
    if value == "marketing" and inputs["mode"] != "scene":
        raise ResolveFailure(f"capture='marketing' is a scene's stills and clips together: mode scene, not "
                             f"{inputs['mode']} (take `stills` or `clips` in a run)")
    if "stills" not in cap.parts(value):
        return []
    bad = cap.stills_problems(spec, legs)
    if bad:
        raise ResolveFailure(f"capture={value!r}: " + "; ".join(bad))
    return []


def _mailbox_of(env: Optional[dict]):
    return lambda: xr.choose(dict(env or {}))


def scene_checks(inputs: dict, spec: dict, legs: list, minutes: int, planner,
                 env: Optional[dict] = None, mailbox=None) -> tuple[Optional[dict], list]:
    """Mode `scene` (scene.py): planned from the cards here, so a beat they cannot give is refused before any node
    starts; its holds checked against the cap; and where it can run said: a leg drives one app, so a scene whose
    beats drive more than one device is `unimplemented` on legs (lanes across runners), and a scene with no leg has
    no app to drive."""
    if inputs["mode"] != "scene":
        return None, []
    if not spec.get("scene"):
        raise ResolveFailure("mode scene needs a run spec named with `scene:` (scene.py)")
    try:
        sp = sc.plan(spec, planner)
    except sc.SceneError as e:
        raise ResolveFailure(str(e)) from None
    bad = sc.fit_problems(sp, minutes)
    if bad:
        raise ResolveFailure("; ".join(bad))
    later = []
    driven = sc.app_devices(spec)
    if not legs:
        later.append("mode scene: unimplemented here (a scene drives apps, on platform legs; locally, "
                     "`ciris-harness scene run --devices`)")
    elif len(driven) > 1:
        # across runners (crossrun.py): a coordinator leg and a worker leg per other device, through a mailbox
        kind, why = (mailbox or _mailbox_of(env))()
        if kind is None:
            later.append(f"mode scene across runners (its beats drive {driven}): unimplemented: {why}")
        else:
            try:
                cross = {**xr.plan(spec, legs, driven, xr.run_id(env or {})), "mailbox": kind}
            except xr.CrossError as e:
                raise ResolveFailure(f"mode scene across runners: {e}") from None
            return ({"scene": sp.scene, "steps": len(sp.steps), "holds_s": sp.holds_s(), "beats": sp.lines(),
                     "devices": driven, "cross": cross}, later)
    else:
        for p in legs:
            d, why = cap.leg_device(spec, p)
            if d is None or d not in driven:
                raise ResolveFailure(f"mode scene: leg {p}: " + (why or f"its device {d} is not the one the beats "
                                                                        f"drive ({driven})"))
    return {"scene": sp.scene, "steps": len(sp.steps), "holds_s": sp.holds_s(), "beats": sp.lines(),
            "devices": driven}, later


def dial_checks(inputs: dict, spec: dict, legs: list, planner, env: Optional[dict] = None, mailbox=None) -> tuple:
    """Mode `dial` with no `topology` is a dial across runners (crossdial.py): every device on a runner of its own,
    apps on their legs and `platform: api` nodes on mesh chunks of their own, through the mailbox. Planned from the
    cards here when its devices name destinations, so a dial the cards cannot give is refused before anything
    starts. A dial with a `topology` is the one-runner native mesh, as before."""
    if inputs["mode"] != "dial" or inputs["topology"] or spec.get("topology") or not spec.get("devices"):
        return None, []
    from ciris_harness import card_plan as cp  # noqa: PLC0415
    try:
        if xd.has_plan(spec):
            planner(xd.dial_doc(spec))
        places = xd.places(spec)
    except xd.DialAcross as e:
        raise ResolveFailure(f"mode dial across runners: {e}") from None
    except cp.PlanError as e:
        raise ResolveFailure(f"mode dial across runners: the cards cannot plan it: {e}") from None
    kind, why = (mailbox or _mailbox_of(env))()
    if kind is None:
        return None, [f"mode dial across runners (devices {places}): unimplemented: {why}"]
    try:
        cross = {**xd.plan(spec, legs, env or {}), "mailbox": kind}
    except xd.DialAcross as e:
        raise ResolveFailure(f"mode dial across runners: {e}") from None
    return {"cross": cross, "devices": places, "plan": cross["plan"]}, []


def mesh_checks(inputs: dict, spec: dict, root: Path) -> dict:
    """What the mesh job will be asked, checked here so a run that cannot work never starts: the topology loads,
    the schedule names its nodes (an op this engine cannot do yet is `unimplemented` by name), a roll is declared
    and its from-version is a form its component takes, and `include_known_red` has a suite to carry it."""
    mode, out = inputs["mode"], {"unimplemented": [], "roll_from": None, "roll_component": "server",
                                 "roll_blocked": False}
    suites = su.from_spec(spec)
    topo_src = inputs["topology"] or spec.get("topology")
    t = None
    if topo_src and mode != "suite":
        try:
            t = native.load_topology(topo_src, root)
        except native.TopologyError as e:
            raise ResolveFailure(f"topology: {e}") from None
        out["unimplemented"] += native.unimplemented(t)
    bad, later = native.check_schedule(spec.get("schedule"), t)
    if bad:
        raise ResolveFailure("; ".join(bad))
    out["unimplemented"] += later
    if mode == "roll":
        if not spec.get("roll"):
            raise ResolveFailure("mode roll needs `roll:` in the run spec (roll.py)")
        try:
            out["roll_from"] = rl.from_spec_value(spec["roll"], inputs["target"])
        except comp.ResolveError as e:
            raise ResolveFailure(f"roll: the `target` input in roll mode is the from-version: {e}") from None
        out["roll_component"] = spec["roll"].get("component", "server")
        why = artifact_fixture(spec["roll"], inputs["target"])
        if why:
            out["unimplemented"].append(why)
            out["roll_blocked"] = True
    if inputs["include_known_red"] and not any("{known_red_flag}" in s.cmd for s in suites):
        out["unimplemented"].append("include_known_red=True: unimplemented (no suite in the run spec takes "
                                    "{known_red_flag}; known-red steps are a suite's)")
    return out


def case_checks(inputs: dict, spec: dict, minutes: int) -> Optional[dict]:
    """The native provider's built-in case (peer_churn.py), when the spec's `scenario:` or the target asks for it:
    its settings checked, and refused here when it cannot fit the mesh's minutes (naming how many peers fit)."""
    if inputs["mode"] not in MESH_MODES or inputs["mode"] in ("suite", "roll"):
        return None
    try:
        s = pc.from_spec(spec, inputs["target"])
    except pc.ChurnError as e:
        raise ResolveFailure(str(e)) from None
    if s is None:
        return None
    if inputs["topology"] or spec.get("topology"):
        raise ResolveFailure(f"{pc.NAME} boots its own seat and peers; it takes no topology")
    bad = pc.fit_problems(s, minutes)
    if bad:
        raise ResolveFailure("; ".join(bad))
    return {"name": pc.NAME, "churn": s["churn"], "churn_wave": s["churn_wave"], "estimate_s": pc.estimate_s(s),
            "max_churn_in_cap": pc.max_churn(s, minutes), "reach": s["reach"]}


def write_outputs(path: Path, out: dict) -> None:
    with Path(path).open("a", encoding="utf-8") as fh:
        for k in ("minutes", "ttl_s", "mode", "reach", "host"):
            fh.write(f"{k}={out[k]}\n")
        for k in ("mesh", "platform", "components", "build", "lanes"):
            fh.write(f"{k}={json.dumps(out[k], separators=(',', ':'), sort_keys=True)}\n")
        # empty when the run is not an A/B run, so a job can test `!= ''`
        fh.write(f"ab={json.dumps(out['ab'], separators=(',', ':'), sort_keys=True) if out.get('ab') else ''}\n")
        fh.write(f"joint={json.dumps(out['joint'], separators=(',', ':')) if out.get('joint') else ''}\n")
        cross = (out.get("scene") or {}).get("cross") or (out.get("dial") or {}).get("cross")
        fh.write(f"cross={json.dumps(cross, separators=(',', ':'), sort_keys=True) if cross else ''}\n")
        # which mailbox a run across runners uses (`artifacts` or `issue`); empty for every other run
        fh.write(f"mailbox={(cross or {}).get('mailbox') or ''}\n")


def summary(out: dict) -> str:
    lines = ["## harness: resolve", ""]
    if out.get("network"):
        lines.append(f"- this run puts up to {out['nodes_at_once']} nodes on the canonical for up to {out['minutes']} "
                     f"minutes from {len(out['lanes'])} runners")
    if out.get("reach_why"):                  # platform legs: nothing reads a reach, so none is printed as a fact
        reach = (f"reach `{out['reach']}` as asked" if out["reach"] else "no reach set by the plan") + \
            f" ({out['reach_why']})"
    else:
        reach = f"reach `{out['reach']}`"
    lines += [f"- host `{out['host']}` (manifest {out['manifest_version']}), mode "
              f"`{out['mode']}`, {reach}", f"- cap: {out['cap']['note']}; identity TTL "
              f"{out['ttl_s']} s; "
             + ("a suite run that starts no node: no mesh, "
                + ("the repository's mesh group (its nodes reach the canonical)" if out.get("network")
                   else "a group of its own (its nodes stay private)")
                + f"; {len(out['lanes'])} lane(s), "
                f"each timing out at {capped.SUITE_JOB_TIMEOUT_MIN} min (bring-up, run, teardown)"
                if out.get("no_node") else
                f"mesh jobs time out at {capped.JOB_TIMEOUT_MIN} min (bring-up, mesh, teardown)")]
    b = out.get("cards_bundle")
    if b:
        lines.append(f"- cards: the bundle for client {b['version']} from {b['repo']} (release {b.get('tag')}, asset "
                     f"{b.get('asset')}, commit {b['commit']}, zip sha256 {b['sha256']}; version from "
                     f"{b['version_from']})")
    for c in out["components"].values():
        lines.append(f"- {c['name']}: {c['status']} `{c['spec']}` -> {c['version'] or c['commit'] or '-'}"
                     + (f" ({c['note']})" if c["note"] else ""))
    for b in out.get("build") or []:
        lines.append(f"- build {b['component']}" + (f" for {b['platform']}" if b.get("platform") else "")
                     + f" at `{b['ref'][:12]}` on {b['runs_on']}: `{b['cmd']}` -> "
                     f"`{b['output']}` (at most {b['timeout_minutes']} min"
                     + (f", after {b['setup_action']})" if b["setup_action"] else ")"))
    if out.get("ab"):
        a = out["ab"]
        for arm in ab.ARMS:
            c, v = a["arms"][arm]["client"], a["arms"][arm]["variant"]
            lines.append(f"- arm {arm.upper()}: client `{c.get('spec')}` -> {c.get('version') or c.get('commit')}"
                         + (f", {' '.join(f'{k}={x}' for k, x in v.items())}" if v else ""))
        if a.get("aa"):
            aside = a.get("variant_set_aside") or {}
            lines.append("- A/A: arm B is arm A's client with no variant, so every difference between the arms is "
                         "noise between two runs"
                         + (f"; the spec's variant {' '.join(f'{k}={x}' for k, x in aside.items())} is set aside "
                            "for this run" if aside else ""))
        lines.append(f"- A/B: seed {a['seed']}; each arm holds its own mesh for {a['minutes_per_arm']} min "
                     f"({a['mesh_minutes']} mesh-minutes across both arms and every leg)")
    for name, d in (out.get("deal") or {}).items():
        lines.append(f"- suite {name}: {d['count']} cases from `{d['cases']}` (sha256 {d['cases_sha256'][:12]}) over "
                     f"{len(d['lanes'])} lane(s): " + ", ".join(f"lane {x['lane']} {len(x['names'])} (weight "
                                                                 f"{x['weight']:g})" for x in d["lanes"])
                     + (f"; weight 1 by default for {len(d['defaulted'])}" if d["defaulted"] else ""))
    for d, v in out["display_names"].items():
        lines.append(f"- device {d} display name {v['display_name']!r}: {v['status']} ({v['why']})")
    if out.get("dial"):
        x = out["dial"]["cross"]
        lines.append(f"- dial across runners: {x['devices']} (coordinator {x['coordinator']}; "
                     + ("the cards plan it" if x["plan"] else "no destinations: the suites do the work") + ")")
    if out.get("mailbox"):
        m = out["mailbox"]
        lines.append(f"- mailbox: {m['kind']}: {m['why']}" if m["kind"] else "- mailbox: none")
    if out.get("scene"):
        sc_ = out["scene"]
        lines.append(f"- scene `{sc_['scene']}`: {sc_['steps']} steps, holds {sc_['holds_s']} s; "
                     + "; ".join(sc_["beats"]))
    p = out.get("pace")
    if p and p["held"]:
        lines.append(f"- pace: {p['step_s']:g} s held after each step the person takes"
                     + (f"; {p['held_steps']} of {p['steps']} planned steps hold {p['holds_s']:.0f} s (none after "
                        "the app's own steps or the node's answers)" if "steps" in p else ""))
    elif p:
        lines.append(f"- pace: not held ({p['why']})")
    elif out["mode"] == "run" and "clips" in cap.parts(out["capture"]) and out["platform"]:
        lines.append("- clips: this run is not paced (the spec sets no `pace: {step_s}`), so each clip is a record "
                     "of the run at machine speed, not footage")
    if out.get("facts_note"):
        lines.append(f"- facts: {out['facts_note']}")
    for c in (out.get("cycles") or {}).get("cycles") or []:
        on = sorted(p for p, v in out["cycles"]["legs"].items() if c["name"] in v["cycles"])
        lines.append(f"- cycle `{c['name']}` ({c['kind']}) on device {c['device']} after "
                     + ("its last step" if c["after"] == "end" else f"step {c['after']}")
                     + f": {c['hold_s']:g} s in the background, then at most {c['resume_within_s']:g} s to resume "
                     f"(legs: {', '.join(on)})")
    if out.get("case"):
        c = out["case"]
        lines.append(f"- case `{c['name']}`: {c['churn']} peers, {c['churn_wave']} at a time, about "
                     f"{c['estimate_s']:.0f} s of mesh time; at most {c['max_churn_in_cap']} peers fit the cap"
                     + (f"; reach canonical: no private seat, the {c['churn']} peers dial the production canonical, "
                        "each making it serve a whole first sync (a cost on a live service), and the seat's "
                        "readings are attached afterwards (`churn attach`)" if c.get("reach") == "canonical"
                        else ""))
    for u in out["unimplemented"]:
        lines.append(f"- {u}")
    if out["unused_spec_keys"]:
        lines.append(f"- spec keys this engine does not act on yet: {', '.join(out['unused_spec_keys'])}")
    return "\n".join(lines) + "\n"


def record(out: Optional[dict], failure: Optional[str], inputs: dict) -> dict:
    return {"command": "resolve", "started": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "verdict": "error" if failure else ("unimplemented" if out and out["unimplemented"] else "pass"),
            "ok": failure is None and not (out and out["unimplemented"]),
            "failure": failure or ("; ".join(out["unimplemented"]) if out and out["unimplemented"] else None),
            "request": inputs, "resolved": out, "components": (out or {}).get("components")}


def main(argv: Optional[list] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("what", nargs="?", choices=("run", "consumer"), default="run")
    ap.add_argument("--inputs", default=os.environ.get("INPUTS", "{}"))
    ap.add_argument("--caller-inputs", default=os.environ.get("CALLER_INPUTS", "{}"),
                    help="toJSON(github.event.inputs): a hand-dispatched caller's own inputs, dropped from --inputs")
    ap.add_argument("--root", default=".", help="the consumer's checkout")
    ap.add_argument("--records", help="where the resolve record goes")
    ap.add_argument("--github-output", type=Path)
    ap.add_argument("--summary", type=Path, help="$GITHUB_STEP_SUMMARY")
    args = ap.parse_args(argv)
    inputs: dict = {}
    try:
        inputs = inputs_from(args.inputs, args.caller_inputs)
        if args.what == "consumer":
            repo, ref = consumer(inputs)
            if args.github_output:
                with args.github_output.open("a", encoding="utf-8") as fh:
                    fh.write(f"repository={repo}\nref={ref}\n")
            print(f"{repo}@{ref}")
            return 0
        out = resolve(inputs, Path(args.root).resolve())
        failure = None
    except (ResolveFailure, hc.HarnessError, run_spec.SpecError, capped.CapError, comp.ResolveError) as e:
        out, failure = None, f"{type(e).__name__}: {e}"
    if args.records:
        Path(args.records).mkdir(parents=True, exist_ok=True)
        (Path(args.records) / "resolve.json").write_text(
            json.dumps(record(out, failure, inputs), indent=1, sort_keys=True, default=str) + "\n", encoding="utf-8")
    if failure:
        print(f"::error::{failure}", file=sys.stderr)
        return 1
    if args.github_output:
        write_outputs(args.github_output, out)
    if args.summary:
        with args.summary.open("a", encoding="utf-8") as fh:
            fh.write(summary(out))
    if out["cap"]["clamped"]:
        print(f"::notice::{out['cap']['note']}", file=sys.stderr)
    print(json.dumps(out, indent=1, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
