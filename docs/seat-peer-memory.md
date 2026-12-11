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
- **The cap**: `resolve` estimates the case's mesh time: seat, `churn x per_peer_s`, settle, returning legs. It
  refuses a `churn` that does not fit and says how many peers would. At `per_peer_s` 1.0 that is 840 peers in 20
  minutes. That figure is three times the server's Linux bench (0.335 s per peer at wave 8). This Mac measured 0.15.

Two ways to run it. Natively: `examples/server/seat-peer-memory.yaml`, or dispatch mode `run` with target
`seat_peer_memory` (the defaults, no known-red mark). Through the suite port, with the server's own rig:
`examples/server/seat-peer-memory-suite.yaml`. That way needs Linux and has no returning half.

`examples/server/` (mesh-harness and upgrade-longjump) and `examples/agent/` (upgrade-longjump) are callers, each
saying line by line what of the workflow it replaces is covered and what is not.
