"""GitHub's results service and its blob store, in memory: the fake the mailbox's tests drive.

Its answers are the ones real runners got (`ciris-harness mailbox probe --shapes`, printed by every run of
.github/workflows/mailbox-selftest.yml; these are from run 49133747839, 2026-12-13): the members of each answer, an
int64 as a string, and the refusals:

    CreateArtifact, a name already there   409 {"code": "already_exists", "msg": "an artifact with this name
                                                already exists on the workflow run"}
    GetSignedArtifactURL / DeleteArtifact,
      a name nobody wrote                  404 {"code": "not_found", "msg": "artifact not found"}
    any call, a token that is not one      401, an empty body
    the body, PUT / GET                    201 / 200 with content-type application/zip
    a deleted artifact                     no longer listed, at once
    the artifacts' ids                     do NOT rise with time: of 181 pairs one after the other in one run, 52
                                           gave the later one the lower id (2027-01-02). Here every later one is lower

It is handed to `artifact_mailbox.Results` as its `opener`, so no test opens a socket.

    svc = FakeResults()
    a = svc.mailbox("a")            # an ArtifactMailbox of place `a`, in a job of its own
    svc.fail("ListArtifacts", 503)  # the next ListArtifacts answers 503
"""

from __future__ import annotations

import base64
import email.message
import hashlib
import io
import json
import threading
import urllib.error
import urllib.parse

from ciris_harness import artifact_mailbox as am

ORIGIN = "https://results-receiver.actions.githubusercontent.example"
BLOBS = "https://productionresultssa0.blob.core.windows.example"


def jwt(claims: dict) -> str:
    def part(d):
        return base64.urlsafe_b64encode(json.dumps(d).encode()).decode().rstrip("=")
    return f"{part({'alg': 'RS256', 'typ': 'JWT'})}.{part(claims)}.c2lnbmF0dXJl"


class Response:
    def __init__(self, status: int, body: bytes, headers: dict | None = None):
        self.status, self._body = status, body
        self.headers = email.message.Message()
        for k, v in (headers or {}).items():
            self.headers[k] = v

    def read(self) -> bytes:
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class Clock:
    """A clock a test moves by sleeping on it."""

    def __init__(self):
        self.t = 1000.0
        self.slept: list = []

    def now(self) -> float:
        return self.t

    def sleep(self, s: float) -> None:
        self.slept.append(round(s, 3))
        self.t += s


class FakeResults:
    def __init__(self, run: str = "run-backend-1"):
        self.run = run
        self.arts: dict = {}          # name -> {job, id, data, finalized, expires_at}
        self.next_id = 7000
        self.made = 0                 # how many were finalized: the seconds of `created_at`
        self.seen: list = []          # (what, job backend id, request body or None), in order
        self.faults: list = []        # [what, status, headers, body, times]
        self.lock = threading.Lock()
        self.one_second = False       # a test sets it: everything is made within one second

    # ── what a test arranges ────────────────────────────────────────────────

    def token(self, job: str = "job-a", **claims) -> str:
        return jwt({"scp": f"Actions.Generic Actions.Results:{self.run}:{job}", "exp": 4102444800, **claims})

    def results(self, job: str = "job-a", **kw) -> am.Results:
        return am.Results(self.token(job), ORIGIN + "/", opener=self.open, **kw)

    def mailbox(self, place: str, box: str = "4881-2", job: str | None = None, clock: Clock | None = None,
                **kw) -> am.ArtifactMailbox:
        rkw = {"sleep": clock.sleep, "now": clock.now} if clock else {}
        kw.setdefault("poll_s", 0.01)
        kw.setdefault("idle_poll_s", 0.02)
        return am.ArtifactMailbox(self.results(job or f"job-{place}", **rkw), box, place, **kw)

    def fail(self, what: str, status: int, times: int = 1, headers: dict | None = None, body: bytes | None = None):
        """The next `times` exchanges named `what` (a Twirp method, `PUT` or `GET`) answer `status` (0: no answer)."""
        self.faults.append([what, status, headers or {}, body, times])

    def count(self, what: str) -> int:
        return sum(1 for w, _j, _b in self.seen if w == what)

    def bodies(self, what: str) -> list:
        return [b for w, _j, b in self.seen if w == what]

    def names(self) -> list:
        return sorted(n for n, a in self.arts.items() if a["finalized"])

    # ── the service ─────────────────────────────────────────────────────────

    def _refuse(self, url: str, status: int, doc: dict | bytes, headers: dict | None = None):
        body = doc if isinstance(doc, bytes) else json.dumps(doc).encode()
        hdrs = email.message.Message()
        for k, v in (headers or {}).items():
            hdrs[k] = v
        raise urllib.error.HTTPError(url, status, "refused", hdrs, io.BytesIO(body))

    def _fault(self, what: str, url: str) -> None:
        for f in self.faults:
            if f[0] == what and f[4] > 0:
                f[4] -= 1
                if f[1] == 0:
                    raise urllib.error.URLError("connection reset by the test")
                self._refuse(url, f[1], f[3] if f[3] is not None else {"code": "unavailable", "msg": "planted"}, f[2])

    def open(self, req, timeout=None):
        url = req.full_url
        with self.lock:
            if url.startswith(ORIGIN + "/twirp/" + am.SERVICE + "/"):
                return self._twirp(req, url)
            if url.startswith(BLOBS + "/"):
                return self._blob(req, url)
        raise AssertionError(f"the mailbox asked a host that is neither the results service nor its blobs: {url}")

    def _twirp(self, req, url: str):
        method = url.rsplit("/", 1)[1]
        assert req.get_method() == "POST" and req.get_header("Content-type") == "application/json"
        auth = req.get_header("Authorization") or ""
        try:
            run, job = am.backend_ids(auth[len("Bearer "):])
        except am.MailboxError:
            run = job = ""
        body = json.loads(req.data)
        self.seen.append((method, job, body))
        self._fault(method, url)
        if not auth.startswith("Bearer ") or run != self.run:
            self._refuse(url, 401, b"")
        if body.get("workflow_run_backend_id") != self.run:
            self._refuse(url, 403, {"code": "permission_denied", "msg": "the token is not this run's"})
        name = body.get("name")
        if method == "CreateArtifact":
            assert body["workflow_job_run_backend_id"] == job and body["version"] == 4 and body["expires_at"]
            if name in self.arts:
                self._refuse(url, 409, {"code": "already_exists", "msg": "an artifact with this name already exists "
                                                                         "on the workflow run"})
            self.arts[name] = {"job": job, "id": 0, "data": None, "finalized": False, "expires_at": body["expires_at"]}
            return Response(200, json.dumps({"ok": True, "signed_upload_url":
                                             f"{BLOBS}/up/{urllib.parse.quote(name)}?sv=2025&sig=SIGNATURE"}).encode())
        if method == "FinalizeArtifact":
            a = self.arts.get(name)
            if a is None or a["data"] is None:
                self._refuse(url, 404, {"code": "not_found", "msg": "artifact not found"})
            assert body["size"] == str(len(a["data"])) and body["hash"].startswith("sha256:")
            self.next_id -= 1
            at = f"2026-12-13T16:{self.made // 60 % 60:02d}:{self.made % 60:02d}Z"
            self.made += 0 if self.one_second else 1
            a.update(finalized=True, id=self.next_id, created_at=at)
            return Response(200, json.dumps({"ok": True, "artifact_id": str(self.next_id)}).encode())
        if method == "ListArtifacts":
            rows = [{"workflow_run_backend_id": self.run, "workflow_job_run_backend_id": a["job"],
                     "database_id": str(a["id"]), "name": n, "size": str(len(a["data"])),
                     "created_at": a["created_at"],
                     "digest": "sha256:" + hashlib.sha256(a["data"]).hexdigest()}
                    for n, a in self.arts.items() if a["finalized"]]
            return Response(200, json.dumps({"artifacts": rows}).encode())
        if method == "GetSignedArtifactURL":
            a = self.arts.get(name)
            if a is None or not a["finalized"] or a["job"] != body.get("workflow_job_run_backend_id"):
                self._refuse(url, 404, {"code": "not_found", "msg": "artifact not found"})
            return Response(200, json.dumps({"signed_url":
                                             f"{BLOBS}/dl/{urllib.parse.quote(name)}?sv=2025&sig=SIGNATURE"}).encode())
        if method == "DeleteArtifact":
            a = self.arts.get(name)
            if a is None or a["job"] != body.get("workflow_job_run_backend_id"):
                self._refuse(url, 404, {"code": "not_found", "msg": "artifact not found"})
            del self.arts[name]
            return Response(200, json.dumps({"ok": True, "artifact_id": str(a["id"])}).encode())
        self._refuse(url, 404, {"code": "bad_route", "msg": f"no handler for path {method}"})

    def _blob(self, req, url: str):
        u = urllib.parse.urlsplit(url)
        kind, name = u.path.split("/")[1], urllib.parse.unquote(u.path.split("/", 2)[2])
        what = req.get_method()
        self.seen.append((what, "", None))
        self._fault(what, url)
        if "sig=SIGNATURE" not in u.query:
            self._refuse(url, 403, b"<Error><Code>AuthenticationFailed</Code></Error>")
        assert req.get_header("Authorization") is None, "the runtime token is never sent to the blob store"
        if what == "PUT" and kind == "up":
            assert req.get_header("X-ms-blob-type") == "BlockBlob"
            self.arts[name]["data"] = bytes(req.data)
            return Response(201, b"")
        if what == "GET" and kind == "dl" and name in self.arts:
            return Response(200, self.arts[name]["data"], {"Content-Type": "application/zip"})
        self._refuse(url, 404, b"<Error><Code>BlobNotFound</Code></Error>")
