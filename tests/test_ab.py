"""A/B (#4 item 2): two arms of one spec, same server and seed, each its own platform leg; the two together held to
the cap; arm B's client and variant handed to the consumer's host through the job's environment; the comparison
record (per moment, per arm, the plans) and its page; the verdict the worse arm. Fakes: component reads, the
legs' records and stills (written as the real leg and camera write them), and an image library.

Noise and change (CIRISHarness#28): each arm's floor from its second frame, the moment's floor the larger, and
`beyond_noise` by the stated margin; masks left out of every figure and shown; `ab: aa`, arm A twice."""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import urllib.request
from pathlib import Path

import pytest
import yaml

from ciris_harness import ab
from ciris_harness import capped
from ciris_harness import components as c
from ciris_harness import platform_leg as pl
from ciris_harness import resolve as r
from ciris_harness import run_spec

from test_platform_leg import FakeCommand, FakeHost

ROOT = Path(__file__).resolve().parents[1]
WF = ROOT / ".github" / "workflows" / "harness.yml"
READS = c.Reads(tags=lambda repo: [("v0.6.7", "bbbb0067")], is_release=lambda repo, t: t in ("v0.6.7", "v0.6.9"),
                latest=lambda repo: "v0.6.7", commit=lambda repo, ref: (ref * 40)[:40] if len(ref) < 40 else ref,
                pypi=lambda n, v: None, fetch=lambda u: b"")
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


def go(consumer, **inputs):
    base = {"spec": "ux", "platforms": "android ios", "target": "new_id"}
    return r.resolve(r.inputs_from(json.dumps({**base, **inputs})), consumer, env={"GITHUB_SHA": "1" * 40},
                     reads=READS, pins=PINS)


# ─── the variant ─────────────────────────────────────────────────────────────

def test_a_variant_is_name_value_pairs_or_a_mapping():
    assert ab.parse_variant("CIRIS_VARIANT_LAYOUT=cards CIRIS_VARIANT_N=2") == {"CIRIS_VARIANT_LAYOUT": "cards",
                                                                                 "CIRIS_VARIANT_N": "2"}
    assert ab.parse_variant({"CIRIS_VARIANT_X": "a/b"}) == {"CIRIS_VARIANT_X": "a/b"}
    assert ab.parse_variant("") == {}


@pytest.mark.parametrize("text, want", [
    ("LAYOUT=cards", "is not CIRIS_VARIANT_<NAME>=<value>"),
    ("CIRIS_VARIANT_layout=cards", "is not CIRIS_VARIANT_<NAME>=<value>"),
    ("CIRIS_VARIANT_X=$(id)", "is not CIRIS_VARIANT_<NAME>=<value>"),
    ("CIRIS_VARIANT_X=a;b", "is not CIRIS_VARIANT_<NAME>=<value>"),
    ("CIRIS_VARIANT_X", "is not CIRIS_VARIANT_<NAME>=<value>"),
    ("CIRIS_VARIANT_X=1 CIRIS_VARIANT_X=2", "names CIRIS_VARIANT_X twice"),
    (" ".join(f"CIRIS_VARIANT_V{i}=1" for i in range(17)), "at most 16"),
    (7, "ab_variant is `CIRIS_VARIANT_<NAME>=<value> ...`"),
])
def test_a_malformed_variant_is_refused_by_name(text, want):
    with pytest.raises(ab.AbError, match=re.escape(want)):
        ab.parse_variant(text)


@pytest.mark.parametrize("value, want", [
    ({"client": "v0.6.9", "colour": "red"}, "`ab` is a client spec, or {client, variant}"),
    ({"client": 7}, "ab.client is a client spec"),
    ({"variant": "X=1"}, "is not CIRIS_VARIANT_<NAME>=<value>"),
    (["v0.6.9"], "`ab` is a client spec"),
])
def test_the_spec_s_ab_is_checked(value, want):
    with pytest.raises(run_spec.SpecError, match=re.escape(want)):
        run_spec.validate({**SPEC, "ab": value})
    assert ab.from_spec({"client": "v0.6.9", "variant": "CIRIS_VARIANT_A=1"}) == ("v0.6.9", {"CIRIS_VARIANT_A": "1"})


# ─── resolve ─────────────────────────────────────────────────────────────────

def test_each_leg_runs_twice_with_the_same_seed_and_arm_b_s_own_client(consumer):
    out = go(consumer, ab="v0.6.9", seed="42", ab_variant="CIRIS_VARIANT_LAYOUT=cards")
    names = [p["name"] for p in out["platform"]]
    assert names == ["android-a", "android-b", "ios-a", "ios-b"]
    a, b = out["platform"][0], out["platform"][1]
    assert a["seed"] == b["seed"] == "42" and a["mode"] == b["mode"] == "run" and a["target"] == b["target"]
    assert (a["client"]["version"], b["client"]["version"]) == ("0.6.9", "v0.6.9")
    assert a["variant"] == {} and b["variant"] == {"CIRIS_VARIANT_LAYOUT": "cards"}
    assert out["ab"]["minutes_per_arm"] == 20 and out["ab"]["mesh_minutes"] == 80
    assert out["components"]["server"] and not out["unimplemented"]
    s = r.summary(out)
    assert "- arm B: client `v0.6.9` -> v0.6.9, CIRIS_VARIANT_LAYOUT=cards" in s and "seed 42" in s


def test_a_variant_alone_keeps_arm_a_s_client_and_a_seed_is_drawn_once(consumer):
    out = go(consumer, ab_variant="CIRIS_VARIANT_ONBOARDING=short", platforms="linux")
    a, b = out["platform"]
    assert a["client"] == b["client"] and a["seed"] == b["seed"] and a["seed"].isdigit()


def test_a_commit_arm_is_checked_out_beside_the_consumer(consumer):
    out = go(consumer, ab="sha:abcdef1", platforms="linux")
    # one platform, two legs: the plan used to say reach `local` by counting the platforms, and no leg read it
    assert out["reach"] == "" and "hands it no reach" in out["reach_why"]
    b = out["platform"][1]
    assert b["client_checkout"] == {"repository": "CIRISAI/CIRISClient", "ref": ("abcdef1" * 40)[:40]}
    assert "client_checkout" not in out["platform"][0]


def test_the_spec_may_name_arm_b(consumer):
    (consumer / "runs" / "ab.yaml").write_text(yaml.safe_dump({**SPEC, "run": "ab", "ab": {
        "client": "v0.6.9", "variant": "CIRIS_VARIANT_X=1"}}), encoding="utf-8")
    out = go(consumer, spec="ab", platforms="linux")
    assert out["platform"][1]["variant"] == {"CIRIS_VARIANT_X": "1"}


@pytest.mark.parametrize("inputs, want", [
    ({"ab": "v0.6.9", "platforms": "none"}, "this run has no `platforms`"),
    ({"ab": "v0.6.9", "mode": "suite"}, "ab compares card runs"),
    ({"ab": "pin"}, "arm B is arm A"),
    ({"ab": "pin"}, "(`ab: aa` asks for that on purpose"),
    ({"ab": "nightly"}, "client 'nightly' is not a form client takes"),
    ({"ab": "aa", "ab_variant": "CIRIS_VARIANT_X=1"}, "`aa` is arm A twice, to measure the noise between two runs; "
                                                       "it takes no variant (CIRIS_VARIANT_X=1)"),
    ({"ab": "aa", "platforms": "none"}, "this run has no `platforms`"),
])
def test_what_an_a_b_run_cannot_do_is_refused_by_name(consumer, inputs, want):
    with pytest.raises((r.ResolveFailure, c.ResolveError), match=re.escape(want)):
        go(consumer, **inputs)


def test_aa_is_arm_a_twice_asked_for_by_name(consumer):
    out = go(consumer, ab="aa", seed="42", platforms="linux")
    a, b = out["platform"]
    assert (a["name"], b["name"]) == ("linux-a", "linux-b") and a["client"] == b["client"]
    assert a["variant"] == b["variant"] == {} and a["seed"] == b["seed"] == "42"
    assert out["ab"]["aa"] is True and out["ab"]["mesh_minutes"] == 40 and out["ab"]["variant_set_aside"] == {}
    assert "- A/A: arm B is arm A's client with no variant" in r.summary(out) and "set aside" not in r.summary(out)
    plain = go(consumer, ab="v0.6.9")
    assert plain["ab"]["aa"] is False and "variant_set_aside" not in plain["ab"] and "A/A" not in r.summary(plain)
    (consumer / "runs" / "aa.yaml").write_text(yaml.safe_dump({**SPEC, "run": "aa", "ab": "aa"}), encoding="utf-8")
    assert go(consumer, spec="aa", platforms="linux")["ab"]["aa"] is True, "the spec may ask for it too"


def test_an_aa_input_runs_an_a_b_spec_as_a_a_and_says_which_variant_it_set_aside(consumer):
    (consumer / "runs" / "ab.yaml").write_text(yaml.safe_dump({**SPEC, "run": "ab", "ab": {
        "client": "v0.6.9", "variant": "CIRIS_VARIANT_X=1"}}), encoding="utf-8")
    out = go(consumer, spec="ab", ab="aa", platforms="linux")
    a, b = out["platform"]
    assert a["client"] == b["client"] and b["variant"] == {} and "CIRIS_VARIANT_X" not in ab.leg_env(b)
    assert out["ab"]["aa"] is True and out["ab"]["variant_set_aside"] == {"CIRIS_VARIANT_X": "1"}
    assert "the spec's variant CIRIS_VARIANT_X=1 is set aside for this run" in r.summary(out)
    for name, body in (("both", {"client": "aa", "variant": "CIRIS_VARIANT_X=1"}), ("plain", "aa")):
        (consumer / "runs" / f"{name}.yaml").write_text(yaml.safe_dump({**SPEC, "run": name, "ab": body}),
                                                        encoding="utf-8")
    with pytest.raises(r.ResolveFailure, match=re.escape("it takes no variant (CIRIS_VARIANT_X=1)")):
        go(consumer, spec="both", platforms="linux")
    with pytest.raises(r.ResolveFailure, match=re.escape("it takes no variant (CIRIS_VARIANT_Y=2)")):
        go(consumer, spec="plain", ab_variant="CIRIS_VARIANT_Y=2", platforms="linux")


def test_each_arm_is_held_to_the_per_mesh_cap_like_any_leg_and_the_total_is_stated(consumer):
    out = go(consumer, ab="v0.6.9", duration_minutes=50)
    assert out["ab"]["minutes_per_arm"] == 50 and out["minutes"] == 50, "nothing is halved"
    assert out["ab"]["mesh_minutes"] == 50 * 2 * 2
    assert "200 mesh-minutes across both arms and every leg" in r.summary(out)
    out = go(consumer, ab="v0.6.9", duration_minutes=90)
    assert out["ab"]["minutes_per_arm"] == 60 and out["cap"]["clamped"], "above the cap is clamped, as for any leg"
    with pytest.raises(ab.AbError, match="more than the 60-minute cap"):
        ab.arms({"ab": "v0.6.9", "mode": "run"}, {}, ["linux"], 61, {"form": "pin"}, lambda s: {"form": "tag"}, "1")


def test_the_resolve_output_names_the_plan_or_is_empty(consumer, tmp_path):
    out = go(consumer, ab="v0.6.9")
    f = tmp_path / "o"
    r.write_outputs(f, out)
    line = next(x for x in f.read_text(encoding="utf-8").splitlines() if x.startswith("ab="))
    assert json.loads(line[3:])["arms"]["b"]["client"]["version"] == "v0.6.9"
    r.write_outputs(tmp_path / "p", go(consumer))
    assert "ab=\n" in (tmp_path / "p").read_text(encoding="utf-8")


# ─── handing the arm to the host ─────────────────────────────────────────────

def test_the_arm_s_environment_names_its_client_seed_and_variant(consumer):
    b = go(consumer, ab="sha:abcdef1", ab_variant="CIRIS_VARIANT_X=1", seed="7", platforms="linux")["platform"][1]
    env = ab.leg_env(b, "/w")
    assert env["HARNESS_ARM"] == "b" and env["HARNESS_SEED"] == "7" and env["CIRIS_VARIANT_X"] == "1"
    assert env["HARNESS_CLIENT_FORM"] == "sha" and env["HARNESS_CLIENT_TREE"] == "/w/harness-arm-client"
    assert json.loads(env["HARNESS_ARM_CLIENT"])["commit"] == ("abcdef1" * 40)[:40]
    assert ab.leg_env({"platform": "linux"}) == {}
    with pytest.raises(ab.AbError, match="not one resolve would emit"):
        ab.leg_env({**b, "variant": {"CIRIS_VARIANT_X": "a\nb"}})


def test_every_record_in_an_arm_s_job_names_that_arm_s_client():
    env = {c.ENV: json.dumps({"server": {"version": "v0.6.7"}, "client": {"version": "0.6.9"}}),
           c.ARM_CLIENT_ENV: json.dumps({"version": "v0.6.9"})}
    assert c.from_env(env)["client"] == {"version": "v0.6.9"} and c.from_env(env)["server"]["version"] == "v0.6.7"
    assert "error" in c.from_env({**env, c.ARM_CLIENT_ENV: "[1]"})["client"]


def test_platform_declare_exports_the_arm(tmp_path, monkeypatch):
    (tmp_path / "ciris-harness.json").write_text(json.dumps({"harness": 2, "host": "X", "platform_legs": "legs.yaml"}),
                                                 encoding="utf-8")
    (tmp_path / "legs.yaml").write_text("harness_legs: 1\nlegs:\n  linux: {build: ./b, cwd: .}\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    leg = {"platform": "linux", "name": "linux-b", "arm": "b", "seed": "9", "client": {"spec": "v0.6.9"},
           "variant": {"CIRIS_VARIANT_X": "1"}}
    envf = tmp_path / "env"
    assert pl.main(["declare", "--platform", "linux", "--records", str(tmp_path / "r"), "--github-env", str(envf),
                    "--leg", json.dumps(leg)]) == 0
    got = dict(x.split("=", 1) for x in envf.read_text(encoding="utf-8").splitlines())
    assert got["HARNESS_ARM"] == "b" and got["CIRIS_VARIANT_X"] == "1" and got["HARNESS_LEG_NAME"] == "linux-b"


def test_an_arm_s_leg_record_says_which_arm_it_is(tmp_path):
    req = pl.Request(mode="run", target="new_id", arm="b", name="android-b", client={"version": "v0.6.9"},
                     variant={"CIRIS_VARIANT_X": "1"}, seed="7")
    run = pl.LegRun(FakeHost(), pl.Leg("android", tmp_path / "w", tmp_path / "e"), req, tmp_path / "records",
                    capped.MeshClock(capped.clamp(20)), root=tmp_path, command=FakeCommand())
    doc = run.run()
    assert (doc["arm"], doc["leg"], doc["seed"], doc["variant"]) == ("b", "android-b", "7", {"CIRIS_VARIANT_X": "1"})
    assert doc["board"].startswith("android-b: PASS")


# ─── the comparison ──────────────────────────────────────────────────────────

def png(tag: str) -> bytes:
    return b"\x89PNG\r\n\x1a\n" + tag.encode("utf-8")


def write_arm(root: Path, platform: str, arm: str, verdict="pass", stills=None, plan_values=("x",), steps=3,
              manifest=True, first_run=True, second=None, mask=None, quiet=None, manifest_extra=None):
    """An arm's artifacts as the workflow downloads them: records/<artifact>/{platform,first_run}-<p>.json and
    capture/harness-capture-<leg>/stills/{manifest.json,<moment>/<device>.png}. `second` maps a moment to its second
    frame's content (as the camera writes it since #28); a moment not in it is a manifest from before there were
    frames. `mask` maps a moment to its masks; `quiet` is (state, why) on every row."""
    leg = f"{platform}-{arm}"
    rd = root / "records" / f"harness-records-platform-{leg}"
    rd.mkdir(parents=True)
    (rd / f"platform-{platform}.json").write_text(json.dumps({
        "command": "platform", "platform": platform, "arm": arm, "leg": leg, "verdict": verdict,
        "failure": None if verdict == "pass" else "first run new_id: exit 1: <script>alert(1)</script>",
        "client": {"spec": "v0.6.9" if arm == "b" else "pin", "version": "v0.6.9" if arm == "b" else "0.6.9"},
        "variant": {}, "seed": "7",
        "mode": [{"name": "first run new_id", "verdict": verdict, "seconds": 12.5}]}), encoding="utf-8")
    if first_run:
        (rd / f"first_run-{platform}.json").write_text(json.dumps({
            "command": "run", "ok": verdict == "pass", "request": {"destination": "new_id"},
            "plan": {"exit": "new_id", "steps": [{"kind": "press", "card": "CSD-083", "inst": f"go_{v}", "value": None}
                                                 for v in plan_values]},
            "steps": [{"n": i + 1, "seconds": 1.5} for i in range(steps)]}), encoding="utf-8")
    sd = root / "capture" / f"harness-capture-{leg}" / "stills"
    rows = []
    for name, content in (stills or {}).items():
        if content is None:
            rows.append({"name": name, "device": "app", "status": "error", "why": "step 4 never ran on device app",
                         "path": None, "sha256": None, "step": None})
            continue
        f = sd / name / "app.png"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(png(content))
        rows.append({"name": name, "device": "app", "status": "pass", "why": "", "path": f"{name}/app.png",
                     "sha256": hashlib.sha256(png(content)).hexdigest(), "step": 1, "caption": f"the {name} screen"})
        if name in (second or {}):
            (sd / name / "app.frame2.png").write_bytes(png(second[name]))
            rows[-1]["frames"] = [{"path": f"{name}/app.frame2.png",
                                   "sha256": hashlib.sha256(png(second[name])).hexdigest()}]
        if name in (mask or {}):
            rows[-1]["mask"] = mask[name]
        if quiet:
            rows[-1]["quiet"], rows[-1]["quiet_why"] = quiet
    if manifest:
        sd.mkdir(parents=True, exist_ok=True)
        (sd / "manifest.json").write_text(json.dumps({"stills": rows, **(manifest_extra or {})}), encoding="utf-8")


class FakeImage:
    def __init__(self, data: bytes, size=(4, 1)):
        self.data, self.size = data, size

    def convert(self, mode):
        return self

    def paste(self, value, box):
        """Pillow's paste of a colour into (left, upper, right, lower): one row of pixels here."""
        self.data = bytes(value if box[0] <= i < box[2] and box[1] < box[3] else x for i, x in enumerate(self.data))

    def histogram(self):
        return [self.data.count(0), self.data.count(1)] + [0] * 254


class FakePil:
    """Image.open / ImageChops.difference / .paste / .histogram, as Pillow answers them, over 4 'pixels' = the last
    4 bytes."""

    class Image:
        @staticmethod
        def open(p):
            d = Path(p).read_bytes()
            return FakeImage(d[-4:], (4, 1) if not d.endswith(b"wide") else (8, 1))

    class ImageChops:
        @staticmethod
        def difference(a, b):
            return FakeImage(bytes(0 if x == y else 1 for x, y in zip(a.data, b.data)))

    lib = (Image, ImageChops, "Pillow (fake)")


def test_two_arms_that_drew_the_same_and_one_that_differs_are_told_apart(tmp_path):
    write_arm(tmp_path, "android", "a", stills={"welcome": "same", "done": "AAAA"})
    write_arm(tmp_path, "android", "b", stills={"welcome": "same", "done": "AAAB"})
    doc = ab.compare(ab.discover(tmp_path / "records", tmp_path / "capture"), lib=FakePil.lib)
    p = doc["platforms"]["android"]
    welcome, done = p["moments"]
    assert (welcome["differ"], welcome["pixel_diff"]) == (False, 0.0)
    assert (done["differ"], done["pixel_diff"]) == (True, 0.25) and done["a"]["sha256"] != done["b"]["sha256"]
    assert doc["verdict"] == "pass" and p["plan"]["same"] and doc["pixel_diff"]["library"] == "Pillow (fake)"
    assert p["arms"]["a"]["destination"] == {"name": "new_id", "reached": True, "steps": 3, "seconds": 4.5,
                                             "wall_seconds": 12.5, "journey": False,
                                             "counts": {"steps": 1, "person": 1, "navigation": 0, "app": 0,
                                                        "node": 0}}


def test_without_an_image_library_the_figure_is_null_and_says_why(tmp_path):
    write_arm(tmp_path, "linux", "a", stills={"done": "AAAA"})
    write_arm(tmp_path, "linux", "b", stills={"done": "BBBB"})
    doc = ab.compare(ab.discover(tmp_path / "records", tmp_path / "capture"), lib=())
    (m,) = doc["platforms"]["linux"]["moments"]
    assert m["differ"] is True and m["pixel_diff"] is None and "no image library (Pillow)" in m["why"]
    assert doc["pixel_diff"]["library"] is None


def test_stills_of_different_sizes_have_no_figure_and_say_so(tmp_path):
    write_arm(tmp_path, "linux", "a", stills={"done": "AAAA"})
    write_arm(tmp_path, "linux", "b", stills={"done": "wide"})
    (m,) = ab.compare(ab.discover(tmp_path / "records", tmp_path / "capture"),
                      lib=FakePil.lib)["platforms"]["linux"]["moments"]
    assert m["pixel_diff"] is None and "different sizes (4x1 and 8x1)" in m["why"]


# ─── noise and change ────────────────────────────────────────────────────────

def moments_of(tmp_path, lib=FakePil.lib, plan=None):
    doc = ab.compare(ab.discover(tmp_path / "records", tmp_path / "capture"), plan=plan, lib=lib)
    return doc, {m["name"]: m for m in doc["platforms"]["linux"]["moments"]}


def test_a_difference_is_read_against_the_larger_of_the_two_arms_floors(tmp_path):
    # caret: one pixel blinks in arm A, and the arms differ by that pixel. changed: both arms are still and differ.
    write_arm(tmp_path, "linux", "a", stills={"caret": "AAAA", "changed": "AAAA", "same": "AAAA"},
              second={"caret": "AAAB", "changed": "AAAA", "same": "AAAA"})
    write_arm(tmp_path, "linux", "b", stills={"caret": "AAAB", "changed": "BBAA", "same": "AAAA"},
              second={"caret": "AAAB", "changed": "BBAA", "same": "AAAA"})
    doc, m = moments_of(tmp_path)
    c = m["caret"]
    assert (c["pixel_diff"], c["floor"], c["beyond_noise"]) == (0.25, 0.25, False)
    assert (c["a"]["floor"], c["b"]["floor"], c["a"]["frames"], c["floor_why"]) == (0.25, 0.0, 2, "")
    assert (m["changed"]["pixel_diff"], m["changed"]["floor"], m["changed"]["beyond_noise"]) == (0.5, 0.0, True)
    assert (m["same"]["differ"], m["same"]["pixel_diff"], m["same"]["beyond_noise"]) == (False, 0.0, False)
    assert doc["noise"] == {"margin": 1.5, "rule": ab.NOISE_RULE} and "1.5 times the floor" in ab.NOISE_RULE
    assert ab.noise_counts(doc) == {"identical": 1, "within": 1, "beyond": 1, "unknown": 0}
    text = ab.write(doc, tmp_path / "ab")[1].read_text(encoding="utf-8")
    assert "25.00% of pixels, within the noise floor (25.00%)" in text
    assert "differs: 50.00% of pixels (noise floor 0.00%; the minimum floor 0.25% was used)" in text and text.count(">identical<") == 1
    assert "noise floor 25.00%</div>" in text, "each arm's own floor under its still"
    assert "does not catch a slow fade or a difference in the data" in text


def test_beyond_noise_is_more_than_the_margin_times_the_floor():
    assert ab.NOISE_MARGIN == 1.5
    assert ab.beyond_noise(0.30, 0.20) is False, "exactly the margin is within it"
    assert ab.beyond_noise(0.31, 0.20) is True
    assert ab.beyond_noise(0.0443, 0.046) is False and ab.beyond_noise(0.183, 0.002) is True, "the issue's two"
    assert ab.beyond_noise(0.001, 0.0) is True, "a still screen has no noise to hide a difference in"
    assert ab.beyond_noise(0.0, None) is False, "no compared pixel differs: nothing to read against a floor"
    assert ab.beyond_noise(0.1, None) is None and ab.beyond_noise(None, 0.1) is None


def test_a_manifest_from_before_there_were_frames_compares_as_it_did_with_no_floor(tmp_path):
    write_arm(tmp_path, "linux", "a", stills={"done": "AAAA"})
    write_arm(tmp_path, "linux", "b", stills={"done": "AAAB"})
    doc, m = moments_of(tmp_path)
    d = m["done"]
    assert (d["differ"], d["pixel_diff"], d["why"]) == (True, 0.25, ""), "as before"
    assert (d["floor"], d["beyond_noise"], d["mask"]) == (None, None, [])
    assert d["floor_why"] == "arm a: no second frame; arm b: no second frame"
    assert (d["a"]["floor"], d["a"]["floor_why"], d["a"]["frames"]) == (None, "no second frame", 1)
    assert ab.noise_counts(doc)["unknown"] == 1
    text = ab.write(doc, tmp_path / "ab")[1].read_text(encoding="utf-8")
    assert ("differs: 25.00% of pixels (noise floor unknown: arm a: no second frame; arm b: no second frame)"
            in text)


def test_one_arm_without_a_floor_leaves_the_moment_without_one(tmp_path):
    write_arm(tmp_path, "linux", "a", stills={"done": "AAAA"}, second={"done": "AAAA"})
    write_arm(tmp_path, "linux", "b", stills={"done": "AAAB"})
    _, m = moments_of(tmp_path)
    d = m["done"]
    assert (d["a"]["floor"], d["b"]["floor"], d["floor"], d["beyond_noise"]) == (0.0, None, None, None)
    assert d["floor_why"] == "arm b: no second frame"


def test_without_an_image_library_a_floor_whose_frames_differ_is_null_and_says_why(tmp_path):
    write_arm(tmp_path, "linux", "a", stills={"done": "AAAA"}, second={"done": "AAAB"})
    write_arm(tmp_path, "linux", "b", stills={"done": "BBBB"}, second={"done": "BBBB"})
    _, m = moments_of(tmp_path, lib=())
    d = m["done"]
    assert (d["pixel_diff"], d["floor"], d["beyond_noise"]) == (None, None, None)
    assert d["b"]["floor"] == 0.0, "equal hashes need no library"
    assert d["floor_why"] == "arm a: no image library (Pillow) could be imported where the comparison ran"


LAST = {"x": 0.75, "y": 0, "w": 0.25, "h": 1, "why": "the <caret> in the name field"}


def test_a_mask_is_left_out_of_both_figures_and_the_page_draws_and_lists_it(tmp_path):
    write_arm(tmp_path, "linux", "a", stills={"caret": "AAAA", "more": "AAAA"},
              second={"caret": "AAAB", "more": "AAAA"}, mask={"caret": [LAST], "more": [LAST]})
    write_arm(tmp_path, "linux", "b", stills={"caret": "AAAB", "more": "ABAB"},
              second={"caret": "AAAB", "more": "ABAB"}, mask={"caret": [LAST], "more": [LAST]})
    doc, m = moments_of(tmp_path)
    c = m["caret"]
    assert (c["differ"], c["pixel_diff"], c["floor"], c["beyond_noise"], c["mask"]) == (True, 0.0, 0.0, False, [LAST])
    assert c["a"]["floor"] == 0.0, "arm A's blinking pixel is under the mask, so its floor leaves it out too"
    assert (m["more"]["pixel_diff"], m["more"]["beyond_noise"]) == (round(1 / 3, 6), True), "1 of 3 compared pixels"
    text = ab.write(doc, tmp_path / "ab")[1].read_text(encoding="utf-8")
    assert "the files differ, and no compared pixel does (the difference is under a mask)" in text
    assert text.count("Not compared (1 masked region): the &lt;caret&gt; in the name field "
                      "(x 0.75, y 0, w 0.25, h 1).") == 2
    assert text.count('<span class="mask" title="the &lt;caret&gt; in the name field" '
                      'style="left:75%;top:0%;width:25%;height:100%"></span>') == 4, "on both arms' stills"
    assert "<caret>" not in text


def test_masks_only_one_arm_s_manifest_names_are_still_left_out(tmp_path):
    write_arm(tmp_path, "linux", "a", stills={"done": "AAAA"}, mask={"done": [LAST]})
    write_arm(tmp_path, "linux", "b", stills={"done": "AAAB"})
    _, m = moments_of(tmp_path)
    assert (m["done"]["mask"], m["done"]["pixel_diff"]) == ([LAST], 0.0)


def test_a_quiet_hook_that_broke_is_on_the_page_beside_its_still(tmp_path):
    write_arm(tmp_path, "linux", "a", stills={"done": "AAAA"}, quiet=("error", "RuntimeError: no <hooks>"))
    write_arm(tmp_path, "linux", "b", stills={"done": "AAAB"}, quiet=("applied", ""))
    doc, m = moments_of(tmp_path)
    assert (m["done"]["a"]["quiet"], m["done"]["b"]["quiet"]) == ("error", "applied")
    text = ab.write(doc, tmp_path / "ab")[1].read_text(encoding="utf-8")
    assert text.count("quiet: error (RuntimeError: no &lt;hooks&gt;)") == 1


def test_an_a_a_run_s_record_and_page_are_labelled(tmp_path, capsys):
    write_arm(tmp_path, "linux", "a", stills={"done": "AAAA"}, second={"done": "AAAA"})
    write_arm(tmp_path, "linux", "b", stills={"done": "AAAB"}, second={"done": "AAAB"})
    doc, _ = moments_of(tmp_path, plan={"aa": True, "seed": "1", "minutes_per_arm": 20, "arms": {}})
    assert doc["aa"] is True
    text = ab.write(doc, tmp_path / "ab")[1].read_text(encoding="utf-8")
    assert "<title>A/A comparison</title>" in text and "<h1>A/A comparison" in text and "A/B" not in text
    assert "both arms are the same client with no variant" in text
    doc, _ = moments_of(tmp_path, plan={"seed": "1", "minutes_per_arm": 20, "arms": {}})
    text = ab.write(doc, tmp_path / "ab2")[1].read_text(encoding="utf-8")
    assert doc["aa"] is False and "<title>A/B comparison</title>" in text and "A/A" not in text


def test_an_arm_that_failed_does_not_hide_the_other_and_the_verdict_is_the_worse(tmp_path):
    write_arm(tmp_path, "ios", "a", stills={"welcome": "w", "done": "d"})
    write_arm(tmp_path, "ios", "b", verdict="fail", stills={"welcome": "w2", "done": None}, steps=1)
    doc = ab.compare(ab.discover(tmp_path / "records", tmp_path / "capture"), lib=())
    p = doc["platforms"]["ios"]
    assert doc["verdict"] == "fail" and p["arms"]["a"]["verdict"] == "pass" and p["arms"]["b"]["verdict"] == "fail"
    done = p["moments"][1]
    assert done["differ"] is None and "missing in arm b: b: error (step 4 never ran on device app)" in done["why"]
    assert p["moments"][0]["differ"] is True, "the moment both arms reached is still compared"
    assert "arm b: fail" in doc["failure"]


def test_an_arm_with_no_record_or_no_manifest_is_an_error_by_name(tmp_path):
    write_arm(tmp_path, "android", "a", stills={"done": "d"})
    doc = ab.compare(ab.discover(tmp_path / "records", tmp_path / "capture"), lib=())
    assert doc["verdict"] == "error" and "arm b on android left no record" in doc["failure"]
    write_arm(tmp_path, "android", "b", manifest=False)
    doc = ab.compare(ab.discover(tmp_path / "records", tmp_path / "capture"), lib=())
    assert doc["verdict"] == "error" and "arm b on android: no stills manifest (harness-capture-android-b)" \
        in doc["failure"]
    assert ab.compare({}, lib=())["verdict"] == "error"


def test_a_difference_in_the_plans_is_shown(tmp_path):
    write_arm(tmp_path, "linux", "a", stills={"done": "d"}, plan_values=("x", "y"))
    write_arm(tmp_path, "linux", "b", stills={"done": "d"}, plan_values=("x", "z"))
    pl_ = ab.compare(ab.discover(tmp_path / "records", tmp_path / "capture"), lib=())["platforms"]["linux"]["plan"]
    assert not pl_["same"] and "-press CSD-083 go_y" in pl_["diff"] and "+press CSD-083 go_z" in pl_["diff"]


# ─── the page ────────────────────────────────────────────────────────────────

def test_the_page_is_self_contained_phone_readable_light_and_dark_and_escapes_what_it_quotes(tmp_path):
    write_arm(tmp_path, "android", "a", stills={"welcome": "w", "done": "d"})
    write_arm(tmp_path, "android", "b", verdict="fail", stills={"welcome": "w2", "done": None})
    doc = ab.compare(ab.discover(tmp_path / "records", tmp_path / "capture"), lib=())
    rec, pg = ab.write(doc, tmp_path / "ab", into=tmp_path / "records" / "ab")
    text = pg.read_text(encoding="utf-8")
    assert not re.search(r"""(src|href)\s*=\s*["']?(https?:)?//""", text) and "<script" not in text
    assert "<link" not in text and "@import" not in text
    assert text.count("data:image/png;base64,") == 3, "both arms' welcome and arm A's done are embedded"
    assert 'name=viewport content="width=device-width' in text and "prefers-color-scheme:dark" in text
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in text and "missing in arm b" in text
    assert json.loads((tmp_path / "records" / "ab" / ab.RECORD).read_text(encoding="utf-8"))["verdict"] == "fail"


def test_stills_past_the_embedding_budget_are_linked_and_the_page_says_so(tmp_path, monkeypatch):
    monkeypatch.setattr(ab, "EMBED_MAX_BYTES", 12)
    write_arm(tmp_path, "linux", "a", stills={"done": "aa"})
    write_arm(tmp_path, "linux", "b", stills={"done": "bb"})
    _, pg = ab.write(ab.compare(ab.discover(tmp_path / "records", tmp_path / "capture"), lib=()), tmp_path / "ab")
    text = pg.read_text(encoding="utf-8")
    assert text.count("data:image/png") == 1 and "linked beside it" in text
    assert list((tmp_path / "ab" / "stills").rglob("app.png"))


def test_the_command_reads_resolve_s_record_and_writes_into_the_records(tmp_path, consumer):
    write_arm(tmp_path, "linux", "a", stills={"done": "d"})
    write_arm(tmp_path, "linux", "b", stills={"done": "e"})
    out = go(consumer, ab="v0.6.9", platforms="linux", capture="stills")
    rd = tmp_path / "records" / "harness-records-resolve"
    rd.mkdir()
    (rd / "resolve.json").write_text(json.dumps(r.record(out, None, {})), encoding="utf-8")
    assert ab.main(["compare", "--records", str(tmp_path / "records"), "--capture", str(tmp_path / "capture"),
                    "--out", str(tmp_path / "ab"), "--into", str(tmp_path / "records" / "ab")]) == 0
    doc = json.loads((tmp_path / "records" / "ab" / ab.RECORD).read_text(encoding="utf-8"))
    assert doc["plan"]["arms"]["b"]["client"]["version"] == "v0.6.9" and doc["verdict"] == "pass"


def test_the_command_s_line_counts_the_moments_on_each_side_of_the_floor(tmp_path, consumer, capsys, monkeypatch):
    monkeypatch.setattr(ab.st, "image_lib", lambda: FakePil.lib)
    write_arm(tmp_path, "linux", "a", stills={"caret": "AAAA", "changed": "AAAA", "old": "AAAA"},
              second={"caret": "AAAB", "changed": "AAAA"})
    write_arm(tmp_path, "linux", "b", stills={"caret": "AAAB", "changed": "BBAA", "old": "AAAB"},
              second={"caret": "AAAB", "changed": "BBAA"})
    rd = tmp_path / "records" / "harness-records-resolve"
    rd.mkdir()
    (rd / "resolve.json").write_text(json.dumps(r.record(go(consumer, ab="aa", platforms="linux", capture="stills"),
                                                         None, {})), encoding="utf-8")
    summary = tmp_path / "summary.md"
    assert ab.main(["compare", "--records", str(tmp_path / "records"), "--capture", str(tmp_path / "capture"),
                    "--out", str(tmp_path / "ab"), "--summary", str(summary)]) == 0
    line = capsys.readouterr().out
    assert line.startswith("A/A: pass; moments: 0 identical, 1 within the noise floor, 1 beyond it, 1 that differ "
                           "with no floor to read them against; page ")
    assert summary.read_text(encoding="utf-8").startswith("## harness: A/A\n\n")
    doc = json.loads((tmp_path / "ab" / ab.RECORD).read_text(encoding="utf-8"))
    assert doc["aa"] is True and doc["pixel_diff"]["library"] == "Pillow (fake)"


# ─── the workflow ────────────────────────────────────────────────────────────

def test_the_workflow_checks_out_a_commit_arm_and_compares_before_the_merge():
    wf = yaml.safe_load(WF.read_text(encoding="utf-8"))
    assert wf["jobs"]["resolve"]["outputs"]["ab"] == "${{ steps.r.outputs.ab }}"
    plat = wf["jobs"]["platform"]["steps"]
    co = next(s for s in plat if s.get("name") == "Check out this arm's client")
    assert co["if"] == "matrix.leg.client_checkout" and co["with"]["path"] == "harness-arm-client"
    v = wf["jobs"]["verdict"]["steps"]
    cmp_i = next(i for i, s in enumerate(v) if "ciris-harness ab compare" in str(s.get("run")))
    merge_i = next(i for i, s in enumerate(v) if "ciris-harness verdict" in str(s.get("run")))
    assert cmp_i < merge_i and v[cmp_i]["if"] == "needs.resolve.outputs.ab != ''"
    assert "--into records/ab" in v[cmp_i]["run"] and "${{" not in v[cmp_i]["run"]
    up = next(s for s in v if (s.get("with") or {}).get("name") == "harness-ab")
    assert "always()" in up["if"] and up["with"]["retention-days"] == 14


# ─── the examples ────────────────────────────────────────────────────────────

def test_the_client_s_ux_ab_example_caller_and_spec_resolve_together(tmp_path):
    wf = yaml.safe_load(WF.read_text(encoding="utf-8"))
    caller = yaml.safe_load((ROOT / "examples" / "client" / "ux-ab-caller.yml").read_text(encoding="utf-8"))
    (job,) = caller["jobs"].values()
    assert set(job["with"]) <= set(wf[True]["workflow_call"]["inputs"]) and job["permissions"] == {"contents": "read"}
    assert job["uses"].endswith(f"@v{__import__('ciris_harness').__version__}") and "secrets" not in job
    (tmp_path / "runs").mkdir()
    (tmp_path / "ciris-harness.json").write_text(json.dumps({"harness": 2, "host": "CIRISClient", "runs": "runs"}),
                                                 encoding="utf-8")
    (tmp_path / "runs" / "ux_refactor_ab.yaml").write_text(
        (ROOT / "examples" / "client" / "ux_refactor_ab.yaml").read_text(encoding="utf-8"), encoding="utf-8")
    inputs = {k: v for k, v in job["with"].items() if "${{" not in str(v)}
    out = r.resolve(r.inputs_from(json.dumps({**inputs, "platforms": "android ios linux", "ab": "sha:3f2a9c1"})),
                    tmp_path, env={"GITHUB_SHA": "1" * 40}, reads=READS, pins=PINS)
    assert [p["name"] for p in out["platform"]] == ["linux-a", "linux-b", "android-a", "android-b", "ios-a", "ios-b"]
    assert out["ab"]["minutes_per_arm"] == 25 and out["platform"][1]["variant"] == {
        "CIRIS_VARIANT_ONBOARDING": "refactor"} and not out["unimplemented"]


def test_pillow_installs_only_from_hash_pinned_wheels_and_its_failure_is_tolerated():
    lines = [x.strip().rstrip("\\").strip() for x in ab.PILLOW_REQUIREMENTS.read_text(encoding="utf-8").splitlines()
             if x.strip() and not x.lstrip().startswith("#")]
    assert re.fullmatch(r"pillow==\d+\.\d+\.\d+", lines[0])
    assert lines[1:] and all(re.fullmatch(r"--hash=sha256:[0-9a-f]{64}", x) for x in lines[1:])
    assert "pillow-requirements.txt" in (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert ab.main(["pillow-requirements"]) == 0
    v = yaml.safe_load(WF.read_text(encoding="utf-8"))["jobs"]["verdict"]["steps"]
    step = next(s for s in v if "pillow-requirements" in str(s.get("run")))
    assert "--require-hashes" in step["run"] and "--only-binary :all:" in step["run"] and "|| echo" in step["run"]
    assert "pillow==" not in step["run"], "the version and hashes live in the requirements file only"


# ─── the minimum floor (CIRISHarness#83) ─────────────────────────────────────

def test_beyond_noise_reads_a_difference_against_the_minimum_as_well():
    assert ab.beyond_noise(0.001, 0.0) is True, "with no minimum, a floor of 0 flags any difference (as before)"
    assert ab.beyond_noise(0.001, 0.0, 0.0025) is False, "one changed digit on a settled screen"
    assert ab.beyond_noise(0.0025, 0.0, 0.0025) is False, "exactly the minimum is within it"
    assert ab.beyond_noise(0.0026, 0.0, 0.0025) is True
    assert ab.beyond_noise(0.03, 0.02, 0.0025) is False, "a measured floor above the minimum still decides"
    assert ab.beyond_noise(0.001, None, 0.0025) is False, "at or under the minimum, an unknown floor does not matter"
    assert ab.beyond_noise(0.01, None, 0.0025) is None
    assert (ab.floor_used(0.0, 0.0025), ab.floor_used(0.02, 0.0025), ab.floor_used(None, 0.0025),
            ab.floor_used(None, 0.0)) == ("minimum", "measured", "minimum", None)


def test_a_settled_screen_s_floor_of_0_does_not_flag_a_difference_under_the_minimum(tmp_path):
    # Both arms still (floor 0) and one pixel in four differs: 25%. The run spec's minimum (in the manifests) is 30%.
    extra = {"floor_minimum": 0.3, "floor_minimum_from": "spec", "data_seeded": ["clock"]}
    write_arm(tmp_path, "linux", "a", stills={"digit": "AAAA", "moved": "AAAA"},
              second={"digit": "AAAA", "moved": "AAAA"}, manifest_extra=extra)
    write_arm(tmp_path, "linux", "b", stills={"digit": "AAAB", "moved": "BBAA"},
              second={"digit": "AAAB", "moved": "BBAA"}, manifest_extra={**extra, "data_seeded": []})
    doc, m = moments_of(tmp_path)
    d, mv = m["digit"], m["moved"]
    assert (d["pixel_diff"], d["floor"], d["minimum"], d["floor_used"], d["beyond_noise"]) == (
        0.25, 0.0, 0.3, "minimum", False)
    assert (mv["pixel_diff"], mv["beyond_noise"], mv["floor_used"]) == (0.5, True, "minimum")
    noise = doc["platforms"]["linux"]["noise"]
    assert noise == {"minimum": 0.3, "from": "spec", "seeded": {"a": ["clock"], "b": []}}
    assert ab.noise_counts(doc) == {"identical": 0, "within": 1, "beyond": 1, "unknown": 0}
    text = ab.write(doc, tmp_path / "ab")[1].read_text(encoding="utf-8")
    assert "25.00% of pixels, within the minimum floor (30.00%)" in text
    assert "differs: 50.00% of pixels (noise floor 0.00%; the minimum floor 30.00% was used)" in text
    assert "Minimum floor 30.00% (spec)" in text and "arm A: clock; arm B: none declared" in text


def test_the_larger_minimum_is_used_when_the_arms_state_different_ones_and_0_turns_it_off(tmp_path):
    write_arm(tmp_path / "x", "linux", "a", stills={"digit": "AAAA"}, second={"digit": "AAAA"},
              manifest_extra={"floor_minimum": 0.0, "floor_minimum_from": "spec"})
    write_arm(tmp_path / "x", "linux", "b", stills={"digit": "AAAB"}, second={"digit": "AAAB"},
              manifest_extra={"floor_minimum": 0.3, "floor_minimum_from": "spec"})
    doc, m = moments_of(tmp_path / "x")
    assert doc["platforms"]["linux"]["noise"]["minimum"] == 0.3 and "arm b's, the larger" in \
        doc["platforms"]["linux"]["noise"]["from"]
    write_arm(tmp_path / "y", "linux", "a", stills={"digit": "AAAA"}, second={"digit": "AAAA"},
              manifest_extra={"floor_minimum": 0.0, "floor_minimum_from": "spec"})
    write_arm(tmp_path / "y", "linux", "b", stills={"digit": "AAAB"}, second={"digit": "AAAB"},
              manifest_extra={"floor_minimum": 0.0, "floor_minimum_from": "spec"})
    doc, m = moments_of(tmp_path / "y")
    assert (m["digit"]["beyond_noise"], m["digit"]["floor_used"]) == (True, "measured"), "minimum 0: as before"


def test_a_moment_whose_screen_had_not_settled_says_so(tmp_path):
    write_arm(tmp_path, "linux", "a", stills={"done": "AAAA"}, second={"done": "BBBB"})
    write_arm(tmp_path, "linux", "b", stills={"done": "AAAB"}, second={"done": "AAAB"})
    m = tmp_path / "capture" / "harness-capture-linux-a" / "stills" / "manifest.json"
    doc = json.loads(m.read_text(encoding="utf-8"))
    doc["stills"][0]["settle"] = {"settled": False, "waited_s": 3.0, "reads": 13, "why": "the screen still changed"}
    m.write_text(json.dumps(doc), encoding="utf-8")
    doc, moments = moments_of(tmp_path)
    assert moments["done"]["unsettled"] == ["a"] and moments["done"]["a"]["settled"] is False
    text = ab.write(doc, tmp_path / "ab")[1].read_text(encoding="utf-8")
    assert "(arm A: the screen had not settled when the still was taken)" in text
