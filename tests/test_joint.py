"""A joint check (issue #13 D8, B18/B19): one consumer command over every place's records and evidence, in the
verdict job. Its report is read like a suite's; a device whose place did not get far enough makes it
`unimplemented` (not run), a place with no record makes it `error`, never a silent pass. Fakes: the downloaded
records (written as legs and node chunks write them) and, in one test, the command; the others run a real one."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest
import yaml

from ciris_harness import joint as jt
from ciris_harness import resolve as r
from ciris_harness import run_spec
from ciris_harness import verdict as v

PY = sys.executable
CHECK = f"{PY} {Path(__file__).resolve().parent / 'fixtures' / 'check_links.py'} {{records}} {{work}}/r.json"
SPEC = {"harness_run": 1, "dial": "nat_pair", "devices": {"a": {"platform": "api"}, "b": {"platform": "api"}},
        "joint": {"links": {"cmd": CHECK, "format": "json", "report": "{work}/r.json", "needs": [a for a in "ab"]}}}


def records(tmp_path, a="pass", b="pass", logs=("direct link ESTABLISHED", "direct link ESTABLISHED"), only=None):
    root = tmp_path / "records"
    for d, verdict, log in (("a", a, logs[0]), ("b", b, logs[1])):
        if only and d not in only:
            continue
        rd = root / f"harness-records-mesh-{d}"
        (rd / f"mesh-node-{d}-logs").mkdir(parents=True)
        (rd / f"mesh-node-{d}.json").write_text(json.dumps({
            "command": "mesh", "verdict": verdict, "failure": None if verdict == "pass" else "barrier: error",
            "chunk": {"chunk": f"node-{d}"}, "rows": [{"name": "barrier", "verdict": verdict}],
            "suites": [{"suite": "meet", "verdict": verdict}]}), encoding="utf-8")
        (rd / f"mesh-node-{d}-logs" / "node.log").write_text(log, encoding="utf-8")
    return root


def run(tmp_path, spec=SPEC, **kw):
    recs = records(tmp_path, **kw)
    return jt.run_all(spec, recs, tmp_path / "evidence", tmp_path / "work", tmp_path, recs / "joint")[0]


def test_a_joint_check_reads_every_place_s_evidence_and_its_report(tmp_path):
    doc = run(tmp_path)
    assert doc["verdict"] == "pass" and doc["tests"][0]["name"] == "one link each side"
    assert json.loads((tmp_path / "records" / "joint" / "joint-links.json").read_text())["verdict"] == "pass"


def test_a_one_sided_link_fails_it(tmp_path):
    doc = run(tmp_path, logs=("direct link ESTABLISHED", "stays on the relay"))
    assert doc["verdict"] == "fail"


def test_a_device_that_did_not_get_there_makes_it_unimplemented_and_it_is_not_run(tmp_path):
    ran = []
    recs = records(tmp_path, b="error")
    doc = jt.run_one("links", SPEC["joint"]["links"], SPEC, recs, tmp_path, tmp_path / "w", tmp_path,
                     command=lambda *a: ran.append(a) or (0, ""))
    assert doc["verdict"] == "unimplemented" and "device b: its place ended error" in doc["failure"] and not ran


def test_a_device_whose_place_left_no_record_is_an_error(tmp_path):
    doc = run(tmp_path, only=("a",))
    assert doc["verdict"] == "error" and "device b: its place left no record" in doc["failure"]


def test_a_needed_row_is_checked_by_name(tmp_path):
    spec = {**SPEC, "joint": {"links": {**SPEC["joint"]["links"], "needs": {"a": "suite meet", "b": "nat"}}}}
    doc = run(tmp_path, spec=spec)
    assert doc["verdict"] == "unimplemented" and "device b: its record has no row 'nat'" in doc["failure"]


def test_a_command_that_writes_no_report_is_an_error(tmp_path):
    spec = {**SPEC, "joint": {"links": {**SPEC["joint"]["links"], "cmd": f"{PY} -c pass"}}}
    assert run(tmp_path, spec=spec)["verdict"] == "error"


@pytest.mark.parametrize("patch, want", [
    ({"needs": ["z"]}, "needs ['z']; the spec's devices are"),
    ({"format": "csv"}, "`format` is one of"),
    ({"format": "json", "report": None}, "reads a report; name it"),
    ({"timeout_minutes": 31}, "at most 30"),
    ({"colour": 1}, "unknown member(s) ['colour']"),
    ({"needs": "a"}, "`needs` lists the devices"),
])
def test_a_malformed_joint_check_is_refused_by_name(patch, want):
    j = {k: v_ for k, v_ in {**SPEC["joint"]["links"], **patch}.items() if v_ is not None}
    with pytest.raises(run_spec.SpecError, match=re.escape(want)):
        run_spec.validate({**SPEC, "joint": {"links": j}})


def test_resolve_names_the_planned_joint_checks_and_the_verdict_holds_them_to_it(tmp_path, monkeypatch):
    import subprocess
    import urllib.request
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(AssertionError("network")))
    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: (_ for _ in ()).throw(AssertionError("network")))
    (tmp_path / "runs").mkdir()
    (tmp_path / "ciris-harness.json").write_text(json.dumps({"harness": 2, "host": "CIRISAgent", "runs": "runs"}),
                                                 encoding="utf-8")
    (tmp_path / "runs" / "pair.yaml").write_text(yaml.safe_dump(SPEC), encoding="utf-8")
    out = r.resolve(r.inputs_from(json.dumps({"mode": "dial", "spec": "pair"})), tmp_path,
                    env={"GITHUB_SHA": "1" * 40, "HARNESS_RENDEZVOUS_SET": "true"},
                    reads=__import__("test_scene").READS, pins={"server": ("v0.6.7", "bbbb0067")})
    assert out["joint"] == ["links"]
    r.write_outputs(tmp_path / "o", out)
    assert 'joint=["links"]' in (tmp_path / "o").read_text(encoding="utf-8")
    recs = records(tmp_path / "x")
    got = v.merge(recs, {"resolve": "success", "mesh": "success"}, {"joint": '["links"]'})
    assert got["verdict"] == "error" and "(joint links): error (resolve planned the joint check links" in got["why"]


def test_the_verdict_job_runs_joint_checks_in_the_consumer_s_checkout_before_the_merge():
    wf = yaml.safe_load((Path(__file__).resolve().parents[1] / ".github" / "workflows" / "harness.yml").read_text())
    steps = wf["jobs"]["verdict"]["steps"]
    assert "actions/checkout@" in steps[0]["uses"] and steps[0]["if"] == "needs.resolve.outputs.joint != ''"
    assert steps[0]["with"]["persist-credentials"] is False
    j = next(i for i, s in enumerate(steps) if "ciris-harness joint" in str(s.get("run")))
    m = next(i for i, s in enumerate(steps) if "ciris-harness verdict" in str(s.get("run")))
    assert j < m and "always()" in steps[j]["if"] and "--planned \"joint=$PLAN_JOINT\"" in steps[m]["run"]
    assert any("harness-evidence-*" in str((s.get("with") or {}).get("pattern")) for s in steps)
    assert wf["jobs"]["verdict"]["timeout-minutes"] > steps[j]["timeout-minutes"] > jt.MAX_MINUTES
