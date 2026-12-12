"""Containers a mesh suite starts (issue #13 D2, M2): declared by name or label, registered for teardown before the
suite's setup, removed as soon as the suite ends however it ends, and again by teardown; no docker with containers
declared is an `error` by name. And `{model}` in a mesh suite's command (L1, J): the run's model input."""

from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest

from ciris_harness import capped
from ciris_harness import mesh as mj
from ciris_harness import run_spec
from ciris_harness import suite as su
from ciris_harness import teardown as td


class FakeDocker:
    """`docker` faked: `running` is name -> labels; rm -f removes, ps --filter label=k=v lists."""

    def __init__(self, running: dict):
        self.running, self.calls = dict(running), []

    def __call__(self, args, timeout=60):
        self.calls.append(args)
        if args[:2] == ["rm", "-f"]:
            gone = [a for a in args[2:] if a not in self.running]
            for a in args[2:]:
                self.running.pop(a, None)
            if gone:
                return subprocess.CompletedProcess(args, 1, "", f"Error: No such container: {gone[0]}")
            return subprocess.CompletedProcess(args, 0, "", "")
        if args[:3] == ["ps", "-aq", "--filter"]:
            want = args[3][len("label="):]
            ids = [n for n, labels in self.running.items() if want in labels]
            return subprocess.CompletedProcess(args, 0, "\n".join(ids), "")
        return subprocess.CompletedProcess(args, 2, "", "unknown")


def suite(code: str, **kw) -> su.Suite:
    return su.validate("qa", {"cmd": f"{sys.executable} -c \"{code}\"", "format": "exit",
                              "containers": ["qa-postgres", "label=ciris.qa=1"], **kw})


def go(s, tmp_path, docker, env=None):
    clock = capped.MeshClock(capped.clamp(10))
    return su.run(s, {}, clock, tmp_path / "w", tmp_path, env=env or {"PATH": os.environ["PATH"]},
                  state_work=tmp_path / "w", docker=docker), clock


@pytest.mark.parametrize("code", ["pass", "raise SystemExit(3)", "import time; time.sleep(30)"])
def test_a_suite_s_containers_are_removed_however_it_ends(tmp_path, code):
    docker = FakeDocker({"qa-postgres": [], "c1": ["ciris.qa=1"], "c2": ["ciris.qa=1"], "other": ["x=1"]})
    r, _ = go(suite(code, timeout_minutes=0.02), tmp_path, docker)
    assert r["containers"] == [{"container": "qa-postgres", "result": "removed"},
                               {"container": "label=ciris.qa=1", "result": "removed 2"}]
    assert list(docker.running) == ["other"]                       # nothing it did not declare
    state = json.loads((tmp_path / "w" / td.STATE).read_text(encoding="utf-8"))
    assert state["containers"] == ["qa-postgres", "label=ciris.qa=1"]


def test_teardown_removes_registered_containers_and_says_what_was_already_gone(tmp_path):
    td.register_containers(tmp_path, ["qa-postgres", "label=ciris.qa=1", "gone"])
    docker = FakeDocker({"qa-postgres": [], "c1": ["ciris.qa=1"]})
    out = td.teardown(tmp_path, roots=[tmp_path], docker=docker)
    assert out["containers"] == [{"container": "qa-postgres", "result": "removed"},
                                 {"container": "label=ciris.qa=1", "result": "removed 1"},
                                 {"container": "gone", "result": "already gone"}]
    assert docker.running == {}


def test_containers_declared_with_no_docker_are_an_error_by_name_and_nothing_runs(tmp_path, monkeypatch):
    empty = tmp_path / "nobin"
    empty.mkdir()
    r, clock = go(suite("open('ran', 'w')"), tmp_path, None, env={"PATH": str(empty)})
    assert r["verdict"] == "error" and "declares containers ['qa-postgres', 'label=ciris.qa=1'], and docker is " \
                                      "not on this runner" in r["why"]
    assert clock.started is None and not (tmp_path / "ran").exists()
    monkeypatch.setattr(td.shutil, "which", lambda *a, **k: None)
    td.register_containers(tmp_path / "t", ["qa-postgres"])
    out = td.teardown(tmp_path / "t", roots=[tmp_path])
    assert out["containers"][0]["result"] == "error: containers were declared, and docker is not on this runner"


@pytest.mark.parametrize("bad", [["bad name"], [5], ["label="], "qa-postgres", ["-rf"]])
def test_a_container_declaration_is_checked_by_name(bad):
    with pytest.raises(run_spec.SpecError, match="`containers` is a list of docker container names"):
        run_spec.validate({"harness_run": 1, "run": "x", "suites": {"s": {"cmd": "x", "format": "exit",
                                                                         "containers": bad}}})


def test_model_fills_a_mesh_suite_s_command_from_the_run_s_model_input(tmp_path):
    out_file = tmp_path / "model.txt"
    code = f"import sys; open({str(out_file)!r}, 'w').write(sys.argv[1])"
    (tmp_path / "s.yaml").write_text(json.dumps({"harness_run": 1, "run": "s", "suites": {
        "battery": {"cmd": f"{sys.executable} -c \"{code}\" {{model}}", "format": "exit"}}}), encoding="utf-8")
    env = {"PATH": os.environ["PATH"], mj.LOCAL_SERVER_ENV: sys.executable}
    for chunk, want in (({"model": "openrouter:qwen/qwen3.6-35b-a3b"}, "openrouter:qwen/qwen3.6-35b-a3b"),
                        ({}, "mock")):
        out = mj.native_provider({"mode": "suite", "spec": "s.yaml", **chunk}, capped.MeshClock(capped.clamp(10)),
                                 tmp_path / "w", root=tmp_path, env=env)
        assert out["verdict"] == "pass", out.get("failure")
        assert out_file.read_text(encoding="utf-8") == want
