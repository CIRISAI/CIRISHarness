"""H13 case (c): a network no-node suite. Mode suite, `server: none`, no topology and `reach: canonical`, all as
INPUTS: the episodes' agents are nodes that dial the canonical, and the run starts no node of its own. It takes the
repository's mesh group (one at a time), the no-node cap of 330 and the lane job, and must declare `nodes_at_once`,
which the summary puts first. A private no-node suite (case a) keeps a group of its own and must stay private.
resolve recomputes the group condition both ways and refuses a mismatch. Each refusal planted red."""

from __future__ import annotations

import json
import subprocess
import urllib.request

import pytest

from ciris_harness import capped
from ciris_harness import components as c
from ciris_harness import resolve as r

READS = c.Reads(tags=lambda repo: [("v0.6.7", "bbbb0067")], is_release=lambda repo, t: t == "v0.6.7",
                latest=lambda repo: "v0.6.7", commit=lambda repo, ref: "f" * 40, pypi=lambda n, v: None,
                fetch=lambda u: b"")
PINS = {"server": ("v0.6.7", "bbbb0067")}
PRIVATE = {"mode": "suite", "server": "none", "topology": "", "agent": "none"}
NETWORK = {**PRIVATE, "reach": "canonical"}


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("a test reached the network")
    monkeypatch.setattr(urllib.request, "urlopen", refuse)
    monkeypatch.setattr(subprocess, "run", refuse)


def spec(root, name, extra=""):
    (root / "runs" / f"{name}.yaml").write_text(
        f"harness_run: 1\nrun: {name}\nduration_minutes: 200\ncomponents: {{server: none, client: none}}\n{extra}"
        "suites:\n  m4:\n    cmd: \"python3 -m m4 --slice {slice} --lane {lane} --of {lanes} --work {work}\"\n"
        "    report: \"{work}/report.json\"\n    format: json\n    cases: harness/m4-cases.json\n", encoding="utf-8")


@pytest.fixture()
def consumer(tmp_path):
    (tmp_path / "runs").mkdir()
    (tmp_path / "harness").mkdir()
    (tmp_path / "ciris-harness.json").write_text(json.dumps({"harness": 2, "host": "RATCHET", "runs": "runs"}),
                                                 encoding="utf-8")
    (tmp_path / "harness" / "m4-cases.json").write_text(
        json.dumps([{"name": f"ep-{i:03d}", "weight": 1 + i % 4} for i in range(40)]), encoding="utf-8")
    spec(tmp_path, "net", "nodes_at_once: 20\n")
    spec(tmp_path, "priv")
    return tmp_path


def go(consumer, **inputs):
    return r.resolve(r.inputs_from(json.dumps(inputs)), consumer, env={"GITHUB_SHA": "1" * 40}, reads=READS,
                     pins=PINS)


def i(**k):
    return r.inputs_from(json.dumps(k))


# ── the group, from the inputs alone ─────────────────────────────────────────

def test_the_group_condition_is_the_workflow_s_own_both_ways():
    assert r.own_group_inputs(i(**PRIVATE)) and not r.own_group_inputs(i(**NETWORK))
    assert not r.own_group_inputs(i(**{**NETWORK, "reach": "CANONICAL"}))          # GitHub's != ignores case
    assert r.own_group_inputs(i(**{**PRIVATE, "reach": "local"}))
    assert r.no_node_inputs(i(**PRIVATE)) and r.no_node_inputs(i(**NETWORK))


def test_a_network_suite_holds_the_mesh_group_and_runs_lanes_under_the_no_node_cap(consumer):
    out = go(consumer, spec="net", lanes="4", duration_minutes=400, **NETWORK)
    assert out["no_node"] is True and out["network"] is True and out["group"] == "mesh"
    assert out["mesh"] == [] and len(out["lanes"]) == 4 and out["reach"] == "canonical"
    assert (out["minutes"], out["cap"]["cap"], out["cap"]["job_timeout_min"]) == (330, 330, 360)
    assert out["ttl_s"] == capped.identity_ttl_s(330) == (330 + 15 + 10) * 60
    assert out["nodes_at_once"] == 20


def test_a_private_no_node_suite_keeps_a_group_of_its_own(consumer):
    out = go(consumer, spec="priv", lanes="4", **PRIVATE)
    assert out["no_node"] is True and out["network"] is False and out["group"] == "own"
    assert out["reach"] == "local"


@pytest.mark.parametrize("extra, want", [
    ("reach: canonical\n", "a no-node suite's nodes must stay private"),
    ("reach: someprovider\n", "a no-node suite's nodes must stay private"),
])
def test_a_run_in_a_group_of_its_own_whose_plan_reaches_the_network_is_refused(consumer, extra, want):
    """The spec reached the network while the inputs took a group of the run's own: refused, never run outside the
    mesh group."""
    spec(consumer, "sneaky", extra + "nodes_at_once: 3\n")
    with pytest.raises(r.ResolveFailure, match=want):
        go(consumer, spec="sneaky", **PRIVATE)


def test_a_run_in_the_mesh_group_whose_spec_says_another_reach_is_refused(consumer):
    spec(consumer, "local", "reach: local\nnodes_at_once: 3\n")
    with pytest.raises(r.ResolveFailure, match="the spec's reach 'local' is not the input's 'canonical'"):
        go(consumer, spec="local", **NETWORK)


def test_a_network_suite_that_would_start_a_node_of_its_own_is_refused(consumer):
    spec(consumer, "topo", "topology: pair\nnodes_at_once: 3\n")
    with pytest.raises(r.ResolveFailure, match="the spec names a topology"):
        go(consumer, spec="topo", **NETWORK)


# ── nodes_at_once, first in the summary ──────────────────────────────────────

def test_a_network_suite_without_nodes_at_once_is_refused_by_name(consumer):
    with pytest.raises(r.ResolveFailure, match="`nodes_at_once`"):
        go(consumer, spec="priv", **NETWORK)


@pytest.mark.parametrize("bad", ["0", "-2", "2.5", "true", "'20'"])
def test_nodes_at_once_is_a_positive_whole_number(consumer, bad):
    spec(consumer, "bad", f"nodes_at_once: {bad}\n")
    with pytest.raises(Exception, match="nodes_at_once"):
        go(consumer, spec="bad", **NETWORK)


def test_the_summary_says_the_load_first(consumer):
    out = go(consumer, spec="net", lanes="4", **NETWORK)
    lines = r.summary(out).splitlines()
    assert lines[2] == "- this run puts up to 20 nodes on the canonical for up to 200 minutes from 4 runners"
    assert "puts up to" not in r.summary(go(consumer, spec="priv", **PRIVATE))


# ── the mesh cap is unchanged ────────────────────────────────────────────────

def test_a_node_starting_mesh_run_keeps_the_60_cap_and_cannot_reach_330(consumer):
    (consumer / "runs" / "mesh.yaml").write_text(
        "harness_run: 1\nrun: mesh\ncomponents: {server: v0.6.7}\n"
        "suites: {native: {cmd: x, report: r.json, format: native}}\n", encoding="utf-8")
    for inputs in ({"mode": "suite"}, {"mode": "suite", "reach": "canonical"},
                   {"mode": "suite", "server": "v0.6.7", "reach": "canonical"}):
        out = go(consumer, spec="mesh", duration_minutes=330, **inputs)
        assert (out["minutes"], out["cap"]["cap"], out["no_node"]) == (60, 60, False), inputs
    assert capped.clamp(330).minutes == 60
