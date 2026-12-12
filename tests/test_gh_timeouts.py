"""Every `gh` read is bounded: a call that hangs fails by name instead of holding the job to its own limit."""

from __future__ import annotations

import subprocess

import pytest

from ciris_harness import components as comp
from ciris_harness import roll as rl


def hangs(calls):
    def run(argv, **kw):
        calls.append(kw.get("timeout"))
        raise subprocess.TimeoutExpired(argv, kw.get("timeout"))
    return run


@pytest.mark.parametrize("read", [lambda: comp.gh_tags("CIRISAI/CIRISServer"),
                                  lambda: comp.gh_commit("CIRISAI/CIRISServer", "main"),
                                  lambda: comp.gh_is_release("CIRISAI/CIRISServer", "v0.6.7"),
                                  lambda: comp.gh_latest("CIRISAI/CIRISServer")],
                         ids=["tags", "commit", "is_release", "latest"])
def test_a_components_read_that_hangs_is_a_resolve_error_naming_the_call(monkeypatch, read):
    calls: list = []
    monkeypatch.setattr(comp.subprocess, "run", hangs(calls))
    with pytest.raises(comp.ResolveError, match=rf"did not answer in {comp.GH_TIMEOUT_S} s"):
        read()
    assert calls == [comp.GH_TIMEOUT_S]


def test_rolls_gh_that_hangs_is_a_failed_call_the_listing_retries_and_then_names(monkeypatch):
    calls: list = []
    monkeypatch.setattr(rl.subprocess, "run", hangs(calls))
    monkeypatch.setattr(rl.time, "sleep", lambda s: None)
    got = rl._gh("run", "download", "-n", "x", timeout=5)
    assert got.returncode == 124 and "did not answer in 5 s" in got.stderr
    with pytest.raises(rl.RollError, match="could not list the artifacts"):
        rl.list_artifacts("CIRISAI/CIRISAgent")
    assert len(calls) > 2 and set(calls) == {5, 600}
