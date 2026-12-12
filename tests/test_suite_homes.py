"""A suite's `homes:` (issue #13 A7 for a consumer whose suites start their own nodes): registered with the run, so
teardown removes them and `fixture_out` may pack one; a declared home missing after the suite is `error`; a path
outside the work directory is refused."""

from __future__ import annotations

import json
import os
import sys
import zipfile

import pytest

from ciris_harness import capped
from ciris_harness import mesh as mj
from ciris_harness import run_spec
from ciris_harness import teardown as td


def spec(tmp_path, homes: dict, make: str, fixture_home: str = "agent") -> None:
    code = (f"import os; h = os.environ['CIRIS_HOME']; os.makedirs(h + '/data', exist_ok=True); "
            f"open(h + '/data/agent.db', 'w').write('rows') if {make!r} == 'yes' else None")
    (tmp_path / "s.yaml").write_text(json.dumps({
        "harness_run": 1, "run": "s",
        "suites": {"qa": {"cmd": f"{sys.executable} -c \"{code}\"", "format": "exit",
                          "env": {"CIRIS_HOME": "{work}/home"}, "homes": homes}},
        "fixture_out": {"home": fixture_home, "name": "upgrade-fixture-agent"}}), encoding="utf-8")


def go(tmp_path):
    return mj.native_provider({"mode": "suite", "spec": "s.yaml"}, capped.MeshClock(capped.clamp(10)),
                              tmp_path / "w", root=tmp_path,
                              env={"PATH": os.environ["PATH"], mj.LOCAL_SERVER_ENV: sys.executable,
                                   "GITHUB_SHA": "b" * 40})


def test_a_suite_s_declared_home_is_the_run_s_so_it_is_packed_and_torn_down(tmp_path):
    spec(tmp_path, {"agent": "{work}/home"}, "yes")
    out = go(tmp_path)
    assert out["verdict"] == "pass", out.get("failure")
    home = tmp_path / "w" / "suites" / "qa" / "home"
    assert out["suites"][0]["homes"] == {"agent": str(home.resolve())}
    assert out["fixture_out"]["status"] == "packed" and out["fixture_out"]["commit"] == "b" * 40
    names = zipfile.ZipFile(tmp_path / "w" / "fixture" / "upgrade-fixture-agent.zip").namelist()
    assert "data/agent.db" in names
    assert str(home.resolve()) in td.registered_homes(tmp_path / "w")
    td.teardown(tmp_path / "w", roots=[tmp_path / "w"])
    assert not home.exists()


def test_a_declared_home_that_is_not_there_after_the_suite_is_an_error(tmp_path):
    spec(tmp_path, {"agent": "{work}/home", "other": "{work}/never"}, "yes")
    out = go(tmp_path)
    assert out["verdict"] == "error" and "declared home(s) ['other'] do not exist after the suite" in out["failure"]
    assert out["fixture_out"]["status"] == "not packed"


def test_a_home_outside_the_work_directory_is_refused_and_nothing_runs(tmp_path):
    spec(tmp_path, {"agent": str(tmp_path / "elsewhere")}, "yes")
    out = go(tmp_path)
    assert out["verdict"] == "error" and "outside the work directory" in out["failure"]
    assert not (tmp_path / "elsewhere").exists()


def test_without_homes_a_suite_s_home_is_still_not_the_run_s(tmp_path):
    spec(tmp_path, {}, "yes")
    out = go(tmp_path)
    assert out["verdict"] == "error" and "is not a home this run created" in out["failure"]


@pytest.mark.parametrize("suites, want", [
    ({"a": {"cmd": "x", "format": "exit", "homes": ["{work}/h"]}}, "`homes` maps a name"),
    ({"a": {"cmd": "x", "format": "exit", "homes": {"roll": "{work}/h"}}}, "`homes` maps a name"),
    ({"a": {"cmd": "x", "format": "exit", "homes": {"h": "{work}/h"}},
      "b": {"cmd": "y", "format": "exit", "homes": {"h": "{work}/h"}}}, "which suites.a names too"),
])
def test_homes_are_checked_by_name(suites, want):
    with pytest.raises(run_spec.SpecError, match=want.replace("`", ".")):
        run_spec.validate({"harness_run": 1, "run": "x", "suites": suites})
