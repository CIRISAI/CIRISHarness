"""The call matrix with a fake consumer and a fake pair: no client, no node (docs/call-matrix.md).

The board's rules, each shown red on a planted defect: a wait that runs out is a failure, never a pass; a cell that
was asked for and that the consumer did not report is an `error`, not a pass and not dropped; a cell not asked for
is `not run`; a missing results file is an `error`. And the run's: the spec file is this user's only and is gone
when the run ends, however it ends; no session reaches the board, the record or the saved output."""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
import time
from pathlib import Path

import pytest

from ciris_harness import __main__ as entry
from ciris_harness import call_matrix as cm
from ciris_harness import harness_config as hc
from ciris_harness import run_record as rr
from ciris_harness import verdict as v

PY = sys.executable
FAKE = Path(__file__).resolve().parent / "fixtures" / "fake_matrix_consumer.py"
TOKENS = ("session-of-a-0123456789", "session-of-b-9876543210")
CELLS = [{"name": "call_setup", "what": "both join one call"}, {"name": "audio_only", "what": "each hears the other"},
         {"name": "video_640x480", "what": "a 640x480 camera is decoded 640x480"},
         {"name": "screen_share", "what": "a screen is shared beside the camera"},
         {"name": "call_again", "what": "with --call-per-cell: every call made after another connects"}]
#: The matrix without the two rows the consumer makes itself.
ASKABLE = ["audio_only", "video_640x480", "screen_share"]
NOT_RUN = [{"name": "a real camera", "why": "opening one asks the person for permission"}]


def matrix(root: Path, **over) -> dict:
    return {"cmd": f"{PY} {FAKE}", "cwd": ".", "root": root, "spec_env": "CIRIS_CALL_MATRIX", "title": "fake clients",
            "setup": "call_setup", "again": "call_again", "cells": CELLS, "not_run": NOT_RUN, **over}


class FakePair:
    """Two nodes that are not there: where they would answer, a session on each, a room."""

    def __init__(self, fail: str = "", left=(), not_gone=()):
        self.fail, self.downs, self.was_up, self.left, self.not_gone = fail, [], False, list(left), list(not_gone)

    def up(self) -> cm.PairUp:
        if self.fail:
            raise cm.MatrixError(self.fail)
        self.was_up = True
        return cm.PairUp(a_url="http://127.0.0.1:5001", b_url="http://127.0.0.1:5003", room="group-r",
                         a_token=TOKENS[0], b_token=TOKENS[1], server="9.9.9")

    def down(self, keep: bool) -> dict:
        self.downs.append(keep)
        return {"left_alone": self.left, "not_gone": self.not_gone}


def go(tmp_path, do=None, asked=None, pair=None, **kw):
    """One run: (exit code, the board, the record, the pair)."""
    m = kw.pop("matrix", None) or matrix(tmp_path)
    pair = pair or FakePair()
    said: list = []
    env = {**os.environ, "FAKE_CONSUMER": json.dumps({"setup": "call_setup", "again": "call_again", **(do or {})})}
    code = cm.run(m, cm.pick(m, asked, kw.get("call_per_cell", False)), tmp_path / "work", pair, env=env,
                  log=said.append, **kw)
    return code, "\n".join(said), json.loads((tmp_path / "work" / "record.json").read_text()), pair


def rows(record: dict) -> dict:
    return {r["name"]: r for r in record["matrix"]["rows"]}


def every_asked_row_is_an_error(record: dict) -> bool:
    """A one-call run asks for every row but the again row, which stays `not run`."""
    got = {n: r["status"] for n, r in rows(record).items()}
    return got == {"call_setup": "error", **dict.fromkeys(ASKABLE, "error"), "call_again": "not run"}


def verdict_without_results(tmp_path) -> str:
    return go(tmp_path / "nothing", {"omit": ["call_setup", *ASKABLE]})[2]["verdict"]


# ── a run that is green, and what it leaves ──────────────────────────────────

def test_every_cell_ran_is_a_pass_and_the_record_names_the_engine_and_the_server(tmp_path):
    seen = tmp_path / "seen.json"
    code, text, rec, pair = go(tmp_path, {"seen": str(seen)})
    assert code == 0 and rec["verdict"] == "pass" and rec["ok"] is True
    assert [r["status"] for r in rec["matrix"]["rows"]] == ["ran"] * 4 + ["not run"]
    assert "call matrix: fake clients (ciris-server 9.9.9), every cell in one call" in text
    assert "  not run  call_again: every cell was run in one call; --call-per-cell makes each a call of its own" in text
    assert "  ran      audio_only (2 s): each hears the other" in text and "           frames: 30" in text
    assert "  not run  a real camera: opening one asks the person for permission" in text
    assert "4 ran, 0 failed, 0 error, 2 not run: pass" in text, "one call is the whole matrix: its own row is not a gap"
    assert rec["harness"]["version"] == rr.engine_version()["version"] and rec["harness"]["engine"]["name"] == "ciris-harness"
    assert rec["components"]["server"]["version"] == "9.9.9"
    assert rec["command"] == "call-matrix" and v.status_of(rec) == ("pass", "")
    assert (tmp_path / "work" / "board.txt").read_text().strip() == text.split("\nboard: ")[0].split("\n", 1)[1].strip()
    # what the consumer was handed: this user's file only, the nodes, the room, the cells without the setup cell
    got = json.loads(seen.read_text())
    assert got["mode"] == 0o600 and got["has_tokens"]
    assert got["spec"]["schema"] == cm.SCHEMA and got["spec"]["room"] == "group-r"
    assert got["spec"]["a"]["url"] == "http://127.0.0.1:5001" and got["spec"]["b"]["url"] == "http://127.0.0.1:5003"
    assert got["spec"]["cells"] == ["audio_only", "video_640x480", "screen_share"]
    assert (got["spec"]["call_per_cell"], got["spec"]["wait_between_calls_s"]) == (False, 0.0)
    assert Path(got["cwd"]).resolve() == tmp_path.resolve()
    # and what is left: no spec file, the nodes stopped
    assert not (tmp_path / "work" / "matrix.json").exists() and pair.downs == [False]


def test_call_per_cell_and_the_wait_reach_the_consumer_and_the_record(tmp_path):
    seen = tmp_path / "seen.json"
    code, text, rec, pair = go(tmp_path, {"seen": str(seen)}, call_per_cell=True, wait_between_calls=20, keep=True)
    spec = json.loads(seen.read_text())["spec"]
    assert (spec["call_per_cell"], spec["wait_between_calls_s"]) == (True, 20.0)
    assert spec["cells"] == ASKABLE, "the consumer is never handed the rows it makes itself"
    assert "a call per cell, each made 20 s after the call before was left" in text
    assert rows(rec)["call_again"]["status"] == "ran" and rec["verdict"] == "pass"
    assert (rec["request"]["call_per_cell"], rec["request"]["wait_between_calls_s"]) == (True, 20.0)
    assert rows(rec)["audio_only"]["measured"]["call_per_cell"] is True
    assert code == 0 and pair.downs == [True], "--keep reaches the pair: the homes stay, the nodes still stop"


def test_a_call_made_again_that_did_not_connect_is_red_and_a_missing_again_row_is_an_error(tmp_path):
    why = "2 of 3 calls made 0 s after the call before did not connect"
    code, text, rec, _ = go(tmp_path, {"report": {"call_again": "failed"}, "failure": {"call_again": why}},
                            call_per_cell=True)
    assert code == 1 and rec["verdict"] == "fail" and f"what failed: {why}" in text
    # asked for (a call-per-cell run always asks) and not reported: an error, as for any row
    code, text, rec, _ = go(tmp_path / "b", {"again": ""}, call_per_cell=True)
    assert code == 1 and rec["verdict"] == "error"
    assert "  error    call_again: asked for, and the consumer gave no result for it" in text


# ── the board's rules, each on a planted defect ──────────────────────────────

def test_a_wait_that_ran_out_is_a_failure_never_a_pass(tmp_path):
    why = "waited 40 s for B to decode 30 pictures from A (decoded 3)"
    code, text, rec, _ = go(tmp_path, {"report": {"video_640x480": "failed"}, "failure": {"video_640x480": why}})
    assert code == 1 and rec["verdict"] == "fail" and rec["ok"] is False
    assert rows(rec)["video_640x480"]["status"] == "FAILED"
    assert f"  FAILED   video_640x480 (2 s): a 640x480 camera is decoded 640x480\n           what failed: {why}" in text
    assert "3 ran, 1 failed" in text and "cells video_640x480" in rec["failure"]
    # the same run without the plant is green: it is the cell that makes it red
    assert go(tmp_path / "clean")[0] == 0


def test_a_cell_asked_for_and_not_reported_is_an_error_not_a_pass_and_not_dropped(tmp_path):
    code, text, rec, _ = go(tmp_path, {"omit": ["screen_share"]})
    assert code == 1 and rec["verdict"] == "error"
    assert rows(rec)["screen_share"]["status"] == "error"
    assert "  error    screen_share: asked for, and the consumer gave no result for it" in text
    assert [r["name"] for r in rec["matrix"]["rows"]] == [c["name"] for c in CELLS], "every cell keeps its row"
    assert "3 ran, 0 failed, 1 error" in text
    # the same plant, the old way round: a consumer that reports nothing at all is not four passes
    assert verdict_without_results(tmp_path) == "error"


def test_a_cell_not_asked_for_is_not_run_and_the_run_is_not_a_pass(tmp_path):
    code, text, rec, _ = go(tmp_path, asked="audio_only")
    assert rec["request"]["cells"] == ["call_setup", "audio_only"], "the setup cell is always asked for"
    assert {n: r["status"] for n, r in rows(rec).items()} == {
        "call_setup": "ran", "audio_only": "ran", "video_640x480": "not run", "screen_share": "not run",
        "call_again": "not run"}
    assert "  not run  screen_share: not asked for in this run" in text
    assert code == 0 and rec["verdict"] == "unimplemented" and rec["ok"] is False, "a part of the matrix is not the matrix"
    assert v.status_of(rec)[0] == "unimplemented"


def test_a_missing_results_file_is_an_error(tmp_path):
    code, text, rec, _ = go(tmp_path, {"no_results": True, "exit": 3})
    assert code == 1 and rec["verdict"] == "error"
    assert every_asked_row_is_an_error(rec)
    assert "the consumer's command wrote no results file (results.json); the command exited 3" in text
    assert "asked for, and the consumer gave no result for it (the consumer's command wrote no results file" in text
    assert "0 ran, 0 failed, 5 error" in text, "four rows and the run's own line"


def test_a_results_file_that_is_not_json_is_an_error(tmp_path):
    code, text, rec, _ = go(tmp_path, {"bad_results": True})
    assert code == 1 and rec["verdict"] == "error" and "the results file is not JSON" in text


def test_a_results_file_left_by_an_earlier_run_is_never_read(tmp_path):
    (tmp_path / "work").mkdir()
    (tmp_path / "work" / "results.json").write_text(json.dumps({"cells": [
        {"name": c["name"], "status": "ran"} for c in CELLS]}))
    code, _, rec, _ = go(tmp_path, {"no_results": True})
    assert code == 1 and every_asked_row_is_an_error(rec)


def test_a_command_that_runs_out_of_time_is_stopped_and_is_an_error(tmp_path):
    t0 = time.monotonic()
    code, text, rec, pair = go(tmp_path, {"sleep": 60}, timeout=1.5)
    assert time.monotonic() - t0 < 30, "the command was stopped, not waited for"
    assert code == 1 and rec["verdict"] == "error"
    assert "the consumer's command ran out of its 2 s and was stopped" in text
    assert every_asked_row_is_an_error(rec)
    assert not (tmp_path / "work" / "matrix.json").exists() and pair.downs == [False]


def test_a_word_that_is_not_ran_or_failed_is_an_error(tmp_path):
    code, text, rec, _ = go(tmp_path, {"report": {"audio_only": "skipped", "screen_share": "passed"}})
    assert code == 1 and rec["verdict"] == "error"
    assert rows(rec)["audio_only"]["status"] == rows(rec)["screen_share"]["status"] == "error"
    assert "the consumer reported status 'skipped'; a cell is ran or failed" in text


def test_a_cell_reported_twice_or_unknown_to_the_matrix_is_an_error(tmp_path):
    extra = [{"name": "audio_only", "status": "ran"}, {"name": "video_4k", "status": "ran"}, "nonsense"]
    code, text, rec, _ = go(tmp_path, {"extra": extra})
    assert code == 1 and rec["verdict"] == "error"
    assert rows(rec)["audio_only"]["detail"] == "the consumer reported this cell twice"
    assert "  error    video_4k: the consumer reported a cell the matrix does not have" in text


def test_an_exit_code_with_no_failed_cell_is_an_error(tmp_path):
    code, text, rec, _ = go(tmp_path, {"exit": 1})
    assert code == 1 and rec["verdict"] == "error"
    assert "the consumer's command exited 1 though no cell it reported failed" in text
    # with a failed cell the exit code is the consumer's own way of saying so: one red, a `fail`
    code, _, rec, _ = go(tmp_path / "b", {"exit": 1, "report": {"audio_only": "failed"}})
    assert code == 1 and rec["verdict"] == "fail" and rec["matrix"]["problems"] == []


def test_the_nodes_not_coming_up_is_an_error_and_nothing_is_run(tmp_path):
    pair = FakePair(fail="the two nodes did not come up paired: `server pair_room` said FAIL")
    code, text, rec, _ = go(tmp_path, {"seen": str(tmp_path / "seen.json")}, pair=pair)
    assert code == 1 and rec["verdict"] == "error" and not (tmp_path / "seen.json").exists()
    assert "  error    the two nodes did not come up paired" in text
    assert "asked for, and the consumer gave no result for it (the two nodes did not come up)" in text
    assert rec["components"]["server"]["version"] == "?" and pair.downs == [False]


# ── however the run ends ─────────────────────────────────────────────────────

def test_the_spec_file_is_gone_and_the_nodes_stopped_when_the_run_is_interrupted(tmp_path, monkeypatch):
    seen = {}

    def interrupted(argv, cwd, env, timeout, log, secrets=()):
        spec = Path(env["CIRIS_CALL_MATRIX"])
        seen["mode"], seen["there"] = spec.stat().st_mode & 0o777, spec.is_file()
        raise KeyboardInterrupt

    monkeypatch.setattr(cm, "run_consumer", interrupted)
    pair = FakePair()
    m = matrix(tmp_path)
    with pytest.raises(KeyboardInterrupt):
        cm.run(m, cm.pick(m, None), tmp_path / "work", pair, log=lambda _s: None)
    assert seen == {"mode": 0o600, "there": True}
    assert not (tmp_path / "work" / "matrix.json").exists() and pair.downs == [False]


def test_a_session_in_results_written_before_an_interrupt_does_not_outlive_the_run(tmp_path, monkeypatch):
    """The planted defect: the command quotes a session in a failure, writes its results, and is then interrupted."""
    def interrupted(argv, cwd, env, timeout, log, secrets=()):
        spec = json.loads(Path(env["CIRIS_CALL_MATRIX"]).read_text())
        Path(spec["results"]).write_text(json.dumps({"cells": [
            {"name": "audio_only", "status": "failed", "failure": f"401 with {spec['b']['token']}"}]}))
        raise KeyboardInterrupt

    monkeypatch.setattr(cm, "run_consumer", interrupted)
    m = matrix(tmp_path)
    with pytest.raises(KeyboardInterrupt):
        cm.run(m, cm.pick(m, None), tmp_path / "work", FakePair(), log=lambda _s: None)
    left = (tmp_path / "work" / "results.json").read_text()
    assert TOKENS[1] not in left and "401 with [redacted]" in left


class LeakyPair(FakePair):
    """A pair whose own output and whose nodes' logs hold a session, as a careless tool or a node might write one."""

    def __init__(self, work: Path):
        super().__init__()
        self.work = work

    def up(self) -> cm.PairUp:
        (self.work / "mesh" / "alice").mkdir(parents=True)
        (self.work / "pair.txt").write_text(f"claimed; session {TOKENS[0]}\n")
        (self.work / "mesh" / "report.json").write_text(json.dumps({"verdict": "PASS", "token": TOKENS[1]}))
        (self.work / "mesh" / "alice" / "node.log").write_text(f"auth ok bearer={TOKENS[0]}\nnothing else\n")
        return super().up()


@pytest.mark.parametrize("interrupted", [False, True])
def test_no_text_the_run_leaves_holds_a_session_however_it_ends(tmp_path, monkeypatch, interrupted):
    work = tmp_path / "work"
    work.mkdir()
    pair = LeakyPair(work)
    if interrupted:
        monkeypatch.setattr(cm, "run_consumer", lambda *a, **k: (_ for _ in ()).throw(KeyboardInterrupt()))
        m = matrix(tmp_path)
        with pytest.raises(KeyboardInterrupt):
            cm.run(m, cm.pick(m, None), work, pair, log=lambda _s: None)
    else:
        assert go(tmp_path, {"say_token": True}, pair=pair)[0] == 0
    texts = [f for f in work.rglob("*") if f.is_file()]
    assert {"pair.txt", "report.json", "node.log"} <= {f.name for f in texts}
    for f in texts:
        assert not any(t in f.read_text() for t in TOKENS), f.name
    assert "bearer=[redacted]\nnothing else" in (work / "mesh" / "alice" / "node.log").read_text()
    assert pair.downs == [False]


def test_a_node_that_could_not_be_told_to_be_this_runs_is_said_and_the_run_is_an_error(tmp_path):
    pair = FakePair(left=[{"node": "bob", "pid": 4242, "why": "its command line does not name this run's node directory"}])
    code, text, rec, _ = go(tmp_path, pair=pair)
    assert code == 1 and rec["verdict"] == "error", "a node may still be running: every cell ran, and it is not a pass"
    assert "not stopped, because it could not be told to be this run's node: bob (process 4242: its command line" in text


def test_a_node_not_gone_after_its_kill_is_said_and_the_run_is_an_error(tmp_path):
    """The planted defect: a node that was killed and is still there. Every cell ran, so a board that only reads the
    cells says pass, and the node is found by the next run on this directory or not at all."""
    row = "SIGTERM, SIGKILL after 30 s, not gone 10 s after SIGKILL"
    code, text, rec, _ = go(tmp_path, pair=FakePair(not_gone=[{"node": "bob", "pid": 4242, "result": row}]))
    assert code == 1 and rec["verdict"] == "error", "a node is still there: it is not a pass"
    assert f"not gone after it was killed: bob (process 4242: {row})" in text
    # and with nothing left behind the same run is a pass: it is the node that makes it an error
    assert go(tmp_path / "clean", pair=FakePair())[0] == 0


def test_an_interrupted_command_does_not_outlive_the_run(tmp_path):
    pid_file = tmp_path / "pid"
    script = tmp_path / "long.py"
    script.write_text("import os, sys, time\nopen(sys.argv[1], 'w').write(str(os.getpid()))\ntime.sleep(120)\n")
    proc_wait = subprocess.Popen.wait

    def wait(self, timeout=None):
        if timeout and timeout > 100:              # the engine's wait for the consumer: the person presses Ctrl-C
            deadline = time.monotonic() + 20
            while not pid_file.exists() and time.monotonic() < deadline:
                time.sleep(0.05)
            raise KeyboardInterrupt
        return proc_wait(self, timeout)

    orig = subprocess.Popen.wait
    subprocess.Popen.wait = wait
    try:
        with pytest.raises(KeyboardInterrupt):
            cm.run_consumer([PY, str(script), str(pid_file)], tmp_path, dict(os.environ), 500, tmp_path / "out.txt")
    finally:
        subprocess.Popen.wait = orig
    pid = int(pid_file.read_text())

    def alive() -> bool:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        return True

    deadline = time.monotonic() + 10
    while alive() and time.monotonic() < deadline:
        time.sleep(0.1)
    assert not alive()


def test_a_spec_file_is_never_wider_than_its_owner_even_over_an_old_one(tmp_path):
    spec = tmp_path / "matrix.json"
    spec.write_text("an earlier run's")
    spec.chmod(0o644)
    cm.write_spec(spec, FakePair().up(), ["audio_only"], tmp_path / "results.json", False, 0)
    assert spec.stat().st_mode & 0o777 == 0o600 and json.loads(spec.read_text())["a"]["token"] == TOKENS[0]


def test_a_reused_directory_does_not_lend_its_wider_files_to_the_run(tmp_path):
    """The planted defect: an earlier run, or another tool, left these files readable by everyone. Opened for
    truncation they keep that, and what the command prints could be read by others until the run's end."""
    work = tmp_path / "work"
    work.mkdir()
    for name in ("consumer.txt", "results.json", "matrix.json"):
        (work / name).write_text("an earlier run's")
        (work / name).chmod(0o644)
    seen = tmp_path / "seen.json"
    code, _, _, _ = go(tmp_path, {"seen": str(seen), "say_token": True})
    during = json.loads(seen.read_text())["modes"]
    assert during == {"consumer.txt": 0o600, "matrix.json": 0o600, "results.json": 0o600}, "while the command ran"
    assert code == 0
    assert {n: (work / n).stat().st_mode & 0o777 for n in ("consumer.txt", "results.json")} == {
        "consumer.txt": 0o600, "results.json": 0o600}


def test_a_results_file_the_command_replaced_with_a_wider_one_is_narrowed_when_the_run_ends(tmp_path, monkeypatch):
    def replaces(argv, cwd, env, timeout, log, secrets=()):
        results = Path(json.loads(Path(env["CIRIS_CALL_MATRIX"]).read_text())["results"])
        results.unlink()
        results.write_text(json.dumps({"cells": [{"name": c["name"], "status": "ran"} for c in CELLS[:-1]]}))
        results.chmod(0o644)
        return {"returncode": 0, "seconds": 1.0, "problem": ""}

    monkeypatch.setattr(cm, "run_consumer", replaces)
    m = matrix(tmp_path)
    assert cm.run(m, cm.pick(m, None), tmp_path / "work", FakePair(), log=lambda _s: None) == 0
    assert (tmp_path / "work" / "results.json").stat().st_mode & 0o777 == 0o600


def test_no_session_reaches_the_board_the_record_or_the_saved_output(tmp_path):
    code, text, rec, _ = go(tmp_path, {"say_token": True, "report": {"audio_only": "failed"},
                                       "failure": {"audio_only": f"401 with {TOKENS[1]}"}})
    out = (tmp_path / "work" / "consumer.txt").read_text()
    assert "joining with Authorization: Bearer [redacted] and again [redacted]" in out
    assert (tmp_path / "work" / "consumer.txt").stat().st_mode & 0o777 == 0o600
    record = (tmp_path / "work" / "record.json").read_text()
    for t in TOKENS:
        assert t not in out and t not in record and t not in (tmp_path / "work" / "results.json").read_text()
    assert "401 with [redacted]" in record
    # the board is printed from the rows before the record redacts them, so it is checked by itself
    assert TOKENS[1] not in text and TOKENS[1] not in (tmp_path / "work" / "board.txt").read_text()
    assert code == 1


# ── which cells ──────────────────────────────────────────────────────────────

def test_an_unknown_cell_is_refused_not_skipped(tmp_path):
    m = matrix(tmp_path)
    with pytest.raises(hc.HarnessError, match=r"no such cell: video_4k \(cells: audio_only, video_640x480, screen_share\)$"):
        cm.pick(m, "audio_only,video_4k")
    assert cm.pick(m, "screen_share,audio_only") == ["call_setup", "audio_only", "screen_share"], "the matrix's order"
    assert cm.pick(m, None) == ["call_setup", *ASKABLE]
    assert cm.pick(matrix(tmp_path, setup="", again=""), "audio_only") == ["audio_only"]
    # the again row is a row of a call-per-cell run and of no other, and neither own row is asked for by name
    assert cm.pick(m, None, call_per_cell=True) == [c["name"] for c in CELLS]
    assert cm.pick(m, "audio_only", call_per_cell=True) == ["call_setup", "audio_only", "call_again"]
    for own in ("call_again", "call_setup"):
        with pytest.raises(hc.HarnessError, match=f"no such cell: {own} .*is the run's own row"):
            cm.pick(m, own, call_per_cell=True)


# ── the manifest member ──────────────────────────────────────────────────────

def manifest(tmp_path: Path, member, version: int = 2) -> Path:
    (tmp_path / "client").mkdir(exist_ok=True)
    p = tmp_path / hc.MANIFEST_NAME
    p.write_text(json.dumps({"harness": version, "host": "T", "call_matrix": member}), encoding="utf-8")
    return p


MEMBER = {"cmd": f"{PY} {FAKE}", "cwd": "client", "setup": "call_setup", "again": "call_again",
          "title": "fake clients", "cells": CELLS, "not_run": NOT_RUN}


def test_the_member_resolves_with_its_defaults_and_is_named_in_the_configuration(tmp_path):
    cfg = hc.HarnessConfig.resolve(manifest=manifest(tmp_path, MEMBER), env={})
    m = cfg.call_matrix
    assert (m["cwd"], m["root"], m["spec_env"], m["setup"]) == ("client", tmp_path, "CIRIS_CALL_MATRIX", "call_setup")
    assert m["again"] == "call_again"
    assert m["cells"] == CELLS and m["not_run"] == NOT_RUN
    assert "root" not in cfg.as_dict()["call_matrix"] and cfg.as_dict()["call_matrix"]["cwd"] == "client"
    assert "call_matrix" in hc.V2_MEMBERS and "call_matrix" in hc.ENGINE_MODULES


@pytest.mark.parametrize("change,says", [
    ({"gradle": "x"}, r"unknown key\(s\) \['gradle'\]"),
    ({"cmd": ""}, "`cmd` is required"),
    ({"cmd": "./gradlew test | tee out"}, r"run without a shell; it contains \['\|'\]"),
    ({"cmd": "sh -c 'unclosed"}, "`cmd` does not split into words"),
    ({"cwd": "../elsewhere"}, "`cwd` is a directory relative to the manifest, inside it"),
    ({"cwd": "nowhere"}, "which is not a directory"),
    ({"cells": []}, "`cells` is required and names at least one cell"),
    ({"cells": {"audio_only": "x"}}, "`cells` is a list of"),
    ({"cells": [{"name": "audio_only"}]}, r"`cells\[0\]` is"),
    ({"cells": [{"name": "Audio Only", "what": "x"}]}, r"`cells\[0\].name` is lower case"),
    ({"cells": CELLS + [CELLS[1]]}, "`cells` names 'audio_only' twice"),
    ({"setup": "warm_up"}, "`setup` names 'warm_up', which is not one of `cells`"),
    ({"again": "once_more"}, "`again` names 'once_more', which is not one of `cells`"),
    ({"again": "call_setup"}, "`setup` and `again` both name 'call_setup'"),
    ({"cells": [CELLS[0], CELLS[-1]]}, "`cells` names only the command's own rows"),
    ({"not_run": [{"name": "audio_only", "why": "x"}]}, r"\['audio_only'\] are in `cells` and in `not_run`"),
    ({"not_run": [{"name": "a camera", "why": ""}]}, r"`not_run\[0\]`: `name` and `why` are non-empty"),
    ({"spec_env": "matrix"}, "`spec_env` is an environment variable's name"),
    ({"spec_env": "CIRIS_HARNESS_CALL_MATRIX"}, "names that start with CIRIS_HARNESS_ are the manifest"),
    ({"title": 3}, "`title` is a string"),
])
def test_each_wrong_member_is_refused_by_name(tmp_path, change, says):
    with pytest.raises(hc.HarnessError, match="harness member `call_matrix`.*" + says):
        hc.HarnessConfig.resolve(manifest=manifest(tmp_path, {**MEMBER, **change}), env={})


def test_the_member_is_a_version_2_member(tmp_path):
    with pytest.raises(hc.HarnessError, match=r"\['call_matrix'\] are manifest version 2 members"):
        hc.load_manifest(manifest(tmp_path, MEMBER, version=1))


# ── the command line ─────────────────────────────────────────────────────────

@pytest.fixture()
def fake_pair(monkeypatch):
    made = []

    def make(binary, work):
        made.append(FakePair())
        return made[-1]

    monkeypatch.setattr(cm, "ScenarioPair", make)
    return made


def test_the_command_runs_the_manifests_matrix(tmp_path, fake_pair, monkeypatch, capsys):
    monkeypatch.setenv("FAKE_CONSUMER", json.dumps({"setup": "call_setup", "again": "call_again",
                                                    "seen": str(tmp_path / "seen.json")}))
    code = entry.main(["call-matrix", "--node-binary", PY, "--work", str(tmp_path / "w"), "--manifest",
                       str(manifest(tmp_path, MEMBER)), "--cells", "audio_only", "--call-per-cell",
                       "--wait-between-calls", "3", "--keep", "--wrap", "/usr/bin/env FAKE_WRAPPED=1"])
    out = capsys.readouterr().out
    assert code == 0, out
    assert "call matrix: fake clients (ciris-server 9.9.9), a call per cell, each made 3 s after" in out
    assert "3 ran, 0 failed, 0 error, 3 not run: unimplemented" in out
    seen = json.loads((tmp_path / "seen.json").read_text())
    assert Path(seen["cwd"]).resolve() == (tmp_path / "client").resolve(), "the command runs in the member's cwd"
    assert seen["spec"]["cells"] == ["audio_only"] and seen["spec"]["call_per_cell"] is True
    rec = json.loads((tmp_path / "w" / "record.json").read_text())
    assert rec["request"]["cmd"][:3] == ["/usr/bin/env", "FAKE_WRAPPED=1", PY], "--wrap goes before the command"
    # where the command ran, in full, and as the manifest names it
    assert rec["request"]["cwd"] == str((tmp_path / "client").resolve())
    assert (rec["request"]["cwd_from"], rec["request"]["cwd_in_manifest"]) == ("manifest", "client")
    assert rec["harness"]["config"]["host"] == "T" and rec["components"]["server"]["binary_sha256"]
    assert fake_pair[0].downs == [True]


def test_the_command_takes_the_matrix_from_flags_where_there_is_no_manifest(tmp_path, fake_pair, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("CIRIS_HARNESS_MANIFEST", raising=False)
    monkeypatch.setenv("FAKE_CONSUMER", json.dumps({"spec_env": "MY_MATRIX", "report": {"two": "failed"}}))
    argv = ["call-matrix", "--node-binary", PY, "--work", str(tmp_path / "w"), "--cmd", f"{PY} {FAKE}",
            "--spec-env", "MY_MATRIX", "--cells", "one,two"]
    assert entry.main(argv) == 1
    out = capsys.readouterr().out
    assert "  ran      one (2 s)" in out and "  FAILED   two (2 s)" in out
    # and each thing it cannot run without is said, with exit code 2 and no node started
    for bad, says in ((argv[:-2], "--cells names the cells"),
                      (argv[:5] + ["--cells", "one"], "no --cmd was given"),
                      (argv + ["--timeout", "0"], "--timeout is more than 0"),
                      (argv + ["--wait-between-calls", "20"], "without --call-per-cell there is one call")):
        assert entry.main(bad) == 2
        assert says in capsys.readouterr().err
    assert len(fake_pair) == 1


def test_the_record_says_where_the_command_ran_when_a_flag_says_where(tmp_path, fake_pair, monkeypatch, capsys):
    """The planted defect: with --cwd the record said `.`, which is nowhere."""
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    seen = tmp_path / "seen.json"
    monkeypatch.setenv("FAKE_CONSUMER", json.dumps({"setup": "call_setup", "seen": str(seen)}))
    base = ["call-matrix", "--node-binary", PY, "--cells", "audio_only", "--cwd", str(elsewhere)]
    # over a manifest's own `cwd`
    assert entry.main([*base, "--work", str(tmp_path / "w1"), "--manifest", str(manifest(tmp_path, MEMBER))]) == 0
    # and with no manifest at all
    monkeypatch.chdir(tmp_path / "client")
    (tmp_path / hc.MANIFEST_NAME).unlink()
    monkeypatch.delenv("CIRIS_HARNESS_MANIFEST", raising=False)
    monkeypatch.setenv("FAKE_CONSUMER", json.dumps({"seen": str(seen)}))      # flags name no setup row
    assert entry.main([*base, "--work", str(tmp_path / "w2"), "--cmd", f"{PY} {FAKE}"]) == 0
    capsys.readouterr()
    for w in ("w1", "w2"):
        request = json.loads((tmp_path / w / "record.json").read_text())["request"]
        assert request["cwd"] == str(elsewhere.resolve()) and request["cwd"] != "."
        assert (request["cwd_from"], request["cwd_in_manifest"]) == ("--cwd", None)
    assert Path(json.loads(seen.read_text())["cwd"]).resolve() == elsewhere.resolve(), "and it is where it did run"
    assert entry.main([*base[:-1], str(tmp_path / "nowhere"), "--work", str(tmp_path / "w3"), "--manifest",
                       str(manifest(tmp_path, MEMBER))]) == 2
    assert "which is not a directory" in capsys.readouterr().err


def test_a_system_that_cannot_stop_the_nodes_is_refused_before_anything_starts(tmp_path, fake_pair, monkeypatch, capsys):
    """Windows has no process groups and no `ps`; a slim container may have no `ps`. A pair brought up there could
    not be told from other programs or stopped, so none is."""
    assert cm.cannot_stop_nodes(which=lambda _n: "/bin/ps", groups=True) == ""
    assert "no process groups" in cm.cannot_stop_nodes(groups=False) and "CIRISHarness#66" in cm.cannot_stop_nodes(groups=False)
    assert "needs `ps`" in cm.cannot_stop_nodes(which=lambda _n: None, groups=True)
    monkeypatch.setattr(cm, "cannot_stop_nodes", lambda: "the call matrix does not run on this system yet")
    code = entry.main(["call-matrix", "--node-binary", PY, "--work", str(tmp_path / "w"), "--manifest",
                       str(manifest(tmp_path, MEMBER))])
    assert code == 2 and "does not run on this system yet" in capsys.readouterr().err
    assert fake_pair == [] and not (tmp_path / "w").exists(), "no pair, no directory, nothing launched"


def test_the_pair_itself_starts_nothing_where_it_could_not_stop_it(tmp_path, pair_of, monkeypatch):
    pair, calls, procs = pair_of()
    monkeypatch.setattr(cm, "cannot_stop_nodes", lambda: "no process groups")
    with pytest.raises(cm.MatrixError, match="no process groups"):
        pair.up()
    assert calls == [] and procs == {} and not (tmp_path / "mesh").exists()


def test_an_unknown_cell_on_the_command_line_starts_nothing(tmp_path, fake_pair, capsys):
    code = entry.main(["call-matrix", "--node-binary", PY, "--work", str(tmp_path / "w"), "--manifest",
                       str(manifest(tmp_path, MEMBER)), "--cells", "video_4k"])
    assert code == 2 and "no such cell: video_4k" in capsys.readouterr().err and fake_pair == []


# ── the pair, from the package's own scenario ────────────────────────────────

#: A node as the pair's teardown meets it: a process in a group of its own that says when it is up. `stubborn`
#: ignores the first signal, as a node stuck in its shutdown does.
NODE = """import signal, sys, time
if sys.argv[2] == "stubborn":
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
open(sys.argv[1], "w").write("up")
time.sleep(300)
"""


def scenario(tmp_path, verdict="PASS", code=0, tokens=("ta-0123456789", "tb-0123456789"), report=True, stubborn=""):
    """A `run` that leaves what `ciris-harness server pair_room --keep` leaves: two processes, each in a group of
    its own with its pidfile, a session file and a home each, and the report. Returns it, the commands it was
    given, and the processes."""
    calls, procs = [], {}
    script = tmp_path / "node.py"
    script.write_text(NODE)

    def run(cmd, **kw):
        calls.append(cmd)
        mesh = Path(cmd[cmd.index("--work") + 1])
        nodes = {}
        for name, token in zip(("alice", "bob"), tokens):
            (mesh / name / "home").mkdir(parents=True)
            (mesh / name / "home" / "key").write_text("k")
            (mesh / name / "node.log").write_text("log")
            up = mesh / name / "up"
            procs[name] = subprocess.Popen([PY, str(script), str(up), "stubborn" if name == stubborn else "plain"],
                                           start_new_session=True)
            deadline = time.monotonic() + 20
            while not up.exists() and time.monotonic() < deadline:
                time.sleep(0.02)
            (mesh / name / "pid").write_text(str(procs[name].pid))
            if token:
                (mesh / name / "token").write_text(token + "\n")
            nodes[name] = {"url": f"http://127.0.0.1:1/{name}", "canonical": False,
                           "token_file": str(mesh / name / "token")}
        if report:
            (mesh / "report.json").write_text(json.dumps({"verdict": verdict, "failures": ["codes:linked_NOT"],
                                                          "values": {"room": "group-r"}, "nodes": nodes}))
        return subprocess.CompletedProcess(cmd, code)
    return run, calls, procs


@pytest.fixture()
def pair_of(tmp_path, monkeypatch):
    """Make a pair from a fake scenario; whatever a test leaves running is stopped after it."""
    monkeypatch.setattr(cm, "STOP_GRACE_S", 1.0)
    started = []

    def make(**kw):
        run, calls, procs = scenario(tmp_path, **kw)
        started.append(procs)
        pair = cm.ScenarioPair(Path(PY), tmp_path, run=run)
        pair._calls = calls
        return pair, calls, procs

    yield make
    for procs in started:
        for p in procs.values():
            if p.poll() is None:
                p.kill()
                p.wait(timeout=10)


def test_the_pair_is_the_packages_own_scenario_left_running_with_minted_key_ids(tmp_path, pair_of):
    pair, calls, procs = pair_of()
    up = pair.up()
    assert calls[0][1:5] == ["-m", "ciris_harness", "server", "pair_room"]
    assert {"--keep", "--mint-key-ids"} <= set(calls[0]) and calls[0][calls[0].index("--work") + 1] == str(tmp_path / "mesh")
    assert (up.a_url, up.b_url, up.room) == ("http://127.0.0.1:1/alice", "http://127.0.0.1:1/bob", "group-r")
    assert up.secrets() == ("ta-0123456789", "tb-0123456789") and "ta-0123456789" not in repr(up)
    assert all(p.poll() is None for p in procs.values()), "the nodes are left running for the consumer"
    did = pair.down(keep=False)
    assert all(p.poll() is not None for p in procs.values()), "and stopped when the run ends"
    assert [x["result"] for x in did["processes"]] == ["SIGTERM", "SIGTERM"]
    mesh = tmp_path / "mesh"
    assert not list(mesh.glob("*/token")) and not list(mesh.glob("*/home")) and not list(mesh.glob("*/pid"))
    assert (mesh / "alice" / "node.log").is_file(), "the logs stay"
    assert not (mesh / "harness-state.json").exists(), "no registry is left to name these groups to a later run"
    assert pair.down(keep=False)["processes"] == [], "a second call finds nothing of its own and signals nothing"


def test_a_node_that_ignores_the_first_signal_is_still_gone(tmp_path, pair_of):
    """The planted defect: a node stuck in its shutdown. A stop that only asks would leave it holding its ports."""
    pair, _, procs = pair_of(stubborn="bob")
    pair.up()
    did = pair.down(keep=False)
    assert procs["alice"].poll() is not None and procs["bob"].poll() is not None
    assert sorted(x["result"] for x in did["processes"]) == ["SIGTERM", "SIGTERM, SIGKILL after 1 s"]


def test_a_node_not_gone_after_its_kill_is_named_and_keeps_its_pidfile(tmp_path, pair_of, monkeypatch):
    """The planted defect: a node that is still there after SIGKILL and the wait (the kernel has not let it go).
    Its pidfile stays, so the next run on this directory looks at that process again before it starts."""
    pair, _, procs = pair_of(stubborn="bob")
    pair.up()
    alive = cm.td._alive
    monkeypatch.setattr(cm.td, "_alive", lambda pgid: pgid == procs["bob"].pid or alive(pgid))
    monkeypatch.setattr(cm.td, "KILL_WAIT_S", 0.2)
    did = pair.down(keep=False)
    row = "SIGTERM, SIGKILL after 1 s, not gone 0.2 s after SIGKILL"
    assert did["not_gone"] == [{"node": "bob", "pid": procs["bob"].pid, "result": row}]
    mesh = tmp_path / "mesh"
    assert (mesh / "bob" / "pid").read_text() == str(procs["bob"].pid) and not (mesh / "alice" / "pid").exists()
    assert not list(mesh.glob("*/token")), "the sessions go either way"


def test_a_run_does_not_start_over_a_node_that_is_not_gone(tmp_path, pair_of, monkeypatch):
    pair, calls, _ = pair_of()
    (tmp_path / "mesh" / "bob").mkdir(parents=True)
    row = "SIGTERM, SIGKILL after 30 s, not gone 10 s after SIGKILL"
    monkeypatch.setattr(pair, "down", lambda keep: {"left_alone": [], "not_gone": [
        {"node": "bob", "pid": 4242, "result": row}]})
    with pytest.raises(cm.MatrixError, match="bob \\(process 4242: SIGTERM, SIGKILL after 30 s, not gone 10 s"):
        pair.up()
    assert calls == [] and (tmp_path / "mesh" / "bob").is_dir(), "no node was started and nothing was deleted"


def test_a_pidfile_that_names_another_program_is_left_alone(tmp_path, pair_of):
    """The planted defect: a run was killed, its node is gone, and its pidfile's number is now another program's.
    Signalling the group the file names would stop that program."""
    pair, _, procs = pair_of()
    pair.up()
    other = subprocess.Popen([PY, "-c", "import time; time.sleep(300)"], start_new_session=True)
    try:
        procs["bob"].kill()
        procs["bob"].wait(timeout=10)
        (tmp_path / "mesh" / "bob" / "pid").write_text(str(other.pid))
        did = pair.down(keep=False)
        assert other.poll() is None, "the other program is still running"
        assert did["left_alone"] == [{"node": "bob", "pid": other.pid,
                                      "why": "its command line does not name this run's node directory"}]
        assert [x["pgid"] for x in did["processes"]] == [procs["alice"].pid] and procs["alice"].poll() is not None
        # A node that was not stopped may still be running: its home and its pidfile are not deleted from under it.
        mesh = tmp_path / "mesh"
        assert (mesh / "bob" / "home" / "key").is_file() and (mesh / "bob" / "pid").read_text() == str(other.pid)
        assert not (mesh / "alice" / "home").exists() and not (mesh / "alice" / "pid").exists()
        assert not list(mesh.glob("*/token")), "the sessions go either way"
        # and a new run on this directory does not start over it
        calls_before = len(pair._calls)
        with pytest.raises(cm.MatrixError, match="could not be told to be that run's node, so nothing here was stopped"):
            pair.up()
        assert len(pair._calls) == calls_before and (mesh / "bob" / "home" / "key").is_file()
        assert other.poll() is None
    finally:
        other.kill()
        other.wait(timeout=10)


def test_a_pidfile_of_a_node_that_has_exited_is_nothing_to_stop(tmp_path, pair_of):
    pair, _, procs = pair_of()
    pair.up()
    procs["bob"].kill()
    procs["bob"].wait(timeout=10)
    did = pair.down(keep=False)
    assert did["left_alone"] == [] and [x["pgid"] for x in did["processes"]] == [procs["alice"].pid]


def test_the_output_of_bringing_the_pair_up_is_this_users_only_even_over_an_old_file(tmp_path, pair_of):
    (tmp_path / "pair.txt").write_text("an earlier run's")
    (tmp_path / "pair.txt").chmod(0o644)
    pair, _, _ = pair_of()
    pair.up()
    assert (tmp_path / "pair.txt").stat().st_mode & 0o777 == 0o600
    pair.down(keep=False)


def test_keep_leaves_the_homes_and_still_stops_the_nodes_and_deletes_the_sessions(tmp_path, pair_of):
    pair, _, procs = pair_of()
    pair.up()
    pair.down(keep=True)
    assert len(list((tmp_path / "mesh").glob("*/home"))) == 2 and not list((tmp_path / "mesh").glob("*/token"))
    assert all(p.poll() is not None for p in procs.values())


def test_a_new_run_stops_what_a_killed_run_left_and_starts_on_homes_of_its_own(tmp_path, pair_of):
    pair, _, first = pair_of()
    pair.up()
    (tmp_path / "mesh" / "alice" / "home" / "left").write_text("an earlier run's")
    old = dict(first)
    pair.up()                                    # the first run never reached its `down`
    assert all(p.poll() is not None for p in old.values()), "the nodes the earlier run left are stopped first"
    assert not (tmp_path / "mesh" / "alice" / "home" / "left").exists()
    pair.down(keep=False)


@pytest.mark.parametrize("kw,says", [
    ({"verdict": "FAIL", "code": 1}, r"said FAIL \(failed steps: \['codes:linked_NOT'\]\)"),
    ({"verdict": "PASS", "code": 3}, "did not come up paired"),
    ({"report": False, "code": 2}, "exited 2 and left no report"),
    ({"tokens": ("ta-0123456789", "")}, "left no owner session"),
])
def test_a_pair_that_did_not_come_up_is_said_never_handed_on(tmp_path, pair_of, kw, says):
    pair, _, procs = pair_of(**kw)
    with pytest.raises(cm.MatrixError, match=says):
        pair.up()
    pair.down(keep=False)
    assert all(p.poll() is not None for p in procs.values()), "what a failed start left running is stopped too"
    with pytest.raises(cm.MatrixError, match="no ciris-server at"):
        cm.ScenarioPair(tmp_path / "missing", tmp_path).up()


def test_the_pairs_scenario_exists_and_the_flags_it_is_run_with_are_the_servers(tmp_path):
    """The engine starts the pair by name, across the layering line: hold the name and the flags to the other side."""
    got = subprocess.run([PY, "-m", "ciris_harness", "server", "--help"], capture_output=True, text=True, timeout=120,
                         env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src")})
    assert got.returncode == 0 and cm.PAIR_SCENARIO in got.stdout
    for flag in ("--keep", "--mint-key-ids", "--binary", "--work"):
        assert flag in got.stdout, flag


# ── the worked example ───────────────────────────────────────────────────────

def test_the_client_examples_member_resolves_and_asks_for_what_the_docs_say(tmp_path):
    example = json.loads((Path(__file__).resolve().parents[1] / "examples" / "client" / hc.MANIFEST_NAME).read_text())
    m = hc.call_matrix_of(example["call_matrix"], manifest(tmp_path, {}).parent, "examples/client")
    assert (m["setup"], m["again"], m["spec_env"], m["cwd"]) == ("call_setup", "call_again", "CIRIS_CALL_MATRIX", "client")
    assert len(m["cells"]) >= 10 and m["not_run"], "a matrix says what it does not cover"
    one_call, per_cell = cm.pick(m, None), cm.pick(m, None, call_per_cell=True)
    assert one_call[0] == "call_setup" and "call_again" not in one_call and per_cell == one_call + ["call_again"]
    assert shlex.split(m["cmd"])[0] == "./gradlew", "the build tool is the consumer's, named in its manifest only"
    assert "gradle" not in Path(cm.__file__).read_text().lower(), "and nowhere in the engine"
