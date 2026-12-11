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
| `output` | required. The produced executable, relative to the root and inside it |
| `setup_action` | optional. Exactly `./.github/actions/harness-build-setup`, a composite action in the CONSUMER'S repository that installs its toolchains and restores its caches (a workflow's `uses:` takes no expression, so the path is fixed; it must exist when the manifest is read). `examples/server/harness-build-setup/action.yml` is CIRISServer's, as a template |
| `runs_on` | optional, default `ubuntu-latest`. One runner label |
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
3. The `mesh` and `platform` jobs wait for it, and do not start on a failed build. They download the artifact
   (into `<work>/builds`), and `install` installs it as form `build`: `build.json` must name the resolved commit, the
   file's sha256 must be the one the build recorded, the execute bit (which an artifact drops) is restored, and
   `--version` must say what it said on the build's runner. The platform job also exports `HARNESS_SERVER_BIN` and
   `HARNESS_SERVER_BUILT` for the consumer's platform host. A build runs only on a runner like the one it was
   built on (`runs_on`): a platform leg on another OS fails its install by name, never falls back to a release.
4. The run record names the build's ref, command, duration, output sha256 and version. A build job that ended
   `failure` or `cancelled` without a record of its own is an `error` in the verdict, by name.

A caller tests its own build on every pull request with `server: ${{ inputs.server || 'build' }}`
(`examples/server/harness-caller.yml`).
