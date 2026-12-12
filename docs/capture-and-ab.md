# Capture and A/B

Back to the [README](../README.md).

The harness can photograph a run, film it, script it as a scene, and run it twice with two clients to compare
them. The footage is always the real app on real nodes, and the run record sits beside every still and clip.
The harness ships no media of its own.

## The four capture values

`capture` is a workflow input. A run spec may set it too, for a caller that leaves the input at `none`.

| value | what it takes | where |
|---|---|---|
| `none` | Nothing. | |
| `stills` | The run spec's `stills`, one picture per named moment. | Modes `run` and `scene`, on platform legs. |
| `clips` | One video per device, from the first step to the last. | Modes `run` and `scene`, on platform legs. |
| `marketing` | A scene's stills and clips together. | Mode `scene` only. Resolve refuses it in any other mode. |

Every capture also leaves a cut list and a contact sheet (below).

A run with no platform legs has no screen to capture, so `capture` there ends `unimplemented`, by name. So does a
mode with no card steps, such as `suite`.

## Stills

A run spec names the moments:

```yaml
devices:
  app: {destination: new_id}         # no platform: the app on every leg
stills:
  - {name: you_step, device: app, after: 3, caption: "the You step"}
  - {name: done, device: app}        # after: end, the device's last step
```

Each platform leg runs one app. The leg's device is the spec's device on the leg's platform. A spec whose only
device names no platform is that app on every leg. Resolve refuses, by name:

- a spec with no stills,
- a still on a device that no leg runs (an `ios` device in a run with no `ios` leg),
- two devices on one leg.

The leg passes the first run the spec, its device and a stills directory. The first run takes each still through
the app's `Screen.screenshot`, or the host's `still` part when the Screen has none. The leg reads the manifest back
into a `stills` row of its record:

- every moment taken: `pass`;
- a moment that errored, or no manifest at all: `error`;
- moments a failed first run never reached: they keep the run's `fail`, and the row says how many were taken.

The stills are uploaded as `harness-capture-<leg>`, never under the records.

## A/B

Two arms of one run spec, on every platform leg:

- **Arm A** is the run as asked. Its client is the `client` input.
- **Arm B** is the same spec, mode, target, server and seed, with the client `ab` names, the environment
  `ab_variant` names, or both.

```yaml
with:
  spec: ux_refactor_ab
  mode: run
  target: new_id
  platforms: android ios linux
  capture: stills
  ab: sha:3f2a9c1                                   # any form `client` takes
  ab_variant: CIRIS_VARIANT_ONBOARDING=refactor     # CIRIS_VARIANT_<NAME>=<value>, space-separated
```

The spec can set arm B as well: `ab: {client: sha:3f2a9c1, variant: "CIRIS_VARIANT_ONBOARDING=refactor"}`.
The inputs win when they are set.

### What resolve does

Each leg becomes two matrix entries, `android-a` and `android-b`. Both get the same seed. If you gave none, resolve
draws one, once.

Resolve refuses, by name:

- no platform legs (the arms are clients);
- a mode other than `run` or `scene`;
- an arm B that resolves to arm A (the same client and no variant);
- a variant that is not `CIRIS_VARIANT_<NAME>=<value>`, a name given twice, or more than 16;

The cap is on how long one mesh is held: 20 minutes by default, at most 60. Each arm's legs are held to it like any
other leg, and nothing is halved. Five platform legs already hold their nodes side by side; an arm is more legs. What
doubles is the cost, so the resolve summary states it: both arms' clients, the seed, and the total mesh-minutes
(minutes x 2 arms x legs).

### How arm B's client gets built

The harness does not build clients. Your platform host does, as it does today. The leg tells it which arm it is.
`platform declare` writes these to the job's environment:

| variable | value |
|---|---|
| `HARNESS_ARM` | `a` or `b` |
| `HARNESS_LEG_NAME` | `android-b` |
| `HARNESS_CLIENT_SPEC`, `_FORM`, `_VERSION`, `_COMMIT` | this arm's client, resolved |
| `HARNESS_SEED` | the run's seed |
| `CIRIS_VARIANT_<NAME>` | each of arm B's variant pairs (arm A gets none) |
| `HARNESS_ARM_CLIENT` | the client identity as JSON; every record in the job names this client |
| `HARNESS_CLIENT_TREE` | only for a `sha:` client: where that commit is checked out (`harness-arm-client/`) |

A build line can use them, for example `./gradlew -p ${HARNESS_CLIENT_TREE}/client assembleDebug`. A tag or a
preview is a release your host downloads. The app reads `CIRIS_VARIANT_*` in test mode; that part is the app's.

### The comparison

The verdict job runs `ciris-harness ab compare` before it merges the records, so the verdict counts the comparison.
It writes `ab-comparison.json` and `index.html`, uploaded as `harness-ab`.

Per platform it gives:

- each arm's verdict and why;
- each arm's steps and seconds to its destination, and whether it got there (for a scene, per beat);
- the difference between the two arms' plans. The plan comes from the cards, so a difference means the two apps
  answered differently before the plan was made.

Per moment it gives:

- both stills' sha256;
- whether they differ;
- the share of pixels that differ, when Pillow can be imported. Otherwise the figure is `null` and the record says
  why. The workflow installs Pillow in that step with `--require-hashes` from a requirements file in the package
  (`pillow-requirements.txt`: the wheels for CPython 3.12 on the Linux runner), and the package never depends on
  it. If that install fails, the figures are null and the record says why. Stills of different sizes
  have no figure, and say so.
- a still missing from an arm: which arm, and the manifest's reason.

### The verdict

- The verdict is the worse of the two arms.
- A failed arm does not hide the other. Both are in the record and on the page.
- An arm with no record, or no stills manifest when stills were asked for, is an `error`, by name.
- Two arms that look different is never a failure. Telling them apart is the point.
- Every leg resolve planned is accounted for by name. If `android-b` leaves no record (a lost runner), the verdict
  has an `error` row for that leg, even when `android-a` left a red one. A planned A/B run with no comparison record
  is an `error` too. Legs skipped after a failed build are not asked for: the build's row already says why.

A sample, trimmed:

```json
{
 "command": "ab", "verdict": "fail", "ok": false,
 "failure": "android: arm b: fail (first run new_id: exit 1: step 3: the app drew no input_setup_you_name)",
 "plan": {"seed": "1834", "minutes_per_arm": 25, "mesh_minutes": 150,
          "arms": {"a": {"client": {"spec": "pin", "version": "0.6.9"}, "variant": {}},
                   "b": {"client": {"spec": "sha:3f2a9c1", "version": "3f2a9c1e0b7d"},
                         "variant": {"CIRIS_VARIANT_ONBOARDING": "refactor"}}}},
 "pixel_diff": {"library": "Pillow 11.0.0", "why": ""},
 "platforms": {"android": {
   "verdict": "fail", "problems": [],
   "arms": {"a": {"verdict": "pass", "destination": {"name": "new_id", "reached": true, "steps": 28, "seconds": 41.7}},
            "b": {"verdict": "fail", "destination": {"name": "new_id", "reached": false, "steps": 2, "seconds": 3.1}}},
   "plan": {"same": true, "a_steps": 28, "b_steps": 28, "diff": []},
   "moments": [
    {"name": "you_step", "device": "app", "differ": true, "pixel_diff": 0.183,
     "a": {"sha256": "6401fc…", "status": "pass"}, "b": {"sha256": "9be20a…", "status": "pass"}},
    {"name": "done", "device": "app", "differ": null, "pixel_diff": null,
     "why": "missing in arm b: b: error (step 28 never ran on device app)",
     "a": {"sha256": "5eb794…", "status": "pass"}, "b": {"sha256": null, "status": "error"}}]}}
}
```

### The page

`index.html` is one file. It has no external assets: the stills are embedded, up to 40 MB, and linked beside it
past that (the page says so). Each moment shows arm A and arm B side by side, with its caption, both hashes, and
"identical", "differs: 18.30% of pixels", or why a still is missing. It reads on a phone and follows the reader's
light or dark setting.

## A worked example: the client's UX refactor

1. CIRISClient commits the run spec `testing/gate/harness_runs/ux_refactor_ab.yaml`
   ([example](../examples/client/ux_refactor_ab.yaml)): the first run to `new_id`, four stills, 25 minutes,
   `ab.variant: CIRIS_VARIANT_ONBOARDING=refactor`.
2. It commits the caller ([example](../examples/client/ux-ab-caller.yml)), which takes `arm_b` as a dispatch input.
3. Someone dispatches it with `arm_b: sha:<the refactor branch's commit>` and `platforms: android ios linux`.
4. Resolve checks the spec, resolves the pinned server once, resolves arm B's client to the full commit, draws the
   seed, states 25 x 2 x 3 = 150 mesh-minutes in its summary, and emits six legs: `linux-a`, `linux-b`, `android-a`, `android-b`,
   `ios-a`, `ios-b`.
5. Each `-b` leg checks out the refactor commit at `harness-arm-client/`. `platform declare` exports
   `HARNESS_ARM=b`, `HARNESS_CLIENT_TREE` and `CIRIS_VARIANT_ONBOARDING=refactor`. The client's build line builds
   that tree. Each `-a` leg builds the client as it always has.
6. Every leg brings its app up, starts its node (the mesh clock starts here), runs the first run to `new_id` by the
   cards, and takes the four stills. It uploads `harness-records-platform-<leg>` and `harness-capture-<leg>`.
7. The verdict job downloads the records and the captures, installs Pillow, and runs `ab compare`. It merges the
   records, comparison included, into one verdict.
8. You open the `harness-ab` artifact's `index.html`. Three platforms, each with both arms' outcome, step counts and
   seconds, the plan difference if any, and the four moments side by side.

## Scenes

A scene is a run spec named with `scene:`. It is a short film of the real app: devices taken to their destinations
by the cards, cut into beats, paced for a camera.

```yaml
harness_run: 1
scene: two_phones_meet
devices:
  a: {platform: android, destination: new_id, answers: {name: Maya Okafor, age: adult, visible: false},
      display_name: "Maya"}
  b: {platform: ios, destination: add_device, of: a, answers: {visible: false}, display_name: "Sam's iPhone"}
content: {username: maya, password: "QaAdmin!2345", confirm: "QaAdmin!2345"}
pace: {step_s: 0.8, beat_s: 2.0}
media:
  - {name: avatar, url: "https://example.org/maya.png", sha256: "<64 hex>", media_type: image/png, device: a}
beats:
  - {name: maya_signs_up, device: a, through: you_next}
  - {name: breath, wait: 2}
  - {name: sam_finishes, device: b, to: add_device}
```

The full example is [`examples/client/two_phones_meet.yaml`](../examples/client/two_phones_meet.yaml).

### The plan is the cards'

The devices are planned as a dial: each device to its destination, and `add_device` as the conversation between two
apps. So a scene follows the dial's rules: every device names a platform, a destination and `answers.visible`.

Beats cut that plan. They never reorder it. A beat is one of:

| beat | runs |
|---|---|
| `through: <act>` | the plan, up to and including the next step on the beat's device that acts on that instance |
| `to: <dest>` | the plan, up to and including the device's last step. Its destination must be `<dest>`. In a dial, a device's last step can be its part in another device's conversation (approving it). |
| `wait: <s>` | a pause of up to 120 seconds |

The plan interleaves devices, so a beat can include another device's steps that come before its cut. Whatever the
beats leave is the beat `end`.

**`to:` cuts later than it reads.** `to: new_id` does not stop where the device reaches `new_id`. It stops at the
device's last step in the whole plan. In a two-device scene, the device that adds the other one keeps working after
its own destination: it opens the add-device window, reads the code and approves. On CIRISClient's cards, Maya's
phone reaches `new_id` at step 27, but `{device: a, to: new_id}` runs to step 48, the approval of Sam's phone. To
cut where Maya's own first run ends, use `through:` with its last act: `{device: a, through: auto_open}` stops at
step 27. Use `through:` whenever the exact cut matters; `scene plan` prints where every beat falls.

Resolve plans the scene from your cards before any node starts. It refuses, by name:

- an act that is not a step of the device's plan (it lists the acts there are);
- an act that comes before the previous beat's cut;
- a destination the device is not taken to;
- a scene whose pace and waits alone reach the mesh's minutes.

`ciris-harness scene plan <spec>` prints the beats and their steps.

### Pace, content, media, display names

- **Pace.** `step_s` is held after every step and `beat_s` after every beat, each at most 30 seconds. Holds stop at
  the mesh deadline.
- **Content** maps a text the cards type to the words typed, on every device. A device's own `texts` win. At most
  2,000 characters each, and no control characters except a newline.
- **Media** is fetched by URL (https only) and checked by sha256 before the mesh clock starts. On a platform leg
  that is before `boot`, and a bad file brings nothing up. At most 50 MB each and 20 entries. A failed fetch, a
  wrong hash or an oversize file is an `error` naming the entry. An entry with `device` is handed to that app when
  the scene starts, through `Screen.inject_file`.
- **Display names** are handed to the host's optional `display_name` part before the first step. A host without it
  leaves the name `unimplemented`, by name, and the scene's verdict says so. The label that marks a CI device on the
  network (`qa-<run>-<platform>-<device>`) never changes.

### Where a scene runs

A platform leg drives one app. A scene whose beats are all on one device runs on that device's leg.

A scene whose beats drive two devices runs across runners: each device on its own leg, talking through a mailbox.
The Android leg can call the iOS leg. Locally, `ciris-harness scene run <spec> --devices devices.json` drives every
device from one process instead.

### A scene across runners

The engine already had the parts: a coordinator walks the plan, and a worker on each other device's machine performs
that device's steps (`card_coordinator.py`). The workflow now wires them.

1. **Resolve** lays the scene over the legs. Every device the beats drive needs its own leg, and every leg must run
   one of those devices. Anything else is refused, by name. The device of the first beat is the coordinator. The
   others are workers. In an A/B run each arm is its own group, so arm A's legs never answer arm B's.
2. **The mailbox.** A step of the resolve job opens one issue in the consumer's repository for the run. Every leg
   gets its address. The verdict job deletes its comments and closes it, whatever happened.
3. **The barrier.** Each leg, after `install` and before its mesh clock, says it is ready and waits for the others.
   An emulator can take 20 minutes longer than a desktop. Without the barrier the fastest leg's mesh time would run
   out while it waited. The wait counts as bring-up, within its 45 minutes. A device that never comes is an
   `error`, by name, and that leg starts no node.
4. **The roles.** After `entry`, the coordinator leg runs `scene run --remote <devices>`. Each worker leg runs
   `ciris-harness worker`: it applies its device's display name, takes its device's stills and clip, writes
   `worker-<platform>.json`, and ends when the coordinator says stop. A worker that is never stopped is an `error`.

#### The mailbox needs a token, and how it gets one

A GitHub runner takes no inbound connection, so legs cannot reach each other directly. Every runner can reach the
GitHub API. An issue used as a mailbox is fast enough: about 1 to 3 seconds a hop, and an added device takes about
25 hops. (`card_coordinator.py` lists the other options measured, and why each was rejected.)

Writing to an issue needs a token with that right. There were two ways:

| | job permission `issues: write` | a named secret (chosen) |
|---|---|---|
| New secret | None: the workflow's own token. | `HARNESS_RENDEZVOUS_TOKEN`: a fine-grained token, Issues read and write, on the consumer's repository only. |
| Callers | A called workflow cannot hold more than its caller grants. Every caller would have to grant `issues: write`, including the server's, agent's and edge's, which never run a scene. | Nothing changes for a caller that never runs a scene across runners. |
| Where the right sits | In every job's token, including the jobs that run the consumer's own build and suites. | Only in the steps that use it: opening the mailbox, the leg's run step, closing the mailbox. |
| Cost | Wider rights, everywhere. | A person creates the token and rotates it. |

Without the secret, a scene across runners ends `unimplemented`, naming the secret. The issue route keeps its
limits: the token's hourly API budget, an API outage, and one closed issue per run.

A caller passes it like the other secrets:

```yaml
    secrets:
      HARNESS_RENDEZVOUS_TOKEN: ${{ secrets.HARNESS_RENDEZVOUS_TOKEN }}
```

## Clips

`capture: clips` asks for one clip per device. The host records; the engine decides the rest.

The host registers a `record` part:

```python
def record(device: str, screen, path: str):
    ...                       # start recording this device's screen to `path`
    return recording          # recording.stop() -> True once the file is written
```

The engine:

- starts every clip before the first step, after display names and media;
- stops it after the last step, or at the time left on the mesh clock, whichever comes first. A clip never outlives
  the mesh;
- caps each clip at 500 MB. A larger clip is an `error`, and the file is deleted rather than uploaded;
- writes `clips/manifest.json`: per device the file, sha256, bytes, duration, display name, and what stopped it.
  The duration comes from `ffprobe` when that program is on the runner, and from the engine's own clock otherwise.
  The manifest says which.

A device with no recorder is `unimplemented`, by name. A recorder that fails to start, fails to stop, declines, or
writes nothing is an `error`. Clips are uploaded as `harness-clips-<leg>`, apart from the stills.

## The cut list and the contact sheet

Every capture leaves two things in the leg's capture directory:

- **The cut list**, `cuts.json` and `cuts.csv`: every named moment with its offset in seconds. Moments are beat
  starts and ends, stills, each step's end, and clip starts and stops, all on one clock. An editor can import the
  CSV.
- **The contact sheet**, `contact.html`: every still as a tile (name, device, step, display name, caption, or why it
  is missing), the clips, and the cut list. It is self-contained like the A/B page.

`ciris-harness capture sheet --dir <capture dir>` makes them for any capture directory. Editing is not the
harness's job.

## What `marketing` takes, and what it would still need

`capture: marketing` is a scene with its stills, its clips, the cut list and the contact sheet. The harness side is
built. What the footage still needs is on the consumer's side:

- the app applying a display name in test mode (the `display_name` part);
- the app reading `CIRIS_VARIANT_*`, and switches for ground and locale;
- the ring un-muted, and keyframes in the app at scene cuts;
- the recorders themselves (`adb screenrecord`, `simctl io recordVideo`, a desktop capture) behind `record`.

Titles, music and the edit are not the harness's job.

## What your host registers

All optional. A part that is missing makes what needs it `unimplemented`, by name.

```python
harness_ports.register(
    "CIRISClient",
    screen=...,                                  # as today
    still=lambda device, screen, path: bool,     # a still of a Screen without screenshot()
    record=lambda device, screen, path: rec,     # rec.stop() -> bool
    display_name=lambda device, screen, name: bool,
    platform=...,                                # as today
)
```

## Proven by tests, and proven only against fakes

The tests drive every rule above with fakes: a fake host, fake legs and subprocesses, fake recorders, a fake image
library, fake media fetches and a fake card planner. These parts have not run against a real app yet:

- the real `still`, `record` and `display_name` parts (CIRISClient's host adapter);
- an arm B client built from `HARNESS_CLIENT_TREE` on a runner;
- Pillow's figure on real screenshots (the fake answers the same calls Pillow does);
- the workflow's new steps on GitHub, including a scene across two real runners and the issue mailbox under a real
  token (the coordinator, worker and barrier are tested over an in-memory mailbox).

The scene planner has also run on CIRISClient's real cards: `scene plan` cut the two-phone example above into its
beats, and refused a misspelt act with the list of real ones.
