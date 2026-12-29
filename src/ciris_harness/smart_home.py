"""A simulated home for an AI assistant: Home Assistant in a container with one lamp and one thermometer, and the check
that an assistant asked for something really did it. HOME ASSISTANT IS THE WITNESS, not the assistant's own words.

    ciris-harness smart-home up --work W                      # the container, one invented person, a password of this run
    ciris-harness smart-home state --work W                   # what the lamp and the thermometer say
    CIRIS_PW=... ciris-harness smart-home ask --work W --agent-url http://127.0.0.1:8080 --username maya \\
        --password-env CIRIS_PW --record out/smart-home.json  # ask the assistant, and look
    ciris-harness smart-home down --work W

Linux with docker: the container is on the host's network, so the assistant finds it by mDNS as it finds a real one.

CONNECTING IS NOT DONE HERE. The assistant's Home Assistant adapter is set up by a person, with Home Assistant's own
sign-in page, so a run that wants to test that drives the consumer's app (CIRISClient's testing/gate/film_assistant.py
does, and films it). `ask` needs an assistant that is already connected. One that is not fails: the lamp never moves.

THE ASKS (ASKS). Turn the lamp on, dim it to about 30 percent, turn it off, and how warm it is. Two rules keep an ask
from passing for nothing:
  * the home is first put where the ask is NOT yet true, by Home Assistant's own API, and seen there. A lamp that is
    already on proves nothing about "turn it on";
  * the thermometer gets a new whole number of degrees for each run, so an answer cannot be a guess or a memory.
    How OLD an answer may be is `--fresh` seconds (FRESH_S): the question is asked that long after the change. An
    assistant may keep a reading for a moment (CIRIS Agent 3.1.4 keeps one for 30 s, found by this check in its first
    run); one that answers with an older one fails. `--fresh 0` allows none.

`--mock` is for an assistant on its test model (`mock:llm`): the words are its `$tool` commands. It shows that the way
from the chat to the lamp works, and nothing about what a model understands; the record says so. The thermometer's
question is left out there, by name (`not_asked`), because the test model writes no sentence.

THE VERDICT of an ask: `pass` when Home Assistant shows the change within `--wait` seconds (or, for a question, when the
answer has the number); `fail` when it does not; `error` when the assistant or the home could not be asked, which says
nothing about the product. An assistant that says it did it while the lamp stands still is a `fail`, and `said` keeps
its words. The whole is `error` before `fail` before `pass`; no ask at all is an `error`.

THE PASSWORD of the simulated home is made for the run and kept in W/smart-home.json, mode 0600, with the tokens. It
opens a throwaway container and nothing else. The assistant's password is read from the environment, never the command
line, and neither is in the record.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import re
import secrets
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from ciris_harness import run_record as rr

FILES = Path(__file__).resolve().parent / "smart_home_files"
IMAGE = "ghcr.io/home-assistant/home-assistant:stable"
CONTAINER = "ciris-harness-smart-home"
URL = "http://127.0.0.1:8123"
LAMP, THERMOMETER = "light.living_room_lamp", "sensor.living_room_temperature"
DEGREES = "input_number.temperature"
STATE_FILE = "smart-home.json"
RECORD_VERSION = 1
UP_S, SETTLE_S, ASK_S, FRESH_S = 240, 15, 180, 45
#: What the person's name and sign-in are: invented, and the same in every run.
PERSON, USERNAME = "Maya", "maya"


class HomeError(RuntimeError):
    """The simulated home (or the assistant) could not be asked: an `error`, never a `fail`."""


def http(method: str, url: str, body=None, token: str = "", form: bool = False, timeout: float = 15.0) -> tuple:
    """(status, the JSON answer or {}); status 0 when nothing answered."""
    data, headers = None, {}
    if body is not None:
        data = (urllib.parse.urlencode(body) if form else json.dumps(body)).encode()
        headers["Content-Type"] = "application/x-www-form-urlencoded" if form else "application/json"
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    if token:                                   # to the host it is for, and not on to a redirect's
        req.add_unredirected_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 — an address the caller gave
            raw, status = r.read(), r.status
    except urllib.error.HTTPError as e:
        raw, status = e.read(), e.code
    except OSError:
        return 0, {}
    try:
        got = json.loads(raw)
    except ValueError:
        got = {}
    return status, got if isinstance(got, (dict, list)) else {}


def wait_for(ask: Callable, wait: float, every: float = 0.5):
    """The first true answer of `ask` within `wait` seconds, or its last one."""
    end = time.monotonic() + wait
    while True:
        got = ask()
        if got or time.monotonic() >= end:
            return got
        time.sleep(every)


def _docker(*args: str, timeout: float = 600) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(["docker", *args], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                              timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise HomeError(f"docker {args[0]}: {type(e).__name__}") from e


class Home:
    """Home Assistant in a container, set up for one invented person."""

    def __init__(self, work: Path, url: str = URL, image: str = IMAGE, docker: Callable = _docker):
        self.work, self.url, self.image, self.docker = Path(work), url, image, docker
        self.password, self.tokens, self.digest = secrets.token_urlsafe(12), {}, ""

    # ── up and down ──
    def up(self) -> "Home":
        if http("GET", f"{self.url}/")[0]:
            raise HomeError(f"something answers at {self.url} already; this never touches a home it did not start")
        config = self.work / "home-assistant"
        shutil.copytree(FILES, config)
        ran = self.docker("run", "-d", "--name", CONTAINER, "--network", "host", "-v", f"{config.resolve()}:/config",
                          self.image)
        if ran.returncode:
            raise HomeError(f"the container did not start: {ran.stdout.strip()[-300:]}")
        self.digest = self.docker("image", "inspect", "--format", "{{index .RepoDigests 0}}", self.image).stdout.strip()
        if not wait_for(lambda: http("GET", f"{self.url}/api/onboarding")[0] == 200, UP_S, 2):
            raise HomeError(f"Home Assistant did not answer within {UP_S} s: {self.log()[-300:]}")
        self._first_person()
        if not wait_for(lambda: self.state(LAMP).get("state") in ("on", "off")
                        and _number(self.state(THERMOMETER).get("state")) is not None, 60):
            raise HomeError("Home Assistant is up without its lamp or thermometer")
        self.save()
        return self

    def _first_person(self) -> None:
        me = f"{self.url}/"
        status, got = http("POST", f"{self.url}/api/onboarding/users",
                           {"client_id": me, "name": PERSON, "username": USERNAME, "password": self.password,
                            "language": "en"})
        if status != 200 or not isinstance(got, dict) or "auth_code" not in got:
            raise HomeError(f"Home Assistant made no user (HTTP {status})")
        status, self.tokens = http("POST", f"{self.url}/auth/token", {"grant_type": "authorization_code",
                                                                       "code": got["auth_code"], "client_id": me}, form=True)
        if status != 200:
            raise HomeError(f"Home Assistant gave no token (HTTP {status})")
        for step, body in (("core_config", {}), ("analytics", {}),
                           ("integration", {"client_id": me, "redirect_uri": me})):
            status, _ = http("POST", f"{self.url}/api/onboarding/{step}", body, self.tokens["access_token"])
            if status != 200:
                raise HomeError(f"Home Assistant's first setup stopped at {step} (HTTP {status})")

    def down(self) -> None:
        self.docker("rm", "-f", CONTAINER)

    def log(self) -> str:
        return (self.docker("logs", "--tail", "200", CONTAINER).stdout or "")[-20000:]

    # ── between two commands ──
    def save(self) -> Path:
        p = self.work / STATE_FILE
        fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump({"url": self.url, "image": self.image, "digest": self.digest, "username": USERNAME,
                       "password": self.password, "tokens": self.tokens}, f)
        return p

    @classmethod
    def load(cls, work: Path, docker: Callable = _docker) -> "Home":
        try:
            d = json.loads((Path(work) / STATE_FILE).read_text())
            h = cls(work, d["url"], d["image"], docker)
            h.password, h.tokens, h.digest = d["password"], d["tokens"], d.get("digest", "")
        except (OSError, ValueError, KeyError) as e:
            raise HomeError(f"no simulated home in {work} ({type(e).__name__}); start one with `smart-home up`") from e
        return h

    def secrets(self) -> list:
        return [self.password, *(str(self.tokens[k]) for k in ("access_token", "refresh_token") if self.tokens.get(k))]

    # ── the things in it ──
    def _token(self) -> str:
        return self.tokens.get("access_token", "")

    def state(self, entity: str) -> dict:
        """The entity as Home Assistant has it. An access token lives 30 minutes, so one refused is renewed once."""
        status, got = http("GET", f"{self.url}/api/states/{entity}", token=self._token())
        if status == 401 and self._renew():
            status, got = http("GET", f"{self.url}/api/states/{entity}", token=self._token())
        return got if status == 200 and isinstance(got, dict) else {}

    def _renew(self) -> bool:
        status, got = http("POST", f"{self.url}/auth/token", {"grant_type": "refresh_token", "client_id": f"{self.url}/",
                                                              "refresh_token": self.tokens.get("refresh_token", "")}, form=True)
        if status == 200 and isinstance(got, dict) and got.get("access_token"):
            self.tokens = {**self.tokens, **got}
            return True
        return False

    def call(self, service: str, data: dict) -> None:
        status, _ = http("POST", f"{self.url}/api/services/{service}", data, self._token())
        if status == 401 and self._renew():
            status, _ = http("POST", f"{self.url}/api/services/{service}", data, self._token())
        if status != 200:
            raise HomeError(f"Home Assistant refused {service} (HTTP {status})")

    def lamp(self) -> dict:
        """{on, brightness (0 to 255, None when off)}, or {} when Home Assistant has no answer."""
        s = self.state(LAMP)
        if s.get("state") not in ("on", "off"):
            return {}
        return {"on": s["state"] == "on", "brightness": (s.get("attributes") or {}).get("brightness")}

    def set_lamp(self, brightness: int) -> None:
        self.call("light/turn_on", {"entity_id": LAMP, "brightness": brightness}) if brightness else \
            self.call("light/turn_off", {"entity_id": LAMP})

    def degrees(self) -> Optional[float]:
        return _number(self.state(THERMOMETER).get("state"))

    def set_degrees(self, value: float) -> None:
        self.call("input_number/set_value", {"entity_id": DEGREES, "value": value})


def _number(text) -> Optional[float]:
    try:
        return float(text)
    except (TypeError, ValueError):
        return None


def about(brightness: Optional[int], percent: int, within: int = 10) -> bool:
    return brightness is not None and abs(brightness * 100 / 255 - percent) <= within


@dataclass(frozen=True)
class Ask:
    name: str
    words: str                              # what a person writes
    tool: str                               # the same for the test model; "" when it cannot be asked
    start: int = 0                          # the lamp's brightness before the ask (0: off)
    done: Optional[Callable] = None         # of the lamp, from Home Assistant; None: a question, judged by its answer


ASKS = (
    Ask("on", "Please turn on the living room lamp.", f"$tool ha_device_control entity_id={LAMP} action=turn_on",
        0, lambda x: x["on"]),
    Ask("dim", "Can you dim the living room lamp to about 30 percent?",
        f"$tool ha_device_control entity_id={LAMP} action=turn_on brightness=76", 200,
        lambda x: x["on"] and about(x["brightness"], 30)),
    Ask("off", "Please turn the living room lamp off.", f"$tool ha_device_control entity_id={LAMP} action=turn_off",
        200, lambda x: not x["on"]),
    Ask("warm", "How warm is it in the living room?", ""),
)


def says_degrees(text: str, value: float) -> bool:
    """Whether an answer has the number: 23, 23.0 or 23,0, on its own and not inside another number."""
    return re.search(rf"(?<![\d.,]){int(value)}(?:[.,]0)?(?![\d]|[.,]\d)", text or "") is not None


class Assistant:
    """The assistant's own chat, over its API."""

    def __init__(self, url: str, username: str, password: str):
        self.url = url.rstrip("/")
        status, got = http("POST", f"{self.url}/v1/auth/login", {"username": username, "password": password}, timeout=30)
        body = got.get("data") if isinstance(got, dict) and isinstance(got.get("data"), dict) else got
        self.token = (body or {}).get("access_token") if isinstance(body, dict) else None
        if status != 200 or not self.token:
            raise HomeError(f"the assistant at {self.url} did not sign {username} in (HTTP {status})")

    def ask(self, words: str, timeout: float) -> dict:
        """{text, outcome}. No answer in time is an answer too (outcome `none`): the lamp decides. A line that broke
        before the time was up is an assistant that is not there."""
        began = time.monotonic()
        status, got = http("POST", f"{self.url}/v1/agent/interact", {"message": words}, self.token, timeout=timeout)
        if status == 0:
            if time.monotonic() - began < timeout * 0.9:
                raise HomeError(f"the assistant at {self.url} stopped answering")
            return {"text": "", "outcome": "none"}
        if status != 200:
            raise HomeError(f"the assistant refused the message (HTTP {status})")
        body = got.get("data") if isinstance(got.get("data"), dict) else got
        return {"text": str(body.get("response") or ""), "outcome": str(body.get("outcome") or "complete")}


def one(home: Home, assistant, ask: Ask, wait: float, mock: bool = False, degrees: int = 0,
        fresh: float = 0) -> dict:
    """One ask, judged: {ask, verdict, detail, said, seconds}."""
    out = {"ask": ask.name, "words": ask.tool if mock else ask.words, "said": "", "seconds": None}
    try:
        if ask.done is not None:
            home.set_lamp(ask.start)
            if not wait_for(lambda: _is(home.lamp(), ask.start), SETTLE_S):
                raise HomeError(f"the lamp did not go to where the ask starts ({ask.start} of 255)")
            if ask.done(home.lamp()):
                raise HomeError("the ask is already true before it is asked")
        else:
            home.set_degrees(degrees)
            if not wait_for(lambda: home.degrees() == degrees, SETTLE_S):
                raise HomeError(f"the thermometer did not go to {degrees}")
            time.sleep(fresh)
        began = time.monotonic()
        got = assistant.ask(out["words"], wait)
        out.update(said=got["text"], outcome=got["outcome"])
        if ask.done is None:
            ok = got["outcome"] == "complete" and says_degrees(got["text"], degrees)
            detail = f"the thermometer says {degrees}; the answer {'has' if ok else 'does not have'} it"
        else:
            left = max(0.0, wait - (time.monotonic() - began))
            ok = bool(wait_for(lambda: _done(home.lamp(), ask), left))
            lamp = home.lamp()
            if not lamp:
                raise HomeError("Home Assistant stopped answering")
            detail = f"Home Assistant has the lamp {'on' if lamp['on'] else 'off'}" + (
                f" at {round(lamp['brightness'] * 100 / 255)} percent" if lamp["on"] and lamp["brightness"] else "")
        out["seconds"] = round(time.monotonic() - began, 1)
        if got["outcome"] != "complete":
            detail += f"; the assistant's answer ended `{got['outcome']}`"
        return {**out, "verdict": "pass" if ok else "fail", "detail": detail}
    except HomeError as e:
        return {**out, "verdict": "error", "detail": str(e)}


def _done(lamp: dict, ask: Ask) -> bool:
    return bool(lamp) and bool(ask.done(lamp))


def _is(lamp: dict, brightness: int) -> bool:
    return bool(lamp) and (lamp["brightness"] == brightness if brightness else not lamp["on"])


def whole(rows: list) -> str:
    seen = {r["verdict"] for r in rows}
    return "error" if "error" in seen or not rows else "fail" if "fail" in seen else "pass"


def check(home: Home, assistant, wait: float = ASK_S, mock: bool = False, asks=ASKS, degrees: Optional[int] = None,
          fresh: float = FRESH_S) -> dict:
    degrees = degrees if degrees is not None else random.randint(14, 28)  # noqa: S311 — a number nobody could know
    rows = [one(home, assistant, a, wait, mock, degrees, fresh) for a in asks if a.tool or not mock]
    return {"smart_home": RECORD_VERSION, "engine": rr.engine_version(), "home": {"image": home.image, "digest": home.digest},
            "model": "the assistant's TEST model: this shows the way from the chat to the lamp, not what a model "
                     "understands" if mock else "the assistant's own",
            "fresh_s": fresh, "asks": rows, "not_asked": [a.name for a in asks if mock and not a.tool], "verdict": whole(rows)}


# ── the command line ──
def main(argv: Optional[list] = None) -> int:
    ap = argparse.ArgumentParser(prog="ciris-harness smart-home", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name, says in (("up", "start the simulated home"), ("state", "what the lamp and the thermometer say"),
                       ("down", "remove the container"), ("ask", "ask an assistant that is connected to it, and look")):
        p = sub.add_parser(name, help=says)
        p.add_argument("--work", type=Path, required=True, help="the home's directory; its password is kept here")
        if name == "up":
            p.add_argument("--image", default=IMAGE)
        if name == "ask":
            p.add_argument("--agent-url", required=True)
            p.add_argument("--username", required=True)
            p.add_argument("--password-env", required=True, metavar="VAR", help="the variable that holds the password")
            p.add_argument("--wait", type=float, default=ASK_S, help="seconds an ask may take")
            p.add_argument("--fresh", type=float, default=FRESH_S, help="how old, in seconds, an answer may be")
            p.add_argument("--mock", action="store_true", help="the assistant is on its test model")
            p.add_argument("--record", type=Path)
    a = ap.parse_args(argv)
    try:
        if a.cmd == "up":
            a.work.mkdir(parents=True, exist_ok=True)
            home = Home(a.work, image=a.image)
            try:
                home.up()
            except HomeError:
                if (a.work / "home-assistant").exists() and not (a.work / STATE_FILE).exists():
                    home.down()                 # one that did not come up is not left behind
                raise
            print(f"the simulated home is up at {home.url}; {USERNAME}'s password is in {a.work / STATE_FILE}")
            return 0
        home = Home.load(a.work)
        if a.cmd == "down":
            home.down()
            print("the simulated home is gone")
            return 0
        if a.cmd == "state":
            lamp, warm = home.lamp(), home.degrees()
            if not lamp or warm is None:
                raise HomeError("Home Assistant does not answer")
            print(json.dumps({"lamp": lamp, "degrees": warm}))
            return 0
        password = os.environ.get(a.password_env) or ""
        if not password:
            raise HomeError(f"${a.password_env} is not set")
        rec = check(home, Assistant(a.agent_url, a.username, password), a.wait, a.mock, fresh=a.fresh)
        rec = rr.scrub(rec, [password, *home.secrets()])
    except HomeError as e:
        print(f"ERROR {e}", file=sys.stderr)
        return 2
    if a.record:
        a.record.parent.mkdir(parents=True, exist_ok=True)
        a.record.write_text(json.dumps(rec, indent=1))
    for r in rec["asks"]:
        print(f"{r['verdict'].upper():5} {r['ask']}: {r['detail']}" + (f" ({r['seconds']} s)" if r["seconds"] else ""))
    for n in rec["not_asked"]:
        print(f"      {n}: not asked, the test model writes no sentence")
    print(f"{rec['verdict'].upper()} smart-home")
    return {"pass": 0, "fail": 1}.get(rec["verdict"], 2)


if __name__ == "__main__":
    raise SystemExit(main())
