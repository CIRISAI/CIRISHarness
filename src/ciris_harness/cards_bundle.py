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

A PREVIEW CLIENT (`preview-<tag>`) is the one case that reads the GitHub API: the release's assets are listed there
to find its one `*-cards.zip` (preview_asset). That read sends `$GITHUB_TOKEN` or `$GH_TOKEN` when one is set; the
download of the bundle never does. Without a token GitHub counts the read against the address it comes from, which
a hosted runner shares with other jobs, and refuses it once that address has made too many (HTTP 403 or 429): the
reusable workflow therefore gives every job that takes the cards the caller's token. A read GitHub refused that
way says so in plain words, and whether a token was set, never the token (`refused`).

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
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Callable, Optional

from ciris_harness import components as comp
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
#: The GitHub API, read for a preview release's assets; its answer is JSON, capped at this.
API = "https://api.github.com"
API_MAX_BYTES = 4 * 1024 * 1024
TOKEN_ENVS = ("GITHUB_TOKEN", "GH_TOKEN")
PREVIEW_PREFIX = "preview-"
CARDS_SUFFIX = "-cards.zip"
TAG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]{0,199}$")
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


def download_url(repo: str, tag: str, asset: str) -> str:
    """The download URL of `asset` on the release `tag` (a `+` in a name is %2B, as GitHub writes it)."""
    return f"https://github.com/{repo}/releases/download/{urllib.parse.quote(tag, safe='')}/" \
           f"{urllib.parse.quote(asset, safe='')}"


def release_api_url(repo: str, tag: str) -> str:
    return f"{API}/repos/{repo}/releases/tags/{urllib.parse.quote(tag, safe='')}"


def preview_tag(client: str | None) -> str | None:
    """The release tag a `preview-<tag>` client names (the spec itself), else None (every other form)."""
    s = (client or "").strip()
    if not s.startswith(PREVIEW_PREFIX) or len(s) == len(PREVIEW_PREFIX):
        return None
    return s


def client_of(env: dict) -> str:
    """The run's client spec as the workflow passes it to a job: an A/B arm's own ($HARNESS_ARM_CLIENT), else
    $HARNESS_COMPONENTS' `client`; empty when neither names one (a local run: the pin)."""
    doc = comp.from_env(env) or {}
    c = doc.get("client")
    return str(c.get("spec") or "") if isinstance(c, dict) else ""


def refused(e: BaseException) -> str:
    """What it means, in plain words, that GitHub answered a read of its API with HTTP 403 or 429; "" for any other
    failure. A read sent without a token is counted against the address it comes from, and a hosted runner shares
    its address with other jobs, so that limit can be used up before a run makes its first read (CIRISAgent runs
    51058427649 and 51113576957: the gate job, "HTTP Error 403: rate limit exceeded", in the first with every leg
    passing). It says whether a token was set, and never the token."""
    code = getattr(e, "code", None)
    if code not in (403, 429):
        return ""
    reason = str(getattr(e, "reason", "") or "")
    headers = getattr(e, "headers", None)
    get = headers.get if headers is not None and hasattr(headers, "get") else (lambda name: None)
    many = (code == 429 or "rate limit" in reason.lower() or str(get("x-ratelimit-remaining")) == "0"
            or get("retry-after") is not None)
    what = "GitHub refused the read" + (" as too many requests" if many else "") + f" (HTTP {code}" + (
        f": {reason})" if reason else ")")
    names = " or ".join(f"${k}" for k in reversed(TOKEN_ENVS))
    if any(os.environ.get(k) for k in TOKEN_ENVS):
        return f"{what}, though a token was sent ({names} is set): " + (
            "that token's own limit is used up, or GitHub is holding these reads back for a while" if many else
            "that token may not read this repository")
    return (f"{what}. No token was sent ({names}: neither is set), and GitHub counts such a read against the "
            "address it comes from, which a hosted runner shares with other jobs" + (
                "" if many else ", and refuses it this way when that address has made too many")
            + ". A token in $GH_TOKEN raises the limit: in a workflow, `GH_TOKEN: ${{ github.token }}` in the "
              "job's `env`")


def preview_asset(repo: str, tag: str, fetcher: Fetcher) -> dict:
    """The one `*-cards.zip` asset on the release `tag`: {asset, version, url, digest}. A BundleError names the
    release when it cannot be read, when it holds no such asset or more than one, or when the asset's name does not
    carry a version."""
    who = f"the card bundle for client {tag}"
    if not TAG_RE.match(tag):
        raise BundleError(f"{who}: {tag!r} is not a release tag")
    url = release_api_url(repo, tag)
    try:
        data = fetcher(url, API_MAX_BYTES)
    except (OSError, ValueError, http.client.HTTPException) as e:
        why = refused(e) or f"{type(e).__name__}: {e}"
        raise BundleError(f"{who}: the release {tag} of {repo} could not be read: {url}: {why}") from None
    if len(data) > API_MAX_BYTES:
        raise BundleError(f"{who}: the release {tag} of {repo}: {url} answered more than {API_MAX_BYTES} bytes")
    try:
        doc = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as e:
        raise BundleError(f"{who}: the release {tag} of {repo}: {url} is not JSON ({e})") from None
    if not isinstance(doc, dict) or doc.get("tag_name") != tag or not isinstance(doc.get("assets"), list):
        raise BundleError(f"{who}: {url} is not the release {tag} of {repo} (no `tag_name` {tag!r} with `assets`)")
    names = [a.get("name") for a in doc["assets"] if isinstance(a, dict) and isinstance(a.get("name"), str)]
    cards = sorted(n for n in names if n.endswith(CARDS_SUFFIX))
    if not cards:
        raise BundleError(f"{who}: the release {tag} of {repo} has no *{CARDS_SUFFIX} asset (it has "
                          f"{sorted(names) or 'none'}); a preview's cards come from its own release, never the pin's")
    if len(cards) > 1:
        raise BundleError(f"{who}: the release {tag} of {repo} has {len(cards)} *{CARDS_SUFFIX} assets {cards}; "
                          "it has exactly one")
    name = cards[0]
    prefix = asset_name(repo, "").removesuffix(CARDS_SUFFIX)      # `ciris-client-`
    version = name[len(prefix):-len(CARDS_SUFFIX)] if name.startswith(prefix) else ""
    if not VERSION_RE.match(version):
        raise BundleError(f"{who}: the release {tag} of {repo} names its bundle {name!r}, not "
                          f"{prefix}<X.Y.Z[+local]>{CARDS_SUFFIX}")
    digest = next((a.get("digest") for a in doc["assets"] if isinstance(a, dict) and a.get("name") == name), None)
    sha = digest[len("sha256:"):] if isinstance(digest, str) and digest.startswith("sha256:") else ""
    return {"asset": name, "version": version, "url": download_url(repo, tag, name),
            "digest": sha if HEX64_RE.match(sha) else ""}


def fetch(url: str, limit: int = FETCH_MAX_BYTES) -> bytes:
    """At most `limit` + 1 bytes, over HTTPS; every read bounded by FETCH_TIMEOUT_S. A release asset is fetched
    without a token; a read of the GitHub API sends $GITHUB_TOKEN or $GH_TOKEN when one is set (to that host only)."""
    if not url.startswith("https://"):
        raise ValueError(f"the card bundle is fetched over https only, not {url!r}")
    headers, token = {"User-Agent": "ciris-harness"}, ""
    if url.startswith(API + "/"):
        headers["Accept"] = "application/vnd.github+json"
        token = next((os.environ[k] for k in TOKEN_ENVS if os.environ.get(k)), "")
    req = urllib.request.Request(url, headers=headers)
    if token:
        # urllib copies a request's headers to wherever it is redirected, whatever the host. An unredirected header
        # goes with the first request only (CIRISHarness#107).
        req.add_unredirected_header("Authorization", f"Bearer {token}")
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


def verify(root: Path, version: str, who: str = "") -> dict:
    """The unpacked tree checked against its manifest.json: the manifest's shape, its version, and every file's
    digest, none missing and none unlisted. Returns the manifest."""
    who = who or f"the card bundle for client {version}"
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
        raise BundleError(f"{who}: its {MANIFEST} says client_version {doc.get('client_version')!r}, not "
                          f"{version!r}; a bundle is taken only for the version asked for")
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


def _cached(vdir: Path, version: str, want: str = ""):
    """A tree already unpacked for this version (of the zip `want`, when the release names its sha256) that still
    verifies: (root, meta, manifest), or None."""
    if not vdir.is_dir():
        return None
    for meta_path in sorted(vdir.glob("*.json")):
        sha = meta_path.stem
        root = vdir / sha
        if not HEX64_RE.match(sha) or not root.is_dir() or (want and sha != want):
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


def take(spec: dict, base: Path, env: dict, fetcher: Optional[Fetcher] = None,
         client: Optional[str] = None) -> tuple[dict, dict]:
    """The bundle a `cards_bundle` spec names, fetched (or taken from the cache), verified and unpacked; for a run
    whose client is `preview-<tag>` (`client`, else the environment's, client_of), that release's own bundle.
    Returns (members -> paths in the bundle, what the run record keeps)."""
    repo = spec["repo"]
    get = fetcher or FETCHER or fetch
    client = client_of(env) if client is None else client
    tag = preview_tag(client)
    want = ""
    if tag is not None:
        found = preview_asset(repo, tag, get)
        version, asset, url, want = found["version"], found["asset"], found["url"], found["digest"]
        version_from = f"client {tag}"
        who = f"the card bundle for client {version} (release {tag}, asset {asset})"
    else:
        version = pinned_version(spec, base)
        tag, asset, url = f"v{version}", asset_name(repo, version), asset_url(repo, version)
        version_from = spec["pin_from"] if spec["version"] == "pin" else "manifest"
        who = f"the card bundle for client {version}"
    vdir = cache_root(env) / "cards-bundles" / repo.replace("/", "__") / version
    hit = _cached(vdir, version, want)
    cache = "hit"
    if hit is None:
        cache = "fetched"
        try:
            data = get(url, FETCH_MAX_BYTES)
        except (OSError, ValueError, http.client.HTTPException) as e:
            raise BundleError(f"{who} could not be fetched: {url}: {type(e).__name__}: {e}") from None
        if len(data) > FETCH_MAX_BYTES:
            raise BundleError(f"{who} could not be fetched: {url} is larger than {FETCH_MAX_BYTES} bytes")
        sha = hashlib.sha256(data).hexdigest()
        if want and sha != want:
            raise BundleError(f"{who}: {url} has sha256 {sha}, not the {want} the release names")
        vdir.mkdir(parents=True, exist_ok=True)
        tmp = Path(tempfile.mkdtemp(prefix=".unpack-", dir=vdir))
        try:
            try:
                fxm.safe_extract(data, tmp, what="card bundle", max_entries=BUNDLE_MAX_ENTRIES,
                                 max_bytes=BUNDLE_EXTRACT_MAX_BYTES)
            except fxm.FixtureError as e:
                raise BundleError(f"{who} ({url}): {e}") from None
            doc = verify(tmp, version, who)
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
    record = {"repo": repo, "version": version, "version_from": version_from, "tag": tag, "asset": asset,
              "client_version": doc["client_version"], "commit": doc["commit"], "sha256": meta.get("sha256"),
              "url": meta.get("url", url), "files": len(doc["files"]), "members": sorted(found), "cache": cache,
              "root": str(root)}
    return found, record
