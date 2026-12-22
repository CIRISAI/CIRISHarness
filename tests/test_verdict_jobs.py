"""The verdict hears every job, not only the build: a job that vanished is an `error` by name, never a quiet pass.

Before this, the workflow passed only `build=<result>` to the verdict. A platform leg whose runner was lost uploaded
no record, its job ended `failure`, and the merge of the records that did arrive said `pass`:
test_what_the_workflow_passed_before_reads_a_lost_leg_as_a_pass pins that old input and its old answer.

Then the verdict heard every job and still read one run as a pass (CIRISHarness#104, CIRISAgent run 51049503369 on
v0.14.3): a build that never got a runner ended `abandoned`, a result the table of red results did not list, and the
platform job skipped after it was taken for the skip after a failed build, whose own row says why. The last section
holds both: a job that ended anything but `success` or `skipped` is an `error` by name, and the legs a run asked for
are named when none of them ran.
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


# ─── a result the table had not heard of, and the legs a run asked for (CIRISHarness#104) ───────────────────────────

#: CIRISAgent run 51049503369 on v0.14.3, as its verdict job was told it (the job's log): `platforms: linux windows
#: ios`, the agent built once per runner OS. The macOS build never got a runner, the build job's result was
#: `abandoned`, the mesh, suite and platform jobs were skipped, and four records came back, every one a pass.
RUN_51049503369 = {"resolve": "success", "gate": "success", "build": "abandoned", "mesh": "skipped",
                   "suite": "skipped", "platform": "skipped"}
PLAN_51049503369 = {
    "gate": "true", "mesh": "[]", "suite": "[]", "ab": "", "joint": "",
    "build": json.dumps([{"component": "agent", "name": f"agent-{o}", "platform": o}
                         for o in ("linux", "macos", "windows")]),
    "platform": json.dumps([{"platform": p, "name": p, "mode": "run", "target": "new_id_with_agent"}
                            for p in ("linux", "windows", "ios")])}


def records_51049503369(tmp_path: Path) -> Path:
    records(tmp_path, resolve=ok("resolve"), gate=ok("gate"))
    for o in ("linux", "windows"):
        d = tmp_path / f"harness-records-build-agent-{o}"
        d.mkdir(parents=True)
        (d / f"build-agent-{o}.json").write_text(json.dumps({
            "command": "build", "verdict": "pass", "build": {"component": "agent", "platform": o}}), encoding="utf-8")
    return tmp_path


def test_a_run_whose_legs_were_all_skipped_is_red_and_names_them(tmp_path):
    """On 0.14.3 this merge said `pass`. `abandoned` was not a result the table listed, so the build job got no row;
    the platform job's skip was read as the one after a failed build, whose row says why; and a platform job that
    was skipped was not asked for its legs."""
    got = v.merge(records_51049503369(tmp_path), RUN_51049503369, PLAN_51049503369)
    assert got["verdict"] == "error", got["why"]
    assert "(job build): error (the build job ended abandoned and left no record saying why)" in got["why"]
    assert ("(platform legs): error (no platform leg ran: 3 skipped (linux, windows, ios), after the build job ended "
            "abandoned)") in got["why"]
    # the four records that did come back are read as they were
    assert [r["verdict"] for r in got["jobs"] if not r["file"].startswith("(")] == ["pass"] * 4


def test_the_command_ends_that_run_red_and_says_so_on_its_line(tmp_path, capsys):
    argv = ["--merge", str(records_51049503369(tmp_path / "r")), "--out", str(tmp_path / "rec.json")]
    for job, result in RUN_51049503369.items():
        argv += ["--job-result", f"{job}={result}"]
    for job, plan in PLAN_51049503369.items():
        argv += ["--planned", f"{job}={plan}"]
    assert v.main(argv) == 1
    line = capsys.readouterr().err
    assert line.startswith("verdict: error (") and "no platform leg ran: 3 skipped (linux, windows, ios)" in line
    assert json.loads((tmp_path / "rec.json").read_text(encoding="utf-8"))["verdict"] == "error"


@pytest.mark.parametrize("job", ["resolve", "gate", "build", "mesh", "suite", "platform"])
@pytest.mark.parametrize("result", ["abandoned", "timed_out", "neutral", "a-result-of-next-year"])
def test_a_job_result_the_table_had_not_heard_of_is_an_error_never_a_pass(tmp_path, job, result):
    """Only `success` and `skipped` are a job that ended as it should; the verdict lists those two and nothing else."""
    recs = records(tmp_path, resolve=ok("resolve"), mesh=ok("mesh"), platform=ok("platform"))
    got = v.merge(recs, {**ALL_RAN, job: result}, PLAN)
    assert got["verdict"] == "error", got["why"]
    assert f"(job {job}): error (the {job} job ended {result} and left no record saying why)" in got["why"]


@pytest.mark.parametrize("result", ["failure", "cancelled", "abandoned"])
def test_legs_skipped_after_a_build_that_left_no_record_are_named(tmp_path, result):
    """A build whose runner was lost says nothing, so the verdict says both: the job, and the legs that waited."""
    recs = records(tmp_path, resolve=ok("resolve"))
    got = v.merge(recs, {**ALL_RAN, "build": result, "mesh": "skipped", "platform": "skipped"},
                  {**PLAN, "build": '[{"component": "server"}]', "mesh": "[]", "platform": AB_LEGS})
    assert got["verdict"] == "error" and f"(job build): error (the build job ended {result}" in got["why"]
    assert (f"(platform legs): error (no platform leg ran: 2 skipped (android-a, android-b), after the build job "
            f"ended {result})") in got["why"]


def test_a_run_narrowed_on_purpose_is_judged_on_the_legs_it_asked_for(tmp_path):
    """`platforms: linux` plans one leg, and that leg's pass is the run's: the legs it did not ask for are not asked
    of it. A run with no leg at all (`platforms: none`, a spec or components that need none) plans none."""
    one = '[{"platform": "linux", "name": "linux"}]'
    recs = records(tmp_path / "one", resolve=ok("resolve"), platform=ok("platform"))
    got = v.merge(recs, {**ALL_RAN, "mesh": "skipped"}, {**PLAN, "mesh": "[]", "platform": one})
    assert got["verdict"] == "pass", got["why"]
    recs = records(tmp_path / "none", resolve=ok("resolve"), mesh=ok("mesh"))
    got = v.merge(recs, {**ALL_RAN, "platform": "skipped"}, {**PLAN, "platform": "[]"})
    assert got["verdict"] == "pass", got["why"]
    # narrowed, and then not run: the one leg it asked for is the one it names
    recs = records(tmp_path / "lost", resolve=ok("resolve"))
    got = v.merge(recs, {**ALL_RAN, "build": "abandoned", "mesh": "skipped", "platform": "skipped"},
                  {**PLAN, "mesh": "[]", "platform": one})
    assert got["verdict"] == "error" and "no platform leg ran: 1 skipped (linux), after" in got["why"]


def test_a_platform_job_skipped_with_every_job_it_needs_done_names_its_legs_too(tmp_path):
    recs = records(tmp_path, resolve=ok("resolve"), mesh=ok("mesh"))
    got = v.merge(recs, {**ALL_RAN, "platform": "skipped"}, {**PLAN, "platform": AB_LEGS})
    assert got["verdict"] == "error" and "resolve planned the platform job and it was skipped" in got["why"]
    assert "(platform legs): error (no platform leg ran: 2 skipped (android-a, android-b))" in got["why"]


def test_a_leg_whose_record_is_there_is_not_counted_among_the_skipped(tmp_path):
    records(tmp_path, resolve=ok("resolve"))
    leg_record(tmp_path, "android-a", "android", arm="a")
    got = v.merge(tmp_path, {**ALL_RAN, "build": "abandoned", "mesh": "skipped", "platform": "skipped"},
                  {**PLAN, "mesh": "[]", "platform": AB_LEGS})
    assert ("(platform legs): error (1 of 2 platform legs did not run: skipped (android-b), after the build job "
            "ended abandoned)") in got["why"]
