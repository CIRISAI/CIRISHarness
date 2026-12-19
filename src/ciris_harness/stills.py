"""Stills at named moments (capture C1, H20): a run spec names the moments, the driver photographs each one when
its step has run, and a manifest beside the run record lists every still with its sha256.

    # in the run spec (run_spec.py)
    stills:
      - {name: code_shown, device: a, after: 7, caption: "the code on her screen"}
      - {name: sent, device: a, after: CSD-093.send}                   # after the first step on that act
      - {name: match, device: a, after: {act: CSD-093.send, answered: true, answer: join}}  # the node's answer to it
      - {name: done, device: a}                      # after: end (the device's last step)

    ciris-harness run new_id --spec runs/stills.yaml --record out/run.json ...   # stills in out/run.stills/

THE SEAM IS THE EXISTING ONE. A still is taken through the device's `Screen` (harness_ports): an automation server
that offers `screenshot(path)` (CIRISClient's desktop `POST /screenshot`, which reads the app's own skia layer)
writes the PNG itself. A host may instead register a `still` part (`harness_ports.register(still=...)`, a callable
(device, Screen, path) -> bool), which is where `adb exec-out screencap` and `simctl io screenshot` belong once the
platform lift (H11) brings them into the engine. A device with neither is `unimplemented`, by name; a capture that
writes nothing is an `error`; a moment whose step never ran is an `error`. Nothing is silently missing.

THE MANIFEST (`<record>.stills/manifest.json`): every moment with its name, device, the step it followed, the file,
its sha256, its status and why, the caption, and the device's display name as the run spec set it (applied in the
app later; run_spec.display_names says why not yet). Stills are stored as `<moment>/<device>.png`.

THE NOISE FLOOR (CIRISHarness#28). A screen that is not still (a blinking caret, a running animation) makes two
pictures of the same thing differ. So each still is taken `stills_floor.frames` times (default 2, `interval_s` 0.4
apart; `frames: 1` turns it off). The first frame is the still. The later ones are kept beside it
(`<moment>/<device>.frame2.png`) and listed with their sha256 under `frames`. The moment's `floor` is the largest
share of pixels by which a later frame differs from the still: 0.0 when every frame has the still's hash, a figure
when an image library (Pillow) can be imported where the still is taken, else null with `floor_why`. `ab compare`
and `capture sheet` compute it again from the frames (`floor_of`), where Pillow is. A later frame that cannot be
taken leaves the still as it is and the floor null, saying why. What a floor from two frames 0.4 s apart does not
catch is in docs/capture-and-ab.md.

MASKS. A still may name up to MASK_MAX rectangles, `mask: [{x, y, w, h, why}]`, in fractions of the image. They are
left out of every pixel figure (`pixel_difference`), the floor's and an A/B comparison's, and the manifest carries
them so a page can show what was not compared.

AFTER THE NODE'S ANSWER (CIRISHarness#82). An act names the first step on it: a press or a confirm, which does not
settle, so a still named by it is taken before the node answers. `after: {act: X, answered: true}` names the moment
the screen shows the node's answer to X instead: on the still's device, the first step after the first step on X
that is a node's answer (`kind: answer`) and that settles (the run checks the screen before it goes on). `answer:
<member>` narrows it to the answer of that read or write (`join`, not the `send` write's own answer). Like an act,
it is taken at the same moment in two plans of different lengths. `answered_step` finds it in a plan, and
`plan_problems` refuses a scene whose plan has no such answer, before any node starts (scene.plan).

A MASK BY TEST TAG (CIRISHarness#83). Data that differs by design (a key id each run mints, a message's timestamp)
moves with the layout, so a fixed rectangle is fragile. A mask may instead be `{tag, why}`: an element's test tag,
or a prefix ending in `*` (`message_time_*`, every message's). It is resolved when the still is taken, after the
still's first frame and before the later ones: the host's `locate` part, `(device, Screen, tag) -> [{x, y, w, h}]`
in fractions of the still, when it registers one; else every element of `Screen.tree()` with that tag that carries
`x`, `y`, `width` and `height` in the still's own pixels (the PNG's size). Each element found is one rectangle in
the manifest's `mask` (with its `tag`), so the floor, `ab compare` and the page treat it as any other. `mask_tags`
says, per tag, how it was resolved and how many it found, or why none (no such element, no bounds, a part that
broke): a tag that finds nothing masks nothing, and the manifest says so.

THE MINIMUM FLOOR (CIRISHarness#83). On a settled screen two frames are identical and the floor is 0, so any
difference at all read as beyond it. `stills_floor.minimum` (a share of pixels, default FLOOR_MINIMUM) is written
into the manifest (`floor_minimum`, `floor_minimum_from`: `spec` or `default`), and `ab compare` reads a difference
against it as well as against the measured floor (ab.NOISE_RULE). The run spec's `data_seeded` (the data the host
gives fixed values in test mode: `clock`, `key_ids`) is written into the manifest as declared, so a page tells a
seeded run from one whose data differs every run. The engine does not check the claim.

SETTLING (CIRISHarness#81). A step returns when it has run, and a still taken then can catch the screen leaving
(CIRISClient's `done`: the start-up screen mid-way, its second frame already the next screen, a floor of 1.0). So
before the frames the camera reads the screen until two reads `stills_settle.interval_s` apart are the same file
(default 0.25 s), or until `within_s` (default 3 s; 0 turns it off), and then takes the still. The manifest's
`settle` says whether the screen settled, how long it waited and how many reads it took. A still is taken either
way; one whose screen had not settled says so in `floor_why`, because its floor measures a screen in motion, not
noise. A Camera made without the run spec's settings does not wait (`settle_within_s=0`).

THE STATUS BAR (CIRISHarness#81). A phone's status bar draws a clock and icons that differ whenever two runs are
not in the same minute. On a device whose platform is `android` or `ios` (the run spec's `platform`, else
`HARNESS_PLATFORM` on a leg) each still gets a mask over the top STATUS_BAR share of the image, by default
(`stills_status_bar: masked`). `host` says the host puts the status bar in demo mode itself (its `quiet` part:
`settings put global sysui_demo_allowed 1` and the `com.android.systemui.demo` broadcasts, or `simctl status_bar
override`), so the engine masks nothing; `none` compares it as drawn. The manifest says which, per still
(`status_bar`) and for the run.

QUIET. A host may register a `quiet` part, `quiet(device, Screen) -> restore` (a callable, a context manager, or
None): called before a still's frames and undone after them. It is where an app in test mode freezes its animations
and hides its caret. The manifest's `quiet` is `absent` (no part), `applied`, `error` (with `quiet_why`; the still
is taken all the same), or `not called` (the device is not driven by this process).
"""

from __future__ import annotations

import hashlib
import importlib
import json
import math
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from ciris_harness import harness_ports as ports

MANIFEST = "manifest.json"
#: The frames of one still: how many, and the seconds between them (the run spec's `stills_floor`).
FLOOR_DEFAULT = {"frames": 2, "interval_s": 0.4}
FLOOR_FRAMES_MAX = 4
FLOOR_INTERVAL_MAX_S = 2.0
#: The least noise floor `ab compare` reads a difference against, a share of pixels (`stills_floor.minimum`). 0.25%:
#: CIRISClient's A/A pairs on Linux and Android (its docs/ux-baseline/noise.md, CIRISHarness#83), where with the data
#: masked the differences left were a few pixels of anti-aliasing, and unmasked data was 0.03 to 0.39% a moment.
FLOOR_MINIMUM = 0.0025
#: The members of `stills_floor`.
FLOOR_KEYS = ("frames", "interval_s", "minimum")
#: Before a still's frames: read the screen until two reads `interval_s` apart are equal, for at most `within_s`.
SETTLE_DEFAULT = {"interval_s": 0.25, "within_s": 3.0}
SETTLE_INTERVAL_RANGE = (0.05, 2.0)
SETTLE_WITHIN_MAX_S = 30.0
#: The share of the image's height a phone's status bar takes, masked on every still of such a device by default.
#: Android: CIRISClient's emulator stills, y 0 to 0.035 (its docs/ux-baseline/noise.md). iOS: not measured; a
#: simulator's status bar with a notch or island is about 54 to 59 pt of 852, so 0.07 covers it.
STATUS_BAR = {"android": 0.035, "ios": 0.07}
STATUS_BAR_VALUES = ("masked", "host", "none")
#: A mask by test tag: `{tag, why}`; a tag ending in `*` is a prefix.
TAG_MASK_KEYS = ("tag", "why")
#: The most rectangles the tags of one still resolve to; past it the rest are not masked, and `mask_tags` says so.
TAG_RECTS_MAX = 64
#: The most names `data_seeded` may give.
SEEDED_MAX = 16
#: The most rectangles one still may mask.
MASK_MAX = 8
MASK_KEYS = ("x", "y", "w", "h", "why")
NO_SECOND_FRAME = "no second frame"
NO_IMAGE_LIB = "no image library (Pillow) could be imported where the comparison ran"


@dataclass(frozen=True)
class Moment:
    name: str
    device: str
    after: object = "end"        # a step number, an act, {act, answered: true[, answer]}, or "end"
    caption: str = ""
    mask: tuple = ()             # rectangles left out of every pixel figure: {x, y, w, h, why}


def after_matches(after, step) -> bool:
    """Is `step` the one a still `after:` names? A number: the step of that number. An act (`send`, or
    `CSD-091.send`): a step on that instance (of that card), or the node's answer to that read or write
    (`CSD-091.room`: the room answered). The camera takes a moment once, at the first match."""
    if isinstance(after, bool) or after == "end":
        return False
    if isinstance(after, int):
        return getattr(step, "n", None) == after
    card, _, act = str(after).rpartition(".")
    named = getattr(step, "inst", None) == act or (getattr(step, "kind", None) == "answer"
                                                   and getattr(step, "member", None) == act)
    return named and (not card or getattr(step, "card", None) == card)


def answered_form(after) -> bool:
    """Is `after` the form that names the node's answer to an act (`{act, answered: true[, answer]}`)?"""
    return isinstance(after, dict)


def is_answer(after: dict, step) -> bool:
    """Is `step` the node's answer an answered form waits for: an answer (of the named member, when it names one)
    that settles. Asked only of a step after the first step on the form's act, on the still's device."""
    return (getattr(step, "kind", None) == "answer" and bool(getattr(step, "settle", False))
            and (not after.get("answer") or getattr(step, "member", None) == after["answer"]))


def describe(after) -> str:
    """`after:` as a reason names it."""
    if answered_form(after):
        return (f"the node's settled answer{' to ' + after['answer'] if after.get('answer') else ''} after act "
                f"{after['act']}")
    return f"step {after}" if isinstance(after, int) else f"act {after}"


def answered_step(after: dict, steps) -> tuple[Optional[int], str]:
    """(the step number an answered form names in one device's steps, why None): the first settled answer (of the
    member, when named) after the first step on the act."""
    steps = list(steps)
    acted = next((i for i, s in enumerate(steps) if after_matches(after["act"], s)), None)
    if acted is None:
        return None, f"no step on act {after['act']}"
    hit = next((s for s in steps[acted + 1:] if is_answer(after, s)), None)
    if hit is not None:
        return hit.n, ""
    seen = [f"{s.n} {getattr(s, 'member', None)}{'' if getattr(s, 'settle', False) else ' (does not settle)'}"
            for s in steps[acted + 1:] if getattr(s, "kind", None) == "answer"]
    return None, (f"no settled answer{' to ' + after['answer'] if after.get('answer') else ''} follows act "
                  f"{after['act']} (step {steps[acted].n}); the answers after it: " + (", ".join(seen) or "none"))


def plan_problems(spec: dict, steps, default: Optional[str] = None) -> list[str]:
    """Each still named by the node's answer to an act whose device's plan has no such answer, by name. `default`
    is the device of a step whose `device` is None (a single-device run)."""
    out = []
    for m in moments(spec):
        if not answered_form(m.after):
            continue
        n, why = answered_step(m.after, [s for s in steps if (getattr(s, "device", None) or default) == m.device])
        if n is None:
            out.append(f"still {m.name}: {why} in device {m.device}'s plan")
    return out


def moments(spec: dict) -> list[Moment]:
    """The run spec's `stills` (already validated by run_spec.validate)."""
    return [Moment(s["name"], s["device"], s.get("after", "end"), s.get("caption", ""),
                   tuple(dict(m) for m in s.get("mask") or ())) for s in spec.get("stills") or []]


def floor_settings(spec: Optional[dict]) -> dict:
    """The run spec's `stills_floor` over the defaults: {frames, interval_s} (validated by run_spec.validate)."""
    given = (spec or {}).get("stills_floor") or {}
    return {**FLOOR_DEFAULT, **{k: v for k, v in given.items() if k in FLOOR_DEFAULT}}


def floor_minimum(spec: Optional[dict]) -> tuple[float, str]:
    """(the minimum floor, where it came from: `spec` or `default`)."""
    given = (spec or {}).get("stills_floor") or {}
    return (float(given["minimum"]), "spec") if "minimum" in given else (FLOOR_MINIMUM, "default")


def settle_settings(spec: Optional[dict]) -> dict:
    """The run spec's `stills_settle` over the defaults: {interval_s, within_s}."""
    return {**SETTLE_DEFAULT, **((spec or {}).get("stills_settle") or {})}


def platforms(spec: Optional[dict], env: Optional[dict] = None) -> dict:
    """device -> its platform: the run spec's `platform`, else the leg's (`HARNESS_PLATFORM`), else None."""
    import os  # noqa: PLC0415
    leg = ((os.environ if env is None else env).get("HARNESS_PLATFORM") or "").strip().lower() or None
    return {d: (b or {}).get("platform") or leg for d, b in ((spec or {}).get("devices") or {}).items()}


def camera_settings(spec: Optional[dict], env: Optional[dict] = None) -> dict:
    """What a Camera takes from the run spec: the frames, the minimum floor, the data it says is seeded, how long
    to wait for the screen to settle, and each device's platform and what to do with a phone's status bar."""
    minimum, source = floor_minimum(spec)
    settle = settle_settings(spec)
    return {**floor_settings(spec), "minimum": minimum, "minimum_from": source,
            "seeded": list((spec or {}).get("data_seeded") or []),
            "settle_interval_s": settle["interval_s"], "settle_within_s": settle["within_s"],
            "platforms": platforms(spec, env), "status_bar": (spec or {}).get("stills_status_bar", "masked")}


def status_bar_mask(platform: Optional[str], setting: str) -> tuple[list, str]:
    """(the masks a still of a device on `platform` gets for its status bar, the manifest's `status_bar`)."""
    if platform not in STATUS_BAR:
        return [], "no status bar"
    if setting != "masked":
        return [], setting
    return [{"x": 0, "y": 0, "w": 1, "h": STATUS_BAR[platform], "status_bar": platform,
             "why": f"the {platform} status bar (masked by default: its clock and icons change between runs)"}], setting


# ─── pixel figures: the share of pixels that differ, outside the masks ───────

def image_lib():
    """Pillow, when it can be imported (optional; never a dependency of this package)."""
    try:
        img, chops = importlib.import_module("PIL.Image"), importlib.import_module("PIL.ImageChops")
        return img, chops, f"Pillow {getattr(importlib.import_module('PIL'), '__version__', '?')}"
    except Exception:  # noqa: BLE001 — absent or broken, either way there is no figure
        return None


def mask_boxes(mask, width: int, height: int) -> list[tuple]:
    """Each mask as a pixel box (left, top, right, bottom), rounded outward: a pixel a mask touches is masked."""
    out = []
    for m in mask or ():
        box = (max(0, math.floor(round(m["x"] * width, 6))), max(0, math.floor(round(m["y"] * height, 6))),
               min(width, math.ceil(round((m["x"] + m["w"]) * width, 6))),
               min(height, math.ceil(round((m["y"] + m["h"]) * height, 6))))
        if box[2] > box[0] and box[3] > box[1]:
            out.append(box)
    return out


def boxes_area(boxes: list) -> int:
    """The pixels the boxes cover together; a pixel under two boxes counts once."""
    xs = sorted({v for b in boxes for v in (b[0], b[2])})
    ys = sorted({v for b in boxes for v in (b[1], b[3])})
    return sum((x1 - x0) * (y1 - y0) for x0, x1 in zip(xs, xs[1:]) for y0, y1 in zip(ys, ys[1:])
               if any(b[0] <= x0 and x1 <= b[2] and b[1] <= y0 and y1 <= b[3] for b in boxes))


def pixel_difference(a: Path, b: Path, lib=None, mask=()) -> tuple[Optional[float], str]:
    """(share of the compared pixels that differ in any channel, 0..1, or None; why None). The compared pixels are
    those outside `mask`."""
    lib = lib if lib is not None else image_lib()
    if not lib:
        return None, NO_IMAGE_LIB
    img, chops, _ = lib
    try:
        ia, ib = img.open(a).convert("RGBA"), img.open(b).convert("RGBA")
    except Exception as e:  # noqa: BLE001
        return None, f"a still could not be decoded ({type(e).__name__}: {e})"
    if ia.size != ib.size:
        return None, f"the stills are different sizes ({ia.size[0]}x{ia.size[1]} and {ib.size[0]}x{ib.size[1]})"
    diff = chops.difference(ia, ib).convert("L")
    boxes = mask_boxes(mask, ia.size[0], ia.size[1])
    for box in boxes:
        diff.paste(0, box)
    total = ia.size[0] * ia.size[1]
    compared = total - boxes_area(boxes)
    if total and not compared:
        return None, "the masks cover the whole still"
    return (round((total - diff.histogram()[0]) / compared, 6) if total else 0.0), ""


def percent(share: float) -> str:
    """A share as a page prints it: two decimals, and a share too small for them is not printed as zero."""
    return "<0.01%" if 0 < share < 0.00005 else f"{share * 100:.2f}%"


def floor_of(entry: dict, stills_root: Path, lib=None) -> tuple[Optional[float], str]:
    """(a manifest entry's noise floor, why None): the largest share of pixels by which a later frame differs from
    the still, outside the entry's masks. A manifest written before there were frames has `no second frame`."""
    frames = entry.get("frames")
    if not frames:
        return None, (entry.get("floor_why") if frames is not None else "") or NO_SECOND_FRAME
    if not entry.get("path"):
        return None, "the still was not taken"
    worst_share = 0.0
    for f in frames:
        if f.get("sha256") == entry.get("sha256"):
            continue
        share, why = pixel_difference(Path(stills_root) / entry["path"], Path(stills_root) / f["path"], lib,
                                      entry.get("mask") or ())
        if share is None:
            return None, why
        worst_share = max(worst_share, share)
    return worst_share, ""


def png_size(path: Path) -> Optional[tuple[int, int]]:
    """(width, height) from a PNG's header, without an image library; None when it is not a PNG."""
    try:
        with open(path, "rb") as f:
            head = f.read(24)
    except OSError:
        return None
    if len(head) < 24 or head[:8] != b"\x89PNG\r\n\x1a\n" or head[12:16] != b"IHDR":
        return None
    return int.from_bytes(head[16:20], "big"), int.from_bytes(head[20:24], "big")


def tag_matches(pattern: str, tag) -> bool:
    """A mask's tag against an element's: equal, or a prefix when the pattern ends in `*`."""
    tag = str(tag or "")
    return tag.startswith(pattern[:-1]) if pattern.endswith("*") else tag == pattern


def _fraction_box(box) -> Optional[dict]:
    """{x, y, w, h} in fractions, clipped to the image; None when nothing of it is on the image."""
    try:
        x, y, w, h = (float(box[k]) for k in ("x", "y", "w", "h"))
    except (KeyError, TypeError, ValueError):
        return None
    x0, y0, x1, y1 = max(0.0, x), max(0.0, y), min(1.0, x + w), min(1.0, y + h)
    if x1 <= x0 or y1 <= y0:
        return None
    return {"x": round(x0, 6), "y": round(y0, 6), "w": round(x1 - x0, 6), "h": round(y1 - y0, 6)}


def locate_tag(device: str, screen, tag: str, size: Optional[tuple], locate: Optional[Callable] = None
               ) -> tuple[list, str, str]:
    """(rectangles {x, y, w, h} in fractions, how: `host` or `tree`, why none) for a mask's tag on this still.
    Never raises: a part or a tree that breaks is written down, and the tag masks nothing."""
    try:
        part = locate or ports.host().locate
        if part is not None:
            out = [b for b in (_fraction_box(x) for x in (part(device, screen, tag) or [])) if b]
            return out, "host", "" if out else "the host's `locate` part found none on the still"
        if screen is None:
            return [], "tree", f"device {device} is not driven by this process"
        if not size:
            return [], "tree", "the still's size could not be read (not a PNG)"
        found = [e for e in screen.tree() if tag_matches(tag, getattr(e, "test_tag", None))]
        if not found:
            return [], "tree", "no element with that tag was drawn"
        out, bare = [], 0
        for e in found:
            try:
                px = {k: float(getattr(e, k)) for k in ("x", "y", "width", "height")}
            except (AttributeError, TypeError, ValueError):
                bare += 1
                continue
            b = _fraction_box({"x": px["x"] / size[0], "y": px["y"] / size[1], "w": px["width"] / size[0],
                               "h": px["height"] / size[1]})
            if b:
                out.append(b)
        why = "" if out else (f"{len(found)} element(s) with that tag, and none carries x, y, width and height"
                              if bare == len(found) else f"{len(found)} element(s) with that tag, none on the still")
        return out, "tree", why
    except Exception as e:  # noqa: BLE001 — a mask that cannot be resolved costs the mask, never the still
        return [], "error", f"{type(e).__name__}: {e}"


def stills_dir(record_path: Path | str) -> Path:
    """Beside the run record: `run.json` -> `run.stills/`."""
    p = Path(record_path)
    return p.with_name(p.stem + ".stills")


class Camera:
    """Takes the run's stills. `screens` maps a device to its Screen; `default` is the device a single-device run's
    steps belong to (their `device` is None)."""

    def __init__(self, out_dir: Path, wanted: list[Moment], screens: dict, default: Optional[str] = None,
                 display_names: Optional[dict] = None, still: Optional[Callable] = None,
                 frames: int = FLOOR_DEFAULT["frames"], interval_s: float = FLOOR_DEFAULT["interval_s"],
                 quiet: Optional[Callable] = None, sleep: Callable = time.sleep, lib=None,
                 minimum: float = FLOOR_MINIMUM, minimum_from: str = "default", seeded=(),
                 locate: Optional[Callable] = None, settle_interval_s: float = SETTLE_DEFAULT["interval_s"],
                 settle_within_s: float = 0.0, platforms: Optional[dict] = None, status_bar: str = "masked",
                 clock: Callable = time.monotonic):
        self.out, self.wanted, self.screens, self.default = Path(out_dir), list(wanted), dict(screens), default
        self.display_names = display_names or {}
        self._still, self._quiet, self._sleep, self._lib = still, quiet, sleep, lib
        self.frames, self.interval_s = int(frames), float(interval_s)
        self.minimum, self.minimum_from, self.seeded = float(minimum), minimum_from, list(seeded or ())
        self._locate, self._clock = locate, clock
        self.settle_interval_s, self.settle_within_s = float(settle_interval_s), float(settle_within_s)
        self.platforms, self.status_bar = dict(platforms or {}), status_bar
        self.taken: list[dict] = []
        self.last: dict[str, int] = {}
        self._done: set = set()
        self._acted: set = set()     # answered forms whose act has run: (name, device)

    def _capture(self, device: str, path: Path) -> tuple[str, str]:
        """(status, why) of one capture through the seam."""
        screen = self.screens.get(device)
        if screen is None:
            return "unimplemented", (f"device {device} is not driven by this process (a remote worker's stills are "
                                     "its own, not built yet)")
        try:
            if callable(getattr(screen, "screenshot", None)):
                ok = screen.screenshot(str(path))
                how = "the device's Screen.screenshot"
            else:
                still = self._still or ports.host().still
                if still is None:
                    return "unimplemented", (f"device {device}'s Screen has no screenshot and the host registers no "
                                             "`still` part (mobile capture comes with the platform lift, H11)")
                ok = still(device, screen, str(path))
                how = "the host's `still` part"
        except Exception as e:  # noqa: BLE001 — the manifest says what broke; the run is not stopped by a photo
            return "error", f"{type(e).__name__}: {e}"
        if not ok:
            return "error", f"{how} declined"
        if not path.is_file() or path.stat().st_size == 0:
            return "error", f"{how} answered, and no file was written at {path}"
        return "pass", ""

    def _quieten(self, device: str) -> tuple[str, str, Optional[Callable]]:
        """(the manifest's `quiet`, why, the undo) from the host's `quiet` part. Never raises: a quiet hook that
        breaks is written down, and the still is taken."""
        try:
            part = self._quiet or ports.host().quiet
            if part is None:
                return "absent", "", None
            if self.screens.get(device) is None:
                return "not called", f"device {device} is not driven by this process", None
            restore = part(device, self.screens[device])
            if restore is None:
                return "applied", "", None
            if hasattr(restore, "__enter__") and hasattr(restore, "__exit__"):
                restore.__enter__()
                return "applied", "", lambda: restore.__exit__(None, None, None)
            if callable(restore):
                return "applied", "", restore
            return "error", (f"the host's `quiet` part returned {restore!r}, which is neither a callable, a context "
                             "manager nor None; nothing was undone"), None
        except Exception as e:  # noqa: BLE001 — the manifest says what broke; a quiet hook never costs a still
            return "error", f"{type(e).__name__}: {e}", None

    def _masks(self, m: Moment, path: Path) -> tuple[list, list]:
        """(the still's masks as rectangles, `mask_tags`): the spec's rectangles as they are, and each tag resolved
        on this still (locate_tag)."""
        rects = status_bar_mask(self.platforms.get(m.device), self.status_bar)[0]
        rects += [dict(x) for x in m.mask if "tag" not in x]
        tags = [x for x in m.mask if "tag" in x]
        if not tags:
            return rects, []
        size, report, budget = png_size(path), [], TAG_RECTS_MAX
        for t in tags:
            found, how, why = locate_tag(m.device, self.screens.get(m.device), t["tag"], size, self._locate)
            kept = found[:budget]
            budget -= len(kept)
            if len(kept) < len(found):
                why = f"{len(found) - len(kept)} of {len(found)} not masked: past {TAG_RECTS_MAX} for one still"
            rects += [{**b, "why": t["why"], "tag": t["tag"]} for b in kept]
            report.append({"tag": t["tag"], "why": t["why"], "how": how, "found": len(kept), "why_none": why})
        return rects, report

    def _settle(self, device: str, path: Path) -> dict:
        """Read the screen until two reads `settle_interval_s` apart are the same file, or `settle_within_s` has
        passed: the manifest's `settle`. Never fails a still: a read that is not taken is written down."""
        within = self.settle_within_s
        if within <= 0:
            return {"settled": None, "waited_s": 0.0, "reads": 0, "why": "not asked (stills_settle.within_s: 0)"}
        probe = path.with_name(f"{device}.settle.png")
        start, reads, last = self._clock(), 0, None
        try:
            while True:
                status, why = self._capture(device, probe)
                reads += 1
                waited = round(self._clock() - start, 3)
                if status != "pass":
                    return {"settled": None, "waited_s": waited, "reads": reads,
                            "why": f"read {reads} of the screen was not taken: {status} ({why})"}
                digest = hashlib.sha256(probe.read_bytes()).hexdigest()
                if digest == last:
                    return {"settled": True, "waited_s": waited, "reads": reads, "why": ""}
                if waited >= within:
                    return {"settled": False, "waited_s": waited, "reads": reads,
                            "why": f"the screen still changed after {within:g} s"}
                last = digest
                self._sleep(self.settle_interval_s)
        finally:
            probe.unlink(missing_ok=True)

    def _later_frames(self, m: Moment, path: Path) -> tuple[list, str]:
        """(the frames after the still, each {path, sha256}; why there are none). All of them or none: a floor
        from fewer frames than were asked for would read as a quieter screen than was measured."""
        if self.frames < 2:
            return [], "one frame per still (stills_floor.frames: 1)"
        out = []
        for i in range(2, self.frames + 1):
            self._sleep(self.interval_s)
            f = path.with_name(f"{m.device}.frame{i}.png")
            status, why = self._capture(m.device, f)
            if status != "pass":
                for taken in out:
                    (self.out / taken["path"]).unlink(missing_ok=True)
                f.unlink(missing_ok=True)
                return [], f"frame {i} was not taken: {status} ({why})"
            out.append({"path": f.relative_to(self.out).as_posix(),
                        "sha256": hashlib.sha256(f.read_bytes()).hexdigest()})
        return out, ""

    def take(self, m: Moment, step: Optional[int]) -> dict:
        path = self.out / m.name / f"{m.device}.png"
        path.parent.mkdir(parents=True, exist_ok=True)
        quiet, quiet_why, undo = self._quieten(m.device)
        mask, mask_tags = [dict(x) for x in m.mask if "tag" not in x], []
        settle = None
        try:
            settle = self._settle(m.device, path)
            status, why = self._capture(m.device, path)
            if status == "pass":
                mask, mask_tags = self._masks(m, path)
            frames, floor_why = self._later_frames(m, path) if status == "pass" else ([], "the still was not taken")
        finally:
            if undo is not None:
                try:
                    undo()
                except Exception as e:  # noqa: BLE001 — written down; the still is already taken
                    quiet, quiet_why = "error", f"undoing it: {type(e).__name__}: {e}"
        entry = {"name": m.name, "device": m.device, "step": step, "after": m.after, "caption": m.caption,
                 "path": path.relative_to(self.out).as_posix() if status == "pass" else None,
                 "sha256": hashlib.sha256(path.read_bytes()).hexdigest() if status == "pass" else None,
                 "status": status, "why": why, "taken": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                 "mask": mask, "frames": frames, "floor": None, "floor_why": floor_why,
                 "quiet": quiet, "quiet_why": quiet_why}
        if mask_tags:
            entry["mask_tags"] = mask_tags
        entry["settle"] = settle
        entry["status_bar"] = status_bar_mask(self.platforms.get(m.device), self.status_bar)[1]
        if frames:
            entry["floor"], entry["floor_why"] = floor_of(entry, self.out, self._lib)
            if entry["floor"] is None and entry["floor_why"] == NO_IMAGE_LIB:
                entry["floor_why"] = ("the frames differ, and no image library (Pillow) could be imported where the "
                                      "still was taken; `ab compare` and `capture sheet` compute it where one is")
            if (settle or {}).get("settled") is False and entry["floor"] != 0:
                entry["floor_why"] = (f"the screen had not settled ({settle['why']}): the floor measures a screen "
                                      "in motion, not noise" + (f"; {entry['floor_why']}" if entry["floor_why"]
                                                                else ""))
        if m.device in self.display_names:
            entry["display_name"] = self.display_names[m.device]
        self.taken.append(entry)
        self._done.add((m.name, m.device))
        return entry

    def after_step(self, step) -> None:
        """The driver's hook: called once each step has run (and settled, when the step settles)."""
        device = getattr(step, "device", None) or self.default
        n = getattr(step, "n", None)
        if device is None or n is None:
            return
        self.last[device] = n
        for m in self.wanted:
            key = (m.name, m.device)
            if key in self._done or m.device != device:
                continue
            if answered_form(m.after):
                if key in self._acted and is_answer(m.after, step):
                    self.take(m, n)
                elif after_matches(m.after["act"], step):
                    self._acted.add(key)
            elif after_matches(m.after, step):
                self.take(m, n)

    def finish(self) -> list[dict]:
        """At the end of the run: the `end` moments, and every moment whose step (or act) never ran, as an error."""
        for m in self.wanted:
            if (m.name, m.device) in self._done:
                continue
            if m.after == "end" and m.device in self.last:
                self.take(m, self.last[m.device])
            elif answered_form(m.after):
                self.skip(m, f"{describe(m.after)} never ran on device {m.device}" if (m.name, m.device) in
                          self._acted else f"no step on act {m.after['act']} ran on device {m.device}")
            else:
                self.skip(m, (f"step {m.after}" if isinstance(m.after, int) else f"no step on act {m.after}")
                          + f" never ran on device {m.device}" if m.after != "end"
                          else f"device {m.device} ran no step")
        return self.taken

    def skip(self, m: Moment, why: str) -> dict:
        """A moment that was not taken and never will be: in the manifest as an `error`, saying why."""
        entry = {"name": m.name, "device": m.device, "step": None, "after": m.after, "caption": m.caption,
                 "path": None, "sha256": None, "status": "error", "why": why,
                 "mask": [dict(x) for x in m.mask if "tag" not in x],
                 **({"display_name": self.display_names[m.device]} if m.device in self.display_names else {})}
        self.taken.append(entry)
        self._done.add((m.name, m.device))
        return entry

    def write_manifest(self, record_sha256: Optional[str] = None, run: Optional[str] = None) -> Path:
        self.out.mkdir(parents=True, exist_ok=True)
        doc = {"run": run, "record_sha256": record_sha256, "stills": self.taken,
               "status": worst([s["status"] for s in self.taken]), "floor_minimum": self.minimum,
               "floor_minimum_from": self.minimum_from, "data_seeded": self.seeded,
               "status_bar": self.status_bar, "settle": {"interval_s": self.settle_interval_s,
                                                         "within_s": self.settle_within_s}}
        p = self.out / MANIFEST
        p.write_text(json.dumps(doc, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        return p


def worst(statuses) -> str:
    s = set(statuses)
    return next((x for x in ("error", "fail", "unimplemented") if x in s), "pass")
