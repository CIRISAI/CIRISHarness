# Contributing

Thanks for helping. This file is short on purpose. Read it before your first pull request.

## Set up

You need Python 3.10 or newer and git.

```sh
git clone https://github.com/CIRISAI/CIRISHarness
cd CIRISHarness
python3 -m venv .venv && . .venv/bin/activate
python -m pip install -e . pytest ruff==0.17.7
```

## Run the checks

```sh
python -m pytest -q tests      # the whole suite, about a minute and a half
ruff check src tests           # the lint rules are in pyproject.toml
```

CI runs both, on Python 3.10 and 3.13. Read the pytest summary line before you push.

Some tests start small stub servers on local ports 5100 to 5299. Each test session takes its own 50-port slice
(`tests/conftest.py`), so up to four copies of the suite can run on one machine at once.

## Rules the code keeps

**Layering.** The package imports the standard library, PyYAML and itself, nothing else. Its modules are exactly
`harness_config.ENGINE_MODULES`. It never imports a consumer's code by name and never edits `sys.path`; a consumer
plugs in through its manifest (`ciris-harness.json`) and its adapters module. `tests/test_layering.py` fails
otherwise. Need a new dependency? Open an issue first.

**Four verdicts.** Every result is `pass`, `fail`, `unimplemented` or `error`. There is no partial credit.

- `unimplemented` is never a pass. Say what is missing, by name.
- A parser that finds nothing where the thing plainly exists must fail loudly, not pass.
- A missing verdict is an `error`, never a default `pass`.
- Do not catch a broad exception and carry on as if nothing happened. If you must catch it, record it.

**Show the red path.** A new check must be seen to fail on a planted defect before it is believed. Most tests here
plant one; follow that pattern.

**The workflow.** `.github/workflows/harness.yml` is used by other repositories, so treat it like a public API.

- Do not rename or remove an input, an output or a job without a version bump and a changelog line.
- Pin every third-party action to a full commit SHA with `# vX.Y.Z` after it.
- This repository's own action, `.github/actions/runtime-env`, is taken by commit too
  (`CIRISAI/CIRISHarness/.github/actions/runtime-env@<commit> # runtime-env`), because a called workflow cannot use
  a `./` action of ours. To change it, commit the change, then in a second commit move the pin in every workflow
  and the digest in `tests/test_artifact_mailbox.py`. A pinned commit must stay in `main`'s history: merge such a
  pull request with a merge commit, never a squash or a rebase.
- Never put `${{ }}` inside a `run:` block. Pass the value through `env:`.
- Name every secret. Never `secrets: inherit`.

The tests in `tests/test_workflow*.py`, `tests/test_platform_workflow.py` and `tests/test_action_pins.py` hold these.

## Commits and pull requests

- Use conventional commits: `feat:`, `fix:`, `test:`, `docs:`, `ci:`, `build:`, with a scope when it helps
  (`fix(teardown): ...`).
- One change per commit. Each commit leaves the tests green.
- A behaviour change gets a test that fails before it and passes after it.
- Add a line under "Unreleased" in `CHANGELOG.md`.

## Releases

A maintainer bumps `__version__` in `src/ciris_harness/__init__.py` and `HARNESS_VERSION` in `harness.yml` (a test
holds the two equal), updates the example callers' `@vX.Y.Z`, moves the changelog's "Unreleased" lines under the new
version, and pushes an annotated tag `vX.Y.Z`.
