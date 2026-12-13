"""H13: the deal of a suite's cases over lanes (deterministic, balanced, ties by sha256), the cases file's shape
refused by name, and completeness at the merge: missing, duplicate and extra names an error, skipped unimplemented.
Each refusal planted red."""

from __future__ import annotations

import hashlib
import json

import pytest

from ciris_harness import lanes as ln
from ciris_harness import suite as su


def cases(*pairs):
    return [{"name": n, "weight": w} for n, w in pairs]


def test_the_deal_is_deterministic_and_greedy_by_weight():
    cs = cases(("a", 5), ("b", 4), ("c", 3), ("d", 2), ("e", 2), ("f", 1))
    got = ln.deal(cs, 2)
    assert got == ln.deal(list(reversed(cs)), 2)            # the order of the file does not matter
    # 5 -> L1; 4 -> L2; 3 -> L2 (4 < 5); 2 -> L1 (5 < 7); 2 -> L1 vs L2 (7 == 7: the lowest lane); 1 -> L2
    d_first = sorted(["d", "e"], key=ln.name_sha)
    assert got == [["a", d_first[0], d_first[1]], ["b", "c", "f"]]
    totals = [sum(dict(("abcdef"[i], w) for i, w in enumerate((5, 4, 3, 2, 2, 1)))[n] for n in lane) for lane in got]
    assert totals == [9, 8]


def test_weight_ties_are_broken_by_the_sha256_of_the_name():
    names = ["x", "y", "z", "w"]
    got = ln.deal(cases(*[(n, 1) for n in names]), 4)
    by_sha = sorted(names, key=lambda n: hashlib.sha256(n.encode()).hexdigest())
    assert got == [[n] for n in by_sha]                      # each to the lowest empty lane, in sha order


def test_more_lanes_than_cases_is_refused_naming_how_many_would_be_used():
    with pytest.raises(ln.LanesError, match="5 lanes for 3 cases would leave a lane empty; at most 3 lanes"):
        ln.deal(cases(("a", 1), ("b", 1), ("c", 1)), 5)
    assert all(ln.deal(cases(("a", 1), ("b", 1), ("c", 1)), 3))


@pytest.mark.parametrize("raw, want", [
    (b"{}", "a non-empty JSON list"),
    (b"[]", "a non-empty JSON list"),
    (b"not json", "not JSON"),
    (b'["a"]', "an object"),
    (b'[{"name": ""}]', "`name` is a non-empty string"),
    (b'[{"name": 3}]', "`name` is a non-empty string"),
    (b'[{"name": "a", "weight": 0}]', "`weight` is a number above 0"),
    (b'[{"name": "a", "weight": -1}]', "`weight` is a number above 0"),
    (b'[{"name": "a", "weight": "2"}]', "`weight` is a number above 0"),
    (b'[{"name": "a", "weight": true}]', "`weight` is a number above 0"),
    (b'[{"name": "a", "tags": []}]', "unknown member(s) ['tags']"),
    (b'[{"name": "a"}, {"name": "a", "weight": 2}]', "the name 'a' is given twice"),
])
def test_a_cases_file_of_the_wrong_shape_is_refused_by_name(raw, want):
    with pytest.raises(ln.LanesError, match=__import__("re").escape(want)):
        ln.parse_cases(raw, "cases.json")


def test_defaulted_weights_are_named():
    got, defaulted = ln.parse_cases(b'[{"name": "a"}, {"name": "b", "weight": 2.5}, {"name": "c"}]', "c.json")
    assert got == cases(("a", 1), ("b", 2.5), ("c", 1)) and defaulted == ["a", "c"]


def test_the_plan_reads_the_file_from_the_checkout_and_refuses_a_path_out_of_it(tmp_path):
    (tmp_path / "h").mkdir()
    (tmp_path / "h" / "c.json").write_text(json.dumps([{"name": f"e{i}", "weight": i + 1} for i in range(5)]),
                                           encoding="utf-8")
    s = su.validate("m4", {"cmd": "x {slice}", "report": "r.json", "format": "json", "cases": "h/c.json"})
    p = ln.plan(tmp_path, [s], 2)
    d = p["m4"]
    assert d["count"] == 5 and d["defaulted"] == [] and len(d["lanes"]) == 2
    assert d["cases_sha256"] == hashlib.sha256((tmp_path / "h" / "c.json").read_bytes()).hexdigest()
    assert sorted(n for lane in d["lanes"] for n in lane["names"]) == [f"e{i}" for i in range(5)]
    assert all(lane["sha256"] == hashlib.sha256(ln.slice_bytes(lane["names"])).hexdigest() for lane in d["lanes"])
    for bad in ("../c.json", str(tmp_path / "h" / "c.json"), "h/none.json"):
        s2 = su.validate("m4", {"cmd": "x", "report": "r", "format": "json", "cases": bad})
        with pytest.raises(ln.LanesError, match="suites.m4.cases"):
            ln.plan(tmp_path, [s2], 1)
    native = su.validate("m4", {"cmd": "x", "report": "r", "format": "native", "cases": "h/c.json"})
    with pytest.raises(ln.LanesError, match="format native does not"):
        ln.plan(tmp_path, [native], 1)


def test_a_lane_refuses_a_cases_file_that_changed_since_resolve(tmp_path):
    (tmp_path / "c.json").write_text('[{"name": "a"}, {"name": "b"}]', encoding="utf-8")
    s = su.validate("m4", {"cmd": "x", "report": "r", "format": "json", "cases": "c.json"})
    sl = ln.slices_for(ln.plan(tmp_path, [s], 2), 1)["m4"]
    assert ln.check_slice(tmp_path, "m4", sl) == ""
    assert "slice is not the one resolve dealt" in ln.check_slice(tmp_path, "m4", {**sl, "names": ["a", "b"]})
    (tmp_path / "c.json").write_text('[{"name": "a"}, {"name": "b"}, {"name": "c"}]', encoding="utf-8")
    assert "not the" in ln.check_slice(tmp_path, "m4", sl) and "resolve dealt" in ln.check_slice(tmp_path, "m4", sl)


# ── completeness ─────────────────────────────────────────────────────────────

def planned(*lanes_names):
    return [{"chunk": f"lane-{i}", "lane": i, "lanes": len(lanes_names),
             "slices": {"m4": {"names": list(names), "sha256": ln.slice_sha256(list(names))}}}
            for i, names in enumerate(lanes_names, start=1)]


def record(lane, *tests, lanes=2):
    return {"command": "suite", "verdict": "pass",
            "chunk": {"chunk": f"lane-{lane}", "lane": lane, "lanes": lanes, "slices": {"m4": {}}},
            "suites": [{"suite": "m4", "verdict": "pass",
                        "tests": [{"name": n, "verdict": v} for n, v in tests]}]}


def test_a_complete_battery_is_one_pass_row():
    rows = ln.completeness(planned(["a", "b"], ["c"]), {"s1.json": record(1, ("a", "pass"), ("b", "pass")),
                                                        "s2.json": record(2, ("c", "pass"))})
    assert rows == [{"file": "(cases m4)", "command": "cases", "verdict": "pass", "why": ""}]


def test_missing_duplicate_and_extra_names_are_each_an_error_by_name():
    rows = ln.completeness(planned(["a", "b"], ["c"]), {
        "s1.json": record(1, ("a", "pass"), ("a", "pass")),          # b missing, a twice in one lane
        "s2.json": record(2, ("c", "pass"), ("zz", "pass"))})        # zz is not a case
    whys = {r["why"] for r in rows}
    assert all(r["verdict"] == "error" for r in rows) and len(rows) == 3
    assert any("1 of 3 case(s) no lane reported: b" in w for w in whys)
    assert any("reported more than once: a (lane 1, lane 1)" in w for w in whys)
    assert any("not in its cases: zz" in w for w in whys)
    rows = ln.completeness(planned(["a"], ["c"]), {"s1.json": record(1, ("a", "pass")),
                                                   "s2.json": record(2, ("c", "pass"), ("a", "pass"))})
    assert [r["why"] for r in rows] == ["suite m4: case(s) reported more than once: a (lane 1, lane 2)",
                                        "suite m4: case(s) reported outside their lane's slice: a (by lane 2, dealt "
                                        "to lane 1)"]


def test_a_lane_with_no_record_leaves_its_names_missing():
    rows = ln.completeness(planned(["a", "b"], ["c"]), {"s1.json": record(1, ("a", "pass"), ("b", "pass"))})
    assert rows[0]["verdict"] == "error" and rows[0]["why"].endswith("no lane reported: c")


def test_a_skipped_case_is_present_but_unimplemented_never_a_pass():
    rows = ln.completeness(planned(["a"], ["c"]), {"s1.json": record(1, ("a", "unimplemented")),
                                                   "s2.json": record(2, ("c", "pass"))})
    assert [(r["verdict"], r["why"]) for r in rows] == [
        ("unimplemented", "suite m4: every case was reported; skipped (not a pass): a")]


def test_records_without_slices_do_not_count():
    other = record(1, ("a", "pass"))
    other["chunk"] = {"chunk": "all"}
    rows = ln.completeness(planned(["a"]), {"m.json": other})
    assert rows[0]["verdict"] == "error" and "no lane reported: a" in rows[0]["why"]


def test_a_slice_slot_without_cases_and_a_bad_cases_member_are_refused_by_name():
    with pytest.raises(su.SuiteError, match=r"`\{slice\}` is this lane's share of the suite's `cases`"):
        su.validate("m4", {"cmd": "run {slice}", "report": "r", "format": "json"})
    with pytest.raises(su.SuiteError, match="`cases` is the path"):
        su.validate("m4", {"cmd": "run", "report": "r", "format": "json", "cases": ""})
    assert su.validate("m4", {"cmd": "run {lane} {lanes}", "report": "r", "format": "json"}).cases == ""


def test_a_case_reported_by_a_lane_it_was_not_dealt_to_is_an_error_by_name():
    """Completeness is over the union of the lanes: lane 1 running lane 2's case while lane 2 reports nothing would
    otherwise pass."""
    rows = ln.completeness(planned(["a", "b"], ["c"]), {"s1.json": record(1, ("a", "pass"), ("b", "pass"),
                                                                          ("c", "pass")),
                                                        "s2.json": record(2)})
    assert [(r["verdict"], r["why"]) for r in rows] == [
        ("error", "suite m4: case(s) reported outside their lane's slice: c (by lane 1, dealt to lane 2)")]
