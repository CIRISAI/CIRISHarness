# The case `seat_peer_memory`

A built-in case of the native provider: does a seat's memory grow with the number of peers that ever connected (CIRISEdge#1117)? Back to the [README](../README.md).

Does a seat's memory grow with the number of peers that ever connected? `peer_churn.py` runs the server's own case
(CIRISServer `next/0.6.8` f67af51b, `stage_churn` + `stage_seat_memory`) on the native provider, with the same waits,
samples and option names:

- **The seat**: one node, a private root (`--bootstrap none`), claimed. Its heap is read first (the baseline).
- **The peers**: `churn` throwaways (default 200), `churn_wave` at a time (8). Each gets a fresh home under the work
  directory and boots bootstrapped only to the seat's loopback transport. Any other bootstrap is refused before the
  process starts. Each is claimed by a fresh person and announces. The case then waits (60 s, every 2 s) until the
  seat answers 200 on `GET /v1/federation/peers/<its key>`. This is the server's arrival signal: the node has no
  sync-complete signal. Then the peer is SIGKILLed and its home is deleted. Its log is kept.
- **The readings**: `GET /v1/node/diagnostics/memory` (`mallinfo2.uordblks`, `hblkhd`, `proc.RssAnon`) and
  `GET /v1/federation/metrics` (sessions started, ended and live, and kept-session gauges when the node has them).
  They are taken at the baseline, every `sample_every` peers (at the first wave boundary past each multiple), after
  the last peer, and after `settle` seconds. Each reading has its wall time, mesh time and peer count.
- **The verdict**: `fail` when the settled heap still holds more than `peer_heap_kb` (64) KiB per peer that has gone,
  or when a reading while peers come and go exceeds the baseline by more than `connected_heap_mb` (48) MiB. The
  record names the KiB per peer either way. `error` when fewer than nine in ten peers arrived. `mallinfo2` is glibc's
  count, so on macOS (or any non-gnu build) the case is `unimplemented`, naming the OS. The `ps` resident size is
  recorded there, but only as a number.
- **Known red**: `known_red: [{case: seat_peer_memory, issue: CIRISEdge#1117, versions: ["0.6.7"]}]` in the run spec
  (or the manifest's `known_red` file). On a listed version a failing memory step is listed still red and does not
  fail the run; `include_known_red` makes it a fail. A passing one is `fixed`, which is a fail under `strict`: take
  the mark off. Both appear in the workflow's `known_red` output.
- **Returning peers**: `returning` (3) homes are kept. They come back after the settle and again after a seat
  restart. Each must be known to the seat again, in session with it again, and quiet. The leg the issue asks for (the
  running seat drops a gone peer's state on demand) is `unimplemented` by name: no route forces it and no gauge shows
  it. Asking for that leg (`return_after_drop: true`) makes the case `unimplemented`.
- **The cap**: `resolve` estimates the case's mesh time. It adds the seat, `churn x per_peer_s`, the settle and the
  returning legs. It refuses a `churn` that does not fit and says how many peers would. At `per_peer_s` 1.0 that is
  840 peers in 20 minutes. That figure is three times the server's Linux bench (0.335 s per peer at wave 8). This
  Mac measured 0.15.

## Two optional steps

A run can add two steps. Each names a function in the consumer's own code, as `package.module:function`. The
workflow puts the consumer's checkout on PYTHONPATH. The mesh job imports the function by name before the seat
boots. `resolve` checks the name's shape but never imports it.

**The seat tools.** `seat_tools` names `walk(pid: int, args: list[str]) -> dict`. The harness calls it once. It runs
on the settled seat, after the settled reading and before the returning legs restart the seat. It gets the seat's
pid and `seat_tools_args`. It may take up to `seat_tools_timeout_s`. Its dict goes in the record as
`seat_tools.result`. The server's heap walker reads `/proc`, so it works on Linux only.

A walk can fail: it cannot be imported, it raises, it times out, or it returns something that is not a dict. The
record then has `seat_tools.ok: false` and a short `seat_tools.error`. The case's verdict does not change, unless
`seat_tools_required` is true. Then the case is `error`.

**The holdings.** `holdings` names `holdings(home: Path) -> dict[str, list[str]]`. It maps each family to its ids.
It reads the peer's store and changes nothing. The harness polls it on each peer that arrived, before that peer is
killed. It samples every `holdings_every_s`. The peer is quiet when its total count has not changed for
`holdings_quiet_s`. The harness gives up at `holdings_cap_s`.

Each peer's row gets `holdings`: its `families`, its `count`, `quiet_after_s`, whether it was `capped`, and how many
`samples` it took. If the probe fails on a peer, that row has `holdings.error` instead. The holdings are a record,
not a verdict. One exception: if the probe cannot be imported at all, the case is `error`. The record the run asked
for cannot exist.

| setting | default | allowed |
|---|---|---|
| `seat_tools` | `""` (none) | `package.module:function` |
| `seat_tools_args` | `[]` | a list of strings |
| `seat_tools_timeout_s` | 30 | more than 0, at most 600 |
| `seat_tools_required` | false | true or false |
| `holdings` | `""` (none) | `package.module:function` |
| `holdings_quiet_s` | 10 | more than 0, at most 900 |
| `holdings_every_s` | 2 | at most `holdings_quiet_s` |
| `holdings_cap_s` | 180 | at least `holdings_quiet_s`, at most 900 |

A `seat_tools_*` or `holdings_*` setting without its function is refused. It would do nothing.

**The cap with these steps.** The estimate uses the expected cost. A quiet store takes `holdings_quiet_s` plus one
sample, so each wave adds `holdings_quiet_s + holdings_every_s` (12 s at the defaults). The peers of a wave poll at
the same time. The seat tools add `seat_tools_timeout_s` once. At the defaults, 200 peers with holdings need about
860 s. They fit 20 minutes.

The worst case is checked while the case runs. Before each wave, the harness asks for enough time left for that
wave with its holdings at the cap, then the settle, the seat tools, the returning legs and a 30 s teardown margin.
If that time is not left, the churn stops there. The case is then `error`, never a pass. The record's `stopped`
says how many of the asked peers ran, how much time was left, and how much was needed.

## The production seat: `reach: canonical`

`reach` is `private` (the default, all of the above) or `canonical`. Any other value is refused by name.

**What runs.** With `reach: canonical` the harness boots no seat. Each throwaway starts as a shipped install
starts: `ciris-server --home <home> --listen 0.0.0.0:<port>`, with no `--bootstrap`. It therefore dials the canonical
seats of the genesis in force, which is the production canonical. The port is the throwaway's own, so a wave fits on
one runner. The bind address is the shipped default's, `0.0.0.0`. `--listen` sets one address for two listeners:
the node's mesh (Reticulum TCP) listener, and its read API on the next port at the same IP (CIRISServer
`src/config.rs`, `read_api_addr`). The read API cannot go on loopback without also moving the mesh listener off the
shipped default. So while a throwaway runs, its read API can be reached from the runner's network. Run this mode
on a CI runner, not on a machine on a shared network. The record says this under `seat.listen`. A guard refuses a throwaway that names a `--bootstrap`, adds
any other argument, or carries the private mode's environment (`CIRIS_MAIL_FORWARDERS`,
`CIRIS_DIRECT_LINK_FACILITATOR`). The private mode keeps its own guard: only the seat's loopback transport.

**Arrival.** No seat route answers the harness, so arrival is read from the throwaway's own side, on its own
`GET /v1/federation/metrics`. After its claim and its announce (200 or 201), the throwaway has arrived when both hold:

1. Its `metrics_totals.mesh_node_repl_started` is at least 1, polled every 2 s up to `arrive_timeout_s`. A
   replication session has started. With no bootstrap and no dial hint published, its partner is the canonical.
2. Its `mesh_row_admitted` is more than 0 and unchanged for `sync_quiet_s` (15), sampled every `sync_every_s` (2),
   given up at `sync_cap_s` (600). Its first sync has finished, not only begun.

A throwaway that does not go quiet within the cap has not arrived. Fewer than nine in ten arriving is `error`. Each
peer's row keeps `sync` (rows admitted, the time to go quiet, the samples) and what it observed.

This is the peer's side only. It cannot show that the canonical recorded the peer. In this mode the seat's side is
the attached readings: the seat's `mesh_node_repl_started` rising by about the number of peers (the 10% rule below).

**The load.** Each peer makes the production seat serve a whole first sync (about 24 MB at today's store size). The
peer count is a cost on a live service. So the defaults in this mode are `churn` 8 and `per_peer_s` 30, a cautious
guess that is not measured. `resolve` states the count in its summary. The record keeps `rows_admitted_total`.

**The phases.** The harness takes no seat reading. The record says `seat: {readings: external}` and lists each
phase with its UTC start and end. It also prints them as they happen, for whoever samples the seat:

| phase | what happens | held for |
|---|---|---|
| `baseline` | no throwaway is up | `reading_window_s` |
| `churn` | the waves; each wave has its times, its peers and the departed count | the churn |
| `last` | right after the last throwaway is gone | `reading_window_s` |
| `settle` | nothing changes | `settle` |
| `settled` | the reading after the settle falls here | `reading_window_s` |

The run holds every phase. After the last peer it holds `reading_window_s`, then the settle for `settle` seconds,
then one more reading window of `reading_window_s` (the settled phase). Only then does teardown start. At the
defaults that is 60 s, 120 s, then 60 s. A sampler on a 30 to 60 s interval therefore puts a reading in each.

Without readings, the memory step is `unimplemented` and names why. The run is never `pass`.

**What does not apply.** The returning legs, the seat restart and the seat tools need a seat the harness owns.
Under `reach: canonical`, `returning` defaults to 0. Asking for `returning`, `return_after_drop` or `seat_tools`
makes the case `unimplemented`, naming each one; none of them runs. `sample_every` is refused: the harness does not
sample. The cap, the identity TTL, the wave guard, teardown, the holdings and the known-red marks apply as in the
private mode. The estimate has no seat boot and adds the three reading windows. Before each wave, the guard asks
for that wave at its worst (a session wait, `arrive_timeout_s`, and a first sync to `sync_cap_s`), then the last
window, the settle, the settled window and the teardown margin. At the defaults, 30 peers fit 20 minutes.

**Attaching the readings.** Whoever may read the seat samples it through the window, every 30 to 60 s, plus once
after the settle. Each reading is one line of JSON:

```json
{"at": "2026-12-11T10:00:00Z", "memory": {"...": "GET /v1/node/diagnostics/memory"}, "metrics": {"...": "GET /v1/federation/metrics"}, "label": "baseline"}
```

`at` is RFC 3339 in UTC. `memory` and `metrics` are the routes' raw answers. `label` is optional and is one of the
phase names. Then:

```sh
ciris-harness churn attach --record records/mesh-all.json --readings seat.jsonl
```

- The file is checked first. Every malformed line is refused by its number, and nothing is written.
- Each reading is reduced as a private seat's sample is (the same code): heap in use, RssAnon, sessions started and
  ended, kept-session gauges, and the `data.replication_sessions` and `data.persist_ask` blocks whole when present.
- Each reading goes to a phase by its time. A `label` wins over the time; the reading then records `time_says`.
- Readings outside the run's window (the baseline's start to the settled window's end) are ignored and counted.
- A phase with no reading is named in `missing_phases`. With no baseline or no settled reading, the step is
  `unimplemented`.
- The step is computed as on a private seat: the last baseline reading, the churn and last readings, and the first
  settled reading.
- It is `pass` or `fail` only when the seat's own sessions started over the window are within
  `session_tolerance_pct` (10) of the run's departed peers. The seat is live and carries other people's sessions.
  Otherwise the step is `unimplemented`, with the reason, the verdict it would have had, and every number.
- A negative heap delta is never a pass.
- The peak RssAnon and the phase it fell in are reported.
- A run cut short, or one where fewer than nine in ten throwaways arrived, stays `error`.

The judged record is written beside the original as `<name>.judged.json` (or `--out`). The original is never
edited. If the judged file already exists, the command refuses it by name; `--force` replaces it. The judged
record names the readings file and the original record, each with its sha256. The command exits 0 for `pass` or
`unimplemented`, 1 for `fail` or `error`, and 2 when it refuses the input.

| setting | default | allowed |
|---|---|---|
| `reach` | `private` | `private` or `canonical` |
| `reading_window_s` | 60 | more than 0, at most 600; `canonical` only |
| `session_tolerance_pct` | 10 | 0 to 100; `canonical` only |
| `sync_quiet_s` | 15 | more than 0, at most 3600; `canonical` only |
| `sync_every_s` | 2 | at most `sync_quiet_s`; `canonical` only |
| `sync_cap_s` | 600 | at least `sync_quiet_s`, at most 3600; `canonical` only |
| `churn` | 8 under `canonical` (200 under `private`) | 1 to 5000 |
| `per_peer_s` | 30 under `canonical` (1.0 under `private`) | more than 0 |

**Not yet run against production.** The tests use a stub on loopback in place of the canonical; no test dials the
production network. The first real run should check that each throwaway's own `mesh_node_repl_started` rises after
its announce, that its `mesh_row_admitted` goes quiet well inside `sync_cap_s` (and how long that takes, to replace
the `per_peer_s` guess), and that its log names only the canonical's addresses (`addresses_named` in the record). It should also
check that the seat's `mesh_node_repl_started` grows by about one per departed peer. The sampler's clock and the
runner's must agree to within a second or two, since readings are matched by time.

**Known limit: one seat of several.** The readings come from one seat. The canonical group has more than one. A
peer with no bootstrap may open sessions with several seats, or with a seat other than the one sampled. So the
rise on the sampled seat may be less than one session per peer, or more than one. The 10% rule assumes one per
peer. If the first real run shows another ratio, `session_tolerance_pct` may need to become an expected sessions
per peer setting. Until that run, a ratio far from one leaves the step `unimplemented`, with the numbers.

## Running it

Two ways to run it. Natively: `examples/server/seat-peer-memory.yaml`, or dispatch mode `run` with target
`seat_peer_memory` (the defaults, no known-red mark). `examples/server/seat-peer-memory-tools.yaml` adds both
optional steps. `examples/server/seat-peer-memory-canonical.yaml` runs the peers against the production
canonical. Through the suite port, with the server's own rig: `examples/server/seat-peer-memory-suite.yaml`. That way needs Linux and has no returning half.

`examples/server/` (mesh-harness and upgrade-longjump) and `examples/agent/` (upgrade-longjump) are callers, each
saying line by line what of the workflow it replaces is covered and what is not.
