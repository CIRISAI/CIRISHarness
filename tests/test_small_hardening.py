"""The small faults of #75, #76, #103, #106 and #107, each with the state that showed it."""

from __future__ import annotations

import json
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from ciris_harness import artifact_mailbox as am
from ciris_harness import call_matrix as cm
from ciris_harness import card_coordinator as cc
from ciris_harness import cards_bundle as cb
from ciris_harness import harness_config as hc
from ciris_harness import mesh
from ciris_harness import suite as su
from ciris_harness import with_ai
from ciris_harness.server import scenarios  # noqa: F401 — loads its extensions in their order
from ciris_harness.server.ext import call_split_scenarios as cs

SECRET = "tok-0123456789abcdef"


# ── #107: a token does not follow a redirect ─────────────────────────────────

@pytest.fixture
def hosts():
    """(the first host's address, what each host was sent): the first redirects every GET to the second."""
    seen: dict = {"first": [], "second": []}

    def server(name: str, to: str = "") -> HTTPServer:
        class H(BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                seen[name].append(self.headers.get("Authorization"))
                self.send_response(302 if to else 200)
                if to:
                    self.send_header("Location", to)
                body = b"" if to else b"{}"
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_):
                pass
        s = HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=s.serve_forever, daemon=True).start()
        return s
    second = server("second")
    first = server("first", f"http://localhost:{second.server_port}/")
    yield f"http://127.0.0.1:{first.server_port}", seen
    first.shutdown()
    second.shutdown()


def _cards(url, monkeypatch):
    real = urllib.request.Request
    monkeypatch.setenv("GITHUB_TOKEN", SECRET)
    # The read is of https://api.github.com and nothing else; only the address is replaced, the request is its own.
    monkeypatch.setattr(cb.urllib.request, "Request", lambda u, **k: real(url if u.startswith(cb.API) else u, **k))
    cb.fetch(cb.API + "/repos/x/y/releases")


def _issue(url, monkeypatch):
    cc.GitHubIssueRendezvous("x/y", 1, SECRET, api=url)._req("GET", "/z")


def _provider(url, monkeypatch):
    with_ai._http(url, {"Authorization": f"Bearer {SECRET}"}, 5)


def _artifacts(url, monkeypatch):
    am.Results._http(type("M", (), {"opener": None, "timeout_s": 5})(), "GET", url, None,
                             {"Authorization": f"Bearer {SECRET}"})


@pytest.mark.parametrize("ask", [_cards, _issue, _provider, _artifacts])
def test_a_token_goes_to_its_own_host_and_not_on_to_a_redirects(hosts, monkeypatch, ask):
    url, seen = hosts
    ask(url, monkeypatch)
    assert seen == {"first": [f"Bearer {SECRET}"], "second": [None]}


def test_the_gates_record_and_line_hold_no_secret(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_TOKEN", SECRET)
    monkeypatch.setattr(mesh, "gate", lambda *a, **k: mesh._record("gate", "fail", f"the command said {SECRET}", {}))
    mesh.main(["--kind", "gate", "--records", str(tmp_path)])
    assert SECRET not in (tmp_path / "gate.json").read_text() + capsys.readouterr().out
    assert "[redacted]" in json.loads((tmp_path / "gate.json").read_text())["failure"]


# ── #106: what is left out is counted, what broke is named ───────────────────

def test_an_agent_report_counts_the_names_past_its_bound():
    n = su.NAMED + 7
    got = su.ingest_agent({"results": {f"t{i:02}": {"status": "FAILED"} for i in range(n)}}, 1)
    assert "t00" in got["why"] and got["why"].endswith("and 7 more")


# ── #75: a suite is heard while it runs ──────────────────────────────────────

def test_a_suites_lines_appear_while_it_runs_scrubbed_and_never_as_a_command(tmp_path):
    log, said = tmp_path / "s.log", []
    log.write_bytes(b"=== harness: run x\n")
    with su.Live("s", log, log.stat().st_size, (SECRET,), say=said.append, poll_s=0.01):
        with log.open("ab") as fh:
            fh.write(f"add_device PASS 55 s\n::error::{SECRET}\nhalf".encode())
            fh.flush()
            end = time.monotonic() + 5
            while len(said) < 2 and time.monotonic() < end:
                time.sleep(0.01)
            assert said == ["  | add_device PASS 55 s", "  | ::error::[redacted]"]      # and `half` waits for its end
            fh.write(b" a line")
    assert said[2:] == ["  | half a line"]


def test_a_suite_that_says_nothing_is_said_to_be_running(tmp_path):
    log, said = tmp_path / "s.log", []
    log.write_bytes(b"")
    with su.Live("quiet", log, 0, say=said.append, poll_s=0.01, beat_s=0.05):
        time.sleep(0.3)
    assert said and "quiet is still running" in said[0]


def test_a_log_that_goes_away_does_not_fail_the_suite(tmp_path):
    with su.Live("gone", tmp_path / "none.log", 0, say=lambda _: None, poll_s=0.01):
        time.sleep(0.05)


# ── #76: a variable the command needs ────────────────────────────────────────

MATRIX = {"cmd": f"{sys.executable} -V", "cells": [{"name": "a", "what": "b"}]}


def test_a_missing_variable_stops_the_matrix_before_a_node(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("X_SDK_HOME", raising=False)
    monkeypatch.setattr(cm, "run", lambda *a, **k: pytest.fail("the run started"))
    man = tmp_path / hc.MANIFEST_NAME
    man.write_text(json.dumps({"harness": 2, "host": "T", "call_matrix": {**MATRIX, "requires_env": ["X_SDK_HOME"]}}))
    argv = ["--node-binary", "x", "--work", str(tmp_path / "w"), "--manifest", str(man)]
    assert cm.main(argv) == 2
    assert "not run: X_SDK_HOME is not set" in capsys.readouterr().err
    monkeypatch.setenv("X_SDK_HOME", "/sdk")
    monkeypatch.setattr(cm, "cannot_stop_nodes", lambda: "")
    monkeypatch.setattr(cm, "run", lambda *a, **k: 0)
    assert cm.main(argv) == 0


@pytest.mark.parametrize("bad", ["ANDROID_HOME", ["android home"], [1], ["A", "A"]])
def test_a_wrong_list_of_variables_is_refused_by_name(tmp_path, bad):
    with pytest.raises(hc.HarnessError, match="requires_env"):
        hc.call_matrix_of({**MATRIX, "requires_env": bad}, tmp_path, "here")


# ── #103: a socket's label is the call it is on ──────────────────────────────

def test_a_call_sockets_label_is_read_after_it_opened(monkeypatch):
    call = {"id": "old"}

    class Ws:
        def __init__(self, *_):
            call["id"] = "new"                  # the node gave way while the socket opened

        def recv(self, timeout):
            raise OSError("closed")
    monkeypatch.setattr(cs, "WebSocket", Ws)
    monkeypatch.setattr(cs, "_cid", lambda n, room: call["id"])
    n = type("N", (), {"url": "", "token": "", "name": "a"})()
    assert cs.Sock(n, "r").call_id == "new"
