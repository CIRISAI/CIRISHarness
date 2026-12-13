# Reference: commands and modules

Back to the [README](../README.md).

## Commands

ciris-harness plan new_id --mode node                     # the card runner: plan, run, cover, chaos, dial, replay
    ciris-harness dial plan dials/five_devices.yaml
    ciris-harness components server=pin agent=none client=none
    ciris-harness resolve --github-output "$GITHUB_OUTPUT"    # the reusable workflow's resolve job
    ciris-harness verdict --merge records/ --github-output "$GITHUB_OUTPUT"
    ciris-harness mesh --kind mesh --chunk '{"mode": "suite", "spec": "harness/runs/native.yaml", "target": "all"}'
    ciris-harness install --work "$W"                         # the components resolve decided, each in a venv
    ciris-harness platform run --leg '{"platform": "android", "mode": "run", "target": "new_id"}'   # one platform leg
    ciris-harness retry-on-fetch --cwd client -- ./gradlew assembleDebug   # a build retried only on a fetch failure
    ciris-harness scene plan runs/two_phones_meet.yaml        # a scene's beats, from the cards
    ciris-harness scene run runs/two_phones_meet.yaml --devices devices.json --capture marketing
    ciris-harness capture sheet --dir capture                 # a capture directory's contact sheet and cuts.csv
    ciris-harness ab compare --records records --capture capture --out ab   # an A/B run's arms side by side
    ciris-harness churn attach --record mesh-all.json --readings seat.jsonl   # seat_peer_memory, reach: canonical
    ciris-harness --version

`python -m ciris_harness ...` is the same entry.

## Modules

| module | what it is |
|---|---|
| `harness_config` | the manifest (`ciris-harness.json`, versions 1 and 2), the engine list |
| `harness_ports` | the protocols a host implements (`Screen`, `Navigator`, `NodeReader`, ...) and `register()` |
| `csd_engine` | the one door to the card model (`check_csd5.py`, loaded by path from the manifest) |
| `cards_bundle` | the card members fetched from another repository's release (`cards_bundle`), every file verified, extracted safely, cached per runner |
| `card_plan`, `card_drive`, `card_dial`, `card_coordinator`, `card_reach`, `api_device`, `case_proxy` | planning and driving |
| `run_record` | the seeded, replayable run record; names the engine version from `importlib.metadata` |
| `first_run` | the card runner's command line |
| `components` | components to exact identities: `pin`, tags, `pypi:`, `wheel:<url>#sha256=`, `build`, `build:<ref>`, `edge:<rev>` |
| `run_spec` | the versioned run spec (`harness_run: 1`), a dial extended |
| `capped` | the cap: `duration_minutes` clamped to 60, job timeout, identity TTL, the run's deadline |
| `resolve`, `mesh`, `teardown`, `verdict` | the bodies of the reusable workflow's jobs |
| `stills` | stills at named moments, through the `Screen` seam, with a manifest |
| `capture` | what `capture` asks for, which device a leg is, clips through the host's `record` part, the cut list, the contact sheet |
| `scene` | mode `scene`: beats cut from the cards' plan, pace, content, media by URL and sha256, display names |
| `ab` | A/B: two client arms of one spec, the comparison record and the side-by-side page |
| `platform_leg` | the platform port (H11): one app up on one runner, in the engine's order and limits, then the mode |
| `suite` | the suite port (H4): a consumer's command against the pinned components, its report ingested and redacted |
| `install` | the components `resolve` decided, installed in venvs on the runner and checked (a `build` from the build job's artifact) |
| `native` | the native provider (H7): `ciris-server` nodes on loopback from a topology, the port plan, the schedule (H19) |
| `roll` | mode `roll` (H5): the long jump, a from-version's home booted by the to-version, the consumer's check the oracle |
| `peer_churn` | the native provider's built-in case `seat_peer_memory` (CIRISEdge#1117): throwaway peers against one seat, its heap read; under `reach: canonical` against the production canonical, with the seat's readings attached afterwards (`churn attach`) |
| `fetch_retry` | `retry-on-fetch`: a build retried only when its output names a fetch failure, never on a compile error |
| `build` | the `build` job: the consumer's own build of a component, run, checked, hashed and handed to the mesh and platform jobs |

## Local iteration against your own build

ciris-harness install --work /tmp/h --server-bin target/debug/ciris-server     # recorded as `local`
    ciris-harness mesh --kind mesh --work /tmp/h --records /tmp/h/records \
        --chunk '{"mode": "suite", "spec": "harness/runs/native.yaml", "target": "add_device_away", "suite": "native"}'
    ciris-harness verdict --merge /tmp/h/records

`mesh` reads the `local` binary that `install` recorded in `<work>/installed.json` (or `HARNESS_SERVER_BIN`).
`suite` (or `HARNESS_SUITE`) runs one mesh suite and the suites it `needs`, so one scenario does not also run a roll.
