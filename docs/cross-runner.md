# Across runners

Back to the [README](../README.md).

Some claims need two machines on two networks: two nodes behind two NATs that find each other, or a Linux app
calling an Android app. The harness can put each device on a runner of its own, start them together, carry values
between them, and judge what they did together.

Two modes run across runners: a **scene** (beats, for recordings; [capture-and-ab.md](capture-and-ab.md)) and a
**dial** (this page). Both use the same mailbox and the same barrier. Neither needs a secret or a token.

## Where each device runs

A dial across runners is mode `dial` with no `topology`. (A dial with a `topology` is the one-runner native mesh, as
before: [mesh-job.md](mesh-job.md).)

| device | runs on |
|---|---|
| `platform: linux`, `windows`, `macos`, `android`, `ios` | that platform's leg (the `platform` job). One device per leg. |
| `platform: api` | a mesh chunk of its own, `node-<device>` (the `mesh` job), on its own runner. |

Resolve refuses, by name:

- two devices on one leg;
- a device on a platform the run has no leg for;
- a leg that runs no device;
- a device with no `platform`;
- a dial where some devices name a `destination` and some do not.

A node on its own chunk starts as a shipped install starts: no `--bootstrap`, so it dials the canonical, and meets
the other devices across their networks. Its owner session is its console claim.

## What the devices do

**With a plan.** When every device names a `destination`, the cards plan the dial (`card_dial.py`), and resolve
refuses a dial they cannot plan. The first device in the dial's order is the **coordinator**. It walks the whole
plan. Every other device is a **worker** that performs its own steps: an app through its automation server, a node
through `api_device`. Steps and the values they read travel through the mailbox.

**Without a plan.** When no device names a destination, each place runs the spec's suites with its own
`{device}`, `{node_url}`, `{inputs}` and `{outputs}`. This is how CIRISAgent's `nat_peer` and `cross_platform_chat`
tools run: as suites, one on each runner.

## The mailbox

A GitHub runner takes no inbound connection, so places cannot reach each other directly. The mailbox is the run's
own artifacts. A message is one small artifact. A place reads by listing the run's artifacts.

### Why no token is needed

GitHub gives every job a credential for its own run's artifacts. It is the one `actions/upload-artifact` and
`actions/download-artifact` use. A job has it whatever the caller granted: `contents: read` is enough, and the
caller passes nothing. Nobody creates it or rotates it. It is the job's own and expires with it: in the self-test
a job with a 55-minute limit held one good for 65 minutes, and a job with a 15-minute limit one good for 25.

The runner gives that credential to actions and not to `run:` steps. So this repository has a small action,
`.github/actions/runtime-env` (one file of JavaScript, no dependencies). It returns the credential as step
outputs, and the workflow passes them to the steps that use the mailbox:

| job | step that holds the credential |
|---|---|
| `resolve` | the probe: one call that asks whether the artifacts answer |
| `mesh` | a node chunk's hold step |
| `platform` | a leg's run step |
| `verdict` | the sweep that deletes the run's mail |

No other step holds it. Resolve reads what the probe found and never holds it. These steps run only in a dial or a
scene, and none of them can fail a job: if the action or the probe breaks, the run says why and takes the fallback
below, or ends `unimplemented`.

A reusable workflow cannot use an action from its own repository by a `./` path, because that path is read from the
caller's checkout. `harness.yml` takes the action by commit instead:
`CIRISAI/CIRISHarness/.github/actions/runtime-env@<commit>`. A test holds that commit to the action in the tree.
A repository that restricts which actions may run (Settings, Actions, "Allow select actions") must allow
`CIRISAI/CIRISHarness/*`. The same setting already has to allow the reusable workflow itself.

### How a message travels

- A message is the artifact `harness-mail-<box>.<place>.<number>.<key hash>`. The box is the run and its attempt, so
  a re-run never reads the last attempt's mail. An artifact cannot be replaced, so every write has a new number.
- Its body is a zip of one file, `mail.json`. It is kept one day, the least GitHub allows.
- A write returns only after GitHub stored the artifact. So nothing is sent twice: a ready mark, a step, a result
  and a stop are one artifact each.
- A read lists the run's artifacts, at most once a second while mail is moving and once every 5 seconds while it
  is not, and fetches only the newest message for the key it wants. So a reader sees a write within one interval.
- GitHub allows a job 500 artifacts. The mailbox stops a job at 450 messages and says so by name.
- The verdict job deletes every `harness-mail-*` artifact of the run, whatever happened. What it cannot delete it
  names in a warning.

A place that cannot write or read the mailbox ends in `error`, naming the call and the HTTP status (for example
`ListArtifacts: HTTP 403`). A read that fails is tried again for up to two minutes. A refused credential (401, 403,
404) is an error at once. A read waits no longer than the time it was given, plus at most one request of 5 seconds,
so a mailbox that stops answering cannot hold a leg past its deadline.

Measured on GitHub's runners (the self-test below; Linux, macOS and Windows): over three runs, places waited 144
times for a message they expected. Half of the messages came within 0.8 seconds and nine in ten within 2.9. The
slowest eight took 3.3 to 15.2 seconds. Two things make a slow one: a place that has seen no mail for a while lists
only every 5 seconds, and one write took about ten seconds on a slow runner. Three places traded three rounds of
ping and pong with each other in 11 to 22 seconds after the barrier. These are what three runs showed, not limits.

### The fallback: one issue

The named secret `HARNESS_RENDEZVOUS_TOKEN` still works, and is now optional: a fine-grained token with Issues read
and write on the consumer's repository only. Resolve takes it only when the artifacts do not answer and the caller
passed it. The mailbox is then one issue in the consumer's repository, opened by resolve and emptied and closed by
the verdict job. A caller that already set the secret can leave it in place, or remove it.

With neither, a dial or scene across runners ends `unimplemented`. The message says why the artifacts did not answer
and names the secret.

The resolve record says which mailbox the run uses and why (`resolved.mailbox`: `kind` and `why`), the resolve
summary has a `mailbox:` line, and every place's record names it (`cross.mailbox`).

| | the run's own artifacts (what the harness does) | one issue, with the named secret (the fallback) |
|---|---|---|
| Secret | None. | One, created and rotated by a person. |
| What the caller grants | Nothing more than `contents: read`. | Nothing more than `contents: read`; it passes the secret. |
| Who can write to it | Only the run's own jobs. | Anyone who may comment on the issue. On a public repository that is any signed-in user. |
| Who can read it | Anyone who may read the repository's artifacts. On a public repository that is any signed-in user. | Anyone who may read the repository's issues. On a public repository that is anyone. |
| Speed of one message | Half within 0.8 s, nine in ten within 2.9 s, the slowest 15 s; measured over three runs. | 1 to 3 s, estimated; it has not run under a real token. |
| Limit | 500 artifacts a job (GitHub's). | The token's hourly API budget. |
| What is left afterwards | Nothing: the artifacts are deleted. | A closed, empty issue for each run, and the notification emails GitHub sent for each comment. |
| Interface | Internal to GitHub, not documented. See below. | GitHub's documented REST API. |

### What travels is not private

Neither mailbox encrypts. A message is plain JSON. The issue mailbox always posted values in the clear, in comments
that anyone could read on a public repository. The artifact mailbox is no worse and a little better: reading an
artifact needs a signed-in user, nothing is emailed, and the artifacts are deleted when the run ends.

So nothing that travels may be a secret, and the harness refuses one by name (see "Values between runners"). The
worked example below sends the contact codes of throwaway test nodes. Send nothing a stranger could misuse while
the run is live.

The issue mailbox also reads the newest comment with a key whoever wrote it. On a public repository a stranger who
finds the issue during the run can write a step or a value. The artifact mailbox takes writes only from the run's
own jobs.

### The limit: an internal interface

The mailbox calls GitHub's results service the way GitHub's own artifact actions do (`actions/toolkit`,
`packages/artifact`). That interface is not documented and GitHub may change it without notice.

- `.github/workflows/mailbox-selftest.yml` runs the mailbox on real runners every day, by hand, and on a push that
  changes the mailbox, its action or a workflow that carries it.
  Three places on Linux, macOS and Windows meet at a barrier and trade values from one long-running process each.
  Two more do the same inside a called workflow. A last job deletes the run's mail and fails if any is left. It
  grants `contents: read` and passes no secret. It also prints what the service answers to each call, so the day
  it goes red the log shows what moved.
- If the interface changes, a consumer sees it in the resolve job. The probe fails, and the resolve summary and
  record say which call failed and with what HTTP status. A caller that passes
  `HARNESS_RENDEZVOUS_TOKEN` then runs on the issue mailbox. A caller that does not gets `unimplemented`, by name.
  No run fails silently and no other mode is touched.
- If it changes in the middle of a run, the place that notices ends in `error`, naming the call and the status.

An earlier version of this page rejected artifacts for two reasons. Both were wrong. Reading another run's
artifacts through the REST API needs `actions: read`; a run reading its own does not, and this workflow's verdict
job has always downloaded the legs' records that way. And a running process can upload an artifact, once it is
given the credential.

A caller passes nothing for the mailbox. To keep the fallback, it passes the secret like the others:

```yaml
    secrets:
      HARNESS_RENDEZVOUS_TOKEN: ${{ secrets.HARNESS_RENDEZVOUS_TOKEN }}
```

## The barrier

Every place says it is ready and waits for every other one before its mesh clock starts. A leg waits after `install`.
A node chunk waits before its node boots. An emulator can take 20 minutes longer than a desktop; without the barrier
the fastest place's mesh time would run out while it waited. The wait counts as bring-up, within its 45 minutes. A
place that never comes is an `error`, by name, and the place that waited starts no node.

## Values between runners

Two nodes on two runners need each other's contact code or address before they can meet. A suite carries small
named values through the mailbox:

```yaml
suites:
  announce: {cmd: "python3 -m tools.qa_runner.nat_peer announce --node {node_url} --out {outputs}",
             format: exit, outputs: [contact]}
  meet:     {cmd: "python3 -m tools.qa_runner.nat_peer meet --node {node_url} --in {inputs} --report {work}/r.json",
             format: json, report: "{work}/r.json", inputs: [contact], needs: [announce]}
```

- **`outputs`**: the suite writes one file per name into `{outputs}`. After it ends, each value is checked and put on
  the mailbox.
- **`inputs`**: before the suite starts, each name is waited for (up to 15 minutes, and never past the mesh deadline).
  It is written into `{inputs}` as `<name>` and, per device that published it, `<name>.<device>`.
- Publish and consume in separate suites, as above. A suite that waits for an input before publishing its own output
  would wait for the other side, which waits for it.
- A value is at most 4096 bytes of text. Its name is a lower-case id. It is never a secret: a name the redaction rules
  call a secret, or a value they would hide (a bearer, `token=...`, a known secret's value), is refused by name and
  not published.
- An input nobody published is an `error` naming it. Every value published and consumed is in both places' records.

## How the nodes reached each other

With `nat: {claim: direct}`, each place records what its node said about its links:

- the API: `GET /v1/federation/metrics`, `data.host.direct_links` (a count);
- the node's log: `direct link ESTABLISHED` and `stays on the relay` lines (a node chunk has the log; an app's leg has
  it when the host puts its path in `leg.info["node_log"]`).

No route says per peer whether a link is direct, so the record keeps what the node said and where. The claim is:

- `pass` only when the node itself reports a direct link (a count of at least one, or an ESTABLISHED line);
- `fail` when the node reports none (a count of zero, or only relay lines);
- `unimplemented` when the node said nothing either way. The harness does not guess.

## A joint check

Some claims no single place can judge: "one punched link on both sides, and only after mutual", "a frame A sent
was decoded by B". A joint check runs in the verdict job, after every place, over all their evidence:

```yaml
joint:
  direct_links:
    cmd: "python3 tools/qa_runner/check_direct_links.py --records {records} --out {work}/r.json"
    format: json
    report: "{work}/r.json"
    needs: [a, b]                       # or {a: "suite meet", b: "suite meet"}
```

- `{records}` is every job's downloaded records. A node chunk's node logs are under it (`mesh-node-<device>-logs/`).
  `{evidence}` is the legs' evidence. `{work}` is the check's own directory.
- The command is an argv, run in the consumer's checkout, at most `timeout_minutes` (10 by default, 30 at most).
- Its report is read like a suite's: `native`, `agent`, `junit`, `json` or `exit`.
- `needs` names the places that must have got far enough. A list: each device's record says `pass`. A mapping: that
  row of the device's record (`suite meet`, `nat`, `dial (worker)`) says `pass`.
- A place with no record makes the check an `error`, by name. A place that did not get far enough makes it
  `unimplemented`, by name, and the command does not run. CIRISAgent's chat step records `not_run` and exits 0 in
  that case, which reads as green; the harness does not.
- Each check writes `joint-<name>.json`, and the verdict counts it. A planned check with no record is an `error`.

## The verdict

Every place resolve planned is accounted for by name: each leg, each node chunk (`node-<device>`), each joint check.
A place with no record is an `error`, even when another place left a red one.

## A worked example: CIRISAgent's cross-NAT pair

[`examples/agent/cross_nat_pair.yaml`](../examples/agent/cross_nat_pair.yaml) and its caller
[`examples/agent/cross-nat-pair-caller.yml`](../examples/agent/cross-nat-pair-caller.yml):

1. A resolve step asks whether the run's artifacts answer. Resolve sees mode `dial`, no topology, devices `a` and
   `b` with `platform: api`, and a mailbox. It plans two mesh chunks, `node-a` (coordinator) and `node-b` (worker),
   and the joint check `direct_links`.
2. A resolve step writes the mailbox's address: the run and its attempt.
3. Each chunk, on its own runner, installs the server (a release, or the wheel by sha256), waits at the barrier, and
   boots one node that dials the canonical.
4. `announce` publishes each node's contact. `meet` waits for the other's, and runs the agent's `nat_peer` half: the
   request, accept, the pair room, messages each way, files, calls.
5. Each chunk records its node's direct-link count and log lines, and judges `nat: direct` from them.
6. The verdict job downloads the records and runs `check_direct_links.py` over both nodes' logs. One-sided links
   fail it.
7. The verdict job deletes the run's mail and merges both chunks, the joint check and the resolve record.

[`examples/agent/linux_android_chat.yaml`](../examples/agent/linux_android_chat.yaml) is the five-platform chat:
the Linux leg and the Android leg, each running the agent's chat half as a suite, trading contacts, with a joint
check over both sides' results.

## What has run, and what has not

The tests drive every rule above with fakes: an in-memory mailbox, a fake of GitHub's results service, a fake node,
a fake planner, fake legs and subprocesses. The artifact mailbox itself runs on real runners in the self-test, on
three operating systems and through a called workflow.

**A scene across two real runners has run.** CIRISClient's `ux_before_add_device` (a Linux desktop to `new_id`,
then an Android phone to `add_device` of it; CIRISClient#472), through `harness.yml`, with `contents: read` and no
secret:

| run | engine | what happened |
|---|---|---|
| [49217281534](https://github.com/CIRISAI/CIRISClient/actions/runs/49217281534) | v0.9.0 | The probe, the barrier, the coordinator, the worker and both clips worked. Failed at step 35 of 66: a control below the fold of a phone's long step (fixed in the driver). |
| [49221559712](https://github.com/CIRISAI/CIRISClient/actions/runs/49221559712) | v0.9.0 and the fixes | The plan passed, 66 of 66. The consumer's Android recorder could not join a clip longer than 180 s (fixed there). |
| [49226253460](https://github.com/CIRISAI/CIRISClient/actions/runs/49226253460) | v0.9.0 and the fixes | Green, with `capture: marketing`: both clips verified, seven stills, the worker's own step timings in its record. |

What those runs showed:

- **The probe in `harness.yml`** answered each time ("the results service answered ListArtifacts").
- **The barrier** held the faster leg for 292, 166 and 367 seconds while the other built its app and booted its
  emulator. Both mesh clocks then started within seconds of each other.
- **The nodes met through the canonical.** Each leg's host started its node as a shipped install starts
  (`canonical_hints=2`), and the phone's request reached the desktop's node. Afterwards the phone's node reported
  one direct link (an observation; no claim was made).
- **One step for a worker costs about 2 to 9 seconds**, where the self-test found half of single messages within
  0.8 seconds. Over 26 steps it was 3.3 to 7.6 seconds in the second run and 1.9 to 9.3 in the third. A step is a
  write, a read, a write and a read, and in a paced scene each reader has backed off to one listing every few
  seconds by the time the next message is written. The coordinator's record therefore times a worker's steps with
  the mailbox in them. The worker's own record has the steps as its driver timed them (about 4 seconds for the same
  26 steps).
- **Each place wrote about 30 messages** for a scene of 66 steps with 26 on the worker (a ready mark, a hello, one
  per step and one per result, a stop), far under the 450 a job may write. This is counted from the plan; the mail
  itself was deleted.
- **The sweep left no mail** in any of the three runs' artifacts ("rendezvous close: the artifacts mailbox is
  empty").

The same mailbox carries one more kind of run, with no app in it: `ciris-harness server call_part`
([server.md](server.md), "A call measured on several machines") puts a share of one call's people on each of several
runners, Linux, Linux on ARM and Windows, and `.github/workflows/call-parts.yml` runs it. Its messages are few (who is
where, the room, each call's times), so a job's 450 are far away.

These have not run yet:

- a dial across runners (a scene is a dial cut into beats, so the coordinator and the worker are the same; the
  suites, the values between runners and the joint check are not);
- more than two places, and a node chunk beside a leg;
- an A/B of a scene across runners (each arm its own group on the mailbox);
- two runners whose NATs are known, and the `nat: direct` claim;
- the issue mailbox under a real token;
- CIRISAgent's `nat_peer` and `cross_platform_chat` as suites, and its `check_direct_links.py` as a joint check.
