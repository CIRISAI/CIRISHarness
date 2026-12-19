"""`ciris-harness server list`: the full scenario list in one run, in lanes.

    ciris-harness server list --binary B --work DIR [--lanes N] [--only a,b] [--skip c] [--wrap "CMD"]

Each scenario is its own `ciris-harness server <name>` process, with its own work directory (`DIR/<name>`), its own
output (`DIR/<name>.out`) and, in a lane, its own port band. SOLO runs last, one at a time: those scenarios judge
rates, memory or CPU. `DIR/summary.txt` gets a line as each one ends, and `DIR/report.json` is one report in the shape
every scenario writes, its steps and failures named `<scenario>/<step>`, so a suite of `format: native` reads it.

`--wrap` puts a command before each scenario (a build box's scheduler). A roll scenario rolls to CIRIS_HARNESS_ROLL_TO,
or to the same binary when that is not set.
"""
from __future__ import annotations

import argparse
import json
import os
import shlex
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

# Two lanes share the range every native suite has (suite.NATIVE_PORTS), so the default needs no `ports:` in a run
# spec. Further lanes go above the ranges others keep: prod_churn 4800-4899, card_reach 4900-4999, the native provider
# 5100-5299.
BANDS = [(4600, 4699), (4700, 4799), (5300, 5499), (5500, 5699)]
SOLO_BAND = (4600, 4799)
TIMEOUT_S = 1500

# Scenario -> seconds on a developer machine, three lanes (2026-12-16). Longest first, so the lanes end together.
LIST: Dict[str, int] = {
    "link_flap": 225, "direct_after_accept_by_id": 214, "direct_after_accept": 189, "roll_further_key": 162,
    "call_restart": 126, "direct_after_accept_unannounced": 126, "invite_restart": 119, "call_again": 109,
    "contact_request_away": 105, "codes": 104, "add_device_later_invite": 100, "add_device_later_chat": 95,
    "add_device_chat": 92, "add_device_pending_invite": 92, "add_device_away": 91, "call3": 83,
    "add_device_then_invite": 80, "codes3": 75, "codes_hidden_chat": 72, "both_press_again": 70,
    "add_device_later_rooms": 70,
    "contact_request_by_id": 65, "contact_request_unannounced": 60, "add_device": 58, "call_both_seat": 56,
    "names": 55, "call_both": 49, "contact_request_file": 49, "call": 46, "contact_request": 45, "room_file": 43,
    "codes_file": 40, "owner_accepts_roots": 37, "share": 36, "seat_gap": 33, "leave": 30, "registry_refusals": 29,
    "chat": 26, "age": 25, "contact": 25, "seat_gap_codes": 25, "fed_claim_link": 23, "claim": 20, "traces": 20,
    "claim_portable": 9,
}
# Measured alone, after the lanes.
SOLO: Dict[str, int] = {"seat_peer_memory": 260, "relay_cost": 90, "add_device_then_contact": 80}

WORST = ["PASS", "SKIPPED", "FAIL", "BROKEN", "CRASH"]


def _last_json(text: str) -> Optional[Dict[str, Any]]:
    at = text.rfind("═══ VERDICT")
    at = text.find("{", at) if at >= 0 else -1
    if at < 0:
        return None
    try:
        doc, _ = json.JSONDecoder().raw_decode(text[at:])
    except ValueError:
        return None
    return doc if isinstance(doc, dict) else None


def run_one(name: str, binary: Path, out: Path, band: tuple, wrap: List[str], extra: List[str]) -> Dict[str, Any]:
    """Run one scenario to its end and answer its report, with `secs` and `exit`. A scenario that wrote no report
    and printed no verdict, or ran past TIMEOUT_S, is BROKEN."""
    work, log = out / name, out / f"{name}.out"
    env = dict(os.environ, HARNESS_PORT_LO=str(band[0]), HARNESS_PORT_HI=str(band[1]))
    env.setdefault("CIRIS_REGISTRY_BUILDS", "1")
    env.setdefault("CIRIS_HARNESS_ROLL_TO", str(binary))
    cmd = [*wrap, sys.executable, "-m", "ciris_harness", "server", name, "--binary", str(binary),
           "--work", str(work), *extra]
    t0 = time.monotonic()
    broken = None
    code: Optional[int] = None
    with log.open("w") as f:
        p = subprocess.Popen(cmd, stdout=f, stderr=subprocess.STDOUT, env=env)
        try:
            code = p.wait(timeout=TIMEOUT_S)
        except subprocess.TimeoutExpired:
            p.terminate()
            try:
                code = p.wait(timeout=60)
            except subprocess.TimeoutExpired:
                p.kill()
                code = p.wait()
            broken = f"still running after {TIMEOUT_S} s"
    doc: Optional[Dict[str, Any]] = None
    try:
        doc = json.loads((work / "report.json").read_text())
    except (OSError, ValueError):
        doc = _last_json(log.read_text(errors="replace"))
    if broken or not isinstance(doc, dict) or doc.get("verdict") not in WORST:
        doc = {"verdict": "BROKEN", "broken": {"error": broken or f"no report and no verdict (exit {code})"}}
    elif code != 0 and doc["verdict"] in ("PASS", "SKIPPED"):
        doc = {**doc, "verdict": "BROKEN", "broken": {"error": f"exit {code} with a {doc['verdict']} verdict"}}
    return {**doc, "secs": round(time.monotonic() - t0), "exit": code}


def merge(docs: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """One native report over every scenario's. Only the steps that decide something are kept (the rest are in each
    scenario's own report), plus one step per scenario that passed."""
    steps: List[Dict[str, Any]] = []
    failures: List[str] = []
    known: List[Dict[str, Any]] = []
    broken: List[str] = []
    skipped: List[str] = []
    for name, d in docs.items():
        v = d["verdict"]
        line: Dict[str, Any] = {"step": name, "secs": d.get("secs"), "scenario_verdict": v}
        if v in ("BROKEN", "CRASH"):
            why = str((d.get("broken") or {}).get("error") or d.get("error") or "")[:600]
            line.update(verdict="BROKEN", error=why)
            broken.append(f"{name}: {why}")
        elif v == "SKIPPED":
            line.update(verdict="SKIPPED", why=d.get("why"))
            skipped.append(name)
        steps.append(line)
        steps += [{**s, "step": f"{name}/{s.get('step')}"} for s in d.get("steps") or []
                  if isinstance(s, dict) and s.get("verdict") in ("FAIL", "FIXED", "KNOWN_RED")]
        failures += [f"{name}/{f}" for f in d.get("failures") or []]
        known += [{**k, "step": f"{name}/{k.get('step')}"} for k in d.get("known_red") or [] if isinstance(k, dict)]
    # A skipped scenario does not make the list skipped while others ran.
    ran = [d["verdict"] for d in docs.values() if d["verdict"] != "SKIPPED"]
    verdict = max(ran, key=WORST.index) if ran else "SKIPPED"
    return {"verb": "list", "verdict": verdict, "failures": failures, "known_red": known, "skipped": skipped,
            "broken": {"error": "; ".join(broken)} if broken else None, "steps": steps}


def names(only: str, skip: str) -> tuple:
    """(lane scenarios longest first, solo scenarios); a name in neither list is refused."""
    want = {x for x in only.split(",") if x}
    drop = {x for x in skip.split(",") if x}
    unknown = sorted((want | drop) - set(LIST) - set(SOLO))
    if unknown:
        raise SystemExit(f"list: not in the list: {', '.join(unknown)}")
    keep = [n for n in [*LIST, *SOLO] if (not want or n in want) and n not in drop]
    if not keep:
        raise SystemExit("list: nothing left to run")
    return sorted((n for n in keep if n in LIST), key=lambda n: (-LIST[n], n)), [n for n in keep if n in SOLO]


def main(argv: List[str]) -> int:
    ap = argparse.ArgumentParser(prog="ciris-harness server list", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--binary", type=Path, required=True)
    ap.add_argument("--work", type=Path, required=True)
    ap.add_argument("--lanes", type=int, default=2, choices=range(1, len(BANDS) + 1))
    ap.add_argument("--only", default="", help="these scenarios, separated by commas")
    ap.add_argument("--skip", default="", help="not these scenarios, separated by commas")
    ap.add_argument("--wrap", default="", help="a command to put before each scenario")
    ap.add_argument("--include-known-red", action="store_true")
    args = ap.parse_args(argv)
    lanes, solo = names(args.only, args.skip)
    out = args.work.resolve()
    out.mkdir(parents=True, exist_ok=True)
    binary, wrap = args.binary.resolve(), shlex.split(args.wrap)
    extra = ["--include-known-red"] if args.include_known_red else []
    docs: Dict[str, Dict[str, Any]] = {}
    lock = threading.Lock()
    todo = list(lanes)
    t0 = time.monotonic()

    def one(name: str, band: tuple) -> None:
        d = run_one(name, binary, out, band, wrap, extra)
        with lock:
            docs[name] = d
            said = f"{name} {d['verdict']} {d['secs']} s {' '.join(d.get('failures') or [])}".rstrip()
            print(said, flush=True)
            with (out / "summary.txt").open("a") as f:
                f.write(said + "\n")

    def lane(band: tuple) -> None:
        while True:
            with lock:
                if not todo:
                    return
                name = todo.pop(0)
            one(name, band)

    threads = [threading.Thread(target=lane, args=(BANDS[i],), daemon=True) for i in range(args.lanes)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    for name in solo:
        one(name, SOLO_BAND)
    report = {**merge({n: docs[n] for n in [*lanes, *solo]}), "binary": str(binary), "lanes": args.lanes,
              "secs": round(time.monotonic() - t0)}
    (out / "report.json").write_text(json.dumps(report, indent=1, default=str))
    print("═══ VERDICT", json.dumps({k: v for k, v in report.items() if k != "steps"}, indent=1, default=str))
    return {"PASS": 0, "SKIPPED": 0, "FAIL": 1, "BROKEN": 2}.get(report["verdict"], 3)
