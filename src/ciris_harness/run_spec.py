"""The run spec: the structured settings of one harness run, in the consumer's repository, named by the workflow's
`spec` input (a path, or a name in the manifest's `runs` directory). A dial is a subset of it.

    harness_run: 1
    run: native_nightly                 # or dial: / scene:
    components: {server: "build:.", client: none, agent: none}
    duration_minutes: 20                # the input overrides it; both are clamped to 60 (capped.py)
    devices:
      a: {platform: api, destination: new_id, display_name: "Maya"}
    stills:
      - {name: add_code_shown, device: a, after: 7}     # after step 7, an act, or `end`
      - {name: match, device: a, after: {act: CSD-093.send, answered: true, answer: join}}  # the node's answer
      - {name: done, device: a, mask: [{x: 0, y: 0, w: 1, h: 0.04, why: "the status bar's clock"}]}
    stills_floor: {frames: 2, interval_s: 0.4, minimum: 0.0025}   # the frames of each still (stills.py), and the
                                                        # least floor `ab compare` reads a difference against
    data_seeded: [clock, key_ids]                       # data the host gives fixed values in test mode (declared)
    stills_settle: {interval_s: 0.25, within_s: 3}      # wait for two equal reads of the screen before a still
    stills_status_bar: masked                           # a phone's status bar: masked (default), host (demo mode), none
    pace: {step_s: 1.5}                                 # held after each step of a filmed run (capture: clips)
    cycles:                                             # the app sent to the background and brought back (cycles.py)
      - {name: sleep_resume, kind: background, device: a, hold_s: 45, resume_within_s: 20,
         expect: {foreground_line: "LIFECYCLE foreground", same_process: true}}
    schedule: []

Validated strictly, like the manifest: an unknown key, a key of the wrong shape, or a still naming a device the spec
does not have fails by name. Only what this engine USES is checked in depth (components, duration, schedule,
devices, stills, stills_floor, cycles (cycles.py), capture, ab, the scene's beats/pace/content/media (scene.py),
peer_churn.py's `scenario` and `known_red`, and `log_gate` (log_gate.py)); the rest of the schema (§2.3 and §7-8 of
the requirements: faults, model, budget, nodes,
repeat, seed, outputs) is admitted by name so a spec written for a later engine is refused only for what is wrong,
and a key this engine does not act on is listed in `unused()`.

DISPLAY NAMES (Eric, 2026-12-10). A device may set `display_name`: the name the app shows for a marketing clip. The
label that marks a device as a CI device on the network (`qa-<run>-<platform>-<device>`, card_reach.test_name) is
not changed by it. The name is validated here and written into the run record and the stills manifest. A run that
drives the device (a first run, a journey, a scene) applies it through the host's optional `display_name` part
(capture.apply_display_names); before the run, and without the part, `display_names()` reports it `unimplemented`
with that reason.

PACE. `pace: {step_s}` is seconds held after each step, 0 to 30 (scene.PACE_MAX_S). A scene holds it always, and
`beat_s` after each beat. A `run:` holds `step_s` only when it films (capture `clips`, capture.run_pace): mode `run`
drives at machine speed, and an unpaced clip of it is over in seconds. `beat_s` outside a scene is refused by name:
nothing but a scene has beats.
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
    "stills_floor": "check", "cycles": "check", "data_seeded": "check",
    "stills_settle": "check", "stills_status_bar": "check",
    "fixture_out": "check", "nat": "check", "joint": "check", "nodes_at_once": "check",
}
DEVICE_KEYS = {"platform", "destination", "answers", "of", "mode", "texts", "bindings", "media", "window", "person",
               "display_name", "api"}
STILL_KEYS = {"name", "device", "after", "caption", "mask"}
#: A mask's `why` is shown on the comparison page: one line.
MASK_WHY_MAX = 200
#: A mask's test tag: the characters a test tag has, and a trailing `*` for a prefix.
MASK_TAG = re.compile(r"^[A-Za-z0-9_.:-]{1,128}\*?$")
COMPONENT_NAMES = ("server", "agent", "client", "edge")
#: The `capture` values (capture.VALUES; the input's, which the spec may set when the input is left at none).
CAPTURE_VALUES = ("none", "stills", "clips", "marketing")
IDENT = re.compile(r"^[a-z][a-z0-9_]*$")
#: A still's `after:` that names an act: `<act>` or `<card>.<act>` (stills.Camera takes it after the first step on
#: that act, so two plans of different lengths take it at the same moment).
AFTER_ACT = re.compile(r"^(?:[A-Za-z][A-Za-z0-9_-]*\.)?[a-z][a-z0-9_]*$")
#: A still's `after:` that names the node's answer to an act (stills.answered_step): `act` and `answered: true`, and
#: `answer`, the member answered, to narrow it.
AFTER_ANSWERED_KEYS = {"act", "answered", "answer"}
MEMBER = re.compile(r"^[a-z][a-z0-9_]*$")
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
    _stills_floor(where, doc)
    _data_seeded(where, doc)
    _stills_settle(where, doc)
    if "scene" in doc and "end_s" in (doc.get("pace") or {}) if isinstance(doc.get("pace"), dict) else False:
        raise SpecError(f"{where}: pace.end_s is a run's (held on the screen the person lands on, before the clip "
                        "stops); a scene ends on its last beat, held by beat_s")
    from ciris_harness import cycles  # noqa: PLC0415
    try:
        cycles.validate(doc, where)
    except cycles.CycleError as e:
        raise SpecError(str(e)) from None
    from ciris_harness import scene  # noqa: PLC0415
    try:
        scene.validate(doc, where)
    except scene.SceneError as e:
        raise SpecError(str(e)) from None
    if "scene" not in doc and "beat_s" in (doc.get("pace") or {}):
        raise SpecError(f"{where}: pace.beat_s is a scene's (held after each beat), and a `{names[0]}:` spec has no "
                        "beats; outside a scene `pace` is {step_s}")
    if "run" not in doc and doc.get("cycles"):
        raise SpecError(f"{where}: `cycles` run inside a `run:` spec's first run, and this is a `{names[0]}:` "
                        f"spec; a cycle in a {names[0]} is not built")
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
        if isinstance(after, dict):
            _after_answered(f"{where}: stills[{i}] ({name})", after)
        elif not (after == "end" or (isinstance(after, int) and not isinstance(after, bool) and after >= 1)
                or (isinstance(after, str) and AFTER_ACT.match(after))):
            raise SpecError(f"{where}: stills[{i}] ({name}): `after` is a step number (1 or more), an act "
                            f"(`send`, or `CSD-091.send`: the first step that takes it), {{act, answered: true}} "
                            f"(the node's answer to it) or `end`, not {after!r}")
        if "mask" in s:
            _mask(f"{where}: stills[{i}] ({name})", s["mask"])


def _after_answered(where: str, after: dict) -> None:
    """`after: {act, answered: true[, answer]}`: the node's answer to an act (stills.answered_step)."""
    bad = sorted(set(after) - AFTER_ANSWERED_KEYS)
    if bad:
        raise SpecError(f"{where}: `after` as a mapping has {sorted(AFTER_ANSWERED_KEYS)}, not {bad}")
    if not (isinstance(after.get("act"), str) and AFTER_ACT.match(after["act"])):
        raise SpecError(f"{where}: after.act is an act (`send`, or `CSD-093.send`), not {after.get('act')!r}")
    if after.get("answered") is not True:
        raise SpecError(f"{where}: after.answered is `true` (the still is taken after the node's answer to "
                        f"{after['act']}), not {after.get('answered')!r}")
    if "answer" in after and not (isinstance(after["answer"], str) and MEMBER.match(after["answer"])):
        raise SpecError(f"{where}: after.answer is the member answered (a lower-case id, `join`), not "
                        f"{after['answer']!r}")


def _number(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and v == v and abs(v) != float("inf")


def _mask(where: str, mask) -> None:
    """A still's `mask`: at most MASK_MAX rectangles {x, y, w, h, why}, in fractions of the image, each with an
    area, inside the image, and saying why it is not compared."""
    from ciris_harness import stills as st  # noqa: PLC0415
    if not isinstance(mask, list):
        raise SpecError(f"{where}: `mask` is a list of {{x, y, w, h, why}}, not {mask!r}")
    if len(mask) > st.MASK_MAX:
        raise SpecError(f"{where}: `mask` has {len(mask)} rectangles; at most {st.MASK_MAX}")
    for j, m in enumerate(mask):
        if not isinstance(m, dict):
            raise SpecError(f"{where}: mask[{j}] is a mapping {{x, y, w, h, why}}, not {m!r}")
        if "tag" in m:
            _tag_mask(f"{where}: mask[{j}]", m)
            continue
        bad = sorted(set(m) - set(st.MASK_KEYS))
        if bad:
            raise SpecError(f"{where}: mask[{j}]: unknown member(s) {bad}; a mask has {list(st.MASK_KEYS)}")
        for k in ("x", "y", "w", "h"):
            if not _number(m.get(k)) or not 0 <= m[k] <= 1:
                raise SpecError(f"{where}: mask[{j}]: `{k}` is a fraction of the image from 0 to 1, not "
                                f"{m.get(k)!r}")
        if m["w"] == 0 or m["h"] == 0:
            raise SpecError(f"{where}: mask[{j}] has no area (w {m['w']!r}, h {m['h']!r})")
        for k, size in (("x", "w"), ("y", "h")):
            if m[k] + m[size] > 1 + 1e-9:
                raise SpecError(f"{where}: mask[{j}] reaches past the image ({k} + {size} is "
                                f"{round(m[k] + m[size], 6)!r}, more than 1)")
        _mask_why(f"{where}: mask[{j}]", m.get("why"))


def _mask_why(where: str, why) -> None:
    if not isinstance(why, str) or not why.strip():
        raise SpecError(f"{where}: `why` says what is masked (a non-empty string), not {why!r}")
    if len(why) > MASK_WHY_MAX or any(ord(ch) < 32 or ord(ch) == 127 for ch in why):
        raise SpecError(f"{where}: `why` is one line of at most {MASK_WHY_MAX} characters")


def _tag_mask(where: str, m: dict) -> None:
    """`{tag, why}`: the elements drawn with that test tag (a prefix when it ends in `*`), resolved per still."""
    from ciris_harness import stills as st  # noqa: PLC0415
    bad = sorted(set(m) - set(st.TAG_MASK_KEYS))
    if bad:
        raise SpecError(f"{where}: unknown member(s) {bad}; a mask by tag has {list(st.TAG_MASK_KEYS)}")
    if not isinstance(m["tag"], str) or not MASK_TAG.match(m["tag"]) or m["tag"] == "*":
        raise SpecError(f"{where}: `tag` is a test tag, or a prefix of one ending in `*`, not {m['tag']!r}")
    _mask_why(where, m.get("why"))


def _stills_settle(where: str, doc: dict) -> None:
    """`stills_settle: {interval_s, within_s}` and `stills_status_bar` (stills.py)."""
    from ciris_harness import stills as st  # noqa: PLC0415
    if "stills_status_bar" in doc and doc["stills_status_bar"] not in st.STATUS_BAR_VALUES:
        raise SpecError(f"{where}: `stills_status_bar` is one of {list(st.STATUS_BAR_VALUES)} (masked: the engine "
                        f"masks it; host: the host's demo mode; none: compared as drawn), not "
                        f"{doc['stills_status_bar']!r}")
    if "stills_settle" not in doc:
        return
    v = doc["stills_settle"]
    if not isinstance(v, dict) or set(v) - set(st.SETTLE_DEFAULT):
        raise SpecError(f"{where}: `stills_settle` is {{interval_s, within_s}}, not {v!r}")
    lo, hi = st.SETTLE_INTERVAL_RANGE
    t = v.get("interval_s", st.SETTLE_DEFAULT["interval_s"])
    if not _number(t) or not lo <= t <= hi:
        raise SpecError(f"{where}: stills_settle.interval_s is seconds from {lo:g} to {hi:g}, not {t!r}")
    w = v.get("within_s", st.SETTLE_DEFAULT["within_s"])
    if not _number(w) or not 0 <= w <= st.SETTLE_WITHIN_MAX_S:
        raise SpecError(f"{where}: stills_settle.within_s is seconds from 0 (do not wait) to "
                        f"{st.SETTLE_WITHIN_MAX_S:g}, not {w!r}")


def _data_seeded(where: str, doc: dict) -> None:
    """`data_seeded: [clock, key_ids]`: what the host gives fixed values in test mode, declared for the page."""
    from ciris_harness import stills as st  # noqa: PLC0415
    if "data_seeded" not in doc:
        return
    v = doc["data_seeded"]
    if (not isinstance(v, list) or len(v) > st.SEEDED_MAX or len(set(map(str, v))) != len(v)
            or not all(isinstance(x, str) and IDENT.match(x) for x in v)):
        raise SpecError(f"{where}: `data_seeded` is a list of at most {st.SEEDED_MAX} distinct lower-case names "
                        f"(the data the host seeds in test mode: clock, key_ids), not {v!r}")


def _stills_floor(where: str, doc: dict) -> None:
    """`stills_floor: {frames, interval_s}`: how many frames each still takes and the seconds between them."""
    from ciris_harness import stills as st  # noqa: PLC0415
    if "stills_floor" not in doc:
        return
    v = doc["stills_floor"]
    if not isinstance(v, dict) or set(v) - set(st.FLOOR_KEYS):
        raise SpecError(f"{where}: `stills_floor` is {{frames, interval_s, minimum}}, not {v!r}")
    n = v.get("frames", st.FLOOR_DEFAULT["frames"])
    if isinstance(n, bool) or not isinstance(n, int) or not 1 <= n <= st.FLOOR_FRAMES_MAX:
        raise SpecError(f"{where}: stills_floor.frames is a whole number from 1 (no noise floor) to "
                        f"{st.FLOOR_FRAMES_MAX}, not {n!r}")
    t = v.get("interval_s", st.FLOOR_DEFAULT["interval_s"])
    if not _number(t) or not 0 <= t <= st.FLOOR_INTERVAL_MAX_S:
        raise SpecError(f"{where}: stills_floor.interval_s is seconds from 0 to {st.FLOOR_INTERVAL_MAX_S:g}, not "
                        f"{t!r}")
    mn = v.get("minimum", st.FLOOR_MINIMUM)
    if not _number(mn) or not 0 <= mn < 1:
        raise SpecError(f"{where}: stills_floor.minimum is a share of pixels from 0 (no minimum) to below 1 "
                        f"(0.0025 is 0.25%), not {mn!r}")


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
