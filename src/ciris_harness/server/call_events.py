"""What a node says about a call outside a request's answer: its event stream.

A call's text frames are read by `mesh.WebSocket` (and held open by `ext/call_split_scenarios.Sock`). What was
missing is the other thing an app listens to, and this module is that:

    EventStream   `GET /v1/calls/events` held open: every event by name, with its data and the second it came.
                  It is what an app listens to for a ring (`call_ringing`, `call_ring_ended {why}`) and for a call
                  that is live in a room it is not in (`call_live`, `call_over`). `GET /v1/calls/ringing` answers
                  "is it ringing now"; only the stream says how a ring ENDED.

Nothing here logs a session: an event keeps its name and data, and no URL is kept with its query.
"""
from __future__ import annotations

import json
import socket
import threading
import time
import urllib.request
from typing import Any, Callable, Dict, List, Optional, Tuple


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

