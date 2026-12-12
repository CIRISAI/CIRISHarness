# Roll on a platform leg

An upgrade in place, on the runner the users have: the old version runs, and the new one replaces it. Back to the
[README](../README.md). The other form of `roll`, where the old version lays a home down and the new version boots
it in the mesh job, is in [mesh-job.md](mesh-job.md).

## What it checks

A roll whose spec names `upgrade:` is the in-place form. It runs on a platform leg (the `platforms` input:
`windows`, `macos`, `linux`, ...), in mode `roll`.

1. The leg's host installs and runs the from-version. It reads `leg.roll["from"]`, the version `resolve` decided
   from `roll.from` (or the `target` input). This uses the host's own `install`, `node`, `launch` and `health`, so a
   Windows or macOS runner works as Linux does.
2. `version` must print the from-version. It is polled until `ready_timeout_s`.
3. `baseline` runs, when named. Its `BASELINE=<value>` line becomes `{baseline}`.
4. With `while_running: false`, `stop` runs first. By default the upgrade starts while the from-version serves.
5. `upgrade` runs: the consumer's own command, such as an installer or the app's `upgrade --to {to_version}`.
   The engine never decides how a version is upgraded. It is bounded by `upgrade_timeout_s`.
6. `version` must print the to-version within `ready_timeout_s`.
7. No `leftovers` glob may match anything (for example the `~`-prefixed directories pip leaves on Windows).
8. `check`, the consumer's state check, must exit 0. It is bounded by `check_timeout_s`. This is the oracle: did
   the from-version's data survive?

A command that exits non-zero is `fail`: the product did not upgrade. A bound that runs out is `error`, naming the
bound. Teardown always runs, and the log gate reads the leg's logs.

## The spec

```yaml
roll:
  component: agent
  from: "pypi:2.19.1"
  while_running: true
  version: "{python} tools/dev/probe_version.py --url {node_url}"
  upgrade: "{python} -m pip install --force-reinstall {to_bin}"
  baseline: "{python} tools/release/check_longjump_state.py --home {home} --emit-baseline"
  check: "{python} tools/release/check_longjump_state.py --home {home} --baseline {baseline}"
  leftovers: ["{site_packages}/~iris_*"]
  upgrade_timeout_s: 600     # default 600, at most 2700
  ready_timeout_s: 180       # default 180, at most 1800
  check_timeout_s: 300       # default 300, at most 1800
```

- Commands are argv, never a shell line. Their slots are a leg suite's (`{python}`, `{node_url}`, `{work}`,
  `{evidence}`, the host's `leg.vars`), plus `{from_version}`, `{to_version}`, `{to_bin}`, `{baseline}`, and
  `{home}` when the host sets `leg.vars["home"]`.
- `fixture`, `boot`, `from_boot`, `to_boot` and `deny` belong to the mesh form and are refused here.
- The record's `roll` member says what was rolled: the component, the from identity, the to version and binary,
  and whether it ran while serving. Each phase is a `roll: <phase>` row on the board.

## The to-version

It is the run's own component (the `agent` or `server` input).

- When that is `build`, the to-version is the branch's own commit, built by the build job and installed on the leg
  by `ciris-harness install --built-only`. `{to_bin}` is that build, and `{to_version}` is what it says to
  `--version`. This tests the change being made, not two published versions.
- A build runs only on a runner like the one it was built on. A leg whose runner differs from the build's
  `runs_on` is `unimplemented`, naming both, and nothing boots. Declare `build.<component>.runs_on` for that
  runner to build it there.
- Otherwise `{to_version}` is the resolved version, and there is no `{to_bin}`. A command that names it is an
  `error`.

## Where it runs and what is proven

- The in-place form in the mesh job (no `platforms`), and the mesh form on a leg, are each `unimplemented` by name.
- The host's `install` must install `leg.roll["from"]`. It never runs the upgrade.
- This has been run against a fake host and a fake app only. No real Windows or macOS runner has run it yet.
