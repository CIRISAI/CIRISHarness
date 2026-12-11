"""Local iteration: mesh reads install's `local` record, and `suite` runs one suite (with what it needs)."""
import json

from ciris_harness import install as inst
from ciris_harness import mesh


def test_the_install_record_names_the_local_binary(tmp_path):
    (tmp_path / inst.STATE).write_text(json.dumps({
        "server": {"name": "server", "status": inst.LOCAL, "bin": "/x/ciris-server"},
        "agent": {"name": "agent", "status": "unused", "bin": ""}}), encoding="utf-8")
    assert mesh._local({}, tmp_path) == {"server": "/x/ciris-server"}


def test_the_env_wins_and_no_record_is_nothing(tmp_path):
    assert mesh._local({mesh.LOCAL_SERVER_ENV: "/y"}, tmp_path) == {"server": "/y"}
    assert mesh._local({}, tmp_path) == {}
    (tmp_path / inst.STATE).write_text("not json", encoding="utf-8")
    assert mesh._local({}, tmp_path) == {}


def _spec(tmp_path):
    (tmp_path / "ok.py").write_text(
        "import json,sys\njson.dump({'verdict':'PASS','steps':[]}, open(sys.argv[1],'w'))\n", encoding="utf-8")
    body = "    cmd: \"python3 ok.py {report}\"\n    report: \"{work}/{name}.json\"\n    format: native\n"
    (tmp_path / "spec.yaml").write_text("harness_run: 1\nrun: x\nsuites:\n  native:\n" + body + "  roll:\n" + body,
                                       encoding="utf-8")


def _run(tmp_path, chunk_extra):
    from ciris_harness import capped
    fake = {"server": inst.Installed("server", inst.LOCAL, "0", "/bin/true")}
    return mesh.native_provider({"mode": "suite", "spec": "spec.yaml", "target": "x", **chunk_extra},
                                capped.MeshClock(capped.clamp(5)), tmp_path / "w", root=tmp_path, env={},
                                installer=lambda *a, **k: fake)


def test_one_named_suite_runs_alone(tmp_path):
    _spec(tmp_path)
    names = [s["suite"] for s in _run(tmp_path, {"suite": "native"})["suites"]]
    assert names == ["native"]


def test_an_unknown_suite_is_named(tmp_path):
    _spec(tmp_path)
    out = _run(tmp_path, {"suite": "nope"})
    assert out["verdict"] == "error" and "nope" in out["failure"]
