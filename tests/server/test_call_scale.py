"""call_scale's parts that need no node: the cells, the topology they ask for, and the frames cut from a clip."""

from __future__ import annotations

from pathlib import Path

import pytest

from ciris_harness.server import av_clip, scenarios
from ciris_harness.server.ext import call_scale_scenarios as sc
from ciris_harness.server.mesh import MeshError


def test_a_cell_is_people_profile_and_senders():
    assert sc.cells_of("2:360p, 4:720p:1") == [(2, "360p", 2), (4, "720p", 1)]


def test_the_topology_has_a_node_for_everybody_in_the_largest_call(monkeypatch):
    monkeypatch.delenv("HARNESS_SCALE_NODES", raising=False)
    monkeypatch.setattr(sc, "CELLS", "2:360p,6:thumb,4:360p")
    assert sc._need() == 6
    assert "call_scale" in scenarios.SCENARIOS


def test_every_default_cell_names_a_profile():
    assert {p for _, p, _ in sc.cells_of(sc.CELLS)} <= set(av_clip.PROFILES)


def test_a_stream_is_cut_at_each_access_unit():
    unit = b"\0\0\0\1\x09\xf0"
    a, b = unit + b"\0\0\1\x65aa", unit + b"\0\0\1\x41bb"
    assert av_clip.access_units(a + b) == [a, b]


def test_it_says_so_where_there_is_no_proc(monkeypatch):
    monkeypatch.setattr(Path, "exists", lambda self: False)
    ctx = type("C", (), {"values": {"scale_room": "r"}})()
    with pytest.raises(MeshError, match="Linux only"):
        sc.stage_call_scale(ctx)


def test_a_join_says_video_people_only_when_asked(monkeypatch):
    monkeypatch.setattr(sc, "VIDEO_PEOPLE", 0)
    assert sc.join_body(True) == {"video": True}
    monkeypatch.setattr(sc, "VIDEO_PEOPLE", 16)
    assert sc.join_body(False) == {"video": False, "video_people": 16}


def _sample(lost, whole, links=2):
    return {"legs": [{"send_bps": 400_000, "recv_bps": 300_000, "jitter_ms": 0.5, "rtt_ms": None, "queue_ms": None,
                      "datagrams_lost": lost, "frames_lost": 0, "path": "Neighbour"} for _ in range(links)],
            "streams": [{"stream": "s", "frames": whole, "late": 0}], "line": {"lost_per_1000": 3, "limited": False},
            "counters": {"call_picture_in_whole": whole}, "egress": {"overflow": [0, 0], "stale": [0, 1]}}


def test_numbers_are_what_moved_between_a_nodes_first_and_last_sample():
    got = sc.numbers_of({"a": [(10.0, _sample(1, 100)), (15.0, _sample(1, 175)), (20.0, _sample(4, 250))],
                         "b": [(10.0, _sample(0, 0))]})           # one sample says nothing of what moved
    assert got["nodes_sampled"] == 1
    assert got["links_per_node"] == {"mid": 2, "least": 2, "most": 2}
    assert got["send_kbps_per_node"]["mid"] == 800.0 and got["recv_kbps_per_node"]["most"] == 600.0
    assert got["legs_moved"]["datagrams_lost"] == 6                 # three on each of two links
    assert got["streams_moved"]["frames"] == 150
    assert got["counters_per_s_per_node"] == {"call_picture_in_whole": 15.0}
    assert got["paths"] == {"Neighbour": 2} and got["lost_per_1000_most"] == 3


def test_a_narrow_uplink_is_a_class_a_mark_and_a_queue_for_each_node_and_tcp_is_left_alone():
    said = [" ".join(c) for c in sc.uplink_commands([("p00", 11), ("p01", 12)], 500)]
    marks = [c for c in said if "--set-mark" in c]
    assert len(marks) == 2 and all("-p udp" in c and "-o lo" in c for c in marks)
    assert "sh -c echo 12 > /sys/fs/cgroup/ciris-scale/p01/cgroup.procs" in said
    assert sum("rate 500kbit ceil 500kbit" in c for c in said) == 2
    assert any("default 999" in c for c in said) and any("classid 1:999 htb rate 10gbit" in c for c in said)
    assert not any("tcp" in c for c in said)


def test_what_a_class_sent_and_dropped_is_read_from_tc():
    text = ("class htb 1:1 root leaf 101: prio 0 rate 500Kbit ceil 500Kbit burst 1600b cburst 1600b \n"
            " Sent 12345 bytes 100 pkt (dropped 3, overlimits 7 requeues 0) \n backlog 0b 0p requeues 0\n\n"
            "class htb 1:999 root prio 0 rate 10Gbit ceil 10Gbit burst 0b cburst 0b \n"
            " Sent 999 bytes 9 pkt (dropped 0, overlimits 0 requeues 0) \n")
    assert sc.uplink_parse(text, 2) == {"1": {"bytes": 12345, "dropped": 3, "overlimits": 7}}
