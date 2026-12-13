"""`ciris-harness --help` names every command the reusable workflow calls. It used to print the card runner's help
alone, whose parser knows `plan`, `run`, `dial` and the rest of its own commands: a consumer who read it found no
`resolve`, no `teardown`, none of the job commands."""

from __future__ import annotations

import re
from pathlib import Path

import yaml

from ciris_harness import __main__ as entry

WF = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "harness.yml"
#: `ciris-harness <tool> [<subcommand>]`, and the two tools whose first flag chooses what they do.
CALL = re.compile(r"ciris-harness ([a-z][a-z-]*)(?: ([a-z]+)| (--gate|--kind [a-z]+))?")


def called(wf: dict) -> set:
    """Every command a step of the workflow runs, as the help should name it."""
    out = set()
    for job in (wf.get("jobs") or {}).values():
        for step in job.get("steps") or []:
            for tool, sub, flag in CALL.findall(str(step.get("run") or "")):
                out.add(" ".join(x for x in (tool, sub or flag) if x))
    return out


def missing(text: str, commands: set) -> list:
    return sorted(c for c in commands if f"ciris-harness {c}" not in text)


def test_help_names_every_tool_and_every_command_the_workflow_calls(capsys):
    wf = yaml.safe_load(WF.read_text(encoding="utf-8"))
    commands = called(wf)
    assert {"resolve", "resolve consumer", "teardown", "teardown --gate", "platform declare", "platform run",
            "platform teardown", "mesh --kind mesh", "mesh --kind gate", "mesh --kind suite", "rendezvous open",
            "rendezvous close", "ab compare", "verdict", "build", "install", "joint"} <= commands, \
        "the workflow's commands were not found: the parser of this test found nothing where they plainly are"
    assert entry.main(["--help"]) == 0
    text = capsys.readouterr().out
    assert missing(text, commands) == []
    tools = text.split("tools: ", 1)[1].splitlines()[0].split(", ")
    assert sorted(tools) == sorted(entry.TOOLS), "a tool added to TOOLS is in the help without being written there"
    assert "{destinations,exits,plan,run,cover,chaos,dial,worker,reach,relay,replay}" in text, \
        "the card runner's own help follows"
    # the planted defect: the help as it was, the card runner's alone
    old = text.split("─── the card runner ───", 1)[1]
    assert {"resolve", "teardown", "teardown --gate", "platform run", "verdict"} <= set(missing(old, commands))
    assert missing(text.replace("ciris-harness joint", "ciris-harness j0int"), commands) == ["joint"]


def test_h_is_help_and_a_tool_s_own_help_is_still_its_own(capsys):
    assert entry.main(["-h"]) == 0
    assert "tools: " in capsys.readouterr().out
    try:
        entry.main(["capture", "--help"])
    except SystemExit as e:
        assert e.code == 0
    out = capsys.readouterr().out
    assert "ciris-harness capture" in out and "tools: " not in out
