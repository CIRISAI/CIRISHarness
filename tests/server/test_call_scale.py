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


def test_a_narrow_uplink_is_a_class_a_mark_and_a_queue_for_each_node_and_its_api_is_left_alone():
    said = [" ".join(c) for c in sc.uplink_commands([("p00", 4601, 500), ("p01", 4603, 500)])]
    marks = [c for c in said if "--set-mark" in c]
    spared = [c for c in said if c.endswith("-j RETURN")]
    assert len(marks) == 2 and all("-o lo" in c and "-m cgroup --path ciris-scale/p0" in c for c in marks)
    assert [c.split("--sport ")[1].split()[0] for c in spared] == ["4601", "4603"]
    assert said.index(spared[1]) < said.index(marks[1])            # the API's answers are let go before the mark
    assert sum("rate 500kbit ceil 500kbit" in c for c in said) == 2
    assert any("default 999" in c for c in said) and any("classid 1:999 htb rate 10gbit" in c for c in said)


def test_a_node_is_started_inside_its_cgroup():
    wrap = sc.uplink_wrap("p03")
    assert wrap[:2] == ["sh", "-c"] and wrap[-1] == "sh"
    assert "/sys/fs/cgroup/ciris-scale/p03/cgroup.procs" in wrap[2] and wrap[2].endswith('exec "$@"')


def test_what_a_class_sent_and_dropped_is_read_from_tc():
    text = ("class htb 1:1 root leaf 101: prio 0 rate 500Kbit ceil 500Kbit burst 1600b cburst 1600b \n"
            " Sent 12345 bytes 100 pkt (dropped 3, overlimits 7 requeues 0) \n backlog 0b 0p requeues 0\n\n"
            "class htb 1:999 root prio 0 rate 10Gbit ceil 10Gbit burst 0b cburst 0b \n"
            " Sent 999 bytes 9 pkt (dropped 0, overlimits 0 requeues 0) \n")
    assert sc.uplink_parse(text, 2) == {"1": {"bytes": 12345, "dropped": 3, "overlimits": 7}}


def test_a_plain_cell_is_a_plan_in_which_the_first_senders_send_to_everybody():
    plan, = sc.plans_of("4:720p:1")
    assert (plan.people, plan.send, plan.relay, plan.wanted) == (4, ["720p", None, None, None], [None] * 4, [])
    assert plan.video and plan.senders == [0] and not plan.shape
    sound, = sc.plans_of("3:audio")
    assert not sound.video and sound.senders == [0, 1, 2] and sound.profiles == []


def test_a_class_is_about_the_teacher_seeing_each_student_and_each_student_the_teacher():
    plan, = sc.plans_of("class:3")
    assert plan.people == 4 and plan.send == ["360p", "thumb", "thumb", "thumb"] and plan.relay == [None] * 4
    assert sorted(plan.wanted) == [(0, 1), (0, 2), (0, 3), (1, 0), (2, 0), (3, 0)]
    # a student asks the other students for their sound alone, never the teacher, and the teacher asks nobody
    assert sorted(plan.sound_only) == [(1, 2), (1, 3), (2, 1), (2, 3), (3, 1), (3, 2)]
    assert (plan.shape, plan.target, plan.counted, plan.roles[0]) == ("class", 50, 3, "teacher")
    assert sc.plans_of("class:2:720p:360p")[0].send == ["720p", "360p", "360p"]


def test_a_livestream_is_one_phone_one_member_who_may_relay_and_viewers_who_do_not():
    plan, = sc.plans_of("live:3:thumb")
    assert plan.people == 5 and plan.send == ["thumb", None, None, None, None]
    assert plan.relay == [False, None, False, False, False]        # only the member beside the phone joins as a desktop does
    assert plan.wanted == [(2, 0), (3, 0), (4, 0)] and plan.roles[:2] == ["phone", "router"]
    assert (plan.shape, plan.target, plan.counted) == ("live", 100, 3)


def test_a_shapes_ladder_ends_at_its_target_or_at_what_a_call_holds():
    assert sc.ladder("class", 16) == "class:3,class:7,class:15"
    assert sc.ladder("live", 16) == "live:2,live:6,live:14"
    assert sc.ladder("class", 40) == "class:3,class:7,class:15,class:24,class:39"
    assert sc.ladder("class", 500) == "class:3,class:7,class:15,class:24,class:50"
    assert sc.ladder("live", 500) == "live:2,live:6,live:14,live:30,live:100"
    assert sc._need(sc.ladder("live", 16)) == 16 and sc._need(sc.ladder("class", 16)) == 16


def test_a_line_is_for_every_node_or_for_the_first_and_the_rest():
    assert sc.uplinks_of("", 3) == [0, 0, 0] and sc.uplinks_of("600", 3) == [600, 600, 600]
    assert sc.uplinks_of("first:1500", 3) == [1500, 0, 0]
    assert sc.uplinks_of("first:1500,rest:20000", 3) == [1500, 20000, 20000]
    with pytest.raises(MeshError):
        sc.uplinks_of("second:5", 3)
    # a node without a line gets no class, and the classes count the narrowed nodes
    said = [" ".join(c) for c in sc.uplink_commands([("p00", 4601, 1500), ("p01", 4603, 0)])]
    assert sum("--set-mark" in c for c in said) == 1 and not any("p01" in c for c in said)


def test_a_join_says_whether_it_relays_only_where_the_plan_does(monkeypatch):
    monkeypatch.setattr(sc, "VIDEO_PEOPLE", 0)
    assert sc.join_body(True, False) == {"video": True, "relay": False}
    assert sc.join_body(True, None) == {"video": True}


def test_a_member_who_was_never_let_in_is_told_from_a_client_that_broke():
    refused = "MeshError: websocket /v1/chat/r/call/frames: HTTP/1.1 409 Conflict b'{\"reason_id\":\"call.not_joined\"}'"
    assert sc.not_let_in(refused)
    assert not sc.not_let_in("ConnectionResetError: [Errno 104] Connection reset by peer")
