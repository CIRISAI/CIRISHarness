"""First run, driven from the cards: destinations, plans, runs, covering, chaos, and dials across devices.

    python3 -m ciris_harness.first_run destinations                       # the destinations check
    python3 -m ciris_harness.first_run plan new_id                         # one trace, as text (--json for data)
    python3 -m ciris_harness.first_run plan not_claimed --answers claim=failed+done --queue
    python3 -m ciris_harness.first_run run new_id --test-url http://127.0.0.1:9091 --node-url http://127.0.0.1:4243
    python3 -m ciris_harness.first_run run new_id --dry                    # what the run would do and wait for
    python3 -m ciris_harness.first_run cover --origin CSD-083 --mode node  # traces that reach every case of the chain
    python3 -m ciris_harness.first_run chaos --seed 7 --origin CSD-083 --mode node [--dry | --test-url ...]
    python3 -m ciris_harness.first_run dial plan testing/gate/dials/five_devices.yaml
    python3 -m ciris_harness.first_run dial run testing/gate/dials/five_devices.yaml --devices devices.json
    python3 -m ciris_harness.first_run worker --device b --test-url http://127.0.0.1:9092 --rendezvous URL --run ID
    python3 -m ciris_harness.first_run relay --listen 0.0.0.0:7480
    python3 -m ciris_harness.first_run replay harness-records/run-<time>.json   # re-plan a record; red if it moved
    python3 -m ciris_harness.first_run --manifest other/ciris-harness.json plan new_id   # another host's cards

WHERE THE PATHS COME FROM. `harness_config.HarnessConfig`: `--manifest` / `--cards` / `--destinations` /
`--cases` here, else the `ciris-harness.json` found from the working directory up, else `CIRIS_HARNESS_*`. The
app, the navigation and the failure type a session raises are the host's (`harness_ports`; this repo's are in
`host_adapters.py`), looked up only when a command needs them.

RECORDS. `run`, `dial run`, `cover` and `chaos` each write one run record (`run_record.py`; `--record PATH`, or
`harness-records/` under the working directory). `replay <record>` re-plans it and fails before driving anything
when a card, the overlay or the dial has moved the plan.

THE FIVE-PLATFORM SWITCH. `testing/gate/run_flows.py sign_in` makes the session every flow starts from. With
`CIRIS_FIRST_RUN=card` in the environment it calls `establish()` below (the card-driven run to `new_id`, or
`new_id_with_agent` on a with-AI leg, then the destination's node post-condition) in place of
`session_fixture.run_setup` and the `setup_outcomes` grading. Unset, nothing changes. In the five-platform workflow
it is the dispatch input `first_run` (script | card | card-lenient, the last with CIRIS_CARD_STRICT=0 while the
screens still draw old tags), set for every leg in the workflow's `env:`. Each leg's report and board line say which
ran, and a card run leaves `first_run_card.json` / `.txt` (the plan, the steps driven with their timings, the node's
post-condition reads, the verdict, and the harness provenance) in `shots/flows-<leg>/`, which the gallery tile
summarises.

`devices.json` for a dial: {"a": {"test_url": "http://127.0.0.1:9091", "node_url": "http://127.0.0.1:4243"},
"b": {"remote": true}, "c": {"api": "http://127.0.0.1:4245", "bindings": "bindings.json"}, ...}. A device with
`remote: true` is driven by a worker through `--rendezvous`; one with `api:` is a bare node driven over its HTTP API
(`api_device.py`), with the bindings that say which route answers each instance.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

from ciris_harness import card_plan as cp
from ciris_harness import harness_config as hc
from ciris_harness import harness_ports as ports
from ciris_harness import run_record as rr
from ciris_harness import stills

DEFAULT_TEXTS = {"username": "qaadmin", "password": "QaAdmin!2345", "label": "gate", "name": "gate"}
#: The texts a first run that drives a node mints off CI when nothing gives them (minted_texts, CIRISHarness#85).
MINTED_TEXTS = ("label", "name")


def minted_texts(texts: dict, given=(), env: dict | None = None) -> dict:
    """The owner's `label` and `name` a driven first run types: off CI, one value minted for the run
    (`gate-<8 hex>`, card_reach.minted) in place of each default nobody gave (`given`: the command line's, the run
    spec's, a replayed record's). On CI, and for a text given, nothing changes. Plans (`plan`, `--dry`) keep the
    defaults, so a plan reads the same on every machine."""
    from ciris_harness import card_reach  # noqa: PLC0415
    todo = [k for k in MINTED_TEXTS if k not in given and texts.get(k) == DEFAULT_TEXTS[k]]
    if not todo or card_reach.on_ci(env):
        return {}
    value = card_reach.minted(DEFAULT_TEXTS["label"], env)
    return {k: value for k in todo}


def _texts(args) -> dict:
    t = dict(DEFAULT_TEXTS)
    for kv in getattr(args, "text", None) or []:
        k, _, v = kv.partition("=")
        t[k] = v
    for kv in getattr(args, "text_env", None) or []:          # a secret text, read from the environment, never argv
        k, _, name = kv.partition("=")
        if not os.environ.get(name):
            raise SystemExit(f"--text-env {k}={name}: {name} is not set in this environment")
        t[k] = os.environ[name]
    if getattr(args, "username", None):
        t["username"] = args.username
    if getattr(args, "password", None):
        t["password"] = args.password
    return t


def _ctx(args) -> dict | None:
    return {"mode": args.mode} if getattr(args, "mode", None) else None


def _navigator(has_agent: bool = False):
    """The host's navigator (harness_ports.Navigator), looked up when a step first navigates, not before."""
    def go(drv, other: dict) -> str | None:
        return ports.need("navigator")(has_agent)(drv, other)
    return go


def _screen(base_url: str):
    """The host's app driver (harness_ports.Screen) for an automation server at `base_url`."""
    return ports.need("screen")(base_url)


def _node_reader():
    from ciris_harness import card_drive as dr  # noqa: PLC0415
    return ports.host().node_reader or dr.HttpNodeReader()


def _print_trace(t: cp.Trace, texts: dict, as_json: bool, queue: bool) -> None:
    if as_json:
        print(json.dumps(t.as_dict(), indent=1, sort_keys=True))
        return
    print(f"destination: {t.exit}   cards: {' -> '.join(t.cards)}   contexts: {t.contexts}")
    for line in t.lines(texts):
        print(line)
    if t.unarmable:
        print("cannot be armed on a real node:")
        for u in t.unarmable:
            print(f"  {u}")
    if queue:
        from ciris_harness import card_drive as dr  # noqa: PLC0415
        print("case proxy queue:", json.dumps(dr.proxy_queue(t.steps)))


def drive_trace(t: cp.Trace, drv, texts: dict, node_url: str | None, agent_url: str | None = None,
                control: str | None = None, strict: bool = True, j: cp.Journey | None = None,
                timeout: float = 60.0, log=print, sink: dict | None = None, settle: float = 60.0,
                after_step=None) -> dict:
    """Arm the proxy queue, drive the trace, read the node. Returns the report as a dict; raises DriveFailure.

    `sink`, when given, receives the live `card_drive.Report` under "report" before the first step, and the armed
    queue under "armed", so a caller can still write what was driven when the run goes red."""
    from ciris_harness import card_drive as dr  # noqa: PLC0415
    j = j or cp.Journey()
    q = dr.proxy_queue(t.steps)
    if sink is not None:
        sink["armed"] = q
    if q:
        if not control:
            raise dr.DriveFailure(f"the trace needs {len(q)} armed answer(s) and no case proxy control URL was given")
        from ciris_harness.case_proxy import Control  # noqa: PLC0415
        Control(control).queue(f"first_run/{t.exit}", q)
    node = _node_reader()
    d = dr.DeviceDriver(drv, timeout=timeout, strict=strict, texts=texts, navigate=_navigator(), log=log, node=node)
    if sink is not None:
        sink["report"] = d.report
    d.run(t.steps, after_step=after_step)
    if t.exit in j.ov.destinations and node_url:
        # The last steps are the app's own (Apply's writes, then opening the app), and the node answers them
        # after the screen has moved on, so the post-condition is read until it holds or `settle` runs out
        # (first seen on a real node: every read failed one second before the claim landed).
        deadline = time.monotonic() + settle
        while True:
            token = node.login(node_url, texts.get("username", ""), texts.get("password", ""))
            d.report.holds = dr.check_holds(j, t.exit, t.finals, node_url, agent_url, token, get=node.get)
            bad = [h for h in d.report.holds if h["result"] == "fail"]
            if not bad or time.monotonic() >= deadline:
                break
            time.sleep(2.0)
        if bad:
            d.report.ok = False
            d.report.failure = "the node does not hold what the destination says: " + "; ".join(
                f"{h['read']} {h['why']}" for h in bad)
            raise dr.DriveFailure(d.report.failure)
    return d.report.as_dict()


#: What `establish` leaves in the leg's artifacts, next to the flow reports (CIRISClient#395).
OUT_JSON = "first_run_card.json"
OUT_TEXT = "first_run_card.txt"


def observe(j, drv, timeout: float = 45.0, poll: float = 0.5) -> dict:
    """What the app shows before the run is planned: the first `observe:` row of the overlay whose tag is drawn.
    Returns {drawn, says, answers}; with no rows, or none drawn in time, the answers are empty and the plan
    keeps the overlay's defaults (and a run on a node that answers otherwise fails at that step, as before)."""
    rows = j.ov.observations()
    if not rows:
        return {"drawn": None, "says": "the overlay observes nothing", "answers": {}}
    end = time.monotonic() + timeout
    while True:
        try:
            tags = {e.test_tag for e in drv.tree()}
        except Exception:  # noqa: BLE001 — a tree read mid-transition is not an answer
            tags = set()
        for r in rows:
            if r["drawn"] in tags:
                return r
        if time.monotonic() > end:
            return {"drawn": None, "says": f"none of {[r['drawn'] for r in rows]} was drawn in {timeout:.0f}s",
                    "answers": {}}
        time.sleep(poll)


def establish(drv, username: str, password: str, llm=None, log=print, out_dir: Path | str | None = None,
              mode: str | None = None) -> str:
    """The five-platform runner's first run (CIRIS_FIRST_RUN=card): the card-driven run to `new_id`
    (`new_id_with_agent` when `llm` is given), then the node's post-condition. Raises the host's failure type
    (here session_fixture.SessionUnavailable, through harness_ports).

    `out_dir` (default `$CIRIS_FIRST_RUN_OUT`; neither, and nothing is written) receives `first_run_card.json` (the
    plan it followed, the destination, the node post-condition reads, timings, the verdict, the harness provenance)
    and `first_run_card.txt` (the same, to read), whether the run passed, went red, or could not be planned. Every
    failure, including cards that do not load mid-rebuild, is that failure type naming it, never a traceback.

    `mode` is the app's own (`node` or `agent`): a caller that knows which app it drives says so. Without it,
    `$CIRIS_CARD_MODE`, then `agent` with an `llm` and `node` without. The variable describes the LEG's app; a
    second app the leg starts (the call check's desktop peer, a node-only client) passes its own, because the iOS
    leg's `agent` planned that peer's wizard with a "Your agent" step it never draws (local iOS leg, 2026-12-10)."""
    failure = ports.failure_type()
    dest = "new_id_with_agent" if llm is not None else "new_id"
    mode = mode or os.environ.get("CIRIS_CARD_MODE") or ("agent" if llm is not None else "node")
    strict = os.environ.get("CIRIS_CARD_STRICT", "1") != "0"
    out = out_dir or os.environ.get("CIRIS_FIRST_RUN_OUT") or None
    texts = {**DEFAULT_TEXTS, "username": username, "password": password}
    texts.update(minted_texts(texts))
    record: dict = {"first_run": "card", "destination": dest, "mode": mode, "strict": strict, "ok": False,
                    "stage": "plan", "failure": None, "plan": None, "plan_lines": [], "report": None,
                    "node_url": None, "started": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                    "harness": None, "armed": []}
    t0 = time.monotonic()
    sink: dict = {}
    try:
        try:
            from ciris_harness import card_drive as dr  # noqa: PLC0415
            j = cp.Journey()
            seen = observe(j, drv)
            record["observed"] = seen
            if seen["drawn"]:
                log(f"  first run (card): the app drew {seen['drawn']}: {seen['says']}")
            t = cp.plan(j, dest, answers=dict(seen["answers"]) or None, texts=texts,
                        context=None if dest == "new_id_with_agent" else {"mode": mode})
        except cp.PlanError as e:
            raise failure(f"first run (card): no plan to {dest}: {e}") from None
        except Exception as e:  # noqa: BLE001 — cards mid-rebuild can fail to load in any way; say which
            raise failure(
                f"first run (card): the cards could not be planned to {dest} ({type(e).__name__}: {e}); "
                "the leg's first_run=script does not need them") from None
        try:
            record["harness"] = rr.provenance(j)
        except Exception as e:  # noqa: BLE001 — provenance is recorded, never a reason the leg goes red
            record["harness"] = {"error": f"{type(e).__name__}: {e}"}
        record["plan"] = t.as_dict()
        record["plan_lines"] = t.lines({k: v for k, v in texts.items() if k != "password"})
        record["stage"] = "drive"
        if llm is not None:
            texts.update({"api_key": getattr(llm, "key", "") or ""})
        try:
            record["node_url"] = str(drv.state().get("nodeUrl") or "") or None
        except Exception:  # noqa: BLE001 — an older client serves no /state
            record["node_url"] = None
        try:
            drive_trace(t, drv, texts, record["node_url"], control=os.environ.get("CIRIS_CASE_PROXY_CONTROL"),
                        strict=strict, j=j, log=log, sink=sink)
        except dr.DriveFailure as e:
            raise failure(f"first run (card) to {dest}: {e}") from None
        record["ok"], record["stage"] = True, "done"
        return drv.screen()
    except failure as e:
        record["failure"] = str(e)
        raise
    finally:
        rep = sink.get("report")
        record["report"] = rep.as_dict() if rep is not None else None
        record["armed"] = sink.get("armed") or []
        record["seconds"] = round(time.monotonic() - t0, 1)
        if out:
            write_record(Path(out), record, llm, secrets=(password, texts.get("api_key", "")))


def write_record(out: Path, record: dict, llm=None, secrets: tuple = ()) -> None:
    """The card run's own output, beside the flow reports. A provider key is scrubbed by the LLM choice;
    every other secret the run typed (the password, and its confirm, which the card models as text answers
    since the first-run rebuild) is replaced wherever it appears (`run_record.redact`), because a driven step's
    label quotes what was typed and the record is uploaded as a CI artifact."""
    def scrub(x: str) -> str:
        return llm.scrub(x) if llm is not None and hasattr(llm, "scrub") else x

    record = rr.redact(record, secrets)
    rep = record.get("report") or {}
    lines = [f"first run: card   destination: {record['destination']}   mode: {record['mode']}   "
             f"strict: {record['strict']}   {'PASS' if record['ok'] else 'FAIL'} in {record.get('seconds')}s"]
    if record.get("failure"):
        lines.append(f"failure (at {record['stage']}): {record['failure']}")
    lines += ["", "plan:"]
    lines += [f"  {x}" for x in record.get("plan_lines") or ["(none: the destination could not be planned)"]]
    lines += ["", "driven:"]
    lines += [f"  {s.get('n')}: {s.get('label')}" + (f"  ({s['seconds']}s)" if "seconds" in s else "")
              for s in rep.get("steps") or []]
    lines += [f"  warning: {w}" for w in rep.get("warnings") or []]
    lines += ["", "the node's post-condition:"]
    lines += [f"  {h.get('result')}: {h.get('read')} {h.get('why') or ''}".rstrip() for h in rep.get("holds") or []]
    try:
        out.mkdir(parents=True, exist_ok=True)
        (out / OUT_JSON).write_text(scrub(json.dumps(record, indent=1, default=str)), encoding="utf-8")
        (out / OUT_TEXT).write_text(scrub("\n".join(lines) + "\n"), encoding="utf-8")
    except OSError as e:
        print(f"  first run (card): could not write its record to {out}: {e}")


# ─── run records ─────────────────────────────────────────────────────────────

def _request(args, command: str) -> dict:
    """What a record needs to plan the same thing again."""
    keys = {"run": ("destination", "answers", "origin", "mode"), "chaos": ("seed", "origin", "mode"),
            "cover": ("origin", "mode"), "dial run": ("file",)}[command]
    out = {k: getattr(args, k, None) for k in keys}
    if command == "dial run":
        out["file"] = str(_dial_path(args.file))
    else:
        out["texts"] = _texts(args)
    return out


def _write(rec: rr.Recorder, args, command: str, camera=None) -> Path | None:
    """Write the record; with a camera, its stills' manifest beside it, naming the record's sha256."""
    path = Path(args.record) if getattr(args, "record", None) else rr.default_path(command)
    if camera is not None:
        taken = camera.finish()
        rec.doc["stills"] = {"dir": str(camera.out), "manifest": stills.MANIFEST,
                             "status": stills.worst([s["status"] for s in taken]), "taken": len(taken)}
    try:
        out = rec.write(path)
        print(f"record: {out}", file=sys.stderr)
    except OSError as e:
        print(f"record: could not write {path}: {e}", file=sys.stderr)
        return None
    if camera is not None:
        m = camera.write_manifest(record_sha256=rr.sha256(out), run=command)
        print(f"stills: {m}", file=sys.stderr)
    return out


def _spec(args) -> dict | None:
    """The run spec `--spec` names (run_spec.py), or None."""
    if not getattr(args, "spec", None):
        return None
    from ciris_harness import run_spec  # noqa: PLC0415
    return run_spec.load(args.spec)


def _camera(spec: dict | None, args, command: str, screens: dict, default: str | None,
            only: str | None = None, cycles: bool = False):
    """A camera for the spec's stills, writing beside the record (or in `--stills-dir`); None when the spec names
    no stills, or none on `only` (a platform leg's device: the other devices' moments are other legs'). `cycles`:
    this command runs the spec's cycles, whose before and after are stills too, so `--capture stills` on a spec
    with cycles and no `stills:` still has a camera."""
    if not spec or getattr(args, "capture", None) in ("none", "clips"):
        return None
    from ciris_harness import cycles as cy  # noqa: PLC0415
    from ciris_harness import run_spec  # noqa: PLC0415
    wanted = [m for m in stills.moments(spec) if only is None or m.device == only]
    asked = cycles and getattr(args, "capture", None) in ("stills", "marketing") and cy.from_spec(spec, only)
    if not wanted and not asked:
        return None
    path = Path(args.record) if getattr(args, "record", None) else rr.default_path(command)
    out = (Path(args.stills_dir) if getattr(args, "stills_dir", None) else
           Path(args.capture_dir) / "stills" if getattr(args, "capture_dir", None) else stills.stills_dir(path))
    names = {d: v["display_name"] for d, v in run_spec.display_names(spec).items()}
    return stills.Camera(out, wanted, screens, default=default, display_names=names, **stills.camera_settings(spec))


def planned_counts(cfg, target: str, modes: tuple = ("node", "agent"), answers: dict | None = None,
                   texts: dict | None = None) -> tuple:
    """(steps, held): how many steps the cards plan to `target`, and how many of them a pace is held after
    (capture.held_after: the person's, not the app's own and not the node's answers). Each is the most over the
    card modes a leg may run in (the leg's mode is its build's, known only on the leg). `resolve` counts a paced
    run's holds with `held`, with the `answers` the run spec gives a leg's device. `texts` is what the run types
    (default DEFAULT_TEXTS): a with-AI run types its provider's too (with_ai.plan_texts), and without them the cards
    cannot plan it. Raises card_plan.PlanError when no mode plans it."""
    from ciris_harness import capture as cap  # noqa: PLC0415
    from ciris_harness import journey as jr  # noqa: PLC0415
    j = cp.Journey(cfg=cfg)
    typed = dict(DEFAULT_TEXTS if texts is None else texts)
    counts, whys = [], []
    if jr.is_journey(j, target):
        # a journey's steps from the cards; its `reach:` legs add the shell's presses on a leg, which no host part
        # says here (resolve imports none), so they are not counted: the count is the least the leg will hold
        jd = jr.load(j, target)
        for mode in modes:
            for window in ("wide", "compact"):
                try:
                    steps = jr.plan(j, jd, {"screen": ""}, mode == "agent", window, mode, dict(typed)).steps
                    counts.append((len(steps), sum(1 for s in steps if cap.held_after(s))))
                except cp.PlanError as e:
                    whys.append(f"mode {mode} {window}: {e}")
        if not counts:
            raise cp.PlanError("; ".join(whys))
        return max(n for n, _ in counts), max(h for _, h in counts)
    for mode in modes:
        try:
            steps = cp.plan(j, target, answers=dict(answers) if answers else None, texts=dict(typed),
                            context={"mode": mode}).steps
            counts.append((len(steps), sum(1 for s in steps if cap.held_after(s))))
        except cp.PlanError as e:
            whys.append(f"mode {mode}: {e}")
    if not counts:
        raise cp.PlanError("; ".join(whys))
    return max(n for n, _ in counts), max(h for _, h in counts)


def planned_steps(cfg, target: str, modes: tuple = ("node", "agent"), answers: dict | None = None) -> int:
    """How many steps the cards plan to `target` (planned_counts, the first of the two)."""
    return planned_counts(cfg, target, modes, answers)[0]


def _pace(spec: dict | None, args, sleep=None, now=None):
    """(the hold after each step, what the record says of it) for a run: `capture.Pace` when the spec sets
    `pace.step_s` and the run films, cut short at the mesh deadline (`--clip-limit-s` from now: the leg passes what
    is left on the mesh clock). (None, None) with no pace; (None, why) when the run does not film."""
    from ciris_harness import capture as cap  # noqa: PLC0415
    said = cap.run_pace(spec, getattr(args, "capture", None))
    if said is None or not said["held"]:
        return None, said
    now = now or time.monotonic
    pace = cap.Pace(said["step_s"], deadline=_deadline(args, now), sleep=sleep, now=now)
    return pace, pace.as_dict()


def _deadline(args, now=None) -> float | None:
    """The mesh deadline as this run knows it, a time on the monotonic clock: `--clip-limit-s` from now (a platform
    leg passes what is left on the mesh clock). No pace and no cycle holds past it."""
    limit = getattr(args, "clip_limit_s", None)
    return (now or time.monotonic)() + float(limit) if limit else None


def _say(line: str, out=print) -> None:
    """Print a line that may hold a character the console cannot encode (a cycle's "pid A → B" on a Windows
    runner, whose redirected output is not UTF-8): as it is, else with what cannot be encoded replaced."""
    try:
        out(line)
    except UnicodeEncodeError:
        out(line.encode("ascii", "replace").decode("ascii"))


def _cycles(spec: dict | None, args, screens: dict, default: str | None, camera=None, timeline=None,
            secrets: tuple = (), only: str | None = None, **clock):
    """A `cycles.Runner` for the spec's cycles on this run's device (cycles.py), or None when it names none. Its
    stills go through `camera`, its two edges into `timeline`, and it holds nothing past the mesh deadline."""
    from ciris_harness import cycles as cy  # noqa: PLC0415
    wanted = cy.from_spec(spec, only)
    if not wanted:
        return None
    return cy.Runner(wanted, screens, default=default, camera=camera, timeline=timeline,
                     deadline=_deadline(args, clock.get("now")),
                     secrets=(*secrets, *rr.env_secrets(os.environ)), log=_say, **clock)


def _spec_record(rec: rr.Recorder, spec: dict | None, args) -> None:
    if spec is None:
        return
    from ciris_harness import run_spec  # noqa: PLC0415
    rec.doc["spec"] = {"path": str(args.spec), "sha256": rr.sha256(Path(args.spec))}
    rec.doc["display_names"] = run_spec.display_names(spec)


def _recorder(args, command: str, texts: dict | None = None) -> rr.Recorder:
    """`texts`: the texts the run really types, when they are more than the command line's (a run spec's device
    may give some), so the record's request replays them and its secrets are redacted."""
    req = _request(args, command)
    if texts is not None:
        req["texts"] = dict(texts)
    return rr.Recorder(command, req, secrets=rr.secret_texts(req.get("texts") or {}))


def _given_texts(args) -> set:
    """The texts the command line itself gives; a run spec's device does not replace them."""
    given = {kv.partition("=")[0] for kv in (getattr(args, "text", None) or []) +
             (getattr(args, "text_env", None) or [])}
    return given | {k for k in ("username", "password") if getattr(args, k, None)}


def _no_plan(args, texts: dict, facts_doc: dict, why: str) -> int:
    """A run that cannot be planned because of the device's facts: recorded as an `error` (the host's part broke,
    or named an input the cards do not have), before any step. The leg reads the record's `facts` into its own."""
    rec = _recorder(args, "run", texts)
    rec.doc["facts"] = facts_doc
    rec.doc["verdict"] = "error"
    rec.verdict(False, f"facts: {why}")
    _write(rec, args, "run")
    print(f"FAIL facts: {why}")
    return 1


# ─── commands ────────────────────────────────────────────────────────────────

def cmd_destinations(args) -> int:
    j = cp.Journey()
    t0 = time.monotonic()
    r = cp.check_exits(j)
    if args.json:
        print(json.dumps({"problems": r.problems, "reached": r.reached, "others": r.others, "explored": r.explored}, indent=1))
    else:
        for line in r.explored:
            print(f"explored {line}")
        for name, n in r.reached.items():
            print(f"destination {name}: reached by {n} end transition(s)")
        for name, n in r.others.items():
            print(f"other end {name}: {n}")
        for p in r.problems:
            print(f"FAIL {p}")
        print(f"destinations: {'ok' if not r.problems else 'FAIL'} ({time.monotonic() - t0:.0f}s)")
    return 1 if r.problems else 0


def cmd_plan(args) -> int:
    j = cp.Journey()
    texts = _texts(args)
    from ciris_harness import journey as jr  # noqa: PLC0415
    if jr.is_journey(j, args.destination):
        return jr.cmd_plan(args, texts)
    try:
        t = cp.plan(j, args.destination, answers=cp.parse_answers(args.answers), texts=texts, origin=args.origin,
                    context=_ctx(args))
    except cp.PlanError as e:
        print(f"FAIL {e}")
        return 1
    _print_trace(t, texts, args.json, args.queue)
    return 0


def plan_run(j: cp.Journey, req: dict) -> cp.Trace:
    """The trace of a `run` request (as a record holds it)."""
    ctx = {"mode": req["mode"]} if req.get("mode") else None
    # the facts the host said then and the spec's answers, as the record holds them, under what was asked (facts.py)
    answers = {**(req.get("facts") or {}), **(req.get("spec_answers") or {}), **cp.parse_answers(req.get("answers"))}
    return cp.plan(j, req["destination"], answers=answers, texts=dict(req["texts"]),
                   origin=req.get("origin"), context=ctx)


def plan_chaos(j: cp.Journey, req: dict) -> cp.Trace:
    return cp.chaos(j, req["origin"], {"mode": req["mode"]} if req.get("mode") else {}, req["seed"], dict(req["texts"]))


def plan_cover(j: cp.Journey, req: dict) -> dict:
    c = cp.cover(j, req["origin"], {"mode": req["mode"]} if req.get("mode") else {}, dict(req["texts"]))
    return {"card": c.card, "cases": c.cases, "covered": c.covered, "uncovered": c.uncovered,
            "traces": [t.as_dict() for t in c.traces]}


def cmd_run(args) -> int:
    from ciris_harness import card_drive as dr  # noqa: PLC0415
    j = cp.Journey()
    texts = _texts(args)
    from ciris_harness import journey as jr  # noqa: PLC0415
    if jr.is_journey(j, args.destination):
        if args.dry:
            return jr.cmd_plan(args, texts)
        return jr.cmd_run(args, texts)        # a task across cards, from an owned app (journey.py)
    # LOOK BEFORE PLANNING, ON A LIVE APP. The overlay's `observe:` rows say what the request cannot know (does this
    # node offer this platform's provider): establish() did this, the `run` command the platform leg calls did not,
    # and CIRISClient's first harness run planned "no provider" on an iOS simulator that drew Apple's button.
    # The request's own --answers win over what was observed.
    #
    # AND ASK THE HOST WHAT IS TRUE OF THE DEVICE (facts.py). A card's input can be a fact of the device and not a
    # choice (CIRISClient's `device.on_device`): the host's `facts` part says it, once, before the plan. It answers
    # under what the app drew, the run spec's own answers for this device, and --answers, in that order.
    from ciris_harness import facts as fx  # noqa: PLC0415
    spec = _spec(args)
    device = getattr(args, "device", None) or next(iter((spec or {}).get("devices") or {}), "app")
    try:
        # a replay hands over the spec's answers it recorded, and has no spec
        from_spec, spec_texts = ((dict(args.spec_answers), {}) if getattr(args, "spec_answers", None) is not None
                                 else fx.spec_answers(spec, device))
        asked = cp.parse_answers(args.answers)
    except cp.PlanError as e:
        print(f"FAIL {e}")
        return 1
    given = _given_texts(args)
    texts.update({k: v for k, v in spec_texts.items() if k not in given})
    if not args.dry:
        texts.update(minted_texts(texts, given | set(spec_texts)))
    observed, said = None, fx.absent()
    if args.test_url and not args.dry:
        live = _screen(args.test_url)
        # a replay uses the facts its record holds, so it does not depend on the device still saying the same
        said = fx.recorded(args.facts) if getattr(args, "facts", None) is not None else fx.read(device, live)
        if said["status"] == fx.ERROR:
            return _no_plan(args, texts, fx.record(said, {}, {}), said["why"])
        observed = observe(j, live)
        if observed["drawn"]:
            print(f"first run: the app drew {observed['drawn']}: {observed['says']}")
    answers, sources = fx.layer(fact=said["said"], observed=(observed or {}).get("answers"), spec=from_spec,
                                asked=asked)
    try:
        why = fx.undeclared(said["said"], cp.answer_names(j, args.destination, args.origin)) if said["said"] else ""
        if why:
            return _no_plan(args, texts, fx.record({**said, "status": fx.ERROR, "why": why}, answers, sources), why)
        t = cp.plan(j, args.destination, answers=answers or None, texts=texts, origin=args.origin,
                    context=_ctx(args))
    except cp.PlanError as e:
        print(f"FAIL {e}")
        return 1
    for name, over in fx.record(said, answers, sources)["overridden"].items():
        print(f"first run: the device's fact {name}={over['fact']} is overridden by the {over['by']} answer "
              f"{over['value']}")
    if args.dry:
        _print_trace(t, texts, False, True)
        for s in t.steps:
            if s.settle and s.drawn:
                print(f"  after {s.n} the screen shows: " + ", ".join(
                    f"{i}" + (f"={s.states[i]['state']}" if i in s.states else "") for i in s.drawn))
        return 0
    rec = _recorder(args, "run", texts)
    rec.provenance(j)
    rec.doc["plan"] = t.as_dict()
    rec.doc["observed"] = observed
    rec.doc["facts"] = fx.record(said, answers, sources)
    rec.doc["answers"] = fx.planned(t.answers, sources)
    # what a replay plans from: the facts as the host said them, and the spec's answers for this device
    rec.doc["request"].update(facts=dict(said["said"]), spec_answers=dict(from_spec))
    _spec_record(rec, spec, args)
    sink: dict = {}
    camera = clips = timeline = pace = cyc = reach = None
    try:
        drv = _screen(args.test_url)
        from ciris_harness import scroll_reach as sr  # noqa: PLC0415
        reach = sr.from_args(args, drv, device=device or "app")
        camera = _camera(spec, args, "run", {device: drv}, device, only=args.device or None, cycles=True)
        from ciris_harness import capture as cap  # noqa: PLC0415
        if spec is not None:
            # applied through the host's `display_name` part and recorded; a scene judges them, a run does not. A
            # run told `--no-display-name` applies none (a leg's first run before a journey: the journey applies it)
            rec.doc["display_names"] = {**rec.doc.get("display_names", {}),
                                        **cap.run_display_names(spec, {device: drv}, args)}
        timeline = cap.Timeline()
        if args.capture in ("clips", "marketing"):
            clips = cap.Clips(Path(args.capture_dir or "capture") / cap.CLIPS_DIR, {device: drv}, spec,
                              limit_s=args.clip_limit_s)
            clips.start(timeline)
        # the hold comes last: the still and the cut are taken at the step's end, then the screen is left to be seen
        pace, said = _pace(spec, args)
        if said is not None:
            rec.doc["pace"] = said
        # a cycle named after a step runs once that step's still and cut are taken (cycles.py)
        cyc = _cycles(spec, args, {device: drv}, device, camera, timeline, secrets=rec.secrets,
                      only=args.device or None)
        # scroll reach sweeps before the hold, so a filmed run does not hold a screen while it is being scrolled
        hooks = [h for h in (camera.after_step if camera else None, clips.after_step if clips else None,
                             cyc.after_step if cyc else None, reach.after_step if reach else None,
                             pace.after_step if pace else None) if h]
        if reach is not None:
            reach.after_step(None)                 # the screen the run starts on, before its first step
        rep = drive_trace(t, drv, texts, args.node_url, args.agent_url, args.control, strict=not args.lenient, j=j,
                          timeout=args.timeout, sink=sink,
                          after_step=(lambda st: [h(st) for h in hooks]) if hooks else None)
        # THE FILM ENDS WHERE THE PERSON LANDS. The plan's last step is the app's own act or the node's answer, so a
        # clip stopped there showed the screen before the one the person ends on (CIRISClient's first-run clips all
        # ended on Startup). Wait for what the destination says is drawn there (`ends_on:`), then hold `pace.end_s`.
        _land(j, t.exit, drv, args, rec, spec, pace)
        if reach is not None:
            reach.after_step(None)                 # the screen the run lands on is swept too
            rec.doc["scroll_reach"] = reach.as_dict()
            said_reach, why_reach = reach.verdict()
            if said_reach != "pass":
                raise dr.DriveFailure(why_reach)
        rec.verdict(True)
        if cyc is not None:
            # The first run passed: its `end` stills are taken at the device's last step, before any cycle sends
            # the app away, and then the `end` cycles run, with the clip still recording.
            if camera is not None:
                camera.finish()
            cyc.finish(True)
    except dr.DriveFailure as e:
        rec.verdict(False, str(e))
        print(f"FAIL {e}")
        return 1
    except BaseException as e:   # noqa: BLE001 — anything else is still recorded, then raised
        rec.verdict(False, f"{type(e).__name__}: {e}")
        raise
    finally:
        _fill(rec, sink)
        if pace is not None:
            rec.doc["pace"] = pace.as_dict()
        if cyc is not None:
            # whatever has not run by now is not attempted: the first run did not pass (a second call changes nothing)
            rec.doc["cycles"] = cyc.finish(False, str(rec.doc.get("failure") or ""))
        if clips is not None:
            m = clips.stop()
            rec.doc["clips"] = {"dir": str(clips.out), "status": m["status"], "clips": len(m["clips"]),
                                "verified": sum(1 for c in m["clips"] if c.get("verified") is True)}
        if timeline is not None and getattr(args, "capture_dir", None):
            if camera is not None:
                for s_ in camera.finish():
                    timeline.mark(s_["name"], "still", s_["device"], status=s_["status"], step=s_["step"])
            timeline.write(Path(args.capture_dir))
        _write(rec, args, "run", camera)
    print(json.dumps(rep, indent=1) if args.json else f"PASS {t.exit}: {len(rep['steps'])} steps; " + "; ".join(
        f"{h.get('read') or ''} {h['result']}" for h in rep["holds"]))
    # The exit code is the first run's. A cycle's status is in the record's `cycles`, which a leg reads into its own
    # row (cycles.leg_row), as it reads the stills manifest.
    return 0


def _land(j, dest: str | None, drv, args, rec: rr.Recorder, spec: dict | None, pace=None, sleep=None) -> None:
    """After a run's last step: wait for the destination's `ends_on:` to be drawn (a DriveFailure when it is not,
    naming what was drawn), then, when the run films with a pace, hold `pace.end_s` (capture.end_hold) so the clip
    ends on that screen. The record says what was waited for and how long was held."""
    from ciris_harness import capture as cap  # noqa: PLC0415
    from ciris_harness import card_drive as dr  # noqa: PLC0415
    body = getattr((getattr(getattr(j, "ov", None), "destinations", None) or {}).get(dest), "body", None) or {}
    ends_on = dr.ends_on_of(body.get("ends_on"))
    if ends_on is not None:
        last = dr.wait_drawn(drv, ends_on["tag"], ends_on["text"], float(getattr(args, "timeout", 60.0) or 60.0))
        rec.doc["ends_on"] = {**ends_on, "drawn": last is None, "last": last}
        if last is not None:
            raise dr.DriveFailure(f"the run ends on `{ends_on['tag']}`" + (
                f" saying {ends_on['text']!r}" if ends_on["text"] else "") + f"; after the last step the screen had it "
                f"{last}")
    said = cap.run_pace(spec, getattr(args, "capture", None))
    if said and said["held"] and said["end_s"]:
        deadline = getattr(pace, "deadline", None)            # the mesh deadline the run's pace holds to
        s = said["end_s"] if deadline is None else min(said["end_s"], max(0.0, deadline - time.monotonic()))
        (sleep or time.sleep)(s)
        rec.doc["end_hold_s"] = round(s, 3)


def _fill(rec: rr.Recorder, sink: dict) -> None:
    rep = sink.get("report")
    if rep is not None:
        rec.doc["steps"], rec.doc["holds"] = list(rep.steps), list(rep.holds)
        rec.doc["warnings"] = list(rep.warnings)
    rec.doc["armed"] = list(sink.get("armed") or [])


def cmd_cover(args) -> int:
    j = cp.Journey()
    t0 = time.monotonic()
    c = cp.cover(j, args.origin, {"mode": args.mode} if args.mode else {}, _texts(args))
    steps = sum(len(t.steps) for t in c.traces)
    rec = _recorder(args, "cover")
    rec.provenance(j)
    rec.doc["plan"] = {"card": c.card, "cases": c.cases, "covered": c.covered, "uncovered": c.uncovered,
                       "traces": [t.as_dict() for t in c.traces]}
    rec.verdict(True, None)      # cover plans and does not judge: the uncovered cases are in the plan, with why
    _write(rec, args, "cover")
    if args.json:
        print(json.dumps({"origin": c.origin, "context": c.context, "card": c.card, "cases": len(c.cases),
                          "covered": c.covered, "uncovered": c.uncovered, "traces": [t.as_dict() for t in c.traces],
                          "states": c.states, "edges": c.edges}, indent=1))
        return 0
    print(f"{c.card} from {c.origin} {c.context}: {len(c.cases)} cases, {len(c.covered)} reached by "
          f"{len(c.traces)} trace(s), {steps} steps in all ({time.monotonic() - t0:.0f}s)")
    for i, t in enumerate(c.traces):
        hit = sorted(k for k, v in c.covered.items() if v == i)
        print(f"  trace {i}: {len(t.steps)} steps, ends {t.exit}, proxy answers {sum(1 for s in t.steps if s.arm)}, "
              f"cases {', '.join(hit)}")
    for k, why in sorted(c.uncovered.items()):
        print(f"  NOT REACHED {k}: {why}")
    print(f"every edge instead: {c.edges} edges over {c.states} states; each edge is at least one driven step, so "
          f"at least {c.edges} steps (at ~3 s a step on a device: {c.edges * 3 / 3600:.1f} h), against {steps} for the cases")
    return 0


def cmd_chaos(args) -> int:
    j = cp.Journey()
    texts = _texts(args)
    t = cp.chaos(j, args.origin, {"mode": args.mode} if args.mode else {}, args.seed, texts)
    _print_trace(t, texts, args.json, True)
    print(f"seed {args.seed}: ends {t.exit}")
    rec = _recorder(args, "chaos")
    rec.provenance(j)
    rec.doc["plan"] = t.as_dict()
    if args.dry or not args.test_url:
        rec.verdict(True, None)
        rec.doc["driven"] = False
        _write(rec, args, "chaos")
        return 0
    from ciris_harness import card_drive as dr  # noqa: PLC0415
    sink: dict = {}
    try:
        drive_trace(t, _screen(args.test_url), texts, args.node_url, args.agent_url,
                    args.control, strict=not args.lenient, j=j, sink=sink)
    except dr.DriveFailure as e:
        rec.verdict(False, str(e))
        _fill(rec, sink)
        _write(rec, args, "chaos")
        print(f"FAIL seed {args.seed}: {e}")
        return 1
    rec.verdict(True)
    _fill(rec, sink)
    _write(rec, args, "chaos")
    print(f"PASS seed {args.seed}")
    return 0


def _rendezvous(args):
    from ciris_harness import card_coordinator as cc  # noqa: PLC0415
    token = os.environ.get(args.token_env) if getattr(args, "token_env", None) else None
    r = args.rendezvous
    if r.startswith("artifacts:"):
        # artifacts:<box>: the run's own artifacts, with the job's runtime credential from the environment
        # (artifact_mailbox.py); no token of the caller's. ONE mailbox for the process: it keeps what it fetched and
        # counts what it wrote against the job's 500 artifacts, so every remote device's executor shares it.
        from ciris_harness import artifact_mailbox as am  # noqa: PLC0415
        if getattr(args, "_mailbox", None) is None:
            args._mailbox = am.ArtifactMailbox(am.from_env(), r[len("artifacts:"):],
                                               getattr(args, "device", None) or "coordinator")
        return args._mailbox
    if r.startswith("github:"):
        # github:<owner/repo>#<issue>: the run's mailbox issue, with the workflow's GITHUB_TOKEN (--token-env)
        repo, _, issue = r[len("github:"):].partition("#")
        return cc.GitHubIssueRendezvous(repo, int(issue), token or "")
    if r.startswith("http"):
        return cc.HttpRendezvous(r, token)
    return cc.DirRendezvous(Path(r))


def device_facts(j, devices: dict, screens: dict, part=None) -> dict:
    """The facts of a dial's or scene's devices (facts.for_devices): each device with a Screen here is asked once,
    before the plan; a key its destination's cards do not declare is an `error`, by name. {} when the host
    registers no `facts` part: nothing is asked and nothing changes. `j` is a Journey, or a callable that makes
    one (made only when there is a part to ask)."""
    from ciris_harness import card_dial as cd  # noqa: PLC0415
    from ciris_harness import facts as fx  # noqa: PLC0415
    if part is None:
        try:
            part = ports.host().facts
        except Exception:  # noqa: BLE001 — an adapter that does not import is a part that is not there
            part = None
    if part is None:
        return {}
    j = j() if callable(j) else j

    def names_of(d: str) -> list:
        body = devices[d]
        return cp.answer_names(j, body["destination"], cd._origin_ctx(j.ov, body["destination"], body.get("mode"))[0])
    return fx.for_devices(devices, screens, names_of, part)


def _dial_path(name: str) -> Path:
    """A dial file: the path as given, else a name in the configuration's `dials` directory."""
    p = Path(name)
    if p.exists():
        return p
    cfg = hc.current()
    for cand in ((cfg.dials / name) if cfg.dials else None, (cfg.dials / f"{name}.yaml") if cfg.dials else None):
        if cand is not None and cand.exists():
            return cand
    return p


def default_run(word: str, given: str | None, workers: bool, env: dict | None = None) -> str:
    """`--run` of `dial run` and `scene run`: the one given; else `word` on CI or when workers on other processes
    share it (they were started with their own `--run`, whose default is the word); else minted for the run
    (card_reach.minted), so two local runs do not type one device name and one owner label (CIRISHarness#85)."""
    from ciris_harness import card_reach  # noqa: PLC0415
    if given:
        return given
    return word if workers else card_reach.minted(word, env)


def cmd_dial(args) -> int:
    from ciris_harness import card_dial as cd  # noqa: PLC0415
    from ciris_harness import facts as fx  # noqa: PLC0415
    path = _dial_path(args.file)
    devices, screens, said = {}, {}, {}
    try:
        dial = cd.load_dial(path)
        j = cp.Journey()
        if args.action == "run":
            # the apps are up: ask the host what is true of each device this process drives, before the plan
            devices = json.loads(Path(args.devices).read_text(encoding="utf-8"))
            screens = {d: _screen(dev["test_url"]) for d, dev in devices.items()
                       if d in dial.devices and isinstance(dev, dict) and dev.get("test_url")
                       and not dev.get("remote") and not dev.get("api")}
            said = device_facts(j, dial.devices, screens)
            dial.devices = fx.under(dial.devices, said)
        plan = cd.resolve(dial, j)
    except cp.PlanError as e:
        print(f"FAIL {e}")
        return 1
    if args.action == "plan":
        if args.json:
            print(json.dumps(plan.as_dict(), indent=1, sort_keys=True))
        else:
            print(f"dial {plan.dial}: devices in order {plan.order}; {len(plan.steps)} steps")
            print("\n".join(plan.lines()))
        return 0
    from ciris_harness import card_coordinator as cc  # noqa: PLC0415
    from ciris_harness import card_drive as dr  # noqa: PLC0415
    args.run = default_run("dial", args.run, bool(args.rendezvous))
    print(f"dial run: run id {args.run} (each device is qa-{args.run}-<platform>-<device>)")
    spec = _spec(args)
    rec = _recorder(args, "dial run")
    rec.doc["run_id"] = args.run
    rec.provenance(j, path)
    _spec_record(rec, spec, args)
    rec.doc["plan"] = plan.as_dict()
    rec.doc["facts"] = said
    if fx.problems(said):                  # a host's part that broke, or named an input the cards do not have
        why = "facts: " + "; ".join(fx.problems(said))
        rec.doc["verdict"] = "error"
        rec.verdict(False, why)
        _write(rec, args, "dial run")
        print(f"FAIL {why}")
        return 1
    if getattr(args, "capture", None) in ("clips", "marketing"):
        rec.doc["clips"] = {"status": "unimplemented", "why": "`dial run` records no clips; `scene run --devices` "
                            "does (a scene is a dial cut into beats)"}
    if (spec or {}).get("cycles"):
        rec.doc["cycles"] = [{"name": c["name"], "device": c["device"], "status": "unimplemented",
                              "why": "`dial run` runs no cycles; a cycle runs inside `run` (a leg's first run)"}
                             for c in spec["cycles"]]
    rec.doc["armed"] = []          # a dial arms nothing: every answer is the real node's (card_plan.steps_of real=True)
    secrets = [str(v) for t in plan.texts.values() for v in rr.secret_texts(t)]
    rec.secrets = tuple(set(rec.secrets) | set(secrets))
    ex = {}
    for d in plan.order:
        dev = devices.get(d) or {}
        if dev.get("remote"):
            if not args.rendezvous:
                print(f"FAIL device {d} is remote and no --rendezvous was given")
                return 1
            ex[d] = cc.RemoteExecutor(_rendezvous(args), args.run, d)
        elif dev.get("api"):
            from ciris_harness import api_device  # noqa: PLC0415
            ex[d] = api_device.from_spec(d, dev, plan.texts[d], run=args.run, base=Path(args.devices).parent)
        else:
            ex[d] = cc.LocalExecutor(dr.DeviceDriver(screens.get(d) or _screen(dev["test_url"]), name=d,
                                                     strict=not args.lenient, texts=plan.texts[d],
                                                     navigate=_navigator(), run=args.run,
                                                     node_url=dev.get("node_url"), node=_node_reader()))
    camera = _camera(spec, args, "dial run", {d: e.driver.drv for d, e in ex.items()
                                              if isinstance(e, cc.LocalExecutor)}, None)
    rep = cc.Coordinator(ex).run(plan.steps, after_step=camera.after_step if camera else None)
    rec.doc["steps"], rec.doc["observations"] = rep.steps, rep.observations
    rec.verdict(rep.ok, rep.failure)
    _write(rec, args, "dial run", camera)
    print(json.dumps(rep.as_dict(), indent=1) if args.json else
          (f"PASS dial {plan.dial} in {rep.seconds}s" if rep.ok else f"FAIL {rep.failure}"))
    if not args.json and rep.observations:
        print("observations (recorded, not judged): " + json.dumps(rep.observations, sort_keys=True))
    return 0 if rep.ok else 1


def worker_texts(spec: dict, device: str, base: dict) -> dict:
    """The texts a worker types on its device: the ones the coordinator's plan holds for that device.

    A step carries the NAME of its text (`text_key`), never the words, so the worker has to hold the same words
    the plan was made with. The plan's are card_dial's (`_answers_and_texts`): the spec's shared texts (a scene's
    `content`, a dial's `texts`), the device's answers that are texts, the device's own `texts`, and the device's
    name, which is always the test name `qa-<run>-<platform>-<device>` (card_reach.test_name; `{run}` is filled by
    the driver). A worker that held only the defaults and the content typed the default name (`gate`) where the
    coordinator's own device typed its test name: on the first scene across real runners the added phone would
    have named itself `gate` on the real network. A device the spec does not place (no `platform`) keeps the
    shared texts only, as before."""
    from ciris_harness import card_dial as cd  # noqa: PLC0415
    shared = {k: str(v) for k, v in ((spec.get("content") if spec.get("scene") else spec.get("texts")) or {}).items()}
    out = {**base, **{k: str(v) for k, v in (spec.get("content") or {}).items()}, **shared}
    body = (spec.get("devices") or {}).get(device)
    if isinstance(body, dict) and body.get("platform"):
        out.update(cd._answers_and_texts(device, {k: v for k, v in body.items() if k in cd.DEVICE_KEYS}, shared)[1])
    return out


def cmd_worker(args) -> int:
    from ciris_harness import card_coordinator as cc  # noqa: PLC0415
    from ciris_harness import card_drive as dr  # noqa: PLC0415
    texts = _texts(args)
    spec = _spec(args)
    if spec is not None:                          # the texts are the coordinator's plan's, for this device
        try:
            texts = worker_texts(spec, args.device, texts)
        except cp.PlanError as e:
            print(f"FAIL {e}")
            return 1
    drv = _screen(args.test_url)
    w = cc.Worker(_rendezvous(args), args.run, args.device,
                  dr.DeviceDriver(drv, name=args.device,
                                  strict=not args.lenient, texts=texts, navigate=_navigator(), run=args.run,
                                  node_url=args.node_url, node=_node_reader()))
    if spec is None:
        w.serve(platform=args.platform or "")
        return 0
    # A worker leg of a scene across runners (crossrun.py): this device's display name, stills and clip are its own.
    from ciris_harness import capture as cap  # noqa: PLC0415
    rec = rr.Recorder("worker", {"device": args.device, "run": args.run, "spec": str(args.spec)})
    rec.doc["display_names"] = cap.apply_display_names(spec, {args.device: drv})
    out = Path(args.capture_dir or "capture")
    camera = _camera(spec, args, "worker", {args.device: drv}, args.device, only=args.device)
    timeline = cap.Timeline()
    clips = None
    if args.capture in ("clips", "marketing"):
        clips = cap.Clips(out / cap.CLIPS_DIR, {args.device: drv}, spec, limit_s=args.idle_timeout)
        clips.start(timeline)
    hooks = [h for h in (camera.after_step if camera else None, clips.after_step if clips else None) if h]
    stopped = w.serve(idle_timeout=args.idle_timeout, platform=args.platform or "",
                      after_step=(lambda st: [h(st) for h in hooks]) if hooks else None)
    # THIS DEVICE'S STEPS, TIMED WHERE THEY RAN. The coordinator's record times a remote step from writing it to the
    # mailbox until the result is read back, so across real runners its `seconds` for this device are mostly the
    # mailbox's (CIRISClient run 49221559712: about 5 s a step on the phone, 0.2 s a step on the coordinator's own
    # desktop). The driver here timed each step on this runner: the same rows a `run` record has.
    rec.doc["steps"] = list(w.driver.report.steps)
    statuses = ["pass" if stopped else "error"]
    statuses += [v["status"] for v in rec.doc["display_names"].values()]
    if clips is not None:
        m = clips.stop()
        rec.doc["clips"] = {"dir": str(clips.out), "status": m["status"]}
        statuses.append(m["status"])
    if camera is not None:
        for s_ in camera.finish():
            timeline.mark(s_["name"], "still", s_["device"], status=s_["status"], step=s_["step"])
    timeline.write(out)
    rec.doc["verdict"] = stills.worst(statuses)
    rec.verdict(rec.doc["verdict"] == "pass", None if stopped else
                f"the coordinator never said stop within {args.idle_timeout:.0f} s idle")
    _write(rec, args, "worker", camera)
    return 0 if rec.doc["verdict"] in ("pass", "unimplemented") else 1


def cmd_reach(args) -> int:
    from ciris_harness import card_dial as cd  # noqa: PLC0415
    from ciris_harness import card_reach as rc  # noqa: PLC0415
    dial = cd.load_dial(_dial_path(args.file))
    provider = args.provider or dial.reach
    for n in rc.starts(provider, dial.devices, args.home):
        env = " ".join(f"{k}={v}" for k, v in n.env.items())
        print(f"{n.device:>6}: {env + ' ' if env else ''}ciris-server {' '.join(n.args)}" + (f"   # {n.note}" if n.note else ""))
    return 0


def cmd_relay(args) -> int:
    from ciris_harness import card_coordinator as cc  # noqa: PLC0415
    host, _, port = args.listen.rpartition(":")
    token = os.environ.get(args.token_env) if args.token_env else None
    r = cc.RelayServer(host or "127.0.0.1", int(port), token).start()
    print(f"dial relay on {r.url} (token {'set' if token else 'NOT set'})", flush=True)
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        r.stop()
    return 0


def replan(record: dict) -> tuple[dict, dict]:
    """(the plan, the provenance) of a record's request, planned against the inputs as they are now."""
    from ciris_harness import card_dial as cd  # noqa: PLC0415
    cmd, req = record["command"], record["request"]
    j = cp.Journey()
    dial = None
    if cmd == "run":
        plan = plan_run(j, req).as_dict()
    elif cmd == "chaos":
        plan = plan_chaos(j, req).as_dict()
    elif cmd == "cover":
        plan = plan_cover(j, req)
    elif cmd == "dial run":
        dial = Path(req["file"])
        plan = cd.resolve(cd.load_dial(dial), j).as_dict()
    else:
        raise hc.HarnessError(f"a record of `{cmd}` cannot be replayed")
    return json.loads(json.dumps(plan, default=str)), rr.provenance(j, dial)


def replay_check(record: dict) -> tuple[bool, list[str]]:
    """Re-plan a record. (True, notes) when the plan is the one recorded; (False, why) naming what moved."""
    try:
        plan, prov = replan(record)
    except cp.PlanError as e:
        return False, [f"the request no longer plans: {e}"]
    moved = rr.drift(record, prov)
    diff = rr.first_difference(record.get("plan"), plan)
    if diff is None:
        return True, [f"note: {m} (the plan is the same)" for m in moved]
    return False, (moved or ["no input digest moved; the engine plans differently"]) + [f"first difference: {diff}"]


def cmd_replay(args) -> int:
    record = rr.load(args.record_file)
    ok, notes = replay_check(record)
    for n in notes:
        print(n)
    if not ok:
        print(f"FAIL replay of {args.record_file}: the plan differs from the record; nothing was driven")
        return 1
    print(f"replay of {args.record_file}: the plan is the one recorded "
          f"({record['command']}, recorded {record.get('started')} at {(record.get('harness') or {}).get('version')})")
    if not args.test_url:
        return 0
    req = record["request"]
    if record["command"] not in ("run", "chaos"):
        print(f"FAIL replay drives `run` and `chaos` records; drive a `{record['command']}` record with its own command")
        return 1
    if any(v == rr.REDACTED for v in (req.get("texts") or {}).values()) and not args.text:
        print("FAIL the record's secrets are redacted; give them again with --text name=value")
        return 1
    texts = {**req["texts"], **dict(kv.partition("=")[::2] for kv in (args.text or []))}
    # `facts` and `spec_answers` come from the record's request: the run is planned from what the device said then,
    # and its host is not asked again. The rest are options a replay does not take.
    ns = argparse.Namespace(**{**{k: None for k in ("answers", "origin", "mode", "seed", "device", "spec", "capture",
                                                    "capture_dir", "stills_dir", "clip_limit_s", "text_env",
                                                    "facts", "spec_answers")}, **req, "text": [
        f"{k}={v}" for k, v in texts.items()], "username": None, "password": None, "json": False, "dry": False,
        "test_url": args.test_url, "node_url": args.node_url, "agent_url": args.agent_url, "control": args.control,
        "lenient": args.lenient, "timeout": args.timeout, "record": args.record})
    return (cmd_run if record["command"] == "run" else cmd_chaos)(ns)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--manifest", help="the harness manifest (default: ciris-harness.json from here up)")
    ap.add_argument("--cards", help="the card directory (overrides the manifest)")
    ap.add_argument("--destinations", help="the destinations overlay (overrides the manifest)")
    ap.add_argument("--cases", help="the cases file (overrides the manifest)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def common(p, run=False):
        p.add_argument("--origin", help="the wizard card to start from (default: the destination's first)")
        p.add_argument("--mode", choices=("node", "agent"), help="the context `mode` the wizard runs in")
        p.add_argument("--answers", help="name=value,... (a sequence: claim=failed+done); on a live app these win "
                       "over the run spec's answers for the device, over what the app drew, and over what the "
                       "host's `facts` part says of the device (facts.py)")
        p.add_argument("--text", action="append", help="a text the model does not hold, var=value (repeatable)")
        p.add_argument("--text-env", action="append", help="a secret text read from the environment, "
                       "var=ENV_NAME (repeatable): a provider key never goes on a command line")
        p.add_argument("--username")
        p.add_argument("--password")
        p.add_argument("--json", action="store_true")
        if run:
            p.add_argument("--test-url", default="http://127.0.0.1:9091")
            p.add_argument("--node-url")
            p.add_argument("--agent-url")
            p.add_argument("--control", help="the case proxy's control URL, when the trace arms answers")
            p.add_argument("--lenient", action="store_true", help="an instance the app does not draw is a warning")
            p.add_argument("--timeout", type=float, default=60.0)
            p.add_argument("--dry", action="store_true", help="print the plan and what each step waits for")

    def capture_args(p):
        p.add_argument("--capture", choices=("none", "stills", "clips", "marketing"),
                       help="what to capture (default: the run spec's stills, when it names any)")
        p.add_argument("--stills-dir", help="where the stills and their manifest go (default: beside the record)")
        p.add_argument("--capture-dir", help="stills/, clips/ and the cut list (cuts.json) go here")
        p.add_argument("--clip-limit-s", type=float, default=3600.0,
                       help="no clip runs longer than this, and no pace or cycle is held past it (a platform leg "
                            "passes what is left on the mesh clock)")

    def recorded(p):
        p.add_argument("--record", help="where the run record goes (default: harness-records/<command>-<time>.json)")

    p = sub.add_parser("destinations", help="the destinations check")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("exits", help="the same as destinations")
    p.add_argument("--json", action="store_true")
    def journey_args(p, run=False):
        p.add_argument("--window", choices=("wide", "compact"),
                       help="a journey's layout (journey.py): default compact on a phone leg, wide elsewhere")
        if run:
            p.add_argument("--leg-values", help="a journey's: the leg's values as JSON, handed to the host's `seed`")
            p.add_argument("--from-here", action="store_true",
                           help="a journey's: start where the app stands, not only where it opens (a developer's run)")
            p.add_argument("--keep-seed", action="store_true", help="a journey's: do not undo the seed afterwards")
            p.add_argument("--settle", type=float, default=90.0,
                           help="a journey's: seconds a hold is read for before it fails")

    p = sub.add_parser("plan")
    p.add_argument("destination")
    p.add_argument("--queue", action="store_true", help="also print the case proxy queue")
    common(p)
    journey_args(p)
    p = sub.add_parser("run")
    p.add_argument("destination")
    common(p, run=True)
    recorded(p)
    journey_args(p, run=True)
    p.add_argument("--spec", help="a run spec (run_spec.py): its device's `answers` answer the plan (under "
                   "--answers, over the host's `facts` part), its `stills` are taken, its device's display name "
                   "applied through the host's `display_name` part and recorded, "
                   "its `pace.step_s` held after each step when the run films (--capture clips), and its `cycles` "
                   "run: the app sent to the background and brought back through the host's `lifecycle` part, "
                   "judged resumed and not restarted (cycles.py)")
    p.add_argument("--device", help="the run spec's device this app is (a platform leg's); only its moments are taken")
    p.add_argument("--no-display-name", action="store_true",
                   help="do not apply the run spec's display name for this device. A platform leg says it to the "
                        "first run that makes the app owned for a journey (the journey applies the name, once the "
                        "app is owned), and to a journey on a leg that is none of the spec's devices")
    capture_args(p)
    from ciris_harness import scroll_reach as sr  # noqa: PLC0415
    sr.add_args(p)
    p = sub.add_parser("cover")
    common(p)
    recorded(p)
    p.set_defaults(origin="CSD-083", mode="node")
    p = sub.add_parser("chaos")
    p.add_argument("--seed", type=int, required=True)
    common(p, run=True)
    recorded(p)
    p.set_defaults(origin="CSD-083", mode="node", test_url=None)
    p = sub.add_parser("dial")
    p.add_argument("action", choices=("plan", "run"))
    p.add_argument("file", help="a dial file, or a dial's name in the configuration's `dials` directory")
    p.add_argument("--devices", help="devices.json: per device {test_url, node_url}, {remote: true} or {api, bindings}")
    p.add_argument("--rendezvous", help="the relay URL, a directory shared by processes on one machine, "
                                        "artifacts:<box> or github:<repo>#<issue>")
    p.add_argument("--run", default=None, help="the run id: each device's name and owner label is "
                   "qa-<run>-<platform>-<device>. Default: `dial` on CI or with --rendezvous (the workers' default); "
                   "off CI with every device here, `dial-<8 hex>`, minted per run")
    p.add_argument("--token-env", help="the environment variable that holds the relay's token")
    p.add_argument("--lenient", action="store_true")
    p.add_argument("--json", action="store_true")
    recorded(p)
    p.add_argument("--spec", help="a run spec (run_spec.py): its `stills` are taken, its display names recorded")
    capture_args(p)
    p = sub.add_parser("worker")
    p.add_argument("--device", required=True)
    p.add_argument("--platform")
    p.add_argument("--test-url", default="http://127.0.0.1:9091")
    p.add_argument("--rendezvous", required=True)
    p.add_argument("--run", default="dial")
    p.add_argument("--token-env")
    p.add_argument("--lenient", action="store_true")
    p.add_argument("--text", action="append")
    p.add_argument("--node-url", help="this device's node, for observations and the sign-out at the end")
    p.add_argument("--spec", help="a scene's run spec: this device's display name, stills and clip are taken here")
    p.add_argument("--idle-timeout", type=float, default=3600.0, help="stop when no step comes for this long")
    capture_args(p)
    recorded(p)
    p = sub.add_parser("reach", help="how each node of a dial is started under a reachability provider")
    p.add_argument("file")
    p.add_argument("--provider", help="default: the dial's `reach:` (card_reach.provider_names())")
    p.add_argument("--home", default="/tmp/dial")
    p = sub.add_parser("relay")
    p.add_argument("--listen", default="127.0.0.1:7480")
    p.add_argument("--token-env")
    p = sub.add_parser("replay", help="re-plan a run record; red, before driving, if the plan moved")
    p.add_argument("record_file")
    p.add_argument("--test-url", help="drive the record again on this app (run and chaos records)")
    p.add_argument("--node-url")
    p.add_argument("--agent-url")
    p.add_argument("--control")
    p.add_argument("--lenient", action="store_true")
    p.add_argument("--timeout", type=float, default=60.0)
    p.add_argument("--text", action="append", help="a redacted secret, given again: name=value")
    recorded(p)
    args = ap.parse_args(argv)
    given = {k: getattr(args, k) for k in ("cards", "destinations", "cases") if getattr(args, k)}
    try:
        if args.manifest or given:
            hc.use(hc.HarnessConfig.resolve(manifest=args.manifest, **given))
        return {"destinations": cmd_destinations, "exits": cmd_destinations, "plan": cmd_plan, "run": cmd_run,
                "cover": cmd_cover, "chaos": cmd_chaos, "dial": cmd_dial, "worker": cmd_worker,
                "relay": cmd_relay, "reach": cmd_reach, "replay": cmd_replay}[args.cmd](args)
    except hc.HarnessError as e:
        # The configuration cannot do what was asked (a member missing or wrong): named, never a traceback.
        print(f"FAIL harness configuration: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
