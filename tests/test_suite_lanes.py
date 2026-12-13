"""H13 in the lanes themselves: a lane runs its suites with `{lane}`, `{lanes}` and `{slice}` (the slice file is the
bytes resolve dealt), its record says which lane it is, a cases file that changed since resolve stops the suite, the
suite's `{work}/evidence/` has secrets replaced and is never copied beside the record, and `--kind suite` refuses a
chunk that is not a lane. Each refusal planted red."""

from __future__ import annotations

import json
import sys

import pytest

from ciris_harness import capped
from ciris_harness import install as inst
from ciris_harness import lanes as ln
from ciris_harness import mesh
from ciris_harness import resolve as r

SECRET = "sk-or-v1-planted-0123456789"
SCRIPT = """
import json, os, sys
names = json.load(open(sys.argv[1], encoding="utf-8"))
work, lane, lanes = sys.argv[2], sys.argv[3], sys.argv[4]
os.makedirs(os.path.join(work, "evidence", "ep"), exist_ok=True)
for n in names:
    with open(os.path.join(work, "evidence", "ep", n + ".log"), "w", encoding="utf-8") as fh:
        fh.write(f"lane {lane} of {lanes}: {n} key=" + os.environ.get("OPENROUTER_API_KEY", "") + "\\n")
skip = os.environ.get("SKIP_ONE") == "1"
json.dump({"tests": [{"name": n, "status": "skipped" if skip and i == 0 else "pass"} for i, n in enumerate(names)]},
          open(os.path.join(work, "report.json"), "w", encoding="utf-8"))
"""


@pytest.fixture()
def consumer(tmp_path):
    (tmp_path / "runs").mkdir()
    (tmp_path / "harness").mkdir()
    (tmp_path / "ciris-harness.json").write_text(json.dumps({"harness": 2, "host": "RATCHET", "runs": "runs"}),
                                                 encoding="utf-8")
    (tmp_path / "harness" / "m4-cases.json").write_text(
        json.dumps([{"name": f"ep-{i}", "weight": 1 + i % 3} for i in range(7)]), encoding="utf-8")
    (tmp_path / "m4.py").write_text(SCRIPT, encoding="utf-8")
    (tmp_path / "runs" / "m4.yaml").write_text(
        "harness_run: 1\nrun: m4\ncomponents: {server: none, client: none}\nsuites:\n  m4:\n"
        f"    cmd: \"{sys.executable} m4.py {{slice}} {{work}} {{lane}} {{lanes}}\"\n"
        "    report: \"{work}/report.json\"\n    format: json\n    cases: harness/m4-cases.json\n", encoding="utf-8")
    return tmp_path


def lane_entries(consumer, n):
    out = r.resolve(r.inputs_from(json.dumps({"spec": "m4", "mode": "suite", "server": "none", "agent": "none",
                                              "lanes": str(n)})), consumer, env={}, pins={})
    return out["lanes"]


def run_lane(consumer, entry, env=None):
    return mesh.native_provider(entry, capped.MeshClock(capped.clamp(5, no_node=True)), consumer / "w" / entry["chunk"],
                                root=consumer, env={"PATH": "/usr/bin:/bin", "OPENROUTER_API_KEY": SECRET,
                                                    **(env or {})},
                                installer=lambda *a, **k: {"agent": inst.Installed("agent", "unused", "", "")})


def test_each_lane_runs_its_slice_and_the_lanes_together_are_complete(consumer):
    entries = lane_entries(consumer, 3)
    docs = {}
    for e in entries:
        out = run_lane(consumer, e)
        assert out["verdict"] == "pass", out.get("failure")
        (s,) = out["suites"]
        assert [t["name"] for t in s["tests"]] == e["slices"]["m4"]["names"]
        assert s["slice"]["sha256"] == e["slices"]["m4"]["sha256"] == ln.slice_sha256(e["slices"]["m4"]["names"])
        sw = consumer / "w" / e["chunk"] / "suites" / "m4"
        assert (sw / ln.SLICE_FILE).read_bytes() == ln.slice_bytes(e["slices"]["m4"]["names"])
        assert out["lane"]["lane"] == e["lane"] and out["lane"]["lanes"] == 3
        assert out["lane"]["slices"]["m4"]["cases_sha256"] == e["slices"]["m4"]["cases_sha256"]
        # the evidence: the suite's own files, secrets replaced byte for byte, counted in the record
        logs = sorted((sw / "evidence" / "ep").iterdir())
        assert len(logs) == len(e["slices"]["m4"]["names"])
        assert all(SECRET not in p.read_text(encoding="utf-8") and "[redacted]" in p.read_text(encoding="utf-8")
                   for p in logs)
        assert s["evidence"]["files"] == len(logs) and s["evidence"]["secrets_replaced"] == len(logs)
        assert f"lane {e['lane']} of 3" in logs[0].read_text(encoding="utf-8")
        # ... and never among the logs that go beside the record
        assert not any("evidence__ep" in p.name for p in (consumer / "w" / e["chunk"] / "evidence").iterdir())
        assert SECRET not in json.dumps(out)
        docs[e["chunk"]] = {"command": "suite", "chunk": e, **out}
    assert ln.completeness(entries, docs) == [{"file": "(cases m4)", "command": "cases", "verdict": "pass",
                                               "why": ""}]


def test_a_skipped_case_makes_the_lane_unimplemented_never_a_pass(consumer):
    e = lane_entries(consumer, 2)[0]
    out = run_lane(consumer, e, {"SKIP_ONE": "1"})
    assert out["verdict"] == "unimplemented"


def test_a_cases_file_changed_since_resolve_stops_the_suite_by_name(consumer):
    e = lane_entries(consumer, 2)[0]
    (consumer / "harness" / "m4-cases.json").write_text('[{"name": "other"}]', encoding="utf-8")
    out = run_lane(consumer, e)
    assert out["verdict"] == "error" and "not the" in out["suites"][0]["why"] and "resolve dealt" in out["suites"][0]["why"]


def test_a_mesh_chunk_without_lanes_fills_lane_1_of_1_and_no_slice(tmp_path):
    (tmp_path / "w.py").write_text("import json,sys\njson.dump({'tests':[{'name':sys.argv[1]+'/'+sys.argv[2],"
                                   "'status':'pass'}]}, open(sys.argv[3],'w'))\n", encoding="utf-8")
    (tmp_path / "spec.yaml").write_text(
        "harness_run: 1\nrun: x\nsuites:\n  s:\n"
        f"    cmd: \"{sys.executable} w.py {{lane}} {{lanes}} {{work}}/r.json\"\n    report: \"{{work}}/r.json\"\n"
        "    format: json\n", encoding="utf-8")
    out = mesh.native_provider({"mode": "suite", "spec": "spec.yaml"}, capped.MeshClock(capped.clamp(5)),
                               tmp_path / "w", root=tmp_path, env={"PATH": "/usr/bin:/bin"},
                               installer=lambda *a, **k: {})
    assert out["verdict"] == "pass" and out["suites"][0]["tests"][0]["name"] == "1/1" and "lane" not in out


def test_the_suite_kind_runs_only_a_lane_and_writes_a_suite_record_with_no_logs_beside_it(consumer, monkeypatch):
    e = lane_entries(consumer, 2)[1]
    monkeypatch.chdir(consumer)
    monkeypatch.setenv(capped.DEADLINE_ENV, "200")
    monkeypatch.setattr(mesh, "BUILTIN", {**mesh.BUILTIN, "suite": lambda chunk, clock, work: run_lane(consumer, chunk)
                                          | {"cap_seen": clock.cap.minutes}})
    rec = consumer / "records"
    assert mesh.main(["--kind", "suite", "--chunk", json.dumps(e), "--records", str(rec),
                      "--work", str(consumer / "w" / "x"), "--summary", str(consumer / "sum.md")]) == 0
    doc = json.loads((rec / "suite-lane-2.json").read_text(encoding="utf-8"))
    assert doc["command"] == "suite" and doc["verdict"] == "pass" and doc["cap_seen"] == 200   # not clamped to 60
    assert doc["mesh"]["cap"] == 330
    assert sorted(p.name for p in rec.iterdir()) == ["suite-lane-2.json"]       # no logs, no evidence in records
    # planted: a chunk that is not a lane is refused by name
    assert mesh.main(["--kind", "suite", "--chunk", json.dumps({"mode": "suite", "spec": "runs/m4.yaml"}),
                      "--records", str(rec), "--work", str(consumer / "w" / "y")]) == 1
    bad = json.loads((rec / "suite-all.json").read_text(encoding="utf-8"))
    assert bad["verdict"] == "error" and "runs one lane of a suite run that starts no node" in bad["failure"]
