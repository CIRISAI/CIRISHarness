"""CIRISHarness#85: off CI, the names a driven run types are minted per run. On macOS the node keeps the owner's
wrapper key in the login keychain under the owner's label, so every local first run typing `gate`, and every local
scene typing `qa-scene-<platform>-<device>`, shared one item; a node built from another executable then stopped at
the keychain's prompt. On CI (`CI`, `GITHUB_ACTIONS`) nothing changes: a runner's keychain is new each time.

Fakes: test_facts's `run` and `dial run` commands (the cards, the app and the drive faked)."""

from __future__ import annotations

import re

import pytest

from ciris_harness import card_reach
from ciris_harness import first_run as fr

from test_facts import clean, dial_cmd, run_cmd  # noqa: F401 — the fixtures

MINTED = re.compile(r"^gate-[0-9a-f]{8}$")


@pytest.fixture()
def off_ci(monkeypatch):
    monkeypatch.delenv("CI", raising=False)
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)


@pytest.fixture()
def on_ci(monkeypatch):
    monkeypatch.setenv("CI", "true")


@pytest.mark.parametrize("env, want", [({}, False), ({"CI": "true"}, True), ({"CI": "1"}, True),
                                       ({"GITHUB_ACTIONS": "true"}, True), ({"CI": "false"}, False),
                                       ({"CI": ""}, False)])
def test_on_ci_reads_the_runner_s_environment(env, want):
    assert card_reach.on_ci(env) is want


def test_a_minted_name_is_the_word_on_ci_and_new_each_time_off_it():
    assert card_reach.minted("scene", {"CI": "true"}) == "scene"
    a, b = card_reach.minted("scene", {}), card_reach.minted("scene", {})
    assert re.fullmatch(r"scene-[0-9a-f]{8}", a) and a != b
    assert len(card_reach.test_name(a, "android", "b")) < 64, "the test name is not cut short by the mint"


def test_the_first_run_s_label_and_name_are_minted_together_unless_given():
    texts = dict(fr.DEFAULT_TEXTS)
    out = fr.minted_texts(texts, env={})
    assert set(out) == {"label", "name"} and MINTED.match(out["label"]) and out["label"] == out["name"]
    assert fr.minted_texts(texts, env={"GITHUB_ACTIONS": "true"}) == {}, "on CI the fixed default stays"
    assert set(fr.minted_texts(texts, given={"label"}, env={})) == {"name"}, "a given text is never replaced"
    assert fr.minted_texts({**texts, "label": "mine", "name": "mine"}, env={}) == {}, "a spec's own text stays"


def test_a_local_first_run_types_a_label_of_its_own_and_records_it(run_cmd, off_ci):  # noqa: F811
    rc, rec, events = run_cmd()
    typed = events[-1][1]
    assert rc == 0 and MINTED.match(typed["label"]) and typed["name"] == typed["label"]
    assert rec["request"]["texts"]["label"] == typed["label"], "a replay types the same label again"
    rc, rec2, events = run_cmd()
    assert events[-1][1]["label"] != typed["label"], "each run its own"
    rc, rec, events = run_cmd("--text", "label=qa-mine", "--text", "name=Mine")
    assert (events[-1][1]["label"], events[-1][1]["name"]) == ("qa-mine", "Mine")


def test_a_first_run_on_ci_keeps_the_default(run_cmd, on_ci):  # noqa: F811
    rc, rec, events = run_cmd()
    assert (events[-1][1]["label"], events[-1][1]["name"]) == ("gate", "gate")


def test_scene_run_mints_its_run_id_off_ci(tmp_path, monkeypatch, capsys, off_ci):
    import json
    from types import SimpleNamespace

    import yaml

    from ciris_harness import card_dial as cd
    from ciris_harness import harness_config as hc
    from ciris_harness import scene
    from test_scene import SPEC as SCENE, Shooter, planner
    (tmp_path / "runs").mkdir()
    (tmp_path / "ciris-harness.json").write_text(json.dumps({"harness": 2, "host": "X", "runs": "runs"}),
                                                 encoding="utf-8")
    (tmp_path / "runs" / "meet.yaml").write_text(yaml.safe_dump(SCENE), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    real_plan, runs = scene.plan, []
    monkeypatch.setattr(scene, "plan", lambda spec, pl_=None: real_plan(spec, planner()))
    monkeypatch.setattr(fr, "_screen", lambda url: Shooter())
    monkeypatch.setattr(fr.cp, "Journey", lambda cfg=None: SimpleNamespace(ov=None))
    monkeypatch.setattr(cd, "_origin_ctx", lambda ov, dest, mode: ("CSD-083", {}))
    monkeypatch.setattr(scene, "run", lambda sp, spec, ex, *a, **kw: (
        runs.append(ex["a"].driver.run_id), {"verdict": "pass"})[1])
    hc.use(None)
    try:
        for argv in ([], ["--run", "mine"]):
            assert scene.main(["run", "meet", "--device", "a", "--test-url", "http://a", "--capture", "none",
                               *argv]) == 0
    finally:
        hc.use(None)
    assert re.fullmatch(r"scene-[0-9a-f]{8}", runs[0]) and runs[1] == "mine"
    assert f"run id {runs[0]}" in capsys.readouterr().out


def test_dial_run_mints_its_run_id_off_ci_and_keeps_the_word_on_ci(dial_cmd, monkeypatch, capsys):  # noqa: F811
    monkeypatch.delenv("CI", raising=False)
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    rc, rec, planned, driven = dial_cmd()
    assert rc == 0 and re.fullmatch(r"dial-[0-9a-f]{8}", rec["run_id"])
    assert f"run id {rec['run_id']}" in capsys.readouterr().out
    monkeypatch.setenv("CI", "true")
    rc, rec, planned, driven = dial_cmd()
    assert rec["run_id"] == "dial"


def test_the_run_id_is_the_word_when_workers_share_it_or_when_given():
    assert fr.default_run("scene", "r-7", workers=False, env={}) == "r-7"
    assert fr.default_run("dial", None, workers=True, env={}) == "dial", "workers were started with the default"
    assert fr.default_run("scene", None, workers=False, env={"CI": "true"}) == "scene"
    assert re.fullmatch(r"scene-[0-9a-f]{8}", fr.default_run("scene", None, workers=False, env={}))
