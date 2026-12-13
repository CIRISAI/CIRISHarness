"""Cycles on a platform leg (CIRISHarness#47): send an app to the background, bring it back, and judge that it
resumed and did not restart.

    # in the run spec (run_spec.py)
    cycles:
      - name: sleep_resume
        kind: background          # the only kind
        device: app               # as a still names a device
        after: end                # the device's last step (the default), or a step number
        hold_s: 45                # how long the app stays in the background
        resume_within_s: 20       # how long the app has to be whole again after it returns
        expect:
          background_line: "LIFECYCLE background"   # a regex over the host's log lines, after the app went back
          foreground_line: "LIFECYCLE foreground"   # and after it returned
          absent: ["runtime starting"]              # regexes no line may match from the background call on
          same_process: true
          session: true
          probes: [node_api, mesh]                  # names the host's probe answers

The product's words (the log lines, the probe names) are the consumer's, in its spec. The engine holds none.

WHERE IT RUNS. Inside the first run (`ciris-harness run <target> --spec ...`, which a platform leg in mode `run`
starts), on the Screen that run drives: a cycle with `after: <n>` right after step n, a cycle with `after: end` once
the first run has reached its destination and the node holds what it says. A cycle after a first run that did not
pass is not attempted, and its row says so.

THE HOST PART. `harness_ports.register(lifecycle=<an object with these attributes>)`, optional like `still`:

    background(device, screen) -> bool            send the app to the background
    foreground(device, screen) -> bool            bring it back
    process(device, screen) -> {"pid": int, "started": str}      the app process's identity
    log(device, screen, since_s) -> Iterable[str]                the app's and node's log lines since `since_s`
    session(device, screen) -> bool               does the session the first run made still work
    probe(device, screen) -> {"<name>": bool, ...}

`background` and `foreground` are always called. Each of the other four is called only when an expectation needs
it (`process` for `same_process`, `log` for a line or `absent`, `session` for `session`, `probe` for `probes`), so a
host implements what its specs ask. A host with no `lifecycle` part, or one without a method a cycle needs, leaves
that cycle `unimplemented`, by name.

`since_s` IS A WALL-CLOCK EPOCH: seconds since 1970-01-01 UTC as a float, read from the runner's clock
(`time.time()`) by the engine at the moment before it called `background` or `foreground`. The engine passes only
those two values: the first for `background_line` and `absent`, the second for `foreground_line`. A host maps it to
what its log takes (`adb logcat -T <since_s>` takes it as it is, on a device whose clock is the runner's; a file tail
compares each line's own time). A host that cannot map a time notes its place in the log inside its own
`background` and `foreground`, and answers the lines after that place.

WHAT THE ENGINE DOES, per cycle:

  1. reads `process` and `session`. A session that is already dead is an `error`: the cycle cannot judge it;
  2. calls `background`, holds `hold_s`, and looks for `background_line` in `log` since that call (it reads the log
     every POLL_S until the line is there, then stops reading);
  3. calls `foreground`, then reads `log` since that call and `probe` every POLL_S, for at most `resume_within_s`,
     until `foreground_line` is there and every probe asked for is true;
  4. reads `process` again: a different pid or start is a `fail`, "restarted: pid A → B";
  5. reads `log` since the `background` call once more and looks for each `absent` regex: a match is a `fail`
     quoting the line (scrubbed, at most QUOTE_MAX characters). The lines read are those of the whole cycle, the time
     in the background and the return, because a second start on return is logged after `foreground` was called;
  6. reads `session`: false is a `fail`.

Every failure found is in the row's `why`; the row's status is the worst. A host method that raises, or answers
something of the wrong shape, ends the cycle as an `error` naming the method. Once `background` has been called
and has not answered false, `foreground` is called exactly once whatever happens after (also when `background`
itself raised: where the app is then is not known), so nothing that follows runs against a backgrounded app.

THE MESH DEADLINE. The hold and the wait for the resume stop at `deadline` (a time on the engine's monotonic clock:
what is left of the mesh, as `capture.Pace` is given). A cycle cut there is an `error`: it was not judged.

STILLS. With a camera (capture `stills`), the moments `<name>_before` (before `background`) and `<name>_after`
(after the judgement) are taken through it, so they have frames and a noise floor like any still. A cycle that
never ran leaves both in the manifest as an `error`, saying why.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from ciris_harness import run_record as rr
from ciris_harness import stills

#: The kinds of cycle. Killing the app is a restart, which `chaos` owns.
KINDS = ("background",)
CYCLE_KEYS = {"name", "kind", "device", "after", "hold_s", "resume_within_s", "expect"}
EXPECT_KEYS = {"background_line", "foreground_line", "absent", "same_process", "session", "probes"}
#: The most one cycle may hold, and the most it may wait for the resume: the mesh's own cap (capped.CAP_MINUTES).
HOLD_MAX_S = 3600
RESUME_MAX_S = 3600
#: Seconds between two reads of the host's log, or of its probe, while the engine waits for a line or a probe.
POLL_S = 0.5
#: The most of a log line a row quotes.
QUOTE_MAX = 200
#: What the host's `lifecycle` part answers, by method.
METHODS = ("background", "foreground", "process", "log", "session", "probe")
NO_PART = ("the host registers no `lifecycle` part (harness_ports.register(lifecycle=...)): nothing sends this "
           "device's app to the background")
NOT_ATTEMPTED = "not attempted"
IDENT = re.compile(r"^[a-z][a-z0-9_]*$")
WORST = ("error", "fail", "unimplemented", "pass")
#: The members of a cycle's row that the A/B comparison shows for each arm.
AB_MEMBERS = ("status", "why", "background_line_s", "foreground_line_s", "probes_s", "held_s")


class CycleError(ValueError):
    """The run spec's `cycles` are malformed; the message names the member."""


def worst(statuses) -> str:
    s = set(statuses)
    return next((x for x in WORST if x in s), "pass")


# ─── the spec ────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Cycle:
    name: str
    kind: str
    device: str
    after: object               # a step number, or "end"
    hold_s: float
    resume_within_s: float
    expect: dict = field(default_factory=dict)

    def needs(self) -> list:
        """The host methods this cycle calls, in METHODS order."""
        e = self.expect
        need = {"background", "foreground"}
        if e.get("same_process"):
            need.add("process")
        if e.get("background_line") or e.get("foreground_line") or e.get("absent"):
            need.add("log")
        if e.get("session"):
            need.add("session")
        if e.get("probes"):
            need.add("probe")
        return [m for m in METHODS if m in need]

    @property
    def waits_s(self) -> float:
        """The most this cycle holds and waits: what `resolve` counts against the mesh's minutes."""
        return float(self.hold_s) + float(self.resume_within_s)


def _number(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and v == v and abs(v) != float("inf")


def _regex(where: str, member: str, v) -> None:
    if not isinstance(v, str) or not v:
        raise CycleError(f"{where}: {member} is a regex over the host's log lines (a non-empty string), not {v!r}")
    try:
        re.compile(v)
    except re.error as e:
        raise CycleError(f"{where}: {member} {v!r} is not a regex ({e})") from None


def _expect(where: str, e) -> None:
    if not isinstance(e, dict):
        raise CycleError(f"{where}: `expect` is a mapping of what must hold, not {e!r}")
    bad = sorted(set(e) - EXPECT_KEYS)
    if bad:
        raise CycleError(f"{where}: expect has unknown member(s) {bad}; it has {sorted(EXPECT_KEYS)}")
    for k in ("background_line", "foreground_line"):
        if k in e:
            _regex(where, f"expect.{k}", e[k])
    if "absent" in e:
        if not isinstance(e["absent"], list):
            raise CycleError(f"{where}: expect.absent is a list of regexes, not {e['absent']!r}")
        for i, v in enumerate(e["absent"]):
            _regex(where, f"expect.absent[{i}]", v)
    for k in ("same_process", "session"):
        if k in e and not isinstance(e[k], bool):
            raise CycleError(f"{where}: expect.{k} is true or false, not {e[k]!r}")
    if "probes" in e:
        p = e["probes"]
        if not isinstance(p, list) or not all(isinstance(x, str) and x.strip() for x in p):
            raise CycleError(f"{where}: expect.probes is a list of the names the host's probe answers, not {p!r}")
        if len(set(p)) != len(p):
            raise CycleError(f"{where}: expect.probes names a probe twice ({p!r})")
    if not (e.get("background_line") or e.get("foreground_line") or e.get("absent") or e.get("same_process")
            or e.get("session") or e.get("probes")):
        raise CycleError(f"{where}: `expect` has nothing in it, so the cycle would judge nothing; say at least one "
                         f"of {sorted(EXPECT_KEYS)}")


def validate(doc: dict, where: str = "run spec") -> None:
    """The run spec's `cycles`, refused by name: a list of {name, kind, device, after, hold_s, resume_within_s,
    expect}. An unknown kind, a device the spec does not have, a duration that is not one, an `expect` with nothing
    in it, a regex that does not compile, and a name a still already has are each a CycleError."""
    cycles = doc.get("cycles")
    if cycles is None:
        return
    if not isinstance(cycles, list):
        raise CycleError(f"{where}: `cycles` is a list of {{name, kind, device, after, hold_s, resume_within_s, "
                         "expect}")
    devices = doc.get("devices") or {}
    taken = {(s.get("name"), s.get("device")) for s in doc.get("stills") or [] if isinstance(s, dict)}
    seen = set()
    for i, c in enumerate(cycles):
        if not isinstance(c, dict):
            raise CycleError(f"{where}: cycles[{i}] is a mapping")
        bad = sorted(set(c) - CYCLE_KEYS)
        if bad:
            raise CycleError(f"{where}: cycles[{i}]: unknown member(s) {bad}; a cycle has {sorted(CYCLE_KEYS)}")
        name = c.get("name")
        if not isinstance(name, str) or not IDENT.match(name):
            raise CycleError(f"{where}: cycles[{i}]: `name` is a lower-case id, not {name!r}")
        at = f"{where}: cycles[{i}] ({name})"
        if name in seen:
            raise CycleError(f"{at}: {name!r} is named twice")
        seen.add(name)
        if c.get("kind") not in KINDS:
            raise CycleError(f"{at}: `kind` is one of {list(KINDS)}, not {c.get('kind')!r} (killing the app is a "
                             "restart, which `chaos` owns)")
        if c.get("device") not in devices:
            raise CycleError(f"{at}: device {c.get('device')!r} is not one of the spec's devices {sorted(devices)}")
        after = c.get("after", "end")
        if not (after == "end" or (isinstance(after, int) and not isinstance(after, bool) and after >= 1)):
            raise CycleError(f"{at}: `after` is a step number (1 or more) or `end`, not {after!r}")
        if not _number(c.get("hold_s")) or not 0 <= c["hold_s"] <= HOLD_MAX_S:
            raise CycleError(f"{at}: `hold_s` is the seconds the app stays in the background, from 0 to "
                             f"{HOLD_MAX_S}, not {c.get('hold_s')!r}")
        if not _number(c.get("resume_within_s")) or not 0 < c["resume_within_s"] <= RESUME_MAX_S:
            raise CycleError(f"{at}: `resume_within_s` is the seconds the app has to resume, more than 0 and at "
                             f"most {RESUME_MAX_S}, not {c.get('resume_within_s')!r}")
        if "expect" not in c:
            raise CycleError(f"{at}: `expect` says what must hold after the return; a cycle has one")
        _expect(at, c["expect"])
        for which in ("before", "after"):
            if (f"{name}_{which}", c["device"]) in taken:
                raise CycleError(f"{at}: the still {name}_{which} on {c['device']} is this cycle's own moment; "
                                 "name the still something else")


def from_spec(spec: Optional[dict], device: Optional[str] = None) -> list:
    """The run spec's cycles (already validated by run_spec.validate), or only those on `device`."""
    return [Cycle(c["name"], c["kind"], c["device"], c.get("after", "end"), c["hold_s"], c["resume_within_s"],
                  dict(c["expect"]))
            for c in (spec or {}).get("cycles") or [] if device is None or c["device"] == device]


def moments(c: Cycle) -> list:
    """The two stills a cycle takes when the run has a camera."""
    return [stills.Moment(f"{c.name}_before", c.device, c.after, f"cycle {c.name}: before the app goes to the "
                          "background"),
            stills.Moment(f"{c.name}_after", c.device, c.after, f"cycle {c.name}: after the app returned")]


# ─── one cycle, judged ───────────────────────────────────────────────────────

class _Ends(Exception):
    """The cycle ends here with this status: a host method raised or answered the wrong shape, the part cannot do
    what was asked, or the mesh deadline cut it."""

    def __init__(self, status: str, why: str):
        super().__init__(why)
        self.status, self.why = status, why


def restarted(before: dict, after: dict) -> str:
    """Why two process identities are not one process, or ""."""
    if before["pid"] == after["pid"] and before["started"] == after["started"]:
        return ""
    return f"restarted: pid {before['pid']} → {after['pid']}" + (
        f" (started {before['started']} → {after['started']})" if before["started"] != after["started"] else "")


def _secs(v: Optional[float]) -> Optional[float]:
    return None if v is None else round(v, 3)


class Runner:
    """Runs a first run's cycles. `screens` maps a device to its Screen, and `default` is the device a
    single-device run's steps belong to, as for `stills.Camera`. `deadline` is a time on `now`'s clock (monotonic)
    past which nothing is held or waited for. `wall` is the clock `since_s` is read from."""

    def __init__(self, wanted: list, screens: dict, default: Optional[str] = None, part=None, camera=None,
                 timeline=None, deadline: Optional[float] = None, secrets=(), sleep: Optional[Callable] = None,
                 now: Optional[Callable] = None, wall: Optional[Callable] = None, poll_s: float = POLL_S,
                 log: Optional[Callable] = None):
        self.wanted, self.screens, self.default = list(wanted), dict(screens), default
        self._part, self.camera, self.timeline, self.deadline = part, camera, timeline, deadline
        self.secrets = tuple(secrets)
        self.sleep, self.now, self.wall = sleep or time.sleep, now or time.monotonic, wall or time.time
        self.poll_s, self.log = float(poll_s), log or (lambda line: None)
        self.rows: list[dict] = []
        self.last: dict[str, int] = {}
        self._done: set = set()

    # ── when ─────────────────────────────────────────────────────────────────

    def after_step(self, step) -> None:
        """The driver's hook, after the camera's: a cycle named after this step runs now."""
        device = getattr(step, "device", None) or self.default
        n = getattr(step, "n", None)
        if device is None or n is None:
            return
        self.last[device] = n
        for c in self.wanted:
            if c.name not in self._done and c.device == device and c.after == n:
                self.run(c, n)

    def finish(self, ok: bool, why: str = "") -> list:
        """At the end of the first run. `ok`: it passed, so the `end` cycles run now, and a cycle whose step never
        ran is an `error`. Not ok: every cycle that has not run is not attempted, and says so. Called twice, the
        second call changes nothing."""
        for c in self.wanted:
            if c.name in self._done:
                continue
            if not ok:
                self._skip(c, "fail", f"{NOT_ATTEMPTED}: the first run did not pass"
                           + (f" ({why[:QUOTE_MAX]})" if why else "") + ", so there is no resume to judge")
            elif c.after == "end" and c.device in self.last:
                self.run(c, self.last[c.device])
            else:
                self._skip(c, "error", f"step {c.after} never ran on device {c.device}" if c.after != "end"
                           else f"device {c.device} ran no step")
        return self.rows

    # ── the row ──────────────────────────────────────────────────────────────

    def _row(self, c: Cycle, step: Optional[int]) -> dict:
        return {"name": c.name, "kind": c.kind, "device": c.device, "after": c.after, "step": step,
                "status": "pass", "why": "", "hold_s": c.hold_s, "resume_within_s": c.resume_within_s,
                "held_s": None, "background_line_s": None, "foreground_line_s": None, "probes_s": None,
                "process_before": None, "process_after": None, "probes": list(c.expect.get("probes") or []),
                "background_at": None, "foreground_at": None, "seconds": 0.0}

    def _close(self, c: Cycle, row: dict) -> dict:
        self.rows.append(row)
        self._done.add(c.name)
        self.log(f"cycle {c.name} on {c.device}: {row['status']}" + (f" ({row['why']})" if row["why"] else ""))
        return row

    def _skip(self, c: Cycle, status: str, why: str) -> dict:
        row = self._row(c, None)
        row.update(status=status, why=why)
        self._no_stills(c, moments(c), f"cycle {c.name} did not run: {why}")
        return self._close(c, row)

    def _no_stills(self, c: Cycle, which: list, why: str) -> None:
        if self.camera is not None:
            for m in which:
                self.camera.skip(m, why)

    # ── the host's answers, each checked ─────────────────────────────────────

    def _call(self, part, method: str, *args):
        try:
            return getattr(part, method)(*args)
        except Exception as e:  # noqa: BLE001 — the row names the method and what it raised; the cycle ends
            raise _Ends("error", f"the host's lifecycle.{method} raised {type(e).__name__}: "
                                 f"{self._quote(str(e))}") from None

    def _quote(self, text: str) -> str:
        """A line as a row carries it: scrubbed of the run's secrets and of anything token-shaped, on one line, at
        most QUOTE_MAX characters."""
        line = " ".join(str(rr.scrub_text(str(text), self.secrets)).split())
        return line if len(line) <= QUOTE_MAX else line[:QUOTE_MAX] + " ..."

    def _process(self, part, c: Cycle, screen) -> dict:
        got = self._call(part, "process", c.device, screen)
        if (not isinstance(got, dict) or isinstance(got.get("pid"), bool) or not isinstance(got.get("pid"), int)
                or not isinstance(got.get("started"), str)):
            raise _Ends("error", f"the host's lifecycle.process answered {self._quote(repr(got))}, not "
                                 '{"pid": int, "started": str}')
        return {"pid": got["pid"], "started": got["started"]}

    def _lines(self, part, c: Cycle, screen, since_s: float) -> list:
        got = self._call(part, "log", c.device, screen, since_s)
        try:
            if got is None or isinstance(got, (str, bytes, dict)):
                raise TypeError
            lines = iter(got)
        except TypeError:
            raise _Ends("error", f"the host's lifecycle.log answered {type(got).__name__}, not the log's "
                                 "lines") from None
        try:
            return [str(x) for x in lines]
        except Exception as e:  # noqa: BLE001 — a host may answer a generator, which raises as it is read
            raise _Ends("error", f"the host's lifecycle.log raised {type(e).__name__} as its lines were read: "
                                 f"{self._quote(str(e))}") from None

    def _probes(self, part, c: Cycle, screen) -> dict:
        got = self._call(part, "probe", c.device, screen)
        if not isinstance(got, dict):
            raise _Ends("error", f"the host's lifecycle.probe answered {self._quote(repr(got))}, not a mapping of "
                                 "probe name to true or false")
        missing = [p for p in c.expect["probes"] if p not in got]
        if missing:
            raise _Ends("unimplemented", f"the host's lifecycle.probe answers no {missing} (it answers "
                                         f"{sorted(str(k) for k in got)})")
        return {p: got[p] for p in c.expect["probes"]}

    def _left(self) -> Optional[float]:
        """Seconds to the mesh deadline, or None when there is none."""
        return None if self.deadline is None else self.deadline - self.now()

    def _nap(self, s: float) -> None:
        left = self._left()
        s = s if left is None else min(s, left)
        if s > 0:
            self.sleep(s)

    def _mark(self, c: Cycle, edge: str) -> None:
        if self.timeline is not None:
            self.timeline.mark(f"cycle {c.name}", "cycle", c.device, edge=edge)

    # ── the cycle ────────────────────────────────────────────────────────────

    def run(self, c: Cycle, step: Optional[int]) -> dict:
        """One cycle, to its row. Never raises for what the host or the app did."""
        row = self._row(c, step)
        t0 = self.now()
        state = {"out": False, "before": False}      # is the app in the background; was the first still taken
        screen = self.screens.get(c.device)
        part = self._part
        if part is None:
            from ciris_harness import harness_ports as ports  # noqa: PLC0415
            try:
                part = ports.host().lifecycle
            except Exception:  # noqa: BLE001 — an adapter that does not import is a part that is not there
                part = None
        bad: list = []
        try:
            if screen is None:
                raise _Ends("unimplemented", f"device {c.device} is not driven by this process")
            if part is None:
                raise _Ends("unimplemented", NO_PART)
            missing = [m for m in c.needs() if not callable(getattr(part, m, None))]
            if missing:
                raise _Ends("unimplemented", f"the host's `lifecycle` part has no {missing}, which this cycle's "
                                             f"`expect` needs (it calls {c.needs()})")
            self._judge(c, row, screen, part, state, bad)
        except _Ends as e:
            bad.append((e.status, e.why))
            if state["out"]:                          # never leave what follows to a backgrounded app
                state["out"] = False
                self._mark(c, "foreground")
                try:
                    part.foreground(c.device, screen)
                except Exception:  # noqa: BLE001 — the cycle already has its error; this was only the way back
                    pass
        if state["before"]:
            if self.camera is not None:
                self.camera.take(moments(c)[1], step)
        else:
            self._no_stills(c, moments(c), f"cycle {c.name} did not run: " + "; ".join(w for _, w in bad))
        row["status"] = worst(s for s, _ in bad)
        row["why"] = "; ".join(w for _, w in bad)
        row["seconds"] = round(self.now() - t0, 1)
        return self._close(c, row)

    def _judge(self, c: Cycle, row: dict, screen, part, state: dict, bad: list) -> None:
        ex = c.expect
        d = c.device
        # 1. what it is before
        before = None
        if ex.get("same_process"):
            before = row["process_before"] = self._process(part, c, screen)
        if ex.get("session") and not self._call(part, "session", d, screen):
            raise _Ends("error", "the host's lifecycle.session answered false before the cycle: the session was "
                                 "already dead, so the cycle cannot judge a resume")
        if self.camera is not None:
            self.camera.take(moments(c)[0], row["step"])
        state["before"] = True
        # 2. to the background, and held there
        since_bg, t_bg = self.wall(), self.now()
        row["background_at"] = round(since_bg, 3)
        self._mark(c, "background")
        state["out"] = True                   # from here the app may be away: a `background` that raises is not known
        if not self._call(part, "background", d, screen):
            state["out"] = False              # the host says it did not send it
            raise _Ends("error", "the host's lifecycle.background declined (it answered false): the app was not "
                                 "sent to the background")
        pat = re.compile(ex["background_line"]) if ex.get("background_line") else None
        seen = None
        while True:
            if pat is not None and seen is None and any(pat.search(x) for x in self._lines(part, c, screen, since_bg)):
                seen = self.now() - t_bg
            left = c.hold_s - (self.now() - t_bg)
            if left <= 0:
                break
            if self._left() is not None and self._left() <= 0:
                row["held_s"] = _secs(self.now() - t_bg)
                raise _Ends("error", f"the mesh deadline cut the hold at {row['held_s']:g} s of {c.hold_s:g} s; "
                                     "the cycle was not judged")
            self._nap(left if pat is None or seen is not None else min(left, self.poll_s))
        row["held_s"] = _secs(self.now() - t_bg)
        row["background_line_s"] = _secs(seen)
        if pat is not None and seen is None:
            bad.append(("fail", f"background_line /{ex['background_line']}/ was not seen in the log in the "
                                f"{row['held_s']:g} s the app was in the background"))
        # 3. back, and whole again within resume_within_s
        since_fg, t_fg = self.wall(), self.now()
        row["foreground_at"] = round(since_fg, 3)
        self._mark(c, "foreground")
        state["out"] = False
        if not self._call(part, "foreground", d, screen):
            raise _Ends("error", "the host's lifecycle.foreground declined (it answered false): the app was left "
                                 "in the background")
        pat = re.compile(ex["foreground_line"]) if ex.get("foreground_line") else None
        probes = ex.get("probes") or []
        line_at, probes_at, last = None, None, None
        while pat is not None or probes:
            if pat is not None and line_at is None and any(pat.search(x)
                                                           for x in self._lines(part, c, screen, since_fg)):
                line_at = self.now() - t_fg
            if probes and probes_at is None:
                last = self._probes(part, c, screen)
                if all(v is True for v in last.values()):
                    probes_at = self.now() - t_fg
            if (pat is None or line_at is not None) and (not probes or probes_at is not None):
                break
            waited = self.now() - t_fg
            if waited >= c.resume_within_s:
                break
            if self._left() is not None and self._left() <= 0:
                raise _Ends("error", f"the mesh deadline cut the wait for the resume at {waited:.1f} s of "
                                     f"{c.resume_within_s:g} s; the cycle was not judged")
            self._nap(min(self.poll_s, c.resume_within_s - waited))
        row["foreground_line_s"], row["probes_s"] = _secs(line_at), _secs(probes_at)
        waited = self.now() - t_fg
        if pat is not None and line_at is None:
            bad.append(("fail", f"foreground_line /{ex['foreground_line']}/ was not seen in the log within "
                                f"{c.resume_within_s:g} s of the return (waited {waited:.1f} s)"))
        if probes and probes_at is None:
            down = [p for p, v in (last or {}).items() if v is not True]
            said = json.dumps(last, sort_keys=True, default=str)
            bad.append(("fail", f"probe(s) {down} were not true within {c.resume_within_s:g} s of the return "
                                f"(waited {waited:.1f} s; last answer {said})"))
        # 4. the same process
        if before is not None:
            after = row["process_after"] = self._process(part, c, screen)
            why = restarted(before, after)
            if why:
                bad.append(("fail", why))
        # 5. nothing that says a second start, from the background call on
        if ex.get("absent"):
            lines = self._lines(part, c, screen, since_bg)
            for i, a in enumerate(ex["absent"]):
                rx = re.compile(a)
                hit = next((x for x in lines if rx.search(x)), None)
                if hit is not None:
                    bad.append(("fail", f"absent[{i}] /{a}/ matched a line logged after the app went to the "
                                        f"background: {self._quote(hit)!r}"))
        # 6. the session the first run made
        if ex.get("session") and not self._call(part, "session", d, screen):
            bad.append(("fail", "the host's lifecycle.session answered false after the return: the session the "
                                "first run made no longer works"))


# ─── the leg's row ───────────────────────────────────────────────────────────

def _said(row: dict) -> str:
    """One cycle in a sentence, for the leg's row."""
    if row.get("status") != "pass":
        return f"{row.get('name')}: {row.get('status')} ({row.get('why')})"
    times = [f"{label} {row[k]:g} s" for k, label in (("background_line_s", "background line after"),
                                                      ("foreground_line_s", "foreground line after"),
                                                      ("probes_s", "probes true after")) if row.get(k) is not None]
    return f"{row.get('name')}: resumed" + (f" ({', '.join(times)})" if times else "")


def leg_row(record_path: Path, wanted: list, first_run_verdict: str) -> dict:
    """The leg record's `cycles` row, from the record the first run wrote: every cycle's own row under `cycles`,
    and the worst status as the row's verdict. A first run that passed and left no row for a cycle is an `error`,
    by name; one that did not pass and left none is a `fail`, not attempted."""
    try:
        doc = json.loads(Path(record_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        doc = None
    found = doc.get("cycles") if isinstance(doc, dict) and isinstance(doc.get("cycles"), list) else []
    by_name = {r.get("name"): r for r in found if isinstance(r, dict)}
    rows = []
    for c in wanted:
        row = by_name.get(c.name)
        if row is None:
            row = {"name": c.name, "kind": c.kind, "device": c.device, "after": c.after, "step": None,
                   "hold_s": c.hold_s, "resume_within_s": c.resume_within_s, "held_s": None,
                   "background_line_s": None, "foreground_line_s": None, "probes_s": None, "process_before": None,
                   "process_after": None, "probes": list(c.expect.get("probes") or []), "background_at": None,
                   "foreground_at": None, "seconds": 0.0}
            if first_run_verdict == "pass":
                row.update(status="error", why=f"the first run passed, and its record ({Path(record_path).name}) "
                                               f"has no row for cycle {c.name}")
            else:
                row.update(status="fail", why=f"{NOT_ATTEMPTED}: the first run ended {first_run_verdict} and left "
                                              "no row for this cycle")
        rows.append(row)
    ok = [r for r in rows if r.get("status") == "pass"]
    return {"name": "cycles", "verdict": worst(str(r.get("status")) if r.get("status") in WORST else "error"
                                               for r in rows),
            "seconds": round(sum(float(r.get("seconds") or 0) for r in rows), 1),
            "detail": f"{len(ok)} of {len(rows)} cycle(s) resumed; " + "; ".join(_said(r) for r in rows),
            "cycles": rows}


def for_ab(leg_doc: Optional[dict]) -> list:
    """An arm's cycles as the A/B comparison shows them: each row's name and device, and AB_MEMBERS."""
    row = next((m for m in ((leg_doc or {}).get("mode") or []) if m.get("name") == "cycles"), None)
    return [{"name": r.get("name"), "device": r.get("device"), **{k: r.get(k) for k in AB_MEMBERS}}
            for r in (row or {}).get("cycles") or [] if isinstance(r, dict)]
