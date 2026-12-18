"""A card explored in parts, small enough to read, under the planner's own CardGraph.

The engine reads a card through `card_plan.CardGraph`, the consumer's card model behind it (`csd_engine`). Here that
model is stood in for (`install`) by one card written out in Python with the members CardGraph and the journey read:
its slots, its guards, its instances and the explorer's labelled successors, in the card model's own order (a pending
read's answers first, then the instances as declared). So the parts are walked by the engine's own code.

People, in two parts:

    contacts   the read `contacts` (it carries `rows`); `load`, the app's own ask as the screen opens; `list_poll`,
               the list reading itself again; `chat`, a row's Open chat, which leaves the screen
    groups     the read `groups` (it carries `any`); `load_groups`; `open_group`, which leaves; the context key
               `window`; and `pick_filter`, a Choice of the local `filter` (`all` or `mine`)

With `chat_needs_filter`, `chat` is enabled only on `mine`: `filter` is then a crossing, listed in both parts, and
only `pick_filter`, in the other part, changes it. With `sheet`, the groups part has a ConfirmSheet too: `leave_group`
opens `leave_sheet`, whose confirm asks the groups again; the one open-sheet slot, `sheet`, is that part's input, and
while the sheet is open the card does nothing else but answer what it asked.
"""

from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace

from ciris_harness import card_plan as cp

IDENT = re.compile(r"^[a-z][a-z0-9_]*$")


class CardError(Exception):
    pass


#: The card's own split, as `csd:parts` declares it: `filter` is the groups part's own.
PARTS = {"crossings": [],
         "parts": {"contacts": {"inputs": ["contacts"], "instances": ["list", "load", "list_poll", "chat"]},
                   "groups": {"inputs": ["groups", "window", "filter"],
                              "instances": ["groups_block", "load_groups", "open_group", "pick_filter"]}}}
#: With `chat_needs_filter`, `chat` reads `filter` too: it is a crossing, listed in both parts.
PARTS_CROSSING = {"crossings": ["filter"],
                  "parts": {"contacts": {**PARTS["parts"]["contacts"], "inputs": ["contacts", "filter"]},
                            "groups": PARTS["parts"]["groups"]}}
DEFS = {"has_rows": "contacts = ok and contacts.rows = true", "has_groups": "groups = ok and groups.any = true"}


#: The split the card declares, for the card as it is built (`chat_needs_filter`, `sheet`).
DECLARED = "declared"


def declared(chat_needs_filter: bool = False, sheet: bool = False) -> dict:
    d = PARTS_CROSSING if chat_needs_filter else PARTS
    if not sheet:
        return d
    g = d["parts"]["groups"]
    return {**d, "parts": {**d["parts"], "groups": {"inputs": g["inputs"] + ["sheet"],
                                                    "instances": g["instances"] + ["leave_group", "leave_sheet"]}}}


class Model:
    """The card model's Model, for People: what CardGraph, split_wants and steps_of read. `parts`: the card's
    `csd:parts` (None: the card is explored whole)."""

    def __init__(self, parts=DECLARED, chat_needs_filter: bool = False, unsound=(), sheet: bool = False):
        self.card = "CSD-005"
        self.parts_decl = declared(chat_needs_filter, sheet) if parts == DECLARED else parts
        self.sheet = sheet
        self.unsound = list(unsound)           # what check_parts says of the split
        self.context, self.takes = ["window"], []
        self.slots = ["contacts", "contacts.rows", "groups", "groups.any", "filter", "window", "sheet"]
        self.kind = {"contacts": "read", "contacts.rows": "carry", "groups": "read", "groups.any": "carry",
                     "filter": "local", "window": "context", "sheet": "sheet"}
        read = ["idle", "pending", "ok", "failed"]
        self.domain = {"contacts": read, "contacts.rows": ["-", "true", "false"], "groups": read,
                       "groups.any": ["-", "true", "false"], "filter": ["all", "mine"], "window": ["wide", "compact"],
                       "sheet": ["none", "leave_sheet"] if sheet else ["none"]}
        self.init = {"contacts": "idle", "contacts.rows": "-", "groups": "idle", "groups.any": "-", "filter": "all",
                     "window": "wide", "sheet": "none"}
        self.reads = {"contacts": {"carries": {"rows": {}}}, "groups": {"carries": {"any": {}}}}
        self.writes, self.flights, self.previews, self.locals = {}, [], {}, {"filter": {"type": "enum"}}
        self.problems: list = []
        self.defs_src = dict(DEFS)
        self.blocks = {"surface": {"screen": "Contacts"}, "inputs": {"defs": dict(DEFS)}}
        self.surface = "people"
        self.ix = {n: i for i, n in enumerate(self.slots)}
        self.instances = [
            {"id": "list", "primitive": "StateBlock",
             "states": {"idle": "contacts = idle", "loading": "contacts = pending", "populated": "contacts = ok"}},
            {"id": "load", "primitive": "Action", "present": "contacts = idle", "effect": [{"ask": "contacts"}]},
            {"id": "list_poll", "primitive": "Action", "present": "contacts = ok", "effect": [{"ask": "contacts"}]},
            {"id": "chat", "primitive": "Action", "present": "has_rows",
             "enabled": "filter = mine" if chat_needs_filter else None, "effect": [{"leave": True}]},
            {"id": "groups_block", "primitive": "StateBlock",
             "states": {"idle": "groups = idle", "loading": "groups = pending", "populated": "groups = ok"}},
            {"id": "load_groups", "primitive": "Action", "present": "groups = idle", "effect": [{"ask": "groups"}]},
            {"id": "open_group", "primitive": "Action", "present": "has_groups", "effect": [{"leave": True}]},
            {"id": "pick_filter", "primitive": "Choice", "var": "filter"},
        ] + ([{"id": "leave_group", "primitive": "Action", "present": "has_groups", "effect": [{"open": "leave_sheet"}]},
              {"id": "leave_sheet", "primitive": "ConfirmSheet", "confirm": [{"ask": "groups"}]}] if sheet else [])
        for i in self.instances:
            i["_present"], i["_enabled"] = i.get("present"), i.get("enabled")
            if i["primitive"] == "StateBlock":
                i["_states"] = dict(i["states"])

    # ── guards: `a = v`, `a != v`, a def, `not` before a term, joined by `and` ──

    def names(self, src) -> set:
        out = set()
        for term in str(src).split(" and "):
            term = term.strip().removeprefix("not ").strip()
            out.add(re.split(r"\s*!?=\s*", term)[0])
        return out

    def holds(self, src, s) -> bool:
        if src is None or src is True:
            return True
        for term in str(src).split(" and "):
            term = term.strip()
            neg = term.startswith("not ")
            term = term.removeprefix("not ").strip()
            if "!=" in term:
                k, v = (x.strip() for x in term.split("!="))
                ok = s[self.ix[k]] != v
            elif "=" in term:
                k, v = (x.strip() for x in term.split("="))
                ok = s[self.ix[k]] == v
            elif term in self.defs_src:
                ok = self.holds(self.defs_src[term], s)
            else:
                ok = s[self.ix[term]] == "true"
            if ok == neg:
                return False
        return True

    def guard(self, src, where):
        for n in self.names(src):
            if n not in self.ix and n not in self.defs_src:
                self.problems.append(f"L8 {self.card}: {where} names `{n}`, which the card does not declare")
        return str(src)

    def fn(self, tree):
        return lambda s: self.holds(tree, s)

    # ── effects ──

    def _effects(self, inst):
        return [("effect", inst.get("effect") or [])]

    def _walk(self, effs):
        return list(effs or [])

    def tags(self, inst):
        if inst["primitive"] == "ConfirmSheet":
            return [("", f"sheet_people_{inst['id']}"), ("confirm", f"btn_people_{inst['id']}_confirm"),
                    ("cancel", f"btn_people_{inst['id']}_cancel")]
        return [("", f"btn_people_{inst['id']}")]

    def prefix_of(self, inst):
        return "choice"


class Explorer:
    """The card model's Explorer, for People: the start, and every labelled successor in the model's order."""

    def __init__(self, m: Model):
        self.m, self.ix = m, m.ix
        self.sheet_i = self.ix["sheet"]

    def initial(self, values=None):
        s = [self.m.init[n] for n in self.m.slots]
        for k, v in (values or {}).items():
            if k not in self.ix or str(v) not in self.m.domain[k]:
                raise CardError(f"{self.m.card}: no start with `{k} = {v}`")
            s[self.ix[k]] = str(v)
        return tuple(s)

    def norm(self, s):
        return tuple(s)

    def apply(self, e, s):
        t = list(s)
        if "ask" in e:
            t[self.ix[e["ask"]]] = "pending"
            for c in self.m.reads[e["ask"]]["carries"]:
                t[self.ix[f"{e['ask']}.{c}"]] = "-"
        elif "set" in e:
            for k, v in e["set"].items():
                t[self.ix[k]] = str(v)
        elif "open" in e:
            t[self.sheet_i] = e["open"]
        return [tuple(t)]

    def run(self, effs, s):
        out = [s]
        for e in effs or []:
            out = [u for t in out for u in self.apply(e, t)]
        return out

    def run_ok(self, e, s):
        return self.run(e.get("on_ok") or [], s)

    def successors(self, s):
        m, ix, out = self.m, self.ix, []
        for r, body in m.reads.items():
            if s[ix[r]] != "pending":
                continue
            t = list(s)
            t[ix[r]] = "failed"
            out.append((f"{r} fails", tuple(t)))
            (c,) = body["carries"]
            for v in ("true", "false"):
                t = list(s)
                t[ix[r]], t[ix[f"{r}.{c}"]] = "ok", v
                out.append((f"{r} answered ({c}={v})", tuple(t)))
        open_sheet = s[self.sheet_i]
        if open_sheet != "none":                # while a sheet is open, its confirm and its cancel and nothing else
            closed = list(s)
            closed[self.sheet_i] = "none"
            inst = next(i for i in m.instances if i["id"] == open_sheet)
            out += [(f"confirm {open_sheet}", t) for t in self.run(inst.get("confirm"), tuple(closed))]
            out.append((f"cancel {open_sheet}", tuple(closed)))
            return out
        for inst in m.instances:
            if inst["primitive"] not in ("Action", "Choice"):
                continue
            if not m.holds(inst["_present"], s) or not m.holds(inst["_enabled"], s):
                continue
            if inst["primitive"] == "Action":
                out += [(f"press {inst['id']}", t) for t in self.run(inst.get("effect"), s)]
                continue
            var = inst["var"]
            for v in m.domain[var]:
                if v != s[ix[var]]:
                    t = list(s)
                    t[ix[var]] = v
                    out.append((f"pick {inst['id']}.{v}", tuple(t)))
        return out


def parse_parts(m: Model):
    d = m.parts_decl
    parts = {p: {("i", x) for x in b.get("inputs") or []} | {("v", x) for x in b.get("instances") or []}
             for p, b in d["parts"].items()}
    return parts, set(d.get("crossings") or []), []


def check_parts(m: Model):
    return list(m.unsound)


def part_elements(m: Model):
    changes = {"load": {"contacts"}, "list_poll": {"contacts"}, "load_groups": {"groups"}, "pick_filter": {"filter"},
               "leave_sheet": {"groups"}}
    els = {("i", n): {"changes": set()} for n in ("contacts", "groups", "filter", "window") + (("sheet",) if m.sheet
                                                                                              else ())}
    els.update({("v", i["id"]): {"changes": set(changes.get(i["id"], ()))} for i in m.instances})
    return els


def _parse_guard(src):
    if "((" in str(src):
        raise CardError(f"guard `{src}`: cannot read at `((`")
    return str(src)


def install(monkeypatch, model: Model, functions=None) -> None:
    """Stand the card model in for this one card: `card_plan.csd5` answers as csd_engine would. `functions` replaces
    what `csd_engine.optional` gives (a model that predates the parts functions gives None)."""
    fns = {"parse_parts": parse_parts, "check_parts": check_parts, "part_elements": part_elements}
    if functions is not None:
        fns = functions
    monkeypatch.setattr(cp, "csd5", SimpleNamespace(
        IDENT=IDENT, CardError=CardError, load_registry=lambda path: {"registry": True},
        load_model=lambda path, reg: (model, None), Explorer=Explorer,
        has_leave=lambda effs: any(isinstance(e, dict) and e.get("leave") for e in effs or []),
        parse_guard=_parse_guard, guard_names=lambda tree: Model.names(model, tree),
        option_owns=lambda old, opt: False, read_blocks=lambda path: {},
        optional=lambda name: fns.get(name)))


def graph(monkeypatch, extra=None, **model_kw) -> cp.CardGraph:
    """CardGraph over People, with the overlay entry `extra` (default: `load` is the app's own act)."""
    m = Model(**model_kw)
    install(monkeypatch, m)
    cfg = SimpleNamespace(card_files=lambda card: [Path(f"{card}-people.md")], registry=None, cards=Path("cards"))
    return cp.CardGraph("CSD-005", {"auto": ["load"], "poll": ["list_poll"]} if extra is None else extra,
                        reg={"registry": True}, cfg=cfg)
