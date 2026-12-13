"""Stills in the workflow (#4 item 1): `capture: stills` on a platform leg hands the first run the run spec, the
leg's device and a stills directory outside the records; the leg reads the manifest back into a row; resolve
refuses what no leg could take and names what the engine cannot do. Fakes: the host, the first run's subprocess."""

from __future__ import annotations

import json
import subprocess
import urllib.request
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from ciris_harness import capped
from ciris_harness import capture
from ciris_harness import components as c
from ciris_harness import first_run as fr
from ciris_harness import platform_leg as pl
from ciris_harness import resolve as r
from ciris_harness import run_spec

from test_platform_leg import FakeHost

ROOT = Path(__file__).resolve().parents[1]
WF = ROOT / ".github" / "workflows" / "harness.yml"
READS = c.Reads(tags=lambda repo: [("v0.6.7", "bbbb0067")], is_release=lambda repo, t: t in ("v0.6.7", "v0.5.9"),
                latest=lambda repo: "v0.6.7", commit=lambda repo, ref: "e" * 40, pypi=lambda n, v: None,
                fetch=lambda u: b"")
PINS = {"server": ("v0.6.7", "bbbb0067"), "client": ("0.6.9", "c" * 40)}

SPEC = {"harness_run": 1, "run": "ux", "devices": {"app": {"destination": "new_id"}},
        "stills": [{"name": "welcome", "device": "app", "after": 1}, {"name": "done", "device": "app"}]}


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("a test reached the network")
    monkeypatch.setattr(urllib.request, "urlopen", refuse)
    monkeypatch.setattr(subprocess, "run", refuse)


@pytest.fixture()
def consumer(tmp_path):
    (tmp_path / "runs").mkdir()
    (tmp_path / "ciris-harness.json").write_text(json.dumps({"harness": 2, "host": "CIRISClient", "runs": "runs"}),
                                                 encoding="utf-8")
    (tmp_path / "runs" / "ux.yaml").write_text(yaml.safe_dump(SPEC), encoding="utf-8")
    return tmp_path


def spec_file(consumer, name, doc):
    (consumer / "runs" / f"{name}.yaml").write_text(yaml.safe_dump(doc), encoding="utf-8")
    return name


def go(consumer, **inputs):
    return r.resolve(r.inputs_from(json.dumps(inputs)), consumer, env={"GITHUB_SHA": "1" * 40}, reads=READS,
                     pins=PINS)


# ─── which device a leg is ───────────────────────────────────────────────────

def test_a_leg_is_the_device_on_its_platform_or_the_only_device_with_none():
    two = {"devices": {"a": {"platform": "android"}, "b": {"platform": "ios"}}}
    assert capture.leg_device(two, "ios") == ("b", "")
    assert capture.leg_device({"devices": {"app": {}}}, "linux") == ("app", "")
    assert capture.leg_device(two, "linux")[1].startswith("no device of the run spec is on linux")
    same = {"devices": {"a": {"platform": "ios"}, "b": {"platform": "ios"}}}
    assert "a leg drives one app" in capture.leg_device(same, "ios")[1]
    assert capture.leg_device({}, "ios") == (None, "the run spec names no devices")


def test_an_unknown_capture_value_is_refused():
    with pytest.raises(capture.CaptureError, match="capture is one of"):
        capture.parts("video")


def test_the_spec_s_capture_value_is_checked():
    with pytest.raises(run_spec.SpecError, match="`capture` is one of"):
        run_spec.validate({**SPEC, "capture": "film"})
    assert run_spec.validate({**SPEC, "capture": "stills"})["capture"] == "stills"


# ─── resolve ─────────────────────────────────────────────────────────────────

def test_stills_on_legs_resolve_and_each_leg_carries_the_capture(consumer):
    out = go(consumer, spec="ux", platforms="android ios", capture="stills", client="v0.5.9")
    assert [(p["name"], p["capture"]) for p in out["platform"]] == [("android", "stills"), ("ios", "stills")]
    assert out["capture"] == "stills" and not out["unimplemented"]


def test_the_spec_may_set_capture_when_the_input_is_left_at_none(consumer):
    name = spec_file(consumer, "ux2", {**SPEC, "run": "ux2", "capture": "stills"})
    out = go(consumer, spec=name, platforms="linux", client="v0.5.9")
    assert out["capture"] == "stills" and out["platform"][0]["capture"] == "stills"


@pytest.mark.parametrize("doc, platforms, want", [
    ({**SPEC, "stills": []}, "linux", "the run spec names none"),
    ({**SPEC, "devices": {"app": {"platform": "ios"}}}, "linux",
     "stills[0] (welcome) is on device app (platform ios), and the run has no ios leg"),
    ({**SPEC, "devices": {"app": {"platform": "linux"}, "b": {"platform": "linux"}}}, "linux",
     "leg linux: devices ['app', 'b'] are all on linux"),
])
def test_a_still_no_leg_can_take_is_refused_by_name(consumer, doc, platforms, want):
    name = spec_file(consumer, "bad", {**doc, "run": "bad"})
    with pytest.raises(r.ResolveFailure, match=want.replace("[", r"\[").replace("]", r"\]").replace("(", r"\(")
                       .replace(")", r"\)")):
        go(consumer, spec=name, platforms=platforms, capture="stills", client="v0.5.9")


def test_resolve_refuses_a_malformed_mask_or_floor_by_name_before_anything_runs(consumer):
    bad = [{**SPEC["stills"][0], "mask": [{"x": 0.9, "y": 0, "w": 0.2, "h": 0.1, "why": "the clock"}]}]
    name = spec_file(consumer, "masked", {**SPEC, "run": "masked", "stills": bad})
    with pytest.raises(run_spec.SpecError, match=r"masked.yaml: stills\[0\] \(welcome\): mask\[0\] reaches past "
                                                 r"the image \(x \+ w is 1.1, more than 1\)"):
        go(consumer, spec=name, platforms="linux", capture="stills", client="v0.5.9")
    name = spec_file(consumer, "floored", {**SPEC, "run": "floored", "stills_floor": {"frames": 9}})
    with pytest.raises(run_spec.SpecError, match="stills_floor.frames is a whole number from 1"):
        go(consumer, spec=name, platforms="linux", capture="stills", client="v0.5.9")
    good = [{**SPEC["stills"][0], "mask": [{"x": 0, "y": 0, "w": 1, "h": 0.04, "why": "the clock"}]}]
    name = spec_file(consumer, "ok", {**SPEC, "run": "ok", "stills": good, "stills_floor": {"frames": 3}})
    assert not go(consumer, spec=name, platforms="linux", capture="stills", client="v0.5.9")["unimplemented"]


def test_stills_with_no_leg_or_no_card_steps_are_unimplemented_by_name(consumer):
    out = go(consumer, spec="ux", capture="stills")
    assert any("capture='stills': unimplemented (stills and clips are taken on platform legs" in u for u in out["unimplemented"])
    out = go(consumer, spec="ux", capture="stills", platforms="linux", mode="suite", client="v0.5.9")
    assert any("mode suite runs none" in u for u in out["unimplemented"])


# ─── the leg ─────────────────────────────────────────────────────────────────

class ShootingCommand:
    """The first run's subprocess, faked: writes the manifest the real one would (stills.Camera's shape)."""

    def __init__(self, statuses=("pass", "pass"), rc=0, write=True):
        self.argvs, self.statuses, self.rc, self.write = [], statuses, rc, write

    def __call__(self, argv, cwd, limit, log, env=None):
        self.argvs.append(argv)
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text("ran\n", encoding="utf-8")
        if "--stills-dir" in argv and self.write:
            d = Path(cwd) / argv[argv.index("--stills-dir") + 1]
            d.mkdir(parents=True, exist_ok=True)
            rows = [{"name": n, "device": "app", "status": st, "why": "" if st == "pass" else "step 1 never ran"}
                    for n, st in zip(("welcome", "done"), self.statuses)]
            (d / "manifest.json").write_text(json.dumps({"stills": rows, "status": "pass"}), encoding="utf-8")
        return self.rc, "" if self.rc == 0 else "it went red"


def leg(tmp_path, cmd, req=None):
    (tmp_path / "runs").mkdir(exist_ok=True)
    (tmp_path / "runs" / "ux.yaml").write_text(yaml.safe_dump(SPEC), encoding="utf-8")
    req = req or pl.Request(mode="run", target="new_id", capture="stills", spec="runs/ux.yaml", device="app")
    run = pl.LegRun(FakeHost(), pl.Leg("android", tmp_path / "w", tmp_path / "e"), req, tmp_path / "records",
                    capped.MeshClock(capped.clamp(20)), root=tmp_path, command=cmd,
                    capture_dir=tmp_path / "capture")
    return run.run()


def test_the_leg_hands_the_first_run_its_spec_device_and_stills_dir_and_reads_the_manifest(tmp_path):
    cmd = ShootingCommand()
    doc = leg(tmp_path, cmd)
    argv = cmd.argvs[0]
    assert argv[argv.index("--spec") + 1] == "runs/ux.yaml" and argv[argv.index("--device") + 1] == "app"
    assert argv[argv.index("--stills-dir") + 1] == str(tmp_path / "capture" / "stills")
    row = next(m for m in doc["mode"] if m["name"] == "stills")
    assert (row["verdict"], row["taken"], row["moments"]) == ("pass", 2, 2) and doc["verdict"] == "pass"
    assert doc["capture"] == {"value": "stills", "dir": str(tmp_path / "capture")}
    assert not list((tmp_path / "records").rglob("manifest.json")), "a manifest under records reads as a job"


def test_a_first_run_that_writes_no_manifest_is_an_error_by_name(tmp_path):
    doc = leg(tmp_path, ShootingCommand(write=False))
    row = next(m for m in doc["mode"] if m["name"] == "stills")
    assert row["verdict"] == "error" and "wrote no stills manifest" in row["detail"] and doc["verdict"] == "error"


def test_a_still_that_errored_makes_the_leg_an_error(tmp_path):
    doc = leg(tmp_path, ShootingCommand(statuses=("pass", "error")))
    assert doc["verdict"] == "error" and "1 of 2 moment(s) taken" in doc["failure"]


def test_moments_a_red_first_run_never_reached_do_not_turn_its_fail_into_an_error(tmp_path):
    doc = leg(tmp_path, ShootingCommand(statuses=("error", "error"), rc=1))
    row = next(m for m in doc["mode"] if m["name"] == "stills")
    assert row["verdict"] == "fail" and "never reached" in row["detail"] and doc["verdict"] == "fail"


def test_capture_in_a_mode_with_no_card_steps_is_unimplemented_on_the_leg(tmp_path):
    suites = {"s": {"legs": "all", "cmd": "{python} -c pass"}}
    doc = leg(tmp_path, ShootingCommand(), pl.Request(mode="suite", capture="stills", spec="runs/ux.yaml",
                                                       suites=suites))
    assert doc["verdict"] == "unimplemented" and "mode `suite` runs none" in doc["failure"]


def test_capture_without_a_spec_is_an_error_on_the_leg(tmp_path):
    doc = leg(tmp_path, ShootingCommand(), pl.Request(mode="run", target="new_id", capture="stills"))
    assert doc["verdict"] == "error" and "capture needs the run spec" in doc["failure"]


# ─── the first run's camera ──────────────────────────────────────────────────

def test_the_first_run_s_camera_takes_only_the_leg_s_device_into_the_stills_dir(tmp_path):
    spec = {**SPEC, "devices": {"app": {}, "b": {}}, "stills": SPEC["stills"] + [{"name": "x", "device": "b"}]}
    args = SimpleNamespace(record=str(tmp_path / "r.json"), stills_dir=str(tmp_path / "s"), capture="stills")
    cam = fr._camera(spec, args, "run", {"app": object()}, "app", only="app")
    assert cam.out == tmp_path / "s" and {m.device for m in cam.wanted} == {"app"}
    assert (cam.frames, cam.interval_s) == (2, 0.4), "a spec that says nothing takes two frames 0.4 s apart"
    quick = fr._camera({**spec, "stills_floor": {"frames": 1, "interval_s": 0}}, args, "run", {"app": object()},
                       "app", only="app")
    assert (quick.frames, quick.interval_s) == (1, 0.0)
    assert fr._camera(spec, args, "run", {}, "app", only="nobody") is None
    assert fr._camera(spec, SimpleNamespace(record=None, stills_dir=None, capture="none"), "run", {}, "app") is None


# ─── the workflow ────────────────────────────────────────────────────────────

def test_the_workflow_uploads_each_leg_s_capture_by_its_leg_name_under_always():
    wf = yaml.safe_load(WF.read_text(encoding="utf-8"))
    steps = wf["jobs"]["platform"]["steps"]
    up = [s for s in steps if "harness-capture-" in str((s.get("with") or {}).get("name"))]
    assert len(up) == 1 and up[0]["if"] == "always()" and up[0]["with"]["path"].split() == ["capture/",
                                                                                          "!capture/clips/"]
    assert up[0]["with"]["name"] == "harness-capture-${{ matrix.leg.name }}"
    leg_step = next(s for s in steps if "ciris-harness platform run" in str(s.get("run")))
    assert "--capture-dir capture" in leg_step["run"]
    names = [str((s.get("with") or {}).get("name")) for s in steps if "upload-artifact" in str(s.get("uses"))]
    assert all("matrix.leg.name" in n for n in names), names
