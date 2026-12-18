"""A dial asks the host's shell for the CARD a role is on, not only its screen (CIRISHarness#74).

A role of a dial's conversation that is on a card and needs a set-up device (the approver, on CIRISClient's CSD-094)
was opened at the card's own `screen:` in one `navigate` step, which the host's navigator walked. A shell may draw
one card on another card's page (CIRISClient's destinations shell, CSD-149 section 2.11, draws CSD-094 on the page
Your devices opens on), and the card's own screen then takes the person to the wrong page. Now a host whose shell
answers for a card (`hops(..., card=)`) is asked for the card, and the dial plans that page's presses; a host whose
shell knows only screens, or that has none, plans as before.

Fakes: the approver's card (journey_fakes.FakeGraph), the overlay (a real file), the host's shell, and the first run
of the approving device (card_plan.plan, which this does not change).
"""

from __future__ import annotations

import pytest
import yaml

from ciris_harness import card_dial as cd
from ciris_harness import card_plan as cp
from ciris_harness import harness_ports as ports
from ciris_harness import journey as jr
import journey_fakes as jf

#: The card's own screen, and the page the host's shell draws it on (by another entry).
OWN = "IdentityManagement"
OVERLAY = {
    "destinations": {
        "new_id": {"from": {"CSD-094": [{}]}, "ends": "at = open"},
        "add_device": {"from": {"CSD-094": [{}]}, "ends": "at = open"},
    },
    "conversations": {"add_device": {
        "destination": "add_device",
        "roles": {"approver": {"card": "CSD-094", "needs": "owned"}},
        "phases": [{"role": "approver", "until": "at = open"}]}},
}


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    jf.fake_card_model(monkeypatch)
    ports.reset()
    yield
    ports.reset()


class CardShell:
    """A host's shell that answers for a card: the app opens on Home; CSD-094 is drawn on the page `nav_me_devices`
    opens, and the card's own screen is the ID entry's page, another press."""

    def __init__(self, ways=None):
        self.asked: list = []
        self.ways = {"CSD-094": ["destination_me", "nav_me_devices"]} if ways is None else ways

    def opening(self, has_agent):
        return {"screen": "Home", "destination": "me" if has_agent else "chats"}

    def hops(self, place, screen, has_agent, window, card=None):
        self.asked.append((dict(place), screen, has_agent, window, card))
        if card is not None:
            return self.ways.get(card)
        return {OWN: ["destination_me", "nav_me_id"]}.get(screen)


class ScreenShell:
    """A host's shell that knows only screens (`hops` takes no card): it is never asked by a dial."""

    def __init__(self):
        self.asked: list = []

    def opening(self, has_agent):
        return {"screen": "Home"}

    def hops(self, place, screen, has_agent, window):
        self.asked.append((dict(place), screen, has_agent, window))
        return ["destination_me", "nav_me_id"]


class KwShell(ScreenShell):
    def hops(self, place, screen, has_agent, window, **kw):
        return ["destination_me", "nav_me_devices"] if kw.get("card") else ["destination_me", "nav_me_id"]


def journey(tmp_path) -> jf.FakeJourney:
    p = tmp_path / "first_run.yaml"
    p.write_text(yaml.safe_dump(OVERLAY, sort_keys=False), encoding="utf-8")
    card = jf.FakeGraph("CSD-094", ["at"], {("start",): [("press device_open", "press", ("open",), "device_open", False)]},
                        {("open",): {"code": ["device_contact_code"]}}, screen=OWN)
    return jf.FakeJourney(cp.load_overlay(p), {"CSD-094": card})


def converse(tmp_path, shell, layout=None) -> list:
    return cd.conversation(journey(tmp_path), "add_device", {"approver": "a"}, {}, shell=shell,
                           layout=layout or {"a": (False, "wide")})["steps"]


# ─── which shells are asked for a card ───────────────────────────────────────

def test_a_shell_answers_for_a_card_when_its_hops_takes_card():
    assert jr.takes_card(CardShell()) and jr.takes_card(KwShell())
    assert not jr.takes_card(ScreenShell()) and not jr.takes_card(None) and not jr.takes_card(object())


# ─── a role on a card ────────────────────────────────────────────────────────

def test_a_card_the_host_draws_on_another_page_is_reached_by_that_page_s_presses(tmp_path):
    shell = CardShell()
    steps = converse(tmp_path, shell, {"a": (True, "compact")})
    assert [(s.card, s.kind, s.inst, s.device) for s in steps] == [
        (jr.SHELL, "press", "destination_me", "a"), (jr.SHELL, "press", "nav_me_devices", "a"),
        ("CSD-094", "press", "device_open", "a")]
    # asked from where a signed-in app opens, for the card and its own screen, with the device's layout
    assert shell.asked == [({"screen": "Home", "destination": "me"}, OWN, True, "compact", "CSD-094")]
    nav = steps[:2]
    assert [s.label for s in nav] == ["press destination_me (on the way to CSD-094)",
                                      "press nav_me_devices (on the way to CSD-094)"]
    # the page is the host's to know: no press says it arrives at the card's own screen
    assert all(s.other == {"navigation": True, "reach": "CSD-094"} and s.by == "person" and not s.settle for s in nav)
    assert cp.counts(steps) == {"steps": 3, "person": 3, "navigation": 2, "app": 0, "node": 0}


def test_a_shell_that_knows_only_screens_or_no_shell_keeps_the_navigate_step(tmp_path):
    before = [("CSD-094", "navigate", f"open {OWN} (the approver, a device of the ID, signed in)", {"screen": OWN}),
              ("CSD-094", "press", "press device_open", {})]
    for shell in (None, cd.card_shell()):                 # no host, and the default: a host with no shell
        steps = converse(tmp_path, shell)
        assert [(s.card, s.kind, s.label, s.other) for s in steps] == before
    ports.register("h", shell=ScreenShell())
    assert cd.card_shell() is None


def test_a_card_the_shell_has_no_way_to_is_the_dial_s_error_naming_the_role(tmp_path):
    with pytest.raises(cd.DialError, match=r"the approver, a device of the ID, signed in: reach CSD-094: the host's "
                                           r"shell has no way there from \{'screen': 'Home'"):
        converse(tmp_path, CardShell(ways={}))


# ─── a dial ──────────────────────────────────────────────────────────────────

DIAL = {"dial": "two", "devices": {
    "a": {"platform": "android", "destination": "new_id", "mode": "agent", "answers": {"visible": False}},
    "b": {"platform": "linux", "destination": "add_device", "of": "a", "answers": {"visible": False}}}}


@pytest.fixture()
def first_run(monkeypatch):
    """The approving device's own first run, which this does not change: one step on its card."""
    def plan(j, dest, answers=None, texts=None, origin=None, context=None, **kw):
        return cp.Trace(dest, [origin], {origin: dict(context or {})}, {}, [],
                        [cp.Step(0, origin, "press", "press make_id", inst="make_id")], {origin: {}})
    monkeypatch.setattr(cp, "plan", plan)


def resolve(tmp_path, shell=None) -> cd.DialPlan:
    j = journey(tmp_path)
    return cd.resolve(cd.parse_dial(DIAL, ov=j.ov), j, shell=shell)


def test_a_dial_asks_the_registered_host_s_shell_for_the_card_with_the_approver_s_own_layout(tmp_path, first_run):
    shell = CardShell()
    ports.register("h", shell=shell)
    p = resolve(tmp_path)
    on_a = [(s.kind, s.inst) for s in p.steps if s.device == "a" and s.kind != "signout"]
    assert on_a == [("press", "make_id"), ("press", "destination_me"), ("press", "nav_me_devices"),
                    ("press", "device_open")]
    # the approver is the android device in agent mode: its layout, not the joiner's desktop
    assert [a[2:] for a in shell.asked] == [(True, "compact", "CSD-094")]
    assert [s.n for s in p.steps] == list(range(1, len(p.steps) + 1))


def test_a_dial_whose_host_knows_only_screens_plans_what_it_always_did(tmp_path, first_run):
    shell = ScreenShell()
    ports.register("h", shell=shell)
    for p in (resolve(tmp_path), resolve(tmp_path, shell=shell)):     # the host's, and one handed in
        on_a = [(s.kind, s.label) for s in p.steps if s.device == "a" and s.kind != "signout"]
        assert on_a == [("press", "press make_id"),
                        ("navigate", f"open {OWN} (the approver, a device of the ID, signed in)"),
                        ("press", "press device_open")]
    assert shell.asked == []
