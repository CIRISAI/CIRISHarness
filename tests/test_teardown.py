"""Teardown stops every process group it was told about, even when one of them refuses a signal.

Seen on macOS (2026-12-11): a node that exited during boot left a process group that `killpg` answered with EPERM.
The SIGTERM loop let that PermissionError escape, so every group after it kept running (orphaned stub servers,
reparented to PID 1), no home was deleted and no teardown.json was written.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from ciris_harness import teardown as td

pytestmark = pytest.mark.skipif(not hasattr(os, "killpg"), reason="process groups are POSIX")


def test_a_group_that_refuses_sigterm_does_not_stop_teardown_of_the_rest(tmp_path, monkeypatch):
    work = tmp_path / "w"
    home = work / "nodes" / "a" / "home"
    home.mkdir(parents=True)
    for pgid in (101, 102, 103):
        td.register_process(work, pgid)
    td.register_home(work, home)
    sent: list = []
    alive = {101, 102, 103}

    def killpg(pgid, sig):
        if pgid == 101:
            raise PermissionError(1, "Operation not permitted")
        if sig == 0:
            if pgid not in alive:
                raise ProcessLookupError(3, "No such process")
            return
        sent.append((pgid, sig))
        alive.discard(pgid)

    monkeypatch.setattr(td.os, "killpg", killpg)
    monkeypatch.setattr(td, "_reap", lambda pgid: None)
    out = td.teardown(work, grace=0.5, logout=lambda url, token: "", sleep=lambda s: None)
    assert (102, signal.SIGTERM) in sent and (103, signal.SIGTERM) in sent
    first = out["processes"][0]
    assert first["pgid"] == 101 and "refused" in first["result"]
    assert not home.exists()
    assert json.loads((work / "teardown.json").read_text(encoding="utf-8"))["processes"][1]["result"] == "SIGTERM"


def _slow_to_die(monkeypatch, pgid: int, probes_after_kill: float, on_probe=lambda: None) -> dict:
    """A group that ignores SIGTERM and, once SIGKILLed, is still there for `probes_after_kill` more looks: a kill
    takes effect when the kernel next runs the process, not when `killpg` returns."""
    seen = {"killed": False, "left": probes_after_kill, "sent": []}

    def killpg(p, sig):
        assert p == pgid
        if sig == 0:
            if seen["killed"]:
                if seen["left"] <= 0:
                    raise ProcessLookupError(3, "No such process")
                seen["left"] -= 1
            on_probe()
            return
        seen["sent"].append(sig)
        seen["killed"] = seen["killed"] or sig == signal.SIGKILL

    monkeypatch.setattr(td.os, "killpg", killpg)
    monkeypatch.setattr(td, "_reap", lambda p: None)
    return seen


def test_a_killed_group_is_gone_before_teardown_goes_on(tmp_path, monkeypatch):
    """The planted defect: a group that is still there for a moment after its SIGKILL, as on a busy machine.
    Teardown that goes on at once deletes the home under it and returns with it running (seen as
    tests/test_call_matrix.py::test_a_node_that_ignores_the_first_signal_is_still_gone failing now and then)."""
    work = tmp_path / "w"
    home = work / "nodes" / "a" / "home"
    home.mkdir(parents=True)
    td.register_process(work, 201)
    td.register_home(work, home)
    home_while_there = []
    seen = _slow_to_die(monkeypatch, 201, probes_after_kill=5, on_probe=lambda: home_while_there.append(home.exists()))
    out = td.teardown(work, grace=0.2, logout=lambda url, token: "", sleep=lambda s: None)
    assert seen["sent"] == [signal.SIGTERM, signal.SIGKILL]
    assert seen["left"] == 0, "teardown returned while the group it killed was still there"
    assert all(home_while_there), "the home was deleted under a process that had not stopped"
    assert not home.exists()
    assert out["processes"] == [{"pgid": 201, "result": "SIGTERM, SIGKILL after 0 s"}]


def test_a_group_still_there_after_the_wait_is_named_and_teardown_ends(tmp_path, monkeypatch):
    work = tmp_path / "w"
    td.register_process(work, 202)
    seen = _slow_to_die(monkeypatch, 202, probes_after_kill=float("inf"))
    began = time.monotonic()
    out = td.teardown(work, grace=0.2, logout=lambda url, token: "", sleep=lambda s: None, kill_wait=0.3)
    assert time.monotonic() - began < 5, "the wait has an end"
    assert seen["sent"] == [signal.SIGTERM, signal.SIGKILL], "it is killed once, not again and again"
    assert out["processes"] == [{"pgid": 202, "result": "SIGTERM, SIGKILL after 0 s, not gone 0.3 s after SIGKILL",
                                 "not_gone": True}]
    assert json.loads((work / "teardown.json").read_text(encoding="utf-8"))["processes"] == out["processes"]


# ── stop_group: the one place the engine stops a process group (build, platform_leg, native, roll, suite) ──────

CHILD = "import subprocess, sys, time; subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); "


def start(code: str) -> subprocess.Popen:
    return subprocess.Popen([sys.executable, "-c", code], start_new_session=True)


def gone(pgid: int, within: float = 5.0) -> bool:
    end = time.monotonic() + within
    while time.monotonic() < end:
        try:
            os.killpg(pgid, 0)
        except ProcessLookupError:
            return True
        except PermissionError:
            pass
        time.sleep(0.05)
    return False


def test_sigterm_stops_the_process_and_its_children():
    p = start(CHILD + "time.sleep(60)")
    time.sleep(0.3)
    assert td.stop_group(p, signal.SIGTERM, grace=5) == -signal.SIGTERM
    assert gone(p.pid)                                       # the child in the same group went too


def test_a_process_that_ignores_sigterm_is_killed_after_the_grace():
    p = start("import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(60)")
    time.sleep(0.3)
    t0 = time.monotonic()
    assert td.stop_group(p, signal.SIGTERM, grace=0.5) == -signal.SIGKILL
    assert time.monotonic() - t0 < 5


def test_an_exited_process_returns_its_code_and_signals_nothing(monkeypatch):
    p = start("raise SystemExit(3)")
    p.wait(5)
    monkeypatch.setattr(td.os, "killpg", lambda *a: pytest.fail("signalled an exited process"))
    assert td.stop_group(p) == 3


def test_a_group_that_refuses_the_signal_gets_it_on_the_process_itself(monkeypatch):
    p = start("import time; time.sleep(60)")

    def refuse(pgid, sig):
        raise PermissionError(1, "Operation not permitted")
    monkeypatch.setattr(td.os, "killpg", refuse)
    assert td.stop_group(p, signal.SIGTERM, grace=5) == -signal.SIGTERM


def test_grace_none_signals_and_does_not_wait():
    p = start("import time; time.sleep(60)")
    assert td.stop_group(p, signal.SIGKILL, grace=None) in (None, -signal.SIGKILL)
    assert p.wait(5) == -signal.SIGKILL


def test_no_module_stops_a_process_group_by_itself():
    """The five copies are folded into stop_group: a new killpg outside teardown.py is a sixth."""
    import ciris_harness
    pkg = Path(ciris_harness.__file__).parent
    assert [p.name for p in sorted(pkg.glob("*.py")) if "killpg" in p.read_text(encoding="utf-8")] == ["teardown.py"]
