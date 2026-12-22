# Security

## Reporting a problem

Please report a vulnerability privately. Do not open a public issue with the details.

- Use GitHub's private reporting: the repository's **Security** tab, then **Report a vulnerability**.
- If that button is not there, open an issue that says only "security contact requested". A maintainer will reply
  with a private channel.

Say which version or commit you looked at, what an attacker can do, and how to reproduce it. We aim to reply
within a week.

Supported versions: the latest `vX.Y.Z` tag. Fixes are not backported.

## What the reusable workflow does with your repository

A consumer calls `.github/workflows/harness.yml` from its own workflow. The called workflow runs in the caller's
repository, on the caller's runners, with the caller's token. This section says what it touches.

**Your code.** Each job checks out your repository at the commit being tested and runs the engine in it. The
engine then runs commands *you* declared in your `ciris-harness.json` and run spec: your build command, your suites,
your setup actions (`.github/actions/harness-build-setup`, `.github/actions/harness-platform`). It runs what your
repository says, so a pull request that changes those files changes what runs. Decide which events may call the
harness with that in mind. In particular, do not call it from `pull_request_target` with a fork's code checked out.

**Hand dispatch.** A run started by hand from this repository's Actions tab takes `consumer: CIRISAI/<repo>@<ref>`.
Any other owner is refused in `resolve`, because the dispatched run would run that repository's code with this
repository's token and secrets.

**The engine that runs.** Every job installs the released engine at the workflow's `HARNESS_VERSION`, which is the
tag you pinned. Nothing in your checkout replaces it. (Up to v0.7.2 a `harness/pyproject.toml` naming
`ciris-harness` in the checkout was installed instead; no consumer carries one now, and that branch is gone.)

**Secrets.** The workflow never uses `secrets: inherit`. It declares five optional secrets by name
(`OPENROUTER_API_KEY`, `ANTHROPIC_API_KEY`, `DEEPINFRA_API_KEY`, `MEDIA_TOKEN`, and `HARNESS_RENDEZVOUS_TOKEN`, the
fallback mailbox described below) and receives only the ones your caller passes. The model provider keys are set in the environment of these steps only: the `platform` job's step
that runs the leg (for your app, your node, the with-AI first run's key check and its `api_key` text, which is
read from the environment and never put on a command line), the `mesh` step that runs your suites (a suite's
`{model}` names the provider), and, in a lane of a suite run that starts no node, the step that runs the lane's
suites and the lane's teardown; and the platform leg's engine teardown. Teardown runs only the harness's own code and
has the keys for one thing: to replace them in the evidence before the upload. No other step has them, and a test holds the workflow to that. The with-AI key
check sends the key only to its own provider's key endpoint (OpenRouter, Anthropic).

**The mailbox of a run across runners.** A dial or a scene across runners passes its messages through the run's
own artifacts ([docs/cross-runner.md](docs/cross-runner.md)). It needs no secret from you. Four steps hold the
job's runtime credential (`ACTIONS_RUNTIME_TOKEN`) for it: the probe in `resolve`, a node chunk's hold step in
`mesh`, a leg's run step in `platform`, and the sweep in `verdict`. A test holds the workflow to those four.

- GitHub gives this credential to every job, whatever your caller grants. It is what `actions/upload-artifact` and
  `actions/cache` use, so it can write, read and delete this run's artifacts and use your repository's Actions
  cache. It is the job's own and expires with it: a job with a 55-minute limit held one good for 65 minutes.
- The runner hands it to actions, not to `run:` steps. This repository's action `.github/actions/runtime-env` (one
  file, no dependencies, taken by commit) returns it as step outputs, masked, and only those four steps take it.
  The action runs only in a dial or a scene.
- The hold step and the leg's run step also run your suites. Your own commands can read the credential there, as
  they can read the model keys. Any action your setup hooks use has always received it from the runner.
- Messages are not encrypted, and anyone who may read your repository's artifacts can read them until the verdict
  job deletes them. On a public repository that is any signed-in user. The harness refuses to send a value that is
  named like a secret or looks like one, but it cannot know every secret: send none.
- The optional secret `HARNESS_RENDEZVOUS_TOKEN` is a fallback mailbox, one issue in your repository. Its steps are
  the same four, with opening the issue in `resolve` in place of the probe. An issue on a public repository can be
  read by anyone and commented on by any signed-in user, and the issue mailbox does not check who wrote a comment.

**Fixtures are not redacted.** A fixture a run makes (`fixture_out`) is the node's home: its keys, its owner's
credentials, its data. Make one only from a throwaway identity created for it. The harness packs only a home the
run itself created, and uploads it as its own artifact, never inside the records. Nothing in the workflow or the engine sends a secret anywhere else.

**The token.** Jobs get `contents: read` (the workflow sets it at the top level). `GH_TOKEN` is set from
`github.token` in the jobs that read release assets or artifacts, or that take your cards: `resolve`, `gate`, `mesh`,
`suite` and `platform`, and on the one step of `verdict` that runs your joint checks. A preview client's cards are
found through the GitHub API. Of the two reads that take the cards, that one sends the token and the download of the
bundle does not. An error about it says whether a token was set, never the token. Checkouts do not persist the
token in `.git/config`.

**Inputs.** No input is pasted into a shell line. Each reaches a step through `env:`, and `resolve` checks every
input it knows the form of (mode, platforms, model, lanes, components, ...) before the other jobs start. A test fails if any `run:` block contains `${{ }}`.

**Records and artifacts.** Run records, logs and builds are uploaded as artifacts and kept 14 days. Anyone who can
read your repository's Actions runs can download them. Before a record or log is written, the engine redacts
secrets by key (`token`, `secret`, `password`, `authorization`, `api_key`, ...), by value (every string found under
such a key, and every secret-named environment variable), and by pattern (`Bearer ...`, `Authorization: Basic ...`,
cookies, passwords in URLs). Redaction is a safety net, not a guarantee. These get through, by design:

- A secret shorter than six characters inside a longer line. (A short secret is still hidden when it is a whole
  value.) Replacing every short string wherever it appears would also rewrite ordinary words and numbers.
- A number under a secret-named key, such as `"token": 123456`. Numbers and flags under such keys are kept, so
  counts like `tokens_used: 512` stay readable. A numeric PIN or code is not hidden.
- A secret used as a dictionary key, such as `{"<token>": {...}}`. Keys are never changed.
- A secret written in a shape the patterns do not know.

Do not print secrets, do not key a record by one, and give numeric secrets a string form your suite never logs.

**A lane's evidence** (a suite's `{work}/evidence/` in a suite run that starts no node, uploaded as
`harness-evidence-suite-<lane>`) is the suite's own files, not parsed. The harness removes symlinks and anything that
is not a plain file or directory from it, and replaces each secret-named environment value it finds with
`[redacted]`, after the suite and again in teardown. That catches a value written as it is, and nothing else:

- A value under six characters is not replaced.
- A compressed, encoded or encrypted copy (a `.gz`, base64, URL-encoding, hex, an archive) is not caught.
- A secret that is not in the environment of a secret-named variable is not known to the harness.

Write no secret to your evidence.

**Evidence is uploaded only after a successful scrub; evidence the harness cannot scrub is deleted, never
uploaded.** This holds for every evidence artifact the workflow uploads (`harness-evidence-suite-<lane>` and
`harness-evidence-platform-<leg>`):

- The scrub never stops at a file it cannot open, read or rewrite (a suite's container running as root wrote it with
  mode 600, say). It makes a file or directory the runner user owns readable and scrubs it. Anything it still cannot
  scrub it removes, and the record names it as `removed: could not scrub (<reason>)`.
- If teardown raises, at the scrub or anywhere before it (including a cancel), it deletes every evidence directory
  it knows of and writes the deletion to `teardown.json`.
- A scrub that finishes leaves `harness-scrubbed.json` in the directory. That file holds the scrub's summary and a hash
  of every file the scrub left. Before each evidence upload, a gate step (`ciris-harness teardown --gate`) deletes
  every evidence directory whose marker is missing or no longer matches its files. The upload runs only when the gate
  answers `ship == 'true'`. So a run cancelled before teardown uploads no evidence at all. Neither does a teardown
  that died, or evidence a process wrote after the scrub. A file the runner user can neither scrub nor delete keeps
  that directory's whole upload off.

The platform leg's teardown has the three model keys for the same reason as the suite lane's: to replace them in the
leg's `evidence/` before the gate.

**Third-party actions.** Every action the workflow uses is pinned to a full commit SHA.
