# Across runners

Back to the [README](../README.md).

Some claims need two machines on two networks: two nodes behind two NATs that find each other, or a Linux app
calling an Android app. The harness can put each device on a runner of its own, start them together, carry values
between them, and judge what they did together.

Two modes run across runners: a **scene** (beats, for recordings; [capture-and-ab.md](capture-and-ab.md)) and a
**dial** (this page). Both use the same mailbox, the same barrier and the same secret.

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

A GitHub runner takes no inbound connection, so places cannot reach each other directly. Every runner can reach the
GitHub API. One issue in the consumer's repository is the run's mailbox: the resolve job opens it, every place reads
its address, and the verdict job deletes its comments and closes it, whatever happened.

Writing to an issue needs a token with that right. The harness takes a named, optional secret,
`HARNESS_RENDEZVOUS_TOKEN`: a fine-grained token with Issues read and write on the consumer's repository only.

| | job permission `issues: write` | the named secret (what the harness does) |
|---|---|---|
| New secret | None. | One, created and rotated by a person. |
| Callers | A called workflow cannot hold more than its caller grants, so every caller would have to grant `issues: write`, including those that never run across runners. | Nothing changes for a caller that never runs across runners. |
| Where the right sits | In every job's token, including the jobs that run the consumer's build and suites. | Only in the steps that use it: opening the mailbox, each leg's run step, each node chunk's hold step, closing the mailbox. |

Without the secret, a dial or scene across runners ends `unimplemented`, naming the secret.

Two other ways were looked at and left out. Run artifacts need `actions: read`, which a called workflow cannot ask
for without breaking every caller that grants less, and a step uploads them, not a running process. The nodes
themselves could carry the values once they have met, but the values are what they need in order to meet.

A caller passes the secret like the others:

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

1. Resolve sees mode `dial`, no topology, devices `a` and `b` with `platform: api`, and the secret set. It plans two
   mesh chunks, `node-a` (coordinator) and `node-b` (worker), and the joint check `direct_links`.
2. A resolve step opens the mailbox issue.
3. Each chunk, on its own runner, installs the server (a release, or the wheel by sha256), waits at the barrier, and
   boots one node that dials the canonical.
4. `announce` publishes each node's contact. `meet` waits for the other's, and runs the agent's `nat_peer` half: the
   request, accept, the pair room, messages each way, files, calls.
5. Each chunk records its node's direct-link count and log lines, and judges `nat: direct` from them.
6. The verdict job downloads the records and runs `check_direct_links.py` over both nodes' logs. One-sided links
   fail it.
7. The verdict merges both chunks, the joint check and the resolve record. The mailbox is closed.

[`examples/agent/linux_android_chat.yaml`](../examples/agent/linux_android_chat.yaml) is the five-platform chat:
the Linux leg and the Android leg, each running the agent's chat half as a suite, trading contacts, with a joint
check over both sides' results.

## What has not run yet

The tests drive every rule above with fakes: an in-memory mailbox, a fake node, a fake planner, fake legs and
subprocesses. These have not run yet:

- two real runners behind two NATs, and the issue mailbox under a real token;
- a node started as a shipped install on a runner, reaching the canonical;
- CIRISAgent's `nat_peer` and `cross_platform_chat` as suites, and its `check_direct_links.py` as a joint check.
