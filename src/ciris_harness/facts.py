"""A device's own facts answer the plan.

A card can declare an input that is a fact of the device and not a choice of the person. CIRISClient's setup card
has one, `device.on_device`: a phone offers a model on the device and a desktop does not, and the plan to
`new_id_with_agent` differs by it. The app knows the fact. A plan made without it is a desktop's plan, and a phone
leg driven by it fails at the provider step (CIRISAgent run 49133751356).

THE HOST PART. `harness_ports.register(facts=...)`, optional like `still`:

    facts(device, screen) -> {"<input name>": str | bool, ...}

The keys are the cards' input names as `--answers` takes them (`device.on_device`). The engine calls the part once
per device, after the app is up and before it plans, and uses what it returns as answers UNDER every explicit one.

WHERE AN ANSWER COMES FROM, weakest first (the record's `answers` says which, per name):

    default    the destination's own answers, in the consumer's overlay
    fact       the host's `facts` part
    observed   what the app drew before the plan (the overlay's `observe:` rows, as before)
    spec       the run spec's `devices.<device>.answers`
    asked      `--answers` on the command line

A later one wins. A fact that an explicit answer replaced is in the record's `facts.overridden`, with what replaced
it and from where.

WHAT IS REFUSED. A part that raises, or answers something that is not a mapping of input name to a string or true
or false, is an `error` naming it, before any step. So is a key the cards do not declare: the message names the key
and lists the inputs there are (card_plan.answer_names). With no part registered nothing changes.

A RUN SPEC'S DEVICE ANSWERS (`spec_answers`). A device's `answers` are read as a dial reads them: `age`, `visible`
and `steward` are the dial's words for the cards' own names (card_dial.ALIASES), and `name`, `username` and
`password` are texts the run types (card_dial.TEXT_WORDS), not answers.

REPLAY. The run record's request keeps the facts the host said and the spec's answers, and a replay plans from
those, so it does not depend on the device still saying the same.
"""

from __future__ import annotations

from typing import Optional

#: Where a planned answer came from, weakest first.
SOURCES = ("default", "fact", "observed", "spec", "asked")
ABSENT, READ, RECORDED, ERROR, NOT_READ = "absent", "read", "recorded", "error", "not read"
#: The most of a host's own words a record carries.
WHY_MAX = 300
REMOTE_WHY = ("device {d} is driven by a worker on another runner, so its facts do not reach the plan, which this "
              "process makes; give them in the spec (devices.{d}.answers)")


def absent() -> dict:
    return {"status": ABSENT, "said": {}, "why": ""}


def recorded(said: Optional[dict]) -> dict:
    """The facts a record holds, for a replay: used as they were said, and the host is not asked again."""
    return {"status": RECORDED, "said": dict(said or {}), "why": ""}


def read(device: str, screen, part=None) -> dict:
    """What the host's `facts` part says of one device: {status, said, why}. `absent` with no part; `read` with
    what it said; `error` when it raised or answered something that is not a mapping of names to strings or
    booleans. Never raises."""
    if part is None:
        from ciris_harness import harness_ports as ports  # noqa: PLC0415
        try:
            part = ports.host().facts
        except Exception:  # noqa: BLE001 — an adapter that does not import is a part that is not there
            part = None
    if part is None:
        return absent()
    try:
        got = part(device, screen)
    except Exception as e:  # noqa: BLE001 — the record names the part and what it raised; nothing is driven
        return {"status": ERROR, "said": {}, "why": f"the host's `facts` part raised {type(e).__name__} for device "
                                                    f"{device}: {str(e)[:WHY_MAX]}"}
    if not isinstance(got, dict):
        return {"status": ERROR, "said": {}, "why": f"the host's `facts` part answered {repr(got)[:WHY_MAX]} for "
                                                    f"device {device}, not a mapping of input name to a string or "
                                                    "true or false"}
    bad = sorted(repr(k) for k, v in got.items() if not isinstance(k, str) or not k or not isinstance(v, (str, bool)))
    if bad:
        return {"status": ERROR, "said": {}, "why": f"the host's `facts` part answered {', '.join(bad)[:WHY_MAX]} "
                                                    f"for device {device} with something that is not a string or "
                                                    "true or false (or under a name that is not one)"}
    return {"status": READ, "said": dict(got), "why": ""}


def undeclared(said: dict, names: list) -> str:
    """Why these facts cannot answer the plan, or "": a key the cards do not declare, with the inputs there are."""
    bad = sorted(k for k in said if k not in names)
    if not bad:
        return ""
    return (f"the host's `facts` part names {bad}, which the cards do not declare; the inputs there are: "
            f"{', '.join(names) or '(none)'}")


def layer(**by_source) -> tuple[dict, dict]:
    """(the answers, where each came from) from layers named by source, a later source in SOURCES winning."""
    answers, sources = {}, {}
    for src in SOURCES:
        for k, v in (by_source.get(src) or {}).items():
            answers[k], sources[k] = v, src
    return answers, sources


def planned(trace_answers: dict, sources: dict) -> dict:
    """The record's `answers`: every answer the plan was made with, and where it came from. A name the layers did
    not give is the destination's own, a `default`."""
    return {k: {"value": v, "from": sources.get(k, "default")} for k, v in (trace_answers or {}).items()}


def record(said: dict, answers: dict, sources: dict) -> dict:
    """The record's `facts`: {status, why, said, used, overridden}. `used` are the facts that answered the plan;
    `overridden` each fact an explicit answer replaced: what the host said, what replaced it, and from where."""
    used = {k: v for k, v in said["said"].items() if sources.get(k) == "fact"}
    over = {k: {"fact": v, "value": answers[k], "by": sources[k]} for k, v in said["said"].items()
            if k in sources and sources[k] != "fact"}
    return {"status": said["status"], "why": said["why"], "said": dict(said["said"]), "used": used,
            "overridden": over}


def spec_answers(spec: Optional[dict], device: Optional[str]) -> tuple[dict, dict]:
    """(answers, texts) the run spec gives one device, as a dial reads a device's `answers`: the dial's words
    become the cards' names, and the words that are texts become texts. A word given a value it does not take
    is a card_dial.DialError (a PlanError), by name."""
    from ciris_harness import card_dial as cd  # noqa: PLC0415
    body = ((spec or {}).get("devices") or {}).get(device) if device else None
    answers, texts = {}, {}
    for k, v in ((body or {}).get("answers") or {}).items():
        if k in cd.TEXT_WORDS:
            for t in cd.TEXT_WORDS[k]:
                texts[t] = str(v)
        elif k in cd.ALIASES:
            name, table = cd.ALIASES[k]
            if table is not None and v not in table:
                raise cd.DialError(f"device `{device}`: `{k}` is one of {sorted(map(str, table))}, not {v!r}")
            answers[name] = table[v] if table is not None else v
        else:
            answers[k] = v
    return answers, texts


def for_devices(spec_devices: dict, screens: dict, names_of, part=None) -> dict:
    """The facts of every device of a dial or scene: device -> {status, why, said, used, overridden}. A device with
    a Screen in this process is asked; one without is `not read`, saying why. `names_of(device)` gives the inputs
    the cards declare for that device's destination (or raises a PlanError the plan will raise again)."""
    from ciris_harness import card_plan as cp  # noqa: PLC0415
    out = {}
    for d, body in (spec_devices or {}).items():
        if not isinstance(body, dict) or not body.get("destination"):
            continue
        if d not in screens:
            out[d] = {"status": NOT_READ, "why": REMOTE_WHY.format(d=d), "said": {}, "used": {}, "overridden": {}}
            continue
        said = read(d, screens[d], part)
        if said["status"] == READ and said["said"]:
            try:
                why = undeclared(said["said"], names_of(d))
            except cp.PlanError:
                why = ""
            if why:
                said = {"status": ERROR, "said": {}, "why": f"device {d}: {why}"}
        given = (body.get("answers") or {})
        # in a dial every explicit answer is the spec's; a dial's word (`age`) and the card's name for it are one
        from ciris_harness import card_dial as cd  # noqa: PLC0415
        explicit = {(cd.ALIASES[k][0] if k in cd.ALIASES else k): v for k, v in given.items()
                    if k not in cd.TEXT_WORDS}
        answers, sources = layer(fact=said["said"], spec=explicit)
        out[d] = record(said, answers, sources)
    return out


def under(spec_devices: dict, facts_by_device: dict) -> dict:
    """The devices with each one's used facts put UNDER its own answers, for the planner."""
    out = {}
    for d, body in (spec_devices or {}).items():
        used = (facts_by_device.get(d) or {}).get("used") or {}
        out[d] = {**body, "answers": {**used, **(body.get("answers") or {})}} if used and isinstance(body, dict) \
            else body
    return out


def problems(facts_by_device: dict) -> list:
    """Each device whose facts are an `error`, as one sentence."""
    return [v["why"] for v in (facts_by_device or {}).values() if v.get("status") == ERROR]
