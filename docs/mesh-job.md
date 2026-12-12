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
  A suite that starts docker containers itself names them in `containers:`, by name or as
  `label=<key>[=<value>]`. They are registered for teardown before the suite's setup, removed as soon as the suite
  ends however it ends, and removed again by teardown. With containers declared and no `docker` on the runner, the
  suite is an `error` by name and does not run.
  The record is redacted by key (token, secret, password, authorization, api key, the suite's `redact:`) and by
  value (every such string, and every secret-named environment value, wherever it appears; CIRISServer#977).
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
  the oracle. The `target` input is the from-version.
  A fixture that is an artifact of another run (the `artifact` and `pick` forms, or a `target` naming one) is
  `unimplemented` through the reusable workflow, refused by `resolve` before any job starts. The workflow's token
  is `contents: read`. Downloading an artifact needs `actions: read`, and a called workflow that asks for it fails
  to start for every caller that grants only `contents: read`. The engine itself still has those forms, for a run
  whose token has `actions: read`.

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
- The engine's own `=== harness:` lines in a suite's or a roll's log are not read. They echo the command, which
  can hold a pattern.
- `resolve` refuses, by name: a pattern that does not compile, an empty `deny` list, a gate that names no log in
  any place, and an unknown member.

A roll's own `deny` list still stops the to-version at the first match while it boots (case-insensitive). The gate
reads the logs after the roll, with the consumer's `allow` list.
