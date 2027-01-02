"""mesh_report: what a call looked like. Which path a link had, what it carried, who passed a stream on, and the sentences
and the picture made of them. The facts are made here, as the nodes and the members write them."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET

import pytest

from ciris_harness.server import mesh_report as mr

KEYS = {"k0": "p00", "k1": "p01", "k2": "p02"}
TWO = {"p00": (0, "Linux x86_64"), "p01": (0, "Linux x86_64"), "p02": (1, "Windows AMD64")}
T1 = int(10e9)


def rec(sends=False, hears=(), events=()):
    """Ten pictures a second of 1,000 bytes for ten seconds: 80 kbit/s. `hears`: {sender: how many arrived}."""
    rows = [["v", i, int(i * 1e8), 1000, int(i % 10 == 0)] for i in range(100)]
    return {"sent": rows if sends else [], "events": [[int(t), ev] for t, ev in events],
            "got": {tx: [[r[0], r[1], r[2], r[2] + 1, r[4]] for r in rows[:k]] for tx, k in dict(hears).items()}}


def legs(*xs):
    return [[t, {"legs": [{"member": m, "path": p, "send_bps": s * 1000, "recv_bps": r * 1000, "rtt_ms": 12} for m, p, s, r in xs]}]
            for t in (1, 2, 3)]


def test_a_path_is_named_the_same_from_the_numbers_and_from_the_events():
    assert [mr.kind_of(x) for x in ("Direct", "direct", "Neighbour", "neighbour", "Forwarded { hops: 2 }", "forwarded", "Unknown", None)] == [
        mr.DIRECT, mr.DIRECT, mr.NEAR, mr.NEAR, mr.THROUGH, mr.THROUGH, mr.UNKNOWN, mr.UNKNOWN]


def test_a_server_that_tells_no_traffic_gives_its_paths_and_what_arrived():
    up = lambda node, path, t=0: (t, {"type": "leg_up", "node": node, "path": path})  # noqa: E731
    recs = {"p00": rec(True, events=[up("k1", "neighbour"), up("k2", "forwarded"),
                                     (5e9, {"type": "leg_path_changed", "node": "k2", "from": "forwarded", "to": "direct"}),
                                     (T1 + 5, {"type": "leg_down", "node": "k2"})]),          # after the call was measured
            "p01": rec(hears={"p00": 100}, events=[up("k2", "direct"), (3e9, {"type": "leg_down", "node": "k2"})]),
            "p02": rec(hears={"p00": 50})}
    m = mr.call_mesh(list(TWO), [], TWO, KEYS, recs, {}, 0, T1)
    assert m["measured"] is False
    assert [(p["a"], p["b"], p["kind"], p["ab_kbps"], p["ba_kbps"]) for p in m["pipes"]] == [
        ("p00", "p01", mr.NEAR, 80.0, 0.0), ("p00", "p02", mr.DIRECT, 40.0, 0.0)]        # moved to direct; the lost one is gone
    said = mr.sentences(m)
    assert "1 of the 1 link between machines was direct." in said and "No traffic between machines went through another node." in said
    assert any("Person 1 to Person 3, 50% arrived" in x for x in said)
    assert mr.NOTE in mr.page({}, [{"cell": "3:thumb:1", "mesh": m}])                       # and the report says it is not measured


def livestream(router_sends=(85, 85)):
    """A phone (p00) feeds a router (p01), which feeds two viewers (p02, p03)."""
    place = {**{"p00": (0, "Linux"), "p01": (1, "Linux aarch64"), "p02": (2, "Windows AMD64")}, "p03": (2, "Windows AMD64")}
    a, b = router_sends
    numbers = {"p00": legs(("k1", "Direct", 85, 1), ("k2", "Direct", 1, 1)),
               "p01": legs(("k0", "Direct", 1, 85), ("k2", "Direct", a, 1), ("k3", "Forwarded { hops: 2 }", b, 1)),
               "p02": legs(("k0", "Direct", 1, 1), ("k1", "Direct", 1, a)), "p03": legs(("k1", "Forwarded { hops: 2 }", 1, b))}
    recs = {"p00": rec(True), **{v: rec(hears={"p00": 100}) for v in ("p01", "p02", "p03")}}
    return mr.call_mesh(list(place), ["phone", "router", "viewer", "viewer"], place, {**KEYS, "k3": "p03"}, recs, numbers, 0, T1)


def test_measured_traffic_says_what_each_link_carried_and_who_passed_a_stream_on():
    m = livestream()
    assert m["measured"] and [p["label"] for p in m["people"]] == ["Phone", "Router", "Viewer 1", "Viewer 2"]
    by = {(f["from"], f["to"]): (f["own_link"], f.get("by")) for f in m["flows"]}
    # Viewer 1 has a link to the phone that carried 1 kbit/s, and Viewer 2 has none: both saw it through the router.
    assert by == {("p00", "p01"): (True, None), ("p00", "p02"): (False, "p01"), ("p00", "p03"): (False, "p01")}
    assert next(p for p in m["pipes"] if (p["a"], p["b"]) == ("p01", "p03"))["hops"] == 2
    said = mr.sentences(m)
    assert "Router passed what Phone sent on to 2 people: it made nothing itself and sent 171 kbit/s." in said
    assert "3 of the 4 links between machines were direct, and 1 went through another node." in said
    assert any(x.startswith("All links together carried 1.1 times the pictures") or "carried 1.1 times the sound and pictures" in x for x in said)
    assert any(re.match(r"Of the traffic between machines, \d+% went directly and \d+% through another node", x) for x in said)


def test_nobody_is_named_when_the_numbers_cannot_tell_who_passed_a_stream_on():
    m = livestream(router_sends=(2, 2))                     # the pictures arrived, and no link carried enough for them
    assert not [f for f in m["flows"] if f.get("by")]
    assert "2 paths came by way of somebody else, and the numbers do not say who." in mr.sentences(m)


LOG = ("\x1b[2m05:29:46\x1b[0m INFO direct link ESTABLISHED: this link moved onto a punched path link=0a peer=k2 proposed_by_us=false took_ms=3038\n"
       "05:29:47 INFO direct link not established: the link stays on the relay link=0b peer=k1 failure=punch_timeout reject_reason=None\n")
END = "05:42:26 INFO direct link LOST: the link is back on its earlier path link=0a peer=k2 up_for_ms=9 back_on=Unknown cause=\"{}\"\n"


def test_the_mesh_before_any_call_is_read_from_the_nodes_own_logs():
    other = "INFO direct link ESTABLISHED: this link moved link=01 peer=k0 proposed_by_us=true took_ms=5737\n"
    m = mr.links_before(list(TWO), TWO, KEYS, {"p00": mr.links_in(LOG + END.format("link_closed")), "p02": mr.links_in(other)})
    # A link that ended because the other node was stopped is a link that held; its time is the proposer's, the longer one.
    assert [(p["a"], p["b"], p["took_ms"]) for p in m["pipes"]] == [("p00", "p02", 5737)]
    assert m["missing"] == [{"a": "p00", "b": "p01", "why": "punch_timeout"}]
    assert mr.sentences(m)[0] == "1 of the 2 pairs on different machines had a direct link."
    m["people"][2]["not_in"] = "not in the room"                                           # its links are counted all the same
    assert mr.sentences(m)[0] == "1 of the 2 pairs on different machines had a direct link."
    assert "Windows, not in the room" in mr.svg(m)
    lost = mr.links_before(list(TWO), TWO, KEYS, {"p00": mr.links_in(LOG + END.format("silent"))})
    assert not lost["pipes"] and {"a": "p00", "b": "p02", "why": "lost again: silent"} in lost["missing"]
    assert mr.sentences(lost)[1] == "1 pair tried and had none at the end: 1 had one that went silent."
    lost["missing"] = [{"a": "p00", "b": "p02", "why": "a_new_word"}]           # a word this report does not know is said as it is
    assert mr.sentences(lost)[1] == "1 pair tried and had none at the end: 1 did not get one (a_new_word)."


def test_the_picture_is_thickest_where_most_leaves_and_draws_everybody():
    m = livestream()
    got = mr.svg(m, "A <call>")
    ET.fromstring(got)                                                                       # well formed, names escaped
    assert got.count('class="dot"') == 4 and "A &lt;call&gt;" in got and "another node" in got
    width = lambda a, b: mr._pipe((0, 0), (50, 0), (100, 0), a, b)[0]  # noqa: E731
    ends = [float(x) for x in re.findall(r"[ML]-?[\d.]+ (-?[\d.]+)", width(16, 2))]
    assert abs(ends[0]) == 8 and abs(ends[20]) == 1                                          # 16 thick at a, 2 at b
    assert mr.svg(mr.links_before(list(TWO), TWO, KEYS, {}))                                 # a mesh with no link is drawn too


def test_the_summary_draws_a_small_call_and_leaves_a_large_one_to_the_report():
    m = livestream()
    drawn = mr.mermaid(m)
    assert drawn.startswith("flowchart LR") and 'p01 -.-|"85 kbit/s / 1 kbit/s"| p03' in drawn and "linkStyle 0 stroke:#257de0" in drawn
    assert mr.mermaid({**m, "people": m["people"] * 4}) == ""


def test_the_report_says_who_stopped_a_room_and_what_was_not_run(tmp_path):
    before = mr.links_before(list(TWO), TWO, KEYS, {"p00": mr.links_in(LOG)})
    run = {"title": "T", "about": "A", "before": before, "not_run": [{"cell": "3:360p", "why": "3 people, and the room seated 2"}],
           "room": {"people": 2, "asked": 3, "secs_each": [5.0], "room_secs": 605.0}}
    made = mr.write(tmp_path / "r", run, [{"cell": "live:2:360p", "mesh": livestream()}, {"cell": "3:thumb:1", "error": "nobody was let in"}])
    text = (tmp_path / "r" / "report.md").read_text()
    assert "Only 2 of the 3 people got into the room. It stopped at Person 3 (Windows, machine 2), who was still not in after 600 seconds." in text
    assert "### A phone's livestream to 2 viewers" in text and "nobody was let in" in text and "Not run: 3 people, and the room seated 2." in text
    assert sorted(p.name for p in made.parent.iterdir()) == ["call-00.svg", "mesh.json", "mesh.svg", "report.html", "report.md"]


def test_a_link_that_ended_because_the_other_node_was_stopped_had_held():
    line = "2027-01-02T08:%s.5Z INFO direct link %s: this link peer=%s %s\n"
    far = line % ("00:00", "ESTABLISHED", "k0", "took_ms=3000") + "2027-01-02T08:32:03.1Z INFO the last thing it said\n"
    near = line % ("00:00", "ESTABLISHED", "k2", "took_ms=4000") + line % ("%s", "LOST", "k2", 'cause="lost"')
    held = mr.links_before(list(TWO), TWO, KEYS, {"p00": mr.links_in(near % "32:07"), "p02": mr.links_in(far)})
    assert [(p["a"], p["b"]) for p in held["pipes"]] == [("p00", "p02")] and not held["missing"]
    lost = mr.links_before(list(TWO), TWO, KEYS, {"p00": mr.links_in(near % "20:07"), "p02": mr.links_in(far)})
    assert lost["missing"] == [{"a": "p00", "b": "p02", "why": "lost again: lost"}]           # the other node was still there


def test_a_room_out_of_time_is_not_laid_on_the_person_who_was_waiting():
    people = mr.links_before(list(TWO), TWO, KEYS, {})["people"]
    said = mr.room_words({"people": 2, "asked": 3, "secs_each": [5.0], "room_secs": 65.0, "time_up": True}, people)
    assert said == ["Only 2 of the 3 people got into the room, because the run's time was up. Person 3 (Windows, machine 2) had "
                    "been waiting for 60 seconds then."]


@pytest.mark.parametrize("n", [3, 15, 120])
def test_how_the_room_filled_is_drawn_for_a_few_and_for_many(n, tmp_path):
    secs = [float(i + 1) for i in range(n)]
    room = {"people": n + 1, "asked": n + 1, "secs_each": secs, "room_secs": sum(secs)}
    made = mr.write(tmp_path / "r", {"room": room}, [])
    got = (made.parent / "room.svg").read_text()
    ET.fromstring(got)
    assert got.count('class="direct"') == n and f"Person {n + 1}: {n} seconds" in got and got in made.read_text()
    assert f"Letting in the second person took 1 second, and the last one who got in {n}." in (made.parent / "report.md").read_text()
    tall = [float(h) for h in re.findall(r'class="direct" d="M[\d.]+ [\d.]+v-?[\d.]+q0 [-\d.]+ [\d.]+ [-\d.]+h[-\d.]+q[\d.]+ 0 [\d.]+ [\d.]+v([\d.]+)z', got)]
    assert len(tall) == n and tall == sorted(tall)                                           # whoever took longer is drawn taller


@pytest.mark.parametrize("system, said", [("Linux aarch64", "Linux on ARM"), ("Windows AMD64", "Windows"), ("Darwin arm64", "Mac"), ("", "?")])
def test_a_system_is_named_as_a_person_names_it(system, said):
    assert mr.system_words(system) == said
