"""`ciris-harness server list`: what it runs, and how the scenarios' reports become one."""
from __future__ import annotations

import json
import stat

import pytest

from ciris_harness import suite
from ciris_harness.server import list_run as lr
from ciris_harness.server import scenarios as sc


def test_every_listed_scenario_exists():
    assert [n for n in [*lr.LIST, *lr.SOLO] if n not in sc.SCENARIOS] == []
    assert not set(lr.LIST) & set(lr.SOLO)


def test_two_lanes_stay_in_the_native_suites_ports():
    lo, hi = suite.NATIVE_PORTS
    assert all(lo <= a < b <= hi for a, b in [*lr.BANDS[:2], lr.SOLO_BAND])
    ends = sorted(lr.BANDS)
    assert all(ends[i][1] < ends[i + 1][0] for i in range(len(ends) - 1))


def test_only_and_skip():
    assert lr.names("chat,relay_cost", "") == (["chat"], ["relay_cost"])
    lanes, solo = lr.names("", "seat_peer_memory")
    assert "seat_peer_memory" not in solo and len(lanes) == len(lr.LIST)
    with pytest.raises(SystemExit, match="no_such"):
        lr.names("no_such", "")
    with pytest.raises(SystemExit, match="nothing left"):
        lr.names("chat", "chat")


def test_a_failure_names_its_scenario_and_the_worst_verdict_wins():
    doc = lr.merge({
        "chat": {"verdict": "PASS", "steps": [{"step": "x", "ok": True}]},
        "call": {"verdict": "FAIL", "failures": ["call:heard_NOT"],
                 "steps": [{"step": "call:heard_NOT", "verdict": "FAIL", "means": "nobody heard"}]},
        "fold": {"verdict": "SKIPPED", "why": "no wheel"},
    })
    assert doc["verdict"] == "FAIL" and doc["failures"] == ["call/call:heard_NOT"] and doc["skipped"] == ["fold"]
    got = suite.ingest_native(doc, "", 1, "strict")
    assert got["verdict"] == "fail" and "call/call:heard_NOT" in got["why"]
    broken = lr.merge({"a": {"verdict": "FAIL", "failures": ["f"]}, "b": {"verdict": "BROKEN", "error": "no boot"}})
    assert broken["verdict"] == "BROKEN" and "b: no boot" in broken["broken"]["error"]


def test_passes_with_one_skipped_is_a_pass():
    assert lr.merge({"a": {"verdict": "PASS"}, "b": {"verdict": "SKIPPED"}})["verdict"] == "PASS"
    assert lr.merge({"b": {"verdict": "SKIPPED"}})["verdict"] == "SKIPPED"


def test_a_server_that_cannot_start_is_never_a_pass(tmp_path):
    """The whole path, with a binary that exits at once: each scenario is its own process and the run fails."""
    fake = tmp_path / "ciris-server"
    fake.write_text("#!/bin/sh\nexit 3\n")
    fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
    code = lr.main(["--binary", str(fake), "--work", str(tmp_path / "w"), "--lanes", "2", "--only", "claim,contact"])
    report = json.loads((tmp_path / "w" / "report.json").read_text())
    assert code != 0 and report["verdict"] in ("FAIL", "BROKEN", "CRASH")
    assert {s["step"] for s in report["steps"]} >= {"claim", "contact"}
    assert len((tmp_path / "w" / "summary.txt").read_text().splitlines()) == 2
