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

    HARNESS_SCALE_MOST    the most people a call holds (16): `call_classroom` and `call_livestream` stop their
                          ladders there
    HARNESS_SCALE_UPLINK_KBIT   what every node sends to other nodes leaves through a line of this many kbit/s
                          (Linux, root by `sudo -n`: a cgroup, a packet mark and an htb class per node on `lo`; the
                          nodes are started again inside their cgroups). On one machine a node's uplink has no end,
                          so every sender sends to everybody itself; with a line this narrow a sender must leave
                          some members to be reached through others. `first:1500` narrows the first node alone
                          (the teacher, the phone), `first:1500,rest:20000` both
    HARNESS_SCALE_CODES   "all": every pair exchanges contact codes and has a link of its own. Otherwise a star:
                          what two people who are not the founder send each other crosses the founder's node

Where the node answers `GET /v1/chat/{room}/call/numbers` (CIRISServer's refactor line), each node is asked once a
second while a cell is measured, and the cell's `numbers` say what the links and streams did: how many links a node
held, what it sent and received, what was lost, and which of the call's counters moved.

A cell can also be one of two shapes, each with a target it is measured against:

    class:<students>[:<teacher's profile>[:<students' profile>]]   (CLASS_TARGET students, 360p and thumb)
        a teacher and a class. Everybody sends; what counts is that the teacher sees every student and every
        student sees the teacher, so each student asks the others for their sound alone.
    live:<viewers>[:<profile>]                                     (LIVE_TARGET viewers, 360p)
        one phone films, one ordinary member is in the room beside it, and the viewers watch. The phone and the
        viewers relay for nobody (`relay: false`, as a phone's app joins); the member beside them joins as any
        desktop does, and is the only one who can pass the phone's picture on.

`call_classroom` and `call_livestream` run a ladder of their shape up to the target or to HARNESS_SCALE_MOST people
(16: what a call holds today), whichever is less, and say how far that is from the target.

Every node runs on this machine, so a cell that runs out of CPU is this machine's limit: `host_cpu_pct` says so, and
`node_cpu_cores` is the figure that carries to a call with a machine for each person. Nothing here is judged against
a bar beyond the cell running: the numbers are the result.
"""
from __future__ import annotations

import json
import os
import platform
import re
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ciris_harness.server import av_clip, mesh_report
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
#: "all": every pair exchanges contact codes, so every two nodes have a link of their own. Otherwise a star: the
#: founder and each person, and what two others send each other crosses the founder's node.
CODES = os.environ.get("HARNESS_SCALE_CODES", "")
#: What a node sends to other nodes leaves through a line of so many kbit/s: "600" (every node), "first:1500" (the
#: first node alone), "first:1500,rest:20000". Empty: as the machine gives it.
UPLINK = os.environ.get("HARNESS_SCALE_UPLINK_KBIT", "")
#: The most people a call holds today (CIRISEdge's MAX_ATTENDEES): the shapes' ladders stop there.
MOST = int(os.environ.get("HARNESS_SCALE_MOST") or 16)
#: The design targets (the owner, 2027-01-01; CIRISEdge has the same): a teacher sees fifty students, and a hundred
#: people watch one phone through one ordinary member of the room.
CLASS_TARGET, LIVE_TARGET = 50, 100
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


@dataclass
class Plan:
    """One call: who sends what, who relays, who looks at whom, and which streams the call is about."""
    cell: str
    people: int
    #: per member: a profile, "audio" (sound alone) or None (sends nothing)
    send: List[Optional[str]]
    #: per member: what its join says of relaying. None: nothing, which is what a desktop's app says.
    relay: List[Optional[bool]]
    #: (viewer, sender) the call is about. Empty: every pair.
    wanted: List[Tuple[int, int]] = field(default_factory=list)
    #: (viewer, member): the viewer asks this member for sound alone
    sound_only: List[Tuple[int, int]] = field(default_factory=list)
    roles: List[str] = field(default_factory=list)
    shape: str = ""
    target: int = 0
    #: how many the shape counts toward its target (students, viewers)
    counted: int = 0

    @property
    def video(self) -> bool:
        return any(x and x != "audio" for x in self.send)

    @property
    def profiles(self) -> List[str]:
        return sorted({x for x in self.send if x and x != "audio"})

    @property
    def senders(self) -> List[int]:
        return [i for i, x in enumerate(self.send) if x]


def plain(people: int, profile: str, senders: int, cell: str = "") -> Plan:
    return Plan(cell or f"{people}:{profile}:{senders}", people,
                [profile if i < senders else None for i in range(people)], [None] * people)


def classroom(students: int, teacher: str = "360p", student: str = "thumb") -> Plan:
    n = students + 1
    return Plan(f"class:{students}:{teacher}:{student}", n, [teacher] + [student] * students, [None] * n,
                wanted=[(0, i) for i in range(1, n)] + [(i, 0) for i in range(1, n)],
                sound_only=[(i, j) for i in range(1, n) for j in range(1, n) if i != j],
                roles=["teacher"] + ["student"] * students, shape="class", target=CLASS_TARGET, counted=students)


def livestream(viewers: int, profile: str = "360p") -> Plan:
    n = viewers + 2
    return Plan(f"live:{viewers}:{profile}", n, [profile] + [None] * (n - 1), [False, None] + [False] * viewers,
                wanted=[(i, 0) for i in range(2, n)], roles=["phone", "router"] + ["viewer"] * viewers,
                shape="live", target=LIVE_TARGET, counted=viewers)


def plans_of(text: str) -> List[Plan]:
    out = []
    for c in text.split(","):
        p = c.strip().split(":")
        if p[0] == "class":
            out.append(classroom(int(p[1]), *p[2:4]))
        elif p[0] == "live":
            out.append(livestream(int(p[1]), *p[2:3]))
        else:
            (n, profile, senders), = cells_of(c)
            out.append(plain(n, profile, senders, c.strip()))
    return out


def ladder(shape: str, most: int) -> str:
    """The cells of a shape's own scenario: up its steps to the target, or to what a call of `most` people holds."""
    steps, over, target = ((3, 7, 15, 24, 50), 1, CLASS_TARGET) if shape == "class" else ((2, 6, 14, 30, 100), 2, LIVE_TARGET)
    top = min(target, most - over)
    return ",".join(f"{shape}:{k}" for k in sorted({k for k in steps if k <= top} | {top}))


def uplinks_of(text: str, count: int) -> List[int]:
    """kbit/s for each of `count` nodes, 0 for a node whose line is left as it is."""
    if not text.strip():
        return [0] * count
    if text.strip().isdigit():
        return [int(text)] * count
    said = dict(x.strip().split(":") for x in text.split(","))
    if set(said) - {"first", "rest"}:
        raise MeshError(f"HARNESS_SCALE_UPLINK_KBIT is a number, or first:<kbit> and rest:<kbit>, not {text!r}")
    return [int(said.get("first", 0))] + [int(said.get("rest", 0))] * (count - 1)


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


def cpu_seconds(pid: int) -> Optional[float]:
    """The CPU time a process has used, in seconds, on Linux, macOS and Windows; None where it cannot be read."""
    try:
        if Path(f"/proc/{pid}/stat").exists():
            return _stat(f"/proc/{pid}/stat")[1] / _TICK
        if os.name == "nt":
            return _windows_cpu_seconds(pid)
        got = subprocess.run(["ps", "-o", "time=", "-p", str(pid)], capture_output=True, text=True, timeout=10)
        return clock_seconds(got.stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def _windows_cpu_seconds(pid: int) -> Optional[float]:
    """The process and everything it started: a server installed from the package index is a launcher that starts
    Python, and the launcher itself uses nothing."""
    import ctypes  # noqa: PLC0415
    from ctypes import wintypes  # noqa: PLC0415

    class Entry(ctypes.Structure):
        _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                    ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wintypes.DWORD),
                    ("cntThreads", wintypes.DWORD), ("th32ParentProcessID", wintypes.DWORD),
                    ("pcPriClassBase", wintypes.LONG), ("dwFlags", wintypes.DWORD), ("szExeFile", wintypes.WCHAR * 260)]

    k = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
    k.OpenProcess.restype = wintypes.HANDLE
    k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    k.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
    k.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    k.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    k.Process32FirstW.argtypes = k.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(Entry)]
    children: Dict[int, List[int]] = {}
    snap = k.CreateToolhelp32Snapshot(0x2, 0)                      # TH32CS_SNAPPROCESS
    if snap and snap != wintypes.HANDLE(-1).value:
        try:
            e = Entry()
            e.dwSize = ctypes.sizeof(Entry)
            more = k.Process32FirstW(snap, ctypes.byref(e))
            while more:
                children.setdefault(int(e.th32ParentProcessID), []).append(int(e.th32ProcessID))
                more = k.Process32NextW(snap, ctypes.byref(e))
        finally:
            k.CloseHandle(snap)
    tree, todo = [], [pid]
    while todo and len(tree) < 64:
        one = todo.pop()
        if one not in tree:
            tree.append(one)
            todo += children.get(one, [])
    total, read = 0.0, False
    for one in tree:
        h = k.OpenProcess(0x1000, False, one)                      # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            continue
        try:
            t = [wintypes.FILETIME() for _ in range(4)]
            if k.GetProcessTimes(h, *[ctypes.byref(x) for x in t]):
                total += sum((x.dwHighDateTime << 32) + x.dwLowDateTime for x in t[2:]) / 1e7
                read = True
        finally:
            k.CloseHandle(h)
    return total if read else None


def clock_seconds(text: str) -> Optional[float]:
    """`ps -o time=`: [[dd-]hh:]mm:ss[.cc] as seconds."""
    text = text.strip()
    if not text:
        return None
    days, _, rest = text.rpartition("-")
    secs = 0.0
    for part in rest.split(":"):
        secs = secs * 60 + float(part)
    return secs + 86400 * int(days or 0)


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


def _settled(nodes: List[Node], room: str, bound: float = 0.0, video: bool = False,
             relay: Optional[List[Optional[bool]]] = None) -> float:
    """Seconds until every one of `nodes` says every other is connected (-1: not within `bound`)."""
    t, bound = time.monotonic(), bound or SETTLE_S
    while time.monotonic() - t < bound:
        views = [(n.api("GET", f"/v1/chat/{room}/call")[1] or {}).get("joined") or {} for n in nodes]
        people = [(v.get("in_call") or {}).get("people") or [] for v in views]
        for i, (n, v) in enumerate(zip(nodes, views)):
            if not v and SETTLE_S > 40:
                st, _ = n.api("POST", f"/v1/chat/{room}/call", join_body(video, relay[i] if relay else None))
                AGAIN.append(f"{n.name}@{time.monotonic() - t:.0f}s:{st}")
        if all(sum(1 for p in ps if p.get("connected")) >= len(nodes) - 1 for ps in people):
            time.sleep(PACED)
            return round(time.monotonic() - t - PACED, 1)
        time.sleep(0.25)
    return -1.0


UPLINK_ROOT = "ciris-scale"
#: The nodes that have a line, in the order of their classes.
NARROWED: List[str] = []


def uplink_commands(nodes: List[Tuple[str, int, int]], dev: str = "lo") -> List[List[str]]:
    """What gives each node (name, its API port, kbit/s) a line for what it sends to other nodes, in order: a
    cgroup, a mark on the packets of sockets made in it, and an htb class for the mark. What a node answers on its
    own API port is left alone: the members' sockets and this run's questions ride that."""
    out = [["mkdir", "-p", f"/sys/fs/cgroup/{UPLINK_ROOT}"],
           ["tc", "qdisc", "replace", "dev", dev, "root", "handle", "1:", "htb", "default", "999"],
           ["tc", "class", "replace", "dev", dev, "parent", "1:", "classid", "1:999", "htb", "rate", "10gbit"]]
    for i, (name, api, kbit) in enumerate(nodes, 1):
        if not kbit:
            continue
        group = f"{UPLINK_ROOT}/{name}"
        mine = ["iptables", "-t", "mangle", "-A", "OUTPUT", "-o", dev, "-m", "cgroup", "--path", group]
        out += [["mkdir", "-p", f"/sys/fs/cgroup/{group}"],
                [*mine, "-p", "tcp", "--sport", str(int(api)), "-j", "RETURN"],
                [*mine, "-j", "MARK", "--set-mark", str(i)],
                ["tc", "class", "replace", "dev", dev, "parent", "1:", "classid", f"1:{i}", "htb",
                 "rate", f"{kbit}kbit", "ceil", f"{kbit}kbit"],
                ["tc", "qdisc", "replace", "dev", dev, "parent", f"1:{i}", "handle", f"{100 + i}:", "pfifo", "limit", "64"],
                ["tc", "filter", "replace", "dev", dev, "parent", "1:", "protocol", "ip", "prio", "1",
                 "handle", str(i), "fw", "flowid", f"1:{i}"]]
    return out


def uplink_wrap(name: str) -> List[str]:
    """A node is started under this: the shell puts itself into the node's cgroup and becomes the node. A socket
    belongs to the cgroup its process was in when it was made, so a node moved after its start would be missed."""
    return ["sh", "-c", f'echo $$ | sudo -n tee /sys/fs/cgroup/{UPLINK_ROOT}/{name}/cgroup.procs > /dev/null && exec "$@"',
            "sh"]


def cap_uplinks(nodes: List[Node], kbits: List[int]) -> None:
    """Every node that gets a line is started again, inside a cgroup whose packets leave through it."""
    nodes = [n for n, k in zip(nodes, kbits) if k]
    for cmd in uplink_commands([(n.name, n.port + 1, k) for n, k in zip(nodes, [k for k in kbits if k])]):
        got = subprocess.run(["sudo", "-n", *cmd], capture_output=True, text=True)
        if got.returncode:
            raise MeshError(f"the uplink could not be narrowed: {' '.join(cmd)}: {got.stderr.strip()[:300]}")
    for n in nodes:
        n.stop()
        n.wrap = uplink_wrap(n.name)
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(lambda n: (n.start(), n.login()), nodes))
    time.sleep(20)
    NARROWED[:] = [n.name for n in nodes]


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


def not_let_in(said: str) -> bool:
    """A member's client that ended because its node is in no call (`call.not_joined` on the media socket)."""
    return "call.not_joined" in said


def join_body(video: bool, relay: Optional[bool] = None) -> Dict[str, Any]:
    return {"video": video, **({"video_people": VIDEO_PEOPLE} if VIDEO_PEOPLE else {}),
            **({} if relay is None else {"relay": relay})}


def by_node_of(rows: Dict[str, List[Any]]) -> Dict[str, Dict[str, float]]:
    """Each node's own middle sample: its links, what it sent and received, and how many links it fed (a link
    it sent over 20 kbit/s on: more than a call's control messages)."""
    out = {}
    for name, got in rows.items():
        legs = [x.get("legs") or [] for _, x in got]
        if legs:
            out[name] = {"links": _mid([float(len(ls)) for ls in legs]),
                         "send_kbps": _mid([sum(leg.get("send_bps") or 0 for leg in ls) / 1000 for ls in legs]),
                         "recv_kbps": _mid([sum(leg.get("recv_bps") or 0 for leg in ls) / 1000 for ls in legs]),
                         "feeds": _mid([float(sum(1 for leg in ls if (leg.get("send_bps") or 0) > 20_000)) for ls in legs])}
    return out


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

    def by_node(self) -> Dict[str, Dict[str, float]]:
        return by_node_of(self.rows)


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


def media_figures(row: Dict[str, Any], plan: "Plan", names: List[str], recs: Dict[str, Any], start: int, t0: int,
                  t1: int) -> None:
    """What the viewers saw between `t0` and `t1`, from each member's own record, into `row`: every stream, or the
    streams a shape is about. `names` are the members in the plan's order; the records may come from several
    machines, and then a latency has the difference of their clocks in it."""
    senders = [names[t] for t in plan.senders]
    video = plan.video
    firsts = [min((g[3] for g in recs[rx]["got"].get(tx, [])), default=None)
              for rx in names for tx in senders if rx != tx]
    row["all_flowing_s"] = None if None in firsts else round((max(firsts) - start) / 1e9, 1)
    # -- media, every stream --
    for media, name in (("v", "video"), ("a", "audio")):
        if media == "v" and not video:
            continue
        every = {(rx, tx): view(recs[tx]["sent"], recs[rx]["got"].get(tx, []), t0, t1, media)
                 for rx in names for tx in senders if rx != tx
                 and (media == "a" or plan.send[names.index(tx)] != "audio")}
        about = {(names[v], names[t]) for v, t in plan.wanted}
        # A shape is about some of the streams: those are the cell's figures, and the rest are said beside them.
        vs = {k: v for k, v in every.items() if not about or k in about}
        if about:
            rest = {k: v for k, v in every.items() if k not in about}
            row[f"{name}_beside"] = {"streams": len(rest), "arrived_pct": round(
                100 * sum(v["got"] for v in rest.values()) / (sum(v["sent"] for v in rest.values()) or 1), 1)}
        sent = sum(v["sent"] for v in vs.values()) or 1
        lat = [x for v in vs.values() for x in v["lat"]]
        o = {"streams": len(vs), "arrived_pct": round(100 * sum(v["got"] for v in vs.values()) / sent, 1),
             "late_pct": round(100 * sum(v["late"] for v in vs.values()) / sent, 1),
             "p50_ms": _pct(lat, 50), "p95_ms": _pct(lat, 95), "p99_ms": _pct(lat, 99),
             "silent_streams": sum(1 for v in vs.values() if not v["got"])}
        if media == "v":
            dec = [100 * v["decodable"] / v["sent"] for v in vs.values() if v["sent"]]
            if plan.shape:
                # Toward the target: the students the teacher sees, the viewers who see the phone. "Sees" is nine
                # pictures in ten decodable and under a tenth of the time frozen.
                fine = {k for k, v in vs.items() if v["sent"] and v["decodable"] >= 0.9 * v["sent"]
                        and v["frozen_ms"] <= 0.1 * (t1 - t0) / 1e6}
                seen = ({tx for rx, tx in fine if rx == names[0]} if plan.shape == "class"
                        else {rx for rx, tx in fine})
                row["reached"] = len(seen)
            o.update(decodable_pct=round(100 * sum(v["decodable"] for v in vs.values()) / sent, 1),
                     worst_stream_decodable_pct=round(min(dec, default=0), 1),
                     frozen_pct=round(100 * sum(v["frozen_ms"] for v in vs.values()) / (len(vs) * (t1 - t0) / 1e6), 1),
                     keyframes_arrived_pct=round(100 * sum(v["keys_got"] for v in vs.values())
                                                 / (sum(v["keys"] for v in vs.values()) or 1), 1))
        row[name] = o


def _cores(xs: List[Optional[float]]) -> Dict[str, Any]:
    """Mean and most of the cores some nodes used; a node whose machine could not say is left out."""
    known = [x for x in xs if x is not None]
    return {"cpu_cores": {"mean": round(sum(known) / len(known), 2), "max": max(known)}} if known else {}


def role_figures(row: Dict[str, Any], plan: "Plan", names: List[str], cores: List[Optional[float]],
                 by_node: Dict[str, Dict[str, float]]) -> None:
    """What each role cost (`by_role`): the cores its nodes used, and from `call/numbers` what one sent, received
    and fed."""
    roles = plan.roles or ["member"] * len(names)
    row["by_role"] = {}
    for role in dict.fromkeys(roles):
        mine = [i for i, r in enumerate(roles) if r == role]
        nums = [by_node[names[i]] for i in mine if names[i] in by_node]
        row["by_role"][role] = {
            "nodes": len(mine), **_cores([cores[i] for i in mine]),
            **({"send_kbps": _mid([x["send_kbps"] for x in nums]), "recv_kbps": _mid([x["recv_kbps"] for x in nums]),
                "links": _mid([x["links"] for x in nums]), "feeds": _mid([x["feeds"] for x in nums])} if nums else {})}


def run_cell(ctx: Ctx, room: str, nodes: List[Node], plan: Plan, clips: Path, label: str) -> Dict[str, Any]:
    video, txs = plan.video, plan.senders
    profile = "+".join(plan.profiles) or "audio"
    row: Dict[str, Any] = {"people": len(nodes), "profile": profile, "senders": len(txs), "cell": plan.cell}
    if plan.shape:
        row.update(shape=plan.shape, target=plan.target, counted=plan.counted)
    relay_of = {n.name: plan.relay[i] for i, n in enumerate(nodes)}
    work = ctx.mesh.work / "scale" / label
    work.mkdir(parents=True, exist_ok=True)
    joins, ids = [], set()
    AGAIN.clear()
    marks = [n.log_path.stat().st_size for n in nodes]
    try:
        heard: List[Optional[float]] = []

        def press(n: Node) -> Tuple[int, Any, float]:
            t = time.monotonic()
            st, j = n.api("POST", f"/v1/chat/{room}/call", join_body(video, relay_of[n.name]))
            return st, j, round(time.monotonic() - t, 2)

        if TOGETHER:
            with ThreadPoolExecutor(len(nodes)) as pool:
                answers = list(pool.map(press, nodes))
        else:
            answers = [press(nodes[0])]
            first = str((answers[0][1] or {}).get("call_id"))
            for i, n in enumerate(nodes[1:], 1):
                if PACED and i > 1:
                    row.setdefault("settled_s", []).append(_settled(nodes[:i], room, video=video, relay=plan.relay))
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
            row.setdefault("settled_s", []).append(_settled(nodes, room, video=video, relay=plan.relay))
        row["pressed_again"] = list(AGAIN)
        if plan.sound_only:
            # Each such viewer asks that member for sound alone (`POST .../call/layers`).
            who = {m: getattr(nodes[m], "person", "") or nodes[m].whoami() for m in {m for _, m in plan.sound_only}}
            asked = [nodes[v].api("POST", f"/v1/chat/{room}/call/layers",
                                  {"member": who[m], "policy": "audio_only"})[0] for v, m in plan.sound_only]
            row["sound_only_asked"] = {"asked": len(asked), "taken": sum(1 for st in asked if st in (200, 204)),
                                       "answers": sorted(set(asked))}
        start = time.time_ns() + int(4e9)
        stop_ns = start + int((WARM_S + SECS) * 1e9)
        procs = []
        for i, n in enumerate(nodes):
            mine = plan.send[i] if plan.send[i] != "audio" else None
            job = {"url": n.url, "room": room, "name": n.name, "tag": tags[n.name],
                   "tags": {v: k for k, v in tags.items()}, "clips": str(clips), "video": mine,
                   "video_of": {nodes[t].name: plan.send[t] for t in txs if plan.send[t] != "audio"},
                   "start_ns": start, "stop_ns": stop_ns, "phase_s": i * 0.137, "send": i in txs,
                   "out": str(work / f"{n.name}.json")}
            if video and i == len(nodes) - 1 and plan.send[0] not in (None, "audio"):
                job.update(dump=str(work / "seen.h264"), dump_from=nodes[0].name)
            (work / f"{n.name}.job").write_text(json.dumps(job))
            procs.append(subprocess.Popen([sys.executable, "-m", "ciris_harness.server.av_member",
                                           str(work / f"{n.name}.job")], env={**os.environ, "AV_TOKEN": n.token},
                                          stderr=open(work / f"{n.name}.err", "wb")))
        t0, t1 = start + int(WARM_S * 1e9), stop_ns
        time.sleep(max(0.0, t0 / 1e9 - time.time()))
        m0, c0, h0, w0 = [_metrics(n) for n in nodes], [_cpu(n.proc.pid) for n in nodes], _host(), time.monotonic()
        numbers = Numbers(nodes, room).start()
        u0 = uplink_sent(len(NARROWED)) if NARROWED else {}
        time.sleep(max(0.0, t1 / 1e9 - time.time()))
        c1, h1, w1 = [_cpu(n.proc.pid) for n in nodes], _host(), time.monotonic()
        row["numbers"] = numbers.end()
        by_node = numbers.by_node()
        if NARROWED:
            u1, secs = uplink_sent(len(NARROWED)), max(w1 - w0, 1e-9)
            row["uplink"] = {"kbit": UPLINK, "lines": {
                NARROWED[int(k) - 1]: {"sent_kbps": round((u1[k]["bytes"] - u0.get(k, {}).get("bytes", 0)) * 8 / 1000 / secs),
                                       "dropped": u1[k]["dropped"] - u0.get(k, {}).get("dropped", 0)}
                for k in u1 if NARROWED[int(k) - 1] in relay_of}}
        m1 = [_metrics(n) for n in nodes]
        states = [n.api("GET", f"/v1/chat/{room}/call")[1] for n in nodes]
        for p in procs:
            try:
                p.wait(timeout=30)
            except subprocess.TimeoutExpired:
                p.kill()
        recs, not_in = {}, []
        for n in nodes:
            f = work / f"{n.name}.json"
            if f.exists():
                recs[n.name] = json.loads(f.read_text())
                continue
            said = (work / f"{n.name}.err").read_text()[-300:]
            if not not_let_in(said):
                row["error"] = f"{n.name}'s client died: {said}"
                return row
            # Its node was never let into the call, so its media socket was refused. The call is measured with
            # the others: this member sent nothing and saw nothing, and a shape counts it as not reached.
            not_in.append(n.name)
            recs[n.name] = {"name": n.name, "sent": [], "got": {}, "events": [], "ended": None, "foreign": 0,
                            "cpu_s": 0.0, "late_ms": 0.0, "blocked_ms": 0.0, "skipped": 0, "corrupt": 0}
        if not_in:
            row["not_in"] = not_in
        if len(not_in) == len(nodes):
            row["error"] = "nobody was let into the call"
            return row
    finally:
        for n in nodes:
            n.api("DELETE", f"/v1/chat/{room}/call")
    span = w1 - w0
    media_figures(row, plan, [n.name for n in nodes], recs, start, t0, t1)
    # -- cost --
    cores = [round((b["total"] - a["total"]) / _TICK / span, 2) for a, b in zip(c0, c1)]
    busiest: Dict[str, float] = {}
    for a, b in zip(c0, c1):
        for t, (name, v) in b["threads"].items():
            if t in a["threads"]:
                busiest[name] = max(busiest.get(name, 0.0), round((v - a["threads"][t][1]) / _TICK / span, 2))
    role_figures(row, plan, [n.name for n in nodes], cores, by_node)
    row["mesh"] = mesh_report.call_mesh([n.name for n in nodes], plan.roles, {n.name: (0, platform.system()) for n in nodes},
                                        {str(n.node_code().get("key_id")): n.name for n in nodes}, recs, numbers.rows,
                                        t0, t1, not_in)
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
    pairs = ([(x, y) for i, x in enumerate(people) for y in people[i + 1:]] if CODES == "all"
             else [(hub, n) for n in people[1:]])
    for hub, n in pairs:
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
                    plan, = plans_of(rest[0])
                    row = run_cell(ctx, room, seated[:plan.people], plan, clips, f"q{i:03d}")
                finally:
                    globals().update({x: was[x] for x in ("SECS", "WARM_S", "PACED", "TOGETHER", "SETTLE_S")})
                i += 1
                mesh_report.write(ctx.mesh.work / "report" / f"q{i:03d}", {"title": " ".join(rest)}, [row])
                print("SCALE " + json.dumps({**_said(row), "note": " ".join(rest[1:])}), flush=True)
                time.sleep(4)
        except Exception as e:  # noqa: BLE001 - the queue goes on
            print("QUEUE_ERROR " + json.dumps({"line": lines[at - 1], "error": repr(e)[:600]}), flush=True)
        print(f"DONE {lines[at - 1]}", flush=True)


def _said(row: Dict[str, Any]) -> Dict[str, Any]:
    """A row as it is printed: every figure but the mesh, which is the report's."""
    return {k: v for k, v in row.items() if k != "mesh"}


def stage_call_scale(ctx: Ctx, cells: str = "") -> None:
    room = ctx.values["scale_room"]
    if not Path("/proc/self/stat").exists():
        raise MeshError("call_scale reads what a call costs from /proc, so it runs on Linux only")
    if QUEUE:
        return _queue(ctx, room)
    plans = plans_of(cells or CELLS)
    clips = Path(os.environ.get("HARNESS_SCALE_CLIPS") or ctx.mesh.work / "clips")
    names = sorted({x for plan in plans for x in plan.profiles} & set(av_clip.PROFILES))
    if names or not (clips / "audio.json").exists():
        src = os.environ.get("HARNESS_SCALE_SOURCE")
        if not src and any(not (clips / f"{n}.json").exists() for n in names):
            raise MeshError("call_scale needs HARNESS_SCALE_SOURCE, a video file to encode, or HARNESS_SCALE_CLIPS")
        av_clip.make(Path(src or "/nonexistent"), clips, names)
    people = [n for n in ctx.mesh.people if n.token]
    lines = uplinks_of(UPLINK, len(people))
    if any(lines):
        cap_uplinks(people, lines)
        print("SETUP " + json.dumps({"uplink_kbit": UPLINK, "nodes_with_a_line": len(NARROWED)}), flush=True)
    rows: List[Dict[str, Any]] = []
    idle = float(os.environ.get("HARNESS_SCALE_IDLE", "0"))
    for i, plan in enumerate(plans):
        if i:
            time.sleep(5)
        if plan.people > len(people):
            row = {"people": plan.people, "profile": "+".join(plan.profiles) or "audio", "senders": len(plan.senders),
                   "cell": plan.cell, "error": f"{plan.people} people, and {len(people)} nodes were started"}
            rows.append(row)
            print("SCALE " + json.dumps(row), flush=True)
            continue
        if idle:  # what the same nodes cost with no call
            a, w = [_cpu(n.proc.pid)["total"] for n in people], time.monotonic()
            time.sleep(idle)
            b, w = [_cpu(n.proc.pid)["total"] for n in people], time.monotonic() - w
            print("IDLE " + json.dumps({"before_cell": i, "nodes": len(people),
                                        "cores": [round((y - x) / _TICK / w, 2) for x, y in zip(a, b)]}), flush=True)
        row = run_cell(ctx, room, people[:plan.people], plan, clips, f"{i:02d}-{plan.cell.replace(':', '-')}")
        rows.append(row)
        ctx.step("scale:cell", proves="one call: what its viewers saw and what it cost", **_said(row))
        print("SCALE " + json.dumps(_said(row)), flush=True)
        dead = [n.name for n in people if n.proc is None or n.proc.poll() is not None]
        if dead:
            ctx.step.fail("scale:node_died", "a node's process ended during a call", people, r"panic|abort|killed",
                          died=dead)
            break
        if row.get("error"):
            ctx.step.fail("scale:cell_NOT", "the call could not be held", people[:plan.people], r"call|leg|refus",
                          error=row["error"])
    ctx.values["scale"] = [_said(r) for r in rows]
    print(table(rows), flush=True)
    about = f"{len(people)} people on one machine ({mesh_report.system_words(platform.system())}), on a mesh of their own."
    print(f"REPORT {mesh_report.write(ctx.mesh.work / 'report', {'title': 'Calls on one machine', 'about': about}, rows)}",
          flush=True)
    for shape in dict.fromkeys(p.shape for p in plans if p.shape):
        mine = [r for r in rows if r.get("shape") == shape]
        best = max((r for r in mine if not r.get("error")), key=lambda r: r.get("reached", 0), default=None)
        said = {"shape": shape, "target": mine[0]["target"], "reached": best.get("reached", 0) if best else 0,
                "in_a_call_of": best["people"] if best else 0, "most_people_a_call_holds": MOST,
                "largest_asked": max(r["people"] for r in mine)}
        print("TARGET " + json.dumps(said), flush=True)
        ctx.step("scale:target", proves="how far the shape got toward its design target; a measurement, not a bar",
                 **said)


def stage_call_classroom(ctx: Ctx) -> None:
    stage_call_scale(ctx, os.environ.get("HARNESS_SCALE_CELLS") or ladder("class", MOST))


def stage_call_livestream(ctx: Ctx) -> None:
    stage_call_scale(ctx, os.environ.get("HARNESS_SCALE_CELLS") or ladder("live", MOST))


def stage_scale_codes_all(ctx: Ctx) -> None:
    """Every pair exchanges contact codes, so every two nodes have a link of their own: in a star, what two people
    send each other crosses the founder's node, and the founder of these rooms is the teacher or the phone."""
    global CODES
    was, CODES = CODES, "all"
    try:
        stage_scale_codes(ctx)
    finally:
        CODES = was


def _need(cells: str = "") -> int:
    if os.environ.get("HARNESS_SCALE_NODES"):
        return int(os.environ["HARNESS_SCALE_NODES"])
    return max(p.people for p in plans_of(cells or CELLS))


def _people(count: int) -> Dict[str, Any]:
    return {"nodes": [{"id": f"p{i:02d}"} for i in range(count)]}


STAGES = {"scale_codes": stage_scale_codes, "scale_codes_all": stage_scale_codes_all, "scale_room": stage_scale_room,
          "call_scale": stage_call_scale, "call_classroom": stage_call_classroom,
          "call_livestream": stage_call_livestream}
SCENARIOS = {"call_scale": ("scale-codes-only", ["boot", "claim", "scale_codes", "scale_room", "call_scale"]),
             "call_classroom": ("scale-classroom", ["boot", "claim", "scale_codes_all", "scale_room", "call_classroom"]),
             "call_livestream": ("scale-livestream", ["boot", "claim", "scale_codes_all", "scale_room", "call_livestream"])}
PLANS = {"scale_codes": "the founder and each person exchange contact codes",
         "scale_codes_all": "every pair exchanges contact codes",
         "scale_room": "a private room of everyone",
         "call_scale": "one video call per cell, every member sending a real clip: what viewers saw, what it cost",
         "call_classroom": "a teacher and a class, up a ladder of class sizes: how many students the teacher sees",
         "call_livestream": "one phone films, one member passes it on: how many viewers see it"}
TOPOLOGIES = {"scale-codes-only": _people(_need()),
              "scale-classroom": _people(_need(os.environ.get("HARNESS_SCALE_CELLS") or ladder("class", MOST))),
              "scale-livestream": _people(_need(os.environ.get("HARNESS_SCALE_CELLS") or ladder("live", MOST)))}
