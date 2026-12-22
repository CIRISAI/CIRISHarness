"""Journeys: a task across cards, started from an app that is already set up, measured in the steps a person takes.

    ciris-harness plan chat_with_person --mode node                  # the plan from where a signed-in app opens
    ciris-harness run chat_with_person --test-url http://127.0.0.1:9091 --node-url http://127.0.0.1:4243 \\
        --spec runs/ux_before_chat.yaml --capture clips --capture-dir capture

WHAT A JOURNEY IS. A destination of the overlay with a `path:`. A first run plans ONE card (or a wizard and the chain
it hands off to) from a first-run app; a journey crosses the app's shell and several cards, from an app that is
signed in and stands where it opens, and is judged on what the node holds afterwards:

    destinations:
      chat_with_person:
        needs: owned                       # the app is signed in and stands where it opens
        owned_by: new_id                   # the destination that makes it so, on a leg (or {node: .., agent: ..})
        seed: [{peer_contact: {name: Sam Rivera}}]   # made by the host's `seed` part before the first step
        path:
          - reach: Contacts                # the shell's presses from where the app stands: the host's `shell` part
          - card: CSD-005                  # a card walked from its start to each mark, in order
            to: [{through: chat}]          # `through: <act>` (the step that takes it), `until: <guard>`
          - card: CSD-091
            to: [{until: "populated and draft != blank"}, {through: send},
                 {until: "populated and draft = blank", answers: {room: [{ops: true}]}}]
        ends: "populated and draft = blank"          # over the last card, where the path ends
        ends_on: {tag: "chat_msg_*", text: "{draft}"}  # what the screen draws where the person lands
        holds: [{read: "GET /v1/chat/{room_id}/messages", auth: owner, pick: "messages[mine].body", is: "{draft}"}]
        then: [{says: ..., do: {call: "POST ...", host: peer}, holds: [...]}]

`needs`, `owned_by`, `seed` and `texts` may be given once for the whole file, at its top. Every member is checked
when the journey is loaded, each problem a JourneyError naming it.

WHAT IS WHOSE. The engine plans and drives; what is the consumer's arrives through its host parts and its files:

    shell   where a signed-in app opens (`opening(has_agent)`), the presses that reach a screen from a place
            (`hops(place, screen, has_agent, window)`; with `card=`, when the host's method takes it, the presses that
            reach that card's acts: a dial's, takes_card), and optionally where the app stands (`place(device,
            screen)`)
    seed    the state the journey starts from (`make(seeds, run)`, optionally `check(seeds)`): a peer, a room
    files   the journey (the overlay), the cards, and the run spec

THE STEPS AND WHO TAKES THEM. Each `reach:` is one `press` per tag the shell names, a step the PERSON takes, marked
`navigation`; the last is checked by the screen the app says it is on. A card leg's steps are the planner's
(card_plan.steps_of), each with who takes it: the person, the app (its own acts: the overlay's `auto:` and
`poll:`), or the node (its answers). The counts (card_plan.counts) are the journey's: every step, the person's, of
them navigation, the app's, the node's.

A CARD EXPLORED IN PARTS (`csd:parts`, which the card model checks sound) is walked, to each mark, in the parts the
mark needs (card_plan.CardGraph.parts_for: the act it goes through, the names its guard and answers read, the parts
of the app's own `auto:` acts, the part of a sheet the mark before left open, and every part that changes a crossing
of those). The other parts take no step and are drawn as they stood. That is the path the whole card gives, step for
step, and the plan names the parts walked and held at each mark (`parts`).

A LEG. With `needs: owned`, a platform leg first takes the app to the destination that makes it owned (`owned_by`,
else the leg's `target`), recorded apart and not filmed, then runs the journey: seed, plan from where the app
stands, film, drive, read the node (platform_leg.run_mode).

A DISPLAY NAME. A run spec's `display_name` for the device this run drives is applied through the host's
`display_name` part, as a first run applies it (capture.run_display_names): once, when the app is owned, the seed is
made and the opening screen is drawn, and before the camera and the clip start. The record's `display_names` says
`pass`, or `error` with the part's words; the run is not judged by it. On a leg the first run before the journey is
told not to apply it (`--no-display-name`), so the name is applied once and after everything that run types, and
the leg says which of the spec's devices this app is.

What this does not do: arm the case proxy (every answer is the real node's, as in a dial), cycles, or replay a
journey's record.
"""

from __future__ import annotations

import inspect
import json
import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

from ciris_harness import card_plan as cp
from ciris_harness import harness_ports as ports

NEEDS = ("owned",)
#: A journey's own members (the rest of a destination's are card_plan's: says, from, ends, holds, unreadable).
MEMBERS = {"says", "from", "ends", "holds", "unreadable", "path", "needs", "owned_by", "seed", "texts", "ends_on",
           "then", "answers"}
FILE_MEMBERS = ("needs", "owned_by", "seed", "texts")
LEG_KEYS = {"reach", "card", "context", "to", "answers", "says"}
MARK_KEYS = {"through", "until", "answers", "says"}
HOLD_KEYS = {"read", "host", "auth", "pick", "is", "is_not", "in", "says", "when"}
THEN_KEYS = {"says", "do", "holds"}
DO_KEYS = {"call", "host", "body"}
#: The card a shell press is filed under: the shell is not a card.
SHELL = "shell"
#: Seconds the opening screen is given to draw what the seed made (a list that reads itself every few seconds).
SEED_SHOWN_S = 60.0
#: Seconds a run waits for the app to stand where it opens (a leg's first run ends as the app opens itself).
OPENING_S = 60.0
#: Seconds a hold is read for before it fails: a write the screen has shown can reach a second node a moment later.
SETTLE_S = 90.0
#: The phones' layout: a desktop window is `wide` (the default), a phone `compact` (`--window` says otherwise).
COMPACT_PLATFORMS = ("android", "ios")
OUT_RECORD = "journey"


class JourneyError(cp.PlanError):
    """The journey, its cards or the request cannot give a plan; the message names the member."""


# ─── the journey ─────────────────────────────────────────────────────────────

@dataclass
class Journey:
    name: str
    source: Optional[Path]
    body: dict
    needs: str
    owned_by: Any
    seeds: list
    texts: dict
    legs: list
    ends: str
    ends_on: Optional[dict]
    holds: list
    then: list
    unreadable: list

    def owned_by_for(self, mode: str, target: str = "") -> str:
        """The destination that makes the app owned for a build in `mode`: `owned_by` (a name, or {mode: name}),
        else `target` (a leg's own, when it is not this journey). A JourneyError when neither says."""
        ob = self.owned_by
        if isinstance(ob, dict):
            ob = ob.get(mode)
        if ob:
            return str(ob)
        if target and target != self.name:
            return target
        raise JourneyError(f"journey `{self.name}` needs an owned app, and neither its `owned_by:` (for mode {mode}) "
                           "nor the leg's target names the destination that makes one")


def owned_by_of(ov: cp.Overlay, name: str, mode: str, target: str = "") -> str:
    """The destination that makes the app owned before journey `name` runs in a build of `mode`: its `owned_by:`
    (the destination's, else its file's top), else `target` when that is not the journey. Read without the card
    model (a platform leg asks before anything is planned)."""
    d = ov.destinations[name]
    top = ov.part_of(name).doc
    ob = d.body.get("owned_by", top.get("owned_by"))
    return Journey(name, d.source, d.body, "owned", ob, [], {}, [], "", None, [], [], []).owned_by_for(mode, target)


def is_journey(j: cp.Journey, name: str) -> bool:
    """Is destination `name` a journey (a `path:` across cards)? False for a name the overlay does not have."""
    d = (getattr(getattr(j, "ov", None), "destinations", None) or {}).get(name)
    return bool(getattr(d, "journey", False))


def load(j: cp.Journey, name: str) -> Journey:
    """The journey `name` of the overlay, every member checked. `j` is the Journey the overlay file that declares it
    is planned in (cp.Journey.for_destination)."""
    if name not in j.ov.destinations:
        raise JourneyError(f"no destination `{name}`; the overlay names {sorted(j.ov.destinations)}")
    j = j.for_destination(name)
    d = j.ov.destinations[name]
    if not d.journey:
        raise JourneyError(f"`{name}` is a destination of one card (no `path:`), not a journey")
    body, top = d.body, j.ov.part_of(name).doc         # the file's own top: `needs`, `seed`, `texts` are per file
    where = f"{d.source or 'overlay'}: {name}"
    unknown = sorted(set(body) - MEMBERS)
    if unknown:
        raise JourneyError(f"{where}: unknown member(s) {unknown}; a journey has {sorted(MEMBERS)}")

    def member(k):
        return body[k] if k in body else top.get(k)
    needs = member("needs")
    if needs not in NEEDS:
        raise JourneyError(f"{where}: `needs:` is one of {list(NEEDS)}, not {needs!r}")
    ob = member("owned_by")
    if ob is not None and not (isinstance(ob, str) or (isinstance(ob, dict) and all(
            isinstance(k, str) and isinstance(v, str) for k, v in ob.items()))):
        raise JourneyError(f"{where}: `owned_by:` is a destination, or {{mode: destination}}, not {ob!r}")
    seeds = member("seed") or []
    if not isinstance(seeds, list):
        raise JourneyError(f"{where}: `seed:` is a list of names or {{name: {{...}}}}, not {seeds!r}")
    for item in seeds:
        if not (isinstance(item, str) or (isinstance(item, dict) and len(item) == 1)):
            raise JourneyError(f"{where}: a `seed:` item is a name or one {{name: {{...}}}}, not {item!r}")
    texts = {**{str(k): str(v) for k, v in (top.get("texts") or {}).items()},
             **{str(k): str(v) for k, v in (body.get("texts") or {}).items()}}
    legs = body["path"]
    if not isinstance(legs, list) or not legs:
        raise JourneyError(f"{where}: `path:` is the journey in order: a list of `reach:` and `card:` legs")
    for i, leg in enumerate(legs):
        at = f"{where} path[{i}]"
        if not isinstance(leg, dict) or set(leg) - LEG_KEYS or ("reach" in leg) == ("card" in leg):
            raise JourneyError(f"{at}: one of `reach: <Screen>` or `card: <card>` with `to:`, not {leg!r}")
        if "card" in leg:
            marks = leg.get("to")
            if not isinstance(marks, list) or not marks:
                raise JourneyError(f"{at}: a card is walked to its `to:` marks, in order")
            for k, m in enumerate(marks):
                if not isinstance(m, dict) or set(m) - MARK_KEYS or ("through" in m) == ("until" in m):
                    raise JourneyError(f"{at} to[{k}]: a mark is `through: <act>` or `until: <guard>`, not {m!r}")
    if "card" not in legs[-1]:
        raise JourneyError(f"{where}: the path ends on a `reach:`; it ends on a card, whose state `ends:` is read in")
    try:
        ends_on = _ends_on(body.get("ends_on"))
    except cp.PlanError as e:
        raise JourneyError(f"{where}: {e}") from None
    holds = list(body.get("holds") or [])
    then = list(body.get("then") or [])
    for t in then:
        if not isinstance(t, dict) or set(t) - THEN_KEYS:
            raise JourneyError(f"{where}: a `then:` item is {{says, do?, holds}}, not {t!r}")
        do = t.get("do")
        if do is not None and (not isinstance(do, dict) or set(do) - DO_KEYS or not do.get("call")
                               or len(str(do["call"]).split(" ", 1)) != 2):
            raise JourneyError(f"{where}: `then.do` is {{call: \"<VERB> <route>\", host?, body?}}, not {do!r}")
    for h in holds + [h for t in then for h in (t.get("holds") or [])]:
        if not isinstance(h, dict) or set(h) - HOLD_KEYS or not h.get("read") or not h.get("pick") \
                or len(str(h["read"]).split(" ", 1)) != 2:
            raise JourneyError(f"{where}: a hold is {{read: \"<VERB> <route>\", pick, is | is_not | in, host?, "
                               f"auth?, says?}}, not {h!r}")
    return Journey(name, d.source, body, needs, ob, seeds, texts, legs, str(body["ends"]), ends_on, holds, then,
                   [str(u) for u in body.get("unreadable") or []])


def _ends_on(said) -> Optional[dict]:
    from ciris_harness import card_drive as dr  # noqa: PLC0415
    return dr.ends_on_of(said)


def check_seeds(jd: Journey, part=None) -> list[str]:
    """What the host's `seed` part says is wrong with the journey's `seed:` (an unknown name), without making
    anything; [] when it has no `check`, or when the journey seeds nothing."""
    part = part if part is not None else _part("seed")
    check = getattr(part, "check", None) if part is not None else None
    return list(check(jd.seeds) or []) if (check and jd.seeds) else []


# ─── the plan ────────────────────────────────────────────────────────────────

@dataclass
class JourneyPlan:
    name: str
    place: dict
    has_agent: bool
    window: str
    trace: cp.Trace
    #: screens a `reach:` names that were not turned into presses (no shell part: resolve and the gate count)
    unexpanded: list = field(default_factory=list)
    #: for each mark of a card explored in parts: {card, mark, walked, held, at_entry}. A held part takes no step
    #: there and the screen draws it as it stood: `at_entry`, as the card opened; the rest, as an earlier mark left it
    parts: list = field(default_factory=list)

    @property
    def steps(self) -> list:
        return self.trace.steps

    def counts(self) -> dict:
        return cp.counts(self.trace.steps)

    def not_asked(self) -> dict:
        """card -> {instance: gap id}: what the cards' models draw on this path and the run does not ask the app."""
        out: dict = {}
        for s in self.trace.steps:
            for inst, gap in (s.other.get("not_asked") or {}).items():
                out.setdefault(s.card, {})[inst] = gap
        return out

    def as_dict(self) -> dict:
        # `parts` only when a card was walked in parts: the plan of a journey through whole cards is as it was
        return {**self.trace.as_dict(), "journey": self.name, "place": dict(self.place),
                "has_agent": self.has_agent, "window": self.window, "not_asked": self.not_asked(),
                "unexpanded": list(self.unexpanded), **({"parts": list(self.parts)} if self.parts else {})}


def window_of(platform: Optional[str] = None) -> str:
    """The layout a leg's app draws: a phone's is `compact`, a desktop window's `wide` (HARNESS_PLATFORM)."""
    p = (platform or os.environ.get("HARNESS_PLATFORM") or "").strip().lower()
    return "compact" if p in COMPACT_PLATFORMS else "wide"


def takes_card(shell) -> bool:
    """Does the host's shell answer for a card (`hops(place, screen, has_agent, window, card=...)`), and not only
    for a screen? A shell may draw one card on another card's page, which the card's own `screen:` cannot say."""
    fn = getattr(shell, "hops", None) if shell is not None else None
    if fn is None:
        return False
    try:
        params = inspect.signature(fn).parameters.values()
    except (TypeError, ValueError):     # a callable with no signature to read: asked by screen, as before
        return False
    return any(p.name == "card" or p.kind is inspect.Parameter.VAR_KEYWORD for p in params)


def _reach(shell, place: dict, screen: str, has_agent: bool, window: str, card: Optional[str] = None) -> list:
    """The shell's presses from `place` to `screen`, each a step the person takes, marked as navigation. With
    `card` (a shell that takes_card), the presses to that card's acts, which may be on another card's page than its
    own `screen`: the screen they end on is then the host's to know, and the card's next step, waited for by its
    tags, is what says the person got there."""
    to = card or screen
    try:
        tags = (shell.hops(dict(place), screen, has_agent, window) if card is None
                else shell.hops(dict(place), screen, has_agent, window, card=card))
    except Exception as e:  # noqa: BLE001 — the host's part broke: said with its words
        raise JourneyError(f"reach {to}: the host's shell.hops raised {type(e).__name__}: {e}") from None
    if tags is None:
        raise JourneyError(f"reach {to}: the host's shell has no way there from {place} "
                           f"({'with' if has_agent else 'without'} an assistant, {window})")
    if not isinstance(tags, (list, tuple)) or not all(isinstance(t, str) and t for t in tags):
        raise JourneyError(f"reach {to}: the host's shell.hops answered {tags!r}, not a list of tags")
    out = []
    for i, tag in enumerate(tags):
        other: dict = {"navigation": True, "reach": to}
        if i == len(tags) - 1 and card is None:
            other["arrive"] = screen
        out.append(cp.Step(0, SHELL, "press", f"press {tag} (on the way to {to})", inst=tag, primitive="Action",
                           tags=[tag], other=other))
    return out


def _card_leg(j: cp.Journey, leg: dict, facts: dict, where: str) -> tuple:
    """(steps, context, the card's values where its leg ends, the parts each mark walked): the card from its start
    to each mark in turn. A card explored in parts (`csd:parts`) is walked, to each mark, in the parts that mark
    needs from where the mark before left it (CardGraph.parts_for); the others are held where they stand, which is
    the path the whole card gives."""
    card = str(leg["card"])
    g = j.graph(card)
    declared = list(getattr(g.m, "context", None) or [])
    ctx = {str(k): str(v) for k, v in (leg.get("context") or {}).items()}
    for name in declared:
        if name not in ctx and name in facts:
            ctx[name] = str(facts[name])        # the run's own: `mode` only to a card that declares it
    state = g.start(ctx)
    steps: list = []
    split = getattr(g, "split", None)
    walked: set = set()
    noted: list = []
    defaults = j.ov.node_default(card)
    for i, mark in enumerate(leg["to"]):
        asked = {**(leg.get("answers") or {}), **(mark.get("answers") or {})}
        # An answer a mark names says what differs from the node's default answer and keeps the rest of it.
        asked = {k: ([{**(defaults.get(k) or {}), **a} if isinstance(a, dict) else a for a in v]
                     if isinstance(v, list) else v) for k, v in asked.items()}
        wants, rest = cp.split_wants(g, asked, defaults)
        if rest:
            raise JourneyError(f"{where} to[{i}]: {card} declares none of {sorted(rest)}")
        if "through" in mark:
            act = str(mark["through"])
            if act not in g.by_id:
                raise JourneyError(f"{where} to[{i}]: `through: {act}` is no instance of {card}")
            parts = g.parts_for(acts=[act], wants=wants, at=state) if split is not None else None
            hops = cp.search(g, [state], wants, goal_edge=lambda s, e, act=act: e.inst == act, parts=parts)
            said = f"`{act}` is taken"
        else:
            until = g.guard(str(mark["until"]), f"{where} to[{i}] until")
            parts = g.parts_for(guards=[str(mark["until"])], wants=wants, at=state) if split is not None else None
            hops = cp.search(g, [state], wants, goal_state=until, parts=parts)
            said = f"`{mark['until']}` holds"
        if hops is None:
            raise JourneyError(f"{where} to[{i}]: {card} has no path to where {said}, from where the mark before left "
                               f"it, with {mark.get('answers') or leg.get('answers') or 'the node defaults'}")
        if parts is not None:
            held = sorted(set(split.parts) - set(parts))
            noted.append({"card": card, "mark": i, "walked": sorted(parts), "held": held,
                          "at_entry": [p for p in held if p not in walked]})
            walked |= set(parts)
        seg, _ = cp.steps_of(j, hops, {card: wants}, real=True)
        steps += seg
        if hops:
            state = hops[-1].after
    return steps, ctx, g.values(state), noted


def plan(j: cp.Journey, jd: Journey, place: dict, has_agent: bool, window: str, mode: str = "",
         texts: Optional[dict] = None, shell=None) -> JourneyPlan:
    """The journey's steps from `place`: each `reach:` as the shell's presses, each card to its marks. The same
    arguments give the same plan. Without a `shell`, a `reach:` adds no step and is listed as `unexpanded` (resolve
    and the gate count a journey's holds before any app exists)."""
    if window not in ("wide", "compact"):
        raise JourneyError(f"window is wide or compact, not {window!r}")
    j = j.for_destination(jd.name)
    texts = {**jd.texts, **(texts or {})}
    facts = {"mode": mode, "window": window} if mode else {"window": window}
    steps, cards, contexts, finals, unexpanded, parts = [], [], {}, {}, [], []
    at = dict(place)
    for i, leg in enumerate(jd.legs):
        where = f"{jd.name} path[{i}]"
        if "reach" in leg:
            screen = str(leg["reach"])
            if shell is None:
                unexpanded.append(screen)
            else:
                steps += _reach(shell, at, screen, has_agent, window)
            at = {**at, "screen": screen}
            continue
        seg, ctx, vals, noted = _card_leg(j, leg, facts, where)
        parts += [{**n, "leg": i} for n in noted]
        card = str(leg["card"])
        steps += seg
        if card not in cards:
            cards.append(card)
        contexts[card], finals[card] = ctx, vals
        surface = (j.graph(card).m.blocks.get("surface") or {}) if hasattr(j.graph(card).m, "blocks") else {}
        at = {**at, "screen": str(surface.get("screen") or at.get("screen") or "")}
    for n, s in enumerate(steps, 1):
        s.n = n
    cp.mark_settle(steps)
    missing = sorted({s.text_key for s in steps if s.text_key and s.text_key not in texts})
    if missing:
        raise JourneyError(f"{jd.name}: the plan types into {missing}, texts the model does not hold; the journey's "
                           "`texts:` gives them")
    last = str(jd.legs[-1]["card"])
    g = j.graph(last)
    ends = g.guard(jd.ends, f"{jd.name} ends")
    if not ends(tuple(finals[last].get(n, "-") if g.m.kind[n] != "snapshot" else "-" for n in g.m.slots)):
        raise JourneyError(f"{jd.name}: the path ends in a state of {last} where `ends:` ({jd.ends}) does not hold")
    trace = cp.Trace(jd.name, cards, contexts, {}, sorted({s.text_key for s in steps if s.text_key}), steps, finals)
    return JourneyPlan(jd.name, dict(place), has_agent, window, trace, unexpanded, parts)


def parts_line(n: dict) -> str:
    """One mark of a card explored in parts, as the plan says it: the parts walked, and the parts held."""
    held = [f"{h} as at entry" if h in n["at_entry"] else f"{h} as an earlier mark left it" for h in n["held"]]
    return (f"{n['card']} is explored in parts: path[{n['leg']}] to[{n['mark']}] walks {', '.join(n['walked'])}"
            + (f"; holds {', '.join(held)} (no step there; drawn as it stood)" if held else ""))


def print_plan(p: JourneyPlan, texts: Optional[dict] = None, out: Callable = print) -> None:
    c = p.counts()
    out(f"journey: {p.name}   starts on: {p.place.get('screen')}   window: {p.window}   "
        f"cards: {' -> '.join(p.trace.cards)}")
    for line in p.trace.lines(texts):
        out(line)
    for card, insts in p.not_asked().items():
        for inst, gap in insts.items():
            out(f"not asked of the app: {card} `{inst}` (code gap `{gap}`)")
    for n in p.parts:
        out(parts_line(n))
    if p.unexpanded:
        out(f"not expanded (no shell part): reach {', '.join(p.unexpanded)}")
    out(f"counts: {c['steps']} steps; {c['person']} the person takes, {c['navigation']} of them navigation; "
        f"{c['app']} the app's own; {c['node']} answers of the node")


# ─── where the app stands ────────────────────────────────────────────────────

def _part(name: str):
    try:
        return getattr(ports.host(), name)
    except Exception:  # noqa: BLE001 — an adapter that does not import is a part that is not there
        return None


def opening(shell, has_agent: bool) -> dict:
    """Where a signed-in app opens, as the host's shell says it."""
    try:
        got = shell.opening(has_agent)
    except Exception as e:  # noqa: BLE001
        raise JourneyError(f"the host's shell.opening raised {type(e).__name__}: {e}") from None
    if not isinstance(got, dict) or not got.get("screen"):
        raise JourneyError(f"the host's shell.opening answered {got!r}, not a place with a `screen`")
    return {str(k): str(v) for k, v in got.items()}


def place_now(shell, device: str, drv) -> dict:
    """Where the app stands: the host's `shell.place`, else the screen the app says it is on."""
    fn = getattr(shell, "place", None) if shell is not None else None
    try:
        got = fn(device, drv) if fn is not None else {"screen": drv.screen()}
    except Exception:  # noqa: BLE001 — a read mid-transition is not an answer
        return {}
    return {str(k): str(v) for k, v in (got or {}).items()}


def at_place(now: dict, want: dict) -> bool:
    """`now` is `want`: every member `want` names that `now` says too is the same, and the screens are."""
    return bool(now.get("screen")) and all(now.get(k) == v for k, v in want.items() if k in now or k == "screen")


def settle_place(shell, device: str, drv, want: dict, seconds: float, sleep=time.sleep, now=time.monotonic) -> dict:
    """Where the app stands once it stands at `want`, or the last place read when `seconds` have passed: a leg's
    first run ends as the app opens itself, so the place is read until it is the opening one, never taken once."""
    end, got = now() + seconds, {}
    while True:
        got = place_now(shell, device, drv)
        if at_place(got, want) or now() >= end:
            return got
        sleep(0.5)


# ─── the node, afterwards ────────────────────────────────────────────────────

def fill(text: Any, values: dict) -> Any:
    """`{name}` in a text, from the run's values (a seed's, a text the run typed); a text that names none is as is."""
    if not isinstance(text, str):
        return text
    return re.sub(r"\{(\w+)\}", lambda m: str(values[m.group(1)]) if m.group(1) in values else m.group(0), text)


def check_holds(holds: list, values: dict, sessions: dict, get: Callable) -> list[dict]:
    """Every hold, against the host it names (`node` by default, or any host the seed made, `peer`): pass, fail or
    unreadable, each with what was read. `{name}` in a route, a pick or a wanted value is the run's value;
    `sessions` is host -> (url, owner session)."""
    from ciris_harness import card_drive as dr  # noqa: PLC0415
    out, cache = [], {}
    for h in holds:
        read, path_pick = fill(str(h["read"]), values), fill(str(h["pick"]), values)
        host = str(h.get("host", "node"))
        row = {"read": read, "host": host, "pick": path_pick, "says": h.get("says", "")}
        if re.search(r"\{\w+\}", read + path_pick):
            out.append({**row, "result": "unreadable", "why": "a `{name}` in it names no value of this run"})
            continue
        url, token = sessions.get(host) or (None, None)
        if not url:
            out.append({**row, "result": "unreadable", "why": f"this run has no {host} to read"})
            continue
        if h.get("auth") == "owner" and not token:
            out.append({**row, "result": "unreadable", "why": "the route needs the owner's session and none was taken"})
            continue
        verb, route = read.split(" ", 1)
        key = (url, route, h.get("auth"))
        if key not in cache:
            cache[key] = get(f"{url.rstrip('/')}{route}", token if h.get("auth") == "owner" else None)
        status, doc = cache[key]
        if status is None or not 200 <= int(status) < 300:
            out.append({**row, "result": "fail", "why": f"{verb} {route} answered {status}: {str(doc)[:200]}"})
            continue
        got = dr.pick(doc, path_pick)
        if "is" in h:
            want = fill(h["is"], values)
            ok, exp = got == want, f"is {want!r}"
        elif "is_not" in h:
            ok, exp = got != h["is_not"], f"is not {h['is_not']!r}"
        elif "in" in h:
            ok, exp = got in h["in"], f"is one of {h['in']}"
        else:
            ok, exp = got is not None, "is present"
        out.append({**row, "result": "pass" if ok else "fail", "got": got, "why": f"{path_pick} {exp}, got {got!r}"})
    return out


def settle_holds(holds: list, values: dict, sessions: dict, get: Callable, seconds: float,
                 sleep: Callable = time.sleep, now: Callable = time.monotonic) -> list[dict]:
    """The holds, read until none fails or `seconds` have passed."""
    end = now() + seconds
    while True:
        rows = check_holds(holds, values, sessions, get)
        if not any(r["result"] == "fail" for r in rows) or now() >= end:
            return rows
        sleep(2.0)


def then_rows(then: list, values: dict, sessions: dict, reader, seconds: float, **clock) -> list[dict]:
    """What follows the person's task (`then:`): a call over the API, then its holds, each recorded apart from the
    task's own. A call that did not happen makes its holds `unreadable`, never `fail`: they say nothing of the app."""
    out = []
    for t in then:
        row: dict = {"says": t.get("says", ""), "did": None, "holds": []}
        do = t.get("do")
        if do:
            verb, route = fill(str(do["call"]), values).split(" ", 1)
            host = str(do.get("host", "node"))
            url, token = sessions.get(host) or (None, None)
            status, body = reader.call(verb, f"{url.rstrip('/')}{route}", token, do.get("body")) if url else \
                (None, f"this run has no {host}")
            row["did"] = {"call": f"{verb} {route}", "host": host, "status": status, "answer": str(body)[:300]}
            if status is None or not 200 <= int(status) < 300:
                row["did"]["result"] = "fail" if url else "unreadable"
                row["holds"] = [{"read": h.get("read"), "host": h.get("host", "node"), "says": h.get("says", ""),
                                 "result": "unreadable", "why": f"{verb} {route} answered {status}"}
                                for h in t.get("holds") or []]
                out.append(row)
                continue
            row["did"]["result"] = "pass"
        row["holds"] = settle_holds(list(t.get("holds") or []), values, sessions, reader.get, seconds, **clock)
        out.append(row)
    return out


# ─── the run ─────────────────────────────────────────────────────────────────

@dataclass
class Seeded:
    values: dict = field(default_factory=dict)
    sessions: dict = field(default_factory=dict)
    shown: list = field(default_factory=list)
    notes: list = field(default_factory=list)
    down: Optional[Callable] = None


def _seeded(got) -> Seeded:
    """What the host's seed part made, as the engine reads it: attributes or a mapping."""
    def at(k, default):
        v = got.get(k, default) if isinstance(got, dict) else getattr(got, k, default)
        return default if v is None else v
    shown = []
    for s in at("shown", None) or at("shown_by", []):
        if isinstance(s, dict):
            shown.append({"screen": str(s.get("screen") or ""), "tag": str(s.get("tag") or ""),
                          "text": str(s.get("text") or "")})
        elif isinstance(s, (list, tuple)) and len(s) == 3:
            shown.append({"screen": str(s[0]), "tag": str(s[1]), "text": str(s[2])})
    return Seeded({str(k): str(v) for k, v in dict(at("values", {})).items()},
                  {str(k): tuple(v) for k, v in dict(at("sessions", {})).items()}, shown,
                  [str(n) for n in at("notes", [])], at("down", None))


def run_values(args) -> dict:
    """What the seed part is told of the run: the leg's values (`--leg-values`, a JSON file the leg writes: its
    test and node URLs, its work directory and the host's own `vars`), over the command line's URLs."""
    out = {"test_url": args.test_url, "node_url": getattr(args, "node_url", None) or ""}
    lv = getattr(args, "leg_values", None)
    if lv:
        try:
            out.update(json.loads(Path(lv).read_text(encoding="utf-8")))
        except (OSError, ValueError) as e:
            raise JourneyError(f"--leg-values {lv}: {e}") from None
    return out


def cmd_plan(args, texts: dict) -> int:
    """`plan <journey>`: from where a signed-in app opens, as the host's shell says; without one, the card legs
    only, and the `reach:` legs listed as not expanded."""
    j = cp.Journey().for_destination(args.destination)
    try:
        jd = load(j, args.destination)
        shell = _part("shell")
        has_agent = (args.mode or "node") == "agent"
        window = getattr(args, "window", None) or window_of()
        place = opening(shell, has_agent) if shell is not None else {"screen": ""}
        p = plan(j, jd, place, has_agent, window, args.mode or "", texts, shell)
        bad = check_seeds(jd)
        if bad:
            raise JourneyError(f"{jd.name}: " + "; ".join(bad))
    except cp.PlanError as e:
        print(f"FAIL {e}")
        return 1
    if args.json:
        print(json.dumps(p.as_dict(), indent=1, sort_keys=True, default=str))
    else:
        print_plan(p, {**jd.texts, **texts})
    return 0


def cmd_run(args, texts: dict) -> int:  # noqa: PLR0915 — one run, top to bottom, as first_run.cmd_run is
    """`run <journey>`: the app stands where it opens; the seed is made; the plan is made from there; the run is
    filmed and driven; it waits for the screen the person lands on; the node is read. One record."""
    from ciris_harness import capture as cap  # noqa: PLC0415
    from ciris_harness import card_drive as dr  # noqa: PLC0415
    from ciris_harness import first_run as fr  # noqa: PLC0415
    from ciris_harness import run_record as rr  # noqa: PLC0415
    from ciris_harness import run_spec  # noqa: PLC0415
    from ciris_harness import scroll_reach as sr  # noqa: PLC0415

    j = cp.Journey().for_destination(args.destination)
    rec = rr.Recorder("run", {"destination": args.destination, "journey": True, "mode": args.mode,
                              "texts": dict(texts), "from_here": bool(getattr(args, "from_here", False))},
                      secrets=rr.secret_texts(texts))
    seeded: Optional[Seeded] = None
    clips = camera = timeline = pace = reach = None
    sink: dict = {}
    verdict, why = "error", ""
    reader = fr._node_reader()
    try:
        jd = load(j, args.destination)
        spec = run_spec.load(args.spec) if getattr(args, "spec", None) else None
        fr._spec_record(rec, spec, args)
        device = getattr(args, "device", None) or next(iter((spec or {}).get("devices") or {}), "app")
        texts = {**jd.texts, **texts}
        rec.doc["request"]["texts"] = dict(texts)
        drv = fr._screen(args.test_url)
        shell = _part("shell")
        has_agent = (args.mode or "node") == "agent"
        window = getattr(args, "window", None) or window_of()
        if shell is None and any("reach" in leg for leg in jd.legs):
            raise JourneyError(f"{jd.name}: its path reaches {[leg['reach'] for leg in jd.legs if 'reach' in leg]}, "
                               "and the host registers no `shell` part to say how a person gets there")
        opens = opening(shell, has_agent) if shell is not None else place_now(None, device, drv)
        place = settle_place(shell, device, drv, opens, OPENING_S)
        rec.doc["start"] = {"place": place, "opening": opens, "at_opening": at_place(place, opens),
                            "has_agent": has_agent, "window": window, "needs": jd.needs}
        if not at_place(place, opens) and not getattr(args, "from_here", False):
            raise JourneyError(f"`needs: {jd.needs}`: the app stands on {place or 'no screen'}, and a signed-in app "
                               f"opens on {opens}; a journey is measured from where the app opens")
        start_place = place if getattr(args, "from_here", False) else opens
        seeded = Seeded()
        if jd.seeds:
            part = _part("seed")
            if part is None or not callable(getattr(part, "make", None)):
                rec.doc["seed"] = {"seeds": jd.seeds, "status": "unimplemented",
                                   "why": "the host registers no `seed` part (harness_ports.register(seed=...))"}
                verdict, why = "unimplemented", f"{jd.name} seeds {jd.seeds}, and the host registers no `seed` part"
                raise _Stop()
            bad = check_seeds(jd, part)
            if bad:
                raise JourneyError(f"{jd.name}: " + "; ".join(bad))
            try:
                seeded = _seeded(part.make(list(jd.seeds), run_values(args)))
            except JourneyError:
                raise
            except Exception as e:  # noqa: BLE001 — the host's seed did not make what the journey starts from
                rec.doc["seed"] = {"seeds": jd.seeds, "status": "error", "why": f"{type(e).__name__}: {e}"}
                raise JourneyError(f"the seed could not be made: {type(e).__name__}: {e}") from None
        if "node" not in seeded.sessions and getattr(args, "node_url", None):
            seeded.sessions["node"] = (args.node_url.rstrip("/"),
                                       reader.login(args.node_url, texts.get("username", ""), texts.get("password", "")))
        rec.secrets = tuple(set(rec.secrets) | {str(v[1]) for v in seeded.sessions.values() if v and v[1]})
        rec.doc["seed"] = {"seeds": jd.seeds, "status": "pass", "values": dict(seeded.values),
                           "notes": list(seeded.notes)}
        p = plan(j, jd, start_place, has_agent, window, args.mode or "", texts, shell)
        rec.provenance(j)
        rec.doc["plan"] = p.as_dict()
        rec.doc["counts"] = p.counts()
        print_plan(p, texts)
        for s in seeded.shown:
            if s["screen"] and s["screen"] != start_place.get("screen"):
                continue
            last = dr.wait_drawn(drv, s["tag"], s["text"], SEED_SHOWN_S)
            if last is not None:
                raise JourneyError(f"the seed made {s['tag']}" + (f" saying {s['text']!r}" if s["text"] else "")
                                   + f", and the screen had it {last} {SEED_SHOWN_S:.0f} s after the seed")

        def arrive(st) -> None:
            want = st.other.get("arrive")
            if want:
                end, got = time.monotonic() + args.timeout, ""
                while True:
                    got = place_now(shell, device, drv).get("screen", "")
                    if got == want:
                        return
                    if time.monotonic() >= end:
                        raise dr.DriveFailure(f"step {st.n} ({st.label}): the press reaches {want}; the app is on "
                                              f"{got or 'no screen'}")
                    time.sleep(0.25)

        # THE SPEC'S DISPLAY NAME (CIRISHarness#95), through the host's `display_name` part, as a first run applies
        # it: once, for the device this run drives. Here, and not earlier: the app is owned and stands where it
        # opens, the seed is made and drawn, so nothing this run does before its first step can replace the name;
        # and the camera and the clip have not started, so every frame shows it. Recorded and not judged, as in a
        # first run: `pass`, or `error` with the part's words. Before this a journey only recorded the name
        # (`unimplemented`), and a filmed journey showed the owner as the first run's test label.
        if spec is not None:
            rec.doc["display_names"] = {**rec.doc.get("display_names", {}),
                                        **cap.run_display_names(spec, {device: drv}, args)}
        timeline = cap.Timeline()
        hooks: list = [arrive]
        if spec is not None and getattr(args, "capture", None) in ("stills", "marketing"):
            camera = fr._camera(spec, args, "run", {device: drv}, device, only=getattr(args, "device", None) or None)
            if camera is not None:
                hooks.append(camera.after_step)
        if getattr(args, "capture", None) in ("clips", "marketing"):
            clips = cap.Clips(Path(args.capture_dir or "capture") / cap.CLIPS_DIR, {device: drv}, spec,
                              limit_s=args.clip_limit_s)
            clips.start(timeline)
            hooks.append(clips.after_step)
        pace, said = fr._pace(spec, args)
        if said is not None:
            rec.doc["pace"] = said
        reach = sr.from_args(args, drv, device=device)
        if reach is not None:
            hooks.append(reach.after_step)       # before the hold: a filmed run does not hold a screen being scrolled
        if pace is not None:
            hooks.append(pace.after_step)
        d = dr.DeviceDriver(drv, name=device, timeout=args.timeout, strict=not args.lenient, texts=texts,
                            node=reader, log=print)
        sink["report"] = d.report
        # A FILM HAS A FIRST AND A LAST SCREEN: one hold before the first step (the person looks), and after the last
        # the screen the person lands on, then `pace.end_s`. They are the film's: no step's seconds count them.
        opening_hold = pace.step_s if pace is not None else 0.0
        if opening_hold:
            time.sleep(opening_hold)
        if reach is not None:
            reach.after_step(None)                 # the screen the journey opens on, before its first step
        t0 = time.monotonic()
        d.run(p.steps, after_step=lambda st: [h(st) for h in hooks])
        wall = time.monotonic() - t0
        values = {**texts, **seeded.values}
        get = reader.get
        holds = None
        if jd.ends_on:
            tag, text = jd.ends_on["tag"], fill(jd.ends_on["text"], values)
            last = dr.wait_drawn(drv, tag, text, args.timeout)
            rec.doc["ends_on"] = {"tag": tag, "text": text, "drawn": last is None, "last": last}
            if last is not None:
                raise dr.DriveFailure(f"the journey ends on `{tag}`" + (f" saying {text!r}" if text else "")
                                      + f"; after the last step the screen had it {last}")
        else:
            # no tag to wait for: the end is the node holding what the destination says, read before the clip stops
            holds = settle_holds(jd.holds, values, seeded.sessions, get, args.settle)
            rec.doc["ends_on"] = {"tag": None, "drawn": None, "why": "no `ends_on:`; the clip ends once the holds "
                                  "are read"}
        end_s = float((cap.run_pace(spec, getattr(args, "capture", None)) or {}).get("end_s") or 0) \
            if pace is not None else 0.0
        if end_s and pace.deadline is not None:
            end_s = round(min(end_s, max(0.0, pace.deadline - time.monotonic())), 3)
        if end_s:
            time.sleep(end_s)
        if camera is not None:
            for s_ in camera.finish():          # the `end` stills: the screen the person landed on
                timeline.mark(s_["name"], "still", s_["device"], status=s_["status"], step=s_["step"])
        if clips is not None:
            m = clips.stop()
            rec.doc["clips"] = {"dir": str(clips.out), "status": m["status"], "clips": len(m["clips"]),
                                "verified": sum(1 for c in m["clips"] if c.get("verified") is True)}
            clips = None
        rec.doc["timing"] = {
            "says": "steps_s is each step's own seconds, summed: what the app and the node took, with no hold in it. "
                    "wall_s is the first step to the last as driven, holds included.",
            "steps_s": round(sum(float(s.get("seconds") or 0) for s in d.report.steps), 2), "wall_s": round(wall, 2),
            "pace_held_s": pace.held_s if pace is not None else 0.0, "opening_hold_s": opening_hold,
            "end_hold_s": end_s}
        if holds is None:
            holds = settle_holds(jd.holds, values, seeded.sessions, get, args.settle)
        holds += [{"read": None, "result": "unreadable", "why": u} for u in jd.unreadable]
        d.report.holds = holds
        further = then_rows(jd.then, values, seeded.sessions, reader, args.settle)
        rec.doc["then"] = further
        bad = [h for h in holds if h["result"] == "fail"]
        bad_then = [h for t in further for h in t["holds"] if h["result"] == "fail"]
        if bad:
            verdict, why = "fail", "the node does not hold what the journey says: " + "; ".join(
                f"{h['read']} {h['why']}" for h in bad)
        elif bad_then:
            verdict, why = "fail", "the person's task held, and what follows it did not: " + "; ".join(
                f"{h['read']} on the {h['host']} {h['why']}" for h in bad_then)
        else:
            verdict = "pass"
        if reach is not None:
            reach.after_step(None)                 # the screen the person lands on is swept too
            rec.doc["scroll_reach"] = reach.as_dict()
            said_reach, why_reach = reach.verdict()
            if verdict == "pass" and said_reach != "pass":
                verdict, why = said_reach, why_reach
        filmed = (rec.doc.get("clips") or {}).get("status")
        if verdict == "pass" and filmed not in (None, "pass"):
            verdict, why = "error", f"the journey held and its clip did not: clips {filmed}"
    except _Stop:
        pass
    except dr.DriveFailure as e:
        verdict, why = "fail", str(e)
    except Exception as e:  # noqa: BLE001 — recorded with its type, never a traceback the record does not hold
        verdict, why = "error", f"{type(e).__name__}: {e}"
    finally:
        rep = sink.get("report")
        if rep is not None:
            rec.doc["steps"], rec.doc["warnings"] = list(rep.steps), list(rep.warnings)
            rec.doc["holds"] = list(rep.holds)
        if pace is not None:
            rec.doc["pace"] = {**pace.as_dict(), "end_s": (rec.doc.get("timing") or {}).get("end_hold_s", 0.0)}
        if clips is not None:                      # stopped before its end: what was filmed is kept
            m = clips.stop()
            rec.doc["clips"] = {"dir": str(clips.out), "status": m["status"], "clips": len(m["clips"]),
                                "verified": sum(1 for c in m["clips"] if c.get("verified") is True)}
        if timeline is not None and getattr(args, "capture_dir", None):
            if camera is not None:
                for s_ in camera.finish():
                    if not any(c.get("name") == s_["name"] and c.get("kind") == "still" for c in timeline.cuts):
                        timeline.mark(s_["name"], "still", s_["device"], status=s_["status"], step=s_["step"])
            timeline.write(Path(args.capture_dir))
        rec.doc["verdict"] = verdict
        rec.verdict(verdict == "pass", why or None)
        fr._write(rec, args, "run", camera)
        if seeded is not None and seeded.down is not None and not getattr(args, "keep_seed", False):
            try:
                seeded.down()
            except Exception as e:  # noqa: BLE001 — undoing the seed never hides the run's own verdict
                print(f"journey: undoing the seed raised {type(e).__name__}: {e}")
    c = rec.doc.get("counts") or {}
    line = (f"{len(rec.doc.get('steps') or [])} of {c.get('steps', '?')} steps driven; {c.get('person', '?')} the "
            f"person takes, {c.get('navigation', '?')} of them navigation; "
            f"{(rec.doc.get('timing') or {}).get('steps_s', '?')} s in the steps")
    print(f"{verdict.upper()} {args.destination}: {line}" + (f"; {why}" if why else ""))
    return 0 if verdict == "pass" else 1


class _Stop(Exception):
    """The run stops before its first step with a verdict already set (a part the host does not register)."""
