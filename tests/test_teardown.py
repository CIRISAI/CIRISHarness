"""Teardown stops every process group it was told about, even when one of them refuses a signal.

Seen on macOS (2026-12-11): a node that exited during boot left a process group that `killpg` answered with EPERM.
The SIGTERM loop let that PermissionError escape, so every group after it kept running (orphaned stub servers,
reparented to PID 1), no home was deleted and no teardown.json was written.
"""

from __future__ import annotations

import json
import os
import signal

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
