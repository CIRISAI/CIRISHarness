"""The statements in a node's store, read straight from its files, whichever store it is.

Until 2027-01-01 five scenes read `ceg_statements` of SQLite. On Persist's own store they found
nothing and took that for "nothing there" (`erase_tells` called an end that was there missing, and
its "strangers learn nothing" held for no reason). Here a home without a store that can be read is
an error, and both stores are read from the statements' own bytes, so they say the same.

A store in use is copied first (the tool refuses one that is held).

  CEG_STORE_TOOL   Persist's `ceg-store` (CIRISPersist, `cargo build --bin ceg-store`); needed for
                   Persist's own store only
"""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import struct
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Dict, Iterator, List, Tuple



def _cbor(b: bytes, i: int = 0) -> Tuple[Any, int]:
    first, i = b[i], i + 1
    major, n = first >> 5, first & 31
    if n >= 24 and n < 28:
        size = 1 << (n - 24)
        raw, i = b[i:i + size], i + size
        n = int.from_bytes(raw, "big")
        if major == 7:
            return {2: lambda: struct.unpack(">e", raw)[0], 4: lambda: struct.unpack(">f", raw)[0], 8: lambda: struct.unpack(">d", raw)[0]}.get(size, lambda: n)(), i
    elif n >= 28:
        raise ValueError("a length that is not stated")
    if major == 0:
        return n, i
    if major == 1:
        return -1 - n, i
    if major in (2, 3):
        return (b[i:i + n] if major == 2 else b[i:i + n].decode()), i + n
    if major == 4:
        out = []
        for _ in range(n):
            v, i = _cbor(b, i)
            out.append(v)
        return out, i
    if major == 5:
        m = {}
        for _ in range(n):
            k, i = _cbor(b, i)
            v, i = _cbor(b, i)
            m[k if not isinstance(k, (list, dict)) else str(k)] = v
        return m, i
    if major == 6:
        return _cbor(b, i)
    return {20: False, 21: True}.get(n), i


def _row(raw: bytes) -> Dict[str, Any]:
    protected, _, payload, _ = _cbor(raw)[0]
    head = _cbor(protected)[0]
    body = _cbor(payload)[0] if isinstance(payload, bytes) and payload else {}
    claims = head.get(15, {})
    body = body if isinstance(body, dict) else {}
    of = lambda k: body.get(k) if isinstance(body.get(k), str) else None  # noqa: E731
    return {
        "iss": claims.get(1), "sub": claims.get(2), "row_type": head.get(-70001), "family": head.get(-70002),
        "placement": of("cohort_scope"), "author": of("author"), "identity_key_id": of("identity_key_id"),
        "occurrence_key_id": of("occurrence_key_id"), "asserted_at": body.get("asserted_at"), "bytes": raw,
    }


def _raw_sqlite(db: Path) -> List[bytes]:
    c = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=20)
    try:
        return [r[0] for r in c.execute("select bytes from ceg_statements")]
    finally:
        c.close()


def _raw_ceg(folder: Path) -> List[bytes]:
    tool = os.environ.get("CEG_STORE_TOOL", "")
    if not Path(tool).is_file():
        raise RuntimeError(f"{folder} is Persist's own store: set CEG_STORE_TOOL to its `ceg-store` to read it")
    for _ in range(5):
        with tempfile.TemporaryDirectory(dir="/dev/shm" if Path("/dev/shm").is_dir() else None) as d:
            copy = Path(d) / "s.ceg"
            shutil.copytree(folder, copy, ignore=shutil.ignore_patterns("lock"))
            p = subprocess.run([tool, "export", str(copy)], capture_output=True, timeout=120)
            lines = [json.loads(x) for x in p.stdout.splitlines() if x.strip()]
            # A copy of a store in use can be cut in the middle of a write: once more.
            if p.returncode == 0 and lines and lines[-1].get("end") and not lines[-1].get("damaged"):
                return [bytes.fromhex(x["bytes"]) for x in lines if x.get("state") == "held"]
            said = p.stderr.decode()[-300:]
    raise RuntimeError(f"{folder}: the store could not be read: {said}")


def stores(home: Any) -> List[Path]:
    """The node's own store in `home`: the folder where there is one (the older file beside it is emptied), else the file."""
    out = []
    for db in Path(str(home)).rglob("*.db"):
        beside = db.with_name(db.name + ".ceg")
        if beside.is_dir():
            out.append(beside)
            continue
        c = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=20)
        try:
            if c.execute("select 1 from sqlite_master where name='ceg_statements'").fetchone():
                out.append(db)
        finally:
            c.close()
    return out


def statements(home: Any) -> Iterator[Dict[str, Any]]:
    found = stores(home)
    if not found:
        raise RuntimeError(f"{home}: no store of this node was found, so nothing can be said of what it holds")
    for s in found:
        for raw in (_raw_ceg(s) if s.is_dir() else _raw_sqlite(s)):
            yield _row(raw)
