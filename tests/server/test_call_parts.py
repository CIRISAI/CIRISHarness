"""call_part's parts that need no node: who is in which part, how the parts may meet, what the founder's part waits
for, when a call's presses and media are, and the merge of every part's records."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from ciris_harness.card_coordinator import DirRendezvous
from ciris_harness.server import mesh, scenarios
from ciris_harness.server.ext import call_parts_scenarios as cp
from ciris_harness.server.ext import call_scale_scenarios as cs
from ciris_harness.server.mesh import MeshError


def test_the_members_are_named_across_the_parts_in_order():
    assert cp.names_of(cp.layout_of("2,3,1")) == [["p00", "p01"], ["p02", "p03", "p04"], ["p05"]]
    for bad in ("", "2,0", "two", "3,-1"):
        with pytest.raises(MeshError, match="HARNESS_PARTS"):
            cp.layout_of(bad)
    assert "call_part" in scenarios.SCENARIOS


def test_a_part_reaches_the_production_mesh_only_when_told_to():
    assert cp.reach_of("canonical", "", {}) == (True, [])
    assert cp.reach_of("", "10.0.0.5:4600, 10.0.0.6:4600", {}) == (False, ["10.0.0.5:4600", "10.0.0.6:4600"])
    with pytest.raises(MeshError, match="need a node all of them can dial"):
        cp.reach_of("", "", {})
    with pytest.raises(MeshError, match="not HARNESS_PARTS_REACH='production'"):
        cp.reach_of("production", "", {})
    with pytest.raises(MeshError, match="say one"):
        cp.reach_of("canonical", "10.0.0.5:4600", {})


def test_a_measuring_build_may_join_the_production_mesh_when_the_run_says_so():
    # the owner's ruling of 2027-01-02; the switch is recorded with each node's boot
    assert cp.reach_of("canonical", "", {"CIRIS_TEST_CALL_PEOPLE": "16"}) == (True, [])
    assert cp.reach_of("", "127.0.0.1:4760", {"CIRIS_TEST_CALL_PEOPLE": "16"}) == (False, ["127.0.0.1:4760"])
    # and never by default: with neither reach said, nothing is dialed
    with pytest.raises(MeshError):
        cp.reach_of("", "", {"CIRIS_TEST_CALL_PEOPLE": "16"})


def test_every_pair_adds_each_other_or_everybody_and_the_founder_do():
    order = ["p00", "p01", "p02", "p03"]
    assert cp.pairs_to_add(order, ["p02", "p03"], True) == [
        ("p02", "p00"), ("p02", "p01"), ("p02", "p03"), ("p03", "p00"), ("p03", "p01"), ("p03", "p02")]
    assert cp.pairs_to_add(order, ["p02", "p03"], False) == [("p02", "p00"), ("p03", "p00")]
    assert cp.pairs_to_add(order, ["p00", "p01"], False) == [("p00", "p01"), ("p00", "p02"), ("p00", "p03"), ("p01", "p00")]
    # both halves of every pair are somebody's: the parts together add each pair both ways
    both = cp.pairs_to_add(order, ["p00", "p01"], True) + cp.pairs_to_add(order, ["p02", "p03"], True)
    assert len(set(both)) == 12 and all((b, a) in both for a, b in both)


def test_a_member_is_seated_when_every_member_before_it_reads_the_room_that_large():
    order = ["p00", "p01", "p02", "p03"]
    assert cp.seated_everywhere({"p00": 3, "p01": 3, "p02": 3}, order, 3)
    assert not cp.seated_everywhere({"p00": 3, "p01": 2, "p02": 3}, order, 3)
    assert not cp.seated_everywhere({"p00": 3, "p01": 3}, order, 3)            # the invitee's own part has not said
    assert cp.seated_everywhere({"p00": 3, "p01": 3, "p02": 3, "p03": 1}, order, 3)


def test_a_call_is_pressed_in_order_and_its_media_starts_after_the_last_press_and_the_settling():
    plan, = cs.plans_of("4:thumb:1")
    s = cp.schedule(plan, 1000.0, pace_s=6, settle_s=40, warm_s=4, secs=20)
    assert s["first_press"] == 1000.0 + cp.AHEAD_S and s["cell"] == "4:thumb:1"
    assert s["start_ns"] == int((s["first_press"] + 4 * 6 + 40) * 1e9)
    assert s["stop_ns"] - s["start_ns"] == int(24e9)


def test_what_a_node_says_of_its_call():
    assert cp.connected({"joined": {}}) == -1 and cp.connected(None) == -1 and cp.connected({"error": "x"}) == -1
    view = {"joined": {"in_call": {"people": [{"connected": True}, {"connected": False}, {"connected": True}]}}}
    assert cp.connected(view) == 2
    assert cp.connected({"joined": {"call_id": "c"}}) == 0


def test_the_mailbox_files_a_run_under_its_name_and_a_wait_that_ends_names_the_key(tmp_path):
    box = cp.Box(DirRendezvous(tmp_path), "scale")
    box.put("hello/0", {"part": 0})
    assert box.get("hello/0") == {"part": 0} and (tmp_path / "scale__hello__0.json").exists()
    assert box.wait_all(["hello/0"], 1, "hello") == [{"part": 0}]
    with pytest.raises(MeshError, match="scale/room"):
        box.wait("room", 0.1, "the room", every=0.05)
    with pytest.raises(MeshError, match=r"\['hello/1'\]"):
        box.wait_all(["hello/0", "hello/1"], 0.1, "the other parts' hello")


def test_a_wait_ends_at_once_when_another_part_ended(tmp_path):
    mine, other = cp.Box(DirRendezvous(tmp_path), "scale", parts=3, me=0), cp.Box(DirRendezvous(tmp_path), "scale", parts=3, me=2)
    other.gone()
    with pytest.raises(MeshError, match="part 2 ended before"):
        mine.wait("room", 600, "the room", every=0.05)
    with pytest.raises(MeshError, match="part 2 ended before"):
        mine.wait_all(["hello/1", "hello/2"], 600, "the other parts' hello")
    mine.gone()
    other.put("room", {"room": "r"})
    assert other.wait("room", 1, "the room") == {"room": "r"}          # what came is taken, whoever ended since


class FakeNode:
    def __init__(self, name, count=0, invited=False, pending=()):
        self.name, self.count, self.invited, self.pending, self.calls = name, count, invited, list(pending), []

    def api(self, method, path, body=None, **_):
        self.calls.append((method, path))
        if path == "/v1/self/invites":
            return 200, {"invites": ["room1"] if self.invited else []}
        if path.endswith("/accept"):
            self.count = 2
            return 200, {}
        if path == "/v1/communities/room1":
            return 200, {"community_id": "room1", "member_count": self.count}
        if path.endswith("/pending"):
            return 200, {"pending": self.pending}
        if "/voice" in path:
            return 200, {}
        return 404, None


def test_a_part_accepts_for_its_invited_member_and_voices_for_its_seated_ones(tmp_path):
    seated = FakeNode("p00", count=2, pending=[{"attestation_id": "a1", "may_voice": True}, {"id": "a2", "may_voice": False}])
    invited, outside = FakeNode("p01", invited=True), FakeNode("p02")
    k = cp.Keeper(cp.Box(DirRendezvous(tmp_path), "scale"), [seated, invited, outside], "room1")
    assert k.once() == {"p00": 2, "p01": 2}                              # p02 was not asked in: it reads no room
    assert ("POST", "/v1/self/invites/room1/accept") in invited.calls and k.accepted == {"p01"}
    voiced = [p for m, p in seated.calls if "/voice" in p]
    assert voiced == ["/v1/chat/room1/pending/a1/voice"]                 # only what it may voice
    assert not [p for m, p in outside.calls if "accept" in p or "voice" in p]


def test_a_part_says_its_counts_less_often_as_a_room_grows_and_stays_under_what_a_job_may_write():
    assert [cp.gap_after(n) for n in (0, 59, 60, 149, 150, 299, 300, 1000)] == [1.0, 1.0, 4.0, 4.0, 12.0, 12.0, 30.0, 30.0]
    writes, at = 0, 0.0
    while at < 45 * 60:                                   # a room that changes every second for as long as a mesh is held
        at += cp.gap_after(writes)
        writes += 1
    assert writes < 400                                   # the mailbox stops a job at 450
    assert cp.names_of(cp.layout_of("60,60"))[1][40] == "p100"   # a third digit, past a hundred members


def test_a_room_that_did_not_seat_keeps_each_nodes_view_of_it():
    n = FakeNode("p02", count=0, invited=True, pending=[{"id": "a", "may_voice": True}])
    view = cp.room_view(n, "room1")
    assert view["invites"][0] == 200 and "room1" in view["invites"][1]
    assert view["room"][0] == 200 and view["pending"] == [200, 1, [True]]
    assert view["peers"][0] == 404                                   # what a node does not answer is said, not hidden


def _part(root: Path, part: int, names, joins, cores, not_in=()):
    d = root / f"w{part}" / "parts"
    (d / "c00").mkdir(parents=True)
    (d / "setup.json").write_text(json.dumps({
        "part": part, "system": "Linux x86_64" if part == 0 else "Windows AMD64", "layout": [2, 2],
        **({"room": {"people": 4, "asked": 4, "room_secs": 20.0, "secs_each": [5.0, 6.0, 9.0]}} if part == 0 else {}),
        "codes": {"added": 2, "failed": [], "secs_each": [0.5, 1.5]}}))
    sched = {"cell": "4:thumb:1", "first_press": 100.0, "pace_s": 6, "start_ns": int(200e9), "stop_ns": int(210e9),
             "warm_s": 2}
    (d / "c00" / "part.json").write_text(json.dumps({"part": part, "cell": "4:thumb:1", "names": names, "joins": joins,
                                                     "schedule": sched, "cores": cores, "not_in": list(not_in),
                                                     "died": {}, "numbers": None}))
    return d / "c00"


def test_the_parts_records_are_merged_into_one_row_and_a_member_without_a_record_was_not_let_in(tmp_path, capsys):
    # p00 sends ten pictures a second from 200 s to 210 s, a key picture each second; the measured part is 202 to 210.
    sent = [["v", i, int((200 + i / 10) * 1e9), 900, int(i % 10 == 0)] for i in range(100)]
    got = [["v", i, s, s + int(30e6), k] for _, i, s, _, k in sent]
    join = {"status": 200, "again": [], "all_s": 3.0, "in_s": 1.0}
    c0 = _part(tmp_path, 0, ["p00", "p01"], {"p00": join, "p01": {**join, "all_s": 7.5}}, {"p00": 0.2, "p01": 0.1})
    c1 = _part(tmp_path, 1, ["p02", "p03"], {"p02": join, "p03": {**join, "again": ["41s:200"], "all_s": None}},
               {"p02": None, "p03": None}, not_in=["p03"])
    (c0 / "p00.json").write_text(json.dumps({"name": "p00", "sent": sent, "got": {}}))
    (c0 / "p01.json").write_text(json.dumps({"name": "p01", "sent": [], "got": {"p00": got}}))
    (c1 / "p02.json").write_text(json.dumps({"name": "p02", "sent": [], "got": {"p00": got[:40]}}))
    row, = cp.merge(tmp_path)
    people = {p["name"]: (p["system"], p.get("not_in")) for p in row["mesh"]["people"]}
    assert people["p00"] == ("Linux", None) and people["p03"] == ("Windows", "not let in")
    assert cp.merge_main(["--records", str(tmp_path), "--report", str(tmp_path / "r")]) == 0
    assert "Person 4 was never let into the call." in (tmp_path / "r" / "report.md").read_text()
    assert "4 people on 2 machines: 2 on Linux, 2 on Windows." in (tmp_path / "r" / "report.html").read_text()
    assert (row["people"], row["senders"], row["parts"], row["not_in"]) == (4, 1, [0, 1], ["p03"])
    assert row["everybody_connected_s"] is None and row["pressed_again"] == ["p03@41s:200"]
    # three viewers: one saw all eighty measured pictures, one the first twenty of them, one none
    assert row["video"]["streams"] == 3 and row["video"]["arrived_pct"] == round(100 * (80 + 20) / 240, 1)
    assert row["video"]["silent_streams"] == 1 and row["video"]["p50_ms"] == 30.0
    assert row["cpu_cores"] == {"mean": 0.15, "max": 0.2}                # the part that could not say is left out
    said = capsys.readouterr().out
    assert '"systems": {"0": "Linux x86_64", "1": "Windows AMD64"}' in said and '"room_people": 4' in said
    assert "| 4:thumb:1 | 4 | 1 | None | 1 |" in said
    assert said.splitlines()[-1].endswith("| - |") or "| - |" in said       # no node's numbers: nothing said of links


def test_a_leg_is_direct_or_through_another_node_on_this_machine_or_on_another():
    where = {"k0": ["p00", 0], "k1": ["p01", 0], "k2": ["p02", 1]}
    leg = lambda member, path, bps: {"member": member, "path": path, "send_bps": bps}  # noqa: E731
    numbers = {"p00": [[1.0, {"legs": []}],
                       [2.0, {"legs": [leg("k1", "Neighbour", 64000), leg("k2", "Forwarded { hops: 2 }", 300000)]}]],
               "p02": [[2.0, {"legs": [leg("k0", "Direct", 100000), leg("k1", "Neighbour", 50000),
                                       leg("somebody", "Neighbour", 0)]}]],
               "p01": []}
    got = cp.links_of(numbers, where)
    assert got["same_machine"] == {"direct": 1, "through_another": 0, "direct_kbps": 64.0, "through_another_kbps": 0.0}
    assert got["other_machine"] == {"direct": 2, "through_another": 1, "direct_kbps": 150.0, "through_another_kbps": 300.0}
    assert got["unknown"]["direct"] == 1                                    # a leg to a node no part named is said so
    assert cp._direct({"links": got}) == "2/3" and cp._direct({}) == "-"


def test_a_merge_with_no_records_says_where_a_part_writes_them(tmp_path):
    with pytest.raises(MeshError, match="parts/setup.json"):
        cp.merge(tmp_path)
    assert cp.merge_main(["--records", str(tmp_path)]) == 2


def test_a_process_clock_is_read_as_seconds():
    assert cs.clock_seconds(" 0:01.23\n") == 1.23 and cs.clock_seconds("2:03:04") == 7384.0
    assert cs.clock_seconds("1-00:00:01") == 86401.0 and cs.clock_seconds("") is None
    import os
    assert cs.cpu_seconds(os.getpid()) is not None and cs.cpu_seconds(2 ** 22 + 12345) is None


def test_a_node_is_ended_without_a_process_group_on_windows(monkeypatch):
    ran = []

    class Proc:
        pid, alive, said = 4242, True, []
        def poll(self): return None if self.alive else 1
        def kill(self): self.said.append("kill")

    def taskkill(argv, **_):
        ran.append(argv)
        raise FileNotFoundError("no taskkill here")
    monkeypatch.setattr(mesh.os, "name", "nt")
    monkeypatch.setattr(mesh.subprocess, "run", taskkill)
    mesh.end_group(Proc())                                         # what it started first, then the process itself
    assert ran == [["taskkill", "/T", "/F", "/PID", "4242"]] and Proc.said == ["kill"]
    Proc.alive = False
    mesh.end_group(Proc(), now=True)
    assert len(ran) == 2 and Proc.said == ["kill"]                 # already gone: nothing more to end
