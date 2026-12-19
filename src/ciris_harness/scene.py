"""Mode `scene`: a run spec that is a short film of the real app on real nodes. Devices taken to their destinations
by the cards, cut into named beats, paced for a camera, with the texts typed and the media handed over chosen in
advance, and the display names the app shows set by the host.

    harness_run: 1
    scene: two_phones_meet
    devices:
      a: {platform: android, destination: new_id, answers: {visible: false}, display_name: "Maya"}
      b: {platform: ios, destination: add_device, of: a, answers: {visible: false}, display_name: "Sam"}
    content: {person_name: "Maya Okafor"}            # texts typed, on every device (a device's `texts` win)
    pace: {step_s: 1.0, beat_s: 2.5}                 # seconds held after each step, and after each beat
    media:
      - {name: avatar, url: "https://example.org/a.png", sha256: "<64 hex>", media_type: image/png, device: a}
    beats:
      - {name: maya_opens, device: a, through: welcome_next}   # a's plan, up to and including the step on that act
      - {name: hold, wait: 3}
      - {name: sam_joins, device: b, to: add_device}           # b's plan to its destination
    stills:
      - {name: joined, device: b}

    ciris-harness scene plan runs/two_phones.yaml                       # the beats, from the cards
    ciris-harness scene run runs/two_phones.yaml --devices devices.json --record out/scene.json --capture-dir out

THE PLAN IS THE CARDS'. The devices are planned as a dial (card_dial.py: each device to its destination, an
`add_device` as the conversation between two apps), so a scene has the dial's rules: every device names a
platform, a destination and `answers.visible`. Beats CUT that plan; they never reorder it. A beat is one of:

  through: <act>   the plan, up to and including the next step on the beat's device that acts on that instance
  to: <dest>       the plan, up to and including the beat's device's LAST step in the whole plan (its destination
                   must be <dest>). In a dial that can be well past the destination: the device that adds another
                   keeps going (on CIRISClient's cards a's new_id is step 27, its approval of b step 48). Use
                   `through:` for an exact cut.
  wait: <s>        a pause, 0 < s <= WAIT_MAX_S

Whatever the beats leave is the beat `end`. A beat the cards cannot give (an act that is not a step of the
device's plan, one that comes before the previous beat's cut, a destination the device is not taken to) is refused
in `resolve`, by name, before any node starts.

PACE AND THE CAP. `pace.step_s` is held after every step and `pace.beat_s` after every beat, each at most PACE_MAX_S.
These holds and the waits are time the mesh is held, so `resolve` refuses a scene whose holds alone reach the cap.

CONTENT. `content` maps a text the cards type (a `text_key`) to the words typed; the dial's own words (`name`,
`username`, `password`) are allowed too. Each at most CONTENT_MAX characters, no control characters but a newline.

MEDIA is never shipped by the harness. Each entry is fetched by URL (https only) and its sha256 checked BEFORE the
mesh clock starts (on a platform leg: before `boot`; locally: before the first device is touched), at most
MEDIA_MAX_BYTES. A mismatch, a failed fetch or an oversize file stops the scene as an `error`, naming the entry.
An entry with `device` is handed to that device's app when the scene starts, through the Screen's `inject_file`
(name, media_type, the bytes, `target`, default `files`); a Screen without it is `unimplemented` for that entry.

DISPLAY NAMES are handed to the host's optional `display_name` part (capture.apply_display_names) before the first
step. A host without it leaves that name `unimplemented`, by name.

ON A PLATFORM LEG a leg drives one app, so a scene runs there when its beats are all on the leg's device. A scene
across devices on different runners needs the rendezvous in the workflow (lanes across runners), which is not
built: `resolve` says `unimplemented`, by name. Locally, `scene run --devices` drives every device (as `dial run`).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import time
import urllib.request
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable, Optional

from ciris_harness import capture as cap

IDENT = re.compile(r"^[a-z][a-z0-9_]*$")
HEX64 = re.compile(r"^[0-9a-f]{64}$")
MEDIA_TYPE = re.compile(r"^[a-z]+/[a-z0-9.+-]+$")
BEAT_KEYS = {"name", "device", "through", "to", "wait"}
PACE_KEYS = {"step_s", "beat_s", "end_s"}
MEDIA_KEYS = {"name", "url", "sha256", "media_type", "device", "target"}
WAIT_MAX_S = 120
PACE_MAX_S = 30
CONTENT_MAX = 2000
MEDIA_MAX_BYTES = 50 * 1024 * 1024
MEDIA_MAX = 20
END = "end"


class SceneError(ValueError):
    """The scene is malformed, or the cards cannot give a beat; the message names the member."""


# ─── the spec's scene members ────────────────────────────────────────────────

def _num(v, lo: float, hi: float) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and lo <= v <= hi


def validate(doc: dict, where: str = "run spec") -> None:
    """`beats`, `pace`, `content`, `media` checked for shape (the cards are checked by `plan`)."""
    devices = doc.get("devices") or {}
    if "scene" in doc and not doc.get("beats"):
        raise SceneError(f"{where}: a scene names its `beats`")
    beats = doc.get("beats")
    if beats is not None:
        if not isinstance(beats, list):
            raise SceneError(f"{where}: `beats` is a list")
        seen = set()
        for i, b in enumerate(beats):
            if not isinstance(b, dict):
                raise SceneError(f"{where}: beats[{i}] is a mapping")
            bad = sorted(set(b) - BEAT_KEYS)
            if bad:
                raise SceneError(f"{where}: beats[{i}]: unknown member(s) {bad}; a beat has {sorted(BEAT_KEYS)}")
            name = b.get("name")
            if not isinstance(name, str) or not IDENT.match(name) or name == END:
                raise SceneError(f"{where}: beats[{i}]: `name` is a lower-case id other than `{END}`, not {name!r}")
            if name in seen:
                raise SceneError(f"{where}: beats[{i}]: the beat {name!r} is named twice")
            seen.add(name)
            kinds = [k for k in ("through", "to", "wait") if k in b]
            if len(kinds) != 1:
                raise SceneError(f"{where}: beat {name}: exactly one of `through`, `to`, `wait`, not {kinds}")
            if kinds == ["wait"]:
                if not _num(b["wait"], 0.001, WAIT_MAX_S):
                    raise SceneError(f"{where}: beat {name}: `wait` is seconds above 0 and at most {WAIT_MAX_S}, "
                                     f"not {b['wait']!r}")
                if "device" in b:
                    raise SceneError(f"{where}: beat {name}: a wait is on no device")
            else:
                if b.get("device") not in devices:
                    raise SceneError(f"{where}: beat {name}: device {b.get('device')!r} is not one of the spec's "
                                     f"devices {sorted(devices)}")
                if not isinstance(b[kinds[0]], str) or not b[kinds[0]]:
                    raise SceneError(f"{where}: beat {name}: `{kinds[0]}` names an act or a destination")
    pace = doc.get("pace")
    if pace is not None:
        if not isinstance(pace, dict) or set(pace) - PACE_KEYS:
            raise SceneError(f"{where}: `pace` is {{step_s, beat_s, end_s}}, not {pace!r}")
        for k, v in pace.items():
            if not _num(v, 0, PACE_MAX_S):
                raise SceneError(f"{where}: pace.{k} is seconds from 0 to {PACE_MAX_S}, not {v!r}")
    content = doc.get("content")
    if content is not None:
        if not isinstance(content, dict):
            raise SceneError(f"{where}: `content` maps a text the cards type to the words typed")
        for k, v in content.items():
            if not isinstance(k, str) or not IDENT.match(k):
                raise SceneError(f"{where}: content: {k!r} is not a lower-case text name")
            if not isinstance(v, str) or len(v) > CONTENT_MAX:
                raise SceneError(f"{where}: content.{k} is words of at most {CONTENT_MAX} characters")
            if any(ord(ch) < 32 and ch != "\n" or ord(ch) == 127 for ch in v):
                raise SceneError(f"{where}: content.{k} has a control character")
    media = doc.get("media")
    if media is not None:
        if not isinstance(media, list) or len(media) > MEDIA_MAX:
            raise SceneError(f"{where}: `media` is a list of at most {MEDIA_MAX} {{name, url, sha256, ...}}")
        names = set()
        for i, m in enumerate(media):
            if not isinstance(m, dict):
                raise SceneError(f"{where}: media[{i}] is a mapping")
            bad = sorted(set(m) - MEDIA_KEYS)
            if bad:
                raise SceneError(f"{where}: media[{i}]: unknown member(s) {bad}; an entry has {sorted(MEDIA_KEYS)}")
            if not isinstance(m.get("name"), str) or not IDENT.match(m["name"]) or m["name"] in names:
                raise SceneError(f"{where}: media[{i}]: `name` is a lower-case id, once, not {m.get('name')!r}")
            names.add(m["name"])
            if not isinstance(m.get("url"), str) or not m["url"].startswith("https://"):
                raise SceneError(f"{where}: media {m['name']}: `url` is https://, not {m.get('url')!r}")
            if not isinstance(m.get("sha256"), str) or not HEX64.match(m["sha256"]):
                raise SceneError(f"{where}: media {m['name']}: `sha256` is 64 lower-case hex")
            if "media_type" in m and not (isinstance(m["media_type"], str) and MEDIA_TYPE.match(m["media_type"])):
                raise SceneError(f"{where}: media {m['name']}: `media_type` is type/subtype, not {m['media_type']!r}")
            if "device" in m and m["device"] not in devices:
                raise SceneError(f"{where}: media {m['name']}: device {m['device']!r} is not one of the spec's devices")
            if "target" in m and not (isinstance(m["target"], str) and IDENT.match(m["target"])):
                raise SceneError(f"{where}: media {m['name']}: `target` is a lower-case id")


# ─── the plan ────────────────────────────────────────────────────────────────

@dataclass
class Beat:
    name: str
    kind: str                       # through | to | wait | end
    device: Optional[str] = None
    want: object = None             # the act, the destination, or the seconds
    first: Optional[int] = None     # the first step number of the beat (None for a wait, or an empty end)
    last: Optional[int] = None      # the last step number
    steps: int = 0


@dataclass
class ScenePlan:
    scene: str
    devices: dict
    steps: list
    beats: list
    pace: dict = field(default_factory=dict)
    texts: dict = field(default_factory=dict, repr=False)

    def holds_s(self) -> float:
        """Seconds the scene holds on purpose: the pace after each step that is held (capture.held_after: not the
        app's own steps, not the node's answers) and after each beat, and the waits."""
        p = self.pace
        return round(sum(1 for s in self.steps if cap.held_after(s)) * float(p.get("step_s", 0)) + sum(
            1 for b in self.beats if b.kind != "wait") * float(p.get("beat_s", 0)) + sum(
            float(b.want) for b in self.beats if b.kind == "wait"), 3)

    def as_dict(self) -> dict:
        return {"scene": self.scene, "devices": self.devices, "pace": self.pace, "holds_s": self.holds_s(),
                "beats": [asdict(b) for b in self.beats], "steps": [asdict(s) for s in self.steps]}

    def lines(self) -> list[str]:
        out = []
        for b in self.beats:
            if b.kind == "wait":
                out.append(f"beat {b.name}: wait {b.want} s")
            else:
                out.append(f"beat {b.name}" + (f" ({b.device} {b.kind} {b.want})" if b.device else "")
                           + f": steps {b.first}-{b.last}" if b.steps else f"beat {b.name}: no steps")
        return out


def dial_doc(spec: dict) -> dict:
    """The scene's devices as a dial (card_dial.parse_dial), the content as the dial's texts."""
    from ciris_harness import card_dial as cd  # noqa: PLC0415
    devices = {d: {k: v for k, v in (b or {}).items() if k in cd.DEVICE_KEYS} for d, b in
               (spec.get("devices") or {}).items()}
    return {"dial": spec["scene"], "devices": devices, "texts": dict(spec.get("content") or {}),
            **({"reach": spec["reach"]} if spec.get("reach") else {})}


def card_planner(cfg=None) -> Callable[[dict], object]:
    """The default planner: the consumer's cards, through card_dial (a DialPlan: steps, devices, texts)."""
    def plan(doc: dict):
        from ciris_harness import card_dial as cd  # noqa: PLC0415
        from ciris_harness import card_plan as cp  # noqa: PLC0415
        j = cp.Journey(cfg=cfg)
        return cd.resolve(cd.parse_dial(doc, ov=j.ov), j)
    return plan


def plan(spec: dict, planner: Optional[Callable[[dict], object]] = None) -> ScenePlan:
    """The scene's plan: the dial's steps, cut into beats. SceneError names a beat the cards cannot give."""
    validate(spec)
    from ciris_harness import card_plan as cp  # noqa: PLC0415
    try:
        dp = (planner or card_planner())(dial_doc(spec))
    except cp.PlanError as e:
        raise SceneError(f"scene {spec.get('scene')}: the cards cannot plan its devices: {e}") from None
    steps = list(dp.steps)
    dests = {d: (b or {}).get("destination") for d, b in (spec.get("devices") or {}).items()}
    beats, cursor = [], 0

    def cut(b: dict, i: int) -> Beat:
        seg = steps[cursor:i + 1]
        return Beat(b["name"], "through" if "through" in b else "to", b["device"], b.get("through") or b.get("to"),
                    seg[0].n if seg else None, seg[-1].n if seg else None, len(seg))

    for b in spec.get("beats") or []:
        if "wait" in b:
            beats.append(Beat(b["name"], "wait", want=float(b["wait"])))
            continue
        d = b["device"]
        mine = [i for i, s in enumerate(steps) if s.device == d]
        if "through" in b:
            hits = [i for i in mine if steps[i].inst == b["through"]]
            later = [i for i in hits if i >= cursor]
            if not later:
                acts = sorted({steps[i].inst for i in mine if steps[i].inst})
                if hits:
                    raise SceneError(f"beat {b['name']}: {d}'s step on {b['through']!r} comes before the previous "
                                     "beat's cut; a scene does not reorder the cards")
                raise SceneError(f"beat {b['name']}: {b['through']!r} is not a step of {d}'s plan to {dests.get(d)} "
                                 f"(its steps act on {acts})")
            i = later[0]
        else:
            if b["to"] != dests.get(d):
                raise SceneError(f"beat {b['name']}: {d} is taken to {dests.get(d)!r}, not {b['to']!r}")
            ends = [i for i in mine if steps[i].kind != "signout"]
            if not ends or ends[-1] < cursor:
                raise SceneError(f"beat {b['name']}: {d}'s last step to {b['to']} comes before the previous beat's "
                                 "cut; a scene does not reorder the cards")
            i = ends[-1]
        beats.append(cut(b, i))
        cursor = i + 1
    from ciris_harness import stills  # noqa: PLC0415
    bad = stills.plan_problems(spec, steps)
    if bad:
        raise SceneError(f"scene {spec.get('scene')}: " + "; ".join(bad))
    rest = steps[cursor:]
    beats.append(Beat(END, "end", None, None, rest[0].n if rest else None, rest[-1].n if rest else None, len(rest)))
    return ScenePlan(spec["scene"], dict(getattr(dp, "devices", {}) or {}), steps, beats, dict(spec.get("pace") or {}),
                     dict(getattr(dp, "texts", {}) or {}))


def fit_problems(sp: ScenePlan, minutes: int) -> list[str]:
    holds = sp.holds_s()
    if holds >= minutes * 60:
        return [f"scene {sp.scene}: its pace and waits alone hold {holds:.0f} s, not less than the mesh's "
                f"{minutes} min"]
    return []


def app_devices(spec: dict) -> list[str]:
    """The devices the beats drive (a wait drives none)."""
    return sorted({b["device"] for b in spec.get("beats") or [] if "device" in b})


# ─── media ───────────────────────────────────────────────────────────────────

def _fetch(url: str, limit: int) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "ciris-harness"})
    with urllib.request.urlopen(req, timeout=60) as r:  # noqa: S310 — https only, checked in validate
        data = r.read(limit + 1)
    return data


def fetch_media(spec: dict, out_dir: Path, fetch: Optional[Callable[[str, int], bytes]] = None) -> list[dict]:
    """Every media entry fetched into out_dir and its sha256 checked. Returns one row per entry with its status;
    a row that is not `pass` stops the scene (the caller makes it an error). A file already there with the right
    sha256 is kept, so a leg's fetch before the clock is not repeated by the scene."""
    fetch = fetch or _fetch
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    rows = []
    for m in spec.get("media") or []:
        p = out_dir / m["name"]
        row = {"name": m["name"], "url": m["url"], "sha256": m["sha256"], "path": str(p), "device": m.get("device")}
        if p.is_file() and hashlib.sha256(p.read_bytes()).hexdigest() == m["sha256"]:
            rows.append({**row, "status": "pass", "why": "already fetched, sha256 checked"})
            continue
        try:
            data = fetch(m["url"], MEDIA_MAX_BYTES)
        except Exception as e:  # noqa: BLE001 — named in the row
            rows.append({**row, "status": "error", "why": f"fetch failed: {type(e).__name__}: {e}"})
            continue
        if len(data) > MEDIA_MAX_BYTES:
            rows.append({**row, "status": "error", "why": f"larger than {MEDIA_MAX_BYTES} bytes"})
            continue
        got = hashlib.sha256(data).hexdigest()
        if got != m["sha256"]:
            rows.append({**row, "status": "error", "why": f"sha256 {got}, not the {m['sha256']} the spec names"})
            continue
        p.write_bytes(data)
        rows.append({**row, "status": "pass", "why": "", "bytes": len(data)})
    return rows


def hand_media(spec: dict, rows: list, screens: dict) -> list[dict]:
    """Each fetched entry with a `device` handed to that app through Screen.inject_file."""
    out = []
    by = {m["name"]: m for m in spec.get("media") or []}
    for r in rows:
        m = by[r["name"]]
        d = m.get("device")
        if not d or r["status"] != "pass":
            continue
        screen = screens.get(d)
        if screen is None:
            continue
        fn = getattr(screen, "inject_file", None)
        if not callable(fn):
            out.append({"name": r["name"], "device": d, "status": "unimplemented",
                        "why": f"device {d}'s Screen has no inject_file"})
            continue
        try:
            fn(r["name"], m.get("media_type", "application/octet-stream"), Path(r["path"]).read_bytes(),
               target=m.get("target", "files"))
            out.append({"name": r["name"], "device": d, "status": "pass", "why": ""})
        except Exception as e:  # noqa: BLE001
            out.append({"name": r["name"], "device": d, "status": "error", "why": f"{type(e).__name__}: {e}"})
    return out


# ─── running it ──────────────────────────────────────────────────────────────

class Director:
    """The scene's `after_step` hook: the pace, the beats' cuts, the waits, and the camera's and the recorder's own
    hooks. Holds are cut short at the mesh deadline (`deadline`, a monotonic time), never past it."""

    def __init__(self, sp: ScenePlan, timeline: cap.Timeline, hooks=(), sleep: Callable[[float], None] = time.sleep,
                 deadline: Optional[float] = None, now: Callable[[], float] = time.monotonic):
        self.sp, self.tl, self.hooks, self.sleep, self.deadline, self.now = sp, timeline, list(hooks), sleep, \
            deadline, now
        self.i = 0
        self.results: list[dict] = []
        self._t_beat = 0.0
        self._n = 0

    def _hold(self, s: float) -> None:
        if s <= 0:
            return
        if self.deadline is not None:
            s = min(s, max(0.0, self.deadline - self.now()))
        if s > 0:
            self.sleep(s)

    def _advance(self) -> None:
        """Run the waits at the cursor and pass over an empty beat, then mark the next beat's start."""
        while self.i < len(self.sp.beats):
            b = self.sp.beats[self.i]
            if b.kind == "wait":
                self.tl.mark(b.name, "beat", None, edge="start")
                self._hold(float(b.want))
                self.tl.mark(b.name, "beat", None, edge="end")
                self.results.append({"name": b.name, "kind": "wait", "verdict": "pass", "seconds": float(b.want),
                                     "steps": 0})
            elif not b.steps:
                self.results.append({"name": b.name, "kind": b.kind, "verdict": "pass", "seconds": 0, "steps": 0})
            else:
                self.tl.mark(b.name, "beat", b.device, edge="start")
                self._t_beat, self._n = self.tl.offset(), 0
                return
            self.i += 1

    def start(self) -> None:
        self._advance()

    def after_step(self, step) -> None:
        for h in self.hooks:
            h(step)
        self._n += 1
        if cap.held_after(step):            # never inside the app's own chain, which runs at its own speed
            self._hold(float(self.sp.pace.get("step_s", 0)))
        if self.i < len(self.sp.beats) and step.n == self.sp.beats[self.i].last:
            b = self.sp.beats[self.i]
            self.tl.mark(b.name, "beat", b.device, edge="end")
            self.results.append({"name": b.name, "kind": b.kind, "device": b.device, "want": b.want,
                                 "verdict": "pass", "steps": self._n,
                                 "seconds": round(self.tl.offset() - self._t_beat, 3)})
            self._hold(float(self.sp.pace.get("beat_s", 0)))
            self.i += 1
            self._advance()

    def finish(self, failure: Optional[str]) -> list[dict]:
        """Every beat not reached, as a fail naming the run's failure."""
        for b in self.sp.beats[self.i:]:
            self.results.append({"name": b.name, "kind": b.kind, "device": b.device, "want": b.want,
                                 "verdict": "fail", "steps": 0, "seconds": 0,
                                 "why": f"not reached: {failure or 'the run stopped'}"})
        self.i = len(self.sp.beats)
        return self.results


def run(sp: ScenePlan, spec: dict, executors: dict, screens: dict, out: Path, record_path: Path,
        media_dir: Path, capture_value: str = "stills", fetch=None, sleep=time.sleep, deadline: Optional[float] = None,
        recorder=None, only: Optional[str] = None, facts: Optional[dict] = None) -> dict:
    """Drive the scene. `executors` are card_coordinator executors per device; `screens` the Screens this process
    drives (stills, media, display names). Writes the record, the stills manifest and the cut list. `facts` is
    what the host said of each device before the plan (facts.for_devices); one that is an `error` drives nothing."""
    from ciris_harness import card_coordinator as cc  # noqa: PLC0415
    from ciris_harness import run_record as rr  # noqa: PLC0415
    from ciris_harness import run_spec  # noqa: PLC0415
    from ciris_harness import stills  # noqa: PLC0415
    rec = rr.Recorder("scene", {"scene": sp.scene, "spec": spec.get("scene")},
                      secrets=[str(v) for t in sp.texts.values() for v in rr.secret_texts(t)])
    rec.doc["plan"] = sp.as_dict()
    rec.doc["display_names_asked"] = run_spec.display_names(spec)
    tl = cap.Timeline()
    rows = fetch_media(spec, media_dir, fetch)
    rec.doc["media"] = rows
    rec.doc["facts"] = facts or {}
    bad = [r for r in rows if r["status"] != "pass"]
    from ciris_harness import facts as fx  # noqa: PLC0415
    fact_bad = fx.problems(facts or {})        # a host's `facts` part that broke: nothing is driven
    camera = None
    if "stills" in cap.parts(capture_value) and spec.get("stills"):
        names = {d: (b or {}).get("display_name") for d, b in (spec.get("devices") or {}).items()
                 if (b or {}).get("display_name")}
        wanted = [m for m in stills.moments(spec) if only is None or m.device == only]
        camera = stills.Camera(Path(out) / cap.STILLS_DIR, wanted, screens, display_names=names,
                               **stills.camera_settings(spec)) if wanted else None
    director = Director(sp, tl, hooks=[h for h in (camera.after_step if camera else None,
                                                   recorder.after_step if recorder else None) if h],
                        sleep=sleep, deadline=deadline)
    failure = None
    if bad or fact_bad:
        failure = "; ".join((["media: " + "; ".join(f"{r['name']}: {r['why']}" for r in bad)] if bad else [])
                            + [f"facts: {why}" for why in fact_bad])
        rec.doc["verdict"] = "error"
    else:
        rec.doc["display_names"] = cap.apply_display_names(spec, screens)
        rec.doc["media_handed"] = hand_media(spec, rows, screens)
        if recorder is not None:
            recorder.start(tl)
        director.start()
        rep = cc.Coordinator(executors).run(sp.steps, after_step=director.after_step)
        rec.doc["steps"], rec.doc["observations"] = rep.steps, rep.observations
        failure = None if rep.ok else rep.failure
        if recorder is not None:
            rec.doc["clips"] = recorder.stop(tl)
    rec.doc["beats"] = director.finish(failure)
    if camera is not None:
        for t in camera.finish():
            tl.mark(t["name"], "still", t["device"], status=t["status"])
    statuses = [("pass" if not failure else ("error" if bad or fact_bad else "fail"))]
    statuses += [v["status"] for v in (rec.doc.get("display_names") or {}).values()]
    statuses += [m["status"] for m in rec.doc.get("media_handed") or []]
    if rec.doc.get("clips"):
        statuses.append(rec.doc["clips"]["status"])
    verdict = stills.worst(statuses)
    rec.doc["verdict"] = verdict
    rec.verdict(verdict == "pass", failure or ("; ".join(
        f"{k}: {v['status']} ({v['why']})" for k, v in (rec.doc.get("display_names") or {}).items()
        if v["status"] != "pass") or None))
    rec.doc["cuts"] = tl.cuts
    tl.write(Path(out))
    path = rec.write(record_path)
    if camera is not None:
        camera.write_manifest(record_sha256=rr.sha256(path), run="scene")
    return rec.doc


# ─── the command line ────────────────────────────────────────────────────────

def main(argv: Optional[list] = None) -> int:
    from ciris_harness import harness_config as hc  # noqa: PLC0415
    from ciris_harness import run_spec  # noqa: PLC0415
    ap = argparse.ArgumentParser(prog="ciris-harness scene", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("action", choices=("plan", "run"))
    ap.add_argument("spec", help="the run spec (a path, or a name in the manifest's runs directory)")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--devices", help="devices.json, as `dial run` takes it (every device driven here)")
    ap.add_argument("--device", help="this app's device (a platform leg's); with --test-url")
    ap.add_argument("--test-url")
    ap.add_argument("--node-url")
    ap.add_argument("--run", default=None, help="the run id: each device's name and owner label is "
                    "qa-<run>-<platform>-<device>. Default: `scene` on CI or with --remote; off CI with every device "
                    "here, `scene-<8 hex>`, minted per run")
    ap.add_argument("--record", default="harness-records/scene.json")
    ap.add_argument("--capture-dir", default="capture")
    ap.add_argument("--capture", default="stills", choices=cap.VALUES)
    ap.add_argument("--media-dir", default="")
    ap.add_argument("--lenient", action="store_true")
    ap.add_argument("--deadline-s", type=float, default=None, help="seconds left on the mesh clock")
    ap.add_argument("--remote", default="", help="devices driven by workers on other runners (comma-separated)")
    ap.add_argument("--rendezvous", help="the mailbox: github:<repo>#<issue>, an http relay, or a directory")
    ap.add_argument("--token-env", help="the environment variable holding the mailbox's token")
    ap.add_argument("--hello-timeout", type=float, default=600.0)
    args = ap.parse_args(argv)
    from ciris_harness import card_plan as cp  # noqa: PLC0415
    from ciris_harness import facts as fx  # noqa: PLC0415
    from ciris_harness import first_run as fr  # noqa: PLC0415
    devices, screens, said = {}, {}, {}
    try:
        cfg = hc.current()
        spec = run_spec.load(run_spec.find(args.spec, cfg.runs, Path.cwd()))
        planned = spec
        if args.action == "run":
            # The apps are up: ask the host what is true of each device this process drives, before the plan
            # (facts.py). A device a worker drives on another runner is `not read`, and the record says so.
            if args.devices:
                devices = json.loads(Path(args.devices).read_text(encoding="utf-8"))
            elif args.device and args.test_url:
                devices = {args.device: {"test_url": args.test_url, "node_url": args.node_url}}
            screens = {d: fr._screen(dv["test_url"]) for d, dv in devices.items()
                       if d in (spec.get("devices") or {}) and isinstance(dv, dict) and dv.get("test_url")}
            said = fr.device_facts(lambda: cp.Journey(cfg=cfg), dial_doc(spec)["devices"], screens)
            planned = {**spec, "devices": fx.under(spec.get("devices") or {}, said)}
        sp = plan(planned)
    except (run_spec.SpecError, SceneError, hc.HarnessError, cp.PlanError) as e:
        print(f"FAIL {e}", file=sys.stderr)
        return 1
    if args.action == "plan":
        print(json.dumps(sp.as_dict(), indent=1, sort_keys=True, default=str) if args.json else
              f"scene {sp.scene}: {len(sp.steps)} steps, {len(sp.beats)} beats, holds {sp.holds_s()} s\n"
              + "\n".join(sp.lines()))
        return 0
    from ciris_harness import card_coordinator as cc  # noqa: PLC0415
    from ciris_harness import card_drive as dr  # noqa: PLC0415
    if not devices:
        print("FAIL scene run needs --devices, or --device with --test-url", file=sys.stderr)
        return 1
    remote = [d for d in args.remote.split(",") if d]
    args.run = fr.default_run("scene", args.run, bool(remote))
    print(f"scene run: run id {args.run} (each device is qa-{args.run}-<platform>-<device>)")
    if remote and not args.rendezvous:
        print("FAIL --remote devices need --rendezvous (their workers' mailbox)", file=sys.stderr)
        return 1
    driven = set(app_devices(spec))
    if not driven <= set(devices) | set(remote):
        print(f"FAIL the beats drive {sorted(driven)} and this process is given {sorted(devices)}"
              + (f" and remote {remote}" if remote else ""), file=sys.stderr)
        return 1
    ex, screens = {}, dict(screens)
    for d in sp.devices or devices:
        dv = devices.get(d) or {}
        if not dv.get("test_url"):
            continue
        drv = screens.get(d) or fr._screen(dv["test_url"])
        screens[d] = drv
        ex[d] = cc.LocalExecutor(dr.DeviceDriver(drv, name=d, strict=not args.lenient, texts=sp.texts.get(d, {}),
                                                 navigate=fr._navigator(), run=args.run, node_url=dv.get("node_url"),
                                                 node=fr._node_reader()))
    if remote:
        rv = fr._rendezvous(args)
        for d in remote:
            ex[d] = cc.RemoteExecutor(rv, args.run, d)
    deadline = time.monotonic() + args.deadline_s if args.deadline_s else None
    media = Path(args.media_dir) if args.media_dir else Path(args.capture_dir) / "media"
    recorder = None
    if "clips" in cap.parts(args.capture):
        recorder = cap.Clips(Path(args.capture_dir) / cap.CLIPS_DIR, screens, spec,
                             limit_s=args.deadline_s if args.deadline_s else 3600.0)
    doc = run(sp, spec, ex, screens, Path(args.capture_dir), Path(args.record), media, args.capture,
              deadline=deadline, recorder=recorder, only=args.device, facts=said)
    print(f"{doc['verdict'].upper()} scene {sp.scene}" + (f": {doc['failure']}" if doc.get("failure") else ""))
    return 0 if doc["verdict"] in ("pass", "unimplemented") else 1


if __name__ == "__main__":
    raise SystemExit(main())
