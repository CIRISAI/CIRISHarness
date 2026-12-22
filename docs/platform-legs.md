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
- **Optionally, what is true of the device**, registered with `harness_ports.register(facts=...)`: a callable
  `facts(device, screen)` that returns the cards' inputs that are facts of the device and not choices of the
  person. The engine uses them as answers before it plans. See [A device's own facts](#a-devices-own-facts).
- **Optionally, a setup hook** at `.github/actions/harness-platform/action.yml` (a composite action, run only when
  present) for what only an Action can do on the runner: another checkout, a second Python, an apt install, an app
  built by the consumer's own action. It reads `HARNESS_PLATFORM` and `HARNESS_SERVER_VERSION` / `_PYPI` /
  `_CANDIDATE`, and exports what its build line and adapter read through `$GITHUB_ENV`.

The engine owns the order (boot and install before the mesh clock; the clock starts at the node, which gets the
identity TTL; then launch, health, entry), each step's limit (a step that does not return is a TIMEOUT, by name),
teardown whatever happened (and again under `always()`), a record after every step (a leg killed mid-step names the
step it was in) and a board line per leg. After `entry`, mode `run` is the engine's card first run to the target,
then, when the spec's device names a journey, that journey ([reference.md](reference.md#journeys): the first
run makes the app owned, unfilmed, and the journey is filmed), then the run spec's suites whose `legs` name the platform; mode `suite` is the suites alone. A suite is an argv with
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
- A leg the run asked for that did not run is an `error` in the verdict, by name, never a pass. The legs a run
  asks for are the ones the `platforms` input names. A leg whose runner was lost: "resolve planned the leg ios and
  no record of it came back". Every leg, when the platform job was skipped: "no platform leg ran: 3 skipped (linux,
  windows, ios), after the build job ended abandoned". See [reference.md](reference.md#the-verdict).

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
`--text-env`, never put on a command line), `provider` and `model`. A provider with an OpenAI-compatible address
(`with_ai.BASE_URLS`: `openrouter`, `deepinfra`) also gives `base_url=<its address>`, so a consumer can reach it
through a generic provider form (address, key and model typed); `anthropic` gives none, and a `mock:<name>` run
gives `with_ai.MOCK_BASE_URL`, an address no request reaches, which the mock model ignores.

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

## A device's own facts

A card can declare an input that is a fact of the device and not a choice of the person. CIRISClient's setup card
has one, `device.on_device`: a phone offers a model on the device and a desktop does not, and the plan to
`new_id_with_agent` differs by it. The app knows the fact. A plan made without it is a desktop's plan, and a phone
leg driven by it fails at the provider step.

**Facts have run against fakes only.** The tests use a fake host part, fake cards and a fake app. No host registers
`facts` yet.

### The host part

Optional, registered like `still`:

```python
harness_ports.register(
    "CIRISAgent",
    ...,
    facts=lambda device, screen: {"device.on_device": screen.state().get("onDeviceModel") is True},
)
```

`facts(device, screen) -> dict[str, str | bool]`. `device` is the run spec's device name and `screen` is the
`Screen` the engine drives. The keys are the cards' input names as `--answers` takes them. The engine calls the
part once per device, after the app is up and before it plans, and uses what it returns as answers.

Without the part nothing changes.

### Where an answer comes from

A later source wins:

| source | what it is |
|---|---|
| `default` | the destination's own answers, in your overlay |
| `fact` | the host's `facts` part |
| `observed` | what the app drew before the plan (the overlay's `observe:` rows, as before) |
| `spec` | the run spec's `devices.<device>.answers` |
| `asked` | `--answers` on the command line |

So a fact answers under every explicit answer. The spec's answer, or the command line's, wins, and the record says
that the fact was overridden.

### The run spec's own answers reach a leg

A platform leg in mode `run` hands the first run the run spec's answers for its device. Before this they reached a
dial or a scene only.

```yaml
devices:
  phone: {platform: android, destination: new_id_with_agent, answers: {device.on_device: true}}
  desk:  {platform: linux, destination: new_id_with_agent}
```

A device that names a platform is that leg's. A spec whose only device names no platform is that app on every leg.
The answers are read as a dial reads them: `age`, `visible` and `steward` are the dial's words for the cards' own
names, and `name`, `username` and `password` are texts the run types, unless the command line gives that text.

### The record

The run record gains two members, and the leg's record carries both:

```json
"facts": {"status": "read", "why": "",
          "said": {"device.on_device": true, "provider": "local"},
          "used": {"device.on_device": true},
          "overridden": {"provider": {"fact": "local", "value": "openai", "by": "spec"}}},
"answers": {"device.on_device": {"value": true, "from": "fact"},
            "provider": {"value": "openai", "from": "spec"},
            "visibility": {"value": "only_added", "from": "default"}}
```

`status` is `absent` (no part), `read`, `recorded` (a replay), `error`, or `not read` (below). `said` is what the
host said, `used` the facts that answered the plan, and `overridden` each fact an explicit answer replaced.

### What is refused

Each of these is an `error` before any step, and the leg has a `facts` row that names it:

- the part raised: "the host's `facts` part raised OSError for device phone: ...";
- the part answered something that is not a mapping of input name to a string or true or false;
- the part named an input the cards do not declare. The message lists the inputs there are: "the host's `facts`
  part names ['device.onDevice'], which the cards do not declare; the inputs there are: age, claim,
  device.on_device, ...".

### A scene and a dial

`scene run` and `dial run` ask the part for each device whose app this process drives, before the plan, and put
what it said under that device's answers. Their record's `facts` is a mapping of device to the same members.

A device driven by a worker on another runner is `not read`: the coordinator makes the plan and has no `Screen`
for that device. The record says so, and the verdict does not change. Give that device's facts in the spec
(`devices.<device>.answers`).

### Resolve

Resolve plans before any app exists. It plans with the spec's answers and the cards' defaults, and a paced run's
holds are counted for the longest plan over the legs, each with its own device's answers.

Resolve does not import your adapters module, so it cannot tell whether your host registers `facts`. When the
manifest names an adapters module and the run plans on legs, the summary says: "the plan on a leg may differ by
the device's facts, when the host registers `facts`". Every estimate in the summary is for the plan resolve made.

### Replay

The run record's request keeps the facts the host said and the spec's answers for the device.
`ciris-harness replay <record>` plans from those. With `--test-url` it drives the app again without asking the host:
the record's `facts.status` is then `recorded`. A replay does not depend on the device still saying the same.

### Not built

- A worker's facts reaching a coordinator's plan (a scene or dial across runners).
- `first_run.establish` (the five-platform switch) does not ask the part.

## Cycles: an app sent to the background and brought back

A cycle sends the leg's app to the background, holds it there, brings it back, and judges that the app **resumed**
and did not restart (CIRISHarness#47). The first consumer is CIRISAgent: a phone's node sleeps 30 seconds after the
app goes to the background, and the run checks that it wakes without a full restart.

**Cycles have run against fakes only.** Every rule below is held by a test with a fake app behind the host part, a
fake clock and a fake first run. No host registers the part yet, so no cycle has run on a device.

### The run spec

```yaml
harness_run: 1
run: sleep_resume
devices:
  app: {destination: new_id}
cycles:
  - name: sleep_resume
    kind: background          # the only kind
    device: app               # as a still names a device
    after: end                # the device's last step (the default), or a step number
    hold_s: 45                # how long the app stays in the background
    resume_within_s: 20       # how long the app has to be whole again after it returns
    expect:
      background_line: "LIFECYCLE background"   # a regex over the host's log lines, after the app went back
      foreground_line: "LIFECYCLE foreground"   # and after it returned
      absent: ["runtime starting"]              # regexes no line may match from the background call on
      same_process: true
      session: true
      probes: [node_api, mesh]                  # names the host's probe answers
```

The log lines and the probe names are the consumer's words. The engine holds none.
[`examples/agent/sleep_resume.yaml`](../examples/agent/sleep_resume.yaml) is the worked example.

| member | value |
|---|---|
| `name` | a lower-case id, once per spec |
| `kind` | `background`. Killing the app is a restart, which `chaos` owns |
| `device` | one of the spec's devices |
| `after` | `end` (the default), or a step number from 1 |
| `hold_s` | seconds in the background, 0 to 3600 |
| `resume_within_s` | seconds to resume, more than 0 and at most 3600 |
| `expect` | what must hold; at least one member |

`expect` takes `background_line` and `foreground_line` (each a regex, searched in each log line), `absent` (a list
of regexes), `same_process` and `session` (true or false), and `probes` (a list of names). Anything else in a cycle
or in its `expect` is refused by name. So is a regex that does not compile, an `expect` with nothing in it, a name
used twice, and a still named `<name>_before` or `<name>_after` on the cycle's device. `cycles` belong to a `run:`
spec: in a `scene:` or a `dial:` spec they are refused.

### Where a cycle runs

Inside the first run, on a platform leg in mode `run`, on the same app the first run drives:

- `after: <n>` runs the cycle right after step n, before step n + 1;
- `after: end` runs it once the first run has reached its destination and the node holds what it says.

A cycle after a first run that did not pass is not attempted. Its row is `fail` and says "not attempted: the first
run did not pass". A cycle whose step never ran in a run that passed is an `error`, by name.

Mode `scene` runs no cycles: a scene spec with `cycles` is refused. `ciris-harness dial run --spec` records each
cycle as `unimplemented`.

### The host part

Optional, registered like `still` and `record`:

```python
harness_ports.register(
    "CIRISAgent",
    ...,
    lifecycle=SimpleNamespace(                    # any object with these attributes
        background=lambda device, screen: bool,   # send the app to the background
        foreground=lambda device, screen: bool,   # bring it back
        process=lambda device, screen: {"pid": int, "started": str},   # the app process's identity
        log=lambda device, screen, since_s: Iterable[str],   # the app's and node's log lines since `since_s`
        session=lambda device, screen: bool,      # does the session the first run made still work
        probe=lambda device, screen: {"node_api": bool, "mesh": bool},
    ),
)
```

The signatures, one per line:

- `background(device, screen) -> bool`
- `foreground(device, screen) -> bool`
- `process(device, screen) -> {"pid": int, "started": str}`
- `log(device, screen, since_s) -> Iterable[str]`
- `session(device, screen) -> bool`
- `probe(device, screen) -> {name: bool}`

`device` is the run spec's device name and `screen` is the `Screen` the first run drives.

**`since_s` is a wall-clock epoch.** It is seconds since 1970-01-01 UTC, a float, read from the runner's clock
(`time.time()`) by the engine at the moment before it called `background` or `foreground`. It is not the engine's
monotonic clock and not an offset from the leg's start. The engine passes only those two values:

- the time before `background`, when it looks for `background_line` and for the `absent` lines;
- the time before `foreground`, when it looks for `foreground_line`.

A host maps it to what its log takes: `adb logcat -T` takes an epoch, and a file is filtered by each line's own
time. `log` answers every line at or after `since_s`, each time it is asked. A host whose device clock is not the
runner's cannot compare times. It notes its place in the log inside its own `background` and `foreground`, and
answers the lines after that place.

What each method is for:

- `background` and `foreground` are always called. `True` means done. `False` means the host declined, which is an
  `error`.
- `process` is called only for `same_process`, `log` only for a line or `absent`, `session` only for `session`,
  `probe` only for `probes`. A host implements what its specs ask.
- `probe` may answer more names than a cycle asks. A name a cycle asks that it does not answer is `unimplemented`,
  naming the probe. A probe counts as up only when its value is `True`.

### What the engine does

Per cycle:

1. It reads `process` and `session`. A session that is already dead is an `error`: the cycle cannot judge it, and
   the app is not sent to the background.
2. It calls `background` and holds `hold_s`. It reads `log` every 0.5 seconds until `background_line` is there, then
   stops reading and sleeps the rest of the hold.
3. It calls `foreground`. It then reads `log` and `probe` every 0.5 seconds, for at most `resume_within_s`, until
   `foreground_line` is there and every probe asked for is true. With neither a `foreground_line` nor `probes` it
   waits for nothing.
4. It reads `process` again. A different pid or start is a `fail`: "restarted: pid 4211 → 4780".
5. It reads `log` since the `background` call once more, and looks for each `absent` regex. A match is a `fail`
   that quotes the line.
6. It reads `session`. False is a `fail`.

The `absent` lines are those of the whole cycle: the time in the background and the return. A second start on
return is logged after `foreground` was called, so a window that ended at that call would not see it.

Every failure found is in the row. The engine does not stop at the first one, so a restart that also never logged
its foreground line says both.

Once `background` has been called and has not answered false, `foreground` is called exactly once, whatever
happened in between. This includes a `background` that raised, because where the app is then is not known. Nothing
that follows runs against a backgrounded app.

### The verdicts

| what happened | status | the row says |
|---|---|---|
| everything asked for held | `pass` | |
| the host registers no `lifecycle` part | `unimplemented` | "the host registers no `lifecycle` part" |
| the part lacks a method the cycle needs | `unimplemented` | the methods, by name |
| `probe` does not answer a name the cycle asks | `unimplemented` | the probe, by name |
| a host method raised | `error` | "the host's lifecycle.log raised RuntimeError: ..." |
| a host method answered the wrong shape | `error` | the method and what it answered |
| `background` or `foreground` answered false | `error` | "declined" |
| `session` was false before the cycle | `error` | "the session was already dead" |
| the mesh deadline cut the hold or the wait | `error` | where it was cut; "the cycle was not judged" |
| the pid or the start changed | `fail` | "restarted: pid A → B" |
| `background_line` was not seen in the hold | `fail` | the line and the seconds held |
| `foreground_line` was not seen in time | `fail` | the line and the seconds waited |
| a probe was not true in time | `fail` | the probes and the last answer |
| a line matched an `absent` regex | `fail` | the regex and the line |
| `session` was false after the return | `fail` | |
| the first run did not pass | `fail` | "not attempted" |

A quoted log line is scrubbed of the run's secrets and of anything shaped like a token, put on one line, and cut
to 200 characters.

### The row

The first run's record has a `cycles` member: one row per cycle. The leg reads it into a `cycles` row of its own
record, with every cycle's row under `cycles`, and the leg's verdict takes the worst.

| member | value |
|---|---|
| `name`, `kind`, `device`, `after` | as the spec gave them |
| `step` | the step the cycle followed, or `null` when it did not run |
| `status`, `why` | one of the four statuses, and every failure found |
| `hold_s`, `resume_within_s` | as the spec gave them |
| `held_s` | seconds the app was in the background |
| `background_line_s` | seconds from the `background` call to the read that first saw the line, or `null` |
| `foreground_line_s` | seconds from the `foreground` call to the read that first saw the line, or `null` |
| `probes_s` | seconds from the `foreground` call until every probe asked for was true, or `null` |
| `process_before`, `process_after` | the two process identities, `{pid, started}`, or `null` when not read |
| `probes` | the probes the cycle asked for |
| `background_at`, `foreground_at` | the two `since_s` values the engine passed, wall-clock epochs, to the millisecond |
| `seconds` | how long the whole cycle took |

The three timings are measured on the engine's clock at the read that saw the thing, so they are late by up to
0.5 seconds plus the time the host's `log` or `probe` took.

**The first run's exit code is the first run's.** A cycle that failed does not change it, and the suites after it
still run. The cycle's status reaches the verdict through the leg's `cycles` row, as a still's does through the
`stills` row. A first run that passed and left no row for a cycle is an `error`, by name.

### Stills, clips and the cut list

With `capture: stills`, each cycle takes two stills through the run's camera: `<name>_before`, before `background`
is called, and `<name>_after`, once the cycle is judged. They have frames and a noise floor like any still, they
are in the manifest, and an A/B comparison shows them like any moment. A spec with `cycles` and no `stills:` of its
own can be captured with `stills`. A cycle that did not run leaves both moments in the manifest as an `error` that
says why. The run's own `end` stills are taken at the device's last step, before any `end` cycle sends the app away.

A clip keeps recording across a cycle. The cut list marks `cycle <name>` twice, with the edges `background` and
`foreground`.

### Time

A cycle's hold and its wait for the resume stop at the mesh deadline, as a pace's holds do: the leg hands the
first run what is left on the mesh clock. A cycle cut there is an `error`.

Resolve refuses, by name:

- `cycles` in a mode that holds a mesh and is not `run`;
- a cycle on a device no leg of the run drives, including a run with no `platforms`;
- two devices on one leg;
- a leg whose cycles' `hold_s` plus `resume_within_s`, added to the pace's holds when the run is paced, alone reach
  the mesh's minutes or the 30 minutes a leg gives its first run. The first run itself comes before them, so a run
  that fits this check can still run out of mesh.

The resolve summary states each cycle: "cycle `sleep_resume` (background) on device app after its last step: 45 s
in the background, then at most 20 s to resume (legs: android, ios)".

### A/B

A cycle runs in both arms. `ab compare` puts each arm's cycle rows in the comparison record (`arms.<arm>.cycles`:
`status`, `why`, `background_line_s`, `foreground_line_s`, `probes_s`, `held_s`) and the page has a table with one
line per cycle and arm. A cycle's status counts through its arm's verdict. The two arms' timings are shown and not
judged against each other.

### Not built

- Killing the app. That is a restart, which `chaos` owns.
- A device going offline.
- More than one device in a cycle.
- Cycles in a scene or a dial.
- Reading the log's own timestamps. The engine sees plain lines, so its timings are its own reads.
