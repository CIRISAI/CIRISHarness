# `ciris-harness server`: CIRISServer's own scenarios

Real `ciris-server` nodes on one machine, driven over their own HTTP API: claim, contacts, chats, room files, calls,
a person's second device, restarts, link flaps, a roll to a new build. No Docker and no test build: every node is the
binary you name. This was CIRISServer's `harness/native`.

```sh
ciris-harness server chat --binary ~/.cache/ciris-server-under-test --work DIR     # one scenario
ciris-harness server all --binary B --work DIR                                     # every scenario in `all`
ciris-harness server roll --binary OLD --roll-to NEW --work DIR                    # the roll rehearsal
ciris-harness server topologies                                                    # the built-in topologies
ciris-harness server down --work DIR                                               # stop a mesh left by --keep
ciris-harness server --help                                                        # every scenario and option
```

Exit code 0 is PASS (or SKIPPED: read the report). The record is `DIR/report.json`; each node's log is
`DIR/<node>/node.log`. Through a run spec it is a suite of `format: native` (`examples/server/native.yaml`).

- **Run a copy of the binary.** A later build replaces `target/debug/ciris-server` under a running mesh.
- **No node leaves the mesh.** Every node is started with an explicit `--bootstrap`. The exceptions are
  `peer --production-mesh` and `python3 -m ciris_harness.server.prod_churn`, which join the production mesh: run them
  only when that is what you want.
- **Ports** come from 4600 to 4799. `HARNESS_PORT_LO` and `HARNESS_PORT_HI` give a run a band of its own.
- **A known-red step** names its issue and does not fail the run. `--include-known-red` runs it.

## The full list

`ciris-harness server list --binary B --work DIR` runs the 47 scenarios a release is checked with, two at a time
(`--lanes`, up to 4), then the three that measure rates, memory or CPU one at a time. `--only a,b` and `--skip c`
choose. `DIR/summary.txt` gets a line as each scenario ends; `DIR/report.json` is one native report, its failures
named `<scenario>/<step>`. Lanes take the port bands 4600-4799, 4900-5099, 5300-5499 and 5500-5699, so a suite that
runs it names them in `ports:`. The scenario `all` is something else: one pair of people through seven basic stages.

## Adding a scenario

A scenario is a topology and a list of stages. Put a module in `ciris_harness/server/ext/` with any of `STAGES`,
`SCENARIOS`, `PLANS` and `TOPOLOGIES`; it is found by name. Import by full name
(`from ciris_harness.server.scenarios import Ctx`).

A scenario that does not belong here yet can stay in a folder of its own, as `<name>_scenarios.py`:

```sh
ciris-harness server mine --scenarios ~/my-scenarios --binary B --work DIR
```

## The wire layer and the passive observer

A node marked `wired` in a topology dials through a forwarder that logs every send to `DIR/wire.jsonl` and can limit,
delay or drop it. It models two NATs of the easiest kind (full cone). It does not model a symmetric NAT, so a direct
link here does not show that one forms on a real network; for that, run a dial across two runners
([cross-runner.md](cross-runner.md), `nat: {claim: direct}`).

The passive-observer (GPA) analysis reads that log and asks what someone who sees every link could learn:
[server-gpa.md](server-gpa.md). It needs `pip install 'ciris-harness[gpa]'`. It has known-answer tests on synthetic
traces, and no scenario runs it on a real mesh yet.
