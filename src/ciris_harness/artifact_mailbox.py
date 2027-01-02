"""The mailbox of a run across runners, kept in the run's own artifacts. No token a person makes.

    ciris-harness mailbox probe                                  # can this job reach the run's artifacts? (exit 0/1)
    ciris-harness mailbox place --box 4881-1 --me a --peers a,b  # the self-test's place: a barrier, then ping and pong
    ciris-harness mailbox sweep --assert-empty                   # delete the run's mail; fail if any is left

WHAT IT IS. A runner takes no inbound connection, so the places of a run cannot reach each other. Each job of a run
does hold a credential for the run's own artifacts: the one actions/upload-artifact and actions/download-artifact
use. A message is one small artifact; a place reads by listing the run's artifacts. Nothing leaves the run, and the
caller grants nothing: a job with `contents: read` alone has this credential.

THE CREDENTIAL. The runner gives two variables to actions (not to `run:` steps): ACTIONS_RUNTIME_TOKEN, a JWT whose
`scp` claim holds `Actions.Results:<run backend id>:<job backend id>`, and ACTIONS_RESULTS_URL, the results service.
This repository's action `.github/actions/runtime-env` returns both as step outputs, and the workflow hands them to
the steps that use the mailbox, and to no other step.

THE CALLS are what @actions/artifact makes (actions/toolkit, packages/artifact/src/internal; read at commit 0c3a9c3;
`version: 4` is the zip artifact actions/upload-artifact v4 writes, where the toolkit's newest sends 7 and a MIME type).
Each is a POST of JSON to `<origin of ACTIONS_RESULTS_URL>/twirp/github.actions.results.api.v1.ArtifactService/<Method>`
with `Authorization: Bearer <token>`; members are the proto's own names (snake_case), an int64 is a string, a
wrapped string is a bare string, a timestamp is RFC 3339:

    CreateArtifact        {workflow_run_backend_id, workflow_job_run_backend_id, name, expires_at, version: 4}
                          -> {ok, signed_upload_url}
    (the body)            PUT <signed_upload_url>, `x-ms-blob-type: BlockBlob`, the zip as the body -> 201
    FinalizeArtifact      {..., name, size: "<bytes>", hash: "sha256:<hex>"} -> {ok, artifact_id}
    ListArtifacts         {workflow_run_backend_id, workflow_job_run_backend_id}
                          -> {artifacts: [{workflow_run_backend_id, workflow_job_run_backend_id, database_id, name,
                                           size, created_at}]}      (every job's artifacts, not only the caller's)
    GetSignedArtifactURL  {workflow_run_backend_id, workflow_job_run_backend_id, name} -> {signed_url}
                          (the ids are the WRITING job's, from the list; then GET <signed_url> -> the zip)
    DeleteArtifact        {workflow_run_backend_id, workflow_job_run_backend_id, name} -> {ok, artifact_id}

THIS IS AN INTERNAL INTERFACE OF GITHUB'S. It is not documented and may change. `.github/workflows/mailbox-selftest.yml`
runs it on real runners on every push and every day: two operating systems, directly and through a reusable-workflow
call. When it changes, a run sees it in `resolve` (the probe), which then says `unimplemented` by name, or takes the
issue mailbox if the caller passed HARNESS_RENDEZVOUS_TOKEN (crossrun.py).

A MESSAGE is the artifact `harness-mail-<box>.<place>.<seq>.<key hash>`. `<box>` is the run and its attempt, so a
re-run never reads the last attempt's mail. `<place>` is the sender and a random suffix, and `<seq>` counts its
writes, so no name is ever written twice: an artifact cannot be replaced. `<key hash>` lets a reader fetch only the
messages for the key it wants. The body is a zip of one file, `mail.json`: {key, doc, from, seq, t}. The newest
message of a key wins (by the service's own artifact id, which grows). Retention is one day, the least
actions/upload-artifact allows; the verdict job deletes every `harness-mail-*` artifact long before, whatever
happened (`sweep`).

DURABLE, SO NOTHING IS SENT TWICE. `put` returns only after the service finalized the artifact, and raises
`MailboxError` otherwise. So this mailbox says `durable = True`, and the barrier, the coordinator and the worker do
not repeat a write as they do for a mailbox that may lose one. That matters: GitHub allows a job 500 artifacts. A
place that has written JOB_BUDGET of them is refused by name before the next.

READING. `get` lists the run's artifacts at most once every `poll_s` seconds (1 s when mail is moving, backing off to
IDLE_POLL_S when none is), fetches the newest message of the key, and keeps what it fetched (an artifact never
changes). So a reader sees a write within one interval of it, not at once. A 429 is waited out as the service asks (`Retry-After`). A read that fails is tried again; a mailbox
that has not answered for PATIENCE_S, or that refuses the credential (401, 403, 404), raises `MailboxError` naming
the call and the HTTP status. It never waits past the `timeout` it was given.

WHO CAN READ AND WRITE IT. Only the run's own jobs can write: the token is theirs. Reading is another matter: a
repository's artifacts can be downloaded by anyone who may read the repository, which for a public repository is
any signed-in user, from the moment they are finalized until the sweep. Messages are not encrypted. The same was true
of the issue mailbox's comments. So what travels is never a secret (crossdial.check_value refuses one by name).

Standard library only.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
import os
import random
import re
import secrets
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from datetime import datetime, timedelta, timezone
from typing import Callable, Optional

TOKEN_ENV = "ACTIONS_RUNTIME_TOKEN"
URL_ENV = "ACTIONS_RESULTS_URL"
SERVICE = "github.actions.results.api.v1.ArtifactService"
#: every message's artifact name starts with this; `sweep` deletes by it
PREFIX = "harness-mail-"
MEMBER = "mail.json"
#: the least actions/upload-artifact allows (`retention-days`: "Minimum 1 day"); the sweep deletes long before
RETENTION_DAYS = 1
#: GitHub: "Within an individual job, there is a limit of 500 artifacts that can be created for that job."
JOB_LIMIT = 500
#: what the mailbox lets one job write, leaving room for the job's records, evidence and captures
JOB_BUDGET = 450
#: one message's `mail.json`, at most (a value is 4096 bytes, a step a few hundred)
MAX_BYTES = 256 * 1024
#: an artifact larger than this is not fetched: it is not a message (a message's zip is smaller than its JSON)
MAX_ARTIFACT_BYTES = MAX_BYTES + 4096
POLL_S = 1.0
IDLE_POLL_S = 5.0
#: how long the mailbox may fail to answer before a read or a write gives up (the toolkit's own total is 120 s)
PATIENCE_S = 120.0
HTTP_TIMEOUT_S = 20.0
#: how long the sweep at the end of a run may take, in all (the workflow's step allows 5 minutes)
SWEEP_S = 240.0
#: the least one request is given, so a read with no time left still asks once
REQUEST_FLOOR_S = 5.0
#: the toolkit retries these; anything else is an answer
RETRYABLE = (429, 500, 502, 503, 504)
USER_AGENT = "ciris-harness-mailbox"
#: what a command exits with when the mailbox could not be written or read (EX_TEMPFAIL): an `error`, never a `fail`
EXIT_CODE = 75
_ID_RE = re.compile(r"[^a-z0-9_-]+")


class MailboxError(RuntimeError):
    """The run's artifacts could not be written or read. The message names the call and the HTTP status."""

    def __init__(self, message: str, status: Optional[int] = None):
        super().__init__(message)
        self.status = status


class NotAMessage(MailboxError):
    """An artifact in the mailbox's name space whose body is not one message."""


# ─── the credential ──────────────────────────────────────────────────────────

def backend_ids(token: str) -> tuple[str, str]:
    """(run backend id, job backend id) from the token's `scp` claim, as the toolkit's getBackendIdsFromToken."""
    try:
        payload = token.split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        scp = str(claims["scp"])
    except (IndexError, KeyError, ValueError, TypeError) as e:
        raise MailboxError(f"{TOKEN_ENV} is not a JWT with an `scp` claim ({type(e).__name__})") from None
    for scope in scp.split(" "):
        parts = scope.split(":")
        if parts[0] != "Actions.Results":
            continue
        if len(parts) != 3 or not parts[1] or not parts[2]:
            raise MailboxError(f"{TOKEN_ENV}: its Actions.Results scope does not hold a run id and a job id")
        return parts[1], parts[2]
    raise MailboxError(f"{TOKEN_ENV}: its `scp` claim holds no Actions.Results scope")


def expires_in_s(token: str, now: Optional[float] = None) -> Optional[float]:
    """Seconds until the token's `exp`, or None when it names none."""
    try:
        payload = token.split(".")[1]
        exp = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4))).get("exp")
    except (IndexError, ValueError, TypeError, AttributeError):
        return None
    return float(exp) - (time.time() if now is None else now) if isinstance(exp, (int, float)) else None


def scopes(token: str) -> list:
    """The names of the token's scopes, without the ids they carry: what this credential is for."""
    try:
        payload = token.split(".")[1]
        scp = str(json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4))).get("scp") or "")
    except (IndexError, ValueError, TypeError, AttributeError):
        return []
    return sorted({s.split(":")[0] for s in scp.split(" ") if s})


def origin(url: str) -> str:
    u = urllib.parse.urlsplit(url)
    if u.scheme != "https" or not u.netloc:
        raise MailboxError(f"{URL_ENV} is not an https URL")
    return f"{u.scheme}://{u.netloc}"


def available(env: Optional[dict] = None) -> Optional[str]:
    """None when the job holds the runtime credential, else which variable is missing."""
    env = os.environ if env is None else env
    missing = [k for k in (TOKEN_ENV, URL_ENV) if not env.get(k)]
    return f"this step was not given {' and '.join(missing)}" if missing else None


def _scrub(text: str) -> str:
    """A signed URL's signature never reaches a message or a log."""
    return re.sub(r"(?i)([?&]sig=)[^&\s\"']+", r"\1***", text)


# ─── the results service ─────────────────────────────────────────────────────

class Results:
    """The artifact calls of the results service, for the run and job the token names."""

    def __init__(self, token: str, url: str, opener: Optional[Callable] = None,
                 sleep: Callable[[float], None] = time.sleep, now: Callable[[], float] = time.monotonic,
                 patience_s: float = PATIENCE_S, timeout_s: float = HTTP_TIMEOUT_S, rng: Optional[random.Random] = None):
        self.token, self.origin = token, origin(url)
        self.run, self.job = backend_ids(token)
        self.opener, self.sleep, self.now = opener, sleep, now
        self.patience_s, self.timeout_s = patience_s, timeout_s
        self.rng = rng or random.Random()
        self.calls: dict[str, int] = {}
        self.retries = 0

    # one HTTP exchange: (status, headers, body); a transport failure is status 0
    def _http(self, method: str, url: str, body: Optional[bytes], headers: dict,
              timeout_s: Optional[float] = None) -> tuple[int, dict, bytes]:
        req = urllib.request.Request(url, data=body, method=method, headers={"User-Agent": USER_AGENT})
        for name, value in headers.items():     # the token goes to this host, never on to a redirect's (#107)
            req.add_unredirected_header(name, value)
        try:
            with (self.opener or urllib.request.urlopen)(req, timeout=timeout_s or self.timeout_s) as r:
                return int(r.status), dict(r.headers.items()), r.read()
        except urllib.error.HTTPError as e:
            with e:
                return int(e.code), dict(e.headers.items()) if e.headers else {}, e.read()
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            return 0, {}, f"{type(e).__name__}: {e}".encode()

    def _send(self, what: str, method: str, url: str, body: Optional[bytes], headers: dict,
              deadline: Optional[float] = None) -> bytes:
        """The exchange, tried again while the failure is one that may pass (RETRYABLE, or no answer), until
        `deadline` or the patience runs out. Raises MailboxError naming `what` and the status."""
        self.calls[what] = self.calls.get(what, 0) + 1
        end = self.now() + self.patience_s
        if deadline is not None:
            end = min(end, deadline)
        attempt = 0
        while True:
            # one request may run REQUEST_FLOOR_S past the deadline, never its whole own limit
            status, hdrs, raw = self._http(method, url, body, headers,
                                           min(self.timeout_s, max(REQUEST_FLOOR_S, end - self.now())))
            if 200 <= status < 300:
                return raw
            said = _scrub(raw.decode("utf-8", "replace").strip())[:300]
            try:
                said = str(json.loads(raw).get("msg") or said)
            except (ValueError, AttributeError):
                pass
            why = f"{what}: HTTP {status}" if status else f"{what}: no answer"
            if status and status not in RETRYABLE:
                raise MailboxError(f"{why} ({said})", status)
            wait = min(2.0 * (1.5 ** attempt), 30.0) * (0.75 + self.rng.random() / 2)
            if status == 429:
                after = next((v for k, v in hdrs.items() if k.lower() == "retry-after"), "")
                if str(after).strip().isdigit() and int(after) > 0:
                    wait = float(int(after))
            if self.now() + wait > end:
                raise MailboxError(f"{why} after {attempt + 1} attempt(s); gave up ({said})", status or None)
            self.retries += 1
            self.sleep(wait)
            attempt += 1

    def call(self, method: str, body: dict, deadline: Optional[float] = None) -> dict:
        raw = self._send(method, "POST", f"{self.origin}/twirp/{SERVICE}/{method}",
                         json.dumps(body, separators=(",", ":")).encode(),
                         {"Authorization": f"Bearer {self.token}", "Content-Type": "application/json",
                          "Accept": "application/json"}, deadline)
        try:
            doc = json.loads(raw or b"{}")
        except ValueError:
            raise MailboxError(f"{method}: HTTP 200 with a body that is not JSON") from None
        if not isinstance(doc, dict):
            raise MailboxError(f"{method}: HTTP 200 with a body that is not a JSON object")
        return doc

    def _ids(self) -> dict:
        return {"workflow_run_backend_id": self.run, "workflow_job_run_backend_id": self.job}

    def upload(self, name: str, data: bytes, deadline: Optional[float] = None) -> int:
        """One artifact, whole: create, the body, finalize. Its id."""
        expires = (datetime.now(timezone.utc) + timedelta(days=RETENTION_DAYS)).strftime("%Y-%m-%dT%H:%M:%SZ")
        made = self.call("CreateArtifact", {**self._ids(), "name": name, "expires_at": expires, "version": 4}, deadline)
        url = made.get("signed_upload_url")
        if not made.get("ok") or not isinstance(url, str) or not url.startswith("https://"):
            raise MailboxError(f"CreateArtifact: HTTP 200 without `ok` and a signed upload URL (members {sorted(made)})")
        self._send("the artifact's body (PUT)", "PUT", url, data,
                   {"x-ms-blob-type": "BlockBlob", "Content-Type": "application/zip"}, deadline)
        done = self.call("FinalizeArtifact", {**self._ids(), "name": name, "size": str(len(data)),
                                              "hash": "sha256:" + hashlib.sha256(data).hexdigest()}, deadline)
        if not done.get("ok"):
            raise MailboxError(f"FinalizeArtifact: HTTP 200 without `ok` (members {sorted(done)})")
        try:
            return int(done.get("artifact_id") or 0)
        except (TypeError, ValueError):
            return 0

    def list(self, deadline: Optional[float] = None) -> list[dict]:
        """Every artifact of the run: [{name, id, size, run, job, created_at}]."""
        doc = self.call("ListArtifacts", self._ids(), deadline)
        rows = doc.get("artifacts", [])
        if not isinstance(rows, list):
            raise MailboxError("ListArtifacts: HTTP 200 whose `artifacts` is not a list")
        out = []
        for a in rows:
            if not isinstance(a, dict) or not isinstance(a.get("name"), str):
                raise MailboxError("ListArtifacts: HTTP 200 with an artifact that has no name")
            try:
                aid, size = int(a.get("database_id") or 0), int(a.get("size") or 0)
            except (TypeError, ValueError):
                raise MailboxError(f"ListArtifacts: artifact {a['name']!r} has an id or size that is not a number") \
                    from None
            out.append({"name": a["name"], "id": aid, "size": size, "created_at": a.get("created_at"),
                        "run": str(a.get("workflow_run_backend_id") or self.run),
                        "job": str(a.get("workflow_job_run_backend_id") or self.job)})
        return out

    def download(self, art: dict, deadline: Optional[float] = None) -> bytes:
        doc = self.call("GetSignedArtifactURL", {"workflow_run_backend_id": art["run"],
                                                 "workflow_job_run_backend_id": art["job"], "name": art["name"]},
                        deadline)
        url = doc.get("signed_url")
        if not isinstance(url, str) or not url.startswith("https://"):
            raise MailboxError(f"GetSignedArtifactURL: HTTP 200 without a signed URL (members {sorted(doc)})")
        return self._send("the artifact's body (GET)", "GET", url, None, {}, deadline)

    def delete(self, art: dict, deadline: Optional[float] = None) -> None:
        doc = self.call("DeleteArtifact", {"workflow_run_backend_id": art["run"],
                                           "workflow_job_run_backend_id": art["job"], "name": art["name"]}, deadline)
        if not doc.get("ok"):
            raise MailboxError(f"DeleteArtifact {art['name']}: HTTP 200 without `ok` (members {sorted(doc)})")


def from_env(env: Optional[dict] = None, **kw) -> Results:
    env = os.environ if env is None else env
    why = available(env)
    if why:
        raise MailboxError(f"the run's artifacts cannot be reached: {why} (the workflow hands them to a step from "
                           "the runtime-env action's outputs)")
    return Results(env[TOKEN_ENV], env[URL_ENV], **kw)


def probe(env: Optional[dict] = None, results: Optional[Results] = None) -> tuple[bool, str]:
    """(usable, a sentence): one ListArtifacts with the job's own credential. Never raises."""
    try:
        r = results or from_env(env, patience_s=20.0)
        n = len(r.list())
    except MailboxError as e:
        return False, str(e)
    left = expires_in_s(r.token)
    return True, (f"the results service answered ListArtifacts ({n} artifact(s) in the run so far"
                  + (f"; this job's credential is good for {left / 60:.0f} more minutes)" if left else ")"))


def shapes(r: Results, log: Callable[[str], None] = print) -> list:
    """What the service answers to each call, and to the refusals the mailbox relies on, as (what, status, shape).
    The self-test prints it on every run, so the day the interface changes the log shows what moved. It writes one
    artifact and deletes it. A shape is the members of the answer; a signed URL is shown as its host alone."""
    out: list = []
    twirp = f"{r.origin}/twirp/{SERVICE}/"

    def shape(raw: bytes):
        try:
            doc = json.loads(raw)
        except ValueError:
            return f"{len(raw)} bytes, not JSON"
        if not isinstance(doc, dict):
            return type(doc).__name__
        got = {}
        for k, v in doc.items():
            if isinstance(v, str) and v.startswith("https://"):
                got[k] = "https://" + urllib.parse.urlsplit(v).netloc + "/..."
            elif isinstance(v, list):
                got[k] = [sorted(v[0]) if v and isinstance(v[0], dict) else type(v[0]).__name__ if v else "empty"]
            elif k in ("code", "msg", "ok"):
                got[k] = _scrub(str(v))[:160] if isinstance(v, str) else v
            else:
                got[k] = type(v).__name__
        return got

    def post(what: str, method: str, body: dict, token: Optional[str] = None):
        status, _h, raw = r._http("POST", twirp + method, json.dumps(body).encode(),
                                  {"Authorization": f"Bearer {token or r.token}", "Content-Type": "application/json"})
        out.append((what, status, shape(raw)))
        log(f"shapes: {what}: HTTP {status} {out[-1][2]}")
        try:
            doc = json.loads(raw)
        except ValueError:
            doc = {}
        return status, doc if isinstance(doc, dict) else {}

    ids = r._ids()
    log(f"shapes: the credential's scopes (names only): {scopes(r.token)}")
    name = f"{PREFIX}shapes.{r.job[:8]}-{secrets.token_hex(3)}.00001.{key_hash('shapes')}"
    data = pack({"key": "shapes", "doc": {"ok": True}, "from": "shapes", "seq": 1, "t": time.time()})
    expires = (datetime.now(timezone.utc) + timedelta(days=RETENTION_DAYS)).strftime("%Y-%m-%dT%H:%M:%SZ")
    post("ListArtifacts", "ListArtifacts", ids)
    _st, made = post("CreateArtifact", "CreateArtifact", {**ids, "name": name, "expires_at": expires, "version": 4})
    if isinstance(made.get("signed_upload_url"), str):
        status, hdrs, raw = r._http("PUT", made["signed_upload_url"], data,
                                    {"x-ms-blob-type": "BlockBlob", "Content-Type": "application/zip"})
        out.append(("PUT the body", status, f"{len(raw)} bytes"))
        log(f"shapes: PUT the body: HTTP {status} ({_scrub(raw.decode('utf-8', 'replace'))[:200]})")
    post("FinalizeArtifact", "FinalizeArtifact", {**ids, "name": name, "size": str(len(data)),
                                                  "hash": "sha256:" + hashlib.sha256(data).hexdigest()})
    post("CreateArtifact, the same name again", "CreateArtifact",
         {**ids, "name": name, "expires_at": expires, "version": 4})
    _st, listed = post("ListArtifacts, after one write", "ListArtifacts", ids)
    row = next((a for a in listed.get("artifacts") or [] if isinstance(a, dict) and a.get("name") == name), None)
    log(f"shapes: the artifact as listed: { {k: (v if k != 'name' else '<name>') for k, v in (row or {}).items()} }")
    _st, signed = post("GetSignedArtifactURL", "GetSignedArtifactURL", {**ids, "name": name})
    if isinstance(signed.get("signed_url"), str):
        status, hdrs, raw = r._http("GET", signed["signed_url"], None, {})
        ctype = next((v for k, v in hdrs.items() if k.lower() == "content-type"), "")
        out.append(("GET the body", status, f"{len(raw)} bytes, {ctype}"))
        log(f"shapes: GET the body: HTTP {status}, {len(raw)} bytes, content-type {ctype!r}, the bytes sent: {raw == data}")
    post("GetSignedArtifactURL, a name nobody wrote", "GetSignedArtifactURL", {**ids, "name": name + "-absent"})
    post("DeleteArtifact", "DeleteArtifact", {**ids, "name": name})
    _st, after = post("ListArtifacts, after the delete", "ListArtifacts", ids)
    still = any(isinstance(a, dict) and a.get("name") == name for a in after.get("artifacts") or [])
    log(f"shapes: the deleted artifact is still listed: {still}")
    post("DeleteArtifact, again", "DeleteArtifact", {**ids, "name": name})
    post("ListArtifacts, a token that is not one", "ListArtifacts", ids, token="not.a.token")
    return out


# ─── a message ───────────────────────────────────────────────────────────────

def _ident(s: str, what: str) -> str:
    out = _ID_RE.sub("-", str(s).lower()).strip("-")
    if not out:
        raise MailboxError(f"the mailbox's {what} {s!r} has no letter or digit")
    return out[:48]


def key_hash(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()[:12]


def pack(msg: dict) -> bytes:
    raw = json.dumps(msg, separators=(",", ":"), sort_keys=True).encode()
    if len(raw) > MAX_BYTES:
        raise MailboxError(f"a message for {msg.get('key')!r} is {len(raw)} bytes, more than {MAX_BYTES}")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(zipfile.ZipInfo(MEMBER, date_time=(1980, 1, 1, 0, 0, 0)), raw)
    return buf.getvalue()


def unpack(data: bytes, name: str = "") -> dict:
    """The message in an artifact's zip. A body that is not one message is refused by name, never guessed at."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            info = z.getinfo(MEMBER)
            if info.file_size > MAX_BYTES:
                raise NotAMessage(f"{name}: its {MEMBER} is {info.file_size} bytes, more than {MAX_BYTES}")
            msg = json.loads(z.read(info))
    except (zipfile.BadZipFile, KeyError, ValueError, OSError) as e:
        raise NotAMessage(f"{name}: not a message (a zip of one {MEMBER}): {type(e).__name__}") from None
    if not isinstance(msg, dict) or not isinstance(msg.get("key"), str) or not isinstance(msg.get("doc"), dict):
        raise NotAMessage(f"{name}: its {MEMBER} is not {{key, doc}}")
    return msg


def written(a: dict) -> tuple:
    """What orders the listed messages: when the service made each one, then its sender's own number (a sender writes
    one message at a time). Never the artifact's id: GitHub's ids do not rise with time. Of 181 pairs of artifacts one
    after the other in one run, 52 gave the later one the lower id (2027-01-02), and a reader that took the highest id
    for the newest read a key's first message for ten minutes."""
    number = a["name"].rsplit(".", 2)[-2:-1]
    return (str(a.get("created_at") or "").rstrip("Z"), int(number[0]) if number and number[0].isdigit() else 0, a["id"])


# ─── the mailbox ─────────────────────────────────────────────────────────────

class ArtifactMailbox:
    """The Rendezvous contract (card_coordinator.Rendezvous: `put`, `get`) over the run's artifacts.

    `durable`: a `put` that returns was stored. The barrier, the coordinator and the worker read this and do not
    repeat a write for it."""

    durable = True
    kind = "artifacts"

    def __init__(self, results: Results, box: str, place: str = "job", poll_s: float = POLL_S,
                 idle_poll_s: float = IDLE_POLL_S, patience_s: float = PATIENCE_S, budget: int = JOB_BUDGET,
                 now: Optional[Callable[[], float]] = None, sleep: Optional[Callable[[float], None]] = None):
        self.r, self.box = results, _ident(box, "box")
        self.sender = f"{_ident(place, 'place')}-{secrets.token_hex(3)}"
        self.head = f"{PREFIX}{self.box}."
        self.poll_s, self.idle_poll_s, self.patience_s, self.budget = poll_s, max(idle_poll_s, poll_s), patience_s, budget
        self.now, self.sleep = now or results.now, sleep or results.sleep
        self.seq = 0
        self.written = 0
        self.fetched = 0
        self._listing: list[dict] = []
        self._listed_at: Optional[float] = None
        self._interval = poll_s
        self._seen: set = set()
        self._docs: dict[str, dict] = {}            # artifact name -> message (an artifact never changes)
        self._mine: dict[str, tuple[str, dict]] = {}  # key -> (artifact name, doc): this place's own last write
        self._failing: dict = {}                    # "list" / "body" -> when that kind of read began to fail
        self._lock = threading.RLock()

    # ── writing ─────────────────────────────────────────────────────────────

    def _name(self, key: str) -> str:
        return f"{self.head}{self.sender}.{self.seq:05d}.{key_hash(key)}"

    def put(self, key: str, doc: dict) -> None:
        doc = json.loads(json.dumps(doc))
        with self._lock:
            if key in self._mine and self._mine[key][1] == doc:
                return                               # the same words again: already stored
            made = max(self.written, sum(1 for a in self._listing if a["job"] == self.r.job))
            if made >= self.budget:
                raise MailboxError(f"this job has written {made} messages and GitHub allows a job {JOB_LIMIT} "
                                   f"artifacts; the mailbox stops at {self.budget} (key {key!r})")
            deadline = self.now() + self.patience_s
            while True:
                self.seq += 1
                data = pack({"key": key, "doc": doc, "from": self.sender, "seq": self.seq, "t": time.time()})
                try:
                    name = self._name(key)
                    self.r.upload(name, data, deadline)
                    break
                except MailboxError as e:
                    # a name already taken (a write whose answer was lost, then sent again): the next number
                    if e.status == 409 and self.now() < deadline:
                        continue
                    raise MailboxError(f"the mailbox (the run's artifacts) cannot be written: {e}", e.status) from None
            self.written += 1
            self._mine[key] = (name, doc)
            self._interval = self.poll_s             # mail is moving: an answer is likely, so read soon

    # ── reading ─────────────────────────────────────────────────────────────

    def _refresh(self, deadline: float) -> None:
        """List the run's artifacts, unless the last listing is younger than the current interval."""
        if self._listed_at is not None and self.now() - self._listed_at < self._interval:
            return
        try:
            rows = [a for a in self.r.list(deadline) if a["name"].startswith(self.head)]
        except MailboxError as e:
            self._failed(e, "list")
            return
        self._failing.pop("list", None)
        names = {a["name"] for a in rows}
        new = names - self._seen
        self._seen |= names
        self._listing, self._listed_at = rows, self.now()
        self._interval = self.poll_s if new else min(self._interval * 1.5, self.idle_poll_s)

    def _failed(self, e: MailboxError, what: str) -> None:
        """A read that failed (`what`: the listing, or a message's body). A refused credential, or that kind of read
        failing for `patience_s`, is raised. Until then the caller sees "not there yet" and asks again."""
        since = self._failing.setdefault(what, self.now())
        self._listed_at = self.now()                 # not again at once
        self._interval = min(max(self._interval, self.poll_s) * 1.5, self.idle_poll_s)
        if e.status in (401, 403, 404) or self.now() - since >= self.patience_s:
            raise MailboxError(f"the mailbox (the run's artifacts) cannot be read: {e}", e.status) from None

    def _own(self, key: str) -> Optional[tuple[tuple, dict]]:
        """(order, doc) of this place's own last write. One the listing does not hold yet is newer than all it holds."""
        if key not in self._mine:
            return None
        name, doc = self._mine[key]
        return next((written(a) for a in self._listing if a["name"] == name), ("~",)), doc

    def _newest(self, key: str, deadline: float) -> Optional[tuple[tuple, dict]]:
        """(order, doc) of the newest message for `key` that another sender wrote, fetched when not yet held."""
        tail = "." + key_hash(key)
        own = f"{self.head}{self.sender}."
        for a in sorted((a for a in self._listing if a["name"].endswith(tail)), key=written, reverse=True):
            if a["name"].startswith(own):
                continue                             # its own writes are in memory
            msg = self._docs.get(a["name"])
            if msg is None:
                if a["size"] > MAX_ARTIFACT_BYTES:    # said before it is fetched: nothing that large is read in
                    raise NotAMessage(f"{a['name']}: not a message: the artifact is {a['size']} bytes, more than "
                                      f"{MAX_ARTIFACT_BYTES}")
                try:
                    msg = unpack(self.r.download(a, deadline), a["name"])
                except NotAMessage:
                    raise
                except MailboxError as e:
                    self._failed(e, "body")
                    return None
                self._failing.pop("body", None)
                self._docs[a["name"]] = msg
                self.fetched += 1
            if msg["key"] == key:                    # (the hash is 48 bits: another key may share it)
                return written(a), msg["doc"]
        return None

    def get(self, key: str, timeout: float = 0.0) -> Optional[dict]:
        end = self.now() + max(0.0, timeout)
        while True:
            with self._lock:
                self._refresh(end)
                best = max((x for x in (self._newest(key, end), self._own(key)) if x is not None),
                           key=lambda x: x[0], default=None)
                due = self._interval - (self.now() - (self._listed_at if self._listed_at is not None else self.now()))
            if best is not None:
                return json.loads(json.dumps(best[1]))
            left = end - self.now()
            if left <= 0:
                return None
            self.sleep(max(0.05, min(left, due)))

    # ── the end ─────────────────────────────────────────────────────────────

    def close(self) -> None:
        sweep(self.r)

    def stats(self) -> dict:
        return {"kind": self.kind, "box": self.box, "sender": self.sender, "written": self.written,
                "fetched": self.fetched, "calls": dict(self.r.calls), "retries": self.r.retries}


def sweep(results: Results, box: Optional[str] = None, rounds: int = 3, within_s: float = SWEEP_S,
          workers: int = 8) -> dict:
    """Delete every message of the run (or of one box), then list again. {deleted, left}: `left` names what is
    still listed after `rounds` passes or `within_s` seconds, with why its delete failed when it did. Empty when
    the run holds no mail. Deletes run `workers` at a time: a long dial leaves hundreds of messages."""
    from concurrent.futures import ThreadPoolExecutor  # noqa: PLC0415
    head = f"{PREFIX}{_ident(box, 'box')}." if box else PREFIX
    end = results.now() + within_s
    deleted: set = set()
    why: dict = {}

    def drop(a: dict) -> None:
        try:
            results.delete(a, end)
            deleted.add(a["name"])
            why.pop(a["name"], None)
        except MailboxError as e:
            if e.status != 404:                      # 404: already gone
                why[a["name"]] = str(e)
    for _ in range(max(1, rounds)):
        mail = [a for a in results.list(end) if a["name"].startswith(head)]
        if not mail:
            return {"deleted": sorted(deleted), "left": []}
        with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
            list(pool.map(drop, mail))
        if results.now() >= end:
            break
    left = [a["name"] for a in results.list() if a["name"].startswith(head)]
    return {"deleted": sorted(deleted - set(left)),
            "left": [f"{n}: {why[n]}" if n in why else f"{n}: still listed after its delete" for n in left]}


# ─── the self-test's place ───────────────────────────────────────────────────

def place(rv, box: str, me: str, peers: list, rounds: int = 3, timeout_s: float = 900.0,
          now: Callable[[], float] = time.monotonic, log: Callable[[str], None] = print) -> dict:
    """One place of the self-test, in one process: the barrier, then `rounds` of ping and pong with every peer.
    Each side sends a value of its own and must get it back from each peer, and must get each peer's own value.
    Raises AssertionError or TimeoutError naming what did not arrive."""
    from ciris_harness import crossrun  # noqa: PLC0415
    others = sorted(p for p in peers if p != me)
    end = now() + timeout_s
    t0 = now()
    log(f"[{me}] {crossrun.barrier(rv, box, me, sorted(peers), max(1.0, end - now()))}")
    hops: list = []

    def wait(key: str) -> dict:
        t = now()
        doc = rv.get(key, max(0.0, end - now()))
        if doc is None:
            raise TimeoutError(f"[{me}] {key} never came within {timeout_s:.0f} s")
        hops.append(round(now() - t, 2))
        return doc
    for i in range(1, rounds + 1):
        mine = f"{me}-{i}-{secrets.token_hex(6)}"
        rv.put(f"{box}/{me}/ping/{i}", {"value": mine, "from": me})
        for p in others:
            theirs = wait(f"{box}/{p}/ping/{i}")
            if theirs.get("from") != p or not str(theirs.get("value", "")).startswith(f"{p}-{i}-"):
                raise AssertionError(f"[{me}] ping {i} of {p} is not {p}'s: {theirs!r}")
            rv.put(f"{box}/{me}/pong/{i}/{p}", {"echo": theirs["value"], "from": me})
        for p in others:
            back = wait(f"{box}/{p}/pong/{i}/{me}")
            if back.get("echo") != mine or back.get("from") != p:
                raise AssertionError(f"[{me}] round {i}: sent {mine!r}, and {p} answered {back!r}")
            log(f"[{me}] round {i}: {p} has my value and I have {p}'s")
    out = {"me": me, "peers": others, "rounds": rounds, "seconds": round(now() - t0, 1),
           "waits_s": hops, "longest_wait_s": max(hops) if hops else 0.0}
    if hasattr(rv, "stats"):
        out["mailbox"] = rv.stats()
    return out


def main(argv: Optional[list] = None) -> int:
    ap = argparse.ArgumentParser(prog="ciris-harness mailbox", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    pr = sub.add_parser("probe")
    pr.add_argument("--shapes", action="store_true", help="also print what the service answers to each call")
    p = sub.add_parser("place")
    p.add_argument("--box", required=True)
    p.add_argument("--me", required=True)
    p.add_argument("--peers", required=True, help="every place, comma-separated (this one included)")
    p.add_argument("--rounds", type=int, default=3)
    p.add_argument("--timeout", type=float, default=900.0)
    p.add_argument("--report", help="write the place's report (JSON) here")
    s = sub.add_parser("sweep")
    s.add_argument("--box", default="", help="only this box's mail (default: every harness-mail-* of the run)")
    s.add_argument("--assert-empty", action="store_true", help="exit 1 when any mail is left after the sweep")
    s.add_argument("--expect-at-least", type=int, default=0, help="exit 1 when fewer messages were there to delete")
    s.add_argument("--within", type=float, default=SWEEP_S, help="seconds the sweep may take, in all")
    args = ap.parse_args(argv)
    try:
        if args.cmd == "probe":
            ok, said = probe()
            print(("mailbox: artifacts: " if ok else "::error::mailbox: ") + said)
            if ok and args.shapes:
                shapes(from_env())
            return 0 if ok else 1
        r = from_env()
        if args.cmd == "place":
            left = expires_in_s(r.token)
            print(f"[{args.me}] the runtime token is good for " + (f"{left / 60:.0f} more minutes" if left else "an "
                  "unstated time") + f"; results service {r.origin}")
            rep = place(ArtifactMailbox(r, args.box, args.me), _ident(args.box, "box"), args.me,
                        [x for x in args.peers.split(",") if x], args.rounds, args.timeout)
            print(json.dumps(rep, indent=1, sort_keys=True))
            if args.report:
                with open(args.report, "w", encoding="utf-8") as fh:
                    json.dump(rep, fh, indent=1, sort_keys=True)
            return 0
        got = sweep(r, args.box or None, within_s=args.within)
        print(f"mailbox sweep: deleted {len(got['deleted'])} message(s); left {len(got['left'])}")
        for line in got["left"]:
            print(f"::error::mailbox sweep: not deleted: {line}")
        if args.expect_at_least and len(got["deleted"]) < args.expect_at_least:
            print(f"::error::mailbox sweep: {len(got['deleted'])} message(s) were there, fewer than "
                  f"{args.expect_at_least}: the places' mail was not in the run's artifacts")
            return 1
        return 1 if (args.assert_empty and got["left"]) else 0
    except (MailboxError, TimeoutError, AssertionError) as e:
        print(f"::error::mailbox {args.cmd}: {type(e).__name__}: {_scrub(str(e))}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
