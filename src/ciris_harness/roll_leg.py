"""Mode `roll` on a platform leg: the in-place long jump. The leg's host installs and runs the FROM version (its own
`install`, `node`, `launch`, `health`, so it works on Windows and macOS runners as on Linux); the consumer's own
`upgrade` command replaces it, while it is serving or after `stop`; the engine then checks the TO version answers,
the named leftovers are gone, and the consumer's `check` (the oracle) finds the from-version's data.

    roll:
      component: agent
      from: "pypi:2.19.1"                         # resolve decides it; the host installs it (leg.roll["from"])
      while_running: true                         # default: the upgrade starts while the from-version serves
      version: "{python} tools/dev/probe_version.py --url {node_url}"   # prints what is serving
      upgrade: "{python} -m pip install --force-reinstall {to_bin}"     # the consumer's: an installer, an upgrade verb
      stop: "..."                                 # needed when while_running is false: run before `upgrade`
      baseline: "{python} tools/release/check_longjump_state.py --home {home} --emit-baseline"   # BASELINE=<v>
      check: "{python} tools/release/check_longjump_state.py --home {home} --baseline {baseline}"
      leftovers: ["{site_packages}/~iris_*"]      # globs that must match nothing after the upgrade
      upgrade_timeout_s: 600                      # bounds, seconds (defaults roll.IN_PLACE_BOUNDS)
      ready_timeout_s: 180
      check_timeout_s: 300

THE TO-VERSION is the run's own `component` (the `agent` or `server` input). When it is `build` (the branch's own
commit, built by the build job and installed on this leg by `install --built-only`), `{to_bin}` is that build and
`{to_version}` what it says to `--version`. A build runs only on a runner like the one it was built on: a leg whose
runner differs from the build's `runs_on` is `unimplemented`, naming both, before anything boots. Otherwise
`{to_version}` is the resolved version and `{to_bin}` does not exist (a command naming it is an `error`).

THE ORDER, after the leg's `entry` (the from-version up): (1) `version` must print the from-version (polled up to
`ready_timeout_s`); (2) `baseline`; (3) `stop`, when not while running; (4) `upgrade`, bounded by
`upgrade_timeout_s`; (5) `version` must print the to-version within `ready_timeout_s`; (6) no `leftovers` match;
(7) `check` with `{baseline}`, bounded by `check_timeout_s`. A command that exits non-zero is `fail` (the product
did not upgrade); every bound that runs out is an `error` naming it. Teardown always runs, and the log gate reads
the leg's logs after it all. Slots: a leg suite's, plus `{from_version}`, `{to_version}`, `{to_bin}`,
`{baseline}`, and `{home}` when the host sets `leg.vars["home"]`.

What the host reads: `leg.roll` = {component, from (the resolved identity), to ({version, bin, form}),
while_running}. Its `install` installs `from`; it never runs the upgrade.
"""

from __future__ import annotations

import glob as globmod
import json
import os
import re
import time
from pathlib import Path
from typing import Optional

from ciris_harness import components as comp
from ciris_harness import harness_config as hc
from ciris_harness import install as inst
from ciris_harness import roll as rl

#: Seconds between two runs of the `version` probe.
POLL_S = 2.0


def _row(lr, name: str, verdict: str, detail: str, **more) -> dict:
    row = {"name": f"roll: {name}", "verdict": verdict, "seconds": more.pop("seconds", 0), "detail": detail, **more}
    lr.mode.append(row)
    lr.write()
    return row


def decide(lr) -> bool:
    """Before bring-up: the in-place form, the from-version resolve decided, and a to-version this runner can run.
    False stops the leg; the `roll: plan` row says why."""
    r = lr.req
    if r.mode != "roll":
        return True
    doc = r.roll or {}
    if not doc:
        _row(lr, "plan", "error", "mode roll needs `roll:` in the run spec")
        return False
    if not rl.in_place(doc):
        _row(lr, "plan", "unimplemented", "a roll on a platform leg is in place (`roll.upgrade`); the mesh form "
             "(boot the from-version, stop it, boot the to-version on its home) runs in the mesh job, with no "
             "`platforms`")
        return False
    if not r.roll_from:
        _row(lr, "plan", "error", "resolve did not decide the roll's from-version for this leg")
        return False
    name = doc.get("component", "server")
    to = (comp.from_env() or {}).get(name)
    if not isinstance(to, dict):
        _row(lr, "plan", "error", f"the run resolved no {name} to upgrade to (input `{name}`)")
        return False
    to_doc = {"form": to.get("form"), "version": to.get("version") or "", "bin": None}
    if to.get("form") == "build":
        built_on = (to.get("detail") or {}).get("runs_on") or hc.BUILD_RUNS_ON
        if r.runs_on and built_on != r.runs_on:
            _row(lr, "plan", "unimplemented",
                 f"the to-version is the branch's own build of {name}, made on `{built_on}`; this "
                 f"{lr.leg.platform} leg runs on `{r.runs_on}`, where that build cannot run (declare "
                 f"`build.{name}.runs_on: {r.runs_on}` to build it there)")
            return False
        state = _installed(lr.leg.work.parent, name)
        if not state or state.get("status") != inst.INSTALLED or not state.get("bin"):
            _row(lr, "plan", "error", f"the branch's build of {name} was not installed on this leg (the artifact "
                 f"harness-build-{name}, `ciris-harness install --built-only`)"
                 + (f": {state.get('note')}" if state and state.get("note") else ""))
            return False
        to_doc.update(bin=state["bin"], version=(state.get("detail") or {}).get("says") or state.get("version")
                      or to_doc["version"])
    lr.leg.roll = {"component": name, "from": dict(r.roll_from), "to": to_doc,
                   "while_running": doc.get("while_running", True)}
    frm = r.roll_from.get("version") or r.roll_from.get("spec")
    _row(lr, "plan", "pass", f"{name} {frm} -> {to_doc['version']}"
         + (" (the branch's own build)" if to_doc["form"] == "build" else "")
         + (", upgraded while it runs" if lr.leg.roll["while_running"] else ", stopped first"))
    return True


def _installed(work: Path, name: str) -> Optional[dict]:
    try:
        return (json.loads((Path(work) / inst.STATE).read_text(encoding="utf-8")) or {}).get(name)
    except (OSError, ValueError):
        return None


def _bound(doc: dict, key: str) -> float:
    return float(doc.get(key) or rl.IN_PLACE_BOUNDS[key][0])


def run(lr) -> None:
    """The in-place roll, after `entry`. Each phase is a `roll: <phase>` row of the leg's record."""
    doc, roll = lr.req.roll, lr.leg.roll
    vals = {**lr._values(), "from_version": str(roll["from"].get("version") or ""),
            "to_version": str(roll["to"]["version"]), "baseline": ""}
    if roll["to"].get("bin"):
        vals["to_bin"] = roll["to"]["bin"]
    ev = lr.leg.evidence

    def argv(key: str) -> Optional[list]:
        from ciris_harness import platform_leg as pl  # noqa: PLC0415  (the leg's own expansion)
        try:
            return pl.expand(doc[key], vals)
        except pl.DeclarationError as e:
            _row(lr, key, "error", f"roll.{key}: {e}")
            return None

    def cmd(key: str, limit: float) -> Optional[dict]:
        a = argv(key)
        if a is None:
            return None
        res = lr._run(f"roll: {key}", a, lr._remaining(limit), ev / f"roll-{key}.log")
        if res.get("outcome") == "timeout":
            res["detail"] = f"roll.{key} did not finish within {limit:.0f} s (its bound); its process group was killed"
        lr.mode.append(res)
        lr.write()
        return res

    def serving(want: str, limit: float, phase: str, verdict_late: str = "error") -> bool:
        a = argv("version")
        if a is None:
            return False
        end, said, t0 = time.monotonic() + lr._remaining(limit), "", time.monotonic()
        while True:
            rc, tail = (lr.command or _probe)(a, lr.root, min(60.0, lr._remaining(limit)), ev / "roll-version.log",
                                              {})
            said = (tail or "").strip().splitlines()[-1][-200:] if (tail or "").strip() else f"(exit {rc})"
            if rc == 0 and want and re.search(rf"(?<![\w.]){re.escape(want)}(?![\w.])", tail or ""):
                _row(lr, phase, "pass", f"`version` printed {want}", seconds=round(time.monotonic() - t0, 1))
                return True
            if time.monotonic() >= end:
                _row(lr, phase, verdict_late, f"`version` did not print {want!r} within {limit:.0f} s (its bound); "
                     f"it last said: {said}", seconds=round(time.monotonic() - t0, 1))
                return False
            time.sleep(POLL_S)

    if not serving(vals["from_version"], _bound(doc, "ready_timeout_s"), "from serving"):
        return
    if doc.get("baseline"):
        res = cmd("baseline", _bound(doc, "check_timeout_s"))
        if res is None or res["verdict"] != "pass":
            if res is not None and res["verdict"] == "fail":
                res["verdict"] = "error"                   # no baseline: the oracle cannot be asked
            return
        line = next((x for x in _log_lines(res) if x.startswith("BASELINE=")), None)
        vals["baseline"] = line.split("=", 1)[1] if line else ""
    if not roll["while_running"]:
        res = cmd("stop", _bound(doc, "upgrade_timeout_s"))
        if res is None or res["verdict"] != "pass":
            return
    res = cmd("upgrade", _bound(doc, "upgrade_timeout_s"))
    if res is None or res["verdict"] != "pass":
        return
    if not serving(vals["to_version"], _bound(doc, "ready_timeout_s"), "to serving"):
        return
    left = []
    for g in doc.get("leftovers") or []:
        a = argv_glob(g, vals)
        if a is None:
            _row(lr, "leftovers", "error", f"roll.leftovers {g!r} names a slot this leg does not provide")
            return
        left += sorted(globmod.glob(os.path.expanduser(a)))
    if left:
        _row(lr, "leftovers", "fail", f"{len(left)} leftover(s) after the upgrade: " + ", ".join(left[:10]))
        return
    if doc.get("leftovers"):
        _row(lr, "leftovers", "pass", f"none of {len(doc['leftovers'])} pattern(s) matched")
    cmd("check", _bound(doc, "check_timeout_s"))


def argv_glob(template: str, vals: dict) -> Optional[str]:
    try:
        return template.format_map(vals)
    except (KeyError, ValueError, IndexError):
        return None


def _log_lines(res: dict) -> list:
    try:
        return Path(res["log"]).read_text(encoding="utf-8", errors="replace").splitlines()
    except (OSError, KeyError):
        return []


def _probe(argv: list, cwd, timeout_s: float, log: Path, env: Optional[dict] = None):
    from ciris_harness import platform_leg as pl  # noqa: PLC0415
    return pl.run_command(argv, cwd, timeout_s, log, env)
