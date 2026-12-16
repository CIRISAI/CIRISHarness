"""`ciris-harness server`: what CIRISServer's `python3 -m harness.native` was, with scenarios from outside."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ENV = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
LOCAL = '''from ciris_harness.server.scenarios import Ctx
def stage_mine(ctx: Ctx) -> None:
    ctx.step("mine", ok=True, proves="a scenario from outside the package ran")
STAGES = {"mine": stage_mine}
SCENARIOS = {"%s": ("pair-direct", ["mine"])}
PLANS = {"mine": "one step"}
'''


def server(*argv, env=None):
    return subprocess.run([sys.executable, "-m", "ciris_harness", "server", *argv], env={**ENV, **(env or {})},
                          capture_output=True, text=True, timeout=120)


def test_the_scenarios_came_across():
    from ciris_harness.server import scenarios as sc
    for name in ("call", "chat", "room_file", "add_device", "contact_request", "link_flap", "seat_peer_memory",
                 "stream_matrix", "wire_shaped", "call_rejoin", "withdraw_devices", "two_holders"):
        assert name in sc.SCENARIOS, name
    for name, (_, stages) in sc.SCENARIOS.items():
        assert [s for s in stages if s not in sc.STAGES] == [], name
    assert "gpa_report" in sc.STAGES


def test_topologies_are_printed():
    got = server("topologies")
    assert got.returncode == 0, got.stderr
    assert "pair-hidden-via-canonical" in json.loads(got.stdout)


def test_a_scenario_from_outside_is_a_verb(tmp_path):
    (tmp_path / "mine_scenarios.py").write_text(LOCAL % "only_here")
    for got in (server("only_here", "--scenarios", str(tmp_path)),
                server("only_here", env={"CIRIS_HARNESS_SERVER_SCENARIOS": str(tmp_path)})):
        assert "--binary is required for only_here" in got.stderr, got.stderr
    assert "invalid choice" in server("only_here").stderr


def test_an_outside_scenario_cannot_replace_one_of_ours(tmp_path):
    (tmp_path / "mine_scenarios.py").write_text(LOCAL % "call")
    got = server("call", "--scenarios", str(tmp_path))
    assert got.returncode != 0 and "call already exist" in got.stderr


def test_a_directory_with_no_scenarios_is_refused(tmp_path):
    got = server("call", "--scenarios", str(tmp_path))
    assert got.returncode != 0 and "no *_scenarios.py" in got.stderr
