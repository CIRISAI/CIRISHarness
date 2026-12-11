"""Capture on a run: what the `capture` input asks for, which device of the run spec a platform leg's app is, and
what a leg reports about the stills its first run took.

    capture: none | stills | clips | marketing          # the workflow input (or the run spec's `capture:`)

WHAT EACH VALUE TAKES. `stills`: the run spec's `stills` (stills.py), on every platform leg, through the device's
`Screen.screenshot` or the host's `still` part. `clips` and `marketing` are described where they are built.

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
from pathlib import Path
from typing import Optional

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
    if not spec.get("stills"):
        return ["capture asks for stills and the run spec names none (`stills:`)"]
    out, by_leg = [], {}
    for p in legs:
        d, why = leg_device(spec, p)
        if d is None and why.startswith("devices "):
            out.append(f"leg {p}: {why}")
        by_leg[p] = d
    covered = {d for d in by_leg.values() if d}
    for i, s in enumerate(spec["stills"]):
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


# ─── clips: the host records, the engine says when, how long, and what came out ─

CLIPS_DIR = "clips"
#: The most one clip may weigh. A larger file is an `error`, deleted rather than uploaded.
CLIP_MAX_BYTES = 500 * 1024 * 1024
CLIP_NO_PART = ("the host registers no `record` part (harness_ports.register(record=...)): no recorder for this "
                "device")


def _probe_duration(path: Path) -> Optional[float]:
    """The clip's own duration from `ffprobe`, when that executable is on PATH (argv, no shell); else None."""
    import shutil  # noqa: PLC0415
    import subprocess  # noqa: PLC0415
    exe = shutil.which("ffprobe")
    if not exe:
        return None
    try:
        out = subprocess.run([exe, "-v", "error", "-show_entries", "format=duration", "-of",
                              "default=noprint_wrappers=1:nokey=1", str(path)], capture_output=True, text=True,
                             timeout=30, check=False)
        return round(float(out.stdout.strip()), 3)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


class Clips:
    """One clip per device this process drives, through the host's `record` part:

        record(device, screen, path) -> a recording; recording.stop() -> bool (True: it wrote the file at path)

    The ENGINE owns when a clip starts (before the first step, after the display names and media) and stops (after
    the last step, or at `limit_s`, the time left on the mesh clock: a clip cannot outlive the mesh), the cut list
    (every step's end, every still, the clip's own start and stop, as offsets on one timeline), the manifest
    (sha256, duration, device, display name) and the size cap. A device with no recorder is `unimplemented` by
    name; a recorder that raises, declines, or writes nothing is an `error`; a clip over the size cap is an `error`
    and is deleted, not uploaded."""

    def __init__(self, out_dir: Path, screens: dict, spec: Optional[dict] = None, limit_s: float = 3600.0,
                 max_bytes: int = CLIP_MAX_BYTES, part=None, probe=_probe_duration):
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
                   "duration_s": None, "duration_from": None, "status": "pass", "why": "", "stopped_by": None}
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
            self.tl.mark(f"step {getattr(step, 'n', '?')}", "step", getattr(step, "device", None),
                         label=getattr(step, "label", ""))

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
                if ok is None:
                    continue
                self._check(row, path, ok)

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
        engine_s = round(row["stopped_t"] - row["started_t"], 3)
        probed = self.probe(path) if self.probe else None
        row.update(file=path.name, sha256=_sha256(path), bytes=size,
                   duration_s=probed if probed is not None else engine_s,
                   duration_from="ffprobe" if probed is not None else "engine clock")
        if row["stopped_by"] == "limit":
            row["why"] = f"stopped at the mesh clock's limit ({self.limit_s:.0f} s)"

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
    detail = f"{len(ok)} of {len(rows)} clip(s)" + "".join(
        f"; {c['device']}: {c['status']} ({c.get('why')})" for c in rows if c.get("status") != "pass")
    return {"name": "clips", "verdict": doc.get("status") or "error", "seconds": 0, "detail": detail,
            "manifest": str(manifest_path), "clips": len(ok)}
