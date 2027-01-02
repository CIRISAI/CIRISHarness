"""What a call looked like, for a person: who was linked to whom, directly or through another node, and what each link
carried, as sentences, a picture and a table.

    from ciris_harness.server import mesh_report
    row["mesh"] = mesh_report.call_mesh(...)          # one call, from its members' records
    mesh_report.write(folder, run, rows)              # report.html, one .svg a call, report.md (GitHub's summary)

WHERE THE FACTS COME FROM.
  * A link's path is the node's own word: `call/numbers` where the node serves it, else the last `leg_up` or
    `leg_path_changed` event its member heard. `direct` is a punched path, `neighbour` one hop over a shared interface
    (the same machine or network), `forwarded` goes through another node.
  * What a link carried is measured only where the node serves `call/numbers` (`measured`). Elsewhere it is the sound
    and pictures that arrived from that person: the least the link can have carried, and the report says so.
  * Who passed a stream on is worked out, not reported: the stream arrived, its own link carried too little for it,
    and exactly one other link into that viewer carried enough beyond its own. Several such links: nobody is named.

THE PICTURE. People on a circle, grouped by machine. A line is as thick at each end as what leaves that end, so one that
starts thick and ends thin is traffic in one direction. Colour is the kind of path, and what goes through another node is
dashed and meets in the middle. A link that carried next to nothing is faint.
"""

from __future__ import annotations

import html
import json
import math
import re
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

DIRECT, NEAR, THROUGH, UNKNOWN = "direct", "near", "through", "unknown"
KIND_WORDS = {DIRECT: "direct", NEAR: "same machine or network", THROUGH: "through another node", UNKNOWN: "not known"}
#: Why a pair had no direct link, for a person. The node's own word stays in the table of every link.
WHY_WORDS = {"lost": "had one that did not hold", "silent": "had one that went silent", "punch_timeout": "found no way through in time",
             "direct_failed_rejected_other": "were turned down by the other device", "not said": "gave no reason"}
PATH_LINE = re.compile(r"direct link (ESTABLISHED|LOST|not established)[^\n]*?peer=(\S+)([^\n]*)")
#: The time a node writes before a line.
LINE_TIME = re.compile(r"^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d+)Z", re.M)


def kind_of(path: Any) -> str:
    """`call/numbers` says `Direct`, `Neighbour`, `Forwarded { hops: 2 }`; the events say the same in small letters."""
    p = str(path or "").lower()
    return (DIRECT if p.startswith("direct") else NEAR if p.startswith("neighbour") else
            THROUGH if p.startswith("forwarded") else UNKNOWN)


def system_words(system: str) -> str:
    s = system.lower()
    arm = "aarch64" in s or "arm" in s
    if "darwin" in s:
        return "Mac"
    return ("Windows" if "windows" in s else "Linux" if "linux" in s else system or "?") + (" on ARM" if arm else "")


def rate(kbps: Optional[float]) -> str:
    if kbps is None:
        return "-"
    return f"{kbps / 1000:.1f} Mbit/s" if kbps >= 1000 else f"{kbps:.0f} kbit/s"


def labels_of(names: List[str], roles: List[str]) -> Dict[str, str]:
    """`Person 1`, or the role: `Teacher`, `Student 3`."""
    out, seen = {}, {}
    for i, name in enumerate(names):
        role = (roles[i] if i < len(roles) else "person").capitalize()
        seen[role] = seen.get(role, 0) + 1
        alone = roles and roles.count(role.lower()) == 1
        out[name] = role if alone else f"{role} {seen[role]}"
    return out


# ── the facts of one call ───────────────────────────────────────────────────


def _legs(name: str, rec: Dict[str, Any], samples: List[Any], where: Dict[str, str], t1: int) -> Dict[str, Dict[str, Any]]:
    """One member's links when the call was measured: {other: {kind, hops, sent, got, rtt_ms}}."""
    out: Dict[str, Dict[str, Any]] = {}
    for t, ev in rec.get("events") or []:
        if t > t1 or not str(ev.get("type", "")).startswith("leg_"):
            continue
        other = where.get(str(ev.get("node")))
        if other is None or other == name:
            continue
        if ev["type"] == "leg_down":
            out.pop(other, None)
        else:
            out[other] = {"kind": kind_of(ev.get("path") or ev.get("to"))}
    if samples:
        last = {str(leg.get("member")) for leg in (samples[-1][1] or {}).get("legs") or []}
        out, sums = {}, {}
        for _, x in samples:
            for leg in (x or {}).get("legs") or []:
                other = where.get(str(leg.get("member")))
                if other is None or other == name:
                    continue
                s = sums.setdefault(other, {"sent": 0.0, "got": 0.0, "rtt": []})
                s["sent"] += (leg.get("send_bps") or 0) / 1000
                s["got"] += (leg.get("recv_bps") or 0) / 1000
                if leg.get("rtt_ms") is not None:
                    s["rtt"].append(leg["rtt_ms"])
                if str(leg.get("member")) in last:
                    hops = re.search(r"hops: (\d+)", str(leg.get("path")))
                    out[other] = {"kind": kind_of(leg.get("path")), **({"hops": int(hops.group(1))} if hops else {})}
        for other, leg in out.items():
            s = sums[other]
            leg.update(sent=s["sent"] / len(samples), got=s["got"] / len(samples),
                       rtt_ms=sorted(s["rtt"])[len(s["rtt"]) // 2] if s["rtt"] else None)
    return out


def _content(sent: List[Any], got: List[Any], t0: int, t1: int) -> Dict[str, Dict[str, float]]:
    """{v|a: {kbps, arrived_pct}} of one sender as one viewer received it, of what was sent between t0 and t1."""
    have = {(g[0], g[1]) for g in got}
    out = {}
    for media in ("v", "a"):
        want = [r for r in sent if r[0] == media and t0 <= r[2] < t1]
        if want:
            came = [r for r in want if (media, r[1]) in have]
            out[media] = {"kbps": round(sum(r[3] for r in came) * 8e6 / (t1 - t0), 1),
                          "arrived_pct": round(100 * len(came) / len(want), 1)}
    return out


def call_mesh(names: List[str], roles: List[str], machines: Dict[str, Tuple[int, str]], where: Dict[str, str],
              recs: Dict[str, Any], numbers: Dict[str, List[Any]], t0: int, t1: int,
              not_in: Iterable[str] = ()) -> Dict[str, Any]:
    """One call as {people, pipes, flows}. `machines`: name -> (machine, its system). `where`: node key -> name.
    `numbers`: each node's `call/numbers` samples, or nothing."""
    label, away = labels_of(names, roles), set(not_in)
    measured = any(numbers.get(n) for n in names)
    legs = {n: _legs(n, recs.get(n) or {}, numbers.get(n) or [], where, t1) for n in names}
    flows = []
    for tx in names:
        sent = (recs.get(tx) or {}).get("sent") or []
        for rx in names:
            if rx == tx or not sent or rx in away:
                continue
            c = _content(sent, ((recs.get(rx) or {}).get("got") or {}).get(tx, []), t0, t1)
            if c:
                flows.append({"from": tx, "to": rx, "kbps": round(sum(x["kbps"] for x in c.values()), 1),
                              **{{"v": "video_pct", "a": "sound_pct"}[m]: x["arrived_pct"] for m, x in c.items()}})
    content = {(f["from"], f["to"]): f["kbps"] for f in flows}
    pipes = []
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            la, lb = legs[a].get(b), legs[b].get(a)
            if not la and not lb:
                continue
            one = la if la and la["kind"] != UNKNOWN else lb or la or {}
            pipe = {"a": a, "b": b, "kind": one["kind"], "same_machine": machines[a][0] == machines[b][0]}
            if one.get("hops"):
                pipe["hops"] = one["hops"]
            if measured:
                ab = (la or {}).get("sent", (lb or {}).get("got"))
                ba = (lb or {}).get("sent", (la or {}).get("got"))
                pipe.update(ab_kbps=round(ab or 0, 1), ba_kbps=round(ba or 0, 1), rtt_ms=one.get("rtt_ms"))
            else:
                pipe.update(ab_kbps=content.get((a, b), 0.0), ba_kbps=content.get((b, a), 0.0))
            pipes.append(pipe)
    along = {}
    for p in pipes:
        along[(p["a"], p["b"])], along[(p["b"], p["a"])] = p["ab_kbps"], p["ba_kbps"]
    own = {k: (k in along if not measured else along.get(k, 0) >= 0.5 * v) for k, v in content.items()}
    for f in flows:
        k = (f["from"], f["to"])
        f["own_link"] = own[k]
        if own[k] or not f["kbps"]:
            continue
        if measured:
            by = [z for z in names if z not in k
                  and along.get((z, f["to"]), 0) - (content.get((z, f["to"]), 0) if own.get((z, f["to"])) else 0)
                  >= 0.5 * f["kbps"]]
            if len(by) == 1:
                f["by"] = by[0]
    people = []
    for n in names:
        made = sum(r[3] for r in (recs.get(n) or {}).get("sent") or [] if t0 <= r[2] < t1) * 8e6 / (t1 - t0)
        people.append({"name": n, "label": label[n], "machine": machines[n][0], "system": system_words(machines[n][1]),
                       "made_kbps": round(made, 1), "sent_kbps": round(sum(v for (x, _), v in along.items() if x == n), 1),
                       "got_kbps": round(sum(v for (_, y), v in along.items() if y == n), 1),
                       **({"not_in": "not let in"} if n in away else {}),
                       **({"passes_on": sorted({f["from"] for f in flows if f.get("by") == n})}
                          if any(f.get("by") == n for f in flows) else {})})
    return {"measured": measured, "people": people, "pipes": pipes, "flows": flows}


def links_before(names: List[str], machines: Dict[str, Tuple[int, str]], where: Dict[str, str],
                 said: Dict[str, List[Dict[str, Any]]]) -> Dict[str, Any]:
    """The direct links the nodes' own logs tell of, before and beside any call: no traffic, only that they exist."""
    label = labels_of(names, [])
    ended = {a: got[-1]["at"] for a, got in said.items() if got and got[-1]["what"] == "end"}
    seen: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for a, got in said.items():
        for x in got:
            b = where.get(x["peer"])
            if b is None or b == a or a not in names or b not in names:
                continue
            k = seen.setdefault((min(a, b), max(a, b)), {"up": False, "took": 0, "why": "", "last": {}})
            if x["what"] == "lost" and x.get("at") and ended.get(b) and x["at"] >= ended[b]:
                continue                       # the other node had been stopped: its part was done first, and the link had held
            k["last"][a] = x
            if x["what"] == "up":
                # The side that proposed counts from its proposal, the other from when it heard of it: the longer one.
                k["up"], k["took"] = True, max(k["took"], x.get("took_ms") or 0)
            elif x["what"] == "failed":
                k["why"] = x.get("why") or "not said"
    pipes, missing = [], []
    for (a, b), k in sorted(seen.items()):
        # `link_closed`: the other end was stopped, which is how every link ends when a part's nodes stop.
        lost = [x for x in k["last"].values() if x["what"] == "lost" and x.get("why") != "link_closed"]
        if k["up"] and not lost:
            pipes.append({"a": a, "b": b, "kind": DIRECT, "same_machine": machines[a][0] == machines[b][0], "ab_kbps": None,
                          "ba_kbps": None, **({"took_ms": k["took"]} if k["took"] else {})})
        else:
            missing.append({"a": a, "b": b, "why": f"lost again: {lost[0].get('why') or 'not said'}" if lost else k["why"]})
    return {"measured": False, "before_calls": True, "pipes": pipes, "missing": missing, "flows": [],
            "people": [{"name": n, "label": label[n], "machine": machines[n][0], "system": system_words(machines[n][1])}
                       for n in names]}


def links_in(log: str) -> List[Dict[str, Any]]:
    """The direct links one node's log tells of, in order: made, lost (and why), or tried and not made (and why), each
    with its time; and last the time the log ends, where it tells one."""
    out, log = [], re.sub(r"\x1b\[[0-9;]*m", "", log)
    for m in PATH_LINE.finditer(log):
        x: Dict[str, Any] = {"what": {"ESTABLISHED": "up", "LOST": "lost"}.get(m[1], "failed"), "peer": m[2]}
        at = LINE_TIME.match(log, log.rfind("\n", 0, m.start()) + 1)
        if at:
            x["at"] = at[1]
        for key, name in (("took_ms", "took_ms"), ("cause", "why"), ("failure", "why")):
            got = re.search(rf'\b{key}="?([^\s"]+)', m[3])
            if got:
                x[name] = int(got[1]) if name == "took_ms" else got[1]
        out.append(x)
    times = LINE_TIME.findall(log)
    return out + ([{"what": "end", "peer": "", "at": times[-1]}] if out and times else [])


# ── the sentences ───────────────────────────────────────────────────────────


def _n(k: int, one: str, many: str = "") -> str:
    return f"{k} {one if k == 1 else many or one + 's'}"


def _list(xs: List[str], most: int = 4) -> str:
    xs = xs[:most] + ([f"{len(xs) - most} more"] if len(xs) > most else [])
    return xs[0] if len(xs) == 1 else ", ".join(xs[:-1]) + " and " + xs[-1] if xs else ""


def sentences(m: Dict[str, Any], row: Optional[Dict[str, Any]] = None) -> List[str]:
    """What a person should know of this picture, most important first."""
    row, label = row or {}, {p["name"]: p["label"] for p in m["people"]}
    pipes, people = m["pipes"], m["people"]
    boxes = len({p["machine"] for p in people})
    far = [p for p in pipes if not p["same_machine"]]
    at = {p["name"]: p["machine"] for p in people}
    # Who is not in the room still has links; who is not in the call has none to speak of.
    there = [p["name"] for p in people if m.get("before_calls") or not p.get("not_in")]
    pairs = [(a, b) for i, a in enumerate(there) for b in there[i + 1:] if at[a] != at[b]]
    out = []
    if m.get("before_calls"):
        took = sorted(p["took_ms"] / 1000 for p in far if p.get("took_ms"))
        if pairs:
            out.append((f"All {len(pairs)} pairs" if len(far) == len(pairs) > 1 else
                        f"{len(far)} of the {_n(len(pairs), 'pair')}") + " on different machines had a direct link"
                       + (f", made in {took[0]:.1f} to {took[-1]:.1f} seconds." if len(took) > 1 else "."))
        why: Dict[str, int] = {}
        for x in m.get("missing") or []:
            if at[x["a"]] != at[x["b"]]:
                word = x["why"].removeprefix("lost again: ") if x["why"] != "lost again: not said" else "lost"
                said = WHY_WORDS.get(word) or (f"lost theirs ({word})" if word != x["why"] else f"did not get one ({word})")
                why[said] = why.get(said, 0) + 1
        if why:
            out.append(f"{_n(sum(why.values()), 'pair')} tried and had none at the end: "
                       + _list([f"{k} {w}" for w, k in sorted(why.items(), key=lambda kv: -kv[1])]) + ".")
        return out
    away = [p["label"] for p in people if p.get("not_in")]
    if away:
        out.append(f"{_list(away)} {'was' if len(away) == 1 else 'were'} never let into the call.")
    poor = [f for f in m["flows"] if min(f.get("video_pct", 100), f.get("sound_pct", 100)) < 95]
    if m["flows"]:
        what = "sound and pictures" if any("video_pct" in f for f in m["flows"]) else "sound"
        if not poor:
            out.append(f"All the {what} arrived where {'they' if ' ' in what else 'it'} should, on every one of "
                       f"{_n(len(m['flows']), 'path')} from a speaker to a listener.")
        else:
            worst = min(poor, key=lambda f: min(f.get("video_pct", 100), f.get("sound_pct", 100)))
            out.append(f"{len(poor)} of {_n(len(m['flows']), 'path')} from a speaker to a listener lost more than a "
                       f"twentieth. The worst: {label[worst['from']]} to {label[worst['to']]}, "
                       f"{min(worst.get('video_pct', 100), worst.get('sound_pct', 100)):.0f}% arrived.")
    if boxes > 1 and pairs:
        by = {k: [p for p in far if p["kind"] == k] for k in (DIRECT, NEAR, THROUGH, UNKNOWN)}
        straight = len(by[DIRECT]) + len(by[NEAR])
        if far:
            out.append((f"All {len(far)} links" if straight == len(far) > 1 else f"{straight} of the {_n(len(far), 'link')}")
                       + f" between machines {'was' if len(far) == 1 else 'were'} direct"
                       + (f", and {len(by[THROUGH])} went through another node" if by[THROUGH] else "")
                       + (f", and the node could not name the path of {len(by[UNKNOWN])}" if by[UNKNOWN] else "") + ".")
        load = lambda ps: sum((p["ab_kbps"] or 0) + (p["ba_kbps"] or 0) for p in ps)  # noqa: E731
        if load(far):
            pct = 100 * load(by[THROUGH]) / load(far)
            out.append(f"Of the traffic between machines, {100 - pct:.0f}% went directly and {pct:.0f}% through another "
                       "node." if by[THROUGH] else "No traffic between machines went through another node.")
    busiest = max(((p["ab_kbps"] or 0, p["a"], p["b"]) for p in pipes), default=(0, "", ""))
    busiest = max([busiest] + [(p["ba_kbps"] or 0, p["b"], p["a"]) for p in pipes])
    if busiest[0]:
        out.append(f"The busiest direction was {label[busiest[1]]} to {label[busiest[2]]}: {rate(busiest[0])}.")
    for p in people:
        if p.get("passes_on"):
            to = {f["to"] for f in m["flows"] if f.get("by") == p["name"]}
            out.append(f"{p['label']} passed what {_list([label[x] for x in p['passes_on']])} sent on to {_n(len(to), 'person', 'people')}: "
                       f"it made {rate(p['made_kbps']) if p['made_kbps'] else 'nothing'} itself and sent {rate(p['sent_kbps'])}.")
    heard, carried = sum(f["kbps"] for f in m["flows"]), sum((p["ab_kbps"] or 0) + (p["ba_kbps"] or 0) for p in pipes)
    if m["measured"] and heard and carried:
        what = "sound and pictures" if any("video_pct" in f for f in m["flows"]) else "sound"
        out.append(f"All links together carried {carried / heard:.1f} times the {what} that arrived. The rest is packet "
                   "headers, protection, and copies that came by more than one way.")
    unnamed = [f for f in m["flows"] if f["kbps"] and not f["own_link"] and not f.get("by")]
    if unnamed:
        out.append(f"{_n(len(unnamed), 'path')} came by way of somebody else, and the numbers do not say who.")
    if row.get("everybody_connected_s") is not None:
        out.append(f"Everybody was connected {row['everybody_connected_s']:.0f} seconds after the last one joined.")
    if row.get("pressed_again"):
        out.append(f"{_n(len(row['pressed_again']), 'person', 'people')} had to join a second time.")
    return out


# ── the picture ─────────────────────────────────────────────────────────────

STYLE = """
.mesh{--surface:#fff;--ink:#191919;--ink2:#666;--rule:#e3e3e3;--direct:#257de0;--through:#f47230;--near:#00b894;--unknown:#9a9a9a}
@media (prefers-color-scheme:dark){.mesh{--surface:#191919;--ink:#efefef;--ink2:#9c9c9c;--rule:#3a3a3a;--direct:#338ced;
--through:#e76624;--near:#00a888;--unknown:#7d7d7d}}
svg.mesh{background:var(--surface);font-family:system-ui,-apple-system,"Segoe UI",sans-serif;max-width:100%;height:auto}
.mesh .l{stroke:var(--surface);stroke-width:.8}.mesh .direct{fill:var(--direct)}.mesh .near{fill:var(--near)}
.mesh .through{fill:var(--through)}.mesh .unknown{fill:var(--unknown)}.mesh .faint{opacity:.3}
.mesh .gaps{fill:none;stroke:var(--surface);stroke-dasharray:4 9}
.mesh .hit{fill:none;stroke:transparent;stroke-width:16;pointer-events:stroke}
.mesh .who{fill:var(--ink);font-size:14px;font-weight:600}.mesh .sub{fill:var(--ink2);font-size:12px}
.mesh text{paint-order:stroke;stroke:var(--surface);stroke-width:3px;stroke-linejoin:round}
.mesh .dot{fill:var(--ink);stroke:var(--surface);stroke-width:2}.mesh .away{fill:var(--surface);stroke:var(--unknown);stroke-width:2}
.mesh .hub{fill:var(--surface);stroke:var(--through);stroke-width:2}.mesh .box{fill:none;stroke:var(--rule);stroke-width:10;stroke-linecap:round}
.mesh g.p:hover .l{opacity:.65}
""".strip()


def _pipe(a: Tuple[float, float], c: Tuple[float, float], b: Tuple[float, float], wa: float, wb: float) -> Tuple[str, str]:
    """A curve from a to b bent toward c, `wa` thick at a and `wb` thick at b: its outline, and its middle line."""
    left, right, steps = [], [], 20
    for i in range(steps + 1):
        t = i / steps
        x = (1 - t) ** 2 * a[0] + 2 * t * (1 - t) * c[0] + t * t * b[0]
        y = (1 - t) ** 2 * a[1] + 2 * t * (1 - t) * c[1] + t * t * b[1]
        dx = (1 - t) * (c[0] - a[0]) + t * (b[0] - c[0])
        dy = (1 - t) * (c[1] - a[1]) + t * (b[1] - c[1])
        h = (wa + (wb - wa) * t) / 2 / (math.hypot(dx, dy) or 1)
        left.append(f"{x - dy * h:.1f} {y + dx * h:.1f}")
        right.append(f"{x + dy * h:.1f} {y - dx * h:.1f}")
    return ("M" + "L".join(left + right[::-1]) + "Z",
            f"M{a[0]:.1f} {a[1]:.1f}Q{c[0]:.1f} {c[1]:.1f} {b[0]:.1f} {b[1]:.1f}")


def svg(m: Dict[str, Any], title: str = "") -> str:
    e, people, pipes = html.escape, m["people"], m["pipes"]
    label = {p["name"]: p["label"] for p in people}
    n, big = len(people), len(people) > 16
    size, width = (900 if big else 640), (1100 if big else 820)
    cx, cy, r = width / 2, size / 2, size / 2 - (150 if big else 92)
    groups: Dict[int, List[Dict[str, Any]]] = {}
    for p in people:
        groups.setdefault(p["machine"], []).append(p)
    gap = 0.0 if len(groups) < 2 else min(0.5, 1.6 / len(groups))
    step = (2 * math.pi - gap * len(groups)) / max(n, 1)
    angle, at, arcs, x = {}, {}, [], -math.pi / 2
    for g, ps in groups.items():
        first = x + step / 2
        for p in ps:
            angle[p["name"]] = x + step / 2
            x += step
        arcs.append((g, first, x - step / 2, ps))
        x += gap
    spot = lambda t, rr: (cx + rr * math.cos(t), cy + rr * math.sin(t))  # noqa: E731
    for name, t in angle.items():
        at[name] = spot(t, r)
    sized = any(p["ab_kbps"] is not None for p in pipes)
    through = [p for p in pipes if p["kind"] == THROUGH]
    spokes: Dict[str, List[float]] = {}
    for p in through:
        for one, out, into in ((p["a"], p["ab_kbps"], p["ba_kbps"]), (p["b"], p["ba_kbps"], p["ab_kbps"])):
            k = spokes.setdefault(one, [0.0, 0.0])
            k[0], k[1] = k[0] + (out or 0), k[1] + (into or 0)
    top = max([max(p["ab_kbps"] or 0, p["ba_kbps"] or 0) for p in pipes if p["kind"] != THROUGH]
              + [x for k in spokes.values() for x in k], default=0) or 1
    most = 7.0 if big else 11.0 if n > 6 else 16.0
    thick = lambda k: 2.5 if not sized else 1.0 + (most - 1) * (k or 0) / top  # noqa: E731
    faint = lambda *ks: " faint" if sized and max(k or 0 for k in ks) < 0.03 * top else ""  # noqa: E731
    # Cut to what is drawn: two people, or a half-empty circle, need no square.
    ys = [y for _, y in at.values()] + ([cy] if through else [])
    edge = 120 if big else 52
    y0_, y1_ = min(ys) - edge, max(ys) + edge
    o = [f'<svg class="mesh" xmlns="http://www.w3.org/2000/svg" viewBox="0 {y0_:.0f} {width} {y1_ - y0_ + 64:.0f}" role="img" '
         f'aria-label="{e(title or "The mesh")}"><title>{e(title or "The mesh")}</title><style>{STYLE}</style>'
         f'<rect y="{y0_:.0f}" width="{width}" height="{y1_ - y0_ + 64:.0f}" fill="var(--surface)"/>']
    if len(groups) > 1:
        for _, t0, t1, _ps in arcs:
            (x0, y0), (x1, y1) = spot(t0 - 0.02, r), spot(t1 + 0.02, r)
            o.append(f'<path class="box" d="M{x0:.1f} {y0:.1f}A{r:.1f} {r:.1f} 0 {int(t1 - t0 > math.pi)} 1 {x1:.1f} {y1:.1f}"/>')
    for name, (out, into) in spokes.items():
        others = [p["b"] if p["a"] == name else p["a"] for p in through if name in (p["a"], p["b"])]
        tip = f"{label[name]} and {_list([label[x] for x in others], 8)}: through another node"
        if sized:
            tip += f". {label[name]} sends {rate(out)} and receives {rate(into)} this way"
        x0, y0 = at[name]
        outline, middle = _pipe((x0, y0), ((x0 + cx) / 2, (y0 + cy) / 2), (cx, cy), thick(out), thick(into))
        o.append(f'<g class="p"><title>{e(tip)}</title><path class="l through{faint(out, into)}" d="{outline}"/>'
                 f'<path class="gaps" stroke-width="{max(thick(out), thick(into)) + 1:.1f}" d="{middle}"/><path class="hit" d="{middle}"/></g>')
    # The thick ones first, so a thin one is not hidden under them.
    for p in sorted((p for p in pipes if p["kind"] != THROUGH), key=lambda p: -((p["ab_kbps"] or 0) + (p["ba_kbps"] or 0))):
        a, b = at[p["a"]], at[p["b"]]
        mx, my = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
        bend = (mx + (cx - mx) * 0.45, my + (cy - my) * 0.45)
        if math.hypot(mx - cx, my - cy) < 30 and (through or n > 3):       # opposite each other: past the middle
            ux, uy = (b[1] - a[1]) / (2 * r), (a[0] - b[0]) / (2 * r)
            bend = (mx + 70 * ux, my + 70 * uy)
        outline, middle = _pipe(a, bend, b, thick(p["ab_kbps"]), thick(p["ba_kbps"]))
        tip = f"{label[p['a']]} and {label[p['b']]}: {KIND_WORDS[p['kind']]}"
        if sized:
            tip += f". {label[p['a']]} sends {rate(p['ab_kbps'])}, {label[p['b']]} sends {rate(p['ba_kbps'])}"
        if p.get("rtt_ms") is not None:
            tip += f". Round trip {p['rtt_ms']} ms"
        if p.get("took_ms"):
            tip += f". Made in {p['took_ms'] / 1000:.1f} s"
        o.append(f'<g class="p"><title>{e(tip)}</title><path class="l {p["kind"]}{faint(p["ab_kbps"], p["ba_kbps"])}" d="{outline}"/>'
                 f'<path class="hit" d="{middle}"/></g>')
    if through:
        o.append(f'<circle class="hub" cx="{cx}" cy="{cy}" r="11"><title>Another node that carried traffic between people'
                 f'</title></circle><text class="sub" x="{cx}" y="{cy + 27}" text-anchor="middle">another node</text>')
    for p in people:
        t, (x0, y0) = angle[p["name"]], at[p["name"]]
        tip = f"{p['label']} ({p['name']}), {p['system']}, machine {p['machine'] + 1}"
        if sized:
            tip += f". Made {rate(p.get('made_kbps'))}, sent {rate(p.get('sent_kbps'))}, received {rate(p.get('got_kbps'))}"
        o.append(f'<circle class="{"away" if p.get("not_in") else "dot"}" cx="{x0:.1f}" cy="{y0:.1f}" r="{6 if big else 9}">'
                 f'<title>{e(tip)}</title></circle>')
        lx, ly = spot(t, r + (16 if big else 22))
        side = math.cos(t)
        if big:
            deg = math.degrees(t) + (180 if side < 0 else 0)
            o.append(f'<text class="sub" x="{lx:.1f}" y="{ly:.1f}" text-anchor="{"end" if side < 0 else "start"}" '
                     f'dominant-baseline="middle" transform="rotate({deg:.1f} {lx:.1f} {ly:.1f})">{e(p["label"])}</text>')
            continue
        anchor = "middle" if abs(side) < (0.2 if n > 8 else 0.3) else "start" if side > 0 else "end"
        up = -14 if math.sin(t) < -0.9 else 14 if math.sin(t) > 0.9 else 0
        second = p["system"] + (f", {p['not_in']}" if p.get("not_in") else f", machine {p['machine'] + 1}" if len(groups) > 1 else "")
        o.append(f'<text class="who" x="{lx:.1f}" y="{ly + up:.1f}" text-anchor="{anchor}">{e(p["label"])}</text>'
                 f'<text class="sub" x="{lx:.1f}" y="{ly + up + 16:.1f}" text-anchor="{anchor}">{e(second)}</text>')
    if big and len(groups) > 1:
        for g, t0, t1, ps in arcs:
            lx, ly = spot((t0 + t1) / 2, r + 100)
            o.append(f'<text class="who" x="{lx:.1f}" y="{ly:.1f}" text-anchor="{"middle" if abs(math.cos((t0 + t1) / 2)) < 0.3 else "start" if math.cos((t0 + t1) / 2) > 0 else "end"}">{e(ps[0]["system"])}, machine {g + 1}</text>')
    # -- the key --
    kinds = [k for k in (DIRECT, NEAR, THROUGH, UNKNOWN) if any(p["kind"] == k for p in pipes)]
    kx, ky = 24.0, y1_ + 20
    for k in kinds:
        o.append(f'<rect class="{k}" x="{kx:.0f}" y="{ky - 2:.0f}" width="34" height="4"/>'
                 + (f'<path class="gaps" stroke-width="6" d="M{kx:.0f} {ky:.0f}h34"/>' if k == THROUGH else "")
                 + f'<text class="sub" x="{kx + 42:.0f}" y="{ky + 4:.0f}">{KIND_WORDS[k]}</text>')
        kx += 62 + 6.6 * len(KIND_WORDS[k])
    if sized and pipes:
        kx, ky = 24.0, y1_ + 46
        for k in (top, top / 4):
            o.append(f'<rect fill="var(--ink2)" x="{kx:.0f}" y="{ky - thick(k) / 2:.1f}" width="34" height="{thick(k):.1f}"/>'
                     f'<text class="sub" x="{kx + 42:.0f}" y="{ky + 4:.0f}">{rate(k)}</text>')
            kx += 128
        o.append(f'<text class="sub" x="{kx:.0f}" y="{ky + 4:.0f}">A line is as thick at each end as what leaves that end.</text>')
    return "".join(o) + "</svg>"


def mermaid(m: Dict[str, Any], most: int = 12) -> str:
    """The same picture for GitHub's own summary, which draws no SVG; nothing for a call too large to read there."""
    if len(m["people"]) > most or not m["pipes"]:
        return ""
    top = max([p["ab_kbps"] or 0 for p in m["pipes"]] + [p["ba_kbps"] or 0 for p in m["pipes"]]) or 1
    o, groups = ["flowchart LR"], {}
    for p in m["people"]:
        groups.setdefault((p["machine"], p["system"]), []).append(p)
    for (g, system), ps in groups.items():
        o.append(f'  subgraph m{g}["{system} (machine {g + 1})"]')
        o += [f'    {p["name"]}["{p["label"]}"]' for p in ps] + ["  end"]
    style = []
    for i, p in enumerate(m["pipes"]):
        text = "" if p["ab_kbps"] is None else f'|"{rate(p["ab_kbps"])} / {rate(p["ba_kbps"])}"|'
        o.append(f'  {p["a"]} {"-.-" if p["kind"] in (THROUGH, UNKNOWN) else "---"}{text} {p["b"]}')
        w = 2 if p["ab_kbps"] is None else 1 + round(7 * max(p["ab_kbps"], p["ba_kbps"]) / top)
        color = {DIRECT: "#257de0", NEAR: "#00b894", THROUGH: "#f47230", UNKNOWN: "#9a9a9a"}[p["kind"]]
        style.append(f"  linkStyle {i} stroke:{color},stroke-width:{w}px")
    return "\n".join(o + style)


# ── the report ──────────────────────────────────────────────────────────────


def _rows(m: Dict[str, Any]) -> Tuple[List[str], List[List[str]]]:
    """Every link, the busiest first."""
    label = {p["name"]: p["label"] for p in m["people"]}
    if m.get("before_calls"):
        return ["Between", "Path", "Made in, or why not"], [
            [f"{label[p['a']]} and {label[p['b']]}", KIND_WORDS[p["kind"]],
             f"{p['took_ms'] / 1000:.1f} s" if p.get("took_ms") else "-"] for p in m["pipes"]] + [
            [f"{label[x['a']]} and {label[x['b']]}", "no direct link", x["why"]] for x in m.get("missing") or []]
    flow = {(f["from"], f["to"]): f for f in m["flows"]}

    def came(a: str, b: str) -> str:
        f = flow.get((a, b))
        if not f:
            return "sent nothing"
        what = [f"{w} {f[k]:.0f}%" for k, w in (("video_pct", "pictures"), ("sound_pct", "sound")) if k in f]
        way = "" if f["own_link"] else f", by way of {label[f['by']]}" if f.get("by") else ", by way of somebody else" if f["kbps"] else ""
        return ", ".join(what) + way

    linked = {(p["a"], p["b"]): p for p in m["pipes"]}
    names, body = [p["name"] for p in m["people"]], []
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            p = linked.get((a, b))
            if p is None and (a, b) not in flow and (b, a) not in flow:
                continue
            load = (p["ab_kbps"] + p["ba_kbps"]) if p else 0
            body.append((-load, [f"{label[a]} and {label[b]}",
                                 (KIND_WORDS[p["kind"]] + (f" ({p['hops']} hops)" if p.get("hops") else "")) if p else "no link",
                                 rate(p["ab_kbps"]) if p else "-", rate(p["ba_kbps"]) if p else "-",
                                 f"{p['rtt_ms']} ms" if p and p.get("rtt_ms") is not None else "-", came(a, b), came(b, a)]))
    return (["Between", "Path", "First sends", "Second sends", "Round trip", "Reached the second", "Reached the first"],
            [r for _, r in sorted(body, key=lambda x: x[0])])


def cell_words(cell: str) -> str:
    """`4:360p:1` as a person says it."""
    p = cell.split(":")
    look = {"audio": "sound only", "thumb": "small pictures"}
    if p[0] == "class":
        return f"A teacher and {_n(int(p[1]), 'student')}"
    if p[0] == "live":
        return f"A phone's livestream to {_n(int(p[1]), 'viewer')}"
    some = f", {p[2]} sending" if len(p) > 2 and p[2] != p[0] else ""
    return f"{_n(int(p[0]), 'person', 'people')}, {look.get(p[1], p[1] + ' pictures') if len(p) > 1 else ''}{some}"


def room_words(room: Dict[str, Any], people: List[Dict[str, Any]]) -> List[str]:
    """`{people, asked, secs_each, time_up}`: who was seated, what ended it, and whether it got slower."""
    asked, got, secs = int(room.get("asked") or 0), int(room.get("people") or 0), room.get("secs_each") or []
    if not asked:
        return []
    if got >= asked:
        out = [f"The room of {asked} was seated" + (f" in {room['room_secs']:.0f} seconds." if room.get("room_secs") else ".")]
    else:
        first, waited = people[got] if got < len(people) else None, (room.get("room_secs") or 0) - sum(secs)
        who = f"{first['label']} ({first['system']}, machine {first['machine'] + 1})" if first else ""
        out = [f"Only {got} of the {asked} people got into the room"
               + ("." if not first else
                  f", because the run's time was up. {who} had been waiting for {waited:.0f} seconds then." if room.get("time_up") else
                  f". It stopped at {who}, who was still not in after {waited:.0f} seconds.")]
    if len(secs) > 2:
        out.append(f"Letting in the second person took {_n(round(secs[0]), 'second')}, and the last one who got in {secs[-1]:.0f}.")
    return out


def seating_svg(room: Dict[str, Any], people: List[Dict[str, Any]]) -> str:
    """How long each person took to get in, one column each in the order they came."""
    secs, e = room.get("secs_each") or [], html.escape
    n, width, high, left = len(secs), 820, 170, 52
    each = (width - left - 12) / max(n, 1)
    bar, top = max(1.5, min(28.0, each - 2)), max(secs, default=0) or 1
    unit = next((u for u in (1, 2, 5, 10, 20, 50, 100, 200, 500, 1000, 2000) if top / u <= 4), 5000)
    roof = unit * math.ceil(top / unit)
    y = lambda v: 26 + high * (1 - v / roof)  # noqa: E731
    o = [f'<svg class="mesh" xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {high + 72}" role="img" aria-label="Seconds each '
         f'person took to get in"><title>Seconds each person took to get in</title><style>{STYLE}</style>'
         f'<rect width="{width}" height="{high + 72}" fill="var(--surface)"/>']
    for k in range(int(roof / unit) + 1):
        o.append(f'<path stroke="var(--rule)" d="M{left} {y(k * unit):.1f}H{width - 12}"/>'
                 f'<text class="sub" x="{left - 8}" y="{y(k * unit) + 4:.1f}" text-anchor="end">{k * unit}{" s" if k * unit == roof else ""}</text>')
    told = {0, n - 1, secs.index(max(secs))} if secs else set()
    for i, v in enumerate(secs):
        x, h = left + each * i + (each - bar) / 2, high * v / roof
        r = min(4.0, bar / 2, h)
        who = people[i + 1]["label"] if i + 1 < len(people) else f"Person {i + 2}"
        o.append(f'<path class="direct" d="M{x:.1f} {y(0):.1f}v{-(h - r):.1f}q0 {-r:.1f} {r:.1f} {-r:.1f}h{bar - 2 * r:.1f}q{r:.1f} 0 {r:.1f} {r:.1f}v{h - r:.1f}z">'
                 f'<title>{e(who)}: {v:.0f} seconds</title></path>')
        if n <= 16 or i in told:
            o.append(f'<text class="sub" x="{x + bar / 2:.1f}" y="{y(v) - 6:.1f}" text-anchor="middle">{v:.0f}</text>')
        if n <= 24 or i % max(1, round(n / 12)) == 0:
            o.append(f'<text class="sub" x="{x + bar / 2:.1f}" y="{y(0) + 18:.1f}" text-anchor="middle">{i + 2}</text>')
    o.append(f'<text class="sub" x="{left}" y="{y(0) + 38:.1f}">The person who came in, in order. The first one made the room.</text>')
    return "".join(o) + "</svg>"


def _view(run: Dict[str, Any], rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The report's sections: {title, words, mesh}."""
    out, before = [], run.get("before")
    lead = room_words(run.get("room") or {}, (before or {}).get("people") or [])
    if lead:
        room = run["room"]
        out.append({"title": "How the room filled", "words": lead, "mesh": None, "file": "room",
                    "picture": seating_svg(room, (before or {}).get("people") or []) if len(room.get("secs_each") or []) > 2 else ""})
    if before:
        out.append({"title": "The mesh the devices formed", "words": sentences(before), "mesh": before, "file": "mesh"})
    for i, r in enumerate(rows):
        m = r.get("mesh")
        words = [str(r["error"])[:300]] if r.get("error") else sentences(m, r) if m else []
        out.append({"title": cell_words(r.get("cell") or f"{r['people']}:{r['profile']}:{r['senders']}"), "words": words,
                    "mesh": m, "file": f"call-{i:02d}"})
    for x in run.get("not_run") or []:
        out.append({"title": cell_words(x["cell"]), "words": [f"Not run: {x['why']}."], "mesh": None, "file": ""})
    return out


NOTE = ("This version of the server does not say what a link carried. The thickness is the sound and pictures that "
        "arrived from that person: the least the link can have carried.")

PAGE = """<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>%s</title><style>%s
body{margin:0 auto;max-width:1000px;padding:24px 16px;background:var(--surface);color:var(--ink);font:16px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif}
h1{font-size:26px;margin:0 0 4px}h2{font-size:20px;margin:40px 0 8px}p.by,p.note{color:var(--ink2);margin:0 0 8px;font-size:14px}
ul{margin:0 0 12px;padding-left:20px}li:first-child{font-weight:600}div.t{overflow-x:auto}
table{border-collapse:collapse;font-size:14px;margin:8px 0}td,th{text-align:left;padding:6px 12px 6px 0;border-bottom:1px solid var(--rule);white-space:nowrap}
th{color:var(--ink2);font-weight:500}td{font-variant-numeric:tabular-nums}summary{cursor:pointer;color:var(--ink2);font-size:14px}
</style></head><body class="mesh"><h1>%s</h1><p class="by">%s</p>%s</body></html>"""


def page(run: Dict[str, Any], rows: List[Dict[str, Any]]) -> str:
    e, out = html.escape, []
    for s in _view(run, rows):
        out.append(f"<h2>{e(s['title'])}</h2>")
        if s["words"]:
            out.append("<ul>" + "".join(f"<li>{e(w)}</li>" for w in s["words"]) + "</ul>")
        m = s["mesh"]
        out.append(s.get("picture") or "")
        if not m:
            continue
        out.append(svg(m, s["title"]))
        if not m["measured"] and not m.get("before_calls"):
            out.append(f'<p class="note">{e(NOTE)}</p>')
        head, body = _rows(m)
        out.append(f"<details{' open' if len(body) <= 12 else ''}><summary>Every link ({len(body)})</summary><div class=\"t\"><table><tr>"
                   + "".join(f"<th>{e(h)}</th>" for h in head) + "</tr>"
                   + "".join("<tr>" + "".join(f"<td>{e(c)}</td>" for c in r) + "</tr>" for r in body) + "</table></div></details>")
    title = str(run.get("title") or "What the call looked like")
    return PAGE % (e(title), STYLE, e(title), e(str(run.get("about") or "")), "".join(out))


def markdown(run: Dict[str, Any], rows: List[Dict[str, Any]]) -> str:
    out = [f"## {run.get('title') or 'What the call looked like'}", "", str(run.get("about") or ""), ""]
    for s in _view(run, rows):
        out += [f"### {s['title']}", ""] + [f"- {w}" for w in s["words"]] + [""]
        m = s["mesh"]
        if not m:
            continue
        draw = mermaid(m)
        if draw:
            out += ["```mermaid", draw, "```", ""]
        if not m["measured"] and not m.get("before_calls"):
            out += [f"_{NOTE}_", ""]
        head, body = _rows(m)
        if body:
            out += ["<details><summary>Every link</summary>", "", "| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
            out += ["| " + " | ".join(r) + " |" for r in body[:60]]
            out += ([f"| and {len(body) - 60} more, in report.html |" + " |" * (len(head) - 1)] if len(body) > 60 else [])
            out += ["", "</details>", ""]
    return "\n".join(out)


def write(folder: Path, run: Dict[str, Any], rows: List[Dict[str, Any]]) -> Path:
    """`report.html`, `report.md`, `mesh.json` and one `.svg` a picture."""
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "report.html").write_text(page(run, rows), encoding="utf-8")
    (folder / "report.md").write_text(markdown(run, rows), encoding="utf-8")
    (folder / "mesh.json").write_text(json.dumps({"run": run, "calls": [{"cell": r.get("cell"), "mesh": r.get("mesh")}
                                                                        for r in rows]}), encoding="utf-8")
    for s in _view(run, rows):
        picture = svg(s["mesh"], s["title"]) if s["mesh"] else s.get("picture")
        if picture:
            (folder / f"{s['file']}.svg").write_text(picture, encoding="utf-8")
    return folder / "report.html"
