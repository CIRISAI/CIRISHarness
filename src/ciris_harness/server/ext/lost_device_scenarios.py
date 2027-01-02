"""0.7.14: a device somebody has lost is taken off by their others. Alice has a computer (the device she began with), a tablet and a phone; she is in a group with bob. Each device counts once: two of three agree at once, one alone takes a day.

  HARNESS_FAKETIME   libfaketime.so.1, for the scenes in which a day passes
"""
from __future__ import annotations

import os
import time
from typing import Any, Dict, List, Optional

from ciris_harness.server.ext.media_scenarios import add_device_lean, admit, found_room
from ciris_harness.server.mesh import MeshError
from ciris_harness.server.scenarios import Ctx

LIB = os.environ.get("HARNESS_FAKETIME", "")


def _reads(ctx: Ctx, tag: str, room: str, say: Any, readers: List[Any], word: str, secs: float) -> Dict[str, Any]:
    st = say.say(room, word)[0]
    t0, got = time.monotonic(), {}
    while time.monotonic() - t0 < secs and len(got) < len(readers):
        for n in readers:
            if n.name not in got and word in str(n.messages(room)):
                got[n.name] = round(time.monotonic() - t0, 1)
        time.sleep(1)
    ctx.step(f"lost:{tag}", proves=f"{say.name} writes, who reads it", status=st, read_after=got, not_read=[n.name for n in readers if n.name not in got])
    return got


def _list(ctx: Ctx, tag: str, who: Any, say: bool = True) -> List[Dict[str, Any]]:
    st, ans = who.api("GET", "/v1/self/devices")
    ds = (ans or {}).get("devices", []) if isinstance(ans, dict) else []
    if say:
        ctx.step(f"lost:list:{tag}", on=who.name, status=st, needed=(ans or {}).get("needed") if isinstance(ans, dict) else None, answer=None if st == 200 else str(ans)[:400],
                 devices=[{k: (v[-8:] if k in ("key", "node") and v else v) for k, v in d.items() if k in ("key", "node", "this_device", "first", "can_remove", "if_asked", "device_class", "removal")} for d in ds])
    return ds


def _of(ds: List[Dict[str, Any]], node: str) -> Optional[Dict[str, Any]]:
    return next((d for d in ds if d.get("node") == node), None)


def _same_keys(ctx: Ctx, tag: str, devs: List[Any]) -> None:
    """Every device shows each device with the key that device itself says is its own."""
    own = {x.name: sorted((_of(_list(ctx, "", x, say=False), x.node_key_id) or {}).get("keys", [])) for x in devs}
    wrong = []
    for x in devs:
        ds = _list(ctx, "", x, say=False)
        wrong += [f"{x.name} shows {y.name} with {[k[-8:] for k in (_of(ds, y.node_key_id) or {}).get('keys', [])]}, its own {[k[-8:] for k in own[y.name]]}"
                  for y in devs if sorted((_of(ds, y.node_key_id) or {}).get("keys", [])) != own[y.name] or not own[y.name]]
    ctx.step(f"lost:same_keys:{tag}", wrong=wrong)
    if wrong:
        ctx.step.fail("lost:keys_NOT", "; ".join(wrong), devs, r"own_devices|WARN")


def _ready(ctx: Ctx, others: List[Any], word: str):
    """Alice, bob and carol know each other; alice's devices are added and read the group."""
    n = ctx.mesh.nodes
    a1, b, c = (n[k] for k in ("alice", "bob", "carol"))
    for x in (a1, b, c):
        x.api("POST", "/v1/federation/announce", {})
    codes = {x.name: (x.api("GET", "/v1/self/contact-code")[1] or {}).get("code") for x in (a1, b, c)}
    for x, y in ((a1, b), (b, a1), (a1, c), (c, a1), (b, c), (c, b)):
        x.api("POST", "/v1/contacts", {"key_id": codes[y.name]})
    time.sleep(12)
    ctx.step("lost:added", secs=[add_device_lean(ctx, a1, x) for x in others])
    # As a phone that gets push is: then its ownership is signed and in force twice.
    ctx.step("lost:announced", status=[x.api("POST", "/v1/federation/announce", {})[0] for x in others])
    time.sleep(12)
    if not _list(ctx, "early", a1):
        raise MeshError("the devices don't read")
    _same_keys(ctx, "early", [a1, *others])
    room = found_room(ctx, "lost", [a1, b])
    if len(_reads(ctx, "before", room, b, [a1, *others], word, 150)) < 1 + len(others):
        raise MeshError("not all of alice's devices read the group before, so this proves nothing")
    return a1, b, c, room


def _press(ctx: Ctx, who: Any, d: Dict[str, Any]) -> Dict[str, Any]:
    if not d.get("key"):
        raise MeshError("the device is not in the list")
    st, ans = who.api("POST", f"/v1/self/devices/{d['key']}/remove", {})
    ctx.step("lost:press", on=who.name, key=d["key"][-8:], status=st, answer=str(ans)[:400])
    return ans if isinstance(ans, dict) else {}


def _a_day(ctx: Ctx, nodes: List[Any], days: int, off: Any = None) -> None:
    """The nodes start again a day later by their wall clock."""
    if not os.path.isfile(LIB):
        raise MeshError("set HARNESS_FAKETIME to libfaketime.so.1: without it no day passes, and this proves nothing")
    for x in nodes:
        x.stop()
    for x in [*nodes, *([off] if off is not None else [])]:
        x.env = {**(x.env or {}), "LD_PRELOAD": LIB, "FAKETIME": f"+{25 * days}h", "FAKETIME_DONT_FAKE_MONOTONIC": "1"}
    for x in nodes:
        x.start()


def _gone(ctx: Ctx, who: Any, node: str, secs: float) -> bool:
    """Off the list, and in no room any more, as `who` tells it."""
    t0 = time.monotonic()
    while time.monotonic() - t0 < secs:
        ds = _list(ctx, "", who, say=False)
        if ds and _of(ds, node) is None:
            ctx.step("lost:off", on=who.name, secs=round(time.monotonic() - t0, 1))
            return True
        time.sleep(3)
    _list(ctx, "still_there", who)
    return False


def _afterwards(ctx: Ctx, tag: str, room: str, b: Any, c: Any, rest: List[Any], lost: Any, asker: Any) -> List[str]:
    time.sleep(45)
    after = _reads(ctx, f"{tag}_after", room, b, rest, "after the removal", 90)
    late = _reads(ctx, f"{tag}_lost", room, b, [lost], "not for the lost one", 45)
    w = _reads(ctx, f"{tag}_writes", room, rest[0], [b, *rest[1:]], "from who is left", 90)
    bad = [x for x, is_bad in (("a device that stayed can't read", len(after) < len(rest)), ("the lost one still reads", bool(late)), ("who is left can't write", len(w) < len(rest))) if is_bad]
    try:
        admit(ctx, f"{tag}3", room, asker, c, [asker, b])
        x = _reads(ctx, f"{tag}_third", room, b, [*rest, c], "for all who are left", 90)
        if len(x) < len(rest) + 1:
            bad.append("the third person, or a device that stayed, can't read")
        if _reads(ctx, f"{tag}_lost2", room, c, [lost], "nor this", 30):
            bad.append("the lost one reads the third person")
    except MeshError as e:
        bad.append(f"no third person gets in: {str(e)[:160]}")
    return bad


def stage_two_agree(ctx: Ctx) -> None:
    """Computer and tablet take the lost phone off, at once."""
    n = ctx.mesh.nodes
    a2, a3 = n["tablet"], n["phone"]
    a1, b, c, room = _ready(ctx, [a2, a3], "before the loss")
    d = _of(_list(ctx, "start", a1), a3.node_key_id) or {}
    bad = [] if len(_list(ctx, "tablet", a2)) == 3 else ["the tablet doesn't list three devices"]
    first = _press(ctx, a1, d)
    if first.get("state") != "waiting":
        bad.append("one alone: no day was begun")
    time.sleep(10)
    _list(ctx, "asked", a2)
    st, ans = a3.api("GET", "/v1/self/removal-requests")
    ctx.step("lost:told", on="phone", status=st, answer=str(ans)[:300])
    second = _press(ctx, a2, d)
    if second.get("state") != "removed":
        bad.append("two of three did not take it off at once")
    for x in (a1, a2):
        if not _gone(ctx, x, a3.node_key_id, 90):
            bad.append(f"still on the list of {x.name}")
    bad += _afterwards(ctx, "two", room, b, c, [a1, a2], a3, a1)
    if bad:
        ctx.step.fail("lost:two_NOT", "; ".join(bad), [a1, a2, a3], r"removal|refus|WARN")


def stage_alone(ctx: Ctx) -> None:
    """The computer alone takes the lost phone off: a day. The phone stays on all the while."""
    n = ctx.mesh.nodes
    a3 = n["phone"]
    a1, b, c, room = _ready(ctx, [a3], "before the loss")
    d = _of(_list(ctx, "start", a1), a3.node_key_id) or {}
    bad = []
    if _press(ctx, a1, d).get("state") != "waiting":
        bad.append("no day was begun")
    time.sleep(70)
    if _of(_list(ctx, "minute_later", a1), a3.node_key_id) is None:
        bad.append("one device alone took it off without the day")
    if not _reads(ctx, "alone_day", room, b, [a3], "within the day", 60):
        ctx.step("lost:note", says="the phone reads nothing within the day")
    _a_day(ctx, [a1, b, c, a3], 1)
    if not _gone(ctx, a1, a3.node_key_id, 200):
        bad.append("still on the list after the day")
    bad += _afterwards(ctx, "alone", room, b, c, [a1], a3, a1)
    if bad:
        ctx.step.fail("lost:alone_NOT", "; ".join(bad), [a1, a3], r"removal|refus|WARN")


def stage_first_lost(ctx: Ctx) -> None:
    """The computer alice began with is the lost one. Her phone takes it off after a day, and goes on for her: reads, writes, takes in a third person and a new device."""
    n = ctx.mesh.nodes
    a2, a3 = n["tablet"], n["phone"]
    a1, b, c, room = _ready(ctx, [a3], "before the loss")
    d = _of(_list(ctx, "start", a3), a1.node_key_id)
    if d is None:
        ctx.step.fail("lost:first_NOT", "the phone can't tell which device the person began with", [a3], r"WARN")
        return
    bad = []
    if _press(ctx, a3, d).get("state") != "waiting":
        bad.append("no day was begun")
    time.sleep(70)
    a1.stop()
    _a_day(ctx, [b, c, a3, a2], 1, a1)
    if not _gone(ctx, a3, a1.node_key_id, 200):
        bad.append("still on the list after the day")
    a1.start()
    time.sleep(20)
    bad += _afterwards(ctx, "first", room, b, c, [a3], a1, a3)
    _list(ctx, "before_new", a3)
    try:
        ctx.step("lost:new_device", asked_by="phone", secs=add_device_lean(ctx, a3, a2))
    except MeshError as e:
        bad.append(f"no new device can be added from the phone: {str(e)[:200]}")
    if bad:
        ctx.step.fail("lost:first_NOT", "; ".join(bad), [a1, a3], r"removal|refus|WARN")


def stage_objects(ctx: Ctx) -> None:
    """The phone isn't lost: its person says so on it, and it stays. Then the computer takes its request back."""
    n = ctx.mesh.nodes
    a3 = n["phone"]
    a1, b, _, room = _ready(ctx, [a3], "before")
    d = _of(_list(ctx, "start", a1), a3.node_key_id) or {}
    _press(ctx, a1, d)
    ans: Any = {}
    for _ in range(20):
        ans = a3.api("GET", "/v1/self/removal-requests")[1]
        if (ans or {}).get("requests"):
            break
        time.sleep(3)
    ctx.step("lost:told", on="phone", answer=str(ans)[:300])
    bad = []
    for r in (ans or {}).get("requests", []):
        st, said = a3.api("POST", f"/v1/self/removal-requests/{r['request']}/object", {})
        ctx.step("lost:objects", status=st, answer=str(said)[:300])
    time.sleep(15)
    st, now = a1.api("GET", f"/v1/self/devices/{d['key']}/removal")
    ctx.step("lost:objected", status=st, answer=str(now)[:300])
    if (now or {}).get("state") != "objected":
        bad.append("the objection is not told on the other device")
    _a_day(ctx, [a1, b, a3], 1)
    time.sleep(100)
    _gone(ctx, a1, "nobody", 60)  # its list reads again
    if _of(_list(ctx, "day_later", a1), a3.node_key_id) is None:
        bad.append("taken off although its person objected")
    if len(_reads(ctx, "objects_after", room, b, [a1, a3], "a day later", 90)) < 2:
        bad.append("a device doesn't read a day later")
    if len(_reads(ctx, "objects_writes", room, a3, [a1, b], "the phone writes", 90)) < 2:
        bad.append("the phone can't write")
    st, ans = a1.api("DELETE", f"/v1/self/devices/{d['key']}/removal")
    ctx.step("lost:taken_back", status=st, answer=str(ans)[:200])
    time.sleep(8)
    left = _of(_list(ctx, "taken_back", a1), a3.node_key_id)
    if left is None or left.get("removal") is not None:
        bad.append("the request stands although it was taken back")
    if bad:
        ctx.step.fail("lost:objects_NOT", "; ".join(bad), [a1, a3], r"removal|refus|WARN")


def stage_off_all_day(ctx: Ctx) -> None:
    """The lost phone is switched off while the day runs, and somebody switches it on afterwards: it hasn't heard of its removal and may sign something by itself. It has to end up off the list all the same, with no further press."""
    n = ctx.mesh.nodes
    a3 = n["phone"]
    a1, b, c, room = _ready(ctx, [a3], "before the loss")
    a3.stop()
    d = _of(_list(ctx, "start", a1), a3.node_key_id) or {}
    bad = []
    if _press(ctx, a1, d).get("state") != "waiting":
        bad.append("no day was begun")
    time.sleep(20)
    _a_day(ctx, [a1, b, c], 1, a3)
    if not _gone(ctx, a1, a3.node_key_id, 200):
        bad.append("still on the list after the day")
    time.sleep(10)
    a3.start()
    time.sleep(90)
    back = _of(_list(ctx, "switched_on", a1), a3.node_key_id)
    late = _reads(ctx, "off_day_lost", room, b, [a3], "for who is switched on", 45)
    ctx.step("lost:came_back", on_the_list_again=back is not None, reads=bool(late))
    if back is not None:
        time.sleep(640)  # the computer looks again every ten minutes
        _list(ctx, "looked_again", a1)
        _a_day(ctx, [a1, b, c, a3], 2)
        if not _gone(ctx, a1, a3.node_key_id, 200):
            bad.append("the phone came back on the list and stays there")
    bad += _afterwards(ctx, "off_day", room, b, c, [a1], a3, a1)
    if bad:
        ctx.step.fail("lost:off_day_NOT", "; ".join(bad), [a1, a3], r"removal|refus|WARN")


def stage_call(ctx: Ctx) -> None:
    """Whoever holds the lost phone is in a call with bob when alice's other two devices take it off. Does it still hear him, does he still hear it, and can it join again?"""
    from ciris_harness.server.ext import media_scenarios as m
    from ciris_harness.server.mediastream import Shape
    n = ctx.mesh.nodes
    a2, a3 = n["tablet"], n["phone"]
    a1, b, c, room = _ready(ctx, [a2, a3], "before the loss")
    d = _of(_list(ctx, "start", a1), a3.node_key_id) or {}
    bad = []
    call = m._two_streaming(ctx, "lostcall", room, [b, a3], Shape())
    try:
        m.stream_for(5)
        _press(ctx, a1, d)
        time.sleep(6)
        if _press(ctx, a2, d).get("state") != "removed":
            bad.append("two of three did not take it off at once")
        call.trace.mark("removed")
        m.stream_for(20)
        call.trace.mark("later")
        m.stream_for(15)
        out = m.after_out(call, a3.name, "removed")
        late = m.after_out(call, a3.name, "later")
        ctx.step("lost:call_after", first_20_s=out, after_20_s=late, socket_ended=call.members[a3.name].ended)
        if late["frames_received_after"] or any(late["its_frames_heard_after"].values()):
            bad.append("20 s after its removal the phone is still in the call")
        call.close()
        st, ans = a3.api("POST", f"/v1/chat/{room}/call", {"video": False})
        ctx.step("lost:call_again", status=st, answer=str(ans)[:300])
        st, _ = a1.api("POST", f"/v1/chat/{room}/call", {"video": False, "alert": "ring"})
        call2 = m._two_streaming(ctx, "lostcall2", room, [a1, b], Shape())
        call2.close()
    finally:
        call.close()
    if bad:
        ctx.step.fail("lost:call_NOT", "; ".join(bad), [a1, a2, a3, b], r"removal|call|leg|refus|WARN")


STAGES = {"lost_call": stage_call, "lost_off_all_day": stage_off_all_day, "lost_two_agree": stage_two_agree, "lost_alone": stage_alone, "lost_first": stage_first_lost, "lost_objects": stage_objects}
_N = [{"id": "canonical", "canonical": True, "claim": True}, {"id": "alice"}, {"id": "bob"}, {"id": "carol"}, {"id": "tablet", "claim": False}, {"id": "phone", "claim": False}]
TOPOLOGIES = {"three-devices-hub-14": {"nodes": _N}}
SCENARIOS = {k: ("three-devices-hub-14", ["boot", "claim", k]) for k in STAGES}
PLANS = {k: "a lost device is taken off" for k in SCENARIOS}
