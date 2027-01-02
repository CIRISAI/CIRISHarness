"""One member of a call as a process of its own: sends a real clip and Opus track, records every frame received.

    python3 -m ciris_harness.server.av_member JOB.json

A process each, because one interpreter reading fifteen streams for every member would measure itself. The job names
the socket, the clip, the instant to start and stop (wall clock, one host) and where the record goes. Every payload
opens with `mediastream`'s header, so the receiver knows sender, number and send time, then the encoded bytes, whose
CRC the receiver checks against the clip it holds as well.
"""
from __future__ import annotations

import json
import os
import resource
import struct
import sys
import threading
import time
import zlib
from pathlib import Path
from typing import Any, Dict, List

from ciris_harness.server import av_clip
from ciris_harness.server import mediastream as ms


def _sender(sock: ms.MediaSocket, job: Dict[str, Any], clips: Dict[str, Any], rec: Dict[str, Any],
            stop: threading.Event) -> None:
    tag = bytes.fromhex(job["tag"])
    t0 = job["start_ns"] / 1e9 + job.get("phase_s", 0.0)
    plan = [(m, 1.0 / c["fps"]) for m, c in clips.items()]
    k = {m: 0 for m, _ in plan}
    while plan and not stop.is_set():
        media, iv = min(plan, key=lambda p: k[p[0]] * p[1])
        due = t0 + k[media] * iv
        if due * 1e9 >= job["stop_ns"]:
            return
        wait = due - time.time()
        if wait > 0 and stop.wait(wait):
            return
        i = k[media]
        k[media] += 1
        late = time.time() - due
        rec["late_ms"] = max(rec["late_ms"], late * 1000)
        c = clips[media]
        n = len(c["frames"])
        if late > 0.25:
            # An encoder that is a quarter of a second behind drops; the receiver must not count it as lost.
            rec["skipped"] += 1
            continue
        key = i % n in c["keys"]
        kind = ms.KIND_AUDIO if media == "audio" else (ms.KIND_KEY if key else ms.KIND_VIDEO)
        now = time.time_ns()
        body = ms.HDR.pack(ms.MAGIC, ms.VERSION, kind, tag, i, now) + c["frames"][i % n]
        try:
            b = sock.send(0x2, ms.outgoing(ms.CODEC_OPAQUE if media == "audio" else ms.CODEC_VIDEO, body))
        except (OSError, EOFError) as e:
            rec["ended"] = rec["ended"] or f"send: {e!r}"[:160]
            return
        rec["blocked_ms"] = max(rec["blocked_ms"], b * 1000)
        rec["sent"].append((media[0], i, now, len(body), int(key)))


def _receiver(sock: ms.MediaSocket, job: Dict[str, Any], clips: Dict[str, Any], rec: Dict[str, Any]) -> None:
    names = {bytes.fromhex(t): n for t, n in job["tags"].items()}
    crcs = {m: [zlib.crc32(f) for f in c["frames"]] for m, c in clips.items()}
    # A picture is checked against its sender's clip, which need not be this member's own (a teacher's, a student's).
    theirs: Dict[str, List[int]] = {}
    for who, profile in (job.get("video_of") or {}).items():
        theirs[who] = [zlib.crc32(f) for f in av_clip.load(Path(job["clips"]), profile)["frames"]]
    s, buf = sock.sock, bytearray(sock.buf)
    dump = open(job["dump"], "wb") if job.get("dump") else None
    got: Dict[str, List[Any]] = rec["got"]
    while True:
        at = 0
        while True:                       # every whole websocket frame in the buffer
            have = len(buf) - at
            if have < 2:
                break
            ln, h = buf[at + 1] & 0x7F, 2
            if ln == 126:
                if have < 4:
                    break
                ln, h = struct.unpack_from(">H", buf, at + 2)[0], 4
            elif ln == 127:
                if have < 10:
                    break
                ln, h = struct.unpack_from(">Q", buf, at + 2)[0], 10
            if have < h + ln:
                break
            op, data = buf[at] & 0x0F, bytes(buf[at + h:at + h + ln])
            at += h + ln
            t = time.time_ns()
            if op == 0x9:
                sock.send(0xA, data)
            elif op == 0x8:
                rec["ended"] = rec["ended"] or "close: " + data[2:].decode(errors="replace")
                return
            elif op == 0x1:
                try:
                    ev = json.loads(data)
                except ValueError:
                    continue
                rec["events"].append((t, ev))
            elif op == 0x2:
                f = ms.parse_incoming(data)
                p = ms.parse_payload(f["payload"]) if f else None
                who = names.get(p[1]) if p else None
                if f is None or p is None or who is None:
                    rec["foreign"] += 1
                    continue
                media = "audio" if p[0] == ms.KIND_AUDIO else "video"
                body = f["payload"][ms.HDR_LEN:]
                c = theirs.get(who) if media == "video" and "video_of" in job else crcs.get(media)
                if c and zlib.crc32(body) != c[p[2] % len(c)]:
                    rec["corrupt"] += 1
                got.setdefault(who, []).append((media[0], p[2], p[3], t, int(p[0] == ms.KIND_KEY)))
                if dump and media == "video" and who == job["dump_from"]:
                    dump.write(body)
        del buf[:at]
        try:
            chunk = s.recv(262144)
        except OSError:
            break
        if not chunk:
            rec["ended"] = rec["ended"] or "eof"
            break
        buf += chunk
    if dump:
        dump.close()


def main(path: str) -> int:
    job = json.loads(Path(path).read_text())
    folder = Path(job["clips"])
    clips = {}
    if job.get("video"):
        clips["video"] = av_clip.load(folder, job["video"])
    clips["audio"] = av_clip.load(folder, "audio")
    rec: Dict[str, Any] = {"name": job["name"], "sent": [], "got": {}, "events": [], "ended": None, "foreign": 0,
                           "corrupt": 0, "skipped": 0, "late_ms": 0.0, "blocked_ms": 0.0}
    sock = ms.MediaSocket(job["url"], job["room"], os.environ["AV_TOKEN"])
    stop = threading.Event()
    rx = threading.Thread(target=_receiver, args=(sock, job, clips, rec), daemon=True)
    rx.start()
    if job.get("send", True):
        _sender(sock, job, clips, rec, stop)
    time.sleep(max(0.0, job["stop_ns"] / 1e9 + 2.0 - time.time()))
    rec["closed_by_us_ns"] = time.time_ns()
    ended = rec["ended"]
    sock.close()
    rx.join(3)
    rec["ended"] = ended
    u = resource.getrusage(resource.RUSAGE_SELF)
    rec["cpu_s"] = round(u.ru_utime + u.ru_stime, 2)
    Path(job["out"]).write_text(json.dumps(rec))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
