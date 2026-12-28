# `ciris-harness call-matrix`: your own clients in a call, cell by cell

Two real `ciris-server` nodes on one machine, a room between their owners, and YOUR clients in a call in that room:
one on each node, one thing varied per cell, each cell judged by what the other end measured. The engine brings up
the nodes and the room, runs your command, and prints and records the board. Your command is the clients.

```sh
ciris-harness call-matrix --node-binary B --work DIR                                   # every cell, in one call
ciris-harness call-matrix --node-binary B --work DIR --cells audio_only,screen_share   # some of them
ciris-harness call-matrix --node-binary B --work DIR --call-per-cell                   # a call per cell, made again at once
ciris-harness call-matrix --node-binary B --work DIR --call-per-cell --wait-between-calls 20
```

For node-only checks of a call (what a node tells a client about a ring, a live call and a link), see
`call_contract` in [server.md](server.md). They need no client.

## What is the engine's and what is yours

| the engine | you |
|---|---|
| starts two nodes, claims them, links their owners by contact code, opens the room | the command that runs two clients |
| writes the spec file and sets its path in an environment variable | read the spec file, run the cells it names |
| runs your command in your directory, with a time limit | write the results file |
| reads the results file; prints and writes the board and the run record | the list of cells, and of what your matrix does not cover |
| stops the nodes and deletes the spec file, however the run ends | |

Nothing in the engine knows a build tool. The command, its directory, the variable's name and the cells come from
your manifest or from flags.

## The manifest member

`call_matrix` in `ciris-harness.json`, a manifest version 2 member:

```json
"call_matrix": {
  "title": "desktop, two nodes",
  "cmd": "./gradlew -q :shared:desktopTest --tests *CallMatrixTest* --rerun",
  "cwd": "client",
  "spec_env": "CIRIS_CALL_MATRIX",
  "setup": "call_setup",
  "again": "call_again",
  "cells": [
    {"name": "call_setup", "what": "both join one call and each sees the other"},
    {"name": "audio_only", "what": "each hears the other's tone at its pitch and level"},
    {"name": "call_again", "what": "with --call-per-cell: every call made after another connects the two again"}
  ],
  "not_run": [
    {"name": "a real camera and microphone", "why": "opening one asks the person for permission"}
  ]
}
```

| key | meaning |
|---|---|
| `cmd` | One command line, run without a shell (so no `&&`, `|` or `>`). Required. |
| `cwd` | Where it runs: a directory relative to the manifest, inside it. Default: the manifest's directory. |
| `spec_env` | The variable your command reads the spec file's path from. Default `CIRIS_CALL_MATRIX`. A name starting with `CIRIS_HARNESS_` is refused: those are the manifest's own overrides. |
| `title` | One line for the board's heading. |
| `cells` | The matrix, in the order it is run and printed: `{name, what}`. A name is lower case, digits and `_`. Required. |
| `setup` | The cell that is the call itself. It is a row of every run, your command reports it without being asked, and `--cells` cannot name it. |
| `again` | The cell a call-per-cell run adds: of the calls made again, how many connected. It is a row of such a run and of no other, and is never asked for by name. |
| `not_run` | What the matrix does not cover: `{name, why}`. Printed with every run, so a reader does not take the matrix for more than it is. |
| `requires_env` | The variables your command cannot do without, by name: `["ANDROID_HOME"]`. One that is not set stops the run before any node starts (exit code 2, "not run: ANDROID_HOME is not set"), so a missing toolchain is not read as failed cells. Their values are neither read nor recorded. |

Every wrong member is refused by name before a node starts (exit code 2). An older engine refuses a manifest that
has this member, by name, as it does any member it does not know.

Without a manifest, or to replace its command for one run, the same comes from flags: `--cmd`, `--cwd`,
`--spec-env`, and `--cells` (then required, and the whole matrix).

[`examples/client/ciris-harness.json`](../examples/client/ciris-harness.json) carries CIRISClient's member.

## Flags

| flag | meaning |
|---|---|
| `--node-binary B` | The `ciris-server` both nodes run. |
| `--work DIR` | This run's directory: node homes and logs, the board, the record. |
| `--cells a,b` | Only these cells. An unknown name is refused, not skipped. |
| `--call-per-cell` | Each cell in a call of its own, made again in the same room. Default: every cell in one call. |
| `--wait-between-calls S` | With `--call-per-cell`: seconds between one call being left and the next being made. Default 0. Without `--call-per-cell` it is refused, not ignored. |
| `--timeout S` | Seconds your command may take, a wait for a lock included. Default 1800. |
| `--keep` | Leave the node homes for a look. The nodes are stopped and the sessions deleted either way. |
| `--wrap "CMD"` | Words put before your command, such as a lock that lets one heavy build run at a time. |
| `--manifest PATH`, `--cmd`, `--cwd`, `--spec-env`, `--record PATH` | Where the member comes from, and where the record goes (default `DIR/record.json`). |

## The spec file (schema 1)

JSON, at the path in the variable `spec_env` names. Your command reads it once.

| key | value |
|---|---|
| `schema` | `1`. |
| `a`, `b` | `{"url": <a node's HTTP API>, "token": <an owner session on it>}`. One client on each. |
| `room` | The room both owners are members of. |
| `cells` | The cells to run, by name. Your `setup` and `again` rows are never in it. |
| `results` | Where to write the results file. |
| `call_per_cell` | `false`: every cell in one call. `true`: each cell in a call of its own. |
| `wait_between_calls_s` | With `call_per_cell`, seconds from one call being left to the next being made. |

A reader must accept keys it does not know: a later engine may add one without a new schema number. A change a
reader has to follow gets a new number.

The file holds two owner sessions. It is created readable by its owner only (mode 0600), it is deleted when the run
ends, however the run ends, and the sessions stop working when the nodes stop. Do not print them or copy the file.

## The results file (schema 1)

JSON, written by your command at the path the spec file's `results` names. The file is already there when your
command starts, empty and readable by its owner only: write into it, and what you write stays that private. A file
still empty at the end is a command that wrote no results.

```json
{"cells": [
  {"name": "call_setup", "status": "ran", "seconds": 3.1, "measured": {"A sees B after": "2.4 s"}},
  {"name": "audio_only", "status": "failed", "seconds": 41.0,
   "failure": "waited 40 s for B to hear 100 frames from A (heard 3)", "measured": {"heard": "3 frames"}}
]}
```

| key | value |
|---|---|
| `name` | A cell of the matrix. One entry per cell. |
| `status` | `ran` (it ran and saw what the cell names) or `failed` (it did not). No other word. |
| `failure` | For `failed`: what failed, in a sentence. |
| `seconds` | How long the cell took. Optional. |
| `measured` | `{label: value}`, printed under the row. Optional. |

Your command decides what a cell needs to see. The rule it must keep: wait for the thing itself, and when the wait
runs out report `failed` with what was waited for and what came. A wait that runs out is never `ran`.

## The board

One row per cell of the matrix, then your `not_run` rows, then anything that went wrong with the run itself:

```
call matrix: desktop, two nodes (ciris-server 0.7.1), every cell in one call

  ran      call_setup (3 s): both join one call and each sees the other
  FAILED   audio_only (41 s): each hears the other's tone at its pitch and level
           what failed: waited 40 s for B to hear 100 frames from A (heard 3)
           heard: 3 frames
  error    screen_share: asked for, and the consumer gave no result for it
  not run  echo: not asked for in this run
  not run  a real camera and microphone: opening one asks the person for permission

1 ran, 1 failed, 1 error, 2 not run: error
```

| word | when |
|---|---|
| `ran` | Your command reported `ran`. The only pass. |
| `FAILED` | Your command reported `failed`. A wait that ran out is one of these. |
| `error` | The run cannot say. A cell asked for and not in the results; a cell reported twice, with another status word, or not in the matrix; no results file, or one that is not JSON; the command ran out of `--timeout` or did not start; the command exited non-zero though no cell it reported failed; the nodes did not come up, or one could not be stopped. |
| `not run` | Not asked for in this run (`--cells`), the `again` row of a one-call run, or one of your `not_run` rows. |

The exit code is 1 when any row is `FAILED` or `error`, 0 otherwise, and 2 when the run was refused before a node
started. The record's verdict is one of the engine's four: `error` over `fail` over `unimplemented` (`--cells` left
some of the matrix out and what was asked for ran) over `pass`. A part of the matrix is never a `pass`.

## What a run leaves in `DIR`

| file | content |
|---|---|
| `board.txt` | The board. |
| `record.json` | The run record: the engine's name and version, the server's version and the binary's sha256, the command, the directory it ran in (`cwd`, in full; `cwd_in_manifest` when the manifest named it, `cwd_from` otherwise `--cwd`), every row, the verdict. `ciris-harness verdict` reads it like any other record. |
| `results.json` | Your command's results file, as written. |
| `consumer.txt` | Your command's output, with any session replaced. Mode 0600. |
| `pair.txt` | The output of bringing the two nodes up. Mode 0600. |
| `mesh/<node>/node.log` | Each node's log. `mesh/report.json` is the pair's own report; `mesh/teardown.json` is what stopping them did. |

The spec file, `results.json`, `consumer.txt` and `pair.txt` are made new for each run, mode 0600 from before
anything is written to them: a file of the same name left in a reused `DIR` is removed, never written over.

Never left: the spec file, the session files. Every file in the table is read once more when the run ends, however
it ends, and any session found in it is replaced. Left only with `--keep`: the node homes, which are a node's own
store and are not read.

## The nodes

They are this run's own, made by the package's scenario `pair_room`
(`ciris-harness server pair_room --keep --mint-key-ids`, [server.md](server.md)): each gets a key label minted for
the run and a home under `DIR`, and neither is given a bootstrap, so a real install on the same machine is not
touched and no other host is dialled. They are stopped by the engine's own teardown: a node that ignores the first
signal is killed after 30 s. Only a process whose command line names this run's node directory is signalled; one
that does not (a number left in a file by a run that was killed, and since given to another program) is left alone,
with its home and its pidfile, and the run is then an `error` that names it; a later run on the same `DIR` refuses
to start over it. A node that is still there 10 s after it was killed is an `error` on the board too, named with
the row `mesh/teardown.json` has for it; the run exits 1 whatever its cells did. Its home is deleted like the
others' and its pidfile is kept, so a later run on the same `DIR` looks at that process again and does not start
while it is there. That check needs process groups and `ps`. Where there are none the matrix refuses to start, with
exit code 2, before anything is launched: on Windows (CIRISHarness#66), and in a container with no `ps` (install
procps). Ports come from the server scenarios' band (4600 to 4799, `HARNESS_PORT_LO`
and `HARNESS_PORT_HI`), so do not run it beside another `ciris-harness server` run on the same band.

On macOS a node keeps a wrapper key for its store in the login keychain, under its key label; the node's log says
so. With a minted label that item is the run's own and no real install's, and nothing removes it when the run ends:
each run leaves two for each node. The engine does not read or change the keychain.

## What it does not prove

- Anything your cells do not measure. The engine reads statuses; it does not look at media.
- More than two clients, a relay, or a link that is not loopback.
- That a row marked `ran` in a one-call run survives a call set up again: that is `--call-per-cell`.
