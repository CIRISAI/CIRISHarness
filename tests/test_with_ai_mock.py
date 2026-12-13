"""The mock model as a with-AI provider (CIRISAgent's adoption, CIRISAgent#1452): `model: mock:<name>` drives the
with-AI destination on a leg for free (provider `mock`, no secret, no key check, card mode `agent`, the host's `ai`
part told the provider), and the record says plainly that it ran against the mock model. Bare `mock` is still a node
run, and a real provider with no key is still `unimplemented`, never quietly mock."""

from __future__ import annotations

import json

import pytest

from ciris_harness import platform_leg as pl
from ciris_harness import resolve as r
from ciris_harness import with_ai

from test_with_ai import Host, accepted, leg

MOCK = "mock:llm"


def test_mock_by_name_is_a_with_ai_run_with_no_secret_and_no_key_check():
    def no_http(*a, **k):
        raise AssertionError("the mock model needs no key check")
    got = with_ai.decide(MOCK, {}, {"required": True, "key_check": "provider"}, http=no_http)
    assert (got["verdict"], got["provider"], got["id"], got["secret"], got["key_check"]) == (
        "pass", "mock", "llm", None, "none")
    assert "ran against the MOCK model (mock:llm), not a real provider" in got["detail"]


def test_a_mock_leg_drives_the_with_ai_destination_in_card_mode_agent(tmp_path, monkeypatch):
    host = Host()
    doc, cmd = leg(tmp_path, monkeypatch, host, key=None, model=MOCK)
    assert doc["verdict"] == "pass", doc["failure"]
    (argv,) = cmd.argvs
    assert argv[3:7] == ["run", "new_id_with_agent", "--mode", "agent"]
    assert "--text-env" not in argv                                  # no secret to read
    assert {"api_key=mock", "provider=mock", "model=llm"} <= set(argv)
    assert host.seen_model == {"asked": MOCK, "provider": "mock", "id": "llm", "secret": None, "required": False}
    assert [s["name"] for s in doc["steps"]][-1] == "ai"


def test_the_record_says_plainly_that_the_with_ai_leg_ran_against_the_mock_model(tmp_path, monkeypatch):
    doc, _ = leg(tmp_path, monkeypatch, Host(), key=None, model=MOCK)
    m = doc["model"]
    assert m["mock"] is True and m["provider"] == "mock" and m["key_check"] == "none"
    assert "ran against the MOCK model (mock:llm), not a real provider" in m["says"]
    assert "MOCK model" in m["answered_says"]
    row = next(x for x in doc["mode"] if x["name"] == "model")
    assert row["verdict"] == "pass" and "MOCK model" in row["detail"]
    assert "model mock:llm (the mock model)" in doc["board"]


def test_a_mock_leg_still_needs_the_host_s_ai_part(tmp_path, monkeypatch):
    doc, cmd = leg(tmp_path, monkeypatch, Host(ai=False), key=None, model=MOCK)
    assert doc["verdict"] == "unimplemented" and "has no `ai` part" in doc["failure"] and cmd.argvs == []


def test_harness_card_mode_still_overrides_on_a_mock_leg(tmp_path, monkeypatch):
    monkeypatch.setenv("HARNESS_CARD_MODE", "node")
    cmd2 = []
    run = pl.LegRun(Host(), pl.Leg("linux", tmp_path / "w2", tmp_path / "e2"),
                    pl.Request(mode="run", target="new_id_with_agent", model=MOCK), tmp_path / "r2",
                    pl.capped.MeshClock(pl.capped.clamp(20)), root=tmp_path,
                    command=lambda argv, cwd, limit, log, env=None: (cmd2.append(argv), (0, ""))[1])
    assert run.run()["verdict"] == "pass" and cmd2[0][6] == "node"


def test_bare_mock_is_still_a_node_run_and_a_missing_real_key_is_never_mock(tmp_path, monkeypatch):
    doc, cmd = leg(tmp_path, monkeypatch, Host(ai=False), key=None, model="mock")
    assert doc["verdict"] == "pass" and doc["model"] is None and cmd.argvs[0][6] == "node"
    doc, cmd = leg(tmp_path / "real", monkeypatch, Host(), key=None)
    assert doc["verdict"] == "unimplemented" and "does not fall back to mock" in doc["failure"]
    assert cmd.argvs == [] and "mock" not in (doc["model"] or {})
    doc, _ = leg(tmp_path / "ok", monkeypatch, Host(), http=accepted)
    assert doc["verdict"] == "pass" and "mock" not in doc["model"] and "mock model" not in doc["board"]


@pytest.mark.parametrize("model, ok", [("mock", True), ("mock:llm", True), ("mock:", False), ("mock llm", False)])
def test_resolve_takes_mock_by_name_as_a_model(model, ok):
    i = r.inputs_from(json.dumps({"model": model}))
    if ok:
        r.check_choices(i)
    else:
        with pytest.raises(r.ResolveFailure, match=r"input `model` is mock, mock:<name> or <provider>:<model id>"):
            r.check_choices(i)
