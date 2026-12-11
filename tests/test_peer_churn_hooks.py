"""The seat_peer_memory case's two optional steps (peer_churn.py, CIRISHarness#2): the seat-tools hook (a consumer's
`walk(pid, args) -> dict`, once on the settled seat, bounded) and the holdings record (a consumer's
`holdings(home) -> {family: [ids]}`, polled on each throwaway before its teardown until quiet or capped). Each failure
mode, each settings refusal with its planted red, the estimate growing by each step's expected cost, `resolve`
refusing a spec that the holdings push past its minutes, and the run-time guard cutting a slow churn short (`error`). The clocks are injected: no test waits out a quiet window."""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import textwrap
import threading
import time
import urllib.request
from pathlib import Path

import pytest

from ciris_harness import capped
from ciris_harness import components as c
from ciris_harness import harness_config as hc
from ciris_harness import native
from ciris_harness import peer_churn as pc
from ciris_harness import resolve as r

STUB = Path(__file__).resolve().parent / "fixtures" / "stub_server.py"
SMALL = {"churn": 4, "churn_wave": 2, "settle": 0, "sample_every": 2, "returning": 0, "arrive_timeout_s": 10}
CONSUMER = "churn_hooks_consumer"
#: A consumer's module, as CIRISServer's harness would carry it: a walker and a probe, each with a broken twin.
CONSUMER_SRC = textwrap.dedent('''
    import time
    from pathlib import Path

    def walk(pid, args):
        return {"pid": pid, "args": args, "heaps": 1, "inuse_mb": 1.5}

    def walk_raises(pid, args):
        raise RuntimeError("no /proc/%d/maps here" % pid)

    def walk_list(pid, args):
        return [pid]

    def walk_slow(pid, args):
        time.sleep(5)
        return {}

    def holdings(home):
        if not Path(home).is_dir():             # polled before the teardown: the home is still there
            raise FileNotFoundError(str(home))
        return {"contacts": ["c1"], "rooms": ["r1", "r2"]}

    def holdings_raises(home):
        raise OSError("store locked")
''')


@pytest.fixture(scope="module")
def consumer_module(tmp_path_factory):
    d = tmp_path_factory.mktemp("consumer")
    (d / f"{CONSUMER}.py").write_text(CONSUMER_SRC, encoding="utf-8")
    sys.path.insert(0, str(d))                     # the workflow's PYTHONPATH, for the test process
    yield CONSUMER
    sys.path.remove(str(d))
    sys.modules.pop(CONSUMER, None)


@pytest.fixture()
def binary(tmp_path) -> str:
    p = tmp_path / "bin" / "ciris-server"
    p.parent.mkdir()
    p.write_text(f"#!/bin/sh\nexec {sys.executable} {STUB} \"$@\"\n", encoding="utf-8")
    p.chmod(p.stat().st_mode | stat.S_IXUSR)
    return str(p)


class FakeClock:
    """Per thread (the peers of a wave poll in parallel): `sleep` moves that thread's time, nothing waits."""

    def __init__(self):
        self.local = threading.local()

    def now(self) -> float:
        return getattr(self.local, "t", 0.0)

    def sleep(self, s: float) -> None:
        self.local.t = self.now() + s


def go(binary, work, **kw):
    m = native.NativeMesh(binary, work, capped.MeshClock(capped.clamp(10)),
                          env={"PATH": os.environ["PATH"], "STUB_MEM": "flat"}, health_timeout=30)
    clock = FakeClock()
    try:
        return pc.run(pc.settings({**SMALL, **kw}), m, version="0.6.7", os_name="Linux", now=clock.now,
                      sleep=clock.sleep)
    finally:
        m.stop_all()


# ── the holdings poll, on a fake clock ───────────────────────────────────────

def probe_of(counts):
    """A probe answering a family with counts[i] ids at the i-th sample (the last count repeats)."""
    seen = {"n": 0}

    def probe(home):
        k = counts[min(seen["n"], len(counts) - 1)]
        seen["n"] += 1
        return {"rooms": [f"r{i}" for i in range(k)], "contacts": ["c"]}
    return probe


def poll(probe, **kw):
    clock = FakeClock()
    args = {"quiet_s": 10.0, "every_s": 2.0, "cap_s": 180.0, **kw}
    return pc.poll_holdings(probe, Path("/nowhere"), now=clock.now, sleep=clock.sleep, **args)


def test_a_quiet_peer_is_recorded_after_ten_seconds_of_an_unchanged_count():
    got = poll(probe_of([2]))
    assert got == {"families": {"contacts": ["c"], "rooms": ["r0", "r1"]}, "count": 3, "quiet_after_s": 10.0,
                   "capped": False, "samples": 6}                       # 0, 2, 4, 6, 8, 10


def test_a_growing_peer_is_quiet_ten_seconds_after_its_last_change():
    got = poll(probe_of([0, 1, 3, 5, 5]))                               # last change at the 4th sample (t=6)
    assert got["count"] == 6 and got["quiet_after_s"] == 16.0 and not got["capped"]


def test_a_peer_that_never_goes_quiet_is_recorded_at_the_cap_with_capped_true():
    got = poll(probe_of(list(range(1000))))
    assert got["capped"] is True and got["quiet_after_s"] == 180.0 and got["count"] == 91
    assert poll(probe_of(list(range(1000))), cap_s=30.0)["quiet_after_s"] == 30.0


def test_a_probe_that_raises_or_answers_malformed_is_that_peers_error_keeping_the_last_good_answer():
    def boom(home):
        raise OSError("store locked")
    got = poll(boom)
    assert got["error"] == "OSError: store locked" and got["samples"] == 0 and "families" not in got
    answers = iter([{"rooms": ["r"]}, {"rooms": "r"}])
    got = poll(lambda h: next(answers))
    assert "not dict[str, list[str]]" in got["error"] and got["families"] == {"rooms": ["r"]} and got["count"] == 1
    for bad in (["r"], {"rooms": [1]}, {1: ["r"]}, None):
        assert "not dict[str, list[str]]" in poll(lambda h, b=bad: b)["error"]


# ── the seat-tools call ──────────────────────────────────────────────────────

def test_the_seat_tools_call_records_its_dict_or_why_not():
    got = pc.call_seat_tools(lambda pid, args: {"pid": pid, "args": args}, 42, ["--top", "5"], 5)
    assert got["ok"] and got["result"] == {"pid": 42, "args": ["--top", "5"]} and got["seconds"] >= 0

    def raises(pid, args):
        raise RuntimeError("no /proc here")
    got = pc.call_seat_tools(raises, 1, [], 5)
    assert not got["ok"] and got["error"] == "RuntimeError: no /proc here" and "result" not in got
    got = pc.call_seat_tools(lambda pid, args: [pid], 1, [], 5)
    assert not got["ok"] and got["error"].startswith("returned list") and "not a dict" in got["error"]
    gate = threading.Event()
    got = pc.call_seat_tools(lambda pid, args: gate.wait(10) or {}, 1, [], 0.2)
    gate.set()
    assert not got["ok"] and got["error"] == "timed out after 0.2 s"


def test_a_named_function_is_imported_by_name_or_refused_naming_it(consumer_module):
    assert hc.import_callable(f"{consumer_module}:walk")(7, [])["pid"] == 7
    for name, says in (("nodots", "`package.module:function`"), ("a.b:c:d", "`package.module:function`"),
                       ("no_such_consumer_mod:walk", "cannot be imported"),
                       (f"{consumer_module}:nope", "has no callable 'nope'")):
        with pytest.raises(hc.HarnessError, match=None) as e:
            hc.import_callable(name, "seat-tools hook")
        assert says in str(e.value)


# ── settings: each refusal, with its planted red ─────────────────────────────

@pytest.mark.parametrize("doc,says", [
    ({"seat_tools": "walk"}, "scenario.seat_tools names a function as `package.module:function`"),
    ({"holdings": "m:f:g"}, "scenario.holdings names a function"),
    ({"holdings": 3}, "scenario.holdings names a function"),
    ({"seat_tools_args": ["x"]}, "set without scenario.seat_tools"),
    ({"holdings_cap_s": 60}, "set without scenario.holdings"),
    ({"seat_tools": "m:f", "seat_tools_args": "--x"}, "seat_tools_args is a list of strings"),
    ({"seat_tools": "m:f", "seat_tools_args": [1]}, "seat_tools_args is a list of strings"),
    ({"seat_tools": "m:f", "seat_tools_required": "yes"}, "seat_tools_required is a boolean"),
    ({"seat_tools": "m:f", "seat_tools_timeout_s": 0}, "seat_tools_timeout_s is a number of seconds more than 0"),
    ({"seat_tools": "m:f", "seat_tools_timeout_s": 601}, "at most 600"),
    ({"holdings": "m:f", "holdings_quiet_s": -1}, "holdings_quiet_s is a number of seconds more than 0"),
    ({"holdings": "m:f", "holdings_every_s": True}, "holdings_every_s is a number of seconds"),
    ({"holdings": "m:f", "holdings_cap_s": float("inf")}, "holdings_cap_s is a number of seconds"),
    ({"holdings": "m:f", "holdings_cap_s": 901}, "at most 900"),
    ({"holdings": "m:f", "holdings_every_s": 12}, "holdings_every_s (12) <= holdings_quiet_s (10)"),
    ({"holdings": "m:f", "holdings_cap_s": 5}, "<= holdings_cap_s (5)"),
])
def test_each_hook_settings_refusal_names_the_member(doc, says):
    with pytest.raises(pc.ChurnError) as e:
        pc.settings(doc)
    assert says in str(e.value)


def test_the_unplanted_hook_settings_pass_with_their_defaults():
    s = pc.settings({"seat_tools": "harness.native.heap:walk", "holdings": "harness.native.store:holdings"})
    assert (s["seat_tools_args"], s["seat_tools_timeout_s"], s["seat_tools_required"]) == ([], 30.0, False)
    assert (s["holdings_quiet_s"], s["holdings_every_s"], s["holdings_cap_s"]) == (10.0, 2.0, 180.0)
    s = pc.settings({})
    assert s["seat_tools"] == "" and s["holdings"] == ""


# ── the estimate, the cap, resolve ───────────────────────────────────────────

def test_the_estimate_grows_by_each_steps_expected_cost_and_what_fits_shrinks():
    base = pc.settings({})
    assert pc.estimate_s(base) == 560.0 and pc.max_churn(base, 20) == 840
    held = pc.settings({"holdings": "m:f"})
    assert pc.estimate_s(held) == 560.0 + 25 * (10 + 2)                # 25 waves, each a quiet store's wait
    tools = pc.settings({"seat_tools": "m:f", "seat_tools_timeout_s": 45})
    assert pc.estimate_s(tools) == 560.0 + 45
    both = pc.settings({"holdings": "m:f", "holdings_cap_s": 60, "seat_tools": "m:f", "churn": 10, "churn_wave": 3})
    assert pc.estimate_s(both) == 30 + 10 + 4 * 12 + 120 + 30 + 210    # the cap is the guard's, not the estimate's
    # the server's normal churn (200 peers) with holdings fits a 60-minute mesh by the estimate (and 20 minutes)
    assert pc.fit_problems(held, 60) == [] and pc.fit_problems(held, 20) == []
    # what fits: the largest churn whose estimate is within the cap, holdings counted per wave
    n = pc.max_churn(held, 20)
    assert pc.estimate_s({**held, "churn": n}) <= 1200 < pc.estimate_s({**held, "churn": n + 1})
    assert n == 336 and pc.max_churn(held, 60) == 1296
    bad = pc.fit_problems({**held, "churn": 500}, 20)                  # 500 fit 20 min without the holdings
    assert pc.fit_problems({**base, "churn": 500}, 20) == []
    assert bad and "holdings about 12 s per wave x 63 waves" in bad[0] and "at most 336 peers fit" in bad[0]
    assert pc.max_churn(pc.settings({"holdings": "m:f", "settle": 900, "holdings_cap_s": 900}), 20) == 24


def test_the_run_time_guard_asks_for_the_worst_case_of_the_next_wave_and_all_that_follows():
    s = pc.settings({"holdings": "m:f", "seat_tools": "m:f", "seat_tools_timeout_s": 45})
    assert pc.guard_need_s(s) == 8 * 1.0 + 180 + 120 + 45 + 2 * 3 * pc.RETURN_S + pc.TEARDOWN_S
    assert pc.guard_need_s(pc.settings({})) == 8 + 120 + 180 + pc.TEARDOWN_S


READS = c.Reads(tags=lambda repo: [("v0.6.7", "bbbb0067")], is_release=lambda repo, t: t == "v0.6.7",
                latest=lambda repo: "v0.6.7", commit=lambda repo, ref: "f" * 40, pypi=lambda n, v: None,
                fetch=lambda u: b"")


def test_resolve_refuses_a_spec_whose_holdings_cannot_fit_without_importing_the_probe(tmp_path, monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("a test reached the network")
    monkeypatch.setattr(urllib.request, "urlopen", refuse)
    monkeypatch.setattr(subprocess, "run", refuse)
    (tmp_path / "runs").mkdir()
    (tmp_path / "ciris-harness.json").write_text(json.dumps({"harness": 2, "host": "CIRISServer", "runs": "runs"}),
                                                 encoding="utf-8")

    def resolve(churn):
        (tmp_path / "runs" / "spm.yaml").write_text(
            "harness_run: 1\nrun: spm\ncomponents: {server: v0.6.7}\n"
            f"scenario: {{churn: {churn}, holdings: 'not_importable_here.store:holdings', "
            "seat_tools: 'not_importable_here.heap:walk'}\n", encoding="utf-8")
        return r.resolve(r.inputs_from(json.dumps({"spec": "spm"})), tmp_path, env={"GITHUB_SHA": "1" * 40},
                         reads=READS, pins={"server": ("v0.6.7", "bbbb0067")})
    ok = resolve(15)                                                    # 15 fit 20 min with holdings and tools
    assert ok["case"]["churn"] == 15 and ok["case"]["estimate_s"] <= 1200
    assert resolve(200)["case"]["churn"] == 200                         # the server's normal churn fits
    with pytest.raises(r.ResolveFailure, match="holdings about 12 s per wave"):
        resolve(500)                                                    # fits without the holdings, not with


# ── on a stub node ───────────────────────────────────────────────────────────

def test_both_steps_on_a_stub_seat_record_the_walk_and_each_peers_holdings(binary, tmp_path, consumer_module):
    rec = go(binary, tmp_path / "w", seat_tools=f"{consumer_module}:walk", seat_tools_args=["--top", "3"],
             holdings=f"{consumer_module}:holdings")
    assert rec["verdict"] == "pass", rec["why"]
    t = rec["seat_tools"]
    assert t["ok"] and t["pid"] and t["result"] == {"pid": t["pid"], "args": ["--top", "3"], "heaps": 1,
                                                    "inuse_mb": 1.5}
    for p in rec["peers"]:
        assert p["holdings"] == {"families": {"contacts": ["c1"], "rooms": ["r1", "r2"]}, "count": 3,
                                 "quiet_after_s": 10.0, "capped": False, "samples": 6}, p
    assert rec["holdings"] == {"probe": f"{consumer_module}:holdings", "quiet_s": 10.0, "every_s": 2.0,
                               "cap_s": 180.0, "peers": 4, "capped": 0, "errors": 0}
    assert not any((tmp_path / "w" / "churn").glob("*/home"))          # and the homes still go after


def test_a_broken_hook_or_probe_is_recorded_and_does_not_fail_the_case_unless_required(binary, tmp_path,
                                                                                         consumer_module):
    rec = go(binary, tmp_path / "a", seat_tools=f"{consumer_module}:walk_raises",
             holdings=f"{consumer_module}:holdings_raises")
    assert rec["verdict"] == "pass"
    assert rec["seat_tools"]["ok"] is False and "RuntimeError: no /proc/" in rec["seat_tools"]["error"]
    assert "not required, not counted" in rec["why"]
    assert all(p["holdings"]["error"] == "OSError: store locked" for p in rec["peers"])
    assert rec["holdings"]["errors"] == 4
    rec = go(binary, tmp_path / "b", seat_tools=f"{consumer_module}:walk_list", seat_tools_required=True)
    assert rec["verdict"] == "error" and "seat tools (required)" in rec["why"] and "not a dict" in rec["why"]
    rec = go(binary, tmp_path / "c", seat_tools=f"{consumer_module}:walk_slow", seat_tools_timeout_s=0.3,
             seat_tools_required=True)
    assert rec["verdict"] == "error" and "timed out after 0.3 s" in rec["seat_tools"]["error"]


def test_a_hook_or_probe_that_cannot_be_imported_is_named(binary, tmp_path, consumer_module):
    rec = go(binary, tmp_path / "a", seat_tools="no_such_consumer_mod:walk")
    assert rec["verdict"] == "pass" and "cannot be imported" in rec["seat_tools"]["error"]
    rec = go(binary, tmp_path / "b", holdings="no_such_consumer_mod:holdings")
    assert rec["verdict"] == "error" and "the holdings the run asked for were not recorded" in rec["why"]
    assert "PYTHONPATH" in rec["holdings"]["error"] and all("holdings" not in p for p in rec["peers"])


def test_the_example_spec_validates_and_its_comment_tells_the_cap_truly():
    import yaml
    from ciris_harness import run_spec
    doc = yaml.safe_load((Path(__file__).resolve().parents[1] / "examples" / "server"
                          / "seat-peer-memory-tools.yaml").read_text(encoding="utf-8"))
    run_spec.validate(doc)
    s = pc.settings(doc["scenario"])
    assert s["seat_tools"] and s["holdings"]
    assert s["churn"] == 200 and doc["duration_minutes"] == 20
    assert pc.estimate_s(s) == 890.0 and pc.fit_problems(s, 20) == []
    assert pc.max_churn(s, 20) == 320 and "at most 320 peers fit" in pc.fit_problems({**s, "churn": 321}, 20)[0]
    assert pc.guard_need_s(s) == 548.0


def test_a_slow_probe_trips_the_guard_and_the_short_churn_is_an_error_naming_how_many_ran(binary, tmp_path,
                                                                                            consumer_module,
                                                                                            monkeypatch):
    """The planted slow store: each probe answer costs 60 s of mesh time, so the first wave's holdings eat the
    10-minute mesh and the guard (the next wave at its worst, then the settle and teardown) stops the churn."""
    offset = {"s": 0.0}
    lock = threading.Lock()
    clock = capped.MeshClock(capped.clamp(10), now=lambda: time.time() + offset["s"])
    probe = hc.import_callable(f"{consumer_module}:holdings")

    def slow(home):
        with lock:
            offset["s"] += 60.0
        return probe(home)
    m = native.NativeMesh(binary, tmp_path / "w", clock, env={"PATH": os.environ["PATH"], "STUB_MEM": "flat"},
                          health_timeout=30)
    fake = FakeClock()
    real = hc.import_callable
    monkeypatch.setattr(hc, "import_callable",
                        lambda name, what="": slow if name.endswith(":holdings") else real(name, what))
    try:
        rec = pc.run(pc.settings({**SMALL, "churn": 6, "holdings": f"{consumer_module}:holdings"}), m,
                     version="0.6.7", os_name="Linux", now=fake.now, sleep=fake.sleep)
    finally:
        m.stop_all()
    assert rec["verdict"] == "error", rec["why"]
    assert rec["stopped"]["ran"] == 2 and rec["stopped"]["asked"] == 6
    assert "the churn was cut short: 2 of 6 asked peers ran" in rec["why"]
    assert rec["memory"]["verdict"] == "error" and len(rec["peers"]) == 2
