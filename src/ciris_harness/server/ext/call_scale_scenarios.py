"""How large a video call can get: real video from every member, one cell after another on one mesh.

`call_scale` boots a room of the largest call asked for, linked by contact codes (every pair direct), then runs one
call per cell: `<people>:<profile>[:<senders>]`. Each member is a process of its own (`av_member.py`) sending an
H.264 clip and an Opus track. A cell reports what a viewer would see (frames that decode, late frames, freezes), what
the nodes' own counters say was dropped, and what each node cost in CPU (whole process and busiest thread).

    HARNESS_SCALE_CELLS   "2:720p,3:720p,4:720p" (cells, in order; default 2, 3 and 4 at 360p)
    HARNESS_SCALE_SECS    seconds measured per cell (15)
    HARNESS_SCALE_TOGETHER 1: everyone presses call in the same instant
    HARNESS_SCALE_SOURCE  a video file ffmpeg reads; the profiles are encoded from it
    HARNESS_SCALE_CLIPS   a folder of clips already encoded (default <work>/clips)
    HARNESS_SCALE_VIDEO_PEOPLE  what every member's join says of its app: video with up to so many people
                          (`video_people`; unset: nothing is said, and a node holds video to two)

    HARNESS_SCALE_UPLINK_KBIT   every node's datagrams leave through a line of this many kbit/s (Linux, root by
                          `sudo -n`: a cgroup, a packet mark and an htb class per node on `lo`). On one machine a
                          node's uplink has no end, so every sender sends to everybody itself; with a line this
                          narrow a sender must leave some members to be reached through others

Where the node answers `GET /v1/chat/{room}/call/numbers` (CIRISServer's refactor line), each node is asked once a
second while a cell is measured, and the cell's `numbers` say what the links and streams did: how many links a node
held, what it sent and received, what was lost, and which of the call's counters moved.

Every node runs on this machine, so a cell that runs out of CPU is this machine's limit: `host_cpu_pct` says so, and
`node_cpu_cores` is the figure that carries to a call with a machine for each person. Nothing here is judged against
a bar beyond the cell running: the numbers are the result.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ciris_harness.server import av_clip
from ciris_harness.server.ext.media_scenarios import admit, found_room
from ciris_harness.server.mesh import MeshError, Node, _strip_ansi
from ciris_harness.server.scenarios import Ctx

CELLS = os.environ.get("HARNESS_SCALE_CELLS", "2:360p,3:360p,4:360p")
SECS = float(os.environ.get("HARNESS_SCALE_SECS", "15"))
WARM_S = float(os.environ.get("HARNESS_SCALE_WARM", "4"))
#: 1: everyone presses call in the same instant. Otherwise each presses once their node lists the first one's call.
#: Join one at a time, each after everyone in the call is connected and this many seconds more (0: do not wait).
PACED = float(os.environ.get("HARNESS_SCALE_PACED") or 0)
QUEUE = os.environ.get("HARNESS_SCALE_QUEUE")
TOGETHER = os.environ.get("HARNESS_SCALE_TOGETHER") == "1"
#: What each member's join says its app does: video with up to so many people. 0: the join says nothing of it.
VIDEO_PEOPLE = int(os.environ.get("HARNESS_SCALE_VIDEO_PEOPLE") or 0)
#: Every node's datagrams leave through a line of this many kbit/s. 0: as the machine gives it.
UPLINK_KBIT = int(os.environ.get("HARNESS_SCALE_UPLINK_KBIT") or 0)
FREEZE_MS = 200.0
LATE_MS = 400.0          # the live budget here: a video frame later than this is of no use in a conversation
_TICK = os.sysconf("SC_CLK_TCK") if hasattr(os, "sysconf") else 100     # this module is imported everywhere


def cells_of(text: str) -> List[Tuple[int, str, int]]:
    out = []
    for c in text.split(","):
        p = c.strip().split(":")
        n = int(p[0])
        out.append((n, p[1], int(p[2]) if len(p) > 2 else n))
    return out


def _stat(path: str) -> Tuple[str, int]:
    raw = Path(path).read_text()
    name, rest = raw[raw.index("(") + 1:raw.rindex(")")], raw[raw.rindex(")") + 2:].split()
    return name, int(rest[11]) + int(rest[12])


def _cpu(pid: int) -> Dict[str, Any]:
    threads = {}
    for t in os.listdir(f"/proc/{pid}/task"):
        try:
            threads[t] = _stat(f"/proc/{pid}/task/{t}/stat")
        except (OSError, ValueError):
            pass
    rss = next((int(x.split()[1]) for x in Path(f"/proc/{pid}/status").read_text().splitlines()
                if x.startswith("VmRSS")), 0)
    return {"total": _stat(f"/proc/{pid}/stat")[1], "threads": threads, "rss_mb": rss // 1024}


def _host() -> Tuple[int, int]:
    v = [int(x) for x in Path("/proc/stat").read_text().splitlines()[0].split()[1:9]]
    return sum(v), v[3] + v[4]


def _metrics(n: Node) -> Dict[str, int]:
    st, m = n.api("GET", "/v1/federation/metrics", token=None)
    tot = ((m or {}).get("data") or {}).get("metrics_totals") or {} if st == 200 else {}
    return {k: v for k, v in tot.items() if isinstance(v, (int, float))}


def _pct(xs: List[float], p: float) -> Optional[float]:
    s = sorted(xs)
    return round(s[min(len(s) - 1, int(len(s) * p / 100))], 1) if s else None


def _forked(n: Node, since: int) -> bool:
    """The node's place in the call's key group forked since byte `since`, and it holds its sends."""
    with open(n.log_path, "rb") as f:
        f.seek(since)
        return b"StartsForked" in f.read()


def _field(n: Node, since: int) -> Dict[str, int]:
    """What the node's field log says moved during the calls since byte `since`: "call counters moved" lines."""
    out: Dict[str, int] = {}
    with open(n.log_path, "rb") as f:
        f.seek(since)
        text = _strip_ansi(f.read().decode(errors="replace"))
    for line in text.splitlines():
        if "call counters moved" in line:
            for k, v in re.findall(r"([a-z_:0-9]+)\+(\d+)", line):
                if k.startswith("call_") or re.search("av_|media|shed|full|congest|overflow|drop|pace", k):
                    out[k] = out.get(k, 0) + int(v)
        m = re.search(r"call target bitrate.*bps=(\d+)", line) or re.search(r"bps=(\d+).*call target bitrate", line)
        if m:
            out["target_bps_min"] = min(out.get("target_bps_min", 1 << 40), int(m.group(1)))
    return out


def view(sent: List[Any], got: List[Any], t0: int, t1: int, media: str) -> Dict[str, Any]:
    """One stream as its viewer saw it: `sent` and `got` rows are (media, number, sent ns, ...)."""
    want = [r for r in sent if r[0] == media and t0 <= r[2] < t1]
    have: Dict[int, float] = {}
    for m, seq, s_ns, r_ns, _ in got:
        if m == media:
            have.setdefault(seq, (r_ns - s_ns) / 1e6)
    lat = [have[r[1]] for r in want if r[1] in have]
    out = {"sent": len(want), "got": len(lat), "late": sum(1 for x in lat if x > LATE_MS), "p50": _pct(lat, 50),
           "p95": _pct(lat, 95), "p99": _pct(lat, 99), "lat": lat}
    if media == "v":
        # A frame decodes when its keyframe and every frame since arrived.
        ok, good, last, frozen, shown = False, 0, None, 0.0, []
        for r in (x for x in sent if x[0] == media and x[2] < t1):  # from the start: a GOP can open before t0
            here = r[1] in have
            ok = here if r[4] else (ok and here)
            if ok and r[2] >= t0:
                good += 1
                shown.append(r[2] / 1e6 + have[r[1]])
        for a in sorted(shown):
            if last is not None and a - last > FREEZE_MS:
                frozen += a - last
            last = a
        span = (t1 - t0) / 1e6
        if not shown:
            frozen = span
        else:
            frozen += max(0.0, min(shown) - t0 / 1e6 - FREEZE_MS) + max(0.0, t1 / 1e6 - max(shown) - FREEZE_MS)
        keys = [r for r in want if r[4]]
        out.update(decodable=good, frozen_ms=round(min(frozen, span)), keys=len(keys),
                   keys_got=sum(1 for r in keys if r[1] in have))
    return out


#: Press again for a member the call ended for before it was let in, and wait this long for everybody.
SETTLE_S = float(os.environ.get("HARNESS_SCALE_SETTLE") or 40)
AGAIN: List[str] = []


def _settled(nodes: List[Node], room: str, bound: float = 0.0, video: bool = False) -> float:
    """Seconds until every one of `nodes` says every other is connected (-1: not within `bound`)."""
    t, bound = time.monotonic(), bound or SETTLE_S
    while time.monotonic() - t < bound:
        views = [(n.api("GET", f"/v1/chat/{room}/call")[1] or {}).get("joined") or {} for n in nodes]
        people = [(v.get("in_call") or {}).get("people") or [] for v in views]
        for n, v in zip(nodes, views):
            if not v and SETTLE_S > 40:
                st, _ = n.api("POST", f"/v1/chat/{room}/call", join_body(video))
                AGAIN.append(f"{n.name}@{time.monotonic() - t:.0f}s:{st}")
        if all(sum(1 for p in ps if p.get("connected")) >= len(nodes) - 1 for ps in people):
            time.sleep(PACED)
            return round(time.monotonic() - t - PACED, 1)
        time.sleep(0.25)
    return -1.0


def uplink_commands(names_pids: List[Tuple[str, int]], kbit: int, dev: str = "lo") -> List[List[str]]:
    """What gives each node a line of `kbit` for its datagrams, in order. TCP is left alone: the members' own
    sockets to their nodes and this run's questions ride it. A datagram waits in its node's class and is dropped
    when 64 wait there, as on a narrow line's own queue."""
    out = [["mkdir", "-p", "/sys/fs/cgroup/ciris-scale"],
           ["tc", "qdisc", "replace", "dev", dev, "root", "handle", "1:", "htb", "default", "999"],
           ["tc", "class", "replace", "dev", dev, "parent", "1:", "classid", "1:999", "htb", "rate", "10gbit"]]
    for i, (name, pid) in enumerate(names_pids, 1):
        group = f"ciris-scale/{name}"
        out += [["mkdir", "-p", f"/sys/fs/cgroup/{group}"],
                ["sh", "-c", f"echo {int(pid)} > /sys/fs/cgroup/{group}/cgroup.procs"],
                ["iptables", "-t", "mangle", "-A", "OUTPUT", "-o", dev, "-p", "udp", "-m", "cgroup", "--path", group,
                 "-j", "MARK", "--set-mark", str(i)],
                ["tc", "class", "replace", "dev", dev, "parent", "1:", "classid", f"1:{i}", "htb",
                 "rate", f"{kbit}kbit", "ceil", f"{kbit}kbit"],
                ["tc", "qdisc", "replace", "dev", dev, "parent", f"1:{i}", "handle", f"{100 + i}:", "pfifo", "limit", "64"],
                ["tc", "filter", "replace", "dev", dev, "parent", "1:", "protocol", "ip", "prio", "1",
                 "handle", str(i), "fw", "flowid", f"1:{i}"]]
    return out


def cap_uplinks(nodes: List[Node], kbit: int) -> None:
    for cmd in uplink_commands([(n.name, n.proc.pid) for n in nodes], kbit):
        got = subprocess.run(["sudo", "-n", *cmd], capture_output=True, text=True)
        if got.returncode:
            raise MeshError(f"the uplink could not be narrowed: {' '.join(cmd)}: {got.stderr.strip()[:300]}")


def uplink_parse(text: str, count: int) -> Dict[str, Any]:
    """`tc -s class show`: what each node's class let through and dropped so far."""
    out: Dict[str, Any] = {}
    for m in re.finditer(r"class htb 1:(\d+) [^\n]*\n\s*Sent (\d+) bytes \d+ pkt \(dropped (\d+), overlimits (\d+)", text):
        if 1 <= int(m.group(1)) <= count:
            out[m.group(1)] = {"bytes": int(m.group(2)), "dropped": int(m.group(3)), "overlimits": int(m.group(4))}
    return out


def uplink_sent(count: int, dev: str = "lo") -> Dict[str, Any]:
    got = subprocess.run(["sudo", "-n", "tc", "-s", "class", "show", "dev", dev], capture_output=True, text=True)
    return uplink_parse(got.stdout, count)


def join_body(video: bool) -> Dict[str, Any]:
    return {"video": video, **({"video_people": VIDEO_PEOPLE} if VIDEO_PEOPLE else {})}


class Numbers:
    """Each node's `call/numbers`, once a second, on a thread of its own. A node that does not serve the route
    (404) is asked no more, and the cell then has no `numbers`."""

    def __init__(self, nodes: List[Node], room: str) -> None:
        self.nodes, self.room, self.rows = nodes, room, {n.name: [] for n in nodes}
        self.stop, self.absent = threading.Event(), False
        self.thread = threading.Thread(target=self._run, daemon=True)

    def _run(self) -> None:
        while not self.stop.is_set() and not self.absent:
            t = time.monotonic()
            for n in self.nodes:
                try:
                    st, got = n.api("GET", f"/v1/chat/{self.room}/call/numbers", timeout=5)
                except Exception:  # noqa: BLE001 - a sample lost is a sample lost
                    continue
                if st == 404:
                    self.absent = True
                    return
                if st == 200 and isinstance(got, dict):
                    self.rows[n.name].append((time.monotonic(), got))
            self.stop.wait(max(0.0, 1.0 - (time.monotonic() - t)))

    def start(self) -> "Numbers":
        self.thread.start()
        return self

    def end(self) -> Optional[Dict[str, Any]]:
        self.stop.set()
        self.thread.join(timeout=10)
        return None if self.absent else numbers_of(self.rows)


def _mid(xs: List[float]) -> Optional[float]:
    s = sorted(xs)
    return round(s[len(s) // 2], 1) if s else None


def numbers_of(rows: Dict[str, List[Tuple[float, Dict[str, Any]]]]) -> Dict[str, Any]:
    """What the nodes' own numbers say of one call: each node's first and last sample, and what lay between."""
    links, send, recv, jitter, rtt, queue, streams, paths = [], [], [], [], [], [], [], {}
    moved: Dict[str, float] = {}
    tree: Dict[str, int] = {}
    legs_moved = {k: 0 for k in ("datagrams_lost", "datagrams_replayed", "frames_lost", "chunks_skipped", "paused_ms",
                                 "media_congested", "media_in_shed")}
    stream_moved = {k: 0 for k in ("frames", "frames_incomplete", "late", "skipped", "duplicates", "keyframes_wanted")}
    egress = {"overflow": 0, "stale": 0}
    lost_per_1000, limited, sampled = 0.0, 0, 0
    for got in rows.values():
        if len(got) < 2:
            continue
        sampled += 1
        (ta, a), (tb, b) = got[0], got[-1]
        span = max(tb - ta, 1e-9)
        for _, x in got:
            legs = x.get("legs") or []
            links.append(len(legs))
            send.append(sum(leg.get("send_bps") or 0 for leg in legs) / 1000)
            recv.append(sum(leg.get("recv_bps") or 0 for leg in legs) / 1000)
            jitter += [leg["jitter_ms"] for leg in legs if leg.get("jitter_ms") is not None]
            rtt += [leg["rtt_ms"] for leg in legs if leg.get("rtt_ms") is not None]
            queue += [leg["queue_ms"] for leg in legs if leg.get("queue_ms") is not None]
            streams.append(len(x.get("streams") or []))
            line = x.get("line") or {}
            lost_per_1000 = max(lost_per_1000, float(line.get("lost_per_1000") or 0))
            limited += bool(line.get("limited"))
        for leg in b.get("legs") or []:
            paths[str(leg.get("path"))] = paths.get(str(leg.get("path")), 0) + 1
        for k in legs_moved:
            legs_moved[k] += (sum(leg.get(k) or 0 for leg in b.get("legs") or [])
                              - sum(leg.get(k) or 0 for leg in a.get("legs") or []))
        before = {x.get("stream"): x for x in a.get("streams") or []}
        for x in b.get("streams") or []:
            for k in stream_moved:
                stream_moved[k] += (x.get(k) or 0) - ((before.get(x.get("stream")) or {}).get(k) or 0)
        for k, v in (b.get("counters") or {}).items():
            d = v - (a.get("counters") or {}).get(k, 0)
            if d:
                moved[k] = moved.get(k, 0.0) + d / span
                if "alm_" in k or "relay_" in k:
                    tree[k] = tree.get(k, 0) + d
        for k in egress:
            egress[k] += sum((b.get("egress") or {}).get(k) or []) - sum((a.get("egress") or {}).get(k) or [])
    per = max(sampled, 1)
    return {"nodes_sampled": sampled,
            "links_per_node": {"mid": _mid(links), "least": min(links, default=None), "most": max(links, default=None)},
            "paths": paths, "streams_per_node": _mid(streams),
            "send_kbps_per_node": {"mid": _mid(send), "most": round(max(send, default=0), 1)},
            "recv_kbps_per_node": {"mid": _mid(recv), "most": round(max(recv, default=0), 1)},
            "jitter_ms": {"mid": _mid(jitter), "most": round(max(jitter, default=0), 1)},
            "rtt_ms": _mid(rtt), "queue_ms_most": round(max(queue, default=0), 1),
            "legs_moved": legs_moved, "streams_moved": stream_moved, "egress_moved": egress,
            "lost_per_1000_most": lost_per_1000, "limited_samples": limited, "tree_moved": dict(sorted(tree.items())),
            "counters_per_s_per_node": {k: round(v / per, 1) for k, v in sorted(moved.items())}}


def run_cell(ctx: Ctx, room: str, nodes: List[Node], profile: str, senders: int, clips: Path,
             label: str) -> Dict[str, Any]:
    video = profile != "audio"
    row: Dict[str, Any] = {"people": len(nodes), "profile": profile, "senders": senders}
    work = ctx.mesh.work / "scale" / label
    work.mkdir(parents=True, exist_ok=True)
    joins, ids = [], set()
    AGAIN.clear()
    marks = [n.log_path.stat().st_size for n in nodes]
    try:
        heard: List[Optional[float]] = []

        def press(n: Node) -> Tuple[int, Any, float]:
            t = time.monotonic()
            st, j = n.api("POST", f"/v1/chat/{room}/call", join_body(video))
            return st, j, round(time.monotonic() - t, 2)

        if TOGETHER:
            with ThreadPoolExecutor(len(nodes)) as pool:
                answers = list(pool.map(press, nodes))
        else:
            answers = [press(nodes[0])]
            first = str((answers[0][1] or {}).get("call_id"))
            for i, n in enumerate(nodes[1:], 1):
                if PACED and i > 1:
                    row.setdefault("settled_s", []).append(_settled(nodes[:i], room, video=video))
                t = time.monotonic()
                while first not in json.dumps(n.api("GET", f"/v1/chat/{room}/call")[1]) and time.monotonic() - t < 20:
                    time.sleep(0.1)
                heard.append(round(time.monotonic() - t, 1))
                answers.append(press(n))
        for n, (st, j, secs) in zip(nodes, answers):
            joins.append(secs)
            if st != 200:
                row["error"] = f"{n.name}: join {st}: {str(j)[:200]}"
                return row
            ids.add(j.get("call_id"))
        row["heard_of_call_s"] = heard
        row.update(join_s=joins, calls_at_join=len(ids))
        tags = {n.name: (n.name.encode() + b"\0" * 8)[:8].hex() for n in nodes}
        if PACED:
            row.setdefault("settled_s", []).append(_settled(nodes, room, video=video))
        row["pressed_again"] = list(AGAIN)
        start = time.time_ns() + int(4e9)
        stop_ns = start + int((WARM_S + SECS) * 1e9)
        procs = []
        for i, n in enumerate(nodes):
            job = {"url": n.url, "room": room, "name": n.name, "tag": tags[n.name],
                   "tags": {v: k for k, v in tags.items()}, "clips": str(clips), "video": profile if video else None,
                   "start_ns": start, "stop_ns": stop_ns, "phase_s": i * 0.137, "send": i < senders,
                   "out": str(work / f"{n.name}.json")}
            if video and i == len(nodes) - 1:
                job.update(dump=str(work / "seen.h264"), dump_from=nodes[0].name)
            (work / f"{n.name}.job").write_text(json.dumps(job))
            procs.append(subprocess.Popen([sys.executable, "-m", "ciris_harness.server.av_member",
                                           str(work / f"{n.name}.job")], env={**os.environ, "AV_TOKEN": n.token},
                                          stderr=open(work / f"{n.name}.err", "wb")))
        t0, t1 = start + int(WARM_S * 1e9), stop_ns
        time.sleep(max(0.0, t0 / 1e9 - time.time()))
        m0, c0, h0, w0 = [_metrics(n) for n in nodes], [_cpu(n.proc.pid) for n in nodes], _host(), time.monotonic()
        numbers = Numbers(nodes, room).start()
        u0 = uplink_sent(len(ctx.mesh.people)) if UPLINK_KBIT else {}
        time.sleep(max(0.0, t1 / 1e9 - time.time()))
        c1, h1, w1 = [_cpu(n.proc.pid) for n in nodes], _host(), time.monotonic()
        row["numbers"] = numbers.end()
        if UPLINK_KBIT:
            u1, secs = uplink_sent(len(ctx.mesh.people)), max(w1 - w0, 1e-9)
            sent = [round((u1[k]["bytes"] - u0.get(k, {}).get("bytes", 0)) * 8 / 1000 / secs) for k in u1]
            row["uplink"] = {"kbit": UPLINK_KBIT, "sent_kbps_each": sorted(sent, reverse=True)[:len(nodes)],
                             "dropped": sum(u1[k]["dropped"] - u0.get(k, {}).get("dropped", 0) for k in u1)}
        m1 = [_metrics(n) for n in nodes]
        states = [n.api("GET", f"/v1/chat/{room}/call")[1] for n in nodes]
        for p in procs:
            try:
                p.wait(timeout=30)
            except subprocess.TimeoutExpired:
                p.kill()
        recs = {}
        for n in nodes:
            f = work / f"{n.name}.json"
            if not f.exists():
                row["error"] = f"{n.name}'s client died: {(work / f'{n.name}.err').read_text()[-300:]}"
                return row
            recs[n.name] = json.loads(f.read_text())
    finally:
        for n in nodes:
            n.api("DELETE", f"/v1/chat/{room}/call")
    span = w1 - w0
    firsts = [min((g[3] for g in recs[rx.name]["got"].get(tx.name, [])), default=None)
              for rx in nodes for tx in nodes[:senders] if rx is not tx]
    row["all_flowing_s"] = None if None in firsts else round((max(firsts) - start) / 1e9, 1)
    # -- media, every stream --
    for media, name in (("v", "video"), ("a", "audio")):
        if media == "v" and not video:
            continue
        vs = {(rx.name, tx.name): view(recs[tx.name]["sent"], recs[rx.name]["got"].get(tx.name, []), t0, t1, media)
              for rx in nodes for tx in nodes[:senders] if rx is not tx}
        sent = sum(v["sent"] for v in vs.values()) or 1
        lat = [x for v in vs.values() for x in v["lat"]]
        o = {"streams": len(vs), "arrived_pct": round(100 * sum(v["got"] for v in vs.values()) / sent, 1),
             "late_pct": round(100 * sum(v["late"] for v in vs.values()) / sent, 1),
             "p50_ms": _pct(lat, 50), "p95_ms": _pct(lat, 95), "p99_ms": _pct(lat, 99),
             "silent_streams": sum(1 for v in vs.values() if not v["got"])}
        if media == "v":
            dec = [100 * v["decodable"] / v["sent"] for v in vs.values() if v["sent"]]
            o.update(decodable_pct=round(100 * sum(v["decodable"] for v in vs.values()) / sent, 1),
                     worst_stream_decodable_pct=round(min(dec, default=0), 1),
                     frozen_pct=round(100 * sum(v["frozen_ms"] for v in vs.values()) / (len(vs) * (t1 - t0) / 1e6), 1),
                     keyframes_arrived_pct=round(100 * sum(v["keys_got"] for v in vs.values())
                                                 / (sum(v["keys"] for v in vs.values()) or 1), 1))
        row[name] = o
    # -- cost --
    cores = [round((b["total"] - a["total"]) / _TICK / span, 2) for a, b in zip(c0, c1)]
    busiest: Dict[str, float] = {}
    for a, b in zip(c0, c1):
        for t, (name, v) in b["threads"].items():
            if t in a["threads"]:
                busiest[name] = max(busiest.get(name, 0.0), round((v - a["threads"][t][1]) / _TICK / span, 2))
    row.update(node_cpu_cores={"mean": round(sum(cores) / len(cores), 2), "max": max(cores)},
               busiest_threads=dict(sorted(busiest.items(), key=lambda kv: -kv[1])[:4]),
               rss_mb=max(x["rss_mb"] for x in c1),
               host_cpu_pct=round(100 * (1 - (h1[1] - h0[1]) / max(1, h1[0] - h0[0])), 1),
               clients={"cpu_cores": round(sum(r["cpu_s"] for r in recs.values()) / (WARM_S + SECS), 2),
                        "max_late_ms": round(max(r["late_ms"] for r in recs.values()), 1),
                        "max_blocked_ms": round(max(r["blocked_ms"] for r in recs.values()), 1),
                        "skipped": sum(r["skipped"] for r in recs.values()),
                        "corrupt": sum(r["corrupt"] for r in recs.values()),
                        "foreign": sum(r["foreign"] for r in recs.values())},
               ended={k: r["ended"] for k, r in recs.items() if r["ended"]})
    d: Dict[str, int] = {}
    for a, b in zip(m0, m1):
        for k, v in b.items():
            if v - a.get(k, 0):
                d[k] = round(d.get(k, 0) + v - a.get(k, 0), 2)
    row["counters"] = d
    field: Dict[str, int] = {}
    for n, at in zip(nodes, marks):
        for k, v in _field(n, at).items():
            field[k] = min(field.get(k, v), v) if k == "target_bps_min" else field.get(k, 0) + v
    row["field"] = field
    ev: Dict[str, int] = {}
    for r in recs.values():
        for _, e in r["events"]:
            k = f"{e.get('type')}" + (f":{e['reason']}" if e.get("reason") else "") + (
                f":{str(e['detail'])[:60]}" if e.get("detail") else "")
            ev[k] = ev.get(k, 0) + 1
    row["events"] = ev
    row["forked_nodes"] = sum(1 for n, at in zip(nodes, marks) if _forked(n, at))
    row["in_call_view"] = str(states[0])[:400]
    seen = work / "seen.h264"
    if video and seen.exists() and not profile.startswith("key"):
        got = subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-select_streams", "v:0", "-show_entries",
                              "stream=nb_read_frames", "-of", "csv=p=0", str(seen)], capture_output=True, text=True)
        row["decoder"] = {"frames_decoded": got.stdout.strip(), "error_lines": len(got.stderr.splitlines())}
        seen.unlink()
    for n in nodes:
        (work / f"{n.name}.json").unlink()
    return row


def stage_scale_codes(ctx: Ctx) -> None:
    """The founder and each person exchange contact codes: a star. Every pair (`codes`) is 240 adds at 16 people,
    and an add took over 60 s there; a room needs only its founder to know each person."""
    people = [n for n in ctx.mesh.people if n.token]
    codes = {}
    for n in people:
        n.node_code()
        n.api("POST", "/v1/federation/announce", {})
        codes[n.name] = (n.api("GET", "/v1/self/contact-code")[1] or {}).get("code")
    hub, secs = people[0], []
    for n in people[1:]:
        t = time.monotonic()
        for a, b in ((hub, n), (n, hub)):
            for _ in range(3):
                st, body = a.api("POST", "/v1/contacts", {"key_id": codes[b.name]})
                if st in (200, 201) and (body or {}).get("device_rows_addressed"):
                    break
                time.sleep(2)
            else:
                ctx.step.fail(f"scale:add_NOT:{a.name}+{b.name}", "the add must address this person's device rows",
                              [a, b], r"contact|dial", status=st, body=str(body)[:300])
                raise MeshError(f"{a.name} could not add {b.name}: {st}")
        secs.append(round(time.monotonic() - t, 1))
    ctx.step("scale:codes", proves="the founder and each person added each other by code", secs_each=secs)
    print("SETUP " + json.dumps({"codes_secs_each": secs}), flush=True)


def stage_scale_room(ctx: Ctx) -> None:
    """A private room of everyone, founded by the first."""
    people = [n for n in ctx.mesh.people if n.token][:int(os.environ.get("HARNESS_SCALE_ROOM") or 99)]
    t0 = time.monotonic()
    ctx.values["scale_room"] = found_room(ctx, "scale", people)
    ctx.values["scale_seated"] = people
    print("SETUP " + json.dumps({"room_people": len(people), "room_secs": round(time.monotonic() - t0, 1)}), flush=True)
    ctx.step("scale:room", proves="a room of every person", people=len(people), secs=round(time.monotonic() - t0, 1))


def table(rows: List[Dict[str, Any]]) -> str:
    out = ["| people | senders | profile | arrived | keyframes | decodable (worst) | frozen | late | p50/p95 ms | "
           "audio arrived | cores/node | busiest thread | host CPU | RSS MB |", "|" + "---|" * 14]
    for r in rows:
        if r.get("error"):
            out.append(f"| {r['people']} | {r['senders']} | {r['profile']} | {r['error'][:120]} |" + " |" * 10)
            continue
        v, a = r.get("video") or {}, r["audio"]
        b = next(iter(r["busiest_threads"].items()), ("-", 0))
        g = lambda k: v.get(k, "-")  # noqa: E731
        m = v or a
        out.append(f"| {r['people']} | {r['senders']} | {r['profile']} | {g('arrived_pct')} | "
                   f"{g('keyframes_arrived_pct')} | {g('decodable_pct')} ({g('worst_stream_decodable_pct')}) | "
                   f"{g('frozen_pct')} | {m['late_pct']} | {m['p50_ms']}/{m['p95_ms']} | {a['arrived_pct']} | "
                   f"{r['node_cpu_cores']['mean']} | {b[0]} {b[1]} | {r['host_cpu_pct']} | {r['rss_mb']} |")
    return "\n".join(out)


def _queue(ctx: Ctx, room: str) -> None:
    """Cells from a file that is read as it grows, on one standing room: `cell 4:360p k=v ...` (a module setting by
    name: SECS, WARM_S, PACED, TOGETHER), `binary PATH`, `grow N`, `end`."""
    everyone, seated = [n for n in ctx.mesh.people if n.token], list(ctx.values["scale_seated"])
    clips, at, i = Path(os.environ["HARNESS_SCALE_CLIPS"]), 0, 0
    while True:
        lines = Path(QUEUE).read_text().splitlines() if Path(QUEUE).exists() else []
        if at >= len(lines):
            time.sleep(1)
            continue
        verb, *rest = lines[at].split() or ["#"]
        at += 1
        if verb == "end":
            return
        try:
            if verb == "grow":
                for n in everyone[len(seated):int(rest[0])]:
                    secs = admit(ctx, "scale", room, seated[0], n, seated)
                    seated.append(n)
                    print("SETUP " + json.dumps({"room_people": len(seated), "admit_secs": secs}), flush=True)
            elif verb == "binary":
                for n in everyone:
                    n.stop()
                    n.binary = Path(rest[0])
                with ThreadPoolExecutor(4) as pool:
                    list(pool.map(lambda n: (n.start(), n.login()), everyone))
                time.sleep(20)
                print("SETUP " + json.dumps({"binary": rest[0]}), flush=True)
            elif verb == "cell":
                was = dict(globals())
                for kv in rest[1:]:
                    k, v = kv.split("=")
                    globals()[k] = float(v)
                try:
                    (k, profile, senders), = cells_of(rest[0])
                    row = run_cell(ctx, room, seated[:k], profile, senders, clips, f"q{i:03d}")
                finally:
                    globals().update({x: was[x] for x in ("SECS", "WARM_S", "PACED", "TOGETHER", "SETTLE_S")})
                i += 1
                print("SCALE " + json.dumps({**row, "note": " ".join(rest[1:])}), flush=True)
                time.sleep(4)
        except Exception as e:  # noqa: BLE001 - the queue goes on
            print("QUEUE_ERROR " + json.dumps({"line": lines[at - 1], "error": repr(e)[:600]}), flush=True)
        print(f"DONE {lines[at - 1]}", flush=True)


def stage_call_scale(ctx: Ctx) -> None:
    room = ctx.values["scale_room"]
    if not Path("/proc/self/stat").exists():
        raise MeshError("call_scale reads what a call costs from /proc, so it runs on Linux only")
    if QUEUE:
        return _queue(ctx, room)
    cells = cells_of(CELLS)
    clips = Path(os.environ.get("HARNESS_SCALE_CLIPS") or ctx.mesh.work / "clips")
    names = sorted({p for _, p, _ in cells} & set(av_clip.PROFILES))
    if names or not (clips / "audio.json").exists():
        src = os.environ.get("HARNESS_SCALE_SOURCE")
        if not src and any(not (clips / f"{n}.json").exists() for n in names):
            raise MeshError("call_scale needs HARNESS_SCALE_SOURCE, a video file to encode, or HARNESS_SCALE_CLIPS")
        av_clip.make(Path(src or "/nonexistent"), clips, names)
    people = [n for n in ctx.mesh.people if n.token]
    if UPLINK_KBIT:
        cap_uplinks(people, UPLINK_KBIT)
        print("SETUP " + json.dumps({"uplink_kbit_each": UPLINK_KBIT, "nodes": len(people)}), flush=True)
    rows: List[Dict[str, Any]] = []
    idle = float(os.environ.get("HARNESS_SCALE_IDLE", "0"))
    for i, (k, profile, senders) in enumerate(cells):
        if i:
            time.sleep(5)
        if idle:  # what the same nodes cost with no call
            a, w = [_cpu(n.proc.pid)["total"] for n in people], time.monotonic()
            time.sleep(idle)
            b, w = [_cpu(n.proc.pid)["total"] for n in people], time.monotonic() - w
            print("IDLE " + json.dumps({"before_cell": i, "nodes": len(people),
                                        "cores": [round((y - x) / _TICK / w, 2) for x, y in zip(a, b)]}), flush=True)
        row = run_cell(ctx, room, people[:k], profile, senders, clips, f"{i:02d}-{k}-{profile}-{senders}")
        rows.append(row)
        ctx.step("scale:cell", proves="one call: what its viewers saw and what it cost", **row)
        print("SCALE " + json.dumps(row), flush=True)
        dead = [n.name for n in people if n.proc is None or n.proc.poll() is not None]
        if dead:
            ctx.step.fail("scale:node_died", "a node's process ended during a call", people, r"panic|abort|killed",
                          died=dead)
            break
        if row.get("error"):
            ctx.step.fail("scale:cell_NOT", "the call could not be held", people[:k], r"call|leg|refus",
                          error=row["error"])
    ctx.values["scale"] = rows
    print(table(rows), flush=True)


def _need() -> int:
    if os.environ.get("HARNESS_SCALE_NODES"):
        return int(os.environ["HARNESS_SCALE_NODES"])
    return max(n for n, _, _ in cells_of(CELLS))


STAGES = {"scale_codes": stage_scale_codes, "scale_room": stage_scale_room, "call_scale": stage_call_scale}
SCENARIOS = {"call_scale": ("scale-codes-only", ["boot", "claim", "scale_codes", "scale_room", "call_scale"])}
PLANS = {"scale_codes": "the founder and each person exchange contact codes",
         "scale_room": "a private room of everyone",
         "call_scale": "one video call per cell, every member sending a real clip: what viewers saw, what it cost"}
TOPOLOGIES = {"scale-codes-only": {"nodes": [{"id": f"p{i:02d}"} for i in range(_need())]}}
