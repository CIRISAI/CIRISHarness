"""resolve without the consumer's adapters module (CIRISAgent#1452: its resolve job has only the harness and PyYAML,
and importing its adapters forced a lazy package `__init__`). resolve imports the adapters for `pins()` alone, and
only when a used `pin` is not given by the manifest's `pins` (data: `"<path>:<regex>"`, the tag vX.Y.Z looked up).
Shown with an adapters module that raises on import: resolve succeeds when nothing needs it, and the import is
still there (and still raises) when a pin is needed and not declared."""

from __future__ import annotations

import json
import subprocess
import sys
import urllib.request

import pytest

from ciris_harness import components as c
from ciris_harness import harness_config as hc
from ciris_harness import resolve as r

SERVER_SHA = "b" * 40
CLIENT_SHA = "c" * 40
LOOKED_UP: list = []


def _commit(repo, ref):
    LOOKED_UP.append((repo, ref))
    return {("CIRISAI/CIRISServer", "v0.6.7"): SERVER_SHA, ("CIRISAI/CIRISClient", "v0.6.8"): CLIENT_SHA}.get(
        (repo, ref), "")


READS = c.Reads(tags=lambda repo: [("v0.6.7", SERVER_SHA)], is_release=lambda repo, t: t in ("v0.6.7", "v0.6.8"),
                latest=lambda repo: "v0.6.7", commit=_commit, pypi=lambda n, v: None, fetch=lambda u: b"")


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("a test reached the network")
    monkeypatch.setattr(urllib.request, "urlopen", refuse)
    monkeypatch.setattr(subprocess, "run", refuse)
    LOOKED_UP.clear()


@pytest.fixture()
def consumer(tmp_path, monkeypatch):
    """A consumer whose adapters module raises on import, as one that imports its own dependencies does on a runner
    with only the harness and PyYAML."""
    pkg = tmp_path / "agent_adapters_raising"
    pkg.mkdir()
    (pkg / "__init__.py").write_text(f"open({str(tmp_path / 'imported')!r}, 'a').write('x')\n"
                                     "raise ImportError('No module named fastapi (the consumer\\'s own dep)')\n",
                                     encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    sys.modules.pop("agent_adapters_raising", None)
    (tmp_path / "runs").mkdir()
    (tmp_path / "runs" / "legs.yaml").write_text(
        "harness_run: 1\nrun: legs\nsuites: {probe: {cmd: x, legs: all}}\n", encoding="utf-8")
    (tmp_path / "requirements.txt").write_text("ciris-server==0.6.7\nciris-client==0.6.8\nPyYAML>=6\n",
                                               encoding="utf-8")
    return tmp_path


def manifest(root, **extra):
    (root / hc.MANIFEST_NAME).write_text(json.dumps({"harness": 2, "host": "CIRISAgent", "runs": "runs",
                                                     "adapters": "agent_adapters_raising", **extra}),
                                         encoding="utf-8")


PINS = {"server": r"requirements.txt:^ciris-server==([0-9.]+)$",
        "client": r"requirements.txt:^ciris-client==([0-9.]+)$"}


def go(root, **inputs):
    return r.resolve(r.inputs_from(json.dumps({"spec": "legs", "mode": "suite", **inputs})), root,
                     env={"GITHUB_SHA": "1" * 40}, reads=READS)


def test_resolve_with_declared_pins_never_imports_the_adapters(consumer):
    manifest(consumer, pins=PINS)
    out = go(consumer, platforms="linux android")
    s, cl = out["components"]["server"], out["components"]["client"]
    assert (s["version"], s["source"], s["commit"]) == ("v0.6.7", c.PIN, SERVER_SHA)
    assert (cl["version"], cl["commit"]) == ("v0.6.8", CLIENT_SHA)
    assert [e["platform"] for e in out["platform"]] == ["linux", "android"]
    assert ("CIRISAI/CIRISServer", "v0.6.7") in LOOKED_UP and not (consumer / "imported").exists()


def test_resolve_needs_no_adapters_when_no_pin_is_used(consumer):
    manifest(consumer)                                       # no `pins`: the adapters would be the only source
    out = go(consumer, server="v0.6.7", platforms="linux", client="v0.6.8")
    assert out["components"]["server"]["version"] == "v0.6.7" and out["platform"][0]["platform"] == "linux"
    out = go(consumer, server="v0.6.7", platforms="none", mode="plan", spec="")
    assert out["platform"] == [] and not (consumer / "imported").exists()


def test_a_pin_neither_declared_nor_importable_still_says_why(consumer):
    manifest(consumer)                                       # the adapters path is unchanged for those who use it
    with pytest.raises(ImportError, match="No module named fastapi"):
        go(consumer, platforms="linux")
    assert (consumer / "imported").exists()


def test_a_pin_the_manifest_does_not_cover_falls_to_the_adapters(consumer):
    manifest(consumer, pins={"server": PINS["server"]})      # the client's pin is still the adapters'
    with pytest.raises(ImportError, match="No module named fastapi"):
        go(consumer, platforms="linux")
    out = go(consumer, platforms="none")                     # no legs: no client used, no import
    assert out["components"]["server"]["commit"] == SERVER_SHA


def test_the_adapters_pins_still_answer_when_the_manifest_has_none(consumer, tmp_path):
    (consumer / "agent_adapters_raising" / "__init__.py").write_text(
        f"def pins():\n    return {{'server': ('v0.6.7', {SERVER_SHA!r})}}\n", encoding="utf-8")
    manifest(consumer)
    assert go(consumer)["components"]["server"]["commit"] == SERVER_SHA


@pytest.mark.parametrize("text, want", [
    ("ciris-server==0.6.7\nciris-server==0.6.9\n", r"matches \['0.6.7', '0.6.9'\] .* it names one version"),
    ("PyYAML>=6\n", r"pins.server: no line of .*requirements.txt matches"),
    ("ciris-server==0.6\n", r"names '0.6', not X.Y.Z"),
])
def test_a_pin_file_that_does_not_name_one_version_is_refused_by_name(consumer, text, want):
    (consumer / "requirements.txt").write_text(text, encoding="utf-8")
    manifest(consumer, pins={"server": PINS["server"]})
    with pytest.raises(hc.HarnessError, match=want):
        go(consumer)


def test_a_pin_whose_tag_does_not_exist_is_refused_by_name(consumer):
    (consumer / "requirements.txt").write_text("ciris-server==0.6.99\n", encoding="utf-8")
    manifest(consumer, pins={"server": PINS["server"]})
    with pytest.raises(r.ResolveFailure, match=r"names 0.6.99, and CIRISAI/CIRISServer has no tag v0.6.99"):
        go(consumer)


@pytest.mark.parametrize("pins, want", [
    ({"agent": "requirements.txt:(x)"}, r"names 'agent'; a consumer pins server or client"),
    ({"server": "requirements.txt"}, r"`pins.server` .* is \"<path>:<regex>\""),
    ({"server": "/etc/x:(x)"}, r"the path is relative to the manifest and inside it"),
    ({"server": "../x:(x)"}, r"the path is relative to the manifest"),
    ({"server": "r.txt:([0-9]+)\\.([0-9]+)"}, r"has 2 groups; it has exactly one"),
    ({"server": "r.txt:(["}, r"does not compile"),
    ({}, r"maps a component \(server, client\)"),
])
def test_every_pins_refusal_is_named(tmp_path, pins, want):
    with pytest.raises(hc.HarnessError, match=want):
        hc.pins_of(pins, tmp_path, "t")


def test_the_record_writes_pins_as_given(consumer):
    manifest(consumer, pins=PINS)
    cfg = hc.HarnessConfig.resolve(cwd=consumer, env={})
    assert cfg.as_dict()["pins"] == PINS and cfg.origin["pins"] == "manifest"
