"""Scroll reach: on every screen a run visits, everything tagged can be scrolled onto the screen.

    ciris-harness run chat_with_person --test-url http://127.0.0.1:9091 --node-url ... --scroll-reach
    ciris-harness run new_id --test-url ... --scroll-reach --scroll-reach-exempt '^menu_' --scroll-reach-exempt '_drawer$'

WHY. CIRISClient 0.6.15, Android: the owner could not scroll People down to a request that had arrived under the add
card. Over an empty contact list the screen drew the card and the requests into a container that did not scroll, and
on a phone the request sat below the fold with no way to reach it. Nothing in a run saw it: a step presses what the
card names, and a control nobody presses is never asked to be reachable. The owner's rule was "make sure we can
scroll everywhere". This is that rule, run: a run with `--scroll-reach` sweeps each screen it visits.

THE SWEEP. After a step, when the screen draws a tag this run has not yet judged on that screen, the sweep reads the
tree, then scrolls down until the Screen says it can go no further (its `scroll_to` raises: the end, or nothing that
scrolls), reading the tree after each move; then up to the top the same way, then back down to about where it began,
so the next step finds the screen as it was left. A Screen that also answers `scrollables()` (the names of its
drivable containers) is swept once per container, each scroll naming it (`scroll_to(..., container=name)`), so a
second list beside the first is swept too; without it the app's own choice of container is swept. The bound
(`SCROLLS` moves each way) is only against a Screen that never says it is at the end.

WHAT IS JUDGED. An element is REACHED when some tree read during the sweep has it on screen: its `visible` member when
the Screen's elements have one, else a width and a height above zero. An element composed and never reached is:
  - `no_area`  when every read that held it put its top strictly between the top and the bottom of what was on screen
               in that read: it is inside the window with no area, a marker drawn at zero size (a state tag), not
               something below the fold. Recorded, not a failure.
  - exempt     when its tag matches a `--scroll-reach-exempt` pattern (a regex): a closed drawer composed off screen,
               a row of chips that scrolls across. Recorded, not a failure.
  - UNREACHED  otherwise. The run fails and names the screen, the step after which it was swept, and the tags.
A screen whose elements carry neither `visible` nor a size cannot be judged: that is an `error`, never a pass.

COST AND BOUNDS. Each tag is judged once per screen, so a screen is swept again only when it draws something new; at
most `SWEEPS_PER_SCREEN` sweeps per screen. A sweep moves at most `SCROLLS` times each way.

WHAT THIS DOES NOT SEE. Elements nothing has composed: a lazy list composes only what is near its viewport, so a row
far down is judged only once the sweep has scrolled to it (a list that cannot be scrolled leaves its later rows
uncomposed and unjudged). A control under an overlay (drawn, on screen, and covered). Horizontal reach. The window is
the leg's: run it on the compact leg (an Android phone) to judge a phone's fold.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Optional

#: The most moves one way in one sweep, against a Screen that never says it is at the end (card_drive.SCROLLS).
SCROLLS = 24
#: A screen is swept again when it draws a tag not yet judged there, at most this many times a run.
SWEEPS_PER_SCREEN = 4
#: The tag a sweep's scroll names; the app only uses it in what it answers.
PROBE = "scroll_reach"


class ScrollReachError(RuntimeError):
    """The sweep could not judge (a Screen whose elements say neither `visible` nor a size)."""


@dataclass
class _Read:
    """One tree read: tag -> (on screen, top) and the span of what was on screen."""
    on: dict
    top: Optional[float]
    bottom: Optional[float]


def _on_screen(e) -> Optional[bool]:
    v = getattr(e, "visible", None)
    if isinstance(v, bool):
        return v
    w, h = getattr(e, "width", None), getattr(e, "height", None)
    if w is None or h is None:
        return None
    return w > 0 and h > 0


def read(elements: Iterable) -> _Read:
    on: dict = {}
    tops, bottoms = [], []
    for e in elements:
        tag = getattr(e, "test_tag", "") or ""
        if not tag:
            continue
        o = _on_screen(e)
        if o is None:
            raise ScrollReachError(f"`{tag}` says neither `visible` nor a width and a height: what is on screen "
                                   "cannot be told from what is composed")
        y = getattr(e, "y", None)
        on[tag] = (on.get(tag, (False, None))[0] or o, y)
        if o and y is not None:
            tops.append(y)
            bottoms.append(y + (getattr(e, "height", 0) or 0))
    return _Read(on, min(tops) if tops else None, max(bottoms) if bottoms else None)


@dataclass
class Finding:
    screen: str
    device: str
    step: Optional[int]
    container: Optional[str]
    unreached: list
    no_area: list = field(default_factory=list)
    exempt: list = field(default_factory=list)
    moves: dict = field(default_factory=dict)
    end: str = ""

    def as_dict(self) -> dict:
        return {"screen": self.screen, "device": self.device, "step": self.step, "container": self.container,
                "unreached": self.unreached, "no_area": self.no_area, "exempt": self.exempt, "moves": self.moves,
                "end": self.end}


class ScrollReach:
    """A run's `after_step` hook. `drv` is a harness_ports.Screen. `exempt` are regexes of tags never failed."""

    def __init__(self, drv, device: str = "app", exempt: Iterable[str] = (), scrolls: int = SCROLLS,
                 per_screen: int = SWEEPS_PER_SCREEN, settle_s: float = 0.25, log: Callable = print,
                 sleep: Callable = time.sleep):
        self.drv, self.device, self.scrolls, self.per_screen = drv, device, scrolls, per_screen
        self.settle_s, self.log, self.sleep = settle_s, log, sleep
        try:
            self.exempt = [re.compile(p) for p in exempt]
        except re.error as e:
            raise ScrollReachError(f"--scroll-reach-exempt: not a regular expression: {e}") from None
        self.judged: dict = {}        # screen -> tags judged there
        self.sweeps: dict = {}        # screen -> sweeps taken there
        self.sweeps_done: list = []   # every sweep, as a Finding (unreached may be empty)
        self.error: Optional[str] = None

    # ── the hook ─────────────────────────────────────────────────────────────

    def after_step(self, step=None) -> None:
        if self.error is not None:
            return
        try:
            screen = str(self.drv.screen() or "")
            tags = {getattr(e, "test_tag", "") for e in self.drv.tree()} - {""}
            new = tags - self.judged.get(screen, set())
            if not new or self.sweeps.get(screen, 0) >= self.per_screen:
                return
            self.sweeps[screen] = self.sweeps.get(screen, 0) + 1
            for f in self.sweep(screen, getattr(step, "n", None)):
                self.sweeps_done.append(f)
                if f.unreached:
                    self.log(f"scroll reach: on {screen} after step {f.step}, out of reach"
                             + (f" in {f.container}" if f.container else "") + ": " + ", ".join(f.unreached))
        except ScrollReachError as e:
            self.error = f"{self.device}: {e}"

    # ── one screen ───────────────────────────────────────────────────────────

    def _containers(self) -> list:
        fn = getattr(self.drv, "scrollables", None)
        if fn is None:
            return [None]
        try:
            names = [str(n) for n in (fn() or []) if n]
        except Exception:  # noqa: BLE001 — a Screen that cannot list its containers: the app's own choice is swept
            return [None]
        return names or [None]

    def _scroll(self, direction: str, container: Optional[str]) -> Optional[str]:
        """One move; None when it moved, else what the Screen said (the end, or nothing to scroll)."""
        try:
            if container is None:
                self.drv.scroll_to(PROBE, direction=direction)
            else:
                self.drv.scroll_to(PROBE, direction=direction, container=container)
        except Exception as e:  # noqa: BLE001 — the Screen's way of saying it can go no further
            return str(e) or type(e).__name__
        if self.settle_s:
            self.sleep(self.settle_s)
        return None

    def sweep(self, screen: str, step_n: Optional[int] = None) -> list:
        out = []
        for container in self._containers():
            reads = [read(self.drv.tree())]
            moves = {"down": 0, "up": 0, "back": 0}
            end = ""
            for direction in ("down", "up"):
                for _ in range(self.scrolls):
                    why = self._scroll(direction, container)
                    if why is not None:
                        end = end or why
                        break
                    moves[direction] += 1
                    now = str(self.drv.screen() or "")
                    if now != screen:
                        raise ScrollReachError(f"scrolling {screen} took the app to {now}: a scroll navigated")
                    reads.append(read(self.drv.tree()))
                else:
                    end = end or f"no end after {self.scrolls} moves {direction}"
            # back to about where the screen was left: it started `down` moves above the bottom
            for _ in range(max(0, moves["up"] - moves["down"])):
                if self._scroll("down", container) is not None:
                    break
                moves["back"] += 1
            out.append(self._judge(screen, step_n, container, reads, moves, end))
        return out

    def _judge(self, screen, step_n, container, reads: list, moves: dict, end: str) -> Finding:
        composed: set = set()
        reached: set = set()
        inside: dict = {}            # tag -> every read that held it put it inside the span with no area
        for r in reads:
            for tag, (on, y) in r.on.items():
                composed.add(tag)
                if on:
                    reached.add(tag)
                    continue
                within = (y is not None and r.top is not None and r.bottom is not None and r.top < y < r.bottom)
                inside[tag] = inside.get(tag, True) and within
        self.judged.setdefault(screen, set()).update(composed)
        unreached, no_area, exempt = [], [], []
        for tag in sorted(composed - reached):
            if any(p.search(tag) for p in self.exempt):
                exempt.append(tag)
            elif inside.get(tag):
                no_area.append(tag)
            else:
                unreached.append(tag)
        return Finding(screen, self.device, step_n, container, unreached, no_area, exempt, moves, end)

    # ── the verdict ──────────────────────────────────────────────────────────

    @property
    def unreached(self) -> list:
        return [f for f in self.sweeps_done if f.unreached]

    def verdict(self) -> tuple:
        """("pass" | "fail" | "error", why or None)."""
        if self.error is not None:
            return "error", f"scroll reach could not judge: {self.error}"
        bad = self.unreached
        if bad:
            return "fail", "scroll reach: tagged elements no scroll brings on screen: " + "; ".join(
                f"{f.screen}" + (f" ({f.container})" if f.container else "") + f" after step {f.step}: "
                + ", ".join(f.unreached) for f in bad)
        return "pass", None

    def as_dict(self) -> dict:
        v, why = self.verdict()
        return {"verdict": v, "why": why, "screens": sorted(self.judged), "sweeps": len(self.sweeps_done),
                "findings": [f.as_dict() for f in self.sweeps_done if f.unreached or f.no_area or f.exempt],
                "says": "each screen a run visited, scrolled to its ends; an element composed and never on screen "
                        "is out of reach unless it sits inside the window with no area (no_area) or is exempt"}


def from_args(args, drv, device: str = "app", log: Callable = print) -> Optional[ScrollReach]:
    """The hook a run's `--scroll-reach` asks for, or None."""
    if not getattr(args, "scroll_reach", False):
        return None
    return ScrollReach(drv, device=device, exempt=getattr(args, "scroll_reach_exempt", None) or (), log=log)


def add_args(p: Any) -> None:
    p.add_argument("--scroll-reach", action="store_true",
                   help="sweep every screen the run visits: scroll each drivable container to its ends and fail "
                        "when a tagged element is never brought on screen (scroll_reach.py). Run it on the compact "
                        "leg to judge a phone's fold")
    p.add_argument("--scroll-reach-exempt", action="append", metavar="REGEX",
                   help="a tag pattern scroll reach never fails (a closed drawer composed off screen); repeatable")
