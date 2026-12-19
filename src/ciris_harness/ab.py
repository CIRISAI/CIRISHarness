"""A/B: the same run spec run twice per platform, arm A (the `client` input) and arm B, against the same server and
the same seed; each arm's record kept; one comparison record and one static page with the arms side by side.

    ab: sha:1a2b3c4d                                    # arm B's client: any form `client` takes, or `aa`
    ab_variant: CIRIS_VARIANT_LAYOUT=cards CIRIS_VARIANT_ONBOARDING=short   # and/or arm B's variant
    ciris-harness ab compare --records records --capture capture --out ab --into records

THE ARMS. Arm A is the run as asked. Arm B is the same spec, mode, target, server, agent and seed, with the client
`ab` names (resolved like `client`: pin, vX.Y.Z, preview-<tag>, sha:<commit>) and the environment `ab_variant`
names. Either may be left out, not both; an arm B that resolves to arm A (the same client and no variant) is
refused, because a comparison of a thing with itself says nothing, unless it is asked for by name: `ab: aa` is
arm A's client twice with no variant (an A/A run). Its record and page are labelled A/A, and every difference in it
is noise between two runs of the same thing. An `ab: aa` input over a spec that names a variant sets the spec's
variant aside and says so (the plan's `variant_set_aside`); `aa` with a variant beside it is refused. The run spec
may set both, as
`ab: {client: <spec>, variant: "CIRIS_VARIANT_X=y ..."}`, for an input left empty.

HOW ARM B'S CLIENT GETS BUILT. Each arm is its own platform leg, a matrix entry of its own (`android-a`,
`android-b`), on its own runner. The consumer's platform host builds and installs the client, as it does today. The
engine hands it what the arm is, through the job's environment (`platform declare` writes them): HARNESS_ARM (a or
b), HARNESS_CLIENT_SPEC, _FORM, _VERSION and _COMMIT (this arm's client, resolved), HARNESS_SEED, each
CIRIS_VARIANT_<NAME>, and HARNESS_ARM_CLIENT (the identity as JSON; every record the job writes names this arm's
client, not the run's). When the arm's client is a commit (`sha:`), the job also checks that commit out at
`harness-arm-client/` and exports HARNESS_CLIENT_TREE, so a build line can point at it (`gradle -p
${HARNESS_CLIENT_TREE}/client`). A tag or preview is a release the host downloads.

THE CAP IS PER MESH, AND THE COST IS SAID. The cap (capped.py) bounds how long ONE mesh is held, not a budget summed
over meshes: five platform legs already hold their nodes side by side. An arm is more legs, each held to the same
cap as any leg (`duration_minutes`, at most capped.CAP_MINUTES); nothing is halved. What doubles is the cost, and it
is not silent: the plan's `mesh_minutes` (minutes x 2 arms x legs) is in the resolve record and its summary.

THE COMPARISON (`ab compare`, run in the verdict job before the merge, so the verdict counts it). Per platform: each
arm's verdict and why, its steps and seconds to the destination and whether it got there, and the difference between
the two arms' plans (the plan is the cards' own; a difference means the apps drew different answers before
planning). Per moment of the run spec's stills: both stills' sha256, whether they differ, and the share of pixels
that differ when an image library (Pillow) can be imported, `null` otherwise, saying why. A still missing from an arm
is named: which arm, and the manifest's reason.

NOISE AND CHANGE (CIRISHarness#28; stills.py takes the frames). Each arm's still has a noise floor: the share of
pixels by which a second frame of the same arm, taken a moment later, differs from it. The moment's `floor` is the
larger of the two arms' floors, and `beyond_noise` is true when `pixel_diff` is more than NOISE_MARGIN times the
floor, false when it is not (or when no compared pixel differs), and null when the figure or either arm's floor is
unknown. A manifest from before there were frames has `floor: null`, `floor_why: no second frame`, and compares as
it did. A floor of 0 (a settled screen) would make one changed digit beyond it, so a difference is also read against
a minimum (CIRISHarness#83): the larger of the arms' manifests' `floor_minimum` (the run spec's
`stills_floor.minimum`, else stills.FLOOR_MINIMUM), in each platform's `noise` with where it came from and what each
arm declared seeded. Each moment says which of the two decided (`floor_used`: `measured` or `minimum`). The moment's
masks (the spec's `mask` on the still) are left out of every figure and are in the record and
on the page.

THE VERDICT is the worse of the two arms. An arm that failed does not hide the other: both are in the record and on
the page. An arm with no record, or no stills manifest when stills were asked for, is an `error` by name. That the
arms look different is never a failure: telling them apart is what the comparison is for.

THE PAGE (`index.html`): one self-contained file. No external assets (the stills are embedded up to EMBED_MAX_BYTES;
past that they are linked beside it, and the page says so). Readable on a phone. Light and dark follow the reader's
setting. A moment reads "identical", "differs: 18.30% of pixels (noise floor 0.20%)", or "4.43% of pixels, within
the noise floor (4.60%)"; its masks are drawn on both stills and listed with their reasons.
"""

from __future__ import annotations

import argparse
import base64
import difflib
import hashlib
import html
import json
import re
import sys
import time
from pathlib import Path
from typing import Optional

from ciris_harness import capped
from ciris_harness import capture as cap
from ciris_harness import cycles as cy
from ciris_harness import stills as st

ARMS = ("a", "b")
#: CIRIS_VARIANT_<NAME>=<value>: an upper-case name, a value of safe characters (it reaches a job's environment).
VARIANT_RE = re.compile(r"^(CIRIS_VARIANT_[A-Z][A-Z0-9_]{0,47})=([A-Za-z0-9._:/@+,-]{0,128})$")
VARIANT_MAX = 16
#: Modes an A/B run compares: card runs, whose steps and moments mean the same thing in both arms.
AB_MODES = ("run", "scene")
#: The most the page embeds; past it, stills are linked beside the page.
EMBED_MAX_BYTES = 40 * 1024 * 1024
#: The hash-pinned requirements file the verdict job installs Pillow from (`ab pillow-requirements` prints it).
PILLOW_REQUIREMENTS = Path(__file__).with_name("pillow-requirements.txt")
RECORD = "ab-comparison.json"
#: The `ab` value that asks for an A/A run: arm B is arm A's client, with no variant.
AA = "aa"
#: `beyond_noise` is true when a moment's pixel_diff is more than this many times its noise floor.
NOISE_MARGIN = 1.5
NOISE_RULE = (f"beyond_noise is true when pixel_diff is more than {NOISE_MARGIN:g} times the floor (the larger of "
              "the two arms' within-arm floors) and more than the minimum floor; false when it is not, when it is "
              "at most the minimum, or when no compared pixel differs; and null when pixel_diff is unknown, or the "
              "floor is unknown and pixel_diff is above the minimum")
PAGE = "index.html"
WORST = ("error", "fail", "unimplemented", "pass")


class AbError(ValueError):
    """The A/B request is malformed or cannot fit; the message names the input."""


def worst(statuses) -> str:
    s = set(statuses)
    return next((x for x in WORST if x in s), "pass") if s else "error"


# ─── the request ─────────────────────────────────────────────────────────────

def parse_variant(text) -> dict:
    """`CIRIS_VARIANT_<NAME>=<value> ...` (spaces between pairs) or a mapping, to {name: value}. Every malformed
    pair, a duplicate, or more than VARIANT_MAX is refused by name."""
    if text is None or text == "":
        return {}
    if isinstance(text, dict):
        pairs = [f"{k}={v}" for k, v in text.items()]
    elif isinstance(text, str):
        pairs = text.split()
    else:
        raise AbError(f"ab_variant is `CIRIS_VARIANT_<NAME>=<value> ...`, not {text!r}")
    out: dict = {}
    for p in pairs:
        m = VARIANT_RE.match(p)
        if not m:
            raise AbError(f"ab_variant {p!r} is not CIRIS_VARIANT_<NAME>=<value> (NAME upper-case letters, digits "
                          "and _; the value letters, digits and . _ : / @ + , -, at most 128)")
        if m.group(1) in out:
            raise AbError(f"ab_variant names {m.group(1)} twice")
        out[m.group(1)] = m.group(2)
    if len(out) > VARIANT_MAX:
        raise AbError(f"ab_variant sets {len(out)} variables; at most {VARIANT_MAX}")
    return out


def from_spec(spec_ab) -> tuple[str, dict]:
    """The run spec's `ab:` as (client spec, variant). A string is the client alone."""
    if spec_ab is None:
        return "", {}
    if isinstance(spec_ab, str):
        return spec_ab, {}
    if not isinstance(spec_ab, dict) or set(spec_ab) - {"client", "variant"}:
        raise AbError(f"`ab` is a client spec, or {{client, variant}}, not {spec_ab!r}")
    client = spec_ab.get("client") or ""
    if not isinstance(client, str):
        raise AbError(f"ab.client is a client spec (a string), not {client!r}")
    return client, parse_variant(spec_ab.get("variant"))


def asked(inputs: dict, spec: dict) -> bool:
    return bool(inputs.get("ab") or inputs.get("ab_variant") or (spec or {}).get("ab"))


def same_client(a: dict, b: dict) -> bool:
    return (a.get("form"), a.get("version"), a.get("commit")) == (b.get("form"), b.get("version"), b.get("commit"))


def arms(inputs: dict, spec: dict, legs: list, minutes: int, client_a: dict, resolve_b, seed: str) -> dict:
    """The A/B plan `resolve` emits: both arms, the seed, the minutes. `resolve_b(spec) -> identity dict` resolves arm
    B's client (components.resolve_component, faked in tests). Raises AbError naming what cannot be done."""
    spec_client, spec_variant = from_spec((spec or {}).get("ab"))
    client_spec = str(inputs.get("ab") or spec_client or "")
    variant = parse_variant(inputs.get("ab_variant")) if inputs.get("ab_variant") else spec_variant
    if not client_spec and not variant:
        raise AbError("ab: arm B needs `ab` (a client) or `ab_variant` (CIRIS_VARIANT_<NAME>=<value> pairs)")
    aa, set_aside = client_spec == AA, {}
    if aa and variant:
        # a variant given where `aa` was (both inputs, or both in the spec) contradicts it; an `ab: aa` input over
        # a spec that names a variant is the same spec run as A/A, and the plan says what it set aside
        if inputs.get("ab_variant") or not inputs.get("ab"):
            raise AbError(f"ab: `{AA}` is arm A twice, to measure the noise between two runs; it takes no variant "
                          f"({' '.join(f'{k}={v}' for k, v in variant.items())})")
        set_aside, variant = variant, {}
    if not legs:
        raise AbError("ab: the arms are clients, run on platform legs; this run has no `platforms`")
    if inputs["mode"] not in AB_MODES:
        raise AbError(f"ab compares card runs (modes {list(AB_MODES)}), not mode {inputs['mode']}")
    if minutes > capped.CAP_MINUTES:           # resolve clamps first; this holds the plan to the per-mesh cap
        raise AbError(f"ab: an arm holds its mesh {minutes} min, more than the {capped.CAP_MINUTES}-minute cap")
    client_b = resolve_b(client_spec) if client_spec and not aa else dict(client_a)
    if same_client(client_a, client_b) and not variant and not aa:
        raise AbError(f"ab: arm B is arm A (client {client_b.get('spec')!r} resolves to the same "
                      f"{client_b.get('version') or client_b.get('commit')}, and no variant); nothing to compare "
                      f"(`ab: {AA}` asks for that on purpose, to measure the noise between two runs)")
    return {"seed": seed, "minutes_per_arm": minutes, "mesh_minutes": 2 * minutes * len(legs), "aa": aa,
            **({"variant_set_aside": set_aside} if aa else {}),
            "arms": {"a": {"client": client_a, "variant": {}}, "b": {"client": client_b, "variant": variant}}}


def leg_entries(base: list, plan: dict) -> list:
    """The platform matrix with each leg twice, once per arm (`<platform>-a`, `<platform>-b`)."""
    out = []
    for leg in base:
        for arm in ARMS:
            a = plan["arms"][arm]
            c = a["client"]
            e = {**leg, "name": f"{leg['platform']}-{arm}", "arm": arm, "seed": plan["seed"], "client": c,
                 "variant": a["variant"]}
            if leg.get("cross"):                   # each arm is its own group of legs on the mailbox
                e["cross"] = {**leg["cross"], "run": f"{leg['cross']['run']}-{arm}"}
            if c.get("form") == "sha" and c.get("commit"):
                e["client_checkout"] = {"repository": (c.get("detail") or {}).get("repo") or "CIRISAI/CIRISClient",
                                        "ref": c["commit"]}
            out.append(e)
    return out


def leg_env(leg: dict, workspace: str = "") -> dict:
    """What `platform declare` exports for an arm's leg: who the arm is, its client, its seed, its variant."""
    if not leg.get("arm"):
        return {}
    c = leg.get("client") or {}
    env = {"HARNESS_ARM": leg["arm"], "HARNESS_LEG_NAME": leg.get("name", ""), "HARNESS_SEED": str(leg.get("seed", "")),
           "HARNESS_CLIENT_SPEC": str(c.get("spec", "")), "HARNESS_CLIENT_FORM": str(c.get("form", "")),
           "HARNESS_CLIENT_VERSION": str(c.get("version", "")), "HARNESS_CLIENT_COMMIT": str(c.get("commit", "")),
           "HARNESS_ARM_CLIENT": json.dumps(c, separators=(",", ":"), sort_keys=True)}
    if leg.get("client_checkout"):
        env["HARNESS_CLIENT_TREE"] = str(Path(workspace or ".") / "harness-arm-client")
    for k, v in (leg.get("variant") or {}).items():
        if not VARIANT_RE.match(f"{k}={v}"):
            raise AbError(f"the leg's variant {k}={v!r} is not one resolve would emit")
        env[k] = v
    return env


# ─── the comparison ──────────────────────────────────────────────────────────

def _load(p: Path) -> Optional[dict]:
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return doc if isinstance(doc, dict) else None


def discover(records: Path, capture: Path) -> dict:
    """{platform: {arm: {"leg": record, "first_run": record|None, "capture": dir|None, "dir": records dir}}} from
    the workflow's layout: records/<artifact>/platform-<p>.json naming its arm, capture/harness-capture-<leg>/."""
    out: dict = {}
    for p in sorted(Path(records).rglob("platform-*.json")):
        doc = _load(p)
        if not doc or doc.get("arm") not in ARMS:
            continue
        plat, arm = doc.get("platform"), doc["arm"]
        name = doc.get("leg") or f"{plat}-{arm}"
        cap = Path(capture) / f"harness-capture-{name}"
        # a journey's record is the arm's run (journey.py); the first run before it only made the app owned
        prelude = _load(p.with_name(f"first_run-{plat}.json"))
        run = _load(p.with_name(f"journey-{plat}.json")) or prelude or _load(p.with_name(f"scene-{plat}.json"))
        out.setdefault(plat, {})[arm] = {"leg": doc, "first_run": run,
                                         "prelude": prelude if run is not prelude else None,
                                         "capture": cap if cap.is_dir() else None, "dir": p.parent}
    return out


def _plan_lines(first_run: Optional[dict]) -> list[str]:
    """One line per planned step: who takes it, its kind, its card and instance, and whether it is navigation."""
    steps = ((first_run or {}).get("plan") or {}).get("steps") or []
    return [" ".join(str(x) for x in (s.get("device") or "", s.get("by") or "", s.get("kind"), s.get("card"),
                                       s.get("inst") or "", s.get("value") or "",
                                       "(navigation)" if (s.get("other") or {}).get("navigation") else "")
                     if x != "").strip() for s in steps]


def _plan_counts(first_run: Optional[dict]) -> dict:
    """The plan's counts: what the record says, else counted from its steps (a record cut before it said them)."""
    from ciris_harness import card_plan as cp  # noqa: PLC0415
    plan = (first_run or {}).get("plan") or {}
    return dict(plan.get("counts") or cp.counts(plan.get("steps") or []))


COUNTED = ("steps", "person", "navigation", "app", "node")


def plan_difference(ca: dict, cb: dict) -> dict:
    """Arm B less arm A, for each count (`person`: the steps the person takes; `navigation`: of them, the shell's)."""
    return {k: int(cb.get(k) or 0) - int(ca.get(k) or 0) for k in COUNTED}


def difference_says(ca: dict, cb: dict) -> str:
    """The difference in words: "Arm B: 2 fewer steps the person takes (3 against 5); 1 fewer of them navigation
    (0 against 1); 8 steps against 11 in all." Equal counts read "the same steps the person takes (3)"."""
    d = plan_difference(ca, cb)

    def part(k, what):
        n = d[k]
        if n == 0:
            return f"the same {what} ({int(ca.get(k) or 0)})"
        return f"{abs(n)} {'fewer' if n < 0 else 'more'} {what} ({int(cb.get(k) or 0)} against {int(ca.get(k) or 0)})"
    return (f"Arm B: {part('person', 'steps the person takes')}; {part('navigation', 'of them navigation')}; "
            f"{int(cb.get('steps') or 0)} steps against {int(ca.get('steps') or 0)} in all.")


def _destination(arm: dict) -> dict:
    fr = arm.get("first_run") or {}
    steps = fr.get("steps") or []
    row = next((m for m in (arm["leg"].get("mode") or []) if str(m.get("name", "")).startswith("first run")), {})
    dest = ((fr.get("request") or {}).get("destination") or (fr.get("plan") or {}).get("exit")
            or str(row.get("name", "")).replace("first run ", "") or None)
    if fr.get("command") == "scene":
        row = next((m for m in (arm["leg"].get("mode") or []) if m.get("name") == "scene"), {})
        dest = (fr.get("plan") or {}).get("scene")
    journey = bool((fr.get("request") or {}).get("journey"))
    if journey:
        row = next((m for m in (arm["leg"].get("mode") or []) if str(m.get("name", "")).startswith("journey")), row)
    out = {"name": dest, "reached": bool(fr.get("ok")) if fr else row.get("verdict") == "pass",
           "steps": len(steps), "seconds": round(sum(float(s.get("seconds") or 0) for s in steps), 2),
           "wall_seconds": row.get("seconds"), "counts": _plan_counts(fr) if fr else {}, "journey": journey}
    if journey:
        # what made the app owned is not the journey's: its destination and verdict are said, never counted
        pre = arm.get("prelude") or {}
        out["prelude"] = {"name": (pre.get("request") or {}).get("destination"), "ok": bool(pre.get("ok"))} \
            if pre else None
        out["timing"] = fr.get("timing") or {}
    if fr.get("beats"):
        out["beats"] = [{k: b.get(k) for k in ("name", "verdict", "steps", "seconds")} for b in fr["beats"]]
    return out


def _manifest(arm: dict) -> Optional[dict]:
    cap = arm.get("capture")
    return _load(cap / "stills" / "manifest.json") if cap else None


#: The pixel figures are stills.py's, so the camera, the contact sheet and this comparison compute them one way.
pixel_difference = st.pixel_difference


def _masks(rows) -> list:
    """The masks either arm's manifest names for a moment, each once: what one arm was told not to compare is
    not compared."""
    out: list = []
    for s in rows:
        for m in (s or {}).get("mask") or []:
            if m not in out:
                out.append(m)
    return out


def beyond_noise(pixel_diff: Optional[float], floor: Optional[float], minimum: float = 0.0) -> Optional[bool]:
    """NOISE_RULE."""
    if pixel_diff == 0:
        return False
    if pixel_diff is None:
        return None
    if pixel_diff <= minimum:
        return False
    if floor is None:
        return None
    return pixel_diff > max(NOISE_MARGIN * floor, minimum)


def floor_used(floor: Optional[float], minimum: float) -> Optional[str]:
    """Which bar a difference was read against: `minimum` when it is the higher (or the floor is unknown), else
    `measured`."""
    if floor is None:
        return "minimum" if minimum > 0 else None
    return "minimum" if minimum > NOISE_MARGIN * floor else "measured"


def noise_of(manifests: dict) -> dict:
    """A platform's `noise`: the minimum floor its arms' manifests state (the larger, when they differ), where it
    came from, and what each arm declared seeded."""
    stated = {a: m for a, m in manifests.items() if m and m.get("floor_minimum") is not None}
    if not stated:
        return {"minimum": st.FLOOR_MINIMUM, "from": "default (no manifest states one)",
                "seeded": {a: list((m or {}).get("data_seeded") or []) for a, m in manifests.items()}}
    top = max(stated, key=lambda a: float(stated[a]["floor_minimum"]))
    values = {float(m["floor_minimum"]) for m in stated.values()}
    return {"minimum": float(stated[top]["floor_minimum"]),
            "from": (stated[top].get("floor_minimum_from") or "spec") + (
                "" if len(values) == 1 else f" (the arms differ; arm {top}'s, the larger)"),
            "seeded": {a: list((m or {}).get("data_seeded") or []) for a, m in manifests.items()}}


def compare_platform(platform: str, by_arm: dict, stills_wanted: bool, lib=None) -> dict:
    problems, arms_out = [], {}
    for arm in ARMS:
        a = by_arm.get(arm)
        if a is None:
            problems.append(f"arm {arm} on {platform} left no record")
            arms_out[arm] = {"verdict": "error", "failure": "no record", "destination": None}
            continue
        leg = a["leg"]
        arms_out[arm] = {"verdict": leg.get("verdict") or "error", "failure": leg.get("failure"),
                         "board": leg.get("board"), "client": leg.get("client"), "variant": leg.get("variant") or {},
                         "seed": leg.get("seed"), "destination": _destination(a), "cycles": cy.for_ab(leg)}
        if stills_wanted and _manifest(a) is None:
            problems.append(f"arm {arm} on {platform}: no stills manifest (harness-capture-{leg.get('leg')})")
    la, lb = (_plan_lines(by_arm[x].get("first_run")) if x in by_arm else [] for x in ARMS)
    diff = list(difflib.unified_diff(la, lb, "arm a", "arm b", lineterm="", n=1))
    moments = []
    manifests = {x: _manifest(by_arm[x]) if x in by_arm else None for x in ARMS}
    noise = noise_of(manifests)
    ma, mb = (((manifests[x] or {}).get("stills") or []) for x in ARMS)
    keys = list(dict.fromkeys([(s["name"], s["device"]) for s in ma + mb]))
    for name, device in keys:
        row = {"name": name, "device": device}
        missing = []
        found = {arm: next((x for x in rows if (x["name"], x["device"]) == (name, device)), None)
                 for arm, rows in (("a", ma), ("b", mb))}
        row["mask"] = _masks(found.values())
        for arm in ARMS:
            s = found[arm]
            ok = s is not None and s.get("status") == "pass" and s.get("path")
            row[arm] = {"sha256": s.get("sha256") if s else None, "status": s.get("status") if s else "missing",
                        "why": (s.get("why") if s else f"arm {arm}'s manifest has no such moment"),
                        "caption": (s or {}).get("caption", ""), "step": (s or {}).get("step"),
                        "file": str(by_arm[arm]["capture"] / "stills" / s["path"]) if ok else None,
                        "frames": 1 + len(s.get("frames") or []) if ok else 0,
                        "quiet": (s or {}).get("quiet"), "quiet_why": (s or {}).get("quiet_why", ""),
                        "settled": ((s or {}).get("settle") or {}).get("settled"),
                        "status_bar": (s or {}).get("status_bar")}
            # the floor is computed here, where the image library is, over the moment's masks from both arms
            row[arm]["floor"], row[arm]["floor_why"] = (
                st.floor_of({**s, "mask": row["mask"]}, by_arm[arm]["capture"] / "stills", lib) if ok
                else (None, "the still is missing"))
            if not ok:
                missing.append(arm)
        unknown = [x for x in ARMS if row[x]["floor"] is None]
        row["floor"] = None if unknown else max(row[x]["floor"] for x in ARMS)
        row["floor_why"] = "; ".join(f"arm {x}: {row[x]['floor_why']}" for x in unknown)
        if missing:
            row.update(differ=None, pixel_diff=None, beyond_noise=None,
                       why="missing in arm " + " and ".join(missing) + ": " + "; ".join(
                           f"{x}: {row[x]['status']} ({row[x]['why']})" for x in missing))
        else:
            row["differ"] = row["a"]["sha256"] != row["b"]["sha256"]
            if row["differ"]:
                row["pixel_diff"], why = pixel_difference(Path(row["a"]["file"]), Path(row["b"]["file"]), lib,
                                                          row["mask"])
            else:
                row["pixel_diff"], why = 0.0, ""
            row["why"] = why
            row["beyond_noise"] = beyond_noise(row["pixel_diff"], row["floor"], noise["minimum"])
        row["minimum"], row["floor_used"] = noise["minimum"], floor_used(row["floor"], noise["minimum"])
        row["unsettled"] = [x for x in ARMS if row[x]["settled"] is False]
        moments.append(row)
    verdict = worst([arms_out[x]["verdict"] for x in ARMS] + (["error"] if problems else []))
    ca, cb = (_plan_counts(by_arm[x].get("first_run")) if x in by_arm else {} for x in ARMS)
    return {"platform": platform, "verdict": verdict, "problems": problems, "arms": arms_out,
            "plan": {"same": not diff, "a_steps": len(la), "b_steps": len(lb), "diff": diff,
                     "counts": {"a": ca, "b": cb}, "difference": plan_difference(ca, cb),
                     "says": difference_says(ca, cb)},
            "noise": noise, "moments": moments}


def compare(found: dict, stills_wanted: bool = True, plan: Optional[dict] = None, lib=None) -> dict:
    """The comparison record over `discover()`'s result. `plan` is resolve's `ab` (the arms as asked)."""
    lib = lib if lib is not None else st.image_lib()
    plats = {p: compare_platform(p, found[p], stills_wanted, lib) for p in sorted(found)}
    if not plats:
        verdict, why = "error", "no arm of the A/B run left a platform record"
    else:
        verdict = worst(v["verdict"] for v in plats.values())
        why = "; ".join(f"{p}: " + "; ".join(v["problems"] + [f"arm {a}: {v['arms'][a]['verdict']} "
                                                               f"({v['arms'][a]['failure']})" for a in ARMS
                                                               if v["arms"][a]["verdict"] != "pass"])
                        for p, v in plats.items() if v["verdict"] != "pass") or None
    return {"command": "ab", "started": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "verdict": verdict,
            "ok": verdict == "pass", "failure": why, "plan": plan, "aa": bool((plan or {}).get("aa")),
            "pixel_diff": {"library": lib[2] if lib else None,
                           "why": "" if lib else "no image library (Pillow) could be imported; each figure is null"},
            "noise": {"margin": NOISE_MARGIN, "rule": NOISE_RULE},
            "platforms": plats}


def noise_counts(doc: dict) -> dict:
    """How many moments both arms reached fall on each side of the noise floor: {identical, within, beyond,
    unknown}. `unknown` is a moment that differs and has no figure or no floor to read it against."""
    out = {"identical": 0, "within": 0, "beyond": 0, "unknown": 0}
    for v in doc["platforms"].values():
        for m in v["moments"]:
            if m["differ"] is None:
                continue
            out["identical" if not m["differ"] else "unknown" if m["beyond_noise"] is None
                else "beyond" if m["beyond_noise"] else "within"] += 1
    return out


# ─── the page ────────────────────────────────────────────────────────────────

CSS = """
:root{--bg:#fbfbfa;--fg:#1d1d1b;--muted:#5f5f5a;--card:#fff;--line:#deddd8;--pass:#1d7a46;--fail:#b3261e;
--err:#8a4b00;--unimpl:#5a4fa0;--same:#5f5f5a;--diff:#9a5b00}
@media (prefers-color-scheme:dark){:root{--bg:#161615;--fg:#ecebe6;--muted:#a8a7a0;--card:#1f1f1d;--line:#3a3935;
--pass:#5cc58a;--fail:#ff8a80;--err:#f2b45c;--unimpl:#b3a9ff;--same:#a8a7a0;--diff:#f2b45c}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.45 system-ui,-apple-system,
"Segoe UI",Roboto,sans-serif}main{max-width:1100px;margin:0 auto;padding:16px}h1{font-size:1.4rem;margin:.2rem 0}
h2{font-size:1.15rem;margin:1.6rem 0 .5rem}h3{font-size:1rem;margin:1rem 0 .4rem}p,li{color:var(--muted)}
.badge{display:inline-block;padding:1px 8px;border-radius:9px;font-weight:600;font-size:.8rem;border:1px solid}
.pass{color:var(--pass)}.fail{color:var(--fail)}.error{color:var(--err)}.unimplemented{color:var(--unimpl)}
table{border-collapse:collapse;width:100%;font-size:.9rem}td,th{border-bottom:1px solid var(--line);padding:6px 4px;
text-align:left;vertical-align:top}th{color:var(--muted);font-weight:600}
.pair{display:grid;grid-template-columns:1fr 1fr;gap:8px}.cell{background:var(--card);border:1px solid var(--line);
border-radius:8px;padding:6px;min-width:0}.cell img{width:100%;height:auto;display:block;border-radius:4px}
.miss{display:flex;align-items:center;justify-content:center;min-height:120px;color:var(--err);text-align:center;
font-size:.85rem;padding:8px}.meta{font-size:.78rem;color:var(--muted);word-break:break-all;margin-top:4px}
.moment{margin:1rem 0 1.4rem}.tag{font-size:.82rem}.same{color:var(--same)}.differ{color:var(--diff)}
.shot{position:relative}.mask{position:absolute;border:2px dashed var(--diff);background:repeating-linear-gradient(
45deg,transparent 0 6px,var(--diff) 6px 7px);opacity:.75}
pre{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:8px;overflow-x:auto;font-size:.8rem}
.scroll{overflow-x:auto}
"""


def _e(x) -> str:
    return html.escape("" if x is None else str(x), quote=True)


def _badge(v: str) -> str:
    return f'<span class="badge {_e(v)}">{_e(str(v).upper())}</span>'


def _pct(share: float) -> str:
    return _e(st.percent(share))


def mask_overlay(mask) -> str:
    """The masks drawn over a still: one box each, placed by the same fractions the figures leave out."""
    return "".join(f'<span class="mask" title="{_e(m.get("why"))}" style="left:{float(m["x"]) * 100:.4g}%;'
                   f'top:{float(m["y"]) * 100:.4g}%;width:{float(m["w"]) * 100:.4g}%;'
                   f'height:{float(m["h"]) * 100:.4g}%"></span>' for m in mask or [])


def mask_list(mask) -> str:
    """The masks in words, so a reader knows what was not compared and why."""
    if not mask:
        return ""
    return (f"Not compared ({len(mask)} masked region{'s' if len(mask) != 1 else ''}): " + "; ".join(
        f"{_e(m.get('why'))} (x {m['x']:g}, y {m['y']:g}, w {m['w']:g}, h {m['h']:g})" for m in mask) + ".")


def moment_tag(m: dict) -> str:
    """What a moment's heading says: identical, a difference read against the noise floor, or why there is none;
    and which arm's screen had not settled when its still was taken."""
    tag = _moment_tag(m)
    late = m.get("unsettled") or []
    if late:
        tag += (f' <span class="differ">(arm {" and ".join(x.upper() for x in late)}: the screen had not settled '
                "when the still was taken)</span>")
    return tag


def _moment_tag(m: dict) -> str:
    if m["differ"] is None:
        return f'<span class="error">{_e(m["why"])}</span>'
    if not m["differ"]:
        return '<span class="same">identical</span>'
    if m["pixel_diff"] is None:
        return f'<span class="differ">differs: {_e(m["why"])}</span>'
    fig = f"{_pct(m['pixel_diff'])} of pixels"
    if m["pixel_diff"] == 0:
        return ('<span class="same">the files differ, and no compared pixel does'
                + (" (the difference is under a mask)" if m.get("mask") else "") + "</span>")
    minimum = m.get("minimum") or 0
    if m.get("beyond_noise") is False and m["pixel_diff"] <= minimum:
        return f'<span class="same">{fig}, within the minimum floor ({_pct(minimum)})</span>'
    if m.get("floor") is None:
        return (f'<span class="differ">differs: {fig} (noise floor unknown: '
                f'{_e(m.get("floor_why") or st.NO_SECOND_FRAME)})</span>')
    bar = _pct(m["floor"]) + (f"; the minimum floor {_pct(minimum)} was used" if m.get("floor_used") == "minimum"
                              else "")
    if m.get("beyond_noise"):
        return f'<span class="differ">differs: {fig} (noise floor {bar})</span>'
    return f'<span class="same">{fig}, within the noise floor ({bar})</span>'


def noise_line(noise: Optional[dict]) -> str:
    """A platform's minimum floor and what each arm declared seeded, in words."""
    if not noise:
        return ""
    seeded = noise.get("seeded") or {}
    said = "; ".join(f"arm {a.upper()}: " + (", ".join(seeded[a]) if seeded.get(a) else "none declared")
                     for a in ARMS if a in seeded)
    return (f"<p>Minimum floor {_pct(noise['minimum'])} ({_e(noise.get('from'))}): a difference at or under it is "
            f"within the noise whatever the measured floor. Data seeded by the host: {_e(said or 'none declared')}. "
            "Data that is not seeded (key ids, timestamps, the clock) differs every run unless it is masked.</p>")


def _img(file: Optional[str], out_dir: Path, budget: list, mask=()) -> str:
    if not file or not Path(file).is_file():
        return ""
    data = Path(file).read_bytes()
    if budget[0] + len(data) <= EMBED_MAX_BYTES:
        budget[0] += len(data)
        src = f"data:image/png;base64,{base64.b64encode(data).decode('ascii')}"
    else:
        rel = Path("stills") / hashlib.sha256(data).hexdigest()[:16] / Path(file).name
        (out_dir / rel).parent.mkdir(parents=True, exist_ok=True)
        (out_dir / rel).write_bytes(data)
        budget[1] += 1
        src = _e(rel.as_posix())
    return f'<div class="shot"><img alt="" src="{src}">{mask_overlay(mask)}</div>'


def cycles_table(arms: dict) -> str:
    """Each arm's cycles (cycles.py), one row per cycle and arm: its status and its three timings, side by side.
    "" when neither arm ran one."""
    names = list(dict.fromkeys((c["name"], c["device"]) for a in ARMS for c in (arms.get(a) or {}).get("cycles")
                               or []))
    if not names:
        return ""
    out = ['<h3>Cycles</h3><div class="scroll"><table><tr><th>cycle</th><th>arm</th><th>status</th>'
           "<th>background line (s)</th><th>foreground line (s)</th><th>probes (s)</th><th>why</th></tr>"]
    for name, device in names:
        for a in ARMS:
            c = next((x for x in (arms.get(a) or {}).get("cycles") or [] if (x["name"], x["device"]) ==
                      (name, device)), None)
            if c is None:
                out.append(f"<tr><td>{_e(name)} ({_e(device)})</td><td>{a.upper()}</td><td>{_badge('error')}</td>"
                           f"<td></td><td></td><td></td><td>arm {a}'s record has no such cycle</td></tr>")
                continue
            out.append(f"<tr><td>{_e(name)} ({_e(device)})</td><td>{a.upper()}</td><td>{_badge(c['status'])}</td>"
                       + "".join(f"<td>{_e(c.get(k))}</td>" for k in ("background_line_s", "foreground_line_s",
                                                                      "probes_s"))
                       + f"<td>{_e(c.get('why'))}</td></tr>")
    out.append("</table></div>")
    return "\n".join(out)


def _client(c: Optional[dict]) -> str:
    c = c or {}
    return f"{c.get('spec') or '?'} → {c.get('version') or (c.get('commit') or '')[:12] or '?'}"


def page(doc: dict, out_dir: Path) -> str:
    budget = [0, 0]
    plan = doc.get("plan") or {}
    arms = plan.get("arms") or {}
    kind = "A/A" if doc.get("aa") else "A/B"
    parts = ["<!doctype html><html lang=en><head><meta charset=utf-8>",
             '<meta name=viewport content="width=device-width,initial-scale=1">',
             f"<title>{kind} comparison</title><style>{CSS}</style></head><body><main>",
             f"<h1>{kind} comparison {_badge(doc['verdict'])}</h1>"]
    if doc.get("aa"):
        parts.append("<p>An A/A run: both arms are the same client with no variant. Every difference on this page "
                     "is noise between two runs of the same thing.</p>")
    if doc.get("failure"):
        parts.append(f"<p>{_e(doc['failure'])}</p>")
    parts.append("<table><tr><th>arm</th><th>client</th><th>variant</th></tr>")
    for a in ARMS:
        v = (arms.get(a) or {}).get("variant") or {}
        parts.append(f"<tr><td>{a.upper()}</td><td>{_e(_client((arms.get(a) or {}).get('client')))}</td><td>"
                     + (_e(" ".join(f"{k}={x}" for k, x in v.items())) or "none") + "</td></tr>")
    parts.append("</table>")
    parts.append(f"<p>Seed {_e(plan.get('seed'))}; {_e(plan.get('minutes_per_arm'))} min of mesh per arm. Pixel "
                 f"difference: {_e(doc['pixel_diff']['library'] or doc['pixel_diff']['why'])}.</p>")
    parts.append("<p>Each still's noise floor is the share of pixels by which a second frame of the same arm, taken "
                 "a moment later, differs from it; a moment's floor is the larger of its two arms'. A difference "
                 f"counts as beyond noise when it is more than {NOISE_MARGIN:g} times the floor and more than the "
                 "minimum floor (below, per platform), so a settled screen's floor of 0 does not flag one changed "
                 "digit. The floor catches "
                 "a blinking caret or a running animation. It does not catch a slow fade or a difference in the "
                 "data the two arms drew.</p>")
    for p, v in doc["platforms"].items():
        parts.append(f"<h2>{_e(p)} {_badge(v['verdict'])}</h2>")
        for prob in v["problems"]:
            parts.append(f'<p class="error">{_e(prob)}</p>')
        parts.append('<div class="scroll"><table><tr><th></th><th>verdict</th><th>destination</th><th>reached</th>'
                     "<th>steps</th><th>the person's</th><th>navigation</th><th>the app's</th><th>the node's</th>"
                     "<th>seconds</th></tr>")
        for a in ARMS:
            x = v["arms"][a]
            d = x.get("destination") or {}
            c = d.get("counts") or {}
            parts.append(f"<tr><td>{a.upper()}</td><td>{_badge(x['verdict'])}</td><td>{_e(d.get('name'))}</td>"
                         f"<td>{_e(d.get('reached'))}</td><td>{_e(c.get('steps', d.get('steps')))}</td>"
                         + "".join(f"<td>{_e(c.get(k))}</td>" for k in ("person", "navigation", "app", "node"))
                         + f"<td>{_e(d.get('seconds'))}</td></tr>")
        parts.append("</table></div>")
        parts.append("<p>Steps are the plan's, from the cards: the person's are a press, a pick, a type or a confirm "
                     "(navigation: the shell's presses on the way to a screen); the app's are its own acts; the "
                     "node's are its answers. Seconds are the driven steps' own, with no pace held in them.</p>")
        for a in ARMS:
            pre = ((v["arms"][a].get("destination") or {}).get("prelude"))
            if pre:
                parts.append(f"<p>Arm {a.upper()} started from an app made owned by its first run to "
                             f"{_e(pre.get('name'))} ({'passed' if pre.get('ok') else 'did not pass'}); that run is "
                             "not counted.</p>")
        for a in ARMS:
            if v["arms"][a]["verdict"] != "pass":
                parts.append(f"<p>Arm {a.upper()}: {_e(v['arms'][a].get('failure'))}</p>")
        parts.append(cycles_table(v["arms"]))
        pl = v["plan"]
        parts.append(f"<h3>Plan</h3><p>{'The two arms followed the same plan' if pl['same'] else 'The plans differ'}"
                     f" ({pl['a_steps']} and {pl['b_steps']} steps). {_e(pl.get('says') or '')}</p>")
        if pl["diff"]:
            parts.append(f"<pre>{_e(chr(10).join(pl['diff']))}</pre>")
        if v["moments"]:
            parts.append("<h3>Moments</h3>" + noise_line(v.get("noise")))
        for m in v["moments"]:
            cap = m["a"].get("caption") or m["b"].get("caption")
            parts.append(f'<div class="moment"><h3>{_e(m["name"])} <span class="tag">({_e(m["device"])}) '
                         f"{moment_tag(m)}</span></h3>" + (f"<p>{_e(cap)}</p>" if cap else "")
                         + (f"<p>{mask_list(m.get('mask'))}</p>" if m.get("mask") else "") + '<div class="pair">')
            for a in ARMS:
                s = m[a]
                body = _img(s.get("file"), out_dir, budget, m.get("mask")) or (
                    f'<div class="miss">arm {a.upper()}: {_e(s["status"])}<br>{_e(s["why"])}</div>')
                floor = ("" if not s.get("file") else f" · noise floor {_pct(s['floor'])}"
                         if s.get("floor") is not None else f" · no noise floor ({_e(s.get('floor_why'))})")
                quiet = f" · quiet: error ({_e(s.get('quiet_why'))})" if s.get("quiet") == "error" else ""
                parts.append(f'<div class="cell"><strong>{a.upper()}</strong>{body}<div class="meta">step '
                             f"{_e(s.get('step'))} · {_e((s.get('sha256') or '-')[:16])}{floor}{quiet}</div></div>")
            parts.append("</div></div>")
    if budget[1]:
        parts.append(f"<p>{budget[1]} still(s) past the page's {EMBED_MAX_BYTES // (1024 * 1024)} MB embedding "
                     "budget are linked beside it, under stills/.</p>")
    parts.append(f"<p>Generated {_e(doc['started'])} by ciris-harness ab compare.</p></main></body></html>")
    return "\n".join(parts)


def write(doc: dict, out: Path, into: Optional[Path] = None) -> tuple[Path, Path]:
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    rec = out / RECORD
    rec.write_text(json.dumps(doc, indent=1, sort_keys=True, default=str) + "\n", encoding="utf-8")
    pg = out / PAGE
    pg.write_text(page(doc, out), encoding="utf-8")
    if into is not None:
        Path(into).mkdir(parents=True, exist_ok=True)
        (Path(into) / RECORD).write_text(rec.read_text(encoding="utf-8"), encoding="utf-8")
    return rec, pg


def main(argv: Optional[list] = None) -> int:
    ap = argparse.ArgumentParser(prog="ciris-harness ab", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("compare")
    c.add_argument("--records", required=True, help="the job records (each arm's platform and first-run records)")
    c.add_argument("--capture", default="capture", help="the legs' capture artifacts (harness-capture-<leg>/)")
    c.add_argument("--resolve", help="resolve.json, for the arms as asked (default: found under --records)")
    c.add_argument("--out", default="ab")
    c.add_argument("--into", help="also write the comparison record here, so the verdict merge counts it")
    c.add_argument("--no-stills", action="store_true", help="the run asked for no stills")
    c.add_argument("--summary", help="$GITHUB_STEP_SUMMARY")
    sub.add_parser("pillow-requirements", help="the path of the hash-pinned Pillow requirements file")
    args = ap.parse_args(argv)
    if args.cmd == "pillow-requirements":
        print(PILLOW_REQUIREMENTS)
        return 0 if PILLOW_REQUIREMENTS.is_file() else 1
    res = Path(args.resolve) if args.resolve else next(iter(sorted(Path(args.records).rglob("resolve.json"))), None)
    resolved = ((_load(res) or {}).get("resolved") or {}) if res else {}
    stills_wanted = not args.no_stills and "stills" in cap.parts(resolved.get("capture") or "none")
    doc = compare(discover(Path(args.records), Path(args.capture)), stills_wanted, resolved.get("ab"))
    rec, pg = write(doc, Path(args.out), Path(args.into) if args.into else None)
    kind, n = "A/A" if doc["aa"] else "A/B", noise_counts(doc)
    line = (f"{kind}: {doc['verdict']}" + (f" ({doc['failure']})" if doc["failure"] else "")
            + f"; moments: {n['identical']} identical, {n['within']} within the noise floor, {n['beyond']} beyond "
            f"it, {n['unknown']} that differ with no floor to read them against; page {pg}")
    for p, v in doc["platforms"].items():
        line += f"\n{p}: {v['plan'].get('says') or ''}"
    if args.summary:
        with Path(args.summary).open("a", encoding="utf-8") as fh:
            fh.write(f"## harness: {kind}\n\n" + line + "\n")
    print(line, file=sys.stderr if doc["verdict"] != "pass" else sys.stdout)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
