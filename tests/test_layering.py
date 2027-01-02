"""The package imports the standard library, PyYAML and itself, and nothing else; its modules are ENGINE_MODULES.

This is the package's own copy of the check, for when it stands alone. In CIRISClient the same rule is also held,
with the shims, by testing/test_harness_layering.py. Each refusal is shown red on a planted defect.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

import ciris_harness
from ciris_harness import harness_config as hc

PKG = Path(ciris_harness.__file__).resolve().parent
STDLIB = set(sys.stdlib_module_names) | {"__future__"}
ALLOWED_TOP = STDLIB | {"yaml"}


def foreign(src: str, name: str) -> list[str]:
    out = []
    for node in ast.walk(ast.parse(src, filename=name)):
        if isinstance(node, ast.Import):
            out += [f"{name}:{node.lineno} imports {a.name}" for a in node.names if not _ok(a.name)]
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                out.append(f"{name}:{node.lineno} uses a relative import")
            elif node.module == "ciris_harness":
                out += [f"{name}:{node.lineno} imports ciris_harness.{a.name}, not an engine module"
                        for a in node.names if a.name not in hc.ENGINE_MODULES and a.name != "__version__"]
            elif not _ok(node.module or ""):
                out.append(f"{name}:{node.lineno} imports from {node.module}")
        elif isinstance(node, ast.Attribute) and node.attr == "path" and getattr(node.value, "id", None) == "sys":
            out.append(f"{name}:{node.lineno} touches sys.path")
    return out


def _ok(mod: str) -> bool:
    if mod.split(".")[0] in ALLOWED_TOP:
        return True
    return mod.startswith("ciris_harness.") and mod.split(".")[1] in hc.ENGINE_MODULES


def test_the_package_is_the_engine_list():
    assert {p.stem for p in PKG.glob("*.py")} - {"__init__", "__main__"} == set(hc.ENGINE_MODULES)
    assert hc.ENGINE_PACKAGE == "ciris_harness"


def test_nothing_outside_the_stdlib_yaml_and_the_package():
    bad = [v for p in sorted(PKG.glob("*.py")) for v in foreign(p.read_text(encoding="utf-8"), p.name)]
    assert bad == []


# THE SERVER SECTION (ciris_harness/server/): CIRISServer's own scenarios. Not engine modules: the engine never
# imports them, and they import the standard library, PyYAML and each other by full name. Two files may also import
# numpy and scipy (the `gpa` extra), and one runs under another Python, inside the process it boots.
SERVER = PKG / "server"
GPA_EXTRA = {"numpy", "scipy"}
SERVER_MAY = {"gpa.py": GPA_EXTRA, "gpa_synth.py": GPA_EXTRA, "fold_node.py": {"ciris_server", "ciris_engine"}}
# One scenario runs on several runners at once, and those meet the way the engine's places meet: through the run's
# mailbox, under the mesh's cap. It takes those two engine modules by name, and no other file takes any. A second
# mailbox in the server section would be a second source for the same thing.
SERVER_ENGINE = {"call_parts_scenarios.py": {"ciris_harness.crossrun", "ciris_harness.capped"}}


def server_foreign(src: str, name: str) -> list[str]:
    out = []
    may = ALLOWED_TOP | SERVER_MAY.get(name, set())
    for node in ast.walk(ast.parse(src, filename=name)):
        mods = []
        if isinstance(node, ast.Import):
            mods = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                out.append(f"{name}:{node.lineno} uses a relative import")
                continue
            mods = [node.module or ""]
        elif isinstance(node, ast.Attribute) and node.attr == "path" and getattr(node.value, "id", None) == "sys":
            if name != "fold_node.py":
                out.append(f"{name}:{node.lineno} touches sys.path")
        out += [f"{name}:{node.lineno} imports {m}" for m in mods
                if m.split(".")[0] not in may and m.split(".")[:2] != ["ciris_harness", "server"]
                and m not in SERVER_ENGINE.get(name, set())]
    return out


def test_the_server_section_imports_only_itself():
    files = sorted(SERVER.rglob("*.py"))
    assert len(files) > 15
    assert [v for p in files for v in server_foreign(p.read_text(encoding="utf-8"), p.name)] == []


def test_the_server_section_takes_two_engine_modules_in_one_file_and_no_more():
    took = "from ciris_harness.crossrun import mailbox\nfrom ciris_harness.capped import identity_ttl_s\n"
    assert server_foreign(took, "call_parts_scenarios.py") == []
    assert len(server_foreign(took, "call_scale_scenarios.py")) == 2                     # no other file may
    assert server_foreign("from ciris_harness import crossrun\n", "call_parts_scenarios.py")      # by full name only
    assert server_foreign("from ciris_harness.journey import plan\n", "call_parts_scenarios.py")  # and only those two
    assert {m.split(".")[1] for ms in SERVER_ENGINE.values() for m in ms} <= set(hc.ENGINE_MODULES)


def test_the_engine_does_not_import_the_server_section():
    bad = [p.name for p in sorted(PKG.glob("*.py")) if p.name != "__main__.py"
           and "ciris_harness.server" in p.read_text(encoding="utf-8")]
    assert bad == []


def test_planted_server_imports_are_named():
    for plant, name, want in (("import numpy\n", "wire.py", "imports numpy"),
                              ("from ciris_harness import mesh\n", "wire.py", "imports ciris_harness"),
                              ("from .mesh import Node\n", "wire.py", "relative import"),
                              ("import sys\nsys.path.append('x')\n", "wire.py", "touches sys.path")):
        assert any(want in v for v in server_foreign(plant, name)), plant
    assert server_foreign("import numpy\n", "gpa.py") == []


def test_planted_imports_are_named():
    for plant, want in (("from testing.gate import nav_map\n", "imports from testing.gate"),
                        ("import requests\n", "imports requests"),
                        ("from ciris_harness import host_adapters\n", "not an engine module"),
                        ("import sys\nsys.path.append('x')\n", "touches sys.path")):
        assert any(want in v for v in foreign(plant, "x.py")), plant
