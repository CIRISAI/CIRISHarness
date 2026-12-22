"""Capture on a run: what the `capture` input asks for, which device of the run spec a platform leg's app is, and
what a leg reports about the stills its first run took.

    capture: none | stills | clips | marketing          # the workflow input (or the run spec's `capture:`)

WHAT EACH VALUE TAKES. `stills`: the run spec's `stills` (stills.py), on every platform leg, through the device's
`Screen.screenshot` or the host's `still` part. `clips`: a clip per device through the host's `record` part
(`Clips`, below), each verified against the window the engine timed (`probe_clip`, `clip_problem`); a run spec's
`pace: {step_s}` is held after each step the person takes in a filmed run (`Pace`, `held_after`). `marketing`: a scene (mode `scene`, scene.py) with its stills and its clips together; resolve
refuses it in any other mode. Every capture leaves, in the leg's capture directory, the cut list (`cuts.json`, and
`cuts.csv` for an editor) and a contact sheet (`contact.html`). Editing is not the harness's job.

WHICH DEVICE A LEG IS. A platform leg runs one app. The run spec's device for the leg is the one whose `platform`
is the leg's; a spec whose only device names no platform is that app on every leg. Two devices on one platform, or
none for a leg that was asked for, is refused in `resolve` by name, so a leg never guesses.

THE LEG'S ROW. After the first run, the leg reads the stills manifest the run wrote and adds a row `stills` to its
record: the manifest's status when the first run passed. When the first run went red, the moments it never reached
are a consequence of that, so the row is at worst `fail` and names how many moments were taken. A first run that
should have written a manifest and did not is an `error`, by name.
"""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import Callable, Optional

from ciris_harness import stills

#: The workflow input's values.
VALUES = ("none", "stills", "clips", "marketing")
#: What each value takes.
PARTS = {"none": frozenset(), "stills": frozenset({"stills"}), "clips": frozenset({"clips"}),
         "marketing": frozenset({"stills", "clips", "scene"})}
#: The modes a capture can be taken in on a leg: there are card steps to take it after.
CAPTURE_MODES = ("run", "scene")
STILLS_DIR = "stills"


class CaptureError(ValueError):
    """The capture cannot be planned; the message names what is wrong."""


def parts(value: str) -> frozenset:
    if value not in PARTS:
        raise CaptureError(f"capture is one of {list(VALUES)}, not {value!r}")
    return PARTS[value]


def leg_device(spec: Optional[dict], platform: str) -> tuple[Optional[str], str]:
    """(the spec's device this leg's app is, why none). A device whose `platform` is the leg's; else the spec's only
    device when it names no platform."""
    devices = (spec or {}).get("devices") or {}
    mine = [d for d, b in devices.items() if isinstance(b, dict) and b.get("platform") == platform]
    if len(mine) > 1:
        return None, f"devices {mine} are all on {platform}; a leg drives one app"
    if mine:
        return mine[0], ""
    free = [d for d, b in devices.items() if isinstance(b, dict) and not b.get("platform")]
    if len(devices) == 1 and free:
        return free[0], ""
    if not devices:
        return None, "the run spec names no devices"
    return None, f"no device of the run spec is on {platform} (devices: {sorted(devices)})"


def stills_problems(spec: Optional[dict], legs: list) -> list[str]:
    """Why the spec's stills cannot all be taken on these legs, each by name ([] when they can)."""
    spec = spec or {}
    if not spec.get("stills") and not spec.get("cycles"):     # a cycle's before and after are stills (cycles.py)
        return ["capture asks for stills and the run spec names none (`stills:`)"]
    out, by_leg = [], {}
    for p in legs:
        d, why = leg_device(spec, p)
        if d is None and why.startswith("devices "):
            out.append(f"leg {p}: {why}")
        by_leg[p] = d
    covered = {d for d in by_leg.values() if d}
    for i, s in enumerate(spec.get("stills") or []):
        if s["device"] not in covered:
            plat = ((spec.get("devices") or {}).get(s["device"]) or {}).get("platform")
            out.append(f"stills[{i}] ({s['name']}) is on device {s['device']}"
                       + (f" (platform {plat}), and the run has no {plat} leg" if plat else
                          ", which no leg of this run drives"))
    return out


def stills_row(manifest_path: Path, first_run_verdict: str) -> dict:
    """The leg record's `stills` row from the manifest the first run wrote."""
    if not manifest_path.is_file():
        return {"name": "stills", "verdict": "error", "seconds": 0,
                "detail": f"the first run wrote no stills manifest at {manifest_path}"}
    try:
        doc = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return {"name": "stills", "verdict": "error", "seconds": 0, "detail": f"the stills manifest is unreadable: {e}"}
    taken = doc.get("stills") or []
    ok = [s for s in taken if s.get("status") == "pass"]
    status = stills.worst([s.get("status") for s in taken]) if taken else "error"
    detail = f"{len(ok)} of {len(taken)} moment(s) taken"
    bad = [f"{s['name']}/{s['device']}: {s['status']} ({s.get('why')})" for s in taken if s.get("status") != "pass"]
    if bad:
        detail += "; " + "; ".join(bad)
    if first_run_verdict != "pass" and status != "pass":
        status = "fail" if status == "error" else status
        detail += f" (the first run ended {first_run_verdict}, so the moments after it stopped were never reached)"
    return {"name": "stills", "verdict": status, "seconds": 0, "detail": detail,
            "manifest": str(manifest_path), "taken": len(ok), "moments": len(taken)}


# ─── the timeline: named moments with offsets (the cut list) ─────────────────

CUTS = "cuts.json"


class Timeline:
    """Named moments of a run, each an offset in seconds from its start: a beat beginning or ending, a still taken,
    a clip starting. The cut list is this, written beside the stills (`cuts.json`)."""

    def __init__(self, now=None):
        import time as _t  # noqa: PLC0415
        self.now = now or _t.monotonic
        self.t0 = self.now()
        self.cuts: list[dict] = []

    def offset(self) -> float:
        return round(self.now() - self.t0, 3)

    def mark(self, name: str, kind: str, device: Optional[str] = None, **extra) -> dict:
        cut = {"name": name, "kind": kind, "device": device, "t": self.offset(), **extra}
        self.cuts.append(cut)
        return cut

    def write(self, out_dir: Path) -> Path:
        out_dir = Path(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        p = out_dir / CUTS
        p.write_text(json.dumps({"cuts": self.cuts}, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        return p


# ─── display names, applied through the host ─────────────────────────────────

DISPLAY_NAME_NO_PART = ("the host registers no `display_name` part (harness_ports.register(display_name=...)); the "
                        "device keeps its test label")
#: What a run that was told `--no-display-name` says of each name it did not apply.
DISPLAY_NAME_NOT_HERE = ("not applied by this run, which was told not to (`--no-display-name`): on a platform leg the "
                         "first run that makes the app owned leaves the name to the journey after it, and a leg that "
                         "is none of the spec's devices applies none")


def apply_display_names(spec: Optional[dict], screens: dict, part=None) -> dict:
    """device -> {display_name, status, why}, for each device of the spec that sets one and that this process drives.
    The host's `display_name(device, screen, name) -> bool` part applies it in the app (test mode): True applied,
    False an error (it declined), an exception an error. No part: `unimplemented`, by name. The CI label the network
    sees (`qa-<run>-<platform>-<device>`) is not touched."""
    from ciris_harness import harness_ports as ports  # noqa: PLC0415
    if part is None:
        try:
            part = ports.host().display_name
        except Exception:  # noqa: BLE001 — an adapter that does not import is a part that is not there
            part = None
    out = {}
    for d, body in ((spec or {}).get("devices") or {}).items():
        name = (body or {}).get("display_name") if isinstance(body, dict) else None
        if not name or d not in screens:
            continue
        if part is None:
            out[d] = {"display_name": name, "status": "unimplemented", "why": DISPLAY_NAME_NO_PART}
            continue
        try:
            ok = part(d, screens[d], name)
        except Exception as e:  # noqa: BLE001 — the record says what broke
            out[d] = {"display_name": name, "status": "error", "why": f"{type(e).__name__}: {e}"}
            continue
        out[d] = {"display_name": name, "status": "pass" if ok else "error",
                  "why": "" if ok else "the host's display_name part declined"}
    return out


def run_display_names(spec: Optional[dict], screens: dict, args=None, part=None) -> dict:
    """What a `run` (a first run, a journey) records of the spec's display names for the device it drives: applied
    through the host's part (`apply_display_names`), once, before its camera and its clip start; or, for a run told
    `--no-display-name`, not applied, each saying so. A run records them and does not judge them; a scene does."""
    if not getattr(args, "no_display_name", False):
        return apply_display_names(spec, screens, part)
    return {d: {"display_name": body["display_name"], "status": "unimplemented", "why": DISPLAY_NAME_NOT_HERE}
            for d, body in ((spec or {}).get("devices") or {}).items()
            if isinstance(body, dict) and body.get("display_name") and d in screens}


# ─── clips: the host records, the engine says when, how long, and what came out ─

CLIPS_DIR = "clips"
#: The most one clip may weigh. A larger file is an `error`, deleted rather than uploaded.
CLIP_MAX_BYTES = 500 * 1024 * 1024
CLIP_NO_PART = ("the host registers no `record` part (harness_ports.register(record=...)): no recorder for this "
                "device")


#: A host names its ffmpeg here when the runner's PATH has none (a static binary a setup step put down). This is the
#: one variable the probe reads: the engine has no general table of host tool paths, so it reads no consumer's name.
FFMPEG_ENV = "HARNESS_FFMPEG"
#: A clip with fewer frames than this is not footage.
CLIP_MIN_FRAMES = 5
#: A clip's own duration is compared with the window only when the window is at least this long, and it must then
#: last at least CLIP_MIN_SHARE of it. The share is generous on purpose: a device recorder writes a frame only when
#: the display changes, so a still tail is dropped and a correct clip is often shorter than its window.
CLIP_WINDOW_MIN_S = 10.0
CLIP_MIN_SHARE = 0.2
CLIP_LIKELY_CAUSE = ("the recording began late or the screen stood still: a device recorder writes a frame only "
                     "when the display changes")
NO_PROBE = "no ffprobe or ffmpeg on this runner"
#: The most one probe may take. It reads the whole clip, so a clip near the size cap can reach it; the clip is then
#: not verified, and says so.
PROBE_TIMEOUT_S = 120
#: A recorder's notes: at most this many, each cut to this length, and this much of them in a clip's `why`.
NOTES_MAX = 8
NOTE_MAX_CHARS = 300
NOTES_WHY_MAX_CHARS = 600

_FFMPEG_DURATION = re.compile(r"Duration:\s*(\d+):(\d{1,2}):(\d{1,2}(?:\.\d+)?)")
_FFMPEG_FRAME = re.compile(r"\bframe=\s*(\d+)")


def _which(name: str) -> Optional[str]:
    import shutil  # noqa: PLC0415
    return shutil.which(name)


def parse_ffmpeg(stderr: str) -> tuple[Optional[float], Optional[int]]:
    """(duration in seconds, frames) from what `ffmpeg -i <clip> -map 0:v -f null -` writes to stderr: the input's
    `Duration: HH:MM:SS.ss` and the last `frame=  N` of the progress lines. Either is None when it is not there
    (`Duration: N/A`, a file ffmpeg could not open)."""
    d = _FFMPEG_DURATION.search(stderr or "")
    duration = round(int(d.group(1)) * 3600 + int(d.group(2)) * 60 + float(d.group(3)), 3) if d else None
    frames = _FFMPEG_FRAME.findall(stderr or "")
    return duration, (int(frames[-1]) if frames else None)


def parse_ffprobe(stdout: str) -> tuple[Optional[float], Optional[int]]:
    """(duration in seconds, frames) from ffprobe's `key=value` lines (`nb_read_frames`, `duration`); `N/A` is
    None."""
    got: dict = {}
    for line in (stdout or "").splitlines():
        k, eq, v = line.strip().partition("=")
        if eq and k in ("nb_read_frames", "duration") and k not in got:
            got[k] = v.strip()
    try:
        duration = round(float(got["duration"]), 3)
    except (KeyError, ValueError):
        duration = None
    try:
        frames = int(got["nb_read_frames"])
    except (KeyError, ValueError):
        frames = None
    return duration, frames


def find_probe(env: Optional[dict] = None,
               which: Optional[Callable] = None) -> tuple[Optional[str], Optional[str], str]:
    """(kind, executable, note): `ffprobe` on PATH, else the ffmpeg the host names in $HARNESS_FFMPEG, else `ffmpeg`
    on PATH; (None, None, note) when there is none. A $HARNESS_FFMPEG that names nothing runnable is said in the
    note, never used and never silently dropped."""
    env = os.environ if env is None else env
    which = which or _which
    exe = which("ffprobe")
    if exe:
        return "ffprobe", exe, ""
    note = ""
    named = str(env.get(FFMPEG_ENV) or "").strip()
    if named:
        exe = which(named)
        if exe:
            return "ffmpeg", exe, ""
        note = f"${FFMPEG_ENV} names {named!r}, which is not a program this runner can run"
    exe = which("ffmpeg")
    if exe:
        return "ffmpeg", exe, note
    return None, None, note


def probe_clip(path: Path, env: Optional[dict] = None, which: Optional[Callable] = None,
               run: Optional[Callable] = None) -> dict:
    """What a probe says of a clip: {by, answered, duration_s, frames, why}.

    `by` is `ffprobe`, `ffmpeg`, or None when the runner has neither (`why` then says so). `answered` is False when
    the program could not be started or did not finish in PROBE_TIMEOUT_S. `duration_s` and `frames` are the
    clip's own, each None when the program did not give it; `why` then has its exit code and last line. Argv, no
    shell."""
    import subprocess  # noqa: PLC0415
    kind, exe, note = find_probe(env, which)
    out = {"by": kind, "answered": False, "duration_s": None, "frames": None, "why": ""}
    if kind is None:
        return {**out, "why": NO_PROBE + (f" ({note})" if note else "")}
    if kind == "ffprobe":
        argv = [exe, "-v", "error", "-count_frames", "-select_streams", "v:0", "-show_entries",
                "stream=nb_read_frames:format=duration", "-of", "default=noprint_wrappers=1", str(path)]
    else:
        argv = [exe, "-hide_banner", "-nostdin", "-i", str(path), "-map", "0:v", "-f", "null", "-"]
    try:
        done = (run or subprocess.run)(argv, capture_output=True, text=True, errors="replace",
                                       timeout=PROBE_TIMEOUT_S, check=False)
    except (OSError, subprocess.SubprocessError) as e:
        return {**out, "why": f"{kind} did not answer ({type(e).__name__}: {str(e)[:200]})"}
    duration, frames = (parse_ffprobe(done.stdout) if kind == "ffprobe" else parse_ffmpeg(done.stderr))
    why = ""
    if frames is None:
        last = next((x.strip() for x in reversed(str(done.stderr or "").replace("\r", "\n").splitlines())
                     if x.strip()), "")
        why = f"{kind} gave no frame count (exit {done.returncode}" + (f": {last[:200]}" if last else "") + ")"
    return {**out, "answered": True, "duration_s": duration, "frames": frames, "why": why}


def clip_problem(window_s: float, duration_s: Optional[float], frames: Optional[int]) -> str:
    """Why a clip a probe read is not footage, or "". Fewer than CLIP_MIN_FRAMES frames; or, for a window of at
    least CLIP_WINDOW_MIN_S, a clip lasting less than CLIP_MIN_SHARE of it. A clip that is merely shorter than its
    window is not a problem. Both numbers are in the text, with the likely cause."""
    lasts = f"{duration_s:g} s" if duration_s is not None else "an unknown time"
    if frames is not None and frames < CLIP_MIN_FRAMES:
        return (f"the clip has {frames} frame(s) and lasts {lasts} by its own timeline, for a recording window of "
                f"{window_s:g} s; fewer than {CLIP_MIN_FRAMES} frames is not footage. Likely cause: "
                + CLIP_LIKELY_CAUSE)
    if duration_s is not None and window_s >= CLIP_WINDOW_MIN_S and duration_s < CLIP_MIN_SHARE * window_s:
        return (f"the clip lasts {lasts} by its own timeline"
                + (f" ({frames} frames)" if frames is not None else "")
                + f", for a recording window of {window_s:g} s: less than {CLIP_MIN_SHARE:.0%} of it. Likely "
                "cause: " + CLIP_LIKELY_CAUSE)
    return ""


def recorder_notes(recording) -> list[str]:
    """The notes the host's recording carries: its `notes` attribute when that is a list, the strings in it, each
    on one line and cut to NOTE_MAX_CHARS, at most NOTES_MAX. Anything else (no attribute, another type, an
    attribute that raises) is no notes: a strange `notes` never costs a clip."""
    try:
        notes = getattr(recording, "notes", None)
    except Exception:  # noqa: BLE001 — the host's object; whatever its attribute raises, there are no notes
        return []
    if not isinstance(notes, list):
        return []
    out = []
    for n in notes:
        if not isinstance(n, str):
            continue
        line = " ".join("".join(ch if ch.isprintable() else " " for ch in n).split())
        if line:
            out.append(line[:NOTE_MAX_CHARS])
        if len(out) == NOTES_MAX:
            break
    return out


def _with_notes(why: str, notes: list) -> str:
    """The engine's own sentence, then what the recorder said."""
    if not notes:
        return why
    said = "; ".join(notes)
    if len(said) > NOTES_WHY_MAX_CHARS:
        said = said[:NOTES_WHY_MAX_CHARS] + " ..."
    return f"{why}; the recorder says: {said}"


# ─── pace: a filmed run held after each step, so the clip can be watched ─────

#: The most a filmed run holds on the screen the person lands on, after its last step (`pace.end_s`).
END_MAX_S = 30.0


def end_hold(spec: Optional[dict]) -> float:
    """Seconds a filmed run holds on the screen the person lands on before its clip stops: `pace.end_s` when the
    spec gives it (0 to END_MAX_S), else twice `pace.step_s` (the result is read), else 0."""
    pace = (spec or {}).get("pace") or {}
    if pace.get("end_s") is not None:
        return min(END_MAX_S, max(0.0, float(pace["end_s"])))
    return min(END_MAX_S, 2 * float(pace.get("step_s") or 0))


def run_pace(spec: Optional[dict], value: Optional[str]) -> Optional[dict]:
    """A run's pace, from its spec and what it captures: {step_s, end_s, held, why}, or None when the spec sets no
    `pace.step_s` above 0. A run is paced only when it films (`clips`): a hold changes nothing in a still."""
    step_s = float(((spec or {}).get("pace") or {}).get("step_s") or 0)
    if step_s <= 0:
        return None
    if "clips" not in PARTS.get(value or "none", frozenset()):
        return {"step_s": step_s, "end_s": 0.0, "held": False,
                "why": f"a run is paced only when it films (capture `clips`); this one captures {value or 'none'!r}"}
    return {"step_s": step_s, "end_s": end_hold(spec), "held": True, "why": ""}


def held_after(step) -> bool:
    """Is the pace held after this step? After a step the person takes (a press, a pick, a type; in a scene also
    what the engine does in the person's place: a navigation, a read), and never after a step of the app's own or
    an answer of the node (card_plan.OWN).

    The app runs its own chain in real time whatever the engine does. A hold between two of its steps lets it
    finish and leave the screen while the engine stands still, and the engine then looks for a screen that is
    gone: the first paced run on real apps failed its last step on all five platforms that way (CIRISClient run
    49151365763, 13 holds inside a chain the app ran in a few seconds). The chain is filmed at its real speed,
    which is also what a viewer should see."""
    from ciris_harness import card_plan as cp  # noqa: PLC0415
    return getattr(step, "kind", None) not in cp.OWN


class Pace:
    """A filmed run's `after_step` hold: `step_s` seconds after each step the person takes (`held_after`), cut
    short at the mesh deadline (`deadline`, a monotonic time) and never past it, as a scene's holds are
    (scene.Director)."""

    def __init__(self, step_s: float, deadline: Optional[float] = None, sleep: Optional[Callable] = None,
                 now: Optional[Callable] = None):
        self.step_s, self.deadline = float(step_s), deadline
        self.sleep, self.now = sleep or time.sleep, now or time.monotonic
        self.holds, self.held_s = 0, 0.0

    def after_step(self, step=None) -> None:
        if not held_after(step):
            return
        s = self.step_s
        if self.deadline is not None:
            s = min(s, max(0.0, self.deadline - self.now()))
        if s > 0:
            self.sleep(s)
            self.holds += 1
            self.held_s = round(self.held_s + s, 3)

    def as_dict(self) -> dict:
        return {"step_s": self.step_s, "held": True, "why": "", "holds": self.holds, "held_s": self.held_s}


class Clips:
    """One clip per device this process drives, through the host's `record` part:

        record(device, screen, path) -> a recording; recording.stop() -> bool (True: it wrote the file at path)

    THE CONTRACT. `record` returns once the device is really recording, not when its recorder process has started:
    the engine marks the clip's start when the part returns and drives the first step next, so a part that returns
    early films a run that has already begun. `stop()` returns True once the file at `path` is complete. The
    recording may carry `notes`, a list of strings (why it declined, that it began late): they go into the clip's
    `why` when it is not a pass, and into its `notes` either way (`recorder_notes`).

    The ENGINE owns when a clip starts (before the first step, after the display names and media) and stops (after
    the last step, or at `limit_s`, the time left on the mesh clock: a clip cannot outlive the mesh), the cut list
    (every step's end, every still, the clip's own start and stop, as offsets on one timeline), the manifest
    (sha256, the window, the clip's own duration and frames, device, display name) and the size cap. A device with
    no recorder is `unimplemented` by name; a recorder that raises, declines, or writes nothing is an `error`; a
    clip over the size cap is an `error` and is deleted, not uploaded.

    VERIFIED. `probe(path)` (probe_clip) reads the clip's own duration and frames. A clip it read that is not
    footage (clip_problem), or that it could not read at all, is an `error` saying the numbers. With no probe on
    the runner, or one that did not answer, raised, or gave no frame count, the clip keeps its status and the
    manifest says `verified: false` with `verified_why`."""

    def __init__(self, out_dir: Path, screens: dict, spec: Optional[dict] = None, limit_s: float = 3600.0,
                 max_bytes: int = CLIP_MAX_BYTES, part=None, probe=probe_clip):
        self.out, self.screens, self.spec = Path(out_dir), dict(screens), spec or {}
        self.limit_s, self.max_bytes, self._part, self.probe = float(limit_s), int(max_bytes), part, probe
        self.rows: dict = {}
        self.handles: dict = {}
        self.tl: Optional[Timeline] = None
        self._timer = None
        self._lock = None

    def _display_name(self, d: str) -> Optional[str]:
        body = (self.spec.get("devices") or {}).get(d)
        return body.get("display_name") if isinstance(body, dict) else None

    def start(self, tl: Timeline) -> None:
        import threading  # noqa: PLC0415
        from ciris_harness import harness_ports as ports  # noqa: PLC0415
        self.tl, self._lock = tl, threading.Lock()
        part = self._part
        if part is None:
            try:
                part = ports.host().record
            except Exception:  # noqa: BLE001
                part = None
        self.out.mkdir(parents=True, exist_ok=True)
        for d, screen in self.screens.items():
            path = self.out / f"{d}.mp4"
            row = {"device": d, "display_name": self._display_name(d), "file": None, "sha256": None, "bytes": None,
                   "duration_s": None, "duration_from": None, "status": "pass", "why": "", "stopped_by": None,
                   "window_s": None, "clip_duration_s": None, "frames": None, "verified": False,
                   "verified_by": None, "verified_why": "", "notes": []}
            self.rows[d] = row
            if part is None:
                row.update(status="unimplemented", why=CLIP_NO_PART)
                continue
            try:
                self.handles[d] = (part(d, screen, str(path)), path)
            except Exception as e:  # noqa: BLE001 — the manifest says what broke; the run goes on
                row.update(status="error", why=f"the recorder did not start: {type(e).__name__}: {e}")
                continue
            row["started_t"] = tl.mark(f"clip {d}", "clip", d, edge="start")["t"]
        if self.handles:
            self._timer = threading.Timer(max(0.0, self.limit_s), self._limit)
            self._timer.daemon = True
            self._timer.start()

    def _limit(self) -> None:
        self._stop_all("limit")

    def after_step(self, step) -> None:
        if self.tl is not None:
            from ciris_harness import card_plan as cp  # noqa: PLC0415
            other = getattr(step, "other", None) or {}
            self.tl.mark(f"step {getattr(step, 'n', '?')}", "step", getattr(step, "device", None),
                         label=getattr(step, "label", ""),
                         by=getattr(step, "by", "") or cp.by_of(getattr(step, "kind", "") or ""),
                         **({"navigation": True} if other.get("navigation") else {}))

    def _stop_all(self, why: str) -> None:
        with self._lock:
            for d, (h, path) in list(self.handles.items()):
                row = self.rows[d]
                try:
                    ok = h.stop()
                except Exception as e:  # noqa: BLE001
                    row.update(status="error", why=f"the recorder did not stop: {type(e).__name__}: {e}")
                    ok = None
                row["stopped_t"] = self.tl.mark(f"clip {d}", "clip", d, edge="stop")["t"]
                row["stopped_by"] = why
                del self.handles[d]
                if ok is not None:
                    self._check(row, path, ok)
                row["notes"] = recorder_notes(h)      # read after stop: a recorder says by then what went wrong
                if row["status"] != "pass":
                    row["why"] = _with_notes(row["why"], row["notes"])

    def _check(self, row: dict, path: Path, ok: bool) -> None:
        if not ok:
            row.update(status="error", why="the recorder declined (stop returned false)")
            return
        if not path.is_file() or path.stat().st_size == 0:
            row.update(status="error", why=f"the recorder stopped, and no clip was written at {path}")
            return
        size = path.stat().st_size
        if size > self.max_bytes:
            path.unlink()
            row.update(status="error", bytes=size,
                       why=f"{size} bytes, over the {self.max_bytes}-byte cap; deleted, not uploaded")
            return
        window = round(row["stopped_t"] - row["started_t"], 3)
        try:
            p = (self.probe(path) if self.probe else None) or {"by": None, "why": NO_PROBE}
        except Exception as e:  # noqa: BLE001 — recorded: the clip is not verified and says why; the manifest is written
            p = {"by": None, "why": f"the probe raised {type(e).__name__}: {str(e)[:200]}"}
        by, own, frames = p.get("by"), p.get("duration_s"), p.get("frames")
        row.update(file=path.name, sha256=_sha256(path), bytes=size, window_s=window, clip_duration_s=own,
                   frames=frames, duration_s=own if own is not None else window,
                   duration_from=by if own is not None else "engine clock", verified_by=by)
        if row["stopped_by"] == "limit":
            row["why"] = f"stopped at the mesh clock's limit ({self.limit_s:.0f} s)"
        if by is None or not p.get("answered"):        # no probe, or one that never answered: nothing is known
            row["verified_why"] = p.get("why") or NO_PROBE
            return
        problem = clip_problem(window, own, frames)
        if not problem and own is None and frames is None:
            problem = (f"{by} could not read the clip ({p.get('why')}), recorded over a window of {window:g} s; "
                       "the file is likely incomplete: the recorder was stopped before it finished writing")
        if problem:
            row.update(status="error", why=problem, verified_why=problem)
        elif frames is None:
            row["verified_why"] = p.get("why") or f"{by} gave no frame count"
        else:
            row["verified"] = True

    def stop(self, tl: Optional[Timeline] = None) -> dict:
        """Stop every clip still running (the run ended) and write the manifest. Returns it."""
        if self._timer is not None:
            self._timer.cancel()
        if self._lock is not None:
            self._stop_all("end")
        doc = {"status": stills.worst([r["status"] for r in self.rows.values()]) if self.rows else "error",
               "limit_s": self.limit_s, "max_bytes": self.max_bytes, "clips": list(self.rows.values())}
        if not self.rows:
            doc["why"] = "no device was recorded (this process drives no app)"
        self.out.mkdir(parents=True, exist_ok=True)
        (self.out / stills.MANIFEST).write_text(json.dumps(doc, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        return doc


def _sha256(path: Path) -> str:
    import hashlib  # noqa: PLC0415
    h = hashlib.sha256()
    with Path(path).open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def clips_row(manifest_path: Path, run_verdict: str) -> dict:
    """The leg record's `clips` row from the clips manifest the run wrote."""
    if not manifest_path.is_file():
        return {"name": "clips", "verdict": "error", "seconds": 0,
                "detail": f"the run wrote no clips manifest at {manifest_path}"}
    try:
        doc = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return {"name": "clips", "verdict": "error", "seconds": 0, "detail": f"the clips manifest is unreadable: {e}"}
    rows = doc.get("clips") or []
    ok = [c for c in rows if c.get("status") == "pass"]
    blind = [c for c in ok if c.get("verified") is not True]
    detail = f"{len(ok)} of {len(rows)} clip(s)"
    if blind:                                   # a pass that no probe read is said, never left to look verified
        whys = sorted({str(c["verified_why"]) for c in blind if c.get("verified_why")})
        detail += (", not verified" if len(blind) == len(ok) else f", {len(blind)} not verified") + (
            f" ({'; '.join(whys)})" if whys else "")
    elif ok:
        detail += ", verified by " + ", ".join(sorted({str(c.get("verified_by")) for c in ok}))
    detail += "".join(f"; {c['device']}: {c['status']} ({c.get('why')})" for c in rows if c.get("status") != "pass")
    detail += "".join(f"; {c['device']}: the recorder says: {'; '.join(c['notes'])}" for c in ok
                      if isinstance(c.get("notes"), list) and c["notes"])
    return {"name": "clips", "verdict": doc.get("status") or "error", "seconds": 0, "detail": detail,
            "manifest": str(manifest_path), "clips": len(ok), "verified": len(ok) - len(blind)}


# ─── post-processing, kept small: the cut list as a table, and a contact sheet ─

SHEET = "contact.html"
CUTS_CSV = "cuts.csv"
#: The most the contact sheet embeds; past it, stills are referenced by their path in the same artifact.
SHEET_EMBED_MAX_BYTES = 40 * 1024 * 1024
SHEET_CSS = """
:root{--bg:#fbfbfa;--fg:#1d1d1b;--muted:#5f5f5a;--card:#fff;--line:#deddd8;--bad:#b3261e}
@media (prefers-color-scheme:dark){:root{--bg:#161615;--fg:#ecebe6;--muted:#a8a7a0;--card:#1f1f1d;--line:#3a3935;
--bad:#ff8a80}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.45 system-ui,-apple-system,
"Segoe UI",Roboto,sans-serif}main{max-width:1100px;margin:0 auto;padding:16px}h1{font-size:1.3rem}h2{font-size:1.05rem;
margin-top:1.5rem}.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:10px}
figure{margin:0;background:var(--card);border:1px solid var(--line);border-radius:8px;padding:6px;min-width:0}
figure img{width:100%;height:auto;display:block;border-radius:4px}.shot{position:relative}.mask{position:absolute;
border:2px dashed var(--bad);opacity:.75}figcaption{font-size:.8rem;color:var(--muted);
word-break:break-word}.bad{color:var(--bad)}.scroll{overflow-x:auto}table{border-collapse:collapse;width:100%;
font-size:.85rem}td,th{border-bottom:1px solid var(--line);padding:4px;text-align:left;vertical-align:top}
"""


def _load_json(p: Path) -> Optional[dict]:
    try:
        doc = json.loads(Path(p).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return doc if isinstance(doc, dict) else None


def write_cuts_csv(capture_dir: Path) -> Optional[Path]:
    """`cuts.csv` beside `cuts.json`: offset, name, kind, device, edge, and for a step who took it (`person`, `app`,
    `node`) and whether it was navigation; what an editor's import takes."""
    import csv  # noqa: PLC0415
    doc = _load_json(Path(capture_dir) / CUTS)
    if doc is None:
        return None
    p = Path(capture_dir) / CUTS_CSV
    with p.open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["t_s", "name", "kind", "device", "edge", "by", "navigation"])
        for c in sorted(doc.get("cuts") or [], key=lambda x: x.get("t", 0)):
            w.writerow([c.get("t"), c.get("name"), c.get("kind"), c.get("device") or "", c.get("edge") or "",
                        c.get("by") or "", "yes" if c.get("navigation") else ""])
    return p


def contact_sheet(capture_dir: Path, title: str = "Contact sheet") -> Path:
    """`contact.html` in the capture directory: every still as a tile (name, device, step, display name, caption,
    or why it is missing), the clips with their sha256 and duration, and the cut list. Self-contained: no external
    asset; stills embedded up to SHEET_EMBED_MAX_BYTES, past that referenced by their path in the same artifact.
    A still taken in several frames says its noise floor (stills.floor_of, computed here when an image library can
    be imported, else why not); its masks are drawn on it and listed; a quiet hook that broke is named."""
    import base64  # noqa: PLC0415
    import html  # noqa: PLC0415
    d = Path(capture_dir)
    e = lambda x: html.escape("" if x is None else str(x), quote=True)  # noqa: E731
    st = _load_json(d / STILLS_DIR / stills.MANIFEST) or {}
    cl = _load_json(d / CLIPS_DIR / stills.MANIFEST) or {}
    cuts = (_load_json(d / CUTS) or {}).get("cuts") or []
    parts = ["<!doctype html><html lang=en><head><meta charset=utf-8>",
             '<meta name=viewport content="width=device-width,initial-scale=1">',
             f"<title>{e(title)}</title><style>{SHEET_CSS}</style></head><body><main><h1>{e(title)}</h1>"]
    used = 0
    rows = st.get("stills") or []
    parts.append(f"<h2>Stills ({sum(1 for s in rows if s.get('status') == 'pass')} of {len(rows)})</h2>"
                 '<div class="grid">')
    for s in rows:
        img = ""
        f = d / STILLS_DIR / s["path"] if s.get("path") else None
        if f is not None and f.is_file():
            data = f.read_bytes()
            if used + len(data) <= SHEET_EMBED_MAX_BYTES:
                used += len(data)
                img = f'<img alt="" src="data:image/png;base64,{base64.b64encode(data).decode("ascii")}">'
            else:
                img = f'<img alt="" src="{e((Path(STILLS_DIR) / s["path"]).as_posix())}">'
        mask = s.get("mask") or []
        if img:
            img = '<div class="shot">' + img + "".join(
                f'<span class="mask" title="{e(m.get("why"))}" style="left:{float(m["x"]) * 100:.4g}%;'
                f'top:{float(m["y"]) * 100:.4g}%;width:{float(m["w"]) * 100:.4g}%;height:{float(m["h"]) * 100:.4g}%">'
                "</span>" for m in mask) + "</div>"
        body = img or f'<p class="bad">{e(s.get("status"))}: {e(s.get("why"))}</p>'
        cap_ = " · ".join(str(x) for x in (s.get("device"), f"step {s.get('step')}", s.get("display_name")) if x)
        notes = []
        if img and "frames" in s:                        # a manifest from before there were frames says nothing
            floor, why = stills.floor_of(s, d / STILLS_DIR)
            notes.append(f"noise floor {stills.percent(floor)}" if floor is not None else f"no noise floor ({why})")
        if mask:
            notes.append("not compared: " + "; ".join(str(m.get("why")) for m in mask))
        if s.get("quiet") == "error":
            notes.append(f"quiet: error ({s.get('quiet_why')})")
        parts.append(f"<figure>{body}<figcaption><strong>{e(s.get('name'))}</strong> {e(cap_)}"
                     + (f"<br>{e(s.get('caption'))}" if s.get("caption") else "")
                     + "".join(f"<br>{e(n)}" for n in notes) + "</figcaption></figure>")
    parts.append("</div>")
    clips_ = cl.get("clips") or []
    if clips_:
        parts.append('<h2>Clips</h2><div class="scroll"><table><tr><th>device</th><th>file</th><th>duration</th>'
                     "<th>verified</th><th>sha256</th><th>status</th></tr>")
        for c in clips_:
            if c.get("verified") is True:
                seen = f"{c.get('frames')} frames, by {c.get('verified_by')}"
            else:
                seen = "not verified" + (f": {c['verified_why']}" if c.get("verified_why") else "")
            if c.get("window_s") is not None:
                seen += f"; window {c['window_s']} s"
            said = "".join(f"<br>{e(n)}" for n in c.get("notes") or [] if c.get("status") == "pass")
            parts.append(f"<tr><td>{e(c.get('device'))}</td><td>{e(c.get('file'))}</td><td>{e(c.get('duration_s'))}"
                         f" s ({e(c.get('duration_from'))})</td><td>{e(seen)}</td>"
                         f"<td>{e((c.get('sha256') or '')[:16])}</td><td>"
                         f"{e(c.get('status'))} {e(c.get('why'))}{said}</td></tr>")
        parts.append("</table></div><p>The clips are their own artifact (harness-clips-&lt;leg&gt;).</p>")
    if cuts:
        parts.append('<h2>Cut list</h2><div class="scroll"><table><tr><th>t (s)</th><th>name</th><th>kind</th>'
                     "<th>device</th><th>edge</th></tr>")
        for c in sorted(cuts, key=lambda x: x.get("t", 0)):
            parts.append(f"<tr><td>{e(c.get('t'))}</td><td>{e(c.get('name'))}</td><td>{e(c.get('kind'))}</td>"
                         f"<td>{e(c.get('device'))}</td><td>{e(c.get('edge'))}</td></tr>")
        parts.append("</table></div>")
    parts.append("</main></body></html>")
    out = d / SHEET
    d.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(parts), encoding="utf-8")
    write_cuts_csv(d)
    return out


def main(argv: Optional[list] = None) -> int:
    import argparse  # noqa: PLC0415
    ap = argparse.ArgumentParser(prog="ciris-harness capture", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("sheet", help="the contact sheet and cuts.csv of a capture directory")
    s.add_argument("--dir", default="capture")
    s.add_argument("--title", default="Contact sheet")
    args = ap.parse_args(argv)
    print(contact_sheet(Path(args.dir), args.title))
    return 0
