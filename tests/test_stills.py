"""H20 in the engine: the camera takes each named moment once, through the Screen's own screenshot or the host's
`still` part, and names what it could not take (unimplemented: no seam; error: declined, no file, never ran).

The noise floor (CIRISHarness#28): each still in several frames, the share by which a later frame differs from it,
masks left out of every figure, and the host's `quiet` part around the frames. Fakes: the Screen, the image library
(test_ab.FakePil, which answers the calls Pillow does), the host's parts and the sleep between frames."""

from __future__ import annotations

import hashlib
import json
import re
from types import SimpleNamespace

import pytest

from ciris_harness import harness_ports as ports
from ciris_harness import stills

from test_ab import FakePil, png


class Shooter:
    def __init__(self, ok=True, write=True):
        self.ok, self.write, self.paths = ok, write, []

    def screenshot(self, path):
        self.paths.append(path)
        if self.write:
            open(path, "wb").write(b"png:" + path.encode("utf-8"))
        return self.ok


class NoCamera:
    pass


class Frames:
    """A Screen whose successive screenshots are the given contents (the last one repeats): a screen that moves."""

    def __init__(self, *contents, fail_at=None, log=None):
        self.contents, self.fail_at, self.n, self.log = contents, fail_at, 0, log if log is not None else []

    def screenshot(self, path):
        self.n += 1
        self.log.append(f"shot {self.n}")
        if self.n == self.fail_at:
            raise ConnectionError("gone")
        open(path, "wb").write(png(self.contents[min(self.n, len(self.contents)) - 1]))
        return True


def one(tmp_path, screen, **kw):
    """One still of device x after step 1, through `screen`; the manifest entry."""
    kw.setdefault("lib", FakePil.lib)
    kw.setdefault("sleep", lambda s: None)
    cam = stills.Camera(tmp_path, [stills.Moment("s", "x", 1, mask=kw.pop("mask", ()))], {"x": screen}, default="x",
                        **kw)
    cam.after_step(step(1))
    return cam.taken[0]


def step(n, device=None):
    return SimpleNamespace(n=n, device=device)


@pytest.fixture(autouse=True)
def clean_host():
    ports.reset()
    yield
    ports.reset()


def test_moments_are_taken_after_their_step_and_at_the_end(tmp_path):
    cam = stills.Camera(tmp_path, [stills.Moment("a", "x", 2), stills.Moment("z", "x", "end", "last")],
                        {"x": Shooter()}, default="x", display_names={"x": "Maya"}, interval_s=0)
    for n in (1, 2, 3):
        cam.after_step(step(n))
    taken = cam.finish()
    assert [(t["name"], t["step"], t["status"]) for t in taken] == [("a", 2, "pass"), ("z", 3, "pass")]
    png = tmp_path / "a" / "x.png"
    assert taken[0]["sha256"] == hashlib.sha256(png.read_bytes()).hexdigest() and taken[0]["display_name"] == "Maya"
    m = json.loads(cam.write_manifest("f" * 64, "run").read_text(encoding="utf-8"))
    assert (m["status"], m["record_sha256"], len(m["stills"])) == ("pass", "f" * 64, 2)


def test_a_dial_takes_each_device_by_its_own_screen(tmp_path):
    a, b = Shooter(), Shooter()
    cam = stills.Camera(tmp_path, [stills.Moment("s", "a", 1), stills.Moment("s", "b", 2)], {"a": a, "b": b},
                        interval_s=0)
    cam.after_step(step(1, "a"))
    cam.after_step(step(2, "b"))
    cam.after_step(step(1, "b"))
    assert [p.rsplit("/", 1)[1] for p in a.paths] == ["a.png", "a.frame2.png"], "the still and its second frame"
    assert len(b.paths) == 2 and {t["device"] for t in cam.finish()} == {"a", "b"}


def test_a_host_still_part_takes_a_screen_without_a_screenshot(tmp_path):
    def still(device, screen, path):
        open(path, "wb").write(b"adb screencap")
        return True
    ports.register("h", still=still)
    cam = stills.Camera(tmp_path, [stills.Moment("s", "x", 1)], {"x": NoCamera()}, default="x", interval_s=0)
    cam.after_step(step(1))
    assert cam.taken[0]["status"] == "pass" and len(cam.taken[0]["frames"]) == 1, "the later frame through it too"


@pytest.mark.parametrize("screens, want_status, want_why", [
    ({"x": NoCamera()}, "unimplemented", "registers no `still` part (mobile capture comes with the platform lift"),
    ({}, "unimplemented", "device x is not driven by this process"),
    ({"x": Shooter(ok=False)}, "error", "the device's Screen.screenshot declined"),
    ({"x": Shooter(write=False)}, "error", "answered, and no file was written"),
])
def test_what_could_not_be_taken_is_named(tmp_path, screens, want_status, want_why):
    ports.register("bare")
    cam = stills.Camera(tmp_path, [stills.Moment("s", "x", 1)], screens, default="x")
    cam.after_step(step(1))
    t = cam.taken[0]
    assert (t["status"], t["sha256"], t["path"]) == (want_status, None, None) and want_why in t["why"]
    assert json.loads(cam.write_manifest().read_text(encoding="utf-8"))["status"] == want_status


def test_a_moment_whose_step_never_ran_is_an_error(tmp_path):
    cam = stills.Camera(tmp_path, [stills.Moment("s", "x", 9), stills.Moment("e", "y")], {"x": Shooter()},
                        default="x")
    cam.after_step(step(1))
    by = {t["name"]: t for t in cam.finish()}
    assert by["s"]["why"] == "step 9 never ran on device x" and by["e"]["why"] == "device y ran no step"


def test_a_screenshot_that_raises_is_an_error_not_a_crash(tmp_path):
    class Boom:
        def screenshot(self, path):
            raise ConnectionError("gone")
    cam = stills.Camera(tmp_path, [stills.Moment("s", "x", 1)], {"x": Boom()}, default="x")
    cam.after_step(step(1))
    assert cam.taken[0]["why"] == "ConnectionError: gone"


def test_moments_come_from_the_spec_and_sit_beside_the_record(tmp_path):
    spec = {"stills": [{"name": "a", "device": "m", "after": 3, "caption": "c"}, {"name": "b", "device": "m"}]}
    assert stills.moments(spec) == [stills.Moment("a", "m", 3, "c"), stills.Moment("b", "m", "end", "")]
    assert stills.stills_dir(tmp_path / "run.json") == tmp_path / "run.stills"


# ─── the noise floor ─────────────────────────────────────────────────────────

def test_each_still_is_taken_twice_and_a_screen_that_is_still_has_a_floor_of_zero(tmp_path):
    slept = []
    t = one(tmp_path, Frames("AAAA"), sleep=slept.append, lib=())
    assert slept == [0.4], "one interval, the default, between the still and its second frame"
    f = tmp_path / "s" / "x.frame2.png"
    assert t["frames"] == [{"path": "s/x.frame2.png", "sha256": hashlib.sha256(f.read_bytes()).hexdigest()}]
    assert t["frames"][0]["sha256"] == t["sha256"] and t["path"] == "s/x.png"
    assert (t["floor"], t["floor_why"]) == (0.0, ""), "equal hashes need no image library"


def test_a_screen_that_moves_has_the_share_of_pixels_that_moved_as_its_floor(tmp_path):
    t = one(tmp_path / "with", Frames("AAAA", "AAAB"))
    assert (t["floor"], t["floor_why"], t["status"]) == (0.25, "", "pass")
    t = one(tmp_path / "without", Frames("AAAA", "AAAB"), lib=())
    assert t["floor"] is None and t["status"] == "pass" and len(t["frames"]) == 1
    assert "no image library (Pillow) could be imported where the still was taken" in t["floor_why"]
    assert stills.floor_of(t, tmp_path / "without", FakePil.lib) == (0.25, ""), "computed later, where one is"


def test_with_more_frames_the_floor_is_the_largest_difference_from_the_still(tmp_path):
    slept = []
    t = one(tmp_path, Frames("AAAA", "AAAB", "AABB"), frames=3, interval_s=0.1, sleep=slept.append)
    assert t["floor"] == 0.5 and [f["path"] for f in t["frames"]] == ["s/x.frame2.png", "s/x.frame3.png"]
    assert slept == [0.1, 0.1]


def test_one_frame_turns_the_floor_off_and_says_so(tmp_path):
    slept, screen = [], Frames("AAAA", "BBBB")
    t = one(tmp_path, screen, frames=1, sleep=slept.append)
    assert screen.n == 1 and not slept and t["frames"] == [] and t["floor"] is None
    assert t["floor_why"] == "one frame per still (stills_floor.frames: 1)" and t["status"] == "pass"
    assert not (tmp_path / "s" / "x.frame2.png").exists()


def test_a_later_frame_that_cannot_be_taken_leaves_the_still_and_no_floor(tmp_path):
    t = one(tmp_path, Frames("AAAA", "AAAB", "AAAC", fail_at=3), frames=3)
    assert (t["status"], t["frames"], t["floor"]) == ("pass", [], None), "a floor from fewer frames would read low"
    assert t["floor_why"] == "frame 3 was not taken: error (ConnectionError: gone)"
    assert sorted(p.name for p in (tmp_path / "s").iterdir()) == ["x.png"], "no frame the manifest does not list"


def test_a_still_that_was_not_taken_has_no_frames(tmp_path):
    t = one(tmp_path, Frames("AAAA", fail_at=1))
    assert (t["status"], t["frames"], t["floor"], t["floor_why"]) == ("error", [], None, "the still was not taken")


def test_a_manifest_from_before_there_were_frames_has_no_second_frame(tmp_path):
    old = {"name": "s", "device": "x", "path": "s/x.png", "sha256": "0" * 64, "status": "pass"}
    assert stills.floor_of(old, tmp_path, FakePil.lib) == (None, "no second frame")
    assert stills.floor_of({**old, "frames": []}, tmp_path, FakePil.lib) == (None, "no second frame")


def test_the_spec_sets_the_frames_and_the_interval():
    assert stills.floor_settings({}) == {"frames": 2, "interval_s": 0.4} == stills.floor_settings(None)
    assert stills.floor_settings({"stills_floor": {"frames": 1}}) == {"frames": 1, "interval_s": 0.4}
    assert stills.floor_settings({"stills_floor": {"interval_s": 1}}) == {"frames": 2, "interval_s": 1}


def test_a_share_too_small_for_two_decimals_is_not_printed_as_zero():
    assert stills.percent(0.183) == "18.30%" and stills.percent(0.0) == "0.00%" and stills.percent(1) == "100.00%"
    assert stills.percent(0.00005) == "0.01%" and stills.percent(0.00004) == "<0.01%", "a caret on a phone's screen"


# ─── masks ───────────────────────────────────────────────────────────────────

LAST = {"x": 0.75, "y": 0, "w": 0.25, "h": 1, "why": "the caret"}


def test_a_mask_is_left_out_of_the_floor_and_carried_in_the_manifest(tmp_path):
    t = one(tmp_path / "masked", Frames("AAAA", "AAAB"), mask=(LAST,))
    assert (t["floor"], t["mask"]) == (0.0, [LAST]), "the only pixel that moved is under the mask"
    t = one(tmp_path / "beside", Frames("AAAA", "ABAB"), mask=(LAST,))
    assert t["floor"] == round(1 / 3, 6), "one of the three compared pixels differs; the masked one is not counted"
    spec = {"stills": [{"name": "s", "device": "x", "mask": [LAST]}]}
    assert stills.moments(spec)[0].mask == (LAST,)


def test_masks_that_cover_the_whole_still_leave_no_figure_and_say_so(tmp_path):
    a, b = tmp_path / "a.png", tmp_path / "b.png"
    a.write_bytes(png("AAAA"))
    b.write_bytes(png("BBBB"))
    whole = [{"x": 0, "y": 0, "w": 0.5, "h": 1, "why": "left"}, {"x": 0.5, "y": 0, "w": 0.5, "h": 1, "why": "right"}]
    assert stills.pixel_difference(a, b, FakePil.lib, whole) == (None, "the masks cover the whole still")
    assert stills.pixel_difference(a, b, FakePil.lib, whole[:1]) == (1.0, "")
    assert stills.pixel_difference(a, b, (), whole[:1])[0] is None


def test_a_mask_s_pixels_are_rounded_outward_and_two_masks_over_one_pixel_count_it_once():
    m = [{"x": 0.1, "y": 0.2, "w": 0.3, "h": 0.05}]
    assert stills.mask_boxes(m, 10, 100) == [(1, 20, 4, 25)], "0.1 + 0.3 is 4 columns in, not 5"
    assert stills.mask_boxes(m, 15, 30) == [(1, 6, 6, 8)], "1.5 to 6.0 by 6.0 to 7.5: every pixel it touches"
    assert stills.mask_boxes([{"x": 0, "y": 0, "w": 1, "h": 1}], 7, 3) == [(0, 0, 7, 3)]
    assert stills.boxes_area([(0, 0, 4, 4), (2, 2, 6, 6)]) == 16 + 16 - 4
    assert stills.boxes_area([(0, 0, 4, 4), (0, 0, 4, 4)]) == 16 and stills.boxes_area([]) == 0


def test_the_masked_figure_on_real_pillow_when_it_is_installed(tmp_path):
    """The fake answers the calls Pillow does; this runs the same code on Pillow itself, where it is installed
    (CI does not install it, so there this test is skipped)."""
    image = pytest.importorskip("PIL.Image")
    a = image.new("RGB", (200, 100), "white")
    b = a.copy()
    for x in range(100, 104):                           # a caret: 4 x 20 of the 20,000 pixels
        for y in range(40, 60):
            b.putpixel((x, y), (0, 0, 0))
    a.save(tmp_path / "a.png")
    b.save(tmp_path / "b.png")
    diff = lambda mask=(): stills.pixel_difference(tmp_path / "a.png", tmp_path / "b.png", mask=mask)  # noqa: E731
    assert diff() == (0.004, "")
    assert diff([{"x": 0.5, "y": 0.4, "w": 0.02, "h": 0.2, "why": "the caret"}]) == (0.0, "")
    assert diff([{"x": 0.5, "y": 0.4, "w": 0.01, "h": 0.2, "why": "half of it"}]) == (round(40 / 19960, 6), "")
    assert diff([{"x": 0, "y": 0, "w": 1, "h": 1, "why": "all of it"}]) == (None, "the masks cover the whole still")


# ─── the host's `quiet` part ─────────────────────────────────────────────────

def test_quiet_is_called_before_the_frames_and_undone_after_them(tmp_path):
    log = []

    def quiet(device, screen):
        log.append(f"quiet {device}")
        return lambda: log.append("restore")
    screen = Frames("AAAA", log=log)
    ports.register("h", quiet=quiet)
    t = one(tmp_path, screen)
    assert log == ["quiet x", "shot 1", "shot 2", "restore"]
    assert (t["quiet"], t["quiet_why"], t["status"]) == ("applied", "", "pass")


def test_quiet_may_return_a_context_manager_or_nothing(tmp_path):
    import contextlib
    log = []

    @contextlib.contextmanager
    def quiet(device, screen):
        log.append("enter")
        yield
        log.append("exit")
    t = one(tmp_path / "cm", Frames("AAAA", log=log), quiet=quiet)
    assert log == ["enter", "shot 1", "shot 2", "exit"] and t["quiet"] == "applied"
    assert one(tmp_path / "none", Frames("AAAA"), quiet=lambda d, s: None)["quiet"] == "applied"


def test_without_the_part_nothing_happens_and_the_manifest_says_absent(tmp_path):
    ports.register("bare")
    t = one(tmp_path, Frames("AAAA"))
    assert (t["quiet"], t["quiet_why"], t["status"]) == ("absent", "", "pass")


@pytest.mark.parametrize("quiet, want", [
    (lambda d, s: (_ for _ in ()).throw(RuntimeError("no test hooks in this build")),
     "RuntimeError: no test hooks in this build"),
    (lambda d, s: (lambda: (_ for _ in ()).throw(OSError("the app went away"))),
     "undoing it: OSError: the app went away"),
    (lambda d, s: 7, "returned 7, which is neither a callable, a context manager nor None; nothing was undone"),
])
def test_a_quiet_hook_that_breaks_never_costs_the_still(tmp_path, quiet, want):
    t = one(tmp_path, Frames("AAAA", "AAAB"), quiet=quiet)
    assert (t["status"], t["quiet"]) == ("pass", "error") and want in t["quiet_why"]
    assert t["floor"] == 0.25 and (tmp_path / "s" / "x.png").is_file(), "the frames are taken all the same"


def test_quiet_is_not_called_for_a_device_this_process_does_not_drive(tmp_path):
    called = []
    cam = stills.Camera(tmp_path, [stills.Moment("s", "x", 1)], {}, default="x",
                        quiet=lambda d, s: called.append(d))
    cam.after_step(step(1))
    t = cam.taken[0]
    assert not called and (t["quiet"], t["status"]) == ("not called", "unimplemented")
    assert t["quiet_why"] == "device x is not driven by this process"


def test_an_unknown_host_part_is_still_refused_and_quiet_is_a_part():
    assert ports.register("h", quiet=lambda d, s: None).quiet is not None
    with pytest.raises(Exception, match=r"unknown part\(s\) \['quite'\]"):
        ports.register("h", quite=lambda d, s: None)


# ─── after the node's answer to an act (CIRISHarness#82) ─────────────────────

def _add_device(shorter: bool):
    """The phone's and the owner's steps of CIRISClient's add-a-device scene (run 50469585585), as two arms: arm B
    has one step fewer before each moment, so a step number lands on the other device's step there."""
    from ciris_harness import card_plan as cp
    rows = [("a", "press", "open", None, True)] + ([] if shorter else [("a", "press", "extra", None, True)]) + [
        ("b", "answer", None, "join", True),        # the resting answer, before the act
        ("b", "press", "send", None, False),
        ("b", "answer", None, "send", False),       # the write's own answer: the screen still says "asking"
        ("b", "answer", None, "join", True),        # kind=joined: the number and words are drawn
        ("a", "poll", "device_poll", None, False),
        ("a", "answer", None, "requests", True),    # phase=held, long before the approval
        ("a", "confirm", "device_approve", None, False),
        ("a", "answer", None, "requests", True),    # phase=confirmed
        ("b", "press", "you_next", None, True)]
    return [cp.Step(n, "CSD-093" if d == "b" else "CSD-094", k, f"{k} {i or m}", inst=i, member=m, settle=st,
                    device=d) for n, (d, k, i, m, st) in enumerate(rows, 1)]


ANSWERED = [stills.Moment("phone_match", "b", {"act": "CSD-093.send", "answered": True, "answer": "join"}),
            stills.Moment("phone_answered", "b", {"act": "CSD-093.send", "answered": True}),
            stills.Moment("owner_approved", "a", {"act": "CSD-094.device_approve", "answered": True})]


def test_a_still_after_the_nodes_answer_lands_on_the_same_moment_in_both_arms(tmp_path):
    for arm, shorter in (("A", False), ("B", True)):
        steps = _add_device(shorter)
        cam = stills.Camera(tmp_path / arm, ANSWERED, {"a": Shooter(), "b": Shooter()}, frames=1)
        for s in steps:
            cam.after_step(s)
        by = {e["name"]: e for e in cam.finish()}
        assert {e["status"] for e in by.values()} == {"pass"}, by
        at = {name: next(s for s in steps if s.n == e["step"]) for name, e in by.items()}
        assert (at["phone_match"].member, at["phone_match"].settle, at["phone_match"].device) == ("join", True, "b")
        assert at["phone_answered"].n == at["phone_match"].n, "the write's own answer does not settle: not it"
        assert at["owner_approved"].n == steps[-2].n, "the answer after the confirm, not the one before it"
        assert by["phone_match"]["after"] == ANSWERED[0].after, "the manifest says how the moment was named"
        for m in ANSWERED:
            assert stills.answered_step(m.after, [s for s in steps if s.device == m.device]) == (by[m.name]["step"],
                                                                                                "")


def test_an_answer_that_never_comes_is_an_error_naming_it(tmp_path):
    steps = _add_device(False)
    wanted = [stills.Moment("x", "a", {"act": "CSD-094.device_approve", "answered": True, "answer": "join"}),
              stills.Moment("y", "b", {"act": "CSD-093.approve", "answered": True})]
    cam = stills.Camera(tmp_path, wanted, {"a": Shooter(), "b": Shooter()}, frames=1)
    for s in steps:
        cam.after_step(s)
    by = {e["name"]: e for e in cam.finish()}
    assert by["x"]["why"] == ("the node's settled answer to join after act CSD-094.device_approve never ran on "
                              "device a")
    assert by["y"]["why"] == "no step on act CSD-093.approve ran on device b"
    spec = {"stills": [{"name": m.name, "device": m.device, "after": m.after} for m in wanted + ANSWERED]}
    assert stills.plan_problems(spec, steps) == [
        "still x: no settled answer to join follows act CSD-094.device_approve (step 9); the answers after it: "
        "10 requests in device a's plan",
        "still y: no step on act CSD-093.approve in device b's plan"]


def test_the_answered_form_is_validated_by_name():
    from ciris_harness import run_spec as rs
    base = {"harness_run": 1, "scene": "s", "devices": {"b": {}}, "beats": [{"name": "x", "wait": 1}]}

    def still(after):
        return {**base, "stills": [{"name": "m", "device": "b", "after": after}]}
    rs.validate(still({"act": "CSD-093.send", "answered": True, "answer": "join"}))
    rs.validate(still({"act": "send", "answered": True}))
    for after, want in [({"act": "CSD-093.send"}, "after.answered is `true`"),
                        ({"act": "CSD-093.send", "answered": "yes"}, "after.answered is `true`"),
                        ({"answered": True}, "after.act is an act"),
                        ({"act": "Send!", "answered": True}, "after.act is an act"),
                        ({"act": "send", "answered": True, "answer": "Join"}, "after.answer is the member answered"),
                        ({"act": "send", "answered": True, "settle": True}, "not ['settle']")]:
        with pytest.raises(rs.SpecError, match=re.escape(want)):
            rs.validate(still(after))

# ─── masks by test tag, the minimum floor and seeded data (CIRISHarness#83) ──

def real_png(width, height):
    """The bytes of a PNG header with this size (enough for stills.png_size)."""
    return (b"\x89PNG\r\n\x1a\n" + (13).to_bytes(4, "big") + b"IHDR" + width.to_bytes(4, "big")
            + height.to_bytes(4, "big") + b"\x08\x06\x00\x00\x00")


class Tree:
    """A Screen that draws `elements` (test_tag, x, y, width, height in pixels, or no bounds) on a 200 x 100 still."""

    def __init__(self, *elements):
        self.elements, self.reads = elements, 0

    def tree(self):
        self.reads += 1
        return [SimpleNamespace(test_tag=e[0], **dict(zip(("x", "y", "width", "height"), e[1:]))) for e in
                self.elements]

    def screenshot(self, path):
        open(path, "wb").write(real_png(200, 100))
        return True


def test_a_mask_by_tag_masks_each_element_drawn_with_it_on_that_still(tmp_path):
    screen = Tree(("message_time_1", 20, 10, 40, 10), ("message_time_2", 20, 60, 40, 10), ("key_id", 0, 0, 200, 5),
                  ("person_name", 100, 0, 50, 50))
    m = stills.Moment("chat", "x", 1, mask=({"tag": "message_time_*", "why": "each message's timestamp"},
                                            {"tag": "key_id", "why": "the key id this run minted"},
                                            {"tag": "absent", "why": "not drawn here"},
                                            {"x": 0, "y": 0, "w": 1, "h": 0.03, "why": "the status bar"}))
    cam = stills.Camera(tmp_path, [m], {"x": screen}, default="x", frames=1)
    cam.after_step(step(1))
    e = cam.taken[0]
    assert e["mask"] == [{"x": 0, "y": 0, "w": 1, "h": 0.03, "why": "the status bar"},
                         {"x": 0.1, "y": 0.1, "w": 0.2, "h": 0.1, "why": "each message's timestamp",
                          "tag": "message_time_*"},
                         {"x": 0.1, "y": 0.6, "w": 0.2, "h": 0.1, "why": "each message's timestamp",
                          "tag": "message_time_*"},
                         {"x": 0.0, "y": 0.0, "w": 1.0, "h": 0.05, "why": "the key id this run minted",
                          "tag": "key_id"}]
    assert [(t["tag"], t["how"], t["found"], t["why_none"]) for t in e["mask_tags"]] == [
        ("message_time_*", "tree", 2, ""), ("key_id", "tree", 1, ""),
        ("absent", "tree", 0, "no element with that tag was drawn")]
    assert e["status"] == "pass" and screen.reads == 3


def test_a_tag_the_screen_cannot_place_masks_nothing_and_says_why(tmp_path):
    class Bare(Tree):
        def tree(self):
            return [SimpleNamespace(test_tag="key_id")]

    class Broken(Tree):
        def tree(self):
            raise ConnectionError("gone")
    for screen, why in ((Bare(), "1 element(s) with that tag, and none carries x, y, width and height"),
                        (Broken(), "ConnectionError: gone")):
        cam = stills.Camera(tmp_path, [stills.Moment("s", "x", 1, mask=({"tag": "key_id", "why": "k"},))],
                            {"x": screen}, default="x", frames=1)
        cam.after_step(step(1))
        e = cam.taken[0]
        assert (e["status"], e["mask"], e["mask_tags"][0]["why_none"]) == ("pass", [], why), "the still is taken"


def test_the_host_s_locate_part_places_a_tag_when_it_registers_one(tmp_path):
    asked = []
    ports.register("h", locate=lambda device, screen, tag: (asked.append((device, tag)),
                                                             [{"x": 0.5, "y": 0.5, "w": 0.9, "h": 0.1}])[1])
    cam = stills.Camera(tmp_path, [stills.Moment("s", "x", 1, mask=({"tag": "key_id", "why": "k"},))],
                        {"x": Tree()}, default="x", frames=1)
    cam.after_step(step(1))
    e = cam.taken[0]
    assert asked == [("x", "key_id")] and e["mask_tags"][0]["how"] == "host"
    assert e["mask"] == [{"x": 0.5, "y": 0.5, "w": 0.5, "h": 0.1, "why": "k", "tag": "key_id"}], "clipped to the still"


def test_the_manifest_states_the_minimum_floor_and_the_data_seeded(tmp_path):
    spec = {"stills_floor": {"frames": 1, "minimum": 0.001}, "data_seeded": ["clock", "key_ids"]}
    got = stills.camera_settings(spec)
    assert {k: got[k] for k in ("frames", "interval_s", "minimum", "minimum_from", "seeded")} == {
        "frames": 1, "interval_s": 0.4, "minimum": 0.001, "minimum_from": "spec", "seeded": ["clock", "key_ids"]}
    assert stills.floor_settings(spec) == {"frames": 1, "interval_s": 0.4}, "the frames alone, as before"
    assert stills.camera_settings({})["minimum"] == stills.FLOOR_MINIMUM == 0.0025
    cam = stills.Camera(tmp_path, [], {}, **got)
    doc = json.loads(cam.write_manifest().read_text(encoding="utf-8"))
    assert (doc["floor_minimum"], doc["floor_minimum_from"], doc["data_seeded"]) == (0.001, "spec",
                                                                                    ["clock", "key_ids"])
    doc = json.loads(stills.Camera(tmp_path / "d", [], {}).write_manifest().read_text(encoding="utf-8"))
    assert (doc["floor_minimum"], doc["floor_minimum_from"], doc["data_seeded"]) == (0.0025, "default", [])


def test_masks_by_tag_the_minimum_and_data_seeded_are_validated_by_name():
    from ciris_harness import run_spec as rs
    base = {"harness_run": 1, "run": "r", "devices": {"a": {}}}

    def with_mask(m):
        return {**base, "stills": [{"name": "s", "device": "a", "mask": [m]}]}
    rs.validate(with_mask({"tag": "message_time_*", "why": "timestamps"}))
    rs.validate({**base, "stills_floor": {"minimum": 0}, "data_seeded": ["clock", "key_ids"]})
    for doc, want in [(with_mask({"tag": "*", "why": "w"}), "`tag` is a test tag"),
                      (with_mask({"tag": "a b", "why": "w"}), "`tag` is a test tag"),
                      (with_mask({"tag": "k"}), "`why` says what is masked"),
                      (with_mask({"tag": "k", "why": "w", "x": 0}), "unknown member(s) ['x']; a mask by tag has"),
                      ({**base, "stills_floor": {"minimum": 1}}, "stills_floor.minimum is a share of pixels"),
                      ({**base, "stills_floor": {"minimum": -0.1}}, "stills_floor.minimum is a share of pixels"),
                      ({**base, "data_seeded": "clock"}, "`data_seeded` is a list"),
                      ({**base, "data_seeded": ["Clock"]}, "`data_seeded` is a list"),
                      ({**base, "data_seeded": ["clock", "clock"]}, "`data_seeded` is a list")]:
        with pytest.raises(rs.SpecError, match=re.escape(want)):
            rs.validate(doc)


# ─── settling, and a phone's status bar (CIRISHarness#81) ────────────────────

class Clock:
    """A monotonic clock that the camera's sleep moves."""

    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


def test_a_still_waits_for_two_equal_reads_of_the_screen_before_its_frames(tmp_path):
    # The start-up screen leaving: three different screens, then the screen the person lands on.
    clock, log = Clock(), []
    screen = Frames("ready 1.0s", "verifying 2.0s", "contacts", "contacts", "contacts", log=log)
    cam = stills.Camera(tmp_path, [stills.Moment("done", "x", 1)], {"x": screen}, default="x", lib=FakePil.lib,
                        sleep=clock.sleep, clock=clock, settle_within_s=3.0, settle_interval_s=0.25)
    cam.after_step(step(1))
    e = cam.taken[0]
    assert e["settle"] == {"settled": True, "waited_s": 0.75, "reads": 4, "why": ""}
    assert open(tmp_path / e["path"], "rb").read() == png("contacts"), "the still is the screen it settled on"
    assert e["floor"] == 0.0 and e["floor_why"] == "", "both frames of a settled screen"
    assert not list(tmp_path.rglob("*.settle.png")), "the reads are not kept"


def test_a_screen_that_never_settles_is_taken_at_the_bound_and_says_its_floor_is_motion(tmp_path):
    clock = Clock()
    screen = Frames(*[f"frame {i}" for i in range(40)])
    cam = stills.Camera(tmp_path, [stills.Moment("s", "x", 1)], {"x": screen}, default="x", lib=FakePil.lib,
                        sleep=clock.sleep, clock=clock, settle_within_s=1.0, settle_interval_s=0.25)
    cam.after_step(step(1))
    e = cam.taken[0]
    assert e["status"] == "pass" and e["settle"]["settled"] is False and e["settle"]["waited_s"] == 1.0
    assert e["settle"]["why"] == "the screen still changed after 1 s"
    assert e["floor"] > 0 and e["floor_why"].startswith("the screen had not settled (the screen still changed "
                                                           "after 1 s): the floor measures a screen in motion")


def test_a_camera_without_the_spec_s_settings_does_not_wait(tmp_path):
    screen = Shooter()
    cam = stills.Camera(tmp_path, [stills.Moment("s", "x", 1)], {"x": screen}, default="x", interval_s=0)
    cam.after_step(step(1))
    assert cam.taken[0]["settle"]["settled"] is None and len(screen.paths) == 2, "the still and its frame, no reads"
    assert stills.camera_settings({})["settle_within_s"] == 3.0, "a run waits by default"
    assert stills.camera_settings({"stills_settle": {"within_s": 0}})["settle_within_s"] == 0


def test_a_phone_s_status_bar_is_masked_by_default_and_the_manifest_says_so(tmp_path):
    spec = {"devices": {"p": {"platform": "android"}, "i": {"platform": "ios"}, "d": {"platform": "linux"},
                        "leg": {}}}
    got = stills.camera_settings(spec, env={"HARNESS_PLATFORM": "android"})
    assert got["platforms"] == {"p": "android", "i": "ios", "d": "linux", "leg": "android"}, "a leg's own platform"
    assert got["status_bar"] == "masked"
    shots = {d: Shooter() for d in spec["devices"]}
    cam = stills.Camera(tmp_path, [stills.Moment("s", d, 1) for d in shots], shots, frames=1,
                        **{k: got[k] for k in ("platforms", "status_bar")})
    for d in shots:
        cam.after_step(step(1, d))
    by = {e["device"]: e for e in cam.taken}
    assert by["p"]["mask"][0]["h"] == stills.STATUS_BAR["android"] == 0.035 and by["p"]["status_bar"] == "masked"
    assert by["i"]["mask"][0]["h"] == 0.07 and "the ios status bar" in by["i"]["mask"][0]["why"]
    assert (by["d"]["mask"], by["d"]["status_bar"]) == ([], "no status bar")
    assert json.loads(cam.write_manifest().read_text(encoding="utf-8"))["status_bar"] == "masked"
    cam = stills.Camera(tmp_path / "h", [stills.Moment("s", "p", 1)], {"p": Shooter()}, frames=1,
                        platforms={"p": "android"}, status_bar="host")
    cam.after_step(step(1, "p"))
    assert (cam.taken[0]["mask"], cam.taken[0]["status_bar"]) == ([], "host"), "the host's demo mode: no mask"


def test_settle_and_the_status_bar_are_validated_by_name():
    from ciris_harness import run_spec as rs
    base = {"harness_run": 1, "run": "r"}
    rs.validate({**base, "stills_settle": {"interval_s": 0.1, "within_s": 0}, "stills_status_bar": "host"})
    for doc, want in [({**base, "stills_status_bar": "demo"}, "`stills_status_bar` is one of"),
                      ({**base, "stills_settle": {"wait": 1}}, "`stills_settle` is {interval_s, within_s}"),
                      ({**base, "stills_settle": {"interval_s": 0}}, "stills_settle.interval_s is seconds"),
                      ({**base, "stills_settle": {"within_s": 31}}, "stills_settle.within_s is seconds")]:
        with pytest.raises(rs.SpecError, match=re.escape(want)):
            rs.validate(doc)
