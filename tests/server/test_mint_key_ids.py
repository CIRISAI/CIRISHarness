"""`--mint-key-ids`: every node gets a key label of its own, and every CLI call on its home names it.

Without it a node takes the server's default label, the one a real install on the same machine takes. What is
pinned: the label is minted per node and per run; the serve command and the claim's two CLI calls carry it; a home
with an AI is refused by name; and without the option nothing changes."""

from __future__ import annotations

import json
import os
import stat
import sys
from pathlib import Path

import pytest

from ciris_harness.server.mesh import Mesh, MeshError, mint_key_id

#: A stand-in for `ciris-server`'s CLI: it appends the arguments it was run with to a file, and prints what the
#: real one prints for `claim`.
FAKE_BINARY = '''#!{python}
import json, sys
with open({calls!r}, "a") as f:
    f.write(json.dumps(sys.argv[1:]) + "\\n")
if sys.argv[1] == "claim":
    print(json.dumps({{"access_token": "a-session", "role": "owner"}}))
'''


def test_a_label_is_minted_per_node_and_per_run():
    a, b = mint_key_id("alice"), mint_key_id("alice")
    assert a != b and a.startswith("ciris-harness-alice-") and len(a) == len("ciris-harness-alice-") + 8
    assert "bootstrap" not in a


def test_a_minted_mesh_starts_and_claims_every_node_under_its_own_label(tmp_path, monkeypatch):
    calls = tmp_path / "calls.jsonl"
    binary = tmp_path / "ciris-server"
    binary.write_text(FAKE_BINARY.format(python=sys.executable, calls=str(calls)))
    binary.chmod(binary.stat().st_mode | stat.S_IXUSR)
    mesh = Mesh(binary, tmp_path / "w", mint_key_ids=True)
    n = mesh.add("alice", start=False)
    o = mesh.add("bob", start=False)
    assert n.own_key and n.key_id.startswith("ciris-harness-alice-") and o.key_id.startswith("ciris-harness-bob-")
    assert n.command()[n.command().index("--key-id") + 1] == n.key_id and "--bootstrap" in n.command()
    # the claim, with the node's HTTP answers faked: both CLI calls name the label
    monkeypatch.setattr(type(n), "node_code", lambda self: {"code": "CODE", "key_id": "k"})
    monkeypatch.setattr(type(n), "setup_status", lambda self: {"claim_pin_file": str(tmp_path / "pin")})
    monkeypatch.setattr(type(n), "whoami", lambda self: "person")
    n.home.mkdir(parents=True)
    n.claim()
    ran = [json.loads(line) for line in calls.read_text().splitlines()]
    assert [c[0] for c in ran] == ["identity", "claim"]
    for c in ran:
        assert c[c.index("--key-id") + 1] == n.key_id, c
    # the planted defect: the same claim on a mesh that mints nothing names no label, so the server picks its own
    calls.unlink()
    plain = Mesh(binary, tmp_path / "p").add("alice", start=False)
    plain.home.mkdir(parents=True)
    plain.claim()
    assert plain.key_id == "" and "--key-id" not in plain.command()
    assert all("--key-id" not in json.loads(line) for line in calls.read_text().splitlines())


def test_a_label_given_by_a_stage_is_not_taken_for_a_minted_one(tmp_path):
    """`home_gains_ai` hands a home over under the agent's label for the serve command only."""
    n = Mesh(Path(sys.executable), tmp_path / "w").add("alice", start=False)
    n.key_id = "the-agents-label"
    assert "--key-id" in n.command() and n.key_args() == []


def test_a_home_with_an_ai_is_refused_by_name(tmp_path):
    mesh = Mesh(Path(sys.executable), tmp_path / "w", mint_key_ids=True)
    with pytest.raises(MeshError, match="alice: a home with an AI takes the agent's key label"):
        mesh.add("alice", fold=True, start=False)


def test_the_option_reaches_the_mesh_from_the_command_line(tmp_path):
    import subprocess
    root = Path(__file__).resolve().parents[2]
    (tmp_path / "seen_scenarios.py").write_text(
        "def stage_seen(ctx):\n"
        "    n = ctx.mesh.add('alice', start=False)\n"
        "    ctx.step('seen', minted=ctx.mesh.mint_key_ids, label=n.key_id, own=n.own_key)\n"
        "STAGES = {'seen': stage_seen}\nSCENARIOS = {'seen_keys': ('pair-direct', ['seen'])}\nPLANS = {}\n")
    for flags, want in ((["--mint-key-ids"], True), ([], False)):
        got = subprocess.run([sys.executable, "-m", "ciris_harness", "server", "seen_keys", "--scenarios", str(tmp_path),
                              "--binary", sys.executable, "--work", str(tmp_path / "w"), *flags],
                             env={**os.environ, "PYTHONPATH": str(root / "src")}, capture_output=True, text=True, timeout=120)
        assert got.returncode == 0, got.stdout + got.stderr
        step = json.loads((tmp_path / "w" / "report.json").read_text())["steps"][0]
        assert (step["minted"], step["own"], step["label"].startswith("ciris-harness-alice-")) == (want, want, want)
