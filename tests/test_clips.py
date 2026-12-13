"""Clips (#4 item 4): the host's `record` part starts and stops a recorder per device; the engine owns when, the
limit (a clip cannot outlive the mesh clock), the size cap, the cut list and the manifest. A device with no
recorder is unimplemented by name; a recorder that writes nothing is an error. Fakes: the recorder, the leg's
subprocess, ffprobe. The real recorders (adb screenrecord, simctl recordVideo, a desktop capture) are CIRISClient's."""

from __future__ import annotations

import hashlib
import json
import subprocess
import time
import urllib.request
from pathlib import Path

import pytest
import yaml

from ciris_harness import capped
from ciris_harness import capture as cap
from ciris_harness import components as c
from ciris_harness import harness_ports as ports
from ciris_harness import platform_leg as pl
from ciris_harness import resolve as r
from ciris_harness import scene

from test_platform_leg import FakeHost
from test_scene import SPEC as SCENE, DATA, Exec, Shooter, planner

ROOT = Path(__file__).resolve().parents[1]
WF = ROOT / ".github" / "workflows" / "harness.yml"


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    ports.reset()

    def refuse(*a, **k):
        raise AssertionError("a test reached the network")
    monkeypatch.setattr(urllib.request, "urlopen", refuse)
    yield
    ports.reset()


class Recording:
    def __init__(self, path, write=b"\x00\x00\x00 ftypmp42 clip", ok=True, stop_raises=False):
        self.path, self.write, self.ok, self.stop_raises, self.stopped = Path(path), write, ok, stop_raises, 0

    def stop(self):
        self.stopped += 1
        if self.stop_raises:
            raise OSError("adb went away")
        if self.write:
            self.path.write_bytes(self.write)
        return self.ok


def recorder(**kw):
    made = []

    def record(device, screen, path):
        if kw.get("start_raises"):
            raise RuntimeError("no encoder")
        rec = Recording(path, **kw)
        made.append(rec)
        return rec
    record.made = made
    return record


def clips(tmp_path, part, limit_s=60.0, max_bytes=cap.CLIP_MAX_BYTES, probe=None, devices=("a",)):
    k = cap.Clips(tmp_path / "clips", {d: object() for d in devices}, SCENE, limit_s=limit_s, max_bytes=max_bytes,
                  part=part, probe=probe)
    tl = cap.Timeline()
    k.start(tl)
    return k, tl


def test_a_clip_is_recorded_hashed_timed_and_named_in_the_manifest(tmp_path):
    k, tl = clips(tmp_path, recorder())
    k.after_step(type("S", (), {"n": 1, "device": "a", "label": "press start"})())
    doc = k.stop()
    (row,) = doc["clips"]
    data = (tmp_path / "clips" / "a.mp4").read_bytes()
    assert (row["status"], row["file"], row["sha256"]) == ("pass", "a.mp4", hashlib.sha256(data).hexdigest())
    assert row["display_name"] == "Maya" and row["duration_from"] == "engine clock" and row["stopped_by"] == "end"
    assert [x["kind"] for x in tl.cuts] == ["clip", "step", "clip"]
    m = json.loads((tmp_path / "clips" / "manifest.json").read_text(encoding="utf-8"))
    assert m["status"] == "pass" and m["clips"][0]["bytes"] == len(data)


def test_the_probe_s_duration_is_used_when_it_answers(tmp_path):
    k, _ = clips(tmp_path, recorder(), probe=lambda p: {"by": "ffprobe", "answered": True, "duration_s": 12.5,
                                                        "frames": 450, "why": ""})
    (row,) = k.stop()["clips"]
    assert (row["duration_s"], row["duration_from"]) == (12.5, "ffprobe")
    assert (row["verified"], row["verified_by"], row["clip_duration_s"], row["frames"]) == (True, "ffprobe", 12.5, 450)


def test_a_device_with_no_recorder_is_unimplemented_by_name(tmp_path):
    k, _ = clips(tmp_path, None)
    doc = k.stop()
    assert doc["status"] == "unimplemented" and "registers no `record` part" in doc["clips"][0]["why"]
    ports.register("h", record=recorder())
    k2 = cap.Clips(tmp_path / "c2", {"a": object()}, SCENE)
    k2.start(cap.Timeline())
    assert k2.stop()["status"] == "pass", "the registered part is the default"


@pytest.mark.parametrize("kw, want", [
    ({"write": b""}, "no clip was written"),
    ({"ok": False}, "the recorder declined"),
    ({"start_raises": True}, "the recorder did not start: RuntimeError: no encoder"),
    ({"stop_raises": True}, "the recorder did not stop: OSError: adb went away"),
])
def test_a_recorder_that_writes_nothing_or_breaks_is_an_error(tmp_path, kw, want):
    k, _ = clips(tmp_path, recorder(**kw))
    doc = k.stop()
    assert doc["status"] == "error" and want in doc["clips"][0]["why"]


def test_a_clip_over_the_size_cap_is_an_error_and_is_not_kept(tmp_path):
    k, _ = clips(tmp_path, recorder(), max_bytes=4)
    (row,) = k.stop()["clips"]
    assert row["status"] == "error" and "over the 4-byte cap; deleted" in row["why"]
    assert not (tmp_path / "clips" / "a.mp4").exists()


def test_a_clip_cannot_outlive_the_mesh_clock(tmp_path):
    part = recorder()
    k, tl = clips(tmp_path, part, limit_s=0.05)
    time.sleep(0.4)
    assert part.made[0].stopped == 1, "the limit did not stop the recorder"
    doc = k.stop()
    assert part.made[0].stopped == 1, "a stopped clip was stopped again"
    row = doc["clips"][0]
    assert row["status"] == "pass" and row["stopped_by"] == "limit" and "mesh clock's limit" in row["why"]


def test_the_leg_s_clips_row_reads_the_manifest_or_is_an_error(tmp_path):
    assert cap.clips_row(tmp_path / "none.json", "pass")["verdict"] == "error"
    k, _ = clips(tmp_path, recorder(), devices=("a", "b"))
    k.stop()
    row = cap.clips_row(tmp_path / "clips" / "manifest.json", "pass")
    assert row["verdict"] == "pass" and row["clips"] == 2


def test_a_scene_records_its_clips_and_puts_them_on_the_cut_list(tmp_path):
    ports.register("h", display_name=lambda d, s, n: True)
    k = cap.Clips(tmp_path / "cap" / "clips", {"a": Shooter()}, SCENE, part=recorder())
    doc = scene.run(scene.plan(SCENE, planner()), SCENE, {"a": Exec()}, {"a": Shooter()}, tmp_path / "cap",
                    tmp_path / "scene.json", tmp_path / "media", "clips", fetch=lambda u, n: DATA,
                    sleep=lambda s: None, recorder=k)
    assert doc["verdict"] == "pass" and doc["clips"]["status"] == "pass"
    kinds = {x["kind"] for x in json.loads((tmp_path / "cap" / "cuts.json").read_text(encoding="utf-8"))["cuts"]}
    assert {"clip", "step", "beat"} <= kinds
    assert not (tmp_path / "cap" / "stills").exists(), "capture clips takes no stills"


# ─── the leg and resolve ─────────────────────────────────────────────────────

class ClipCommand:
    def __init__(self, write=True):
        self.argvs, self.write = [], write

    def __call__(self, argv, cwd, limit, log, env=None):
        self.argvs.append(argv)
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text("ran\n", encoding="utf-8")
        if self.write:
            d = Path(argv[argv.index("--capture-dir") + 1]) / "clips"
            d.mkdir(parents=True, exist_ok=True)
            (d / "manifest.json").write_text(json.dumps({"status": "pass", "clips": [
                {"device": "app", "status": "pass"}]}), encoding="utf-8")
        return 0, ""


def leg(tmp_path, cmd):
    (tmp_path / "runs").mkdir(exist_ok=True)
    (tmp_path / "runs" / "ux.yaml").write_text(yaml.safe_dump({"harness_run": 1, "run": "ux", "devices": {
        "app": {}}}), encoding="utf-8")
    req = pl.Request(mode="run", target="new_id", capture="clips", spec="runs/ux.yaml", device="app")
    return pl.LegRun(FakeHost(), pl.Leg("ios", tmp_path / "w", tmp_path / "e"), req, tmp_path / "records",
                     capped.MeshClock(capped.clamp(20)), root=tmp_path, command=cmd,
                     capture_dir=tmp_path / "capture").run()


def test_a_leg_asks_the_first_run_for_clips_bounded_by_the_mesh_clock_and_reads_them(tmp_path):
    cmd = ClipCommand()
    doc = leg(tmp_path, cmd)
    argv = cmd.argvs[0]
    assert argv[argv.index("--capture") + 1] == "clips"
    assert 1100 <= float(argv[argv.index("--clip-limit-s") + 1]) <= 1200
    row = next(m for m in doc["mode"] if m["name"] == "clips")
    assert row["verdict"] == "pass" and doc["verdict"] == "pass"
    assert not any(m["name"] == "stills" for m in doc["mode"])


def test_a_leg_whose_run_wrote_no_clips_manifest_is_an_error(tmp_path):
    doc = leg(tmp_path, ClipCommand(write=False))
    assert doc["verdict"] == "error" and "wrote no clips manifest" in doc["failure"]


READS = c.Reads(tags=lambda repo: [("v0.6.7", "bbbb0067")], is_release=lambda repo, t: t == "v0.6.7",
                latest=lambda repo: "v0.6.7", commit=lambda repo, ref: "e" * 40, pypi=lambda n, v: None,
                fetch=lambda u: b"")


def test_clips_resolve_on_legs_and_are_unimplemented_without_one(tmp_path, monkeypatch):
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(AssertionError("network")))
    (tmp_path / "runs").mkdir()
    (tmp_path / "ciris-harness.json").write_text(json.dumps({"harness": 2, "host": "X", "runs": "runs"}),
                                                 encoding="utf-8")
    (tmp_path / "runs" / "ux.yaml").write_text(yaml.safe_dump({"harness_run": 1, "run": "ux", "devices": {
        "app": {}}}), encoding="utf-8")

    def go(**i):
        return r.resolve(r.inputs_from(json.dumps({"spec": "ux", "target": "new_id", **i})), tmp_path,
                         env={"GITHUB_SHA": "1" * 40}, reads=READS,
                         pins={"server": ("v0.6.7", "bbbb0067"), "client": ("0.6.9", "c" * 40)})
    out = go(capture="clips", platforms="ios")
    assert out["platform"][0]["capture"] == "clips" and not out["unimplemented"]
    assert any("stills and clips are taken on platform legs" in u for u in go(capture="clips")["unimplemented"])


def test_the_workflow_uploads_clips_as_their_own_artifact():
    steps = yaml.safe_load(WF.read_text(encoding="utf-8"))["jobs"]["platform"]["steps"]
    up = next(s for s in steps if str((s.get("with") or {}).get("name")).startswith("harness-clips-"))
    assert up["if"] == "always()" and up["with"]["path"] == "capture/clips/" and up["with"]["retention-days"] == 14
