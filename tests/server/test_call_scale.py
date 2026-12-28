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
