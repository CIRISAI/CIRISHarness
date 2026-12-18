"""The event stream reader, with no node: a fake one on a real socket.

What is pinned: an event is read by name and a keep-alive is dropped; a wait for an event that does not come answers
None, never the last event that did; a stream that ended stops a wait at once."""

from __future__ import annotations

import json
import socket
import threading
import time

import pytest

from ciris_harness.server import call_events as ce


# ── the event stream ─────────────────────────────────────────────────────────

def test_the_stream_reads_named_events_and_drops_keep_alives():
    lines = [": keep-alive", "", "event: call_live", 'data: {"room":"r","people":null}', "",
             "event: call_over", 'data: {"room":"r"}', "", "data: plain words", ""]
    assert ce.parse_sse(lines) == [("call_live", {"room": "r", "people": None}), ("call_over", {"room": "r"}),
                                   ("message", "plain words")]


class _FakeStream:
    """`GET /v1/calls/events` as a node serves it: the headers, then whatever a test says, when it says it."""

    def __init__(self) -> None:
        self.srv = socket.socket()
        self.srv.bind(("127.0.0.1", 0))
        self.srv.listen(4)
        self.port = self.srv.getsockname()[1]
        self.conn = None
        self.request = b""
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self) -> None:
        try:
            c, _ = self.srv.accept()
        except OSError:
            return
        while b"\r\n\r\n" not in self.request:
            self.request += c.recv(4096)
        c.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nConnection: close\r\n\r\n")
        self.conn = c

    def say(self, name: str, data: dict) -> None:
        self.conn.sendall(f"event: {name}\ndata: {json.dumps(data)}\n\n".encode())

    def close(self) -> None:
        for s in (self.conn, self.srv):
            try:
                if s is not None:
                    s.close()
            except OSError:
                pass


@pytest.fixture()
def stream():
    node = _FakeStream()
    s = ce.EventStream(f"http://127.0.0.1:{node.port}", "the-owner-session")
    deadline = time.monotonic() + 5
    while node.conn is None and time.monotonic() < deadline:
        time.sleep(0.02)
    yield node, s
    s.close()
    node.close()


def test_the_stream_is_opened_as_the_owner_and_keeps_events_in_order(stream):
    node, s = stream
    assert b"GET /v1/calls/events " in node.request and b"Authorization: Bearer the-owner-session" in node.request
    node.conn.sendall(b": keep-alive\n\n")
    node.say("call_ringing", {"room": "r", "call_id": "c1"})
    node.say("call_ring_ended", {"room": "r", "why": "answered"})
    got = s.wait("call_ring_ended", lambda d: d.get("room") == "r", 5)
    assert got and got["data"]["why"] == "answered" and got["_t"] >= 0
    assert [e["event"] for e in s.seen()] == ["call_ringing", "call_ring_ended"]


def test_a_wait_for_an_event_that_does_not_come_is_none_not_the_last_one_that_did(stream):
    node, s = stream
    node.say("call_ring_ended", {"room": "r", "why": "cancelled"})
    assert s.wait("call_ring_ended", timeout=5) is not None
    mark = s.mark()
    # The planted defect: the ring from before the mark must not answer a wait for the next one.
    t0 = time.monotonic()
    assert s.wait("call_ring_ended", timeout=0.6, after=mark) is None
    assert 0.5 <= time.monotonic() - t0 < 5
    assert s.wait("call_ring_ended", lambda d: d.get("why") == "answered", 0.3) is None, "the words must match too"
    node.say("call_ring_ended", {"room": "r", "why": "timeout"})
    assert s.wait("call_ring_ended", timeout=5, after=mark)["data"]["why"] == "timeout"


def test_a_stream_that_ended_stops_a_wait_at_once(stream):
    node, s = stream
    node.close()
    t0 = time.monotonic()
    assert s.wait("call_ringing", timeout=30) is None
    assert time.monotonic() - t0 < 10 and s.ended


def test_a_stream_that_does_not_open_says_so():
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    with pytest.raises(ce.StreamError, match="GET /v1/calls/events did not open"):
        ce.EventStream(f"http://127.0.0.1:{port}", "t", timeout=2)

