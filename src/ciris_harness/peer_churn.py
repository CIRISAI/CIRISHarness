"""The `seat_peer_memory` case (CIRISEdge#1117): does a seat's memory grow with the number of peers that EVER opened a
session with it? On 0.6.7 (edge 47.2.3) a seat keeps the full replication state of every peer that ever connected
(about 1.7 to 3.4 MB each) until the process exits. This is the native provider's port of CIRISServer's own case
(`next/0.6.8` f67af51b, harness/native/scenarios.py `stage_churn` + `stage_seat_memory`, scenario
`seat_peer_memory`): the same waits, the same samples, the same option names, run by the engine on loopback.

    scenario:                       # in a run spec; or dispatch mode `run`, target `seat_peer_memory` (the defaults)
      name: seat_peer_memory
      churn: 200                    # throwaway peers (the server's --churn)
      churn_wave: 8                 # alive at once (--churn-wave)
      settle: 120                   # seconds after the last one is gone before the settled read (--settle)
      peer_heap_kb: 64              # KiB the seat may still hold per peer ever seen (--peer-heap-kb)
      connected_heap_mb: 48         # MiB over the baseline the seat may hold WHILE peers come and go (fixed)
      sample_every: 100             # a reading every this many peers
      returning: 3                  # throwaways whose homes are kept and that come back (0: no second half)
      per_peer_s: 1.0               # measured wall seconds per peer at this wave; the cap check uses it

THE SEAT. One node, a private root (`--bootstrap none`), claimed over the console claim, as the server's `seat-pair`
canonical is. Its baseline heap is read before any peer.

EACH THROWAWAY (the server's `stage_churn.one`, mirrored): a fresh home under <work>/churn/<id>/home; boots
bootstrapped ONLY to the seat's loopback transport (anything else is refused before the process starts); is claimed
by a fresh person (`identity create`, `claim`); `POST /v1/federation/announce`; then the run waits, up to 60 s every
2 s, until the SEAT answers 200 on `GET /v1/federation/peers/{its key_id}`. That is the arrival signal the server's
rig uses; the node has no "first sync complete" signal, so "arrived" means "the seat holds its announce", no more.
Then SIGKILL (no clean stop: a CI runner ends that way) and the home is deleted; its log stays for the record.

THE SAMPLES (the server's `_seat_sample`): `GET /v1/node/diagnostics/memory` (loopback only) gives
`mallinfo2.uordblks` (heap in use), `mallinfo2.hblkhd` and `proc.RssAnon`; `GET /v1/federation/metrics` gives
`metrics_totals.mesh_node_repl_started` / `_ended` (sessions started, ended, live), and any counter named like a
kept-session gauge when the node has one (edge is adding them with its fix; read only if present). Readings: the
baseline, every `sample_every` peers, right after the last, and after `settle`. Each has its wall time, mesh time and
peer count.

THE VERDICT. `mallinfo2` is glibc's: on macOS (and any non-gnu build) the route answers `mallinfo2: null` with a note,
and the case is `unimplemented`, naming the OS and the note, never a pass; macOS's `ps` resident size is recorded as
a number only. On glibc: `fail` when the settled heap over the baseline exceeds `peer_heap_kb` KiB times the peers
that arrived, or when a reading while peers come and go exceeds the baseline by more than `connected_heap_mb`, each
failure naming the measured KiB per peer; `error` when fewer than nine in ten throwaways arrived (the seat was not
loaded as asked, as the server says); else `pass`.

KNOWN RED. A run spec's `known_red:` (and the manifest's `known_red` file) may list
`{case: seat_peer_memory, issue: CIRISEdge#1117, versions: ["0.6.7"]}`. When the binary's version is listed and the
memory step fails, the step is listed still red by its issue and does not fail the run (as a native suite's
KNOWN_RED step), unless the run asked `include_known_red`, which makes it a fail naming the issue. When it passes,
the step is `fixed` (take the mark off), a fail under `strict`. Both come out in the workflow's `known_red` output.

THE SECOND HALF (returning peers). The first `returning` throwaways keep their homes. After the settled read each is
started again on its home (same key, bootstrapped only to the seat), announces, and must (a) be answered 200 by the
seat for its key and (b) open a replication session again (its own `mesh_node_repl_started` >= 1) and go quiet (its
received-row counters unchanged for `quiet_s`). That is the weakest honest "synced again": the node says nothing
stronger. Legs: `after_settle` (the 0.6.7 seat still keeps their state) and `after_seat_restart` (the seat is stopped
and started on its home: the only drop of kept state a 0.6.7 seat offers is its process ending). The leg the issue
asks for, `after_seat_drop` (the RUNNING seat dropped a gone peer's state), is unimplemented by name: no node route
forces the drop and no gauge says it happened. Asking for it (`return_after_drop: true`) makes the case
`unimplemented`; it is listed in the record either way.

THE SEAT TOOLS (optional). `seat_tools: "package.module:function"` names a consumer's function
`walk(pid: int, args: list[str]) -> dict` (CIRISServer's heap walker reads /proc/<pid>/maps and mem, so Linux only).
It is imported by name (the consumer's checkout on PYTHONPATH, as the adapters module is) and called ONCE, on the
settled seat (after the settled reading, before the returning legs restart it), with the seat's pid and
`seat_tools_args`, in a thread bounded by `seat_tools_timeout_s` (30). Its dict is the record's `seat_tools.result`.
One that cannot be imported, raises, times out or returns a non-dict is recorded as `seat_tools.error` with a brief
message; it changes the verdict (to `error`) only when `seat_tools_required` is true.

THE HOLDINGS (optional). `holdings: "package.module:function"` names a consumer's probe
`holdings(home: Path) -> dict[str, list[str]]` (family -> ids; it reads the peer's store read-only). Each throwaway
that arrived is polled on its home BEFORE it is SIGKILLed: quiet is the total count unchanged for `holdings_quiet_s`
(10), sampled every `holdings_every_s` (2), given up at `holdings_cap_s` (180). The peer's row keeps `holdings`:
{families, count, quiet_after_s, capped, samples}, or the probe's error. The holdings are a record, not a verdict:
a probe that raises or answers malformed on one peer is that peer's `holdings.error`; a probe that cannot be
imported at all makes the case `error`, since the record the run asked for cannot exist.

THE CAP. The case runs inside the mesh window. `estimate_s` is the EXPECTED mesh time: the seat's boot,
`churn x per_peer_s`, the settle and the returning legs, plus the optional steps: a quiet store's holdings wait
(`holdings_quiet_s + holdings_every_s`) per wave, and `seat_tools_timeout_s` once. `resolve` refuses an estimate past
the cap, naming how many peers fit. The worst case is the run-time guard's: before each wave, the time left must
hold that wave at its worst (its peers, and `holdings_cap_s` when the holdings are on), the settle, the seat tools'
bound, the returning legs and a teardown margin. When it cannot, the churn stops there, and the case is `error`
(never a pass), naming how many of the asked peers ran and why.

REACH. `reach: private` (the default) is all of the above. `reach: canonical` boots NO seat: each throwaway starts
the way a shipped install starts, `--home H --listen 0.0.0.0:P` and no `--bootstrap` (the port is its own so a wave
fits one runner; the bind is the shipped default's), so it dials the production canonical (card_reach `canonical`).
Its own guard refuses a throwaway that names a `--bootstrap`, any other argument, or the private mode's
environment. A throwaway is claimed and announces as in the private mode; its arrival is read from its OWN side,
since no seat route answers us: it has `arrived` when its own `metrics_totals.mesh_node_repl_started` is at least 1
(a replication task started on an attributed link; with no bootstrap and no dial hint published, its only partners
are the canonical seats) AND its `mesh_row_admitted` is more than 0 and unchanged for `sync_quiet_s` (15), sampled
every `sync_every_s` (2), given up at `sync_cap_s` (600): its first sync has finished. That is the peer's side only:
it cannot show the seat recorded the peer; the seat's side is the attached readings (the 10% session rule). Each
peer makes the production seat serve a whole first sync, so the defaults are few peers (`churn` 8) and a slow,
unmeasured `per_peer_s` (30); the record keeps the rows admitted in all. The
harness takes NO seat reading: the record's `seat` is {readings: external}, `phases` gives each phase's UTC start
and end (baseline, churn with per-wave times and departed peers, last, settle, settled; each held by the run, the
settled window too, before teardown), and the memory step is
`unimplemented` until `ciris-harness churn attach` judges the seat's readings, taken outside by whoever may read the
seat, against those phases (attach, below). The returning legs, the seat restart and the seat tools need a seat the
harness owns: asking for them is `unimplemented` by name. The cap, the TTL, the wave guard, teardown and the
holdings apply as in the private mode.
"""

from __future__ import annotations

import argparse
import calendar
import hashlib
import json
import math
import platform
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable, Optional

from ciris_harness import harness_config as hc
from ciris_harness import native
from ciris_harness import teardown as td

NAME = "seat_peer_memory"
ISSUE = "CIRISEdge#1117"
STEP = f"{NAME}:per_peer"
ROUTE_MEMORY = "/v1/node/diagnostics/memory"
ROUTE_METRICS = "/v1/federation/metrics"
#: The settings, their defaults, and their types (the server's option names where it has one).
DEFAULTS = {"name": NAME, "churn": 200, "churn_wave": 8, "settle": 120, "peer_heap_kb": 64.0,
            "connected_heap_mb": 48.0, "sample_every": 100, "returning": 3, "per_peer_s": 1.0,
            "arrive_timeout_s": 60.0, "quiet_s": 2.0, "return_after_drop": False,
            # the seat-tools hook, called once on the settled seat ("" = none)
            "seat_tools": "", "seat_tools_args": [], "seat_tools_timeout_s": 30.0, "seat_tools_required": False,
            # the holdings probe, polled on each throwaway before its teardown ("" = none)
            "holdings": "", "holdings_quiet_s": 10.0, "holdings_every_s": 2.0, "holdings_cap_s": 180.0,
            # where the seat is: the harness's own private root, or the production canonical (readings external)
            "reach": "private", "reading_window_s": 60.0, "session_tolerance_pct": 10.0,
            # reach: canonical's arrival: the peer's first sync has finished (rows admitted, then quiet)
            "sync_quiet_s": 15.0, "sync_every_s": 2.0, "sync_cap_s": 600.0}
#: Under `reach: canonical`, defaults that differ from the private seat's: few peers (each makes the production seat
#: serve a whole first sync, about 24 MB at today's store size), and a conservative wall time per peer for that
#: sync (not measured; a guess, made a setting). The run-time guard holds a wave's worst case (sync_cap_s) anyway.
CANONICAL_DEFAULTS = {"churn": 8, "per_peer_s": 30.0}
#: The bound of a peer's first-sync wait (seconds).
SYNC_CAP_MAX_S = 3600.0
#: The two reaches. Anything else is refused by name.
REACHES = ("private", "canonical")
#: Settings only `reach: canonical` reads (refused under `private`, where they would do nothing).
CANONICAL_ONLY = ("reading_window_s", "session_tolerance_pct", "sync_quiet_s", "sync_every_s", "sync_cap_s")
#: Settings only a seat the harness owns reads (refused under `canonical` when given: nothing samples it).
PRIVATE_ONLY = ("sample_every",)
#: The phases of a `reach: canonical` run, in order; a reading's `label` is one of them.
PHASES = ("baseline", "churn", "last", "settle", "settled")
#: Each phase's name in the private mode's readings, which `judge` reads.
JUDGE_PHASE = {"baseline": "baseline", "churn": "progress", "last": "last", "settle": "settle",
               "settled": "settled"}
#: The members of a line in an attached readings file.
READING_KEYS = {"at", "memory", "metrics", "label"}
#: The blocks of the metrics answer kept whole in a reading when present (edge adds them with its fix).
KEPT_BLOCKS = ("replication_sessions", "persist_ask")
RFC3339_UTC = re.compile(r"^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(\.\d{1,9})?(Z|\+00:00)$")
#: The bounds of the optional steps' times (seconds): one call of the seat tools, and one peer's holdings wait.
SEAT_TOOLS_MAX_S = 600.0
HOLDINGS_CAP_MAX_S = 900.0
#: Wall seconds per peer, wave 8, claim + announce + arrival + SIGKILL: 0.15 on an Apple-silicon desktop with
#: ciris-server 0.6.7 (30 peers in 4.4 s, 2026-12-10), 0.335 on the server's Linux bench (200 in 67 s, next/0.6.8).
#: The default `per_peer_s` (1.0) is three times the Linux figure: headroom for a shared runner. At the defaults a
#: 20-minute mesh holds `max_churn` = 840 peers; 200 need about 560 s.
MEASURED_PER_PEER_S = {"darwin-arm64-0.6.7": 0.15, "linux-server-bench-0.6.8": 0.335}
#: Seconds the cap check allows for the seat's boot and claim, and for one returning peer's start and wait.
SEAT_BOOT_S = 30.0
RETURN_S = 30.0
MAX_CHURN = 5000
#: Seconds the run-time guard keeps for the teardown after the case (stopping the seat and the kept homes).
TEARDOWN_S = 30.0
#: Fewer than this fraction of the throwaways arrived: the seat was not loaded as asked.
LOADED_FRACTION = 0.9
NOT_COVERED = {"after_seat_drop": "a returning peer after the RUNNING seat dropped its kept state: no node route "
                                  "forces the drop and no gauge says it happened (edge adds the gauges with its fix)"}
#: A kept-session gauge, when the node has one (edge adds them with its fix). Not `mesh_node_verdict_kept*`: those
#: count link verdicts, not sessions held.
GAUGE = re.compile(r"(?:session|repl)s?_(?:kept|live|held)|(?:kept|held)_(?:session|repl)")
LOOPBACK = re.compile(r"^127\.\d+\.\d+\.\d+:\d+$")
ADDRESS = re.compile(r"(?<![\w.])(\d{1,3}(?:\.\d{1,3}){3}):(\d{2,5})\b")
URL = re.compile(r"\b(?:https?|wss?)://([A-Za-z0-9.\-\[\]:]+)")
LOCAL_HOSTS = ("127.", "0.0.0.0", "localhost", "[::1]", "::1")


class ChurnError(ValueError):
    """The case's settings are malformed or cannot fit the cap; the message names the member."""


# ── settings, and the cap ────────────────────────────────────────────────────

def settings(doc) -> dict:
    """A run spec's `scenario:` (or None / the name alone) to the full settings, checked by name."""
    if doc is None or doc == NAME:
        doc = {}
    if not isinstance(doc, dict):
        raise ChurnError(f"`scenario` is {{name: {NAME}, ...settings}}, not {doc!r}")
    name = doc.get("name", NAME)
    if name != NAME:
        raise ChurnError(f"scenario.name: the native provider has one built-in scenario, {NAME!r}, not {name!r}")
    bad = sorted(set(doc) - set(DEFAULTS))
    if bad:
        raise ChurnError(f"scenario: unknown member(s) {bad}; {NAME} takes {sorted(DEFAULTS)}")
    reach = doc.get("reach", "private")
    if reach not in REACHES:
        raise ChurnError(f"scenario.reach is one of {list(REACHES)}, not {reach!r}")
    if reach == "private":
        bad = sorted(k for k in CANONICAL_ONLY if k in doc)
        if bad:
            raise ChurnError(f"scenario: {bad} read only under reach: canonical; drop them or set the reach")
    else:
        bad = sorted(k for k in PRIVATE_ONLY if k in doc)
        if bad:
            raise ChurnError(f"scenario: {bad} sample a seat the harness owns; under reach: canonical the seat's "
                             "readings are taken outside (churn attach), so drop them")
    s = {**DEFAULTS, **doc}
    if reach == "canonical":
        if "returning" not in doc:
            s["returning"] = 0                # the returning legs need a seat the harness owns; asked for, unimplemented
        for k, v in CANONICAL_DEFAULTS.items():
            if k not in doc:
                s[k] = v
    for k in ("churn", "churn_wave", "sample_every", "returning"):
        v = s[k]
        if isinstance(v, bool) or not isinstance(v, int):
            raise ChurnError(f"scenario.{k} is a whole number, not {v!r}")
    for k in ("settle", "peer_heap_kb", "connected_heap_mb", "per_peer_s", "arrive_timeout_s", "quiet_s"):
        v = s[k]
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v < 0:
            raise ChurnError(f"scenario.{k} is a number of 0 or more, not {v!r}")
    if not isinstance(s["return_after_drop"], bool):
        raise ChurnError(f"scenario.return_after_drop is a boolean, not {s['return_after_drop']!r}")
    if not 1 <= s["churn"] <= MAX_CHURN:
        raise ChurnError(f"scenario.churn is 1 to {MAX_CHURN} throwaway peers, not {s['churn']}")
    if not 1 <= s["churn_wave"] <= 32:
        raise ChurnError(f"scenario.churn_wave is 1 to 32 peers alive at once, not {s['churn_wave']}")
    if s["sample_every"] < 1:
        raise ChurnError(f"scenario.sample_every is at least 1, not {s['sample_every']}")
    if not 0 <= s["returning"] <= min(10, s["churn"]):
        raise ChurnError(f"scenario.returning is 0 to {min(10, s['churn'])} (kept homes that come back), "
                         f"not {s['returning']}")
    if s["per_peer_s"] <= 0 or s["arrive_timeout_s"] <= 0:
        raise ChurnError("scenario.per_peer_s and scenario.arrive_timeout_s are more than 0")
    for k in ("sync_quiet_s", "sync_every_s", "sync_cap_s"):
        v = s[k]
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or not 0 < v <= SYNC_CAP_MAX_S:
            raise ChurnError(f"scenario.{k} is a number of seconds more than 0 and at most {SYNC_CAP_MAX_S:g}, "
                             f"not {v!r}")
    if not s["sync_every_s"] <= s["sync_quiet_s"] <= s["sync_cap_s"]:
        raise ChurnError(f"scenario: sync_every_s ({s['sync_every_s']:g}) <= sync_quiet_s ({s['sync_quiet_s']:g}) "
                         f"<= sync_cap_s ({s['sync_cap_s']:g}): a quiet window needs at least two samples, and the "
                         "cap must be able to hold it")
    w, tol = s["reading_window_s"], s["session_tolerance_pct"]
    if isinstance(w, bool) or not isinstance(w, (int, float)) or not math.isfinite(w) or not 0 < w <= 600:
        raise ChurnError(f"scenario.reading_window_s is a number of seconds more than 0 and at most 600, not {w!r}")
    if isinstance(tol, bool) or not isinstance(tol, (int, float)) or not math.isfinite(tol) or not 0 <= tol <= 100:
        raise ChurnError(f"scenario.session_tolerance_pct is a number from 0 to 100, not {tol!r}")
    _check_hooks(doc, s)
    return s


def _check_hooks(doc: dict, s: dict) -> None:
    """The optional steps' settings: a hook named `package.module:function` (or "" for none), its numbers bounded,
    and none of a hook's settings given without the hook (a setting that would silently do nothing)."""
    for hook in ("seat_tools", "holdings"):
        v = s[hook]
        if not isinstance(v, str) or (v and not hc.CALLABLE_RE.match(v)):
            raise ChurnError(f"scenario.{hook} names a function as `package.module:function` (or \"\" for none), "
                             f"not {v!r}")
        orphans = sorted(k for k in doc if k.startswith(hook + "_"))
        if orphans and not v:
            raise ChurnError(f"scenario: {orphans} set without scenario.{hook}; name the {hook} function or drop them")
    args = s["seat_tools_args"]
    if not isinstance(args, list) or not all(isinstance(a, str) for a in args):
        raise ChurnError(f"scenario.seat_tools_args is a list of strings, not {args!r}")
    if not isinstance(s["seat_tools_required"], bool):
        raise ChurnError(f"scenario.seat_tools_required is a boolean, not {s['seat_tools_required']!r}")
    for k, hi in (("seat_tools_timeout_s", SEAT_TOOLS_MAX_S), ("holdings_quiet_s", HOLDINGS_CAP_MAX_S),
                  ("holdings_every_s", HOLDINGS_CAP_MAX_S), ("holdings_cap_s", HOLDINGS_CAP_MAX_S)):
        v = s[k]
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or not 0 < v <= hi:
            raise ChurnError(f"scenario.{k} is a number of seconds more than 0 and at most {hi:g}, not {v!r}")
    if not s["holdings_every_s"] <= s["holdings_quiet_s"] <= s["holdings_cap_s"]:
        raise ChurnError(f"scenario: holdings_every_s ({s['holdings_every_s']:g}) <= holdings_quiet_s "
                         f"({s['holdings_quiet_s']:g}) <= holdings_cap_s ({s['holdings_cap_s']:g}): a quiet window "
                         "needs at least two samples, and the cap must be able to hold it")


def from_spec(spec: dict, target: str = "") -> Optional[dict]:
    """The case's settings when the run asks for it (a spec's `scenario:`, or the target naming it), else None."""
    if "scenario" in (spec or {}):
        return settings(spec["scenario"])
    if str(target or "").strip() == NAME:
        return settings(None)
    return None


def is_canonical(s: dict) -> bool:
    return s.get("reach", "private") == "canonical"


def _legs_s(s: dict) -> float:
    """The returning legs' time: run only on a seat the harness owns."""
    return 0.0 if is_canonical(s) else 2 * s["returning"] * RETURN_S


def _tools_s(s: dict) -> float:
    """The seat tools' bound: called only on a seat the harness owns."""
    return float(s["seat_tools_timeout_s"]) if s.get("seat_tools") and not is_canonical(s) else 0.0


def holdings_wave_s(s: dict, worst: bool = False) -> float:
    """What one wave adds for the holdings (its peers poll in parallel). Expected: a quiet store, which answers the
    same count for `holdings_quiet_s` and is seen so at the next sample. Worst: every peer polled to the cap."""
    if not s.get("holdings"):
        return 0.0
    return float(s["holdings_cap_s"]) if worst else float(s["holdings_quiet_s"] + s["holdings_every_s"])


def guard_need_s(s: dict) -> float:
    """The mesh time the run-time guard asks for before a wave: that wave at its worst, then all that must follow."""
    last = 2 * float(s["reading_window_s"]) if is_canonical(s) else 0.0      # the last and settled windows
    return (wave_worst_s(s) + holdings_wave_s(s, worst=True) + last + s["settle"] + _tools_s(s) + _legs_s(s)
            + TEARDOWN_S)


def wave_worst_s(s: dict) -> float:
    """One wave at its worst. Private: its peers at `per_peer_s`. Canonical: also no less than a peer that waits out
    its session (`arrive_timeout_s`) and then its first sync to the cap (`sync_cap_s`); a wave's peers run in
    parallel, so that is the wave's bound."""
    own = s["churn_wave"] * s["per_peer_s"]
    if not is_canonical(s):
        return own
    return max(own, float(s["arrive_timeout_s"]) + float(s["sync_cap_s"]))


def estimate_s(s: dict) -> float:
    """Seconds of mesh time the case is expected to need: the seat, the churn (with each wave's expected holdings
    wait), the settle, the seat tools' bound, the returning legs. The worst case is guard_need_s's, at run time."""
    waves = math.ceil(s["churn"] / s["churn_wave"])
    if is_canonical(s):                       # no seat to boot; the baseline and last phases are held a window each
        seat = 3 * float(s["reading_window_s"])                  # the baseline, last and settled windows
    else:
        seat = SEAT_BOOT_S + (SEAT_BOOT_S if s["returning"] else 0)
    return round(seat + s["churn"] * s["per_peer_s"] + waves * holdings_wave_s(s) + s["settle"] + _tools_s(s)
                 + _legs_s(s), 1)


def max_churn(s: dict, minutes: int) -> int:
    """The most peers whose estimate fits `minutes` of mesh time (estimate_s is a step function of the churn when
    the holdings are on, so this is a search, not a division)."""
    cap = minutes * 60
    if estimate_s({**s, "churn": 0}) > cap:
        return 0
    lo, hi = 0, int(cap // s["per_peer_s"]) + 1          # estimate_s grows with churn: the largest that fits
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if estimate_s({**s, "churn": mid}) <= cap:
            lo = mid
        else:
            hi = mid - 1
    return lo


def fit_problems(s: dict, minutes: int) -> list:
    est = estimate_s(s)
    if est <= minutes * 60:
        return []
    extra = ""
    if s.get("holdings"):
        extra += (f", holdings about {holdings_wave_s(s):g} s per wave x "
                  f"{math.ceil(s['churn'] / s['churn_wave'])} waves")
    if _tools_s(s):
        extra += f", seat tools up to {s['seat_tools_timeout_s']:g} s"
    if is_canonical(s):
        extra += (f", reach canonical: baseline, last and settled windows {s['reading_window_s']:g} s each, a wave's first "
                  f"syncs up to {s['sync_cap_s']:g} s at worst")
    return [f"{NAME}: churn {s['churn']} needs about {est:.0f} s of mesh time ({s['per_peer_s']:g} s per peer at "
            f"wave {s['churn_wave']}, settle {s['settle']:g} s, {s['returning']} returning{extra}) but the mesh is "
            f"held at most {minutes} min; at most {max_churn(s, minutes)} peers fit"]


# ── known red ────────────────────────────────────────────────────────────────

def known_red_entries(spec: dict, manifest_file: Optional[Path] = None, root: Optional[Path] = None) -> list:
    """The `known_red` entries for this case: the spec's list (or the file it names, relative to `root`), then the
    manifest's file. A file is a list, or {known_red: [...]}. Each entry is {case, issue, versions?}; a malformed
    entry is a ChurnError naming it."""
    own = (spec or {}).get("known_red") or []
    files = [manifest_file] if manifest_file is not None else []
    if isinstance(own, str):
        files.insert(0, Path(root or ".") / own)
        own = []
    raw = list(own)
    for f in files:
        if not Path(f).is_file():
            continue
        import yaml  # noqa: PLC0415
        doc = yaml.safe_load(Path(f).read_text(encoding="utf-8")) or []
        raw += list(doc.get("known_red") or []) if isinstance(doc, dict) else list(doc)
    out = []
    for i, e in enumerate(raw):
        if not isinstance(e, dict):
            raise ChurnError(f"known_red[{i}] is a mapping {{case, issue, versions}}, not {e!r}")
        if e.get("case") != NAME:
            continue
        if not isinstance(e.get("issue"), str) or not e["issue"]:
            raise ChurnError(f"known_red[{i}] ({NAME}) names no issue")
        vs = e.get("versions")
        if vs is not None and (not isinstance(vs, list) or not all(isinstance(v, str) for v in vs)):
            raise ChurnError(f"known_red[{i}] ({NAME}): versions is a list of version strings, not {vs!r}")
        out.append(e)
    return out


def mark_for(entries: list, version: str) -> Optional[dict]:
    """The known-red entry that applies to this binary's version, or None."""
    for e in entries:
        if e.get("versions") is None or version in e["versions"]:
            return e
    return None


# ── readings ─────────────────────────────────────────────────────────────────

def _kb(v) -> Optional[int]:
    try:
        return int(str(v).split()[0])
    except (TypeError, ValueError, IndexError):
        return None


def ps_rss_kb(pid: Optional[int]) -> Optional[int]:
    """The resident size `ps` reports (KiB). A number for the record only: it counts what the allocator holds,
    freed or not, and is never the verdict."""
    if not pid:
        return None
    try:
        out = subprocess.run(["ps", "-o", "rss=", "-p", str(pid)], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return _kb(out.stdout.strip())


def reduce_reading(mem_status: int, mem, met_status: int, met) -> dict:
    """The two answers of one seat reading reduced to what the case reads: heap in use (`mallinfo2.uordblks`),
    `hblkhd`, RssAnon, the route's note, sessions started, ended and live, any kept-session gauge, and the
    `data.replication_sessions` and `data.persist_ask` blocks whole when present. The private mode's samples and an
    attached reading (reach: canonical) both go through here. A value that is not a number raises ValueError or
    TypeError."""
    row: dict = {}
    mem = (mem.get("data") or mem) if isinstance(mem, dict) else {}
    m = mem.get("mallinfo2") if mem_status == 200 else None
    row["memory_status"] = mem_status
    row["uordblks"] = int(m["uordblks"]) if isinstance(m, dict) and m.get("uordblks") is not None else None
    row["hblkhd"] = int(m["hblkhd"]) if isinstance(m, dict) and m.get("hblkhd") is not None else None
    row["rss_anon_kb"] = _kb((mem.get("proc") or {}).get("RssAnon"))
    if mem.get("note"):
        row["note"] = str(mem["note"])[:200]
    data = (met.get("data") or {}) if met_status == 200 and isinstance(met, dict) else {}
    tot = (data.get("metrics_totals") or {}) if isinstance(data, dict) else {}
    started, ended = int(tot.get("mesh_node_repl_started", 0)), int(tot.get("mesh_node_repl_ended", 0))
    row["sessions"] = {"started": started, "ended": ended, "live": started - ended}
    gauges = {k: v for k, v in tot.items() if GAUGE.search(k) and isinstance(v, (int, float))}
    if gauges:
        row["gauges"] = gauges
    for block in KEPT_BLOCKS:
        if isinstance(data, dict) and isinstance(data.get(block), dict):
            row[block] = data[block]
    return row


def sample(seat: native.NativeNode, phase: str, peers: int, clock, http: Callable = native.http) -> dict:
    """One reading of the seat, as the server's `_seat_sample` takes it (memory and sessions), with its times."""
    row: dict = {"phase": phase, "peers": peers, "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                 "t_s": round(clock.now() - clock.started, 1) if clock.started else 0.0}
    st, mem = http("GET", f"{seat.url}{ROUTE_MEMORY}", timeout=20)
    st2, met = http("GET", f"{seat.url}{ROUTE_METRICS}", timeout=20)
    row.update(reduce_reading(st, mem, st2, met))
    if row["uordblks"] is None:
        row["ps_rss_kb"] = ps_rss_kb(seat.proc.pid if seat.proc else None)
    return row


def judge(readings: list, s: dict, arrived: int, os_name: str = "") -> dict:
    """The memory step's verdict from the readings: {verdict, why, kept_kb_per_peer, ...}."""
    os_name = os_name or platform.system()
    base = next((r for r in readings if r["phase"] == "baseline"), None)
    settled = next((r for r in readings if r["phase"] == "settled"), None)
    if base is None or base.get("uordblks") is None:
        note = (base or {}).get("note") or f"the route answered {(base or {}).get('memory_status')}"
        return {"verdict": "unimplemented", "why": f"the seat's {ROUTE_MEMORY} gives no mallinfo2.uordblks on "
                f"{os_name} ({note}): heap in use is glibc's count, so this case is measured on Linux only; the "
                "resident sizes in the readings are numbers, not a verdict"}
    if arrived < s["churn"] * LOADED_FRACTION:
        return {"verdict": "error", "why": f"only {arrived} of {s['churn']} throwaway peers arrived at the seat: the "
                "seat is not loaded as asked, so its memory is not the memory asked about"}
    if settled is None or settled.get("uordblks") is None:
        return {"verdict": "error", "why": "the settled reading did not happen (the mesh ended first, or the route "
                "stopped answering)"}
    b = base["uordblks"]
    kept = settled["uordblks"] - b
    per_peer_kb = round(kept / max(1, arrived) / 1024, 1)
    connected = [r for r in readings if r["phase"] in ("progress", "last") and r.get("uordblks") is not None]
    peak = max((r["uordblks"] - b for r in connected), default=0)
    out = {"baseline_bytes": b, "settled_bytes": settled["uordblks"], "kept_bytes": kept,
           "kept_kb_per_peer": per_peer_kb, "kept_bytes_per_peer": round(kept / max(1, arrived)),
           "budget_kb_per_peer": s["peer_heap_kb"], "peak_connected_over_baseline_bytes": peak,
           "connected_budget_bytes": int(s["connected_heap_mb"] * 2**20), "peers": arrived}
    whys = []
    if per_peer_kb > s["peer_heap_kb"]:
        whys.append(f"the seat still holds {per_peer_kb} KiB of heap per peer that has gone (budget "
                    f"{s['peer_heap_kb']:g} KiB, {arrived} peers, {kept} bytes over the baseline after "
                    f"{s['settle']:g} s): its memory grows with every peer that ever connected ({ISSUE})")
    if peak > s["connected_heap_mb"] * 2**20:
        whys.append(f"while peers came and went the seat's heap rose {round(peak / 2**20, 1)} MiB over the baseline "
                    f"(fixed budget {s['connected_heap_mb']:g} MiB; {round(peak / max(1, arrived) / 1024, 1)} KiB per "
                    "peer seen by then)")
    return {**out, "verdict": "fail" if whys else "pass", "why": "; ".join(whys)}


def apply_known_red(step: dict, mark: Optional[dict], include_known_red: bool, strictness: str) -> dict:
    """The memory step with its known-red mark applied: {effective, known_red: [...], fixed: [...], why}."""
    v = step["verdict"]
    if mark is None or v not in ("pass", "fail"):
        return {"effective": v, "known_red": [], "fixed": [], "why": step.get("why", "")}
    ref = {"step": STEP, "issue": mark["issue"]}
    if v == "fail":
        if include_known_red:
            return {"effective": "fail", "known_red": [], "fixed": [],
                    "why": f"still red: {mark['issue']}: {step['why']}"}
        return {"effective": "pass", "known_red": [ref], "fixed": [],
                "why": f"known red ({mark['issue']}), not counted: {step['why']}"}
    return {"effective": "fail" if strictness == "strict" else "pass", "known_red": [], "fixed": [ref],
            "why": f"FIXED (take the known_red mark off): {STEP} ({mark['issue']})"}


ANSI = re.compile(r"\x1b\[[0-9;]*m")


def brief(e: BaseException) -> str:
    """An error in one line: its first line, and the last log line in it that names an error (a boot's tail)."""
    lines = [ANSI.sub("", x).strip() for x in str(e).splitlines() if x.strip()]
    head = f"{type(e).__name__}: {lines[0] if lines else ''}"
    said = next((x for x in reversed(lines[1:]) if re.search(r"error|Error|refused|denied", x)), "")
    return (head + (f" ... {said}" if said else ""))[:500]


def foreign_addresses(logs: list) -> list:
    """Every address a node's log names that is not loopback (or a wildcard bind): `host:port` and URLs."""
    seen: dict = {}
    for p in logs:
        try:
            text = Path(p).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for m in ADDRESS.finditer(text):
            a = f"{m.group(1)}:{m.group(2)}"
            if not a.startswith(LOCAL_HOSTS):
                seen.setdefault(a, Path(p).parent.name)
        for m in URL.finditer(text):
            h = m.group(1)
            if not h.startswith(LOCAL_HOSTS):
                seen.setdefault(m.group(0), Path(p).parent.name)
    return [{"address": a, "node": n} for a, n in sorted(seen.items())]


# ── the optional steps: the seat tools, the holdings ─────────────────────────

def _holdings_of(got) -> dict:
    """A probe's answer checked: {family: [id, ...]}, else a ValueError saying what it was."""
    if not isinstance(got, dict) or not all(isinstance(k, str) and isinstance(v, list)
                                            and all(isinstance(i, str) for i in v) for k, v in got.items()):
        raise ValueError(f"the probe returned {type(got).__name__} {str(got)[:120]}, not dict[str, list[str]]")
    return {k: list(v) for k, v in sorted(got.items())}


def poll_holdings(probe: Callable[[Path], dict], home: Path, quiet_s: float, every_s: float, cap_s: float,
                  now: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep) -> dict:
    """The peer's holdings once they are quiet: the total count unchanged for `quiet_s`, sampled every `every_s`,
    given up at `cap_s`. {families, count, quiet_after_s, capped, samples}; a probe that raises or answers malformed
    ends the poll with `error` (and the last good answer, if any)."""
    t0 = now()
    last: Optional[dict] = None
    since = t0
    samples = 0
    while True:
        try:
            got = _holdings_of(probe(home))
        except Exception as e:  # noqa: BLE001 - the consumer's probe: whatever it raises is recorded, not raised
            out = {"error": brief(e), "samples": samples, "after_s": round(now() - t0, 1)}
            if last is not None:
                out.update(families=last, count=sum(len(v) for v in last.values()))
            return out
        samples += 1
        t = now()
        count = sum(len(v) for v in got.values())
        if last is None or count != sum(len(v) for v in last.values()):
            since = t
        last = got
        quiet = t - since >= quiet_s
        if quiet or t - t0 >= cap_s:
            return {"families": got, "count": count, "quiet_after_s": round(t - t0, 1), "capped": not quiet,
                    "samples": samples}
        sleep(max(0.0, min(every_s, cap_s - (t - t0))))


def call_seat_tools(fn: Callable, pid: int, args: list, timeout_s: float,
                    now: Callable[[], float] = time.monotonic) -> dict:
    """`fn(pid, args)` in a thread bounded by `timeout_s`: {ok, seconds, result} or {ok: False, error}. A call that
    outlives its bound is left to finish on a daemon thread (Python cannot stop one) and recorded as timed out."""
    box: dict = {}

    def go() -> None:
        try:
            box["result"] = fn(pid, list(args))
        except BaseException as e:  # noqa: BLE001 - the consumer's hook: whatever it raises is recorded
            box["error"] = brief(e)
    t0 = now()
    th = threading.Thread(target=go, name="seat-tools", daemon=True)
    th.start()
    th.join(timeout_s)
    secs = round(now() - t0, 2)
    if th.is_alive():
        return {"ok": False, "seconds": secs, "error": f"timed out after {timeout_s:g} s"}
    if "error" in box:
        return {"ok": False, "seconds": secs, "error": box["error"]}
    if not isinstance(box.get("result"), dict):
        r = box.get("result")
        return {"ok": False, "seconds": secs, "error": f"returned {type(r).__name__} {str(r)[:120]}, not a dict"}
    return {"ok": True, "seconds": secs, "result": box["result"]}


# ── one throwaway peer ───────────────────────────────────────────────────────

#: What the harness itself adds to a private throwaway's environment; a shipped install has none of it.
PRIVATE_ENV = ("CIRIS_MAIL_FORWARDERS", "CIRIS_DIRECT_LINK_FACILITATOR")
#: What a throwaway's own metrics say about its sessions (reach: canonical): the arrival signal and its context.
OBSERVED = ("mesh_node_repl_started", "mesh_node_repl_ended", "mesh_node_announce_failed", "mesh_row_admitted")


def own_observation(st: int, body) -> dict:
    """A throwaway's own `GET /v1/federation/metrics` reduced to what it says about being in session: its
    replication tasks started and ended, its refused announces, and its links (reach: canonical's arrival)."""
    data = (body.get("data") or {}) if st == 200 and isinstance(body, dict) else {}
    tot = data.get("metrics_totals") or {}
    out: dict = {"status": st}
    for k in OBSERVED:
        out[k] = int(tot.get(k, 0))
    for k in ("reticulum_link_count", "outbound_links", "inbound_links"):
        if isinstance(data.get(k), int):
            out[k] = data[k]
    return out


class Churn:
    """The case on one seat. `mesh` holds the seat; throwaways are built here, registered for teardown, and never
    put in `mesh.nodes` (so 200 of them do not crowd the mesh's state). Under `reach: canonical`, `seat` is None:
    the seat is the production canonical, which the harness neither boots nor reads."""

    def __init__(self, mesh: native.NativeMesh, seat: Optional[native.NativeNode], s: dict,
                 http: Callable = native.http,
                 holdings: Optional[Callable[[Path], dict]] = None, now: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep):
        self.mesh, self.seat, self.s, self.http = mesh, seat, s, http
        self.holdings, self.now, self.sleep = holdings, now, sleep
        self.lock = threading.Lock()
        self.peers: list = []
        self.kept: dict = {}
        #: node key -> the throwaway that had it: a key seen twice is not a new identity (arrive)
        self.keys_seen: dict = {}
        self.canonical = is_canonical(s)
        if self.canonical != (seat is None):
            raise native.NativeError(f"{NAME}: reach {s.get('reach')!r} with "
                                     f"{'a seat' if seat is not None else 'no seat'}: refused")
        self.logs: list = [] if seat is None else [seat.log_path]

    def _node(self, name: str) -> native.NativeNode:
        base = self.mesh.work / "churn" / name
        home = base / "home"
        td.register_home(self.mesh.state, home)
        if self.canonical:                    # as shipped: no --bootstrap, the shipped bind, its own port
            return native.NativeNode(name, self.mesh.binary, home, self.mesh.ports.take(), base / "node.log",
                                     claim=True, hidden=True, shipped=True)
        n = native.NativeNode(name, self.mesh.binary, home, self.mesh.ports.take(), base / "node.log",
                              dial=[self.seat.transport], claim=True)
        n.env["CIRIS_MAIL_FORWARDERS"] = self.seat.node_key_id or self.seat.node_code().get("key_id") or ""
        return n

    def _guard(self, n: native.NativeNode) -> None:
        """Refuse a peer that does not boot as its reach says: bootstrapped only to the seat's loopback transport
        (private), or exactly as a shipped install (canonical). The reach is one of two; anything else is refused."""
        reach = self.s.get("reach")
        if reach == "canonical":
            return self._guard_shipped(n)
        if reach != "private" or self.seat is None:
            raise native.NativeError(f"{n.name}: refused: reach is one of {list(REACHES)} with its own seat rule, "
                                     f"not {reach!r}")
        cmd = n.command()
        boot = cmd[cmd.index("--bootstrap") + 1] if "--bootstrap" in cmd else "(none given: the canonical)"
        if boot != self.seat.transport or not LOOPBACK.match(boot) or cmd[cmd.index("--listen") + 1] != n.transport:
            raise native.NativeError(f"{n.name}: refused: a throwaway boots bootstrapped only to the seat's loopback "
                                     f"transport, not {boot!r}")

    def _guard_shipped(self, n: native.NativeNode) -> None:
        """Refuse a `reach: canonical` peer that is not started as shipped: exactly `--home H --listen
        0.0.0.0:<its port>`, no `--bootstrap`, none of the private mode's environment."""
        cmd = n.command()
        want = [n.binary, "--home", str(n.home), "--listen", f"0.0.0.0:{n.port}"]
        if cmd != want or n.dial or not n.shipped:
            raise native.NativeError(f"{n.name}: refused: under reach: canonical a throwaway starts as shipped "
                                     f"({' '.join(want[1:])}, no --bootstrap), not {' '.join(cmd[1:])!r}")
        extra = sorted(k for k in PRIVATE_ENV if k in n.env)
        if extra:
            raise native.NativeError(f"{n.name}: refused: under reach: canonical a throwaway carries none of {extra}")

    def arrive(self, n: native.NativeNode, env: dict) -> dict:
        """Start, claim, announce, and wait for the seat to know it: the server's `stage_churn.one`. Under
        `reach: canonical`, wait instead for the peer's own metrics to show its first sync finished (arrive_shipped)."""
        if self.canonical:
            return self.arrive_shipped(n, env)
        self._guard(n)
        t0 = time.monotonic()
        row: dict = {"peer": n.name, "port": n.port}
        n.start(env, self.mesh.state, self.mesh.health_timeout)
        row["boot_s"] = round(time.monotonic() - t0, 1)
        n.do_claim(env, self.mesh.state)
        st, _ = self.http("POST", f"{n.url}/v1/federation/announce", n.token, {})
        if st not in (200, 201):
            raise native.NativeError(f"{n.name}: announce answered {st}")
        who = n.node_code().get("key_id") or ""
        # A throwaway is a NEW identity. A key an earlier peer already had would read as arrived the moment it
        # announced (the seat knows the key from before), whether or not this peer ever reached the seat.
        with self.lock:
            if who in self.keys_seen:
                raise native.NativeError(f"{n.name}: node key {who!r} was an earlier peer's ({self.keys_seen[who]}); "
                                         "its arrival at the seat cannot be told apart from that peer's")
            self.keys_seen[who] = n.name
        native.wait_for(f"{n.name} known to the seat", lambda: self.http(
            "GET", f"{self.seat.url}/v1/federation/peers/{who}", timeout=10)[0] == 200,
            self.s["arrive_timeout_s"], every=2.0)
        row.update(key_id=who, arrived_s=round(time.monotonic() - t0, 1))
        return row

    def arrive_shipped(self, n: native.NativeNode, env: dict) -> dict:
        """reach: canonical. Start as shipped, claim, announce (200 or 201), then read the PEER's own metrics (no
        seat route is asked: the harness cannot read the production seat): every 2 s up to `arrive_timeout_s` until
        its `mesh_node_repl_started` is at least 1, then until its first sync has finished (wait_first_sync). A peer
        whose sync does not go quiet within `sync_cap_s` has not arrived. The row keeps the rows admitted, the time
        to go quiet and what the peer observed."""
        self._guard(n)
        t0 = time.monotonic()
        row: dict = {"peer": n.name, "port": n.port, "arrival": "in session, from the peer's own metrics"}
        n.start(env, self.mesh.state, self.mesh.health_timeout)
        row["boot_s"] = round(time.monotonic() - t0, 1)
        n.do_claim(env, self.mesh.state)
        st, _ = self.http("POST", f"{n.url}/v1/federation/announce", n.token, {})
        if st not in (200, 201):
            raise native.NativeError(f"{n.name}: announce answered {st}")
        who = n.node_code().get("key_id") or ""

        def observe() -> dict:
            return own_observation(*self.http("GET", f"{n.url}{ROUTE_METRICS}", n.token, timeout=10))
        got = native.wait_for(f"{n.name} in session with a canonical seat (its own mesh_node_repl_started >= 1)",
                              lambda: (lambda o: o if o["mesh_node_repl_started"] >= 1 else None)(observe()),
                              self.s["arrive_timeout_s"], every=2.0)
        row.update(key_id=who, in_session_s=round(time.monotonic() - t0, 1))
        sync = self.wait_first_sync(n, observe)
        row.update(sync=sync, observed=sync.get("observed") or got)
        if not sync["quiet"]:
            raise native.NativeError(f"{n.name}: its first sync did not finish: mesh_row_admitted "
                                     f"{sync['rows_admitted']} after {sync['after_s']:g} s (quiet means more than 0 "
                                     f"and unchanged for {self.s['sync_quiet_s']:g} s; cap {self.s['sync_cap_s']:g} s)")
        row["arrived_s"] = round(time.monotonic() - t0, 1)
        return row

    def wait_first_sync(self, n: native.NativeNode, observe: Callable[[], dict]) -> dict:
        """reach: canonical. The peer's first sync has finished: its own `mesh_row_admitted` is more than 0 and
        unchanged for `sync_quiet_s`, sampled every `sync_every_s`, given up at `sync_cap_s`. {quiet, rows_admitted,
        after_s, samples, observed}. Timed by the injected clock, so a test need not wait."""
        quiet_s, every_s, cap_s = (float(self.s[k]) for k in ("sync_quiet_s", "sync_every_s", "sync_cap_s"))
        t0 = self.now()
        last, since, samples, o = None, t0, 0, {}
        while True:
            o = observe()
            samples += 1
            t = self.now()
            rows = o.get("mesh_row_admitted", 0)
            if rows != last:
                last, since = rows, t
            if rows > 0 and t - since >= quiet_s:
                return {"quiet": True, "rows_admitted": rows, "after_s": round(t - t0, 1), "samples": samples,
                        "observed": o}
            if t - t0 >= cap_s:
                return {"quiet": False, "rows_admitted": rows, "after_s": round(t - t0, 1), "samples": samples,
                        "observed": o}
            self.sleep(max(0.0, min(every_s, cap_s - (t - t0))))

    def one(self, i: int, env: dict, keep: bool) -> dict:
        name = f"churn{i:04d}"
        n = None
        try:
            n = self._node(name)
            with self.lock:
                self.logs.append(n.log_path)
            row = self.arrive(n, env)
            row["ok"] = True
            if self.holdings is not None:                  # before the teardown: the peer is still up
                row["holdings"] = poll_holdings(self.holdings, n.home, self.s["holdings_quiet_s"],
                                                self.s["holdings_every_s"], self.s["holdings_cap_s"],
                                                self.now, self.sleep)
        except (native.NativeError, OSError, subprocess.SubprocessError) as e:
            row = {"peer": name, "ok": False, "error": brief(e)}
        finally:
            if n is not None:
                n.signal(signal.SIGKILL)                       # no clean stop, as a CI runner ends
                if keep:
                    with self.lock:
                        self.kept[name] = n
                else:
                    shutil.rmtree(n.home, ignore_errors=True)
                self.mesh.ports.give_back(n.port)
        return row

    def wait_quiet(self, n: native.NativeNode) -> dict:
        """The returning peer opened a session again and its received rows went quiet: the weakest honest
        "synced again" (the node has no sync-complete signal)."""
        keys = ("mesh_row_received", "mesh_node_link_row_in")
        last, since, t0 = None, time.monotonic(), time.monotonic()

        def probe():
            nonlocal last, since
            st, body = self.http("GET", f"{n.url}{ROUTE_METRICS}", timeout=10)
            tot = ((body.get("data") or {}).get("metrics_totals") or {}) if st == 200 and isinstance(body, dict) else {}
            now = (int(tot.get("mesh_node_repl_started", 0)), tuple(int(tot.get(k, 0)) for k in keys))
            if now != last:
                last, since = now, time.monotonic()
                return None
            if now[0] >= 1 and time.monotonic() - since >= self.s["quiet_s"]:
                return {"repl_started": now[0], "rows": dict(zip(keys, now[1]))}
            return None
        got = native.wait_for(f"{n.name} in session with the seat and quiet", probe, self.s["arrive_timeout_s"],
                              every=0.5)
        return {**got, "synced_s": round(time.monotonic() - t0, 1)}

    def come_back(self, leg: str, env_of: Callable[[], dict]) -> list:
        """Each kept home started again, bootstrapped only to the seat: arrived and synced again, or not."""
        rows = []
        for name, n in sorted(self.kept.items()):
            row: dict = {"leg": leg, "peer": name}
            try:
                n.port = self.mesh.ports.take()
                self._guard(n)
                env = env_of()
                t0 = time.monotonic()
                n.start(env, self.mesh.state, self.mesh.health_timeout)
                st, _ = self.http("POST", f"{n.url}/v1/federation/announce", n.token, {})
                who = n.node_code().get("key_id") or ""
                native.wait_for(f"{name} known to the seat again", lambda: self.http(
                    "GET", f"{self.seat.url}/v1/federation/peers/{who}", timeout=10)[0] == 200,
                    self.s["arrive_timeout_s"], every=2.0)
                row.update(announce=st, key_id=who, arrived_s=round(time.monotonic() - t0, 1), **self.wait_quiet(n))
                row["ok"] = True
            except (native.NativeError, OSError, subprocess.SubprocessError) as e:
                row.update(ok=False, error=brief(e))
            finally:
                n.signal(signal.SIGKILL)
                self.mesh.ports.give_back(n.port)
            rows.append(row)
        return rows


# ── the case ─────────────────────────────────────────────────────────────────

def run(s: dict, mesh: native.NativeMesh, *, version: str = "", known_red: Optional[list] = None,
        include_known_red: bool = False, strictness: str = "strict", http: Callable = native.http,
        os_name: str = "", now: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep) -> dict:
    """The case on `mesh` (empty: the seat is booted here). Returns the record's `scenario` member, with `verdict`.
    `now` and `sleep` time the optional steps (the holdings poll, the seat tools' bound), so a test need not wait.
    `reach: canonical` boots no seat: run_canonical."""
    if is_canonical(s):
        return run_canonical(s, mesh, version=version, known_red=known_red, include_known_red=include_known_red,
                             strictness=strictness, http=http, now=now, sleep=sleep)
    clock = mesh.clock
    t_start = time.monotonic()
    rec = _new_record(s, clock, version, known_red, include_known_red, strictness)
    probe = _import_probe(s, rec)
    walk, walk_error = None, None
    if s["seat_tools"]:
        try:
            walk = hc.import_callable(s["seat_tools"], "seat-tools hook")
        except hc.HarnessError as e:
            walk_error = str(e)
    seat = mesh.add({"id": "seat", "canonical": True, "claim": True})
    if seat.dial:
        raise native.NativeError(f"seat: refused: the seat is a private root (--bootstrap none), not {seat.dial}")
    rec["seat"] = {"url": seat.url, "transport": seat.transport, "bootstrap": "none", "claimed": bool(seat.token)}
    rec["durations_s"]["seat_boot"] = round(time.monotonic() - t_start, 1)
    ch = Churn(mesh, seat, s, http, holdings=probe, now=now, sleep=sleep)
    rec["readings"].append(sample(seat, "baseline", 0, clock, http))
    total, wave = s["churn"], s["churn_wave"]
    done = 0
    stopped = None
    t0 = time.monotonic()
    next_sample = s["sample_every"]
    for start in range(0, total, wave):
        need = guard_need_s(s)
        left = clock.remaining_s()
        if left < need:
            stopped = (f"the churn was cut short: {start} of {total} asked peers ran; {left:.0f} s of mesh time "
                       f"was left and the next wave at its worst (holdings capped), the settle, the seat tools, the "
                       f"returning legs and the teardown need {need:.0f} s")
            rec["stopped"] = {"ran": start, "asked": total, "left_s": round(left, 1), "need_s": round(need, 1),
                              "why": stopped}
            break
        env = mesh.node_env()
        with ThreadPoolExecutor(max_workers=wave) as pool:
            rows = list(pool.map(lambda i: ch.one(i, env, i < s["returning"]), range(start, min(total, start + wave))))
        ch.peers += rows
        done += sum(1 for r in rows if r["ok"])
        seen = start + len(rows)
        if seen >= next_sample and seen < total:
            rec["readings"].append(sample(seat, "progress", seen, clock, http))
            next_sample = (seen // s["sample_every"] + 1) * s["sample_every"]
    seen = len(ch.peers)
    rec["durations_s"]["churn"] = round(time.monotonic() - t0, 1)
    rec["per_peer_s_measured"] = round(rec["durations_s"]["churn"] / max(1, seen), 2)
    rec["readings"].append(sample(seat, "last", seen, clock, http))
    t1 = time.monotonic()
    while time.monotonic() - t1 < s["settle"] and not clock.expired():
        time.sleep(min(1.0, s["settle"] - (time.monotonic() - t1)) if s["settle"] else 0)
    rec["durations_s"]["settle"] = round(time.monotonic() - t1, 1)
    rec["readings"].append(sample(seat, "settled", seen, clock, http))
    if s["seat_tools"]:                       # once, on the settled seat, before the returning legs restart it
        pid = seat.proc.pid if seat.proc is not None and seat.proc.poll() is None else None
        tools: dict = {"hook": s["seat_tools"], "args": list(s["seat_tools_args"]), "pid": pid,
                       "required": s["seat_tools_required"], "timeout_s": s["seat_tools_timeout_s"]}
        if walk_error:
            tools.update(ok=False, error=walk_error)
        elif pid is None:
            tools.update(ok=False, error="the seat has no running process to walk")
        else:
            tools.update(call_seat_tools(walk, pid, s["seat_tools_args"], s["seat_tools_timeout_s"], now))
        rec["seat_tools"] = tools
    _peers_into(rec, ch, probe, done, seen)
    if ch.kept:
        t2 = time.monotonic()
        rec["returning"] += ch.come_back("after_settle", mesh.node_env)
        try:                                   # a seat that cannot come back fails the leg, not the record
            seat.signal(signal.SIGTERM)
            seat.start(mesh.node_env(), mesh.state, mesh.health_timeout)
            rec["readings"].append(sample(seat, "after_seat_restart", seen, clock, http))
            rec["returning"] += ch.come_back("after_seat_restart", mesh.node_env)
        except (native.NativeError, OSError) as e:
            rec["returning"].append({"leg": "after_seat_restart", "peer": "seat", "ok": False,
                                     "error": f"the seat did not restart on its home: {brief(e)}"})
        rec["durations_s"]["returning"] = round(time.monotonic() - t2, 1)
        for n in ch.kept.values():
            shutil.rmtree(n.home, ignore_errors=True)
    rec["durations_s"]["total"] = round(time.monotonic() - t_start, 1)
    rec["foreign_addresses"] = foreign_addresses(ch.logs)
    rec["logs_read"] = len(ch.logs)
    return finish(rec, judge(rec["readings"], s, done, os_name), mark_for(known_red or [], version),
                  include_known_red, strictness)


def _new_record(s: dict, clock, version: str, known_red: Optional[list], include_known_red: bool,
                strictness: str) -> dict:
    """The record both reaches start from. `judging` keeps what a later `churn attach` needs to judge it the same
    way: the known-red entries, `include_known_red` and the strictness."""
    rec: dict = {"name": NAME, "settings": s, "version": version, "issue": ISSUE, "reach": s.get("reach", "private"),
                 "readings": [], "peers": [], "returning": [], "durations_s": {}, "not_covered": dict(NOT_COVERED),
                 "unimplemented": [], "estimate_s": estimate_s(s), "max_churn_in_cap": max_churn(s, clock.cap.minutes),
                 "judging": {"known_red": list(known_red or []), "include_known_red": include_known_red,
                             "strictness": strictness}}
    if s["return_after_drop"]:
        rec["unimplemented"].append(f"return_after_drop: unimplemented ({NOT_COVERED['after_seat_drop']})")
    return rec


def _import_probe(s: dict, rec: dict) -> Optional[Callable]:
    """The holdings probe, imported before any node boots (its failure is recorded, and makes the case `error`)."""
    if not s["holdings"]:
        return None
    rec["holdings"] = {"probe": s["holdings"], "quiet_s": s["holdings_quiet_s"],
                       "every_s": s["holdings_every_s"], "cap_s": s["holdings_cap_s"]}
    try:
        return hc.import_callable(s["holdings"], "holdings probe")
    except hc.HarnessError as e:
        rec["holdings"]["error"] = str(e)
        return None


def _peers_into(rec: dict, ch: Churn, probe, done: int, seen: int) -> None:
    if probe is not None:
        polled = [r["holdings"] for r in ch.peers if "holdings" in r]
        rec["holdings"].update(peers=len(polled), capped=sum(1 for h in polled if h.get("capped")),
                               errors=sum(1 for h in polled if "error" in h))
    rec["arrived"], rec["failed"] = done, seen - done
    rec["peers"] = ch.peers
    rec["errors"] = [r["error"] for r in ch.peers if not r["ok"]][:10]


def finish(rec: dict, step: dict, mark: Optional[dict], include_known_red: bool, strictness: str) -> dict:
    """The record's verdict from its memory step and everything else it holds (a churn cut short, the known-red
    mark, the returning legs, a non-loopback address in a private run, the holdings, the seat tools, what is
    unimplemented by name). Both reaches, and `churn attach`, end here."""
    if rec.get("stopped"):                                   # a run cut short is never a pass
        step = {**step, "verdict": "error",
                "why": f"{rec['stopped'].get('why', 'the churn was cut short')}; "
                       f"{step.get('why') or 'the case did not finish'}"}
    rec["memory"] = step
    kr = apply_known_red(step, mark, include_known_red, strictness)
    rec["known_red"], rec["fixed"] = kr["known_red"], kr["fixed"]
    verdicts = [kr["effective"]]
    whys = [kr["why"]] if kr["why"] else []
    back = [r for r in rec["returning"] if not r.get("ok")]
    if back:
        verdicts.append("fail")
        whys.append("returning peer(s) not synced again: " + "; ".join(f"{r['leg']} {r['peer']}: {r.get('error')}"
                                                                        for r in back))
    if rec.get("foreign_addresses"):
        verdicts.append("error")
        whys.append(f"a node's log names a non-loopback address: {rec['foreign_addresses'][:5]}")
    if "error" in rec.get("holdings", {}):
        verdicts.append("error")
        whys.append(f"the holdings the run asked for were not recorded: {rec['holdings']['error']}")
    t = rec.get("seat_tools")
    if t and not t["ok"]:
        if t["required"]:
            verdicts.append("error")
            whys.append(f"seat tools (required) {t['hook']}: {t['error']}")
        else:
            whys.append(f"seat tools {t['hook']} (not required, not counted): {t['error']}")
    if rec["unimplemented"]:
        verdicts.append("unimplemented")
        whys += rec["unimplemented"]
    order = ("error", "fail", "unimplemented", "pass")
    rec["verdict"] = next(x for x in order if x in verdicts)
    rec["why"] = "; ".join(w for w in whys if w)
    return rec


# ── reach: canonical ─────────────────────────────────────────────────────────

def iso_utc(t: float) -> str:
    """A wall time as RFC 3339 UTC, to the millisecond."""
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(t)) + f".{int(round((t % 1) * 1000)) % 1000:03d}Z"


def parse_utc(text) -> Optional[float]:
    """RFC 3339 in UTC (`Z` or `+00:00`, seconds required, a fraction allowed) to epoch seconds; else None."""
    m = RFC3339_UTC.match(text) if isinstance(text, str) else None
    if not m:
        return None
    try:
        whole = calendar.timegm(time.strptime(m.group(1), "%Y-%m-%dT%H:%M:%S"))
    except ValueError:
        return None
    return whole + (float(m.group(2)) if m.group(2) else 0.0)


def _hold(seconds: float, clock) -> float:
    """Wait `seconds` of wall time (no node changes), ending early when the mesh's time is up."""
    t1 = time.monotonic()
    while time.monotonic() - t1 < seconds and not clock.expired():
        time.sleep(max(0.0, min(1.0, seconds - (time.monotonic() - t1))))
    return round(time.monotonic() - t1, 1)


LISTEN_NOTE = ("each throwaway binds 0.0.0.0:<its port>, the shipped default's address: `--listen` sets ONE address "
               "for the node's mesh (Reticulum TCP) listener and its read API (the port + 1, same IP; CIRISServer "
               "src/config.rs read_api_addr), so the read API cannot be put on loopback without also moving the mesh "
               "listener off the shipped default; the read API is therefore reachable from the runner's network for "
               "the peer's lifetime")
EXTERNAL_WHY = ("the seat's readings are external (reach: canonical): the harness takes no reading of the production "
                "seat, so the memory step is not judged until they are attached "
                "(`ciris-harness churn attach --record <this record> --readings <file.jsonl>`)")


def run_canonical(s: dict, mesh: native.NativeMesh, *, version: str = "", known_red: Optional[list] = None,
                  include_known_red: bool = False, strictness: str = "strict", http: Callable = native.http,
                  now: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep) -> dict:
    """reach: canonical. No seat is booted and none is read. The phases are held and timed (UTC, printed as they
    start and end), the throwaways boot as shipped and arrive by their own metrics, and the memory step is
    `unimplemented` (EXTERNAL_WHY) until `churn attach`."""
    clock = mesh.clock
    t_start = time.monotonic()
    rec = _new_record(s, clock, version, known_red, include_known_red, strictness)
    rec["seat"] = {"reach": "canonical", "readings": "external",
                   "bootstrap": "none given: each throwaway dials the canonical seats of the genesis in force",
                   "listen": LISTEN_NOTE,
                   "arrival": "the peer's side only: its own mesh_node_repl_started >= 1, then its mesh_row_admitted "
                              "more than 0 and quiet (its first sync finished). It cannot show the canonical recorded "
                              "the peer; the seat's side is the attached readings (its sessions within "
                              "session_tolerance_pct of the departed peers)"}
    rec["phases"] = []
    if s["returning"]:
        rec["unimplemented"].append(f"returning: {s['returning']} asked: unimplemented under reach: canonical (the "
                                    "returning legs and the seat restart need a seat the harness owns)")
    if s["seat_tools"]:
        rec["unimplemented"].append(f"seat_tools {s['seat_tools']}: unimplemented under reach: canonical (the hook "
                                    "needs the seat's pid, and the harness does not run the seat)")
    probe = _import_probe(s, rec)
    ch = Churn(mesh, None, s, http, holdings=probe, now=now, sleep=sleep)
    first = clock.started is None
    clock.start()                                            # the clock starts with the baseline window
    if first and mesh.on_first_start:
        mesh.on_first_start()

    def phase(name: str, t0: float, t1: float, **kw) -> dict:
        row = {"phase": name, "start": iso_utc(t0), "end": iso_utc(t1), **kw}
        rec["phases"].append(row)
        print(f"{NAME}: phase {name}: {row['start']} .. {row['end']}", flush=True)
        return row

    window = float(s["reading_window_s"])
    t0 = time.time()
    print(f"{NAME}: phase baseline starts {iso_utc(t0)} (no peer up)", flush=True)
    rec["durations_s"]["baseline"] = _hold(window, clock)
    phase("baseline", t0, time.time())
    total, wave = s["churn"], s["churn_wave"]
    done = departed = 0
    waves: list = []
    c0 = time.time()
    for start in range(0, total, wave):
        need = guard_need_s(s)
        left = clock.remaining_s()
        if left < need:
            why = (f"the churn was cut short: {start} of {total} asked peers ran; {left:.0f} s of mesh time was left "
                   f"and the next wave at its worst (holdings capped), the last window, the settle and the teardown "
                   f"need {need:.0f} s")
            rec["stopped"] = {"ran": start, "asked": total, "left_s": round(left, 1), "need_s": round(need, 1),
                              "why": why}
            break
        w0 = time.time()
        env = mesh.node_env()
        with ThreadPoolExecutor(max_workers=wave) as pool:
            rows = list(pool.map(lambda i: ch.one(i, env, False), range(start, min(total, start + wave))))
        ch.peers += rows
        ok = sum(1 for r in rows if r["ok"])
        done += ok
        departed += ok                                       # every peer that arrived was then SIGKILLed
        waves.append({"wave": len(waves) + 1, "start": iso_utc(w0), "end": iso_utc(time.time()),
                      "peers": len(rows), "arrived": ok, "departed": ok, "departed_total": departed})
    seen = len(ch.peers)
    c1 = time.time()
    rec["durations_s"]["churn"] = round(c1 - c0, 1)
    rec["per_peer_s_measured"] = round(rec["durations_s"]["churn"] / max(1, seen), 2)
    phase("churn", c0, c1, waves=waves, peers=seen, departed=departed)
    rec["durations_s"]["last"] = _hold(window, clock)
    l1 = time.time()
    phase("last", c1, l1)
    rec["durations_s"]["settle"] = _hold(float(s["settle"]), clock)
    s1 = time.time()
    phase("settle", l1, s1)
    print(f"{NAME}: phase settled starts {iso_utc(s1)} (the reading after the settle falls in the next "
          f"{window:g} s)", flush=True)
    rec["durations_s"]["settled"] = _hold(window, clock)    # held before teardown, so a sample can fall inside it
    phase("settled", s1, time.time())
    _peers_into(rec, ch, probe, done, seen)
    rec["departed"] = departed
    rec["rows_admitted_total"] = sum(int((r.get("sync") or {}).get("rows_admitted") or 0) for r in ch.peers)
    rec["load"] = (f"each peer made the production seat serve a whole first sync: {seen} peers, "
                   f"{rec['rows_admitted_total']} rows admitted in all")
    rec["durations_s"]["total"] = round(time.monotonic() - t_start, 1)
    rec["addresses_named"] = foreign_addresses(ch.logs)      # the canonical's, expected: an observation
    rec["logs_read"] = len(ch.logs)
    step = {"verdict": "unimplemented", "why": EXTERNAL_WHY}
    if s["churn"] and done < s["churn"] * LOADED_FRACTION:  # the run already cannot be judged as asked
        step = {"verdict": "error", "why": f"only {done} of {s['churn']} throwaway peers arrived (in session by "
                f"their own metrics): the seat is not loaded as asked; {EXTERNAL_WHY}"}
    return finish(rec, step, mark_for(known_red or [], version), include_known_red, strictness)


# ── churn attach: the seat's readings, judged against a reach: canonical record ─

class AttachError(ValueError):
    """The readings file or the record cannot be used; the message names the line or the member."""


def read_readings(path: Path) -> list:
    """The readings file, checked: one JSON object per line, `at` RFC 3339 UTC, `memory` and `metrics` the raw
    answers (objects), `label` optional and one of PHASES, nothing else. Each is reduced as the private mode's
    samples are (reduce_reading). Every malformed line is refused by its number; blank lines are skipped."""
    rows, bad = [], []
    try:
        text = Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:
        raise AttachError(f"the readings file {path} cannot be read: {e}") from None
    for i, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        try:
            doc = json.loads(line)
        except ValueError as e:
            bad.append(f"line {i}: not JSON ({getattr(e, 'msg', e)})")
            continue
        if not isinstance(doc, dict):
            bad.append(f"line {i}: a reading is a JSON object, not {type(doc).__name__}")
            continue
        extra = sorted(set(doc) - READING_KEYS)
        if extra:
            bad.append(f"line {i}: unknown member(s) {extra}; a reading has {sorted(READING_KEYS)}")
            continue
        t = parse_utc(doc.get("at"))
        if t is None:
            bad.append(f"line {i}: `at` is RFC 3339 in UTC (2026-12-11T10:00:00Z), not {doc.get('at')!r}")
            continue
        miss = [k for k in ("memory", "metrics") if not isinstance(doc.get(k), dict)]
        if miss:
            bad.append(f"line {i}: {miss} must be the route's raw answer (a JSON object)")
            continue
        label = doc.get("label")
        if label is not None and label not in PHASES:
            bad.append(f"line {i}: `label` is one of {list(PHASES)}, not {label!r}")
            continue
        try:
            reduced = reduce_reading(200, doc["memory"], 200, doc["metrics"])
        except (TypeError, ValueError) as e:
            bad.append(f"line {i}: an answer holds a value that is not a number ({e})")
            continue
        rows.append({"line": i, "at": doc["at"], "t": t, "label": label, **reduced})
    if bad:
        more = f" (and {len(bad) - 20} more)" if len(bad) > 20 else ""
        raise AttachError(f"{path}: {len(bad)} malformed line(s): " + "; ".join(bad[:20]) + more)
    if not rows:
        raise AttachError(f"{path}: no readings in it")
    return rows


def _windows(rec: dict) -> list:
    out = []
    for p in rec.get("phases") or []:
        t0, t1 = parse_utc(p.get("start")), parse_utc(p.get("end"))
        if p.get("phase") not in PHASES or t0 is None or t1 is None:
            raise AttachError(f"the record's phase {p!r} has no phase name and UTC start and end")
        out.append((p["phase"], t0, t1))
    if [w[0] for w in out] != list(PHASES):
        raise AttachError(f"the record's phases are {[w[0] for w in out]}, not {list(PHASES)}: it is not a "
                          "complete reach: canonical record")
    return out


def match_phases(rows: list, rec: dict) -> tuple:
    """(matched, ignored): each reading inside the run's window (the baseline's start to the settled window's
    end) in its phase, by its `label` when it has one, else by its time; the count of readings outside the
    window, which are ignored."""
    wins = _windows(rec)
    lo, hi = wins[0][1], wins[-1][2]
    matched, ignored = [], 0
    for r in sorted(rows, key=lambda x: x["t"]):
        if not lo <= r["t"] <= hi:
            ignored += 1
            continue
        by_time = next((name for name, a, b in wins if a <= r["t"] < b), wins[-1][0])
        matched.append({**r, "phase": r["label"] or by_time, "phase_by": "label" if r["label"] else "time",
                        **({"time_says": by_time} if r["label"] and r["label"] != by_time else {})})
    return matched, ignored


def judge_external(rec: dict, matched: list) -> dict:
    """The memory step from the attached readings: computed as on a private seat (judge), from the last baseline
    reading, the churn and last readings, and the first settled one. It is `pass` or `fail` only when the seat's
    own sessions started over the window are within `session_tolerance_pct` of the run's departed peers; else
    `unimplemented` with the reason and every number. A negative heap delta is never a pass. The peak RssAnon and
    its phase are reported either way."""
    s = rec["settings"]
    by = {p: [r for r in matched if r["phase"] == p] for p in PHASES}
    missing = [p for p in PHASES if not by[p]]
    rss = [r for r in matched if r.get("rss_anon_kb") is not None]
    peak = max(rss, key=lambda r: r["rss_anon_kb"], default=None)
    extra = {"missing_phases": missing,
             "peak_rss_anon": ({"kb": peak["rss_anon_kb"], "phase": peak["phase"], "at": peak["at"]} if peak
                               else None)}
    arrived = int(rec.get("arrived") or 0)
    departed = int(rec.get("departed", arrived) or 0)
    if by["baseline"] == [] or by["settled"] == []:
        gone = [p for p in ("baseline", "settled") if not by[p]]
        return {"verdict": "unimplemented", **extra,
                "why": f"no attached reading in phase(s) {gone}: the heap over the baseline cannot be computed "
                       f"(phases with no reading: {missing})"}
    base, settled = by["baseline"][-1], by["settled"][0]
    readings = ([{**base, "phase": "baseline"}] + [{**r, "phase": JUDGE_PHASE[r["phase"]]} for r in by["churn"]]
                + [{**r, "phase": "last"} for r in by["last"]] + [{**settled, "phase": "settled"}])
    step = judge(readings, s, arrived, "the external seat")
    step.update(extra)
    if step["verdict"] not in ("pass", "fail"):
        return step
    seat_sessions = settled["sessions"]["started"] - base["sessions"]["started"]
    tol = float(s.get("session_tolerance_pct", DEFAULTS["session_tolerance_pct"]))
    within = departed > 0 and abs(seat_sessions - departed) <= departed * tol / 100.0
    step.update(seat_sessions=seat_sessions, departed_peers=departed, session_tolerance_pct=tol,
                sessions_within_tolerance=within, computed_verdict=step["verdict"])
    numbers = (f"seat sessions started over the window {seat_sessions}, departed peers {departed}, tolerance "
               f"{tol:g}%, heap {step['baseline_bytes']} -> {step['settled_bytes']} bytes ({step['kept_bytes']} "
               f"kept, {step['kept_kb_per_peer']} KiB per peer, budget {step['budget_kb_per_peer']:g}), peak while "
               f"connected {step['peak_connected_over_baseline_bytes']} bytes over the baseline")
    whys = []
    if not within:
        whys.append("not judged: the seat's own session count over the window is not within "
                    f"{tol:g}% of the run's departed peers, so the seat carried other sessions and its heap is not "
                    "this run's alone")
    if step["kept_bytes"] < 0 and step["verdict"] == "pass":
        whys.append("not judged: the seat's heap fell over the window; a negative delta is never a pass")
    if whys:
        step.update(verdict="unimplemented",
                    why="; ".join(whys) + f" (computed as on a private seat: {step['computed_verdict']}"
                        + (f", {step['why']}" if step["why"] else "") + f"; {numbers})")
    elif step["verdict"] == "pass":
        step["why"] = f"judged on the attached readings: {numbers}"
    return step


def _sha256(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def attach(record: Path, readings: Path, out: Optional[Path] = None, force: bool = False) -> tuple:
    """Judge a reach: canonical record on the seat's readings. Returns (judged document, its path); writes it beside
    the original (`<stem>.judged.json`), which is never edited. An existing judged file is refused unless `force`. The record may be the mesh job's (the case under
    `scenario`) or the case's own."""
    record, readings = Path(record), Path(readings)
    try:
        doc = json.loads(record.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise AttachError(f"the record {record} cannot be read as JSON: {e}") from None
    rec = doc.get("scenario") if isinstance(doc, dict) and isinstance(doc.get("scenario"), dict) else doc
    if not isinstance(rec, dict) or rec.get("name") != NAME:
        raise AttachError(f"{record} holds no {NAME} record (neither the case's own nor a mesh job's `scenario`)")
    if (rec.get("seat") or {}).get("readings") != "external" or rec.get("reach") != "canonical":
        raise AttachError(f"{record}: the run's seat readings are not external (reach {rec.get('reach')!r}): only a "
                          "reach: canonical record takes attached readings")
    if "attached" in rec:
        raise AttachError(f"{record} is already a judged record; attach to the original run's record")
    rows = read_readings(readings)
    matched, ignored = match_phases(rows, rec)
    out = Path(out) if out else record.with_name(f"{record.stem}.judged.json")
    if out.resolve() == record.resolve():
        raise AttachError("the judged record is written beside the original, never over it")
    if out.exists() and not force:
        raise AttachError(f"{out} exists: refused to overwrite a judged record; pass --force to replace it")
    new = json.loads(json.dumps(rec))
    new["readings"] = [{k: v for k, v in r.items() if k != "t"} for r in matched]
    new["attached"] = {"readings_file": str(readings), "readings_sha256": _sha256(readings),
                       "record_file": str(record), "record_sha256": _sha256(record), "readings": len(rows),
                       "matched": len(matched), "ignored_outside_window": ignored,
                       "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    j = new.get("judging") or {}
    step = judge_external(new, matched)
    new = finish(new, step, mark_for(j.get("known_red") or [], new.get("version") or ""),
                 bool(j.get("include_known_red")), j.get("strictness") or "strict")
    if rec is doc:
        judged = new
    else:
        judged = {**doc, "scenario": new, "verdict": new["verdict"], "ok": new["verdict"] == "pass",
                  "failure": new["why"] or None, "attached": new["attached"]}
    out.write_text(json.dumps(judged, indent=1, sort_keys=True, default=str) + "\n", encoding="utf-8")
    return judged, out


def summary(rec: dict) -> str:
    m = rec.get("memory") or {}
    line = (f"{NAME}: {rec['verdict']}; {rec.get('arrived')} of {rec['settings']['churn']} peers arrived; "
            + (f"kept {m.get('kept_kb_per_peer')} KiB per peer (budget {m.get('budget_kb_per_peer')})"
               if m.get("kept_kb_per_peer") is not None else m.get("why", "")))
    if rec.get("reach") == "canonical":
        line += "; reach canonical, seat readings " + ("attached" if rec.get("attached") else "external")
        for p in rec.get("phases") or []:
            line += f"\n  phase {p['phase']}: {p['start']} .. {p['end']}"
            for w in p.get("waves") or []:
                line += (f"\n    wave {w['wave']}: {w['start']} .. {w['end']}, {w['peers']} peers, "
                         f"{w['departed']} departed ({w['departed_total']} in all)")
        if rec.get("attached"):
            a = rec["attached"]
            line += (f"\n  readings: {a['matched']} matched, {a['ignored_outside_window']} outside the window; "
                     f"phases with none: {m.get('missing_phases') or []}")
            if m.get("peak_rss_anon"):
                line += f"; peak RssAnon {m['peak_rss_anon']['kb']} kB in {m['peak_rss_anon']['phase']}"
    return line


def dumps(rec: dict) -> str:
    return json.dumps(rec, indent=1, sort_keys=True, default=str)


def main(argv: Optional[list] = None) -> int:
    """`ciris-harness churn attach --record <record> --readings <file.jsonl> [--out <judged.json>] [--force]`."""
    ap = argparse.ArgumentParser(prog="ciris-harness churn", description="the seat_peer_memory case's tools")
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("attach", help="judge a reach: canonical record on the seat's readings, taken outside")
    a.add_argument("--record", type=Path, required=True, help="the run's record (the mesh job's, or the case's)")
    a.add_argument("--readings", type=Path, required=True, help="one JSON object per line: at, memory, metrics, "
                   "label (optional)")
    a.add_argument("--out", type=Path, help="where the judged record goes (default: <record>.judged.json beside it)")
    a.add_argument("--force", action="store_true", help="replace a judged record that already exists")
    args = ap.parse_args(argv)
    try:
        judged, out = attach(args.record, args.readings, args.out, force=args.force)
    except AttachError as e:
        print(f"churn attach: refused: {e}", file=sys.stderr)
        return 2
    rec = judged.get("scenario") if isinstance(judged.get("scenario"), dict) else judged
    print(summary(rec))
    print(f"judged record: {out}")
    return 0 if rec["verdict"] in ("pass", "unimplemented") else 1
