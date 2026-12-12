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
  qa_runner's `--json`: PASS, SKIP unimplemented, the incidents gate's CANNOT CERTIFY an error), `junit`, `json`.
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
