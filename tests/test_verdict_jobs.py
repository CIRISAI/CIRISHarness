"""The verdict hears every job, not only the build: a job that vanished is an `error` by name, never a quiet pass.

Before this, the workflow passed only `build=<result>` to the verdict. A platform leg whose runner was lost uploaded
no record, its job ended `failure`, and the merge of the records that did arrive said `pass`:
test_what_the_workflow_passed_before_reads_a_lost_leg_as_a_pass pins that old input and its old answer.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from ciris_harness import verdict as v

ROOT = Path(__file__).resolve().parents[1]
LEGS = '[{"platform": "linux"}]'
CHUNKS = '[{"chunk": "all"}]'


def records(tmp_path: Path, **docs) -> Path:
    for name, doc in docs.items():
        d = tmp_path / f"harness-records-{name}"
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{name}.json").write_text(json.dumps(doc), encoding="utf-8")
    return tmp_path


def ok(cmd: str) -> dict:
    # a platform leg's record names its platform (platform_leg writes it): the verdict accounts for each planned leg
    return {"command": cmd, "verdict": "pass", **({"platform": "linux"} if cmd == "platform" else {})}


ALL_RAN = {"resolve": "success", "gate": "success", "build": "skipped", "mesh": "success", "platform": "success"}
PLAN = {"gate": "true", "build": "[]", "mesh": CHUNKS, "platform": LEGS}


def test_what_the_workflow_passed_before_reads_a_lost_leg_as_a_pass(tmp_path):
    """The hole was in the wiring: told only the build's result, the merge cannot know a platform leg vanished."""
    recs = records(tmp_path, resolve=ok("resolve"), mesh=ok("mesh"))
    assert v.merge(recs, {"build": "skipped"})["verdict"] == "pass"


def test_a_lost_platform_leg_is_an_error_naming_the_job(tmp_path):
    recs = records(tmp_path, resolve=ok("resolve"), mesh=ok("mesh"))
    got = v.merge(recs, {**ALL_RAN, "platform": "failure"}, PLAN)
    assert got["verdict"] == "error" and "the platform job ended failure and left no record" in got["why"]


@pytest.mark.parametrize("job", ["gate", "mesh", "platform"])
@pytest.mark.parametrize("result", ["failure", "cancelled"])
def test_each_job_that_ends_badly_without_a_red_record_is_an_error(tmp_path, job, result):
    recs = records(tmp_path, resolve=ok("resolve"), **{n: ok(n) for n in ("mesh", "platform") if n != job})
    got = v.merge(recs, {**ALL_RAN, job: result}, PLAN)
    assert got["verdict"] == "error" and f"the {job} job ended {result}" in got["why"]


def test_a_job_with_its_own_red_record_keeps_that_verdict(tmp_path):
    recs = records(tmp_path, resolve=ok("resolve"), mesh={"command": "mesh", "verdict": "fail", "failure": "x"},
                   platform=ok("platform"))
    got = v.merge(recs, {**ALL_RAN, "mesh": "failure"}, PLAN)
    assert got["verdict"] == "fail" and "(job mesh)" not in got["why"]


def test_one_matrix_leg_lost_while_another_passed_is_still_an_error(tmp_path):
    recs = records(tmp_path, resolve=ok("resolve"), mesh=ok("mesh"), platform=ok("platform"))   # linux passed
    got = v.merge(recs, {**ALL_RAN, "platform": "failure"}, {**PLAN, "platform": LEGS[:-1] + ', {"platform": "ios"}]'})
    assert got["verdict"] == "error" and "(job platform)" in got["why"]


@pytest.mark.parametrize("job, plan", [("platform", "[]"), ("mesh", "[]"), ("build", "[]")],
                         ids=["platforms-none", "mode-holds-no-mesh", "no-build-asked"])
def test_a_legitimate_skip_stays_a_pass(tmp_path, job, plan):
    recs = records(tmp_path, resolve=ok("resolve"), **{n: ok(n) for n in ("mesh", "platform") if n != job})
    got = v.merge(recs, {**ALL_RAN, job: "skipped"}, {**PLAN, job: plan})
    assert got["verdict"] == "pass", got["why"]


def test_a_planned_job_skipped_with_everything_it_needs_done_is_an_error(tmp_path):
    recs = records(tmp_path, resolve=ok("resolve"), mesh=ok("mesh"))
    got = v.merge(recs, {**ALL_RAN, "platform": "skipped"}, PLAN)
    assert got["verdict"] == "error" and "resolve planned the platform job and it was skipped" in got["why"]


def test_a_mesh_skipped_after_a_failed_build_adds_no_row_of_its_own(tmp_path):
    recs = records(tmp_path, resolve=ok("resolve"), build={"command": "build", "verdict": "fail", "failure": "rc 2"})
    got = v.merge(recs, {**ALL_RAN, "build": "failure", "mesh": "skipped", "platform": "skipped"},
                  {**PLAN, "build": '[{"component": "server"}]'})
    assert got["verdict"] == "fail" and "(job " not in got["why"]


def test_everything_skipped_after_resolve_failed_says_resolve(tmp_path):
    recs = records(tmp_path, resolve={"command": "resolve", "verdict": "error", "failure": "bad input"})
    skipped = {"resolve": "failure", "gate": "skipped", "build": "skipped", "mesh": "skipped", "platform": "skipped"}
    got = v.merge(recs, skipped, {"gate": "true", "build": "", "mesh": "", "platform": ""})
    assert got["verdict"] == "error" and [r["command"] for r in got["jobs"]] == ["resolve"]


def test_the_command_line_reads_results_and_plans(tmp_path):
    recs = records(tmp_path, resolve=ok("resolve"), mesh=ok("mesh"))
    out = tmp_path / "rec.json"
    rc = v.main(["--merge", str(recs), "--out", str(out), "--job-result", "platform=skipped",
                 "--job-result", "resolve=success", "--job-result", "build=skipped", "--planned", f"platform={LEGS}"])
    assert rc == 1 and json.loads(out.read_text(encoding="utf-8"))["verdict"] == "error"


def test_the_workflow_passes_every_job_and_every_plan():
    wf = yaml.safe_load((ROOT / ".github" / "workflows" / "harness.yml").read_text(encoding="utf-8"))
    step = next(s for s in wf["jobs"]["verdict"]["steps"] if "ciris-harness verdict" in str(s.get("run", "")))
    for job in ("resolve", "gate", "build", "mesh", "suite", "platform"):
        assert f'--job-result "{job}=$' in step["run"] and f"needs.{job}.result" in str(step["env"])
    assert '--planned "suite=$PLAN_SUITE"' in step["run"] and step["env"]["PLAN_SUITE"] == \
        "${{ needs.resolve.outputs.lanes }}"
    for job in ("build", "mesh", "platform"):
        assert f'--planned "{job}=$' in step["run"] and f"needs.resolve.outputs.{job}" in str(step["env"])
    assert '--planned "gate=true"' in step["run"]


# ─── each planned leg, by name, and an A/B run's comparison ─────────────────

def leg_record(tmp_path: Path, name: str, platform: str, verdict: str = "pass", arm: str = "") -> None:
    d = tmp_path / f"harness-records-platform-{name}"
    d.mkdir(parents=True, exist_ok=True)
    doc = {"command": "platform", "platform": platform, "verdict": verdict, **({"arm": arm, "leg": name} if arm else {})}
    (d / f"platform-{platform}.json").write_text(json.dumps(doc), encoding="utf-8")


AB_LEGS = json.dumps([{"platform": "android", "name": f"android-{a}", "arm": a} for a in "ab"])


def test_an_a_b_run_accounts_for_both_arms_of_a_platform_by_leg_name(tmp_path):
    records(tmp_path, resolve=ok("resolve"), ab={"command": "ab", "verdict": "pass"})
    leg_record(tmp_path, "android-a", "android", "fail", "a")
    got = v.merge(tmp_path, {**ALL_RAN, "mesh": "skipped", "platform": "failure"},
                  {**PLAN, "mesh": "[]", "platform": AB_LEGS, "ab": '{"seed": "1"}'})
    assert got["verdict"] == "error" and "(leg android-b): error (resolve planned the leg android-b" in got["why"]
    leg_record(tmp_path, "android-b", "android", "pass", "b")
    got = v.merge(tmp_path, {**ALL_RAN, "mesh": "skipped", "platform": "failure"},
                  {**PLAN, "mesh": "[]", "platform": AB_LEGS, "ab": '{"seed": "1"}'})
    assert got["verdict"] == "fail" and "(leg " not in got["why"]


def test_an_a_b_run_without_its_comparison_is_an_error_and_a_plain_run_needs_none(tmp_path):
    records(tmp_path, resolve=ok("resolve"))
    leg_record(tmp_path, "android-a", "android", arm="a")
    leg_record(tmp_path, "android-b", "android", arm="b")
    plan = {**PLAN, "mesh": "[]", "platform": AB_LEGS}
    run = {**ALL_RAN, "mesh": "skipped"}
    got = v.merge(tmp_path, run, {**plan, "ab": '{"seed": "1"}'})
    assert got["verdict"] == "error" and "no comparison record came back" in got["why"]
    assert v.merge(tmp_path, run, {**plan, "ab": ""})["verdict"] == "pass"


def test_legs_skipped_after_a_failed_build_are_not_asked_for(tmp_path):
    records(tmp_path, resolve=ok("resolve"), build={"command": "build", "verdict": "fail", "failure": "rc 2"})
    got = v.merge(tmp_path, {**ALL_RAN, "build": "failure", "mesh": "skipped", "platform": "skipped"},
                  {**PLAN, "build": '[{"component": "server"}]', "platform": AB_LEGS, "ab": '{"seed": "1"}'})
    assert got["verdict"] == "fail" and "(leg " not in got["why"] and "(ab " not in got["why"]


def test_an_arm_record_written_before_the_leg_started_names_its_leg(tmp_path, monkeypatch):
    from ciris_harness import platform_leg as pl
    monkeypatch.setenv("HARNESS_LEG", json.dumps({"platform": "ios", "name": "ios-b", "arm": "b"}))
    doc = pl._write(tmp_path, "ios", "error", "the leg never started")
    assert (doc["arm"], doc["leg"]) == ("b", "ios-b")
