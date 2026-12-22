# Testing your own build

How a pull request tests the commit it is on, instead of a release. Back to the [README](../README.md).

A consumer's pull request tests ITS OWN build, not a release, with `server: build` (this commit) or `build:<sha>`
(a commit of the consumer's repository). The harness knows nothing about Rust or any one consumer: the manifest
says how the component is built.

    "build": {
      "server": {
        "cmd": "cargo build --profile harness --bin ciris-server",
        "output": "target/harness/ciris-server",
        "setup_action": "./.github/actions/harness-build-setup",
        "runs_on": "ubuntu-latest",
        "timeout_minutes": 60
      }
    }

| key | |
|---|---|
| `cmd` | required. One command line, run at the consumer's root as an argv (split like a shell, run without one): `&&`, `\|`, `;`, redirections and `$(` are refused by name; put a sequence in a script and name the script |
| `output` | required. The produced executable, relative to the root and inside it; with `kind: wheel`, a glob ending in `.whl` that matches the one wheel |
| `kind` | optional, default `executable`: one file that answers `--version`. `wheel` (agent only): one wheel the platform leg's host installs (below) |
| `setup_action` | optional. Exactly `./.github/actions/harness-build-setup`, a composite action in the CONSUMER'S repository that installs its toolchains and restores its caches (a workflow's `uses:` takes no expression, so the path is fixed; it must exist when the manifest is read). `examples/server/harness-build-setup/action.yml` is CIRISServer's, as a template |
| `runs_on` | optional, default `ubuntu-latest`. One runner label, or a map of runner OS (`linux`, `macos`, `windows`) to a label for a build per platform (below) |
| `timeout_minutes` | optional, default 60, at most 90. The engine ends the build at this bound and writes its record |

The components that build are `server` and `agent` (a client is the platform job's own build). Any other key, or a
`build` in a version-1 manifest, is refused by name.

What happens:

1. `resolve` resolves `build` / `build:<sha>` to a full commit and records the component as `{form: build, ref,
   cmd, output}`. When the manifest declares no `build.<component>` the component is `unimplemented`, never a pass.
   Its output `build` is the build job's matrix.
2. The `build` job (only when some component resolved to a build) checks the consumer out at that commit, runs the
   setup action when one is declared, and runs `ciris-harness build`: `cmd` under retry-on-fetch (a fetch failure is
   retried, a compile error never), bounded by `timeout_minutes`; then `output` must be an executable file; its
   sha256 and `--version` are recorded with the duration. The binary and its `build.json` are uploaded as
   `harness-build-<component>`, and the record `build-<component>.json` as `harness-records-build-<component>`
   (14 days). The job's `timeout-minutes` is a literal (195) and every step has its own limit.
3. The `mesh` and `platform` jobs wait for it, and do not start unless it ended `success`. They download the artifact
   (into `<work>/builds`), and `install` installs it as form `build`: `build.json` must name the resolved commit, the
   file's sha256 must be the one the build recorded, the execute bit (which an artifact drops) is restored, and
   `--version` must say what it said on the build's runner. The platform job also exports `HARNESS_SERVER_BIN` and
   `HARNESS_SERVER_BUILT` for the consumer's platform host. A build runs only on a runner like the one it was
   built on (`runs_on`): a platform leg on another OS fails its install by name, never falls back to a release.
4. The run record names the build's ref, command, duration, output sha256 and version. A build job that ended
   anything but `success` without a red record of its own (`failure`, `cancelled`, or `abandoned`: a build that
   never got a runner) is an `error` in the verdict, by name, and so are the platform legs that were skipped after
   it: "no platform leg ran: 3 skipped (linux, windows, ios), after the build job ended abandoned". A build that
   failed and said so is the run's `fail`, and the jobs that waited for it add no row
   ([reference.md](reference.md#the-verdict)).

## A wheel

The agent's build may be a wheel installed on the leg, not an executable. It says so (the server is booted by the
harness itself, so its build is always one executable; `kind: wheel` on `build.server` is refused by name):

    "build": {
      "agent": {
        "cmd": "python -m build --wheel --outdir dist",
        "output": "dist/*.whl",
        "kind": "wheel",
        "setup_action": "./.github/actions/harness-build-setup"
      }
    }

What changes, step by step:

1. `resolve` puts `kind: wheel` in the component's identity and the build matrix entry.
2. After `cmd`, the glob must match exactly one file: none, or two (a stale `dist/`), is a `fail` naming what it
   matched. The file's name must parse as a wheel's (`name-version-python-abi-platform.whl`) and its
   `*.dist-info/METADATA` must name the same version, or the build fails by name. `--version` is not asked. The
   record names the wheel's file name, its own version, its tags, the runner's OS, and `any_os`: true for a
   pure-Python wheel (`py3-none-any`), with a sentence saying it is usable on a runner of any OS.
3. `install` checks the commit and the sha256 as for an executable, and then does NOT install the wheel: it hands
   the path over. The platform job exports `HARNESS_<NAME>_WHEEL` (the path) and `HARNESS_<NAME>_BUILT` (the
   commit); the leg document has it as `leg.builds["agent"]` (`wheel`, `version`, `any_os`, `sha256`, `ref`); a
   leg suite and a mesh suite have it as `{agent_wheel}`. The host installs it (in `install` or `node`), into the
   Python it runs the agent with. In a mesh suite `{agent_bin}` and `{agent_python}` are unavailable for a wheel build,
   by name.
4. A platform wheel built on one OS is `unimplemented` on a runner of another OS, by name, before the leg brings
   anything up. A pure-Python wheel is usable on any OS, and the record says so.

The record's `builds` member on each leg says which wheel it was handed, its version and whether it is pure Python.

## A build per platform

A platform-tagged wheel (`cp312-cp312-win_amd64`), or a native executable, runs only on a runner of the OS it was
built on. Its legs on other OSes each need a build on their own OS. `runs_on` says so as a map of runner OS to label:

    "build": {
      "agent": {
        "cmd": "python tools/dev/harness_build.py wheel",
        "output": "dist/*.whl",
        "kind": "wheel",
        "runs_on": {"linux": "ubuntu-latest", "macos": "macos-15", "windows": "windows-latest"}
      }
    }

The keys are the OSes of the runners the jobs run on, not the leg names: an Android leg runs on a Linux runner and
takes the `linux` build, an iOS leg runs on a macOS runner and takes the `macos` one, and the mesh and suite jobs run
on Linux. Any other key is refused by name (`android` says it means `linux`), and so is an empty map. `cmd`,
`output`, `kind`, `setup_action` and `timeout_minutes` stay one declaration: the same command runs on each runner.

What changes, step by step:

1. `resolve` emits one build matrix entry per OS the run's jobs need that the map names, and ONLY those: a run with
   `platforms: linux android` builds on one Linux runner, never on the costly macOS one. Each entry has `platform`
   (`macos`) and `name` (`agent-macos`). An OS a leg needs and the map lacks is a line of resolve's `unimplemented`
   and summary, naming the legs: `build agent: build.agent.runs_on builds on ['macos'], not windows, so the leg(s)
   windows on a windows runner have no build of it`.
2. Each entry builds on its own runner. A runner that is not of the entry's OS (a `runs_on.macos` that names a Linux
   runner) fails the build by name. Its artifacts are `harness-build-agent-macos` and
   `harness-records-build-agent-macos`, its record `build-agent-macos.json`, which names the build's `platform`,
   `runs_on`, `os` and `sha256`.
3. The mesh and platform jobs download every platform's build; `install` takes the one whose `platform` is this
   runner's OS, checked as above. A runner whose OS the map does not name is `unimplemented` by name, never handed
   another OS's build; a named OS whose artifact is missing fails, naming the artifact.
4. A leg whose OS the map does not name is `unimplemented` (`build agent`) before it brings anything up, also when
   no build job ran at all (only Windows legs asked, and the map builds on macOS alone). The leg's `builds` and its
   record's `builds` name the `platform` and `runs_on` of the build it was handed.

A one-label `runs_on` is unchanged: one entry, without `platform` or `name`, its artifacts named by the component.

A pure-Python wheel (`py3-none-any`) needs no map: built once, on any runner, it is usable on every OS (step 4 of
"A wheel" above). A map for one would build the same wheel on each runner, and a macOS runner costs the most.

A caller tests its own build on every pull request with `server: ${{ inputs.server || 'build' }}`
(`examples/server/harness-caller.yml`).
