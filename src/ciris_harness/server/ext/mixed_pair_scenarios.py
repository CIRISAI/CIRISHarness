"""Two people on two versions, a relay between them that neither can go around by itself (CIRISEdge#1307): contact, the direct
link after the yes and not before, a message each way, files in one blob and in chunks each way, a call of two with sound and
pictures each way, and what each end refused meanwhile.

  HARNESS_BIN_ALICE, HARNESS_BIN_BOB, HARNESS_BIN_CANONICAL   the program of that node (default: `--binary`; any scenario takes these)
"""
from __future__ import annotations

import base64
import hashlib
import os
import re
import time
from typing import Any, Dict, List

from ciris_harness.server import scenarios as sc
from ciris_harness.server.scenarios import Ctx

SIZES = (("row", 9_000), ("one_blob", 20_000), ("one_blob_large", 900_000), ("chunks", 3_000_000), ("chunks_large", 9_000_000))


def _totals(n: Any) -> Dict[str, int]:
    m = (n.api("GET", "/v1/federation/metrics", token=None)[1] or {})
    return {k: int(v) for k, v in (((m.get("data") or m).get("metrics_totals")) or {}).items() if isinstance(v, (int, float)) and v}


def stage_mixed_versions(ctx: Ctx) -> None:
    said = {}
    for n in ctx.mesh.nodes.values():
        st, v = n.api("GET", "/v1/federation/conformance", token=None)
        d = (v or {}).get("data") or v or {}
        said[n.name] = {k: d.get(k) for k in ("version", "server_version", "edge_version", "persist_version") if d.get(k)} or [x[-160:] for x in n.grep(r"edge [0-9]+\.|ciris-server [0-9]")[:2]]
    ctx.step("mixed_pair:versions", proves="which version each node is, by its own word", said=said)


def stage_mixed_words(ctx: Ctx) -> None:
    a, b = ctx.pair()
    room = ctx.values["room"]
    for x, y in ((a, b), (b, a)):
        for size in (40, 3_500):  # what people write; a message of several kilobytes takes another way
            word = f"{x.name} {os.urandom(4).hex()} " + "w" * size
            st = x.say(room, word)[0]
            t0 = time.monotonic()
            while time.monotonic() - t0 < 90 and word not in str(y.messages(room)):
                time.sleep(0.3)
            got = word in str(y.messages(room))
            ctx.step(f"mixed_pair:word:{x.name}->{y.name}:{size}", status=st, read=got, secs=round(time.monotonic() - t0, 1))
            if not got:
                ctx.step.fail("mixed_pair:word_NOT", f"{y.name} never read {x.name}'s message of {size} letters", [x, y], r"envelope|refus|WARN")


def stage_mixed_files(ctx: Ctx) -> None:
    a, b = ctx.pair()
    room = ctx.values["room"]
    for x, y in ((a, b), (b, a)):
        for what, size in SIZES:
            data = os.urandom(size)
            st, up = x.api("POST", f"/v1/chat/{room}/files", {"name": f"{what}.bin", "data_base64": base64.b64encode(data).decode()}, timeout=120)
            fid, t0, ok = (up or {}).get("attestation_id"), time.monotonic(), False
            while fid and time.monotonic() - t0 < 120 and not ok:
                g, r = y.api("GET", f"/v1/chat/{room}/files/{fid}", timeout=60)
                ok = g == 200 and hashlib.sha256(base64.b64decode(r.get("data_base64") or "")).digest() == hashlib.sha256(data).digest()
                if not ok:
                    time.sleep(0.5)
            ctx.step(f"mixed_pair:file:{x.name}->{y.name}:{what}", size=size, status=st, same=ok, secs=round(time.monotonic() - t0, 1))
            if not ok:
                ctx.step.fail("mixed_pair:file_NOT", f"{y.name} never had {x.name}'s file {what} ({size} bytes) whole", [x, y], r"blob|chunk|file|stream|refus")


def stage_mixed_end(ctx: Ctx) -> None:
    a, b = ctx.pair()
    time.sleep(5)
    for n in (a, b):
        t = _totals(n)
        ctx.step(f"mixed_pair:counts:{n.name}", direct={k: v for k, v in t.items() if k.startswith("direct_")},
                 refused={k: v for k, v in t.items() if re.search(r"refus|reject|unknown|unsupported|no_handler|malformed|undecod", k)},
                 streams={k: v for k, v in t.items() if "stream" in k or "cstr" in k},
                 direct_lines=[x[x.index("direct link"):][:170] for x in n.grep(r"direct link (ESTABLISHED|lost|closed|ended)")[-4:]])
    st = {n.name: sc._direct(n).get("direct_up", 0) for n in (a, b)}
    if not all(st.values()):
        ctx.step.fail("mixed_pair:direct_NOT", f"no direct link came up: {st}", [a, b], r"direct link")


STAGES = {"mixed_versions": stage_mixed_versions, "mixed_words": stage_mixed_words, "mixed_files": stage_mixed_files, "mixed_end": stage_mixed_end}
SCENARIOS = {"mixed_pair": ("pair-hidden-via-canonical", ["boot", "mixed_versions", "claim", "direct_after_accept", "codes_chat", "mixed_words", "mixed_files", "stream_pair", "mixed_end"])}
PLANS = {"mixed_pair": "two people on two versions: contact, direct link, messages, files and a call"}
