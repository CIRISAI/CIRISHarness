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

Mode `scene` runs the run spec's scene on the leg's device, its media fetched and checked before `boot`. With
`capture`, the leg also takes stills and clips and leaves a cut list and a contact sheet, uploaded as
`harness-capture-<leg>` and `harness-clips-<leg>`. In an A/B run each platform has two legs, `<platform>-a` and
`<platform>-b`, and every artifact is named by the leg. All of this is in [capture-and-ab.md](capture-and-ab.md).
