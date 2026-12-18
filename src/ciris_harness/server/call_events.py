"""What a node says about a call outside a request's answer: its event stream, and a tap on an app's call socket.

A call's text frames are read by `mesh.WebSocket` (and held open by `ext/call_split_scenarios.Sock`). Two things
were missing, and this module is those two:

    EventStream   `GET /v1/calls/events` held open: every event by name, with its data and the second it came.
                  It is what an app listens to for a ring (`call_ringing`, `call_ring_ended {why}`) and for a call
                  that is live in a room it is not in (`call_live`, `call_over`). `GET /v1/calls/ringing` answers
                  "is it ringing now"; only the stream says how a ring ENDED.
    FrameTap      a tunnel in front of a node's read API with one addition: text frames a test ARMS are written to
                  the app on its call socket as if the node had sent them. A real node says `leg_down {cause:
                  replaced}` only when a network does that to it, so this is how an app's handling of such a frame
                  is put in front of the app. Everything else passes untouched, both ways: the tap never answers a
                  request, and never changes or drops a frame of the node's.

THE TAP IS NOT THE CASE PROXY. `ciris_harness.case_proxy` answers ONE armed HTTP route the way a card's case says,
and tunnels a WebSocket untouched; arming one is refused there, because "no answer" on a socket that upgrades is
not a read outcome a card models. A frame added to a live socket is another thing than an answer replaced, so it
has its own tool. Put the tap in front of the node and the case proxy in front of the tap when a run needs both.

Nothing here logs a session or a ticket: an event keeps its name and data, an injected frame its body, and no URL
is kept with its query.
"""
from __future__ import annotations

import json
import socket
import struct
import threading
import time
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import urlsplit

OP_TEXT, OP_BINARY, OP_CLOSE, OP_PING, OP_PONG = 0x1, 0x2, 0x8, 0x9, 0xA


class StreamError(RuntimeError):
    """The event stream could not be opened; the message says how."""


# ── the event stream ────────────────────────────────────────────────────────


def parse_sse(lines: List[str]) -> List[Tuple[str, Any]]:
    """`(event name, data)` for each event in `lines`. A comment line (`:`) is a keep-alive and is dropped; data
    that is not JSON is kept as text."""
    out: List[Tuple[str, Any]] = []
    name, data = "", []
    for line in lines + [""]:
        if line == "":
            if data:
                raw = "\n".join(data)
                try:
                    out.append((name or "message", json.loads(raw)))
                except ValueError:
                    out.append((name or "message", raw))
            name, data = "", []
        elif line.startswith(":"):
            continue
        elif line.startswith("event:"):
            name = line[6:].strip()
        elif line.startswith("data:"):
            data.append(line[5:].strip())
    return out


class EventStream:
    """A node's `GET /v1/calls/events`, held open. `events` is `{"event": name, "data": ..., "_t": seconds}` in the
    order they came; `_t` counts from when the stream opened."""

    def __init__(self, base_url: str, token: str, path: str = "/v1/calls/events", timeout: float = 15.0) -> None:
        req = urllib.request.Request(base_url.rstrip("/") + path,
                                     headers={"Authorization": "Bearer " + token, "Accept": "text/event-stream"})
        try:
            self._resp = urllib.request.urlopen(req, timeout=timeout)  # noqa: S310 - a node on this machine
        except Exception as e:  # noqa: BLE001 - the caller reports it as its step's failure
            raise StreamError(f"GET {path} did not open: {type(e).__name__}: {e}") from None
        self._lock = threading.Lock()
        self.events: List[Dict[str, Any]] = []
        self.t0 = time.monotonic()
        self.ended = False
        self._stop = False
        # The socket under the response: to give it a longer timeout (a quiet stream is not a dead one: the node's
        # keep-alive comes every 15 s), and to end a read from another thread when the stream is closed.
        self._sock = getattr(getattr(getattr(self._resp, "fp", None), "raw", None), "_sock", None)
        if self._sock is not None:
            self._sock.settimeout(60.0)
        self._thread = threading.Thread(target=self._run, name="call-events", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        block: List[str] = []
        try:
            for raw in self._resp:
                if self._stop:
                    return
                line = raw.decode(errors="replace").rstrip("\r\n")
                if line:
                    block.append(line)
                    continue
                for name, data in parse_sse(block):
                    with self._lock:
                        self.events.append({"event": name, "data": data, "_t": round(time.monotonic() - self.t0, 2)})
                block = []
        except Exception:  # noqa: BLE001 - a closed stream ends the reader; `events` is what arrived
            pass
        finally:
            self.ended = True

    def seen(self, name: Optional[str] = None, after: int = 0) -> List[Dict[str, Any]]:
        with self._lock:
            return [e for e in self.events[after:] if name is None or e["event"] == name]

    def mark(self) -> int:
        """How many events have come: pass it as `after` to read only what comes from now on."""
        with self._lock:
            return len(self.events)

    def wait(self, name: str, pred: Callable[[Any], bool] = lambda _d: True, timeout: float = 30.0,
             after: int = 0) -> Optional[Dict[str, Any]]:
        """The first `name` event from index `after` on whose data `pred` accepts, or None when `timeout` runs out
        (or the stream ended) without one. None is "it did not come", never "it is fine"."""
        deadline = time.monotonic() + timeout
        while True:
            got = next((e for e in self.seen(name, after) if pred(e["data"])), None)
            if got or time.monotonic() >= deadline or self.ended:
                return got or next((e for e in self.seen(name, after) if pred(e["data"])), None)
            time.sleep(0.1)

    def close(self) -> None:
        """End the reader and close the stream. The response is closed only once the reader has let go of it: a
        close from here while the reader waits in a read would wait for that read."""
        self._stop = True
        if self._sock is not None:
            try:
                self._sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        self._thread.join(timeout=5)
        if not self._thread.is_alive():
            try:
                self._resp.close()
            except Exception:  # noqa: BLE001 - already closed
                pass


# ── RFC 6455 frames, as a tunnel needs them ─────────────────────────────────


def encode_frame(opcode: int, payload: bytes, mask: Optional[bytes] = None) -> bytes:
    """One final frame. `mask` (four bytes) is what a client must send; a server sends none."""
    head = bytes([0x80 | (opcode & 0x0F)])
    n, m = len(payload), 0x80 if mask else 0
    if n < 126:
        head += bytes([m | n])
    elif n < 1 << 16:
        head += bytes([m | 126]) + struct.pack(">H", n)
    else:
        head += bytes([m | 127]) + struct.pack(">Q", n)
    if not mask:
        return head + payload
    if len(mask) != 4:
        raise ValueError("a mask is four bytes")
    return head + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(payload))


@dataclass
class Frame:
    fin: bool
    opcode: int
    payload: bytes
    #: The frame exactly as it was on the wire, so a tunnel forwards what it read.
    raw: bytes = b""


class FrameReader:
    """Frames out of a byte stream, whatever sizes the bytes arrive in."""

    def __init__(self) -> None:
        self._buf = b""

    def feed(self, data: bytes) -> List[Frame]:
        self._buf += data
        out: List[Frame] = []
        while True:
            f = self._one()
            if f is None:
                return out
            out.append(f)

    def _one(self) -> Optional[Frame]:
        b = self._buf
        if len(b) < 2:
            return None
        n, at = b[1] & 0x7F, 2
        if n == 126:
            if len(b) < 4:
                return None
            n, at = struct.unpack(">H", b[2:4])[0], 4
        elif n == 127:
            if len(b) < 10:
                return None
            n, at = struct.unpack(">Q", b[2:10])[0], 10
        masked = bool(b[1] & 0x80)
        if len(b) < at + (4 if masked else 0) + n:
            return None
        mask = b[at:at + 4] if masked else b""
        at += len(mask)
        body = b[at:at + n]
        if masked:
            body = bytes(x ^ mask[i % 4] for i, x in enumerate(body))
        self._buf = b[at + n:]
        return Frame(bool(b[0] & 0x80), b[0] & 0x0F, body, b[:at + n])


# ── the tap: an app's call socket, with frames a test adds ──────────────────


@dataclass
class TapState:
    """What a test armed, and what the tap did."""

    queue: List[bytes] = field(default_factory=list)
    injected: List[Dict[str, Any]] = field(default_factory=list)
    sockets: int = 0
    lock: threading.Lock = field(default_factory=threading.Lock)

    def arm(self, frame: Dict[str, Any]) -> None:
        if not isinstance(frame, dict) or not isinstance(frame.get("type"), str):
            raise ValueError("an armed frame is a JSON object with a `type`")
        with self.lock:
            self.queue.append(json.dumps(frame).encode())

    def take(self) -> List[bytes]:
        with self.lock:
            out, self.queue = self.queue, []
            return out


def is_call_socket(path: str) -> bool:
    """`/v1/chat/{room}/call/frames`, the one socket the tap adds frames to (not the share's)."""
    parts = path.split("?", 1)[0].strip("/").split("/")
    return len(parts) == 5 and parts[:2] == ["v1", "chat"] and parts[3:] == ["call", "frames"]


#: The most of a request's head the tap reads before it stops looking for its end.
MAX_HEAD = 65536


class FrameTap:
    """Listens on `listen` (0: a free port, read back from `port`); every connection is piped to `upstream`. On a
    socket `tapped` accepts (the call socket, unless told otherwise), frames armed with `arm()` are written to the
    app between the node's own frames, never inside one."""

    def __init__(self, upstream: str, listen: int = 0, bind: str = "127.0.0.1",
                 tapped: Callable[[str], bool] = is_call_socket) -> None:
        u = urlsplit(upstream)
        self._up = (u.hostname or "127.0.0.1", u.port or 80)
        self._tapped = tapped
        self.state = TapState()
        self._srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._srv.bind((bind, listen))
        self._srv.listen(64)
        self.port = self._srv.getsockname()[1]
        self.url = f"http://{bind}:{self.port}"
        self._stop = False
        threading.Thread(target=self._accept, name="frame-tap", daemon=True).start()

    def arm(self, frame: Dict[str, Any]) -> None:
        self.state.arm(frame)

    def _accept(self) -> None:
        while not self._stop:
            try:
                client, _ = self._srv.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(client,), daemon=True).start()

    def _serve(self, client: socket.socket) -> None:
        try:
            node = socket.create_connection(self._up, timeout=15)
        except OSError:
            client.close()
            return
        head = b""
        client.settimeout(15)
        try:
            # The whole request head, not its first line: the `Upgrade` header that makes this a socket to tap may
            # come in a later read than the request line.
            while b"\r\n\r\n" not in head and len(head) < MAX_HEAD:
                chunk = client.recv(65536)
                if not chunk:
                    break
                head += chunk
        except OSError:
            pass
        line = head.split(b"\r\n", 1)[0].decode(errors="replace").split(" ")
        tapped = len(line) > 1 and self._tapped(line[1]) and b"websocket" in head.lower()
        try:
            node.sendall(head)
        except OSError:
            client.close()
            node.close()
            return
        if tapped:
            with self.state.lock:
                self.state.sockets += 1
        threading.Thread(target=_pipe, args=(client, node), daemon=True).start()
        if tapped:
            self._down_tapped(node, client)
        else:
            _pipe(node, client)

    def _down_tapped(self, node: socket.socket, client: socket.socket) -> None:
        """Node to app. The HTTP answer passes as it is; after it, whole frames only, so an armed frame is written
        at a frame boundary."""
        node.settimeout(0.2)
        head = b""
        try:
            while b"\r\n\r\n" not in head:
                try:
                    chunk = node.recv(65536)
                except socket.timeout:
                    continue
                if not chunk:
                    return
                head += chunk
            answer, _, rest = head.partition(b"\r\n\r\n")
            client.sendall(answer + b"\r\n\r\n")
            if b" 101 " not in answer.split(b"\r\n", 1)[0] + b" ":
                client.sendall(rest)
                _pipe(node, client)
                return
            reader = FrameReader()
            pending = reader.feed(rest)
            while not self._stop:
                for f in pending:
                    client.sendall(f.raw)
                for body in self.state.take():
                    # Recorded before it is written, so whoever has read the frame finds it recorded; a frame that
                    # could not be written is taken back off the record.
                    with self.state.lock:
                        self.state.injected.append(json.loads(body))
                    try:
                        client.sendall(encode_frame(OP_TEXT, body))
                    except OSError:
                        with self.state.lock:
                            self.state.injected.pop()
                        raise
                try:
                    data = node.recv(65536)
                except socket.timeout:
                    pending = []
                    continue
                if not data:
                    return
                pending = reader.feed(data)
        except OSError:
            return
        finally:
            for s in (node, client):
                try:
                    s.close()
                except OSError:
                    pass

    def stop(self) -> None:
        self._stop = True
        try:
            self._srv.close()
        except OSError:
            pass


def _pipe(a: socket.socket, b: socket.socket) -> None:
    a.settimeout(None)
    try:
        while True:
            data = a.recv(65536)
            if not data:
                break
            b.sendall(data)
    except OSError:
        pass
    finally:
        for s in (a, b):
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
