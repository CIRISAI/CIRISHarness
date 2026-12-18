"""A card's path to a named end: the trace a run drives, taken from the card and nothing else.

    python3 -m ciris_harness.first_run destinations                # the destinations check
    python3 -m ciris_harness.first_run plan new_id --mode node     # one trace, printed
    python3 -m ciris_harness.first_run cover                       # traces that reach every case of the chain
    python3 -m ciris_harness.first_run chaos --seed 7              # one seeded random walk through the card's branches

WHAT A TRACE IS. The ordered list of what happens on the way to an end, in the explorer's own words
(`check_csd5.Explorer.successors` labels every transition): the person's acts (type into this Field, pick this
Choice option, press this Action), the acts the app performs by itself, and the node's answers the path assumes.
Each step carries the tags it is pressed or seen by (derived from the card, with the card's `was:` tags as the
names today's Kotlin may still draw) and what the card draws after it.

WHERE IT COMES FROM. The card (through `check_csd5.Model` and `check_csd5.Explorer`, reached only through
`csd_engine`, never re-read) and the destinations overlay (`destinations` in the harness configuration; here
`case_overlays/destinations/first_run.yaml`), which holds only what CSD/5 cannot say yet: the named destinations and
what the node must hold after each (CIRISConstitution#274), which acts the app performs by itself, the state in
which a wizard hands off, and the answers a 0.6 node gives a read when the run says nothing else.

HOW A PATH IS CHOSEN. Breadth first from the start the run is given, so the trace is the SHORTEST one that does
what was asked, and the same request gives the same trace (the explorer's successor order is the card's order).
While an act the app performs by itself is possible, the person does nothing: the app goes first. Every node
answer is the happy one (a read answered, a write done) unless the run names another, in order
(`claim=failed,done`: the first claim gets no answer, the next is done). A text the model does not hold (a name,
a password) is asked of the run by the Field's variable and never invented.

A CARD EXPLORED IN PARTS (`csd:parts`, CSD5.md section 7.2) is still one model: the parts are a way to check it, and
the model says they are sound (`check_parts`), or the card is refused with its first problem. A search may be held
to some parts (`parts=`, CardGraph.parts_for); a journey's leg is (journey.py). A first run, a dial, the exits
check, cover and chaos walk the whole card, as before the card was split.

What this does not do: it does not prove the Kotlin draws what the card says (the driver, `card_drive.py`, does
that on a running app), and it cannot plan an answer the card does not model (a text's content, a write's
answer body beyond done/refused/no answer; CSD5.md section 6).
"""

from __future__ import annotations

import random
import re
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable

from ciris_harness import csd_engine as csd5
from ciris_harness import harness_config as hc

READ_OK, READ_FAILED = "ok", "failed"
W_DONE, W_REFUSED, W_FAILED = "done", "refused", "failed"
PERSON = ("edit", "pick", "press", "confirm", "cancel")
#: The kinds of step nobody drives: what the app does by itself (`auto`, `poll`, a `handoff`) and what the node
#: answers (`answer`). The app runs a chain of these at its own speed, whatever the engine is doing.
OWN = ("auto", "poll", "answer", "handoff")
#: Of those, the acts the app performs (the rest are the node's answers).
APP_ACTS = ("auto", "poll")
#: Who takes a step of each kind. The person: their acts, and what the engine does in their place in a dial (reach
#: a screen, read a code off it, agree, wait for something drawn). The app: its own acts (an act the overlay's
#: `auto:` or `poll:` names, since CSD/5 has no member that says an act is the app's) and a hand-off between two of
#: its cards. The node: its answers. `harness`: what the engine does that is no one's act in the task.
BY_KIND = {**{k: "person" for k in (*PERSON, "navigate", "read", "agree", "wait")},
           "auto": "app", "poll": "app", "handoff": "app", "answer": "node", "observe": "harness",
           "signout": "harness"}
BY = ("person", "app", "node", "harness")


def by_of(kind: str) -> str:
    """Who takes a step of `kind` (BY_KIND); a kind it does not know is the person's, as a driven step is."""
    return BY_KIND.get(kind, "person")


def counts(steps) -> dict:
    """What a plan asks of whom: every step; the person's (of them, the shell's presses: `navigation`); the app's
    own; the node's answers. Steps are Step objects or their dicts (a record's)."""
    def get(s, k, default=None):
        return s.get(k, default) if isinstance(s, dict) else getattr(s, k, default)

    def who(s):
        return get(s, "by") or by_of(get(s, "kind") or "")
    person = [s for s in steps if who(s) == "person"]
    return {"steps": len(steps), "person": len(person),
            "navigation": sum(1 for s in person if (get(s, "other") or {}).get("navigation")),
            "app": sum(1 for s in steps if who(s) == "app"),
            "node": sum(1 for s in steps if who(s) == "node")}


class PlanError(Exception):
    """The card, the overlay or the request cannot give a trace; the message says which member."""


# ─── one card as a graph ─────────────────────────────────────────────────────

@dataclass(frozen=True)
class Edge:
    label: str                 # the explorer's own label
    kind: str                  # edit | pick | press | auto | confirm | cancel | answer
    target: tuple
    inst: str | None = None    # the instance an act is on
    value: str | None = None   # the option picked, or `filled` / `blank` for an edit
    member: str | None = None  # the read or write a node answer is for
    outcome: str | None = None  # ok | failed (read); done | refused | failed (write)
    carries: tuple = ()        # ((carried name, value), ...) of a read's answer
    instant: tuple = ()        # ((write, outcome), ...) answered inside a press (a write not in flight)
    leaves: bool = False       # the act leaves the screen


_ANSWERED = re.compile(r"^(\w+) answered \((.*)\)$")


# ─── a card explored in parts ────────────────────────────────────────────────

@dataclass(frozen=True)
class Split:
    """A card explored in parts (`csd:parts`, CSD5.md section 7.2), as the planner reads it. The card model checks
    that the parts are sound (`check_parts`): nothing one part holds is read or changed by another except through a
    declared crossing. So a walk may take the transitions of some parts and hold the others where they stand, and
    it reaches what the whole card reaches there, by the same path (CardGraph.parts_for says which parts)."""
    parts: dict            # part -> frozenset of its elements: ("i", input) or ("v", instance or act)
    crossings: frozenset   # the inputs parts share
    owner: dict            # element -> the parts that list it, in name order
    changes: dict          # element -> the inputs it changes (sets, toggles, asks, calls, drops; a Field's variable)


#: What a plan through a card's parts reads of the card model (csd_engine.OPTIONAL).
PARTS_FUNCTIONS = ("parse_parts", "check_parts", "part_elements")


def split_of(card_id: str, m) -> Split:
    """The parts of a card that declares `csd:parts`, or a PlanError: a card model without the parts functions, or
    parts the model finds unsound (then a walk of some of them would not be the whole card's)."""
    fns = {n: csd5.optional(n) for n in PARTS_FUNCTIONS}
    missing = [n for n, f in fns.items() if f is None]
    if missing:
        raise PlanError(f"{card_id}: the card is explored in parts (`csd:parts`), and the card model has no "
                        f"{missing}, which a plan through its parts reads")
    problems = list(fns["check_parts"](m) or [])
    if problems:
        more = f" (and {len(problems) - 1} more)" if len(problems) > 1 else ""
        raise PlanError(f"{card_id}: its `csd:parts` is not sound, so a walk of some of its parts would not be the "
                        f"whole card's: {problems[0]}{more}")
    parts, crossings, _ = fns["parse_parts"](m)
    els = fns["part_elements"](m)
    owner: dict = {}
    for pid in sorted(parts):
        for k in parts[pid]:
            owner.setdefault(k, []).append(pid)
    return Split({str(p): frozenset(mem) for p, mem in parts.items()}, frozenset(str(c) for c in crossings),
                 {k: tuple(v) for k, v in owner.items()},
                 {k: frozenset(str(x) for x in (e.get("changes") or ())) for k, e in els.items()})


class CardGraph:
    """A card's Model and Explorer, with what the overlay says of its acts. A card explored in parts (`split`) is
    the same whole model: a walk may be held to some of its parts (`parts_for`, `edges(s, parts)`)."""

    def __init__(self, card_id: str, extra: dict | None = None, reg: dict | None = None,
                 cfg: hc.HarnessConfig | None = None):
        extra = extra or {}
        self.id = card_id
        cfg = cfg or hc.current()
        hits = cfg.card_files(card_id)
        if len(hits) != 1:
            raise PlanError(f"{card_id}: expected one card file under {cfg.cards}, found {len(hits)}")
        self.path = hits[0]
        reg = reg or csd5.load_registry(cfg.registry)
        m, err = csd5.load_model(self.path, reg)
        if m is None:
            raise PlanError(f"{card_id}: the card does not load: {err}")
        #: the card's parts (`csd:parts`), or None for a card explored whole. The model is the whole card either
        #: way: a walk that names no parts takes every transition, as on a card that is not split.
        self.split = split_of(card_id, m) if getattr(m, "parts_decl", None) is not None else None
        self.m = m
        self.ex = csd5.Explorer(m)
        self.inputs = (self.m.blocks.get("inputs") or {})
        self.by_id = {i["id"]: i for i in m.instances}
        self.auto = set(extra.get("auto") or [])
        self.poll = set(extra.get("poll") or [])
        self.wait_by = list(extra.get("wait_by") or [])
        self.agent_host = set(extra.get("agent_host") or [])
        #: act -> the tags the screen draws it by, where the act is a slot of a part (a StepFlow's Next, an ItemRow's
        #: Change or Try again) and so derives no tag of its own (CSD/5 gives an Action only `btn_<surface>_<id>`)
        self.drawn_by: dict[str, list[str]] = {
            a: ([t] if isinstance(t, str) else list(t)) for a, t in (extra.get("drawn_by") or {}).items()}
        for a in self.drawn_by:
            if a not in self.by_id or self.by_id[a]["primitive"] != "Action":
                raise PlanError(f"overlay: {card_id} `drawn_by` names `{a}`, which is no Action of the card")
        for a in self.auto | self.poll | set(self.wait_by):
            if a not in self.by_id or self.by_id[a]["primitive"] != "Action":
                raise PlanError(f"overlay: {card_id} `auto` names `{a}`, which is no Action of the card")
        self.leavers = {i["id"] for i in m.instances
                        if any(csd5.has_leave(effs) for _, effs in m._effects(i))}
        self._guards: dict = {}
        self.handoff_src = extra.get("hands_off_when")
        self.handoff = self.guard(self.handoff_src, "hands_off_when") if self.handoff_src else None
        #: card -> (guard source, guard): a card drawn INSIDE this one while the guard holds (CSD-083's step 1 draws the
        #: add-device section, CSD-093). Not a hand-off: the run drives the section there and comes back to this card
        #: in the state it left, and the section's own leaving acts are this card's controls.
        self.embeds: dict[str, tuple[str, Callable]] = {
            str(c): (str(src), self.guard(str(src), f"embeds {c}")) for c, src in (extra.get("embeds") or {}).items()}
        self._instant = {iid for iid, i in self.by_id.items() if i["primitive"] in ("Action", "ConfirmSheet")
                         and any(e.get("issue") in m.writes and e["issue"] not in m.flights
                                 for e in m._walk((i.get("effect") or []) + (i.get("confirm") or [])))}
        #: instance -> the text locals the writes it sends carry (a write is never sent with one blank: the node
        #: would refuse an empty code or name, a refusal the model cannot see, CSD5 section 6 item 4)
        self.sends_text: dict[str, list[str]] = {}
        for i in m.instances:
            texts = []
            for e in m._walk((i.get("effect") or []) + (i.get("confirm") or [])):
                for v in (m.writes.get(e.get("issue")) or {}).get("sends") or []:
                    if v in m.locals and m.locals[v]["type"] == "text":
                        texts.append(v)
            if texts:
                self.sends_text[i["id"]] = texts
        #: instance -> the texts its write may be sent with blank (blank_ok_of)
        self.blank_ok: dict[str, set] = self._blank_ok(extra.get("blank_ok") or {})
        #: instance -> (code gap id, ConfirmSheet or None): what the model draws and the code does not (not_drawn_of)
        self.not_drawn: dict[str, tuple] = self._not_drawn(extra.get("not_drawn") or {})

    def _blank_ok(self, said: dict) -> dict[str, set]:
        """A write is never planned with one of its texts blank, because the node would refuse an empty name and the
        model cannot see that refusal. Two things lift that, per instance and text:

          the card's own guard   the act that sends the write, or an Action that opens the sheet that sends it, is
                                 `enabled:` by a guard that names the text (CSD-103 `add_submit_invite`: `add_key !=
                                 blank or picked = contact`). The card weighed the text blank; where its guard holds
                                 with it blank, the write is sent with it blank.
          the overlay            `blank_ok: {instance: [text, ...]}` in the card's overlay entry, for a card whose
                                 guard does not say it.

        A `blank_ok` naming an instance that is not the card's, or a text that instance does not send, is a
        PlanError."""
        out: dict[str, set] = {}
        m = self.m
        for iid, texts in self.sends_text.items():
            sources = [self.by_id[iid].get("enabled")]
            for a in m.instances:
                if a["primitive"] == "Action" and any(e.get("open") == iid for e in m._walk(a.get("effect") or [])):
                    sources.append(a.get("enabled"))
            for v in texts:
                if any(isinstance(src, str) and re.search(rf"\b{re.escape(v)}\b", src) for src in sources):
                    out.setdefault(iid, set()).add(v)
        if not isinstance(said, dict):
            raise PlanError(f"overlay: {self.id} `blank_ok` is {{instance: [text, ...]}}, not {said!r}")
        for iid, texts in said.items():
            if iid not in self.by_id:
                raise PlanError(f"overlay: {self.id} `blank_ok` names `{iid}`, which is no instance of the card")
            for v in texts if isinstance(texts, list) else [texts]:
                if v not in self.sends_text.get(iid, []):
                    raise PlanError(f"overlay: {self.id} `blank_ok` says `{iid}` may send `{v}` blank, and `{iid}` "
                                    f"sends {self.sends_text.get(iid) or 'no text'}")
                out.setdefault(iid, set()).add(str(v))
        return out

    def gap_ids(self) -> set:
        """The ids of the card's `csd:code_gaps` entries."""
        try:
            gaps = csd5.read_blocks(self.path).get("code_gaps") or []
        except Exception as e:  # noqa: BLE001 — a block that does not parse is the card's finding, said by name
            raise PlanError(f"{self.id}: its csd:code_gaps block does not read: {e}") from None
        return {str(g.get("id")) for g in gaps if isinstance(g, dict) and g.get("id")}

    def _not_drawn(self, said) -> dict[str, tuple]:
        """`not_drawn: {instance: <gap id>}` or `{instance: {gap: <gap id>, under: <ConfirmSheet>}}` in the card's
        overlay entry: an instance the card's model draws and the code does not, by the `csd:code_gaps` entry of
        this card that declares it (with `under:`, only while that sheet is open). The run does not ask the app for
        it, and each step says so (`not_asked`). A gap the card no longer declares is a PlanError: the gap closed,
        so the line goes too."""
        if not said:
            return {}
        if not isinstance(said, dict):
            raise PlanError(f"overlay: {self.id} `not_drawn` is {{instance: <gap id> | {{gap, under}}}}, not {said!r}")
        declared = self.gap_ids()
        out = {}
        for iid, v in said.items():
            gap, under = (v.get("gap"), v.get("under")) if isinstance(v, dict) else (v, None)
            if iid not in self.by_id:
                raise PlanError(f"overlay: {self.id} `not_drawn` names `{iid}`, which is no instance of the card")
            if under is not None and (under not in self.by_id or self.by_id[under]["primitive"] != "ConfirmSheet"):
                raise PlanError(f"overlay: {self.id} `not_drawn` {iid}: `under: {under}` is no ConfirmSheet of the "
                                "card")
            if str(gap) not in declared:
                raise PlanError(f"overlay: {self.id} `not_drawn` says `{iid}` is the code gap `{gap}`, and the card "
                                f"declares no such gap (it declares {sorted(declared) or 'none'}): the gap closed, so "
                                "the line goes too")
            out[str(iid)] = (str(gap), under)
        return out

    # ── guards and values ────────────────────────────────────────────────────

    def guard(self, src: str, where: str) -> Callable[[tuple], bool]:
        before = len(self.m.problems)
        try:
            tree = self.m.guard(src, f"overlay {where}")
        except Exception as e:  # noqa: BLE001 — a malformed guard is the overlay's finding
            raise PlanError(f"{self.id}: {where} `{src}` does not parse: {e}") from None
        new = self.m.problems[before:]
        del self.m.problems[before:]
        if new:
            raise PlanError(f"{self.id}: {where} `{src}`: {new[0]}")
        # Model.fn caches by id(tree): the tree must outlive the function, or a later tree that reuses its id
        # gets this one's function. The gate keeps every tree in the Model; a guard made here is kept here.
        key = (where, src)
        if key not in self._guards:
            self._guards[key] = (tree, self.m.fn(tree))
        return self._guards[key][1]

    def values(self, s: tuple) -> dict[str, str]:
        """The state as name -> value, without the snapshot slots."""
        return {n: s[i] for n, i in self.ex.ix.items() if self.m.kind[n] != "snapshot"}

    def present(self, s: tuple) -> set[str]:
        out = set()
        for inst in self.m.instances:
            if inst["primitive"] == "ConfirmSheet":
                if s[self.ex.sheet_i] == inst["id"]:
                    out.add(inst["id"])
            elif self.m.fn(inst["_present"])(s):
                out.add(inst["id"])
        return out

    def states(self, s: tuple) -> dict[str, str]:
        """StateBlock id -> the one state it is in, for each StateBlock present."""
        out = {}
        for inst in self.m.instances:
            if inst["primitive"] == "StateBlock" and self.m.fn(inst["_present"])(s):
                on = [st for st, g in inst["_states"].items() if self.m.fn(g)(s)]
                if len(on) == 1:
                    out[inst["id"]] = on[0]
        return out

    def start(self, values: dict) -> tuple:
        try:
            return self.ex.initial(values)
        except csd5.CardError as e:
            raise PlanError(str(e)) from None

    # ── edges ────────────────────────────────────────────────────────────────

    def edges(self, s: tuple, parts: Iterable[str] | None = None) -> list[Edge]:
        """Every transition from `s`, classified. A press whose effect sends a write that is not in flight is split
        into one edge per answer (the explorer gives them one label). `parts`: of a card explored in parts, only the
        transitions of those parts (`takes`); None, every transition."""
        out: list[Edge] = []
        split_done: set[str] = set()
        for label, t in self.ex.successors(s):
            e = self._classify(label, t)
            if parts is not None and not self.takes(e, parts):
                continue
            if e.kind in ("press", "auto", "poll", "confirm") and e.inst in self._instant:
                if e.inst not in split_done:
                    split_done.add(e.inst)
                    out += self._split(s, e)
                continue
            out.append(e)
        return out

    # ── parts ────────────────────────────────────────────────────────────────

    def takes(self, e: Edge, parts: Iterable[str]) -> bool:
        """Is `e` a transition of one of `parts`? A node's answer is its read's or its write's; an act is its
        Action's, Field's, Choice's or ConfirmSheet's. On a card explored whole, and for an element no part lists,
        yes."""
        if self.split is None:
            return True
        got = self.split.owner.get(("i", e.member) if e.kind == "answer" else ("v", e.inst))
        return got is None or any(p in parts for p in got)

    def parts_for(self, acts: Iterable[str] = (), guards: Iterable[str] = (), wants: "Wants | None" = None,
                  at: tuple | None = None) -> frozenset | None:
        """The parts a walk must take to find the path the whole card gives, or None for a card explored whole.

        They are the parts of the acts it goes through, of every name the guards read (a def opened) and of every
        answer and local it wants; the parts of the acts the app performs by itself (`auto:`), since while one is
        possible the person does nothing, and the whole card would take it; the part of a sheet open in `at`, the
        state the walk starts from (an earlier mark left it open), since while it is open nothing else is pressed;
        then, until none is added, every part that changes a crossing one of them lists. A name no part lists, or a
        guard that does not parse, walks every part. What else is held where it stands: a held part takes no
        transition, so the path is the whole card's (the shortest path never takes a transition its goal does not
        need) and so is every state on it."""
        sp = self.split
        if sp is None:
            return None
        every = frozenset(sp.parts)
        els = {("v", str(a)) for a in list(acts) + sorted(self.auto)}
        if at is not None and at[self.ex.sheet_i] != "none":
            els.add(("v", str(at[self.ex.sheet_i])))
        for src in guards:
            names = self._guard_inputs(src)
            if names is None:
                return every
            els |= {("i", n) for n in names}
        if wants is not None:
            els |= {("i", n) for n in list(wants.locals) + list(wants.seqs)}
            els |= {("i", n.split(".", 1)[0]) for n in wants.carries}
        active: set = set()
        for k in els:
            got = sp.owner.get(k)
            if got is None:
                return every
            active |= set(got)
        while True:
            listed = {c for c in sp.crossings if any(("i", c) in sp.parts[p] for p in active)}
            more = {p for k, ch in sp.changes.items() if ch & listed for p in sp.owner.get(k, ())} - active
            if not more:
                return frozenset(active)
            active |= more

    def _guard_inputs(self, src: str) -> set | None:
        """The inputs a guard reads, its defs opened (`contacts.rows` is `contacts`); None when it does not parse."""
        defs = dict(getattr(self.m, "defs_src", None) or
                    {str(k): str(v) for k, v in (self.inputs.get("defs") or {}).items()})
        out: set = set()
        todo, seen = [str(src)], set()
        while todo:
            try:
                names = csd5.guard_names(csd5.parse_guard(todo.pop()))
            except Exception:  # noqa: BLE001 — a guard the model cannot read is walked through every part
                return None
            for n in names:
                base = str(n).split(".", 1)[0]
                if base in defs:
                    if base not in seen:
                        seen.add(base)
                        todo.append(defs[base])
                else:
                    out.add(base)
        return out

    def _classify(self, label: str, t: tuple) -> Edge:
        head, _, rest = label.partition(" ")
        if head == "press":
            kind = "auto" if rest in self.auto else "poll" if rest in self.poll else "press"
            return Edge(label, kind, t, inst=rest, leaves=rest in self.leavers)
        if head == "pick":
            inst, _, val = rest.partition(".")
            return Edge(label, "pick", t, inst=inst, value=val)
        if head in ("type", "retype", "clear"):
            return Edge(label, "edit", t, inst=rest, value="blank" if head == "clear" else "filled")
        if head in ("confirm", "cancel"):
            return Edge(label, head, t, inst=rest)
        m = _ANSWERED.match(label)
        if m:
            carries = tuple(tuple(kv.split("=", 1)) for kv in m.group(2).split(", ") if kv)
            return Edge(label, "answer", t, member=m.group(1), outcome=READ_OK, carries=carries)
        for suffix, member_kind, outcome in ((" fails", "read", READ_FAILED), (" gets no answer", "write", W_FAILED),
                                             (" is done", "write", W_DONE), (" is refused", "write", W_REFUSED)):
            if label.endswith(suffix):
                return Edge(label, "answer", t, member=label[: -len(suffix)], outcome=outcome)
        raise PlanError(f"{self.id}: the explorer labelled a transition `{label}`, which this planner does not know")

    def _split(self, s: tuple, e: Edge) -> list[Edge]:
        inst = self.by_id[e.inst]
        out = []
        effs = inst.get("effect") or []
        if e.kind == "confirm":
            closed = list(s)
            closed[self.ex.sheet_i] = "none"          # as the explorer does: the sheet closes, then its confirm runs
            s, effs = tuple(closed), inst.get("confirm") or []
        for outcomes, t in self._expand(effs, s):
            label = e.label + "".join(f" ({w} {o})" for w, o in outcomes)
            out.append(Edge(label, e.kind, self.ex.norm(t), inst=e.inst, leaves=e.leaves, instant=tuple(outcomes)))
        return out

    def _expand(self, effs: list, s: tuple) -> list[tuple[tuple, tuple]]:
        ex, m = self.ex, self.m
        out: list[tuple[tuple, tuple]] = [((), s)]
        for e in effs:
            nxt = []
            for oc, t in out:
                if csd5.effect_kind(e) == "issue" and e["issue"] not in m.flights:
                    w = e["issue"]
                    branches = [(W_FAILED, e.get("on_fail") or [])]
                    branches.append((W_DONE, None))
                    if "on_refused" in e:
                        branches.append((W_REFUSED, e["on_refused"] or []))
                    for name, br in branches:
                        if br is None:
                            nxt += [(oc + ((w, W_DONE),), u) for u in ex.run_ok(e, t)]
                        else:
                            nxt += [(oc + ((w, name),) + uoc, u) for uoc, u in self._expand(br, t)]
                else:
                    nxt += [(oc, u) for u in ex.apply(e, t)]
            out = nxt
        return out

    # ── tags ─────────────────────────────────────────────────────────────────

    def tags_of(self, iid: str, option: str | None = None, state: str | None = None) -> list[str]:
        """The names an instance is drawn by: its derived tag first, then the card's `was:` tags for it."""
        inst = self.by_id[iid]
        derived = dict(self.m.tags(inst))
        prim = inst["primitive"]
        was = inst.get("was")
        if prim == "Choice":
            base = f"{self.m.prefix_of(inst)}_{self.m.surface}_{inst['id']}"
            out = [f"{base}.{option}"] if option else [t for _, t in self.m.tags(inst)]
            olds = [was] if isinstance(was, str) else list(was or []) if not isinstance(was, dict) else []
            out += [o for o in olds if option is None or csd5.option_owns(o, option)]
            if option:
                # A Choice whose options are drawn one per row of data (CSD-103's picker: a row per contact) is
                # claimed by a KEYED `was:` family (`row_community_add_contact_$key`), which no one option owns. The
                # family is then every option's tag: the driver takes the row that is drawn.
                out += [o for o in olds if "$" in o and o not in out]
            return out
        if iid in self.drawn_by and not state:
            return list(self.drawn_by[iid])
        slot = state or ""
        out = [derived[slot]] if slot in derived else []
        if isinstance(was, dict):
            old = was.get(slot or "root")
            out += [old] if isinstance(old, str) else list(old or [])
        elif was and not slot:
            out += [was] if isinstance(was, str) else list(was)
        elif isinstance(was, list) and slot:
            out += [o for o in was if o.endswith(slot)]   # a sheet named by its old slots: the one for this slot

        return out

    def route(self, member: str) -> dict | None:
        body = self.m.reads.get(member) or self.m.writes.get(member) or {}
        via = body.get("via")
        if not isinstance(via, dict):
            return None
        return {"verb": str(via["verb"]).upper(), "path": str(via["path"]),
                "host": "agent" if member in self.agent_host else "node"}


# ─── the overlay ─────────────────────────────────────────────────────────────

@dataclass
class Destination:
    name: str
    says: str
    origins: dict[str, list[dict]]           # wizard (or single) card -> the contexts it runs in
    answers: dict
    ends_src: str
    holds: list[dict]
    unreadable: list[str]
    #: {card, until, answers}: the card the origin embeds, driven on the way to `until` (a guard over that card)
    #: before the origin goes on; None for a destination with no section
    section: dict | None = None
    #: the destination's own mapping, as the overlay gives it (a journey's members are read from it, journey.py)
    body: dict = field(default_factory=dict)
    #: the overlay file that declares it
    source: Path | None = None

    @property
    def journey(self) -> bool:
        """A journey: a task across cards with a `path:` (journey.py), planned from where the app stands."""
        return "path" in self.body


@dataclass
class Overlay:
    path: Path
    doc: dict
    chain: str | None
    destinations: dict[str, Destination]
    other_ends: dict[str, dict]
    #: one Overlay per file when the destinations are several files (a directory, or a list); [] for one file. The
    #: merged overlay lists every destination; each destination is planned with its OWN file's `cards:` and `node:`
    #: (Journey.for_destination), since two files may say different things of one card.
    parts: list = field(default_factory=list)
    #: the members two files give differently (`cards.CSD-005 (b.yaml)`); [] when the files merge cleanly
    conflicts: list = field(default_factory=list)

    @property
    def files(self) -> list[Path]:
        return [p.path for p in self.parts] if self.parts else [self.path]

    def part_of(self, name: str) -> "Overlay":
        """The overlay of the file that declares destination `name` (this one, for a single file)."""
        for p in self.parts:
            if name in p.destinations:
                return p
        return self

    def card_extra(self, card_id: str) -> dict:
        return dict((self.doc.get("cards") or {}).get(card_id) or {})

    def node_default(self, card_id: str) -> dict:
        return dict((self.doc.get("node") or {}).get(card_id) or {})

    def observations(self) -> list[dict]:
        """`observe:` rows, `{drawn: <tag>, answers: {...}, says}`: what the app shows before a run is planned, and
        the answers that follow from it. A node's answer the request cannot know (does THIS node offer a provider
        on THIS platform) is looked at, never assumed."""
        rows = self.doc.get("observe") or []
        for r in rows:
            if not isinstance(r, dict) or not r.get("drawn") or not isinstance(r.get("answers", {}), dict):
                raise PlanError(f"overlay: an `observe:` row is {{drawn: <tag>, answers: {{...}}}}, not {r!r}")
        return [{"drawn": str(r["drawn"]), "says": str(r.get("says") or ""),
                 "answers": {str(k): (v if isinstance(v, list) else _norm(v)) for k, v in (r.get("answers") or {}).items()}}
                for r in rows]


def overlay_files(where) -> list[Path]:
    """The overlay files `where` names: a file; a directory (every `*.yaml` and `*.yml` in it, in name order, not
    below it); or a list of those. Nothing found is a PlanError naming where."""
    items = list(where) if isinstance(where, (list, tuple)) else [where]
    out: list[Path] = []
    for p in items:
        p = Path(p)
        if p.is_dir():
            out += sorted(x for x in p.iterdir() if x.is_file() and x.suffix in (".yaml", ".yml"))
        elif p.is_file():
            out.append(p)
        else:
            raise PlanError(f"no destinations overlay at {p}")
    if not out:
        raise PlanError(f"no destinations overlay file in {', '.join(str(p) for p in items)}")
    return out


def load_overlay(path=None, cfg: hc.HarnessConfig | None = None) -> Overlay:
    """The destinations overlay at `path`, else the configuration's `destinations`: one file, a directory of them,
    or a list (overlay_files). Several files make one overlay of every destination: a destination's name is one
    across the files, and the same name in two is refused naming both. Each file keeps its own `cards:` and
    `node:` for the destinations it declares (Overlay.parts, Journey.for_destination)."""
    where = path if path is not None else (cfg or hc.current()).need("destinations")
    files = overlay_files(where)
    several = isinstance(where, (list, tuple)) or Path(where).is_dir()
    if not several:
        return _load_one(files[0])
    parts = [_load_one(f) for f in files]
    dests: dict = {}
    seen: dict = {}
    for p in parts:
        for name, d in p.destinations.items():
            if name in seen:
                raise PlanError(f"overlay: destination `{name}` is named in {seen[name]} and in {p.path}; a "
                                "destination's name is one across the overlay files")
            seen[name], dests[name] = p.path, d
    others = {k: v for p in parts for k, v in p.other_ends.items()}
    doc, conflicts = _merged_doc(parts)
    doc["destinations"] = {n: d.body for n, d in dests.items()}
    ov = Overlay(parts[0].path, doc, next((p.chain for p in parts if p.chain), None), dests, others, parts)
    ov.conflicts = conflicts
    return ov


#: A journey file's own top-level members (journey.FILE_MEMBERS): read from that file only, never merged.
_PER_FILE = ("needs", "owned_by", "seed", "texts", "destinations")


def _merged_doc(parts: list) -> tuple[dict, list]:
    """The files' members as one overlay's: a mapping (`cards`, `node`, `wire`, ...) merged by its keys, a list
    (`observe`) joined. A key two files give differently is a conflict: then each destination is planned, and each
    file checked, with its own file's members only (Journey.for_destination, check_exits); without one, the merged
    overlay plans and checks every destination as one file would."""
    out: dict = {}
    conflicts: list = []
    for p in parts:
        for key, val in p.doc.items():
            if key in _PER_FILE:
                continue
            if isinstance(val, dict):
                into = out.setdefault(key, {})
                for k, v in val.items():
                    if k in into and into[k] != v:
                        conflicts.append(f"{key}.{k} ({p.path.name})")
                    into.setdefault(k, v)
            elif isinstance(val, list):
                out.setdefault(key, [])
                out[key] += [x for x in val if x not in out[key]]
            elif key in out and out[key] != val:
                conflicts.append(f"{key} ({p.path.name})")
            else:
                out.setdefault(key, val)
    return out, conflicts


def _load_one(path: Path) -> Overlay:
    import yaml  # noqa: PLC0415 — check_csd5's own dependency
    path = Path(path)
    if not path.exists():
        raise PlanError(f"no exits overlay at {path}")
    doc = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    dests = {}
    for name, body in (doc.get("destinations") or {}).items():
        if not csd5.IDENT.match(name):
            raise PlanError(f"overlay: destination `{name}` is not a lower-case id")
        body = body or {}
        # a journey (journey.py) is planned from its `path:`; its `from:` (when it says one) names its first card
        for key in (("ends", "path") if "path" in body else ("from", "ends")):
            if not body.get(key):
                raise PlanError(f"overlay: destination `{name}` has no `{key}:`")
        origins = {}
        for card, ctxs in (body.get("from") or {}).items():
            origins[card] = [dict(c or {}) for c in (ctxs if isinstance(ctxs, list) else [ctxs])]
        section = None
        if body.get("section") is not None:
            sec = body["section"]
            if not isinstance(sec, dict) or not sec.get("card") or not sec.get("until"):
                raise PlanError(f"overlay: destination `{name}` `section:` is {{card, until, answers?}}")
            section = {"card": str(sec["card"]), "until": str(sec["until"]), "answers": dict(sec.get("answers") or {})}
        dests[name] = Destination(name, str(body.get("says") or ""), origins, dict(body.get("answers") or {}),
                           str(body["ends"]), list(body.get("holds") or []), [str(u) for u in body.get("unreadable") or []],
                           section, dict(body), path)
    chain = None
    for card, extra in (doc.get("cards") or {}).items():
        if (extra or {}).get("hands_off_when"):
            chain = chain or "?"
    return Overlay(path, doc, chain, dests, dict(doc.get("other_ends") or {}))


# ─── a journey: a wizard, maybe handing off to a chain ───────────────────────

class Journey:
    """The cards a first run walks: a wizard, and the chain it hands its answers to (`hands_off:`)."""

    def __init__(self, overlay: Overlay | None = None, reg: dict | None = None, cfg: hc.HarnessConfig | None = None):
        self.cfg = cfg or hc.current()
        self.cfg.need_cards()
        self.ov = overlay or load_overlay(cfg=self.cfg)
        self.reg = reg or csd5.load_registry(self.cfg.registry)
        self._graphs: dict[str, CardGraph] = {}
        self._subs: dict = {}

    def for_destination(self, name: str) -> "Journey":
        """The Journey a destination is planned in: this one, or, when the destinations are several files that give
        one member differently, one over the file that declares `name` (its `cards:` and `node:`), sharing this
        one's configuration and registry."""
        part = self.ov.part_of(name)
        if part is self.ov or not self.ov.conflicts:
            return self
        if part.path not in self._subs:
            self._subs[part.path] = Journey(overlay=part, reg=self.reg, cfg=self.cfg)
        return self._subs[part.path]

    def card_paths(self) -> list:
        """Every card this Journey, or one it planned a destination in, loaded."""
        return [g.path for g in self._graphs.values()] + [p for s in self._subs.values() for p in s.card_paths()]

    def graph(self, card_id: str) -> CardGraph:
        if card_id not in self._graphs:
            self._graphs[card_id] = CardGraph(card_id, self.ov.card_extra(card_id), self.reg, self.cfg)
        return self._graphs[card_id]

    def handoff(self, wizard: str) -> tuple[str, dict, list[str]] | None:
        """(chain card, its context as a function of the wizard's, passed locals), or None for a card that hands off nothing."""
        ho = self.graph(wizard).inputs.get("hands_off")
        if not ho:
            return None
        return str(ho["card"]), dict(ho.get("context") or {}), list(ho.get("passes") or [])

    def chain_context(self, wizard: str, wizard_ctx: dict) -> dict:
        _, ctx, _ = _handoff_of(self, wizard)
        return {k: (wizard_ctx[v] if isinstance(v, str) and v == k else v) for k, v in ctx.items()}


# ─── wanted answers ──────────────────────────────────────────────────────────

def parse_answers(text: str | None) -> dict:
    """`band=adult,claim=failed+done,disclosure.replication=true` -> {band: adult, claim: [failed, done], ...}."""
    out: dict = {}
    for part in (text or "").split(","):
        part = part.strip()
        if not part:
            continue
        if "=" not in part:
            raise PlanError(f"answer `{part}` is not name=value")
        k, v = (x.strip() for x in part.split("=", 1))
        out[k] = v.split("+") if "+" in v else v
    return out


def _norm(v) -> str:
    return str(v).lower() if isinstance(v, bool) else str(v)


def answer_names(j: "Journey", exit_name: str, origin: str | None = None) -> list[str]:
    """Every name `--answers` takes on the way to `exit_name`: the locals a person sets, the reads and writes a
    node answers, and the values a read carries (`device.on_device`), over the wizard, the chain it hands off to
    and the section it embeds. What `split_wants` would take, listed. A PlanError for an exit or origin there is
    not."""
    if exit_name not in j.ov.destinations:
        raise PlanError(f"no exit `{exit_name}`; the overlay names {sorted(j.ov.destinations)}")
    ex = j.ov.destinations[exit_name]
    origin = origin or next(iter(ex.origins))
    if origin not in ex.origins:
        raise PlanError(f"exit `{exit_name}` is reached from {sorted(ex.origins)}, not {origin}")
    cards = [origin]
    ho = j.handoff(origin)
    if ho is not None:
        cards.append(ho[0])
    if ex.section is not None:
        cards.append(ex.section["card"])
    names: set = set()
    for card in cards:
        m = j.graph(card).m
        names |= {n for n in m.locals if n not in m.takes} | set(m.reads) | set(m.writes)
        names |= {n for n, kind in m.kind.items() if kind == "carry"}
    return sorted(names)


@dataclass
class Wants:
    """What a run asks of one card: local values at the goal, and node answers in order."""
    locals: dict[str, str] = field(default_factory=dict)
    seqs: dict[str, list] = field(default_factory=dict)           # member -> outcomes (or carried values), in order
    carries: dict[str, str] = field(default_factory=dict)          # "read.carry" -> value, every answer
    defaults: dict[str, str] = field(default_factory=dict)         # "read.carry" -> value the node gives by default

    @property
    def members(self) -> list[str]:
        return sorted(self.seqs)


def split_wants(g: CardGraph, answers: dict, defaults: dict, strict_names: bool = True) -> tuple[Wants, dict]:
    """The part of `answers` this card can say, and the rest (for another card of the journey)."""
    m = g.m
    w, rest = Wants(), {}
    for name, val in answers.items():
        vals = [_norm(v) if not isinstance(v, dict) else v for v in val] if isinstance(val, list) else [_norm(val)]
        if name in m.locals and name not in m.takes:
            if isinstance(val, list) or vals[0] not in m.domain[name]:
                raise PlanError(f"{g.id}: `{name}` takes one of {m.domain[name]}, not {val}")
            w.locals[name] = vals[0]
        elif name in m.reads or name in m.writes:
            ok = (READ_OK, READ_FAILED) if name in m.reads else (W_DONE, W_REFUSED, W_FAILED)
            items = []
            for v in (val if isinstance(val, list) else [val]):
                if isinstance(v, dict):
                    if name not in m.reads:
                        raise PlanError(f"{g.id}: `{name}` is a write; an answer carrying values is a read's")
                    cv = {}
                    for c, x in v.items():
                        full = f"{name}.{c}"
                        if full not in m.kind or _norm(x) not in m.domain[full]:
                            raise PlanError(f"{g.id}: `{full}` is not a carried value of {g.id} taking `{x}`")
                        cv[c] = _norm(x)
                    items.append(cv)
                elif _norm(v) not in ok:
                    raise PlanError(f"{g.id}: `{name}` is answered {ok}, not {v}")
                else:
                    items.append(_norm(v))
            w.seqs[name] = items
        elif name in m.kind and m.kind[name] == "carry":
            if len(vals) != 1 or vals[0] not in m.domain[name]:
                raise PlanError(f"{g.id}: `{name}` carries one of {m.domain[name]}, not {val}")
            w.carries[name] = vals[0]
        else:
            rest[name] = val
    for read, carried in defaults.items():
        for c, v in (carried or {}).items():
            name = f"{read}.{c}"
            if name not in m.kind:
                raise PlanError(f"overlay node defaults: {g.id} has no `{name}`")
            if _norm(v) not in m.domain[name]:
                raise PlanError(f"overlay node defaults: {g.id} `{name}` is one of {m.domain[name]}, not {v}")
            w.defaults[name] = _norm(v)
    return w, rest


# ─── the search ──────────────────────────────────────────────────────────────

@dataclass
class Hop:
    """One transition of a trace, with the states either side (for the expectations)."""
    card: str
    edge: Edge
    before: tuple
    after: tuple


def _answer_allowed(g: CardGraph, e: Edge, wants: Wants, ctr: dict[str, int], any_answer: bool) -> tuple[bool, dict]:
    """Is the node answer `e` one the run asks for here, and the counters after it."""
    members = list(e.instant) if e.kind != "answer" else [(e.member, e.outcome)]
    new = dict(ctr)
    pinned: dict = {}
    for member, outcome in members:
        seq = wants.seqs.get(member)
        if seq is not None and new.get(member, 0) < len(seq):
            i = new.get(member, 0)
            want = seq[i]
            if isinstance(want, dict):
                if outcome != READ_OK:
                    return False, ctr
                pinned = want
            elif outcome != want:
                return False, ctr
            new[member] = i + 1
        elif not any_answer and outcome not in (READ_OK, W_DONE):
            return False, ctr
    for k, v in e.carries:
        name = f"{e.member}.{k}"
        # an answer the run pinned decides what it names and leaves the rest free; otherwise the node's default
        want = pinned.get(k) or wants.carries.get(name) or (None if any_answer or pinned else wants.defaults.get(name))
        if want is not None and v != want:
            return False, ctr
    return True, new


def allowed_edges(g: CardGraph, s: tuple, wants: Wants | None = None, ctr: dict | None = None,
                  any_answer: bool = False, parts: Iterable[str] | None = None) -> list[tuple[Edge, dict]]:
    """The transitions a run may take from `s`: the app's own acts first, never a person's act while one is possible;
    no clearing or retyping a text; node answers as asked (or any, for the exploring checks). `parts`: of a card
    explored in parts, those parts' transitions only (CardGraph.parts_for)."""
    wants = wants or Wants()
    ctr = ctr or {}
    es = g.edges(s) if parts is None else g.edges(s, parts)
    app_first = any(e.kind == "auto" for e in es)
    out = []
    for e in es:
        if e.target == s and not e.leaves:
            continue
        if e.kind in PERSON and app_first:
            continue
        if e.kind == "edit" and e.label.split(" ", 1)[0] != "type":
            continue
        sheet = s[g.ex.sheet_i] if e.kind == "confirm" else None
        sender = sheet or e.inst or ""
        ok_blank = getattr(g, "blank_ok", {}).get(sender, ())
        if any(s[g.ex.ix[v]] == "blank" and v not in ok_blank for v in g.sends_text.get(sender, [])):
            continue
        if e.kind == "answer" or e.instant:
            ok, nctr = _answer_allowed(g, e, wants, ctr, any_answer)
            if not ok:
                continue
            out.append((e, nctr))
        else:
            out.append((e, ctr))
    return out


def search(g: CardGraph, starts: Iterable[tuple], wants: Wants, goal_state=None, goal_edge=None,
           limit: int = 2_000_000, parts: Iterable[str] | None = None) -> list[Hop] | None:
    """Breadth first to the first state `goal_state` holds in (and every wanted local has its value), or the first
    edge `goal_edge` takes. The shortest such path, the same one every time. `parts`: of a card explored in parts,
    the parts walked (CardGraph.parts_for); the others take no transition."""
    def locals_ok(s, ctr=None):
        done = ctr is None or all(ctr.get(k, 0) >= len(q) for k, q in wants.seqs.items())
        return done and all(s[g.ex.ix[k]] == v for k, v in wants.locals.items())

    def key(s, ctr):
        return (s, tuple(sorted(ctr.items())))

    parent: dict = {}
    queue = deque()
    for s in starts:
        k = key(s, {})
        if k not in parent:
            parent[k] = None
            queue.append((s, {}))
    while queue:
        s, ctr = queue.popleft()
        if goal_state is not None and goal_state(s) and locals_ok(s, ctr):
            return _unwind(g, parent, key(s, ctr))
        for e, nctr in allowed_edges(g, s, wants, ctr, parts=parts):
            if goal_edge is not None and goal_edge(s, e) and locals_ok(s, nctr):
                hops = _unwind(g, parent, key(s, ctr))
                return hops + [Hop(g.id, e, s, e.target)]
            k = key(e.target, nctr)
            if k not in parent:
                parent[k] = (key(s, ctr), e)
                queue.append((e.target, nctr))
                if len(parent) > limit:
                    raise PlanError(f"{g.id}: more than {limit} states searched without reaching the goal")
    return None


def _unwind(g: CardGraph, parent: dict, k) -> list[Hop]:
    hops = []
    while parent[k] is not None:
        pk, e = parent[k]
        hops.append(Hop(g.id, e, pk[0], k[0]))
        k = pk
    return list(reversed(hops))


# ─── a trace, as the driver takes it ─────────────────────────────────────────

@dataclass
class Step:
    n: int
    card: str
    kind: str                     # edit | pick | press | auto | poll | confirm | cancel | answer | handoff,
    label: str                    # and in a dial: navigate | read | agree | wait (card_dial.py)
    inst: str | None = None
    primitive: str | None = None
    tags: list[str] = field(default_factory=list)
    value: str | None = None      # the option picked
    text_key: str | None = None   # the run's text a Field is typed with (by the Field's variable)
    member: str | None = None
    outcome: str | None = None
    carries: dict = field(default_factory=dict)
    route: dict | None = None
    arm: dict | None = None       # what the case proxy answers (None: the node's own answer)
    leaves: bool = False
    appear: dict = field(default_factory=dict)    # instance -> its tags, drawn after this step and not before
    vanish: dict = field(default_factory=dict)    # instance -> its tags, drawn before and not after
    states: dict = field(default_factory=dict)    # StateBlock instance -> {"state": s, "tags": [...]}
    drawn: dict = field(default_factory=dict)     # every instance drawn after this step -> its tags (non-Actions)
    settle: bool = False          # the screen must show `drawn`/`states` before the run goes on (a person acts next, or the end)
    device: str | None = None     # in a dial: which device the step is on
    text_ref: str | None = None   # in a dial: the value read earlier (`read`) that this Field is typed with
    var: str | None = None        # `read`: the name the value read is kept under
    other: dict = field(default_factory=dict)     # `agree`: the other device's instance and tags; `navigate`: screen
    wait_by: list = field(default_factory=list)   # tags pressed again while waiting (a refresh), with wait_seconds
    wait_seconds: float = 0.0
    #: who takes the step: `person`, `app` or `node` (BY_KIND; `harness` for what the engine does that is no one's
    #: act, an observation or a sign-out). Set from the kind when it is not given.
    by: str = ""

    def __post_init__(self) -> None:
        if not self.by:
            self.by = by_of(self.kind)

    def line(self, texts: dict | None = None) -> str:
        dev = f"{self.device}: " if self.device else ""
        if self.kind == "handoff":
            return f"{self.n:>3}  {dev}{self.card}  hand-off: {self.label}"
        if self.kind in ("navigate", "read", "agree", "wait", "observe", "signout"):
            return f"{self.n:>3}  {dev}{self.card}  {self.kind:<8} {self.label}"
        what = {"node": "node", "app": "app "}.get(self.by, "you ")
        tag = f"  [{self.tags[0]}]" if self.tags else ""
        text = ""
        if self.text_key is not None:
            shown = (texts or {}).get(self.text_key)
            secret = any(x in self.text_key.lower() for x in ("password", "confirm", "secret", "key", "token"))
            text = f" <- {self.text_key}=" + ("***" if secret else repr(shown))
        arm = ""
        if self.arm:
            arm = f"  (proxy: {self.arm['answer']['kind']}{' ' + str(self.arm['answer'].get('status')) if self.arm['answer'].get('status') else ''})"
        if self.text_ref:
            text = f" <- {self.text_ref}"
        return f"{self.n:>3}  {dev}{self.card}  {what} {self.label}{text}{tag}{arm}"


@dataclass
class Trace:
    exit: str | None
    cards: list[str]
    contexts: dict[str, dict]
    answers: dict
    text_keys: list[str]
    steps: list[Step]
    finals: dict[str, dict]       # card -> its values in the state the trace ends in
    handed: dict = field(default_factory=dict)
    unarmable: list[str] = field(default_factory=list)
    #: name -> the index in `steps` where a part of the trace ends (`section`: the first step after the embedded
    #: card's part); a dial splits a device's trace there
    marks: dict = field(default_factory=dict)

    def lines(self, texts: dict | None = None) -> list[str]:
        return [s.line(texts) for s in self.steps]

    def as_dict(self) -> dict:
        from dataclasses import asdict  # noqa: PLC0415
        return {"exit": self.exit, "cards": self.cards, "contexts": self.contexts, "answers": self.answers,
                "text_keys": self.text_keys, "handed": self.handed, "unarmable": self.unarmable, "marks": self.marks,
                "finals": self.finals, "counts": counts(self.steps), "steps": [asdict(s) for s in self.steps]}


def _arm_for(j: Journey, g: CardGraph, e: Edge, member: str, outcome: str, carries: dict, wants: Wants) -> tuple[dict | None, str | None]:
    """What the case proxy must answer for this node answer: None when the node's own answer is the one the path
    assumes, else an arm (or a reason it cannot be armed)."""
    route = g.route(member)
    default = outcome in (READ_OK, W_DONE) and all(
        wants.defaults.get(f"{member}.{k}") in (None, v) for k, v in carries.items())
    where = f"{g.id} {member}={outcome}" + (f" ({', '.join(f'{k}={v}' for k, v in carries.items())})" if carries else "")
    via = (g.m.reads.get(member) or {}).get("via")
    if default and route is None and carries and any(f"{member}.{k}" not in wants.defaults for k in carries):
        if via is None:
            return None, (f"{where}: the card names no route for it (`via:`), so the proxy cannot answer it, and "
                          "the run assumes the node's own answer")
        # a read with no route of its own (`via: local`) carrying values: they come from another answer's body
        # (CSD-147 `held_key` from the mint's refusal), which nothing here writes
        return None, (f"{where}: the member has no route of its own; its carried values come from another answer's "
                      "body, which the proxy does not compose")
    if default:
        return None, None
    if route is None:
        return None, f"{where}: the member names no route (`via:`), so nothing can answer it but the app's own code"
    if route["host"] != "node":
        return None, f"{where}: answered by the {route['host']}, and the case proxy stands in front of the node only"
    wire = j.ov.doc.get("wire") or {}
    if outcome in (READ_FAILED, W_FAILED):
        answer = {"kind": "drop"}
    elif outcome == W_REFUSED:
        spec = ((wire.get("refused") or {}).get(g.id) or {}).get(member) or (wire.get("refused") or {}).get("default") \
            or {"status": 409, "keyed_on": "reason_id", "id": "case_proxy.refused"}
        answer = {"kind": "status", "status": int(spec["status"]),
                  "body": {spec["keyed_on"]: spec["id"], "text": "case-proxy refusal"}}
    else:
        options = ((wire.get("reads") or {}).get(g.id) or {}).get(member) or []
        hit = next((o for o in options if all(_norm(o["carries"].get(k)) == v for k, v in carries.items())), None)
        if hit is None:
            return None, f"{where}: the overlay gives no wire body for this answer (`wire.reads.{g.id}.{member}`)"
        if hit.get("pass"):
            return None, None
        answer = {"kind": "status", "status": int(hit["status"]), "body": hit.get("body")}
    return {"verb": route["verb"], "path": route["path"], "answer": answer}, None


def steps_of(j: Journey, hops: list[Hop], wants_by_card: dict[str, Wants], start_n: int = 1,
             real: bool = False) -> tuple[list[Step], list[str]]:
    """Steps for `hops`. `real`: every node answer is the real node's (another device answers it), so none is armed."""
    steps, unarm = [], []
    n = start_n
    for h in hops:
        g = j.graph(h.card)
        e = h.edge
        before, after = g.present(h.before), g.present(h.after)
        appear = {i: g.tags_of(i) for i in sorted(after - before) if g.by_id[i]["primitive"] != "Action"}
        vanish = {i: g.tags_of(i) for i in sorted(before - after) if g.by_id[i]["primitive"] != "Action"}
        states = {i: {"state": st, "tags": g.tags_of(i, state=st)} for i, st in g.states(h.after).items()}
        drawn = {i: g.tags_of(i) for i in sorted(after) if g.by_id[i]["primitive"] != "Action"}
        st = Step(n, h.card, e.kind, e.label, inst=e.inst, leaves=e.leaves, appear=appear, vanish=vanish, states=states,
                  drawn=drawn)
        for inst, (gap, under) in (getattr(g, "not_drawn", None) or {}).items():
            # what the model draws here and the code does not, by a declared code gap: not asked of the app, and said
            if under is not None and h.after[g.ex.sheet_i] != under:
                continue
            if any(inst in part for part in (drawn, appear, states)):
                st.other.setdefault("not_asked", {})[inst] = gap
            for part in (drawn, appear, vanish, states):
                part.pop(inst, None)
        if e.inst is not None:
            inst = g.by_id[e.inst]
            st.primitive = inst["primitive"]
            st.tags = g.tags_of(e.inst, option=e.value if e.kind == "pick" else None,
                                state=e.kind if e.kind in ("confirm", "cancel") else None)
            if e.kind == "pick":
                st.value = e.value
            if e.kind == "edit":
                st.text_key = inst.get("var") or e.inst
        answers = list(e.instant) if e.instant else ([(e.member, e.outcome)] if e.kind == "answer" else [])
        for member, outcome in answers:
            st.member, st.outcome = member, outcome
            st.carries = dict(e.carries)
            st.route = g.route(member)
            if real:
                continue
            arm, why = _arm_for(j, g, e, member, outcome, st.carries, wants_by_card.get(h.card) or Wants())
            st.arm = arm
            if why:
                unarm.append(f"step {n}: {why}")
        steps.append(st)
        n += 1
    mark_settle(steps)
    return steps, unarm


def mark_settle(steps: list[Step]) -> None:
    """A step after which the screen must show what the card draws: the last before a person acts, and the last.
    Never a press of the shell's (`navigation`): the shell draws no card state."""
    for i, st in enumerate(steps):
        # the next step on the same device (a dial interleaves devices)
        nxt = next((x for x in steps[i + 1:] if x.device == st.device), None)
        if st.kind in ("handoff", "navigate", "read", "agree", "wait", "observe", "signout") or (nxt is not None and nxt.kind == "handoff"):
            st.settle = False          # a wizard's last state is handed over at once and never drawn as such
        elif (st.other or {}).get("navigation"):
            st.settle = False          # a press's arrival is checked by the screen (a journey) or the card's next step
        else:
            # ... or the plan turns to another device next: what that device does may depend on this one's state
            other = i + 1 < len(steps) and steps[i + 1].device != st.device
            st.settle = (nxt is None or other or nxt.kind in PERSON
                         or nxt.kind in ("navigate", "read", "agree", "wait"))


# ─── the planner ─────────────────────────────────────────────────────────────

def plan(j: Journey, exit_name: str, answers: dict | None = None, texts: dict | None = None,
         origin: str | None = None, context: dict | None = None, section_answers: dict | None = None,
         real: bool = False) -> Trace:
    """The trace to `exit_name`: the wizard to its hand-off (driving the section it embeds, when the exit names one,
    where the wizard draws it), then the chain to the exit's end, every node answer the happy one unless `answers`
    (or `section_answers`, for the section's card) names another. `real`: another device answers for real, so no
    answer is armed. Deterministic: the same arguments give the same trace."""
    if exit_name not in j.ov.destinations:
        raise PlanError(f"no exit `{exit_name}`; the overlay names {sorted(j.ov.destinations)}")
    j = j.for_destination(exit_name)
    ov = j.ov
    ex = ov.destinations[exit_name]
    if ex.journey:
        raise PlanError(f"`{exit_name}` is a journey (a `path:` across cards): it is planned from where the app "
                        "stands, by journey.plan (`ciris-harness plan` and `run` do that)")
    origin = origin or next(iter(ex.origins))
    if origin not in ex.origins:
        raise PlanError(f"exit `{exit_name}` is reached from {sorted(ex.origins)}, not {origin}")
    ctxs = ex.origins[origin]
    ctx = dict(context) if context is not None else dict(ctxs[0])
    if ctx not in ctxs:
        raise PlanError(f"exit `{exit_name}` from {origin} runs in {ctxs}, not {ctx}")
    want_all = {**ex.answers, **(answers or {})}
    section = None
    if ex.section is not None:
        section = {**ex.section, "answers": {**ex.section["answers"], **(section_answers or {})}}
    elif section_answers:
        raise PlanError(f"exit `{exit_name}` names no section, and the run gives section answers")
    return _plan_from(j, exit_name, origin, ctx, want_all, texts or {}, ex.ends_src, section, real)


def section_reach(j: Journey, wg: CardGraph, start: tuple, w_wants: Wants, section: dict,
                  wants_by_card: dict | None = None) -> tuple[list[Hop], list[Hop]]:
    """The wizard to the state that draws the section, and the section's card from its start to its `until`. The
    wizard goes on from the first of these where it was: nothing in the section changes the wizard's state."""
    sc = section["card"]
    if sc not in wg.embeds:
        raise PlanError(f"overlay: the section is {sc}, and {wg.id} embeds {sorted(wg.embeds) or 'no card'} (`embeds:`)")
    src, at_section = wg.embeds[sc]
    w1 = search(wg, [start], Wants(defaults=w_wants.defaults, seqs=w_wants.seqs, carries=w_wants.carries),
                goal_state=at_section)
    if w1 is None:
        raise PlanError(f"{wg.id}: no path to the state that draws {sc} ({src})")
    sg = j.graph(sc)
    s_wants, rest = split_wants(sg, section["answers"], j.ov.node_default(sc))
    if rest:
        raise PlanError(f"{sc}: the section's answers name {sorted(rest)}, which {sc} does not declare")
    if wants_by_card is not None:
        wants_by_card[sc] = s_wants
    until = sg.guard(section["until"], "section until")
    sh = search(sg, [sg.start({})], s_wants, goal_state=until)
    if sh is None:
        raise PlanError(f"{sc}: no path to the section's end ({section['until']}) with {section['answers'] or 'no answers'}")
    return w1, sh


def _plan_from(j: Journey, exit_name: str | None, origin: str, ctx: dict, want_all: dict, texts: dict,
               ends_src: str, section: dict | None = None, real: bool = False) -> Trace:
    wg = j.graph(origin)
    ho = j.handoff(origin)
    wants_by_card: dict[str, Wants] = {}
    contexts = {origin: ctx}
    w_wants, rest = split_wants(wg, want_all, j.ov.node_default(origin))
    wants_by_card[origin] = w_wants
    start = wg.start(ctx)
    if ho is None:
        if section is not None:
            raise PlanError(f"{origin}: a section is driven inside a wizard that hands off; {origin} hands off nothing")
        ends = wg.guard(ends_src, f"exit {exit_name} ends")
        unknown = rest
        if unknown:
            raise PlanError(f"{origin}: the run asks for {sorted(unknown)}, which {origin} does not declare")
        hops = search(wg, [start], w_wants, goal_state=lambda s: ends(s) and _terminal(wg, s),
                      goal_edge=lambda s, e: e.leaves and ends(s))
        if hops is None:
            raise PlanError(f"{origin}: no path to exit `{exit_name}` ({ends_src}) with {want_all or 'no answers'} "
                            "and every other node answer the happy one")
        steps, unarm = steps_of(j, hops, wants_by_card)
        trace = Trace(exit_name, [origin], contexts, want_all, [], steps, {origin: wg.values(hops[-1].after if hops else start)},
                      unarmable=unarm)
    else:
        chain_id, _, passes = ho
        cg = j.graph(chain_id)
        c_wants, unknown = split_wants(cg, rest, j.ov.node_default(chain_id))
        if unknown:
            raise PlanError(f"the run asks for {sorted(unknown)}, which neither {origin} nor {chain_id} declares")
        wants_by_card[chain_id] = c_wants
        if wg.handoff is None:
            raise PlanError(f"overlay: {origin} hands off to {chain_id} and the overlay gives no `hands_off_when`")
        w0: list[Hop] = []
        shops: list[Hop] = []
        w_from = start
        if section is not None:
            w0, shops = section_reach(j, wg, start, w_wants, section, wants_by_card)
            w_from = w0[-1].after if w0 else start
        whops = search(wg, [w_from], w_wants, goal_state=wg.handoff)
        if whops is None:
            raise PlanError(f"{origin}: no path to its hand-off ({wg.handoff_src}) with {w_wants.locals or 'no answers'}")
        at = whops[-1].after if whops else w_from
        handed = {p: at[wg.ex.ix[p]] for p in passes}
        cctx = j.chain_context(origin, ctx)
        contexts[chain_id] = cctx
        cstart = cg.start({**cctx, **handed})
        ends = cg.guard(ends_src, f"exit {exit_name} ends")
        chops = search(cg, [cstart], c_wants, goal_edge=lambda s, e: e.leaves and ends(s))
        if chops is None:
            raise PlanError(f"{chain_id}: no path from the hand-off ({', '.join(f'{k}={v}' for k, v in handed.items())}) "
                            f"to exit `{exit_name}` ({ends_src}) with {rest or 'no answers'} and every other node answer "
                            "the happy one")
        marks: dict = {}
        pre, unarm0 = steps_of(j, w0 + shops, wants_by_card, real=real) if section is not None else ([], [])
        if section is not None:
            marks["section"] = len(pre)
        wsteps, unarm1 = steps_of(j, whops, wants_by_card, start_n=len(pre) + 1, real=real)
        unarm1 = unarm0 + unarm1
        wsteps = pre + wsteps
        hand = Step(len(wsteps) + 1, chain_id, "handoff",
                    f"{origin} hands {', '.join(f'{k}={v}' for k, v in handed.items())} to {chain_id} "
                    f"({', '.join(f'{k}={v}' for k, v in cctx.items())})")
        cpresent = cg.present(cstart)
        hand.appear = {i: cg.tags_of(i) for i in sorted(cpresent) if cg.by_id[i]["primitive"] != "Action"}
        hand.drawn = dict(hand.appear)
        hand.states = {i: {"state": st, "tags": cg.tags_of(i, state=st)} for i, st in cg.states(cstart).items()}
        csteps, unarm2 = steps_of(j, chops, wants_by_card, start_n=len(wsteps) + 2, real=real)
        mark_settle(wsteps + [hand] + csteps)
        finals = {origin: wg.values(at)}
        cards = [origin]
        if section is not None:
            sg = j.graph(section["card"])
            finals[sg.id] = sg.values(shops[-1].after if shops else sg.start({}))
            cards.append(sg.id)
            contexts[sg.id] = {}
        finals[chain_id] = cg.values(chops[-1].after)   # the chain last: the destination's holds read it
        trace = Trace(exit_name, cards + [chain_id], contexts, want_all, [], wsteps + [hand] + csteps,
                      finals, handed=handed, unarmable=unarm1 + unarm2, marks=marks)
    keys = sorted({s.text_key for s in trace.steps if s.text_key})
    trace.text_keys = keys
    # "Type it again" (CSD-083 `confirm`) is the password typed a second time: given the password, it is given.
    if "confirm" in keys and "confirm" not in texts and "password" in texts:
        texts["confirm"] = texts["password"]
    missing = [k for k in keys if k not in texts]
    if missing:
        raise PlanError(f"the trace types into {missing}, texts the model does not hold; give them "
                        f"(--text {missing[0]}=...)")
    return trace


def _terminal(g: CardGraph, s: tuple) -> bool:
    return g.m.terminal is not None and g.m.fn(g.m.terminal)(s)


# ─── exploring a journey: the exits check, covering, chaos ───────────────────

@dataclass
class Reach:
    """Every state a journey's card reaches from the starts a run can give it, with one way to each."""
    card: str
    parent: dict                                  # state -> (previous state, Edge) | None
    states: int = 0
    edges: int = 0


def explore(g: CardGraph, starts: Iterable[tuple], visit=None, limit: int | None = None) -> Reach:
    """Breadth first over what a run can do (the app's acts first, every node answer allowed). `visit(s, edges)`
    sees each state once with its allowed edges. `limit` defaults to the explorer's own bound."""
    limit = csd5.MAX_STATES if limit is None else limit
    parent: dict = {}
    queue = deque()
    for s in starts:
        if s not in parent:
            parent[s] = None
            queue.append(s)
    r = Reach(g.id, parent)
    while queue:
        s = queue.popleft()
        es = [e for e, _ in allowed_edges(g, s, any_answer=True)]
        r.edges += len(es)
        if visit is not None:
            visit(s, es)
        for e in es:
            if e.target not in parent:
                parent[e.target] = (s, e)
                queue.append(e.target)
                if len(parent) > limit:
                    raise PlanError(f"{g.id}: more than {limit} states")
    r.states = len(parent)
    return r


def path_to(r: Reach, s: tuple) -> list[tuple[tuple, Edge]]:
    out = []
    while r.parent[s] is not None:
        prev, e = r.parent[s]
        out.append((prev, e))
        s = prev
    return list(reversed(out))


def _handoff_of(j, wizard: str) -> tuple[str, dict, list[str]]:
    """The wizard's hand-off, or a PlanError naming it: asking for the chain of a card that has none is a bug in the
    request, and it should say so rather than fail to unpack None."""
    ho = j.handoff(wizard)
    if ho is None:
        raise PlanError(f"{wizard} hands off nothing (no `hands_off:` in its inputs), so it has no chain to plan")
    return ho


def handed_valuations(j: Journey, wizard: str, ctx: dict) -> dict[tuple, list[tuple[tuple, Edge]]]:
    """Every valuation the wizard can hand off in `ctx`, with one wizard path to it."""
    wg = j.graph(wizard)
    _, _, passes = _handoff_of(j, wizard)
    if wg.handoff is None:
        raise PlanError(f"{wizard} declares `hands_off`, and its graph has no state that hands off")
    found: dict[tuple, tuple] = {}

    def visit(s, es):
        if wg.handoff(s):
            v = tuple((p, s[wg.ex.ix[p]]) for p in passes)
            found.setdefault(v, s)

    r = explore(wg, [wg.start(ctx)], visit)
    return {v: path_to(r, s) for v, s in found.items()}


def journey_contexts(j: Journey) -> list[tuple[str, dict]]:
    """Every (origin card, context) some exit runs from, in the overlay's order."""
    out = []
    for ex in j.ov.destinations.values():
        for card, ctxs in ex.origins.items():
            for c in ctxs:
                if (card, c) not in out:
                    out.append((card, c))
    return out


@dataclass
class ExitReport:
    problems: list[str]
    reached: dict[str, int]                  # exit -> end transitions reaching it
    others: dict[str, int]                   # other_end -> end transitions matching it
    explored: list[str]                      # one line per (card, context) explored


def check_exits(j: Journey) -> ExitReport:
    """Every exit is reachable; no two exits hold in one reachable state; every reachable end (a leaving act, or a
    terminal state of a card that hands off nothing, or a state with nothing left to do) is one exit or one
    acknowledged other end. Explored from the valuations each wizard can really hand over.

    Over several overlay files that give a member differently, each file is checked with its own `cards:` and
    `node:`; files that merge cleanly are checked as one. A journey (a destination with a `path:`, journey.py) is not
    one card's end and is not explored here: it is checked by planning it."""
    if j.ov.parts and j.ov.conflicts:
        out = ExitReport([], {}, {}, [])
        for p in j.ov.parts:
            if not p.destinations and not p.other_ends:
                continue
            r = check_exits(Journey(overlay=p, reg=j.reg, cfg=j.cfg))
            out.problems += [f"{p.path.name}: {x}" for x in r.problems]
            out.reached.update(r.reached)
            out.others.update(r.others)
            out.explored += r.explored
        return out
    if any(d.journey for d in j.ov.destinations.values()):
        import dataclasses  # noqa: PLC0415
        cards_only = dataclasses.replace(j.ov, destinations={n: d for n, d in j.ov.destinations.items()
                                                             if not d.journey})
        if not cards_only.destinations and not cards_only.other_ends:
            return ExitReport([], {}, {}, [])
        return check_exits(Journey(overlay=cards_only, reg=j.reg, cfg=j.cfg))
    ov = j.ov
    problems: list[str] = []
    reached = {e: 0 for e in ov.destinations}
    others = {o: 0 for o in ov.other_ends}
    explored: list[str] = []
    guards: dict[tuple[str, str], Callable] = {}
    per_origin: dict = {}

    def g_of(card: str, kind: str, name: str, src: str):
        k = (card, kind + ":" + name)
        if k not in guards:
            guards[k] = j.graph(card).guard(src, f"{kind} {name}")
        return guards[k]

    for origin, ctx in journey_contexts(j):
        ho = j.handoff(origin)
        applicable = [e for e in ov.destinations.values() if origin in e.origins and ctx in e.origins[origin]]
        if ho is None:
            card, g = origin, j.graph(origin)
            starts = [g.start(ctx)]
            prefix: dict = {}
            where = f"{origin} {ctx or ''}".strip()
        else:
            card = ho[0]
            g = j.graph(card)
            vals = handed_valuations(j, origin, ctx)
            cctx = j.chain_context(origin, ctx)
            starts, prefix = [], {}
            for v, wpath in vals.items():
                s = g.start({**cctx, **dict(v)})
                starts.append(s)
                prefix[s] = wpath
            where = f"{card} from {origin} {ctx} ({len(vals)} hand-off valuation(s))"
            # the wizard's own ends (a leaving act before the hand-off) are ends of the run too
            wg = j.graph(origin)
            w_oth = {n: g_of(origin, "other_end", n, str(o["ends"])) for n, o in ov.other_ends.items()
                     if o.get("card") == origin}
            w_seen: set = set()

            def wvisit(s, es, wg=wg, w_oth=w_oth, w_seen=w_seen, origin=origin, ctx=ctx):
                for e in es:
                    if not e.leaves:
                        continue
                    named = [n for n, f in w_oth.items() if f(s)]
                    if len(named) == 1:
                        others[named[0]] += 1
                    elif (tuple(named), e.inst) not in w_seen:
                        w_seen.add((tuple(named), e.inst))
                        problems.append(f"an end of {origin} {ctx} before its hand-off (by {e.label}) that "
                                        f"{'no' if not named else 'more than one'} `other_ends` entry names: "
                                        + _state_line(wg, s))

            wr = explore(wg, [wg.start(ctx)], wvisit)
            explored.append(f"{origin} {ctx}: {wr.states} states, {wr.edges} edges")
        ex_g = {e.name: g_of(card, "exit", e.name, e.ends_src) for e in applicable}
        json_ctx = str(sorted(ctx.items()))
        oth_g = {n: g_of(card, "other_end", n, str(o["ends"])) for n, o in ov.other_ends.items() if o.get("card") == card}
        seen_overlap: set = set()
        seen_unnamed: set = set()

        def visit(s, es, ex_g=ex_g, oth_g=oth_g, g=g, where=where):
            holding = [n for n, f in ex_g.items() if f(s)]
            if len(holding) > 1 and tuple(holding) not in seen_overlap:
                seen_overlap.add(tuple(holding))
                problems.append(f"exits {' and '.join(holding)} both hold in one reachable state of {where}: "
                                + _state_line(g, s))
            ends = [e for e in es if e.leaves]
            if not ends and (_terminal(g, s) and (g.handoff is None or not g.handoff(s))):
                ends = [None]
            if not es and not ends:
                ends = [None]          # nothing left to do: a dead end is an end too
            for e in ends:
                named = holding + [n for n, f in oth_g.items() if f(s)]
                if len(named) == 1:
                    if named[0] in reached:
                        reached[named[0]] += 1
                        per_origin[(named[0], origin, json_ctx)] = per_origin.get((named[0], origin, json_ctx), 0) + 1
                    else:
                        others[named[0]] += 1
                    continue
                sig = (tuple(named), e.inst if e else None)
                if sig in seen_unnamed:
                    continue
                seen_unnamed.add(sig)
                how = f"by {e.label}" if e else "with nothing left to do"
                if not named:
                    problems.append(f"an end of {where} that no exit and no `other_ends` entry names ({how}): "
                                    + _state_line(g, s))
                else:
                    problems.append(f"an end of {where} named twice ({', '.join(named)}) ({how}): " + _state_line(g, s))

        r = explore(g, starts, visit)
        explored.append(f"{where}: {r.states} states, {r.edges} edges")
    for d in ov.destinations.values():
        if d.section is None:
            continue
        # A section is driven inside its wizard on the way to the destination: the wizard draws it, and the section
        # reaches its `until` with the answers the destination gives it.
        for origin, ctxs in d.origins.items():
            for c in ctxs:
                wg = j.graph(origin)
                try:
                    section_reach(j, wg, wg.start(c), split_wants(wg, {}, ov.node_default(origin))[0], d.section)
                except PlanError as e:
                    problems.append(f"destination `{d.name}` from {origin} {c}: its section is not reached: {e}")
    for d in ov.destinations.values():
        for origin, ctxs in d.origins.items():
            for c in ctxs:
                if not per_origin.get((d.name, origin, str(sorted(c.items())))):
                    problems.append(f"destination `{d.name}` is reached by no run from {origin} {c} (its `from:` says it is)")
    for name, n in reached.items():
        if n == 0:
            problems.append(f"exit `{name}` ({ov.destinations[name].ends_src}) is reached by no run of {sorted(ov.destinations[name].origins)}")
    for name, n in others.items():
        if n == 0:
            problems.append(f"other_ends `{name}` matches no reachable end; delete it (the ratchet runs both ways)")
    return ExitReport(problems, reached, others, explored)


def _state_line(g: CardGraph, s: tuple) -> str:
    vals = g.values(s)
    keep = {k: v for k, v in vals.items() if g.m.kind[k] in ("context", "local", "write", "read", "carry")
            and v not in ("idle", "-", "none")}
    return ", ".join(f"{k}={v}" for k, v in keep.items())[:400]


# ─── covering ────────────────────────────────────────────────────────────────

def case_hits(g: CardGraph, e: Edge, after: tuple) -> set[str]:
    """The cases (`member=outcome`, as packaging/csd5/cases.json writes them) an edge hits."""
    out = set()
    for member, outcome in (list(e.instant) or ([(e.member, e.outcome)] if e.kind == "answer" else [])):
        out.add(f"{member}={outcome}")
    for name, body in g.m.locals.items():
        if name == "result" or name.endswith("_result"):
            out.add(f"{name}={after[g.ex.ix[name]]}")
    return out


def chain_cases(card: str, for_card: str, ctx: dict, cases: Path | None = None) -> list[str]:
    import json  # noqa: PLC0415
    doc = json.loads((cases or hc.current().need("cases")).read_text(encoding="utf-8"))
    out = []
    for c in doc["cases"]:
        if c["card"] == card and c.get("for_card", card) == for_card and (c.get("context") or {}) == (ctx or {}):
            out.append(c["id"].split(" ")[1])
    return out


@dataclass
class Cover:
    origin: str
    context: dict
    card: str
    cases: list[str]
    traces: list[Trace]
    covered: dict[str, int]          # case -> index of the first trace that reaches it
    uncovered: dict[str, str]        # case -> why
    states: int
    edges: int


def cover(j: Journey, origin: str, ctx: dict, texts: dict) -> Cover:
    """A set of traces that together reach every case of the chain this wizard hands off to (or of the card itself),
    each driven to an end. Greedy in breadth-first order: the next trace goes to the nearest case not yet reached."""
    ho = j.handoff(origin)
    if ho is None:
        card, g = origin, j.graph(origin)
        starts = {g.start(ctx): ([], ctx)}
        cases = chain_cases(card, card, ctx, j.cfg.need("cases"))
    else:
        card = ho[0]
        g = j.graph(card)
        cctx = j.chain_context(origin, ctx)
        starts = {}
        for v, wpath in handed_valuations(j, origin, ctx).items():
            starts.setdefault(g.start({**cctx, **dict(v)}), (wpath, dict(v)))
        cases = chain_cases(card, origin, cctx, j.cfg.need("cases"))
    first: dict[str, tuple] = {}

    def visit(s, es):
        for e in es:
            for c in case_hits(g, e, e.target):
                first.setdefault(c, (s, e))

    r = explore(g, list(starts), visit)
    reasons = {c.split(":")[0]: c for c in cases if ":" in c.split("=", 1)[1]}
    traces: list[Trace] = []
    covered: dict[str, int] = {}
    uncovered: dict[str, str] = {}
    order = sorted(first, key=lambda c: (_depth(r, first[c][0]), c))
    for c in order:
        if c in covered or c not in cases:
            continue
        s, e = first[c]
        path = path_to(r, s) + [(s, e)]
        root = path[0][0] if path else s
        wpath, handed = starts[root]
        try:
            t = _trace_through(j, origin, ctx, card, wpath, handed, path, texts, start=root)
        except PlanError as err:
            uncovered[c] = str(err)
            continue
        traces.append(t)
        for h in _trace_cases(j, t):
            if h in cases:
                covered.setdefault(h, len(traces) - 1)
    for c in cases:
        if c in covered:
            continue
        base = c.split(":")[0] if "=refused:" in c else None
        if base and base in covered:
            covered[c] = covered[base]          # the same trace, with the proxy answering that reason id
        elif c not in uncovered:
            uncovered[c] = _why_unreached(g, c, bool(ho))
    del reasons
    return Cover(origin, ctx, card, cases, traces, covered, uncovered, r.states, r.edges)


def _why_unreached(g: CardGraph, case: str, handed: bool) -> str:
    """Why no run reaches a case: said from the card, never guessed."""
    member, _, value = case.partition("=")
    value = value.split(":")[0]
    m = g.m
    if member in g.ex.collapsed:
        return ("a read nothing on the screen observes: the explorer keeps no status for it (CSD5 section 7.3), so "
                "no run can be told apart by it")
    if member in m.locals:
        sets = {str(e["set"][member]).lower() for i in m.instances for _, effs in m._effects(i)
                for e in m._walk(effs) if isinstance(e.get("set"), dict) and member in e["set"]}
        if value not in sets and value != m.init[member]:
            return f"no effect of the card sets `{member} = {value}` (the value is declared and never given)"
    return ("not reachable in this context from what the wizard can hand over" if handed
            else "not reachable in this context")


def _depth(r: Reach, s: tuple) -> int:
    n = 0
    while r.parent[s] is not None:
        s = r.parent[s][0]
        n += 1
    return n


def _trace_cases(j: Journey, t: Trace) -> set[str]:
    out = set()
    for st in t.steps:
        if st.member:
            out.add(f"{st.member}={st.outcome}")
    for card, vals in t.finals.items():
        for k, v in vals.items():
            if k == "result" or k.endswith("_result"):
                out.add(f"{k}={v}")
    # every value a result local held on the way, not only at the end
    return out | _result_values_on_the_way(j, t)


def _result_values_on_the_way(j: Journey, t: Trace) -> set[str]:
    return set(getattr(t, "_results_seen", set()))


def _trace_through(j: Journey, origin: str, ctx: dict, card: str, wpath: list, handed: dict,
                   path: list[tuple[tuple, Edge]], texts: dict, start: tuple | None = None) -> Trace:
    """A trace that follows `path` through the chain (after the wizard's own path to the hand-off), then goes on to
    an end by the happy answers."""
    g = j.graph(card)
    at = path[-1][1].target if path else None
    hops = [Hop(card, e, s, e.target) for s, e in path]
    tail_from = at if at is not None else (path[0][0] if path else start)
    if tail_from is not None and not (path and path[-1][1].leaves):
        tail = _to_any_end(j, g, tail_from)
        if tail is None:
            raise PlanError(f"{card}: from the case's state no run reaches an end with the happy answers")
        hops += tail
    wants = {card: Wants(defaults={})}
    results = set()
    for h in hops:
        for k, i in g.ex.ix.items():
            if k == "result" or k.endswith("_result"):
                results.add(f"{k}={h.after[i]}")
    if card == origin:
        steps, unarm = steps_of(j, hops, wants)
        t = Trace(None, [card], {card: ctx}, {}, [], steps,
                  {card: g.values(hops[-1].after) if hops else (g.values(start) if start else {})},
                  unarmable=unarm)
    else:
        wg = j.graph(origin)
        whops = [Hop(origin, e, s, e.target) for s, e in wpath]
        wsteps, u1 = steps_of(j, whops, {origin: Wants(defaults={})})
        cctx = j.chain_context(origin, ctx)
        hand = Step(len(wsteps) + 1, card, "handoff",
                    f"{origin} hands {', '.join(f'{k}={v}' for k, v in handed.items())} to {card} "
                    f"({', '.join(f'{k}={v}' for k, v in cctx.items())})")
        csteps, u2 = steps_of(j, hops, wants, start_n=len(wsteps) + 2)
        mark_settle(wsteps + [hand] + csteps)
        t = Trace(None, [origin, card], {origin: ctx, card: cctx}, {}, [], wsteps + [hand] + csteps,
                  {origin: wg.values(whops[-1].after) if whops else {},
                   card: g.values(hops[-1].after) if hops else (g.values(start) if start else {})},
                  handed=handed, unarmable=u1 + u2)
    t._results_seen = results  # type: ignore[attr-defined]
    keys = sorted({s.text_key for s in t.steps if s.text_key})
    t.text_keys = keys
    missing = [k for k in keys if k not in texts]
    if missing:
        raise PlanError(f"the trace types into {missing}; give those texts")
    t.exit = classify_end(j, origin, ctx, t)
    return t


def _to_any_end(j: Journey, g: CardGraph, s: tuple) -> list[Hop] | None:
    """The shortest happy-answer path from `s` to a leaving act or a terminal state of a card that hands off nothing."""
    if any(e.leaves for e, _ in allowed_edges(g, s)) is False and _terminal(g, s) and g.handoff is None:
        return []
    return search(g, [s], Wants(defaults=j.ov.node_default(g.id)),
                  goal_state=lambda u: _terminal(g, u) and g.handoff is None and not any(e.leaves for e in g.edges(u)),
                  goal_edge=lambda u, e: e.leaves)


def classify_end(j: Journey, origin: str, ctx: dict, t: Trace) -> str | None:
    """The exit (or `other:<name>`) the trace ends in, read from its last card's last state."""
    card = t.cards[-1]
    g = j.graph(card)
    vals = t.finals.get(card) or {}
    if not vals:
        return None
    s = tuple(vals.get(n, "-") if j.graph(card).m.kind[n] != "snapshot" else "-" for n in g.m.slots)
    # the end is judged on the state BEFORE the leaving act (the act leaves the state as it was)
    for ex in j.ov.destinations.values():
        if origin in ex.origins and ctx in ex.origins[origin]:
            try:
                if g.guard(ex.ends_src, f"exit {ex.name}")(s):
                    return ex.name
            except PlanError:
                continue
    for name, o in j.ov.other_ends.items():
        if o.get("card") == card and g.guard(str(o["ends"]), f"other_end {name}")(s):
            return f"other:{name}"
    return None


# ─── chaos ───────────────────────────────────────────────────────────────────

def chaos(j: Journey, origin: str, ctx: dict, seed: int, texts: dict, max_steps: int = 200,
          armable_only: bool = True) -> Trace:
    """One random walk to an end. The person's acts follow the shortest happy path to an end from wherever the walk
    is; at each node answer the branch is drawn at random from the ones the card allows (and, with `armable_only`,
    that the case proxy can produce on a real node). The same seed gives the same walk."""
    rng = random.Random(seed)
    ho = j.handoff(origin)
    wg = j.graph(origin)
    if ho is not None:
        vals = handed_valuations(j, origin, ctx)
        keys = sorted(vals)
        v = keys[rng.randrange(len(keys))]
        wpath = vals[v]
        card = ho[0]
        g = j.graph(card)
        s = g.start({**j.chain_context(origin, ctx), **dict(v)})
        handed = dict(v)
    else:
        card, g, s, wpath, handed = origin, wg, wg.start(ctx), [], {}
    s0 = s
    path: list[tuple[tuple, Edge]] = []
    for _ in range(max_steps):
        es = [e for e, _ in allowed_edges(g, s, any_answer=True)]
        if not es:
            break
        answers = [e for e in es if e.kind == "answer" or e.instant]
        if armable_only:
            answers = [e for e in answers if _armable(j, g, e)]
        acts = [e for e in es if not (e.kind == "answer" or e.instant)]
        leaving = [e for e in acts if e.leaves]
        if leaving and not answers:
            path.append((s, leaving[0]))
            break
        if answers:
            e = answers[rng.randrange(len(answers))]
        else:
            nxt = _to_any_end(j, g, s)
            if not nxt:
                if acts:
                    e = acts[0]
                else:
                    break
            else:
                e = nxt[0].edge
                if e.kind == "answer" or e.instant:
                    e = answers[0] if answers else e
        path.append((s, e))
        if e.leaves:
            break
        s = e.target
    t = _trace_through(j, origin, ctx, card, wpath, handed, path, texts, start=s0)
    t.answers = {"seed": seed}
    return t


def _armable(j: Journey, g: CardGraph, e: Edge) -> bool:
    members = list(e.instant) or [(e.member, e.outcome)]
    for member, outcome in members:
        arm, why = _arm_for(j, g, e, member, outcome, dict(e.carries), Wants(defaults=j.ov.node_default(g.id)))
        if why:
            return False
    return True


#: The CSD/6 word for an exit is a destination (CIRISConstitution#274).
check_destinations = check_exits
