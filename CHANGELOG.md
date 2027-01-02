# Changelog

Each release is a git tag `vX.Y.Z`. The version lives in `src/ciris_harness/__init__.py`, and the reusable
workflow's `HARNESS_VERSION` is held to it by a test. Callers pin a tag (`harness.yml@vX.Y.Z`).

## Unreleased

- **The run's mailbox reads the newest message, not the one with the highest id.** GitHub's artifact ids do not rise with
  time, so a key written more than once could be read as its first message until the run ended. Messages are ordered by
  when the service made them, then by the sender's own number. A call across runners stopped at its first member on
  another machine for this reason, though that member's node had the room in seven seconds.
- **The report shows how the room filled.** One column a person with the seconds it took to let them in, which is what
  grows first in a large room. A room that did not fill says whether the run's time was up or somebody did not arrive,
  and a pair without a direct link has its reason in plain words.
- **A call's report a person can read, with a picture of the mesh** ([docs/server.md](docs/server.md), "What a call looked
  like"). Who was linked to whom, directly or through another node, and what each link carried, as sentences, a picture
  whose lines are as thick as the traffic, and a table: `report.html`, `.svg`, `report.md` and `mesh.json`, from
  `call_scale` and its shapes and from `call_parts_merge --report`. Both measuring workflows put it in the run's summary.
- **`call_part`: one call measured on several machines and systems** (#117; [docs/server.md](docs/server.md), "A call
  measured on several machines"). One machine measures a call of about eight people honestly. `call_part` runs a share
  of the people on each machine (`HARNESS_PARTS=6,4,4`, `HARNESS_PART`), and the shares are one room and one call: the
  parts meet on the production mesh (`HARNESS_PARTS_REACH=canonical`) or on a meeting point of the run's own
  (`HARNESS_PARTS_BOOTSTRAP`), and talk through the run's mailbox. Part 0 holds the founder and plans each call's
  presses and media by the time of day. Linux, macOS and Windows: a node is stopped and its CPU time is read on each.
  `ciris-harness server call_parts_merge --records DIR` prints what `call_scale` prints over every part's records.
  `.github/workflows/call-parts.yml` runs it from `measure/call-parts.json`: a job per part on the runner it names
  (Linux x64, Linux ARM, Windows), the clips encoded once for all of them, a released server from the package index or
  a commit built once per system, and a merge.
- **`call_classroom` and `call_livestream`: two shapes of a call, each measured against its design target** (#117;
  [docs/server.md](docs/server.md)). A teacher sees fifty students; a hundred people watch one phone through one ordinary
  member of the room who passes it on. Each scenario runs a ladder of its shape up to the target or to what a call
  holds (`HARNESS_SCALE_MOST`, 16) and prints `TARGET`: how many students the teacher saw, how many viewers saw the
  phone. They judge nothing beyond the calls being held. A cell of `call_scale` can be a shape too:
  `class:<students>` and `live:<viewers>` beside `<people>:<profile>[:<senders>]`.
- **`call_scale` reads more of a call.** Each node's `call/numbers` (links, paths, what a node sent and received, the
  relay tree's counters), what each role cost (`by_role`), and the members who were never let in (`not_in`), with the
  call measured among the others. A join can say `video_people` (`HARNESS_SCALE_VIDEO_PEOPLE`), every pair can be linked
  by contact codes (`HARNESS_SCALE_CODES=all`), and a node's uplink can be a narrow line
  (`HARNESS_SCALE_UPLINK_KBIT`: every node, or `first:<kbit>` for the teacher or the phone alone), without which nobody
  on one machine ever has a reason to relay. A picture is checked against its sender's clip.
- **`.github/workflows/call-scale.yml`** builds a CIRISServer commit with the features named and runs what
  `measure/call-scale.json` says, one mesh per job, on a push to a `measure/**` branch.

## 0.15.0 (2026-12-28)

- **`ciris-harness smart-home`: a simulated home for an AI assistant** ([docs/smart-home.md](docs/smart-home.md)). Home
  Assistant in a container with one lamp and one thermometer; `ask` asks an assistant to turn the lamp on, dim it and
  turn it off, and how warm it is, and reads the outcome from Home Assistant, never from the assistant's words. Each ask
  starts where it is not yet true. `smart_home.Home` is what CIRISClient's film of the assistant stands on.

## 0.14.5 (2026-12-28)

- **A paced film of a with-AI first run is planned with the texts its leg types** (CIRISClient run 52377202096).
  `resolve` counts a paced run's holds from its plan, and planned `new_id_with_agent` with the default texts alone,
  so a `pace:` on a `model: mock:llm` run was refused before any leg started: "the trace types into ['model'], texts
  the model does not hold". It now plans with `with_ai.plan_texts`, as the legs and the gate job do. Node-only runs
  are counted as before.
- **A suite's output is on the job's log while it runs** (#75). A mesh or lane suite printed nothing until it ended, 26
  minutes on CIRISServer's full list. Each line now appears as the suite writes it, scrubbed like `log_tail`, behind
  `  | `, so nothing a suite prints is taken for a workflow command. After a minute with nothing said, a line says the
  suite is still running and for how long. The record and the last line are as before.
- **`call_matrix.requires_env`** (#76) names the variables the consumer's command needs. One that is not set stops the
  run before any node starts, where it used to read as every cell failing. An older engine refuses the member by name.
- **A token is sent to the host it is for, and not on to a redirect's** (#107): the card bundle's read of the GitHub
  API, the issue and artifact mailboxes, and the check of a provider's key. urllib copies a request's headers to any host
  it is redirected to. None of these is redirected today.
- **The gate job's record is scrubbed** of secret-named environment values, like every other job's (#107).
- **Two lines that left something out** (#106): the `agent` format counts the names past its bound, and a call matrix
  whose two nodes did not come up names what broke beside what failed.
- **A call socket's label is read once the socket is open** (#103, its first part), so a node that gives way at that
  moment is not hung up on by the harness and then failed for it.
- **More scenarios of the server** (#109): connect requests, leaving, contacts and blocking, Start over, flags, the
  accord, the registry. None is in the full list yet.
- **`server call_scale`** measures how large a video call can get: real video and sound from every member, one call
  after another, with what each viewer could decode and what each node cost. A measurement on Linux, not in the full
  list. It is the work of the `test/call-scale` branch of 2026-12-25.

## 0.14.4 (2026-12-22)

- **A run whose platform legs did not run is red, and names them** (#104, CIRISAgent run 51049503369). That run asked
  for three legs (`platforms: linux windows ios`) with its agent built once per runner OS. The macOS build never got
  a runner, so the `build` job's result was `abandoned`, the platform job was skipped, and the verdict read `pass`
  on the four records that did come back. Three rules let it through. The verdict listed the job results that are
  red (`failure`, `cancelled`), and `abandoned` was not one. The platform job's skip was taken for the skip after a
  failed build, whose own row says why. And a platform job that was skipped was not asked for its legs. Now only
  `success` and `skipped` are a job that ended as it should: any other result, with no red record of the job's own,
  is an `error` row by name ("the build job ended abandoned and left no record saying why"). And when the platform
  job was skipped, the legs `resolve` planned are named in one `error` row: "no platform leg ran: 3 skipped (linux,
  windows, ios), after the build job ended abandoned". **After this bump a run that used to end green with every
  leg skipped ends red.** A run narrowed on purpose is judged on the legs it asked for: `platforms: linux` plans one
  leg, and `platforms: none`, or a spec or components that need no leg, plans none. A build that failed and wrote
  its own red record is still the run's `fail`, and the jobs that waited for it add no row. A build job that ended
  `failure` or `cancelled` with no record was an `error` before; it now names the legs that waited for it as well.
  Asked for and not run is `error` (the run itself broke): not `fail` (the product was never asked) and not
  `unimplemented` (the engine could have run it). docs/reference.md, "The verdict".

- **A suite that is BROKEN names the steps that FAILED too** (#102, CIRISServer run 50974137255). A native suite's
  reason named only what broke, when anything had: `BROKEN: add_device: timed out after 90s waiting for the owner
  to hold the request`, as in the runs before it, while in the same suite `add_device_then_contact` had FAILED
  `later_contact:invitation_listed_NOT`, which was new. The record held both (`report.failures`, `report.broken`).
  The `mesh all:` line and the verdict's line are made of that reason, so they held the first only, and for four
  runs the new FAIL was read as the BROKEN of the runs before. The reason now names both, the counts first when a
  suite has both: `1 broken, 2 failed. BROKEN: add_device: ...; failed: add_device/add_device:held_NOT,
  add_device_then_contact/later_contact:invitation_listed_NOT`. At most 12 of each are named and the rest are
  counted (`and 4 more`): the failed steps had no bound before, and several broken scenarios shared 600 characters
  that the first could fill. Past 12 failed steps, each scenario's first is named before any scenario's second. A
  suite with one kind of red, and no more than 12 names, reads as it did (`failed: ...`, `BROKEN: ...`). Above the
  mesh job's line, and under it in the job's summary, every scenario that is not a pass is now listed with its first
  failing step: `FAIL add_device_then_contact: first failing step later_contact:invitation_listed_NOT (the
  invitation never listed on a device of the person)`. A skipped scenario is listed with its reason, also under a
  suite that passed. The job still ends on its `mesh <chunk>:` line. The record has the members it had: the list is
  read from the `report` each suite's member already holds. docs/mesh-job.md.

- **A journey applies a run spec's `display_name`** (#95, from CIRISClient's filming of its marketing clips). A
  first run applied the name through the host's `display_name` part; a journey only recorded it, so its record
  said `unimplemented` ("not applied by the spec: a run that drives the device applies it ...") with a host that
  has the part, and a filmed journey showed its owner as the first run's test label (`gate-<hex>`) wherever the app
  draws the owner's own name. A journey now applies it as a first run does (`capture.run_display_names`): once, for
  the device it drives, when the app is owned and the seed is made, and before the camera and the clip start. Its
  record's `display_names` says `pass`, or `error` with the part's words, or `unimplemented` when the host has no
  such part; the run is not judged by it, as a first run is not. On a platform leg the first run that makes the app
  owned no longer applies the name when it is handed the spec (`run --no-display-name`, new): the journey after it
  does, so the name is applied once on the leg and after everything that first run types. The leg tells the
  journey which of the spec's devices its app is, also on a leg with no capture, no cycle and no answers of its
  own, where the journey used to take the spec's first device; a leg that is none of the spec's devices applies no
  name. Held by tests against fakes. docs/reference.md, "Journeys".

- **The gate job reads a preview client's cards with the caller's token** (CIRISAgent runs 51058427649 and
  51113576957). With `client: preview-<tag>` the cards bundle is found through the GitHub API, and every command
  that reads the consumer's manifest takes the cards. `resolve`, `mesh`, `suite` and `platform` had `GH_TOKEN` in
  their environment; the `gate` job did not, so its read was sent without a token, was counted against the
  runner's address, which other jobs share, and was refused: "HTTP Error 403: rate limit exceeded". The gate was
  `error` and the run read red, in the first of those runs with every leg passing. The `gate` job now has `GH_TOKEN`
  from `github.token`, and so has the step of `verdict` that runs the joint checks, which takes the cards the same
  way. A caller grants nothing new: it is the token the other jobs already had, read-only. A released client
  (`pin`, `vX.Y.Z`) was not affected: its bundle is downloaded from the release with no API read. When GitHub does
  refuse the read (HTTP 403 or 429), the error now says so in plain words: "GitHub refused the read as too many
  requests (HTTP 403: rate limit exceeded). No token was sent ... A token in $GH_TOKEN raises the limit". It says
  whether a token was set and never the token. A test reads the workflow and fails when a step that can fetch a
  client's cards has no token.

## 0.14.3 (2026-12-22)

- **The gate plans a with-AI target with the texts the legs type** (CIRISAgent run 50953197024). The `gate` job
  planned the target with `first_run.DEFAULT_TEXTS` only, while each platform leg added `api_key`, `provider`,
  `model` (and `base_url`) from the run's `model` input, so with `model: mock:llm` the gate failed
  `new_id_with_agent` ("the trace types into ['model'], texts the model does not hold") while the legs could run it.
  Both now take their texts from one function, `with_ai.first_run_texts`: the leg types them (`text_argv`), and the
  gate plans with them (`plan_texts`, the key as the placeholder `<$SECRET>`, never its value). The gate job reads
  the run's model from `$HARNESS_MODEL` (the workflow passes `inputs.model`) or `mesh --kind gate --model`.

- **A with-AI leg gives the first run the provider's address** (`with_ai.BASE_URLS`). A provider with an
  OpenAI-compatible address (`openrouter`: `https://openrouter.ai/api/v1`, `deepinfra`:
  `https://api.deepinfra.com/v1/openai`, the URLs CIRISAgent's validate-llm defaults them to) adds
  `--text base_url=<url>` to the leg's first run, so a consumer can reach it through a generic "another provider"
  form (address, key and model typed) instead of a row of its own. Anthropic has none, and a consumer that needs one
  fails at plan time, naming the text. A `mock:<name>` run gives `http://127.0.0.1:9/v1`, an address no request
  reaches, which the mock model ignores (CIRISAgent's validate-llm answers the mock before any routing). From
  CIRISClient 0.6.19: an OpenRouter leg picked OpenAI on phones and a local server on desktops, and stopped at the
  provider step.

## 0.14.2 (2026-12-22)

- **A preview client's cards are its own** (CIRISAgent). With `client: preview-<tag>` and a `cards_bundle`, the
  bundle came from the pin's release (`v<pin>/ciris-client-<pin>-cards.zip`), so a 0.6.19 test build was driven by
  0.6.18's cards. Now the bundle is the release `preview-<tag>`'s one `*-cards.zip` asset (read from the GitHub
  API; none or more than one is refused by name, never a fall back to the pin's). The version is the one in the
  asset's name (a PEP 440 local segment such as `0.6.19+preview.g1a2b3c4` included), and a bundle whose
  `manifest.json` names another `client_version` is refused, as is a zip whose sha256 is not the one the release
  gives. A job reads the run's client from `$HARNESS_ARM_CLIENT` (an A/B arm's own) or `$HARNESS_COMPONENTS`;
  `resolve` from the input or the run spec's `components.client`. Every record's `cards_bundle` now names `tag`,
  `asset` and `client_version` beside `sha256`, for every form. `pin` and the other forms take the same bundle as
  before.

- **Scroll reach** (`run --scroll-reach`, `scroll_reach.py`). A first run or a journey sweeps every screen it visits:
  each drivable container scrolled to its ends, the tree read after every move, and a tagged element that no scroll
  brings on screen fails the run, naming the screen, the step and the tags. A zero-size marker inside the window is
  recorded as `no_area`, a tag matching `--scroll-reach-exempt` as exempt; a Screen that says neither `visible` nor
  a size is an `error`. A Screen with `scrollables()` is swept per container by name. From CIRISClient 0.6.15: a
  contact request below the add card could not be scrolled to on Android, and no run pressed it.

## 0.14.1 (2026-12-19)

- **A call's frames socket is for one call** (#84, CIRISServer#1036). `Sock`, the scenarios' model of a client's
  call socket, counted a socket usable until the connection itself failed. After a give-way (two people press call
  at once; one node leaves its call and joins the other's) the node says `call_replaced`, `call_ended` and a Close
  frame on the old socket, and a client opens a new one. The scenarios went on with the old socket, which on
  ciris-server 0.7.3 still published into the replacing call and received or not by timing. `Sock` now records the
  call it was opened for and is over at the node's last word; `_sock` gives the socket of the call the node is in
  now. New scenarios: `both_press_again`, which joins the list `server list` runs (it passes on ciris-server 0.7.3
  and later), and `stale_socket`, run by name (it needs ciris-server 0.7.4).

- **The claim scenarios make their keyset the way a person does** (CIRISServer#1037). `claim_portable` and
  `fed_claim_link` wrote two seed files and claimed with them. From ciris-server 0.7.3 a claim never makes a key
  record, so such a keyset cannot claim, and both scenarios were red on every 0.7.3 run. They now create the keyset
  with `ciris-server identity create --portable` (ciris-server 0.7.4), which writes the seeds and the key's first
  record together; on a server without that option they write the two seeds as before.

## 0.14.0 (2026-12-19)

- **Off CI, the names a driven run types are minted per run** (#85). Every local `run new_id` typed the owner label
  `gate`, and every local `scene run` / `dial run` typed `qa-scene-…` / `qa-dial-…` (`--run` defaulted to the word),
  so on macOS they shared one login-keychain item (`gate_blob_ecies_wrapper`), and a node built from another
  executable hung at the keychain's prompt. Off CI (neither `CI` nor `GITHUB_ACTIONS` true), `run` on a live app
  types `label` and `name` as `gate-<8 hex>` where the command line and the spec give none (recorded, so `replay`
  types it again), the leg's `establish` does the same, and `scene run` / `dial run` default `--run` to
  `scene-<8 hex>` / `dial-<8 hex>` unless workers on other processes share it (`--remote`, `--rendezvous`). Each
  prints its run id, and the `dial run` record keeps it as `run_id`. Plans keep `gate`; on CI nothing changes.
  docs/reference.md, "Names a local run types".

- **A still after the node's answer to an act** (#82). `after:` naming an act takes the still after the first step
  on it, a press or a confirm that does not settle, so the screen was taken before the node answered; such moments
  kept a step number, which is another device's step under a plan of another length (CIRISClient run 50469585585:
  "step 44 never ran on device b" on arm B). `after: {act: CSD-093.send, answered: true}` takes it after the first
  settled answer on the still's device after the first step on that act, and `answer: join` narrows it to the answer
  of one member. A scene whose plan has no such answer is refused before any node starts (`stills.plan_problems`,
  through `scene.plan`), naming the answers that follow the act; in a run, an answer that never comes is a stills
  `error` naming the form. Existing forms (a number, an act, `end`) are taken exactly as before.

- **`ab compare` reads a difference against a minimum floor** (#83). On a settled screen a still's floor is 0, so
  `beyond_noise` was true for one changed digit (CIRISClient's A/A pairs: 12 of 14 moments). `stills_floor.minimum`
  (a share of pixels, default 0.0025, from those pairs; `0` reads as before) is stated in the stills manifest
  (`floor_minimum`, `floor_minimum_from`), and `beyond_noise` is now true only above both 1.5 times the floor and
  the minimum; a difference at or under the minimum is `false` even with no floor. Each moment says which bar
  decided (`floor_used`), each platform has `noise` (the minimum, where it came from, what each arm declared
  seeded), and the page says it. A manifest from an earlier engine states no minimum and is read against the
  default. The run's verdict never changes: `beyond_noise` is a reading aid.
- **A mask by test tag** (#83). A still's `mask:` may be `{tag, why}` (a prefix when it ends in `*`), resolved on
  each still from the host's new optional `locate` part, or from `Screen.tree()`'s elements' `x`, `y`, `width` and
  `height` in the still's pixels. Each element found is a rectangle in the manifest's `mask`; `mask_tags` says how
  each tag was resolved and why one found nothing. A tag that finds nothing masks nothing and never costs the still.
- **`data_seeded`** (#83): a run spec's list of the data the host gives fixed values in test mode (`clock`,
  `key_ids`), carried into the stills manifest and the comparison page as declared.

- **A still waits for the screen to settle** (#81). A still was taken when its step returned, so one after a step
  that leaves the screen caught it mid-transition (CIRISClient's `done`: different phases in each arm, a floor of
  1.0). Before the frames the camera now reads the screen until two reads `stills_settle.interval_s` apart are the
  same file (default 0.25 s), for at most `within_s` (default 3 s; 0 turns it off), and records `settle` (settled,
  seconds waited, reads). A still is taken either way; one whose screen had not settled says so in `floor_why`, and
  `ab compare` names the arm in the moment's `unsettled` and on the page.
- **A phone's status bar is masked by default** (#81). On an `android` or `ios` device (the spec's `platform`, else
  `HARNESS_PLATFORM`) every still masks the top 3.5% (Android, measured) or 7% (iOS, not measured) of the image,
  where the clock and icons differ between arms. `stills_status_bar: host` says the host's `quiet` part puts the
  status bar in demo mode instead; `none` compares it. The manifest says which, per still and for the run.

## 0.13.0 (2026-12-18)

- **A journey crosses a card explored in parts (`csd:parts`)** (#73). `CardGraph` refused such a card ("a trace
  needs the whole card"), so a card could not be split while a journey walked it (CIRISClient's People, CSD-005:
  2,818,380 states whole, 192,698 in parts). The card is now read as the one model it is: the card model's
  `check_parts` decides whether its parts may be walked apart (an unsound split is a plan error with its first
  problem), and each mark of a journey walks only the parts it needs (`CardGraph.parts_for`: its act, the names its
  guard and answers read, the parts of the overlay's `auto:` acts, the part of a sheet the mark before left open,
  and every part that changes a crossing of those), holding the others as they stood. The plan is the whole card's, step for step, and says which parts each mark
  walked and held (`parts` in the plan, one line each in `ciris-harness plan`). `csd_engine.OPTIONAL` names the
  three parts functions a card model may lack (`parse_parts`, `check_parts`, `part_elements`): a model without them
  refuses a split card by name and plans everything else as before. A first run, a dial, the exits check, `cover`
  and `chaos` walk a split card whole.
- **A dial asks the host's shell for the card, not only its screen** (#74). A dial's role on a card (CIRISClient's
  approver, on CSD-094) was one `navigate` step to the card's own `screen:`, which is the wrong page under a shell
  that draws the card on another card's page (CIRISClient's destinations shell draws CSD-094 on the page *Your
  devices* opens on). The shell's `hops` may now take `card=` (a keyword): a dial whose host's shell takes it asks
  for the card, from where a signed-in app opens and with the approving device's mode and window, and plans the
  answer as the person's presses, marked `navigation` (card_dial.to_card; journey.takes_card). A host whose `hops`
  takes no `card`, or that has no shell, plans as before; an assertion's phases stay `navigate` steps. Opting in
  moves a dial's plan (the presses in place of one step, a different number of them under each shell), so a still
  named by its step number in an A/B scene should be named by its act.

## 0.12.1 (2026-12-18)

- **Teardown waits for a group it killed to be gone.** `ciris-harness teardown` (and every caller of
  `teardown.teardown`, `call-matrix` among them) sent SIGKILL to a group still there after the grace and went straight
  on to scrub evidence, delete homes and return. A kill is asked for, not done, when the call returns: the process
  was still there for a fraction of a millisecond, longer on a busy machine, so a caller that looked at once could
  find it running. It now waits up to 10 s (`KILL_WAIT_S`, or `kill_wait=`) and returns as soon as the group is gone;
  a group still there after that gets ", not gone 10 s after SIGKILL" in its row of `teardown.json`, and
  `"not_gone": true`. This was
  `tests/test_call_matrix.py::test_a_node_that_ignores_the_first_signal_is_still_gone` failing now and then.
- **`call-matrix`: a node not gone after its kill is an `error` on the board**, named with that row, and the run
  exits 1 whatever its cells did. The node keeps its pidfile, and a later run on the same `--work` does not start
  while the process is still there.

## 0.12.0 (2026-12-18)

- Server: `call_second_device`, `call_own_second_device` and `call_decline_one_device`: one person with two devices in a call (ringing both, joining from the second device, declining on one). They need ciris-server 0.7.2.

- **`ciris-harness server`: fifteen scenarios.**
  - Who a node counts as in its call, in a room of three: `call_split_ring_bob_first` (the third person learns of the
    call from someone they were never introduced to), `call_leave_stays_gone` (a person who leaves is not listed
    again) and `call_introducer_leaves` (the member both others were introduced to leaves). The first two fail on
    ciris-server 0.7.1's attendee list and pass with its 0.7.2 fix.
  - `withdraw_own_copy` reads each node's store before and after a person withdraws a message and three sizes of file:
    their own devices must keep their copy, the other person's node must hold none. It FAILS on persist up to 62.10.0,
    where every copy is cut.
  - `files_unopened`, `file_unopened_alone` and `files_unopened_roll`: files nobody opens must reach every node, and the
    writer must hold one receipt per stored object from each node, also after an upgrade (`CIRIS_HARNESS_ROLL_TO`) and,
    as `none`, after a withdrawal while a node was off. On ciris-server 0.7.1 no other node's receipt is signed. A
    3 MB file often does not arrive at all on CIRISEdge 47.4.4, so `files_unopened` can fail there; ciris-server
    0.7.2 works around it.
  - `file_to_both_devices`: files written by the other person must reach, and open on, both devices of a person who has
    two, the later device included. It FAILS on CIRISEdge 47.4.4: the 3 MB file came after minutes or not at all.
  - `home_gains_ai`, `home_loses_ai` and `home_set_up_without_ai`: a home must stay the same node, with its owner and
    its chats, when an AI is added to it or it is started without one. `home_switched_before`,
    `home_switched_before_plain` and `home_lost_ai_before` switch a home on an older build and expect the new one
    (`CIRIS_HARNESS_ROLL_TO`, `CIRIS_HARNESS_ROLL_TO_FOLD_PYTHON`) to put it back. On ciris-server 0.7.1 the first two
    fail and the third passes.
  - `disk_full`: a node at its own disk cap must refuse a file by name, keep its messages going, start again, and take
    files again once there is room. It needs ciris-server 0.7.2. A disk that is really full is not tested.
- **`ciris-harness server` is documented.** docs/server.md now says what each scenario proves, whether the full list runs
  it, what it needs and which servers it is known to fail on, and lists the topologies, the settings and the `peer`
  commands. The README, docs/reference.md and `--help` name them. A test holds the page to the code.
- **Fixed: `--fold-python` and `--agent-dir` were ignored**, with no word, by a scenario whose topology has no home with
  an AI. `home_gains_ai`, `home_switched_before` and `home_switched_before_plain` then used the Python that runs the
  harness, unless `HARNESS_FOLD_PYTHON` was set.
- **`ciris-harness server`: a topology `fold-codes-only`**, a home with an AI and one without that meet by code, and a
  node's `key_id`, passed to the server as `--key-id`.

- **`ciris-harness call-matrix`: a consumer's own clients in a call on two nodes, cell by cell**
  ([docs/call-matrix.md](docs/call-matrix.md)). The engine brings up two nodes and a room, writes a spec file (mode
  0600, deleted however the run ends), runs the consumer's command, reads its results file, and prints and records the
  board. The command, its directory, the variable's name, the cells and the rows the matrix does not cover come from a
  new manifest member, `call_matrix` (a version 2 member; the manifest version does not change), or from flags.
  A wait that ran out is `FAILED`; a cell asked for and not reported, or a missing results file, is `error`; a cell
  not asked for is `not run`; a run of part of the matrix is `unimplemented`, never `pass`. `--call-per-cell` and
  `--wait-between-calls` ask the consumer for a call per cell. `examples/client` carries CIRISClient's member.
  It does not run on Windows yet (CIRISHarness#66): it refuses there before anything is started.
- **`ciris-harness server`: eight scenarios for what a node tells a client about a call**, on its event stream, its
  room list and the call socket: `call_ring_answered`, `call_ring_declined`, `call_ring_cancelled`,
  `call_ring_timeout`, `call_join_live`, `call_live_minute`, `call_link_drops`, and `call_contract`, which runs the
  seven on one pair. All pass on ciris-server 0.7.1. `call_live_minute` records that a node which is not in a call
  stops listing it after a minute (CIRISServer#1019, a known red) and still holds pressing call to joining it.
  `pair_room` is a pair and a room with no call, for another tool to run against.
- **`ciris-harness server --mint-key-ids`** gives every node a key label minted for the run, on the serve command and
  on the claim. Without it a node takes the server's default label, which a real install on the same machine also
  takes. A topology with an AI in a home is refused with it.
- **`ciris_harness.server.call_events`**: `EventStream`, a node's `GET /v1/calls/events` read as it comes.
- **Fixed: `call_own_second_device` could miss a ring on the person's own phone.** The phone was read only after the
  other person had answered, so a ring that came when the call opened and was cleared by the answer was never seen.
  It is now watched from before the call opens until 12 s after the answer, and a watch with a read the phone did
  not answer fails: that part of the window was not seen.

## 0.11.0 (2026-12-16)

- **`ciris-harness server`: CIRISServer's own scenarios live here.** CIRISServer's `harness/native` is ported as
  `ciris_harness/server/`, with every scenario, topology and unit test it had, and CIRISServer deletes its copy.
  `python3 -m harness.native <scenario> --binary B --work W` becomes `ciris-harness server <scenario> ...`: the same
  verbs, options, ports (4600-4799), report and exit codes. See docs/server.md.
  - It brings the wire layer (a forwarder between nodes that logs and can slow, delay or drop a link), continuous
    call media, the call-split scenarios and the passive-observer (GPA) analysis. **The GPA analysis has run on
    synthetic traces only: no scenario here calls its `gpa_report` stage yet.**
  - `--scenarios DIR` (or `CIRIS_HARNESS_SERVER_SCENARIOS`) loads `*_scenarios.py` from a folder outside the package.
    A name the package already has is refused.
  - CIRISServer's full list was run from here on its `next/0.7.2` build: 47 scenarios, 44 pass (CIRISHarness#59 names the
    other three and why).
  - The GPA analysis needs numpy and scipy: `pip install 'ciris-harness[gpa]'`. Nothing else in the package does, and
    the layering test holds that. Without them its stage is skipped, by name.
  - A node now runs in its own home directory, not in the server's checkout.
  - `ciris-harness server list` runs the full scenario list in lanes and writes one report (CIRISServer's
    `tools/harness_lanes.sh`, ported).
  - Two scenarios that FAIL on today's servers: `remove_device` (no route takes a person's device away on 0.7.1 or
    earlier) and `later_root_recover` (on persist up to 62.10.0 a node that holds a second trust-root bundle
    restarts with no mesh). `later_root_*` needs `CIRIS_HARNESS_CEREMONY_TOOL`.

## 0.10.0 (2026-12-14)

- **Journeys: a task across cards, from an app that is already set up** (CIRISClient's `testing/gate/EXTRACTION.md`
  section 12, rows J1 to J10). CIRISClient measures its UX refactor on tasks such as "find a chat with a person and
  send a message", which start on a signed-in app, cross the shell and two cards, and are judged on a room a seed
  made. 0.9.1 could load such a destination and not plan it, so the consumer planned and drove it with its own
  `task_run.py`. New module `journey`; docs/reference.md and docs/capture-and-ab.md, "Journeys". **Planned on real
  cards; driven only against fakes.**
  - A destination with a `path:` is a journey (J1): `reach: <Screen>` legs and `card:` legs walked to their `to:`
    marks (`through: <act>`, `until: <guard>`; a mark's `answers:` keeps the rest of the node's default answer). A
    `through:` that names no act is a plan error naming the mark; a path whose `ends:` does not hold is refused.
  - **New host part `shell`** (J2): `opening(has_agent)`, `hops(place, screen, has_agent, window)` and, optionally,
    `place(device, screen)`. Each tag is one `press` the person takes, marked `navigation`, held by the pace and
    filmed; the last is checked by the screen the app reaches, and a wrong one fails naming the screen.
  - **New host part `seed`** (J3): `make(seeds, run)` and, optionally, `check(seeds)`. A journey's `needs: owned`
    starts where the app opens (`--from-here` for a developer's run); its `seed:` is made, then the plan is made from
    where the app stands. `--mode` reaches only a card that declares `mode`, and `--window` one that declares
    `window`. A journey that seeds on a host with no `seed` part is `unimplemented`, by name.
  - **On a leg** (J3): a run spec whose device names a journey runs the first run that makes the app owned first
    (the journey's `owned_by:`, else the leg's `target`), unfilmed and recorded apart (`first_run-<platform>.json`),
    then the journey with the leg's capture (`journey-<platform>.json`). The leg writes its values for the seed to
    `<work>/journey-values.json`. The journey's row is its record's verdict.
  - The manifest's `destinations` may be a directory or a list (J4). The files merge into one overlay; a name in two
    files is refused naming both, and when two files give a member differently each destination is planned with its
    own file's. The destinations check skips journeys.
  - Holds (J5): `{name}` in a route, a pick or a value (a seed's value, a text the run typed); `name[k=v]` in a
    pick (also for a first run's holds); `host:` any host the seed made; `then:` a call over the API with its own
    holds, recorded apart.
  - A pick on a Choice claimed by a keyed `was:` family carries the family (J6). A write is sent with a text blank
    when the act's own `enabled:` names the text, or the overlay's `blank_ok:` says so (J7). `not_drawn:` in a card's
    overlay entry: an instance a declared `csd:code_gaps` entry says the code does not draw is not asked of the app,
    and the step says which gap (J8). The last three apply to every plan.
  - A still's `after:` may name an act or an answer (`send`, `CSD-091.send`, `CSD-091.room`) (J9).
  - A leg suite may name `{capture}` and `{capture_dir}` (J10).
  - The record: `plan` (with `journey`, `place`, `window`, `not_asked`), `counts`, `start`, `seed` (values, never a
    session), `ends_on`, `timing`, `holds`, `then`.
- **Who takes each step is in every record** (not only a journey's). CIRISClient's baseline pages had to correct
  their counts by hand, because a driven row's label said "press load" for the app's own read. Each planned step has
  `by` (`person`, `app`, `node`; `harness` for an observation or a sign-out), each driven row has `by`, `kind`,
  `card` and `navigation`, each step of the cut list has `by` and `navigation` (and `cuts.csv` two columns), and a
  plan has `counts` (`steps`, `person`, `navigation`, `app`, `node`). `plan` prints them. CSD/5 has no member that
  says an act is the app's, so the overlay's `auto:` and `poll:` say it, as before. `replay` compares a record cut
  before these members without them.
- **A filmed run ends on the screen the person lands on.** CIRISClient's first-run clips all ended on the startup
  screen: the clip stopped at the plan's last step, the node's answer. After the last step the run now waits for the
  destination's `ends_on:` (a tag, or `{tag, text}`; not drawn in time is a `fail`), holds `pace.end_s` (0 to 30 s,
  default twice `step_s`, cut at the mesh deadline), then takes the `end` stills and stops the clip. A journey with
  no `ends_on:` reads its holds first. `pace.end_s` is refused in a scene. Resolve's `pace` record has `end_s`.
- **`ab compare` reads a journey** (and every plan's counts): each arm's `destination.counts`, `prelude` (the first
  run that made the app owned, never counted) and `timing`; per platform `plan.counts`, `plan.difference` (arm B less
  arm A) and `plan.says` ("Arm B: 2 fewer steps the person takes (3 against 5); 2 fewer of them navigation ...").
  The plan difference names who takes each step and marks navigation. The page has a column per count and the
  sentence; the step summary has the sentence per platform.
- **A dependency fetch is retried for longer**: four attempts, 30, 60 and 90 s apart (three minutes of waiting), not
  three attempts 20 and 40 s apart. Two CIRISClient runs lost a leg's build to a Maven Central outage of about 75 s
  with every attempt inside it. The retry is the engine's (`retry-on-fetch`, which `platform build` and `build` use).
- Resolve counts a paced run's holds from the journey a leg's device names, not from the first run before it; the
  shell's presses are not in that count, because resolve imports no host part.

## 0.9.1 (2026-12-14)

- The docs say what the first scene across two real runners showed (CIRISClient runs 49217281534, 49221559712
  and 49226253460): `docs/cross-runner.md`, "What has run, and what has not", and the end of
  `docs/capture-and-ab.md`.
- A worker's record has its own steps. The coordinator's record times a remote step from writing it to the
  mailbox until the result is read back, so across real runners its `seconds` for a worker's device are mostly
  the mailbox's (CIRISClient run 49221559712: about 5 s a step for the phone, 0.2 s a step for the coordinator's
  own desktop). `worker-<platform>.json` now has `steps`: the rows the worker's own driver wrote, each timed on
  the worker's runner, as a `run` record has them.
- A control below the fold is scrolled to, however long the page is on the device. The driver gave up after four
  scrolls down and eight up, and how far one scroll moves is the host's. On the first scene across real runners
  (CIRISClient run 49217281534, a Linux desktop and an Android phone) the phone's first wizard step was longer
  than four of the host's scrolls: `btn_setup_you_add_device` was refused as "composed but off screen" after all
  twelve, and the scene failed at step 35 of 66. The driver now scrolls down until the control can be acted on or
  the Screen's `scroll_to` raises (the end of the page, or an app with no scroll), then up the same way. Against a
  Screen that never raises, the bound is `card_drive.SCROLLS` (24) down and twice that up.
- A worker types the texts the coordinator's plan holds for its device. A step carries the name of its text,
  never the words. The coordinator's own device was driven with the plan's texts; a worker on another runner held
  the defaults and a scene's `content`, so an added device typed the default name `gate` where the plan says its
  test name, `qa-<run>-<platform>-<device>`. `first_run.worker_texts` builds a worker's texts from the run spec
  the way the plan does. Seen while preparing the first scene across real runners (CIRISClient#472).
- The mailbox self-test no longer runs on every push. It runs every day, by hand, and on a push that changes
  the mailbox, its action or a workflow that carries it. It is seven jobs on three operating systems, and on the
  day it was written it ran for docs-only commits while consumers' harness runs waited for runners.

## 0.9.0 (2026-12-13)

- A pace hold follows a step the person takes, never the app's own. The first paced run on real apps (CIRISClient
  run 49151365763, v0.8.0, `pace: {step_s: 1.0}`, five platforms) left a verified clip on every leg and failed
  every leg at its last step: with a second held after each of the app's own steps, the app finished its chain
  and opened People while the engine was still holding.
  - **`pace.step_s` is no longer held after a step the app takes by itself or an answer of the node** (the plan's
    `app` and `node` lines: kinds `auto`, `poll`, `answer`, `handoff`), in a run and in a scene. A paced run is
    shorter for it: a first run of 28 steps with 15 of the person's holds 15 s at one second, not 28. A scene's
    `beat_s` and `wait` are unchanged.
  - Resolve counts only the steps that hold. Its record's `pace` gains `held_steps`, its summary reads "pace: 1 s
    held after each step the person takes; 15 of 28 planned steps hold 15 s (none after the app's own steps or the
    node's answers)", and a run is refused for the holds it has, not for a hold after every step.
  - **The app's own act that leaves the screen can no longer be overtaken.** The card's state after it is the
    screen before it, which the app shows only until it leaves, so an engine that read the screen late failed
    though the app had done what the card says. An unpaced run passed by being quick. After such a step (`auto`
    or `poll`, and it leaves) the engine now also accepts a screen that draws none of what the card draws there,
    read twice running, and writes `"observed": "left"` and the app's `"screen"` on the step. A screen that still
    draws part of the card in the wrong state, an empty tree, and every check on a step the person takes are as
    they were.
  - docs/capture-and-ab.md says where a hold falls, what can be overtaken, and what the paced run showed.
- A device's own facts answer the plan. A card can declare an input that is a fact of the device and not a choice
  of the person (CIRISClient's `device.on_device`), and a phone leg planned without it follows a desktop's steps
  and fails at the provider step (CIRISAgent run 49133751356). **Proven against fakes only.**
  - **The host may register `facts`**, `(device, screen) -> {input name: str | bool}`, keyed by the cards' input
    names as `--answers` takes them. The engine asks it once per device, after the app is up and before it plans,
    in `run`, `dial run` and `scene run`. Without the part nothing changes.
  - A fact answers under every explicit answer. From weakest: the destination's `default`, the host's `fact`, what
    the app drew (`observed`, as before), the run `spec`'s answers for the device, and what was `asked` with
    `--answers`.
  - **A platform leg in mode `run` now hands the first run the run spec's `devices.<device>.answers`.** They
    reached a dial or a scene only. A `run:` spec whose device names answers was run without them before, and is
    run with them now. They are read as a dial reads them (`age`, `visible`, `steward`; `name`, `username` and
    `password` are texts, typed unless the command line gives that text).
  - The run record gains `facts` (`status`, `why`, `said`, `used`, `overridden`) and `answers` (each planned
    answer's `value` and `from`). The leg's record carries both. A dial's and a scene's record have `facts` per
    device; a device a worker drives on another runner is `not read`, and says so.
  - A part that raises, answers something that is not names to strings or booleans, or names an input the cards do
    not declare is an `error` before any step. The last lists the inputs there are (`card_plan.answer_names`).
  - `ciris-harness replay <record>` plans from the facts and the spec's answers the record holds, and a driven
    replay does not ask the host again. A driven replay also no longer stops on options it does not take.
  - Resolve counts a paced run's holds with each leg's device's answers, and its summary says the plan on a leg may
    differ by the device's facts. It cannot tell whether the host registers `facts`, so it says so whenever the
    manifest names an adapters module and the run plans on legs.
- Cycles on a platform leg: an app is sent to the background, brought back, and judged to have resumed and not
  restarted (CIRISHarness#47). Asked by CIRISAgent, whose phone node sleeps 30 s after the app is backgrounded.
  **Proven against fakes only: no host registers the part yet.**
  - **The run spec gains `cycles`**: a list of `{name, kind: background, device, after, hold_s, resume_within_s,
    expect}`, with `expect` any of `background_line`, `foreground_line`, `absent`, `same_process`, `session` and
    `probes`. An unknown kind, a device the spec does not have, a regex that does not compile, an `expect` with
    nothing in it and `cycles` in a `scene:` or `dial:` spec are refused by name.
  - **The host may register `lifecycle`**, an object with `background(device, screen) -> bool`,
    `foreground(device, screen) -> bool`, `process(device, screen) -> {"pid": int, "started": str}`,
    `log(device, screen, since_s) -> Iterable[str]`, `session(device, screen) -> bool` and
    `probe(device, screen) -> {name: bool}`. `since_s` is a wall-clock epoch (`time.time()` on the runner), read
    before the engine called `background` or `foreground`. Without the part, or without a method a cycle needs,
    the cycle is `unimplemented`, by name.
  - A cycle runs inside the first run of a leg in mode `run`: after its step, or (`after: end`) once the first run
    has passed. A host method that raises is an `error` naming it; a changed pid or start is a `fail`, "restarted:
    pid A → B"; a line not seen in time, a probe not true in time, a line matching `absent` and a dead session are
    each a `fail`; a session dead before the cycle is an `error`. A cycle after a failed first run is not attempted.
  - The first run's record gains `cycles`, one row per cycle (`status`, `why`, `background_line_s`,
    `foreground_line_s`, `probes_s`, `held_s`, `process_before`, `process_after`, `probes`, `background_at`,
    `foreground_at`). The leg's record gains a `cycles` row whose verdict is the worst. The first run's exit code
    does not change with a cycle.
  - With `capture: stills`, each cycle adds the moments `<name>_before` and `<name>_after`, and a spec with cycles
    and no `stills` is no longer refused for naming none. The cut list marks each cycle's two edges. `ab compare`
    shows each arm's cycle rows.
  - Resolve refuses cycles in a mode other than `run`, a cycle on a device no leg drives, and a leg whose cycles'
    `hold_s` plus `resume_within_s`, with any pace holds, alone reach the mesh's minutes or the first run's 30
    minutes. Its record gains `cycles`, and its summary states each cycle.
  - The hold and the wait stop at the mesh deadline. For that the leg now passes `--spec`, `--device` and
    `--clip-limit-s` to the first run of a spec with cycles also when nothing is captured, with `--capture none`.
  - `examples/agent/sleep_resume.yaml` is the agent's spec. docs/platform-legs.md has the contract.

## 0.8.0 (2026-12-13)

- A run across runners needs no token. The mailbox of a dial or scene across runners is now the
  run's own artifacts, written and read by the running process with the credential every job already holds for
  them (the one actions/upload-artifact uses). No secret, nothing a person creates or rotates, and a caller grants
  nothing more than `contents: read`. docs/cross-runner.md has the whole of it.
  - New module `artifact_mailbox` and command `ciris-harness mailbox` (`probe`, `place`, `sweep`). It calls GitHub's
    results service as @actions/artifact does, with the standard library only. A message is one artifact,
    `harness-mail-<box>.<place>.<number>.<key hash>`, kept one day and deleted by the verdict job.
  - New action `.github/actions/runtime-env` (no dependencies): it returns the job's runtime credential as step
    outputs, because the runner gives it to actions and not to `run:` steps. `harness.yml` takes it by commit and
    hands the credential to four steps only: the probe in `resolve`, a node chunk's hold step, a leg's run step and
    the sweep in `verdict`. They run only in a dial or a scene and cannot fail a job.
  - `resolve` no longer answers `unimplemented` for a missing secret. A probe step asks whether the artifacts
    answer; resolve takes them when they do, takes the issue mailbox when they do not and the caller passed
    `HARNESS_RENDEZVOUS_TOKEN`, and otherwise says `unimplemented`, with why the artifacts did not answer. The
    choice is in the resolve record (`resolved.mailbox`), its summary, a new output `mailbox`, and each place's
    record (`cross.mailbox`).
  - `HARNESS_RENDEZVOUS_TOKEN` stays as an optional fallback. A caller that passes it needs to change nothing, and
    may stop passing it. The example callers no longer pass it.
  - A mailbox says whether its writes are `durable`. On a durable one the barrier, the coordinator and the worker
    say a thing once (GitHub allows a job 500 artifacts; the mailbox stops at 450, by name). On the others they
    repeat a write as before.
  - A mailbox that cannot be written or read is an `error` naming the call and the HTTP status, on a leg, on a node
    chunk and from the `dial`, `worker` and `scene` commands (exit 75).
  - The interface is internal to GitHub. `.github/workflows/mailbox-selftest.yml` runs it on real runners on every
    push and every day: three operating systems, directly and through a called workflow, with `contents: read` and
    no secret.
  - Neither mailbox encrypts what travels, and the issue mailbox reads a comment whoever wrote it; the docs now say
    both. The artifact mailbox takes writes only from the run's own jobs.
- A clip that passes is watchable (CIRISHarness#38). CIRISClient's first filming run on five platforms passed a
  one-frame iOS clip, lost the reason three desktop recorders declined, and filmed 21 steps in 4.8 s.
  - **A clip is verified.** A probe reads each clip's own duration and frame count: `ffprobe` on the `PATH`, else
    the `ffmpeg` the host names in `HARNESS_FFMPEG`, else `ffmpeg` on the `PATH`. A clip with fewer than 5 frames,
    or one that lasts less than 20% of a recording window of 10 s or more, is now an `error` whose `why` gives both
    numbers. So is a clip the probe cannot read at all. **This can turn a clip that passed into an error on a runner
    that has a probe.** A clip merely shorter than its window still passes: a device recorder writes a frame only
    when the display changes.
  - The clips manifest gains, per clip: `window_s` (the engine's clock), `clip_duration_s`, `frames`, `verified`,
    `verified_by`, `verified_why` and `notes`. `duration_s` and `duration_from` are kept; `duration_from` can now
    be `ffmpeg`. With no probe the clip keeps its status, the manifest says `verified: false` with
    `verified_why: "no ffprobe or ffmpeg on this runner"`, and the leg's `clips` row says "N of N clip(s), not
    verified". The row gains `verified`, a count. The contact sheet has a `verified` column.
  - **The recorder's notes are carried.** If the object `record` returned has `notes`, a list of strings, they
    follow the engine's sentence in the clip's `why` when it is not a pass ("the recorder declined (stop returned
    false); the recorder says: no ffmpeg on this runner") and are in the clip's `notes` either way. Capped; a
    `notes` of another shape is ignored.
  - **A filmed run can be paced.** A `run:` spec's `pace: {step_s}` (0 to 30 s) is held after each step in mode
    `run` when the capture is `clips`, and stops at the mesh deadline. It was accepted and ignored before. Resolve
    plans the run from the cards to count its holds and refuses one whose holds alone reach the mesh's minutes or
    the first run's 30 minutes on a leg; its record gains `pace`, and so does the run record. `pace.beat_s` outside
    a scene is now refused by name. The resolve summary says when a filmed run is not paced.
  - docs/capture-and-ab.md states the `record` contract: the part returns once the device is really recording,
    `stop()` returns `True` once the file is complete, `notes` is optional.
- `ciris-harness --help` lists every tool and every command the reusable workflow calls, then the card runner's
  help. It printed the card runner's alone, which names no `resolve`, `teardown` or other job command.
- Resolve no longer prints a reach that nothing reads. With platform legs the record's `reach` was `canonical` for
  two legs or more and `local` for one, a guess by leg count (an A/B run on one platform was told `local`). A leg's
  node is started by the host's bring-up, which is handed no reach, so `reach` is now what was asked, or empty,
  and the new `reach_why` says no leg reads it. A run with no platform legs is unchanged.
- The reusable workflow installs the released engine for every consumer. `HARNESS_INSTALL` no longer prefers a
  `harness/` directory in the consumer's checkout: CIRISClient no longer carries one, no other consumer did, and
  this repository's CI never ran that branch. SECURITY.md says so.
- docs/reference.md: the first command of two code blocks had lost its indent and rendered outside the block.
- A noise floor, masks and a quiet hook, so a pixel difference can be told from a change (CIRISHarness#28). The
  first real A/B run compared two arms that draw the same thing and reported 4.43% of pixels differing at one moment.
  - **Each still now takes a second frame by default, 0.4 s after the first.** This is the one change for a spec
    that sets nothing new: every still holds the run 0.4 s longer and leaves `<moment>/<device>.frame2.png` beside
    it in the capture artifact. `stills_floor: {frames: 1}` in the run spec turns it off. `stills_floor` is
    `{frames: 1 to 4, interval_s: 0 to 2}`, default `{frames: 2, interval_s: 0.4}`; anything else is refused by name.
  - The stills manifest gains, per still: `frames` (the later frames, each `{path, sha256}`), `floor` (the largest
    share of pixels by which a later frame differs from the still; `null` with `floor_why` when it cannot be
    computed, as when the frames differ and Pillow is not installed on the leg), `mask`, `quiet` and `quiet_why`. A
    later frame that cannot be taken leaves the still as it is.
  - `ab compare` computes each arm's floor from its frames and gives, per moment, `floor` (the larger of the two
    arms'), `floor_why` and `beyond_noise`: true when `pixel_diff` is more than 1.5 times the floor, false when it
    is not or when no compared pixel differs, null when either is unknown. The record's `noise` member states the
    margin and the rule. The page says "differs: 18.30% of pixels (noise floor 0.20%)" or "4.43% of pixels, within
    the noise floor (4.60%)", and the step summary counts the moments on each side. A capture from before there
    were frames compares as it did, with `floor: null` and `floor_why` "no second frame" for each arm. The floor
    catches a caret or a running animation, not a slow fade or a difference in data; docs/capture-and-ab.md says so.
  - A still may name `mask: [{x, y, w, h, why}]`, up to 8 rectangles in fractions of the image, left out of every
    pixel figure and drawn and listed on the A/B page and the contact sheet. A malformed mask is refused by name.
  - A host may register `quiet(device, screen) -> restore`, called before a still's frames and undone after them.
    Without it the manifest says `quiet: "absent"`. If it raises, the still is taken and the manifest has the text.
  - `ab: aa` runs arm A's client in both arms with no variant, to measure the noise between two runs. The plan, the
    record (`aa`) and the page are labelled A/A. As an input over a spec that names a variant it sets that variant
    aside and says so. `ab: pin` and the like are still refused as "arm B is arm A".
  - `capture sheet` shows each still's floor, masks and a quiet hook that broke.
  - examples/client/ux_refactor_ab.yaml shows a mask and the floor setting.
- docs/reference.md states the mesh group's limit (CIRISHarness#23): one run runs and at most one waits per
  repository; a newer dispatch replaces the waiting run, which ends `cancelled` with no failing step. Serialize
  dispatches, or use a lane that holds no mesh. The README said "others wait in a queue"; it now says one waits.
  The docs only: no run is labelled as replaced yet.
- The scrub marker is `harness-scrubbed.json`, no longer a hidden file, so upload-artifact (which leaves hidden files out by default) ships it with the evidence and a reader can see that the evidence was scrubbed and what the scrub did (RATCHET run 49062083107).

## 0.7.2 (2026-12-12)

- On the mock model (`model: mock:<name>`) the agent URL the host's `ai` part sets (`leg.agent_url`) reaches the
  card first run as `--agent-url`, as it did only for a real provider, so the destination's `host: agent` reads are
  checked against that agent instead of coming back "unreadable" (CIRISAgent#1452).
- A build per platform (CIRISAgent#1452): `build.<component>.runs_on` may be a map of runner OS to label,
  `{"linux": "ubuntu-latest", "macos": "macos-15", "windows": "windows-latest"}` (keys `linux`, `macos`, `windows`;
  an Android leg takes the linux build, an iOS leg the macos one; any other key or an empty map refused by name).
  `resolve` emits one build entry per OS the run's legs (or its Linux mesh or suite job) need, and only those, each
  with `platform` and `name` `<component>-<os>`; an OS a leg needs and the map lacks is said in `unimplemented`. Each
  builds on its own runner (a runner of another OS fails by name), uploads `harness-build-<component>-<os>` and
  `harness-records-build-<component>-<os>`, and records its `platform`, `runs_on`, `os` and `sha256`. `install`
  takes the build for this runner's OS (an OS the map does not name is `unimplemented`, never another OS's build),
  and a leg whose OS has no build is `unimplemented` by name before bring-up, even when no build job ran. `cmd`,
  `output`, `kind` and the setup action stay one declaration. A one-label `runs_on` is unchanged (its entry has no
  `name`; the workflow names artifacts by `name || component`). A `py*-none-any` wheel needs no map.
  examples/agent/ciris-harness.json builds its wheel per platform.

### Security

- Evidence is uploaded only after a successful scrub, and evidence the harness cannot scrub is deleted, never
  uploaded (SECURITY.md). In RATCHET run 49057347349 a suite's root containers wrote evidence with mode 600. The scrub
  raised PermissionError in the suite step, teardown crashed the same way, and the `always()` upload sent
  `harness-evidence-suite-1/-2` (45 MB each) up unscrubbed. It was a mock run, so no key leaked. Three defences:
  - `teardown.scrub_evidence` never raises for one file. It chmods what the runner user owns. What it still cannot
    open, read or rewrite it removes and names under `could_not_scrub` as `removed: could not scrub (<reason>)`.
    What it cannot even remove it names under `left`, and then it writes no marker. The suite step deletes the
    evidence when the scrub raises or leaves something behind, and marks it scrubbed only on success.
  - `teardown` deletes every evidence directory it knows of on any exception, at the scrub or before it, and writes
    the deletion to `teardown.json`. A scrub that raises or leaves something removes that directory.
  - A successful scrub writes `<evidence>/.harness-scrubbed`: its summary and a sha256 of the files it left. The new
    `ciris-harness teardown --gate <glob> --github-output` deletes every evidence directory whose marker is missing or
    does not match, and answers `ship`. Both evidence uploads (`harness-evidence-suite-<lane>`,
    `harness-evidence-platform-<leg>`) now run only on `steps.evgate.outputs.ship == 'true'`. A run cancelled before
    teardown uploads no evidence.
  - The platform leg's `evidence/` is now scrubbed too (`ciris-harness teardown --evidence evidence`). Until now it
    was uploaded as the leg wrote it. That teardown step is split from the host's teardown and receives the three
    model keys for this alone.

## 0.7.1 (2026-12-12)

- A network no-node suite (H13 case c): mode `suite`, `server: none`, no topology and `reach: canonical`, as inputs.
  The suite's agents are nodes that dial the canonical; the run starts none of its own. It takes the repository's
  mesh group (the per-run group now also needs `inputs.reach != 'canonical'`), keeps the 330 cap and the lane job,
  must declare `nodes_at_once` (a new spec key), and the resolve summary's first line says how many nodes it puts on
  the canonical, for how long, from how many runners. `resolve` refuses a mismatch between the group and the plan
  both ways: a private no-node suite (a group of its own) whose reach is not `local`, and a network suite whose spec
  says another reach. A suite's record names its `identity_ttl_s`. examples/ratchet/ is now a network suite.

## 0.7.0 (2026-12-12)

- Static lanes for a suite run that starts no node (H13; lanes.py, docs/mesh-job.md "Lanes"): `mode: suite`,
  `server: none` and no `topology`, as workflow inputs, take a concurrency group of the run's own (CIRISHarness#23),
  are capped at 330 minutes (`capped.SUITE_CAP_MINUTES`; the mesh cap of 60 is unchanged) and run on `lanes: <n>`
  runners (1..32) in a new `suite` job (`timeout-minutes: 360`), records as `harness-records-suite-<lane>` and each
  suite's `{work}/evidence/` as `harness-evidence-suite-<lane>`. `resolve` refuses such a run whose plan would start a
  node, and gains the output `lanes`. A suite's `cases:` file is dealt over the lanes (weight descending, ties by
  sha256 of the name, greedy); new slots `{lane}`, `{lanes}`, `{slice}`; the verdict errors on a planned lane with no
  record and on each missing, duplicate or extra case name, and a skipped case is `unimplemented`. In mode `suite`,
  `server: none` (and `edge`) are not used, so `server: none` resolves. `lanes` other than 1 elsewhere stays
  `unimplemented`; `pool:<n>` is H13b. examples/ratchet/ is the worked example.
  A lane's evidence is scrubbed of the secret-named environment values (replaced by `[redacted]`) after the suite
  and again by teardown, which stops the suite's processes first and has the lane's three model keys for that alone,
  so a lane cancelled mid-suite uploads no key; evidence never scrubbed whose secrets teardown lacks is removed.
  Symlinks and special files are removed from it. A case reported by a lane it was not dealt to is an `error`; a
  plan carrying the deal over 64 KB of JSON is refused; `server: none` with platform legs is refused by name.

## 0.6.1 (2026-12-12)

- An agent build may be a wheel (CIRISAgent#1452): `build.agent` takes `kind: wheel` with `output` a glob ending in
  `.whl` (`dist/*.whl`). The glob must match exactly one file, whose name parses as a wheel's and whose METADATA
  names the same version, or the build fails by name; `--version` is not asked. The record names the wheel's file,
  version, tags, the runner's OS and `any_os` (a pure-Python `py*-none-any` wheel, usable on any OS). `install`
  checks it and hands its path over instead of running it: `HARNESS_<NAME>_WHEEL`, `leg.builds` and the record's
  `builds`, and the suites' `{<name>_wheel}`; the host installs it. A platform wheel on a runner of another OS is
  `unimplemented` on the leg, by name, before bring-up. Every build record now names its runner's `os`. An
  executable build is unchanged and is written without `kind`.
- The mock model is a with-AI provider when asked for by name: `model: mock:<name>` drives the with-AI destination
  with no secret and no key check, in card mode `agent`, with the host's `ai` part told provider `mock`; the record's
  `model` member (`mock: true`, `says`), the `model` row and the board line say the leg ran against the mock model.
  Bare `mock` is still a node run, and a real provider with no key is still `unimplemented`, never mock.
- Manifest member `pins: {server|client: "<path>:<regex>"}` (harness 2): what `pin` means, read from a file and
  looked up as the tag vX.Y.Z. `resolve` imports the adapters module only for `pins()`, and only when a used `pin`
  is not in `pins`, so a consumer whose adapters need its own dependencies is resolved with the harness and PyYAML
  alone. Without `pins`, nothing changes. examples/agent/ciris-harness.json declares it.
- docs/reference.md: a caller not yet on the default branch cannot be dispatched (404); its first runs need a
  `pull_request` trigger, with the defaults a PR run gets.
## 0.6.0 (2026-12-12)

- Manifest member `cards_bundle: {repo, version, pin_from}` (harness 2): a consumer's card members (`cards`,
  `registry`, `card_model`, `overlays`, `destinations`, `cases`, `dials`) fetched from another repository's release
  asset `<name>-<version>-cards.zip` (CIRISClient#431) instead of committed in its checkout. `version: pin` reads the
  version from a file of the consumer (`pin_from: "<path>:<regex>"`, e.g. its `ciris-client==X.Y.Z` requirement).
  Fetched over HTTPS without a token, with a timeout; every file verified against the bundle's `manifest.json`, a
  `client_version` other than the one asked for refused, extracted with the fixtures' safe extraction (its caps
  now per caller), cached per runner under the work directory by version and sha256. A member given both locally
  and by the bundle is refused by name; a fetch failure is `error` by name, never a local fall back. Resolved in
  `HarnessConfig.resolve`, so resolve, gate, mesh, platform legs, `first_run` and `card_plan` all take it; the
  resolve, gate, mesh and platform records name the bundle (version, commit, zip sha256) and plan records write
  card paths as `cards_bundle:<path>`. examples/agent/ciris-harness.json uses it. Bytecode the card model writes
  into the cached tree is removed before the cache is verified again (never taken from it).
- The `gate` job on bundled cards records the bundle's provenance (`gated_by: producer`: gated by the producer at
  the bundle's commit) instead of running the producer's gate, which needs its whole tree; `pass` only when the
  bundle verified. A consumer's own gate, `consumer_gate(cfg, target)` in its adapters module, runs beside it (and
  beside a local card gate), its verdict joined.
- A test fetches CIRISClient's real 0.6.8 bundle and plans `new_id` (28 steps) and `new_id_with_agent` (35);
  marked `network`, skipped offline, never skipped in CI.

## 0.5.1 (2026-12-12)

- The optional image library for the A/B pixel figure is Pillow 13.0.0 (was 11.0.0, which had known vulnerabilities), still installed by hash.
- Tests: a stub peer's key is per home, and `seat_peer_memory` refuses a throwaway peer whose key an earlier peer had.

## 0.5.0 (2026-12-12)

- The log gate's flood rule (`flood: {match, threshold, normalize, split, split_max}`), as CIRISAgent's incidents
  gate has it: the same line at a named level (a regex, e.g. WARNING), its ids, hex runs and numbers normalized,
  `threshold` times (default 50) among the lines the one `allow` list does not match, is `fail` "flood (Nx):
  <signature>". Same baseline as the deny scan; refused at resolve when the threshold is under 2, a pattern does not
  compile, or a member is unknown. examples/agent/log_gate.json uses it.

- A suite's `homes:` (issue #13, A7 for a consumer whose suites start their own nodes). A suite names the homes
  it creates (`{name: "{work}/..."}`); each is registered with the run, so teardown removes it and `fixture_out`
  may pack it. A path outside the work directory is refused; a declared home missing after the suite is `error`.
- Roll on a platform leg, in place (F1-F5). A roll with `upgrade:` runs in mode `roll` on a leg: the host runs the
  from-version, the consumer's `upgrade` replaces it while it serves (or after `stop`), `version` must print the
  to-version within `ready_timeout_s`, no `leftovers` glob may match, and `check` is the oracle. Each bound ends in
  a named `error`. The to-version may be the branch's own build; a leg on another runner than the build's is
  `unimplemented`. Resolve now hands each roll leg its from-version (`roll_from`). See docs/roll.md. Proven
  against fakes only.
- A dial across runners (issue #13: D1-D3, D5, D8, and the engine side of B18 and B19; docs/cross-runner.md). Mode
  `dial` with no `topology` puts each device on a runner of its own: an app device on its platform's leg, a
  `platform: api` device on a mesh chunk of its own (`node-<device>`) that boots one node as a shipped install, so
  it dials the canonical. Every place waits at the barrier before its mesh clock. With destinations the cards plan
  it (the first device coordinates, the others are workers through the mailbox; refused in resolve when the cards
  cannot plan it); without, the suites do the work. Without `HARNESS_RENDEZVOUS_TOKEN` it is `unimplemented`,
  naming the secret. The mesh job's hold step gets that secret by name, and the mailbox address.
- Values between runners: a suite's `outputs:` (files in `{outputs}`) are checked and published to the mailbox; its
  `inputs:` are waited for and written into `{inputs}`. At most 4096 bytes, a lower-case name, never anything the
  redaction rules call or would hide as a secret; recorded in both places' records; a missing input is `error`.
- NAT facts: `nat: {claim: direct}` records each node's direct-link count (`GET /v1/federation/metrics`) and its
  log's ESTABLISHED and stays-on-relay lines. `pass` only when the node itself reports a direct link, `fail` when
  it reports none, `unimplemented` when it said nothing.
- Joint checks: `joint:` runs the consumer's command over every place's records and evidence in the verdict job,
  its report read like a suite's. A place that did not get far enough makes it `unimplemented` and it does not run;
  a place with no record makes it `error`. The verdict job checks the consumer out when a joint check is planned,
  and its limit is 45 minutes.
- Verdict: each planned node chunk and joint check is accounted for by name, as legs are.
- `card_coordinator.Worker` takes an `executor` (a bare node's `api_device`) in place of an app's driver.
- Examples: `examples/agent/cross_nat_pair.yaml` with its caller, and `examples/agent/linux_android_chat.yaml`.

## 0.4.0 (2026-12-12)

- The with-AI first run on a platform leg (issue #13, B9). Mode `run` with `model: <provider>:<model id>` drives
  the with-AI destination in card mode `agent`, after the host's new optional `ai` part, with the key read from the
  environment (`first_run --text-env`), never a command line. Decided before bring-up: a provider with no named
  secret or a missing key is `unimplemented` naming the secret (`error` with the spec's `model.required`), a key
  the provider refuses is `error`, a host with no `ai` part is `unimplemented`. It never falls back to mock. The
  record's `model` member says which model answered, or that only the ask is recorded. Run spec `model:` is now
  checked (`required`, `key_check`).
- **BREAKING for a consumer's setup hook or build:** the model keys are set on the leg step only, no longer on the
  whole platform job. A hook that read `OPENROUTER_API_KEY` must read it in its adapter instead.
- URL fixtures for roll (A1). `{url, sha256}` is https only, fetched before the clock (at most 512 MiB), digest
  checked, and extracted only inside the home (no absolute path, `..` or symlink; at most 100,000 entries and
  2 GiB unpacked). The `target` input may name one as `https://...zip#sha256=<hex>`.
- Fixture output (A7). The run spec's `fixture_out: {home, name, exclude}` packs a home the run created (`roll`
  or a topology node), after a run that passed, into a reproducible zip with a manifest (sha256, components,
  commit, run), uploaded as `harness-fixture-<job>`. Sockets always, and locks, pid files and logs by default, are
  left out. A fixture is not redacted: make it only from a throwaway identity.

- Leg suites read their reports (issue #13, B15 and C4). A suite on a platform leg names `report:` and `format:`
  (`native`, `agent`, `junit`, `json`) and is read by the same function as a mesh suite: each case's result goes into
  the leg's record, a SKIP is `unimplemented`, and the agent's CANNOT CERTIFY is `error`. A named report that is
  missing is `error`, with the suite's last lines. `format: exit` means the exit code is the verdict. It is the
  default on a leg with no report, so a spec without `report:` runs unchanged.
- **BREAKING:** a leg suite with `report:` and no `format:` is refused (before, the report was located and never
  read). Fix: add `format: exit` to keep the exit code as the verdict, or a format that reads the report.
  CIRISClient's `five_platform.yaml` (`flows`, `report: "{evidence}/flows.json"`) needs `format: exit`: its report is
  a JSON list, which `json` does not read.
- `format: exit` in mesh suites too, with no report (B1, M1): a check that writes none was an `error`.
- The log gate (H6, C5). The manifest's `log_gate` file, or a run spec's `log_gate:`, names `deny` and `allow`
  regexes and the logs to read in each place (`mesh:`, `roll:`, `legs:`; paths or globs with `{work}`-style slots).
  It runs after a mesh's suites, after a roll, after the built-in case, and on every platform leg before teardown
  (a leg's logs measured when the node starts, so earlier lines are not read). A deny line is `fail`, naming the
  file, the line number and the redacted line (`max_lines` 20 kept, `line_width` 300, the rest counted). A log it
  could not read is `error`. `resolve` refuses a pattern that does not compile, an empty `deny` and a gate that
  names no log.
- Model keys in mesh suites (L1, J). The mesh step that runs the suites gets `OPENROUTER_API_KEY`,
  `ANTHROPIC_API_KEY` and `DEEPINFRA_API_KEY`, named one by one; no other mesh step has a secret. `{model}` in a mesh
  suite is the run's `model` input.
- Containers a suite starts (D2, M2). `containers:` on a mesh suite lists docker names or `label=<key>[=<value>]`.
  They are registered for teardown before the suite's setup, removed when the suite ends, and removed again by
  teardown. Containers declared with no `docker` on the runner is `error` by name.
- A run in mode `gate` or `plan` takes a concurrency group of its own run, so it does not wait behind the
  repository's mesh (decision 6).

- `seat_peer_memory`: `reach: canonical` (CIRISHarness#2). No private seat; each throwaway starts as a shipped
  install does (no `--bootstrap`), so it dials the production canonical. Its arrival is read from its own metrics:
  `mesh_node_repl_started` >= 1, then `mesh_row_admitted` > 0 and quiet (`sync_quiet_s` 15, `sync_every_s` 2,
  `sync_cap_s` 600). Defaults in this mode: `churn` 8 and `per_peer_s` 30, since each peer makes the production
  seat serve a whole first sync; the record keeps the rows admitted in all. The harness takes no seat reading: the record says
  `seat: {readings: external}`, lists each phase's UTC start and end (and each wave's), and the memory step is
  `unimplemented` until the readings are attached. `reach` is `private` or `canonical`; anything else is refused by
  name. The returning legs, the seat restart and the seat tools are `unimplemented` by name in this mode.
- `ciris-harness churn attach --record <record> --readings <file.jsonl>`: checks the readings (malformed lines
  refused by number), reduces them with the private mode's code, matches them to the phases (a `label` wins), and
  judges the step as on a private seat. `pass` or `fail` only when the seat's own sessions over the window are
  within `session_tolerance_pct` (10) of the departed peers, else `unimplemented` with every number; a negative
  heap delta is never a pass. Writes `<record>.judged.json` beside the original, with both files' sha256; an
  existing judged file is refused unless `--force`. The run holds every phase, the settled window included, before
  teardown.
- A private seat's readings also keep the `data.replication_sessions` and `data.persist_ask` blocks when present.

## 0.3.0 (2026-12-11)

- A/B: `ab` and `ab_variant` run the same spec on two arms of the client, against the same server and seed. The
  run writes each arm's record, a comparison record and a side-by-side page. Each arm is held to the cap like any
  leg.
- Capture: `capture: stills` and `capture: clips` on platform legs, through the host's `still` and `record` parts.
  `capture: marketing` is a scene's stills and clips together, with a cut list and a contact sheet.
- Scenes: mode `scene` runs beats across devices, with pace, content, supplied media (by URL and sha256) and
  display names. A scene with devices on several runners is driven through a mailbox, with the optional secret
  `HARNESS_RENDEZVOUS_TOKEN`.
- `seat_peer_memory`: a seat-tools hook (`seat_tools`) run once on the settled seat, and a holdings record
  (`holdings`) per peer. A churn the run-time guard cuts short is `error` and says how many peers ran.
- Every third-party action in both workflows is pinned to a full commit SHA, and a test fails on a tag ref.
- Checkouts set `persist-credentials: false`; a test holds both workflows to that and to no `${{ }}` in a `run:`.
- Teardown: a process group that refuses SIGTERM (EPERM on macOS) no longer leaves the groups after it running.
- Mesh: a provider that returns no verdict is `error`, not `pass`.
- Verdict: the workflow passes every job's result and resolve's plan. A gate, mesh or platform job that failed, was
  cancelled, or was skipped when it should have run, and left no record saying why, is `error` by name.
- Resolve: a hand dispatch names only a `CIRISAI/<repo>[@<ref>]` consumer; any other owner is refused by name.
- Redaction: `Authorization: <scheme> <credential>`, cookies, URL passwords, and environment secrets named
  `*_KEY`, `*_PASS`, `*_PAT` or `*_PASSPHRASE` are redacted.
- Tests: each test session takes its own slice of the stub-node ports, so suites on one machine do not collide.
- A ruff lint job; `py.typed`; classifiers and project URLs; dependabot for the pinned actions.
- SECURITY.md, CONTRIBUTING.md and this file.
- Resolve: a roll fixture that is another run's artifact (`artifact`, `pick`, or a `target` naming one) is
  `unimplemented` by name, and no job runs: the workflow's token is `contents: read` and cannot download it. The
  example callers drop the `actions: read` grant that never reached the jobs.

## 0.2.1 (2026-12-11)

- Suite: a suite that leaves no report names its last output lines in the record.

## 0.2.0 (2026-12-11)

- Build: a consumer's pull request can test its own build. `server: build` or `build:<sha>` runs the manifest's
  `build.<component>.cmd` in a new `build` job, checks the output, and uploads it. The mesh and platform jobs install
  it. A build job that ends failed or cancelled with no record is an `error` by name.

## 0.1.6 (2026-12-11)

- Platform: the leg's first run looks at the app before planning, and takes the card mode from the host.

## 0.1.5 (2026-12-11)

- Mesh: local runs use the binary that `install` recorded. One suite can be run by name (with what it `needs`).

## 0.1.4 (2026-12-11)

- Retry: a Gradle retry refreshes dependencies instead of replaying the cached failure.

## 0.1.3 (2026-12-11)

- The consumer's tree is importable through `PYTHONPATH`, not a `sys.path` edit.

## 0.1.2 (2026-12-11)

- The consumer's adapters module is imported from the consumer's tree.

## 0.1.1 (2026-12-11)

- Resolve: a hand-dispatched caller's own inputs no longer fail resolve.

## 0.1.0 (2026-12-11)

- First release as its own repository: the engine extracted from CIRISClient's card runner as the `ciris_harness`
  package, and the reusable workflow `.github/workflows/harness.yml`.
- Manifest version 2, the components resolver, the native mesh provider with the `seat_peer_memory` case, and the
  server's `candidate-X.Y.Z-cN` tags accepted as candidates.
- The package's own tests on Python 3.10 and 3.13, and the wheel build.
