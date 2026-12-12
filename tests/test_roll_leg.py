"""Mode roll on a platform leg, in place (issue #13 F1-F5): the host runs the from-version, the consumer's upgrade
replaces it while it serves, the to-version must answer within its bound, named leftovers must be gone, and the
consumer's check is the oracle. The to-version may be the branch's own build, on a runner like the build's. All of
it against a fake host and a fake command: no real Windows or macOS runner has run this."""

from __future__ import annotations

import json

import pytest

from ciris_harness import capped
from ciris_harness import components as comp
from ciris_harness import install as inst
from ciris_harness import mesh as mj
from ciris_harness import platform_leg as pl
from ciris_harness import roll as rl
from ciris_harness import roll_leg
from ciris_harness import run_spec

FROM = {"name": "agent", "spec": "pypi:2.19.1", "form": "pypi", "version": "2.19.1", "detail": {}}


class Host:
    def __init__(self):
        self.calls, self.installed_from = [], None

    def _ok(self, name):
        self.calls.append(name)
        return f"{name} ok"

    def boot(self, leg, t): return self._ok("boot")

    def install(self, leg, t):
        self.installed_from = leg.roll["from"]["version"]
        return self._ok("install")

    def node(self, leg, t): return self._ok("node")

    def launch(self, leg, t):
        leg.test_url, leg.node_url = "http://127.0.0.1:9091", "http://127.0.0.1:8080"
        leg.vars["home"] = str(leg.work / "home")
        return self._ok("launch")

    def health(self, leg, t): return self._ok("health")
    def entry(self, leg, t): return self._ok("entry")
    def teardown(self, leg, t): return self._ok("teardown")


class App:
    """The app on the runner, faked through the leg's command seam: `version` prints what serves, `upgrade` moves it
    to `to` (or hangs, or exits non-zero), `check` passes when the data survived."""

    def __init__(self, to="2.20.0", upgrade_rc=0, upgrade_hangs=False, never_serves=False, check_rc=0,
                 serving="2.19.1"):
        self.serving, self.to, self.upgrade_rc, self.hangs = serving, to, upgrade_rc, upgrade_hangs
        self.never, self.check_rc, self.argvs = never_serves, check_rc, []

    def __call__(self, argv, cwd, limit, log, env=None):
        self.argvs.append(argv)
        log.parent.mkdir(parents=True, exist_ok=True)
        joined = " ".join(argv)
        out, rc = "", 0
        if "probe_version" in joined:
            out = f"ciris-agent {self.serving}"
        elif "--emit-baseline" in joined:
            out = "BASELINE=owner-7"
        elif "pip install" in joined:
            if self.hangs:
                log.write_text("", encoding="utf-8")
                return None, ""
            rc = self.upgrade_rc
            if rc == 0 and not self.never:
                self.serving = self.to
        elif "check_longjump_state" in joined:
            rc = self.check_rc
            out = "owner survived" if rc == 0 else "owner lost"
        log.write_text(out + "\n", encoding="utf-8")
        return rc, out


SPEC = {"component": "agent", "from": "pypi:2.19.1", "while_running": True,
        "version": "{python} tools/dev/probe_version.py --url {node_url}",
        "upgrade": "{python} -m pip install --force-reinstall ciris-agent=={to_version}",
        "baseline": "{python} tools/release/check_longjump_state.py --home {home} --emit-baseline",
        "check": "{python} tools/release/check_longjump_state.py --home {home} --baseline {baseline}",
        "leftovers": ["{work}/site/~iris_*"], "ready_timeout_s": 2, "upgrade_timeout_s": 30}


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(roll_leg, "POLL_S", 0.01)


def components(monkeypatch, agent: dict):
    monkeypatch.setenv(comp.ENV, json.dumps({"agent": agent}))


def go(tmp_path, app, spec=None, runs_on="windows-latest", roll_from=FROM, platform="windows"):
    host = Host()
    leg = pl.Leg(platform, tmp_path / "work" / platform, tmp_path / "evidence" / platform)
    run = pl.LegRun(host, leg, pl.Request(mode="roll", roll=spec or SPEC, roll_from=roll_from or {},
                                          runs_on=runs_on), tmp_path / "records", capped.MeshClock(capped.clamp(20)),
                    root=tmp_path, command=app)
    return run.run(), host


def rows(doc):
    return {m["name"]: m for m in doc["mode"]}


def test_an_in_place_upgrade_while_running_passes_in_order(tmp_path, monkeypatch):
    components(monkeypatch, {"name": "agent", "form": "pypi", "version": "2.20.0", "detail": {}})
    app = App()
    doc, host = go(tmp_path, app)
    assert doc["verdict"] == "pass", doc["failure"]
    assert host.installed_from == "2.19.1" and host.calls[-1] == "teardown"
    assert [m["name"] for m in doc["mode"]] == ["roll: plan", "roll: from serving", "roll: baseline",
                                                "roll: upgrade", "roll: to serving", "roll: leftovers", "roll: check"]
    assert app.argvs[-1][-1] == "owner-7"                              # the baseline reached the oracle
    assert any(a[-1] == "ciris-agent==2.20.0" for a in app.argvs)
    assert doc["roll"]["to"]["version"] == "2.20.0" and doc["roll"]["while_running"] is True


def test_the_branch_s_own_build_is_the_to_version(tmp_path, monkeypatch):
    built = {"name": "agent", "form": "build", "version": "abcdef123456", "detail": {"runs_on": "windows-latest"}}
    components(monkeypatch, built)
    work = tmp_path / "work"
    work.mkdir()
    (work / inst.STATE).write_text(json.dumps({"agent": {"status": "installed", "bin": "C:/w/ciris_agent.whl",
                                                         "version": "2.20.0.dev1",
                                                         "detail": {"says": "2.20.0.dev1"}}}), encoding="utf-8")
    spec = {**SPEC, "upgrade": "{python} -m pip install --force-reinstall {to_bin}"}
    app = App(to="2.20.0.dev1")
    doc, _ = go(tmp_path, app, spec)
    assert doc["verdict"] == "pass", doc["failure"]
    assert any(a[-1] == "C:/w/ciris_agent.whl" for a in app.argvs) and "the branch's own build" in \
        rows(doc)["roll: plan"]["detail"]


def test_a_build_made_on_another_runner_is_unimplemented_by_name_and_nothing_boots(tmp_path, monkeypatch):
    components(monkeypatch, {"name": "agent", "form": "build", "version": "abc", "detail": {"runs_on": ""}})
    doc, host = go(tmp_path, App())
    assert doc["verdict"] == "unimplemented" and host.calls == ["teardown"]
    assert "made on `ubuntu-latest`; this windows leg runs on `windows-latest`" in doc["failure"]


def test_a_build_that_was_not_installed_on_the_leg_is_an_error(tmp_path, monkeypatch):
    components(monkeypatch, {"name": "agent", "form": "build", "version": "abc",
                             "detail": {"runs_on": "windows-latest"}})
    doc, _ = go(tmp_path, App())
    assert doc["verdict"] == "error" and "was not installed on this leg" in doc["failure"]


@pytest.mark.parametrize("app, verdict, want", [
    (App(serving="2.18.0"), "error", "from serving: `version` did not print '2.19.1' within 2 s"),
    (App(upgrade_rc=1), "fail", "roll: upgrade: exit 1"),
    (App(upgrade_hangs=True), "error", "roll.upgrade did not finish within 30 s"),
    (App(never_serves=True), "error", "to serving: `version` did not print '2.20.0' within 2 s"),
    (App(check_rc=1), "fail", "roll: check: exit 1"),
])
def test_each_bound_and_each_refusal_is_named(tmp_path, monkeypatch, app, verdict, want):
    components(monkeypatch, {"name": "agent", "form": "pypi", "version": "2.20.0", "detail": {}})
    doc, host = go(tmp_path, app)
    assert doc["verdict"] == verdict and want in doc["failure"], doc["failure"]
    assert host.calls[-1] == "teardown"


def test_a_leftover_after_the_upgrade_fails_naming_it(tmp_path, monkeypatch):
    components(monkeypatch, {"name": "agent", "form": "pypi", "version": "2.20.0", "detail": {}})
    left = tmp_path / "work" / "windows" / "site" / "~iris_engine"
    left.mkdir(parents=True)
    doc, _ = go(tmp_path, App())
    assert doc["verdict"] == "fail" and "1 leftover(s) after the upgrade" in doc["failure"] and "~iris_engine" in \
        doc["failure"]


def test_stopped_first_runs_stop_before_the_upgrade(tmp_path, monkeypatch):
    components(monkeypatch, {"name": "agent", "form": "pypi", "version": "2.20.0", "detail": {}})
    spec = {**SPEC, "while_running": False, "stop": "{python} tools/dev/stop_agent.py"}
    app = App()
    doc, _ = go(tmp_path, app, spec)
    assert doc["verdict"] == "pass", doc["failure"]
    names = [m["name"] for m in doc["mode"]]
    assert names.index("roll: stop") < names.index("roll: upgrade")


def test_the_mesh_form_on_a_leg_and_the_in_place_form_in_the_mesh_are_unimplemented_by_name(tmp_path, monkeypatch):
    components(monkeypatch, {"name": "agent", "form": "pypi", "version": "2.20.0", "detail": {}})
    mesh_form = {"component": "agent", "from": "pypi:2.19.1", "boot": {"cmd": "x", "ready": "y"}, "check": "c"}
    doc, host = go(tmp_path, App(), mesh_form)
    assert doc["verdict"] == "unimplemented" and "is in place (`roll.upgrade`)" in doc["failure"]
    assert host.calls == ["teardown"]
    (tmp_path / "r.yaml").write_text(json.dumps({"harness_run": 1, "run": "r", "roll": SPEC}), encoding="utf-8")
    out = mj.native_provider({"mode": "roll", "spec": "r.yaml"}, capped.MeshClock(capped.clamp(10)), tmp_path / "w",
                             root=tmp_path, env={})
    assert out["verdict"] == "unimplemented" and "runs on a platform leg" in out["failure"]


@pytest.mark.parametrize("over, want", [
    ({"from": None}, "needs `from`"),
    ({"version": None}, "version is a command line"),
    ({"while_running": False}, "`stop` says how the from-version is stopped first"),
    ({"boot": {"cmd": "x"}}, "`boot` is the mesh form's"),
    ({"leftovers": "~*"}, "leftovers is a list of globs"),
    ({"ready_timeout_s": 99999}, "ready_timeout_s is seconds above 0 and at most 1800"),
])
def test_the_in_place_form_is_checked_by_name(over, want):
    doc = {k: v for k, v in {**SPEC, **over}.items() if v is not None}
    with pytest.raises(run_spec.SpecError, match=want.replace("`", ".")):
        run_spec.validate({"harness_run": 1, "run": "x", "roll": doc})
    with pytest.raises(run_spec.SpecError, match="belong to the in-place form"):
        run_spec.validate({"harness_run": 1, "run": "x", "roll": {
            "from": "pypi:1.0.0", "boot": {"cmd": "x", "ready": "y"}, "check": "c", "leftovers": []}})
    assert rl.in_place(SPEC)


def test_resolve_hands_each_leg_the_from_version_and_runs_no_mesh(tmp_path):
    from ciris_harness import resolve as r
    (tmp_path / "ciris-harness.json").write_text('{"harness": 2, "host": "CIRISAgent"}', encoding="utf-8")
    (tmp_path / "up.yaml").write_text(json.dumps({"harness_run": 1, "run": "up", "roll": SPEC}), encoding="utf-8")

    def pypi(name, v):
        return {"info": {"version": v, "requires_dist": ["ciris-server==0.6.7"]}, "urls": [{"filename": f"ciris_agent-{v}-py3-none-any.whl",
                                                  "digests": {"sha256": "a" * 64}}]}
    reads = comp.Reads(pypi=pypi, is_release=lambda repo, t: True, commit=lambda repo, ref: "f" * 40)
    out = r.resolve(r.inputs_from(json.dumps({"spec": "up.yaml", "mode": "roll", "platforms": "windows macos",
                                              "agent": "pypi:2.20.0"})), tmp_path, env={}, reads=reads, pins={})
    assert out["mesh"] == [] and [e["platform"] for e in out["platform"]] == ["windows", "macos"]
    assert all(e["roll_from"]["version"] == "2.19.1" and e["mode"] == "roll" for e in out["platform"])


def test_the_agent_s_windows_example_is_an_in_place_roll_the_engine_takes():
    from pathlib import Path
    ex = Path(__file__).resolve().parents[1] / "examples" / "agent"
    spec = run_spec.load(ex / "windows_upgrade.yaml")
    assert rl.in_place(spec["roll"]) and spec["roll"]["while_running"] is True and spec["roll"]["leftovers"]
    staged = run_spec.load(ex / "staged_qa_fixture.yaml")
    assert staged["suites"]["staged"]["homes"] == {"agent": "{work}/home"}
    assert staged["fixture_out"]["home"] == "agent"
