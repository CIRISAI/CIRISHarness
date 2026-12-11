"""Two rules for every job of both workflows, each planted red once.

1. No `${{ ... }}` expression inside a `run:` block. An expression is pasted into the shell script before the shell
   reads it, so a value with a quote or `$(...)` in it becomes code. Values reach a step through `env:` instead.
   (test_workflow.py checks `${{ inputs.` in harness.yml; this checks every expression in both files.)
2. Every `actions/checkout` sets `persist-credentials: false`. Nothing here pushes, and a persisted token sits in
   `.git/config` of the consumer's checkout, where the consumer's build and suites run and from where an artifact
   upload could carry it.
"""

from __future__ import annotations

import copy
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = sorted((ROOT / ".github" / "workflows").glob("*.yml"))


def load(p: Path) -> dict:
    return yaml.safe_load(p.read_text(encoding="utf-8"))


def problems(doc: dict) -> list[str]:
    out = []
    steps = [(j, s) for j, job in (doc.get("jobs") or {}).items() for s in job.get("steps") or []]
    if not steps:
        return ["no steps parsed"]
    for j, s in steps:
        if "${{" in str(s.get("run", "")):
            out.append(f"{j}: an expression in a run block: {str(s['run'])[:60]!r}")
        if "actions/checkout@" in str(s.get("uses", "")) and (s.get("with") or {}).get("persist-credentials") is not False:
            out.append(f"{j}: a checkout persists its credentials")
    return out


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda p: p.name)
def test_the_workflow_follows_both_rules(path):
    assert problems(load(path)) == []


def test_each_rule_is_seen_red():
    doc = load(ROOT / ".github" / "workflows" / "harness.yml")
    bad = copy.deepcopy(doc)
    bad["jobs"]["verdict"]["steps"][-2]["run"] = "echo ${{ needs.build.result }}"
    assert any("expression in a run block" in p for p in problems(bad))
    bad = copy.deepcopy(doc)
    co = next(s for s in bad["jobs"]["gate"]["steps"] if "actions/checkout@" in str(s.get("uses", "")))
    del co["with"]["persist-credentials"]
    assert problems(bad) == ["gate: a checkout persists its credentials"]
    assert problems({"jobs": {}}) == ["no steps parsed"]
