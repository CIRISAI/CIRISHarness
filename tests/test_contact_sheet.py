"""Post-processing, kept small (#4 item 5): the cut list as cuts.csv and a self-contained contact sheet; and
`capture: marketing` = a scene's stills and clips together, refused in any other mode."""

from __future__ import annotations

import csv
import json
import re
import subprocess
import urllib.request
from pathlib import Path

import pytest
import yaml

from ciris_harness import capture as cap
from ciris_harness import resolve as r

from test_capture_stills import ShootingCommand, leg as stills_leg
from test_scene import PLAN, READS, SPEC as SCENE, planner


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("a test reached the network")
    monkeypatch.setattr(urllib.request, "urlopen", refuse)
    monkeypatch.setattr(subprocess, "run", refuse)


def capture_dir(tmp_path) -> Path:
    d = tmp_path / "capture"
    (d / "stills" / "opened").mkdir(parents=True)
    (d / "stills" / "opened" / "a.png").write_bytes(b"\x89PNG one")
    (d / "stills" / "manifest.json").write_text(json.dumps({"stills": [
        {"name": "opened", "device": "a", "step": 2, "status": "pass", "path": "opened/a.png",
         "display_name": "Maya", "caption": "her <first> screen"},
        {"name": "joined", "device": "a", "step": None, "status": "error", "path": None,
         "why": "step 9 never ran on device a"}]}), encoding="utf-8")
    (d / "clips").mkdir()
    (d / "clips" / "manifest.json").write_text(json.dumps({"status": "pass", "clips": [
        {"device": "a", "file": "a.mp4", "duration_s": 41.2, "duration_from": "ffprobe", "sha256": "ab" * 32,
         "status": "pass", "why": ""}]}), encoding="utf-8")
    (d / "cuts.json").write_text(json.dumps({"cuts": [
        {"name": "opens", "kind": "beat", "device": "a", "t": 0.0, "edge": "start"},
        {"name": "opened", "kind": "still", "device": "a", "t": 3.2},
        {"name": "clip a", "kind": "clip", "device": "a", "t": 0.0, "edge": "start"}]}), encoding="utf-8")
    return d


def test_the_contact_sheet_is_self_contained_and_names_what_is_missing(tmp_path):
    d = capture_dir(tmp_path)
    text = cap.contact_sheet(d, "android-b: new_id").read_text(encoding="utf-8")
    assert not re.search(r"""(src|href)\s*=\s*["']?(https?:)?//""", text) and "<script" not in text
    assert text.count("data:image/png;base64,") == 1 and "Stills (1 of 2)" in text
    assert "step 9 never ran on device a" in text and "her &lt;first&gt; screen" in text and "Maya" in text
    assert "41.2 s (ffprobe)" in text and "Cut list" in text and "prefers-color-scheme:dark" in text
    rows = list(csv.reader((d / "cuts.csv").open(encoding="utf-8")))
    assert rows[0] == ["t_s", "name", "kind", "device", "edge", "by", "navigation"] and [x[1] for x in rows[1:]] == [
        "opens", "clip a", "opened"]


def test_the_sheet_says_each_still_s_noise_floor_draws_its_masks_and_names_a_quiet_hook_that_broke(tmp_path,
                                                                                                  monkeypatch):
    from ciris_harness import stills

    from test_ab import FakePil, png
    d = tmp_path / "capture"
    rows = []
    for name, first, second in (("caret", "AAAA", "AAAB"), ("calm", "AAAA", "AAAA"), ("one", "AAAA", None)):
        (d / "stills" / name).mkdir(parents=True)
        (d / "stills" / name / "a.png").write_bytes(png(first))
        row = {"name": name, "device": "a", "step": 1, "status": "pass", "path": f"{name}/a.png", "sha256": first,
               "frames": [], "floor_why": "one frame per still (stills_floor.frames: 1)"}
        if second:
            (d / "stills" / name / "a.frame2.png").write_bytes(png(second))
            row["frames"] = [{"path": f"{name}/a.frame2.png", "sha256": second}]
        rows.append(row)
    rows[1].update(mask=[{"x": 0.5, "y": 0, "w": 0.5, "h": 0.1, "why": "the <clock>"}], quiet="error",
                   quiet_why="RuntimeError: no hooks")
    rows.append({"name": "old", "device": "a", "step": 1, "status": "pass", "path": "calm/a.png"})
    (d / "stills" / "manifest.json").write_text(json.dumps({"stills": rows}), encoding="utf-8")
    monkeypatch.setattr(stills, "image_lib", lambda: FakePil.lib)
    text = cap.contact_sheet(d).read_text(encoding="utf-8")
    assert text.count("noise floor 25.00%") == 1 and text.count("noise floor 0.00%") == 1
    assert "no noise floor (one frame per still (stills_floor.frames: 1))" in text
    assert text.count("noise floor") == 3, "a manifest row from before there were frames says nothing about one"
    assert ('<span class="mask" title="the &lt;clock&gt;" style="left:50%;top:0%;width:50%;height:10%"></span>'
            in text and "not compared: the &lt;clock&gt;" in text and "quiet: error (RuntimeError: no hooks)" in text)
    monkeypatch.setattr(stills, "image_lib", lambda: None)
    text = cap.contact_sheet(d).read_text(encoding="utf-8")
    assert "no noise floor (no image library (Pillow) could be imported where the comparison ran)" in text
    assert text.count("noise floor 0.00%") == 1, "frames with the still's hash need no library"


def test_stills_past_the_sheet_s_budget_are_referenced_in_the_same_artifact(tmp_path, monkeypatch):
    monkeypatch.setattr(cap, "SHEET_EMBED_MAX_BYTES", 3)
    text = cap.contact_sheet(capture_dir(tmp_path)).read_text(encoding="utf-8")
    assert 'src="stills/opened/a.png"' in text and "data:image" not in text


def test_an_empty_capture_directory_still_gets_a_sheet_that_says_so(tmp_path):
    text = cap.contact_sheet(tmp_path / "nothing").read_text(encoding="utf-8")
    assert "Stills (0 of 0)" in text and cap.write_cuts_csv(tmp_path / "nothing") is None


def test_the_command_writes_the_sheet(tmp_path, capsys):
    d = capture_dir(tmp_path)
    assert cap.main(["sheet", "--dir", str(d), "--title", "t"]) == 0
    assert (d / "contact.html").is_file() and (d / "cuts.csv").is_file()


def test_a_leg_that_captures_leaves_its_contact_sheet(tmp_path):
    stills_leg(tmp_path, ShootingCommand())
    assert (tmp_path / "capture" / "contact.html").is_file()


# ─── marketing ───────────────────────────────────────────────────────────────

@pytest.fixture()
def consumer(tmp_path):
    (tmp_path / "runs").mkdir()
    (tmp_path / "ciris-harness.json").write_text(json.dumps({"harness": 2, "host": "CIRISClient", "runs": "runs"}),
                                                 encoding="utf-8")
    (tmp_path / "runs" / "meet.yaml").write_text(yaml.safe_dump(SCENE), encoding="utf-8")
    return tmp_path


def go(consumer, **inputs):
    return r.resolve(r.inputs_from(json.dumps({"spec": "meet", "platforms": "android", **inputs})), consumer,
                     env={"GITHUB_SHA": "1" * 40}, reads=READS,
                     pins={"server": ("v0.6.7", "bbbb0067"), "client": ("0.6.9", "c" * 40)},
                     scene_planner=planner(PLAN))


def test_marketing_is_a_scene_s_stills_and_clips_together(consumer):
    out = go(consumer, mode="scene", capture="marketing")
    assert out["platform"][0]["capture"] == "marketing" and not out["unimplemented"]
    assert cap.parts("marketing") == {"stills", "clips", "scene"}


def test_marketing_outside_a_scene_is_refused_by_name(consumer):
    with pytest.raises(r.ResolveFailure, match=re.escape("capture='marketing' is a scene's stills and clips "
                                                         "together: mode scene, not run")):
        go(consumer, mode="run", capture="marketing", target="new_id")
