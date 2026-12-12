"""seat_peer_memory under `reach: canonical` (peer_churn.py, CIRISHarness#2): no private seat, each throwaway booted
as a shipped install boots (no `--bootstrap`), its arrival read from its own metrics, the seat's readings taken
outside and judged afterwards by `churn attach`.

NO TEST HERE REACHES THE NETWORK. The production canonical is played by another stub on loopback: a stub started with
no `--bootstrap` dials $STUB_CANONICAL (tests/fixtures/stub_server.py), as a real node dials the genesis's canonical
seats. That a real peer started this way dials production is asserted on its argv, never executed.

Covered: a run with no attach is never a pass (every mark and strictness); the argv and environment of every peer;
the phases and waves in UTC; the guard (both reaches, and a reach that is neither); each settings refusal; asked-for
legs and seat tools `unimplemented` by name; `attach` judging pass, fail, known red, outside the session tolerance, a
negative delta, a missing phase, a label over the time, readings outside the window, the kept blocks and the peak
RssAnon; every malformed line refused by its number with nothing written; the original record never edited; the mesh
job's record and the CLI; peers that never get in session; a churn cut short."""

from __future__ import annotations

import hashlib
import json
import os
import stat
import sys
import threading
import time
from pathlib import Path

import pytest

from ciris_harness import __main__ as cli
from ciris_harness import capped
from ciris_harness import mesh as mj
from ciris_harness import native
from ciris_harness import peer_churn as pc
from ciris_harness import teardown as td

STUB = Path(__file__).resolve().parent / "fixtures" / "stub_server.py"
SMALL = {"reach": "canonical", "churn": 6, "churn_wave": 3, "settle": 0.3, "reading_window_s": 0.5,
         "arrive_timeout_s": 10, "per_peer_s": 1.0, "sync_quiet_s": 0.3, "sync_every_s": 0.1, "sync_cap_s": 2}
MARK = {"case": pc.NAME, "issue": pc.ISSUE, "versions": ["0.6.7"]}


def make_binary(d: Path) -> str:
    p = d / "bin" / "ciris-server"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(f"#!/bin/sh\nexec {sys.executable} {STUB} \"$@\"\n", encoding="utf-8")
    p.chmod(p.stat().st_mode | stat.S_IXUSR)
    return str(p)


class FakeCanonical:
    """The production canonical's stand-in: a stub on loopback (`--bootstrap none`), stopped through stop_group."""

    def __init__(self, binary: str, work: Path, mem: str = "flat"):
        self.node = native.NativeNode("canonical", binary, work / "canonical" / "home", native.PortPlan().take(),
                                      work / "canonical" / "node.log", canonical=True)
        self.node.start({"PATH": os.environ["PATH"], "STUB_MEM": mem}, work, health_timeout=30)

    def reading(self, label=None) -> dict:
        _, mem = native.http("GET", f"{self.node.url}{pc.ROUTE_MEMORY}")
        _, met = native.http("GET", f"{self.node.url}{pc.ROUTE_METRICS}")
        doc = {"at": pc.iso_utc(time.time()), "memory": mem, "metrics": met}
        return {**doc, "label": label} if label else doc

    def stop(self) -> None:
        self.node.signal(9)


def go(binary, work, canonical: FakeCanonical, known_red=None, include=False, strictness="strict", minutes=10,
       extra_env=None, **kw):
    env = {"PATH": os.environ["PATH"], "STUB_MEM": "flat", "STUB_CANONICAL": canonical.node.transport,
           **(extra_env or {})}
    m = native.NativeMesh(binary, work, capped.MeshClock(capped.clamp(minutes)), env=env, health_timeout=30)
    try:
        rec = pc.run(pc.settings({**SMALL, **kw}), m, version="0.6.7", known_red=known_red,
                     include_known_red=include, strictness=strictness, os_name="Linux")
        assert m.nodes == {}                                   # no seat, and the throwaways are never mesh nodes
        return rec
    finally:
        m.stop_all()


@pytest.fixture(scope="module")
def run_rec(tmp_path_factory):
    """One canonical run, shared by the attach tests: its record as the case's own JSON."""
    d = tmp_path_factory.mktemp("canon")
    binary = make_binary(d)
    can = FakeCanonical(binary, d / "w")
    try:
        rec = go(binary, d / "w", can)
    finally:
        can.stop()
        td.teardown(d / "w", grace=5)
    p = d / "record.json"
    p.write_text(json.dumps(rec), encoding="utf-8")
    return rec, p, d


def t_of(rec, phase, frac=0.5) -> float:
    p = next(x for x in rec["phases"] if x["phase"] == phase)
    a, b = pc.parse_utc(p["start"]), pc.parse_utc(p["end"])
    return a + (b - a) * frac


def line(t, heap, started, rss_kb=None, label=None, **data) -> dict:
    mem = {"mallinfo2": {"uordblks": heap, "hblkhd": 0}, "proc": {"RssAnon": f"{rss_kb or heap // 1024} kB"}}
    met = {"data": {"metrics_totals": {"mesh_node_repl_started": started, "mesh_node_repl_ended": started},
                    **data}}
    doc = {"at": pc.iso_utc(t), "memory": mem, "metrics": met}
    return {**doc, "label": label} if label else doc


def readings(rec, per_peer=64, sessions=None, skip=(), extra=()) -> list:
    """A reading in each phase: the heap grows `per_peer` bytes per departed peer and stays; the seat's sessions
    started grow by `sessions` (the run's departed peers when None)."""
    n = rec["departed"]
    sess = n if sessions is None else sessions
    rows = {"baseline": line(t_of(rec, "baseline"), 10_000_000, 1000),
            "churn": line(t_of(rec, "churn"), 10_000_000 + per_peer * n // 2, 1000 + sess // 2),
            "last": line(t_of(rec, "last"), 10_000_000 + per_peer * n, 1000 + sess),
            "settle": line(t_of(rec, "settle"), 10_000_000 + per_peer * n, 1000 + sess),
            "settled": line(t_of(rec, "settled", 0.3), 10_000_000 + per_peer * n, 1000 + sess)}
    return [v for k, v in rows.items() if k not in skip] + list(extra)


def write(path: Path, rows) -> Path:
    path.write_text("".join((r if isinstance(r, str) else json.dumps(r)) + "\n" for r in rows), encoding="utf-8")
    return path


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


# ── the run, with no attach ──────────────────────────────────────────────────

def test_a_canonical_run_boots_no_seat_and_every_peer_as_shipped(run_rec):
    rec, _, d = run_rec
    assert rec["reach"] == "canonical" and rec["seat"]["readings"] == "external"
    assert rec["verdict"] == "unimplemented" and rec["memory"]["why"] == pc.EXTERNAL_WHY
    assert rec["arrived"] == 6 and rec["departed"] == 6 and rec["readings"] == []
    for p in rec["peers"]:
        assert p["ok"] and p["observed"]["mesh_node_repl_started"] >= 1 and "from the peer's own metrics" in p[
            "arrival"]
        assert p["sync"]["quiet"] and p["sync"]["rows_admitted"] == 40 and p["sync"]["after_s"] >= 0.3
    assert rec["rows_admitted_total"] == 240 and "whole first sync: 6 peers, 240 rows" in rec["load"]
    assert "cannot show the canonical recorded the peer" in rec["seat"]["arrival"]
    # the argv each peer was started with: its home is deleted, its log keeps the harness's start line
    starts = [ln for f in sorted((d / "w" / "churn").glob("*/node.log"))
              for ln in f.read_text(encoding="utf-8").splitlines() if ln.startswith("=== harness: start")]
    assert len(starts) == 6
    for ln in starts:
        assert "--bootstrap" not in ln and " --listen 0.0.0.0:" in ln
    assert not any((d / "w" / "churn").glob("*/home"))         # every throwaway home is gone
    assert not (d / "w" / "nodes").exists()                    # no seat was booted


def test_the_record_prints_each_phase_and_wave_in_utc(run_rec):
    rec, _, _ = run_rec
    assert [p["phase"] for p in rec["phases"]] == list(pc.PHASES)
    times = []
    for p in rec["phases"]:
        a, b = pc.parse_utc(p["start"]), pc.parse_utc(p["end"])
        assert a is not None and b is not None and a <= b and p["start"].endswith("Z")
        times.append((a, b))
    assert all(times[i][1] <= times[i + 1][0] + 1e-3 for i in range(len(times) - 1))
    churn = rec["phases"][1]
    assert [(w["wave"], w["peers"], w["departed"], w["departed_total"]) for w in churn["waves"]] == [
        (1, 3, 3, 3), (2, 3, 3, 6)]
    settled = rec["phases"][-1]                               # held before teardown, a whole reading window
    assert pc.parse_utc(settled["end"]) - pc.parse_utc(settled["start"]) >= SMALL["reading_window_s"] - 0.01
    assert rec["durations_s"]["settled"] >= SMALL["reading_window_s"] - 0.05
    assert "each throwaway binds 0.0.0.0" in rec["seat"]["listen"] and "read_api_addr" in rec["seat"]["listen"]
    text = pc.summary(rec)
    assert "seat readings external" in text and "phase settle:" in text and "wave 2:" in text


def test_peer_env_has_the_ttl_and_none_of_the_private_modes_variables(tmp_path):
    binary = make_binary(tmp_path)
    can = FakeCanonical(binary, tmp_path / "w")
    seen = []
    real = native.NativeNode.start

    def spy(self, env, state, health_timeout=native.HEALTH_TIMEOUT_S):
        seen.append(({**env, **self.env}, self.command()))
        return real(self, env, state, health_timeout)
    try:
        native.NativeNode.start = spy
        go(binary, tmp_path / "w", can, churn=2, churn_wave=2)
    finally:
        native.NativeNode.start = real
        can.stop()
        td.teardown(tmp_path / "w", grace=5)
    assert len(seen) == 2
    for env, cmd in seen:
        assert int(env[capped.IDENTITY_TTL_ENV]) >= capped.TTL_FLOOR_S
        assert not any(k in env for k in pc.PRIVATE_ENV)
        assert cmd[1:3] == ["--home", cmd[2]] and cmd[3] == "--listen" and len(cmd) == 5


@pytest.mark.parametrize("mem,marks,include,strictness", [
    ("flat", None, False, "strict"), ("grow", None, False, "strict"), ("grow", [MARK], False, "strict"),
    ("flat", [MARK], False, "report"), ("grow", [MARK], True, "strict"), ("flat", None, False, "report")])
def test_a_canonical_run_with_no_readings_attached_is_never_a_pass(tmp_path, mem, marks, include, strictness):
    binary = make_binary(tmp_path)
    can = FakeCanonical(binary, tmp_path / "w", mem)
    try:
        rec = go(binary, tmp_path / "w", can, known_red=marks, include=include, strictness=strictness, churn=2,
                 churn_wave=2)
    finally:
        can.stop()
        td.teardown(tmp_path / "w", grace=5)
    assert rec["verdict"] == "unimplemented" and rec["verdict"] != "pass"
    assert "readings are external" in rec["why"] and rec["known_red"] == [] and rec["fixed"] == []


def test_peers_that_never_get_in_session_are_an_error(tmp_path):
    binary = make_binary(tmp_path)
    can = FakeCanonical(binary, tmp_path / "w")
    try:
        rec = go(binary, tmp_path / "w", can, extra_env={"STUB_NO_ARRIVE": "1"}, arrive_timeout_s=1, churn=2,
                 churn_wave=2)
    finally:
        can.stop()
        out = td.teardown(tmp_path / "w", grace=5)
    assert rec["verdict"] == "error" and "only 0 of 2 throwaway peers arrived" in rec["why"]
    assert all("mesh_node_repl_started >= 1" in e for e in rec["errors"])
    assert not any(td._alive(p["pgid"]) for p in out["processes"])  # noqa: SLF001


@pytest.mark.parametrize("knob,says", [("STUB_ROWS_NEVER_QUIET", "its first sync did not finish"),
                                        ("STUB_NO_ROWS", "mesh_row_admitted 0 after")])
def test_a_peer_whose_first_sync_does_not_finish_has_not_arrived(tmp_path, knob, says):
    binary = make_binary(tmp_path)
    can = FakeCanonical(binary, tmp_path / "w")
    try:
        rec = go(binary, tmp_path / "w", can, extra_env={knob: "1"}, churn=2, churn_wave=2, sync_cap_s=0.6)
    finally:
        can.stop()
        td.teardown(tmp_path / "w", grace=5)
    assert rec["verdict"] == "error" and "only 0 of 2 throwaway peers arrived" in rec["why"]
    assert all(says in e for e in rec["errors"]), rec["errors"]


class Ticks:
    def __init__(self):
        self.t = 0.0

    def now(self):
        return self.t

    def sleep(self, s):
        self.t += s


def test_the_first_sync_wait_on_a_fake_clock(tmp_path):
    m = native.NativeMesh("/b", tmp_path / "w", capped.MeshClock(capped.clamp(5)), env={"PATH": "/bin"})
    clock = Ticks()
    ch = pc.Churn(m, None, pc.settings({"reach": "canonical"}), now=clock.now, sleep=clock.sleep)
    n = native.NativeNode("p", "/b", tmp_path / "p", 5102, tmp_path / "pl", hidden=True, shipped=True)

    def seq(counts):
        it = iter(counts)
        last = {"v": 0}

        def observe():
            last["v"] = next(it, last["v"])
            return {"mesh_row_admitted": last["v"]}
        return observe
    got = ch.wait_first_sync(n, seq([0, 0, 100, 900, 1200]))       # last change at t=8, quiet 15 s later
    assert got["quiet"] and got["rows_admitted"] == 1200 and got["after_s"] == 24.0
    got = ch.wait_first_sync(n, seq(range(0, 10**6, 7)))           # never quiet: given up at the cap
    assert not got["quiet"] and got["after_s"] == 600.0
    clock.t = 0
    got = ch.wait_first_sync(n, seq([0]))                          # quiet at zero rows is not a finished sync
    assert not got["quiet"] and got["rows_admitted"] == 0


def test_asked_for_legs_and_seat_tools_are_unimplemented_by_name_and_never_run(tmp_path, monkeypatch):
    called = []
    monkeypatch.setattr(pc.hc, "import_callable", lambda name, what="": called.append(name) or (lambda *a: {}))
    monkeypatch.setattr(pc.Churn, "come_back", lambda *a, **k: called.append("come_back") or [])
    binary = make_binary(tmp_path)
    can = FakeCanonical(binary, tmp_path / "w")
    try:
        rec = go(binary, tmp_path / "w", can, churn=2, churn_wave=2, returning=1, return_after_drop=True,
                 seat_tools="consumer.mod:walk")
    finally:
        can.stop()
        td.teardown(tmp_path / "w", grace=5)
    assert called == [] and "seat_tools" not in rec and rec["returning"] == []
    assert rec["verdict"] == "unimplemented"
    u = " ".join(rec["unimplemented"])
    assert "returning: 1 asked: unimplemented under reach: canonical" in u
    assert "seat_tools consumer.mod:walk: unimplemented under reach: canonical" in u
    assert "return_after_drop: unimplemented" in u


# ── the guard ────────────────────────────────────────────────────────────────

def test_the_guard_holds_each_reach_to_its_own_start_and_refuses_a_third(tmp_path):
    binary = "/bin/ciris-server"
    m = native.NativeMesh(binary, tmp_path / "w", capped.MeshClock(capped.clamp(5)), env={"PATH": "/bin"})
    ch = pc.Churn(m, None, pc.settings(SMALL))
    good = native.NativeNode("p", binary, tmp_path / "p", 5102, tmp_path / "pl", hidden=True, shipped=True)
    ch._guard(good)  # noqa: SLF001
    assert good.command() == [binary, "--home", str(tmp_path / "p"), "--listen", "0.0.0.0:5102"]
    bads = [native.NativeNode("p", binary, tmp_path / "p", 5102, tmp_path / "pl", hidden=True),       # --bootstrap none
            native.NativeNode("p", binary, tmp_path / "p", 5102, tmp_path / "pl", hidden=True, shipped=True,
                              dial=["127.0.0.1:5100"]),
            native.NativeNode("p", binary, tmp_path / "p", 5102, tmp_path / "pl", shipped=True)]       # loopback bind
    for bad in bads:
        with pytest.raises(native.NativeError, match="starts as shipped"):
            ch._guard(bad)  # noqa: SLF001
    env = native.NativeNode("p", binary, tmp_path / "p", 5102, tmp_path / "pl", hidden=True, shipped=True,
                            env={"CIRIS_MAIL_FORWARDERS": "k"})
    with pytest.raises(native.NativeError, match="carries none of"):
        ch._guard(env)  # noqa: SLF001
    # the private guard still refuses anything but the seat's loopback, a shipped start included
    seat = native.NativeNode("seat", binary, tmp_path / "h", 5100, tmp_path / "l", canonical=True, node_key_id="k")
    priv = pc.Churn(m, seat, pc.settings({"churn": 6}))
    with pytest.raises(native.NativeError, match="bootstrapped only to the seat"):
        priv._guard(good)  # noqa: SLF001
    # a reach that is neither, smuggled past settings, is refused by the guard; and the seat must match the reach
    ch.s = {**ch.s, "reach": "staging"}
    with pytest.raises(native.NativeError, match="reach is one of"):
        ch._guard(good)  # noqa: SLF001
    with pytest.raises(native.NativeError, match="refused"):
        pc.Churn(m, seat, pc.settings(SMALL))
    with pytest.raises(native.NativeError, match="refused"):
        pc.Churn(m, None, pc.settings({"churn": 6}))


def test_a_private_node_still_starts_with_bootstrap_none():
    n = native.NativeNode("x", "/b", Path("/h"), 5100, Path("/l"))
    assert n.command()[-2:] == ["--bootstrap", "none"]


# ── settings ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("doc,says", [
    ({"reach": "staging"}, "scenario.reach is one of ['private', 'canonical'], not 'staging'"),
    ({"reach": ""}, "scenario.reach is one of"),
    ({"reach": None}, "scenario.reach is one of"),
    ({"reading_window_s": 30}, "read only under reach: canonical"),
    ({"session_tolerance_pct": 5}, "read only under reach: canonical"),
    ({"reach": "canonical", "sample_every": 10}, "sample a seat the harness owns"),
    ({"reach": "canonical", "reading_window_s": 0}, "reading_window_s is a number of seconds more than 0"),
    ({"reach": "canonical", "reading_window_s": 601}, "at most 600"),
    ({"reach": "canonical", "session_tolerance_pct": 101}, "session_tolerance_pct is a number from 0 to 100"),
    ({"reach": "canonical", "session_tolerance_pct": -1}, "session_tolerance_pct is a number from 0 to 100"),
    ({"sync_quiet_s": 15}, "read only under reach: canonical"),
    ({"reach": "canonical", "sync_cap_s": 0}, "sync_cap_s is a number of seconds more than 0"),
    ({"reach": "canonical", "sync_cap_s": 3601}, "at most 3600"),
    ({"reach": "canonical", "sync_every_s": True}, "sync_every_s is a number of seconds"),
    ({"reach": "canonical", "sync_every_s": 20}, "sync_every_s (20) <= sync_quiet_s (15)"),
    ({"reach": "canonical", "sync_cap_s": 10}, "<= sync_cap_s (10)"),
])
def test_each_reach_settings_refusal_names_the_member(doc, says):
    with pytest.raises(pc.ChurnError) as e:
        pc.settings(doc)
    assert says in str(e.value)


def test_the_canonical_defaults_and_estimate():
    s = pc.settings({"reach": "canonical"})
    assert s["returning"] == 0 and s["reading_window_s"] == 60 and s["session_tolerance_pct"] == 10
    assert s["churn"] == 8 and s["per_peer_s"] == 30 and (s["sync_quiet_s"], s["sync_every_s"], s["sync_cap_s"]) == (
        15, 2, 600)
    assert pc.settings({"reach": "canonical", "churn": 3})["churn"] == 3
    p = pc.settings({})
    assert p["reach"] == "private" and p["returning"] == 3 and p["churn"] == 200 and p["per_peer_s"] == 1.0
    # no seat boot, no legs, no seat tools; a baseline and a last window
    assert pc.estimate_s(s) == 3 * 60 + 8 * 30 + 120
    assert pc.estimate_s({**s, "returning": 3, "seat_tools": "a.b:c"}) == pc.estimate_s(s)
    # the guard holds a wave at its worst: a session wait and then a first sync to the cap
    assert pc.guard_need_s(s) == (60 + 600) + 2 * 60 + 120 + pc.TEARDOWN_S
    assert pc.guard_need_s({**s, "churn_wave": 32}) == 32 * 30 + 2 * 60 + 120 + pc.TEARDOWN_S
    assert pc.fit_problems(s, 20) == [] and pc.max_churn(s, 20) == 30


# ── attach ───────────────────────────────────────────────────────────────────

def test_attach_judges_a_flat_seat_pass_and_never_edits_the_original(run_rec, tmp_path):
    rec, rp, _ = run_rec
    before = sha(rp)
    f = write(tmp_path / "seat.jsonl", readings(rec, extra=[line(t_of(rec, "baseline") - 3600, 1, 1),
                                                              line(t_of(rec, "settled") + 3600, 1, 1)]))
    judged, out = pc.attach(rp, f, tmp_path / "record.judged.json")
    assert sha(rp) == before and out.is_file()
    assert judged["verdict"] == "pass", judged["why"]
    m = judged["memory"]
    assert m["kept_bytes_per_peer"] == 64 and m["seat_sessions"] == 6 and m["departed_peers"] == 6
    assert m["sessions_within_tolerance"] and m["missing_phases"] == []
    a = judged["attached"]
    assert a["readings_sha256"] == sha(f) and a["record_sha256"] == before and a["ignored_outside_window"] == 2
    assert a["matched"] == 5 and a["readings"] == 7
    assert [r["phase"] for r in judged["readings"]] == list(pc.PHASES)
    assert json.loads(out.read_text(encoding="utf-8"))["verdict"] == "pass"
    with pytest.raises(pc.AttachError, match="already a judged record"):
        pc.attach(out, f)


def test_attach_fails_a_seat_that_keeps_each_peer_and_applies_the_known_red_mark(run_rec, tmp_path):
    rec, rp, _ = run_rec
    f = write(tmp_path / "seat.jsonl", readings(rec, per_peer=2_000_000))
    judged, _ = pc.attach(rp, f, tmp_path / "a.json")
    assert judged["verdict"] == "fail" and "KiB of heap per peer that has gone" in judged["why"]
    marked = {**rec, "judging": {"known_red": [MARK], "include_known_red": False, "strictness": "strict"}}
    mp = write(tmp_path / "marked.json", [marked])
    judged, _ = pc.attach(mp, f, tmp_path / "b.json")
    assert judged["verdict"] == "pass" and judged["known_red"] == [{"step": pc.STEP, "issue": pc.ISSUE}]
    marked["judging"]["include_known_red"] = True
    write(mp, [marked])
    assert pc.attach(mp, f, tmp_path / "c.json")[0]["verdict"] == "fail"
    marked["judging"]["include_known_red"] = False
    write(mp, [marked])
    flat = write(tmp_path / "flat.jsonl", readings(rec))
    judged, _ = pc.attach(mp, flat, tmp_path / "d.json")
    assert judged["verdict"] == "fail" and judged["fixed"] and "take the known_red mark off" in judged["why"]


def test_an_existing_judged_record_is_refused_unless_forced(run_rec, tmp_path, capsys):
    rec, rp, _ = run_rec
    flat = write(tmp_path / "flat.jsonl", readings(rec))
    grow = write(tmp_path / "grow.jsonl", readings(rec, per_peer=2_000_000))
    out = tmp_path / "j.json"
    assert pc.attach(rp, flat, out)[0]["verdict"] == "pass"
    first = sha(out)
    with pytest.raises(pc.AttachError, match="exists: refused to overwrite a judged record; pass --force"):
        pc.attach(rp, grow, out)
    assert sha(out) == first                                  # untouched by the refusal
    assert cli.main(["churn", "attach", "--record", str(rp), "--readings", str(grow), "--out", str(out)]) == 2
    assert "--force" in capsys.readouterr().err and sha(out) == first
    assert cli.main(["churn", "attach", "--record", str(rp), "--readings", str(grow), "--out", str(out),
                     "--force"]) == 1                          # replaced: the grown seat fails
    assert json.loads(out.read_text(encoding="utf-8"))["verdict"] == "fail"


def test_a_seat_carrying_other_sessions_is_not_judged_and_says_every_number(run_rec, tmp_path):
    rec, rp, _ = run_rec
    for sessions in (40, 0, 5):                              # 6 departed: 40 and 0 are out of 10%, 5 is out too
        f = write(tmp_path / f"s{sessions}.jsonl", readings(rec, per_peer=2_000_000, sessions=sessions))
        judged, _ = pc.attach(rp, f, tmp_path / f"s{sessions}.json")
        m = judged["memory"]
        assert judged["verdict"] == "unimplemented" and m["computed_verdict"] == "fail"
        assert not m["sessions_within_tolerance"] and m["seat_sessions"] == sessions
        for says in ("not within 10%", f"seat sessions started over the window {sessions}", "departed peers 6",
                     "KiB per peer", "computed as on a private seat: fail"):
            assert says in judged["why"]
    tolerant = {**rec, "settings": {**rec["settings"], "session_tolerance_pct": 20}}
    tp = write(tmp_path / "tol.json", [tolerant])
    f = write(tmp_path / "s5.jsonl", readings(rec, sessions=5))           # 5 of 6 is within 20%
    assert pc.attach(tp, f, tmp_path / "t.json")[0]["verdict"] == "pass"


def test_a_negative_heap_delta_is_never_a_pass(run_rec, tmp_path):
    rec, rp, _ = run_rec
    f = write(tmp_path / "neg.jsonl", readings(rec, per_peer=-1000))
    judged, _ = pc.attach(rp, f, tmp_path / "j.json")
    assert judged["verdict"] == "unimplemented" and judged["memory"]["kept_bytes"] < 0
    assert "a negative delta is never a pass" in judged["why"]


def test_a_phase_with_no_reading_is_named(run_rec, tmp_path):
    rec, rp, _ = run_rec
    judged, _ = pc.attach(rp, write(tmp_path / "a.jsonl", readings(rec, skip=("last", "settle"))), tmp_path / "a")
    assert judged["verdict"] == "pass" and judged["memory"]["missing_phases"] == ["last", "settle"]
    assert "phases with none: ['last', 'settle']" in pc.summary(judged)
    for gone in ("settled", "baseline"):
        judged, _ = pc.attach(rp, write(tmp_path / f"{gone}.jsonl", readings(rec, skip=(gone,))), tmp_path / gone)
        assert judged["verdict"] == "unimplemented" and f"no attached reading in phase(s) ['{gone}']" in judged["why"]


def test_a_label_wins_over_the_time(run_rec, tmp_path):
    rec, rp, _ = run_rec
    rows = readings(rec, skip=("settled",)) + [line(t_of(rec, "settle"), 10_000_000 + 64 * 6, 1006, label="settled")]
    judged, _ = pc.attach(rp, write(tmp_path / "l.jsonl", rows), tmp_path / "l.json")
    r = next(x for x in judged["readings"] if x["phase_by"] == "label")
    assert r["phase"] == "settled" and r["time_says"] == "settle" and judged["verdict"] == "pass"


def test_the_peak_rss_and_the_kept_blocks_are_reported(run_rec, tmp_path):
    rec, rp, _ = run_rec
    rows = readings(rec)
    rows[1] = line(t_of(rec, "churn"), 10_000_000, 1003, rss_kb=99_999,
                   replication_sessions={"kept": 3, "by_peer": {"a": 1}}, persist_ask={"open": 2})
    judged, _ = pc.attach(rp, write(tmp_path / "p.jsonl", rows), tmp_path / "p.json")
    assert judged["memory"]["peak_rss_anon"]["kb"] == 99_999 and judged["memory"]["peak_rss_anon"]["phase"] == "churn"
    churn = next(x for x in judged["readings"] if x["phase"] == "churn")
    assert churn["replication_sessions"] == {"kept": 3, "by_peer": {"a": 1}} and churn["persist_ask"] == {"open": 2}
    assert "peak RssAnon 99999 kB in churn" in pc.summary(judged)


def test_a_seat_without_mallinfo2_is_unimplemented(run_rec, tmp_path):
    rec, rp, _ = run_rec
    rows = readings(rec)
    rows[0]["memory"] = {"mallinfo2": None, "note": "mallinfo2 is glibc-only"}
    judged, _ = pc.attach(rp, write(tmp_path / "n.jsonl", rows), tmp_path / "n.json")
    assert judged["verdict"] == "unimplemented" and "no mallinfo2.uordblks on the external seat" in judged["why"]


def test_a_run_cut_short_or_underloaded_stays_an_error_after_attach(run_rec, tmp_path):
    rec, _, _ = run_rec
    f = write(tmp_path / "f.jsonl", readings(rec))
    cut = {**rec, "stopped": {"ran": 3, "asked": 6, "why": "the churn was cut short: 3 of 6 asked peers ran"}}
    judged, _ = pc.attach(write(tmp_path / "cut.json", [cut]), f)
    assert judged["verdict"] == "error" and "cut short" in judged["why"]
    few = {**rec, "arrived": 2, "departed": 2}
    judged, _ = pc.attach(write(tmp_path / "few.json", [few]), f)
    assert judged["verdict"] == "error" and "only 2 of 6 throwaway peers arrived" in judged["why"]


@pytest.mark.parametrize("bad,says", [
    ("not json", "line 2: not JSON"),
    ("[1, 2]", "line 2: a reading is a JSON object, not list"),
    ('{"at": "2026-12-11T10:00:00Z", "memory": {}, "metrics": {}, "seat": 1}', "line 2: unknown member(s) ['seat']"),
    ('{"at": "2026-12-11T10:00:00+02:00", "memory": {}, "metrics": {}}', "line 2: `at` is RFC 3339 in UTC"),
    ('{"at": "2026-12-11T10:00Z", "memory": {}, "metrics": {}}', "line 2: `at` is RFC 3339 in UTC"),
    ('{"at": "2026-13-11T10:00:00Z", "memory": {}, "metrics": {}}', "line 2: `at` is RFC 3339 in UTC"),
    ('{"at": 1765447200, "memory": {}, "metrics": {}}', "line 2: `at` is RFC 3339 in UTC"),
    ('{"at": "2026-12-11T10:00:00Z", "metrics": {}}', "line 2: ['memory'] must be the route's raw answer"),
    ('{"at": "2026-12-11T10:00:00Z", "memory": "x", "metrics": []}', "['memory', 'metrics'] must be"),
    ('{"at": "2026-12-11T10:00:00Z", "memory": {}, "metrics": {}, "label": "peak"}', "line 2: `label` is one of"),
    ('{"at": "2026-12-11T10:00:00Z", "memory": {"mallinfo2": {"uordblks": "lots"}}, "metrics": {}}',
     "line 2: an answer holds a value that is not a number"),
    ('{"at": "2026-12-11T10:00:00Z", "memory": {}, "metrics": {"data": {"metrics_totals": '
     '{"mesh_node_repl_started": null}}}}', "line 2: an answer holds a value that is not a number"),
])
def test_each_malformed_line_is_refused_by_its_number_and_nothing_is_written(run_rec, tmp_path, bad, says):
    rec, rp, _ = run_rec
    good = readings(rec)
    f = write(tmp_path / "bad.jsonl", [good[0], bad] + good[1:])
    with pytest.raises(pc.AttachError) as e:
        pc.attach(rp, f, tmp_path / "out.json")
    assert says in str(e.value) and "1 malformed line(s)" in str(e.value)
    assert not (tmp_path / "out.json").exists()
    assert pc.attach(rp, write(tmp_path / "ok.jsonl", good), tmp_path / "out.json")[0]["verdict"] == "pass"


def test_every_bad_line_is_named_and_the_file_and_record_are_checked(run_rec, tmp_path):
    rec, rp, _ = run_rec
    f = write(tmp_path / "two.jsonl", ["{", "", "[]"])
    with pytest.raises(pc.AttachError, match=r"2 malformed line\(s\): line 1: not JSON.*line 3: a reading is"):
        pc.attach(rp, f)
    with pytest.raises(pc.AttachError, match="no readings in it"):
        pc.attach(rp, write(tmp_path / "empty.jsonl", []))
    with pytest.raises(pc.AttachError, match="cannot be read"):
        pc.attach(rp, tmp_path / "missing.jsonl")
    private = {**rec, "reach": "private", "seat": {"url": "http://127.0.0.1:5101"}}
    with pytest.raises(pc.AttachError, match="only a reach: canonical record takes attached readings"):
        pc.attach(write(tmp_path / "p.json", [private]), write(tmp_path / "r.jsonl", readings(rec)))
    with pytest.raises(pc.AttachError, match="holds no seat_peer_memory record"):
        pc.attach(write(tmp_path / "x.json", [{"name": "other"}]), tmp_path / "r.jsonl")
    with pytest.raises(pc.AttachError, match="not a complete reach: canonical record"):
        pc.attach(write(tmp_path / "ph.json", [{**rec, "phases": rec["phases"][:2]}]), tmp_path / "r.jsonl")
    with pytest.raises(pc.AttachError, match="never over it"):
        pc.attach(rp, tmp_path / "r.jsonl", rp)


# ── end to end: the mesh job, a live sampler on the stand-in canonical, the CLI ─

def test_the_mesh_job_record_judged_from_a_live_sampler_through_the_cli(tmp_path, capsys):
    binary = make_binary(tmp_path)
    can = FakeCanonical(binary, tmp_path / "w", mem="grow")
    (tmp_path / "spec.yaml").write_text(
        "harness_run: 1\nrun: spm\nduration_minutes: 5\n"
        "scenario: {reach: canonical, churn: 4, churn_wave: 2, settle: 0.4, reading_window_s: 0.6, per_peer_s: 1,\n"
        "           sync_quiet_s: 0.3, sync_every_s: 0.1, sync_cap_s: 2}\n"
        f"known_red: [{{case: {pc.NAME}, issue: '{pc.ISSUE}', versions: ['0.6.7']}}]\n", encoding="utf-8")
    env = {"PATH": os.environ["PATH"], mj.LOCAL_SERVER_ENV: binary, "STUB_MEM": "flat",
           "STUB_CANONICAL": can.node.transport}
    lines: list = []
    stop = threading.Event()

    def sampler():                                            # whoever may read the seat, every 0.1 s
        while not stop.is_set():
            lines.append(can.reading())
            stop.wait(0.1)
    th = threading.Thread(target=sampler, daemon=True)
    th.start()
    try:
        out = mj.native_provider({"mode": "run", "spec": "spec.yaml", "target": ""},
                                 capped.MeshClock(capped.clamp(5)), tmp_path / "w", root=tmp_path, env=env)
        time.sleep(0.4)                                       # the settled reading, inside the settled window
    finally:
        stop.set()
        th.join(5)
        can.stop()
        td.teardown(tmp_path / "w", grace=5)
    assert out["verdict"] == "unimplemented" and out["scenario"]["seat"]["readings"] == "external"
    assert "eyJstub" not in json.dumps(out)
    doc = {"command": "mesh", "verdict": out["verdict"], "failure": out.get("failure"), **out}
    rp = write(tmp_path / "mesh-all.json", [doc])
    before = sha(rp)
    f = write(tmp_path / "seat.jsonl", lines)
    assert cli.main(["churn", "attach", "--record", str(rp), "--readings", str(f)]) == 0
    printed = capsys.readouterr().out
    judged = json.loads(rp.with_name("mesh-all.judged.json").read_text(encoding="utf-8"))
    assert sha(rp) == before
    rec = judged["scenario"]
    assert rec["memory"]["verdict"] == "fail" and rec["memory"]["seat_sessions"] == 4, rec["memory"]
    assert judged["verdict"] == "pass" and rec["known_red"] == [{"step": pc.STEP, "issue": pc.ISSUE}]
    assert judged["attached"]["readings_sha256"] == sha(f) and judged["attached"]["record_sha256"] == before
    assert judged["attached"]["matched"] >= 5 and rec["memory"]["missing_phases"] == []
    assert "judged record:" in printed and "phase baseline:" in printed
    bad = write(tmp_path / "bad.jsonl", ["nope"])
    assert cli.main(["churn", "attach", "--record", str(rp), "--readings", str(bad)]) == 2
    assert "line 1: not JSON" in capsys.readouterr().err


def test_resolve_states_the_reach_and_the_peer_count_and_refuses_what_cannot_fit():
    from ciris_harness import resolve as r
    inputs = {"mode": "run", "target": "", "topology": ""}
    c = r.case_checks(inputs, {"scenario": {"reach": "canonical"}}, 20)
    assert c["reach"] == "canonical" and c["churn"] == 8 and c["max_churn_in_cap"] == 30
    with pytest.raises(r.ResolveFailure, match="at most 30 peers fit"):
        r.case_checks(inputs, {"scenario": {"reach": "canonical", "churn": 31}}, 20)
    with pytest.raises(r.ResolveFailure, match="scenario.reach is one of"):
        r.case_checks(inputs, {"scenario": {"reach": "prod"}}, 20)
