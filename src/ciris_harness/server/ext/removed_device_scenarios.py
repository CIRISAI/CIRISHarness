"""Alice has three devices and a group with bob. Two of her devices remove the third. Then carol joins the group. Does carol read what is written after, do all who are left, and does the removed device read nothing more?"""
from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any, Dict, List

from ciris_harness.server import store_rows as sr
from ciris_harness.server.ext.media_scenarios import add_device_lean, admit, found_room
from ciris_harness.server.mesh import MeshError
from ciris_harness.server.scenarios import Ctx


def _keys(n: Any, person: str) -> List[str]:
    """The person's device keys, from the node's store: no route lists them (2026-12-28)."""
    out: List[str] = []
    for r in sr.statements(n.home):
        k = r["occurrence_key_id"]
        if r["family"] == "identity:occurrence" and r["identity_key_id"] == person and k and k not in out:
            out.append(k)
    return out


def _reads(ctx: Ctx, tag: str, room: str, say: Any, readers: List[Any], word: str, secs: float) -> Dict[str, Any]:
    st = say.say(room, word)[0]
    t0, got = time.monotonic(), {}
    while time.monotonic() - t0 < secs and len(got) < len(readers):
        for n in readers:
            if n.name not in got and word in str(n.messages(room)):
                got[n.name] = round(time.monotonic() - t0, 1)
        time.sleep(1)
    ctx.step(f"rdev:{tag}", proves=f"{say.name} writes, who reads it", status=st, read_after=got, not_read=[n.name for n in readers if n.name not in got])
    return got


def stage_removed_device(ctx: Ctx) -> None:
    n = ctx.mesh.nodes
    a1, b, c, a2, a3 = (n[k] for k in ("alice", "bob", "carol", "tablet", "phone"))
    for x in (a1, b, c):
        x.api("POST", "/v1/federation/announce", {})
    codes = {x.name: (x.api("GET", "/v1/self/contact-code")[1] or {}).get("code") for x in (a1, b, c)}
    for x, y in ((a1, b), (b, a1), (a1, c), (c, a1), (b, c), (c, b)):
        x.api("POST", "/v1/contacts", {"key_id": codes[y.name]})
    time.sleep(12)
    before = set(_keys(a1, a1.person))
    took = [add_device_lean(ctx, a1, a2)]
    with2 = set(_keys(a1, a1.person))
    took.append(add_device_lean(ctx, a1, a3))
    time.sleep(5)
    all3 = set(_keys(a1, a1.person))
    ctx.step("rdev:devices", secs=took, new_with_tablet=[k[-8:] for k in with2 - before], new_with_phone=[k[-8:] for k in all3 - with2])
    room = found_room(ctx, "rdev", [a1, b])
    if len(_reads(ctx, "before", room, b, [a1, a2, a3], "before the removal", 120)) < 3:
        raise MeshError("not all of alice's devices read the group before the removal, so this proves nothing")
    gone = False
    lib = os.environ.get("HARNESS_FAKETIME")  # one device asks, and a day goes by for everybody
    for key in sorted(all3 - with2):
        for who in ((a1,) if lib else (a1, a2)):
            st, ans = (0, {}) if os.environ.get("HARNESS_NO_REMOVE") else who.api("POST", f"/v1/self/devices/{key}/remove", {})
            ctx.step(f"rdev:remove:{who.name}", key=key[-8:], status=st, answer=str(ans)[:260])
            time.sleep(6)
            gone = gone or (isinstance(ans, dict) and ans.get("state") == "removed")
        if lib:
            time.sleep(20)
            for x in (a1, b, c, a2, a3):
                x.stop()
                x.env = {**(x.env or {}), "LD_PRELOAD": lib, "FAKETIME": os.environ.get("HARNESS_SHIFT", "+25h"), "FAKETIME_DONT_FAKE_MONOTONIC": "1"}
            for x in (a1, b, c, a2, a3):
                x.start()
            t0 = time.monotonic()
            while time.monotonic() - t0 < 100:
                st, ans = a1.api("GET", f"/v1/self/devices/{key}/removal")
                if isinstance(ans, dict) and ans.get("state") == "removed":
                    break
                time.sleep(5)
            ctx.step("rdev:a_day_later", secs=round(time.monotonic() - t0), status=st, answer=str(ans)[:260])
            if not os.environ.get("HARNESS_NO_REMOVE") and (ans or {}).get("state") != "removed":
                st, ans = a1.api("POST", f"/v1/self/devices/{key}/remove", {})
                ctx.step("rdev:pressed_again", status=st, answer=str(ans)[:260])
                time.sleep(10)
        st, ans = a1.api("GET", f"/v1/self/devices/{key}/removal")
        gone = gone or (isinstance(ans, dict) and ans.get("state") == "removed")
        ctx.step("rdev:stands", key=key[-8:], status=st, answer=str(ans)[:260])
    if not gone and not os.environ.get("HARNESS_NO_REMOVE"):
        ctx.step.fail("rdev:removed_NOT", "two of three devices did not remove the third", [a1, a2], r"removal|remove")
    time.sleep(20)
    after = _reads(ctx, "after_removal", room, b, [a1, a2], "after the removal", 90)
    late = _reads(ctx, "removed_reads", room, b, [a3], "not for the removed one", 40)
    joined = None
    try:
        joined = admit(ctx, "rdev3", room, a1, c, [a1, b])
    except MeshError as e:
        ctx.step.fail("rdev:third_NOT", f"the third person never got in after a device was removed: {e}", [a1, b, c], r"propos|accept|widening|epoch|mls|trusted|refus|WARN")
    if joined is not None:
        x = _reads(ctx, "third_reads", room, b, [a1, a2, c], "for all who are left", 90)
        y = _reads(ctx, "third_writes", room, c, [a1, a2, b], "from the third", 90)
        if len(x) < 3 or len(y) < 3:
            ctx.step.fail("rdev:reads_NOT", "somebody who is in the group can't read after a device was removed", [a1, a2, b, c], r"epoch|mls|grant|refus|WARN|seat")
    if len(after) < 2:
        ctx.step.fail("rdev:after_NOT", "a device that stayed can't read after the removal", [a1, a2, b], r"epoch|mls|grant|refus|WARN")
    if late:
        ctx.step.fail("rdev:still_NOT", "the removed device still reads", [a3], r"epoch|grant")


def stage_added_from_second(ctx: Ctx) -> None:
    """Alice's tablet is added from her first device, her phone from the tablet (HARNESS_FROM_FIRST=1: from the first, the control). Does the phone become a device of hers that reads the group?"""
    n = ctx.mesh.nodes
    a1, b, a2, a3 = (n[k] for k in ("alice", "bob", "tablet", "phone"))
    for x in (a1, b):
        x.api("POST", "/v1/federation/announce", {})
    codes = {x.name: (x.api("GET", "/v1/self/contact-code")[1] or {}).get("code") for x in (a1, b)}
    for x, y in ((a1, b), (b, a1)):
        x.api("POST", "/v1/contacts", {"key_id": codes[y.name]})
    time.sleep(12)
    ctx.step("add2:tablet", secs=add_device_lean(ctx, a1, a2))
    room = found_room(ctx, "add2", [a1, b])
    if len(_reads(ctx, "add2_before", room, b, [a1, a2], "before the phone", 120)) < 2:
        raise MeshError("the tablet doesn't read the group, so this proves nothing about the phone")
    frm = a1 if os.environ.get("HARNESS_FROM_FIRST") else a2
    err = None
    try:
        ctx.step("add2:phone", asked_by=frm.name, secs=add_device_lean(ctx, frm, a3))
    except MeshError as e:
        err = str(e)[:300]
        ctx.step("add2:phone", asked_by=frm.name, refused=err)
    time.sleep(20)
    keys = {x.name: [k[-8:] for k in _keys(x, a1.person)] for x in (a1, b, a2, a3)}
    ctx.step("add2:keys", proves="which of alice's device keys each node has heard of", keys=keys)
    got = _reads(ctx, "add2_after", room, b, [a1, a2, a3], "after the phone", 150)
    if "phone" not in got:
        ctx.step.fail("add2:phone_NOT", f"a device added from {frm.name} doesn't read the group: {err}", [a1, a2, a3, b], r"add-device|occurrence|roster|refus|seat|WARN")


def stage_first_is_lost(ctx: Ctx) -> None:
    """The device alice began with is the lost one. Her tablet takes it off the list, a day passes. Can the tablet go on for her: read, write, and take in a new device?"""
    n = ctx.mesh.nodes
    a1, b, a2, a3 = (n[k] for k in ("alice", "bob", "tablet", "phone"))
    lib = os.environ["HARNESS_FAKETIME"]
    for x in (a1, b):
        x.api("POST", "/v1/federation/announce", {})
    codes = {x.name: (x.api("GET", "/v1/self/contact-code")[1] or {}).get("code") for x in (a1, b)}
    for x, y in ((a1, b), (b, a1)):
        x.api("POST", "/v1/contacts", {"key_id": codes[y.name]})
    time.sleep(12)
    held = set(_keys(a1, a1.person))
    ctx.step("lost1:tablet", secs=add_device_lean(ctx, a1, a2), first=[k[-8:] for k in held], person=a1.person[-8:])
    room = found_room(ctx, "lost1", [a1, b])
    if len(_reads(ctx, "lost1_before", room, b, [a1, a2], "before the loss", 120)) < 2:
        raise MeshError("the tablet doesn't read the group, so this proves nothing")
    # The first device holds two keys of the list: its own device key and the key the person began with.
    targets = [k for k in sorted(held) if k != a1.person] + [a1.person]
    for key in targets:
        st, ans = a2.api("POST", f"/v1/self/devices/{key}/remove", {})
        ctx.step("lost1:remove", asked_by="tablet", key=key[-8:], status=st, answer=str(ans)[:300])
    time.sleep(20)
    a1.stop()  # lost: it is off from here on, and comes back in somebody's hands
    off: List[str] = []
    for day in range(1, 5):
        for x in (b, a2, a3):
            x.stop()
        for x in (a1, b, a2, a3):
            x.env = {**(x.env or {}), "LD_PRELOAD": lib, "FAKETIME": f"+{25 * day}h", "FAKETIME_DONT_FAKE_MONOTONIC": "1"}
        for x in (b, a2, a3):
            x.start()
        time.sleep(30)
        for key in targets:
            if key in off:
                continue
            st, ans = a2.api("POST", f"/v1/self/devices/{key}/remove", {})
            ctx.step("lost1:days_later", days=day, key=key[-8:], status=st, answer=str(ans)[:300])
            if isinstance(ans, dict) and ans.get("state") == "removed":
                off.append(key)
            time.sleep(8)
        if len(off) == len(targets):
            break
    ctx.step("lost1:off", removed=[k[-8:] for k in off], still_on=[k[-8:] for k in targets if k not in off])
    x = _reads(ctx, "lost1_reads", room, b, [a2], "after the loss", 90)
    y = _reads(ctx, "lost1_writes", room, a2, [b], "the tablet writes", 90)
    err = None
    try:
        ctx.step("lost1:new_device", asked_by="tablet", secs=add_device_lean(ctx, a2, a3))
    except MeshError as e:
        err = str(e)[:300]
        ctx.step("lost1:new_device", asked_by="tablet", refused=err)
    a1.start()
    time.sleep(20)
    late = _reads(ctx, "lost1_finder", room, b, [a1], "not for the finder", 40)
    bad = [w for w, is_bad in (("not every key of the lost device came off", len(off) < len(targets)), ("the tablet doesn't read", not x), ("the tablet can't write", not y), (f"no new device can be taken in: {err}", err), ("the lost device still reads", late)) if is_bad]
    if bad:
        ctx.step.fail("lost1:NOT", "; ".join(bad), [a2, b, a1], r"removal|remove|add-device|refus|WARN")


def stage_lost_but_on(ctx: Ctx) -> None:
    """The lost phone stays on for the whole day, as a stolen one would. Its own upkeep signs rows, and each row the phone signs may start the day anew. Does the removal land?

    All clocks read one file, so they move together: ten minutes every four seconds.
    """
    n = ctx.mesh.nodes
    a1, b, a2, a3 = (n[k] for k in ("alice", "bob", "tablet", "phone"))
    lib, clock = os.environ["HARNESS_FAKETIME"], Path(str(a1.log_path)).parent.parent / "clock"
    clock.write_text("+0s\n")
    every = [ctx.mesh.nodes[k] for k in ctx.mesh.nodes if k != "carol"]
    for x in every:
        x.stop()
        x.env = {**(x.env or {}), "LD_PRELOAD": lib, "FAKETIME_TIMESTAMP_FILE": str(clock), "FAKETIME_CACHE_DURATION": "1", "FAKETIME_DONT_FAKE_MONOTONIC": "1"}
    for x in every:
        x.start()
    time.sleep(8)
    for x in (a1, b):
        x.api("POST", "/v1/federation/announce", {})
    codes = {x.name: (x.api("GET", "/v1/self/contact-code")[1] or {}).get("code") for x in (a1, b)}
    for x, y in ((a1, b), (b, a1)):
        x.api("POST", "/v1/contacts", {"key_id": codes[y.name]})
    time.sleep(12)
    add_device_lean(ctx, a1, a2)
    two = set(_keys(a1, a1.person))
    add_device_lean(ctx, a1, a3)
    time.sleep(5)
    (key,) = set(_keys(a1, a1.person)) - two
    room = found_room(ctx, "lost2", [a1, b])
    if len(_reads(ctx, "lost2_before", room, b, [a1, a2, a3], "before the loss", 120)) < 3:
        raise MeshError("the phone doesn't read the group, so this proves nothing")
    time.sleep(30)

    def by_phone() -> Dict[str, int]:
        """What the phone's own key has signed, by family, as alice's node holds it."""
        out: Dict[str, int] = {}
        for r in sr.statements(a1.home):
            if key in (r["iss"], r["author"]):
                out[str(r["family"])] = out.get(str(r["family"]), 0) + 1
        return out

    signed0 = by_phone()
    st, ans = a1.api("POST", f"/v1/self/devices/{key}/remove", {})
    ctx.step("lost2:remove", key=key[-8:], status=st, answer=str(ans)[:300], signed_by_the_phone=signed0)
    hours, seen, until = 0.0, "", None
    while hours < float(os.environ.get("HARNESS_HOURS", "50")):
        hours += 1 / 6
        clock.write_text(f"+{int(hours * 3600)}s\n")
        time.sleep(4)
        if int(hours * 6) % 6:
            continue
        st, ans = a1.api("GET", f"/v1/self/devices/{key}/removal")
        state = str((ans or {}).get("state")) if isinstance(ans, dict) else str(st)
        now_until = (ans or {}).get("until_ms") if isinstance(ans, dict) else None
        if state != seen or now_until != until:
            ctx.step("lost2:state", after_hours=round(hours, 1), state=state, answer=str(ans)[:260], signed_by_the_phone=by_phone())
        seen, until = state, now_until
        if state == "to_land":
            st, ans = a1.api("POST", f"/v1/self/devices/{key}/remove", {})
            ctx.step("lost2:pressed", after_hours=round(hours, 1), status=st, answer=str(ans)[:260])
        if state == "removed":
            break
    ctx.step("lost2:end", after_hours=round(hours, 1), state=seen, signed_by_the_phone=by_phone())
    if seen != "removed":
        ctx.step.fail("lost2:NOT", f"after {hours:.0f} hours a phone that stayed on is still on the list: {seen}", [a1, a3], r"removal|objection|refus|WARN")


def stage_removed_by_two(ctx: Ctx) -> None:
    """The phone is taken off at once, by a yes from more than half of the keys: with a tablet it takes the press on both others, without one (HARNESS_TWO=1) the first device's two keys do. Then a third person joins."""
    n = ctx.mesh.nodes
    a1, b, c, a2, a3 = (n[k] for k in ("alice", "bob", "carol", "tablet", "phone"))
    two = bool(os.environ.get("HARNESS_TWO"))
    for x in (a1, b, c):
        x.api("POST", "/v1/federation/announce", {})
    codes = {x.name: (x.api("GET", "/v1/self/contact-code")[1] or {}).get("code") for x in (a1, b, c)}
    for x, y in ((a1, b), (b, a1), (a1, c), (c, a1), (b, c), (c, b)):
        x.api("POST", "/v1/contacts", {"key_id": codes[y.name]})
    time.sleep(12)
    if not two:
        add_device_lean(ctx, a1, a2)
    rest = [a1] if two else [a1, a2]
    before = set(_keys(a1, a1.person))
    add_device_lean(ctx, a1, a3)
    time.sleep(5)
    (key,) = set(_keys(a1, a1.person)) - before
    room = found_room(ctx, "by2", [a1, b])
    if len(_reads(ctx, "by2_before", room, b, [*rest, a3], "before the removal", 120)) < len(rest) + 1:
        raise MeshError("not all of alice's devices read the group, so this proves nothing")
    state = None
    for who in ([a1] if two else [a2, a1]):
        st, ans = who.api("POST", f"/v1/self/devices/{key}/remove", {})
        state = (ans or {}).get("state") if isinstance(ans, dict) else None
        ctx.step("by2:press", on=who.name, status=st, answer=str(ans)[:300])
        time.sleep(12)
    t0 = time.monotonic()
    while state != "removed" and time.monotonic() - t0 < 60:
        st, ans = a1.api("GET", f"/v1/self/devices/{key}/removal")
        state = (ans or {}).get("state") if isinstance(ans, dict) else None
        time.sleep(3)
    ctx.step("by2:stands", state=state, secs=round(time.monotonic() - t0, 1), answer=str(ans)[:200])
    after = _reads(ctx, "by2_after", room, b, rest, "after the removal", 90)
    late = _reads(ctx, "by2_removed", room, b, [a3], "not for the removed one", 40)
    joined = None
    try:
        joined = admit(ctx, "by2b", room, a1, c, [a1, b])
    except MeshError as e:
        ctx.step("by2:third", refused=str(e)[:200])
    x = _reads(ctx, "by2_third", room, b, [*rest, c], "for all who are left", 90) if joined is not None else {}
    bad = [w for w, is_bad in (("it isn't off the list", state != "removed"), ("a device that stayed can't read", len(after) < len(rest)), ("the third can't read", len(x) < len(rest) + 1), ("the removed one still reads", late)) if is_bad]
    if bad:
        ctx.step.fail("by2:NOT", "; ".join(bad), [a1, a2, a3], r"removal|refus|WARN")


STAGES = {"removed_by_two": stage_removed_by_two, "lost_but_on": stage_lost_but_on, "first_is_lost": stage_first_is_lost, "removed_device": stage_removed_device, "added_from_second": stage_added_from_second}
_N = [{"id": "alice"}, {"id": "bob"}, {"id": "carol"}, {"id": "tablet", "claim": False}, {"id": "phone", "claim": False}]
TOPOLOGIES = {
    "three-devices": {"nodes": _N},  # nothing in between: after a restart a person's own devices don't find each other here
    "three-devices-hub": {"nodes": [{"id": "canonical", "canonical": True, "claim": True}, *_N]},
}
SCENARIOS = {"removed_device": ("three-devices", ["boot", "claim", "removed_device"]), "removed_device_hub": ("three-devices-hub", ["boot", "claim", "removed_device"]), "added_from_second": ("three-devices-hub", ["boot", "claim", "added_from_second"]), "first_is_lost": ("three-devices-hub", ["boot", "claim", "first_is_lost"]), "lost_but_on": ("three-devices-hub", ["boot", "claim", "lost_but_on"]), "removed_by_two": ("three-devices-hub", ["boot", "claim", "removed_by_two"])}
PLANS = {k: "a device is added from the second one" if k == "added_from_second" else "a device is removed, then a third person joins the group" for k in SCENARIOS}
