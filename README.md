# CIRISHarness

One test harness for every CIRIS repository. It starts real nodes and real apps, drives them the way a person
would, and reports one verdict.

It ships as a Python package (`ciris-harness`) and a reusable GitHub workflow. CIRISClient, CIRISServer,
CIRISAgent and RATCHET run on it today. CIRISEdge is next.

## Why it exists

Each CIRIS repository used to carry its own test runner. Five runners meant five sets of bugs, five ways to pin a
version, and no way to compare results. This repository is the one engine they share.

The split has one rule: **definitions stay with their owners.** Your repository keeps its screens' cards, its
scenarios, its topologies and its build commands. The harness holds only the engine that runs them.

## What it does

- **Drives real apps.** It reads a screen's card (the written definition of what the screen shows and does), plans
  the steps to a named destination, and performs them on the desktop, Android and iOS apps.
- **Measures a task across cards.** A journey starts on an app that is already set up, moves through its shell
  and two or three cards, and counts the steps the person takes, the navigation among them, and the app's and the
  node's own ([docs/reference.md](docs/reference.md#journeys)). Planned on real cards; driven against fakes only.
- **Starts real meshes.** It boots `ciris-server` nodes from a topology you define, on one runner or reaching the
  production network, and adds, kills and restarts nodes on a schedule.
- **Runs CIRISServer's own scenarios.** `ciris-harness server` starts real nodes on one machine and takes the people
  who own them through contacts, chats, files, calls, second devices, restarts, upgrades and a full disk cap, and
  checks every node's answer. One command runs the 48 scenarios a server release is checked with, and you can add a
  folder of your own. See [docs/server.md](docs/server.md).
- **Shapes the link between two nodes.** In those scenarios a link can go through a forwarder that logs every send and
  can limit its rate, delay it, lose packets or drop it, with no root.
- **Measures a call while it runs.** A steady stream of audio and video on every caller gives delivery, latency,
  freezes and the gap when someone joins, leaves or restarts, on a clean link or over a grid of bad ones.
- **Asks what an observer of every link could learn.** An analysis reads that log and tests whether load or the flow
  between two people shows through cover traffic. It has judged synthetic traces only, never a real mesh. See
  [docs/server-gpa.md](docs/server-gpa.md).
- **Keeps a node for a real device.** `ciris-harness server peer` runs one node on your network that a phone or a
  desktop app can add as a contact and chat with ([docs/server.md](docs/server.md#a-peer-for-a-real-device)).
- **Runs your existing suites.** Your own test command runs against the exact versions the run pinned, and its
  report is read into the same record.
- **Tests your own commit.** A pull request can build its own server and test that, not the last release.
- **Rehearses upgrades.** It boots an old version's data with the new version and checks what survived.
- **Photographs, films and compares.** Stills and clips of the real app on every platform, scripted scenes, and
  two clients run side by side on one page. See "Recording and comparing" below.
- **Joins devices on separate runners.** An Android emulator and an iOS simulator cannot share a machine. Each
  device runs on a runner of its own, and they pass values to each other through the run's own artifacts, with no
  token for anyone to create or rotate. See [docs/cross-runner.md](docs/cross-runner.md).
- **Checks that an app resumes.** A run spec's `cycles` send the app to the background, bring it back, and judge
  that it resumed and did not restart: the same process, the same session, the lines it logged, the probes that
  answer. Proven against fakes only. See
  [docs/platform-legs.md](docs/platform-legs.md#cycles-an-app-sent-to-the-background-and-brought-back).
- **Records every run.** The record names the engine version, every component's exact identity and the seed, so a
  run can be replayed and two runs can be compared.

## Recording and comparing

The footage is always the real app on real nodes, with the run record beside every still and clip. The harness
ships no media of its own. All of it is in [docs/capture-and-ab.md](docs/capture-and-ab.md).

| feature | what it gives you |
|---|---|
| Stills | One picture per moment your run spec names, on every platform leg, with a manifest of hashes. |
| Clips | One video per device, from the first step to the last. Your host records; the engine starts it, stops it and caps it. |
| A clip is checked | Its own length and frame count are read back. A clip of a few frames, or one far shorter than the time it was recording, is an `error` that gives both numbers. |
| The recorder's reason | When a recorder declines, its own words are in the record ("no ffmpeg on this runner"), not only "declined". |
| Pace | `pace: {step_s}` holds after each step of a filmed run. Without it a run by card is over in seconds: a record, not footage. |
| Scenes | A short film cut into named beats from the cards' plan, with set texts, supplied media and display names. |
| A/B | The same run twice per platform, arm A and arm B, on one server and one seed. Arm B is another client, a `CIRIS_VARIANT_*` switch, or both. One page shows every moment side by side. |
| A noise floor | Each still is taken twice. The page says "differs: 18.30% of pixels (noise floor 0.20%)" or "4.43% of pixels, within the noise floor", so a blinking caret is not read as a change. |
| Masks | A still may name rectangles to leave out of every pixel figure, each with its reason. The page draws them. |
| A quiet hook | An optional host part, called around each still, where an app freezes animations and hides the caret. |
| A/A | `ab: aa` runs the same client in both arms, to measure the noise between two runs. |
| Cut list and contact sheet | Every named moment with its offset in seconds, as JSON and CSV, and one page of every still and clip. |

What has run on real apps, and what has only run against fakes, is listed at the end of
[docs/capture-and-ab.md](docs/capture-and-ab.md). In short, on hosted runners: stills compared across two arms have run on
Linux, and clips have been filmed on Linux, macOS, Windows, Android and iOS. A scene across two runners has run on
a Linux desktop and an Android phone, with its clips and stills ([docs/cross-runner.md](docs/cross-runner.md)). A
comparison against a different build of an app has not run on a real app yet.

## Four verdicts, no partial credit

Every run ends in exactly one of these:

| verdict | meaning |
|---|---|
| `pass` | Everything asked for was done, and it held. |
| `fail` | The product did the wrong thing. |
| `unimplemented` | The harness, or your adapter, cannot do what was asked yet. It says what and why. |
| `error` | The run itself broke: a build failed, a node never started, a report was missing. |

`unimplemented` is never counted as a pass. If you ask for something the harness cannot do, it tells you by name.
It does not skip it.

## Quick start

A repository that wants to use the harness adds three files.

**1. A manifest, `ciris-harness.json`, at the root.** It says where your definitions live.

```json
{
  "harness": 2,
  "host": "CIRISServer",
  "runs": "harness/runs"
}
```

**2. A run spec**, in the `runs` directory. It says what one run does. This one runs an existing test command
against the pinned server:

```yaml
harness_run: 1
run: nightly
says: "the server's scenarios, on the server this run pinned"
components: {server: pin, client: none, agent: none}
suites:
  native:
    cmd: "python3 -m ciris_harness server {target} --binary {server_bin} --work {work}"
    report: "{work}/report.json"
    format: native
duration_minutes: 20
```

**3. A caller workflow**, in `.github/workflows/`. It is short, because the work is in the reusable workflow:

```yaml
name: harness
on:
  workflow_dispatch:
  schedule: [{cron: "0 6 * * *"}]
permissions: {contents: read}
jobs:
  qa:
    uses: CIRISAI/CIRISHarness/.github/workflows/harness.yml@v0.14.5
    permissions: {contents: read}
    with:
      spec: nightly
      mode: suite
      target: all
```

Complete, working versions for each repository are in [`examples/`](examples/): client, server, agent, edge and
RATCHET (a suite run that starts no node, over five lanes).
A caller that is not on the default branch yet cannot be dispatched (GitHub answers 404); give it a `pull_request`
trigger for its first runs, with each input's default after `||` ([docs/reference.md](docs/reference.md#callers-running-before-the-caller-is-on-the-default-branch)).
A consumer whose adapters module needs its own dependencies declares `pins`, so `resolve` never imports it
([docs/reference.md](docs/reference.md#what-resolve-imports-of-yours)).

### Using another repository's cards

The card runner reads `cards`, `registry`, `card_model` and the other card members as paths. A repository that does
not own the cards (CIRISAgent runs CIRISClient's) need not commit a copy: the manifest names the release that
publishes them, and every job takes them from there before it reads them.

```json
{
  "harness": 2,
  "host": "CIRISAgent",
  "cards_bundle": {
    "repo": "CIRISAI/CIRISClient",
    "version": "pin",
    "pin_from": "requirements.txt:^ciris-client==([0-9][0-9A-Za-z.+-]*)"
  }
}
```

- `version` is `X.Y.Z`, or `pin`: read from a file in your repository with `pin_from: "<path>:<regex>"` (the path
  relative to the manifest, the regex with one group, matched line by line), so the cards are the ones of the client
  you install. No match, two different matches, or no such file is refused by name.
- The bundle is the asset `ciris-client-<version>-cards.zip` on the release `v<version>`. At its root,
  `manifest.json` is `{"bundle": 1, "client_version": "<version>", "commit": "<sha>", "files": {"<path>":
  "<sha256>"}}` and `ciris-harness.fragment.json` gives the members it provides (any of `cards`, `registry`,
  `card_model`, `overlays`, `destinations`, `cases`, `dials`), paths relative to the zip root.
- It is fetched over HTTPS without a token (a public release needs none, so a caller grants nothing new), with a
  timeout. Every file other than `manifest.json` must be listed with its sha256, and every listed file present; a
  `client_version` other than the one asked for is refused. It is extracted with the fixtures' checks: no absolute
  path, no `..`, no symlink, capped in size and entries.
- When the run's client is `preview-<tag>`, the bundle is that release's: its one `*-cards.zip` asset, whose name
  gives the version (it may carry a local segment, `0.6.19+preview.g1a2b3c4`); the bundle's `client_version` must
  be that version. No such asset, or more than one, is refused by name, and nothing falls back to the pin's bundle.
  The release is read from the GitHub API (with `$GITHUB_TOKEN` or `$GH_TOKEN` when one is set). Every other
  client form takes the bundle `version` names, as above. The reusable workflow sets `GH_TOKEN` from the caller's
  own token in every job that takes the cards (`resolve`, `gate`, `mesh`, `suite`, `platform`, and the joint check
  in `verdict`). A read sent without a token is counted against the runner's address, which other jobs share, and
  GitHub refuses it (HTTP 403 or 429) once that address has made too many; the error then says so, and that a
  token in `$GH_TOKEN` raises the limit.
- It is cached under the work directory (`$HARNESS_WORK`, or `$CIRIS_HARNESS_BUNDLE_CACHE`) by version and the zip's
  sha256, so each runner fetches it once; a cached tree is verified again before it is used.
- A member the bundle provides must not also be given locally (manifest, argument or environment): that is refused
  by name. A bundle that cannot be fetched is `error`, "the card bundle for client X could not be fetched: ...",
  and nothing falls back to a local copy.
- The `gate` job does not run the producer's card gate on bundled cards: the full gate needs the producer's whole
  tree (baselines, `formal/`), which the bundle does not carry, and the producer's CI already ran it at the bundle's
  commit. The gate record is the bundle's provenance with `gated_by: producer` ("the cards were gated by their
  producer, <repo>, at commit <sha>"), `pass` only because every file verified; a bundle that does not verify is
  `error` before this. A `target` is still planned from the bundle.
- A consumer's own gate runs either way: define `consumer_gate(cfg, target)` in the `adapters` module, returning
  `{"verdict": "pass" | "fail" | "unimplemented" | "error", "failure": why or None}`. Its row is the record's
  `consumer_gate`, and the worse verdict is the job's; one that raises or answers anything else is `error`.
- Every record names it: version, where the version came from, the release tag and asset, the bundle's
  `client_version`, commit, the zip's sha256. Card paths in a record are
  written `cards_bundle:<path>`, the same on every runner, so `replay` compares like with like.

[`examples/agent/ciris-harness.json`](examples/agent/ciris-harness.json) is the worked example.

### Run it on your own machine

```sh
pip install "ciris-harness @ git+https://github.com/CIRISAI/CIRISHarness@v0.14.5"

ciris-harness install --work /tmp/h --server-bin target/debug/ciris-server
ciris-harness mesh --kind mesh --work /tmp/h --records /tmp/h/records \
    --chunk '{"mode": "suite", "spec": "harness/runs/native.yaml", "target": "all"}'
ciris-harness verdict --merge /tmp/h/records
```

CIRISServer's own scenarios need no manifest and no run spec, only a server binary:

```sh
ciris-harness server chat --binary ~/.cache/ciris-server-under-test --work /tmp/h-chat
ciris-harness server list --binary ~/.cache/ciris-server-under-test --work /tmp/h-list
```

Python 3.10 or later. The package depends on the standard library and PyYAML, and nothing else. The one exception is
optional: the passive-observer analysis needs numpy and scipy, from `ciris-harness[gpa]`. Every command is listed in
[docs/reference.md](docs/reference.md).

## How a run works

The reusable workflow runs these jobs in order:

```
resolve ──► gate ──► build ──► mesh ──────► verdict
                         ├───► suite ─────┤
                         └───► platform ──┘
```

| job | what it does |
|---|---|
| `resolve` | Reads your manifest and run spec. Turns every version you asked for into an exact identity. Refuses a run that cannot fit its time limit. |
| `gate` | Runs your card checks, so a broken card stops the run before anything is started. |
| `build` | Only when you asked for your own commit: builds it with the command in your manifest (once, or on each OS the legs need), and records its hash. |
| `mesh` | Starts the nodes, runs the suites or the scenario, and tears everything down. |
| `suite` | Only for a suite run that starts no node: one lane per runner, each running its share of the suites' cases. |
| `platform` | One job per platform: brings one app up on Linux, Windows, macOS, Android or iOS and drives it. |
| `verdict` | Merges every job's record into one, and gives the one verdict. A job or a platform leg the run asked for that did not run is named, and the run is not a pass. |

### Choosing versions

Each of `server`, `agent`, `client` and `edge` takes one of these forms:

| form | meaning |
|---|---|
| `pin` | The version your repository already pins. The default. |
| `vX.Y.Z` | A release tag. |
| `test-X.Y.Z-<8 hex>` | A release candidate. |
| `pypi:X.Y.Z` | A version from PyPI. |
| `wheel:<url>#sha256=<hex>` | One wheel, checked against its hash. |
| `preview-<tag>` | Client only: the CIRISClient prerelease tagged `preview-<tag>`. With a `cards_bundle`, the cards are that release's own `*-cards.zip`, not the pin's (see "Using another repository's cards"). |
| `build` or `build:<sha>` | Your own commit, built in this run. See [docs/own-build.md](docs/own-build.md). |
| `none` | This run does not need the component. |

A run against anything other than the pin says so in its summary. The harness never falls back to a different
version without telling you.

### Modes

| mode | what it runs | status |
|---|---|---|
| `gate`, `plan` | Checks the cards; prints the plan without starting anything. | Works |
| `run` | Drives an app or a node to a destination, then runs the suites. | Works |
| `dial` | Several devices and people, across platforms, to a shared state. With a `topology`, on one runner; without one, across runners: apps on their legs, nodes on runners of their own. | Works; across runners it needs no secret (the places talk through the run's own artifacts) |
| `suite` | Your own test commands, against the pinned components. | Works |
| `roll` | The upgrade rehearsal: an old version's data, booted by the new version; or, on a platform leg, the new version installed over the old one while it runs. | Works; on a leg proven against fakes only |
| `cover`, `chaos` | Every case of a card; restarts and kills during a run. | Works from the command line |
| `replay` | Runs a record again, and refuses if a card has changed the plan. | Works from the command line |
| `scene` | A scripted scene for recordings: beats cut from the cards' plan, paced, with set texts and media. | Works on legs; a scene with two devices runs across runners, and needs no secret |

## Limits that protect shared infrastructure

A mesh started in CI reaches real networks, so every mesh has a time limit:

- A mesh is held for **20 minutes by default, and never more than 60**. A longer request is shortened, and the
  summary says so.
- The clock starts when the first node starts. Builds and emulator start-up do not count.
- Every node is started with an identity that expires shortly after the limit, so a node that escapes teardown
  cannot linger on the network.
- Teardown always runs, even when the run failed or was cancelled.
- One mesh per repository runs at a time, and **only one more run can wait**. A newer dispatch replaces the run
  that is waiting, which ends `cancelled` with no failing step. Serialize dispatches
  ([docs/reference.md](docs/reference.md#concurrency-one-mesh-runs-and-only-one-run-waits)). A run in mode `gate`
  or `plan` holds no mesh and does not wait.
- A suite run that starts no node of its own holds no mesh either (`mode: suite`, `server: none` and no topology,
  as workflow INPUTS). It is capped at **330 minutes** and runs on `lanes: <n>` runners at once (1 to 32). There are
  two kinds:
  - **Private.** A no-node suite's nodes must stay private (no network reach). To run lanes in parallel without
    holding the repository's mesh group, pass `server: none` (and no topology) as workflow INPUTS. Such a run takes
    a group of its own run (GitHub keeps one pending run per group and silently cancels the queued ones,
    CIRISHarness#23; a group per run avoids it).
  - **Network.** With the input `reach: canonical` as well, the suite's agents are nodes that dial the canonical. The
    run takes the repository's mesh group, one at a time, its spec declares `nodes_at_once`, and its summary says
    first how many nodes it puts on the canonical, for how long, from how many runners. Tell the Bridge session
    (which runs canonical-1) the run size before the first run.

  A spec that says `server: none` while the input is left at `pin` stays in the mesh group and runs as a mesh run.
  `resolve` refuses a run whose group (from its inputs) does not match its plan, and one that would start a node.
  A run that starts nodes keeps the cap of 60. See
  [docs/mesh-job.md](docs/mesh-job.md#lanes-a-suite-run-that-starts-no-node).

## Security

- The reusable workflow asks for `contents: read` and nothing more.
- Secrets are passed one by one, by name: three optional model API keys and one media token. It never uses
  `secrets: inherit`. The model keys reach only the step that runs a platform leg, the one mesh step that runs
  the suites, and a lane's suite step and its teardown (which replaces them in the lane's evidence before upload).
- A dial or scene across runners needs no secret. Its places talk through the run's own artifacts, with the
  credential every job already holds for them, which reaches only the four steps that use the mailbox. What
  travels is not encrypted, so it is never a secret.
- A fixture a run makes (`fixture_out`) is a node's home and is not redacted: make it only from a throwaway
  identity.
- Nothing a person types into an input is pasted into a shell line.
- Build and test commands from your manifest are run as a list of arguments, not through a shell.
- Suite reports, and the log lines the log gate keeps, are scrubbed of tokens and passwords before they are
  stored, both by field name and by value.
- Every third-party action is pinned to a full commit SHA, and no checkout keeps the token in `.git/config`.

How to report a vulnerability, and what the workflow does with your code and secrets: [SECURITY.md](SECURITY.md).

## What is not built yet

These inputs are accepted, and a run that uses one ends `unimplemented` and names it:

| input | what is missing |
|---|---|
| `faults` | Fault schedules in a run spec: cutting, delaying and flapping links. Killing and restarting nodes works today, and `ciris-harness server` has scenarios that cut, slow and delay a link ([docs/server.md](docs/server.md)). |
| `lanes` | Lanes are built for a suite run that starts no node of its own (`mode: suite`, `server: none`, no topology; private, or with `reach: canonical` on the network). On any other run, `lanes` other than 1 is `unimplemented`; `pool:<n>` (a claim pool, which needs a write token) is H13b, `unimplemented` everywhere. |
| `attest` | Signed provenance for the run record. |
| `record` | Replaying a record through the workflow. |

Also not built: a droppable link in a run spec's topology (the topologies of `ciris-harness server` have one), building
CIRISEdge on its own. A scene or dial across runners needs no secret: its mailbox is the run's own artifacts
([docs/cross-runner.md](docs/cross-runner.md)). If GitHub's artifact service does not answer and the caller did not
pass the optional fallback secret `HARNESS_RENDEZVOUS_TOKEN`, it ends `unimplemented`, saying why.
Capture is taken on platform legs only: `capture` on a run with no legs, or in a mode with no card steps, ends
`unimplemented`. A display name, a still or a clip needs the host's part for it; without the part it is
`unimplemented`, by name. A clip is verified only where the runner has `ffprobe` or `ffmpeg` (or the host names one
in `HARNESS_FFMPEG`); elsewhere it keeps its status and the manifest says `verified: false`.
A cycle (`cycles` in a run spec) needs the host's `lifecycle` part; without it, or without a method the cycle needs,
it is `unimplemented`, by name. Cycles run in mode `run` on platform legs only, and have run against fakes only.

## The harness and the status quo

How most projects test an app with a network behind it, and what the harness does instead.

| | the status quo | the harness |
|---|---|---|
| What the test talks to | Mocks, or a staging server. | Real nodes and the shipped app, on a mesh that reaches the production network. |
| Where test steps come from | Scripts written by hand, which drift from the product. | The screen's card. The same card generates the formal model and the test plan. |
| Platforms | One, or one script per platform. | One plan on Linux, Windows, macOS, Android and iOS. |
| Versions under test | "Latest", or whatever the branch pulls in. | Each component resolved to an exact identity and written in the record. |
| A pull request's own code | Tested by unit tests; the integration run uses a release. | Built in the run and tested as the server the mesh uses. |
| A skipped or unsupported test | Shows green. | `unimplemented`, with the reason. Never a pass. |
| Upgrades | Tested by hand before a release. | An old version's data booted by the new version, on every run that asks. |
| The result | A log on a CI page. | A record with versions, seed and hashes, which can be replayed and compared. |
| A change to a screen | Reviewed from a screenshot someone took, or by a pixel diff that flags every blinking caret. | Two builds driven through the same steps on real devices, shown side by side, with each difference set against a measured noise floor. |
| Demo footage | Recorded by hand, on one device, and out of date by the next release. | Filmed by the run that tests the release, on every platform, with the record that says which versions are on screen. |
| Two devices that must meet | Both on one machine, or a relay and a secret someone made by hand. | Each device on its own runner. Values pass through the run's own artifacts, with the credential the run already holds. |
| A recording that failed | An empty or one-frame file that nobody opens until it is needed. | Read back and counted. A clip that cannot be watched is an `error`. |
| Per repository | Each repository keeps its own runner. | One engine and one workflow. A repository keeps only its definitions. |
| Time on shared infrastructure | A job timeout. | A limit on the mesh itself, identities that expire, teardown that always runs. |

### Specialist tools

Some tools go further than the harness at one job:

| job | tools | the harness today |
|---|---|---|
| Faults with a consistency checker | Jepsen | Kills and restarts nodes. CIRISServer's scenarios also cut, slow and delay one node's links. No split of a mesh into halves, no history checker. |
| Exact replay of a failure | FoundationDB's simulator, Antithesis | Runs real processes. A seed fixes the plan, not the timing. |
| Very large test networks | Testground, Shadow | A run spans several runners, one per platform, and their nodes reach each other over the real network. A mesh of bare nodes runs on one runner, so it is limited to hundreds of nodes; a dial across runners puts a node on each of a few runners. |
| Many implementations, one suite | Ethereum's Hive | One implementation today. The suite port would take a second. |
| Mobile device farms | Appium, Maestro | Its own driver, through the app's test hooks. Emulators and simulators only. |
| Visual review at scale | Percy, Chromatic, Applitools | Compares named moments of one run plan across two arms. No baseline store, no review queue, no perceptual model: a pixel share, a noise floor and masks. |

### Not built yet, in order

1. Fault schedules in a run spec.
2. Signed provenance for records.
3. Spreading one mesh of bare nodes over runners, and the claim pool (`lanes: pool:<n>`, H13b). Static lanes for a
   suite run that starts no node are built.

A scene or a dial is driven across runners from the workflow (each device on a runner of its own, an issue as their
mailbox, values carried between them, a joint check over all their evidence); see
[docs/cross-runner.md](docs/cross-runner.md).

## Where it fits in CEWP

[CEWP](https://github.com/CIRISAI/CEWP) is the platform these repositories build together. It labels every number
it publishes as `MEASURED`, `DERIVED` or `MODEL`, and it names what remains: measurement on real nodes.

The harness is how a number becomes `MEASURED`. A run pins exact versions, holds a real mesh, and writes a record
anyone can check. The first such case is built in: [`seat_peer_memory`](docs/seat-peer-memory.md) measures whether
a node's memory grows with the number of peers that ever connected to it. Sweeps of that case across builds and
peer counts, for CEWP's scaling figures, are tracked in
[issue 1](https://github.com/CIRISAI/CIRISHarness/issues/1).

## Documentation

| page | what it covers |
|---|---|
| [docs/own-build.md](docs/own-build.md) | Testing your own commit: the `build` section of the manifest. |
| [docs/server.md](docs/server.md) | `ciris-harness server`: every scenario and what it proves, topologies, settings, the full list, the wire layer, a peer for a real device. |
| [docs/call-matrix.md](docs/call-matrix.md) | `ciris-harness call-matrix`: your own clients in a call on two nodes, cell by cell; the manifest member, the spec file and the results file, the board. |
| [docs/smart-home.md](docs/smart-home.md) | `ciris-harness smart-home`: a simulated home, an AI assistant asked to change it, and Home Assistant as the witness. |
| [docs/server-gpa.md](docs/server-gpa.md) | The passive-observer analysis: its checks, what a run must provide, and what a pass does not prove. |
| [docs/mesh-job.md](docs/mesh-job.md) | Suites, the built-in node provider, schedules and the upgrade rehearsal. |
| [docs/platform-legs.md](docs/platform-legs.md) | Bringing an app up on each platform, what your adapter supplies, and cycles: an app sent to the background and brought back. |
| [docs/roll.md](docs/roll.md) | Upgrading in place on a platform leg, while the old version runs, to the branch's own build. |
| [docs/capture-and-ab.md](docs/capture-and-ab.md) | Stills, clips, scenes, the cut list and contact sheet, and A/B of two clients. |
| [docs/cross-runner.md](docs/cross-runner.md) | Devices on runners of their own: the mailbox, values between them, NAT facts, joint checks. |
| [docs/seat-peer-memory.md](docs/seat-peer-memory.md) | The peer-memory case, its readings and its verdict, on a private seat or against the production canonical (`reach: canonical`). |
| [docs/reference.md](docs/reference.md) | Every command and every module. |
| [`examples/`](examples/) | A manifest, run specs and caller workflows for each repository. |

## Development

```sh
pip install -e . pytest ruff==0.17.7
python -m pytest tests
ruff check src tests
```

The package may import only the standard library and PyYAML, and nothing from any consumer. Only the passive-observer
analysis may import numpy and scipy, and the rest runs without them. A test (`tests/test_layering.py`) fails otherwise.

Setup, the rules the code keeps, and how to send a change: [CONTRIBUTING.md](CONTRIBUTING.md). Changes by release: [CHANGELOG.md](CHANGELOG.md).

## Licence

AGPL-3.0-or-later. See [`LICENSE`](LICENSE).
