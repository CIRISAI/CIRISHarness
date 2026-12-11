"""One scene driven across runners from the workflow: each platform leg brings up its own app, and the legs talk
through a mailbox so one coordinator can walk the whole plan (the Android leg calls the iOS leg).

    ciris-harness rendezvous open --repo CIRISAI/CIRISClient --run 4881-1 --github-output "$GITHUB_OUTPUT"
    ciris-harness rendezvous close --rendezvous '{"repo": "CIRISAI/CIRISClient", "issue": 812}'

THE PIECES ARE THE ENGINE'S OWN (card_coordinator.py): the coordinator walks the plan, a `RemoteExecutor` writes
each step for a device to the mailbox, and that device's `Worker` (`ciris-harness worker`) performs it on its app
and writes the result back. This module wires them into the workflow:

  resolve   a scene whose beats drive more than one device is planned across the legs: every driven device on its
            own leg (refused by name otherwise), the device of the first beat the COORDINATOR, the rest WORKERS.
            Each such leg's matrix entry carries `cross: {run, coordinator, devices, device, role}`. In an A/B run
            each arm is its own group (`<run>-a`, `<run>-b`), so arm A's legs never answer arm B's.
  mailbox   `rendezvous open` (a step of the resolve job) opens one GitHub issue for the run; every leg reads its
            address from HARNESS_RENDEZVOUS; `rendezvous close` (the verdict job, always) deletes its comments and
            closes it.
  barrier   each leg, after `install` and BEFORE the mesh clock, writes `<run>/<device>/ready` and waits for every
            other device's. Emulator and simulator bring-up differ by tens of minutes; without the barrier the
            fastest leg's mesh clock would run out waiting for the slowest. The wait is bring-up, bounded by
            capped.BRINGUP_MINUTES.
  roles     after `entry`, the coordinator leg runs `scene run --remote ...`; each worker leg runs `worker`, takes its
            own device's stills and clips, applies its display name, and ends when the coordinator says stop.

THE MAILBOX, AND THE CHOICE. A GitHub-hosted runner takes no inbound connection, so the legs cannot reach each
other directly; every runner can reach the GitHub API. card_coordinator.py measured the options; the issue mailbox
is the one fast enough for ~25 round trips per added device. It needs a token that may write issues in the
consumer's repository. Two ways to give it one:

  * job permission `issues: write` on the reusable workflow's jobs, with the workflow's own GITHUB_TOKEN. No new
    secret. But a called workflow cannot hold more than its caller grants, so EVERY caller would have to grant
    `issues: write`, including CIRISServer's, CIRISAgent's and CIRISEdge's, which never run a scene; and that token
    would then be writable to issues in every job, including the ones that run the consumer's own build and suites.
  * a named secret, HARNESS_RENDEZVOUS_TOKEN (a fine-grained token: Issues read and write, on the consumer's
    repository only). The workflow keeps `contents: read`; a caller that never runs a cross-runner scene changes
    nothing. The token is handed only to the steps that use it (the rendezvous steps, and the leg's run step).
    Cost: a person creates and rotates it.

THIS ENGINE TAKES THE SECRET. Without it a cross-runner scene is `unimplemented`, naming the secret; nothing else
changes. The issue route's limits stay: the token's hourly API budget, an API outage, and one closed issue per run.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from typing import Callable, Optional

from ciris_harness import capture as cap

TOKEN_ENV = "HARNESS_RENDEZVOUS_TOKEN"
#: "true" in the resolve job when the caller passed the secret (an expression over `secrets`, never its value)
SET_ENV = "HARNESS_RENDEZVOUS_SET"
#: the mailbox's address as JSON, in every leg of a cross-runner run: {"repo", "issue"} (or {"dir"} on one machine)
ADDRESS_ENV = "HARNESS_RENDEZVOUS"
NO_SECRET = (f"a scene across runners needs the mailbox token: the caller passes the secret {TOKEN_ENV} (a "
             "fine-grained token with Issues read and write on this repository); see crossrun.py for why a secret "
             "and not `issues: write`")


class CrossError(ValueError):
    """The scene cannot be laid over these legs; the message names the device or the leg."""


def run_id(env: dict) -> str:
    return f"{env.get('GITHUB_RUN_ID') or 'local'}-{env.get('GITHUB_RUN_ATTEMPT') or '1'}"


def plan(spec: dict, legs: list, driven: list, rid: str) -> dict:
    """The scene laid over the legs: every driven device on its own leg, every leg running one driven device."""
    devices, used = {}, {}
    for p in legs:
        d, why = cap.leg_device(spec, p)
        if d is None or d not in driven:
            raise CrossError(f"leg {p} drives no device of the scene's beats ({driven})" + (f": {why}" if why else ""))
        if d in used:
            raise CrossError(f"device {d} would run on legs {used[d]} and {p}; a device is one app")
        used[d], devices[d] = p, p
    missing = [d for d in driven if d not in devices]
    if missing:
        plats = {d: ((spec.get("devices") or {}).get(d) or {}).get("platform") for d in missing}
        raise CrossError(f"the beats drive {missing}, and no leg runs them (their platforms {plats}; add those legs)")
    first = next(b["device"] for b in spec.get("beats") or [] if "device" in b)
    return {"run": rid, "coordinator": first, "devices": devices}


def leg_cross(cross: dict, platform: str) -> dict:
    d = next(x for x, p in cross["devices"].items() if p == platform)
    return {**cross, "device": d, "role": "coordinator" if d == cross["coordinator"] else "worker"}


def address(doc: dict) -> str:
    """The rendezvous argument `first_run` takes: github:<repo>#<issue>, or a directory on one machine."""
    if doc.get("dir"):
        return str(doc["dir"])
    if doc.get("repo") and doc.get("issue"):
        return f"github:{doc['repo']}#{int(doc['issue'])}"
    raise CrossError(f"{ADDRESS_ENV} is {{repo, issue}} or {{dir}}, not {doc!r}")


def mailbox(doc: dict, token: Optional[str] = None):
    from ciris_harness import card_coordinator as cc  # noqa: PLC0415
    from pathlib import Path  # noqa: PLC0415
    if doc.get("dir"):
        return cc.DirRendezvous(Path(doc["dir"]))
    return cc.GitHubIssueRendezvous(doc["repo"], int(doc["issue"]), token or os.environ.get(TOKEN_ENV, ""))


def barrier(rv, run: str, device: str, peers: list, timeout_s: float, poll_s: float = 2.0,
            now: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep) -> str:
    """Say this device is ready and wait for every peer's. Returns a sentence; raises TimeoutError naming who did
    not come. The ready mark is written again while waiting (the mailbox is lossy: a lost write costs one poll)."""
    t0 = now()
    end = t0 + timeout_s
    waiting = [p for p in peers if p != device]
    while True:
        rv.put(f"{run}/{device}/ready", {"device": device, "t": time.time()})
        waiting = [p for p in waiting if rv.get(f"{run}/{p}/ready", 0) is None]
        if not waiting:
            return f"every device ready after {now() - t0:.0f} s ({sorted(peers)})"
        if now() >= end:
            raise TimeoutError(f"{waiting} not ready within {timeout_s:.0f} s (their legs' bring-up did not finish)")
        sleep(min(poll_s, max(0.0, end - now())))


def open_mailbox(repo: str, rid: str, token: str, opener=None) -> dict:
    from ciris_harness import card_coordinator as cc  # noqa: PLC0415
    rv = (opener or cc.GitHubIssueRendezvous.open)(repo, token, f"harness rendezvous {rid}")
    return {"repo": repo, "issue": int(rv.issue)}


def close_mailbox(doc: dict, token: str, rv=None) -> None:
    (rv or mailbox(doc, token)).close()


def main(argv: Optional[list] = None) -> int:
    ap = argparse.ArgumentParser(prog="ciris-harness rendezvous", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    o = sub.add_parser("open")
    o.add_argument("--repo", default=os.environ.get("HARNESS_CONSUMER_REPO") or os.environ.get("GITHUB_REPOSITORY"))
    o.add_argument("--run", default=run_id(dict(os.environ)))
    o.add_argument("--github-output")
    c = sub.add_parser("close")
    c.add_argument("--rendezvous", default=os.environ.get(ADDRESS_ENV, ""))
    args = ap.parse_args(argv)
    token = os.environ.get(TOKEN_ENV, "")
    if not token:
        print(f"::error::{NO_SECRET}", file=sys.stderr)
        return 1
    if args.cmd == "open":
        doc = open_mailbox(args.repo, args.run, token)
        if args.github_output:
            with open(args.github_output, "a", encoding="utf-8") as fh:
                fh.write(f"rendezvous={json.dumps(doc, separators=(',', ':'))}\n")
        print(json.dumps(doc))
        return 0
    if not args.rendezvous:
        print("rendezvous close: no mailbox was opened")
        return 0
    try:
        close_mailbox(json.loads(args.rendezvous), token)
    except Exception as e:  # noqa: BLE001 — a mailbox that will not close is said, and does not change the verdict
        print(f"::warning::the rendezvous issue was not closed: {type(e).__name__}: {e}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
