# Changelog

Each release is a git tag `vX.Y.Z`. The version lives in `src/ciris_harness/__init__.py`, and the reusable
workflow's `HARNESS_VERSION` is held to it by a test. Callers pin a tag (`harness.yml@vX.Y.Z`).

## Unreleased

- `seat_peer_memory`: `reach: canonical` (CIRISHarness#2). No private seat; each throwaway starts as a shipped
  install does (no `--bootstrap`), so it dials the production canonical. Its arrival is read from its own metrics:
  `mesh_node_repl_started` >= 1, then `mesh_row_admitted` > 0 and quiet (`sync_quiet_s` 15, `sync_every_s` 2,
  `sync_cap_s` 600). Defaults in this mode: `churn` 8 and `per_peer_s` 30, since each peer makes the production
  seat serve a whole first sync; the record keeps the rows admitted in all. The harness takes no seat reading: the record says
  `seat: {readings: external}`, lists each phase's UTC start and end (and each wave's), and the memory step is
  `unimplemented` until the readings are attached. `reach` is `private` or `canonical`; anything else is refused by
  name. The returning legs, the seat restart and the seat tools are `unimplemented` by name in this mode.
- `ciris-harness churn attach --record <record> --readings <file.jsonl>`: checks the readings (malformed lines
  refused by number), reduces them with the private mode's code, matches them to the phases (a `label` wins), and
  judges the step as on a private seat. `pass` or `fail` only when the seat's own sessions over the window are
  within `session_tolerance_pct` (10) of the departed peers, else `unimplemented` with every number; a negative
  heap delta is never a pass. Writes `<record>.judged.json` beside the original, with both files' sha256; an
  existing judged file is refused unless `--force`. The run holds every phase, the settled window included, before
  teardown.
- A private seat's readings also keep the `data.replication_sessions` and `data.persist_ask` blocks when present.

## 0.3.0 (2026-12-11)

- A/B: `ab` and `ab_variant` run the same spec on two arms of the client, against the same server and seed. The
  run writes each arm's record, a comparison record and a side-by-side page. Each arm is held to the cap like any
  leg.
- Capture: `capture: stills` and `capture: clips` on platform legs, through the host's `still` and `record` parts.
  `capture: marketing` is a scene's stills and clips together, with a cut list and a contact sheet.
- Scenes: mode `scene` runs beats across devices, with pace, content, supplied media (by URL and sha256) and
  display names. A scene with devices on several runners is driven through a mailbox, with the optional secret
  `HARNESS_RENDEZVOUS_TOKEN`.
- `seat_peer_memory`: a seat-tools hook (`seat_tools`) run once on the settled seat, and a holdings record
  (`holdings`) per peer. A churn the run-time guard cuts short is `error` and says how many peers ran.
- Every third-party action in both workflows is pinned to a full commit SHA, and a test fails on a tag ref.
- Checkouts set `persist-credentials: false`; a test holds both workflows to that and to no `${{ }}` in a `run:`.
- Teardown: a process group that refuses SIGTERM (EPERM on macOS) no longer leaves the groups after it running.
- Mesh: a provider that returns no verdict is `error`, not `pass`.
- Verdict: the workflow passes every job's result and resolve's plan. A gate, mesh or platform job that failed, was
  cancelled, or was skipped when it should have run, and left no record saying why, is `error` by name.
- Resolve: a hand dispatch names only a `CIRISAI/<repo>[@<ref>]` consumer; any other owner is refused by name.
- Redaction: `Authorization: <scheme> <credential>`, cookies, URL passwords, and environment secrets named
  `*_KEY`, `*_PASS`, `*_PAT` or `*_PASSPHRASE` are redacted.
- Tests: each test session takes its own slice of the stub-node ports, so suites on one machine do not collide.
- A ruff lint job; `py.typed`; classifiers and project URLs; dependabot for the pinned actions.
- SECURITY.md, CONTRIBUTING.md and this file.
- Resolve: a roll fixture that is another run's artifact (`artifact`, `pick`, or a `target` naming one) is
  `unimplemented` by name, and no job runs: the workflow's token is `contents: read` and cannot download it. The
  example callers drop the `actions: read` grant that never reached the jobs.

## 0.2.1 (2026-12-11)

- Suite: a suite that leaves no report names its last output lines in the record.

## 0.2.0 (2026-12-11)

- Build: a consumer's pull request can test its own build. `server: build` or `build:<sha>` runs the manifest's
  `build.<component>.cmd` in a new `build` job, checks the output, and uploads it. The mesh and platform jobs install
  it. A build job that ends failed or cancelled with no record is an `error` by name.

## 0.1.6 (2026-12-11)

- Platform: the leg's first run looks at the app before planning, and takes the card mode from the host.

## 0.1.5 (2026-12-11)

- Mesh: local runs use the binary that `install` recorded. One suite can be run by name (with what it `needs`).

## 0.1.4 (2026-12-11)

- Retry: a Gradle retry refreshes dependencies instead of replaying the cached failure.

## 0.1.3 (2026-12-11)

- The consumer's tree is importable through `PYTHONPATH`, not a `sys.path` edit.

## 0.1.2 (2026-12-11)

- The consumer's adapters module is imported from the consumer's tree.

## 0.1.1 (2026-12-11)

- Resolve: a hand-dispatched caller's own inputs no longer fail resolve.

## 0.1.0 (2026-12-11)

- First release as its own repository: the engine extracted from CIRISClient's card runner as the `ciris_harness`
  package, and the reusable workflow `.github/workflows/harness.yml`.
- Manifest version 2, the components resolver, the native mesh provider with the `seat_peer_memory` case, and the
  server's `candidate-X.Y.Z-cN` tags accepted as candidates.
- The package's own tests on Python 3.10 and 3.13, and the wheel build.
