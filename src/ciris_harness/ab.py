"""A/B: the same run spec run twice per platform, arm A (the `client` input) and arm B, against the same server and
the same seed; each arm's record kept; one comparison record and one static page with the arms side by side.

    ab: sha:1a2b3c4d                                    # arm B's client: any form `client` takes
    ab_variant: CIRIS_VARIANT_LAYOUT=cards CIRIS_VARIANT_ONBOARDING=short   # and/or arm B's variant
    ciris-harness ab compare --records records --capture capture --out ab --into records

THE ARMS. Arm A is the run as asked. Arm B is the same spec, mode, target, server, agent and seed, with the client
`ab` names (resolved like `client`: pin, vX.Y.Z, preview-<tag>, sha:<commit>) and the environment `ab_variant`
names. Either may be left out, not both; an arm B that resolves to arm A (the same client and no variant) is
refused, because a comparison of a thing with itself says nothing. The run spec may set both, as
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

THE VERDICT is the worse of the two arms. An arm that failed does not hide the other: both are in the record and on
the page. An arm with no record, or no stills manifest when stills were asked for, is an `error` by name. That the
arms look different is never a failure: telling them apart is what the comparison is for.

THE PAGE (`index.html`): one self-contained file. No external assets (the stills are embedded up to EMBED_MAX_BYTES;
past that they are linked beside it, and the page says so). Readable on a phone. Light and dark follow the reader's
setting.
"""

from __future__ import annotations

import argparse
import base64
import difflib
import hashlib
import html
import importlib
import json
import re
import sys
import time
from pathlib import Path
from typing import Optional

from ciris_harness import capped
from ciris_harness import capture as cap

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
    if not legs:
        raise AbError("ab: the arms are clients, run on platform legs; this run has no `platforms`")
    if inputs["mode"] not in AB_MODES:
        raise AbError(f"ab compares card runs (modes {list(AB_MODES)}), not mode {inputs['mode']}")
    if minutes > capped.CAP_MINUTES:           # resolve clamps first; this holds the plan to the per-mesh cap
        raise AbError(f"ab: an arm holds its mesh {minutes} min, more than the {capped.CAP_MINUTES}-minute cap")
    client_b = resolve_b(client_spec) if client_spec else dict(client_a)
    if same_client(client_a, client_b) and not variant:
        raise AbError(f"ab: arm B is arm A (client {client_b.get('spec')!r} resolves to the same "
                      f"{client_b.get('version') or client_b.get('commit')}, and no variant); nothing to compare")
    return {"seed": seed, "minutes_per_arm": minutes, "mesh_minutes": 2 * minutes * len(legs),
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
        run = _load(p.with_name(f"first_run-{plat}.json")) or _load(p.with_name(f"scene-{plat}.json"))
        out.setdefault(plat, {})[arm] = {"leg": doc, "first_run": run,
                                         "capture": cap if cap.is_dir() else None, "dir": p.parent}
    return out


def _plan_lines(first_run: Optional[dict]) -> list[str]:
    steps = ((first_run or {}).get("plan") or {}).get("steps") or []
    return [" ".join(str(x) for x in (s.get("device") or "", s.get("kind"), s.get("card"), s.get("inst") or "",
                                       s.get("value") or "") if x != "").strip() for s in steps]


def _destination(arm: dict) -> dict:
    fr = arm.get("first_run") or {}
    steps = fr.get("steps") or []
    row = next((m for m in (arm["leg"].get("mode") or []) if str(m.get("name", "")).startswith("first run")), {})
    dest = ((fr.get("request") or {}).get("destination") or (fr.get("plan") or {}).get("exit")
            or str(row.get("name", "")).replace("first run ", "") or None)
    if fr.get("command") == "scene":
        row = next((m for m in (arm["leg"].get("mode") or []) if m.get("name") == "scene"), {})
        dest = (fr.get("plan") or {}).get("scene")
    out = {"name": dest, "reached": bool(fr.get("ok")) if fr else row.get("verdict") == "pass",
           "steps": len(steps), "seconds": round(sum(float(s.get("seconds") or 0) for s in steps), 2),
           "wall_seconds": row.get("seconds")}
    if fr.get("beats"):
        out["beats"] = [{k: b.get(k) for k in ("name", "verdict", "steps", "seconds")} for b in fr["beats"]]
    return out


def _manifest(arm: dict) -> Optional[dict]:
    cap = arm.get("capture")
    return _load(cap / "stills" / "manifest.json") if cap else None


def _image_lib():
    """Pillow, when it can be imported (optional; never a dependency of this package)."""
    try:
        img, chops = importlib.import_module("PIL.Image"), importlib.import_module("PIL.ImageChops")
        return img, chops, f"Pillow {getattr(importlib.import_module('PIL'), '__version__', '?')}"
    except Exception:  # noqa: BLE001 — absent or broken, either way there is no figure
        return None


def pixel_difference(a: Path, b: Path, lib=None) -> tuple[Optional[float], str]:
    """(share of pixels that differ in any channel, 0..1, or None; why None)."""
    lib = lib if lib is not None else _image_lib()
    if not lib:
        return None, "no image library (Pillow) could be imported where the comparison ran"
    img, chops, _ = lib
    try:
        ia, ib = img.open(a).convert("RGBA"), img.open(b).convert("RGBA")
    except Exception as e:  # noqa: BLE001
        return None, f"a still could not be decoded ({type(e).__name__}: {e})"
    if ia.size != ib.size:
        return None, f"the stills are different sizes ({ia.size[0]}x{ia.size[1]} and {ib.size[0]}x{ib.size[1]})"
    diff = chops.difference(ia, ib).convert("L")
    hist = diff.histogram()
    total = ia.size[0] * ia.size[1]
    return (round((total - hist[0]) / total, 6) if total else 0.0), ""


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
                         "seed": leg.get("seed"), "destination": _destination(a)}
        if stills_wanted and _manifest(a) is None:
            problems.append(f"arm {arm} on {platform}: no stills manifest (harness-capture-{leg.get('leg')})")
    la, lb = (_plan_lines(by_arm[x].get("first_run")) if x in by_arm else [] for x in ARMS)
    diff = list(difflib.unified_diff(la, lb, "arm a", "arm b", lineterm="", n=1))
    moments = []
    ma, mb = (((_manifest(by_arm[x]) or {}).get("stills") or []) if x in by_arm else [] for x in ARMS)
    keys = list(dict.fromkeys([(s["name"], s["device"]) for s in ma + mb]))
    for name, device in keys:
        row = {"name": name, "device": device}
        missing = []
        for arm, rows in (("a", ma), ("b", mb)):
            s = next((x for x in rows if (x["name"], x["device"]) == (name, device)), None)
            ok = s is not None and s.get("status") == "pass" and s.get("path")
            row[arm] = {"sha256": s.get("sha256") if s else None, "status": s.get("status") if s else "missing",
                        "why": (s.get("why") if s else f"arm {arm}'s manifest has no such moment"),
                        "caption": (s or {}).get("caption", ""), "step": (s or {}).get("step"),
                        "file": str(by_arm[arm]["capture"] / "stills" / s["path"]) if ok else None}
            if not ok:
                missing.append(arm)
        if missing:
            row.update(differ=None, pixel_diff=None,
                       why="missing in arm " + " and ".join(missing) + ": " + "; ".join(
                           f"{x}: {row[x]['status']} ({row[x]['why']})" for x in missing))
        else:
            row["differ"] = row["a"]["sha256"] != row["b"]["sha256"]
            if row["differ"]:
                row["pixel_diff"], why = pixel_difference(Path(row["a"]["file"]), Path(row["b"]["file"]), lib)
            else:
                row["pixel_diff"], why = 0.0, ""
            row["why"] = why
        moments.append(row)
    verdict = worst([arms_out[x]["verdict"] for x in ARMS] + (["error"] if problems else []))
    return {"platform": platform, "verdict": verdict, "problems": problems, "arms": arms_out,
            "plan": {"same": not diff, "a_steps": len(la), "b_steps": len(lb), "diff": diff}, "moments": moments}


def compare(found: dict, stills_wanted: bool = True, plan: Optional[dict] = None, lib=None) -> dict:
    """The comparison record over `discover()`'s result. `plan` is resolve's `ab` (the arms as asked)."""
    lib = lib if lib is not None else _image_lib()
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
            "ok": verdict == "pass", "failure": why, "plan": plan,
            "pixel_diff": {"library": lib[2] if lib else None,
                           "why": "" if lib else "no image library (Pillow) could be imported; each figure is null"},
            "platforms": plats}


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
pre{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:8px;overflow-x:auto;font-size:.8rem}
.scroll{overflow-x:auto}
"""


def _e(x) -> str:
    return html.escape("" if x is None else str(x), quote=True)


def _badge(v: str) -> str:
    return f'<span class="badge {_e(v)}">{_e(str(v).upper())}</span>'


def _img(file: Optional[str], out_dir: Path, budget: list) -> str:
    if not file or not Path(file).is_file():
        return ""
    data = Path(file).read_bytes()
    if budget[0] + len(data) <= EMBED_MAX_BYTES:
        budget[0] += len(data)
        return f'<img alt="" src="data:image/png;base64,{base64.b64encode(data).decode("ascii")}">'
    rel = Path("stills") / hashlib.sha256(data).hexdigest()[:16] / Path(file).name
    (out_dir / rel).parent.mkdir(parents=True, exist_ok=True)
    (out_dir / rel).write_bytes(data)
    budget[1] += 1
    return f'<img alt="" src="{_e(rel.as_posix())}">'


def _client(c: Optional[dict]) -> str:
    c = c or {}
    return f"{c.get('spec') or '?'} → {c.get('version') or (c.get('commit') or '')[:12] or '?'}"


def page(doc: dict, out_dir: Path) -> str:
    budget = [0, 0]
    plan = doc.get("plan") or {}
    arms = plan.get("arms") or {}
    parts = ["<!doctype html><html lang=en><head><meta charset=utf-8>",
             '<meta name=viewport content="width=device-width,initial-scale=1">',
             f"<title>A/B comparison</title><style>{CSS}</style></head><body><main>",
             f"<h1>A/B comparison {_badge(doc['verdict'])}</h1>"]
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
    for p, v in doc["platforms"].items():
        parts.append(f"<h2>{_e(p)} {_badge(v['verdict'])}</h2>")
        for prob in v["problems"]:
            parts.append(f'<p class="error">{_e(prob)}</p>')
        parts.append('<div class="scroll"><table><tr><th></th><th>verdict</th><th>destination</th><th>reached</th>'
                     "<th>steps</th><th>seconds</th></tr>")
        for a in ARMS:
            x = v["arms"][a]
            d = x.get("destination") or {}
            parts.append(f"<tr><td>{a.upper()}</td><td>{_badge(x['verdict'])}</td><td>{_e(d.get('name'))}</td>"
                         f"<td>{_e(d.get('reached'))}</td><td>{_e(d.get('steps'))}</td><td>{_e(d.get('seconds'))}"
                         "</td></tr>")
        parts.append("</table></div>")
        for a in ARMS:
            if v["arms"][a]["verdict"] != "pass":
                parts.append(f"<p>Arm {a.upper()}: {_e(v['arms'][a].get('failure'))}</p>")
        pl = v["plan"]
        parts.append(f"<h3>Plan</h3><p>{'The two arms followed the same plan' if pl['same'] else 'The plans differ'}"
                     f" ({pl['a_steps']} and {pl['b_steps']} steps).</p>")
        if pl["diff"]:
            parts.append(f"<pre>{_e(chr(10).join(pl['diff']))}</pre>")
        if v["moments"]:
            parts.append("<h3>Moments</h3>")
        for m in v["moments"]:
            if m["differ"] is None:
                tag = f'<span class="error">{_e(m["why"])}</span>'
            elif m["differ"]:
                fig = f"{m['pixel_diff'] * 100:.2f}% of pixels" if m["pixel_diff"] is not None else _e(m["why"])
                tag = f'<span class="differ">differs: {fig}</span>'
            else:
                tag = '<span class="same">identical</span>'
            cap = m["a"].get("caption") or m["b"].get("caption")
            parts.append(f'<div class="moment"><h3>{_e(m["name"])} <span class="tag">({_e(m["device"])}) {tag}'
                         f"</span></h3>" + (f"<p>{_e(cap)}</p>" if cap else "") + '<div class="pair">')
            for a in ARMS:
                s = m[a]
                body = _img(s.get("file"), out_dir, budget) or (
                    f'<div class="miss">arm {a.upper()}: {_e(s["status"])}<br>{_e(s["why"])}</div>')
                parts.append(f'<div class="cell"><strong>{a.upper()}</strong>{body}<div class="meta">step '
                             f"{_e(s.get('step'))} · {_e((s.get('sha256') or '-')[:16])}</div></div>")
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
    line = f"A/B: {doc['verdict']}" + (f" ({doc['failure']})" if doc["failure"] else "") + f"; page {pg}"
    if args.summary:
        with Path(args.summary).open("a", encoding="utf-8") as fh:
            fh.write("## harness: A/B\n\n" + line + "\n")
    print(line, file=sys.stderr if doc["verdict"] != "pass" else sys.stdout)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
