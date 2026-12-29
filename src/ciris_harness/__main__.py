"""`ciris-harness` (and `python -m ciris_harness`): one entry for the engine's commands.

THE REUSABLE WORKFLOW'S JOBS (.github/workflows/harness.yml), in the order it calls them:

    ciris-harness resolve consumer --github-output "$GITHUB_OUTPUT"            # which repository and ref to check out
    ciris-harness rendezvous probe --github-output "$GITHUB_OUTPUT"            # a dial or scene: do the run's artifacts answer?
    ciris-harness resolve --records records --github-output "$GITHUB_OUTPUT"   # inputs, spec, components, the matrices
    ciris-harness rendezvous open --github-output "$GITHUB_OUTPUT"             # a run across runners: its mailbox
    ciris-harness build --records records --out "$RUNNER_TEMP/harness-build"   # the consumer's own build ($HARNESS_BUILD)
    ciris-harness install --work "$W"                          # the components resolve decided, each in a venv
    ciris-harness mesh --kind gate --records records           # the destinations check and the target's plan; no node
    ciris-harness mesh --kind mesh --chunk '{...}'             # a mesh-holding job's body, under the run's deadline
    ciris-harness mesh --kind suite --chunk "$LANE"            # one lane of a suite run that starts no node
    ciris-harness platform declare --platform ios              # is the leg declared, its kind and build: to the job
    ciris-harness platform build --platform ios                # the consumer's build line for the leg
    ciris-harness platform run --leg '{"platform": "ios"}'     # one platform leg through the host's bring-up (H11)
    ciris-harness platform teardown --leg '{"platform": "ios"}'   # the host's teardown again; a record if none
    ciris-harness teardown --work "$W"                         # sign out, stop process groups, scrub, delete homes
    ciris-harness teardown --gate evidence                     # delete evidence with no scrub marker before the upload
    ciris-harness joint --records records --evidence evidence  # a joint check over every place's evidence
    ciris-harness ab compare --records records --capture capture --out ab   # an A/B run's two arms side by side
    ciris-harness rendezvous close                             # delete the run's mail (or close the fallback issue)
    ciris-harness verdict --merge records/ --github-output "$GITHUB_OUTPUT"    # every record into one verdict

OTHER TOOLS:

    ciris-harness components server=pin agent=none             # components to exact identities
    ciris-harness retry-on-fetch -- ./gradlew assemble         # a build retried only when it failed to fetch
    ciris-harness scene plan runs/two_phones.yaml              # a scene's beats, from the cards (scene run drives it)
    ciris-harness capture sheet --dir capture                  # a capture directory's contact sheet and cuts.csv
    ciris-harness churn attach --record mesh-all.json --readings seat.jsonl   # reach: canonical, judged afterwards
    ciris-harness mailbox probe --shapes                       # the artifact mailbox by hand: probe, place, sweep
    ciris-harness server call --binary target/debug/ciris-server   # CIRISServer's own scenarios (docs/server.md)
    ciris-harness call-matrix --node-binary B --work DIR       # the consumer's own clients in one call, cell by cell
    ciris-harness smart-home up --work DIR                     # a simulated home for an AI assistant; ask, state, down
    ciris-harness --version

THE CARD RUNNER. Anything that is not one of the tools above is the card runner's command line (`first_run.main`):

    ciris-harness plan new_id --mode node                      # plan, run, cover, chaos, dial, worker, replay, ...
    ciris-harness run new_id --answers device.on_device=true   # answers win over the spec's, which win over what
                                                               # the host's `facts` part says of the device
    ciris-harness run new_id --spec runs/sleep_resume.yaml     # a run spec's stills, its pace, and its `cycles`:
                                                               # the app backgrounded and brought back, judged
                                                               # resumed and not restarted (the host's `lifecycle`)

Each tool and each card-runner command takes `--help`. `ciris-harness --help` prints this, then the card runner's.
"""

from __future__ import annotations

import importlib
import sys

from ciris_harness import __version__

#: tool name -> the engine module whose main() it runs
TOOLS = {"resolve": "resolve", "components": "components", "mesh": "mesh", "teardown": "teardown",
         "verdict": "verdict", "platform": "platform_leg", "retry-on-fetch": "fetch_retry", "install": "install",
         "build": "build", "ab": "ab", "scene": "scene", "capture": "capture",
         "rendezvous": "crossrun", "mailbox": "artifact_mailbox", "churn": "peer_churn", "joint": "joint",
         "server": "server.cli", "call-matrix": "call_matrix",
         "smart-home": "smart_home"}


def help_text() -> str:
    """The entry's own help: every tool by name (from TOOLS, so one cannot be added and left out), and the examples
    above. The card runner's help follows it."""
    return (f"usage: ciris-harness <tool> ... | <card runner command> ... | --version\n\n"
            f"tools: {', '.join(sorted(TOOLS))}\n\n{(__doc__ or '').strip()}\n")


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] in ("-V", "--version"):
        print(f"ciris-harness {__version__}")
        return 0
    if argv and argv[0] in ("-h", "--help"):
        # The card runner's parser knows only its own commands, so its help alone left out `resolve`, `teardown` and
        # every other job command (a consumer bumping to v0.7.2 read it and found none of what the workflow calls).
        print(help_text())
        print("─── the card runner ───\n", flush=True)
        try:
            return importlib.import_module("ciris_harness.first_run").main(["--help"])
        except SystemExit as e:                      # argparse prints its help and exits 0
            return int(e.code or 0)
    from ciris_harness import artifact_mailbox  # noqa: PLC0415
    try:
        if argv and argv[0] in TOOLS:
            return importlib.import_module(f"ciris_harness.{TOOLS[argv[0]]}").main(argv[1:])
        return importlib.import_module("ciris_harness.first_run").main(argv)
    except artifact_mailbox.MailboxError as e:
        # The run's mailbox could not be written or read (a coordinator, a worker, a scene): the run was not
        # established. Named with the HTTP status, and an exit code the leg reads as `error`, never `fail`.
        print(f"ERROR mailbox: {e}", file=sys.stderr)
        return artifact_mailbox.EXIT_CODE


if __name__ == "__main__":
    raise SystemExit(main())
