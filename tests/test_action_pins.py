"""Every third-party action in this repository's workflows is pinned by a full commit SHA.

A tag such as `@v4` can be moved to other code at any time; a 40-hex commit cannot. Since the tj-actions incident
(March 2025) this is the standard for a reusable workflow, because every consumer runs whatever the tag points to.
Two kinds of `uses:` are exempt: a local action (`./...`, read from the consumer's checkout) and this repository's
own reusable workflow. This repository's own ACTION (runtime-env) is not exempt: a called workflow takes it by
commit, and its comment names the action, since a commit of this repository has no version of the action's own
(tests/test_artifact_mailbox.py holds that commit to the action in the tree). The check is planted red once below.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = sorted((ROOT / ".github" / "workflows").glob("*.yml"))
SHA = re.compile(r"^[^@\s]+@[0-9a-f]{40}$")
OWN = "CIRISAI/CIRISHarness/"
OWN_ACTIONS = OWN + ".github/actions/"


def uses_of(doc) -> list[str]:
    """Every `uses:` value in a parsed workflow: job level (a reusable workflow) and step level."""
    out = []
    for job in (doc.get("jobs") or {}).values():
        if "uses" in job:
            out.append(str(job["uses"]))
        out += [str(s["uses"]) for s in job.get("steps") or [] if "uses" in s]
    return out


def unpinned(doc) -> list[str]:
    return [u for u in uses_of(doc) if not u.startswith("./") and not SHA.match(u)
            and (u.startswith(OWN_ACTIONS) or not u.startswith(OWN))]


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda p: p.name)
def test_every_third_party_action_is_pinned_by_commit_sha(path):
    doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert uses_of(doc), f"{path.name}: no `uses:` parsed at all; the parser is broken, not the workflow"
    assert unpinned(doc) == []


def test_each_pin_names_its_version_in_a_trailing_comment():
    """A bare SHA says nothing to a reviewer; `# vX.Y.Z` says what it was and lets dependabot update it."""
    for path in WORKFLOWS:
        for line in path.read_text(encoding="utf-8").splitlines():
            m = re.search(r"uses:\s*([^\s#]+@[0-9a-f]{40})(.*)$", line)
            if m and m.group(1).startswith(OWN_ACTIONS):
                name = m.group(1).split("@")[0].rsplit("/", 1)[1]
                assert m.group(2) == f" # {name}", f"{path.name}: {line.strip()}"
            elif m:
                assert re.match(r"\s+# v\d+\.\d+\.\d+$", m.group(2)), f"{path.name}: {line.strip()}"


def test_a_tag_ref_is_caught():
    """The planted red: a tag, a branch and a short SHA are each refused; the exempt forms are not."""
    doc = {"jobs": {"a": {"steps": [{"uses": "actions/checkout@v4"},
                                     {"uses": "actions/setup-python@main"},
                                     {"uses": "actions/upload-artifact@ea165f8"},
                                     {"uses": "./.github/actions/harness-platform"},
                                     {"uses": "actions/download-artifact@d3f86a106a0bac45b974a628896c90dbdf5c8093"},
                                     {"uses": "CIRISAI/CIRISHarness/.github/actions/runtime-env@v0.8.0"},
                                     {"uses": "CIRISAI/CIRISHarness/.github/actions/runtime-env@" + "7" * 40}]},
                    "b": {"uses": "CIRISAI/CIRISHarness/.github/workflows/harness.yml@v0.2.1"}}}
    assert unpinned(doc) == ["actions/checkout@v4", "actions/setup-python@main", "actions/upload-artifact@ea165f8",
                             "CIRISAI/CIRISHarness/.github/actions/runtime-env@v0.8.0"]
