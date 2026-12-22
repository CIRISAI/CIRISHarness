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
| `clips` | One video per device, from the first step to the last, each checked by a probe. A run is paced for it when its spec says so. | Modes `run` and `scene`, on platform legs. |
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

A run spec's `cycles` add two moments each, `<cycle>_before` and `<cycle>_after`: the app before it is sent to the
background and after it returned. They are taken through the same camera, so they have frames and a noise floor,
and they are in the manifest and the comparison like any still. A spec with `cycles` and no `stills` can be captured
with `stills`. See [platform-legs.md](platform-legs.md#cycles-an-app-sent-to-the-background-and-brought-back).

### Frames and the noise floor

A screen that is not still makes two pictures of the same thing differ: a caret blinks, an animation runs. So
each still is taken in two frames, 0.4 seconds apart. The first frame is the still. The second is kept beside it
as `<moment>/<device>.frame2.png`. The share of pixels by which the second frame differs from the first is the
still's **noise floor**: what moved on that screen with nothing changed.

```yaml
stills_floor: {frames: 2, interval_s: 0.4, minimum: 0.0025}     # the default
```

- `frames` is 1 to 4. `frames: 1` takes one frame, as before, and measures no floor.
- `interval_s` is 0 to 2 seconds. Each still holds the run for `(frames - 1) x interval_s`.
- With three or four frames, the floor is the largest difference between the still and any later frame.
- `minimum` is a share of pixels, from 0 up to but not including 1, and the default is 0.0025 (0.25%). It is the
  least floor `ab compare` reads a difference against (below). A settled screen's floor is 0, and against a floor
  of 0 one changed digit is "beyond noise". The default comes from CIRISClient's A/A pairs on Linux and Android
  (CIRISHarness#83). With the data masked, the differences left were a few pixels. Unmasked data was 0.03 to 0.39%
  of a moment. `minimum: 0` reads as before. The manifest states it (`floor_minimum`, and `floor_minimum_from`:
  `spec` or `default`).
- A later frame that cannot be taken leaves the still as it is. The floor is then `null`, and `floor_why` names
  the frame and the reason. The later frames are kept all together or not at all.

The manifest's entry for a still gains:

| member | value |
|---|---|
| `frames` | the later frames, each `{path, sha256}`; `[]` when there are none |
| `floor` | the share of pixels, 0 to 1, or `null` |
| `floor_why` | why the floor is `null`, else `""` |
| `mask` | the still's masks as rectangles: the spec's rectangles, and each element a mask by tag found (with its `tag`) |
| `mask_tags` | for each mask by tag: `tag`, `why`, `how` (`host`, `tree`, `error`), `found`, `why_none`; absent when the still names no tag |
| `quiet`, `quiet_why` | what the host's `quiet` part did (below) |

When every frame has the still's sha256 the floor is 0 and needs no image library. When they differ, the figure
needs Pillow. The leg does not install it, so on a leg a still whose frames differ has `floor: null` in the
manifest, and `floor_why` says so. `ab compare` and `capture sheet` compute the floor again from the frames, where
Pillow is.

**What the floor does not catch.** Two frames 0.4 seconds apart catch a blinking caret and a running animation.
They do not catch:

- a slow fade or a slow scroll, which moves too little in 0.4 seconds;
- a caret whose blink falls outside the two frames. A caret that changes every half second changes between two
  frames 0.4 seconds apart about four times in five. `frames: 3` spans a whole blink and always sees it;
- a difference in data: a clock, a generated name, a list in another order. That does not move within one arm. It
  differs between the arms every time and reads as a change. Use a mask for it, or an A/A run to see it.

### Settling before the frames

A step returns when it has run, and the screen may still be moving. CIRISClient's `done` still, after the app's
own act that leaves the start-up screen, caught it at "Ready" in one arm and "Verifying token" in the other, and
the second frame was already the next screen (a floor of 1.0). So before a still's frames the camera reads the
screen until two reads a short interval apart are the same file, or until a bound, and then takes the still:

```yaml
stills_settle: {interval_s: 0.25, within_s: 3}     # the default; within_s: 0 does not wait
```

The manifest's entry gains `settle`: `settled` (`true`, `false` at the bound, `null` when not asked or a read was
not taken), `waited_s`, `reads` and `why`. A still is taken either way. One whose screen had not settled says so in
`floor_why`: its floor measures a screen in motion, not noise. `ab compare` lists such arms in the moment's
`unsettled`, and the page says it beside the figure. The reads are compared by their bytes, so a screen with a
blinking caret does not settle until the bound unless the host's `quiet` part hides the caret.

### A phone's status bar

A phone's status bar draws a clock and icons, which differ whenever two arms are not in the same minute
(CIRISClient's Android `done`, 0.015% of pixels: the clock alone). On a device whose platform is `android` or `ios`
(the run spec's `platform`, else `HARNESS_PLATFORM` on a leg) each still gets a mask over the top of the image:
3.5% of its height on Android (measured on CIRISClient's emulator stills), 7% on iOS (not measured; a simulator's
status bar with a notch or an island is about 54 to 59 pt of 852).

```yaml
stills_status_bar: masked     # the default; host: the host's demo mode, none: compared as drawn
```

`host` says the host puts the status bar in demo mode itself, in its `quiet` part: on Android `settings put global
sysui_demo_allowed 1` and the `com.android.systemui.demo` broadcasts (`clock -e hhmm 1200`, `notifications -e
visible false`), on an iOS simulator `simctl status_bar <device> override --time 12:00`. The engine then masks
nothing; it does not run those commands, and does not check that they ran. The manifest says which, per still
(`status_bar`: `masked`, `host`, `none` or `no status bar`) and for the run.

### Masks

A still may name rectangles to leave out of every pixel figure, the noise floor and the A/B difference alike:

```yaml
stills:
  - name: you_step
    device: app
    after: 3
    mask:
      - {x: 0.08, y: 0.31, w: 0.84, h: 0.06, why: "the name field: its caret blinks"}
      - {x: 0, y: 0, w: 1, h: 0.04, why: "the status bar's clock"}
```

`x`, `y`, `w` and `h` are fractions of the image, from 0 to 1, measured from the top left. A figure is then the
share of the pixels outside the masks. A pixel a mask touches is masked. Resolve refuses, by name:

- a `mask` that is not a list, or has more than 8 rectangles;
- a rectangle with an unknown member, or a `x`, `y`, `w` or `h` that is not a number from 0 to 1;
- a rectangle with no area (`w` or `h` of 0), or one that reaches past the image (`x + w` or `y + h` over 1);
- a rectangle with no `why`, or a `why` longer than one line of 200 characters.

The masks are in the manifest, in the comparison record, and on both pages: drawn over the still and listed with
their reasons, so a reader knows what was not compared. Masks that cover the whole still leave no figure, and the
record says so.

**A mask by test tag.** Data that differs by design, a key id each run mints or a message's timestamp, moves with the
layout, so a fixed rectangle is fragile. A mask may name the element instead:

```yaml
    mask:
      - {tag: "message_time_*", why: "each message's timestamp"}   # a prefix: every message's
      - {tag: key_id, why: "the key id this run minted"}
```

The tag is resolved on each still, after its first frame and before the later ones. With a host `locate` part,
`(device, screen, tag) -> [{x, y, w, h}]` in fractions of the still, the host places it. Without one, every element
of `Screen.tree()` with that tag (or prefix) that carries `x`, `y`, `width` and `height` is masked, read as pixels of
the still (the PNG's own size). If the tree's coordinates are not the still's pixels (a scaled window), register
`locate`. Each element found becomes one rectangle in the manifest's `mask`, carrying its `tag`, so the floor, the
comparison and the page treat it as any other. The manifest's `mask_tags` says for each tag how it was resolved
(`host`, `tree`, `error`), how many it found, and why none. A tag that finds nothing masks nothing and does not cost
the still. One still's tags resolve to at most 64 rectangles.

**Seeded data.** The other way to keep data from differing is for the host to give it fixed values in test mode: a
clock, key ids from the seed. That is the host's work. The run spec declares what it seeds, and the manifest and the
page carry it, so a reader can tell a seeded run from one whose data differs every run. The engine does not check
the claim.

```yaml
data_seeded: [clock, key_ids]
```

### The host's `quiet` part

A host may register `quiet`, to make the app hold still while it is photographed:

```python
def quiet(device: str, screen):
    ...                       # in test mode: freeze animations, hide the caret
    return restore            # a callable or a context manager, called after the frames; or None
```

The camera calls it before a still's frames and undoes it after the last one. A quiet hook never costs a still:

| `quiet` in the manifest | when |
|---|---|
| `absent` | the host registers no `quiet` part. Nothing happens. |
| `applied` | the part ran and was undone. |
| `error` | the part raised, its undo raised, or it returned something that cannot be undone. `quiet_why` has the text. The still is taken all the same. |
| `not called` | the device is not driven by this process. |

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
- an arm B that resolves to arm A (the same client and no variant), unless it is asked for as `ab: aa` (below);
- a variant that is not `CIRIS_VARIANT_<NAME>=<value>`, a name given twice, or more than 16;

The cap is on how long one mesh is held: 20 minutes by default, at most 60. Each arm's legs are held to it like any
other leg, and nothing is halved. Five platform legs already hold their nodes side by side; an arm is more legs. What
doubles is the cost, so the resolve summary states it: both arms' clients, the seed, and the total mesh-minutes
(minutes x 2 arms x legs).

### A/A: the same client twice

`ab: aa` runs arm A's client in both arms, with no variant. Nothing differs between the arms except the two runs,
so every difference in the comparison is noise between runs: timing, data that is drawn fresh, runner variance.
The noise floor measures one arm against itself 0.4 seconds later. An A/A run measures one run against another.

- The plan, the comparison record (`"aa": true`) and the page ("A/A comparison") are labelled.
- `ab: aa` as an input over a spec that names a variant runs that spec as A/A. The spec's variant is set aside,
  and the resolve summary and the plan (`variant_set_aside`) say which.
- `aa` with a variant beside it (the `ab_variant` input, or `ab: {client: aa, variant: ...}` in the spec) is
  refused by name.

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
  answered differently before the plan was made;
- each arm's cycles, when the spec has any (`arms.<arm>.cycles`): the status, why, and the seconds to the
  background line, to the foreground line and until the probes answered. The page has them in one table. The
  timings are shown, not judged against each other.

Per moment it gives:

- both stills' sha256;
- whether they differ;
- the share of pixels that differ, when Pillow can be imported. Otherwise the figure is `null` and the record says
  why. The workflow installs Pillow in that step with `--require-hashes` from a requirements file in the package
  (`pillow-requirements.txt`: the wheels for CPython 3.12 on the Linux runner), and the package never depends on
  it. If that install fails, the figures are null and the record says why. Stills of different sizes
  have no figure, and say so.
- a still missing from an arm: which arm, and the manifest's reason.
- each arm's noise floor (`a.floor`, `b.floor`), computed here from the arm's frames;
- `floor`: the larger of the two arms' floors, or `null` when either is unknown. `floor_why` names the arm and
  the reason;
- `beyond_noise`: `true` when `pixel_diff` is more than 1.5 times `floor` and more than the minimum floor, `false`
  when it is not, `null` when `pixel_diff` is unknown or `floor` is unknown and `pixel_diff` is above the minimum.
  When no compared pixel differs it is `false`, with or without a floor, and so it is at or under the minimum. The
  margin and the rule are in the record's `noise` member;
- `minimum` and `floor_used`: the platform's minimum floor, and which bar decided, `measured` (1.5 times `floor`)
  or `minimum`. The page says which. The platform's `noise` has the minimum (the larger of the two arms' manifests'
  `floor_minimum`, the default when neither states one), where it came from, and what each arm declared in
  `data_seeded`;
- `mask`: the moment's masks. Every figure above leaves them out.

A capture taken before there were frames has no second frame. Its moments compare as they did, with
`floor: null`, `floor_why: "arm a: no second frame; arm b: no second frame"` and `beyond_noise: null`.

`beyond_noise` is a reading aid, not a verdict. It never changes the run's verdict, and it has the floor's
limits: `true` can still be a difference in data, and `false` can hide a change smaller than the noise beside it.

### The verdict

- The verdict is the worse of the two arms.
- A failed arm does not hide the other. Both are in the record and on the page.
- An arm with no record, or no stills manifest when stills were asked for, is an `error`, by name.
- Two arms that look different is never a failure. Telling them apart is the point.
- Every leg resolve planned is accounted for by name. If `android-b` leaves no record (a lost runner), the verdict
  has an `error` row for that leg, even when `android-a` left a red one. A planned A/B run with no comparison record
  is an `error` too. Legs skipped after a failed build are not asked for: the build's own red record already says
  why. Legs skipped for any other reason are named in one `error` row
  ([reference.md](reference.md#the-verdict)).

A sample, trimmed:

```json
{
 "command": "ab", "verdict": "fail", "ok": false,
 "failure": "android: arm b: fail (first run new_id: exit 1: step 3: the app drew no input_setup_you_name)",
 "plan": {"seed": "1834", "minutes_per_arm": 25, "mesh_minutes": 150,
          "arms": {"a": {"client": {"spec": "pin", "version": "0.6.9"}, "variant": {}},
                   "b": {"client": {"spec": "sha:3f2a9c1", "version": "3f2a9c1e0b7d"},
                         "variant": {"CIRIS_VARIANT_ONBOARDING": "refactor"}}}},
 "aa": false,
 "pixel_diff": {"library": "Pillow 13.0.0", "why": ""},
 "noise": {"margin": 1.5, "rule": "beyond_noise is true when pixel_diff is more than 1.5 times the floor ..."},
 "platforms": {"android": {
   "verdict": "fail", "problems": [],
   "arms": {"a": {"verdict": "pass", "destination": {"name": "new_id", "reached": true, "steps": 28, "seconds": 41.7}},
            "b": {"verdict": "fail", "destination": {"name": "new_id", "reached": false, "steps": 2, "seconds": 3.1}}},
   "plan": {"same": true, "a_steps": 28, "b_steps": 28, "diff": []},
   "moments": [
    {"name": "you_step", "device": "app", "differ": true, "pixel_diff": 0.183,
     "floor": 0.002, "floor_why": "", "beyond_noise": true,
     "mask": [{"x": 0.08, "y": 0.31, "w": 0.84, "h": 0.06, "why": "the name field: its caret blinks"}],
     "a": {"sha256": "6401fc…", "status": "pass", "frames": 2, "floor": 0.002, "floor_why": "", "quiet": "absent"},
     "b": {"sha256": "9be20a…", "status": "pass", "frames": 2, "floor": 0.0, "floor_why": "", "quiet": "absent"}},
    {"name": "done", "device": "app", "differ": null, "pixel_diff": null, "beyond_noise": null,
     "floor": null, "floor_why": "arm b: the still is missing", "mask": [],
     "why": "missing in arm b: b: error (step 28 never ran on device app)",
     "a": {"sha256": "5eb794…", "status": "pass", "frames": 2, "floor": 0.0, "floor_why": ""},
     "b": {"sha256": null, "status": "error", "frames": 0, "floor": null, "floor_why": "the still is missing"}}]}}
}
```

### The page

`index.html` is one file. It has no external assets: the stills are embedded, up to 40 MB, and linked beside it
past that (the page says so). Each moment shows arm A and arm B side by side, with its caption, both hashes and
each arm's own noise floor. Its heading says one of:

- "identical";
- "differs: 18.30% of pixels (noise floor 0.20%)", a difference beyond the noise;
- "4.43% of pixels, within the noise floor (4.60%)";
- "differs: 4.43% of pixels (noise floor unknown: ...)", when there is no floor to read it against;
- "the files differ, and no compared pixel does", when the only difference is under a mask or in the file's
  metadata;
- why a still is missing.

A moment's masks are drawn over both stills and listed with their reasons. A quiet hook that broke is named under
its still. The page states the rule and what the floor does not catch. The step summary counts the moments on each
side of the floor. The page reads on a phone and follows the reader's light or dark setting.

## Journeys

A journey ([reference.md](reference.md#journeys)) is a task across cards from an app that is already set up: find
a chat with a person and send a message, add someone to a group. Its run spec names it as the device's destination,
with no suite:

```yaml
harness_run: 1
run: ux_before_chat
devices:
  app: {destination: chat_with_person}
pace: {step_s: 1.0, end_s: 3.0}
stills:
  - {name: chat_open, device: app, after: CSD-091.room}
  - {name: sent, device: app}
```

The full example is [`examples/client/journey_chat.yaml`](../examples/client/journey_chat.yaml).

### What is filmed, and what is not

On a leg, the first run that makes the app owned (`owned_by`, else the leg's `target`) runs first, is not filmed and
is not counted: its record is `first_run-<platform>.json`. The journey's record is `journey-<platform>.json`, and the
clip, the stills and the cut list are the journey's. The clip opens on the screen the app opens on: the engine holds
one `pace.step_s` before the first step, and it waits for what the seed says that screen draws before it starts.

A device's `display_name` is applied by the journey, through the host's `display_name` part, before the camera and
the clip start, so the film shows it from its first frame. On a leg the first run before it does not apply it: the
name is applied once, when the app is owned, and nothing that first run types comes after it. The journey's record
says `pass`, or `error` with the part's words (`display_names`). Before 0.14.4 a journey only recorded the name,
`unimplemented`, and a filmed journey showed its owner as the first run's test label. Held by tests against fakes.

### The end of a film is the screen the person lands on

A plan's last step is often the app's own act or the node's answer, and a clip stopped there shows the screen before
the one the person ends on. CIRISClient's first-run clips all ended on the startup screen, while the app was still
opening People. So after the last step a filmed run, a journey's or a first run's:

1. waits for the destination's `ends_on:` to be drawn (a tag, or `{tag, text}`; a tag ending in `*` is any tag with
   that head). Not drawn in time is a `fail`, naming what was drawn. A journey with no `ends_on:` reads its `holds`
   first instead, so the clip runs until the node holds what the destination says;
2. holds `pace.end_s` seconds (0 to 30; the default is twice `step_s`), cut short at the mesh deadline;
3. takes the `end` stills, and stops the clip.

`pace.end_s` is a run's. In a scene it is refused: a scene ends on its last beat, held by `beat_s`. The record's
`ends_on` and `timing.end_hold_s` (a first run's `end_hold_s`) say what was waited for and how long was held.

### A still after an act

`after:` may name an act, `send` or `CSD-091.send`, instead of a step number: the still is taken after the first
step on that act. It may also name a read or a write, `CSD-091.room`: the still is taken after the node's first answer
to it, where the screen has drawn what was read. Two arms whose plans differ in length take it at the same moment,
where a numbered still would land on different ones. A step number still works, and `end` is still the device's last
step.

An act is taken after its first step: a press or a confirm, which does not settle, so the still is taken before the
node answers. To take the screen that shows the node's answer to an act, name the answer:

```yaml
stills:
  - {name: phone_match, device: b, after: {act: CSD-093.send, answered: true, answer: join}}
  - {name: owner_approved, device: a, after: {act: CSD-094.device_approve, answered: true}}
```

The still is taken after the first step, on its own device and after the first step on `act`, that is a node's
answer and that settles (the run checks the screen before it goes on). `answer:` narrows it to the answer of one
read or write: above, the phone's `join` (the number and words drawn), not the `send` write's own answer, which does
not settle. A scene whose plan has no such answer is refused by `scene plan` and by resolve, naming the answers that
do follow the act. An answer that never comes in a run is an `error` of the stills, naming the form.

### A/B of a journey

`ab compare` reads each arm's journey record in place of its first run, and gives per platform:

- each arm's `destination` with `counts` (`steps`, `person`, `navigation`, `app`, `node`), the driven steps'
  `seconds` (no pace in them), `wall_seconds`, `timing`, and `prelude`: the first run that made the app owned, its
  destination and whether it passed, never counted;
- `plan.counts` for both arms, `plan.difference` (arm B less arm A for each count), and `plan.says`, the difference in
  words: "Arm B: 2 fewer steps the person takes (3 against 5); 2 fewer of them navigation (0 against 2); 8 steps
  against 10 in all.";
- `plan.diff`, each line naming who takes the step and `(navigation)` for the shell's presses, so two plans of
  different lengths read side by side;
- the stills, as for a first run.

The page has a table per platform with both arms' steps, the person's, navigation, the app's, the node's and seconds,
the sentence above, the plan difference and the stills side by side. The step summary has the sentence per platform.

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

- **Pace.** `step_s` is held after each step the person takes, and never after a step the app takes by itself or
  an answer of the node ([Where a hold falls](#where-a-hold-falls)). `beat_s` is held after every beat. Each is at
  most 30 seconds, and holds stop at the mesh deadline. A beat's hold and a `wait` fall where the spec puts them:
  cut a beat after a step the person takes, not inside the app's own chain. A run that films can set `step_s` too
  ([Pacing a filmed run](#pacing-a-filmed-run)).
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

A scene whose beats drive two devices on two runners uses the mailbox and the barrier, as a dial across runners
does. It needs no secret: the mailbox is the run's own artifacts. The device of the first beat coordinates; each
other device's leg is a worker that takes its own stills and clip. All of it is in
[cross-runner.md](cross-runner.md).

## Clips

`capture: clips` asks for one clip per device. The host records; the engine decides the rest.

The host registers a `record` part:

```python
def record(device: str, screen, path: str):
    ...                       # start recording this device's screen to `path`
    return recording          # only once the device is really recording

class Recording:
    notes: list[str]          # optional: why it declined, that it began late
    def stop(self) -> bool:   # True once the file at `path` is complete
        ...
```

### The `record` contract

- **`record` returns once the device is recording.** The engine marks the clip's start when the part returns and
  drives the first step next. A part that returns when its recorder process has started, and not when frames are
  being written, films a run that has already begun. On a phone the gap is a second or more. Wait for the
  recorder's own sign: `adb shell pidof screenrecord` answering, `simctl io recordVideo` printing "Recording
  started".
- **`stop()` returns `True` once the file is complete.** Stop the recorder the way it expects (an interrupt, not a
  kill), wait for it to exit, and pull the file to `path` before returning. `False` means the recorder declined:
  the clip is an `error`.
- **`notes` is optional.** If the recording has a `notes` attribute that is a list of strings, the engine reads
  it after `stop()`. On a clip that is not a pass the notes follow the engine's own sentence in `why`: "the
  recorder declined (stop returned false); the recorder says: no ffmpeg on this runner". On every clip they are in
  the manifest's `notes`, so a recorder that began late can say so on a pass. At most 8 notes of 300 characters
  each are kept, and 600 characters of them in a `why`. A `notes` of any other shape is ignored and never costs
  the clip.

### What the engine does

- It starts every clip before the first step, after display names and media.
- It stops it after the last step and the screen the person lands on ([below](#the-end-of-a-film-is-the-screen-the-person-lands-on)),
  or at the time left on the mesh clock, whichever comes first. A clip never outlives the mesh.
- It caps each clip at 500 MB. A larger clip is an `error`, and the file is deleted rather than uploaded.
- It reads each clip with a probe and compares it with the window it timed (below).
- It writes `clips/manifest.json`.

A device with no recorder is `unimplemented`, by name. A recorder that fails to start, fails to stop, declines, or
writes nothing is an `error`. Clips are uploaded as `harness-clips-<leg>`, apart from the stills.

### A clip is verified

A file that exists is not footage. On the first real filming run the iOS clip was one frame, 0.07 seconds long,
for a 74 second recording, and the manifest said `pass`. So the engine reads each clip's own duration and frame
count and compares them with the **window**: the time between the clip's start and its stop on the engine's clock.

The probe is the first of these the runner has:

1. `ffprobe` on the `PATH`;
2. the `ffmpeg` named by the environment variable `HARNESS_FFMPEG`, for a host that installs a static binary;
3. `ffmpeg` on the `PATH`.

With `ffmpeg` the engine runs `ffmpeg -i <clip> -map 0:v -f null -` and reads the duration and the last `frame=`
count from what it prints. `HARNESS_FFMPEG` is the only variable read. The engine has no general way to name host
tools, so it does not read a consumer's own variable (CIRISClient's is `CIRIS_FFMPEG`): export
`HARNESS_FFMPEG="$CIRIS_FFMPEG"` in the leg's setup. A `HARNESS_FFMPEG` that names nothing runnable is said in the
manifest, not used and not dropped silently.

A clip the probe read is an `error` when:

- it has fewer than 5 frames; or
- its window is at least 10 seconds and the clip lasts less than 20% of it.

The `why` gives both numbers and the likely cause: "the clip has 1 frame(s) and lasts 0.07 s by its own timeline,
for a recording window of 74.06 s; fewer than 5 frames is not footage. Likely cause: the recording began late or
the screen stood still: a device recorder writes a frame only when the display changes". The file is kept, to be
looked at.

**A clip shorter than its window is normal.** A device recorder writes a frame only when the display changes, so
a screen that stands still at the end of a run adds nothing to the clip. That is why the line is as low as 20%, and
why a short window is not compared at all. The rule catches a clip that is nearly empty. It does not say a clip
that passes shows every step: watch it, or read the cut list against it.

A clip the probe could not read at all (no duration and no frames) is an `error` too, with the probe's own last
line. The usual cause is a recorder killed before it finished writing the file.

A clip is **not verified**, and keeps its status, when:

- the runner has no `ffprobe` and no `ffmpeg`;
- the probe could not be started, or did not finish in 120 seconds;
- the probe gave a duration and no frame count. The duration rule is still applied.

The manifest then says `verified: false` and why, and the leg's `clips` row says "1 of 1 clip(s), not verified (no
ffprobe or ffmpeg on this runner)". A verified leg's row says "1 of 1 clip(s), verified by ffmpeg".

The manifest, per clip:

| member | value |
|---|---|
| `file`, `sha256`, `bytes` | the clip |
| `window_s` | seconds from the clip's start to its stop, on the engine's clock |
| `clip_duration_s` | the clip's own duration from the probe, or `null` |
| `frames` | the clip's frame count from the probe, or `null` |
| `verified` | `true` when a probe read the clip's frames and the rule held; else `false` |
| `verified_by` | `ffprobe`, `ffmpeg`, or `null` with no probe |
| `verified_why` | why it is not verified, else `""` |
| `notes` | the recorder's notes, `[]` when it gave none |
| `duration_s`, `duration_from` | as before: the clip's own duration when a probe gave one (`ffprobe` or `ffmpeg`), else the window (`engine clock`) |
| `status`, `why`, `stopped_by`, `display_name`, `device` | as before |

### Pacing a filmed run

Mode `run` drives at machine speed. The first filming run drove 21 steps in 4.8 seconds, and its one correct clip
cannot be watched. **An unpaced filmed run is a record of the run, not footage.** To film something a person can
follow, give the run spec a pace:

```yaml
harness_run: 1
run: first_run_film
capture: clips
devices:
  app: {destination: new_id}
pace: {step_s: 1.5}            # seconds held after each step the person takes, 0 to 30
```

- The pace is the spec's. There is no workflow input for it.
- It is held only when the run films (`capture: clips`). A run that takes stills, or nothing, is not slowed, and
  its record says so: `pace: {held: false, why: ...}`.
- Holds stop at the mesh deadline, as a scene's do.
- `beat_s` is a scene's. In a `run:` or `dial:` spec it is refused by name.
- Resolve plans the run from your cards to count its holds. Only the steps that hold are counted. It refuses, by
  name, a paced run whose holds alone reach the mesh's minutes, or the 30 minutes a leg gives its first run. The
  count is the most over the two card modes (`node`, `agent`), because the leg's mode is its build's. It also
  refuses a paced run the cards cannot plan, because its holds cannot be counted.
- The resolve summary states the pace and the holds: "pace: 1 s held after each step the person takes; 15 of 28
  planned steps hold 15 s (none after the app's own steps or the node's answers)". Its record has
  `pace: {step_s, held, why, steps, held_steps, holds_s}`. For a filmed run with no pace it says the clip is a
  record, not footage.
- The run record has `pace: {step_s, held, why, holds, held_s}`.
- `end_s` (0 to 30 s, default twice `step_s`) is held on the screen the person lands on before the clip stops
  ([Journeys](#the-end-of-a-film-is-the-screen-the-person-lands-on)). Resolve's `pace` record has it.

A pace holds the screen after a step. It does not make a step itself slower: a transition the app draws in 200
milliseconds still takes 200 milliseconds.

#### Where a hold falls

`ciris-harness plan <target>` prints who takes each step: `you`, `app` or `node`. The record says it too: `by` on
each planned step, each driven row and each step of the cut list.

- **A hold follows a `you` step**: a press, a pick, a type. In a scene it also follows what the engine does in
  the person's place, such as a navigation or a read.
- **No hold follows an `app` step or a `node` step, and none falls between them.** The app runs that chain by
  itself, in real time, whatever the engine is doing. It is filmed at its real speed, which is what a viewer
  should see.

The reason is a failure, not a preference. With a hold after every step, the app finishes its own chain and leaves
the screen while the engine is still holding, and the engine then looks for a screen that is gone. The first paced
run on real apps failed its last step on all five platforms that way (below).

So a first run of 28 steps with `step_s: 1.0` holds about 15 seconds, not 28. To slow the app's own chain down
there is nothing to set: it is the app's.

#### The end of a chain the app can overtake

A pace is not the only thing that can make the engine late. A slow runner can.

Before a step the person takes, the engine requires the control to be drawn, and after the last step before the
person acts it checks the whole screen. The app waits for the person there, so neither check can be overtaken.
Before a step of the app's own or an answer of the node, the engine requires nothing: it passes over the chain and
checks the screen where the chain ends.

One such end can be overtaken: a chain whose last step is the app's own act that **leaves the screen**
(CIRISClient's `auto_open`, which opens the app once Apply's writes are done). The card's state after that act is
the screen as it was before it, and the app shows that screen only until it leaves by itself. So after such a step
the engine accepts either of two things:

- the screen the card draws. The engine was in time;
- a screen that draws none of what the card draws there, read twice running. The app had already left.

The second is written on the step in the run record: `"observed": "left"`, with `"screen"`, the screen the app is
on. The engine saw the act done. It did not see the state before it, and the record says so.

What the engine does not accept:

- a screen that still draws part of the card and not what the card says (a row that failed). That is a failure,
  as before;
- an empty tree, which is a screen between two screens;
- another screen in place of a step the **person** takes. Those checks are unchanged.

What the app left *to* is not checked on the screen. The destination's post-condition, read from the node next,
is what says the first run arrived.

## The cut list and the contact sheet

Every capture leaves two things in the leg's capture directory:

- **The cut list**, `cuts.json` and `cuts.csv`: every named moment with its offset in seconds. Moments are beat
  starts and ends, stills, each step's end, and clip starts and stops, all on one clock. An editor can import the
  CSV.
- **The contact sheet**, `contact.html`: every still as a tile (name, device, step, display name, caption, or why it
  is missing), the clips, and the cut list. A still taken in several frames says its noise floor, or why there is
  none. On a leg, frames that differ have none, because Pillow is not installed there; run `capture sheet` again
  where it is. A still's masks are drawn on it and listed, and a quiet hook that broke is named. The sheet is
  self-contained like the A/B page.

`ciris-harness capture sheet --dir <capture dir>` makes them for any capture directory. Editing is not the
harness's job.

## What `marketing` takes, and what it would still need

`capture: marketing` is a scene with its stills, its clips, the cut list and the contact sheet. The harness side is
built. What the footage still needs is on the consumer's side:

- the app applying a display name in test mode (the `display_name` part);
- the app reading `CIRIS_VARIANT_*`, and switches for ground and locale;
- the ring un-muted, and keyframes in the app at scene cuts;
- the recorders themselves (`adb screenrecord`, `simctl io recordVideo`, a desktop capture) behind `record`, kept
  to [the `record` contract](#the-record-contract).

Titles, music and the edit are not the harness's job.

## What your host registers

All optional. A part that is missing makes what needs it `unimplemented`, by name. The exception is `quiet`:
without it nothing happens, the stills are taken as they are, and the manifest says `quiet: "absent"`.

```python
harness_ports.register(
    "CIRISClient",
    screen=...,                                  # as today
    still=lambda device, screen, path: bool,     # a still of a Screen without screenshot()
    quiet=lambda device, screen: restore,        # hold the app still for a still's frames; restore() undoes it
    record=lambda device, screen, path: rec,     # returns once the device is recording; rec.stop() -> bool
    display_name=lambda device, screen, name: bool,
    lifecycle=...,                               # cycles: background, foreground, process, log, session, probe
    platform=...,                                # as today
)
```

`lifecycle` is not a capture part. It is what a run spec's `cycles` need, and it is specified in
[platform-legs.md](platform-legs.md#cycles-an-app-sent-to-the-background-and-brought-back).

`record` has a contract, in full under [Clips](#the-record-contract):

- it returns once the device is really recording, not when its recorder process has started;
- `rec.stop()` returns `True` once the file is complete;
- `rec.notes`, optional, is a list of strings the engine carries into the manifest.

To have clips verified on a runner without `ffprobe`, the host's setup puts an `ffmpeg` there and exports its path
as `HARNESS_FFMPEG`.

## Proven by tests, and proven only against fakes

The tests drive every rule above with fakes: a fake host, fake legs and subprocesses, fake recorders, a fake clip
probe, a fake image library, fake media fetches, a fake card planner, and a fake app that runs its own chain on a
clock the engine does not control.

**Filming has run on real apps once.** CIRISClient filmed its first run to `new_id` on five platforms at harness
v0.5.1 (`capture: clips`, mode `run`):
<https://github.com/CIRISAI/CIRISClient/actions/runs/49129619161>. What it showed:

- **Android:** a real clip of the run. It is correct and cannot be watched: 21 steps in 4.8 seconds.
- **Linux, Windows, macOS:** no clip. Each recorder declined because the runner had no `ffmpeg`, and the manifest
  did not carry that reason. The consumer has since installed one.
- **iOS:** a clip of one frame, 0.07 seconds, for a 74 second recording. The manifest said `pass`. The recorder
  returned before the simulator was recording. The consumer now waits for `simctl`'s "Recording started".

**The consumer's fixes held on a second run**, still at harness v0.5.1, the same day:
<https://github.com/CIRISAI/CIRISClient/actions/runs/49136763004>. All five legs passed and all five left a clip:

- **iOS:** 267 frames over 11.2 seconds, where the first run left one frame;
- **Android:** the clip now opens on the first screen, before anything is answered;
- **Linux, macOS, Windows:** an H.264 clip each, about 64 seconds and 320 frames, from a hash-pinned `ffmpeg` the
  consumer installs on a filming leg.

Neither of those runs was paced, so their clips are records of a run that is over in seconds.

**A paced run has run on real apps once, and every leg failed.** CIRISClient ran the same first run at harness
v0.8.0 with `pace: {step_s: 1.0}` on five platforms:
<https://github.com/CIRISAI/CIRISClient/actions/runs/49151365763>. What it showed:

- **The clips are footage.** Every leg left a clip of 41 to 94 seconds, and each was verified by `ffmpeg`. So
  the probe has now read device clips on real runners, and a paced clip is long enough to watch.
- **Every leg failed at its last step.** "step 28 on app (CSD-147 press auto_open): the card says `apply` is
  drawn here ...; the app drew: btn_contact_code_open, ... contacts_empty". The app was already on People. Steps
  16 to 28 of that plan are the app's own acts and the node's answers, and the engine held a second after each.
  The app finished the chain and left while the engine was still holding.
- **The unpaced run passes on the same five platforms** (the second run above), because the engine keeps up.

Two things were changed for it, and neither has run on a real app yet:

- the pace is held only after a step the person takes ([Where a hold falls](#where-a-hold-falls));
- the app's own act that leaves the screen is accepted when the app has already left
  ([The end of a chain the app can overtake](#the-end-of-a-chain-the-app-can-overtake)). The unpaced run was
  passing that check by being quick: on a runner slow enough to miss the last screen it would have failed the
  same way. No real run has failed that way unpaced; the tests show it with a fake app on its own clock.

Still not shown on a real runner:

- whether 5 frames and 20% sit in the right place. They are chosen from two runs, not measured across platforms;
- how a paced clip reads to a person. The clips of the paced run exist; nobody has said whether one second is
  the right hold;
- a recorder that sets `notes`. CIRISClient's recorders had notes on the first run; the engine did not read them
  then.

The probe's two sets of arguments were also run by hand once, on a Mac, with `ffmpeg` 9.0 and `ffprobe` 9.1, over
a test pattern `ffmpeg` generated, a two-frame clip and a file that is not a video. What they printed is kept in
the tests as text, beside two lines of `ffmpeg` output from a device's clip, and the parsers are tested on it. No
test runs `ffmpeg` or `ffprobe`.

These parts have not run against a real app at all:

- the real `display_name` and `quiet` parts (CIRISClient's host adapter). No host registers `quiet` yet;
- an arm B client built from `HARNESS_CLIENT_TREE` on a runner;
- the noise floor, the masks and `beyond_noise` on real screenshots. Every frame, floor and mask in the tests is a
  fake screen read by a fake image library that answers the calls Pillow does. One test runs the masked figure on
  Pillow itself, over two generated images, and is skipped where Pillow is not installed, which includes this
  repository's CI. The 0.4 second interval and the margin of 1.5 are chosen, not measured: no run has yet shown
  that a real caret or animation lands within them;
- an A/A run on real runners (`ab: aa` is tested in `resolve` and in the comparison, over fake legs);
- the issue mailbox under a real token;
- cycles ([platform-legs.md](platform-legs.md#cycles-an-app-sent-to-the-background-and-brought-back)). The
  `lifecycle` part, the hold, the resume, the row, the two stills and the A/B table have run against fakes only:
  a fake app behind the part, a fake clock and a fake first run. No host registers `lifecycle` yet. Whether 0.5
  seconds between reads suits a real `adb logcat`, and whether a real device's clock is close enough to the
  runner's for `since_s`, are not known.

**Journeys have been planned on real cards and run only against fakes here.** Planned on CIRISClient's cards and
shell (its `nav_map`, behind a `shell` part), the two journeys `chat_with_person` and `group_member_invited` give the
same steps, tags, settles and counts as the consumer's own `task_run.py` did, in both builds and both layouts (8, 9 and
10 steps for the chat; 10 and 11 for the group), and the first-run plans `new_id`, `new_id_with_agent` and
`not_claimed` are unchanged. Everything a journey does on a device has run only against fakes: the seed part, the
place the app stands, a navigation press checked by its screen, the wait for `ends_on`, the end hold, the `then:`
call, the leg that runs the first run unfilmed and the journey after it, and `ab compare` over two journey records.
None of these has run on a real app at this commit; the end hold after a first run has not either.

The pixel difference between two arms has run on real screenshots once: CIRISClient's first A/B run (Linux,
harness v0.5.1, Pillow 13.0.0). That run compared two arms that draw the same thing and reported 4.43% at one
moment, which is why the noise floor exists (CIRISHarness#28).

The scene planner has also run on CIRISClient's real cards: `scene plan` cut the two-phone example above into its
beats, and refused a misspelt act with the list of real ones.

**A scene has run on real apps, across two runners.** CIRISClient's `ux_before_add_device` (a Linux desktop to
`new_id`, then an Android phone to `add_device` of it), `capture: marketing`, `pace: {step_s: 1.0, beat_s: 2.0}`:
<https://github.com/CIRISAI/CIRISClient/actions/runs/49226253460>. The two runs before it, and what the mailbox and
the barrier did, are in [cross-runner.md](cross-runner.md#what-has-run-and-what-has-not). What it showed here:

- **Nine beats, every one `pass`**, 66 steps in 156 seconds, a `wait` beat among them.
- **A clip on each leg, verified by `ffmpeg`.** The coordinator's desktop: 156.0 s over a window of 156.1 s, 780
  frames. The worker's phone: 134.6 s over a window of 176.6 s, 403 frames. The worker's clip starts when the
  worker starts, so it opens on the phone waiting while the coordinator's device takes its own first steps.
- **Seven stills, each in two frames**: four on the coordinator's leg through the Screen's own `screenshot`, three
  on the worker's leg through the host's `still` part. The worker took only its own device's, after its own steps.
  Four stills had two identical frames (floor 0). Three differed, and the leg has no Pillow, so their floor is
  `null` in the manifest and says why.
- **A still `after:` a step is taken where that device then is.** At the `agree` step the desktop's number was
  below the fold of its window; the consumer moved that still to the step that scrolls to it. A beat's cut and a
  still do not scroll.
- **The worker's cut list is on the worker's clock.** It has the worker's own steps and no beats, and its times
  do not line up with the phone clip's own timeline, which is shorter than the window.

Not shown by that run: the noise floor or a mask in a comparison, `display_name`, media handed to a device, an A/B
of a scene, and how a paced scene reads to a person.
