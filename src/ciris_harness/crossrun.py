"""One scene driven across runners from the workflow: each platform leg brings up its own app, and the legs talk
through a mailbox so one coordinator can walk the whole plan (the Android leg calls the iOS leg).

    ciris-harness rendezvous open --kind artifacts --run 4881-1 --github-output "$GITHUB_OUTPUT"
    ciris-harness rendezvous close --rendezvous '{"artifacts": "4881-1"}'

THE PIECES ARE THE ENGINE'S OWN (card_coordinator.py): the coordinator walks the plan, a `RemoteExecutor` writes
each step for a device to the mailbox, and that device's `Worker` (`ciris-harness worker`) performs it on its app
and writes the result back. This module wires them into the workflow:

  resolve   a scene whose beats drive more than one device is planned across the legs: every driven device on its
            own leg (refused by name otherwise), the device of the first beat the COORDINATOR, the rest WORKERS.
            Each such leg's matrix entry carries `cross: {run, coordinator, devices, device, role, mailbox}`. In an
            A/B run each arm is its own group (`<run>-a`, `<run>-b`), so arm A's legs never answer arm B's.
  mailbox   `rendezvous probe` (a step of the resolve job, with the runtime credential) asks whether the run's own
            artifacts answer; resolve reads the finding, chooses (`choose`, below) and says which in its record;
            `rendezvous open` writes its address; every leg reads the address from HARNESS_RENDEZVOUS; `rendezvous
            close` (the verdict job, always) deletes the run's mail.
  barrier   each leg, after `install` and BEFORE the mesh clock, writes `<run>/<device>/ready` and waits for every
            other device's. Emulator and simulator bring-up differ by tens of minutes; without the barrier the
            fastest leg's mesh clock would run out waiting for the slowest. The wait is bring-up, bounded by
            capped.BRINGUP_MINUTES.
  roles     after `entry`, the coordinator leg runs `scene run --remote ...`; each worker leg runs `worker`, takes its
            own device's stills and clips, applies its display name, and ends when the coordinator says stop.

THE MAILBOX, AND THE CHOICE. A GitHub-hosted runner takes no inbound connection, so the legs cannot reach each
other directly. Two mailboxes, in this order:

  1. THE RUN'S OWN ARTIFACTS (artifact_mailbox.py), address `{"artifacts": "<run>-<attempt>"}`. Every job holds a
     credential for the run's artifacts, the one actions/upload-artifact uses. No secret, no permission beyond
     `contents: read`, nothing a person creates or rotates. The workflow's runtime-env action hands the credential to
     the mailbox steps. The probe step asks once (one ListArtifacts), and resolve takes it when it answered.
  2. ONE ISSUE in the consumer's repository (card_coordinator.GitHubIssueRendezvous), address `{"repo", "issue"}`,
     with the optional named secret HARNESS_RENDEZVOUS_TOKEN (a fine-grained token: Issues read and write on the
     consumer's repository). Taken only when the artifacts do not answer and the caller passed the secret. It stays
     so that a caller who set the secret up keeps a working run if GitHub changes the artifacts' interface, which
     is internal.

With neither, a run across runners is `unimplemented`, saying why the artifacts did not answer and naming the
secret. An earlier version of this file rejected artifacts for two reasons, both wrong: that reading them needs
`actions: read` (the REST API does; the run's own credential does not, and this workflow's verdict job has always
downloaded the legs' records with it), and that only a step can upload one (a process can, given the credential).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from typing import Callable, Optional

from ciris_harness import artifact_mailbox as am
from ciris_harness import capture as cap

TOKEN_ENV = "HARNESS_RENDEZVOUS_TOKEN"
#: "true" in the resolve job when the caller passed the secret (an expression over `secrets`, never its value)
SET_ENV = "HARNESS_RENDEZVOUS_SET"
#: the mailbox's address as JSON, in every leg of a cross-runner run: {"artifacts": "<box>"}, {"repo", "issue"},
#: or {"dir"} on one machine
ADDRESS_ENV = "HARNESS_RENDEZVOUS"
#: the probe step's finding, as JSON {"ok": bool, "said": str}, in the resolve step's environment
PROBE_ENV = "HARNESS_MAILBOX_PROBE"
ARTIFACTS, ISSUE = "artifacts", "issue"
KINDS = (ARTIFACTS, ISSUE)
#: why a run across runners has no mailbox; `{why}` is why the run's artifacts did not answer
NO_MAILBOX = ("a run across runners needs a mailbox, and this run has none. The run's own artifacts were not usable "
              "({why}), and the caller did not pass the fallback secret " + TOKEN_ENV + " (a fine-grained token "
              "with Issues read and write on this repository). The artifacts need no secret: see docs/cross-runner.md")
#: a leg that was given no place in a run across runners (resolve said why)
NO_PLACE = "resolve planned no mailbox for this run (its record says why); see docs/cross-runner.md"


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


def probed(env: dict) -> tuple[bool, str]:
    """What the resolve job's probe step found (`rendezvous probe`, in PROBE_ENV): (the artifacts answer, a
    sentence). A probe that did not run, or wrote something else, is "no", saying so."""
    raw = str(env.get(PROBE_ENV) or "").strip()
    if not raw:
        return False, f"the workflow's probe of the run's artifacts left no finding ({PROBE_ENV} is empty)"
    try:
        doc = json.loads(raw)
        ok, said = doc["ok"], str(doc["said"])
    except (ValueError, KeyError, TypeError):
        return False, f"{PROBE_ENV} is not the probe's finding ({{ok, said}})"
    return ok is True, said


def choose(env: dict) -> tuple[Optional[str], str]:
    """(the mailbox this run will use, a sentence saying why): `artifacts` when the probe step found that the
    results service answers the job's own credential; else `issue` when the caller passed the secret; else None,
    and the sentence is the `unimplemented` reason. Resolve itself never holds the credential."""
    ok, why = probed(env)
    if ok:
        return ARTIFACTS, f"the run's own artifacts, with the job's own credential ({why})"
    if str(env.get(SET_ENV, "")).lower() == "true":
        return ISSUE, (f"one issue in the repository, with the secret {TOKEN_ENV}: the run's own artifacts were not "
                       f"usable ({why})")
    return None, NO_MAILBOX.format(why=why)


def kind_of(doc: dict) -> str:
    """Which mailbox an address names: `artifacts`, `issue` or `dir`."""
    if doc.get("dir"):
        return "dir"
    if doc.get(ARTIFACTS):
        return ARTIFACTS
    if doc.get("repo") and doc.get("issue"):
        return ISSUE
    raise CrossError(f"{ADDRESS_ENV} is {{artifacts}}, {{repo, issue}} or {{dir}}, not {doc!r}")


def address(doc: dict) -> str:
    """The rendezvous argument `first_run` takes: artifacts:<box>, github:<repo>#<issue>, or a directory on one
    machine."""
    kind = kind_of(doc)
    if kind == "dir":
        return str(doc["dir"])
    if kind == ARTIFACTS:
        return f"artifacts:{doc[ARTIFACTS]}"
    return f"github:{doc['repo']}#{int(doc['issue'])}"


def mailbox(doc: dict, token: Optional[str] = None, env: Optional[dict] = None, place: str = "job"):
    """The mailbox at an address. `place` names the writer in an artifact mailbox's message names. Raises CrossError
    for an address that is none, and artifact_mailbox.MailboxError when the artifacts' credential is not here."""
    from ciris_harness import card_coordinator as cc  # noqa: PLC0415
    from pathlib import Path  # noqa: PLC0415
    kind = kind_of(doc)
    if kind == "dir":
        return cc.DirRendezvous(Path(doc["dir"]))
    if kind == ARTIFACTS:
        return am.ArtifactMailbox(am.from_env(env), str(doc[ARTIFACTS]), place)
    return cc.GitHubIssueRendezvous(doc["repo"], int(doc["issue"]),
                                    token or (os.environ if env is None else env).get(TOKEN_ENV, ""))


def barrier(rv, run: str, device: str, peers: list, timeout_s: float, poll_s: float = 2.0,
            now: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep) -> str:
    """Say this device is ready and wait for every peer's. Returns a sentence; raises TimeoutError naming who did
    not come. On a mailbox that may lose a write the ready mark is written again while waiting (a lost write costs
    one poll); on a durable one (`rv.durable`) it is written once."""
    t0 = now()
    end = t0 + timeout_s
    waiting = [p for p in peers if p != device]
    said = False
    while True:
        if not (said and getattr(rv, "durable", False)):
            rv.put(f"{run}/{device}/ready", {"device": device, "t": time.time()})
            said = True
        waiting = [p for p in waiting if rv.get(f"{run}/{p}/ready", 0) is None]
        if not waiting:
            return f"every device ready after {now() - t0:.0f} s ({sorted(peers)})"
        if now() >= end:
            raise TimeoutError(f"{waiting} not ready within {timeout_s:.0f} s (their legs' bring-up did not finish)")
        sleep(min(poll_s, max(0.0, end - now())))


def open_mailbox(repo: str, rid: str, token: str, opener=None, kind: str = ISSUE) -> dict:
    """The run's mailbox address. An artifact mailbox needs nothing opened: its box is the run and its attempt."""
    if kind == ARTIFACTS:
        return {ARTIFACTS: rid}
    from ciris_harness import card_coordinator as cc  # noqa: PLC0415
    rv = (opener or cc.GitHubIssueRendezvous.open)(repo, token, f"harness rendezvous {rid}")
    return {"repo": repo, "issue": int(rv.issue)}


def close_mailbox(doc: dict, token: str = "", rv=None, env: Optional[dict] = None) -> list:
    """Empty the mailbox. For an artifact mailbox: every `harness-mail-*` artifact of the run, every box; what could
    not be deleted is returned by name. For an issue: its comments, and it is closed."""
    if rv is None and kind_of(doc) == ARTIFACTS:
        return am.sweep(am.from_env(env))["left"]
    (rv or mailbox(doc, token, env)).close()
    return []


def main(argv: Optional[list] = None) -> int:
    ap = argparse.ArgumentParser(prog="ciris-harness rendezvous", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    o = sub.add_parser("open")
    o.add_argument("--kind", choices=KINDS, default=os.environ.get("HARNESS_MAILBOX") or ISSUE,
                   help="the mailbox resolve chose (its `mailbox` output)")
    o.add_argument("--repo", default=os.environ.get("HARNESS_CONSUMER_REPO") or os.environ.get("GITHUB_REPOSITORY"))
    o.add_argument("--run", default=run_id(dict(os.environ)))
    o.add_argument("--github-output")
    c = sub.add_parser("close")
    c.add_argument("--rendezvous", default=os.environ.get(ADDRESS_ENV, ""))
    pr = sub.add_parser("probe", help="do the run's own artifacts answer this job's credential? Always exits 0: "
                                      "the finding is its output, which resolve reads")
    pr.add_argument("--github-output")
    args = ap.parse_args(argv)
    token = os.environ.get(TOKEN_ENV, "")
    if args.cmd == "probe":
        ok, said = am.probe()
        if args.github_output:
            with open(args.github_output, "a", encoding="utf-8") as fh:
                fh.write(f"probe={json.dumps({'ok': ok, 'said': said}, separators=(',', ':'))}\n")
        print("mailbox probe: the run's own artifacts " + ("answer" if ok else "are not usable") + f": {said}")
        return 0
    if args.cmd == "open":
        if args.kind == ISSUE and not token:
            print(f"::error::the issue mailbox needs the secret {TOKEN_ENV}, and this step was not given it",
                  file=sys.stderr)
            return 1
        doc = open_mailbox(args.repo, args.run, token, kind=args.kind)
        if args.github_output:
            with open(args.github_output, "a", encoding="utf-8") as fh:
                fh.write(f"rendezvous={json.dumps(doc, separators=(',', ':'))}\n")
        print(json.dumps(doc))
        return 0
    if not args.rendezvous:
        print("rendezvous close: no mailbox was opened")
        return 0
    try:
        doc = json.loads(args.rendezvous)
        left = close_mailbox(doc, token)
        for line in left:
            print(f"::warning::the run's mail was not all deleted: {line}", file=sys.stderr)
        print(f"rendezvous close: the {kind_of(doc)} mailbox is empty" if not left else
              f"rendezvous close: {len(left)} message(s) are left; they expire in {am.RETENTION_DAYS} day")
    except Exception as e:  # noqa: BLE001 — a mailbox that will not close is said, and does not change the verdict
        print(f"::warning::the mailbox was not emptied: {type(e).__name__}: {e}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
