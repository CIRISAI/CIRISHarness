"""H6, the log gate: named logs read for deny lines less allow lines after a mesh, a roll or a platform leg. A deny
line is `fail` naming the file, the line number and the redacted line; a log the gate was told to read that is not
there is `error` (the gate cannot certify the run); the declaration is refused by name at resolve. Each refusal and
each red path is planted once."""

from __future__ import annotations

import json
import os
import sys

import pytest

from ciris_harness import capped
from ciris_harness import log_gate as lg
from ciris_harness import mesh as mj
from ciris_harness import platform_leg as pl
from ciris_harness import resolve as r

AGENT_LIKE = {"harness_log_gate": 1, "deny": [r"\bERROR\b", r"\bCRITICAL\b"],
              "allow": ["MOCK LLM", r"\[VALIDATE_LLM\]"], "legs": ["{incidents_log}"]}


def gate(**over) -> lg.Gate:
    return lg.validate({**AGENT_LIKE, **over}, "gate.yaml")


# ── the declaration ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("over, want", [
    ({"deny": []}, "`deny` is empty"),
    ({"deny": ["(unclosed"]}, "deny: '(unclosed' is not a pattern"),
    ({"allow": ["[x"]}, "allow: '[x' is not a pattern"),
    ({"legs": [], "mesh": None}, "no log is named in any of"),
    ({"legs": "incidents.log"}, "`legs` is a list of log paths"),
    ({"exclude": ["x"]}, "unknown member(s) ['exclude']"),
    ({"harness_log_gate": 2}, "`harness_log_gate` is 1"),
    ({"max_lines": 0}, "`max_lines` is a whole number from 1 to 200"),
    ({"line_width": 5000}, "`line_width` is a whole number from 1 to 2000"),
])
def test_each_refusal_of_a_gate_is_named(over, want):
    doc = {k: v for k, v in {**AGENT_LIKE, **over}.items() if v is not None}
    with pytest.raises(lg.LogGateError) as e:
        lg.validate(doc, "gate.yaml")
    assert want in str(e.value) and "gate.yaml" in str(e.value)


def test_the_run_spec_s_gate_beats_the_manifest_s_and_none_is_none(tmp_path):
    f = tmp_path / "g.json"
    f.write_text(json.dumps({**AGENT_LIKE, "says": "the manifest's"}), encoding="utf-8")
    assert lg.for_run(f, {}, tmp_path).says == "the manifest's"
    assert lg.for_run(f, {"log_gate": {**AGENT_LIKE, "says": "inline"}}, tmp_path).says == "inline"
    (tmp_path / "other.yaml").write_text("deny: [boom]\nmesh: ['{work}/x.log']\nsays: by path\n", encoding="utf-8")
    assert lg.for_run(f, {"log_gate": "other.yaml"}, tmp_path).says == "by path"
    assert lg.for_run(None, {}, tmp_path) is None
    with pytest.raises(lg.LogGateError, match="not a file in the checkout"):
        lg.for_run(None, {"log_gate": "missing.yaml"}, tmp_path)


def test_resolve_refuses_a_gate_whose_pattern_does_not_compile_by_name(tmp_path):
    (tmp_path / "gate.json").write_text(json.dumps({**AGENT_LIKE, "deny": ["ERROR", "(?P<x"]}), encoding="utf-8")
    (tmp_path / "ciris-harness.json").write_text(json.dumps({"harness": 2, "host": "CIRISAgent",
                                                             "log_gate": "gate.json"}), encoding="utf-8")
    with pytest.raises(r.ResolveFailure, match=r"log gate: .*gate.json: deny: '\(\?P<x' is not a pattern"):
        r.resolve(r.inputs_from(json.dumps({"mode": "gate"})), tmp_path, env={}, pins={})


# ── reading ──────────────────────────────────────────────────────────────────

def test_a_deny_line_is_a_fail_naming_the_file_line_and_the_redacted_line(tmp_path):
    log = tmp_path / "incidents.log"
    log.write_text("INFO up\n2026 - MOCK LLM ERROR expected\nWARNING slow\n"
                   "2026 - ERROR auth: key sk-or-secret-value-1234 refused, Authorization: Bearer abc.def.ghi\n",
                   encoding="utf-8")
    row = lg.scan(gate(), "legs", {"incidents_log": str(log)}, secrets=("sk-or-secret-value-1234",))
    assert row["verdict"] == "fail" and row["more"] == 0
    (hit,) = row["lines"]
    assert hit["file"] == str(log) and hit["line"] == 4
    assert "sk-or-secret-value-1234" not in json.dumps(row) and "abc.def.ghi" not in json.dumps(row)
    assert "incidents.log:4: 2026 - ERROR auth" in row["detail"]


def test_what_is_stored_is_capped_and_the_rest_is_counted(tmp_path):
    log = tmp_path / "incidents.log"
    log.write_text("".join(f"ERROR number {i} " + "x" * 500 + "\n" for i in range(30)), encoding="utf-8")
    row = lg.scan(gate(max_lines=5, line_width=40), "legs", {"incidents_log": str(log)})
    assert len(row["lines"]) == 5 and row["more"] == 25 and all(len(x["text"]) == 40 for x in row["lines"])
    assert row["files"][0]["deny"] == 30 and "and 27 more" in row["detail"]


def test_a_clean_log_passes_and_says_what_it_read(tmp_path):
    log = tmp_path / "incidents.log"
    log.write_text("=== harness: run qa --expect ERROR\nINFO a\n2026 - [VALIDATE_LLM] ERROR on purpose\n",
                   encoding="utf-8")
    row = lg.scan(gate(), "legs", {"incidents_log": str(log)})
    assert row["verdict"] == "pass" and row["detail"] == "3 line(s) read in 1 log(s), none denied"


@pytest.mark.parametrize("logs, values, want", [
    (["{incidents_log}"], {"incidents_log": "/nowhere/incidents.log"}, "/nowhere/incidents.log: no such log"),
    (["{work}/nodes/*/*.log"], {"work": "/nowhere"}, "the glob matches no file"),
    (["{incidents_log}"], {"work": "/w"}, "`{incidents_log}` is not a value this run has"),
])
def test_a_log_the_gate_cannot_read_is_an_error_never_a_pass(logs, values, want):
    row = lg.scan(gate(legs=logs), "legs", values)
    assert row["verdict"] == "error" and row["detail"].startswith("CANNOT CERTIFY") and want in row["detail"]


def test_a_missing_log_beside_a_deny_line_is_an_error_that_still_lists_the_line(tmp_path):
    (tmp_path / "a.log").write_text("ERROR here\n", encoding="utf-8")
    row = lg.scan(gate(legs=["{work}/a.log", "{work}/b.log"]), "legs", {"work": str(tmp_path)})
    assert row["verdict"] == "error" and row["lines"][0]["line"] == 1 and "and 1 deny line(s)" in row["detail"]


def test_a_place_the_gate_names_no_log_for_has_no_gate():
    assert lg.scan(gate(), "mesh", {}) is None and lg.scan(None, "legs", {}) is None


def test_the_baseline_leaves_out_what_was_there_and_a_replaced_log_is_read_whole(tmp_path):
    log = tmp_path / "incidents.log"
    log.write_text("ERROR from yesterday\nINFO ok\n", encoding="utf-8")
    g = gate()
    base = lg.baseline(g, "legs", {"incidents_log": str(log)})
    assert base == {str(log): log.stat().st_size}
    assert lg.scan(g, "legs", {"incidents_log": str(log)}, base)["verdict"] == "pass"
    with log.open("a", encoding="utf-8") as fh:
        fh.write("ERROR today\n")
    row = lg.scan(g, "legs", {"incidents_log": str(log)}, base)
    assert row["verdict"] == "fail" and [x["line"] for x in row["lines"]] == [3]
    log.write_text("ERROR\n", encoding="utf-8")                # rotated: shorter than at the baseline
    row = lg.scan(g, "legs", {"incidents_log": str(log)}, base)
    assert row["lines"][0]["line"] == 1 and "read whole" in row["files"][0]["note"]
    assert lg.baseline(g, "legs", {}) == {}                    # a slot not set yet: read whole at the end


# ── on a platform leg ────────────────────────────────────────────────────────

class LoggingHost:
    """A host whose app writes an incidents log: `before` lines exist when the node starts, `after` lines come at
    launch. `lose` deletes the log before the gate reads it."""

    def __init__(self, log, before="", after="", lose=False, fail=""):
        self.log, self.before, self.after, self.lose, self.fail = log, before, after, lose, fail
        self.calls = []

    def _ok(self, name):
        self.calls.append(name)
        if name == self.fail:
            raise RuntimeError(f"{name} broke")
        return f"{name} ok"

    def boot(self, leg, t):
        self.log.write_text(self.before, encoding="utf-8")
        leg.vars["incidents_log"] = str(self.log)
        return self._ok("boot")

    def install(self, leg, t): return self._ok("install")
    def node(self, leg, t): return self._ok("node")

    def launch(self, leg, t):
        with self.log.open("a", encoding="utf-8") as fh:
            fh.write(self.after)
        if self.lose:
            self.log.unlink()
        return self._ok("launch")

    def health(self, leg, t): return self._ok("health")
    def entry(self, leg, t): return self._ok("entry")
    def teardown(self, leg, t): return self._ok("teardown")


def leg_run(tmp_path, host, g):
    clock = capped.MeshClock(capped.clamp(20))
    leg = pl.Leg("linux", tmp_path / "work" / "linux", tmp_path / "evidence" / "linux")
    suites = {"s": {"legs": "all", "cmd": "{python} -c pass"}}
    run = pl.LegRun(host, leg, pl.Request(mode="suite", suites=suites), tmp_path / "records", clock, root=tmp_path,
                    command=lambda argv, cwd, limit, log, env=None: (0, ""), log_gate=g)
    return run.run()


def test_a_leg_s_new_deny_line_fails_it_and_yesterday_s_does_not(tmp_path):
    host = LoggingHost(tmp_path / "incidents.log", before="ERROR from the last run\n",
                       after="INFO up\nCRITICAL db locked\n")
    doc = leg_run(tmp_path, host, gate())
    row = next(m for m in doc["mode"] if m["name"] == "log gate")
    assert doc["verdict"] == "fail" and row["verdict"] == "fail" and [x["line"] for x in row["lines"]] == [3]
    assert host.calls[-1] == "teardown"                         # read before the host's teardown
    host = LoggingHost(tmp_path / "incidents.log", before="ERROR from the last run\n", after="INFO up\n")
    assert leg_run(tmp_path, host, gate())["verdict"] == "pass"


def test_a_leg_whose_log_is_gone_is_an_error_not_a_pass(tmp_path):
    doc = leg_run(tmp_path, LoggingHost(tmp_path / "incidents.log", after="INFO\n", lose=True), gate())
    assert doc["verdict"] == "error" and "CANNOT CERTIFY" in doc["failure"]


def test_a_leg_that_never_reached_its_node_is_not_also_gated_and_no_gate_is_no_row(tmp_path):
    doc = leg_run(tmp_path, LoggingHost(tmp_path / "incidents.log", fail="install"), gate())
    assert not any(m["name"] == "log gate" for m in doc["mode"])
    doc = leg_run(tmp_path, LoggingHost(tmp_path / "incidents.log", after="ERROR\n"), None)
    assert doc["verdict"] == "pass" and not any(m["name"] == "log gate" for m in doc["mode"])


# ── in the mesh job (a roll's: tests/test_roll.py) ─────────────────────────────────────────

def mesh_spec(tmp_path, line: str, logs: list) -> None:
    code = f"print({line!r})"
    (tmp_path / "s.yaml").write_text(json.dumps({
        "harness_run": 1, "run": "s",
        "suites": {"noisy": {"cmd": f"{sys.executable} -c \"{code}\"", "format": "exit"}},
        "log_gate": {"deny": [r"\bERROR\b"], "allow": ["expected"], "mesh": logs}}), encoding="utf-8")


def mesh_go(tmp_path):
    return mj.native_provider({"mode": "suite", "spec": "s.yaml"}, capped.MeshClock(capped.clamp(10)),
                              tmp_path / "w", root=tmp_path, env={"PATH": os.environ["PATH"],
                                                                  mj.LOCAL_SERVER_ENV: sys.executable})


def test_a_mesh_suite_s_deny_line_fails_the_mesh_and_a_missing_log_is_an_error(tmp_path):
    mesh_spec(tmp_path, "ERROR the store lost a row", ["{work}/suites/*.log"])
    out = mesh_go(tmp_path)
    assert out["verdict"] == "fail" and out["suites"][0]["verdict"] == "pass"
    assert out["log_gate"]["lines"][0]["text"] == "ERROR the store lost a row"
    assert "log gate: 1 deny line(s)" in out["failure"]
    mesh_spec(tmp_path, "ERROR expected by the test", ["{work}/suites/*.log"])
    assert mesh_go(tmp_path)["verdict"] == "pass"
    mesh_spec(tmp_path, "fine", ["{work}/nodes/*/*.log"])
    out = mesh_go(tmp_path)
    assert out["verdict"] == "error" and "the glob matches no file" in out["failure"]



# ── the flood rule (CIRISAgent tools/qa_runner/runner.py, the WARNING flood) ──

FLOOD = {"match": "WARNING", "threshold": 50, "split": " - "}


def warnings(n: int, text: str = "[STORE_RESPONSE] No event found for thought") -> str:
    import uuid
    return "".join(f"2026-12-12 10:00:{i % 60:02d},{i:03d} - ciris_engine.store - WARNING - {text} "
                   f"{uuid.uuid4()} at {i:016x} round {i}\n" for i in range(n))


def flood_scan(tmp_path, text: str, flood=None):
    log = tmp_path / "incidents.log"
    log.write_text(text, encoding="utf-8")
    return lg.scan(gate(flood=flood or FLOOD), "legs", {"incidents_log": str(log)})


def test_fifty_copies_of_one_warning_with_varying_ids_is_a_flood(tmp_path):
    row = flood_scan(tmp_path, warnings(50))
    assert row["verdict"] == "fail" and row["floods"][0]["count"] == 50
    assert row["detail"].startswith("flood (50x): [STORE_RESPONSE] No event found for thought <id> at <hex>")
    assert row["lines"] == []                                     # no ERROR line: a deny-only gate passed this


def test_forty_nine_copies_is_not(tmp_path):
    assert flood_scan(tmp_path, warnings(49))["verdict"] == "pass"


def test_allow_listed_warnings_are_not_counted(tmp_path):
    row = flood_scan(tmp_path, warnings(60, "MOCK LLM fallback response"))
    assert row["verdict"] == "pass" and row["floods"] == []


def test_two_signatures_at_thirty_each_is_not_a_flood(tmp_path):
    assert flood_scan(tmp_path, warnings(30, "first kind") + warnings(30, "second kind"))["verdict"] == "pass"


def test_the_flood_reads_from_the_baseline_and_a_missing_log_is_an_error(tmp_path):
    log = tmp_path / "incidents.log"
    log.write_text(warnings(40), encoding="utf-8")
    g = gate(flood=FLOOD)
    base = lg.baseline(g, "legs", {"incidents_log": str(log)})
    with log.open("a", encoding="utf-8") as fh:
        fh.write(warnings(40))
    assert lg.scan(g, "legs", {"incidents_log": str(log)}, base)["verdict"] == "pass"       # 40 new, not 80
    assert lg.scan(g, "legs", {"incidents_log": str(tmp_path / "gone.log")})["verdict"] == "error"


@pytest.mark.parametrize("flood, want", [
    ({"match": "WARNING", "threshold": 1}, "flood.threshold is a whole number of 2 or more"),
    ({"match": "(WARN"}, "flood.match: '(WARN' is not a pattern"),
    ({"match": "WARNING", "window": 5}, "flood: unknown member(s) ['window']"),
    ({"threshold": 50}, "flood.match is a pattern"),
    ({"match": "WARNING", "normalize": "aggressive"}, "flood.normalize is `default` or `none`"),
])
def test_each_refusal_of_a_flood_rule_is_named(flood, want):
    with pytest.raises(lg.LogGateError) as e:
        lg.validate({**AGENT_LIKE, "flood": flood}, "gate.yaml")
    assert want in str(e.value)
