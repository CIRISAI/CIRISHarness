"""`ciris-harness` (and `python -m ciris_harness`): one entry for the engine's commands.

    ciris-harness plan new_id --mode node                      # the card runner (first_run): plan, run, dial, ...
    ciris-harness resolve --github-output "$GITHUB_OUTPUT"     # the reusable workflow's `resolve` job
    ciris-harness components server=pin agent=none             # components to exact identities
    ciris-harness mesh --kind platform --leg '{...}'           # a mesh-holding job's body, under the run's deadline
    ciris-harness teardown --work "$RUNNER_TEMP/harness"       # sign out, stop process groups, delete homes
    ciris-harness platform run --leg '{"platform": "ios"}'     # one platform leg through the host's bring-up (H11)
    ciris-harness build --records records --out "$RUNNER_TEMP/harness-build"   # the consumer's own build ($HARNESS_BUILD)
    ciris-harness retry-on-fetch -- ./gradlew assemble         # a build retried only when it failed to fetch
    ciris-harness scene plan runs/two_phones.yaml              # a scene's beats, from the cards (scene run drives it)
    ciris-harness capture sheet --dir capture                  # a capture directory's contact sheet and cuts.csv
    ciris-harness ab compare --records records --capture capture --out ab   # an A/B run's two arms side by side
    ciris-harness churn attach --record mesh-all.json --readings seat.jsonl   # reach: canonical, judged afterwards
    ciris-harness verdict --merge records/ --github-output "$GITHUB_OUTPUT"
    ciris-harness --version

Anything that is not one of the tools below is the card runner's command line (`first_run.main`).
"""

from __future__ import annotations

import importlib
import sys

from ciris_harness import __version__

#: tool name -> the engine module whose main() it runs
TOOLS = {"resolve": "resolve", "components": "components", "mesh": "mesh", "teardown": "teardown",
         "verdict": "verdict", "platform": "platform_leg", "retry-on-fetch": "fetch_retry", "install": "install",
         "build": "build", "ab": "ab", "scene": "scene", "capture": "capture",
         "rendezvous": "crossrun", "mailbox": "artifact_mailbox", "churn": "peer_churn", "joint": "joint"}


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] in ("-V", "--version"):
        print(f"ciris-harness {__version__}")
        return 0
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
