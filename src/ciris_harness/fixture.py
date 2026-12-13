"""Fixtures: a node's home as a zip, laid down for a roll (`roll.fixture: {url, sha256}`) and produced by a run
(`fixture_out:`), so one run's home can be a later run's from-version.

TAKING ONE (roll.py). `{url, sha256}`, or the `target` input in roll mode as `https://...zip#sha256=<64 hex>`. The
URL is https only. The zip is fetched before the mesh clock starts, at most FETCH_MAX_BYTES, and refused on a
digest mismatch. It is extracted into the roll's home only if every entry is a plain file or directory inside it:
an absolute path, a `..`, a symlink, more than MAX_ENTRIES entries or more than EXTRACT_MAX_BYTES unpacked is
refused by name, and nothing is written. A fixture this harness made carries `harness-fixture.json`; the record
keeps it.

MAKING ONE. The run spec names a home the run created:

    fixture_out:
      home: roll                       # `roll` (the roll's home), a suite's `homes:` name, or a topology node
      name: upgrade-fixture-agent      # the zip's name: <name>.zip, with <name>.json beside it
      exclude: ["*.lock", "logs/*"]    # replaces the default list below; sockets and other non-files always go

After the mesh or the roll, and only when the job's verdict is `pass`, the home is packed into
`<work>/fixture/<name>.zip` (entries sorted, timestamps fixed, so the same home gives the same bytes), hashed, and
described in `<name>.json`: the name, the home, the sha256, the size, the files packed and left out, the
components (their exact identities), the commit and the run. The workflow uploads `<work>/fixture/` as the
artifact `harness-fixture-<job>`. Publish the zip as a release asset and a later run names it by URL.

A home the run did not create (not registered for teardown by this run, or outside its work directory) is refused.

A FIXTURE IS DATA AND IS NOT REDACTED: it holds the node's keys, its owner's credentials and whatever the run
wrote. Make it only from a throwaway identity, made for the fixture, and never from a home that was ever a person's.
"""

from __future__ import annotations

import fnmatch
import hashlib
import io
import json
import os
import re
import stat
import time
import urllib.request
import zipfile
from pathlib import Path
from typing import Callable, Optional

MANIFEST = "harness-fixture.json"
FORMAT = 1
FETCH_MAX_BYTES = 512 * 1024 * 1024
EXTRACT_MAX_BYTES = 2 * 1024 * 1024 * 1024
PACK_MAX_BYTES = FETCH_MAX_BYTES
MAX_ENTRIES = 100_000
DEFAULT_EXCLUDE = ("*.lock", "LOCK", "*.pid", "*.sock", "*.log", "logs/*", "*/logs/*")
OUT_KEYS = {"home", "name", "exclude"}
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")
HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
URL_TARGET_RE = re.compile(r"^(https://\S+?)#sha256=([0-9a-f]{64})$")
#: The fixed timestamp of every packed entry (zip's epoch), so a home packs to the same bytes.
EPOCH = (1980, 1, 1, 0, 0, 0)
WARNING = ("a fixture is not redacted: it holds the node's keys and its owner's credentials; make it only from a "
           "throwaway identity")


class FixtureError(ValueError):
    """A fixture that cannot be taken or made; the message names why."""


# ── taking one ───────────────────────────────────────────────────────────────

def url_target(target: str) -> Optional[dict]:
    """`https://...#sha256=<hex>` as {url, sha256}; None for anything else."""
    m = URL_TARGET_RE.match(str(target or "").strip())
    return {"url": m.group(1), "sha256": m.group(2)} if m else None


def check_url(fx: dict, what: str = "fixture") -> None:
    if not str(fx.get("url", "")).startswith("https://"):
        raise FixtureError(f"{what}.url is https://, not {fx.get('url')!r}")
    if not HEX64_RE.match(str(fx.get("sha256", ""))):
        raise FixtureError(f"{what}.sha256 is 64 lower-case hex digits, not {fx.get('sha256')!r}")


def fetch(url: str, limit: int = FETCH_MAX_BYTES) -> bytes:
    """At most `limit` + 1 bytes (one more than the limit says it was over)."""
    req = urllib.request.Request(url, headers={"User-Agent": "ciris-harness"})
    with urllib.request.urlopen(req, timeout=300) as r:  # noqa: S310 — https only, checked before
        return r.read(limit + 1)


def take(fx: dict, home: Path, fetcher: Optional[Callable] = None) -> dict:
    """Fetch, check and extract a `{url, sha256}` fixture into `home`. Returns what the record keeps."""
    check_url(fx)
    try:
        data = (fetcher or fetch)(fx["url"], FETCH_MAX_BYTES)
    except (OSError, ValueError) as e:
        raise FixtureError(f"fixture {fx['url']} could not be fetched ({type(e).__name__}: {e})") from None
    if len(data) > FETCH_MAX_BYTES:
        raise FixtureError(f"fixture {fx['url']} is larger than {FETCH_MAX_BYTES} bytes")
    got = hashlib.sha256(data).hexdigest()
    if got != fx["sha256"]:
        raise FixtureError(f"fixture {fx['url']} has sha256 {got}, not the {fx['sha256']} the spec names")
    out = safe_extract(data, home)
    return {"kind": "url", "url": fx["url"], "sha256": got, "bytes": len(data), **out}


def safe_extract(data: bytes, home: Path, what: str = "fixture", max_entries: Optional[int] = None,
                 max_bytes: Optional[int] = None) -> dict:
    """Every entry checked first, then written: plain files and directories inside `home` only. `what` names the
    archive in a refusal (a fixture; the card bundle, cards_bundle.py, with its own caps; the fixture's by default)."""
    max_entries = MAX_ENTRIES if max_entries is None else max_entries
    max_bytes = EXTRACT_MAX_BYTES if max_bytes is None else max_bytes
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as e:
        raise FixtureError(f"the {what} is not a zip ({e})") from None
    infos = z.infolist()
    if len(infos) > max_entries:
        raise FixtureError(f"the {what} has {len(infos)} entries, more than {max_entries}")
    total = 0
    home = Path(home)
    root = home.resolve()
    for i in infos:
        name = i.filename
        parts = Path(name.replace("\\", "/")).parts
        if name.startswith(("/", "\\")) or re.match(r"^[A-Za-z]:", name) or ".." in parts:
            raise FixtureError(f"the {what} entry {name!r} leaves the home")
        if stat.S_ISLNK(i.external_attr >> 16):
            raise FixtureError(f"the {what} entry {name!r} is a symlink")
        if not (root / name).resolve().is_relative_to(root) and (root / name).resolve() != root:
            raise FixtureError(f"the {what} entry {name!r} leaves the home")
        total += i.file_size
        if total > max_bytes:
            raise FixtureError(f"the {what} unpacks to more than {max_bytes} bytes")
    home.mkdir(parents=True, exist_ok=True)
    manifest = None
    files = 0
    for i in infos:
        target = root / i.filename
        if i.is_dir():
            target.mkdir(parents=True, exist_ok=True)
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        with z.open(i) as src, open(target, "wb") as dst:
            dst.write(src.read())
        files += 1
        if i.filename == MANIFEST:
            try:
                manifest = json.loads(target.read_text(encoding="utf-8"))
            except ValueError:
                manifest = {"error": f"{MANIFEST} is not JSON"}
    return {"files": files, "unpacked_bytes": total, "manifest": manifest}


# ── making one ───────────────────────────────────────────────────────────────

def validate_out(doc, where: str = "run spec") -> dict:
    w = f"{where}: fixture_out"
    if not isinstance(doc, dict):
        raise FixtureError(f"{w} is a mapping of {sorted(OUT_KEYS)}")
    bad = sorted(set(doc) - OUT_KEYS)
    if bad:
        raise FixtureError(f"{w}: unknown member(s) {bad}; it has {sorted(OUT_KEYS)}")
    for k in ("home", "name"):
        if not isinstance(doc.get(k), str) or not NAME_RE.match(doc[k]):
            raise FixtureError(f"{w}.{k} is a name ({NAME_RE.pattern}), not {doc.get(k)!r}")
    ex = doc.get("exclude", list(DEFAULT_EXCLUDE))
    if not isinstance(ex, list) or not all(isinstance(x, str) and x for x in ex):
        raise FixtureError(f"{w}.exclude is a list of patterns (fnmatch, against the path inside the home)")
    return doc


def home_of(work: Path, name: str, named: Optional[dict] = None) -> Path:
    """The home a `fixture_out.home` names: `roll`, a suite's declared home (`named`), or a node of the native
    topology."""
    if name == "roll":
        return Path(work) / "roll" / "home"
    if named and name in named:
        return Path(named[name])
    return Path(work) / "nodes" / name / "home"


def _excluded(rel: str, patterns) -> Optional[str]:
    base = rel.rsplit("/", 1)[-1]
    return next((p for p in patterns if fnmatch.fnmatchcase(rel, p) or fnmatch.fnmatchcase(base, p)), None)


def pack(home: Path, out_dir: Path, name: str, *, created: list, work: Path, exclude=DEFAULT_EXCLUDE,
         meta: Optional[dict] = None) -> dict:
    """Zip `home` into `out_dir/<name>.zip` with `<name>.json` beside it; the manifest. Refuses a home the run did
    not create."""
    home, work = Path(home).resolve(), Path(work).resolve()
    if str(home) not in {str(Path(h).resolve()) for h in created} or not home.is_relative_to(work):
        raise FixtureError(f"fixture_out: {home} is not a home this run created; only those are packed")
    if not home.is_dir():
        raise FixtureError(f"fixture_out: the home {home} does not exist (the run stopped before it was laid down)")
    entries, left_out, size = [], [], 0
    for dirpath, dirnames, filenames in os.walk(home):
        dirnames.sort()
        for f in sorted(filenames):
            p = Path(dirpath) / f
            rel = p.relative_to(home).as_posix()
            st = p.lstat()
            if not stat.S_ISREG(st.st_mode):
                left_out.append({"path": rel, "why": "not a regular file (a socket, a link or a device)"})
                continue
            pat = _excluded(rel, exclude)
            if pat:
                left_out.append({"path": rel, "why": f"excluded by {pat!r}"})
                continue
            size += st.st_size
            if size > PACK_MAX_BYTES:
                raise FixtureError(f"fixture_out: the home is larger than {PACK_MAX_BYTES} bytes")
            entries.append((rel, p))
    if not entries:
        raise FixtureError(f"fixture_out: nothing in {home} is left to pack")
    doc = {"harness_fixture": FORMAT, "name": name, "created": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
           "files": len(entries), "left_out": left_out, "exclude": list(exclude), "warning": WARNING, **(meta or {})}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for rel, p in entries:
            info = zipfile.ZipInfo(rel, EPOCH)
            info.external_attr = (stat.S_IFREG | 0o600) << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(info, p.read_bytes())
        info = zipfile.ZipInfo(MANIFEST, EPOCH)
        info.external_attr = (stat.S_IFREG | 0o644) << 16
        z.writestr(info, json.dumps({k: v for k, v in doc.items() if k != "created"}, indent=1, sort_keys=True))
    data = buf.getvalue()
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{name}.zip").write_bytes(data)
    doc.update(sha256=hashlib.sha256(data).hexdigest(), bytes=len(data), zip=str(out / f"{name}.zip"))
    (out / f"{name}.json").write_text(json.dumps(doc, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return doc
