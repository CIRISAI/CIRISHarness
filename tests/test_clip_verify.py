"""A clip that passes is watchable (CIRISHarness#38). From CIRISClient's first filming run on five platforms
(run 49129619161): the iOS clip was one frame, 0.07 s, for a 74 s window, and the manifest said `pass`; three desktop
recorders declined with the note "no ffmpeg on this runner", and the manifest said only that they declined.

So a clip is read by a probe (ffprobe, else the host's $HARNESS_FFMPEG, else ffmpeg) and compared with the window
the engine timed; the recorder's notes are carried; and a clip no probe read says `verified: false`. Fakes: the
recorder, the clock, `which`, and the probe's subprocess. The parsers are run over real output, captured once and
kept below as text. No test here runs a real ffmpeg or ffprobe, or reads a real clip."""

from __future__ import annotations

import json
import subprocess
from types import SimpleNamespace

import pytest

from ciris_harness import capture as cap

from test_clips import Recording, recorder

SPEC = {"devices": {"a": {"display_name": "Maya"}}}

#: Two lines a real ffmpeg (2026) wrote to stderr for `ffmpeg -i <clip> -map 0:v -f null -` over a device's clip: the
#: input's header line, and the last progress line.
REAL_DURATION = "  Duration: 00:00:11.62, start: 0.000000, bitrate: 5647 kb/s"
REAL_FRAMES = "frame=  418 fps=0.0 q=-0.0 Lsize=N/A time=00:00:11.61 bitrate=N/A speed=22.3x"

#: All of what ffmpeg 9.0 wrote to stderr for `ffmpeg -hide_banner -nostdin -i real.mp4 -map 0:v -f null -`, captured
#: on a Mac. The clip is a test pattern ffmpeg generated (11.6 s at 30 frames a second), not a device's recording.
FFMPEG_9_STDERR = """\
Input #0, mov,mp4,m4a,3gp,3g2,mj2, from 'real.mp4':
  Metadata:
    major_brand     : isom
    minor_version   : 512
    compatible_brands: isomiso2avc1mp41
    encoder         : Lavf63.1.100
  Duration: 00:00:11.60, start: 0.000000, bitrate: 40 kb/s
  Stream #0:0[0x1](und): Video: h264 (High) (avc1 / 0x31637661), yuv420p(progressive), 320x240 [SAR 1:1 DAR 4:3], \
37 kb/s, 30 fps, 30 tbr, 15360 tbn (default)
    Metadata:
      handler_name    : VideoHandler
      encoder         : Lavc63.1.100 libx264
Stream mapping:
  Stream #0:0 -> #0:0 (h264 (native) -> wrapped_avframe (native))
Output #0, null, to 'pipe:':
  Metadata:
    major_brand     : isom
    minor_version   : 512
    compatible_brands: isomiso2avc1mp41
    encoder         : Lavf63.1.100
  Stream #0:0(und): Video: wrapped_avframe, yuv420p(progressive), 320x240 [SAR 1:1 DAR 4:3], q=2-31, 200 kb/s, \
30 fps, 30 tbn (default)
    Metadata:
      encoder         : Lavc63.1.100 wrapped_avframe
      handler_name    : VideoHandler
[out#0/null @ 0x600000e74840] video:144KiB audio:0KiB subtitle:0KiB other streams:0KiB global headers:0KiB \
muxing overhead: unknown
frame=  348 fps=0.0 q=-0.0 Lsize=N/A time=00:00:11.60 bitrate=N/A speed=1.22e+03x elapsed=0:00:00.00    \n"""
#: The same command over a file that is not a video (11 bytes of text named junk.mp4): exit 183.
FFMPEG_9_NOT_A_VIDEO = """\
[in#0 @ 0x144608700] Format mov,mp4,m4a,3gp,3g2,mj2 detected only with low score of 1, misdetection possible!
[in#0 @ 0x144608700] moov atom not found
[in#0 @ 0x1446085d0] Error opening input: Invalid data found when processing input
Error opening input file junk.mp4.
Error opening input files: Invalid data found when processing input
"""
#: What ffprobe 9.1 wrote to stdout for the probe's arguments over the same test pattern, and over a two-frame clip.
FFPROBE_9_STDOUT = "nb_read_frames=348\nduration=11.600000\n"
FFPROBE_9_TWO_FRAMES = "nb_read_frames=2\nduration=0.066667\n"


def probed(duration_s=None, frames=None, by="ffmpeg", answered=True, why=""):
    return lambda path: {"by": by, "answered": answered, "duration_s": duration_s, "frames": frames, "why": why}


def film(tmp_path, window_s, probe, part=None):
    """One clip over a window the test sets: the engine's clock is a fake, moved between start and stop."""
    clock = [100.0]
    k = cap.Clips(tmp_path / "clips", {"a": object()}, SPEC, limit_s=3600.0, part=part or recorder(), probe=probe)
    k.start(cap.Timeline(now=lambda: clock[0]))
    clock[0] += window_s
    doc = k.stop()
    return doc, doc["clips"][0]


# ─── the parsers ─────────────────────────────────────────────────────────────

def test_the_parser_reads_a_real_ffmpeg_s_duration_and_its_last_frame_line():
    assert cap.parse_ffmpeg(REAL_DURATION + "\n" + REAL_FRAMES + "\n") == (11.62, 418)
    assert cap.parse_ffmpeg(FFMPEG_9_STDERR) == (11.6, 348)
    assert cap.parse_ffmpeg(FFMPEG_9_NOT_A_VIDEO) == (None, None)
    assert cap.parse_ffprobe(FFPROBE_9_STDOUT) == (11.6, 348)
    assert cap.parse_ffprobe(FFPROBE_9_TWO_FRAMES) == (0.067, 2)
    # a longer clip's progress lines overwrite each other with a carriage return, and the last one counts (the
    # first progress line here is written by hand; the two real lines are around it)
    stderr = (f"Input #0, mov,mp4,m4a,3gp,3g2,mj2, from 'a.mp4':\n{REAL_DURATION}\n"
              "frame=  195 fps=0.0 q=-0.0 size=N/A time=00:00:05.41 bitrate=N/A speed=10.8x    \r" + REAL_FRAMES + "\n")
    assert cap.parse_ffmpeg(stderr) == (11.62, 418)


@pytest.mark.parametrize("stderr, want", [
    ("Duration: 00:00:11.62, start: 0\nframe=418 fps=30", (11.62, 418)),           # no padding
    ("  Duration:   01:02:03.5, start: 0\nframe=     7 fps=0.0", (3723.5, 7)),      # wide padding, hours
    ("  Duration: 00:00:00.07, start: 0.000000\nframe=    1 fps=0.0 q=-0.0", (0.07, 1)),   # the one-frame clip
    ("  Duration: N/A, start: 0.000000, bitrate: N/A\nframe=   12 fps=0.0", (None, 12)),
    (REAL_DURATION + "\nStream map '0:v' matches no streams.\n", (11.62, None)),
    ("a.mp4: Invalid data found when processing input\n", (None, None)),
    ("", (None, None)),
])
def test_the_ffmpeg_parser_takes_any_spacing_and_says_none_for_what_is_not_there(stderr, want):
    assert cap.parse_ffmpeg(stderr) == want


@pytest.mark.parametrize("stdout, want", [
    ("nb_read_frames=418\nduration=11.620000\n", (11.62, 418)),
    ("duration=11.620000\nnb_read_frames=418\n", (11.62, 418)),
    ("nb_read_frames=N/A\nduration=11.620000\n", (11.62, None)),
    ("nb_read_frames=1\nduration=N/A\n", (None, 1)),
    ("", (None, None)),
])
def test_the_ffprobe_parser_reads_its_key_value_lines(stdout, want):
    assert cap.parse_ffprobe(stdout) == want


# ─── which probe ─────────────────────────────────────────────────────────────

def which_of(have):
    return lambda name: have.get(name)


@pytest.mark.parametrize("have, env, want", [
    ({"ffprobe": "/usr/bin/ffprobe", "ffmpeg": "/usr/bin/ffmpeg", "/opt/ffmpeg": "/opt/ffmpeg"},
     {"HARNESS_FFMPEG": "/opt/ffmpeg"}, ("ffprobe", "/usr/bin/ffprobe", "")),
    ({"ffmpeg": "/usr/bin/ffmpeg", "/opt/ffmpeg": "/opt/ffmpeg"}, {"HARNESS_FFMPEG": "/opt/ffmpeg"},
     ("ffmpeg", "/opt/ffmpeg", "")),
    ({"ffmpeg": "/usr/bin/ffmpeg"}, {}, ("ffmpeg", "/usr/bin/ffmpeg", "")),
    ({}, {}, (None, None, "")),
    # the consumer's own variable is not read: it exports HARNESS_FFMPEG
    ({"/opt/ffmpeg": "/opt/ffmpeg"}, {"CIRIS_FFMPEG": "/opt/ffmpeg"}, (None, None, "")),
])
def test_the_probe_is_ffprobe_then_the_host_s_ffmpeg_then_ffmpeg_on_the_path(have, env, want):
    assert cap.find_probe(env, which_of(have)) == want


def test_a_host_ffmpeg_that_cannot_be_run_is_said_and_never_silently_dropped():
    kind, exe, note = cap.find_probe({"HARNESS_FFMPEG": "/gone/ffmpeg"}, which_of({"ffmpeg": "/usr/bin/ffmpeg"}))
    assert (kind, exe) == ("ffmpeg", "/usr/bin/ffmpeg") and "$HARNESS_FFMPEG names '/gone/ffmpeg'" in note
    got = cap.probe_clip("a.mp4", env={"HARNESS_FFMPEG": "/gone/ffmpeg"}, which=which_of({}))
    assert got["by"] is None and got["answered"] is False
    assert got["why"].startswith(cap.NO_PROBE) and "/gone/ffmpeg" in got["why"]


def test_the_probe_runs_ffmpeg_over_the_clip_s_video_and_reads_its_stderr():
    seen = []

    def run(argv, **kw):
        seen.append((argv, kw))
        return SimpleNamespace(stdout="", stderr=REAL_DURATION + "\n" + REAL_FRAMES + "\n", returncode=0)
    got = cap.probe_clip("clips/a.mp4", env={"HARNESS_FFMPEG": "/opt/ffmpeg"}, which=which_of({"/opt/ffmpeg": "/opt/ffmpeg"}),
                         run=run)
    assert got == {"by": "ffmpeg", "answered": True, "duration_s": 11.62, "frames": 418, "why": ""}
    argv, kw = seen[0]
    assert argv[0] == "/opt/ffmpeg" and argv[-7:] == ["-i", "clips/a.mp4", "-map", "0:v", "-f", "null", "-"]
    assert kw["timeout"] == cap.PROBE_TIMEOUT_S and "shell" not in kw


def test_the_probe_runs_ffprobe_when_it_is_there_and_reads_its_stdout():
    def run(argv, **kw):
        assert argv[0] == "/usr/bin/ffprobe" and "-count_frames" in argv and argv[-1] == "a.mp4"
        return SimpleNamespace(stdout=FFPROBE_9_STDOUT, stderr="", returncode=0)
    got = cap.probe_clip("a.mp4", env={}, which=which_of({"ffprobe": "/usr/bin/ffprobe"}), run=run)
    assert (got["by"], got["duration_s"], got["frames"]) == ("ffprobe", 11.6, 348)


@pytest.mark.parametrize("boom, want", [
    (subprocess.TimeoutExpired("ffmpeg", 120), "ffmpeg did not answer (TimeoutExpired"),
    (OSError("Exec format error"), "ffmpeg did not answer (OSError: Exec format error)"),
])
def test_a_probe_that_cannot_run_or_does_not_finish_has_not_answered(boom, want):
    def run(argv, **kw):
        raise boom
    got = cap.probe_clip("a.mp4", env={}, which=which_of({"ffmpeg": "/usr/bin/ffmpeg"}), run=run)
    assert got["answered"] is False and got["by"] == "ffmpeg" and want in got["why"]


def test_a_probe_that_gives_no_frame_count_says_its_exit_and_last_line():
    def run(argv, **kw):
        return SimpleNamespace(stdout="", stderr=FFMPEG_9_NOT_A_VIDEO + "\n", returncode=183)
    got = cap.probe_clip("junk.mp4", env={}, which=which_of({"ffmpeg": "/usr/bin/ffmpeg"}), run=run)
    assert got["answered"] is True and (got["duration_s"], got["frames"]) == (None, None)
    assert got["why"] == ("ffmpeg gave no frame count (exit 183: Error opening input files: Invalid data found when "
                          "processing input)")
    got = cap.probe_clip("a.mp4", env={}, which=which_of({"ffmpeg": "/usr/bin/ffmpeg"}),
                         run=lambda argv, **kw: SimpleNamespace(stdout="", stderr="one\rtwo\r\n\n", returncode=1))
    assert got["why"] == "ffmpeg gave no frame count (exit 1: two)", "a carriage return ends a line too"


# ─── the rule ────────────────────────────────────────────────────────────────

def test_the_one_frame_clip_of_the_filming_run_is_an_error_that_says_both_numbers(tmp_path):
    doc, row = film(tmp_path, 74.06, probed(duration_s=0.07, frames=1))
    assert doc["status"] == "error" and row["status"] == "error" and row["verified"] is False
    assert "1 frame(s)" in row["why"] and "0.07 s" in row["why"] and "window of 74.06 s" in row["why"]
    assert cap.CLIP_LIKELY_CAUSE in row["why"] and "a frame only when the display changes" in row["why"]
    assert (row["window_s"], row["clip_duration_s"], row["frames"], row["verified_by"]) == (74.06, 0.07, 1, "ffmpeg")
    assert row["file"] == "a.mp4", "the clip is kept, to be looked at"
    leg = cap.clips_row(tmp_path / "clips" / "manifest.json", "pass")
    assert leg["verdict"] == "error" and "0 of 1 clip(s); a: error (the clip has 1 frame(s)" in leg["detail"]


@pytest.mark.parametrize("window_s, duration_s, frames, status, why", [
    (74.0, 11.62, 418, "error", "the clip lasts 11.62 s by its own timeline (418 frames), for a recording window "
                                "of 74 s: less than 20% of it"),
    (74.0, 14.7, 418, "error", "less than 20% of it"),              # 19.9%
    (74.0, 14.8, 418, "pass", ""),                                   # 20%: at the line, and it holds
    (74.0, 20.0, 400, "pass", ""),                                   # a still tail was dropped: shorter is not wrong
    (9.9, 0.5, 12, "pass", ""),                                      # a window under 10 s is not compared
    (10.0, 1.9, 12, "error", "for a recording window of 10 s"),
    (4.8, 4.7, 5, "pass", ""),                                       # five frames is footage
    (4.8, 4.7, 4, "error", "the clip has 4 frame(s) and lasts 4.7 s"),
    (4.8, None, 0, "error", "the clip has 0 frame(s) and lasts an unknown time"),
    (74.0, None, 400, "pass", ""),                                   # no duration to compare: the frames are enough
])
def test_fewer_than_five_frames_or_under_a_fifth_of_a_long_window_is_an_error(tmp_path, window_s, duration_s, frames,
                                                                             status, why):
    doc, row = film(tmp_path, window_s, probed(duration_s=duration_s, frames=frames))
    assert row["status"] == status and why in row["why"]
    assert row["verified"] is (status == "pass") and row["window_s"] == window_s
    if status == "error":
        assert cap.CLIP_LIKELY_CAUSE in row["why"] and row["verified_why"] == row["why"]


def test_a_verified_clip_says_who_read_it_and_keeps_the_engine_s_window(tmp_path):
    doc, row = film(tmp_path, 74.0, probed(duration_s=41.2, frames=1483, by="ffprobe"))
    assert (doc["status"], row["verified"], row["verified_by"], row["verified_why"]) == ("pass", True, "ffprobe", "")
    assert (row["window_s"], row["clip_duration_s"], row["frames"]) == (74.0, 41.2, 1483)
    assert (row["duration_s"], row["duration_from"]) == (41.2, "ffprobe")
    m = json.loads((tmp_path / "clips" / "manifest.json").read_text(encoding="utf-8"))
    assert m["clips"][0]["verified"] is True
    leg = cap.clips_row(tmp_path / "clips" / "manifest.json", "pass")
    assert leg["detail"] == "1 of 1 clip(s), verified by ffprobe" and leg["verified"] == 1


def test_with_no_probe_the_clip_keeps_its_status_and_says_it_was_not_verified(tmp_path):
    for probe in (None, lambda p: cap.probe_clip(p, env={}, which=lambda n: None)):
        doc, row = film(tmp_path, 74.06, probe)
        assert doc["status"] == "pass" and row["status"] == "pass" and row["why"] == ""
        assert (row["verified"], row["verified_by"], row["verified_why"]) == (
            False, None, "no ffprobe or ffmpeg on this runner")
        assert (row["window_s"], row["clip_duration_s"], row["frames"]) == (74.06, None, None)
        assert (row["duration_s"], row["duration_from"]) == (74.06, "engine clock")
    leg = cap.clips_row(tmp_path / "clips" / "manifest.json", "pass")
    assert leg["verdict"] == "pass" and leg["verified"] == 0
    assert leg["detail"] == "1 of 1 clip(s), not verified (no ffprobe or ffmpeg on this runner)"


def test_the_default_probe_is_the_runner_s_own(tmp_path):
    """The engine is not handed a probe on a leg: it looks for one itself. On this machine (conftest) there is none."""
    k = cap.Clips(tmp_path / "clips", {"a": object()}, SPEC, part=recorder())
    assert k.probe is cap.probe_clip
    k.start(cap.Timeline())
    assert k.stop()["clips"][0]["verified_why"] == cap.NO_PROBE


@pytest.mark.parametrize("probe, status, verified_why", [
    (probed(answered=False, why="ffmpeg did not answer (TimeoutExpired: 120 s)"), "pass",
     "ffmpeg did not answer (TimeoutExpired: 120 s)"),
    (probed(duration_s=41.2, why="ffmpeg gave no frame count (exit 1: no decoder)"), "pass",
     "ffmpeg gave no frame count (exit 1: no decoder)"),
    (probed(why="ffmpeg gave no frame count (exit 183: Invalid data found when processing input)"), "error",
     "ffmpeg could not read the clip (ffmpeg gave no frame count (exit 183: Invalid data found when processing "
     "input)), recorded over a window of 74 s; the file is likely incomplete"),
])
def test_a_probe_that_did_not_answer_leaves_the_status_and_one_that_cannot_read_the_file_is_an_error(
        tmp_path, probe, status, verified_why):
    doc, row = film(tmp_path, 74.0, probe)
    assert row["status"] == status and row["verified"] is False and verified_why in row["verified_why"]
    assert (row["why"] != "") is (status == "error")


def test_a_probe_that_raises_never_costs_the_manifest(tmp_path):
    def broken(path):
        raise ValueError("embedded null byte")
    doc, row = film(tmp_path, 74.0, broken)
    assert (doc["status"], row["status"], row["verified"], row["verified_by"]) == ("pass", "pass", False, None)
    assert row["verified_why"] == "the probe raised ValueError: embedded null byte"
    assert (tmp_path / "clips" / "manifest.json").is_file() and row["sha256"]


def test_the_leg_s_row_counts_the_clips_no_probe_read(tmp_path):
    rows = [{"device": "a", "status": "pass", "verified": True, "verified_by": "ffmpeg"},
            {"device": "b", "status": "pass", "verified": False, "verified_why": "ffmpeg did not answer (x)"},
            {"device": "c", "status": "error", "why": "the recorder declined", "verified": False}]
    p = tmp_path / "manifest.json"
    p.write_text(json.dumps({"status": "error", "clips": rows}), encoding="utf-8")
    leg = cap.clips_row(p, "pass")
    assert leg["detail"] == ("2 of 3 clip(s), 1 not verified (ffmpeg did not answer (x)); "
                             "c: error (the recorder declined)")
    assert (leg["clips"], leg["verified"]) == (2, 1)
    # a manifest that says nothing of `verified` is not read as verified
    p.write_text(json.dumps({"status": "pass", "clips": [{"device": "a", "status": "pass"}]}), encoding="utf-8")
    assert cap.clips_row(p, "pass")["detail"] == "1 of 1 clip(s), not verified"


# ─── the recorder's notes ────────────────────────────────────────────────────

class Noted(Recording):
    def __init__(self, path, notes, **kw):
        super().__init__(path, **kw)
        self.notes = notes


def noted(notes, **kw):
    return lambda device, screen, path: Noted(path, notes, **kw)


def test_a_recorder_that_declines_says_why_in_the_manifest_and_on_the_leg(tmp_path):
    """The three desktop legs of the filming run: the reason was in the recorder's notes and nowhere else."""
    doc, row = film(tmp_path, 74.0, None, part=noted(["no ffmpeg on this runner"], ok=False, write=b""))
    assert row["status"] == "error" and row["notes"] == ["no ffmpeg on this runner"]
    assert row["why"] == "the recorder declined (stop returned false); the recorder says: no ffmpeg on this runner"
    leg = cap.clips_row(tmp_path / "clips" / "manifest.json", "pass")
    assert "a: error (the recorder declined (stop returned false); the recorder says: no ffmpeg on this runner)" \
        in leg["detail"]


def test_the_notes_follow_every_error_and_sit_in_notes_on_a_pass(tmp_path):
    _, row = film(tmp_path / "1", 74.0, None, part=noted(["adb lost the device", "retried once"], stop_raises=True))
    assert row["why"] == ("the recorder did not stop: OSError: adb went away; the recorder says: adb lost the device; "
                          "retried once")
    _, row = film(tmp_path / "2", 74.0, None, part=noted(["the file was never opened"], write=b""))
    assert "no clip was written at" in row["why"] and row["why"].endswith(
        "; the recorder says: the file was never opened")
    _, row = film(tmp_path / "3", 74.06, probed(duration_s=0.07, frames=1), part=noted(["recording began 2.1 s late"]))
    assert row["status"] == "error" and row["why"].endswith("; the recorder says: recording began 2.1 s late")
    doc, row = film(tmp_path / "4", 74.0, probed(duration_s=70.0, frames=2100),
                    part=noted(["recording began 2.1 s late"]))
    assert (row["status"], row["why"], row["notes"]) == ("pass", "", ["recording began 2.1 s late"])
    leg = cap.clips_row(tmp_path / "4" / "clips" / "manifest.json", "pass")
    assert leg["detail"] == "1 of 1 clip(s), verified by ffmpeg; a: the recorder says: recording began 2.1 s late"


class Raises:
    def __init__(self, path):
        self.path = path

    @property
    def notes(self):
        raise RuntimeError("the recorder's own bug")

    def stop(self):
        self.path.write_bytes(b"clip")
        return True


@pytest.mark.parametrize("notes, want", [
    ("no ffmpeg on this runner", []),                      # a string is not a list of strings
    (None, []), (7, []), ({"why": "x"}, []), (("a", "b"), []),
    ([1, None, "kept", b"bytes", ["nested"], "  "], ["kept"]),
    (["two\nlines\tand a \x00 control"], ["two lines and a control"]),
    (["x" * 5000], ["x" * cap.NOTE_MAX_CHARS]),
    ([f"note {i}" for i in range(50)], [f"note {i}" for i in range(cap.NOTES_MAX)]),
])
def test_a_strange_notes_never_costs_a_clip_and_is_capped(tmp_path, notes, want):
    assert cap.recorder_notes(SimpleNamespace(notes=notes)) == want
    doc, row = film(tmp_path, 74.0, None, part=noted(notes))
    assert (doc["status"], row["notes"]) == ("pass", want)
    json.dumps(doc)


def test_a_notes_attribute_that_raises_or_is_missing_is_no_notes(tmp_path):
    assert cap.recorder_notes(object()) == [] and cap.recorder_notes(Raises(tmp_path / "x")) == []
    doc, row = film(tmp_path, 74.0, None, part=lambda d, s, path: Raises(tmp_path / "clips" / "a.mp4"))
    assert (doc["status"], row["notes"]) == ("pass", [])


def test_the_notes_in_a_why_are_capped(tmp_path):
    many = ["y" * cap.NOTE_MAX_CHARS] * cap.NOTES_MAX
    _, row = film(tmp_path, 74.0, None, part=noted(many, ok=False))
    said = row["why"].split("; the recorder says: ", 1)[1]
    assert len(said) == cap.NOTES_WHY_MAX_CHARS + len(" ...") and said.endswith(" ...")
    assert row["notes"] == many, "the manifest's `notes` keeps each note whole, up to its own cap"


# ─── the contact sheet ───────────────────────────────────────────────────────

def test_the_contact_sheet_says_whether_each_clip_was_verified(tmp_path):
    d = tmp_path / "capture"
    (d / "clips").mkdir(parents=True)
    (d / "clips" / "manifest.json").write_text(json.dumps({"status": "pass", "clips": [
        {"device": "a", "file": "a.mp4", "duration_s": 41.2, "duration_from": "ffmpeg", "status": "pass", "why": "",
         "window_s": 74.0, "frames": 1483, "verified": True, "verified_by": "ffmpeg",
         "notes": ["recording began <2 s> late"]},
        {"device": "b", "file": "b.mp4", "duration_s": 74.0, "duration_from": "engine clock", "status": "pass",
         "why": "", "window_s": 74.0, "verified": False, "verified_why": cap.NO_PROBE}]}), encoding="utf-8")
    text = cap.contact_sheet(d).read_text(encoding="utf-8")
    assert "1483 frames, by ffmpeg; window 74.0 s" in text
    assert "not verified: no ffprobe or ffmpeg on this runner; window 74.0 s" in text
    assert "recording began &lt;2 s&gt; late" in text
