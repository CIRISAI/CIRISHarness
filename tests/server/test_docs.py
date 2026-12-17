"""docs/server.md names every scenario, topology and setting the package has, and nothing it lost."""

from __future__ import annotations

import re
from pathlib import Path

from ciris_harness.server import list_run, scenarios, topology

ROOT = Path(__file__).resolve().parents[2]
PAGE = (ROOT / "docs" / "server.md").read_text(encoding="utf-8")


def rows(section: str) -> dict:
    """Name -> the row's other cells, for each name in the first cell of a table row under `## section`."""
    body = PAGE.split(f"\n## {section}\n", 1)[1].split("\n## ", 1)[0]
    out: dict = {}
    for line in body.splitlines():
        if line.startswith("| `"):
            first, *rest = [c.strip() for c in line.strip("|").split("|")]
            for name in re.findall(r"`([^`]+)`", first):
                assert name not in out, f"{name} is there twice"
                out[name] = rest
    return out


def test_every_scenario_is_described():
    assert set(rows("The scenarios")) == set(scenarios.SCENARIOS)


def test_the_list_column_is_the_full_list():
    marked = {n for n, rest in rows("The scenarios").items() if len(rest) == 2 and rest[0] == "yes"}
    assert marked == set(list_run.LIST) | set(list_run.SOLO)
    assert f"runs {len(marked)} scenarios" in PAGE and f": {len(list_run.LIST)} in lanes" in PAGE
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert f"the {len(marked)} scenarios a server release" in readme


def test_every_topology_and_node_key_is_described():
    got = set(rows("Topologies"))
    src = Path(topology.__file__).read_text(encoding="utf-8")
    keys = set(re.findall(r'"(\w+)"', re.search(r"unknown = set\(n\) - \{([^}]*)\}", src).group(1))) - {"id"}
    assert got == set(topology.BUILTIN) | keys


def test_every_setting_is_described():
    used: set = set()
    for f in Path(topology.__file__).parent.rglob("*.py"):
        used |= set(re.findall(r"""(?:environ\.get\(|environ\[|getenv\(|env\.setdefault\()\s*["']((?:CIRIS_)?HARNESS_[A-Z_]+)""",
                               f.read_text(encoding="utf-8")))
    assert used <= set(rows("Settings")), used - set(rows("Settings"))
