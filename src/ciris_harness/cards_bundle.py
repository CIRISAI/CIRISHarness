"""The card bundle: a consumer's card inputs fetched from another repository's release, not vendored in its checkout.

CIRISAgent cannot commit CIRISClient's cards (its pre-commit hook refuses files over 250 KB, and the card model is
~389 KB), and every job reads the manifest's card paths from the checkout before any consumer hook runs. So the
manifest names where the cards are published instead:

    "cards_bundle": {"repo": "CIRISAI/CIRISClient", "version": "0.6.8"}
    "cards_bundle": {"repo": "CIRISAI/CIRISClient", "version": "pin",
                     "pin_from": "requirements.txt:^ciris-client==([0-9][0-9A-Za-z.+-]*)"}

`version: "pin"` reads the version from a file in the consumer (`<path>:<regex>`, the path relative to the manifest's
directory and inside it, the regex with one group, matched line by line), so the cards always match the client the
consumer installs. No match, two different matches, or a missing file is refused by name.

THE CONTRACT (the publisher's side is CIRISClient#431). The asset `<name>-<version>-cards.zip` (`ciris-client` for
CIRISAI/CIRISClient: the repository's name in lower case, `CIRIS` becoming `ciris-`) on the release `v<version>`,
holding at its root:

    manifest.json               {"bundle": 1, "client_version": "<version>", "commit": "<sha>",
                                 "files": {"<path>": "<sha256>", ...}}
    ciris-harness.fragment.json the manifest members it provides (BUNDLE_MEMBERS), paths relative to the zip root

Every file in the zip other than manifest.json (the fragment included) is listed in `files` with its sha256, and
every listed file is in the zip; a file missing, unlisted or with another digest is refused, as is a manifest whose
`client_version` is not the version asked for. The zip is extracted with the fixtures' safe extraction (no absolute
path, no `..`, no symlink, BUNDLE_MAX_ENTRIES entries, BUNDLE_EXTRACT_MAX_BYTES unpacked) into a fresh directory.

FETCHING. Over HTTPS from `https://github.com/<repo>/releases/download/v<version>/<asset>`, without a token: the
release of a public repository needs none, so no job is given a new permission. Every read has a timeout. A fetch
that fails is a BundleError ("the card bundle for client X could not be fetched: ..."), which every job reports as
`error`; nothing falls back to a local copy. Tests pass a `fetcher(url, limit) -> bytes`.

CACHING. Under `$CIRIS_HARNESS_BUNDLE_CACHE`, else `$HARNESS_WORK`, else `$RUNNER_TEMP/harness`, else
`~/.cache/ciris-harness`: `cards-bundles/<owner>__<repo>/<version>/<zip sha256>/` is the unpacked tree and
`<zip sha256>.json` beside it what the record keeps. A later resolve on the same runner removes any `__pycache__`
(importing the card model writes one; bytecode is never taken from the cache), re-verifies the tree against its
manifest and takes it without fetching; a tree that no longer verifies is fetched again.
"""

from __future__ import annotations

import hashlib
import http.client
import json
import os
import re
import shutil
import tempfile
import urllib.request
from pathlib import Path
from typing import Callable, Optional

from ciris_harness import fixture as fxm
from ciris_harness import harness_config as hc

#: The members a bundle may provide: the card runner's inputs, and nothing else of the manifest.
BUNDLE_MEMBERS = ("cards", "registry", "card_model", "overlays", "destinations", "cases", "dials")
SPEC_KEYS = ("repo", "version", "pin_from")
MANIFEST = "manifest.json"
FRAGMENT = "ciris-harness.fragment.json"
FORMAT = 1
FETCH_MAX_BYTES = 64 * 1024 * 1024
BUNDLE_EXTRACT_MAX_BYTES = 256 * 1024 * 1024
BUNDLE_MAX_ENTRIES = 20_000
FETCH_TIMEOUT_S = 120
CACHE_ENV = "CIRIS_HARNESS_BUNDLE_CACHE"
REPO_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9._-]{1,100}$")
VERSION_RE = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+(?:[-.+][0-9A-Za-z.]+)?$")
HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
COMMIT_RE = re.compile(r"^[0-9a-f]{7,64}$")

Fetcher = Callable[[str, int], bytes]
#: The fetcher used when none is passed (tests replace it; None is the HTTPS fetch below).
FETCHER: Optional[Fetcher] = None


class BundleError(hc.HarnessError):
    """The card bundle cannot be taken; the message names the client version and why. Reported as `error`."""


# ── the manifest member ──────────────────────────────────────────────────────

def parse_spec(raw, where: str) -> dict:
    """The `cards_bundle` member, validated (not yet pinned or fetched): {repo, version, pin_from}."""
    if isinstance(raw, str) and where.startswith("$"):     # from the environment: JSON
        try:
            raw = json.loads(raw)
        except ValueError as e:
            raise hc.HarnessError(f"harness member `cards_bundle` ({where}) is not JSON ({e})") from None
    at = f"harness member `cards_bundle` ({where})"
    if not isinstance(raw, dict):
        raise hc.HarnessError(f"{at} is an object with {list(SPEC_KEYS)}, not {raw!r}")
    unknown = sorted(set(raw) - set(SPEC_KEYS))
    if unknown:
        raise hc.HarnessError(f"{at}: unknown key(s) {unknown}; it has {list(SPEC_KEYS)}")
    repo = raw.get("repo")
    if not isinstance(repo, str) or not REPO_RE.match(repo):
        raise hc.HarnessError(f"{at}: `repo` is `<owner>/<repository>`, not {repo!r}")
    version = raw.get("version")
    pin_from = raw.get("pin_from")
    if version == "pin":
        if not isinstance(pin_from, str) or ":" not in pin_from:
            raise hc.HarnessError(f"{at}: `version: pin` needs `pin_from: \"<path>:<regex>\"` (the file in this "
                                  f"repository that names the client version, and a regex with one group), not "
                                  f"{pin_from!r}")
        path, rx = pin_from.split(":", 1)
        p = Path(path)
        if not path or p.is_absolute() or ".." in p.parts:
            raise hc.HarnessError(f"{at}: `pin_from`'s path is relative to the manifest and inside it, not {path!r}")
        try:
            groups = re.compile(rx).groups
        except re.error as e:
            raise hc.HarnessError(f"{at}: `pin_from`'s regex {rx!r} does not compile ({e})") from None
        if groups != 1:
            raise hc.HarnessError(f"{at}: `pin_from`'s regex {rx!r} has {groups} groups; it has exactly one, the "
                                  "version")
    elif isinstance(version, str) and VERSION_RE.match(version):
        if pin_from is not None:
            raise hc.HarnessError(f"{at}: `pin_from` is read only with `version: pin`; this names {version!r}")
    else:
        raise hc.HarnessError(f"{at}: `version` is X.Y.Z or \"pin\", not {version!r}")
    return {"repo": repo, "version": version, "pin_from": pin_from}


def pinned_version(spec: dict, base: Path) -> str:
    """The version a `pin` spec reads from the consumer's file; the spec's own version otherwise."""
    if spec["version"] != "pin":
        return spec["version"]
    path, rx = spec["pin_from"].split(":", 1)
    f = Path(base) / path
    if not f.is_file():
        raise BundleError(f"the card bundle's version is pinned from {f}, which is not a file "
                          f"(cards_bundle.pin_from {spec['pin_from']!r})")
    found = sorted({m.group(1) for m in re.finditer(rx, f.read_text(encoding="utf-8"), re.MULTILINE)})
    if not found:
        raise BundleError(f"the card bundle's version is pinned from {f}, and no line matches {rx!r}")
    if len(found) > 1:
        raise BundleError(f"the card bundle's version is pinned from {f}, and {rx!r} matches {found}; it names one")
    if not VERSION_RE.match(found[0]):
        raise BundleError(f"the card bundle's version pinned from {f} is {found[0]!r}, not X.Y.Z")
    return found[0]


# ── where it comes from ──────────────────────────────────────────────────────

def asset_name(repo: str, version: str) -> str:
    """`ciris-client-0.6.8-cards.zip` for CIRISAI/CIRISClient."""
    name = repo.split("/", 1)[1]
    slug = re.sub(r"^ciris(?=[a-z])", "ciris-", name.lower())
    return f"{slug}-{version}-cards.zip"


def asset_url(repo: str, version: str) -> str:
    return f"https://github.com/{repo}/releases/download/v{version}/{asset_name(repo, version)}"


def fetch(url: str, limit: int = FETCH_MAX_BYTES) -> bytes:
    """At most `limit` + 1 bytes, over HTTPS, without a token; every read bounded by FETCH_TIMEOUT_S."""
    if not url.startswith("https://"):
        raise ValueError(f"the card bundle is fetched over https only, not {url!r}")
    req = urllib.request.Request(url, headers={"User-Agent": "ciris-harness"})
    with urllib.request.urlopen(req, timeout=FETCH_TIMEOUT_S) as r:  # noqa: S310 - https only, checked above
        return r.read(limit + 1)


def cache_root(env: dict) -> Path:
    for key in (CACHE_ENV, "HARNESS_WORK"):
        if env.get(key):
            return Path(env[key])
    if env.get("RUNNER_TEMP"):
        return Path(env["RUNNER_TEMP"]) / "harness"
    return Path.home() / ".cache" / "ciris-harness"


# ── taking one ───────────────────────────────────────────────────────────────

def _sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def verify(root: Path, version: str) -> dict:
    """The unpacked tree checked against its manifest.json: the manifest's shape, its version, and every file's
    digest, none missing and none unlisted. Returns the manifest."""
    who = f"the card bundle for client {version}"
    try:
        doc = json.loads((root / MANIFEST).read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise BundleError(f"{who} has no {MANIFEST} at its root") from None
    except ValueError as e:
        raise BundleError(f"{who}: {MANIFEST} is not JSON ({e})") from None
    if not isinstance(doc, dict) or doc.get("bundle") != FORMAT or isinstance(doc.get("bundle"), bool):
        raise BundleError(f"{who}: {MANIFEST} is a bundle of format {FORMAT} ({{\"bundle\": {FORMAT}, ...}}), not "
                          f"{doc.get('bundle') if isinstance(doc, dict) else doc!r}")
    if doc.get("client_version") != version:
        raise BundleError(f"{who}: its {MANIFEST} says client_version {doc.get('client_version')!r}; a bundle is "
                          f"taken only for the version asked for")
    if not isinstance(doc.get("commit"), str) or not COMMIT_RE.match(doc["commit"]):
        raise BundleError(f"{who}: {MANIFEST}'s `commit` is a hex commit sha, not {doc.get('commit')!r}")
    files = doc.get("files")
    if not isinstance(files, dict) or not files:
        raise BundleError(f"{who}: {MANIFEST}'s `files` maps each path to its sha256")
    bad = sorted(k for k, v in files.items() if not isinstance(v, str) or not HEX64_RE.match(v))
    if bad:
        raise BundleError(f"{who}: {MANIFEST} gives no sha256 (64 lower-case hex) for {bad[:5]}")
    have = {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file() or p.is_symlink()}
    have.discard(MANIFEST)
    missing = sorted(set(files) - have)
    if missing:
        raise BundleError(f"{who}: {MANIFEST} lists {missing[:5]}, which the zip does not hold")
    unlisted = sorted(have - set(files))
    if unlisted:
        raise BundleError(f"{who}: the zip holds {unlisted[:5]}, which {MANIFEST} does not list")
    for rel, want in sorted(files.items()):
        p = root / rel
        if p.is_symlink() or not p.is_file():
            raise BundleError(f"{who}: {rel} is not a plain file")
        got = _sha256(p)
        if got != want:
            raise BundleError(f"{who}: {rel} has sha256 {got}, not the {want} its {MANIFEST} names")
    return doc


def members(root: Path, version: str) -> dict:
    """The fragment's members as paths inside the unpacked tree, each checked as the manifest checks it."""
    who = f"the card bundle for client {version}"
    try:
        frag = json.loads((root / FRAGMENT).read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise BundleError(f"{who} has no {FRAGMENT} at its root") from None
    except ValueError as e:
        raise BundleError(f"{who}: {FRAGMENT} is not JSON ({e})") from None
    if not isinstance(frag, dict) or not frag:
        raise BundleError(f"{who}: {FRAGMENT} is an object of manifest members ({', '.join(BUNDLE_MEMBERS)})")
    unknown = sorted(set(frag) - set(BUNDLE_MEMBERS))
    if unknown:
        raise BundleError(f"{who}: {FRAGMENT} names {unknown}; a bundle provides only {list(BUNDLE_MEMBERS)}")
    out = {}
    real = root.resolve()
    for name, raw in frag.items():
        if not isinstance(raw, str) or not raw or Path(raw).is_absolute() or ".." in Path(raw).parts:
            raise BundleError(f"{who}: {FRAGMENT} member `{name}` is a path relative to the zip root, inside it, "
                              f"not {raw!r}")
        try:
            p = hc._value(name, hc.MEMBERS[name], raw, root, f"{who}, {FRAGMENT}")
        except hc.HarnessError as e:
            raise BundleError(str(e)) from None
        if not p.resolve().is_relative_to(real):
            raise BundleError(f"{who}: {FRAGMENT} member `{name}` leaves the bundle")
        out[name] = p
    return out


def _cached(vdir: Path, version: str):
    """A tree already unpacked for this version that still verifies: (root, meta, manifest), or None."""
    if not vdir.is_dir():
        return None
    for meta_path in sorted(vdir.glob("*.json")):
        sha = meta_path.stem
        root = vdir / sha
        if not HEX64_RE.match(sha) or not root.is_dir():
            continue
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            # Importing the card model writes __pycache__ beside it. Bytecode is never taken from the cache: it is
            # removed before the tree is verified, so a planted .pyc cannot stand in for a verified .py.
            for pyc in sorted(root.rglob("__pycache__"), reverse=True):
                shutil.rmtree(pyc)
            doc = verify(root, version)
        except (BundleError, OSError, ValueError):
            continue
        return root, meta, doc
    return None


def take(spec: dict, base: Path, env: dict, fetcher: Optional[Fetcher] = None) -> tuple[dict, dict]:
    """The bundle a `cards_bundle` spec names, fetched (or taken from the cache), verified and unpacked.
    Returns (members -> paths in the bundle, what the run record keeps)."""
    version = pinned_version(spec, base)
    repo = spec["repo"]
    who = f"the card bundle for client {version}"
    url = asset_url(repo, version)
    vdir = cache_root(env) / "cards-bundles" / repo.replace("/", "__") / version
    hit = _cached(vdir, version)
    cache = "hit"
    if hit is None:
        cache = "fetched"
        try:
            data = (fetcher or FETCHER or fetch)(url, FETCH_MAX_BYTES)
        except (OSError, ValueError, http.client.HTTPException) as e:
            raise BundleError(f"{who} could not be fetched: {url}: {type(e).__name__}: {e}") from None
        if len(data) > FETCH_MAX_BYTES:
            raise BundleError(f"{who} could not be fetched: {url} is larger than {FETCH_MAX_BYTES} bytes")
        sha = hashlib.sha256(data).hexdigest()
        vdir.mkdir(parents=True, exist_ok=True)
        tmp = Path(tempfile.mkdtemp(prefix=".unpack-", dir=vdir))
        try:
            try:
                fxm.safe_extract(data, tmp, what="card bundle", max_entries=BUNDLE_MAX_ENTRIES,
                                 max_bytes=BUNDLE_EXTRACT_MAX_BYTES)
            except fxm.FixtureError as e:
                raise BundleError(f"{who} ({url}): {e}") from None
            doc = verify(tmp, version)
            members(tmp, version)                 # refused here, before the tree is kept
            root = vdir / sha
            try:
                os.replace(tmp, root)
            except OSError:                       # another process on this runner unpacked the same zip first
                try:
                    verify(root, version)
                except BundleError:               # what is there does not verify: replace it with this one
                    shutil.rmtree(root, ignore_errors=True)
                    os.replace(tmp, root)
        finally:
            if tmp.exists():
                shutil.rmtree(tmp, ignore_errors=True)
        meta = {"repo": repo, "version": version, "url": url, "sha256": sha, "bytes": len(data)}
        (vdir / f"{sha}.json").write_text(json.dumps(meta, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    else:
        root, meta, doc = hit
    found = members(root, version)
    record = {"repo": repo, "version": version, "version_from": spec["pin_from"] if spec["version"] == "pin"
              else "manifest", "commit": doc["commit"], "sha256": meta.get("sha256"), "url": meta.get("url", url),
              "files": len(doc["files"]), "members": sorted(found), "cache": cache, "root": str(root)}
    return found, record
