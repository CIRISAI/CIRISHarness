"""Fakes for the journey tests: two small cards as graphs, an overlay file, a journey, a shell, a seed, an app.

The engine's planner reads a card through `card_plan.CardGraph` (the consumer's card model behind it). These cards
are graphs written by hand with the same surface the planner and `steps_of` read: a start per context, labelled
edges, guards over the state, what is drawn in each state, the tags of each instance. The overlay is a real file,
read by `card_plan.load_overlay`, with the card model's id check stood in by a regex.
"""

from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace

import yaml

from ciris_harness import card_plan as cp

IDENT = re.compile(r"^[a-z][a-z0-9_]*$")


def fake_card_model(monkeypatch, gaps: dict | None = None):
    """The card model's names the planner reads outside a graph: the id check, an old tag's owner, the blocks."""
    def option_owns(old, opt):
        if "$" in old:
            return False
        tail = old.rsplit("_", 1)[-1]
        return opt == tail or opt.startswith(tail + "_") or old.endswith("_" + opt)

    def read_blocks(path):
        return {"code_gaps": [{"id": g} for g in (gaps or {}).get(Path(path).name, [])]}
    monkeypatch.setattr(cp, "csd5", SimpleNamespace(IDENT=IDENT, option_owns=option_owns, read_blocks=read_blocks))


class Guard:
    """`a = x and b != y`: what the fakes' guards say."""

    def __init__(self, g, src):
        self.parts = []
        for term in src.split(" and "):
            neg = "!=" in term
            k, v = [x.strip() for x in term.split("!=" if neg else "=")]
            self.parts.append((g.ix[k], v, neg))

    def __call__(self, s):
        return all((s[i] != v) if neg else (s[i] == v) for i, v, neg in self.parts)


class FakeGraph:
    """One card: `slots` its state's names, `edges` {state: [(label, kind, target, inst, leaves)]}, `draws`
    {state: {instance: [tags]}}, `ctx` its declared context, `start` (context) -> its start state."""

    def __init__(self, card, slots, edges, draws, context=(), start=None, screen="", texts=None, not_drawn=None):
        self.id, self.path = card, Path(f"{card}-fake.md")
        self.ix = {n: i for i, n in enumerate(slots)}
        self.ex = SimpleNamespace(ix=self.ix, sheet_i=self.ix.get("sheet", 0))
        self.m = SimpleNamespace(context=list(context), slots=list(slots), kind={n: "local" for n in slots},
                                 blocks={"surface": {"screen": screen}})
        self._edges, self._draws = edges, draws
        self._start = start or (lambda ctx: tuple("start" if n == "at" else "none" for n in slots))
        self.started_with: list = []
        self.by_id = {}
        for es in edges.values():
            for label, kind, _t, inst, _l in es:
                if inst:
                    self.by_id.setdefault(inst, {"id": inst, "primitive": "Field" if kind == "edit" else "Action"})
        for d in draws.values():
            for inst in d:
                self.by_id.setdefault(inst, {"id": inst, "primitive": "FieldRow"})
        self.sends_text = dict(texts or {})
        self.blank_ok: dict = {}
        self.not_drawn = dict(not_drawn or {})

    def start(self, ctx):
        self.started_with.append(dict(ctx))
        return self._start(ctx)

    def edges(self, s):
        return [cp.Edge(label, kind, t, inst=inst, leaves=leaves)
                for label, kind, t, inst, leaves in self._edges.get(s, [])]

    def guard(self, src, where=""):
        return Guard(self, src)

    def values(self, s):
        return dict(zip(self.m.slots, s))

    def present(self, s):
        return set(self._draws.get(s, {}))

    def states(self, s):
        return {}

    def tags_of(self, iid, option=None, state=None):
        for d in self._draws.values():
            if iid in d:
                return list(d[iid])
        return [f"btn_{self.id.lower()}_{iid}"]

    def route(self, member):
        return None


def two_cards():
    """CSD-001 (People: context `mode`): the app reads the list by itself, then the person opens the chat, which
    leaves. CSD-002 (the chat: context `window`): the app opens the room, the person types and sends."""
    a = FakeGraph("CSD-001", ["at"], {
        ("start",): [("press load", "auto", ("loaded",), "load", False)],
        ("loaded",): [("press chat", "press", ("loaded",), "chat", True),
                      ("press other", "press", ("other",), "other", False)],
    }, {("loaded",): {"list": ["contacts_list"]}, ("other",): {"other_page": ["other_page"]}},
        context=["mode"], screen="Contacts")
    b = FakeGraph("CSD-002", ["at"], {
        ("start",): [("press load", "auto", ("open",), "load", False)],
        ("open",): [("type body", "edit", ("typed",), "body", False)],
        ("typed",): [("press send", "press", ("sent",), "send", False)],
    }, {("open",): {"room": ["chat_room"]}, ("typed",): {"room": ["chat_room"]},
        ("sent",): {"room": ["chat_room"], "message": ["chat_msg_1"]}},
        context=["window"], screen="Chat")
    b.by_id["body"]["var"] = "draft"
    return {"CSD-001": a, "CSD-002": b}


OVERLAY = {
    "needs": "owned",
    "owned_by": {"node": "first", "agent": "first_with_agent"},
    "seed": [{"peer": {"name": "Sam"}}],
    "texts": {"draft": "See you at ten."},
    "destinations": {
        "chat": {
            "says": "the person finds the chat and sends a message",
            "path": [{"reach": "Contacts"},
                     {"card": "CSD-001", "to": [{"through": "chat"}]},
                     {"card": "CSD-002", "to": [{"until": "at = typed"}, {"through": "send"}]}],
            "ends": "at = sent",
            "ends_on": {"tag": "chat_msg_*", "text": "{draft}"},
            "holds": [{"read": "GET /v1/chat/{room_id}/messages", "auth": "owner",
                       "pick": "messages[body={draft}].status", "is": "live"}],
            "then": [{"says": "the peer has it", "holds": [
                {"read": "GET /v1/chat/{room_id}/messages", "host": "peer", "auth": "owner",
                 "pick": "messages[body={draft}].status", "is": "live"}]}],
        },
    },
}


def write_overlay(tmp: Path, doc: dict | None = None, name: str = "chat.yaml") -> Path:
    p = tmp / name
    p.write_text(yaml.safe_dump(doc or OVERLAY, sort_keys=False), encoding="utf-8")
    return p


class FakeJourney:
    """card_plan.Journey over the fake graphs and a real overlay file."""

    def __init__(self, ov, graphs):
        self.ov, self.graphs, self._graphs = ov, graphs, graphs
        self.cfg = SimpleNamespace()

    def for_destination(self, name):
        return self

    def graph(self, card):
        return self.graphs[card]

    def card_paths(self):
        return []


class Shell:
    """The host's shell: the app opens on Interact; Contacts is two presses away (the tab, then the row), Chat one
    from Contacts."""

    def __init__(self, opening=None, hops=None):
        self.asked: list = []
        self._opening = opening or {"screen": "Interact", "tab": "chats"}
        self._hops = hops if hops is not None else {"Contacts": ["tab_people", "nav_contacts"]}

    def opening(self, has_agent):
        return dict(self._opening)

    def hops(self, place, screen, has_agent, window):
        self.asked.append((dict(place), screen, has_agent, window))
        if place.get("screen") == screen:
            return []
        return list(self._hops.get(screen, [])) if screen in self._hops else None
