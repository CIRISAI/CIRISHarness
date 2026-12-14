"""A control below the fold is scrolled to, however long the page is on the device.

The driver scrolls toward a control the app refuses as "composed but off screen". How far one scroll moves is the
host's. The driver used to give up after four scrolls down and eight up. On the first scene across real runners
(CIRISClient, a desktop and a phone) the phone's first wizard step was longer than four of the host's scrolls, and
the press on its last control was refused after all twelve. Now it scrolls until the Screen says it can go no
further, with a bound only against a Screen that never says so.

Fake: a page of controls at heights, a viewport, and a Screen that scrolls it a fixed distance.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from ciris_harness import card_drive as dr
from ciris_harness import card_plan as cp


class Page:
    """A fake Screen: `controls` are {tag: y}; a control can be pressed only while it is inside the viewport.
    `says_end`: scroll_to raises at the top and the bottom, as an app that answers "already at the bottom" does."""

    def __init__(self, controls, height, viewport=1794, step=300, at=0, says_end=True, can_scroll=True):
        self.controls, self.height, self.viewport, self.step = dict(controls), height, viewport, step
        self.at, self.says_end, self.can_scroll = at, says_end, can_scroll
        self.scrolls, self.clicked, self.typed = [], [], {}

    def tree(self):
        return [SimpleNamespace(test_tag=t, text="", input_value=None) for t in self.controls]

    def _on_screen(self, tag):
        return self.at <= self.controls[tag] < self.at + self.viewport

    def _act(self, tag):
        if not self._on_screen(tag):
            raise RuntimeError(f"POST /click -> HTTP 404: {tag} is composed but off screen")

    def click(self, tag):
        self._act(tag)
        self.clicked.append(tag)

    def input(self, tag, text):
        self._act(tag)
        self.typed[tag] = text

    def scroll_to(self, tag, direction="down"):
        if not self.can_scroll:
            raise RuntimeError("POST /scroll -> HTTP 404: nothing on screen can scroll")
        self.scrolls.append(direction)
        most = max(0, self.height - self.viewport)
        to = min(most, self.at + self.step) if direction == "down" else max(0, self.at - self.step)
        if to == self.at and self.says_end:
            raise RuntimeError(f"POST /scroll -> HTTP 404: already at the {'bottom' if direction == 'down' else 'top'}")
        self.at = to

    def screen(self):
        return "Setup"


def press(tag):
    return cp.Step(35, "CSD-083", "press", f"press {tag}", inst=tag, tags=[tag], device="b")


def driver(page):
    return dr.DeviceDriver(page, name="b", timeout=1.0, poll=0.01, log=lambda *a: None)


# The phone of the run: a 1794 px viewport, the step's last control 3400 px down a 3600 px page, 300 px a scroll.
PHONE = {"opt_age": 400, "input_name": 900, "btn_add_device": 3400}


def test_a_control_six_scrolls_down_is_reached_and_pressed():
    page = Page(PHONE, height=3600)
    driver(page).do(press("btn_add_device"))
    assert page.clicked == ["btn_add_device"]
    assert page.scrolls == ["down"] * 6, "down until it is on screen, and no further"


def test_a_control_above_is_found_by_scrolling_up_after_the_bottom():
    page = Page(PHONE, height=3600, at=1806)                    # the page was left at its end by an earlier step
    driver(page).do(press("opt_age"))
    assert page.clicked == ["opt_age"]
    assert page.scrolls[0] == "down" and page.scrolls.count("down") == 1, "one refused scroll down: the bottom"
    assert set(page.scrolls[1:]) == {"up"}


def test_typing_scrolls_the_same_way():
    page = Page({**PHONE, "input_contact": 3300}, height=3600)
    d = dr.DeviceDriver(page, name="b", timeout=1.0, poll=0.01, log=lambda *a: None, texts={"contact": "CIRIS-V4"})
    d.do(cp.Step(39, "CSD-093", "edit", "type contact", inst="contact", tags=["input_contact"], text_key="contact",
                 device="b"))
    assert page.typed == {"input_contact": "CIRIS-V4"}


def test_a_control_that_is_nowhere_is_refused_once_the_page_has_been_walked_both_ways():
    page = Page({**PHONE, "btn_in_a_closed_drawer": 9000}, height=3600)
    with pytest.raises(dr.DriveFailure, match="off screen"):
        driver(page).do(press("btn_in_a_closed_drawer"))
    assert page.at == 0 and page.scrolls.count("down") == 8 and page.scrolls.count("up") == 8, page.scrolls
    assert page.clicked == []


def test_an_app_that_cannot_scroll_is_asked_once_each_way_and_the_refusal_is_the_click_s():
    page = Page(PHONE, height=3600, can_scroll=False)
    with pytest.raises(dr.DriveFailure, match="btn_add_device is composed but off screen"):
        driver(page).do(press("btn_add_device"))
    assert page.scrolls == []


def test_a_screen_that_never_says_it_stopped_is_bounded():
    page = Page({**PHONE, "btn_in_a_closed_drawer": 9000}, height=3600, says_end=False)
    with pytest.raises(dr.DriveFailure, match="off screen"):
        driver(page).do(press("btn_in_a_closed_drawer"))
    assert page.scrolls == ["down"] * dr.SCROLLS + ["up"] * (2 * dr.SCROLLS)


def test_a_refusal_that_is_not_about_the_fold_is_not_scrolled_at():
    page = Page(PHONE, height=3600)
    page._act = lambda tag: (_ for _ in ()).throw(RuntimeError("POST /click -> HTTP 409: btn_add_device is disabled"))
    with pytest.raises(dr.DriveFailure, match="is disabled"):
        driver(page).do(press("btn_add_device"))
    assert page.scrolls == []
