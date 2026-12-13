"""H13 at the merge: every lane resolve planned has a record or is an `error` by name; a `suite` job that failed or
was cancelled with no red record is an error; for a suite with `cases`, missing, duplicate and extra names are each an
error by name and a skipped case is unimplemented; the plan comes from `--planned suite=` or the resolve record.
Each refusal planted red."""

from __future__ import annotations

import json
from pathlib import Path

from ciris_harness import lanes as ln
from ciris_harness import verdict as v

RAN = {"resolve": "success", "gate": "success", "build": "skipped", "mesh": "skipped", "platform": "skipped",
       "suite": "success"}


def plan(*slices):
    return [{"chunk": f"lane-{i}", "mode": "suite", "lane": i, "lanes": len(slices), "no_node": True,
             "slices": {"m4": {"names": list(n), "sha256": ln.slice_sha256(list(n)), "cases": "c.json",
                               "cases_sha256": "0" * 64}}} for i, n in enumerate(slices, start=1)]


LANES = plan(["a", "b"], ["c"])


def write(tmp_path: Path, name: str, doc: dict) -> None:
    d = tmp_path / f"harness-records-{name}"
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{name}.json").write_text(json.dumps(doc), encoding="utf-8")


def lane(tmp_path, entry, *tests, verdict="pass"):
    write(tmp_path, f"suite-{entry['lane']}", {
        "command": "suite", "verdict": verdict, "chunk": entry,
        "suites": [{"suite": "m4", "verdict": verdict, "tests": [{"name": n, "verdict": tv} for n, tv in tests]}]})


def planned(lanes=LANES):
    return {"gate": "true", "build": "[]", "mesh": "[]", "platform": "[]", "suite": json.dumps(lanes)}


def test_every_lane_reported_and_every_case_once_is_a_pass(tmp_path):
    write(tmp_path, "resolve", {"command": "resolve", "verdict": "pass"})
    lane(tmp_path, LANES[0], ("a", "pass"), ("b", "pass"))
    lane(tmp_path, LANES[1], ("c", "pass"))
    got = v.merge(tmp_path, RAN, planned())
    assert got["verdict"] == "pass", got["why"]
    assert any(r["file"] == "(cases m4)" and r["verdict"] == "pass" for r in got["jobs"])


def test_a_planned_lane_with_no_record_is_an_error_by_name(tmp_path):
    write(tmp_path, "resolve", {"command": "resolve", "verdict": "pass"})
    lane(tmp_path, LANES[0], ("a", "pass"), ("b", "pass"))
    got = v.merge(tmp_path, {**RAN, "suite": "failure"}, planned())
    assert got["verdict"] == "error"
    assert "(lane 2): error (resolve planned lane 2 of 2 and no record of it came back)" in got["why"]
    assert "(job suite): error (the suite job ended failure and left no record saying why)" in got["why"]
    assert "no lane reported: c" in got["why"]
    got = v.merge(tmp_path, {**RAN, "suite": "cancelled"}, planned())
    assert "the suite job ended cancelled" in got["why"]


def test_missing_duplicate_and_extra_names_at_the_merge_are_errors_named(tmp_path):
    write(tmp_path, "resolve", {"command": "resolve", "verdict": "pass"})
    lane(tmp_path, LANES[0], ("a", "pass"), ("c", "pass"), ("x", "pass"))      # b missing, c twice, x extra
    lane(tmp_path, LANES[1], ("c", "pass"))
    got = v.merge(tmp_path, RAN, planned())
    assert got["verdict"] == "error"
    assert "no lane reported: b" in got["why"]
    assert "reported more than once: c (lane 1, lane 2)" in got["why"]
    assert "not in its cases: x" in got["why"]


def test_a_skipped_case_is_unimplemented_never_a_pass(tmp_path):
    write(tmp_path, "resolve", {"command": "resolve", "verdict": "pass"})
    lane(tmp_path, LANES[0], ("a", "unimplemented"), ("b", "pass"), verdict="pass")   # even under a pass record
    lane(tmp_path, LANES[1], ("c", "pass"))
    got = v.merge(tmp_path, RAN, planned())
    assert got["verdict"] == "unimplemented" and "skipped (not a pass): a" in got["why"]


def test_a_suite_job_skipped_with_everything_it_needs_done_is_an_error(tmp_path):
    write(tmp_path, "resolve", {"command": "resolve", "verdict": "pass"})
    got = v.merge(tmp_path, {**RAN, "suite": "skipped"}, planned())
    assert got["verdict"] == "error" and "resolve planned the suite job and it was skipped" in got["why"]
    # a suite job skipped after a failed build: the build's own row says why, and no lane is asked for
    write(tmp_path, "build", {"command": "build", "verdict": "fail", "failure": "rc 2"})
    got = v.merge(tmp_path, {**RAN, "build": "failure", "suite": "skipped"}, {**planned(), "build": '[{"x": 1}]'})
    assert got["verdict"] == "fail" and "(lane" not in got["why"] and "(cases" not in got["why"]


def test_without_planned_the_lanes_come_from_the_resolve_record(tmp_path):
    write(tmp_path, "resolve", {"command": "resolve", "verdict": "pass", "resolved": {"lanes": LANES, "mesh": []}})
    lane(tmp_path, LANES[1], ("c", "pass"))
    got = v.merge(tmp_path)
    assert got["verdict"] == "error" and "(lane 1)" in got["why"] and "no lane reported: a, b" in got["why"]


def test_a_mesh_run_with_cases_is_checked_for_completeness_too(tmp_path):
    chunk = {**plan(["a", "b", "c"])[0], "chunk": "all"}
    chunk.pop("lane"), chunk.pop("no_node")
    write(tmp_path, "resolve", {"command": "resolve", "verdict": "pass"})
    write(tmp_path, "mesh", {"command": "mesh", "verdict": "pass", "chunk": chunk,
                             "suites": [{"suite": "m4", "tests": [{"name": "a", "verdict": "pass"}]}]})
    got = v.merge(tmp_path, {**RAN, "mesh": "success", "suite": "skipped"},
                  {**planned([]), "mesh": json.dumps([chunk])})
    assert got["verdict"] == "error" and "2 of 3 case(s) no lane reported: b, c" in got["why"]


def test_the_command_line_takes_the_suite_job(tmp_path):
    write(tmp_path, "resolve", {"command": "resolve", "verdict": "pass"})
    out = tmp_path / "rec.json"
    rc = v.main(["--merge", str(tmp_path), "--out", str(out), "--job-result", "suite=success",
                 "--planned", f"suite={json.dumps(LANES)}"])
    assert rc == 1 and "(lane 1)" in json.loads(out.read_text(encoding="utf-8"))["why"]
