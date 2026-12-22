"""H4, the suite port: a consumer's command run against the pinned components inside the capped window, its report
ingested and mapped (requirements §2.6), redacted by key AND by value (CIRISServer#977). A fake suite stands in
for the server's harness/native and the agent's qa_runner; a planted bearer must not reach the record."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from ciris_harness import capped
from ciris_harness import mesh
from ciris_harness import run_record as rr
from ciris_harness import run_spec
from ciris_harness import suite as su
from ciris_harness import verdict as vd

FAKE = Path(__file__).resolve().parent / "fixtures" / "fake_suite.py"
TOKEN = "eyJplanted0123456789"


def suite(fmt="native", extra="", report="{work}/report.json", **kw) -> su.Suite:
    cmd = f"{sys.executable} {FAKE} {{target}} --format {fmt} --report {{work}}/{ {'junit': 'report.xml', 'agent': 'qa_report_1.json'}.get(fmt, 'report.json') } " \
          f"--server {{server_bin}} {{known_red_flag}} {extra}"
    return su.validate("fake", {"cmd": cmd, "report": report if fmt != "junit" else "{work}/report.xml",
                                "format": fmt, **kw})


def values(**kw) -> dict:
    return {"target": "all", "server_bin": "/opt/ciris-server", "known_red_flag": "", **kw}


def go(s, tmp_path, strictness="strict", minutes=20, **kw):
    clock = capped.MeshClock(capped.clamp(minutes))
    r = su.run(s, values(**kw), clock, tmp_path / "w", tmp_path, env={"PATH": "/usr/bin:/bin",
                                                                      "OPENROUTER_API_KEY": "sk-or-secret-123456"},
               strictness=strictness)
    return r, clock


def flat(doc) -> str:
    return json.dumps(doc, default=str)


def test_a_native_pass_is_pass_with_the_ttl_set_and_the_planted_token_redacted(tmp_path):
    r, clock = go(suite(), tmp_path)
    assert r["verdict"] == "pass" and r["native_verdict"] == "PASS" and r["exit"] == 0
    assert clock.started is not None                                   # the clock started with the command
    env = json.loads((tmp_path / "w" / "suites" / "fake" / "env.json").read_text(encoding="utf-8"))
    assert env["ttl"] == str(capped.identity_ttl_s(20)) and env["lo"] == "4600" and env["server"] == "/opt/ciris-server"
    text = flat(r)
    assert TOKEN not in text and "hunter2-long" not in text           # by key, by value, and in the log tail
    assert r["report"]["nodes"]["alice"]["token"] == rr.REDACTED
    assert r["report"]["values"]["note"] == f"the owner session was {rr.REDACTED}"
    assert any("Bearer [redacted]" in line for line in r["log_tail"])


def test_the_planted_token_is_not_in_the_merged_record_either(tmp_path):
    clock = capped.MeshClock(capped.clamp(20))
    rec = {"command": "mesh", "verdict": "pass", "suites": [su.run(suite(), values(), clock, tmp_path / "w", tmp_path)]}
    (tmp_path / "records").mkdir()
    (tmp_path / "records" / "mesh-all.json").write_text(json.dumps(rec), encoding="utf-8")
    assert TOKEN not in flat(vd.merge(tmp_path / "records"))
    # planted red: the same record WITHOUT the suite's redaction leaks, so the check above can fail
    raw = json.loads((tmp_path / "w" / "suites" / "fake" / "report.json").read_text(encoding="utf-8"))
    assert TOKEN in flat(raw)


@pytest.mark.parametrize("verdict, extra, want", [
    ("FAIL", "", "fail"), ("BROKEN", "", "error"), ("CRASH", "--exit 3", "error"),
    ("SKIPPED", "", "unimplemented"), ("WEIRD", "", "error"),
])
def test_native_verdicts_map_as_section_2_6_says(tmp_path, verdict, extra, want):
    r, _ = go(suite(extra=f"--verdict {verdict} {extra}"), tmp_path)
    assert r["verdict"] == want, r["why"]


def test_a_skipped_suite_that_wrote_only_its_verdict_line_is_unimplemented_with_the_reason(tmp_path):
    r, _ = go(suite(extra="--verdict SKIPPED --stdout-verdict"), tmp_path)
    assert (r["verdict"], r["source"]) == ("unimplemented", "stdout") and "no 0.6 wheel" in r["why"]


def test_unrealizable_exit_2_with_no_report_is_an_error(tmp_path):
    r, _ = go(suite(extra="--no-report --exit 2"), tmp_path)
    assert r["verdict"] == "error" and "no report" in r["why"]


def test_a_fixed_known_red_is_a_fail_under_strict_and_listed(tmp_path):
    r, _ = go(suite(extra="--fixed --known-red"), tmp_path)
    assert r["verdict"] == "fail" and "take the known_red mark off" in r["why"]
    assert r["fixed"] == [{"step": "roll:call@after-bob", "issue": "CIRISServer#925"}]
    assert r["known_red"] == [{"step": "contact:fed_id", "issue": "CIRISServer#920"}]
    lenient, _ = go(suite(extra="--fixed"), tmp_path, strictness="lenient")
    assert lenient["verdict"] == "pass"
    assert vd.su.known_red([{"suites": [r]}])["fixed"][0]["issue"] == "CIRISServer#925"


def test_the_known_red_flag_reaches_the_command(tmp_path):
    r, _ = go(suite(), tmp_path, known_red_flag="--include-known-red")
    env = json.loads((tmp_path / "w" / "suites" / "fake" / "env.json").read_text(encoding="utf-8"))
    assert env["include_known_red"] is True and r["verdict"] == "pass"


def test_a_pass_report_with_a_nonzero_exit_is_an_error(tmp_path):
    r, _ = go(suite(extra="--exit 1"), tmp_path)
    assert r["verdict"] == "error" and "exited 1" in r["why"]


@pytest.mark.parametrize("verdict, want, why", [
    ("PASS", "unimplemented", "memory::recall"),          # one SKIP: unimplemented, never a pass
    ("FAIL", "fail", "auth::me"),
    ("CANNOT", "error", "CANNOT CERTIFY"),
])
def test_the_agents_qa_runner_report(tmp_path, verdict, want, why):
    r, _ = go(suite("agent", extra=f"--verdict {verdict}", report="{work}/qa_report_*.json"), tmp_path)
    assert r["verdict"] == want and why in r["why"]
    assert TOKEN not in flat(r) and r["report"]["config"]["api_key"] == rr.REDACTED


def test_junit_and_generic_json(tmp_path):
    r, _ = go(suite("junit"), tmp_path)
    assert r["verdict"] == "unimplemented" and [t["verdict"] for t in r["tests"]] == ["pass", "unimplemented"]
    r, _ = go(suite("junit", extra="--verdict FAIL"), tmp_path)
    assert r["verdict"] == "fail"
    r, _ = go(suite("json"), tmp_path)
    assert r["verdict"] == "pass" and TOKEN not in flat(r)
    r, _ = go(suite("json", extra="--verdict maybe"), tmp_path)
    assert r["verdict"] == "error" and "not known" in flat(r["tests"])


def test_a_report_with_nothing_in_it_fails_loudly():
    assert su.ingest_json({}, 0)["verdict"] == "error"
    assert su.ingest_agent({"results": {}}, 0)["verdict"] == "error"
    assert su.ingest_native(None, "nothing printed", 0, "strict")["verdict"] == "error"


def test_a_suite_still_running_at_the_deadline_is_stopped_and_an_error(tmp_path):
    clock = capped.MeshClock(capped.clamp(1))
    clock.start()
    clock.started -= 58                                                  # two seconds of the minute left
    r = su.run(suite(extra="--sleep 30"), values(), clock, tmp_path / "w", tmp_path)
    assert r["verdict"] == "error" and "still running at the mesh deadline" in r["why"]
    assert r["seconds"] < 20


def test_a_slot_the_run_does_not_have_is_named_and_an_uninstalled_one_is_unimplemented(tmp_path):
    s = su.validate("x", {"cmd": "run {nope}", "report": "r", "format": "json"})
    r, _ = go(s, tmp_path)
    assert r["verdict"] == "error" and "`{nope}` is not a value this run has" in r["why"]
    r, _ = go(suite(), tmp_path, server_bin=su.Unavailable("the server is unimplemented (build:main)"))
    assert r["verdict"] == "unimplemented" and "build:main" in r["why"]


def test_setup_runs_before_the_clock_and_a_failing_setup_is_an_error(tmp_path):
    s = suite(setup=[f"{sys.executable} -c pass"])
    r, clock = go(s, tmp_path)
    assert r["verdict"] == "pass"
    r, clock = go(suite(setup=[f"{sys.executable} -c 'raise SystemExit(4)'"]), tmp_path)
    assert r["verdict"] == "error" and "exited 4" in r["why"] and clock.started is None


@pytest.mark.parametrize("body, want", [
    ({"cmd": "x", "report": "r"}, "`format` is a non-empty string"),
    ({"cmd": "x", "report": "r", "format": "tap"}, "format is one of"),
    ({"cmd": "x", "report": "r", "format": "json", "shell": True}, "unknown member(s) ['shell']"),
    ({"cmd": "x", "report": "r", "format": "json", "ports": [5150, 5160]}, None),
    ({"cmd": "x", "report": "r", "format": "json", "ports": [80, 90]}, "`ports` is [lo, hi]"),
    ({"cmd": "x", "report": "r", "format": "json", "redact": "token"}, "`redact` is a list"),
    ({"cmd": "x", "format": "json"}, "`report` is a non-empty string"),
    ({"cmd": "x", "format": "exit", "report": ""}, "`report` is a non-empty string"),
])
def test_each_refusal_of_a_suite_declaration_is_named(body, want):
    doc = {"harness_run": 1, "run": "x", "suites": {"s": body}}
    if want is None:                                         # valid as a suite, refused by the port plan
        with pytest.raises(run_spec.SpecError, match="the native provider 5100-5299 meets suite s 5150-5160"):
            run_spec.validate(doc)
        return
    with pytest.raises(run_spec.SpecError, match=want.replace("[", r"\[").replace("]", r"\]").replace("(", r"\(")
                       .replace(")", r"\)")):
        run_spec.validate(doc)


def test_the_mesh_job_runs_a_suite_spec_end_to_end(tmp_path, monkeypatch):
    (tmp_path / "runs").mkdir()
    (tmp_path / "runs" / "s.yaml").write_text(
        "harness_run: 1\nrun: s\nsuites:\n  fake:\n"
        f"    cmd: \"{sys.executable} {FAKE} {{target}} --report {{work}}/report.json --server {{server_bin}}\"\n"
        "    report: \"{work}/report.json\"\n    format: native\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv(mesh.LOCAL_SERVER_ENV, sys.executable)          # a local "server": recorded as local
    monkeypatch.setenv(capped.DEADLINE_ENV, "20")
    chunk = {"chunk": "claim", "mode": "suite", "spec": "runs/s.yaml", "target": "claim"}
    rc = mesh.main(["--kind", "mesh", "--chunk", json.dumps(chunk), "--records", str(tmp_path / "rec"),
                    "--work", str(tmp_path / "w")])
    doc = json.loads((tmp_path / "rec" / "mesh-claim.json").read_text(encoding="utf-8"))
    assert rc == 0 and doc["verdict"] == "pass", doc.get("failure")
    assert doc["installed"]["server"]["status"] == "local" and doc["mesh"]["started"]
    assert doc["suites"][0]["suite"] == "fake" and TOKEN not in flat(doc)
    assert any(p.name.endswith("fake.log") for p in (tmp_path / "rec" / "mesh-claim-logs").iterdir())
    assert TOKEN not in "".join(p.read_text(encoding="utf-8") for p in (tmp_path / "rec" / "mesh-claim-logs").iterdir())


def test_a_suites_own_timeout_is_a_timeout_by_name(tmp_path):
    r, _ = go(suite(extra="--sleep 30", timeout_minutes=0.03), tmp_path)
    assert r["verdict"] == "error" and "TIMEOUT, still running after its 0.03 min" in r["why"]


def test_platform_suites_are_the_platform_legs_and_needs_name_earlier_mesh_suites():
    spec = {"suites": {"setup": {"legs": "all", "cmd": "x"},
                       "a": {"cmd": "x", "report": "r", "format": "json"},
                       "b": {"cmd": "x", "report": "r", "format": "json", "needs": ["a"]}}}
    assert [s.name for s in su.from_spec(spec)] == ["a", "b"]
    spec["suites"]["b"]["needs"] = ["setup"]
    with pytest.raises(su.SuiteError, match=r"needs names \['setup'\], not mesh suites declared before it"):
        su.from_spec(spec)


def test_format_exit_takes_the_exit_code_as_the_verdict_and_needs_no_report(tmp_path):
    """Issue #13 B1, M1: a check that only exits 0 or 1 (pins agree; the staged tree equals the wheel) was an
    `error` in the mesh, because a mesh suite had to name a report."""
    def check(code: int) -> su.Suite:
        return su.validate("pins", {"cmd": f"{sys.executable} -c \"print('pins differ'); raise SystemExit({code})\"",
                                    "format": "exit"})
    r, _ = go(check(0), tmp_path)
    assert r["verdict"] == "pass" and r["exit"] == 0 and r["report_path"] is None
    r, _ = go(check(1), tmp_path)
    assert r["verdict"] == "fail" and r["why"].startswith("exit 1") and "pins differ" in r["why"]
    assert run_spec.validate({"harness_run": 1, "run": "x", "suites": {"pins": {"cmd": "x", "format": "exit"}}})


# ─── FAIL and BROKEN on one line, and every scenario that is not a pass (CIRISHarness#102) ─────────────────────────

HELD = "timed out after 90s waiting for the owner to hold the request (last: None)"
LISTED = ("1 broken, 2 failed. BROKEN: add_device: " + HELD + "; failed: add_device/add_device:held_NOT, "
          "add_device_then_contact/later_contact:invitation_listed_NOT")
#: A native suite's record member, as 0.14.3 wrote it: what a consumer reads.
MEMBER_0_14_3 = {"cmd", "exit", "fixed", "format", "homes", "identity_ttl_s", "known_red", "log_tail",
                 "native_verdict", "ports", "report", "report_path", "seconds", "skipped", "source", "started",
                 "suite", "tests", "verdict", "why"}


def listed() -> dict:
    """The report `ciris-harness server list` wrote in CIRISServer run 50974137255, cut to the scenarios that decide
    it, and one that was skipped: `add_device` BROKEN after a step of its own failed (as in the runs before it),
    `add_device_then_contact` FAIL (which was new), `chat` PASS, `fold` SKIPPED."""
    from ciris_harness.server import list_run as lr
    return lr.merge({
        "chat": {"verdict": "PASS", "secs": 26, "steps": [{"step": "chat:open", "ok": True}]},
        "add_device": {"verdict": "BROKEN", "secs": 103, "broken": {"stage": "add_device", "error": HELD},
                       "failures": ["add_device:held_NOT"],
                       "steps": [{"step": "add_device:held_NOT", "verdict": "FAIL",
                                  "means": "the request never reached the owner's node"},
                                 {"step": "add_device:BROKEN", "verdict": "BROKEN", "error": HELD}]},
        "add_device_then_contact": {"verdict": "FAIL", "secs": 249,
                                    "failures": ["later_contact:invitation_listed_NOT"],
                                    "steps": [{"step": "later_contact:invitation_listed_NOT", "verdict": "FAIL",
                                               "means": "the invitation never listed on a device of the person"}]},
        "fold": {"verdict": "SKIPPED", "secs": 1, "why": "no 0.6 wheel to fold"},
    })


def test_a_broken_suite_names_the_steps_that_failed_beside_what_broke():
    """On 0.14.3 the `why` was `BROKEN: add_device: timed out ...` and nothing more: the `mesh all:` line and the
    verdict line are made of it, so the scenario that had FAILED was on neither."""
    got = su.ingest_native(listed(), "", 2, "strict")
    assert (got["verdict"], got["native_verdict"]) == ("error", "BROKEN")
    assert got["why"] == LISTED
    # one scenario that broke after a step of it failed: the report of `ciris-harness server <name>`
    one = {"verb": "chat", "verdict": "BROKEN", "broken": {"stage": "chat", "error": "no answer in 30 s"},
           "failures": ["chat:open_NOT"], "steps": [{"step": "chat:open_NOT", "verdict": "FAIL", "means": "no room"},
                                                      {"step": "chat:BROKEN", "verdict": "BROKEN"}]}
    assert su.ingest_native(one, "", 2, "strict")["why"] == ("1 broken, 1 failed. BROKEN: no answer in 30 s; failed: "
                                                            "chat:open_NOT")


def test_a_suite_with_one_kind_of_red_reads_as_it_did():
    from ciris_harness.server import list_run as lr
    failed = lr.merge({"call": {"verdict": "FAIL", "failures": ["call:heard_NOT"]}, "chat": {"verdict": "PASS"}})
    assert su.ingest_native(failed, "", 1, "strict")["why"] == "failed: call/call:heard_NOT"
    broken = lr.merge({"b": {"verdict": "BROKEN", "error": "no boot"}, "c": {"verdict": "CRASH", "error": "Traceback"}})
    assert su.ingest_native(broken, "", 3, "strict")["why"] == "CRASH: b: no boot; c: Traceback"
    one = {"verb": "claim", "verdict": "BROKEN", "broken": {"stage": "claim", "error": "x" * 700}, "failures": []}
    assert su.ingest_native(one, "", 2, "strict")["why"] == "BROKEN: " + "x" * 600


def test_names_past_the_bound_are_counted_and_none_is_dropped_without_it():
    from ciris_harness.server import list_run as lr
    many = lr.merge({f"s{i:02}": {"verdict": "FAIL", "failures": ["a_NOT", "b_NOT"]} for i in range(8)})
    why = su.ingest_native(many, "", 1, "strict")["why"]
    # every scenario that failed is named by its first failed step before any is named twice
    assert why.startswith("failed: s00/a_NOT, s01/a_NOT, ") and all(f"s{i:02}/a_NOT" in why for i in range(8))
    assert why.endswith("s02/b_NOT, s03/b_NOT, and 4 more") and why.count("_NOT") == su.NAMED
    few = lr.merge({f"s{i}": {"verdict": "FAIL", "failures": ["a_NOT", "b_NOT"]} for i in range(3)})
    assert su.ingest_native(few, "", 1, "strict")["why"] == ("failed: s0/a_NOT, s0/b_NOT, s1/a_NOT, s1/b_NOT, "
                                                            "s2/a_NOT, s2/b_NOT"), "as the report orders them"
    broken = lr.merge({f"s{i:02}": {"verdict": "BROKEN", "error": f"{i:02} " + "e" * 400} for i in range(14)})
    why = su.ingest_native(broken, "", 2, "strict")["why"]
    assert all(f"s{i:02}: {i:02} e" in why for i in range(su.NAMED)), "every broken scenario named is on the line"
    assert "s12" not in why and why.endswith("; and 2 more") and len(why) < 1400


def test_every_scenario_that_is_not_a_pass_is_listed_with_its_first_failing_step():
    assert su.not_passing(listed()) == [
        {"scenario": "add_device", "verdict": "BROKEN", "step": "add_device:held_NOT",
         "means": "the request never reached the owner's node", "error": HELD},
        {"scenario": "add_device_then_contact", "verdict": "FAIL", "step": "later_contact:invitation_listed_NOT",
         "means": "the invitation never listed on a device of the person", "error": None},
        {"scenario": "fold", "verdict": "SKIPPED", "step": None, "means": None, "error": "no 0.6 wheel to fold"}]
    one = {"verb": "chat", "verdict": "FAIL", "failures": ["chat:NOT", "chat:late_NOT"],
           "steps": [{"step": "boot:alice"}, {"step": "chat:NOT", "verdict": "FAIL", "means": "nothing arrived"},
                     {"step": "chat:late_NOT", "verdict": "FAIL", "means": "nor later"}]}
    assert su.not_passing(one) == [{"scenario": "chat", "verdict": "FAIL", "step": "chat:NOT",
                                    "means": "nothing arrived", "error": None}]
    # a report that names its failures and keeps no step for them still gives the first one
    assert su.not_passing({"verb": "chat", "verdict": "FAIL", "failures": ["chat:NOT"]})[0]["step"] == "chat:NOT"
    assert su.not_passing({"verb": "chat", "verdict": "PASS", "steps": []}) == []
    assert su.not_passing(None) == [] and su.not_passing([1]) == [] and su.not_passing({"verdict": "WEIRD"}) == []
    heads = su.not_passing_lines([{"suite": "full", "format": "native", "report": listed()},
                                  {"suite": "ok", "format": "native", "report": {"verdict": "PASS"}},
                                  {"suite": "junit", "format": "junit", "report": None},
                                  {"suite": "one", "format": "native", "report": one}])
    assert [h for h, _rows in heads] == ["suite full: 3 of 4 scenarios did not pass", "suite one did not pass"]
    assert heads[1][1] == ["FAIL chat: first failing step chat:NOT (nothing arrived)"]


def test_a_report_of_some_other_shape_is_listed_without_raising():
    """The list is read when the job prints its line, after the record is written: nothing in a report may cost the
    job its line."""
    odd = {"verb": "x", "verdict": "FAIL", "broken": "said as text", "steps": 5, "failures": "one"}
    assert su.not_passing(odd) == [{"scenario": "x", "verdict": "FAIL", "step": None, "means": None, "error": None}]
    listed_oddly = {"verb": "list", "verdict": "BROKEN", "broken": ["b"], "failures": None,
                    "steps": [{"step": "b", "scenario_verdict": "BROKEN", "verdict": "BROKEN"}, "not a step", None,
                              {"scenario_verdict": "FAIL"}]}
    assert [(r["scenario"], r["verdict"], r["error"]) for r in su.not_passing(listed_oddly)] == [
        ("b", "BROKEN", None), ("None", "FAIL", None)]
    assert su.native_broken(listed_oddly) == [("b", "")]
    assert su.not_passing_lines([{"suite": "s", "format": "native", "report": odd}, None, "x",
                                 {"format": "native"}]) == [("suite s did not pass", ["FAIL x"])]


def test_a_line_this_console_cannot_encode_is_still_printed():
    said = []

    def narrow(text):
        text.encode("ascii")
        said.append(text)
    mesh._say("FAIL chat: first failing step chat:NOT (alice \u2192 bob never arrived)", narrow)
    assert said == ["FAIL chat: first failing step chat:NOT (alice ? bob never arrived)"]
    mesh._say("plain", narrow)
    assert said[-1] == "plain"


def test_the_mesh_job_s_line_and_summary_name_what_failed_beside_what_broke(tmp_path, monkeypatch, capsys):
    """The whole path of CIRISHarness#102: a native suite whose list is BROKEN and has a FAIL, through the mesh job.
    The record keeps the shape it had; the line and the summary say more."""
    (tmp_path / "runs").mkdir()
    (tmp_path / "listed.json").write_text(json.dumps(listed()), encoding="utf-8")
    (tmp_path / "runs" / "s.yaml").write_text(
        "harness_run: 1\nrun: s\nsuites:\n  full:\n"
        f"    cmd: \"{sys.executable} {FAKE} {{target}} --report {{work}}/report.json --server {{server_bin}} "
        f"--doc-file {tmp_path / 'listed.json'}\"\n"
        "    report: \"{work}/report.json\"\n    format: native\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv(mesh.LOCAL_SERVER_ENV, sys.executable)
    monkeypatch.setenv(capped.DEADLINE_ENV, "20")
    chunk = {"chunk": "all", "mode": "suite", "spec": "runs/s.yaml", "target": "all"}
    rc = mesh.main(["--kind", "mesh", "--chunk", json.dumps(chunk), "--records", str(tmp_path / "rec"),
                    "--work", str(tmp_path / "w"), "--summary", str(tmp_path / "summary.md")])
    said = capsys.readouterr().out.splitlines()
    rows = ["BROKEN add_device: " + HELD + "; first failing step add_device:held_NOT (the request never reached the "
            "owner's node)",
            "FAIL add_device_then_contact: first failing step later_contact:invitation_listed_NOT (the invitation "
            "never listed on a device of the person)",
            "SKIPPED fold: no 0.6 wheel to fold"]
    assert rc == 1
    assert said[-1].startswith(f"mesh all: error (suite full: error ({LISTED})); mesh held "), "the run ends on it"
    assert said[-5:-1] == ["suite full: 3 of 4 scenarios did not pass", *(f"  {r}" for r in rows)]
    summary = (tmp_path / "summary.md").read_text(encoding="utf-8").splitlines()
    assert summary[0] == f"- {said[-1]}" and summary[1] == "  - suite full: 3 of 4 scenarios did not pass"
    assert summary[2:] == [f"    - {r}" for r in rows]
    doc = json.loads((tmp_path / "rec" / "mesh-all.json").read_text(encoding="utf-8"))
    assert doc["verdict"] == "error" and doc["failure"] == f"suite full: error ({LISTED})"
    (member,) = doc["suites"]
    assert set(member) == MEMBER_0_14_3, "the record's member has the members it had"
    assert member["report"]["failures"] == ["add_device/add_device:held_NOT",
                                            "add_device_then_contact/later_contact:invitation_listed_NOT"]
    assert member["report"]["broken"] == {"error": f"add_device: {HELD}"}
    assert {k for t in member["tests"] for k in t} == {"name", "status", "verdict", "why"}


def test_a_suite_that_passed_adds_nothing_under_the_line(tmp_path, monkeypatch, capsys):
    (tmp_path / "runs").mkdir()
    (tmp_path / "runs" / "s.yaml").write_text(
        "harness_run: 1\nrun: s\nsuites:\n  fake:\n"
        f"    cmd: \"{sys.executable} {FAKE} {{target}} --report {{work}}/report.json --server {{server_bin}}\"\n"
        "    report: \"{work}/report.json\"\n    format: native\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv(mesh.LOCAL_SERVER_ENV, sys.executable)
    monkeypatch.setenv(capped.DEADLINE_ENV, "20")
    chunk = {"chunk": "all", "mode": "suite", "spec": "runs/s.yaml", "target": "all"}
    assert mesh.main(["--kind", "mesh", "--chunk", json.dumps(chunk), "--records", str(tmp_path / "rec"),
                      "--work", str(tmp_path / "w"), "--summary", str(tmp_path / "summary.md")]) == 0
    line = capsys.readouterr().out.splitlines()[-1]
    assert line.startswith("mesh all: pass; mesh held ")
    assert (tmp_path / "summary.md").read_text(encoding="utf-8") == f"- {line}\n"
