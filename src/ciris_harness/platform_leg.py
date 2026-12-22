"""The platform port: one app brought up on one runner, in the ENGINE's order, under the ENGINE's limits, with the
engine's board line and record. The host says how; the engine says when, for how long, and what it meant.

    ciris-harness platform declare --platform android --github-output "$GITHUB_OUTPUT" --github-env "$GITHUB_ENV"
    ciris-harness platform build --platform android --records records
    ciris-harness platform run --leg '{"platform": "android", "mode": "run", "target": "new_id"}' \
        --records records --evidence evidence --work "$HARNESS_WORK" [--spec runs/x.yaml]
    ciris-harness platform teardown --leg '{"platform": "android"}' --records records --work "$HARNESS_WORK"

THE PORT (H11). Five platforms, three kinds: `linux`, `windows` and `macos` are a desktop app on the runner,
`android` is an emulator on a Linux runner, `ios` a simulator on a macOS runner. Per leg the host implements, as a
`PlatformHost` it registers through `harness_ports.register(platform=<factory>)`:

  boot      the device: nothing on a desktop, an emulator or a simulator booted and answering
  install   the app on it, and whatever the node needs staged (the binary downloaded); BEFORE the mesh clock
  node      the node the app talks to, started with `leg.node_env` (the identity TTL); the mesh clock starts here
  launch    the app, in test mode; sets `leg.test_url` (its automation server) and `leg.node_url`
  health    the automation server answers
  entry     the app reached an entry screen (the host's set: Login, Setup, ...); returns the screen and what it checked
  teardown  leave nothing behind; called ALWAYS, also after a failed or timed-out step, and possibly twice

Each method takes `(leg, timeout_s)` and returns a sentence for the record. It raises to fail (the message is the
record's), raises `StepUnimplemented` for something the host cannot do on this platform yet, and should honour
`timeout_s` itself (a subprocess with a timeout). The engine bounds it regardless: a step that has not returned at
its limit is reported as a TIMEOUT, by name, and the leg goes straight to teardown. The thread it ran in is left
behind as a daemon (Python cannot kill a thread), which is why a host should bound its own commands.

THE ORDER IS THE ENGINE'S, and it keeps the three invariants CIRISClient's bringup.py learned on runners: test mode
is armed before the app starts (the host does that inside `install` or `launch`), the app is installed before
anything is forwarded, and the node is reachable before the app starts (`node` before `launch`). A failed step stops
the leg; nothing after it runs except teardown.

THE CAP (capped.py) APPLIES FROM THE FIRST NODE. `boot` and `install` are bring-up, before the clock (an emulator
boot is not mesh time). The clock starts as `node` starts, the node gets `CIRIS_NODE_IDENTITY_TTL_S` from it (an
end already in the job's environment, set by `resolve`, is kept), and a watchdog tears the leg down at the deadline.

THE MODE, after `entry`. `run`: the engine's own first run to the destination `target` by card
(`ciris-harness run <target> --test-url ...`, its record beside this one), then the consumer's declared suites.
`suite`: the suites only. A suite is the run spec's `suites.<name>` with `legs: all` or a list of platforms; its
`cmd` is an argv (never a shell line) whose `{placeholders}` are this leg's: `{python}`, `{platform}`, `{kind}`,
`{test_url}`, `{node_url}`, `{work}`, `{evidence}`, `{records}`, `{target}`, `{model}`, plus whatever the host put
in `leg.vars`; a token that is exactly `{name*}` becomes the value's words, one argument each (a module list).
`needs: [<suite>]` runs a suite only when those passed. Its limit is a TIMEOUT (an `error`).

A LEG SUITE'S VERDICT is read as the mesh's suites read theirs (suite.read_report): `format:` is `native`, `agent`,
`junit` or `json`, with `report:` naming the file (a glob; the newest match), and its per-case results go into the
leg's record (`tests`, and the agent's `incidents`), redacted by key, by value and by the suite's `redact:` names.
`format: exit` says the exit code is the verdict (exit 0 pass, anything else fail); it is the default when no
`report:` is named. A `report:` with no `format:` is refused (say which), and a report format with no `report:` is
refused. A named report that is not there after the suite is an `error`, with the suite's last lines.
Any other mode is `unimplemented` by name, never a pass.

THE WITH-AI FIRST RUN (with_ai.py). Mode `run` with a model other than `mock` (`<provider>:<model id>`) is decided
BEFORE bring-up: a provider with no named secret, or its secret absent, is `unimplemented` naming the secret
(`error` when the run spec's `model.required` is true), a key the provider refuses is `error`, and a host whose
adapter has no `ai` part is `unimplemented` by name. It never falls back to mock. Then, after `entry`, the host's
`ai(leg, timeout_s)` readies the with-AI path (the agent installed or embedded; it may set `leg.agent_url`, and
`leg.info["model_answered"]` when its app or node says which model answered). The host reads the model from
`leg.model` ({asked, provider, id, secret, required}; never the key) and the key from the environment variable
`leg.model["secret"]` names. The first run is the card run to `target` (the consumer's with-AI destination, such as
`new_id_with_agent`) in card mode `agent` (HARNESS_CARD_MODE overrides), with the texts `api_key` (from the
environment, never the command line), `provider` and `model`, and `base_url` for a provider with an OpenAI-compatible
address (with_ai.BASE_URLS). The record's `model` member says what was asked,
what the key check found, and which model answered, or that the record carries only what was asked.

THE MOCK MODEL. `mock` alone (the default) is a node run: no with-AI leg. `mock:<name>` (for example `mock:llm`)
asks for the with-AI first run against the consumer's mock model, for free: provider `mock`, no secret, no key
check, card mode `agent`, the texts `api_key=mock`, `provider=mock` and `model=<name>`, and the host's `ai` part
told `leg.model["provider"] == "mock"`. The `leg.agent_url` that part sets reaches the card run as `--agent-url`
on the mock model as on a real one, so the destination's `host: agent` reads are checked, not left unreadable. It
must be asked for by name; a real provider whose key is missing is
still `unimplemented`, never quietly mock. The `model` row and the record's `model` member say plainly that the
with-AI leg ran against the mock model.

THE CONSUMER'S OWN BUILD (build.py, install.py). The job's install step leaves `<work>/installed.json`; each
component built in this run is `leg.builds[<name>]` ({status, version, form, kind, ref, sha256, and `bin` for an
executable or `wheel` for a wheel, with `any_os`}) and in the record's `builds`. A wheel's path is also the suites'
`{<name>_wheel}` and HARNESS_<NAME>_WHEEL; the host installs it (in `install` or `node`). A build this runner cannot
use (a platform wheel built on another OS) is `unimplemented` by name before anything is brought up.

MODE ROLL (roll_leg.py): the in-place long jump. The host installs and runs the from-version (`leg.roll["from"]`),
the consumer's `upgrade` replaces it while it serves (or after `stop`), and the engine checks the to-version answers,
the leftovers are gone and the consumer's `check` holds. The to-version may be the branch's own build, on a runner
like the build's.

CYCLES (cycles.py). In mode `run`, a run spec's `cycles` on this leg's device run inside the first run: the app is
sent to the background and brought back through the host's `lifecycle` part, and judged resumed and not restarted.
The leg hands the first run the spec, its device and what is left on the mesh clock, and reads the first run's
record back into a `cycles` row: every cycle's own row, and the worst status as the row's verdict.

THE DEVICE'S ANSWERS AND FACTS (facts.py). In mode `run`, the run spec's `devices.<device>.answers` for this leg's
device reach the first run (the leg hands it the spec and the device), and so does what the host's optional `facts`
part says of the device, under them. The leg's record gains `facts` (what the host said, what was used, what an
explicit answer overrode) and `answers` (each planned answer and where it came from), read from the record the
first run, the scene or the dial wrote. A `facts` part that raised, or named an input the cards do not declare, is
a `facts` row with the verdict `error`.

A JOURNEY'S DISPLAY NAME (journey.py). When the leg's run is a journey, a run spec's `display_name` for this leg's
device is the journey's to apply: the first run that makes the app owned is told `--no-display-name`, so the name is
applied once, when the app is owned, and after everything that first run types. The leg tells the journey which of
the spec's devices its app is, also when nothing else on the leg asked (capture.leg_device); a leg that is none of
them tells the journey to apply none.

THE LOG GATE (log_gate.py). When the consumer declares one with `legs:` logs, each of those that exists as the
mesh clock starts is measured, and before teardown what was written after that is read for deny lines (the
record's `log gate` row: a deny line `fail`, a log it could not read `error`). Its slots are the leg suites'.

THE RECORD is written after every step, so a leg killed mid-step (the job's limit, a lost runner) still leaves a
record that names the step it was in, as an `error`. The board line is one line a reader scans five of.

THE DECLARATION. The consumer's manifest member `platform_legs` names a YAML file:

    harness_legs: 1
    java: "17"                                   # setup-java on every leg, when set
    legs:
      linux:   {build: "./gradlew :desktopApp:packageUberJarForCurrentOS --console=plain", cwd: client}
      android: {build: "./gradlew :androidApp:assembleDebug -PcirisServerVersion=${HARNESS_SERVER_PYPI}", cwd: client,
                limits: {boot: 1200}}
      ios:     {build: null, why: "the setup hook builds the simulator app"}

`build` is run through `retry-on-fetch` (fetch_retry.py): a fetch failure is retried, a compile error never.
`${NAME}` in it is the job's environment. A platform the file does not declare is `unimplemented` on that leg.
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import signal
import string
import subprocess
import sys
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable, Optional, Protocol, runtime_checkable

from ciris_harness import artifact_mailbox
from ciris_harness import capped
from ciris_harness import capture
from ciris_harness import components as comp
from ciris_harness import fetch_retry
from ciris_harness import harness_config as hc
from ciris_harness import harness_ports as ports
from ciris_harness import log_gate as lg
from ciris_harness import run_record as rr
from ciris_harness import stills
from ciris_harness import suite as su
from ciris_harness import with_ai

PLATFORMS = ("linux", "windows", "macos", "android", "ios")
#: The directory this engine is imported from, so a command the leg starts runs the same engine.
_ENGINE_SRC = str(Path(__file__).resolve().parent.parent)
#: What runs on each platform's runner: a desktop app, an Android emulator, an iOS simulator.
KIND = {"linux": "desktop", "windows": "desktop", "macos": "desktop", "android": "android", "ios": "ios"}
#: The order, which is the engine's.
STEPS = ("boot", "install", "node", "launch", "health", "entry")
TEARDOWN = "teardown"
#: Steps before the mesh clock: bring-up (capped.BRINGUP_MINUTES bounds their sum).
BEFORE_CLOCK = ("boot", "install")
#: The step the mesh clock starts at.
CLOCK_STEP = "node"
#: Each step's limit in seconds, per kind. An emulator boot under KVM is minutes, and in software it was 346 s and
#: then a dead system_server (CIRISClient five-platform-live-qa.yml, "Enable KVM"); a simulator app's first launch
#: unpacks an embedded Python. A consumer may change a limit in its declaration, within CEILING_S.
LIMITS_S = {
    "desktop": {"boot": 120, "install": 600, "node": 180, "launch": 180, "health": 180, "entry": 240, TEARDOWN: 180},
    "android": {"boot": 1200, "install": 900, "node": 180, "launch": 600, "health": 300, "entry": 300, TEARDOWN: 300},
    "ios": {"boot": 600, "install": 600, "node": 120, "launch": 300, "health": 300, "entry": 300, TEARDOWN: 300},
}
#: The most a declaration may set: bring-up within capped.BRINGUP_MINUTES, teardown within TEARDOWN_MINUTES, the
#: steps under the clock within the cap.
CEILING_S = {"boot": capped.BRINGUP_MINUTES * 60, "install": capped.BRINGUP_MINUTES * 60,
             "node": capped.CAP_MINUTES * 60, "launch": capped.CAP_MINUTES * 60, "health": capped.CAP_MINUTES * 60,
             "entry": capped.CAP_MINUTES * 60, TEARDOWN: capped.TEARDOWN_MINUTES * 60}
#: The first run's limit, before the mesh deadline cuts it shorter.
FIRST_RUN_LIMIT_S = 30 * 60
#: Modes a platform leg runs; every other mode is `unimplemented` on a leg.
LEG_MODES = ("run", "suite", "scene", "roll", "dial")
DECLARATION_VERSION = 1
DECLARATION_KEYS = {"harness_legs", "java", "legs"}
LEG_KEYS = {"build", "cwd", "why", "limits"}
SUITE_KEYS = {"cmd", "legs", "report", "timeout_minutes", "says", "format", "redact", "needs", "outputs",
              "inputs"}
#: How a leg suite's verdict is read: its exit code, or its report by the mesh's formats (suite.FORMATS).
EXIT_FORMAT = su.EXIT
LEG_FORMATS = (EXIT_FORMAT, *su.FORMATS)

PASS, FAIL, TIMEOUT, UNIMPLEMENTED, ERROR = "pass", "fail", "timeout", "unimplemented", "error"
#: A step's outcome as one of the four statuses: a timeout is the harness not getting an answer, an error.
STATUS = {PASS: "pass", FAIL: "fail", TIMEOUT: "error", UNIMPLEMENTED: "unimplemented", ERROR: "error"}
WORST = ("error", "fail", "unimplemented", "pass")


class StepUnimplemented(Exception):
    """The host cannot do this step on this platform yet; the message says why. The leg is `unimplemented`."""


class DeclarationError(hc.HarnessError):
    """The consumer's platform declaration is malformed; the message names the key."""


@dataclass
class Leg:
    platform: str
    work: Path
    evidence: Path
    kind: str = ""
    #: the app's automation server, set by the host's `launch`
    test_url: str = ""
    #: the node the app talks to, set by the host (`node` or `launch`)
    node_url: str = ""
    #: set by the engine before `node`: the environment every node of this leg starts with (the identity TTL)
    node_env: dict = field(default_factory=dict)
    #: set by the host: extra `{placeholders}` for the suites' commands (`node_binary`, ...)
    vars: dict = field(default_factory=dict)
    #: set by the host: what the record should say about this leg (artifact, versions, ...)
    info: dict = field(default_factory=dict)
    #: set by the engine on a with-AI leg: {asked, provider, id, secret, required}. The key is in the environment
    #: variable `secret` names, never here.
    model: dict = field(default_factory=dict)
    #: set by the host's `ai` part: the agent the with-AI first run's post-conditions read
    agent_url: str = ""
    #: set by the engine in mode roll (roll_leg.py): {component, from, to, while_running}; the host installs `from`
    roll: dict = field(default_factory=dict)
    #: set by the engine from <work>/installed.json: each component built in this run (build.py) as the install
    #: step found it: {status, version, form, kind, ref, sha256, bin | wheel, any_os, note}. A wheel is the host's
    #: to install.
    builds: dict = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.platform not in KIND:
            raise hc.HarnessError(f"platform {self.platform!r} is not one of {list(PLATFORMS)}")
        self.kind = KIND[self.platform]
        self.work, self.evidence = Path(self.work), Path(self.evidence)


@runtime_checkable
class PlatformHost(Protocol):
    def boot(self, leg: Leg, timeout_s: float) -> str: ...
    def install(self, leg: Leg, timeout_s: float) -> str: ...
    def node(self, leg: Leg, timeout_s: float) -> str: ...
    def launch(self, leg: Leg, timeout_s: float) -> str: ...
    def health(self, leg: Leg, timeout_s: float) -> str: ...
    def entry(self, leg: Leg, timeout_s: float) -> str: ...
    def teardown(self, leg: Leg, timeout_s: float) -> str: ...


@dataclass
class StepResult:
    name: str
    outcome: str
    detail: str = ""
    seconds: float = 0.0
    limit_s: float = 0.0

    @property
    def status(self) -> str:
        return STATUS[self.outcome]


def bounded(fn: Callable, timeout_s: float, *args) -> tuple[str, str]:
    """(outcome, detail) of `fn(*args)` run for at most `timeout_s`: pass, fail (it raised), unimplemented (it raised
    StepUnimplemented), or timeout (it had not returned; its thread is abandoned as a daemon)."""
    box: dict = {}

    def go():
        try:
            box["v"] = fn(*args)
        except StepUnimplemented as e:
            box["u"] = str(e) or "unimplemented"
        except BaseException as e:  # noqa: BLE001 — the record says what broke
            box["e"] = f"{type(e).__name__}: {e}"
    t = threading.Thread(target=go, daemon=True, name=f"harness-step-{getattr(fn, '__name__', 'step')}")
    t.start()
    t.join(timeout_s)
    if t.is_alive():
        return TIMEOUT, f"no answer within its limit of {timeout_s:.0f} s; abandoned, the leg goes to teardown"
    if "u" in box:
        return UNIMPLEMENTED, box["u"]
    if "e" in box:
        return FAIL, box["e"]
    return PASS, "" if box.get("v") is None else str(box["v"])


def worst(statuses) -> str:
    s = set(statuses)
    return next((x for x in WORST if x in s), "pass")


# ─── the declaration ─────────────────────────────────────────────────────────

def load_declaration(path: Path) -> dict:
    import yaml  # noqa: PLC0415
    p = Path(path)
    try:
        doc = yaml.safe_load(p.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as e:
        raise DeclarationError(f"{p}: cannot read the platform declaration ({e})") from None
    return validate_declaration(doc, str(p))


def validate_declaration(doc, where: str = "platform declaration") -> dict:
    if not isinstance(doc, dict):
        raise DeclarationError(f"{where}: a mapping")
    if doc.get("harness_legs") != DECLARATION_VERSION or isinstance(doc.get("harness_legs"), bool):
        raise DeclarationError(f"{where}: `harness_legs` is {DECLARATION_VERSION}, not {doc.get('harness_legs')!r}")
    bad = sorted(set(doc) - DECLARATION_KEYS)
    if bad:
        raise DeclarationError(f"{where}: unknown key(s) {bad}; a declaration has {sorted(DECLARATION_KEYS)}")
    if "java" in doc and not isinstance(doc["java"], str):
        raise DeclarationError(f"{where}: `java` is a version string, not {doc['java']!r}")
    legs = doc.get("legs") or {}
    if not isinstance(legs, dict):
        raise DeclarationError(f"{where}: `legs` maps a platform to its build")
    for p, body in legs.items():
        if p not in PLATFORMS:
            raise DeclarationError(f"{where}: legs.{p}: not a platform ({list(PLATFORMS)})")
        if not isinstance(body, dict):
            raise DeclarationError(f"{where}: legs.{p}: a mapping")
        bad = sorted(set(body) - LEG_KEYS)
        if bad:
            raise DeclarationError(f"{where}: legs.{p}: unknown key(s) {bad}; a leg has {sorted(LEG_KEYS)}")
        if body.get("build") is not None and (not isinstance(body["build"], str) or not body["build"].strip()):
            raise DeclarationError(f"{where}: legs.{p}.build is a command line or null, not {body['build']!r}")
        if body.get("build") is None and not body.get("why"):
            raise DeclarationError(f"{where}: legs.{p}: no build, so `why` says what builds the app instead")
        limits = body.get("limits") or {}
        if not isinstance(limits, dict):
            raise DeclarationError(f"{where}: legs.{p}.limits maps a step to seconds")
        for step, v in limits.items():
            if step not in CEILING_S:
                raise DeclarationError(f"{where}: legs.{p}.limits.{step}: not a step ({list(CEILING_S)})")
            if isinstance(v, bool) or not isinstance(v, int) or v < 1 or v > CEILING_S[step]:
                raise DeclarationError(f"{where}: legs.{p}.limits.{step} is whole seconds from 1 to "
                                       f"{CEILING_S[step]}, not {v!r}")
        merged = {**LIMITS_S[KIND[p]], **limits}
        if sum(merged[s] for s in BEFORE_CLOCK) > capped.BRINGUP_MINUTES * 60:
            raise DeclarationError(f"{where}: legs.{p}: boot + install limits exceed the bring-up budget "
                                   f"({capped.BRINGUP_MINUTES} min, capped.BRINGUP_MINUTES)")
    return doc


def limits_for(platform: str, declaration: Optional[dict]) -> dict:
    body = ((declaration or {}).get("legs") or {}).get(platform) or {}
    return {**LIMITS_S[KIND[platform]], **(body.get("limits") or {})}


def platform_suites(spec: Optional[dict], platform: str) -> dict:
    """name -> suite, for the spec's suites that run on this platform's leg (`legs: all` or a list naming it)."""
    out = {}
    for name, s in ((spec or {}).get("suites") or {}).items():
        if not isinstance(s, dict) or "legs" not in s:
            continue                                   # a mesh suite (H4), not a leg's
        bad = sorted(set(s) - SUITE_KEYS)
        if bad:
            raise DeclarationError(f"suites.{name}: unknown key(s) {bad}; a suite has {sorted(SUITE_KEYS)}")
        legs = s["legs"]
        if legs != "all" and not (isinstance(legs, list) and set(legs) <= set(PLATFORMS)):
            raise DeclarationError(f"suites.{name}.legs is `all` or a list of {list(PLATFORMS)}, not {legs!r}")
        if not isinstance(s.get("cmd"), str) or not s["cmd"].strip():
            raise DeclarationError(f"suites.{name}.cmd is a command line")
        _check_report(name, s)
        needs = s.get("needs") or []
        known = list((spec or {}).get("suites") or {})
        if not isinstance(needs, list) or not set(needs) <= set(known[:known.index(name)]):
            raise DeclarationError(f"suites.{name}.needs lists suites declared before it, not {needs!r}")
        if legs == "all" or platform in legs:
            out[name] = s
    return out


def _check_report(name: str, s: dict) -> None:
    """`format` and `report` of a leg suite: `exit` (the default without a report), or a report format with the
    report it reads. A report named with no format is refused, so a report is never silently left unread."""
    fmt, report = s.get("format"), s.get("report")
    if report is not None and (not isinstance(report, str) or not report.strip()):
        raise DeclarationError(f"suites.{name}.report is a path or a glob, not {report!r}")
    if fmt is None:
        if report is not None:
            raise DeclarationError(f"suites.{name}: `report` is named and `format` is not; say how it is read "
                                   f"({list(su.FORMATS)}), or `format: {EXIT_FORMAT}` to keep the exit code as "
                                   "the verdict")
        return
    if fmt not in LEG_FORMATS:
        raise DeclarationError(f"suites.{name}.format is one of {list(LEG_FORMATS)}, not {fmt!r}")
    if fmt != EXIT_FORMAT and report is None:
        raise DeclarationError(f"suites.{name}: format {fmt} reads a report, and no `report` is named")
    red = s.get("redact") or []
    if not isinstance(red, list) or not all(isinstance(x, str) and x for x in red):
        raise DeclarationError(f"suites.{name}.redact is a list of member names")


# ─── running a command the leg asked for (the first run, a suite) ────────────

def run_command(argv: list, cwd: Optional[Path], timeout_s: float, log: Path, env: Optional[dict] = None) \
        -> tuple[Optional[int], str]:
    """(exit code, or None on a timeout; the last lines of its output). Its own process group, killed whole on a
    timeout, so a suite's children do not outlive it; everything it printed goes to `log`."""
    log.parent.mkdir(parents=True, exist_ok=True)
    kw: dict = {"start_new_session": True} if os.name == "posix" else {}
    with log.open("wb") as fh:
        try:
            p = subprocess.Popen(argv, cwd=str(cwd) if cwd else None, stdout=fh, stderr=subprocess.STDOUT,
                                 env={**os.environ, **(env or {})}, **kw)
        except (FileNotFoundError, NotADirectoryError, PermissionError) as e:
            return 127, f"{argv[0]}: cannot run ({e})"
        try:
            rc: Optional[int] = p.wait(timeout=max(1.0, timeout_s))
        except subprocess.TimeoutExpired:
            from ciris_harness import teardown as td  # noqa: PLC0415  (local: keeps the import block as it is)
            rc = None
            td.stop_group(p, td.KILL or signal.SIGTERM, grace=30, kill_wait=30)
    tail = log.read_text(encoding="utf-8", errors="replace").splitlines()[-15:]
    return rc, "\n".join(tail)


def expand(cmd: str, values: dict) -> list:
    """An argv from a command line: split first (so a value with a space stays one argument), then each token's
    `{placeholders}` filled. A placeholder the leg does not provide is a DeclarationError naming it."""
    out = []
    for tok in shlex.split(cmd):
        if tok.startswith("{") and tok.endswith("*}") and tok[1:-2].isidentifier():
            if tok[1:-2] not in values:
                raise DeclarationError(f"the command names {tok}, which this leg does not provide "
                                       f"(it provides {sorted(values)})")
            out.extend(str(values[tok[1:-2]]).split())
            continue
        try:
            out.append(tok.format_map(values))
        except KeyError as e:
            raise DeclarationError(f"the command names {{{e.args[0]}}}, which this leg does not provide "
                                   f"(it provides {sorted(values)})") from None
        except (ValueError, IndexError) as e:
            raise DeclarationError(f"the command's token {tok!r} is not a template ({e})") from None
    return out


def expand_env(cmd: str, env: Optional[dict] = None) -> list:
    """An argv from a build line: `${NAME}` is the job's environment; an unset name is a DeclarationError."""
    env = dict(os.environ if env is None else env)
    out = []
    for tok in shlex.split(cmd):
        try:
            out.append(string.Template(tok).substitute(env))
        except KeyError as e:
            raise DeclarationError(f"the build names ${{{e.args[0]}}}, which is not set in this job") from None
        except ValueError as e:
            raise DeclarationError(f"the build's token {tok!r} is not a template ({e})") from None
    return out


# ─── one leg ─────────────────────────────────────────────────────────────────

@dataclass
class Request:
    mode: str = "run"
    target: str = ""
    strictness: str = "strict"
    model: str = "mock"
    suites: dict = field(default_factory=dict)
    #: what the leg captures (capture.py): none | stills | clips | marketing
    capture: str = "none"
    #: the run spec's path, as the first run is given it (its stills, its scene)
    spec: str = ""
    #: the run spec's device this leg's app is (capture.leg_device)
    device: str = ""
    #: an A/B run's arm (`a` or `b`, ab.py), the leg's name (`android-b`), and what the arm is: its client
    #: identity, its CIRIS_VARIANT_* environment and the run's seed (the same in both arms)
    arm: str = ""
    name: str = ""
    client: dict = field(default_factory=dict)
    variant: dict = field(default_factory=dict)
    seed: str = ""
    #: a scene across runners (crossrun.py): {run, coordinator, devices, device, role}
    cross: dict = field(default_factory=dict)
    #: the run spec's `model:` rules (with_ai.validate): required, key_check
    model_rules: dict = field(default_factory=dict)
    #: mode roll (roll_leg.py): the spec's `roll:`, the from-version resolve decided, and this leg's runner
    roll: dict = field(default_factory=dict)
    roll_from: dict = field(default_factory=dict)
    runs_on: str = ""


class LegRun:
    """One leg: the steps in order, then the mode, then teardown whatever happened; a record after each."""

    def __init__(self, host: PlatformHost, leg: Leg, req: Request, records: Path, clock: capped.MeshClock,
                 limits: Optional[dict] = None, root: Optional[Path] = None,
                 command: Optional[Callable] = None, now: Callable[[], float] = time.monotonic,
                 capture_dir: Optional[Path] = None, media_fetch: Optional[Callable] = None,
                 rendezvous=None, address: Optional[dict] = None, log_gate: Optional[lg.Gate] = None,
                 nat_reader: Optional[Callable] = None):
        self.host, self.leg, self.req, self.clock = host, leg, req, clock
        #: the consumer's log gate (log_gate.py); its `legs:` logs are measured at the node and read before teardown
        self.log_gate = log_gate
        self._gate_base: dict = {}
        self.records, self.root = Path(records), Path(root) if root else Path.cwd()
        #: where the leg's stills (and clips) go; uploaded as its own artifact, never under the records
        self.capture_dir = Path(capture_dir) if capture_dir else self.records.parent / "capture"
        #: (url, limit) -> bytes: how a scene's media is fetched (scene._fetch; a fake in tests)
        self.media_fetch = media_fetch
        #: a cross-runner scene's mailbox (crossrun.mailbox from HARNESS_RENDEZVOUS; a fake in tests) and its address
        self.address = address if address is not None else json.loads(os.environ.get("HARNESS_RENDEZVOUS") or "{}")
        self.rendezvous = rendezvous
        #: (node_url, token) -> the node's direct-link count (card_reach.direct_links; a fake in tests)
        self.nat_reader = nat_reader
        self.limits = {**LIMITS_S[leg.kind], **(limits or {})}
        self.command, self.now = command, now
        self.steps: list[StepResult] = []
        self.mode: list[dict] = []
        #: a with-AI leg's `model` member (decide_model, _model_answered); None on a leg without one
        self.model_doc: Optional[dict] = None
        #: what the host's `facts` part said of the device and where each planned answer came from (facts.py),
        #: read from the record the first run, scene or dial wrote; None when that record has neither
        self.facts_doc: Optional[dict] = None
        self.current = ""
        self._torn = threading.Lock()
        self._teardown: Optional[StepResult] = None
        self.started = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

    @property
    def path(self) -> Path:
        return self.records / f"platform-{self.leg.platform}.json"

    # ── the record ───────────────────────────────────────────────────────────

    def verdict(self) -> tuple[str, Optional[str]]:
        rows = [(s.name, s.status, s.detail) for s in self.steps]
        rows += [(m["name"], m["verdict"], m["detail"]) for m in self.mode]
        if self.current:
            rows.append((self.current, "error", f"the leg was stopped during `{self.current}` (no answer was "
                                                 "recorded; the job's limit or a lost runner)"))
        if not rows:
            return "error", "the leg recorded no step"
        v = worst(r[1] for r in rows)
        why = "; ".join(f"{n}: {d}" for n, st, d in rows if st != "pass" and st == v) or None
        return v, why

    def record(self) -> dict:
        v, why = self.verdict()
        doc = {"command": "platform", "started": self.started, "verdict": v, "ok": v == "pass", "failure": why,
               "platform": self.leg.platform, "kind": self.leg.kind,
               "request": asdict(self.req) | {"suites": sorted(self.req.suites)},
               "steps": [asdict(s) | {"status": s.status} for s in self.steps],
               "teardown": asdict(self._teardown) if self._teardown else None, "mode": self.mode,
               "in_step": self.current or None, "test_url": self.leg.test_url, "node_url": self.leg.node_url,
               "info": self.leg.info, "limits_s": self.limits, "mesh": self.clock.as_record(),
               "capture": {"value": self.req.capture, "dir": str(self.capture_dir)} if self.req.capture != "none"
               else None, "model": self.model_doc, "roll": self.leg.roll or None,
               "builds": self.leg.builds or None, **(self.facts_doc or {})}
        comps = comp.from_env()
        if comps is not None:
            doc["components"] = comps
        if hc.bundle_named() is not None:
            doc["cards_bundle"] = hc.bundle_named()
        if self.req.arm:
            doc.update(arm=self.req.arm, leg=self.req.name or f"{self.leg.platform}-{self.req.arm}",
                       client=self.req.client, variant=self.req.variant, seed=self.req.seed)
        doc["board"] = board_line(doc)
        return doc

    def write(self) -> dict:
        doc = self.record()
        self.records.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(doc, indent=1, sort_keys=True, default=str) + "\n", encoding="utf-8")
        return doc

    # ── the steps ────────────────────────────────────────────────────────────

    def step(self, name: str) -> StepResult:
        limit = float(self.limits[name])
        if name == CLOCK_STEP:
            self._gate_base = lg.baseline(self.log_gate, "legs", self._values())
            self.clock.start()
            env = self.clock.node_env()
            self.leg.node_env = {capped.IDENTITY_TTL_ENV: env[capped.IDENTITY_TTL_ENV]}
            self.clock.watchdog(self._deadline)
        if self.clock.started is not None:
            limit = min(limit, max(1.0, self.clock.remaining_s()))
        self.current = name
        self.write()
        t0 = self.now()
        outcome, detail = bounded(getattr(self.host, name), limit, self.leg, limit)
        res = StepResult(name, outcome, detail, round(self.now() - t0, 1), limit)
        self.current = ""
        self.steps.append(res)
        self.write()
        return res

    def _deadline(self) -> None:
        """The watchdog: the mesh's time is up. Everything is torn down, which ends whatever is being driven."""
        self.mode.append({"name": "deadline", "verdict": "error", "detail": f"the mesh deadline "
                          f"({self.clock.cap.minutes} min) was reached; the leg was torn down", "seconds": 0})
        self.teardown()

    def teardown(self) -> StepResult:
        """Once, whoever asks first (the watchdog, the run's end, or the job's `always()` step)."""
        with self._torn:
            if self._teardown is None:
                limit = float(self.limits[TEARDOWN])
                t0 = self.now()
                outcome, detail = bounded(self.host.teardown, limit, self.leg, limit)
                self._teardown = StepResult(TEARDOWN, outcome, detail, round(self.now() - t0, 1), limit)
            return self._teardown

    # ── the mode ─────────────────────────────────────────────────────────────

    def _remaining(self, cap: float) -> float:
        return max(1.0, min(cap, self.clock.remaining_s()))

    def _values(self) -> dict:
        return {"python": sys.executable, "platform": self.leg.platform, "kind": self.leg.kind,
                "test_url": self.leg.test_url, "node_url": self.leg.node_url, "work": str(self.leg.work),
                "evidence": str(self.leg.evidence), "records": str(self.records), "target": self.req.target,
                "model": self.req.model, "capture": self.req.capture, "capture_dir": str(self.capture_dir),
                **{f"{n}_wheel": b["wheel"] for n, b in self.leg.builds.items() if b.get("wheel")},
                **{k: str(v) for k, v in self.leg.vars.items()}}

    def _run(self, name: str, argv: list, limit: float, log: Path) -> dict:
        self.current = name
        self.write()
        t0 = self.now()
        # The engine that is running is the one the first run imports (an installed one, or this source tree).
        env = {"PYTHONPATH": os.pathsep.join(x for x in (_ENGINE_SRC, os.environ.get("PYTHONPATH", "")) if x)}
        rc, tail = (self.command or run_command)(argv, self.root, limit, log, env)
        self.current = ""
        secs = round(self.now() - t0, 1)
        if rc is None:
            return {"name": name, "verdict": "error", "outcome": TIMEOUT, "seconds": secs, "log": str(log),
                    "detail": f"TIMEOUT: no exit within its limit of {limit:.0f} s; its process group was killed"}
        # 127: the command could not run. artifact_mailbox.EXIT_CODE: the run's mailbox could not be written or read.
        # Either way the run was not established, which is an error and not the product's failure.
        not_established = rc in (127, artifact_mailbox.EXIT_CODE)
        return {"name": name, "verdict": "pass" if rc == 0 else ("error" if not_established else "fail"),
                "outcome": PASS if rc == 0 else FAIL, "seconds": secs, "log": str(log), "rc": rc,
                "detail": "exit 0" if rc == 0 else f"exit {rc}: {tail[-600:]}"}

    def _read_report(self, s: dict, res: dict, values: dict) -> dict:
        """The suite's verdict from its report, when its format reads one (suite.read_report, as the mesh does);
        else the exit code's, with the report located only. Redacted either way."""
        fmt = s.get("format") or EXIT_FORMAT
        res["format"] = fmt
        pattern = None
        if s.get("report"):
            try:
                pattern = expand(s["report"], values)[0]
            except (DeclarationError, IndexError) as e:
                if fmt != EXIT_FORMAT:
                    res.update(verdict="error", detail=f"report: {e}")
                    return res
                res["detail"] += f"; report: {e}"
        if fmt == EXIT_FORMAT:
            if pattern is not None:
                hit = su.find_report(pattern)
                res["report"] = str(hit) if hit else None
            return rr.scrub(res, rr.env_secrets(os.environ), s.get("redact") or ())  # type: ignore[return-value]
        if res.get("rc") is None or res["rc"] == 127:          # a TIMEOUT, or a command that did not start
            res["report"] = None
            return rr.scrub(res, rr.env_secrets(os.environ), s.get("redact") or ())  # type: ignore[return-value]
        try:
            stdout = Path(res["log"]).read_text(encoding="utf-8", errors="replace")
        except OSError:
            stdout = ""
        got = su.read_report(fmt, pattern or "", stdout, res["rc"], self.req.strictness)
        if got["report_path"] is None:
            tail = su.last_lines(stdout)
            res.update(verdict="error", report=None,
                       detail=f"the named report {pattern} is not there after the suite (exit {res['rc']})"
                              + (f"; it said: {tail}" if tail else ""))
        else:
            tests = got.get("tests") or []
            res.update({k: v for k, v in got.items() if k not in ("verdict", "why", "report_path", "report")})
            res.update(verdict=got["verdict"], report=got["report_path"],
                       detail=got["why"] or f"{fmt} report: {len(tests)} case(s), every one passing")
        return rr.scrub(res, rr.env_secrets(os.environ), s.get("redact") or ())  # type: ignore[return-value]

    def _has_moments(self) -> bool:
        """The run spec names a still on this leg's device, or a cycle, whose before and after are stills (else
        another leg takes them, and this one has none)."""
        from ciris_harness import run_spec  # noqa: PLC0415
        try:
            spec = run_spec.load(self.root / self.req.spec)
        except run_spec.SpecError:
            return True                         # the first run's own record says what was wrong; the row says none
        return any(s["device"] == self.req.device or not self.req.device
                   for s in (spec.get("stills") or []) + (spec.get("cycles") or []))

    def _answers_here(self) -> bool:
        """The run spec gives this leg's device answers of its own (`devices.<device>.answers`)."""
        if not self.req.spec or not self.req.device:
            return False
        body = (self._spec_doc().get("devices") or {}).get(self.req.device)
        return bool(isinstance(body, dict) and body.get("answers"))

    def _read_facts(self, record: Path) -> None:
        """The leg record's `facts` and `answers`, from the record the first run, the scene or the dial wrote. A
        `facts` part that broke is this leg's `error`, by name (the run's own row only knows its exit code)."""
        try:
            doc = json.loads(Path(record).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        said = doc.get("facts") if isinstance(doc, dict) else None
        if not isinstance(said, dict) or not said:
            return
        self.facts_doc = {"facts": said, **({"answers": doc["answers"]} if doc.get("answers") else {})}
        # a `run` record's facts are one device's; a dial's or a scene's are a mapping of device to its facts
        rows = [said] if doc.get("command") == "run" else [v for v in said.values() if isinstance(v, dict)]
        bad = [str(v.get("why")) for v in rows if v.get("status") == "error"]
        if bad:
            self.mode.append({"name": "facts", "verdict": "error", "seconds": 0, "detail": "; ".join(bad)})

    def _cycles_here(self) -> list:
        """The run spec's cycles on this leg's device (cycles.py); [] with no spec, no device, or none."""
        from ciris_harness import cycles as cy  # noqa: PLC0415
        if not self.req.spec or not self.req.device:
            return []
        return cy.from_spec(self._spec_doc(), self.req.device)

    def run_mode(self) -> None:
        r = self.req
        if r.capture != "none" and r.mode not in capture.CAPTURE_MODES:
            self.mode.append({"name": f"capture {r.capture}", "verdict": "unimplemented", "seconds": 0,
                              "detail": f"capture on a leg is taken after card steps (modes "
                                        f"{list(capture.CAPTURE_MODES)}); mode `{r.mode}` runs none"})
        if r.capture != "none" and not r.spec:
            self.mode.append({"name": f"capture {r.capture}", "verdict": "error", "seconds": 0,
                              "detail": "capture needs the run spec that names the moments (input `spec`)"})
            return
        if r.mode not in LEG_MODES:
            self.mode.append({"name": f"mode {r.mode}", "verdict": "unimplemented", "seconds": 0,
                              "detail": f"mode `{r.mode}` on a platform leg is not wired; a leg runs "
                                        f"{list(LEG_MODES)}"})
            return
        if r.mode == "scene":
            self.run_scene()
            return
        if r.mode == "roll":
            from ciris_harness import roll_leg  # noqa: PLC0415
            roll_leg.run(self)
            return
        if r.mode == "dial" and not self.run_dial():
            return
        if r.mode == "run":
            if not r.target:
                self.mode.append({"name": "first run", "verdict": "error", "seconds": 0,
                                  "detail": "mode `run` on a platform leg needs `target`: the destination to reach"})
                return
            ai = self.with_ai()
            if ai and self.ai_step().outcome != PASS:
                return
            # The card context's `mode` is a fact of the BUILD the host launched (an iOS app that embeds the agent's
            # runtime shows the "Your agent" step even on a node-only leg): the host says so in HARNESS_CARD_MODE.
            card_mode = os.environ.get("HARNESS_CARD_MODE", "").strip() or ("agent" if ai else "node")
            # A JOURNEY (journey.py) starts from an owned app: the first run goes to the destination that makes one,
            # unfilmed and recorded apart, and the journey runs after it with the capture (run_journey).
            from ciris_harness import card_plan as cp  # noqa: PLC0415
            try:
                jn = self._journey_here(card_mode)
            except (cp.PlanError, hc.HarnessError) as e:
                self.mode.append({"name": "journey", "verdict": "error", "seconds": 0, "detail": str(e)})
                return
            first = jn[1] if jn else r.target
            argv = [sys.executable, "-m", "ciris_harness", "run", first, "--mode", card_mode,
                    "--test-url", self.leg.test_url,
                    "--record", str(self.records / f"first_run-{self.leg.platform}.json")]
            if self.leg.node_url:
                argv += ["--node-url", self.leg.node_url]
            if ai:
                # the texts the gate job plans with too (with_ai.first_run_texts: one source for both)
                argv += with_ai.text_argv(self.req.model)
            # Whatever the provider, mock included: the agent the host's `ai` part readied is where the
            # destination's `host: agent` reads are checked; without its URL they come back "unreadable".
            if ai and self.leg.agent_url:
                argv += ["--agent-url", self.leg.agent_url]
            if r.strictness != "strict":
                argv.append("--lenient")
            capture_here = r.capture if not jn else "none"      # a journey's prelude is not filmed
            if capture_here != "none":
                argv += self._capture_argv()
            cycles_here = self._cycles_here()
            if (cycles_here or self._answers_here()) and capture_here == "none":
                # no capture, and the first run still needs the spec that names the cycles and this device's own
                # answers, which device this app is, and the mesh deadline a cycle's holds stop at
                argv += ["--spec", r.spec, "--device", r.device, "--capture", "none",
                         "--clip-limit-s", f"{self._remaining(1e9):.0f}"]
            if jn and "--spec" in argv:
                # THE DISPLAY NAME IS THE JOURNEY'S TO APPLY (journey.cmd_run), once this run has made the app
                # owned: applied once on the leg, and after everything the first run types
                argv.append("--no-display-name")
            res = self._run(f"first run {first}", argv, self._remaining(FIRST_RUN_LIMIT_S),
                            self.leg.evidence / "first_run.log")
            self.mode.append(res)
            self._read_facts(self.records / f"first_run-{self.leg.platform}.json")
            if ai:
                self._model_answered()
            if cycles_here:
                from ciris_harness import cycles as cy  # noqa: PLC0415
                self.mode.append(cy.leg_row(self.records / f"first_run-{self.leg.platform}.json", cycles_here,
                                            res["verdict"]))
            if jn and res["verdict"] == "pass":
                res = self.run_journey(jn[0], card_mode)
            elif jn:
                self.mode.append({"name": f"journey {jn[0]}", "verdict": "fail", "seconds": 0,
                                  "detail": f"not run: the first run to {first} did not pass, so the app is not owned"})
            self._capture_rows(res["verdict"])
            self.write()
            if res["verdict"] != "pass":
                for name in r.suites:
                    self.mode.append({"name": f"suite {name}", "verdict": "fail", "seconds": 0,
                                      "detail": "not run: the first run did not reach its destination, so there "
                                                "is no session to run it in"})
                return
        values = self._values()
        passed: set = set()
        for name, s in r.suites.items():
            unmet = [n for n in s.get("needs") or [] if n not in passed]
            if unmet:
                self.mode.append({"name": f"suite {name}", "verdict": "fail", "seconds": 0,
                                  "detail": f"not run: it needs {unmet}, which did not pass"})
                continue
            vals, consumed, missing = self._inputs(name, s, values)
            if missing:
                self.mode.append({"name": f"suite {name}", "verdict": "error", "seconds": 0, "consumed": consumed,
                                  "detail": f"not run: input(s) {missing} were never published by another device "
                                            "(crossdial.collect)"})
                continue
            try:
                argv = expand(s["cmd"], vals)
            except DeclarationError as e:
                self.mode.append({"name": f"suite {name}", "verdict": "error", "seconds": 0, "detail": str(e)})
                continue
            cap = float(s.get("timeout_minutes") or capped.CAP_MINUTES) * 60
            res = self._run(f"suite {name}", argv, self._remaining(cap), self.leg.evidence / f"suite-{name}.log")
            res = self._read_report(s, res, vals)
            self._outputs(name, s, vals, res, consumed)
            self.mode.append(res)
            if res["verdict"] == "pass":
                passed.add(name)
            self.write()
        if r.mode == "dial":
            self._nat_row()
        if not r.suites and r.mode == "suite":
            self.mode.append({"name": "suites", "verdict": "error", "seconds": 0,
                              "detail": "mode `suite`, and the run spec declares no suite for this leg "
                                        "(`suites.<name>.legs`)"})

    def _capture_argv(self) -> list:
        """What a card run on this leg is told of the capture: the spec, where the stills and clips go, the capture,
        the time left on the mesh clock and the device."""
        r = self.req
        out = ["--spec", r.spec, "--stills-dir", str(self.capture_dir / capture.STILLS_DIR), "--capture", r.capture,
               "--capture-dir", str(self.capture_dir), "--clip-limit-s", f"{self._remaining(1e9):.0f}"]
        return out + (["--device", r.device] if r.device else [])

    def _journey_here(self, card_mode: str) -> Optional[tuple]:
        """(the journey this leg runs, the destination that makes the app owned first), or None for a first run.
        The journey is the spec's device's destination when that is one, else the leg's `target` when that is one
        (journey.py). Raises PlanError naming what is missing."""
        from ciris_harness import card_plan as cp  # noqa: PLC0415
        from ciris_harness import journey as jr  # noqa: PLC0415
        r = self.req
        body = (self._spec_doc().get("devices") or {}).get(r.device) if r.spec and r.device else None
        names = [x for x in ((body or {}).get("destination") if isinstance(body, dict) else None, r.target) if x]
        try:
            ov = cp.load_overlay() if names and hc.current().destinations is not None else None
        except (cp.PlanError, hc.HarnessError):
            ov = None                       # no overlay to read: the first run says what is wrong with it
        if ov is None:
            return None
        name = next((n for n in names if getattr(ov.destinations.get(n), "journey", False)), None)
        if name is None:
            return None
        return name, jr.owned_by_of(ov, name, card_mode, r.target)

    def run_journey(self, name: str, card_mode: str) -> dict:
        """The journey on the owned app: seeded by the host, planned from where the app stands, filmed with the
        leg's capture, driven, read from the node. Its row's verdict is the journey record's own (an `unimplemented`
        seed stays one), else the exit code's."""
        r = self.req
        record = self.records / f"journey-{self.leg.platform}.json"
        values = self.leg.work / "journey-values.json"
        try:
            values.parent.mkdir(parents=True, exist_ok=True)
            values.write_text(json.dumps(self._values(), default=str), encoding="utf-8")
        except OSError as e:
            row = {"name": f"journey {name}", "verdict": "error", "seconds": 0,
                   "detail": f"the leg's values could not be written for the seed: {e}"}
            self.mode.append(row)
            return row
        argv = [sys.executable, "-m", "ciris_harness", "run", name, "--mode", card_mode, "--test-url",
                self.leg.test_url, "--record", str(record), "--leg-values", str(values), "--window",
                "compact" if self.leg.platform in ("android", "ios") else "wide"]
        if self.leg.node_url:
            argv += ["--node-url", self.leg.node_url]
        if r.strictness != "strict":
            argv.append("--lenient")
        if r.capture != "none":
            argv += self._capture_argv()
        elif r.spec:
            # WHICH DEVICE OF THE SPEC THIS APP IS, also when nothing else on the leg asked (no capture, no cycle,
            # no answers): the journey applies that device's display name and no other's. A leg that is none of
            # the spec's devices is told to apply none.
            device = r.device or capture.leg_device(self._spec_doc(), self.leg.platform)[0]
            argv += ["--spec", r.spec, "--capture", "none", "--clip-limit-s", f"{self._remaining(1e9):.0f}"] + (
                ["--device", device] if device else ["--no-display-name"])
        res = self._run(f"journey {name}", argv, self._remaining(FIRST_RUN_LIMIT_S), self.leg.evidence / "journey.log")
        try:
            doc = json.loads(record.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            doc = {}
        if doc.get("verdict") in ("pass", "fail", "error", "unimplemented") and res.get("outcome") != TIMEOUT:
            res["verdict"] = doc["verdict"]
            if doc.get("failure"):
                res["detail"] = str(doc["failure"])[:600]
        if doc.get("counts"):
            res["counts"] = doc["counts"]
        self.mode.append(res)
        return res

    # ── the with-AI first run (with_ai.py) ───────────────────────────────────

    def with_ai(self) -> bool:
        """Mode `run` with a model other than bare `mock` (decided in `decide_model` before bring-up): a real
        provider's, or the mock model asked for by name (`mock:<name>`)."""
        return self.req.mode == "run" and self.req.model not in ("", with_ai.MOCK)

    def decide_model(self, env: Optional[dict] = None, http: Optional[Callable] = None) -> bool:
        """Before bring-up: the provider's secret present and taken, and a host that can run with-AI. False stops
        the leg before anything boots; the `model` row says why."""
        if not self.with_ai():
            return True
        kw = {"http": http} if http else {}
        got = with_ai.decide(self.req.model, dict(os.environ if env is None else env), self.req.model_rules, **kw)
        if got["verdict"] == "pass" and not callable(getattr(self.host, "ai", None)):
            got = {**got, "verdict": "unimplemented",
                   "detail": f"the host's platform adapter for {self.leg.platform} has no `ai` part, so it cannot "
                             "ready the with-AI path; the run does not fall back to mock"}
        self.leg.model = {k: got[k] for k in ("asked", "provider", "id", "secret", "required")}
        self.model_doc = {**self.leg.model, "key_check": got["key_check"], "answered": None,
                          "answered_says": "not run"}
        if got["provider"] == with_ai.MOCK:
            self.model_doc["mock"] = True
            self.model_doc["says"] = with_ai.MOCK_SAYS.format(model=self.req.model)
        self.mode.append({"name": "model", "verdict": got["verdict"], "seconds": 0, "detail": got["detail"]})
        self.write()
        return got["verdict"] == "pass"

    def decide_builds(self, identities: Optional[dict] = None) -> bool:
        """Before bring-up: every component built in this run is usable on this runner. A build the install step
        found unusable here (a platform wheel built on another OS) stops the leg as `unimplemented`, by name; so does
        a build per platform whose `runs_on` map does not name this leg's runner OS, whether or not anything was
        installed (no build job runs when no leg's OS is in the map)."""
        bad = {n: b for n, b in self.leg.builds.items() if b.get("status") != "installed"}
        ids = comp.from_env() if identities is None else identities
        here = hc.PLATFORM_OS.get(self.leg.platform, "")
        for n, c in (ids or {}).items():
            if not isinstance(c, dict) or not isinstance(c.get("detail"), dict):
                continue
            per_os = c["detail"].get("runs_on")
            if c.get("form") != "build" or c.get("status") != comp.RESOLVED or not isinstance(per_os, dict):
                continue
            if here not in per_os and n not in bad:
                bad[n] = {"status": "unimplemented",
                          "note": f"`build.{n}.runs_on` builds {n} on {sorted(per_os)}, and the {self.leg.platform} "
                                  f"leg runs on a {here} runner: there is no build of {n} for it, so the leg brings "
                                  f"nothing up (add `{here}` to the map to build there)"}
        for n, b in bad.items():
            self.mode.append({"name": f"build {n}", "seconds": 0,
                              "verdict": "unimplemented" if b.get("status") == "unimplemented" else "error",
                              "detail": b.get("note") or f"the build of {n} is {b.get('status')} on this runner"})
        if bad:
            self.write()
        return not bad

    def _decide_roll(self) -> bool:
        from ciris_harness import roll_leg  # noqa: PLC0415
        return roll_leg.decide(self)

    def ai_step(self) -> StepResult:
        """The host's `ai` part, after `entry`, bounded like a step (the `entry` step's limit)."""
        limit = min(float(self.limits["entry"]), max(1.0, self.clock.remaining_s()))
        self.current = "ai"
        self.write()
        t0 = self.now()
        outcome, detail = bounded(self.host.ai, limit, self.leg, limit)
        res = StepResult("ai", outcome, detail, round(self.now() - t0, 1), limit)
        self.current = ""
        self.steps.append(res)
        self.write()
        return res

    def _model_answered(self) -> None:
        said = self.leg.info.get("model_answered")
        self.model_doc["answered"] = str(said) if said else None
        self.model_doc["answered_says"] = (
            "the host read it from the app or the node" if said else
            "the host's seam does not say which model answered; this record carries only what was asked")
        if self.model_doc.get("mock"):
            self.model_doc["answered_says"] += "; " + self.model_doc["says"]

    def run_scene(self) -> None:
        """Mode `scene` (scene.py): the run spec's scene on this leg's device, its stills and cut list in the
        leg's capture directory, its media already fetched before the clock (`fetch_media` in `run`)."""
        r = self.req
        if not r.spec or not r.device:
            self.mode.append({"name": "scene", "verdict": "error", "seconds": 0,
                              "detail": "mode scene on a leg needs the run spec and this leg's device"})
            return
        argv = [sys.executable, "-m", "ciris_harness", "scene", "run", r.spec, "--device", r.device,
                "--test-url", self.leg.test_url, "--record", str(self.records / f"scene-{self.leg.platform}.json"),
                "--capture-dir", str(self.capture_dir), "--capture", r.capture,
                "--media-dir", str(self.leg.work / "media"), "--deadline-s", f"{self._remaining(1e9):.0f}"]
        if self.leg.node_url:
            argv += ["--node-url", self.leg.node_url]
        if r.strictness != "strict":
            argv.append("--lenient")
        name = "scene"
        if r.cross:
            try:
                extra = self._cross_argv()
            except Exception as e:  # noqa: BLE001 — a mailbox with no address is this leg's error, by name
                self.mode.append({"name": "scene", "verdict": "error", "seconds": 0, "detail": str(e)})
                return
            if r.cross["role"] == "coordinator":
                argv += extra
                name = "scene (coordinator)"
            else:
                argv, name = extra, "scene (worker)"
        res = self._run(name, argv, self._remaining(FIRST_RUN_LIMIT_S), self.leg.evidence / "scene.log")
        self.mode.append(res)
        if not (r.cross and r.cross["role"] != "coordinator"):        # a worker plans nothing, so it asks nothing
            self._read_facts(self.records / f"scene-{self.leg.platform}.json")
        self._capture_rows(res["verdict"])
        self.write()

    def gate(self) -> None:
        """The log gate on this leg, before teardown (the host may move or delete the logs): only when the mesh
        clock started, so a leg that never reached its node is not also told its logs are missing."""
        if self.log_gate is None or self.clock.started is None:
            return
        try:
            row = lg.scan(self.log_gate, "legs", self._values(), self._gate_base, rr.env_secrets(os.environ))
        except Exception as e:  # noqa: BLE001 — the gate's own failure is the leg's error, by name
            row = {"name": lg.NAME, "verdict": "error", "seconds": 0, "detail": f"{type(e).__name__}: {e}"}
        if row is not None:
            self.mode.append(row)
            self.write()

    def barrier(self) -> StepResult:
        """A scene across runners: every device's leg ready before ANY mesh clock starts (crossrun.barrier). It
        is bring-up, bounded by what is left of the bring-up budget."""
        from ciris_harness import crossrun  # noqa: PLC0415
        x = self.req.cross
        spent = sum(st.seconds for st in self.steps if st.name in BEFORE_CLOCK)
        limit = max(1.0, capped.BRINGUP_MINUTES * 60 - spent)
        self.current = "barrier"
        self.write()
        t0 = self.now()

        def wait(leg, timeout_s):
            return crossrun.barrier(self._exchange(), x["run"], x["device"], sorted(x["devices"]), timeout_s)
        try:
            if self.rendezvous is None:
                crossrun.address(self.address)
            outcome, detail = bounded(wait, limit + 5, self.leg, limit)
            if outcome == FAIL:                  # a peer that never came is the run not established, not the product
                outcome = ERROR
        except crossrun.CrossError as e:
            outcome, detail = ERROR, str(e)
        res = StepResult("barrier", outcome, detail, round(self.now() - t0, 1), limit)
        self.current = ""
        self.steps.append(res)
        self.write()
        return res

    def _cross_argv(self) -> list:
        """The coordinator's `scene run --remote`, or a worker's `worker`, for a scene across runners."""
        from ciris_harness import crossrun  # noqa: PLC0415
        x, r = self.req.cross, self.req
        where = ["--rendezvous", crossrun.address(self.address), "--token-env", crossrun.TOKEN_ENV, "--run", x["run"]]
        if x["role"] == "coordinator":
            return ["--remote", ",".join(sorted(d for d in x["devices"] if d != x["device"]))] + where
        argv = [sys.executable, "-m", "ciris_harness", "worker", "--device", r.device, "--platform",
                self.leg.platform, "--test-url", self.leg.test_url, *where, "--spec", r.spec, "--capture", r.capture,
                "--capture-dir", str(self.capture_dir), "--idle-timeout", f"{self._remaining(1e9):.0f}",
                "--record", str(self.records / f"worker-{self.leg.platform}.json")]
        if self.leg.node_url:
            argv += ["--node-url", self.leg.node_url]
        if r.strictness != "strict":
            argv.append("--lenient")
        return argv

    # ── a dial across runners (crossdial.py) ────────────────────────────────

    def _spec_doc(self) -> dict:
        from ciris_harness import run_spec  # noqa: PLC0415
        try:
            return run_spec.load(self.root / self.req.spec) if self.req.spec else {}
        except run_spec.SpecError:
            return {}

    def run_dial(self) -> bool:
        """Mode `dial` on a leg: this leg's device of a dial across runners. With a card plan, the coordinator leg
        walks it (`dial run`, the other devices through the mailbox) and a worker leg performs its own steps
        (`worker`); then the leg's suites. False: the leg goes no further (the row says why)."""
        from ciris_harness import crossdial  # noqa: PLC0415
        from ciris_harness import crossrun  # noqa: PLC0415
        r = self.req
        if not r.cross:
            self.mode.append({"name": "dial", "verdict": "unimplemented", "seconds": 0,
                              "detail": "a dial on platform legs runs across runners, and this leg was given no "
                                        f"place in one: {crossrun.NO_PLACE}"})
            return False
        if not r.cross.get("plan"):
            return True                              # no destinations: the suites do the work, with their values
        x = r.cross
        try:
            where = ["--rendezvous", crossrun.address(self.address), "--token-env", crossrun.TOKEN_ENV,
                     "--run", x["run"]]
        except crossrun.CrossError as e:
            self.mode.append({"name": "dial", "verdict": "error", "seconds": 0, "detail": str(e)})
            return False
        if x["role"] == "coordinator":
            self.leg.work.mkdir(parents=True, exist_ok=True)
            dial_file = self.leg.work / "dial.json"
            dial_file.write_text(json.dumps(crossdial.dial_doc(self._spec_doc())), encoding="utf-8")
            devices = {d: ({"test_url": self.leg.test_url, "node_url": self.leg.node_url} if d == x["device"]
                           else {"remote": True}) for d in x["devices"]}
            dev_file = self.leg.work / "devices.json"
            dev_file.write_text(json.dumps(devices), encoding="utf-8")
            argv = [sys.executable, "-m", "ciris_harness", "dial", "run", str(dial_file), "--devices", str(dev_file),
                    *where, "--record", str(self.records / f"dial-{self.leg.platform}.json")]
            if r.spec:
                argv += ["--spec", r.spec]
            if r.strictness != "strict":
                argv.append("--lenient")
            name = "dial (coordinator)"
        else:
            argv, name = self._cross_argv(), "dial (worker)"
        res = self._run(name, argv, self._remaining(FIRST_RUN_LIMIT_S), self.leg.evidence / "dial.log")
        self.mode.append(res)
        if x["role"] == "coordinator":
            self._read_facts(self.records / f"dial-{self.leg.platform}.json")
        self.write()
        if res["verdict"] != "pass":
            for n in r.suites:
                self.mode.append({"name": f"suite {n}", "verdict": "fail", "seconds": 0,
                                  "detail": "not run: the dial did not get through, so there is no state to run it in"})
            return False
        return True

    def _exchange(self):
        """The run's mailbox for this leg's own writes and reads (the barrier, the suites' values): one object for
        the leg, so an artifact mailbox keeps what it fetched and counts what it wrote."""
        from ciris_harness import crossrun  # noqa: PLC0415
        if self.rendezvous is None:
            self.rendezvous = crossrun.mailbox(self.address, place=(self.req.cross or {}).get("device") or "leg")
        return self.rendezvous

    def _inputs(self, name: str, s: dict, values: dict) -> tuple:
        """The suite's slots, with `{device}`, `{inputs}` and `{outputs}`; its inputs waited for (crossdial.collect)."""
        from ciris_harness import crossdial  # noqa: PLC0415
        box = self.leg.work / "exchange" / name
        vals = {**values, "device": self.req.device, "inputs": str(box / "in"), "outputs": str(box / "out")}
        (box / "out").mkdir(parents=True, exist_ok=True)
        names = list(s.get("inputs") or [])
        if not names:
            return vals, {}, []
        if not self.req.cross:
            return vals, {}, names
        x = self.req.cross
        got, missing = crossdial.collect(self._exchange(), x["run"], names, sorted(x["devices"]), x["device"],
                                         box / "in", min(crossdial.INPUT_WAIT_S, self._remaining(1e9)))
        return vals, got, missing

    def _outputs(self, name: str, s: dict, vals: dict, res: dict, consumed: dict) -> None:
        from ciris_harness import crossdial  # noqa: PLC0415
        if consumed:
            res["consumed"] = consumed
        names = list(s.get("outputs") or [])
        if not names:
            return
        if not self.req.cross:
            res.update(verdict="error", detail=res.get("detail", "") + "; `outputs` need a dial across runners")
            return
        x = self.req.cross
        done, bad = crossdial.publish(self._exchange(), x["run"], x["device"], Path(vals["outputs"]), names,
                                      rr.env_secrets(os.environ))
        res["published"] = done
        if bad:
            res.update(verdict=su.worst([res["verdict"], "error"]),
                       detail=res.get("detail", "") + "; " + "; ".join(bad))

    def _nat_row(self) -> None:
        from ciris_harness import crossdial  # noqa: PLC0415
        claim = (self._spec_doc().get("nat") or {}).get("claim")
        if not claim:
            return
        log = self.leg.info.get("node_log") or self.leg.vars.get("node_log")
        facts = [crossdial.nat_facts(self.req.device or self.leg.platform, self.leg.node_url,
                                     log_path=Path(log) if log else None, reader=self.nat_reader)]
        self.mode.append(crossdial.nat_row(facts, claim))
        self.write()

    def _capture_rows(self, run_verdict: str) -> None:
        """The rows the capture adds to the leg record: stills (when this leg's device has moments), clips."""
        parts = capture.parts(self.req.capture)
        if "stills" in parts and self._has_moments():
            self.mode.append(capture.stills_row(self.capture_dir / capture.STILLS_DIR / stills.MANIFEST, run_verdict))
        if "clips" in parts:
            self.mode.append(capture.clips_row(self.capture_dir / capture.CLIPS_DIR / stills.MANIFEST, run_verdict))
        if parts:
            try:
                capture.contact_sheet(self.capture_dir, f"{self.req.name or self.leg.platform}: {self.req.target or ''}"
                                      .rstrip(": "))
            except OSError as e:
                self.mode.append({"name": "contact sheet", "verdict": "error", "seconds": 0, "detail": str(e)})

    def fetch_media(self) -> bool:
        """A scene's media, fetched and checked BEFORE the clock (and before bring-up). False stops the leg."""
        from ciris_harness import run_spec  # noqa: PLC0415
        from ciris_harness import scene  # noqa: PLC0415
        try:
            spec = run_spec.load(self.root / self.req.spec)
        except run_spec.SpecError as e:
            self.mode.append({"name": "media", "verdict": "error", "seconds": 0, "detail": str(e)})
            return False
        if not spec.get("media"):
            return True
        t0 = self.now()
        rows = scene.fetch_media(spec, self.leg.work / "media", self.media_fetch)
        bad = [x for x in rows if x["status"] != "pass"]
        self.mode.append({"name": "media", "verdict": "error" if bad else "pass", "seconds": round(self.now() - t0, 1),
                          "detail": "; ".join(f"{x['name']}: {x['why']}" for x in bad) or
                          f"{len(rows)} file(s) fetched, sha256 checked", "media": rows})
        self.write()
        return not bad

    # ── all of it ────────────────────────────────────────────────────────────

    def run(self) -> dict:
        self.leg.work.mkdir(parents=True, exist_ok=True)
        self.leg.evidence.mkdir(parents=True, exist_ok=True)
        try:
            if self.req.mode == "scene" and self.req.spec and not self.fetch_media():
                pass                                    # the media row says why; nothing is brought up
            elif not self.decide_builds():
                pass                                    # the build row says why; nothing is brought up
            elif not self.decide_model():
                pass                                    # the model row says why; nothing is brought up
            elif not self._decide_roll():
                pass                                    # the roll plan row says why; nothing is brought up
            else:
                for name in STEPS:
                    if name == CLOCK_STEP and self.req.cross and self.barrier().outcome != PASS:
                        break
                    if self.step(name).outcome != PASS:
                        break
                else:
                    self.run_mode()
        except Exception as e:  # noqa: BLE001 — the engine's own failure is still a record, and still a teardown
            self.current = ""
            self.mode.append({"name": "engine", "verdict": "error", "seconds": 0, "detail": f"{type(e).__name__}: {e}"})
        finally:
            self.current = ""
            self.gate()
            self.teardown()
            self.clock.end("deadline" if any(m["name"] == "deadline" for m in self.mode) else "done")
            doc = self.write()
        return doc


def board_line(doc: dict) -> str:
    """`android: FAIL · boot 212s · install 40s · node 6s · launch TIMEOUT at 600s · server v0.6.7 · mesh 640/3600 s`
    — the one line a reader scans five of."""
    parts = [f"{doc.get('leg') or doc['platform']}: {str(doc['verdict']).upper()}"]
    for s in doc.get("steps") or []:
        parts.append(f"{s['name']} {s['seconds']:.0f}s" if s["outcome"] == PASS else
                     f"{s['name']} {s['outcome'].upper()}" + (f" at {s['limit_s']:.0f}s" if s["outcome"] == TIMEOUT
                                                              else ""))
    if doc.get("in_step"):
        parts.append(f"stopped in {doc['in_step']}")
    for m in doc.get("mode") or []:
        parts.append(f"{m['name']} {str(m['verdict']).upper()}" + (f" {m['seconds']:.0f}s" if m.get("seconds") else ""))
    td = doc.get("teardown")
    if td and td["outcome"] != PASS:
        parts.append(f"teardown {td['outcome'].upper()}")
    server = ((doc.get("components") or {}).get("server") or {})
    if server.get("version"):
        parts.append(f"server {server['version']}")
    if (doc.get("model") or {}).get("mock"):
        parts.append(f"model {doc['model'].get('asked')} (the mock model)")
    mesh = doc.get("mesh") or {}
    if mesh.get("started"):
        parts.append(f"mesh {mesh.get('held_s', 0):.0f}/{mesh.get('cap_s')} s")
    return " · ".join(parts)


# ─── the command line ────────────────────────────────────────────────────────

def _server_vars(env: Optional[dict] = None) -> dict:
    """The run's server, for a consumer's setup hook and build line: HARNESS_SERVER_VERSION (the tag a binary is
    downloaded by), HARNESS_SERVER_PYPI (X.Y.Z), HARNESS_SERVER_CANDIDATE (true for a `test-X.Y.Z-<8 hex>`)."""
    s = ((comp.from_env(env) or {}).get("server") or {})
    tag = str(s.get("version") or "")
    m = comp.CANDIDATE_RE.match(tag)
    pypi = m.group(1) if m else tag[1:] if comp.TAG_RE.match(tag) else tag
    return {"HARNESS_SERVER_VERSION": tag, "HARNESS_SERVER_PYPI": pypi,
            "HARNESS_SERVER_CANDIDATE": "true" if m else "false"}


def _declaration(cfg: hc.HarnessConfig) -> Optional[dict]:
    return load_declaration(cfg.platform_legs) if cfg.platform_legs is not None else None


def _write(records: Path, platform: str, verdict: str, why: str, extra: Optional[dict] = None) -> dict:
    doc = {"command": "platform", "started": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "verdict": verdict,
           "ok": verdict == "pass", "failure": why, "platform": platform, **(extra or {})}
    try:                                     # an A/B arm's record names its leg, so the verdict can account for it
        leg = json.loads(os.environ.get("HARNESS_LEG") or "{}")
    except ValueError:
        leg = {}
    if isinstance(leg, dict) and leg.get("arm") and leg.get("platform") == platform:
        doc.update(arm=leg["arm"], leg=leg.get("name") or f"{platform}-{leg['arm']}")
    comps = comp.from_env()
    if comps is not None:
        doc["components"] = comps
    if hc.bundle_named() is not None:
        doc["cards_bundle"] = hc.bundle_named()
    doc.setdefault("board", f"{platform}: {verdict.upper()} · {why}")
    records.mkdir(parents=True, exist_ok=True)
    (records / f"platform-{platform}.json").write_text(json.dumps(doc, indent=1, sort_keys=True, default=str) + "\n",
                                                        encoding="utf-8")
    return doc


def _summary(path: Optional[str], line: str) -> None:
    if path:
        with Path(path).open("a", encoding="utf-8") as fh:
            fh.write(f"- {line}\n")


def cmd_declare(args) -> int:
    cfg = hc.current()
    decl = _declaration(cfg)
    body = ((decl or {}).get("legs") or {}).get(args.platform)
    out = {"declared": "true" if body is not None else "false", "kind": KIND[args.platform],
           "java": (decl or {}).get("java", "") if body is not None else "",
           "build": "true" if body is not None and body.get("build") else "false"}
    from ciris_harness import ab  # noqa: PLC0415
    leg = json.loads(args.leg or "{}")
    env = {"HARNESS_PLATFORM": args.platform, "HARNESS_LEG_KIND": KIND[args.platform], **_server_vars(),
           **ab.leg_env(leg, os.environ.get("GITHUB_WORKSPACE", ""))}
    if body is None:
        why = ("the consumer's manifest names no `platform_legs` declaration" if decl is None else
               f"the consumer's platform declaration has no `{args.platform}` leg")
        _write(Path(args.records), args.platform, "unimplemented", why)
        print(f"{args.platform}: unimplemented ({why})")
    if args.github_output:
        with Path(args.github_output).open("a", encoding="utf-8") as fh:
            fh.writelines(f"{k}={v}\n" for k, v in out.items())
    if args.github_env:
        with Path(args.github_env).open("a", encoding="utf-8") as fh:
            fh.writelines(f"{k}={v}\n" for k, v in env.items())
    print(json.dumps({"outputs": out, "env": env}, indent=1, sort_keys=True))
    return 0


def cmd_build(args) -> int:
    cfg = hc.current()
    body = ((_declaration(cfg) or {}).get("legs") or {}).get(args.platform) or {}
    if not body.get("build"):
        print(f"{args.platform}: no build command ({body.get('why') or 'not declared'})")
        return 0
    argv = expand_env(body["build"])
    cwd = (cfg.manifest.parent if cfg.manifest else Path.cwd()) / body.get("cwd", ".")
    print(f"{args.platform}: build in {cwd}: {' '.join(argv)}", flush=True)
    res = fetch_retry.run(argv, str(cwd))
    if res.rc != 0:
        why = f"the build failed (exit {res.rc}" + (f", after {res.retried} fetch retr{'y' if res.retried == 1 else 'ies'}"
                                                   if res.retried else "") + ")"
        _write(Path(args.records), args.platform, "fail", why,
               {"build": {"argv": argv, "attempts": [asdict(a) for a in res.attempts]}})
        _summary(args.summary, f"{args.platform}: FAIL · {why}")
    return res.rc


def _host(platform: str) -> PlatformHost:
    factory = ports.need("platform")
    host = factory(platform)
    missing = [m for m in (*STEPS, TEARDOWN) if not callable(getattr(host, m, None))]
    if missing:
        raise hc.HarnessError(f"the host's platform adapter for {platform} lacks {missing}")
    return host


def _leg(args, platform: str) -> Leg:
    return Leg(platform, Path(args.work) / platform, Path(args.evidence) / platform,
               builds=builds_installed(Path(args.work)))


def builds_installed(work: Path) -> dict:
    """The components the install step installed as this run's own build (<work>/installed.json, form build):
    name -> what the host and the record need; {} when nothing was built."""
    from ciris_harness import install as inst  # noqa: PLC0415
    try:
        state = json.loads((Path(work) / inst.STATE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    out = {}
    for name, row in (state.items() if isinstance(state, dict) else ()):
        d = row.get("detail") if isinstance(row, dict) else None
        if not isinstance(d, dict) or d.get("form") != "build":
            continue
        b = {"status": row.get("status"), "version": row.get("version"), "form": "build",
             "kind": d.get("kind") or hc.BUILD_KIND_DEFAULT, "ref": d.get("ref"), "sha256": d.get("sha256"),
             "note": row.get("note") or ""}
        if d.get("platform"):                 # a build per platform: the one for this runner's OS
            b.update(platform=d["platform"], runs_on=d.get("runs_on"))
        if b["kind"] == "wheel":
            b.update(wheel=d.get("wheel"), filename=d.get("filename"), any_os=bool(d.get("any_os")),
                     built_on=d.get("built_on"))
        else:
            b["bin"] = row.get("bin")
        out[name] = b
    return out


def cmd_run(args) -> int:
    from ciris_harness import run_spec  # noqa: PLC0415
    chunk = json.loads(args.leg or "{}")
    platform = chunk.get("platform", "")
    records = Path(args.records)
    try:
        if platform not in KIND:
            raise hc.HarnessError(f"the leg names platform {platform!r}, not one of {list(PLATFORMS)}")
        cfg = hc.current()
        decl = _declaration(cfg)
        if ((decl or {}).get("legs") or {}).get(platform) is None:
            doc = _write(records, platform, "unimplemented", "the consumer declares no such leg "
                         "(manifest member `platform_legs`)")
            print(doc["board"])
            return 0
        spec_path = run_spec.find(args.spec, cfg.runs, Path.cwd()) if args.spec else None
        spec = run_spec.load(spec_path) if spec_path else None
        cap = chunk.get("capture", "none") or "none"
        capture.parts(cap)
        device = ""
        if (cap != "none" or chunk.get("mode") == "scene") and spec is not None:
            device, why = capture.leg_device(spec, platform)
            if not device:
                raise hc.HarnessError(f"capture {cap} / mode {chunk.get('mode')}: {why}")
        elif chunk.get("mode", "run") == "run" and ((spec or {}).get("cycles") or any(
                isinstance(b, dict) and b.get("answers") for b in ((spec or {}).get("devices") or {}).values())):
            # which device this leg's app is, for the spec's cycles and for that device's own answers; a leg no
            # device of the spec is on has neither
            device = capture.leg_device(spec, platform)[0]
        req = Request(mode=chunk.get("mode", "run"), target=chunk.get("target", ""), strictness=args.strictness,
                      model=args.model, suites=platform_suites(spec, platform), capture=cap,
                      spec=str(spec_path.relative_to(Path.cwd())) if spec_path and spec_path.is_relative_to(
                          Path.cwd()) else str(spec_path or ""), device=device or "",
                      arm=chunk.get("arm", ""), name=chunk.get("name", ""), client=chunk.get("client") or {},
                      variant=chunk.get("variant") or {}, seed=str(chunk.get("seed", "")),
                      cross=chunk.get("cross") or {},
                      model_rules=with_ai.validate((spec or {}).get("model") or {}, str(spec_path or "run spec"))
                      if (spec or {}).get("model") else {},
                      roll=((spec or {}).get("roll") or {}) if chunk.get("mode") == "roll" else {},
                      roll_from=chunk.get("roll_from") or {}, runs_on=str(chunk.get("runs_on") or ""))
        gate = lg.for_run(cfg.log_gate, spec, Path.cwd())
        host = _host(platform)
        run = LegRun(host, _leg(args, platform), req, records, capped.MeshClock.from_env(),
                     limits=limits_for(platform, decl), capture_dir=Path(args.capture_dir), log_gate=gate)
    except (hc.HarnessError, run_spec.SpecError, capture.CaptureError, ValueError) as e:
        doc = _write(records, platform or "unknown", "error", f"{type(e).__name__}: {e}")
        print(doc["board"], file=sys.stderr)
        _summary(args.summary, doc["board"])
        return 1
    doc = run.run()
    print(doc["board"])
    _summary(args.summary, doc["board"])
    return 0 if doc["verdict"] in ("pass", "unimplemented") else 1


def cmd_teardown(args) -> int:
    """The job's `always()` step: the host's teardown once more (it must tolerate a second call), and a record when
    the leg never wrote one (a setup step, the hook or the build failed before the leg started)."""
    chunk = json.loads(args.leg or "{}")
    platform = chunk.get("platform", "")
    if platform not in KIND:
        print(f"teardown: no platform in the leg {chunk!r}")
        return 0
    records = Path(args.records)
    if not (records / f"platform-{platform}.json").is_file():
        _write(records, platform, "error", "the leg never started: a step before the bring-up failed "
               "(setup, the consumer's hook or the build); see the job log")
    try:
        host = _host(platform)
    except hc.HarnessError as e:
        print(f"teardown: no host adapter ({e})")
        return 0
    leg = _leg(args, platform)
    limit = float(LIMITS_S[KIND[platform]][TEARDOWN])
    outcome, detail = bounded(host.teardown, limit, leg, limit)
    print(f"teardown {platform}: {outcome}" + (f" ({detail})" if detail else ""))
    return 0


def main(argv: Optional[list] = None) -> int:
    ap = argparse.ArgumentParser(prog="ciris-harness platform", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("declare")
    d.add_argument("--platform", choices=PLATFORMS, required=True)
    d.add_argument("--records", default="records")
    d.add_argument("--github-output")
    d.add_argument("--github-env")
    d.add_argument("--leg", default=os.environ.get("HARNESS_LEG", ""),
                   help="the matrix leg, as JSON: an A/B arm's client, seed and variant are exported from it")
    b = sub.add_parser("build")
    b.add_argument("--platform", choices=PLATFORMS, required=True)
    b.add_argument("--records", default="records")
    b.add_argument("--summary", default=os.environ.get("GITHUB_STEP_SUMMARY") or None)
    for name in ("run", "teardown"):
        p = sub.add_parser(name)
        p.add_argument("--leg", required=True, help="the matrix leg, as JSON")
        p.add_argument("--records", default="records")
        p.add_argument("--evidence", default="evidence")
        p.add_argument("--work", default=os.environ.get("RUNNER_TEMP", ".") + "/harness")
        if name == "run":
            p.add_argument("--spec", default=os.environ.get("HARNESS_SPEC", ""))
            p.add_argument("--capture-dir", default="capture", help="where the leg's stills and clips go (its own "
                           "artifact, not the records)")
            p.add_argument("--strictness", default=os.environ.get("HARNESS_STRICTNESS", "strict"),
                           choices=("strict", "lenient", "report"))
            p.add_argument("--model", default=os.environ.get("HARNESS_MODEL", "mock"))
            p.add_argument("--summary", default=os.environ.get("GITHUB_STEP_SUMMARY") or None)
    args = ap.parse_args(argv)
    return {"declare": cmd_declare, "build": cmd_build, "run": cmd_run, "teardown": cmd_teardown}[args.cmd](args)


if __name__ == "__main__":
    raise SystemExit(main())
