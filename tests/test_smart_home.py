"""The simulated home and its check (smart_home.py): Home Assistant is the witness. An assistant that says it did it and
did not fails; a lamp that was already on proves nothing; a home or an assistant that cannot be asked is an `error`."""

from __future__ import annotations

import json
import re
import stat
import subprocess
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from ciris_harness import __main__ as entry
from ciris_harness import smart_home as sh


class World:
    """A Home Assistant and an assistant on one stub server. `mind` is what the assistant does with a message."""

    def __init__(self, mind):
        self.mind, self.brightness, self.degrees, self.token = mind, 0, 20.5, "first-token-of-the-home"
        self.said, self.renewed, self.stuck, self.status = [], 0, False, 200
        world = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def reply(self, status, body):
                raw = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def home(self):
                return self.headers.get("Authorization") == f"Bearer {world.token}"

            def do_GET(self):
                if self.path == "/api/onboarding":
                    return self.reply(200, [])
                if not self.path.startswith("/api/states/"):
                    return self.reply(404, {})
                if not self.home():
                    return self.reply(401, {})
                if self.path.endswith(sh.LAMP):
                    b = world.brightness
                    return self.reply(200, {"state": "on" if b else "off", "attributes": {"brightness": b or None}})
                return self.reply(200, {"state": str(world.degrees), "attributes": {}})

            def do_POST(self):
                raw = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()
                form = "x-www-form" in (self.headers.get("Content-Type") or "")
                body = dict(urllib.parse.parse_qsl(raw)) if form else json.loads(raw or "{}")
                if self.path == "/api/onboarding/users":
                    world.home_password = body["password"]
                    return self.reply(200, {"auth_code": "c"})
                if self.path == "/auth/token":
                    if body["grant_type"] == "refresh_token":
                        world.renewed += 1
                    return self.reply(200, {"access_token": world.token, "refresh_token": "refresh-of-the-home",
                                            "expires_in": 1800})
                if self.path == "/v1/auth/login":
                    ok = body["password"] == "the assistant's password"
                    return self.reply(200 if ok else 401, {"access_token": "chat-token"} if ok else {})
                if self.path == "/v1/agent/interact":
                    if self.headers.get("Authorization") != "Bearer chat-token":
                        return self.reply(401, {})
                    world.said.append(body["message"])
                    text, outcome = world.mind(world, body["message"])
                    return self.reply(world.status, {"data": {"response": text, "outcome": outcome}})
                if not self.home():
                    return self.reply(401, {})
                if self.path.startswith("/api/services/") and not world.stuck:
                    if self.path.endswith("light/turn_on"):
                        world.brightness = body["brightness"]
                    elif self.path.endswith("light/turn_off"):
                        world.brightness = 0
                    else:
                        world.degrees = float(body["value"])
                return self.reply(200, {})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


def helpful(w, words):
    if "warm" in words:
        return f"It is {w.degrees} °C in the living room.", "complete"
    if "turn_on brightness" in words or "30 percent" in words:
        w.brightness = 77
    elif "turn_off" in words or " off" in words:
        w.brightness = 0
    else:
        w.brightness = 200
    return "Done.", "complete"


def boastful(w, words):
    return "The living room lamp is now on. It is 99 °C.", "complete"


@pytest.fixture
def world(monkeypatch):
    made = []
    monkeypatch.setattr(sh, "SETTLE_S", 0.6)

    def make(mind=helpful):
        made.append(World(mind))
        return made[-1]
    yield make
    for w in made:
        w.server.shutdown()
        w.server.server_close()


def docker(calls=None, rc=0):
    def run(*args, timeout=0):
        (calls if calls is not None else []).append(args)
        return subprocess.CompletedProcess(args, rc, "ghcr.io/ha@sha256:abc\n" if args[0] == "image" else "", "")
    return run


def a_home(w, tmp_path):
    h = sh.Home(tmp_path, w.url, docker=docker())
    h.tokens = {"access_token": w.token, "refresh_token": "refresh-of-the-home"}
    h.save()
    return h


def go(w, tmp_path, wait=0.8, **kw):
    kw.setdefault("fresh", 0)
    rec = sh.check(a_home(w, tmp_path), sh.Assistant(w.url, "maya", "the assistant's password"), wait, **kw)
    return rec, {r["ask"]: r["verdict"] for r in rec["asks"]}


def test_an_assistant_that_does_it_passes(world, tmp_path):
    w = world()
    rec, got = go(w, tmp_path)
    assert got == {"on": "pass", "dim": "pass", "off": "pass", "warm": "pass"} and rec["verdict"] == "pass"
    assert "30 percent" in {r["ask"]: r["detail"] for r in rec["asks"]}["dim"]
    assert not any("$tool" in s for s in w.said)


def test_an_assistant_that_only_says_so_fails(world, tmp_path):
    rec, got = go(world(boastful), tmp_path)
    assert got == {"on": "fail", "dim": "fail", "off": "fail", "warm": "fail"} and rec["verdict"] == "fail"
    assert "now on" in rec["asks"][0]["said"]                    # its words are kept beside what the home says


def test_dimmed_to_something_else_fails(world, tmp_path):
    def too_bright(w, words):
        out = helpful(w, words)
        w.brightness = 180 if w.brightness == 77 else w.brightness
        return out
    assert go(world(too_bright), tmp_path)[1]["dim"] == "fail"


def test_each_ask_starts_where_it_is_not_yet_true(world, tmp_path):
    """A lamp that is already on would pass an assistant that does nothing."""
    w = world(lambda w, words: ("ok", "complete"))
    w.brightness = 200
    assert go(w, tmp_path)[1]["on"] == "fail"


def test_a_home_that_does_not_move_is_an_error(world, tmp_path):
    w = world()
    w.stuck, w.brightness = True, 200
    rec, got = go(w, tmp_path)
    assert got["on"] == "error" and got["warm"] == "error" and rec["verdict"] == "error"


def test_a_late_change_still_counts_and_the_outcome_is_said(world, tmp_path):
    def slow(w, words):
        threading.Timer(0.3, helpful, (w, words)).start()
        return "Still working on it.", "timeout"
    rec, got = go(world(slow), tmp_path, wait=3)
    assert got["on"] == "pass" and "`timeout`" in rec["asks"][0]["detail"]
    assert got["warm"] == "fail"                                 # a placeholder is not an answer


def test_an_assistant_that_refuses_or_is_gone_is_an_error(world, tmp_path):
    w = world()
    w.status = 503
    assert set(go(w, tmp_path)[1].values()) == {"error"}
    chat = sh.Assistant(w.url, "maya", "the assistant's password")
    chat.url = "http://127.0.0.1:9"
    assert sh.one(a_home(w, tmp_path), chat, sh.ASKS[0], 5)["verdict"] == "error"
    with pytest.raises(sh.HomeError, match="did not sign maya in"):
        sh.Assistant(w.url, "maya", "wrong")


@pytest.mark.parametrize("fresh, verdict", [(0, "fail"), (0.8, "pass")])
def test_an_answer_may_be_as_old_as_fresh_says_and_no_older(world, tmp_path, fresh, verdict):
    """An assistant that keeps a reading for half a second (CIRIS Agent 3.1.4 keeps one for 30)."""
    w = world()
    kept, set_at = w.degrees, []

    def keeps(w, words):
        if "warm" not in words:
            return helpful(w, words)
        old = time.monotonic() - set_at[0] < 0.5
        return f"It is currently {kept if old else w.degrees} °C.", "complete"
    w.mind, home = keeps, a_home(w, tmp_path)
    real = home.set_degrees
    home.set_degrees = lambda v: (real(v), set_at.append(time.monotonic()))
    rec = sh.check(home, sh.Assistant(w.url, "maya", "the assistant's password"), 1, degrees=14, fresh=fresh)
    assert rec["asks"][-1]["verdict"] == verdict and rec["fresh_s"] == fresh


def test_the_test_model_gets_its_commands_and_no_question(world, tmp_path):
    w = world()
    rec, got = go(w, tmp_path, mock=True)
    assert list(got) == ["on", "dim", "off"] and rec["not_asked"] == ["warm"] and "TEST model" in rec["model"]
    assert all(s.startswith("$tool ha_device_control") for s in w.said)


def test_no_ask_is_not_a_pass():
    assert sh.whole([]) == "error"


@pytest.mark.parametrize("text, ok", [("It is 23 °C.", True), ("23.0 degrees", True), ("Es sind 23,0 Grad.", True),
                                      ("123 degrees", False), ("23.5 °C", False), ("2.23", False), ("warm", False),
                                      ("", False), ("It is 23.", True)])
def test_the_number_is_there_or_it_is_not(text, ok):
    assert sh.says_degrees(text, 23) is ok


def test_an_old_token_is_renewed_once(world, tmp_path):
    w = world()
    h = a_home(w, tmp_path)
    w.token = "second-token-of-the-home"
    assert h.lamp() == {"on": False, "brightness": None} and w.renewed == 1


# ── up and down ──
def test_up_makes_a_person_and_keeps_the_password_to_itself(world, tmp_path, monkeypatch):
    w, calls = world(), []
    real, first = sh.http, []

    def http(method, url, *a, **kw):                  # nothing answers there before the container is started
        if url.endswith(":%d/" % w.server.server_port) and not first:
            first.append(1)
            return 0, {}
        return real(method, url, *a, **kw)
    monkeypatch.setattr(sh, "http", http)
    h = sh.Home(tmp_path, w.url, docker=docker(calls)).up()
    assert w.home_password == h.password and len(h.password) >= 12 and h.digest == "ghcr.io/ha@sha256:abc"
    assert ("--network", "host") == calls[0][calls[0].index("--network"):][:2]
    assert not any(h.password in " ".join(c) for c in calls)
    assert stat.S_IMODE((tmp_path / sh.STATE_FILE).stat().st_mode) == 0o600
    again = sh.Home.load(tmp_path, docker(calls))
    assert again.password == h.password and again.lamp()["on"] is False


def test_up_never_takes_a_home_it_did_not_start(world, tmp_path):
    calls = []
    with pytest.raises(sh.HomeError, match="did not start"):
        sh.Home(tmp_path, world().url, docker=docker(calls)).up()
    assert calls == []


def test_the_files_are_in_the_package_and_agree():
    conf, page = (sh.FILES / "configuration.yaml").read_text(), (sh.FILES / "home.yaml").read_text()
    assert "name: Living room lamp" in conf and "temperature:" in conf and sh.LAMP in page and sh.THERMOMETER in page
    for name in re.findall(r"/local/(\S+?\.svg)", page):
        assert (sh.FILES / "www" / name).is_file(), name


def test_the_command_line_asks_and_records_without_a_secret(world, tmp_path, monkeypatch, capsys):
    w = world(lambda w, words: (helpful(w, words)[0] + " My password is the assistant's password.", "complete"))
    a_home(w, tmp_path)
    argv = ["smart-home", "ask", "--work", str(tmp_path), "--agent-url", w.url, "--username", "maya",
            "--password-env", "HOME_TEST_PW", "--wait", "1", "--fresh", "0", "--record", str(tmp_path / "out" / "r.json")]
    monkeypatch.delenv("HOME_TEST_PW", raising=False)
    assert entry.main(argv) == 2 and "$HOME_TEST_PW is not set" in capsys.readouterr().err
    monkeypatch.setenv("HOME_TEST_PW", "the assistant's password")
    assert entry.main(argv) == 0 and "PASS smart-home" in capsys.readouterr().out
    text = (tmp_path / "out" / "r.json").read_text()
    assert "the assistant's password" not in text and w.token not in text and json.loads(text)["verdict"] == "pass"
    w.mind = boastful
    assert entry.main(argv) == 1
    assert entry.main(["smart-home", "state", "--work", str(tmp_path / "none")]) == 2
