"""Evidence is uploaded only after a successful scrub; what the harness cannot scrub is deleted, never uploaded.

The incident (RATCHET run 49057347349): a suite's containers ran as root and wrote evidence files with mode 600; the
scrub, running as the runner user, raised PermissionError in the suite step; teardown crashed the same way; and the
`if: always()` upload sent the evidence up unscrubbed. Three defences, each tested here:
  1. the scrub never raises for a file or directory it cannot open, read or rewrite: it chmods what is ours, and
     removes and names what it still cannot scrub (`removed: could not scrub (<reason>)`);
  2. teardown never leaves raw evidence on any exception: a scrub that raises, or anything before it, deletes the
     evidence directory and says so;
  3. the scrub writes a marker (`harness-scrubbed.json`, its summary and a hash of the files) only on success, and the
     workflow's evidence uploads run only after a gate step that deletes every evidence directory without a marker
     matching its files (test_workflow_evidence_gate below).

"Another user's file" is simulated: the test makes a file unreadable with chmod 000 and tells the scrub the file is
not its own (`_ours`), so the chmod-first path cannot rescue it. Root reads a mode-000 file anyway, so those variants
skip under root; the variants that inject the failure at the read run everywhere.
"""

from __future__ import annotations

import json
import os
import shlex
import stat
import sys
from pathlib import Path

import pytest
import yaml

from ciris_harness import teardown as td

SECRET = "sk-or-v1-planted-0123456789"
ROOT = getattr(os, "geteuid", lambda: -1)() == 0
not_root = pytest.mark.skipif(ROOT or sys.platform == "win32", reason="root (or Windows) reads a mode-000 file")
WF = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "harness.yml"


def evidence(tmp_path: Path) -> Path:
    ev = tmp_path / "suites" / "m4" / "evidence"
    (ev / "ep").mkdir(parents=True)
    (ev / "ep" / "a.log").write_text(f"a key={SECRET}\n", encoding="utf-8")
    return ev


def unlock_all(p: Path) -> None:
    """So pytest can clean tmp_path after a test that left a locked file behind."""
    for top, dirs, names in os.walk(p):
        for n in dirs + names:
            try:
                os.chmod(Path(top) / n, 0o700)
            except OSError:
                pass


@pytest.fixture()
def others(monkeypatch):
    """Every file is "another user's": the scrub may not chmod it."""
    monkeypatch.setattr(td, "_ours", lambda p: False)


# ── 1. the scrub never raises ───────────────────────────────────────────────────────────────────────────────

@not_root
def test_a_mode_000_file_of_another_user_is_removed_and_named_and_the_rest_is_scrubbed(tmp_path, others):
    ev = evidence(tmp_path)
    locked = ev / "ep" / "root.log"
    locked.write_text(f"root's key={SECRET}\n", encoding="utf-8")
    locked.chmod(0)
    got = td.scrub_evidence(ev, [SECRET])
    assert got["ok"] is True
    (row,) = got["could_not_scrub"]
    assert row["path"] == "ep/root.log" and row["result"].startswith("removed: could not scrub (PermissionError")
    assert not locked.exists()
    assert SECRET not in (ev / "ep" / "a.log").read_text(encoding="utf-8") and got["secrets_replaced"] == 1
    marker = json.loads((ev / td.MARKER).read_text(encoding="utf-8"))
    assert marker["files"] == 1 and marker["files_sha256"] == td.evidence_fingerprint(ev)[1]


@not_root
def test_a_mode_000_file_of_our_own_is_chmodded_and_scrubbed_not_removed(tmp_path):
    ev = evidence(tmp_path)
    locked = ev / "ep" / "ours.log"
    locked.write_text(f"key={SECRET}\n", encoding="utf-8")
    locked.chmod(0)
    got = td.scrub_evidence(ev, [SECRET])
    assert got["ok"] is True and got["could_not_scrub"] == [] and got["secrets_replaced"] == 2
    assert locked.read_text(encoding="utf-8") == "key=[redacted]\n"
    assert (ev / td.MARKER).is_file()


@not_root
def test_a_mode_000_directory_of_our_own_is_opened_and_scrubbed(tmp_path):
    ev = evidence(tmp_path)
    (ev / "sealed").mkdir()
    (ev / "sealed" / "b.log").write_text(f"key={SECRET}\n", encoding="utf-8")
    (ev / "sealed").chmod(0)
    got = td.scrub_evidence(ev, [SECRET])
    assert got["ok"] is True and got["secrets_replaced"] == 2
    assert (ev / "sealed" / "b.log").read_text(encoding="utf-8") == "key=[redacted]\n"


@not_root
def test_an_unreadable_file_in_a_non_writable_directory_of_another_user_is_named_and_no_marker_is_written(
        tmp_path, others):
    """The file cannot be read and cannot be removed: the scrub says so, does not raise, and writes no marker,
    so the gate deletes the whole directory or, failing that, ships nothing."""
    ev = evidence(tmp_path)
    (ev / "ro").mkdir()
    locked = ev / "ro" / "root.log"
    locked.write_text(f"key={SECRET}\n", encoding="utf-8")
    locked.chmod(0)
    (ev / "ro").chmod(stat.S_IRUSR | stat.S_IXUSR)
    try:
        got = td.scrub_evidence(ev, [SECRET])
        assert got["ok"] is False and not (ev / td.MARKER).exists()
        (row,) = got["left"]
        assert row["path"] == "ro/root.log" and "could not scrub (PermissionError" in row["result"]
        assert "could not remove (PermissionError" in row["result"]
        gate = td.gate_evidence([str(ev)])
        assert gate["ship"] is False
        assert gate["dirs"][0]["result"].startswith("could not remove")
    finally:
        unlock_all(tmp_path)


def test_a_read_that_fails_even_for_root_removes_the_file(tmp_path, monkeypatch):
    """The same rule, the failure injected at the read, so it runs under root too."""
    ev = evidence(tmp_path)
    (ev / "ep" / "x.log").write_text(f"key={SECRET}\n", encoding="utf-8")
    real = td._read_bytes

    def read(p):
        if p.name == "x.log":
            raise PermissionError(13, "Permission denied", str(p))
        return real(p)
    monkeypatch.setattr(td, "_read_bytes", read)
    got = td.scrub_evidence(ev, [SECRET])
    assert got["ok"] is True and [r["path"] for r in got["could_not_scrub"]] == ["ep/x.log"]
    assert not (ev / "ep" / "x.log").exists() and (ev / td.MARKER).is_file()


def test_a_rewrite_that_fails_removes_the_file(tmp_path, monkeypatch):
    ev = evidence(tmp_path)

    def write(p, data):
        raise PermissionError(13, "Permission denied", str(p))
    monkeypatch.setattr(td, "_write_bytes", write)
    got = td.scrub_evidence(ev, [SECRET])
    assert got["ok"] is True and [r["path"] for r in got["could_not_scrub"]] == ["ep/a.log"]
    assert not (ev / "ep" / "a.log").exists()


def test_a_stale_marker_is_removed_before_the_scrub_starts(tmp_path, monkeypatch):
    """A second scrub that dies half way must not leave the first scrub's marker vouching for its files."""
    ev = evidence(tmp_path)
    assert td.scrub_evidence(ev, [SECRET])["ok"] is True and (ev / td.MARKER).is_file()

    def boom(p):
        raise RuntimeError("died mid-scrub")
    monkeypatch.setattr(td, "_read_bytes", boom)
    with pytest.raises(RuntimeError):
        td.scrub_evidence(ev, [SECRET])
    assert not (ev / td.MARKER).exists()


# ── 2. teardown never leaves raw evidence ───────────────────────────────────────────────────────────────────

def registered(tmp_path: Path) -> tuple[Path, Path]:
    work = tmp_path / "w"
    ev = work / "suites" / "m4" / "evidence"
    (ev / "ep").mkdir(parents=True)
    (ev / "ep" / "a.log").write_text(f"a key={SECRET}\n", encoding="utf-8")
    td.register_evidence(work, ev, ["OPENROUTER_API_KEY"])
    return work, ev


@not_root
def test_teardown_completes_over_another_user_s_mode_000_file_and_marks_what_it_scrubbed(tmp_path, others):
    work, ev = registered(tmp_path)
    (ev / "ep" / "root.log").write_text(f"key={SECRET}\n", encoding="utf-8")
    (ev / "ep" / "root.log").chmod(0)
    out = td.teardown(work, grace=1, roots=[tmp_path], env={"OPENROUTER_API_KEY": SECRET})
    (row,) = out["evidence"]
    assert row["result"] == "scrubbed" and [r["path"] for r in row["could_not_scrub"]] == ["ep/root.log"]
    assert (work / "teardown.json").is_file() and (ev / td.MARKER).is_file()
    assert td.gate_evidence([str(ev)])["ship"] is True


def test_teardown_deletes_the_evidence_when_the_scrub_raises(tmp_path, monkeypatch):
    work, ev = registered(tmp_path)

    def boom(d, secrets=()):
        raise PermissionError(13, "Permission denied", str(d / "ep" / "root.log"))
    monkeypatch.setattr(td, "scrub_evidence", boom)
    out = td.teardown(work, grace=1, roots=[tmp_path], env={"OPENROUTER_API_KEY": SECRET})
    (row,) = out["evidence"]
    assert row["result"].startswith("removed: the scrub raised (PermissionError") and not ev.exists()


def test_teardown_deletes_the_evidence_when_anything_before_the_scrub_raises(tmp_path):
    work, ev = registered(tmp_path)
    td.register_session(work, "http://127.0.0.1:9", "tok")

    def logout(url, token):
        raise RuntimeError("logout broke")
    with pytest.raises(RuntimeError, match="logout broke"):
        td.teardown(work, grace=1, logout=logout, roots=[tmp_path], env={"OPENROUTER_API_KEY": SECRET})
    assert not ev.exists()
    doc = json.loads((work / "teardown.json").read_text(encoding="utf-8"))
    assert "RuntimeError: logout broke" in doc["error"]
    assert doc["evidence"] == [{"dir": str(ev.resolve()), "result": "removed: teardown raised before it could scrub"}]


def test_teardown_scrubs_and_marks_an_evidence_directory_named_on_its_command_line(tmp_path):
    """The platform leg's `evidence/` is not registered by a suite: the workflow names it (`--evidence`)."""
    work = tmp_path / "w"
    ev = tmp_path / "ws" / "evidence"
    (ev / "android").mkdir(parents=True)
    (ev / "android" / "suite-x.log").write_text(f"key={SECRET}\n", encoding="utf-8")
    out = td.teardown(work, grace=1, roots=[work], env={"OPENROUTER_API_KEY": SECRET}, evidence=[ev])
    (row,) = out["evidence"]
    assert row["result"] == "scrubbed" and row["secrets_replaced"] == 1 and (ev / td.MARKER).is_file()


# ── 3. the gate: only marked evidence ships ─────────────────────────────────────────────────────────────────

def test_the_gate_ships_a_scrubbed_directory_and_deletes_an_unscrubbed_one(tmp_path):
    good = evidence(tmp_path)
    td.scrub_evidence(good, [SECRET])
    raw = tmp_path / "suites" / "m5" / "evidence"
    raw.mkdir(parents=True)
    (raw / "a.log").write_text(f"key={SECRET}\n", encoding="utf-8")
    got = td.gate_evidence([str(tmp_path / "suites" / "*" / "evidence")])
    assert got["ship"] is True and good.is_dir() and not raw.exists()
    assert {Path(d["dir"]).parent.name: d["result"] for d in got["dirs"]} == {
        "m4": "scrubbed", "m5": "removed: no marker of a successful scrub"}


def test_the_gate_deletes_evidence_that_changed_after_its_scrub(tmp_path):
    """A container still running after teardown writes a new file: the marker no longer matches, nothing ships."""
    ev = evidence(tmp_path)
    td.scrub_evidence(ev, [SECRET])
    (ev / "late.log").write_text(f"key={SECRET}\n", encoding="utf-8")
    got = td.gate_evidence([str(ev)])
    assert got["ship"] is False and not ev.exists()
    assert got["dirs"][0]["result"] == "removed: its files changed after the scrub"


def test_the_gate_ships_nothing_when_there_is_no_evidence(tmp_path):
    assert td.gate_evidence([str(tmp_path / "nothing" / "*")]) == {"ship": False, "dirs": []}


def test_the_gate_writes_its_answer_as_a_step_output(tmp_path):
    ev = evidence(tmp_path)
    td.scrub_evidence(ev, [SECRET])
    gh = tmp_path / "out"
    assert td.main(["--gate", str(ev), "--github-output", str(gh)]) == 0
    assert gh.read_text(encoding="utf-8") == "ship=true\n"
    (ev / "late.log").write_text("x\n", encoding="utf-8")
    assert td.main(["--gate", str(ev), "--github-output", str(gh)]) == 0
    assert gh.read_text(encoding="utf-8").endswith("ship=false\n")


# ── the suite step: a scrub that raises never escapes it, and its evidence goes ─────────────────────────────

def test_a_suite_whose_evidence_scrub_raises_ends_with_a_record_and_no_evidence(tmp_path, monkeypatch):
    from ciris_harness import capped, mesh
    (tmp_path / "w.py").write_text(
        "import json, os, sys\nd = os.path.join(sys.argv[1], 'evidence')\nos.makedirs(d, exist_ok=True)\n"
        "open(os.path.join(d, 'a.log'), 'w').write('key=' + os.environ['OPENROUTER_API_KEY'])\n"
        "json.dump({'tests': [{'name': 't', 'status': 'pass'}]}, open(sys.argv[1] + '/r.json', 'w'))\n",
        encoding="utf-8")
    (tmp_path / "spec.yaml").write_text(
        "harness_run: 1\nrun: x\nsuites:\n  s:\n"
        f"    cmd: \"{sys.executable} w.py {{work}}\"\n    report: \"{{work}}/r.json\"\n    format: json\n",
        encoding="utf-8")

    def boom(d, secrets=()):
        raise PermissionError(13, "Permission denied", str(d))
    monkeypatch.setattr(td, "scrub_evidence", boom)
    out = mesh.native_provider({"mode": "suite", "spec": "spec.yaml"}, capped.MeshClock(capped.clamp(5)),
                               tmp_path / "work", root=tmp_path,
                               env={"PATH": "/usr/bin:/bin", "OPENROUTER_API_KEY": SECRET},
                               installer=lambda *a, **k: {})
    (s,) = out["suites"]
    assert s["evidence"]["result"].startswith("removed: the scrub raised (PermissionError")
    assert not (tmp_path / "work" / "suites" / "s" / "evidence").exists()
    assert SECRET not in json.dumps(out)


# ── the workflow: every evidence upload is gated on the marker ──────────────────────────────────────────────

def load_wf() -> dict:
    doc = yaml.safe_load(WF.read_text(encoding="utf-8"))
    doc["on"] = doc.pop(True, doc.get("on"))
    return doc


def _expand(arg: str, env: dict) -> str:
    for k, v in env.items():
        arg = arg.replace(f"${k}", str(v)).replace(f"${{{k}}}", str(v))
    return arg.rstrip("/")


def evidence_gate_problems(wf: dict) -> list[str]:
    """Every upload of evidence (an artifact named harness-evidence-*) runs only when a gate step before it, under
    always(), answered ship == 'true'; the gate covers every path the upload sends; the gate comes after the
    teardown that scrubs."""
    out = []
    for jname, job in (wf.get("jobs") or {}).items():
        steps = job.get("steps") or []
        for i, s in enumerate(steps):
            if "upload-artifact" not in str(s.get("uses", "")):
                continue
            name = str((s.get("with") or {}).get("name"))
            if "harness-evidence" not in name:
                continue
            cond = str(s.get("if", ""))
            gate = next((g for g in steps[:i] if g.get("id") and
                         f"steps.{g['id']}.outputs.ship == 'true'" in cond), None)
            if "always()" not in cond or gate is None:
                out.append(f"job {jname}: {name} is not gated on a scrub marker")
                continue
            run = str(gate.get("run", ""))
            if "ciris-harness teardown --gate" not in run or gate.get("if") != "always()":
                out.append(f"job {jname}: {name}'s gate is not `ciris-harness teardown --gate` under always()")
                continue
            scrub = [g for g in steps if "ciris-harness teardown" in str(g.get("run", ""))
                     and "--gate" not in str(g.get("run", ""))]
            if not scrub or steps.index(scrub[-1]) > steps.index(gate):
                out.append(f"job {jname}: {name}'s gate runs before the teardown that scrubs")
            env = {**(job.get("env") or {}), **(gate.get("env") or {})}
            argv = shlex.split(run.replace("\\\n", " "))
            gated = {_expand(argv[k + 1], env) for k, a in enumerate(argv) if a == "--gate"}
            paths = {p.strip().rstrip("/") for p in str((s.get("with") or {}).get("path")).splitlines() if p.strip()}
            if paths - gated:
                out.append(f"job {jname}: {name} uploads {sorted(paths - gated)}, which its gate does not check")
    return out


def test_every_evidence_upload_is_gated_on_the_scrub_marker():
    wf = load_wf()
    ups = [s for j in wf["jobs"].values() for s in j.get("steps") or []
           if "harness-evidence" in str((s.get("with") or {}).get("name"))]
    assert len(ups) >= 2                                     # the suite lanes' and the platform legs'
    assert evidence_gate_problems(wf) == []


def test_each_evidence_gate_rule_is_shown_red_once():
    import copy
    wf = load_wf()

    def plant(fn, want):
        w = copy.deepcopy(wf)
        fn(w)
        got = evidence_gate_problems(w)
        assert any(want in p for p in got), (want, got)

    def up(w, job):
        return next(s for s in w["jobs"][job]["steps"] if "harness-evidence" in str((s.get("with") or {}).get("name")))

    def gate(w, job):
        return next(s for s in w["jobs"][job]["steps"] if "--gate" in str(s.get("run", "")))
    plant(lambda w: up(w, "suite").update({"if": "always()"}), "harness-evidence-suite-${{ matrix.lane.lane }} is not gated")
    plant(lambda w: up(w, "platform").update({"if": "always()"}), "is not gated on a scrub marker")
    plant(lambda w: gate(w, "suite").update({"if": "success()"}), "gate is not `ciris-harness teardown --gate`")
    plant(lambda w: up(w, "suite")["with"].update(path="${{ runner.temp }}/harness/other/"), "which its gate does not")

    def gate_first(w):
        st = w["jobs"]["platform"]["steps"]
        g = gate(w, "platform")
        st.remove(g)
        st.insert(0, g)
    plant(gate_first, "gate runs before the teardown that scrubs")
