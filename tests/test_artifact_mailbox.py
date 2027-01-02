"""The mailbox in the run's own artifacts (artifact_mailbox.py): the credential, the calls, every rule of the
mailbox and every refusal, over a fake of GitHub's results service (fake_results.py; no socket is opened). The real
service is driven on real runners by .github/workflows/mailbox-selftest.yml."""

from __future__ import annotations

import hashlib
import io
import json
import re
import shutil
import subprocess
import threading
import urllib.request
import zipfile
from pathlib import Path

import pytest
import yaml

from ciris_harness import __main__ as cli
from ciris_harness import artifact_mailbox as am
from ciris_harness import card_coordinator as cc
from ciris_harness import card_plan as cp
from ciris_harness import crossrun as xr

from fake_results import BLOBS, ORIGIN, Clock, FakeResults, jwt

ROOT = Path(__file__).resolve().parents[1]
ACTION = ROOT / ".github" / "actions" / "runtime-env"
WORKFLOWS = ROOT / ".github" / "workflows"
#: sha256 of the action's two files, joined, at the commit the workflows pin (PIN). Changing the action means: commit
#: it, set PIN to that commit in every workflow, and set this. test_the_pinned_action_is_this_tree_s_action says so.
ACTION_SHA256 = "8e519d780210c0ad22d9820eccb2e9a84000abd42e9a5948b57026184c0d0614"
PIN_RE = re.compile(r"CIRISAI/CIRISHarness/\.github/actions/runtime-env@([0-9a-f]{40})\b")


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("a test reached the network")
    monkeypatch.setattr(urllib.request, "urlopen", refuse)
    for k in (am.TOKEN_ENV, am.URL_ENV, xr.TOKEN_ENV, xr.SET_ENV, xr.ADDRESS_ENV):
        monkeypatch.delenv(k, raising=False)


@pytest.fixture()
def svc():
    return FakeResults()


# ─── the credential ──────────────────────────────────────────────────────────

def test_the_run_and_the_job_come_from_the_token_s_scp_claim(svc):
    assert am.backend_ids(svc.token("job-9")) == ("run-backend-1", "job-9")
    assert am.backend_ids(jwt({"scp": "Actions.Results:r:j"})) == ("r", "j")


@pytest.mark.parametrize("token, want", [
    ("not-a-jwt", "is not a JWT with an `scp` claim"),
    ("a.b.c", "is not a JWT with an `scp` claim"),
    (jwt({"sub": "x"}), "is not a JWT with an `scp` claim"),
    (jwt({"scp": "Actions.Generic Actions.Cache:1"}), "holds no Actions.Results scope"),
    (jwt({"scp": "Actions.Results:only-a-run"}), "does not hold a run id and a job id"),
    (jwt({"scp": "Actions.Results::job"}), "does not hold a run id and a job id"),
])
def test_a_token_that_names_no_run_and_job_is_refused_by_name(token, want):
    with pytest.raises(am.MailboxError, match=re.escape(want)):
        am.backend_ids(token)


def test_the_service_is_the_origin_of_the_results_url_and_only_https(svc):
    assert am.Results(svc.token(), ORIGIN + "/some/path/").origin == ORIGIN
    with pytest.raises(am.MailboxError, match="is not an https URL"):
        am.Results(svc.token(), "http://results.example/")


def test_a_step_without_the_credential_is_told_which_variable_is_missing(svc):
    assert am.available({am.TOKEN_ENV: "t", am.URL_ENV: "u"}) is None
    assert am.available({am.TOKEN_ENV: "t"}) == f"this step was not given {am.URL_ENV}"
    assert am.available({}) == f"this step was not given {am.TOKEN_ENV} and {am.URL_ENV}"
    with pytest.raises(am.MailboxError, match="runtime-env action"):
        am.from_env({})
    assert am.expires_in_s(jwt({"exp": 2000}), now=1400) == 600 and am.expires_in_s("x") is None
    assert am.scopes(svc.token("job-secret-id")) == ["Actions.Generic", "Actions.Results"], "names, never the ids"
    assert am.scopes("x") == []


# ─── the calls, as @actions/artifact makes them ──────────────────────────────

def test_a_write_is_create_then_the_body_then_finalize_with_the_proto_s_own_names(svc):
    r = svc.results("job-a")
    aid = r.upload("harness-mail-x.a.1.h", b"zipbytes")
    assert [w for w, _j, _b in svc.seen] == ["CreateArtifact", "PUT", "FinalizeArtifact"] and aid == 6999
    create, final = svc.bodies("CreateArtifact")[0], svc.bodies("FinalizeArtifact")[0]
    assert set(create) == {"workflow_run_backend_id", "workflow_job_run_backend_id", "name", "expires_at", "version"}
    assert (create["workflow_run_backend_id"], create["workflow_job_run_backend_id"]) == ("run-backend-1", "job-a")
    assert create["version"] == 4 and re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", create["expires_at"])
    assert final == {"workflow_run_backend_id": "run-backend-1", "workflow_job_run_backend_id": "job-a",
                     "name": "harness-mail-x.a.1.h", "size": "8",
                     "hash": "sha256:" + hashlib.sha256(b"zipbytes").hexdigest()}, "an int64 is a string"


def test_a_read_lists_every_job_s_artifacts_and_fetches_with_the_writer_s_ids(svc):
    svc.results("job-a").upload("one", b"A")
    b = svc.results("job-b")
    rows = b.list()
    assert rows == [{"name": "one", "id": 6999, "size": 1, "created_at": "2026-12-13T16:00:00Z",
                     "run": "run-backend-1", "job": "job-a"}]
    assert b.download(rows[0]) == b"A"
    assert svc.bodies("GetSignedArtifactURL")[0]["workflow_job_run_backend_id"] == "job-a", "the writer's job, not b's"
    b.delete(rows[0])
    assert b.list() == []


def test_a_passing_failure_is_tried_again_and_the_service_s_retry_after_is_kept(svc):
    clock = Clock()
    r = svc.results(sleep=clock.sleep, now=clock.now)
    svc.fail("ListArtifacts", 503)
    svc.fail("ListArtifacts", 429, headers={"Retry-After": "7"})
    svc.fail("ListArtifacts", 0)
    assert r.list() == [] and svc.count("ListArtifacts") == 4 and r.retries == 3
    assert clock.slept[1] == 7.0, "a 429 is waited out for as long as the service asks"


@pytest.mark.parametrize("status, said", [(400, "HTTP 400"), (401, "HTTP 401"), (403, "HTTP 403"), (404, "HTTP 404")])
def test_an_answer_that_will_not_pass_is_raised_at_once_naming_the_call_and_the_status(svc, status, said):
    clock = Clock()
    r = svc.results(sleep=clock.sleep, now=clock.now)
    svc.fail("ListArtifacts", status, body=json.dumps({"code": "x", "msg": "the reason given"}).encode())
    with pytest.raises(am.MailboxError, match=rf"ListArtifacts: {said} \(the reason given\)") as e:
        r.list()
    assert e.value.status == status and clock.slept == [] and svc.count("ListArtifacts") == 1


def test_a_service_that_never_answers_is_given_up_on_within_the_patience_never_later(svc):
    clock = Clock()
    r = svc.results(sleep=clock.sleep, now=clock.now, patience_s=30)
    svc.fail("ListArtifacts", 503, times=1000)
    t0 = clock.now()
    with pytest.raises(am.MailboxError, match=r"ListArtifacts: HTTP 503 after \d+ attempt\(s\); gave up") as e:
        r.list()
    assert e.value.status == 503 and clock.now() - t0 <= 30
    svc.fail("CreateArtifact", 0, times=1000)
    with pytest.raises(am.MailboxError, match="CreateArtifact: no answer after") as e:
        r.upload("n", b"x")
    assert e.value.status is None


def test_a_deadline_is_kept_before_the_patience(svc):
    clock = Clock()
    r = svc.results(sleep=clock.sleep, now=clock.now)
    svc.fail("ListArtifacts", 503, times=1000)
    with pytest.raises(am.MailboxError):
        r.list(deadline=clock.now() + 3)
    assert sum(clock.slept) <= 3, "it never sleeps past the deadline it was given"


@pytest.mark.parametrize("what, body, want", [
    ("ListArtifacts", b"<html>", "ListArtifacts: HTTP 200 with a body that is not JSON"),
    ("ListArtifacts", b"[]", "ListArtifacts: HTTP 200 with a body that is not a JSON object"),
    ("ListArtifacts", b'{"artifacts": {}}', "`artifacts` is not a list"),
    ("ListArtifacts", b'{"artifacts": [{"id": 1}]}', "an artifact that has no name"),
    ("ListArtifacts", b'{"artifacts": [{"name": "n", "database_id": "x"}]}', "an id or size that is not a number"),
    ("CreateArtifact", b'{"ok": true}', "CreateArtifact: HTTP 200 without `ok` and a signed upload URL"),
    ("CreateArtifact", b'{"ok": false, "signed_upload_url": "https://x/"}', "CreateArtifact: HTTP 200 without `ok`"),
    ("FinalizeArtifact", b'{"ok": false}', "FinalizeArtifact: HTTP 200 without `ok`"),
    ("GetSignedArtifactURL", b'{"url": "https://x/"}', "GetSignedArtifactURL: HTTP 200 without a signed URL"),
    ("DeleteArtifact", b"{}", "HTTP 200 without `ok`"),
])
def test_an_answer_of_another_shape_is_refused_by_name_never_read_as_empty(svc, monkeypatch, what, body, want):
    """The day GitHub changes this interface, the run says which call changed."""
    r = svc.results()
    r.upload("n", b"x")
    art = r.list()[0]
    real = svc.open

    def changed(req, timeout=None):
        if req.full_url.endswith("/" + what):
            from fake_results import Response
            return Response(200, body)
        return real(req, timeout)
    r.opener = changed
    with pytest.raises(am.MailboxError, match=re.escape(want)):
        {"ListArtifacts": r.list, "CreateArtifact": lambda: r.upload("m", b"y"),
         "FinalizeArtifact": lambda: r.upload("m", b"y"), "GetSignedArtifactURL": lambda: r.download(art),
         "DeleteArtifact": lambda: r.delete(art)}[what]()


def test_a_signed_url_s_signature_never_reaches_a_message(svc):
    r = svc.results()
    svc.fail("PUT", 403, body=f"denied for {BLOBS}/up/n?sv=1&sig=SIGNATURE&se=2".encode())
    with pytest.raises(am.MailboxError) as e:
        r.upload("n", b"x")
    assert "SIGNATURE" not in str(e.value) and "sig=***" in str(e.value) and "HTTP 403" in str(e.value)


def test_a_token_the_service_does_not_know_is_a_401_with_no_body_and_is_said_so(svc):
    """What the real service answers to a token that is not one: 401 and nothing else."""
    r = am.Results(jwt({"scp": "Actions.Results:another-run:job"}), ORIGIN, opener=svc.open)
    with pytest.raises(am.MailboxError, match=r"ListArtifacts: HTTP 401 \(\)") as e:
        r.list()
    assert e.value.status == 401


def test_the_probe_says_what_it_found_and_never_raises(svc):
    ok, said = am.probe(results=svc.results())
    assert ok and "answered ListArtifacts (0 artifact(s)" in said and "more minutes)" in said
    svc.fail("ListArtifacts", 403)
    assert am.probe(results=svc.results()) == (False, "ListArtifacts: HTTP 403 (planted)")
    ok, said = am.probe({})
    assert not ok and am.TOKEN_ENV in said


# ─── a message ───────────────────────────────────────────────────────────────

def test_a_message_is_one_small_artifact_named_for_its_box_its_sender_its_number_and_its_key(svc):
    a = svc.mailbox("Node A", box="4881-2")
    a.put("4881-2/a/ready", {"device": "a"})
    a.put("4881-2/a/ping/1", {"value": 1})
    names = svc.names()
    assert all(re.fullmatch(r"harness-mail-4881-2\.node-a-[0-9a-f]{6}\.\d{5}\.[0-9a-f]{12}", n) for n in names), names
    assert names[0].endswith(f".00001.{am.key_hash('4881-2/a/ready')}") and ".00002." in names[1]
    with zipfile.ZipFile(io.BytesIO(svc.arts[names[0]]["data"])) as z:
        assert z.namelist() == [am.MEMBER]
        msg = json.loads(z.read(am.MEMBER))
    assert msg["key"] == "4881-2/a/ready" and msg["doc"] == {"device": "a"} and msg["seq"] == 1
    assert msg["from"] == a.sender and svc.arts[names[0]]["expires_at"]


def test_no_name_is_written_twice_even_by_two_writers_of_one_place(svc):
    one, two = svc.mailbox("a"), svc.mailbox("a")
    for rv in (one, two, one, two):
        rv.put("k", {"n": len(svc.names())})
    assert len(set(svc.names())) == 4 and one.sender != two.sender


def test_a_name_already_taken_moves_to_the_next_number(svc):
    """A write whose answer was lost and was sent again finds its own name there (409)."""
    a = svc.mailbox("a")
    svc.fail("CreateArtifact", 409)
    a.put("k", {"v": 1})
    assert a.seq == 2 and a.written == 1 and svc.mailbox("b").get("k") == {"v": 1}


@pytest.mark.parametrize("box, place, want", [("", "a", "box"), ("///", "a", "box"), ("4881-2", "", "place")])
def test_a_box_or_place_with_no_letter_or_digit_is_refused(svc, box, place, want):
    with pytest.raises(am.MailboxError, match=f"the mailbox's {want}"):
        am.ArtifactMailbox(svc.results(), box, place)


def test_a_message_too_large_is_refused_on_the_way_in_and_on_the_way_out(svc):
    with pytest.raises(am.MailboxError, match=f"more than {am.MAX_BYTES}"):
        svc.mailbox("a").put("k", {"v": "x" * (am.MAX_BYTES + 1)})
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(am.MEMBER, b"0" * (am.MAX_BYTES + 1))
    with pytest.raises(am.NotAMessage, match="more than"):
        am.unpack(buf.getvalue(), "n")


@pytest.mark.parametrize("data, want", [
    (b"not a zip", "not a message (a zip of one mail.json): BadZipFile"),
    ("zip:other.json", "not a message (a zip of one mail.json): KeyError"),
    ("zip:mail.json:[1]", "its mail.json is not {key, doc}"),
    ("zip:mail.json:{\"key\": 1, \"doc\": {}}", "its mail.json is not {key, doc}"),
    ("zip:mail.json:{\"key\": \"k\", \"doc\": \"text\"}", "its mail.json is not {key, doc}"),
    ("zip:mail.json:{not json", "not a message (a zip of one mail.json)"),
])
def test_an_artifact_in_the_mailbox_s_names_that_is_not_a_message_is_refused_by_name(svc, data, want):
    if isinstance(data, str):
        _, member, *rest = data.split(":", 2)
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr(member, rest[0] if rest else "{}")
        data = buf.getvalue()
    name = f"harness-mail-4881-2.x-000000.00001.{am.key_hash('k')}"
    svc.results("job-x").upload(name, data)
    with pytest.raises(am.NotAMessage, match=re.escape(f"{name}: {want}")):
        svc.mailbox("b").get("k")


def test_an_artifact_too_large_to_be_a_message_is_refused_before_it_is_fetched(svc):
    name = f"harness-mail-4881-2.x-000000.00001.{am.key_hash('k')}"
    svc.results("job-x").upload(name, b"0" * (am.MAX_ARTIFACT_BYTES + 1))
    with pytest.raises(am.NotAMessage, match=f"the artifact is {am.MAX_ARTIFACT_BYTES + 1} bytes"):
        svc.mailbox("b").get("k")
    assert svc.count("GET") == 0 and svc.count("GetSignedArtifactURL") == 0
    assert len(am.pack({"key": "k", "doc": {"v": "x" * (am.MAX_BYTES - 100)}})) < am.MAX_ARTIFACT_BYTES


# ─── writing: durable, counted ───────────────────────────────────────────────

def test_a_put_that_returns_was_stored_and_one_that_was_not_raises_naming_the_status(svc):
    a = svc.mailbox("a", clock=Clock(), patience_s=5)
    assert a.durable is True and cc.MemoryRendezvous().durable is False
    svc.fail("FinalizeArtifact", 500, times=1000)
    with pytest.raises(am.MailboxError, match=r"cannot be written: FinalizeArtifact: HTTP 500") as e:
        a.put("k", {"v": 1})
    assert e.value.status == 500 and a.written == 0 and svc.names() == []
    assert svc.mailbox("b").get("k") is None, "an artifact that was never finalized is not mail"


def test_the_same_words_again_are_not_another_artifact(svc):
    a = svc.mailbox("a")
    for _ in range(3):
        a.put("r/b/step/9", {"op": "stop", "attempt": 0})
    assert len(svc.names()) == 1
    a.put("r/b/step/9", {"op": "stop", "attempt": 1})
    assert len(svc.names()) == 2


def test_a_job_s_artifacts_are_counted_and_the_mailbox_stops_short_of_github_s_limit(svc):
    assert am.JOB_BUDGET < am.JOB_LIMIT == 500
    a = svc.mailbox("a", budget=3)
    for i in range(3):
        a.put(f"k{i}", {"i": i})
    with pytest.raises(am.MailboxError, match=r"this job has written 3 messages and GitHub allows a job 500 "
                                              r"artifacts; the mailbox stops at 3 \(key 'k3'\)"):
        a.put("k3", {})
    # another process of the same job sees the job's count in the listing
    again = svc.mailbox("a2", job="job-a", budget=3)
    again.get("nothing")
    with pytest.raises(am.MailboxError, match="this job has written 3 messages"):
        again.put("k4", {})
    svc.mailbox("b", budget=3).put("k4", {})        # another job has its own 500


# ─── reading ─────────────────────────────────────────────────────────────────

def test_the_newest_message_of_a_key_wins_whoever_wrote_it(svc):
    # poll_s 0: every read lists. (With an interval, a reader may see a write up to one interval late.)
    a, b, c = (svc.mailbox(x, poll_s=0, idle_poll_s=0) for x in "abc")
    a.put("k", {"v": 1})
    assert c.get("k") == {"v": 1} and b.get("k") == {"v": 1}
    b.put("k", {"v": 2})
    assert c.get("k", 1) == {"v": 2} and a.get("k", 1) == {"v": 2}, "a's own older write does not win"
    a.put("k", {"v": 3})
    assert a.get("k") == {"v": 3} and b.get("k", 1) == {"v": 3}
    assert c.get("other") is None


def test_a_later_message_wins_though_github_gave_it_a_lower_id(svc):
    a, b = (svc.mailbox(x, poll_s=0, idle_poll_s=0) for x in "ab")
    a.put("room/1", {"counts": {}})
    a.put("room/1", {"counts": {"p02": 3}})
    first, second = sorted(svc.arts.values(), key=lambda x: x["created_at"])
    assert second["id"] < first["id"], "the service's ids fall here, as they do on GitHub about one time in four"
    assert b.get("room/1") == {"counts": {"p02": 3}}


def test_one_sender_s_messages_of_one_second_are_told_apart_by_its_own_numbers(svc):
    svc.one_second = True
    a, b = (svc.mailbox(x, poll_s=0, idle_poll_s=0) for x in "ab")
    for i in range(12):
        a.put("k", {"v": i})
    assert b.get("k") == {"v": 11}


def test_a_reader_fetches_only_the_newest_message_of_the_key_it_wants_and_only_once(svc):
    a, b = svc.mailbox("a"), svc.mailbox("b")
    for i in range(5):
        a.put(f"r/b/step/{i}", {"i": i})
        a.put("r/a/noise", {"i": i})
    assert b.get("r/b/step/3") == {"i": 3} and svc.count("GET") == 1, "one fetch, not ten"
    assert b.get("r/a/noise", 1) == {"i": 4} and svc.count("GET") == 2, "the newest of five, the older four unread"
    for _ in range(5):
        assert b.get("r/b/step/3", 0.05) == {"i": 3}
    assert svc.count("GET") == 2 and b.fetched == 2, "an artifact never changes, so it is fetched once"


def test_its_own_last_write_is_read_from_memory(svc):
    a = svc.mailbox("a")
    a.put("r/a/ready", {"device": "a"})
    assert a.get("r/a/ready") == {"device": "a"} and svc.count("GET") == 0


def test_two_keys_that_share_a_hash_are_told_apart_by_the_key_inside(svc, monkeypatch):
    monkeypatch.setattr(am, "key_hash", lambda key: "0" * 12)
    a, b = svc.mailbox("a"), svc.mailbox("b")
    a.put("one", {"v": 1})
    a.put("two", {"v": 2})
    assert b.get("one") == {"v": 1} and b.get("two") == {"v": 2} and b.get("three") is None


def test_another_box_s_mail_is_never_read(svc):
    """A re-run is another attempt, so another box: it does not read the mail the last attempt left."""
    svc.mailbox("a", box="4881-1").put("r/a/ready", {"attempt": 1})
    assert svc.mailbox("b", box="4881-2").get("r/a/ready") is None
    assert svc.mailbox("b", box="4881-1").get("r/a/ready") == {"attempt": 1}
    assert svc.mailbox("b", box="4881").get("r/a/ready") is None, "a box is not a prefix of another"


def test_get_waits_for_a_message_and_no_longer_than_it_was_given(svc):
    clock = Clock()
    b = svc.mailbox("b", clock=clock, poll_s=1.0, idle_poll_s=5.0)
    t0 = clock.now()
    assert b.get("k", 12.0) is None and 12.0 <= clock.now() - t0 < 12.5
    a = svc.mailbox("a")
    threading.Timer(0.05, lambda: a.put("late", {"v": 1})).start()
    assert svc.mailbox("c").get("late", 5.0) == {"v": 1}


def test_it_lists_no_more_often_than_its_interval_and_backs_off_while_nothing_moves(svc):
    clock = Clock()
    b = svc.mailbox("b", clock=clock, poll_s=1.0, idle_poll_s=5.0)
    for _ in range(50):                               # a caller that asks every 100 ms for 5 s
        b.get("k")
        clock.sleep(0.1)
    assert svc.count("ListArtifacts") <= 4, "one listing a second at most, and fewer as it backs off"
    n = svc.count("ListArtifacts")
    b.get("k", 60.0)
    assert 10 <= svc.count("ListArtifacts") - n <= 14, "about one listing every 5 s while idle"
    assert b._interval == 5.0
    svc.mailbox("a").put("k2", {})
    b.get("k", 5.0)
    assert b._interval < 5.0, "new mail in the box brings the interval back down"


def test_a_read_that_fails_is_not_there_yet_until_the_patience_runs_out_then_an_error_with_the_status(svc):
    clock = Clock()
    b = svc.mailbox("b", clock=clock, poll_s=1.0, idle_poll_s=5.0, patience_s=60.0)
    b.r.patience_s = 2.0
    svc.fail("ListArtifacts", 503, times=10 ** 6)
    assert b.get("k") is None and b.get("k", 10.0) is None, "a blip is not an error"
    with pytest.raises(am.MailboxError, match=r"the mailbox \(the run's artifacts\) cannot be read: ListArtifacts: "
                                              r"HTTP 503") as e:
        for _ in range(100):
            b.get("k", 10.0)
    assert e.value.status == 503 and clock.now() - 1000.0 < 60.0 + 20.0, "an error within the patience, not a hang"


def test_a_mailbox_that_answers_again_forgets_the_failure(svc):
    clock = Clock()
    b = svc.mailbox("b", clock=clock, poll_s=1.0, idle_poll_s=5.0, patience_s=30.0)
    b.r.patience_s = 1.0
    svc.fail("ListArtifacts", 503, times=8)
    svc.mailbox("a").put("k", {"v": 1})
    assert b.get("k", 100.0) == {"v": 1} and b._failing == {}


@pytest.mark.parametrize("status", [401, 403, 404])
def test_a_refused_credential_is_an_error_at_once(svc, status):
    """The token expired, or the interface moved: waiting would not help."""
    b = svc.mailbox("b", clock=Clock())
    svc.fail("ListArtifacts", status)
    with pytest.raises(am.MailboxError, match=f"cannot be read: ListArtifacts: HTTP {status}") as e:
        b.get("k", 600.0)
    assert e.value.status == status


def test_a_body_that_will_not_download_is_not_there_yet_then_an_error(svc):
    clock = Clock()
    a, b = svc.mailbox("a"), svc.mailbox("b", clock=clock, poll_s=1.0, patience_s=20.0)
    b.r.patience_s = 1.0
    a.put("k", {"v": 1})
    svc.fail("GET", 500, times=10 ** 6)
    assert b.get("k") is None
    with pytest.raises(am.MailboxError, match=r"cannot be read: the artifact's body \(GET\): HTTP 500"):
        for _ in range(100):
            b.get("k", 5.0)


# ─── the end: the sweep ──────────────────────────────────────────────────────

def test_the_sweep_deletes_every_message_of_the_run_and_nothing_else(svc):
    svc.mailbox("a", box="4881-2-a").put("k", {})
    svc.mailbox("b", box="4881-2-b").put("k", {})
    svc.results("job-leg").upload("harness-records-platform-ios", b"records")
    got = am.sweep(svc.results("job-verdict"))
    assert len(got["deleted"]) == 2 and got["left"] == [] and svc.names() == ["harness-records-platform-ios"]
    assert am.sweep(svc.results("job-verdict")) == {"deleted": [], "left": []}


def test_the_sweep_of_one_box_leaves_the_others(svc):
    svc.mailbox("a", box="9-1-called").put("k", {})
    svc.mailbox("a", box="9-1-direct").put("k", {})
    got = am.sweep(svc.results("job-v"), "9-1-called")
    assert len(got["deleted"]) == 1 and [n.split(".")[0] for n in svc.names()] == ["harness-mail-9-1-direct"]


def test_mail_the_sweep_cannot_delete_is_named_and_mail_already_gone_is_not_a_problem(svc):
    svc.mailbox("a").put("k", {})
    svc.fail("DeleteArtifact", 403, times=10)
    got = am.sweep(svc.results("job-v"))
    assert svc.count("DeleteArtifact") == 3, "three passes, then it is said"
    assert got["deleted"] == [] and len(got["left"]) == 1 and "DeleteArtifact" in got["left"][0] \
        and "HTTP 403" in got["left"][0]
    svc.faults.clear()
    svc.fail("DeleteArtifact", 404)
    svc.mailbox("b").put("k2", {})
    got = am.sweep(svc.results("job-v"))
    assert got["left"] == [] and svc.names() == []


def test_the_rendezvous_close_sweeps_an_artifact_mailbox(svc, monkeypatch, capsys):
    svc.mailbox("a").put("k", {})
    monkeypatch.setattr(urllib.request, "urlopen", svc.open)
    monkeypatch.setenv(am.TOKEN_ENV, svc.token("job-verdict"))
    monkeypatch.setenv(am.URL_ENV, ORIGIN + "/")
    assert xr.main(["close", "--rendezvous", '{"artifacts": "4881-2"}']) == 0
    assert svc.names() == [] and "the artifacts mailbox is empty" in capsys.readouterr().out
    monkeypatch.delenv(am.TOKEN_ENV)
    assert xr.main(["close", "--rendezvous", '{"artifacts": "4881-2"}']) == 0, "a close that cannot is said, not fatal"
    assert "the mailbox was not emptied: MailboxError" in capsys.readouterr().err


# ─── which mailbox a run uses ────────────────────────────────────────────────

def found(ok: bool, said: str) -> dict:
    """The resolve step's environment after the probe step found this."""
    return {xr.PROBE_ENV: json.dumps({"ok": ok, "said": said})}


def test_the_run_s_artifacts_are_chosen_when_they_answer_and_no_secret_is_needed():
    kind, why = xr.choose(found(True, "the results service answered ListArtifacts (0 artifact(s))"))
    assert kind == "artifacts" and "the job's own credential" in why and "answered ListArtifacts" in why
    kind, _ = xr.choose({**found(True, "ok"), xr.SET_ENV: "true"})
    assert kind == "artifacts", "the secret is only the fallback"


def test_the_issue_is_the_fallback_when_the_artifacts_do_not_answer_and_the_secret_is_set():
    kind, why = xr.choose({**found(False, "ListArtifacts: HTTP 404 (bad_route)"), xr.SET_ENV: "true"})
    assert kind == "issue" and "ListArtifacts: HTTP 404 (bad_route)" in why and xr.TOKEN_ENV in why
    kind, why = xr.choose({xr.SET_ENV: "true"})
    assert kind == "issue" and f"{xr.PROBE_ENV} is empty" in why


def test_with_neither_it_is_unimplemented_saying_why_and_naming_the_secret():
    kind, why = xr.choose(found(False, "ListArtifacts: HTTP 404 (bad_route)"))
    assert kind is None and "ListArtifacts: HTTP 404 (bad_route)" in why and xr.TOKEN_ENV in why
    kind, why = xr.choose({xr.SET_ENV: "false"})
    assert kind is None and "left no finding" in why and "docs/cross-runner.md" in why


@pytest.mark.parametrize("raw", ["true", "[]", '{"ok": true}', '{"ok": "true", "said": "x"}', "{not json"])
def test_a_finding_that_is_not_the_probe_s_is_a_no(raw):
    """Only `"ok": true` from the probe step is a yes: a truthy string is not."""
    assert xr.choose({xr.PROBE_ENV: raw})[0] is None


def test_the_probe_step_writes_its_finding_and_never_fails_the_job(svc, tmp_path, monkeypatch, capsys):
    out = tmp_path / "o"
    assert xr.main(["probe", "--github-output", str(out)]) == 0, "no credential: a finding, not a failure"
    doc = json.loads(out.read_text(encoding="utf-8").removeprefix("probe="))
    assert doc["ok"] is False and am.TOKEN_ENV in doc["said"] and "are not usable" in capsys.readouterr().out
    monkeypatch.setattr(urllib.request, "urlopen", svc.open)
    monkeypatch.setenv(am.TOKEN_ENV, svc.token("job-resolve"))
    monkeypatch.setenv(am.URL_ENV, ORIGIN + "/")
    out.unlink()
    assert xr.main(["probe", "--github-output", str(out)]) == 0
    line = out.read_text(encoding="utf-8")
    assert line.count("\n") == 1 and xr.choose({xr.PROBE_ENV: line.removeprefix("probe=").strip()})[0] == "artifacts"
    svc.fail("ListArtifacts", 404, body=b'{"code": "bad_route", "msg": "no handler"}')
    out.unlink()
    assert xr.main(["probe", "--github-output", str(out)]) == 0
    kind, why = xr.choose({xr.PROBE_ENV: out.read_text(encoding="utf-8").removeprefix("probe=").strip()})
    assert kind is None and "ListArtifacts: HTTP 404 (no handler)" in why, "the interface moved: resolve says how"


def test_an_address_names_its_mailbox(svc, tmp_path, monkeypatch):
    assert xr.kind_of({"artifacts": "4881-2"}) == "artifacts" and xr.address({"artifacts": "4881-2"}) == "artifacts:4881-2"
    assert xr.kind_of({"repo": "o/r", "issue": 7}) == "issue" and xr.kind_of({"dir": str(tmp_path)}) == "dir"
    with pytest.raises(xr.CrossError, match=r"is \{artifacts\}, \{repo, issue\} or \{dir\}"):
        xr.kind_of({"artifacts": ""})
    rv = xr.mailbox({"artifacts": "4881-2"}, env={am.TOKEN_ENV: svc.token("job-a"), am.URL_ENV: ORIGIN}, place="a")
    assert isinstance(rv, am.ArtifactMailbox) and rv.box == "4881-2" and rv.sender.startswith("a-")
    with pytest.raises(am.MailboxError, match="was not given"):
        xr.mailbox({"artifacts": "4881-2"}, env={})
    assert xr.mailbox({"repo": "o/r", "issue": 7}, "tok").kind == "issue"
    assert xr.open_mailbox("o/r", "4881-2", "", kind="artifacts") == {"artifacts": "4881-2"}


def test_rendezvous_open_writes_an_artifact_address_with_no_token(tmp_path, capsys):
    out = tmp_path / "o"
    assert xr.main(["open", "--kind", "artifacts", "--run", "4881-2", "--github-output", str(out)]) == 0
    assert out.read_text(encoding="utf-8") == 'rendezvous={"artifacts":"4881-2"}\n'
    assert xr.main(["open", "--kind", "issue", "--repo", "o/r"]) == 1 and xr.TOKEN_ENV in capsys.readouterr().err


# ─── durable: nothing is sent twice ──────────────────────────────────────────

def test_the_barrier_says_ready_once_on_a_durable_mailbox_and_again_on_one_that_may_lose_it(svc):
    a = svc.mailbox("a")
    with pytest.raises(TimeoutError, match=r"\['b'\] not ready"):
        xr.barrier(a, "r", "a", ["a", "b"], 0.3, poll_s=0.01)
    assert len(svc.names()) == 1, "one ready mark, however long the wait"

    class Counting(cc.MemoryRendezvous):
        puts = 0

        def put(self, key, doc):
            Counting.puts += 1
            super().put(key, doc)
    with pytest.raises(TimeoutError):
        xr.barrier(Counting(), "r", "a", ["a", "b"], 0.1, poll_s=0.01)
    assert Counting.puts > 3, "a mailbox that may lose a write is told again"


class Echo:
    """A worker's executor, faked: answers each step with its number."""

    def execute(self, step, values, op="do"):
        return {"ok": True, "read": {"n": step.n}}


def test_a_step_a_result_a_hello_and_a_stop_are_each_one_artifact(svc):
    a, b = svc.mailbox("a"), svc.mailbox("b")
    worker = cc.Worker(b, "r", "b", None, poll=0.05, executor=Echo())
    out = {}
    t = threading.Thread(target=lambda: out.update(stopped=worker.serve(idle_timeout=20)))
    t.start()
    ex = cc.RemoteExecutor(a, "r", "b", timeout=20, resend=0.05)   # a resend interval far shorter than a hop
    assert ex.hello(10)["device"] == "b"
    for n in (1, 2, 3):
        assert ex.execute(cp.Step(n, "CSD-083", "press", "go", device="b"), {}) == {"ok": True, "read": {"n": n}}
    ex.stop()
    t.join(20)
    assert out == {"stopped": True} and ex.resends == 0
    assert a.written == 4 and b.written == 4, "3 steps and a stop; a hello and 3 results"
    assert len(svc.names()) == 8


def test_a_lossy_mailbox_is_still_resent_to(svc):
    rv = cc.FlakyRendezvous(cc.MemoryRendezvous(), loss=0.5, seed=3)
    assert rv.durable is False
    worker = cc.Worker(rv, "r", "b", None, poll=0.01, executor=Echo())
    t = threading.Thread(target=lambda: worker.serve(idle_timeout=20))
    t.start()
    ex = cc.RemoteExecutor(rv, "r", "b", timeout=20, resend=0.05)
    ex.hello(10)
    assert ex.execute(cp.Step(1, "CSD-083", "press", "go", device="b"), {})["ok"]
    for _ in range(40):
        ex.stop()
        ex.n -= 1
    t.join(20)
    assert rv.lost > 0


def test_a_result_that_never_comes_says_one_send(svc):
    ex = cc.RemoteExecutor(svc.mailbox("a"), "r", "b", timeout=0.2, resend=0.05)
    res = ex.execute(cp.Step(7, "CSD-083", "press", "go", device="b"), {})
    assert res["ok"] is False and "no result for step 7" in res["failure"] and "(1 sends)" in res["failure"]
    assert len(svc.names()) == 1


# ─── the self-test's place, and the command ──────────────────────────────────

def test_three_places_meet_at_the_barrier_and_trade_three_rounds(svc):
    got, errs = {}, []

    def go(me):
        try:
            got[me] = am.place(svc.mailbox(me, box="9-1-direct"), "9-1-direct", me, ["linux", "macos", "windows"],
                               rounds=3, timeout_s=30, log=lambda s: None)
        except Exception as e:  # noqa: BLE001
            errs.append(e)
    ts = [threading.Thread(target=go, args=(m,)) for m in ("linux", "macos", "windows")]
    [t.start() for t in ts]
    [t.join(60) for t in ts]
    assert not errs and set(got) == {"linux", "macos", "windows"}
    assert all(r["mailbox"]["written"] == 10 and r["mailbox"]["kind"] == "artifacts" for r in got.values())
    assert len(svc.names()) == 30, "a ready mark, 3 pings and 6 pongs from each of three places"


def test_a_place_that_gets_another_value_back_fails_by_name(svc):
    """The planted red: a peer that answers with something else is caught."""
    liar = svc.mailbox("b", box="x")
    liar.put("x/b/ready", {})
    liar.put("x/b/ping/1", {"value": "b-1-000000000000", "from": "b"})
    liar.put("x/b/pong/1/a", {"echo": "not what a sent", "from": "b"})
    with pytest.raises(AssertionError, match=r"\[a\] round 1: sent 'a-1-[0-9a-f]{12}', and b answered"):
        am.place(svc.mailbox("a", box="x"), "x", "a", ["a", "b"], rounds=1, timeout_s=10, log=lambda s: None)


def test_a_place_whose_peer_never_answers_times_out_by_name(svc):
    svc.mailbox("b", box="x").put("x/b/ready", {})
    with pytest.raises(TimeoutError, match=r"\[a\] x/b/ping/1 never came"):
        am.place(svc.mailbox("a", box="x"), "x", "a", ["a", "b"], rounds=1, timeout_s=0.3, log=lambda s: None)


def test_the_mailbox_command_probes_sweeps_and_says_what_is_missing(svc, monkeypatch, capsys):
    assert cli.main(["mailbox", "probe"]) == 1 and am.TOKEN_ENV in capsys.readouterr().out
    monkeypatch.setattr(urllib.request, "urlopen", svc.open)
    monkeypatch.setenv(am.TOKEN_ENV, svc.token("job-sweep"))
    monkeypatch.setenv(am.URL_ENV, ORIGIN + "/")
    assert cli.main(["mailbox", "probe", "--shapes"]) == 0
    out = capsys.readouterr().out
    assert "mailbox: artifacts: the results service answered ListArtifacts" in out
    assert "shapes: CreateArtifact, the same name again: HTTP 409" in out and "SIGNATURE" not in out
    assert "shapes: the deleted artifact is still listed: False" in out and svc.names() == []
    svc.mailbox("a").put("k", {})
    assert cli.main(["mailbox", "sweep", "--assert-empty", "--expect-at-least", "2"]) == 1
    assert "fewer than 2" in capsys.readouterr().out
    svc.mailbox("a").put("k", {})
    svc.fail("DeleteArtifact", 500, times=10 ** 6)
    assert cli.main(["mailbox", "sweep", "--assert-empty", "--within", "0.2"]) == 1
    assert "::error::mailbox sweep: not deleted: harness-mail-" in capsys.readouterr().out


def test_a_mailbox_error_in_any_command_is_an_exit_the_leg_reads_as_error(monkeypatch, capsys, tmp_path):
    import ciris_harness.first_run as fr

    def broke(argv):
        raise am.MailboxError("the mailbox (the run's artifacts) cannot be read: ListArtifacts: HTTP 401 (x)", 401)
    monkeypatch.setattr(fr, "main", broke)
    assert cli.main(["worker", "--device", "b"]) == am.EXIT_CODE == 75
    assert "ERROR mailbox: " in capsys.readouterr().err and "HTTP 401" not in capsys.readouterr().err
    from ciris_harness import capped
    from ciris_harness import platform_leg as pl
    from test_platform_leg import FakeCommand, FakeHost
    run = pl.LegRun(FakeHost(), pl.Leg("ios", tmp_path / "w", tmp_path / "e"), pl.Request(mode="run"),
                    tmp_path / "records", capped.MeshClock(capped.clamp(20)), root=tmp_path,
                    command=lambda argv, cwd, limit, log, env: (am.EXIT_CODE, "ERROR mailbox: HTTP 401"))
    row = run._run("dial (worker)", ["x"], 5, tmp_path / "l.log")
    assert row["verdict"] == "error" and "HTTP 401" in row["detail"]
    run.command = FakeCommand(rc=1) if "rc" in FakeCommand.__init__.__code__.co_varnames else \
        (lambda argv, cwd, limit, log, env: (1, "boom"))
    assert run._run("dial (worker)", ["x"], 5, tmp_path / "l.log")["verdict"] == "fail"


# ─── the action and the workflows ────────────────────────────────────────────

def action_digest() -> str:
    return hashlib.sha256(b"\0".join((ACTION / n).read_bytes() for n in ("action.yml", "index.js"))).hexdigest()


def pins() -> dict:
    return {p.name: PIN_RE.findall(p.read_text(encoding="utf-8")) for p in sorted(WORKFLOWS.glob("*.yml"))}


def test_the_action_has_no_dependency_and_returns_outputs_not_the_job_s_environment():
    doc = yaml.safe_load((ACTION / "action.yml").read_text(encoding="utf-8"))
    assert doc["runs"] == {"using": "node24", "main": "index.js"} and set(doc["outputs"]) == {"token", "results_url",
                                                                                              "present"}
    assert sorted(p.name for p in ACTION.iterdir()) == ["action.yml", "index.js"], "nothing to install or bundle"
    js = (ACTION / "index.js").read_text(encoding="utf-8")
    assert set(re.findall(r"require\('([^']+)'\)", js)) == {"crypto", "fs", "os"}, "Node's standard library only"
    assert "GITHUB_ENV" not in js, "the token goes to the steps that name it, never to every later step"
    assert js.index("::add-mask::") < js.index("output('token'"), "masked before it is written anywhere"


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed here")
def test_the_action_masks_the_token_then_writes_the_three_outputs(tmp_path, monkeypatch):
    monkeypatch.undo()                                 # this test runs node; the autouse refusal is not for it

    def run(env):
        out = tmp_path / f"out-{len(env)}"
        p = subprocess.run(["node", str(ACTION / "index.js")], capture_output=True, text=True, timeout=60,  # noqa: S603, S607
                           env={"PATH": __import__("os").environ["PATH"], "GITHUB_OUTPUT": str(out), **env})
        vals = dict(re.findall(r"^(\w+)<<(?:\S+)\n(.*)\n\S+$", out.read_text(encoding="utf-8"), re.M)) \
            if out.exists() else {}
        return p, vals
    p, vals = run({"ACTIONS_RUNTIME_TOKEN": "aaa.bbb.ccc", "ACTIONS_RESULTS_URL": "https://results.example/x/"})
    assert p.returncode == 0 and p.stdout.splitlines()[0] == "::add-mask::aaa.bbb.ccc"
    assert vals == {"token": "aaa.bbb.ccc", "results_url": "https://results.example/x/", "present": "true"}
    assert p.stdout.count("aaa.bbb.ccc") == 1, "the token is printed once, in the mask line"
    p, vals = run({})
    assert p.returncode == 0 and vals == {"token": "", "results_url": "", "present": "false"}
    assert "::warning::runtime-env: the runner gave this action no ACTIONS_RUNTIME_TOKEN" in p.stdout
    p, vals = run({"ACTIONS_RUNTIME_TOKEN": "a\nb", "ACTIONS_RESULTS_URL": "https://r/", "X": "1"})
    assert p.returncode == 1 and vals == {} and "line break" in p.stdout


def test_every_workflow_takes_the_action_at_one_commit_of_this_repository():
    found = pins()
    assert found["harness.yml"] and found["mailbox-selftest-called.yml"], "the parser found the pins"
    assert len({sha for shas in found.values() for sha in shas}) == 1, found
    # a called workflow cannot use `./`: that is read from the CALLER's checkout
    for name in ("harness.yml", "mailbox-selftest-called.yml"):
        assert "uses: ./.github/actions/runtime-env" not in (WORKFLOWS / name).read_text(encoding="utf-8")


def test_the_pinned_action_is_this_tree_s_action():
    """A pin is a commit, so an edit to the action changes nothing a caller runs until the pin moves. This holds
    the two together: change the action, and this fails until the pin and ACTION_SHA256 are moved with it."""
    assert action_digest() == ACTION_SHA256, (
        "the runtime-env action changed. Commit it, point every `runtime-env@<commit>` in .github/workflows at "
        f"that commit, and set ACTION_SHA256 to {action_digest()}")


def test_a_moved_action_or_a_second_pin_is_caught(tmp_path, monkeypatch):
    """The planted reds."""
    assert PIN_RE.findall("uses: CIRISAI/CIRISHarness/.github/actions/runtime-env@v0.8.0 # a tag") == []
    copy = tmp_path / "runtime-env"
    shutil.copytree(ACTION, copy)
    (copy / "index.js").write_text((copy / "index.js").read_text(encoding="utf-8") + "\n// changed\n", encoding="utf-8")
    monkeypatch.setattr(__import__(__name__), "ACTION", copy)
    assert action_digest() != ACTION_SHA256


def selftests() -> dict:
    return {n: yaml.safe_load((WORKFLOWS / n).read_text(encoding="utf-8"))
            for n in ("mailbox-selftest.yml", "mailbox-selftest-called.yml")}


def test_the_self_test_grants_contents_read_only_and_passes_no_secret():
    for name, wf in selftests().items():
        text = (WORKFLOWS / name).read_text(encoding="utf-8")
        assert wf["permissions"] == {"contents": "read"} and "secrets" not in text.replace("no secret", ""), name
        for job in wf["jobs"].values():
            assert job.get("permissions", {"contents": "read"}) == {"contents": "read"}
            assert not any("${{" in str(s.get("run", "")) for s in job.get("steps") or [])


def test_the_self_test_runs_every_day_by_hand_and_on_a_push_that_changes_the_mailbox():
    top, called = selftests()["mailbox-selftest.yml"], selftests()["mailbox-selftest-called.yml"]
    on = top[True]
    assert on["schedule"] and "workflow_dispatch" in on and "workflow_call" in called[True]
    # Not on every push: seven jobs on three operating systems for a docs commit held consumers' runs (2026-12-13).
    # A push starts it only when it changes the mailbox, its action, or a workflow that carries it; every one of
    # those paths must exist, or a rename would silently stop the push trigger.
    paths = on["push"]["paths"]
    assert {"src/ciris_harness/artifact_mailbox.py", "src/ciris_harness/crossrun.py",
            ".github/actions/runtime-env/**", ".github/workflows/harness.yml"} <= set(paths)
    for p in paths:
        assert (ROOT / p.replace("/**", "")).exists(), p
    assert top["jobs"]["called"]["uses"] == "./.github/workflows/mailbox-selftest-called.yml"
    oses = {p["os"] for p in top["jobs"]["place"]["strategy"]["matrix"]["place"]}
    assert {"ubuntu-latest", "macos-latest", "windows-latest"} <= oses
    assert len({p["os"] for p in called["jobs"]["place"]["strategy"]["matrix"]["place"]}) == 2
    sweep = top["jobs"]["sweep"]
    assert sweep["if"] == "always()" and set(sweep["needs"]) == {"place", "called"}
    assert any("mailbox sweep --assert-empty" in str(s.get("run", "")) for s in sweep["steps"])
    assert called["jobs"]["sweep"]["if"] == "always()"


def test_the_token_is_given_only_to_the_steps_that_use_the_mailbox_in_the_self_test():
    for name, wf in selftests().items():
        for job in wf["jobs"].values():
            for s in job.get("steps") or []:
                has = am.TOKEN_ENV in (s.get("env") or {})
                assert has == ("ciris_harness mailbox" in str(s.get("run", ""))), (name, s.get("name"))
                if has:
                    assert s["env"][am.TOKEN_ENV] == "${{ steps.rt.outputs.token }}"
                    assert s["env"][am.URL_ENV] == "${{ steps.rt.outputs.results_url }}"


# ─── harness.yml: who holds the runtime credential ───────────────────────────

HARNESS = WORKFLOWS / "harness.yml"
#: the steps of harness.yml that use the mailbox, by job; no other step may hold the credential
MAILBOX_STEPS = {"resolve": "Do the run's own artifacts answer?",
                 "mesh": "Hold the mesh (the clock starts at the first node)",
                 "platform": "Bring the leg up and run it (the clock starts at the first node)",
                 "verdict": "Close the rendezvous"}


def credential_problems(wf: dict) -> list:
    """Every way harness.yml could hand the runtime credential to a step that is not a mailbox step, or fail a job
    for it."""
    out = []
    if am.TOKEN_ENV in (wf.get("env") or {}):
        out.append("the workflow's own env holds the runtime token: every step of every job would have it")
    for name, job in wf["jobs"].items():
        steps = job.get("steps") or []
        if am.TOKEN_ENV in (job.get("env") or {}):
            out.append(f"job {name}: its env holds the runtime token: every step of the job would have it")
        holders = [s.get("name") for s in steps if am.TOKEN_ENV in (s.get("env") or {})
                   or am.URL_ENV in (s.get("env") or {})]
        want = [MAILBOX_STEPS[name]] if name in MAILBOX_STEPS else []
        if holders != want:
            out.append(f"job {name}: the runtime credential is held by {holders}, not by {want}")
        rts = [i for i, s in enumerate(steps) if "runtime-env@" in str(s.get("uses", ""))]
        if bool(rts) != bool(want) or len(rts) > 1:
            out.append(f"job {name}: {len(rts)} runtime-env step(s) for {len(want)} mailbox step(s)")
            continue
        if not want:
            continue
        rt, user = steps[rts[0]], next(s for s in steps if s.get("name") == want[0])
        if rt.get("id") != "rt" or steps.index(user) < rts[0]:
            out.append(f"job {name}: the runtime-env step is not `rt`, or comes after the step that needs it")
        if rt.get("continue-on-error") is not True or not rt.get("timeout-minutes"):
            out.append(f"job {name}: the runtime-env step can fail or hang the job (continue-on-error, a timeout)")
        cond = str(rt.get("if", ""))
        if not ("needs.resolve.outputs.mailbox == 'artifacts'" in cond or "inputs.mode" in cond):
            out.append(f"job {name}: the runtime-env step runs in every run, not only in a run across runners")
        env = user.get("env") or {}
        if env.get(am.TOKEN_ENV) != "${{ steps.rt.outputs.token }}" or \
                env.get(am.URL_ENV) != "${{ steps.rt.outputs.results_url }}":
            out.append(f"job {name}: {want[0]!r} does not take the credential from the rt step's outputs")
    return out


def test_harness_yml_hands_the_runtime_credential_to_the_mailbox_steps_and_to_no_other():
    wf = yaml.safe_load(HARNESS.read_text(encoding="utf-8"))
    assert credential_problems(wf) == []
    assert wf["permissions"] == {"contents": "read"}, "the caller grants nothing more for the mailbox"
    assert not any("permissions" in j for j in wf["jobs"].values())


def test_resolve_reads_the_probe_s_finding_and_never_the_credential():
    res = yaml.safe_load(HARNESS.read_text(encoding="utf-8"))["jobs"]["resolve"]
    steps = {s.get("id"): s for s in res["steps"] if s.get("id")}
    assert steps["r"]["env"] == {xr.PROBE_ENV: "${{ steps.mp.outputs.probe }}"}
    assert steps["mp"]["run"] == 'ciris-harness rendezvous probe --github-output "$GITHUB_OUTPUT"'
    assert steps["mp"]["continue-on-error"] is True, "a probe that breaks is a finding of `no`, not a red resolve"
    order = [s.get("id") for s in res["steps"] if s.get("id")]
    assert order.index("rt") < order.index("mp") < order.index("r") < order.index("rv")
    assert steps["rv"]["env"]["HARNESS_MAILBOX"] == "${{ steps.r.outputs.mailbox }}"
    assert res["outputs"]["mailbox"] == "${{ steps.r.outputs.mailbox }}"
    for s in (steps["rt"], steps["mp"]):
        assert s["if"] == """contains(fromJSON('["dial", "scene"]'), inputs.mode)""", "only a dial or a scene asks"


def test_each_way_of_leaking_the_credential_is_caught():
    """The planted reds."""
    def broken(change) -> list:
        wf = yaml.safe_load(HARNESS.read_text(encoding="utf-8"))
        change(wf)
        return credential_problems(wf)

    def step(wf, job, name):
        return next(s for s in wf["jobs"][job]["steps"] if s.get("name") == name)
    token = {am.TOKEN_ENV: "${{ steps.rt.outputs.token }}"}
    assert "every step of every job" in broken(lambda wf: wf["env"].update(token))[0]
    assert "job platform: its env holds the runtime token" in broken(lambda wf: wf["jobs"]["platform"]["env"]
                                                                     .update(token))[0]
    got = broken(lambda wf: step(wf, "platform", "Build (the consumer's command, retried only when it failed to "
                                                 "fetch)").setdefault("env", {}).update(token))
    assert "job platform: the runtime credential is held by" in got[0]
    got = broken(lambda wf: step(wf, "suite", "Run this lane's suites (the clock starts at the first suite)")["env"]
                 .update(token))
    assert "job suite: the runtime credential is held by" in got[0]
    assert "can fail or hang the job" in broken(lambda wf: wf["jobs"]["mesh"]["steps"][
        [s.get("id") for s in wf["jobs"]["mesh"]["steps"]].index("rt")].pop("continue-on-error"))[0]
    assert "runs in every run" in broken(lambda wf: wf["jobs"]["verdict"]["steps"][
        [s.get("id") for s in wf["jobs"]["verdict"]["steps"]].index("rt")].update({"if": "always()"}))[0]
    got = broken(lambda wf: step(wf, "mesh", MAILBOX_STEPS["mesh"])["env"].update(
        {am.TOKEN_ENV: "${{ secrets.SOMETHING }}"}))
    assert "does not take the credential from the rt step's outputs" in got[0]
