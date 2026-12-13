# Reference: commands and modules

Back to the [README](../README.md).

## Commands

    ciris-harness plan new_id --mode node                     # the card runner: plan, run, cover, chaos, dial, replay
    ciris-harness dial plan dials/five_devices.yaml
    ciris-harness components server=pin agent=none client=none
    ciris-harness resolve --github-output "$GITHUB_OUTPUT"    # the reusable workflow's resolve job
    ciris-harness verdict --merge records/ --github-output "$GITHUB_OUTPUT"
    ciris-harness mesh --kind mesh --chunk '{"mode": "suite", "spec": "harness/runs/native.yaml", "target": "all"}'
    ciris-harness mesh --kind suite --chunk "$LANE"            # one lane of a suite run that starts no node (lanes.py)
    ciris-harness install --work "$W"                         # the components resolve decided, each in a venv
    ciris-harness platform run --leg '{"platform": "android", "mode": "run", "target": "new_id"}'   # one platform leg
    ciris-harness retry-on-fetch --cwd client -- ./gradlew assembleDebug   # a build retried only on a fetch failure
    ciris-harness scene plan runs/two_phones_meet.yaml        # a scene's beats, from the cards
    ciris-harness scene run runs/two_phones_meet.yaml --devices devices.json --capture marketing
    ciris-harness capture sheet --dir capture                 # a capture directory's contact sheet and cuts.csv
    ciris-harness ab compare --records records --capture capture --out ab   # an A/B run's arms side by side
    ciris-harness run new_id --spec runs/sleep_resume.yaml    # a first run with the spec's stills, pace and cycles
    ciris-harness churn attach --record mesh-all.json --readings seat.jsonl   # seat_peer_memory, reach: canonical
    ciris-harness --version

`python -m ciris_harness ...` is the same entry.

## Modules

| module | what it is |
|---|---|
| `harness_config` | the manifest (`ciris-harness.json`, versions 1 and 2), the engine list |
| `harness_ports` | the protocols a host implements (`Screen`, `Navigator`, `NodeReader`, ...) and `register()`; the optional parts are listed below |
| `csd_engine` | the one door to the card model (`check_csd5.py`, loaded by path from the manifest) |
| `cards_bundle` | the card members fetched from another repository's release (`cards_bundle`), every file verified, extracted safely, cached per runner |
| `card_plan`, `card_drive`, `card_dial`, `card_coordinator`, `card_reach`, `api_device`, `case_proxy` | planning and driving |
| `run_record` | the seeded, replayable run record; names the engine version from `importlib.metadata` |
| `first_run` | the card runner's command line |
| `components` | components to exact identities: `pin`, tags, `pypi:`, `wheel:<url>#sha256=`, `build`, `build:<ref>`, `edge:<rev>` |
| `run_spec` | the versioned run spec (`harness_run: 1`), a dial extended |
| `capped` | the cap: `duration_minutes` clamped to 60 (330 for a suite run that starts no node), job timeouts, identity TTL, the run's deadline |
| `lanes` | lanes (H13): suite runs that start no node of their own (private, or on the network with `reach: canonical`), the deal of a suite's `cases` over `lanes`, the slices, completeness at the merge |
| `resolve`, `mesh`, `teardown`, `verdict` | the bodies of the reusable workflow's jobs |
| `stills` | stills at named moments, through the `Screen` seam, with a manifest; each still in several frames for its noise floor, masks, the pixel figures, the host's `quiet` part |
| `capture` | what `capture` asks for, which device a leg is, clips through the host's `record` part and their verification by a probe (`ffprobe`, `HARNESS_FFMPEG`, `ffmpeg`), a filmed run's pace, the cut list, the contact sheet |
| `cycles` | cycles on a platform leg: the run spec's `cycles`, an app sent to the background and brought back through the host's `lifecycle` part, judged resumed and not restarted; the first run's rows, the leg's `cycles` row |
| `facts` | a device's own facts: the host's `facts` part asked before the plan, its answers under every explicit one, where each planned answer came from, a run spec's own answers for a device |
| `scene` | mode `scene`: beats cut from the cards' plan, pace, content, media by URL and sha256, display names |
| `ab` | A/B: two client arms of one spec, the comparison record and the side-by-side page; each difference read against the arms' noise floor; `ab: aa`, the same client twice |
| `platform_leg` | the platform port (H11): one app up on one runner, in the engine's order and limits, then the mode |
| `suite` | the suite port (H4): a consumer's command against the pinned components, its report ingested and redacted |
| `install` | the components `resolve` decided, installed in venvs on the runner and checked (a `build` from the build job's artifact) |
| `native` | the native provider (H7): `ciris-server` nodes on loopback from a topology, the port plan, the schedule (H19) |
| `roll` | mode `roll` (H5): the long jump, a from-version's home booted by the to-version, the consumer's check the oracle |
| `peer_churn` | the native provider's built-in case `seat_peer_memory` (CIRISEdge#1117): throwaway peers against one seat, its heap read; under `reach: canonical` against the production canonical, with the seat's readings attached afterwards (`churn attach`) |
| `fetch_retry` | `retry-on-fetch`: a build retried only when its output names a fetch failure, never on a compile error |
| `build` | the `build` job: the consumer's own build of a component, run, checked, hashed and handed to the mesh and platform jobs |

## The host's optional parts

A host's adapters module calls `harness_ports.register(name, **parts)` once. An unknown part is refused by name.
`screen`, `navigator`, `failure`, `node_reader` and `platform` are the driving parts. The capture parts are all
optional ([capture-and-ab.md](capture-and-ab.md) has each in full), and so are `lifecycle`
([platform-legs.md](platform-legs.md#cycles-an-app-sent-to-the-background-and-brought-back)) and `facts`
([platform-legs.md](platform-legs.md#a-devices-own-facts)):

| part | signature | without it |
|---|---|---|
| `still` | `(device, screen, path) -> bool`: write a PNG of a Screen that has no `screenshot()` | that device's stills are `unimplemented` |
| `quiet` | `(device, screen) -> restore`: hold the app still for a still's frames (freeze animations, hide the caret). `restore` is a callable or a context manager, undone after the last frame, or `None` | nothing happens; the manifest says `quiet: "absent"` |
| `record` | `(device, screen, path) -> recording`, returning once the device is really recording; `recording.stop() -> bool`, `True` once the file is complete; `recording.notes`, optional, a list of strings carried into the manifest | that device's clip is `unimplemented` |
| `display_name` | `(device, screen, name) -> bool` | the name is `unimplemented` |
| `facts` | `(device, screen) -> {input name: str | bool}`: what is true of the device and not a choice of the person (`device.on_device`), under the cards' input names as `--answers` takes them. Asked once per device, after the app is up and before the plan; used as answers under every explicit one | nothing changes: the plan is made from the spec's answers and the defaults |
| `lifecycle` | an object with `background(device, screen) -> bool`, `foreground(device, screen) -> bool`, `process(device, screen) -> {"pid": int, "started": str}`, `log(device, screen, since_s) -> Iterable[str]`, `session(device, screen) -> bool` and `probe(device, screen) -> {name: bool}`. `since_s` is a wall-clock epoch (`time.time()` on the runner), read before the engine called `background` or `foreground`. A method no cycle's `expect` needs may be left out | every cycle of the run spec is `unimplemented` |

`quiet` is the one part that cannot fail a still. If it raises, if its undo raises, or if it returns something
that cannot be undone, the still is taken all the same and the manifest records `quiet: "error"` with the text in
`quiet_why`.

## Local iteration against your own build

    ciris-harness install --work /tmp/h --server-bin target/debug/ciris-server     # recorded as `local`
    ciris-harness mesh --kind mesh --work /tmp/h --records /tmp/h/records \
        --chunk '{"mode": "suite", "spec": "harness/runs/native.yaml", "target": "add_device_away", "suite": "native"}'
    ciris-harness verdict --merge /tmp/h/records

`mesh` reads the `local` binary that `install` recorded in `<work>/installed.json` (or `HARNESS_SERVER_BIN`).
`suite` (or `HARNESS_SUITE`) runs one mesh suite and the suites it `needs`, so one scenario does not also run a roll.

## What `resolve` imports of yours

The `resolve` job runs with the harness and PyYAML installed, and nothing of the consumer's. It reads the manifest,
the run spec and the `platforms` input (the platform list never comes from the adapters), and it imports the
consumer's `adapters` module for ONE thing: `pins()`, the consumer's answer to what `pin` means for the server and
the client. It imports it only when

- the run uses the server or the client (the client only when the run has platform legs), given as `pin`, and
- the manifest's `pins` member does not say that component's pin.

So a consumer whose adapters module imports its own dependencies (CIRISAgent's) declares `pins` and resolve never
imports it:

```json
"pins": {
  "server": "requirements.txt:^ciris-server==([0-9]+\\.[0-9]+\\.[0-9]+)",
  "client": "requirements.txt:^ciris-client==([0-9]+\\.[0-9]+\\.[0-9]+)"
}
```

Each value is `"<path>:<regex>"`: a file relative to the manifest and a regex with one group, the X.Y.Z version,
matched line by line. The version is the release tag `vX.Y.Z`, looked up to its commit in CIRISServer or
CIRISClient. No match, two different versions, something that is not X.Y.Z, or a tag that does not exist is refused
by name. A component not in `pins` still asks the adapters' `pins()`, as before. The jobs that drive (`gate` for
`consumer_gate`, `mesh`, `platform`) import the adapters module, and need the consumer's dependencies installed.

## Concurrency: one mesh runs, and only one run waits

> **At most one run waits per repository in the mesh group. A newer dispatch replaces the run that is waiting, and
> the replaced run ends `cancelled` with no failing step.** Nothing in its jobs says why.

The reusable workflow puts every run that holds a mesh in one concurrency group per repository
(`harness-mesh-<owner>/<repo>`, `cancel-in-progress: false`), so that one mesh holds the repository's network at a
time. GitHub keeps one pending run per concurrency group, not a queue. So:

- the first run runs;
- a second run, dispatched while the first is running, waits;
- a third run, dispatched while the second is still waiting, takes the second's place. The second is cancelled.

How to recognise it: the run, or its leg, shows `cancelled`; no step failed; and another harness run was dispatched
in the same repository while it waited. A run that is already running is never cancelled this way
(`cancel-in-progress` is false). Only the one waiting is.

What to do:

- **Serialize dispatches.** Wait for the waiting run to start before dispatching the next, or have one person or
  one job dispatch them in turn. Several agents dispatching into one repository within the same hour is how this
  was first seen (CIRISHarness#23: an iOS leg `cancelled` after 27 minutes with no failing step).
- **Use a lane that holds no mesh**, when the run can. These take a group of their own caller run, so they never
  wait behind a mesh and two separate dispatches never replace each other: mode `gate` or `plan`, and a suite run
  that starts no node of its own (`mode: suite`, `server: none`, no topology, and a reach other than `canonical`,
  all as workflow inputs; see [mesh-job.md](mesh-job.md)).
- **Dispatch the replaced run again**, once nothing else is waiting.

The harness does not yet label a run that was replaced this way; the verdict of a cancelled run says nothing about
why (CIRISHarness#23).

## Callers: running before the caller is on the default branch

`workflow_dispatch` answers 404 for a caller workflow that is not yet on the repository's default branch: GitHub only
dispatches workflows it knows from the default branch. A caller's first runs, before it merges, therefore need a
`pull_request` trigger. In a `pull_request` run every `inputs.*` is empty (a string is `''`, a boolean `false`), so
give each input its default with `||`:

```yaml
name: harness
on:
  workflow_dispatch:
    inputs:
      platforms: {type: string, default: linux}
      target:    {type: string, default: new_id_with_agent}
      model:     {type: string, default: "mock:llm"}
  pull_request:
    paths: [ciris-harness.json, "tools/qa_runner/harness_*", ".github/workflows/harness-five-platform.yml"]
permissions: {contents: read}
jobs:
  qa:
    uses: CIRISAI/CIRISHarness/.github/workflows/harness.yml@v0.8.0
    permissions: {contents: read}
    with:
      mode: run
      spec: five_platform_modular
      platforms: ${{ inputs.platforms || 'linux' }}               # a PR run: linux
      target: ${{ inputs.target || 'new_id_with_agent' }}
      model: ${{ inputs.model || 'mock:llm' }}                     # a PR run: the mock model, no secret
      agent: ${{ github.event_name == 'pull_request' && 'build' || 'pin' }}   # a PR tests its own build
```

The `pull_request` run is the one that proves the caller before it merges; once it is on the default branch,
dispatch works too. A pull request from a fork gets no secrets, so a with-AI run on a real provider is
`unimplemented` there, by name; `mock:<name>` needs none.
