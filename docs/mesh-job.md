# The mesh job: suites, the native provider and the long jump

What the `mesh` job does in each mode. Back to the [README](../README.md).

The `mesh` job installs what `resolve` decided (`install`: `pin`, tags, candidates, `pypi:`, `wheel:`, each in its
own venv, its `--version` or sha256 checked; a `build` from the build job's artifact, checked against its record;
an undeclared `build` and `edge:` are `unimplemented` by name), then by mode:

- **`suite`**: the run spec's `suites:` without `legs:`. Each is a command (`{server_bin}`, `{target}`,
  `{known_red_flag}`, `{work}`, ...; `{{`/`}}` for a literal brace), run in the consumer's checkout in its own process
  group with `CIRIS_NODE_IDENTITY_TTL_S`, stopped at the mesh deadline or its own `timeout_minutes`. Its report is
  ingested by `format`: `native` (CIRISServer's report.json: PASS, SKIPPED unimplemented, FAIL, BROKEN/CRASH/
  UNREALIZABLE error, FIXED a fail under strict, KNOWN_RED listed in the `known_red` output), `agent` (the
  qa_runner's `--json`: PASS, SKIP unimplemented, the incidents gate's CANNOT CERTIFY an error), `junit`, `json`,
  or `exit` for a check that writes no report: exit 0 is pass, anything else fail, and `report` may be left out.
  `{model}` is the run's `model` input (`mock` or `<provider>:<model id>`). The step that runs the suites has the
  model keys `OPENROUTER_API_KEY`, `ANTHROPIC_API_KEY` and `DEEPINFRA_API_KEY` in its environment when the caller
  passes them, and no other mesh step has a secret.
  A `native` suite's reason names what broke and what failed together, the counts first when it has both. At most
  12 of each are named, and the rest are counted ("and 4 more"); when more steps failed than that, each scenario's
  first failed step is named before any scenario's second. The line the job ends with, and the verdict's line, are
  made of that reason. Above the job's line, and under it in the job's summary, every scenario that is not a pass
  is listed with its first failing step (a skipped one with its reason):

  ```
  suite full: 2 of 47 scenarios did not pass
    BROKEN add_device: timed out after 90s waiting for the owner to hold the request (last: None); first failing step add_device:held_NOT (the request never reached the owner's node)
    FAIL add_device_then_contact: first failing step later_contact:invitation_listed_NOT (the invitation never listed on a device of the person)
  mesh all: error (suite full: error (1 broken, 2 failed. BROKEN: add_device: timed out after 90s waiting for the owner to hold the request (last: None); failed: add_device/add_device:held_NOT, add_device_then_contact/later_contact:invitation_listed_NOT)); mesh held 1885 s of a 3600 s cap, ended: done. duration_minutes 60
  ```

  The record is as it was: each suite's `verdict`, `why`, `tests` and `report` (with `report.failures` and
  `report.broken`). The list is read from that report when the line is printed.
  A suite that creates a node's home names it in `homes:` (`{agent: "{work}/home"}`). Each must be under the job's
  work directory, or the suite is refused. It is registered with the run: teardown removes it, and `fixture_out`
  may pack it by name. A declared home that does not exist after the suite is `error`.
  A suite that starts docker containers itself names them in `containers:`, by name or as
  `label=<key>[=<value>]`. They are registered for teardown before the suite's setup, removed as soon as the suite
  ends however it ends, and removed again by teardown. With containers declared and no `docker` on the runner, the
  suite is an `error` by name and does not run.
  The record is redacted by key (token, secret, password, authorization, api key, the suite's `redact:`) and by
  value (every such string, and every secret-named environment value, wherever it appears; CIRISServer#977).
  `{lane}` and `{lanes}` are this lane's number (from 1) and the lane count: 1 and 1 outside lanes. `{slice}` is for
  a suite with `cases:` only (refused by name otherwise): see "Lanes" below.
- **`run`/`dial`** with a `topology`: the native provider boots it (canonical first, a bootstrap per node, the console
  claim per person, `hidden`; `droppable` and `fold` unimplemented), ports 5100-5299 (never a suite's or
  card_reach's), every home under the runner temp, registered with its process group and owner session for
  teardown; the clock starts at the first node and the watchdog runs teardown at the deadline. `schedule:` entries
  `add` (a `late` node or a new one), `kill` (`signal`, `restart_after_s`) and `restart` run at `t+<n>m|s`; one at or
  after the deadline is refused in `resolve`, and `flap`, `cut`, `upgrade`, `roll`, `wait` and `after:` timings are
  unimplemented by name. A dial whose devices are `platform: api` is planned from the consumer's cards and driven on
  the nodes (`api_device`, each with its node's owner session); then the suites run with `{nodes}`.
- **`roll`**: the spec's `roll:` (a from-version from PyPI, or a fixture by `{url, sha256}`), booted until ready and
  stopped; `baseline`; the to-version on the same home, a `deny` line in its log a fail; the consumer's `check` is
  the oracle. The `target` input is the from-version. A roll that names `upgrade:` is the in-place form, which runs
  on a platform leg instead: see [roll.md](roll.md).
  A fixture that is an artifact of another run (the `artifact` and `pick` forms, or a `target` naming one) is
  `unimplemented` through the reusable workflow, refused by `resolve` before any job starts. The workflow's token
  is `contents: read`. Downloading an artifact needs `actions: read`, and a called workflow that asks for it fails
  to start for every caller that grants only `contents: read`. The engine itself still has those forms, for a run
  whose token has `actions: read`. A fixture by URL runs: see "Fixtures" below.

## Lanes: a suite run that starts no node

A suite run whose suites start no ciris-server node of the run's own (RATCHET's Market 4 battery: independent
episodes, each on an agent in a container against a live model) can run on several runners at once. It is
`mode: suite`, `server: none` and no topology, all as workflow INPUTS, in one of two kinds:

- **(a) Private.** A no-node suite's nodes must stay private (no network reach). **To run lanes in parallel without
  holding the repository's mesh group, pass `server: none` (and no topology) as workflow INPUTS**, with
  `mode: suite`:

  ```yaml
      with: {spec: m4-battery, mode: suite, server: none, topology: "", agent: v3.0.3, client: none, lanes: "5"}
  ```

  It takes a group of its own run. A resolved reach other than `local` (a spec `reach: canonical`, a provider) is
  refused by name: such a run would put nodes on a network from outside the mesh group.
- **(c) Network.** With the input `reach: canonical` as well, the episodes' agents are nodes that dial the canonical,
  and the run starts none of its own:

  ```yaml
      with: {spec: m4-battery, mode: suite, server: none, topology: "", reach: canonical, agent: v3.0.3, lanes: "5"}
  ```

  It takes the repository's mesh group, one run at a time. Its spec must declare `nodes_at_once: <n>`, the peak
  number of network nodes the run puts up (refused by name without it), and the resolve summary's first line says
  the load: "this run puts up to N nodes on the canonical for up to M minutes from L runners". **Before the first
  run, tell the Bridge session (which runs canonical-1) the run size** (Eric, 2026-12-13). A spec `reach` other than
  `canonical` is refused. Each lane's suites run with `CIRIS_NODE_IDENTITY_TTL_S` derived from the lane's minutes as
  for a mesh's nodes ((minutes + 15 + 10) x 60 s), so the agents' nodes' identities lapse soon after the run; the
  suite's record names it (`identity_ttl_s`).

- **Why inputs.** The workflow's concurrency group is chosen from its inputs alone, before any job runs: the per-run
  group needs mode `suite`, server `none`, an empty topology and a reach other than `canonical`. A group per run never
  waits behind a mesh, and, because GitHub keeps one pending run per group and silently cancels the queued ones
  (CIRISHarness#23), it also keeps two such runs from cancelling each other. A spec that says `server: none` while
  the input is left at `pin` stays in the repository's mesh group: it runs as a mesh run (one runner, the mesh cap of
  60 minutes, `lanes` 1). That is safe, only slower.
- **Refused when the group and the plan differ, or it would start a node.** `resolve` recomputes the group condition
  both ways and refuses a mismatch (above), and refuses, by name, a run whose plan would start a node of its own:
  `components.server` in the spec other than `none`, a `topology` or `schedule` in the spec, `faults`, a `scenario:`,
  or platform legs.
- **Its own cap.** Nothing holds a mesh, so `duration_minutes` is clamped to **330** (`capped.SUITE_CAP_MINUTES`), not
  60 (a run that starts nodes keeps 60, and cannot reach 330), and each lane's job has `timeout-minutes: 360` (bring-up 15 + 330 + teardown 15, `capped.SUITE_JOB_TIMEOUT_MIN`,
  held by a test). The watchdog still ends the suites at the deadline, and teardown always runs. In mode `suite`, a
  `server: none` is not used, and neither is `edge` (it is the server's own pin): both are recorded unused. With
  platform legs, `server: none` is refused by name (a leg brings its app up against the run's server).
- **Lanes.** `lanes: <n>`, 1 to 32 (more is refused by name). The `suite` job runs one lane per runner, on
  `ubuntu-latest`, with the same checkout, install and build steps as `mesh` and the three model keys on its run
  step only; the `mesh` job does not run. A lane is `ciris-harness mesh --kind suite --chunk <lane>`, and its record
  (command `suite`, `suite-lane-<n>.json`) is uploaded as `harness-records-suite-<n>`. The verdict job hears the
  job's result and the plan: a planned lane that left no record, or a job that ended anything but `success` or
  `skipped` without a red record, is an `error` by name ([reference.md](reference.md#the-verdict)). Every suite
  runs in every lane; a suite without `cases` gets `{lane}` and `{lanes}` to share the work itself.
- **The deal.** A suite may declare `cases: <path>`, relative to the consumer's checkout: a JSON list of
  `{"name": "<case>", "weight": <number>}`. `weight` is optional (1 by default; the resolve record names which
  defaulted) and above 0; names are non-empty and unique; no other member. `resolve` reads it and refuses a bad
  shape, a duplicate name, more lanes than cases (naming how many lanes would be used: no empty lane ever runs), a
  `format` whose report does not list every test it ran (`cases` needs `json`, `junit` or `agent`), and a plan whose
  JSON, slices included, would be over 64 KB (`lanes.MAX_PLAN_BYTES`: GitHub caps a job's outputs at 1 MB, and the
  verdict's command line carries the plan again). The deal is
  deterministic: weight descending, ties by the sha256 of the name (hex, ascending), each case to the lane with the
  least total weight so far (ties to the lowest lane). The resolve record carries the whole deal; each lane writes
  its slice, a JSON list of names, to `{work}/slice.json` and passes that path as `{slice}`. A lane checks that the
  cases file in its own checkout has the sha256 resolve dealt from, or the suite is an `error`.
- **Completeness.** Each lane's record names its lane, the lane count, its slices' names and the sha256 of the cases
  file and of each slice. At the merge, for a suite with `cases`, the names the lanes' reports give must be the cases
  list exactly, each from the lane it was dealt to: each missing name, duplicate (in two lanes, or twice in one),
  extra name, or name reported by a lane other than its own is an `error`, named. A case reported as skipped counts
  as present and is `unimplemented`, never a pass.
- **Evidence.** A suite writes what is to be kept beside the run (RATCHET's raw per-episode logs, about 180 MB a
  battery, scored after the run) to `{work}/evidence/`, its own work directory's. Each lane uploads every suite's
  `{work}/evidence/`, with the harness's redacted logs of the suites, as `harness-evidence-suite-<n>` (14 days;
  a warning, not a failure, when there is none). The files are the suite's own; the one change the harness makes is
  to remove symlinks and anything that is not a plain file or directory (the upload would follow a link out of the
  directory), and to replace every secret-named environment value in them with `[redacted]`, and the record counts
  the files. A compressed or encoded copy of a key, or a value under six characters, is not caught (SECURITY.md). The
  directory is registered for teardown before the suite starts, with the names of the secrets in its environment;
  teardown (which has the lane's three model keys) stops the suites' processes and scrubs it again, so a lane
  cancelled or a harness that died mid-suite uploads no key. Evidence that was never scrubbed, when teardown lacks
  one of those secrets, is removed rather than uploaded. Nothing of it goes into the records, and the verdict merges
  `harness-records-*` only.
- **Not built.** `lanes: pool:<n>` (a claim pool, which needs a write token) is H13b, `unimplemented` everywhere;
  `lanes` other than 1 on any run that starts a node is `unimplemented`.

[`examples/ratchet/`](../examples/ratchet/) is the worked example: a manifest, the run spec and the caller.

## Fixtures

A fixture is a node's home as a zip. A roll can start from one, and a run can make one.

Taking one:

- `roll.fixture: {url, sha256}`, or the `target` input in roll mode as `https://...zip#sha256=<64 hex>` (for a
  spec whose roll names a fixture). The URL must be https.
- It is fetched before the mesh clock starts, at most 512 MiB, and refused if its sha256 differs.
- It is extracted only if every entry is a plain file or directory inside the home. An absolute path, a `..`, a
  symlink, more than 100,000 entries or more than 2 GiB unpacked is refused by name, and nothing is written.
- A fixture this harness made carries `harness-fixture.json`. The record keeps it under `roll.fixture.manifest`.

Making one, with the run spec's `fixture_out`:

```yaml
fixture_out:
  home: roll                     # `roll`, a suite's `homes:` name, or a node of the topology
  name: upgrade-fixture-agent    # <name>.zip, with <name>.json beside it
  exclude: ["*.lock", "logs/*"]  # replaces the default: *.lock, LOCK, *.pid, *.sock, *.log, logs/*, */logs/*
```

- After a roll, a topology or the suites, and only when the job's verdict is `pass`, the home is packed into
  `<work>/fixture/<name>.zip`. Entries are sorted and their timestamps fixed, so the same home packs to the same
  bytes. Sockets, links and devices are always left out.
- `<name>.json` holds the sha256, the size, the files packed and left out, the components, the commit
  (`GITHUB_SHA`), the repository and the run. The record's `fixture_out` member holds the same.
- The mesh job uploads `<work>/fixture/` as the artifact `harness-fixture-<job>`, kept 14 days. Publish the zip as
  a release asset, and a later run names it by URL.
- Only a home this run created is packed: one it registered for teardown, inside its work directory. In mode
  `suite` that is a home a suite declared in `homes:`. A `fixture_out` that cannot be packed makes the job `error`.

**A fixture is not redacted.** It is data: it holds the node's keys, its owner's credentials and whatever the run
wrote. Make it only from a throwaway identity made for the fixture, never from a home that was a person's, and
publish it only where that is acceptable.

## The log gate

The manifest member `log_gate` names a file (JSON or YAML). A run spec's `log_gate:` replaces it for that run, as
a mapping of the same members or as a path in the checkout.

```yaml
harness_log_gate: 1
says: "no new ERROR or CRITICAL line, outside the incidents QA drives on purpose"
mesh: ["{work}/nodes/*/*.log", "{work}/suites/qa/logs/incidents_latest.log"]
roll: ["{roll}/to.log"]
legs: ["{incidents_log}"]
deny: ['\bERROR\b', '\bCRITICAL\b']
allow: ['MOCK LLM', '\[VALIDATE_LLM\]']
max_lines: 20      # deny lines kept in the record (default 20, at most 200)
line_width: 300    # characters kept of each line (default 300, at most 2000)
```

- `deny` and `allow` are Python regular expressions, case-sensitive. A line that matches a `deny` pattern and no
  `allow` pattern is a deny line.
- `mesh`, `roll` and `legs` list the logs to read in each place, as paths or globs. A place with no list has no gate.
  In the mesh the slots are `{work}` (the job's work directory; a suite's own is `{work}/suites/<name>`),
  `{target}` and `{seed}`. A roll adds `{roll}` (its directory, with `from.log` and `to.log`) and `{home}`. On a leg
  the slots are a leg suite's, including what the host puts in `leg.vars` (see [platform-legs.md](platform-legs.md)).
- The gate runs after the suites or the topology, after a roll, and after the built-in case. Its row is the
  record's `log_gate` member, and its verdict joins the job's.
- A deny line is `fail`. The record names the file, the line number and the line. The line is redacted (the run's
  secrets by value, any bearer by pattern) and cut to `line_width`. At most `max_lines` are kept, and `more` says how
  many were left out.
- A log the gate was told to read and could not is `error`: a path that does not exist, a glob that matches nothing,
  a slot this place has no value for, a file that cannot be read. The gate could not certify the run. This is
  never a pass and never a fail.
- `flood:` (optional) is the flood rule: `{match: WARNING, threshold: 50, split: " - "}`. Among the lines that
  neither `allow` nor `deny` matches, the lines `match` matches are reduced to a signature: ids like UUIDs become
  `<id>`, runs of 12 or more hex digits `<hex>`, numbers `<n>` (`normalize: default`; `none` keeps them), only the
  text after the last of the first `split_max` (default 3) `split` separators is kept, and it is cut to 160
  characters. A signature seen `threshold` times (default 50, at least 2) across the place's logs is `fail`, as
  "flood (Nx): <signature>". It reads from the same baseline as the deny scan, and shares its one `allow` list.
  It exists for one case: 352 identical warnings and no ERROR line, which a gate that only denies lines passes.
- The engine's own `=== harness:` lines in a suite's or a roll's log are not read. They echo the command, which
  can hold a pattern.
- `resolve` refuses, by name: a pattern that does not compile, an empty `deny` list, a gate that names no log in
  any place, and an unknown member.

A roll's own `deny` list still stops the to-version at the first match while it boots (case-insensitive). The gate
reads the logs after the roll, with the consumer's `allow` list.
