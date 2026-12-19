"""The run spec: versioned, strict, a dial extended. Display names (Eric, 2026-12-10) are validated and reported
`unimplemented` with their reason; stills name a device the spec has. Every refusal planted red."""

from __future__ import annotations

import pytest

from ciris_harness import run_spec as rs

BASE = {"harness_run": 1, "run": "nightly", "devices": {"a": {"platform": "api", "destination": "new_id"},
                                                       "b": {"platform": "linux", "destination": "new_id"}}}


def spec(**kw):
    d = {**BASE, **kw}
    return {k: v for k, v in d.items() if v is not None}


def test_a_spec_with_every_key_the_requirements_name_is_admitted():
    doc = spec(says="x", components={"server": "build:.", "client": "none"}, topology="pair", reach="local",
               nodes={}, suites={}, faults={}, model={}, log_gate="gates/log.yaml", budget={}, known_red="k.yaml",
               duration_minutes=20, schedule=[], repeat=2, content={}, media=[], pace={}, capture="none", ab={})
    assert rs.validate(doc) is doc
    assert "faults" in rs.unused(doc) and "components" not in rs.unused(doc) and "suites" not in rs.unused(doc)
    assert "log_gate" not in rs.unused(doc)


def test_display_names_are_recorded_and_unimplemented_with_their_reason():
    doc = spec(devices={"m": {"platform": "macos", "destination": "new_id", "display_name": "Maya Okafor"}})
    rs.validate(doc)
    got = rs.display_names(doc)
    assert got == {"m": {"display_name": "Maya Okafor", "status": "unimplemented", "why": rs.DISPLAY_NAME_UNIMPLEMENTED}}
    assert "test label" in rs.DISPLAY_NAME_UNIMPLEMENTED


@pytest.mark.parametrize("name, want", [
    ("", "display_name is a non-empty string"),
    (7, "display_name is a non-empty string"),
    ("x" * 65, "at most 64 characters"),
    ("Maya\nOkafor", "control character"),
    ("qa-run-macos-m", "looks like a test label"),
    ("QA-Maya", "looks like a test label"),
])
def test_a_bad_display_name_is_named(name, want):
    with pytest.raises(rs.SpecError, match=want):
        rs.validate(spec(devices={"m": {"platform": "macos", "display_name": name}}))


def test_stills_name_a_device_and_a_step():
    rs.validate(spec(stills=[{"name": "code_shown", "device": "a", "after": 7}, {"name": "done", "device": "b"}]))


def still(**kw):
    return {**BASE, "stills": [{"name": "x", "device": "a", **kw}]}


def mask(**kw):
    m = {"x": 0.1, "y": 0.2, "w": 0.3, "h": 0.05, "why": "the clock", **kw}
    return still(mask=[{k: v for k, v in m.items() if v is not None}])


def test_a_still_may_mask_rectangles_and_the_spec_may_set_the_frames():
    rs.validate(mask())
    rs.validate(mask(x=0, y=0, w=1, h=1))
    rs.validate(mask(x=0.7, w=0.3))                       # 0.7 + 0.3 is 1 in fractions, whatever the float says
    rs.validate(still(mask=[]))
    rs.validate(still(mask=[{"x": 0, "y": i / 8, "w": 1, "h": 0.1, "why": f"row {i}"} for i in range(8)]))
    for floor in ({}, {"frames": 1}, {"frames": 4, "interval_s": 2}, {"interval_s": 0},
                  {"frames": 2, "interval_s": 0.4}):
        rs.validate({**BASE, "stills_floor": floor})
    assert "stills_floor" not in rs.unused({**BASE, "stills_floor": {}})


@pytest.mark.parametrize("doc, want", [
    (still(mask={"x": 0}), r"stills\[0\] \(x\): `mask` is a list of \{x, y, w, h, why\}"),
    (still(mask=[{"x": 0, "y": 0, "w": 0.1, "h": 0.1, "why": "w"}] * 9), r"`mask` has 9 rectangles; at most 8"),
    (still(mask=["top"]), r"mask\[0\] is a mapping \{x, y, w, h, why\}, not 'top'"),
    (mask(tag="caret"), r"mask\[0\]: unknown member\(s\) \['h', 'w', 'x', 'y'\]; a mask by tag has"),
    (mask(x=1.2), r"mask\[0\]: `x` is a fraction of the image from 0 to 1, not 1.2"),
    (mask(y=-0.1), r"mask\[0\]: `y` is a fraction of the image from 0 to 1, not -0.1"),
    (mask(w="30%"), r"mask\[0\]: `w` is a fraction of the image from 0 to 1, not '30%'"),
    (mask(h=None), r"mask\[0\]: `h` is a fraction of the image from 0 to 1, not None"),
    (mask(x=True), r"mask\[0\]: `x` is a fraction of the image from 0 to 1, not True"),
    (mask(w=float("nan")), r"mask\[0\]: `w` is a fraction of the image from 0 to 1, not nan"),
    (mask(w=0), r"mask\[0\] has no area \(w 0, h 0.05\)"),
    (mask(h=0.0), r"mask\[0\] has no area \(w 0.3, h 0.0\)"),
    (mask(x=0.8), r"mask\[0\] reaches past the image \(x \+ w is 1.1, more than 1\)"),
    (mask(y=0.99), r"mask\[0\] reaches past the image \(y \+ h is 1.04, more than 1\)"),
    (mask(why=None), r"mask\[0\]: `why` says what is masked \(a non-empty string\), not None"),
    (mask(why="  "), r"mask\[0\]: `why` says what is masked \(a non-empty string\), not '  '"),
    (mask(why=7), r"mask\[0\]: `why` says what is masked \(a non-empty string\), not 7"),
    (mask(why="x" * 201), r"mask\[0\]: `why` is one line of at most 200 characters"),
    (mask(why="the clock\nand the caret"), r"mask\[0\]: `why` is one line of at most 200 characters"),
])
def test_a_malformed_mask_is_refused_by_name(doc, want):
    with pytest.raises(rs.SpecError, match=want):
        rs.validate(doc)


@pytest.mark.parametrize("floor, want", [
    (2, r"`stills_floor` is \{frames, interval_s, minimum\}, not 2"),
    ({"frames": 2, "gap": 1}, r"`stills_floor` is \{frames, interval_s, minimum\}"),
    ({"frames": 0}, r"stills_floor.frames is a whole number from 1 \(no noise floor\) to 4, not 0"),
    ({"frames": 5}, r"stills_floor.frames is a whole number from 1 \(no noise floor\) to 4, not 5"),
    ({"frames": 2.0}, r"stills_floor.frames is a whole number from 1 \(no noise floor\) to 4, not 2.0"),
    ({"frames": True}, r"stills_floor.frames is a whole number from 1 \(no noise floor\) to 4, not True"),
    ({"interval_s": -0.1}, r"stills_floor.interval_s is seconds from 0 to 2, not -0.1"),
    ({"interval_s": 2.5}, r"stills_floor.interval_s is seconds from 0 to 2, not 2.5"),
    ({"interval_s": "0.4"}, r"stills_floor.interval_s is seconds from 0 to 2, not '0.4'"),
])
def test_a_malformed_stills_floor_is_refused_by_name(floor, want):
    with pytest.raises(rs.SpecError, match=want):
        rs.validate({**BASE, "stills_floor": floor})


@pytest.mark.parametrize("doc, want", [
    ({"run": "x"}, r"`harness_run` is 1 .*not None"),
    ({**BASE, "harness_run": 2}, r"`harness_run` is 1 .*not 2"),
    ({**BASE, "stils": []}, r"unknown key\(s\) \['stils'\]"),
    ({**BASE, "dial": "d"}, r"exactly one of `run`, `dial`, `scene`"),
    ({**BASE, "run": "Night Run"}, r"`run` is a lower-case id"),
    ({**BASE, "components": {"gpu": "pin"}}, r"`components` maps"),
    ({**BASE, "components": {"server": 7}}, r"components.server is a string"),
    ({**BASE, "schedule": {"at": "t+1m"}}, r"`schedule` is a list"),
    ({**BASE, "devices": {"A": {}}}, r"device `A`: a device id is a lower-case id"),
    ({**BASE, "devices": {"a": {"colour": "red"}}}, r"device `a`: unknown member\(s\) \['colour'\]"),
    ({**BASE, "stills": [{"name": "x", "device": "z"}]}, r"device 'z' is not one of the spec's devices"),
    ({**BASE, "stills": [{"name": "X", "device": "a"}]}, r"`name` is a lower-case id"),
    ({**BASE, "stills": [{"name": "x", "device": "a", "after": 0}]}, r"`after` is a step number"),
    ({**BASE, "stills": [{"name": "x", "device": "a"}, {"name": "x", "device": "a"}]}, r"named twice"),
    ({**BASE, "stills": [{"name": "x", "device": "a", "when": 1}]}, r"unknown member\(s\) \['when'\]"),
    ([1], "a run spec is a mapping"),
])
def test_every_refusal_is_named(doc, want):
    with pytest.raises(rs.SpecError, match=want):
        rs.validate(doc)


def test_found_by_path_or_by_name_in_the_runs_directory(tmp_path):
    runs = tmp_path / "runs"
    runs.mkdir()
    (runs / "nightly.yaml").write_text("harness_run: 1\nrun: nightly\n", encoding="utf-8")
    assert rs.find("nightly", runs, tmp_path) == runs / "nightly.yaml"
    assert rs.find("runs/nightly.yaml", None, tmp_path) == tmp_path / "runs/nightly.yaml"
    assert rs.load(runs / "nightly.yaml")["run"] == "nightly"
    with pytest.raises(rs.SpecError, match="no run 'weekly' in"):
        rs.find("weekly", runs, tmp_path)
    with pytest.raises(rs.SpecError, match="the manifest has no `runs` directory"):
        rs.find("weekly", None, tmp_path)
    (runs / "bad.yaml").write_text("harness_run: [", encoding="utf-8")
    with pytest.raises(rs.SpecError, match="not YAML"):
        rs.load(runs / "bad.yaml")
