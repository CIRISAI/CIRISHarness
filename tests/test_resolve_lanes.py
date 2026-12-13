"""H13 in `resolve`: a suite run that starts no node (mode suite, server none, no topology as INPUTS) holds no mesh,
takes the 330-minute cap and emits one lane per runner; a run that took that group and whose plan would start a node
is refused by name; a spec-only `server: none` stays a mesh run; `lanes` other than 1 elsewhere, and `pool:`, are
unimplemented; the cases file is read and refused at resolve. Each refusal planted red."""

from __future__ import annotations

import json
import subprocess
import urllib.request

import pytest

from ciris_harness import capped
from ciris_harness import components as c
from ciris_harness import lanes as ln
from ciris_harness import resolve as r

READS = c.Reads(tags=lambda repo: [("v0.6.7", "bbbb0067")], is_release=lambda repo, t: t == "v0.6.7",
                latest=lambda repo: "v0.6.7", commit=lambda repo, ref: "f" * 40, pypi=lambda n, v: None,
                fetch=lambda u: b"")
PINS = {"server": ("v0.6.7", "bbbb0067")}
NO_NODE = {"mode": "suite", "server": "none", "topology": "", "agent": "none"}


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("a test reached the network")
    monkeypatch.setattr(urllib.request, "urlopen", refuse)
    monkeypatch.setattr(subprocess, "run", refuse)


def cases_doc(n):
    return [{"name": f"ep-{i:03d}", "weight": 1 + (i % 4)} for i in range(n)]


@pytest.fixture()
def consumer(tmp_path):
    (tmp_path / "runs").mkdir()
    (tmp_path / "harness").mkdir()
    (tmp_path / "ciris-harness.json").write_text(json.dumps({"harness": 2, "host": "RATCHET", "runs": "runs"}),
                                                 encoding="utf-8")
    (tmp_path / "harness" / "m4-cases.json").write_text(json.dumps(cases_doc(12)), encoding="utf-8")
    spec(tmp_path, "m4", "")
    return tmp_path


def spec(root, name, extra, cases="harness/m4-cases.json", fmt="json"):
    (root / "runs" / f"{name}.yaml").write_text(
        f"harness_run: 1\nrun: {name}\nduration_minutes: 200\ncomponents: {{server: none, client: none}}\n{extra}"
        "suites:\n  m4:\n"
        f"    cmd: \"python3 -m m4 --slice {{slice}} --lane {{lane}} --of {{lanes}} --model {{model}} --work {{work}}\"\n"
        f"    report: \"{{work}}/report.json\"\n    format: {fmt}\n"
        + (f"    cases: {cases}\n" if cases else ""), encoding="utf-8")


def go(consumer, **inputs):
    return r.resolve(r.inputs_from(json.dumps(inputs)), consumer, env={"GITHUB_SHA": "1" * 40}, reads=READS,
                     pins=PINS)


def test_a_no_node_suite_run_holds_no_mesh_and_emits_one_entry_per_lane(consumer):
    out = go(consumer, spec="m4", lanes="5", **NO_NODE)
    assert out["no_node"] is True and out["mesh"] == [] and out["platform"] == []
    assert [e["chunk"] for e in out["lanes"]] == [f"lane-{n}" for n in range(1, 6)]
    assert {(e["lanes"], e["no_node"], e["mode"]) for e in out["lanes"]} == {(5, True, "suite")}
    assert (out["minutes"], out["cap"]["cap"], out["cap"]["job_timeout_min"]) == (200, 330, 360)   # not clamped to 60
    assert out["unimplemented"] == []
    assert out["components"]["server"]["status"] == c.UNUSED and out["components"]["edge"]["status"] == c.UNUSED
    # the deal: every case once, in the record and in the lanes' slices, which agree
    d = out["deal"]["m4"]
    assert d["count"] == 12 and len(d["lanes"]) == 5 and d["defaulted"] == []
    dealt = [n for e in out["lanes"] for n in e["slices"]["m4"]["names"]]
    assert sorted(dealt) == sorted(x["name"] for x in cases_doc(12))
    assert [e["slices"]["m4"]["names"] for e in out["lanes"]] == [x["names"] for x in d["lanes"]]
    assert all(e["slices"]["m4"]["cases_sha256"] == d["cases_sha256"] for e in out["lanes"])
    assert "a suite run that starts no node" in r.summary(out) and "suite m4: 12 cases" in r.summary(out)
    assert out == go(consumer, spec="m4", lanes="5", **NO_NODE)                  # deterministic


def test_a_no_node_run_above_330_is_clamped_and_a_mesh_run_still_to_60(consumer):
    out = go(consumer, spec="m4", duration_minutes=400, **NO_NODE)
    assert (out["minutes"], out["cap"]["clamped"]) == (330, True)
    assert len(out["lanes"]) == 1 and out["mesh"] == []                       # lanes: 1 is still the suite job
    assert capped.SUITE_CAP_MINUTES == 330


def test_lanes_above_32_are_refused_by_name(consumer):
    with pytest.raises(r.ResolveFailure, match="input `lanes` is at most 32, not 33"):
        go(consumer, spec="m4", lanes="33", **NO_NODE)


def test_more_lanes_than_cases_is_refused_at_resolve_naming_how_many_would_be_used(consumer):
    with pytest.raises(r.ResolveFailure, match="13 lanes for 12 cases would leave a lane empty; at most 12 lanes"):
        go(consumer, spec="m4", lanes="13", **NO_NODE)


@pytest.mark.parametrize("doc, want", [
    ([{"name": "a"}, {"name": "a"}], "the name 'a' is given twice"),
    ([{"name": "a", "weight": 0}], "`weight` is a number above 0"),
    ({"a": 1}, "a non-empty JSON list"),
])
def test_bad_cases_files_are_refused_at_resolve(consumer, doc, want):
    (consumer / "harness" / "m4-cases.json").write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(r.ResolveFailure, match=want):
        go(consumer, spec="m4", **NO_NODE)


def test_a_cases_suite_whose_report_lists_no_passing_test_is_refused(consumer):
    spec(consumer, "nat", "", fmt="native")
    with pytest.raises(r.ResolveFailure, match="format native does not"):
        go(consumer, spec="nat", **NO_NODE)


def test_defaulted_weights_are_in_the_resolve_record(consumer):
    (consumer / "harness" / "m4-cases.json").write_text('[{"name": "a"}, {"name": "b", "weight": 3}]',
                                                        encoding="utf-8")
    out = go(consumer, spec="m4", lanes="2", **NO_NODE)
    assert out["deal"]["m4"]["defaulted"] == ["a"]
    assert r.record(out, None, {})["resolved"]["deal"]["m4"]["lanes"][0]["names"] == ["b"]


@pytest.mark.parametrize("extra, inputs, want", [
    ("", {"platforms": "linux"}, "platforms 'linux'"),
    ("topology: pair\n", {}, "the spec names a topology"),
    ("schedule: [{at: t+1m, op: kill, node: bob}]\n", {}, "the spec has a schedule"),
    ("", {"faults": "flap:b@10"}, "faults are asked for"),
])
def test_a_run_that_took_the_no_node_group_and_would_start_a_node_is_refused(consumer, extra, inputs, want):
    spec(consumer, "starts", extra)
    with pytest.raises(r.ResolveFailure, match=f"took a concurrency group of its own.*{want}"):
        go(consumer, spec="starts", **{**NO_NODE, **inputs})


def test_a_spec_that_names_a_server_under_a_no_node_input_is_refused(consumer):
    (consumer / "runs" / "srv.yaml").write_text(
        "harness_run: 1\nrun: srv\ncomponents: {server: v0.6.7}\n"
        "suites: {m4: {cmd: x, report: r.json, format: json}}\n", encoding="utf-8")
    with pytest.raises(r.ResolveFailure, match="the spec's components.server is 'v0.6.7'"):
        go(consumer, spec="srv", **NO_NODE)


def test_a_spec_only_server_none_stays_a_mesh_run_on_one_runner_with_the_mesh_cap(consumer):
    """The input is left at `pin`, so the workflow put the run in the repository's mesh group: it runs as a mesh run,
    one chunk, the mesh cap of 60, and lanes other than 1 are unimplemented. Safe, just slower."""
    out = go(consumer, spec="m4", mode="suite", agent="none")
    assert r.no_node_inputs(r.inputs_from(json.dumps({"spec": "m4", "mode": "suite"}))) is False
    assert out["no_node"] is False and out["lanes"] == [] and len(out["mesh"]) == 1
    assert (out["minutes"], out["cap"]["cap"]) == (60, 60)
    assert out["components"]["server"]["status"] == c.UNUSED            # `none` from the spec: not used
    assert out["mesh"][0]["slices"]["m4"]["names"] == out["deal"]["m4"]["lanes"][0]["names"]
    assert sorted(out["mesh"][0]["slices"]["m4"]["names"]) == sorted(x["name"] for x in cases_doc(12))
    out = go(consumer, spec="m4", mode="suite", agent="none", lanes="5")
    assert out["mesh"] and out["lanes"] == [] and len(out["deal"]["m4"]["lanes"]) == 1
    assert any(u.startswith("lanes='5': unimplemented (lanes run in parallel only for a suite run that starts no "
                            "node") for u in out["unimplemented"])


def test_lanes_on_a_mesh_run_and_the_pool_anywhere_are_unimplemented_by_name(consumer):
    (consumer / "runs" / "mesh.yaml").write_text(
        "harness_run: 1\nrun: mesh\ncomponents: {server: v0.6.7}\n"
        "suites: {native: {cmd: x, report: r.json, format: native}}\n", encoding="utf-8")
    out = go(consumer, spec="mesh", mode="suite", lanes="4")
    assert any("lanes='4': unimplemented" in u for u in out["unimplemented"]) and out["lanes"] == []
    for inputs in ({"spec": "mesh", "mode": "suite"}, {"spec": "m4", **NO_NODE}):
        out = go(consumer, lanes="pool:4", **inputs)
        assert "lanes='pool:4': unimplemented (H13b (claim pool; needs a write token))" in out["unimplemented"]
    assert len(go(consumer, spec="m4", lanes="pool:4", **NO_NODE)["lanes"]) == 1


def test_the_no_node_condition_is_the_workflow_s_own(consumer):
    i = lambda **k: r.inputs_from(json.dumps(k))                           # noqa: E731
    assert r.own_group_inputs(i(mode="suite", server="none"))
    assert r.own_group_inputs(i(mode="suite", server="NONE"))               # GitHub's == ignores case
    assert not r.own_group_inputs(i(mode="suite", server="none", topology="pair"))
    assert not r.own_group_inputs(i(mode="run", server="none"))
    assert not r.own_group_inputs(i(mode="suite"))
    assert not r.own_group_inputs(i(mode="suite", server="none", reach="canonical"))   # case (c): the mesh group


def test_the_outputs_carry_the_lane_plan(consumer, tmp_path):
    out = go(consumer, spec="m4", lanes="3", **NO_NODE)
    gh = tmp_path / "gh.txt"
    r.write_outputs(gh, out)
    lines = dict(x.split("=", 1) for x in gh.read_text(encoding="utf-8").splitlines())
    assert json.loads(lines["lanes"]) == out["lanes"] and lines["mesh"] == "[]"
    out = go(consumer, spec="m4", mode="suite", agent="none")
    gh.write_text("", encoding="utf-8")
    r.write_outputs(gh, out)
    assert dict(x.split("=", 1) for x in gh.read_text(encoding="utf-8").splitlines())["lanes"] == "[]"
    assert ln.MAX_LANES == 32


def test_a_spec_only_server_none_with_platform_legs_is_refused_by_name(consumer):
    """A leg starts the app against the run's server: with the server dropped as unused it would run with no server
    version at all. With legs, `server: none` is refused; without them it is not used."""
    with pytest.raises(r.ResolveFailure, match="server none with platform legs"):
        go(consumer, spec="m4", mode="suite", agent="none", platforms="linux")


def test_a_lane_plan_over_64_kb_of_json_is_refused_by_name(consumer):
    """GitHub caps a job's outputs at 1 MB, and the verdict's command line carries the plan again (`--planned`)."""
    (consumer / "harness" / "m4-cases.json").write_text(
        json.dumps([{"name": f"episode-{i:05d}-" + "x" * 40} for i in range(1500)]), encoding="utf-8")
    with pytest.raises(r.ResolveFailure, match=r"the lane plan is \d+ bytes of JSON, over the 65536"):
        go(consumer, spec="m4", lanes="4", **NO_NODE)
    with pytest.raises(r.ResolveFailure, match=r"the mesh plan is \d+ bytes of JSON, over the 65536"):
        go(consumer, spec="m4", mode="suite", agent="none")
    (consumer / "harness" / "m4-cases.json").write_text(json.dumps(cases_doc(158)), encoding="utf-8")
    assert len(go(consumer, spec="m4", lanes="4", **NO_NODE)["lanes"]) == 4
