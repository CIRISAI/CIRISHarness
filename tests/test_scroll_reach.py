"""Scroll reach: every tagged element on a visited screen can be scrolled onto the screen, or the run fails.

The fake is a page of elements at heights in a viewport, as an app's automation server reports them: an element on
screen has its window-clipped size; one below or above the fold is clipped to the window's edge with no height. The
defect it plants is CIRISClient 0.6.15's: a request drawn below the add card in a container that does not scroll.
"""

from __future__ import annotations

import argparse
from types import SimpleNamespace

import pytest

from ciris_harness import scroll_reach as sr


class Page:
    """`controls` {tag: (y, h)} on a page `height` tall; the viewport shows [at, at + viewport). `scrolls`: whether
    the page scrolls at all (the planted defect: it does not). `markers`: tags drawn at zero size inside the page."""

    def __init__(self, controls, height, viewport=1000, step=300, scrolls=True, at=0, screen="Contacts",
                 visible_member=False, containers=None):
        self.controls, self.height, self.viewport, self.step = dict(controls), height, viewport, step
        self.can, self.at, self.name, self.visible_member = scrolls, at, screen, visible_member
        self.moves: list = []
        self.containers = containers

    def _el(self, tag, y, h):
        top, bottom = y - self.at, y - self.at + h
        ct, cb = max(0, top), min(self.viewport, bottom)
        clipped_h = max(0, cb - ct)
        y_out = min(max(top, 0), self.viewport)
        e = SimpleNamespace(test_tag=tag, text="", input_value=None, x=0, y=y_out, width=100 if h else 100,
                            height=clipped_h)
        if self.visible_member:
            e.visible = clipped_h > 0
        return e

    def tree(self):
        return [self._el(t, y, h) for t, (y, h) in self.controls.items()]

    def screen(self):
        return self.name

    def scroll_to(self, tag, direction="down", container=None):
        if not self.can:
            raise RuntimeError("POST /scroll -> HTTP 404: nothing on screen can scroll")
        most = max(0, self.height - self.viewport)
        to = min(most, self.at + self.step) if direction == "down" else max(0, self.at - self.step)
        if to == self.at:
            raise RuntimeError(f"already at the {'bottom' if direction == 'down' else 'top'}")
        self.moves.append((direction, container))
        self.at = to


def reach(page, **kw):
    return sr.ScrollReach(page, device="phone", settle_s=0, log=lambda *a: None, **kw)


# 0.6.15's People over an empty list, on a phone: the search, the add card, then the request below the fold.
PEOPLE = {"input_contacts_search": (10, 60), "card_contacts_add": (80, 900), "contact_requests_list": (1000, 120),
          "btn_contact_request_accept_g1": (1060, 40)}


def test_the_planted_defect_a_request_below_a_page_that_does_not_scroll_fails():
    r = reach(Page(PEOPLE, height=1200, scrolls=False))
    r.after_step(SimpleNamespace(n=7))
    v, why = r.verdict()
    assert v == "fail"
    assert "Contacts" in why and "after step 7" in why
    assert r.unreached[0].unreached == ["btn_contact_request_accept_g1", "contact_requests_list"]


def test_the_same_page_scrolling_passes_and_is_left_where_it_was():
    page = Page(PEOPLE, height=1200)
    r = reach(page)
    r.after_step(SimpleNamespace(n=7))
    assert r.verdict() == ("pass", None)
    assert page.at == 0, "a page that began at the top is left at the top"


def test_a_page_left_mid_way_is_returned_about_there():
    page = Page({f"row_{i}": (i * 200, 100) for i in range(20)}, height=4000, at=1200)
    r = reach(page)
    r.after_step(None)
    assert r.verdict() == ("pass", None)
    assert page.at == 1200
    assert [d for d, _ in page.moves].count("down") >= 1 and [d for d, _ in page.moves].count("up") >= 1


def test_the_visible_member_wins_over_the_size():
    r = reach(Page(PEOPLE, height=1200, scrolls=False, visible_member=True))
    r.after_step(None)
    assert r.verdict()[0] == "fail"


def test_a_zero_size_marker_inside_the_window_is_no_area_not_a_failure():
    controls = {"input_search": (10, 60), "contact_requests_loading": (200, 0), "row_a": (300, 100)}
    r = reach(Page(controls, height=900, scrolls=False))
    r.after_step(None)
    assert r.verdict() == ("pass", None)
    assert r.sweeps_done[0].no_area == ["contact_requests_loading"]


def test_an_exempt_pattern_is_recorded_and_not_failed():
    controls = dict(PEOPLE)
    r = reach(Page(controls, height=1200, scrolls=False), exempt=[r"^btn_contact_request_", r"_list$"])
    r.after_step(None)
    assert r.verdict() == ("pass", None)
    assert r.sweeps_done[0].exempt == ["btn_contact_request_accept_g1", "contact_requests_list"]


def test_a_bad_exempt_pattern_is_refused_by_name():
    with pytest.raises(sr.ScrollReachError, match="not a regular expression"):
        reach(Page(PEOPLE, height=1200), exempt=["(unclosed"])


def test_a_screen_that_says_neither_visible_nor_size_is_an_error_never_a_pass():
    class Mute(Page):
        def tree(self):
            return [SimpleNamespace(test_tag=t, text="", input_value=None) for t in self.controls]
    r = reach(Mute(PEOPLE, height=1200))
    r.after_step(None)
    v, why = r.verdict()
    assert v == "error" and "neither `visible` nor" in why


def test_each_tag_is_judged_once_per_screen_and_a_new_tag_sweeps_again():
    page = Page(PEOPLE, height=1200)
    r = reach(page)
    r.after_step(None)
    r.after_step(None)
    assert len(r.sweeps_done) == 1, "nothing new on the screen: no second sweep"
    page.controls["row_new"] = (1100, 80)
    r.after_step(None)
    assert len(r.sweeps_done) == 2


def test_sweeps_per_screen_are_bounded():
    page = Page(PEOPLE, height=1200)
    r = reach(page, per_screen=2)
    for i in range(5):
        page.controls[f"row_{i}"] = (1100, 50)
        r.after_step(None)
    assert len(r.sweeps_done) == 2


def test_a_screen_that_never_says_it_is_at_the_end_is_bounded():
    class Endless(Page):
        def scroll_to(self, tag, direction="down", container=None):
            self.moves.append((direction, container))
    page = Endless(PEOPLE, height=1200)
    r = reach(page, scrolls=5)
    r.after_step(None)
    f = r.sweeps_done[0]
    assert f.moves["down"] == 5 and f.moves["up"] == 5
    assert "no end after 5 moves" in f.end


def test_a_scroll_that_navigates_is_an_error():
    class Navigates(Page):
        def scroll_to(self, tag, direction="down", container=None):
            super().scroll_to(tag, direction, container)
            self.name = "Elsewhere"
    r = reach(Navigates(PEOPLE, height=1200))
    r.after_step(None)
    assert r.verdict()[0] == "error"


def test_named_containers_are_each_swept_by_name():
    class Two(Page):
        def scrollables(self):
            return ["people", "contact_code"]
    page = Two(PEOPLE, height=1200)
    r = reach(page)
    r.after_step(None)
    assert {f.container for f in r.sweeps_done} == {"people", "contact_code"}
    assert {c for _, c in page.moves} == {"people", "contact_code"}


def test_the_cli_options_and_the_record():
    p = argparse.ArgumentParser()
    sr.add_args(p)
    a = p.parse_args(["--scroll-reach", "--scroll-reach-exempt", "^menu_", "--scroll-reach-exempt", "_drawer$"])
    r = sr.from_args(a, Page(PEOPLE, height=1200, scrolls=False), device="phone", log=lambda *x: None)
    r.settle_s = 0
    r.after_step(SimpleNamespace(n=3))
    d = r.as_dict()
    assert d["verdict"] == "fail" and d["screens"] == ["Contacts"]
    assert d["findings"][0]["unreached"] == ["btn_contact_request_accept_g1", "contact_requests_list"]
    assert sr.from_args(p.parse_args([]), Page(PEOPLE, height=1200)) is None


def test_the_run_command_takes_the_options(capsys):
    from ciris_harness import first_run as fr
    with pytest.raises(SystemExit):
        fr.main(["run", "--help"])
    out = capsys.readouterr().out
    assert "--scroll-reach" in out and "--scroll-reach-exempt" in out
