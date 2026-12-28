# Changelog

Each release is a git tag `vX.Y.Z`. The version lives in `src/ciris_harness/__init__.py`, and the reusable
workflow's `HARNESS_VERSION` is held to it by a test. Callers pin a tag (`harness.yml@vX.Y.Z`).

## Unreleased

- **A paced film of a with-AI first run is planned with the texts its leg types** (CIRISClient run 52377202096).
  `resolve` counts a paced run's holds from its plan, and planned `new_id_with_agent` with the default texts alone,
  so a `pace:` on a `model: mock:llm` run was refused before any leg started: "the trace types into ['model'], texts
  the model does not hold". It now plans with `with_ai.plan_texts`, as the legs and the gate job do. Node-only runs
  are counted as before.
- **A suite's output is on the job's log while it runs** (#75). A mesh or lane suite printed nothing until it ended, 26
  minutes on CIRISServer's full list. Each line now appears as the suite writes it, scrubbed like `log_tail`, behind
  `  | `, so nothing a suite prints is taken for a workflow command. After a minute with nothing said, a line says the
  suite is still running and for how long. The record and the last line are as before.
- **`call_matrix.requires_env`** (#76) names the variables the consumer's command needs. One that is not set stops the
  run before any node starts, where it used to read as every cell failing. An older engine refuses the member by name.
- **A token is sent to the host it is for, and not on to a redirect's** (#107): the card bundle's read of the GitHub
  API, the issue and artifact mailboxes, and the check of a provider's key. urllib copies a request's headers to any host
  it is redirected to. None of these is redirected today.
- **The gate job's record is scrubbed** of secret-named environment values, like every other job's (#107).
- **Two lines that left something out** (#106): the `agent` format counts the names past its bound, and a call matrix
  whose two nodes did not come up names what broke beside what failed.
- **A call socket's label is read once the socket is open** (#103, its first part), so a node that gives way at that
  moment is not hung up on by the harness and then failed for it.
- **More scenarios of the server** (#109): connect requests, leaving, contacts and blocking, Start over, flags, the
  accord, the registry. None is in the full list yet.
