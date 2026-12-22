"""The with-AI first run on a platform leg (issue #13 row B9). Decided before bring-up: a provider's key absent is
`unimplemented` naming the secret (`error` when the spec marks the model required), a refused key `error`, a host
with no `ai` part `unimplemented`; never a fallback to mock that passes. With all of it there, the card run goes to
the with-AI destination in card mode `agent`, the key reaches it through the environment only, and the record says
which model answered or that it carries only what was asked."""

from __future__ import annotations

import json

import pytest

from ciris_harness import capped
from ciris_harness import first_run as fr
from ciris_harness import platform_leg as pl
from ciris_harness import run_spec
from ciris_harness import with_ai

KEY = "sk-or-v1-planted-key-0123456789"
MODEL = "openrouter:qwen/qwen3.6-35b-a3b"


class Host:
    def __init__(self, ai=True, answered=None):
        self.calls, self.answered, self.seen_model = [], answered, None
        if not ai:
            self.ai = None

    def _ok(self, name, leg):
        self.calls.append(name)
        return f"{name} ok"

    def boot(self, leg, t): return self._ok("boot", leg)
    def install(self, leg, t): return self._ok("install", leg)
    def node(self, leg, t): return self._ok("node", leg)

    def launch(self, leg, t):
        leg.test_url = "http://127.0.0.1:9091"
        return self._ok("launch", leg)

    def health(self, leg, t): return self._ok("health", leg)
    def entry(self, leg, t): return self._ok("entry", leg)

    def ai(self, leg, t):  # noqa: F811 — removed on a host without the part
        self.seen_model = dict(leg.model)
        leg.agent_url = "http://127.0.0.1:8080"
        if self.answered:
            leg.info["model_answered"] = self.answered
        return self._ok("ai", leg)

    def teardown(self, leg, t): return self._ok("teardown", leg)


class Cmd:
    def __init__(self):
        self.argvs, self.envs = [], []

    def __call__(self, argv, cwd, limit, log, env=None):
        self.argvs.append(argv)
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text("ran\n", encoding="utf-8")
        return 0, ""


def leg(tmp_path, monkeypatch, host, key=KEY, rules=None, http=None, model=MODEL, secret="OPENROUTER_API_KEY"):
    for k in with_ai.PROVIDER_SECRETS.values():
        monkeypatch.delenv(k, raising=False)
    if key is not None:
        monkeypatch.setenv(secret, key)
    monkeypatch.delenv("HARNESS_CARD_MODE", raising=False)
    cmd = Cmd()
    run = pl.LegRun(host, pl.Leg("android", tmp_path / "w", tmp_path / "e"),
                    pl.Request(mode="run", target="new_id_with_agent", model=model, model_rules=rules or {}),
                    tmp_path / "records", capped.MeshClock(capped.clamp(20)), root=tmp_path, command=cmd)
    if http is not None:
        orig = run.decide_model
        run.decide_model = lambda: orig(http=http)
    return run.run(), cmd


def accepted(url, headers, timeout):
    return 200


def test_a_with_ai_leg_runs_the_with_ai_destination_with_the_key_from_the_environment_only(tmp_path, monkeypatch):
    host = Host(answered="qwen/qwen3.6-35b-a3b")
    doc, cmd = leg(tmp_path, monkeypatch, host, http=accepted)
    assert doc["verdict"] == "pass", doc["failure"]
    (argv,) = cmd.argvs
    assert argv[3:6] == ["run", "new_id_with_agent", "--mode"] and argv[6] == "agent"
    assert "api_key=OPENROUTER_API_KEY" in argv and "model=qwen/qwen3.6-35b-a3b" in argv and "provider=openrouter" in argv
    assert argv[argv.index("--agent-url") + 1] == "http://127.0.0.1:8080"
    assert KEY not in json.dumps(argv) and KEY not in json.dumps(doc)
    assert host.seen_model == {"asked": MODEL, "provider": "openrouter", "id": "qwen/qwen3.6-35b-a3b",
                               "secret": "OPENROUTER_API_KEY", "required": False}
    assert [s["name"] for s in doc["steps"]][-1] == "ai"
    assert doc["model"]["key_check"] == "accepted" and doc["model"]["answered"] == "qwen/qwen3.6-35b-a3b"


def test_a_provider_with_an_openai_compatible_address_gives_the_first_run_its_base_url(tmp_path, monkeypatch):
    doc, cmd = leg(tmp_path, monkeypatch, Host(), http=accepted)
    assert doc["verdict"] == "pass", doc["failure"]
    (argv,) = cmd.argvs
    assert argv[argv.index("base_url=https://openrouter.ai/api/v1") - 1] == "--text"
    assert with_ai.base_url("deepinfra") == "https://api.deepinfra.com/v1/openai"


def test_a_provider_with_no_openai_compatible_address_gives_no_base_url(tmp_path, monkeypatch):
    doc, cmd = leg(tmp_path, monkeypatch, Host(), http=accepted, model="anthropic:claude-x",
                   secret="ANTHROPIC_API_KEY")
    assert doc["verdict"] == "pass", doc["failure"]
    (argv,) = cmd.argvs
    assert "provider=anthropic" in argv and not any(a.startswith("base_url=") for a in argv)
    assert with_ai.base_url("anthropic") is None


def test_a_mock_with_ai_leg_gives_an_address_no_request_reaches(tmp_path, monkeypatch):
    doc, cmd = leg(tmp_path, monkeypatch, Host(), key=None, model="mock:llm")
    assert doc["verdict"] == "pass", doc["failure"]
    (argv,) = cmd.argvs
    assert "provider=mock" in argv and f"base_url={with_ai.MOCK_BASE_URL}" in argv
    assert [a for a in argv if a.startswith("base_url=")] == [f"base_url={with_ai.MOCK_BASE_URL}"]


def test_when_the_seam_does_not_say_which_model_answered_the_record_says_so(tmp_path, monkeypatch):
    doc, _ = leg(tmp_path, monkeypatch, Host(), http=accepted)
    assert doc["model"]["answered"] is None and "carries only what was asked" in doc["model"]["answered_says"]


def test_no_key_is_unimplemented_naming_the_secret_and_nothing_is_brought_up(tmp_path, monkeypatch):
    host = Host()
    doc, cmd = leg(tmp_path, monkeypatch, host, key=None)
    assert doc["verdict"] == "unimplemented" and "the secret OPENROUTER_API_KEY is not set" in doc["failure"]
    assert "does not fall back to mock" in doc["failure"]
    assert host.calls == ["teardown"] and cmd.argvs == []          # nothing booted, no mock first run


def test_no_key_is_an_error_when_the_spec_marks_the_model_required(tmp_path, monkeypatch):
    doc, _ = leg(tmp_path, monkeypatch, Host(), key="", rules={"required": True})
    assert doc["verdict"] == "error" and "marks the model required" in doc["failure"]


def test_a_key_the_provider_refuses_is_an_error_not_a_fail(tmp_path, monkeypatch):
    seen = []

    def refused(url, headers, timeout):
        seen.append((url, headers))
        return 401
    host = Host()
    doc, cmd = leg(tmp_path, monkeypatch, host, http=refused)
    assert doc["verdict"] == "error" and "openrouter refused the key in OPENROUTER_API_KEY (HTTP 401)" in doc["failure"]
    assert seen[0][0].startswith("https://openrouter.ai/") and seen[0][1]["Authorization"] == f"Bearer {KEY}"
    assert host.calls == ["teardown"] and KEY not in json.dumps(doc)


def test_an_unclear_key_check_goes_on_and_says_unchecked(tmp_path, monkeypatch):
    doc, _ = leg(tmp_path, monkeypatch, Host(), http=lambda u, h, t: 404)
    assert doc["verdict"] == "pass" and doc["model"]["key_check"] == "unchecked"


def test_the_consumer_s_key_check_may_say_a_refusal_is_the_product_s(tmp_path, monkeypatch):
    got = with_ai.decide(MODEL, {"OPENROUTER_API_KEY": KEY}, {"key_check": "check-key --strict"},
                         run=lambda argv, env: 1 if env["OPENROUTER_API_KEY"] == KEY else 0)
    assert got["verdict"] == "fail" and got["key_check"] == "consumer"
    got = with_ai.decide(MODEL, {"OPENROUTER_API_KEY": KEY}, {"key_check": "check-key"}, run=lambda a, e: 0)
    assert got["verdict"] == "pass"
    got = with_ai.decide(MODEL, {"OPENROUTER_API_KEY": KEY}, {"key_check": "check-key"}, run=lambda a, e: 3)
    assert got["verdict"] == "error"


def test_a_host_without_an_ai_part_is_unimplemented_by_name(tmp_path, monkeypatch):
    doc, cmd = leg(tmp_path, monkeypatch, Host(ai=False), http=accepted)
    assert doc["verdict"] == "unimplemented" and "has no `ai` part" in doc["failure"] and cmd.argvs == []


def test_a_provider_with_no_named_secret_is_unimplemented(tmp_path, monkeypatch):
    doc, _ = leg(tmp_path, monkeypatch, Host(), model="together:meta/llama")
    assert doc["verdict"] == "unimplemented" and "provider 'together' has no named secret" in doc["failure"]


def test_a_mock_leg_is_untouched_by_all_of_this(tmp_path, monkeypatch):
    doc, cmd = leg(tmp_path, monkeypatch, Host(ai=False), key=None, model="mock")
    assert doc["verdict"] == "pass" and doc["model"] is None and cmd.argvs[0][6] == "node"


def test_text_env_reads_a_secret_text_from_the_environment_and_refuses_an_unset_one(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", KEY)
    ns = type("A", (), {"text": ["model=x"], "text_env": ["api_key=OPENROUTER_API_KEY"]})()
    assert fr._texts(ns)["api_key"] == KEY and fr._texts(ns)["model"] == "x"
    monkeypatch.delenv("OPENROUTER_API_KEY")
    with pytest.raises(SystemExit, match="OPENROUTER_API_KEY is not set"):
        fr._texts(ns)


@pytest.mark.parametrize("model, want", [
    ({"required": "yes"}, "required is true or false"),
    ({"id": "openrouter:x"}, "unknown member(s) ['id']"),
    ("openrouter:x", "is a mapping of"),
    ({"key_check": ""}, "key_check is `provider`, `none` or a command line"),
])
def test_the_spec_s_model_rules_are_checked_by_name(model, want):
    with pytest.raises(run_spec.SpecError) as e:
        run_spec.validate({"harness_run": 1, "run": "x", "model": model})
    assert want in str(e.value)


# ── the gate plans with the texts the legs type (CIRISAgent run 50953197024) ───

def _leg_texts(argv: list, monkeypatch) -> dict:
    """The texts `ciris-harness run` holds for a leg's argv: first_run's own parsing of --text and --text-env."""
    import argparse
    ns = argparse.Namespace(text=[argv[i + 1] for i, a in enumerate(argv) if a == "--text"],
                            text_env=[argv[i + 1] for i, a in enumerate(argv) if a == "--text-env"])
    return fr._texts(ns)


def _gate_texts(monkeypatch, model=None) -> tuple[dict, dict]:
    """The texts mesh.gate plans the with-AI target with, and its record."""
    from types import SimpleNamespace

    from ciris_harness import card_plan as cp
    from ciris_harness import mesh
    seen: dict = {}

    class Journey:
        def __init__(self, cfg=None):
            self.ov = SimpleNamespace(destinations={"new_id_with_agent": {}})

    def plan(j, target, texts=None, **kw):
        seen.update(texts)
        return SimpleNamespace(as_dict=lambda: {"target": target})
    monkeypatch.setattr(cp, "Journey", Journey)
    monkeypatch.setattr(cp, "check_exits", lambda j: SimpleNamespace(problems=[], reached=[]))
    monkeypatch.setattr(cp, "plan", plan)
    monkeypatch.setattr(mesh, "consumer_gate", lambda cfg, target: None)
    doc = mesh.gate("new_id_with_agent", SimpleNamespace(cards="cards", cards_bundle=None), model=model)
    return seen, doc


@pytest.mark.parametrize("model, secret", [("mock:llm", None), (MODEL, "OPENROUTER_API_KEY"),
                                           ("anthropic:claude-x", "ANTHROPIC_API_KEY")])
def test_the_gate_plans_with_exactly_the_texts_the_leg_types(tmp_path, monkeypatch, model, secret):
    doc, cmd = leg(tmp_path, monkeypatch, Host(), key=KEY if secret else None, http=accepted, model=model,
                   secret=secret or "OPENROUTER_API_KEY")
    assert doc["verdict"] == "pass", doc["failure"]
    (argv,) = cmd.argvs
    typed = _leg_texts(argv, monkeypatch)
    planned, gate_doc = _gate_texts(monkeypatch, model)
    assert gate_doc["verdict"] == "pass", gate_doc
    assert sorted(planned) == sorted(typed)                    # the same names: `model` (and the rest) included
    assert {"provider", "model", "api_key"} <= set(planned)
    if secret:                                                 # the key is read by the leg, a placeholder in the plan
        assert typed["api_key"] == KEY and planned["api_key"] == f"<${secret}>"
        typed["api_key"] = planned["api_key"]
    assert planned == typed
    assert KEY not in json.dumps(planned) and KEY not in json.dumps(gate_doc)


def test_the_gate_reads_the_runs_model_from_the_environment_and_bare_mock_adds_nothing(monkeypatch):
    monkeypatch.setenv("HARNESS_MODEL", "mock:llm")
    planned, _ = _gate_texts(monkeypatch)
    assert planned["model"] == "llm" and planned["base_url"] == with_ai.MOCK_BASE_URL
    monkeypatch.setenv("HARNESS_MODEL", "mock")
    planned, _ = _gate_texts(monkeypatch)
    assert planned == fr.DEFAULT_TEXTS
    assert with_ai.first_run_texts("") == ({}, {}) and with_ai.text_argv("mock") == []
