# Reference: commands and modules

Back to the [README](../README.md).

## Commands

    ciris-harness plan new_id --mode node                     # the card runner: plan, run, cover, chaos, dial, replay
    ciris-harness plan chat_with_person --mode agent          # a journey, from where the host's shell says it opens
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
    ciris-harness run chat_with_person --scroll-reach         # every screen visited, scrolled to its ends (below)
    ciris-harness churn attach --record mesh-all.json --readings seat.jsonl   # seat_peer_memory, reach: canonical
    ciris-harness server chat --binary B --work DIR            # one of CIRISServer's own scenarios (server.md)
    ciris-harness server list --binary B --work DIR            # the full list a server release is checked with
    ciris-harness server roll --binary OLD --roll-to NEW --work DIR   # nodes replaced one at a time, canonical first
    ciris-harness server peer up --binary B --work DIR         # one node kept running for a real phone or desktop
    ciris-harness server call_contract --binary B --work DIR   # what a node tells a client about a call (server.md)
    ciris-harness call-matrix --node-binary B --work DIR       # a consumer's own clients in a call, cell by cell
    ciris-harness smart-home ask --work W --agent-url U --username maya --password-env PW   # an AI assistant and a lamp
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
| `journey` | journeys: a task across cards from an owned app, the shell's presses, a seed, the counts by who takes each step ([Journeys](#journeys)) |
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
| `server` | CIRISServer's own scenarios ([server.md](server.md)): `cli`, `scenarios` and `ext/` (stages and scenarios), `topology`, `mesh` (the nodes), `fold_node` (a node started with an AI), `roll`, `list_run` (`list`), `peer`, `prod_churn` |
| `server.wire`, `server.flap`, `server.mediastream` | the forwarder between nodes that logs and impairs a link; the proxy that cuts one; the paced call media and its figures |
| `server.call_events` | a node's event stream (`GET /v1/calls/events`) read as it comes: `EventStream` |
| `server.gpa`, `server.gpa_synth`, `server.truth` | the passive-observer analysis, its synthetic traces and the ground-truth log ([server-gpa.md](server-gpa.md)); `gpa` and `gpa_synth` need the extra `ciris-harness[gpa]` |
| `fetch_retry` | `retry-on-fetch`: a build retried only when its output names a fetch failure, never on a compile error |
| `build` | the `build` job: the consumer's own build of a component, run, checked, hashed and handed to the mesh and platform jobs |
| `call_matrix` | `call-matrix` ([call-matrix.md](call-matrix.md)): two scratch nodes and a room, the consumer's command from the manifest's `call_matrix`, the spec file and the results file, the board, the record |
| `scroll_reach` | `run --scroll-reach` ([Scroll reach](#scroll-reach)): each screen a run or journey visits, scrolled to its ends; a tagged element no scroll brings on screen fails the run |
| `smart_home` | `smart-home` ([smart-home.md](smart-home.md)): Home Assistant in a container with a simulated lamp and thermometer; an AI assistant is asked to change it, and Home Assistant says whether it did |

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
| `locate` | `(device, screen, tag) -> [{x, y, w, h}]`: where the elements a still's mask names by test tag are drawn, in fractions of the still; a tag ending in `*` is a prefix | the elements' own `x`, `y`, `width` and `height` from `screen.tree()`, read as pixels of the still |
| `record` | `(device, screen, path) -> recording`, returning once the device is really recording; `recording.stop() -> bool`, `True` once the file is complete; `recording.notes`, optional, a list of strings carried into the manifest | that device's clip is `unimplemented` |
| `display_name` | `(device, screen, name) -> bool` | the name is `unimplemented` |
| `facts` | `(device, screen) -> {input name: str | bool}`: what is true of the device and not a choice of the person (`device.on_device`), under the cards' input names as `--answers` takes them. Asked once per device, after the app is up and before the plan; used as answers under every explicit one | nothing changes: the plan is made from the spec's answers and the defaults |
| `lifecycle` | an object with `background(device, screen) -> bool`, `foreground(device, screen) -> bool`, `process(device, screen) -> {"pid": int, "started": str}`, `log(device, screen, since_s) -> Iterable[str]`, `session(device, screen) -> bool` and `probe(device, screen) -> {name: bool}`. `since_s` is a wall-clock epoch (`time.time()` on the runner), read before the engine called `background` or `foreground`. A method no cycle's `expect` needs may be left out | every cycle of the run spec is `unimplemented` |
| `shell` | an object with `opening(has_agent) -> place` (where a signed-in app opens: a dict with at least `screen`), `hops(place, screen, has_agent, window) -> [tag, ...] or None` (the controls a person presses, in order, to reach `screen` from `place`; `[]` when already there, `None` when there is no way) and, optionally, `place(device, screen) -> place` (where the app stands now; without it the engine reads `Screen.screen()`). A `hops` that also takes `card=` (a keyword, `None` by default) answers for a card as well as its screen: the presses to the page the shell draws that card on, which may be another card's ([A dial asks the shell for the card](#a-dial-asks-the-shell-for-the-card)) | a journey whose `path:` has a `reach:` is an `error` that names the part; `plan` lists the `reach:` as not expanded. A dial opens a role's card with the `navigator`, as it does with a `hops` that takes no `card` |
| `seed` | an object with `make(seeds, run) -> seeded` and, optionally, `check(seeds) -> [problem, ...]`. `seeds` is the journey's `seed:` list; `run` is the leg's values (`node_url`, `test_url`, `work`, the host's own `vars`). `seeded` has `values` (name to text), `sessions` (host to `(url, owner session)`, kept in memory and never written) and, optionally, `shown` (`[{screen, tag, text}]`), `notes` and `down()` | a journey that seeds is `unimplemented`, by name |

`shell` and `seed` are a journey's (below); a dial asks the `shell` too, when it answers for a card.

### A dial asks the shell for the card

A role of a dial's conversation that is on a card and `needs` a set-up device (CIRISClient's approver, on CSD-094)
is a device of the ID, signed in, taken to that card. A shell may draw one card on another card's page (CIRISClient's
destinations shell draws CSD-094 on the page *Your devices* opens on), and the card's own `screen:` then names the
wrong page. So when the host's `shell.hops` takes `card=`, the dial asks it for the card, with the card's own screen,
from where a signed-in app opens (`shell.opening`) and with the approving device's `mode` and window, and plans its
answer: one `press` per tag, a step the person takes, marked `navigation` and counted so, filed under the card
`shell` and on that device. The card's next step, waited for by its own tags, is what says the person got there.

A host whose `hops` takes no `card`, or that has no `shell`, is asked nothing: the role opens the card's own
`screen:` in one `navigate` step, which the host's `navigator` walks, as before. An assertion's phases open their card
in a context (a circle) the shell is not asked about, and stay `navigate` steps either way. A host that opts in moves
every dial plan with such a role (the presses in place of one step), so a recorded dial run made before replays as a
plan that moved, and a still named by its step number (`after: 33`) should be named by its act.

`quiet` is the one part that cannot fail a still. If it raises, if its undo raises, or if it returns something
that cannot be undone, the still is taken all the same and the manifest records `quiet: "error"` with the text in
`quiet_why`.

## Journeys

A first run plans one card, or a wizard and the chain it hands off to, from an app that has just been installed. A
**journey** is a task across cards from an app that is already set up: the person opens the app, moves through its
shell to a screen, and uses two or three cards there. It is measured in the steps the person takes. CIRISClient asked
for it to measure its UX refactor (its `testing/gate/EXTRACTION.md`, section 12).

### The overlay

A journey is a destination with a `path:`. `needs`, `owned_by`, `seed` and `texts` may be given at the top of the
file, for every journey in it.

```yaml
needs: owned                                   # the app is signed in and stands where it opens
owned_by: {node: new_id, agent: new_id_with_agent}   # what a leg runs first to make it so (else the leg's target)
seed:
  - peer_contact: {name: "Sam Rivera"}         # made by the host's `seed` part before the first step
texts:
  draft: "Yes. See you at ten."
cards:
  CSD-091:
    auto: [load]
    not_drawn: {length_counter: counter-past-half-ceiling}   # a csd:code_gaps id of CSD-091
destinations:
  chat_with_person:
    path:
      - reach: Contacts                        # the shell's presses from where the app stands
      - card: CSD-005
        to: [{through: chat}]                  # walked from its start to each mark, in order
      - card: CSD-091
        to:
          - until: "populated and draft != blank"
          - through: send
          - {until: "populated and draft = blank", answers: {room: [{ops: true}]}}
    ends: "populated and draft = blank"        # over the last card, where the path ends
    ends_on: {tag: "chat_msg_*", text: "{draft}"}   # what the screen draws where the person lands
    holds:
      - {read: "GET /v1/chat/{room_id}/messages", auth: owner, pick: "messages[mine].body", is: "{draft}"}
    then:
      - says: "the other person's node lists it too"
        holds:
          - {read: "GET /v1/chat/{room_id}/messages", host: peer, auth: owner,
             pick: "messages[body={draft}].status", is: live}
```

| member | what it is |
|---|---|
| `path` | the journey in order. `reach: <Screen>` is the presses the host's `shell.hops` names from where the app stands, each a `press` the person takes, marked `navigation`; the last is checked by the screen the app is on. `card: <id>` is that card from its start to each of its `to:` marks: `through: <act>` (to the first step that takes it) or `until: <guard>` (the card's own grammar). A mark's `answers:` says what differs from the node's default answer and keeps the rest of it. |
| `needs` | `owned`: the run starts on an app that is signed in and stands where it opens (`shell.opening`). An app that stands anywhere else is an `error` before the seed, unless `--from-here`. |
| `owned_by` | the destination a leg runs first to make the app owned: a name, or one per build (`{node: ..., agent: ...}`). Without it, the leg's `target`. |
| `seed` | what the node holds before the first step. The host's `seed` part makes it and returns its values. |
| `ends` | a guard over the last card. A plan whose path ends where it does not hold is refused. |
| `ends_on` | a tag, or `{tag, text?, says?}`: what the screen draws where the person lands. A tag ending in `*` is any tag with that head. The run waits for it after the last step; not drawn in time is a `fail`. |
| `holds` | read from the node after the run, as a first run's are, and more: `{name}` in a route, a pick or a value is the run's value (a seed's, or a text the run typed); `name[k=v]` in a pick selects the item whose `k` is `v`; `host:` names any host the seed made (`peer`). |
| `then` | what follows the person's task: `do: {call: "<VERB> <route>", host?, body?}`, then its `holds`. Recorded apart (`then` in the record). A call that did not happen leaves its holds `unreadable`, never `fail`. |

Two members of a card's overlay entry serve every plan, a journey's or not:

- `not_drawn: {instance: <gap id>}` or `{instance: {gap, under: <ConfirmSheet>}}`: what the card's model draws and
  the code does not, by a `csd:code_gaps` entry of that card. The run does not ask the app for it, and each step says
  so (`other.not_asked`). A gap the card no longer declares is a plan error: the gap closed, so the line goes too.
- `blank_ok: {instance: [text, ...]}`: a write that may be sent with that text blank. The planner never sends a
  write with one of its texts blank, unless the act that sends it (or the Action that opens the sheet that sends it)
  is `enabled:` by a guard that names the text: then the card weighed it blank, and the guard decides.

A pick on a Choice whose options are drawn one per row of data, claimed by a keyed `was:` family
(`row_community_add_contact_$key`), carries the family: the driver takes the row that is drawn.

### Several overlay files

The manifest's `destinations` may be a file, a directory (every `*.yaml` in it) or a list of either. A destination's
name is one across the files: the same name in two files is refused, naming both. The files' members merge into one
overlay (`cards`, `node` and `wire` by key, `observe` rows joined), so a first run reads every file's; a journey
file's `needs`, `owned_by`, `seed` and `texts` are its own. When two files give a member differently
(`Overlay.conflicts`), each destination is planned, and each file's one-card destinations checked, with its own
file's members only. A journey is checked by planning it, not by the destinations check.

### A card explored in parts

A card may declare `csd:parts` (CSD5.md section 7.2): parts the card model explores apart, because nothing one part
holds is read or changed by another except through a declared crossing. The planner reads such a card as the one
model it is. The card model's own soundness check (`check_parts`) decides whether the parts may be walked apart: an
unsound split is a plan error with its first problem, and a card model without the parts functions (`parse_parts`,
`check_parts`, `part_elements`; `csd_engine.OPTIONAL`) refuses a split card by name and plans every other card as
before.

A journey walks such a card, to each mark, in the parts that mark needs (`CardGraph.parts_for`):

- the part of the act a `through:` goes through, of every name an `until:` reads (a def opened, `rooms.pair` is
  `rooms`'s), and of every answer and local the mark's `answers:` want;
- the parts of the overlay's `auto:` acts: while one is possible the person does nothing, so the whole card would
  take it;
- the part of a sheet the mark before left open: while it is open nothing else is pressed;
- then, until none is added, every part that changes a crossing one of those lists.

A name no part lists, or a guard the model cannot read, walks every part. A part not walked takes no step there and
is drawn as it stood: as the card opened (`at_entry`), or as an earlier mark left it. The path is the one the whole
card gives, step for step, with what each step draws: a shortest path never takes a step its goal does not need,
and nothing outside these parts can change what they read. The plan says which parts each mark walked:

    CSD-005 is explored in parts: path[1] to[0] walks contacts; holds groups as at entry (no step there; drawn as it stood)

and the plan's `parts` lists them (`card`, `leg`, `mark`, `walked`, `held`, `at_entry`); a plan through whole cards
has no `parts`. A first run, a dial, the exits check, `cover` and `chaos` walk a split card whole, as they did before
it was split; a search or an exploration over its bound fails by name.

### Plan and run

    ciris-harness plan chat_with_person --mode node            # from where the host's shell says the app opens
    ciris-harness run chat_with_person --test-url http://127.0.0.1:9091 --node-url http://127.0.0.1:4243 \
        --leg-values values.json --spec runs/ux_before_chat.yaml --capture clips --capture-dir capture

`--mode` is the build (`agent`: with an assistant). It reaches a card only when the card declares `mode` in its
context; `--window` (`wide`, or `compact` on a phone leg) reaches a card that declares `window`. `run`:

1. reads where the app stands (`shell.place`) until it is where it opens;
2. makes the seed (`seed.make`), and signs in to the node as its owner when the seed gave no `node` session;
3. plans from there, and waits for what the seed says the opening screen draws (`shown`);
4. applies the run spec's `display_name` for its device, through the host's `display_name` part, as a first run
   does: once, before the camera and the clip start. `--no-display-name` leaves it out;
5. films and drives the steps, each navigation press checked by the screen it reaches;
6. waits for `ends_on`, holds `pace.end_s`, stops the clip, reads the `holds`, then the `then`.

### On a leg

A run spec whose device names a journey runs it on every leg of that device:

```yaml
harness_run: 1
run: ux_before_chat
devices:
  app: {destination: chat_with_person}
pace: {step_s: 1.0}
stills:
  - {name: chat_open, device: app, after: CSD-091.room}    # after an act or an answer: the same moment in any plan
```

The leg runs the first run to `owned_by` (its own record, `first_run-<platform>.json`, not filmed and not counted),
then the journey with the leg's capture (`journey-<platform>.json`). The leg writes its values to
`<work>/journey-values.json` for the seed. The journey's row on the board is its record's verdict. A suite after it
may name `{capture}` and `{capture_dir}`.

A device's `display_name` is the journey's to apply. The leg tells the first run not to (`--no-display-name`), so
the name is applied once, when the app is owned, and after everything the first run types. The leg also tells the
journey which of the spec's devices its app is (`--device`), so each leg applies its own device's name; a leg that
is none of the spec's devices applies none.

### The record

| member | what it holds |
|---|---|
| `plan` | the trace, with `journey`, `place` (where it started), `has_agent`, `window`, `not_asked`, `unexpanded`, and `counts`; `parts` when a card was walked in parts ([A card explored in parts](#a-card-explored-in-parts)) |
| `counts` | `steps`; `person`, the steps the person takes; `navigation`, of them the shell's presses; `app`, its own acts; `node`, its answers |
| `steps` | each driven step: `n`, `card`, `kind`, `by` (`person`, `app`, `node`), `navigation` when it was one, `label`, `seconds` |
| `start` | `place`, `opening`, `at_opening`, `has_agent`, `window`, `needs` |
| `seed` | `seeds`, `status`, `values`, `notes` (never a session) |
| `display_names` | with a run spec: per device `display_name`, `status` and `why`. This run's device is `pass`, or `error` with the part's words, or `unimplemented` when the host has no `display_name` part or the run was told `--no-display-name`. The run is not judged by it |
| `ends_on` | `tag`, `text`, `drawn`, `last` |
| `timing` | `steps_s` (the steps' own seconds), `wall_s`, `pace_held_s`, `opening_hold_s`, `end_hold_s` |
| `holds`, `then` | each read: `result`, `why`, `host`, `got` |

Every plan, not only a journey's, says who takes each step: `by` on each planned step, on each driven row and on
each step of the cut list (`cuts.json`, and the `by` and `navigation` columns of `cuts.csv`), and `counts` on the
plan. CSD/5 has no member that says an act is the app's own, so it is the overlay's `auto:` and `poll:` lists that
say it. `ciris-harness plan` prints `you`, `app` or `node` on each line, and a journey's plan ends with its counts.
`replay` compares a record cut before these members without them.

### What a journey does not do yet

It does not arm the case proxy (every answer is the real node's, as in a dial), run cycles, or replay. Resolve
counts a paced journey's holds from its cards without the shell's presses, because it imports no host part.

## Scroll reach

    ciris-harness run chat_with_person --test-url http://127.0.0.1:9091 --node-url ... --scroll-reach
    ciris-harness run new_id --test-url ... --scroll-reach --scroll-reach-exempt '^menu_'

A step presses what its card names, so a control nobody presses is never asked to be reachable. With
`--scroll-reach`, a first run or a journey also sweeps every screen it visits: the screen it starts on, the screen
after each step that draws a tag not yet judged there (at most four sweeps a screen), and the screen it ends on. A
sweep reads the tree, scrolls down until the Screen's `scroll_to` raises (the end, or nothing to scroll), up to the
top, and back to about where it began, reading the tree after every move. A Screen that also answers
`scrollables()` (its drivable containers by name) is swept once per container, each move naming it.

An element is reached when a read has it on screen: its `visible` member, else a width and a height above zero. One
never reached fails the run, naming the screen, the step and the tags, unless every read put its top strictly inside
the span of what was on screen (`no_area`: a zero-size marker inside the window) or its tag matches a
`--scroll-reach-exempt` regex (a closed drawer composed off screen). A Screen whose elements carry neither is an
`error`. The record's `scroll_reach` holds the verdict, the screens and each sweep that found something.

The window is the leg's: run it on the compact leg to judge a phone's fold. It does not see rows a lazy list never
composed, a control covered by an overlay, horizontal reach, or an element clipped by a container that does not
scroll while something below it is still on screen (counted `no_area`). It came from CIRISClient 0.6.15, where a
contact request under the add card could not be scrolled to on Android.

## Local iteration against your own build

    ciris-harness install --work /tmp/h --server-bin target/debug/ciris-server     # recorded as `local`
    ciris-harness mesh --kind mesh --work /tmp/h --records /tmp/h/records \
        --chunk '{"mode": "suite", "spec": "harness/runs/native.yaml", "target": "add_device_away", "suite": "native"}'
    ciris-harness verdict --merge /tmp/h/records

`mesh` reads the `local` binary that `install` recorded in `<work>/installed.json` (or `HARNESS_SERVER_BIN`).
`suite` (or `HARNESS_SUITE`) runs one mesh suite and the suites it `needs`, so one scenario does not also run a roll.

### Names a local run types

On macOS a node keeps the owner's wrapper key in the login keychain, named after the owner's label
(`<label>_blob_ecies_wrapper`). The node's own `--key-id` does not change it: that names the node's key, not the
owner's. Two local runs that type one label share one keychain item, and a node built from another executable stops
at the keychain's prompt for an item it did not make. So, off CI (neither `CI` nor `GITHUB_ACTIONS` is true):

- `ciris-harness run <destination>` on a live app types the owner's `label` and `name` as `gate-<8 hex>`, minted for
  the run, wherever the command line and the run spec do not give them. The record keeps the value, so `replay`
  types it again. `--text label=<yours> --text name=<yours>` chooses it. A plan (`plan`, `run --dry`) keeps the
  default `gate`, so it reads the same everywhere.
- `scene run` and `dial run` take `--run` as `scene-<8 hex>` / `dial-<8 hex>` when it is not given, so each device's
  name and owner label (`qa-<run>-<platform>-<device>`) is the run's own. With workers on other processes (`scene run
  --remote`, `dial run --rendezvous`) the default stays `scene` / `dial`, the id the workers were started with; give
  both the same unique `--run` there.

On CI nothing changes: a runner's keychain is new each time. Each minted name leaves one login-keychain item behind,
and the engine does not remove it.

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

## The verdict

`ciris-harness verdict` merges every job's record into one record and one of the four statuses: the worst of its
rows, in the order `error`, `fail`, `unimplemented`, `pass`. A row is a record that came back, or one of the rows
below, which the verdict adds itself from what the workflow tells it: each job's result (`--job-result`) and what
`resolve` planned (`--planned`). A row that names something that did not run, or did not report, is an `error`.

| row | when | it says |
|---|---|---|
| `(job <name>)` | the job ended anything but `success` or `skipped`, and no record of its own is red | "the build job ended abandoned and left no record saying why" |
| `(job <name>)` | `resolve` planned the job, it was skipped, and every job it needs ended as it should | "resolve planned the platform job and it was skipped, with every job it needs done" |
| `(platform legs)` | the platform job was skipped, and legs `resolve` planned have no record | "no platform leg ran: 3 skipped (linux, windows, ios), after the build job ended abandoned" |
| `(leg <name>)` | the platform job ran, and a leg `resolve` planned has no record | "resolve planned the leg android-b and no record of it came back" |
| `(lane <n>)` | a planned lane of a suite run has no record | "resolve planned lane 2 of 2 and no record of it came back" |
| `(cases <suite>)` | always, for a suite with `cases`: `pass` when each case was reported once by its own lane, `error` naming each that was not, `unimplemented` for a skipped one | see [mesh-job.md](mesh-job.md#lanes-a-suite-run-that-starts-no-node) |
| `(chunk <name>)`, `(joint <name>)`, `(ab comparison)` | a planned node chunk, joint check or A/B comparison has no record | see [cross-runner.md](cross-runner.md) and [capture-and-ab.md](capture-and-ab.md#the-verdict) |

**Only `success` and `skipped` are a job that ended as it should.** The verdict lists those two, and not the
results that are red, so a result it has not heard of is never a pass. `abandoned` is one: a job that never got a
runner ended so in CIRISAgent run 51049503369, and on 0.14.3 that run read `pass`.

**The legs a run asked for are the ones `resolve` planned.** The `platforms` input narrows them: `platforms: linux`
plans one leg and the run is judged on that one. `platforms: none`, or a spec or components that need no leg, plans
none and is asked for none. A planned leg that did not run is never a pass. Asked for and not run is `error`, the
status of a run that broke: not `fail`, because the product was never asked, and not `unimplemented`, because the
engine could have run it.

**One skip adds no row:** a mesh, suite or platform job after a build whose own record is red. That record says
why, the run's verdict is the build's (`fail` for a build that did not compile), and the jobs that waited for it
are not listed. A build that left no red record (a lost runner, a build that never got one) explains nothing, so
the verdict names the build job and the legs.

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
    uses: CIRISAI/CIRISHarness/.github/workflows/harness.yml@v0.14.5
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
