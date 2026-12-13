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
        # the evidence: the suite's own files, secrets replaced by [redacted], counted in the record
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


# ── a lane cancelled or killed mid-suite: teardown scrubs its evidence before the upload ──────────────────────

SLOW = """
import os, sys, time
d = os.path.join(sys.argv[1], "evidence")
os.makedirs(d, exist_ok=True)
with open(os.path.join(d, "ep.log"), "w", encoding="utf-8") as fh:
    fh.write("started key=" + os.environ.get("OPENROUTER_API_KEY", "") + "\\n")
open(os.path.join(sys.argv[1], "ready"), "w").close()
time.sleep(600)
"""


def killed_mid_suite(consumer):
    """`ciris-harness mesh --kind suite` started for real, its suite writing a key into its evidence, then the
    harness SIGKILLed while the suite still runs (a runner's step cancelled, a harness that died)."""
    import os
    import signal
    import subprocess
    import time
    (consumer / "slow.py").write_text(SLOW, encoding="utf-8")
    (consumer / "runs" / "slow.yaml").write_text(
        "harness_run: 1\nrun: slow\ncomponents: {server: none, client: none}\nsuites:\n  m4:\n"
        f"    cmd: \"{sys.executable} slow.py {{work}}\"\n    report: \"{{work}}/report.json\"\n    format: json\n",
        encoding="utf-8")
    (e,) = r.resolve(r.inputs_from(json.dumps({"spec": "slow", "mode": "suite", "server": "none", "agent": "none"})),
                     consumer, env={}, pins={})["lanes"]
    work = consumer / "w"
    env = {"PATH": os.environ["PATH"], "OPENROUTER_API_KEY": SECRET, capped.DEADLINE_ENV: "5",
           "PYTHONPATH": os.pathsep.join(sys.path)}
    p = subprocess.Popen([sys.executable, "-m", "ciris_harness", "mesh", "--kind", "suite", "--chunk", json.dumps(e),
                          "--records", str(consumer / "records"), "--work", str(work)], cwd=consumer, env=env,
                         start_new_session=True)
    ready = work / "suites" / "m4" / "ready"
    deadline = time.monotonic() + 60
    while not ready.exists() and time.monotonic() < deadline:
        time.sleep(0.1)
    assert ready.exists(), "the suite never started"
    os.kill(p.pid, signal.SIGKILL)                       # the harness only; the suite's own group keeps running
    p.wait(10)
    ev = work / "suites" / "m4" / "evidence" / "ep.log"
    assert SECRET in ev.read_text(encoding="utf-8")      # planted: what an upload right now would carry
    return work, ev


def test_a_harness_killed_mid_suite_leaves_teardown_to_scrub_the_evidence(consumer):
    from ciris_harness import teardown as td
    work, ev = killed_mid_suite(consumer)
    out = td.teardown(work, grace=5, roots=[consumer], env={"OPENROUTER_API_KEY": SECRET})
    assert out["processes"] and out["processes"][0]["result"].startswith("SIGTERM")
    (row,) = out["evidence"]
    assert row["result"] == "scrubbed" and row["secrets_replaced"] == 1
    assert SECRET not in ev.read_text(encoding="utf-8") and "[redacted]" in ev.read_text(encoding="utf-8")


def test_teardown_without_the_suite_s_secrets_removes_unscrubbed_evidence(consumer):
    from ciris_harness import teardown as td
    work, ev = killed_mid_suite(consumer)
    out = td.teardown(work, grace=5, roots=[consumer], env={})
    (row,) = out["evidence"]
    assert row["result"].startswith("removed: never scrubbed, and teardown does not have ['OPENROUTER_API_KEY']")
    assert not ev.parent.exists()


def test_symlinks_and_special_files_are_removed_from_evidence_before_upload(tmp_path):
    """upload-artifact follows a link out of the directory, and the scrub reads only files in it: a link to a file
    with a key in it, or to a whole directory, would upload unscrubbed. Each is removed and named."""
    import os
    from ciris_harness import teardown as td
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keys.txt").write_text(f"key={SECRET}\n", encoding="utf-8")
    ev = tmp_path / "suites" / "m4" / "evidence"
    (ev / "ep").mkdir(parents=True)
    (ev / "ep" / "a.log").write_text(f"a {SECRET}\n", encoding="utf-8")
    os.symlink(outside / "keys.txt", ev / "ep" / "link.log")
    os.symlink(outside, ev / "dirlink")
    os.mkfifo(ev / "pipe")
    got = td.scrub_evidence(ev, [SECRET])
    assert got["removed"] == ["dirlink", "ep/link.log", "pipe"] and got["files"] == 1 and got["secrets_replaced"] == 1
    assert sorted(p.relative_to(ev).as_posix() for p in ev.rglob("*")) == sorted([td.MARKER, "ep", "ep/a.log"])
    assert (outside / "keys.txt").read_text(encoding="utf-8") == f"key={SECRET}\n"     # never touched outside
    # the evidence directory itself a link: removed, nothing of it uploaded
    ev2 = tmp_path / "suites" / "m5" / "evidence"
    ev2.parent.mkdir(parents=True)
    os.symlink(outside, ev2)
    assert td.scrub_evidence(ev2, [SECRET])["removed"] == [str(ev2)] and not ev2.exists() and outside.is_dir()


TTL_SCRIPT = """
import json, os, sys
names = json.load(open(sys.argv[1], encoding="utf-8"))
json.dump({"tests": [{"name": n, "status": "pass", "why": os.environ.get("CIRIS_NODE_IDENTITY_TTL_S", "")}
                     for n in names]}, open(os.path.join(sys.argv[2], "report.json"), "w", encoding="utf-8"))
"""


@pytest.mark.parametrize("job_ttl", [None, "21000"])
def test_a_lane_exports_the_identity_ttl_of_its_cap_to_the_suite_and_names_it(consumer, job_ttl):
    """Case (c): the agents' nodes dial the canonical, so they carry an identity that lapses: derived from the
    lane's minutes as MeshClock derives it for a mesh (the job's value, from resolve, is kept when it is set)."""
    (consumer / "m4.py").write_text(TTL_SCRIPT, encoding="utf-8")
    e = lane_entries(consumer, 2)[0]
    clock = capped.MeshClock(capped.clamp(330, no_node=True))
    out = mesh.native_provider(e, clock, consumer / "w", root=consumer,
                               env={"PATH": "/usr/bin:/bin", **({capped.IDENTITY_TTL_ENV: job_ttl} if job_ttl else {})},
                               installer=lambda *a, **k: {})
    assert out["verdict"] == "pass", out.get("failure")
    (s,) = out["suites"]
    want = int(job_ttl) if job_ttl else capped.identity_ttl_s(330)
    assert abs(s["identity_ttl_s"] - want) <= 2                     # derived when the suite starts
    assert {t["why"] for t in s["tests"]} == {str(s["identity_ttl_s"])}
    assert want >= (330 + capped.TEARDOWN_MINUTES) * 60
