# Platform legs

How the `platform` job brings one app up on each of Linux, Windows, macOS, Android and iOS. Back to the [README](../README.md).

The `platform` job runs one leg per requested platform (`linux`, `windows`, `macos`: a desktop app; `android`: an
emulator on a Linux runner; `ios`: a simulator on a macOS runner). The consumer supplies three things:

- **A declaration**, named by the manifest member `platform_legs`: per platform the build command (an argv, `${NAME}`
  from the job's environment, run through `retry-on-fetch`), its working directory, and any step limit it changes
  within the engine's ceilings. A platform it does not declare is `unimplemented` on that leg.
- **A host adapter**, registered with `harness_ports.register(platform=<factory>)`: a `PlatformHost` per platform
  with `boot`, `install`, `node`, `launch`, `health`, `entry` and `teardown`, each `(leg, timeout_s) -> str`.
  CIRISClient's is `testing/gate/platform_host.py`; `examples/agent/five-platform-modular-caller.yml` lists what
  CIRISAgent's would have to do, method by method.
- **Optionally, a setup hook** at `.github/actions/harness-platform/action.yml` (a composite action, run only when
  present) for what only an Action can do on the runner: another checkout, a second Python, an apt install, an app
  built by the consumer's own action. It reads `HARNESS_PLATFORM` and `HARNESS_SERVER_VERSION` / `_PYPI` /
  `_CANDIDATE`, and exports what its build line and adapter read through `$GITHUB_ENV`.

The engine owns the order (boot and install before the mesh clock; the clock starts at the node, which gets the
identity TTL; then launch, health, entry), each step's limit (a step that does not return is a TIMEOUT, by name),
teardown whatever happened (and again under `always()`), a record after every step (a leg killed mid-step names the
step it was in) and a board line per leg. After `entry`, mode `run` is the engine's card first run to the target,
then the run spec's suites whose `legs` name the platform; mode `suite` is the suites alone. A suite is an argv with
the leg's `{placeholders}` (`{name*}` for a word list, one argument each) and may `needs:` an earlier one. Every
step of the job has its own `timeout-minutes`, so a hang ends in a step and the records and the evidence still
upload (14 days).

A leg suite's verdict comes from its report, read as the mesh reads one (the same function):

- `format:` is `native`, `agent`, `junit` or `json`, and `report:` names the file (a glob; the newest match is read).
  The leg's record keeps each case's result under `tests`, and the agent's incidents gate under `incidents`. A
  SKIP is `unimplemented`. The agent's CANNOT CERTIFY is `error`.
- `format: exit` means the exit code is the verdict: 0 is pass, anything else fail. It is the default when no
  `report:` is named, so a suite without one runs as before.
- A `report:` with no `format:` is refused, and so is a report format with no `report:`. The refusal reads:

  ```
  suites.flows: `report` is named and `format` is not; say how it is read (['native', 'junit', 'json', 'agent']),
  or `format: exit` to keep the exit code as the verdict
  ```

  The fix is one line in the suite: `format: exit` keeps the exit code as the verdict, as before; a format reads
  the report.
- `format: json` reads a JSON object: `{"verdict": "pass|fail|error|skipped", "why": "..."}` and/or
  `{"tests": [{"name": "...", "status": "passed|failed|error|skipped", "why": "..."}]}` (statuses are also `pass`,
  `ok`, `fail`, `skip`, `unimplemented`; any other is `error`). A top-level list, or an object with neither member,
  is `error`.
- A named report that is not there after the suite is `error`, with the suite's last lines.
- Everything stored is redacted by key, by value and by the suite's `redact:` names.

```yaml
suites:
  modular:
    legs: all
    cmd: "{python} -m tools.qa_runner {target*} --json --report-dir {evidence}/qa"
    report: "{evidence}/qa/qa_report_*.json"
    format: agent
```

The log gate (see [mesh-job.md](mesh-job.md#the-log-gate)) runs on a leg when its `legs:` list names logs. Each of
those logs that exists when the mesh clock starts (before the host's `node`) is measured, and only what is written
after that is read. A desktop home's incidents from an earlier run are not this run's. The gate reads the logs
after the mode and before the host's teardown, since the host may move or delete them. A leg that never reached its
`node` step is not gated. The gate's row is a `log gate` line on the board.

The consumer's own build reaches the leg too ([own-build.md](own-build.md)): `leg.builds[<component>]` is what the
install step found (`bin` for an executable, `wheel` for a wheel, with `version`, `ref`, `sha256`, `any_os`), the
record's `builds` member says the same, and a wheel's path is the suites' `{<component>_wheel}`. A build this runner
cannot use (a platform wheel built on another OS) is `unimplemented` on the leg, by name, before anything boots.

A build per platform (`build.<component>.runs_on` a map of runner OS to label; [own-build.md](own-build.md#a-build-per-platform))
is built only on the OSes the run's legs run on, and each leg installs the one for its own runner: `linux` and
`android` legs the `linux` build, `macos` and `ios` legs the `macos` build, `windows` legs the `windows` build. A leg
whose runner OS the map does not name is `unimplemented` (`build <component>`) before anything boots, and
`leg.builds[<component>]` carries the `platform` and `runs_on` of the build it was handed.

Limits:

- `containers:` (docker containers removed at teardown) is a mesh suite's key only; a leg suite cannot declare it.
- A run in mode `gate` or `plan` takes a concurrency group keyed on the caller's run id and attempt, so two such
  calls in one caller run share a group and run one after the other.

## The with-AI first run

Mode `run` with `model: <provider>:<model id>` drives the consumer's with-AI destination (the `target` input, for
example CIRISClient's `new_id_with_agent`). It is decided before bring-up, so nothing boots when it cannot run:

| what is missing | verdict |
|---|---|
| the provider has no named secret (only `openrouter`, `anthropic`, `deepinfra` have one) | `unimplemented` |
| the provider's secret is not set | `unimplemented`, naming the secret; `error` when the spec's `model.required` is true |
| the provider's own key endpoint refuses the key (401 or 403) | `error`: the product did nothing wrong |
| the host's adapter has no `ai` part | `unimplemented`, by name |

A with-AI leg never falls back to mock. The key check asks OpenRouter's or Anthropic's key endpoint once. An answer
that is neither yes nor no (a moved endpoint, a 5xx, no network) is recorded as `unchecked` and the run goes on.
DeepInfra is not checked. The run spec can change this:

```yaml
model:
  required: true              # a missing key is an error
  key_check: provider         # provider (default) | none | a command line: exit 0 goes on, 1 is fail, else error
```

Then, after `entry`, the host's optional `ai(leg, timeout_s)` part readies the with-AI path. It reads `leg.model`
(`asked`, `provider`, `id`, `secret`, `required`), never the key: the key is in the environment variable that
`secret` names. It may set `leg.agent_url` and `leg.info["model_answered"]`. The first run is the card run in card
mode `agent` (`HARNESS_CARD_MODE` overrides it), with the texts `api_key` (read from the environment with
`--text-env`, never put on a command line), `provider` and `model`.

The record's `model` member says what was asked, what the key check found, and which model answered. When the
host's seam does not say, it says the record carries only what was asked.

### The mock model, by name

`model: mock` (the default) is a node run: no with-AI leg, as before. `model: mock:<name>` (for example `mock:llm`)
drives the with-AI destination against the consumer's mock model, for free:

- provider `mock`, no secret, no key check; the `model` row is `pass` and says the leg runs against the mock model;
- card mode `agent` (`HARNESS_CARD_MODE` still overrides), with the texts `api_key=mock`, `provider=mock` and
  `model=<name>`;
- the host's `ai` part is still required, and reads `leg.model` = `{asked: "mock:llm", provider: "mock", id: "llm",
  secret: null, required: false}`: it starts the agent with its mock LLM;
- the `leg.agent_url` that part sets reaches the card run as `--agent-url`, as on a real provider, so the
  destination's `host: agent` reads (`setup_required: false`, the identity anchored with no hand approval) are
  checked against that agent: pass or fail, never "unreadable" when the part gave a URL;
- the record's `model` member has `mock: true` and `says`: "the with-AI leg ran against the MOCK model (mock:llm),
  not a real provider: it shows the with-AI path works end to end, not what any real model answers". The board line
  says `model mock:llm (the mock model)`.

Mock is only ever asked for by name. A real provider with no key is `unimplemented` as above, never a mock run.

```yaml
with:
  mode: run
  target: new_id_with_agent
  platforms: linux
  model: ${{ inputs.use_live_key && 'openrouter:qwen/qwen3.6-35b-a3b' || 'mock:llm' }}
```

The three model keys are set on the leg step only. No other step of the platform job has them, and a test holds the
workflow to that.

Mode `scene` runs the run spec's scene on the leg's device, its media fetched and checked before `boot`. With
`capture`, the leg also takes stills and clips and leaves a cut list and a contact sheet, uploaded as
`harness-capture-<leg>` and `harness-clips-<leg>`. In an A/B run each platform has two legs, `<platform>-a` and
`<platform>-b`, and every artifact is named by the leg. All of this is in [capture-and-ab.md](capture-and-ab.md).
