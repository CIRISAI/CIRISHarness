"""H11, statically: the reusable workflow's `platform` job. Every step that can hang has its own limit (a hang must end
in a step, not in a lost runner, so the always() steps still upload); teardown runs under always() and calls both
the host's teardown and the engine's; the records and the evidence upload under always(), kept 14 days; nothing is
spliced into a shell line (not an input, not the matrix, not a step output: all of it through `env:`); no
`secrets: inherit`; the leg step's limit covers the slowest bring-up, the cap and teardown, so the engine's own
limits end it first; KVM only on the Android leg; the consumer's hook only when it has one. Each rule is shown red
once on a planted defect."""

from __future__ import annotations

import copy
import math
import re
from pathlib import Path

import pytest
import yaml

from ciris_harness import capped
from ciris_harness import platform_leg as pl

ROOT = Path(__file__).resolve().parents[1]
WF = ROOT / ".github" / "workflows" / "harness.yml"
MODEL_KEYS = ("OPENROUTER_API_KEY", "ANTHROPIC_API_KEY", "DEEPINFRA_API_KEY")
RETENTION_DAYS = 14
HOOK = ".github/actions/harness-platform"


def load(text: str) -> dict:
    doc = yaml.safe_load(text)
    doc["on"] = doc.pop(True, doc.get("on"))
    return doc


@pytest.fixture(scope="module")
def text() -> str:
    return WF.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def job(text) -> dict:
    return load(text)["jobs"]["platform"]


def leg_step_minutes() -> int:
    """What the leg step must allow: the slowest kind's bring-up, the cap, and that kind's teardown."""
    return max(math.ceil((lim["boot"] + lim["install"] + lim[pl.TEARDOWN]) / 60) + capped.CAP_MINUTES
               for lim in pl.LIMITS_S.values())


def problems(job: dict, text: str) -> list[str]:
    out = []
    if re.search(r"^\s*secrets:\s*inherit", text, re.M):
        out.append("secrets: inherit")
    steps = job.get("steps") or []
    for i, s in enumerate(steps):
        name = s.get("name") or s.get("uses") or s.get("run", "")[:40]
        if "timeout-minutes" not in s:
            out.append(f"step {i} ({name}) has no timeout-minutes")
        elif s["timeout-minutes"] >= job.get("timeout-minutes", 0):
            out.append(f"step {i} ({name}) has a limit no shorter than the job's")
        if "${{" in str(s.get("run", "")):
            out.append(f"step {i} ({name}) splices an expression into a shell line")
        if "upload-artifact" in str(s.get("uses", "")):
            gated = "harness-evidence" in str((s.get("with") or {}).get("name"))
            if s.get("if") != ("always() && steps.evgate.outputs.ship == 'true'" if gated else "always()"):
                out.append(f"step {i} ({name}) uploads only on success")
            if (s.get("with") or {}).get("retention-days") != RETENTION_DAYS:
                out.append(f"step {i} ({name}) keeps its artifact other than {RETENTION_DAYS} days")
    tear = [s for s in steps if "ciris-harness platform teardown" in str(s.get("run", ""))]
    if not tear or any(s.get("if") != "always()" for s in tear):
        out.append("the host's teardown is not under if: always()")
    if not any("ciris-harness teardown --work" in str(s.get("run", "")) and s.get("if") == "always()" for s in steps):
        out.append("the engine's teardown is not under if: always()")
    uploads = [str((s.get("with") or {}).get("path")) for s in steps if "upload-artifact" in str(s.get("uses", ""))]
    for want in ("records/", "evidence/"):
        if want not in uploads:
            out.append(f"nothing uploads {want}")
    leg = [s for s in steps if "ciris-harness platform run" in str(s.get("run", ""))]
    if len(leg) != 1:
        out.append("there is not exactly one leg step")
    elif leg[0].get("timeout-minutes", 0) < leg_step_minutes():
        out.append(f"the leg step's limit is under the slowest bring-up + cap + teardown ({leg_step_minutes()} min)")
    kvm = [s for s in steps if "kvm" in str(s.get("run", ""))]
    if not kvm or any("matrix.leg.platform == 'android'" not in str(s.get("if")) for s in kvm):
        out.append("KVM is not enabled for, and only for, the Android leg")
    hook = [s for s in steps if s.get("uses") == f"./{HOOK}"]
    if not hook or any(f"hashFiles('{HOOK}/action.yml')" not in str(s.get("if")) for s in hook):
        out.append("the consumer's hook does not run only when the consumer has one")
    build = [s for s in steps if "ciris-harness platform build" in str(s.get("run", ""))]
    if not build:
        out.append("no build step (the consumer's declared command, through retry-on-fetch)")
    if (job.get("strategy") or {}).get("fail-fast") is not False:
        out.append("fail-fast is on: one red leg would cancel the other four")
    # THE MODEL KEYS reach only the step that runs the leg, each its own named secret (with_ai.py), and the engine's
    # teardown, which replaces them in the leg's evidence before the upload (and runs only the harness's own code).
    if any("secrets." in str(v) for v in (job.get("env") or {}).values()):
        out.append("the platform job carries a secret at job level")
    scrub = [s for s in steps if str(s.get("run", "")).startswith("ciris-harness teardown --work")]
    if len(scrub) != 1 or "--evidence evidence" not in str(scrub[0]["run"]):
        out.append("the engine's teardown does not scrub the leg's evidence/")
    for s in steps:
        names = {k for k, v in (s.get("env") or {}).items() if "secrets." in str(v)}
        if s in leg or s in scrub:
            for k in MODEL_KEYS:
                if str((s.get("env") or {}).get(k)).replace(" ", "") != f"${{{{secrets.{k}}}}}":
                    out.append(f"the {'leg' if s in leg else 'teardown'} step does not receive {k} as its own "
                               "named secret")
            if names - set(MODEL_KEYS) - ({"HARNESS_RENDEZVOUS_TOKEN"} if s in leg else set()):
                out.append(f"a step carries a secret other than the model keys: {s.get('name')}")
        elif names - {"HARNESS_RENDEZVOUS_TOKEN"} or ("secrets." in str(s.get("with") or {})):
            out.append(f"a step other than the leg's carries a model secret: {s.get('name') or s.get('uses')}")
    return out


def test_the_platform_job_breaks_no_rule(job, text):
    assert problems(job, text) == []


def test_each_rule_is_shown_red_once(job, text):
    def plant(mut, want, t=text):
        j = copy.deepcopy(job)
        mut(j)
        got = problems(j, t)
        assert any(want in p for p in got), (want, got)

    def step(j, needle):
        return next(s for s in j["steps"] if needle in str(s.get("run", "")) + str(s.get("uses", "")))

    plant(lambda j: step(j, "platform run").pop("timeout-minutes"), "has no timeout-minutes")
    plant(lambda j: step(j, "platform run").update({"timeout-minutes": 120}), "no shorter than the job's")
    plant(lambda j: step(j, "platform run").update({"timeout-minutes": 60}), "under the slowest bring-up")
    plant(lambda j: step(j, "platform teardown").update({"if": "success()"}), "host's teardown is not under")
    plant(lambda j: step(j, "teardown --work").update({"if": "success()"}), "engine's teardown is not under")
    plant(lambda j: step(j, "platform run").update({"run": "ciris-harness platform run --leg '${{ toJSON(matrix.leg) }}'"}),
          "splices an expression into a shell line")
    plant(lambda j: step(j, "platform build").update({"run": "ciris-harness platform build --platform ${{ inputs.platforms }}"}),
          "splices an expression")
    plant(lambda j: step(j, "upload-artifact").update({"if": "failure()"}), "uploads only on success")
    plant(lambda j: [s for s in j["steps"] if "upload-artifact" in str(s.get("uses"))][1]["with"].update(
        {"retention-days": 90}), "other than 14 days")
    plant(lambda j: [s for s in j["steps"] if "upload-artifact" in str(s.get("uses"))][1]["with"].update(
        {"path": "shots/"}), "nothing uploads evidence/")
    plant(lambda j: step(j, "kvm").update({"if": "steps.decl.outputs.declared == 'true'"}), "KVM is not enabled")
    plant(lambda j: step(j, HOOK).update({"if": "steps.decl.outputs.declared == 'true'"}), "consumer's hook does not")
    plant(lambda j: j["strategy"].update({"fail-fast": True}), "fail-fast is on")
    plant(lambda j: None, "secrets: inherit", text + "\n    secrets: inherit\n")
    plant(lambda j: j["env"].update(OPENROUTER_API_KEY="${{ secrets.OPENROUTER_API_KEY }}"),
          "carries a secret at job level")
    plant(lambda j: step(j, "platform run")["env"].pop("ANTHROPIC_API_KEY"),
          "does not receive ANTHROPIC_API_KEY as its own named secret")
    plant(lambda j: step(j, "platform build").setdefault("env", {}).update(K="${{ secrets.DEEPINFRA_API_KEY }}"),
          "a step other than the leg's carries a model secret")
    plant(lambda j: step(j, "teardown --work")["env"].pop("DEEPINFRA_API_KEY"),
          "the teardown step does not receive DEEPINFRA_API_KEY")
    plant(lambda j: step(j, "teardown --work")["env"].update(T="${{ secrets.MEDIA_TOKEN }}"),
          "a step carries a secret other than the model keys")
    plant(lambda j: step(j, "teardown --work").update(run="ciris-harness teardown --work \"$HARNESS_WORK\""),
          "the engine's teardown does not scrub the leg's evidence/")
    plant(lambda j: [s for s in j["steps"] if "harness-evidence" in str((s.get("with") or {}).get("name"))][0].update(
        {"if": "always()"}), "uploads only on success")


def test_the_leg_reads_its_inputs_and_the_cap_from_the_environment(job):
    env = job["env"]
    for k, want in (("HARNESS_LEG", "toJSON(matrix.leg)"), ("HARNESS_SPEC", "inputs.spec"),
                    ("HARNESS_STRICTNESS", "inputs.strictness"), ("HARNESS_MODEL", "inputs.model"),
                    (capped.IDENTITY_TTL_ENV, "needs.resolve.outputs.ttl_s"),
                    (capped.DEADLINE_ENV, "needs.resolve.outputs.minutes")):
        assert want in str(env.get(k)), k
    assert job["defaults"]["run"]["shell"] == "bash"          # the Windows leg runs the same lines
    assert job["timeout-minutes"] == capped.JOB_TIMEOUT_MIN


def test_the_engine_s_limits_fit_inside_the_leg_step(job):
    (leg,) = [s for s in job["steps"] if "ciris-harness platform run" in str(s.get("run", ""))]
    for kind, lim in pl.LIMITS_S.items():
        assert (lim["boot"] + lim["install"]) / 60 + capped.CAP_MINUTES + lim[pl.TEARDOWN] / 60 \
            <= leg["timeout-minutes"], kind


# ── the agent's five-platform modular QA, as a caller ────────────────────────

AGENT = ROOT / "examples" / "agent"


def test_the_agent_s_modular_caller_uses_the_platform_job_with_known_inputs(text):
    wf = load(text)
    doc = load((AGENT / "five-platform-modular-caller.yml").read_text(encoding="utf-8"))
    (job,) = doc["jobs"].values()
    assert job["uses"] == f"CIRISAI/CIRISHarness/.github/workflows/harness.yml@v{__import__('ciris_harness').__version__}"
    assert set(job["with"]) <= set(wf["on"]["workflow_call"]["inputs"])
    assert set(job["secrets"]) <= set(wf["on"]["workflow_call"]["secrets"]) and job["permissions"] == {"contents": "read"}
    assert (job["with"]["mode"], job["with"]["target"]) == ("suite", "${{ inputs.modules }}")
    raw = (AGENT / "five-platform-modular-caller.yml").read_text(encoding="utf-8")
    for method in (*pl.STEPS, pl.TEARDOWN):
        assert re.search(rf"^#\s+{method}\(leg, t\)", raw, re.M), f"the caller does not say what {method} must do"


def test_the_agent_s_spec_and_declaration_are_ones_the_engine_takes():
    from ciris_harness import run_spec
    spec = run_spec.load(AGENT / "five_platform_modular.yaml")
    for p in pl.PLATFORMS:
        suites = pl.platform_suites(spec, p)
        assert list(suites) == ["setup", "modular"] and suites["modular"]["needs"] == ["setup"]
    argv = pl.expand(spec["suites"]["modular"]["cmd"], {"python": "py", "target": "auth agent", "evidence": "e",
                                                         "incidents_log": "i.log"})
    assert argv[3:5] == ["auth", "agent"]
    decl = pl.load_declaration(AGENT / "legs" / "harness_legs.yaml")
    assert set(decl["legs"]) == set(pl.PLATFORMS)
    modular = pl.platform_suites(spec, "linux")["modular"]
    assert (modular["format"], modular["report"]) == ("agent", "{evidence}/qa/qa_report_*.json")
    from ciris_harness import log_gate as lg
    gate = lg.load(AGENT / "log_gate.json")                    # the manifest's log_gate, for every leg
    assert gate.logs("legs") == ["{incidents_log}"] and not gate.logs("mesh") and not gate.logs("roll")
    assert gate.denies("2026 - ERROR - db locked") and not gate.denies("2026 - ERROR - [VALIDATE_LLM] bad url")
    assert gate.flood["threshold"] == 50 and gate.floods("t - m - WARNING - slow 12") == "slow <n>"
    assert gate.floods("t - m - WARNING - MOCK LLM said 3") is None          # one allow list for both scans
