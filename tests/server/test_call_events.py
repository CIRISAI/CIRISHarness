"""The event stream reader and the frame tap, with no node: a fake one on a real socket.

What is pinned: an event is read by name and a keep-alive is dropped; a wait for an event that does not come answers
None, never the last event that did; a frame is read whatever sizes its bytes arrive in; the tap adds an armed frame
at a frame boundary and changes nothing the node sent; it adds frames to the call socket only."""

from __future__ import annotations

import base64
import hashlib
import json
import socket
import threading
import time
import urllib.request

import pytest

from ciris_harness.server import call_events as ce
from ciris_harness.server.mesh import WebSocket

WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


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


# ── frames ───────────────────────────────────────────────────────────────────

def test_a_frame_is_read_whatever_sizes_its_bytes_arrive_in():
    frames = (ce.encode_frame(ce.OP_TEXT, b'{"type":"leg_up"}') + ce.encode_frame(ce.OP_BINARY, bytes(300))
              + ce.encode_frame(ce.OP_TEXT, b"x" * 70000, mask=b"\x01\x02\x03\x04"))
    for step in (1, 7, 4096, len(frames)):
        r, got = ce.FrameReader(), []
        for i in range(0, len(frames), step):
            got += r.feed(frames[i:i + step])
        assert [(f.opcode, len(f.payload)) for f in got] == [(ce.OP_TEXT, 17), (ce.OP_BINARY, 300), (ce.OP_TEXT, 70000)]
        assert got[2].payload == b"x" * 70000, "a masked frame is unmasked"
        assert b"".join(f.raw for f in got) == frames, "raw is the wire's bytes, so a tunnel forwards what it read"


@pytest.mark.parametrize("path,tapped", [
    ("/v1/chat/group-abc/call/frames?ticket=t", True),
    ("/v1/chat/group-abc/call/frames", True),
    ("/v1/chat/group-abc/call/share/frames", False),
    ("/v1/chat/group-abc/call", False),
    ("/v1/calls/events", False),
])
def test_only_the_call_socket_is_tapped(path, tapped):
    assert ce.is_call_socket(path) is tapped


def test_an_armed_frame_needs_a_type():
    with pytest.raises(ValueError):
        ce.TapState().arm({"node": "n"})


# ── the tap ──────────────────────────────────────────────────────────────────

class _FakeNode:
    """A node as far as the tap can tell: it answers `GET /health`, upgrades the call socket, sends what a test
    tells it to and keeps what it is sent."""

    def __init__(self) -> None:
        self.srv = socket.socket()
        self.srv.bind(("127.0.0.1", 0))
        self.srv.listen(8)
        self.port = self.srv.getsockname()[1]
        self.conn = None
        self.got = b""
        self.requests: list = []
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self) -> None:
        while True:
            try:
                c, _ = self.srv.accept()
            except OSError:
                return
            head = b""
            while b"\r\n\r\n" not in head:
                head += c.recv(4096)
            self.requests.append(head.split(b"\r\n", 1)[0].decode())
            if b"Upgrade: websocket" not in head:
                c.sendall(b'HTTP/1.1 200 OK\r\nContent-Length: 15\r\nConnection: close\r\n\r\n{"status":"ok"}')
                c.close()
                continue
            key = next(line.split(b": ", 1)[1] for line in head.split(b"\r\n")
                       if line.lower().startswith(b"sec-websocket-key"))
            accept = base64.b64encode(hashlib.sha1(key + WS_GUID.encode(), usedforsecurity=False).digest())
            c.sendall(b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                      b"Sec-WebSocket-Accept: " + accept + b"\r\n\r\n")
            self.conn = c
            threading.Thread(target=self._read, args=(c,), daemon=True).start()

    def _read(self, c: socket.socket) -> None:
        try:
            while True:
                data = c.recv(4096)
                if not data:
                    return
                self.got += data
        except OSError:
            return

    def say(self, o: dict) -> None:
        self.conn.sendall(ce.encode_frame(ce.OP_TEXT, json.dumps(o).encode()))

    def close(self) -> None:
        self.srv.close()


@pytest.fixture()
def tapped():
    node = _FakeNode()
    tap = ce.FrameTap(f"http://127.0.0.1:{node.port}")
    yield node, tap
    tap.stop()
    node.close()


def _app(node: _FakeNode, tap: ce.FrameTap, path: str) -> WebSocket:
    """An app's call socket through the tap: the package's own client, as the scenarios open it."""
    ws = WebSocket(tap.url, path, "session")
    deadline = time.monotonic() + 5
    while node.conn is None and time.monotonic() < deadline:
        time.sleep(0.02)
    return ws


def _next(ws: WebSocket) -> dict:
    got = ws.recv(timeout=5)
    assert got is not None and got[0] == ce.OP_TEXT, got
    return json.loads(got[1])


def test_the_tap_adds_an_armed_frame_between_the_nodes_own_and_changes_none(tapped):
    node, tap = tapped
    app = _app(node, tap, "/v1/chat/group-r/call/frames?ticket=single-use")
    assert node.requests[-1].startswith("GET /v1/chat/group-r/call/frames?ticket=single-use "), "the request passes as sent"
    node.say({"type": "ready"})
    assert _next(app) == {"type": "ready"}
    tap.arm({"type": "leg_down", "node": "node-b", "cause": "replaced", "up_for_ms": 9})
    assert _next(app)["cause"] == "replaced", "armed with the socket idle, the frame still goes"
    node.say({"type": "in_call", "people": []})
    tap.arm({"type": "leg_up", "node": "node-b", "path": "direct"})
    assert [_next(app)["type"], _next(app)["type"]] == ["in_call", "leg_up"]
    assert [e["type"] for e in tap.state.injected] == ["leg_down", "leg_up"]
    assert tap.state.sockets == 1
    app.close()


def test_what_the_app_sends_reaches_the_node_untouched(tapped):
    node, tap = tapped
    app = _app(node, tap, "/v1/chat/group-r/call/frames")
    sent = ce.encode_frame(ce.OP_BINARY, b"\x01\x02media", mask=b"abcd")
    app.sock.sendall(sent)
    deadline = time.monotonic() + 5
    while sent not in node.got and time.monotonic() < deadline:
        time.sleep(0.02)
    assert sent in node.got
    app.close()


def test_a_plain_request_passes_through_and_is_not_counted_as_a_call_socket(tapped):
    node, tap = tapped
    with urllib.request.urlopen(tap.url + "/health", timeout=5) as r:
        assert json.loads(r.read()) == {"status": "ok"}
    tap.arm({"type": "leg_down", "node": "n", "cause": "link_closed"})
    assert tap.state.sockets == 0 and tap.state.injected == [], "an armed frame waits for a call socket"


def test_another_socket_is_tunnelled_and_gets_no_armed_frame(tapped):
    node, tap = tapped
    app = _app(node, tap, "/v1/chat/group-r/call/share/frames")
    tap.arm({"type": "leg_down", "node": "n", "cause": "link_closed"})
    node.say({"type": "share_started"})
    assert _next(app) == {"type": "share_started"}
    assert app.recv(timeout=0.5) is None and tap.state.sockets == 0 and tap.state.injected == []
    app.close()


def test_a_handshake_that_arrives_in_two_reads_is_still_a_call_socket(tapped):
    """The planted defect: the request line comes alone, and the `Upgrade` header in a later read. A tap that
    decided on the first read would pipe this socket and never add a frame to it."""
    node, tap = tapped
    key = base64.b64encode(b"0123456789abcdef").decode()
    app = socket.create_connection(("127.0.0.1", tap.port), timeout=5)
    try:
        app.sendall(b"GET /v1/chat/group-r/call/frames HTTP/1.1\r\n")
        time.sleep(0.3)
        app.sendall(f"Host: x\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: {key}\r\n"
                    "Sec-WebSocket-Version: 13\r\n\r\n".encode())
        answer = b""
        while b"\r\n\r\n" not in answer:
            answer += app.recv(4096)
        assert answer.startswith(b"HTTP/1.1 101 ")
        assert node.requests[-1].startswith("GET /v1/chat/group-r/call/frames "), "the node got the whole request"
        tap.arm({"type": "leg_down", "node": "n", "cause": "replaced"})
        reader, frames, deadline = ce.FrameReader(), [], time.monotonic() + 5
        frames += reader.feed(answer.split(b"\r\n\r\n", 1)[1])
        while not frames and time.monotonic() < deadline:
            frames += reader.feed(app.recv(4096))
        assert json.loads(frames[0].payload)["cause"] == "replaced" and tap.state.sockets == 1
    finally:
        app.close()
