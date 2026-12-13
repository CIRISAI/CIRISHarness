"""The run spec: the structured settings of one harness run, in the consumer's repository, named by the workflow's
`spec` input (a path, or a name in the manifest's `runs` directory). A dial is a subset of it.

    harness_run: 1
    run: native_nightly                 # or dial: / scene:
    components: {server: "build:.", client: none, agent: none}
    duration_minutes: 20                # the input overrides it; both are clamped to 60 (capped.py)
    devices:
      a: {platform: api, destination: new_id, display_name: "Maya"}
    stills:
      - {name: add_code_shown, device: a, after: 7}     # after step 7, or `end`
    schedule: []

Validated strictly, like the manifest: an unknown key, a key of the wrong shape, or a still naming a device the spec
does not have fails by name. Only what this engine USES is checked in depth (components, duration, schedule,
devices, stills, capture, ab, the scene's beats/pace/content/media (scene.py), peer_churn.py's `scenario` and
`known_red`, and `log_gate` (log_gate.py)); the rest of the schema (§2.3 and §7-8 of the requirements: faults,
model, budget, nodes,
repeat, seed, outputs) is admitted by name so a spec written for a later engine is refused only for what is wrong,
and a key this engine does not act on is listed in `unused()`.

DISPLAY NAMES (Eric, 2026-12-10). A device may set `display_name`: the name the app shows for a marketing clip. The
label that marks a device as a CI device on the network (`qa-<run>-<platform>-<device>`, card_reach.test_name) is
not changed by it. The name is validated here and written into the run record and the stills manifest. A run that
drives the device applies it through the host's optional `display_name` part (capture.apply_display_names); before
the run, and without the part, `display_names()` reports it `unimplemented` with that reason.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Optional

SPEC_VERSION = 1

#: Keys of a run spec. Values say what this engine does with them: "check" (validated and used), "admit" (known,
#: shape-checked only, not acted on by this engine yet).
KEYS = {
    "harness_run": "check", "run": "check", "dial": "check", "scene": "check", "says": "check",
    "components": "check", "topology": "check", "reach": "check", "nodes": "admit", "devices": "check",
    "assert": "check", "texts": "check", "suites": "check", "roll": "check", "faults": "admit", "model": "check",
    "log_gate": "check", "budget": "admit", "known_red": "check", "scenario": "check",
    "duration_minutes": "check",
    "schedule": "check", "repeat": "admit", "seed": "admit", "content": "check", "media": "check",
    "pace": "check", "beats": "check", "capture": "check", "ab": "check", "outputs": "admit", "stills": "check",
    "fixture_out": "check", "nat": "check", "joint": "check", "nodes_at_once": "check",
}
DEVICE_KEYS = {"platform", "destination", "answers", "of", "mode", "texts", "bindings", "media", "window", "person",
               "display_name", "api"}
STILL_KEYS = {"name", "device", "after", "caption"}
COMPONENT_NAMES = ("server", "agent", "client", "edge")
#: The `capture` values (capture.VALUES; the input's, which the spec may set when the input is left at none).
CAPTURE_VALUES = ("none", "stills", "clips", "marketing")
IDENT = re.compile(r"^[a-z][a-z0-9_]*$")
#: Printable, no control characters, at most 64 (the server's device-label bound).
DISPLAY_NAME_MAX = 64
TEST_LABEL_PREFIX = "qa-"
DISPLAY_NAME_UNIMPLEMENTED = ("not applied by the spec: a run that drives the device applies it through the host's "
                              "`display_name` part (capture.apply_display_names); without the part it stays "
                              "unimplemented, and the device keeps its test label")


class SpecError(ValueError):
    """The run spec is malformed; the message names the key."""


def load(path: Path | str) -> dict:
    import yaml  # noqa: PLC0415
    p = Path(path)
    if not p.is_file():
        raise SpecError(f"the run spec {p} does not exist")
    try:
        doc = yaml.safe_load(p.read_text(encoding="utf-8"))
    except yaml.YAMLError as e:
        raise SpecError(f"{p}: not YAML ({e})") from None
    return validate(doc, str(p))


def find(name: str, runs_dir: Optional[Path], base: Path) -> Path:
    """A spec input: a path (relative to the consumer's root), else a name in the manifest's `runs` directory."""
    p = base / name
    if p.is_file():
        return p
    if runs_dir is not None:
        for cand in (runs_dir / name, runs_dir / f"{name}.yaml", runs_dir / f"{name}.yml"):
            if cand.is_file():
                return cand
    raise SpecError(f"spec {name!r}: no file at {p}" + (f" and no run {name!r} in {runs_dir}" if runs_dir else
                                                         " (the manifest has no `runs` directory)"))


def validate(doc, where: str = "run spec") -> dict:
    if not isinstance(doc, dict):
        raise SpecError(f"{where}: a run spec is a mapping")
    if doc.get("harness_run") != SPEC_VERSION or isinstance(doc.get("harness_run"), bool):
        raise SpecError(f"{where}: `harness_run` is {SPEC_VERSION} (the run spec version this engine reads), "
                        f"not {doc.get('harness_run')!r}")
    unknown = sorted(set(doc) - set(KEYS))
    if unknown:
        raise SpecError(f"{where}: unknown key(s) {unknown}; a run spec has {sorted(KEYS)}")
    names = [k for k in ("run", "dial", "scene") if k in doc]
    if len(names) != 1:
        raise SpecError(f"{where}: a run spec names itself with exactly one of `run`, `dial`, `scene`, not {names}")
    if not IDENT.match(str(doc[names[0]])):
        raise SpecError(f"{where}: `{names[0]}` is a lower-case id, not {doc[names[0]]!r}")
    comps = doc.get("components") or {}
    if not isinstance(comps, dict) or set(comps) - set(COMPONENT_NAMES):
        raise SpecError(f"{where}: `components` maps {list(COMPONENT_NAMES)} to specs, not {comps!r}")
    for k, v in comps.items():
        if not isinstance(v, str):
            raise SpecError(f"{where}: components.{k} is a string (a component spec), not {v!r}")
    if "reach" in doc and not isinstance(doc["reach"], str):
        raise SpecError(f"{where}: `reach` is a provider name, not {doc['reach']!r}")
    nao = doc.get("nodes_at_once")
    if "nodes_at_once" in doc and (isinstance(nao, bool) or not isinstance(nao, int) or nao < 1):
        raise SpecError(f"{where}: `nodes_at_once` is the peak number of network nodes the run puts up, a whole "
                        f"number from 1, not {nao!r}")
    if "schedule" in doc and not isinstance(doc["schedule"], list):
        raise SpecError(f"{where}: `schedule` is a list of operations")
    devices = doc.get("devices") or {}
    if not isinstance(devices, dict):
        raise SpecError(f"{where}: `devices` maps a device id to its settings")
    for d, body in devices.items():
        if not IDENT.match(str(d)):
            raise SpecError(f"{where}: device `{d}`: a device id is a lower-case id")
        if not isinstance(body, dict):
            raise SpecError(f"{where}: device `{d}`: a mapping")
        bad = sorted(set(body) - DEVICE_KEYS)
        if bad:
            raise SpecError(f"{where}: device `{d}`: unknown member(s) {bad}; a device has {sorted(DEVICE_KEYS)}")
        if "display_name" in body:
            _display_name(where, d, body["display_name"])
    _stills(where, doc.get("stills"), devices)
    from ciris_harness import scene  # noqa: PLC0415
    try:
        scene.validate(doc, where)
    except scene.SceneError as e:
        raise SpecError(str(e)) from None
    from ciris_harness import crossdial  # noqa: PLC0415
    try:
        crossdial.validate(doc, where)
    except crossdial.DialAcross as e:
        raise SpecError(str(e)) from None
    from ciris_harness import joint  # noqa: PLC0415
    try:
        joint.validate(doc, where)
    except joint.JointError as e:
        raise SpecError(str(e)) from None
    if "ab" in doc:
        from ciris_harness import ab  # noqa: PLC0415
        try:
            ab.from_spec(doc["ab"])
        except ab.AbError as e:
            raise SpecError(f"{where}: {e}") from None
    if "capture" in doc and doc["capture"] not in CAPTURE_VALUES:
        raise SpecError(f"{where}: `capture` is one of {list(CAPTURE_VALUES)}, not {doc['capture']!r}")
    _engine_parts(where, doc)
    return doc


def _engine_parts(where: str, doc: dict) -> None:
    """The members other modules own, checked by them, each refusal a SpecError naming the member: `suites`
    (suite.py), `roll` (roll.py), `topology` (native.py, when it is inline), and the port plan across them."""
    from ciris_harness import components as comp  # noqa: PLC0415
    from ciris_harness import log_gate as lg  # noqa: PLC0415
    from ciris_harness import native  # noqa: PLC0415
    from ciris_harness import peer_churn as pc  # noqa: PLC0415
    from ciris_harness import roll as rl  # noqa: PLC0415
    from ciris_harness import suite as su  # noqa: PLC0415
    from ciris_harness import fixture as fxm  # noqa: PLC0415
    from ciris_harness import with_ai  # noqa: PLC0415
    try:
        if "fixture_out" in doc:
            fxm.validate_out(doc["fixture_out"], where)
        if "model" in doc:
            with_ai.validate(doc["model"], where)
        suites = su.from_spec(doc, where)
        if "roll" in doc:
            rl.validate(doc["roll"], where)
        t = doc.get("topology")
        if t is not None and not isinstance(t, (str, dict)):
            raise SpecError(f"{where}: `topology` is a built-in name, a file, or {{nodes: [...]}}")
        if isinstance(t, dict):
            native.load_topology(t)
        if "scenario" in doc:
            if t is not None:
                raise SpecError(f"{where}: `scenario` boots its own seat and peers; it takes no `topology`")
            pc.settings(doc["scenario"])
        if isinstance(doc.get("log_gate"), dict):
            lg.validate(doc["log_gate"], f"{where}: log_gate")
        elif "log_gate" in doc and not (isinstance(doc["log_gate"], str) and doc["log_gate"].strip()):
            raise SpecError(f"{where}: `log_gate` is a mapping (deny, allow, the logs) or a path to a log gate file")
        if "known_red" in doc:
            if isinstance(doc["known_red"], list):
                pc.known_red_entries({"known_red": doc["known_red"]})
            elif not isinstance(doc["known_red"], str):
                raise SpecError(f"{where}: `known_red` is a list of {{case, issue, versions}} or a file of them")
    except (su.SuiteError, rl.RollError, native.TopologyError, comp.ResolveError, pc.ChurnError,
            lg.LogGateError, with_ai.ModelError, fxm.FixtureError) as e:
        raise SpecError(f"{where}: {e}" if not str(e).startswith(where) else str(e)) from None
    bad = native.port_problems({s.name: s.port_range for s in suites})
    if bad:
        raise SpecError(f"{where}: " + "; ".join(bad))
    for d, body in (doc.get("devices") or {}).items():
        if (body or {}).get("platform") == "api" and "api" in body and not isinstance(body["api"], str):
            raise SpecError(f"{where}: device `{d}`: `api` names the topology node it drives")


def _display_name(where: str, d: str, v) -> None:
    if not isinstance(v, str) or not v.strip():
        raise SpecError(f"{where}: device `{d}`: display_name is a non-empty string, not {v!r}")
    if len(v) > DISPLAY_NAME_MAX:
        raise SpecError(f"{where}: device `{d}`: display_name is at most {DISPLAY_NAME_MAX} characters, not {len(v)}")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in v):
        raise SpecError(f"{where}: device `{d}`: display_name has a control character")
    if v.strip().lower().startswith(TEST_LABEL_PREFIX):
        raise SpecError(f"{where}: device `{d}`: display_name {v!r} looks like a test label "
                        f"(`{TEST_LABEL_PREFIX}...` marks a CI device on the network and is the harness's)")


def _stills(where: str, stills, devices: dict) -> None:
    if stills is None:
        return
    if not isinstance(stills, list):
        raise SpecError(f"{where}: `stills` is a list of {{name, device, after}}")
    seen = set()
    for i, s in enumerate(stills):
        if not isinstance(s, dict):
            raise SpecError(f"{where}: stills[{i}] is a mapping")
        bad = sorted(set(s) - STILL_KEYS)
        if bad:
            raise SpecError(f"{where}: stills[{i}]: unknown member(s) {bad}; a still has {sorted(STILL_KEYS)}")
        name = s.get("name")
        if not isinstance(name, str) or not IDENT.match(name):
            raise SpecError(f"{where}: stills[{i}]: `name` is a lower-case id, not {name!r}")
        if (name, s.get("device")) in seen:
            raise SpecError(f"{where}: stills[{i}]: {name!r} on {s.get('device')!r} is named twice")
        seen.add((name, s.get("device")))
        if s.get("device") not in devices:
            raise SpecError(f"{where}: stills[{i}] ({name}): device {s.get('device')!r} is not one of the spec's "
                            f"devices {sorted(devices)}")
        after = s.get("after", "end")
        if not (after == "end" or (isinstance(after, int) and not isinstance(after, bool) and after >= 1)):
            raise SpecError(f"{where}: stills[{i}] ({name}): `after` is a step number (1 or more) or `end`, "
                            f"not {after!r}")


def unused(doc: dict) -> list[str]:
    """Keys the spec sets that this engine admits but does not act on yet (the summary lists them)."""
    return sorted(k for k in doc if KEYS.get(k) == "admit")


def display_names(doc: dict) -> dict:
    """device -> {display_name, status, why}: the record's `display_names`. Not applied in the app yet."""
    out = {}
    for d, body in (doc.get("devices") or {}).items():
        if isinstance(body, dict) and body.get("display_name"):
            out[d] = {"display_name": body["display_name"], "status": "unimplemented",
                      "why": DISPLAY_NAME_UNIMPLEMENTED}
    return out
