"""The card bundle (cards_bundle.py): a consumer's card members fetched from another repository's release, every file
verified, extracted safely, cached per runner, and resolved into the configuration. No network: each test builds a
small bundle zip and serves it through an injected fetcher. Every refusal is shown red on a planted bad input."""

from __future__ import annotations

import hashlib
import io
import json
import stat
import zipfile
from pathlib import Path

import pytest

from ciris_harness import cards_bundle as cb
from ciris_harness import harness_config as hc

VERSION = "0.6.9"
REPO = "CIRISAI/CIRISClient"
COMMIT = "a" * 40

#: A card model module the engine accepts: every name csd_engine.gate_module asks of it, as a placeholder.
FAKE_MODEL = "\n".join(f"{n} = None" for n in (
    "Model", "Explorer", "CardError", "load_model", "load_registry", "read_blocks", "derive_cases", "parse_guard",
    "guard_names", "enum_members", "tag_pattern", "registry_pin_commit", "IDENT", "BRANCHES", "MAX_STATES",
    "_has_leave", "_kind", "_option_owns")) + "\nFAKE_BUNDLE_MODEL = True\n"

FILES = {
    "cards/CSD-001-hello.md": "# CSD-001 hello\n",
    "cards/ui_primitives.json": "{}",
    "cards/check_csd5_fake_bundle.py": FAKE_MODEL,
    "csd5/adapter_destinations.yaml": "destinations: {}\n",
    "csd5/cases.json": json.dumps({"cases": []}),
}
FRAGMENT = {"cards": "cards", "registry": "cards/ui_primitives.json", "card_model": "cards/check_csd5_fake_bundle.py",
            "destinations": "csd5/adapter_destinations.yaml", "cases": "csd5/cases.json"}


def build(files=None, fragment=None, *, version=VERSION, manifest=None, extra=None, links=None, tamper=None) -> bytes:
    """A bundle zip as CIRISClient#431 publishes it. `extra` is written without being listed, `tamper` is listed
    with the digest of its original text and written with other bytes, `manifest` replaces members of manifest.json."""
    files = dict(FILES if files is None else files)
    files[cb.FRAGMENT] = json.dumps(FRAGMENT if fragment is None else fragment)
    doc = {"bundle": 1, "client_version": version, "commit": COMMIT,
           "files": {k: hashlib.sha256(v.encode()).hexdigest() for k, v in files.items()}}
    doc.update(manifest or {})
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(cb.MANIFEST, json.dumps(doc))
        for k, v in files.items():
            z.writestr(k, (tamper or {}).get(k, v))
        for k, v in (extra or {}).items():
            z.writestr(k, v)
        for k, target in (links or {}).items():
            info = zipfile.ZipInfo(k)
            info.external_attr = (stat.S_IFLNK | 0o777) << 16
            z.writestr(info, target)
    return buf.getvalue()


class Fake:
    """An injectable fetcher that serves one zip and counts what it was asked."""

    def __init__(self, data: bytes | None = None, error: Exception | None = None):
        self.data, self.error, self.urls = data, error, []

    def __call__(self, url: str, limit: int) -> bytes:
        self.urls.append(url)
        if self.error is not None:
            raise self.error
        return self.data


@pytest.fixture()
def consumer(tmp_path):
    root = tmp_path / "agent"
    root.mkdir()
    (root / "requirements.txt").write_text(f"ciris-server==0.6.8  # x\nciris-client=={VERSION}  # the client\n",
                                           encoding="utf-8")
    (root / "runs").mkdir()
    return root


def manifest(root: Path, bundle: dict, **more) -> Path:
    p = root / hc.MANIFEST_NAME
    p.write_text(json.dumps({"harness": 2, "host": "CIRISAgent", "cards_bundle": bundle, **more}), encoding="utf-8")
    return p


def env(tmp_path) -> dict:
    return {cb.CACHE_ENV: str(tmp_path / "cache")}


FIXED = {"repo": REPO, "version": VERSION}
PIN = {"repo": REPO, "version": "pin", "pin_from": "requirements.txt:^ciris-client==([0-9][0-9A-Za-z.+-]*)"}


# ── the happy path, the record, the cache ─────────────────────────────────────

def test_the_members_resolve_into_the_bundle_and_the_record_names_it(consumer, tmp_path):
    data = build()
    fake = Fake(data)
    cfg = hc.HarnessConfig.resolve(manifest=manifest(consumer, FIXED), env=env(tmp_path), fetcher=fake)
    assert fake.urls == [f"https://github.com/{REPO}/releases/download/v{VERSION}/ciris-client-{VERSION}-cards.zip"]
    root = Path(cfg.cards_bundle["root"])
    assert root.is_relative_to(tmp_path / "cache") and not root.is_relative_to(consumer)
    for m, rel in FRAGMENT.items():
        assert getattr(cfg, m) == root / rel and cfg.origin[m] == "cards_bundle", m
    assert cfg.overlays is None and cfg.dials is None           # what the fragment does not give stays unset
    assert hc.bundle_named(cfg) == {"repo": REPO, "version": VERSION, "version_from": "manifest", "tag": f"v{VERSION}",
                                    "asset": f"ciris-client-{VERSION}-cards.zip", "client_version": VERSION,
                                    "commit": COMMIT, "sha256": hashlib.sha256(data).hexdigest(), "url": fake.urls[0]}
    d = cfg.as_dict()
    assert d["cards"] == "cards_bundle:cards" and d["card_model"] == "cards_bundle:cards/check_csd5_fake_bundle.py"
    assert d["cards_bundle"]["commit"] == COMMIT
    assert cfg.card_files("CSD-001") == [root / "cards" / "CSD-001-hello.md"]


def test_the_cache_is_reused_without_a_fetch_and_a_tampered_cache_is_fetched_again(consumer, tmp_path):
    m = manifest(consumer, FIXED)
    fake = Fake(build())
    first = hc.HarnessConfig.resolve(manifest=m, env=env(tmp_path), fetcher=fake)
    again = hc.HarnessConfig.resolve(manifest=m, env=env(tmp_path), fetcher=Fake(error=OSError("no network")))
    assert (first.cards_bundle["cache"], again.cards_bundle["cache"]) == ("fetched", "hit")
    assert again.cards == first.cards and again.cards_bundle["sha256"] == first.cards_bundle["sha256"]
    (first.cards / "CSD-001-hello.md").write_text("changed on disk", encoding="utf-8")
    third = hc.HarnessConfig.resolve(manifest=m, env=env(tmp_path), fetcher=fake)
    assert third.cards_bundle["cache"] == "fetched" and len(fake.urls) == 2
    assert (third.cards / "CSD-001-hello.md").read_text(encoding="utf-8") == FILES["cards/CSD-001-hello.md"]


def test_bytecode_written_into_the_cache_is_removed_and_the_cache_still_hits(consumer, tmp_path):
    # Importing the card model writes __pycache__ beside it; the real bundle's second resolve refetched until this.
    m = manifest(consumer, FIXED)
    first = hc.HarnessConfig.resolve(manifest=m, env=env(tmp_path), fetcher=Fake(build()))
    pyc = first.cards / "__pycache__" / "check_csd5_fake_bundle.cpython-312.pyc"
    pyc.parent.mkdir()
    pyc.write_bytes(b"planted bytecode")
    again = hc.HarnessConfig.resolve(manifest=m, env=env(tmp_path), fetcher=Fake(error=OSError("no network")))
    assert again.cards_bundle["cache"] == "hit" and not pyc.parent.exists()


def test_the_cache_follows_the_work_directory(consumer, tmp_path):
    cfg = hc.HarnessConfig.resolve(manifest=manifest(consumer, FIXED), env={"HARNESS_WORK": str(tmp_path / "w")},
                                   fetcher=Fake(build()))
    assert Path(cfg.cards_bundle["root"]).is_relative_to(tmp_path / "w" / "cards-bundles")
    assert cb.cache_root({"RUNNER_TEMP": "/rt"}) == Path("/rt/harness")


# ── "pin" ───────────────────────────────────────────────────────────────────

def test_pin_reads_the_version_from_the_consumers_requirements(consumer, tmp_path):
    cfg = hc.HarnessConfig.resolve(manifest=manifest(consumer, PIN), env=env(tmp_path), fetcher=Fake(build()))
    assert cfg.cards_bundle["version"] == VERSION and cfg.cards_bundle["version_from"] == PIN["pin_from"]


@pytest.mark.parametrize("requirements, want", [
    (None, r"pinned from .*requirements.txt, which is not a file"),
    ("ciris-server==0.6.8\n", r"no line matches"),
    ("ciris-client==0.6.9\nciris-client==0.6.8\n", r"matches \['0.6.8', '0.6.9'\]; it names one"),
])
def test_pin_without_one_version_in_the_file_is_refused_by_name(consumer, tmp_path, requirements, want):
    req = consumer / "requirements.txt"
    if requirements is None:
        req.unlink()
    else:
        req.write_text(requirements, encoding="utf-8")
    fake = Fake(build())
    with pytest.raises(cb.BundleError, match=want):
        hc.HarnessConfig.resolve(manifest=manifest(consumer, PIN), env=env(tmp_path), fetcher=fake)
    assert fake.urls == []                          # refused before anything is fetched


# ── refusals of the bundle ────────────────────────────────────────────────────

@pytest.mark.parametrize("data, want", [
    (build(tamper={"cards/CSD-001-hello.md": "a planted card"}),
     r"client 0.6.9: cards/CSD-001-hello.md has sha256 [0-9a-f]{64}, not the [0-9a-f]{64} its manifest.json names"),
    (build(extra={"cards/CSD-666-planted.md": "x"}), r"holds \['cards/CSD-666-planted.md'\], which manifest.json does "
                                                     r"not list"),
    (build(manifest={"files": {"cards/gone.md": "0" * 64}}), r"lists \['cards/gone.md'\], which the zip does not hold"),
    (build(version="0.6.8"), r"client 0.6.9: its manifest.json says client_version '0.6.8'"),
    (build(manifest={"bundle": 2}), r"a bundle of format 1"),
    (build(manifest={"commit": ""}), r"`commit` is a hex commit sha"),
    (build(files={"../escape.md": "x"}), r"card bundle entry '../escape.md' leaves the home"),
    (build(files={"/abs.md": "x"}), r"card bundle entry '/abs.md' leaves the home"),
    (build(links={"cards/link.md": "/etc/passwd"}), r"card bundle entry 'cards/link.md' is a symlink"),
    (build(fragment={**FRAGMENT, "runs": "cards"}), r"names \['runs'\]; a bundle provides only"),
    (build(fragment={**FRAGMENT, "cards": "../cards"}), r"member `cards` is a path relative to the zip root"),
    (build(fragment={**FRAGMENT, "registry": "cards"}), r"member `registry` .* not a file"),
    (b"not a zip", r"card bundle is not a zip"),
])
def test_a_bad_bundle_is_refused_by_name_and_nothing_is_kept(consumer, tmp_path, data, want):
    with pytest.raises(cb.BundleError, match=want):
        hc.HarnessConfig.resolve(manifest=manifest(consumer, FIXED), env=env(tmp_path), fetcher=Fake(data))
    vdir = tmp_path / "cache" / "cards-bundles" / "CIRISAI__CIRISClient" / VERSION
    assert not vdir.exists() or list(vdir.iterdir()) == []


def test_the_caps_are_the_bundles_own(consumer, tmp_path, monkeypatch):
    monkeypatch.setattr(cb, "FETCH_MAX_BYTES", 10)
    with pytest.raises(cb.BundleError, match=r"could not be fetched: .* is larger than 10 bytes"):
        hc.HarnessConfig.resolve(manifest=manifest(consumer, FIXED), env=env(tmp_path), fetcher=Fake(build()))
    monkeypatch.setattr(cb, "FETCH_MAX_BYTES", 10 ** 6)
    monkeypatch.setattr(cb, "BUNDLE_MAX_ENTRIES", 3)
    with pytest.raises(cb.BundleError, match=r"card bundle has 7 entries, more than 3"):
        hc.HarnessConfig.resolve(manifest=manifest(consumer, FIXED), env=env(tmp_path), fetcher=Fake(build()))


def test_a_fetch_that_fails_is_an_error_by_name_and_never_a_local_fall_back(consumer, tmp_path):
    (consumer / "cards").mkdir()                    # a local copy that must not be taken instead
    with pytest.raises(cb.BundleError, match=r"^the card bundle for client 0.6.9 could not be fetched: https://github"
                                             r".*: OSError: 404 Not Found"):
        hc.HarnessConfig.resolve(manifest=manifest(consumer, FIXED), env=env(tmp_path),
                                 fetcher=Fake(error=OSError("404 Not Found")))
    assert issubclass(cb.BundleError, hc.HarnessError)   # every job's HarnessError path reports it as `error`


# ── refusals of the manifest member ───────────────────────────────────────────

@pytest.mark.parametrize("where", ["manifest", "argument", "environment"])
def test_a_member_given_locally_and_by_the_bundle_is_refused_by_name(consumer, tmp_path, where):
    (consumer / "cards").mkdir()
    more = {"cards": "cards"} if where == "manifest" else {}
    e = {**env(tmp_path), **({"CIRIS_HARNESS_CARDS": str(consumer / "cards")} if where == "environment" else {})}
    given = {"cards": str(consumer / "cards")} if where == "argument" else {}
    with pytest.raises(hc.HarnessError, match=rf"`cards` \({where}\) are given here and by the card bundle for client "
                                              rf"0.6.9 \(CIRISAI/CIRISClient\)"):
        hc.HarnessConfig.resolve(manifest=manifest(consumer, FIXED, **more), env=e, fetcher=Fake(build()), **given)


@pytest.mark.parametrize("bundle, want", [
    ({"repo": REPO}, r"`version` is X.Y.Z or \"pin\", not None"),
    ({"repo": REPO, "version": "latest"}, r"`version` is X.Y.Z or \"pin\", not 'latest'"),
    ({"repo": "CIRISClient", "version": VERSION}, r"`repo` is `<owner>/<repository>`"),
    ({"repo": REPO, "version": VERSION, "tag": "x"}, r"unknown key\(s\) \['tag'\]"),
    ({"repo": REPO, "version": "pin"}, r"`version: pin` needs `pin_from"),
    ({"repo": REPO, "version": "pin", "pin_from": "../req.txt:(x)"}, r"path is relative to the manifest and inside"),
    ({"repo": REPO, "version": "pin", "pin_from": "requirements.txt:ciris-client==.*"}, r"has 0 groups"),
    ({"repo": REPO, "version": "pin", "pin_from": "requirements.txt:(("}, r"does not compile"),
    ({"repo": REPO, "version": VERSION, "pin_from": "requirements.txt:(x)"}, r"read only with `version: pin`"),
    ("CIRISAI/CIRISClient", r"is an object with"),
])
def test_a_bad_cards_bundle_member_is_refused_by_name(consumer, tmp_path, bundle, want):
    fake = Fake(build())
    with pytest.raises(hc.HarnessError, match=want):
        hc.HarnessConfig.resolve(manifest=manifest(consumer, bundle), env=env(tmp_path), fetcher=fake)
    assert fake.urls == []


def test_the_environment_names_a_bundle_as_json(consumer, tmp_path):
    p = consumer / hc.MANIFEST_NAME
    p.write_text(json.dumps({"harness": 2, "host": "h"}), encoding="utf-8")
    cfg = hc.HarnessConfig.resolve(manifest=p, env={**env(tmp_path), "CIRIS_HARNESS_CARDS_BUNDLE": json.dumps(FIXED)},
                                   cwd=consumer, fetcher=Fake(build()))
    assert cfg.origin["cards_bundle"] == "environment" and cfg.origin["cards"] == "cards_bundle"
    with pytest.raises(hc.HarnessError, match=r"\$CIRIS_HARNESS_CARDS_BUNDLE\) is not JSON"):
        hc.HarnessConfig.resolve(manifest=p, env={**env(tmp_path), "CIRIS_HARNESS_CARDS_BUNDLE": "{nope"},
                                 fetcher=Fake(build()))


def test_a_version_1_manifest_cannot_name_a_bundle(consumer, tmp_path):
    p = consumer / hc.MANIFEST_NAME
    p.write_text(json.dumps({"harness": 1, "host": "h", "cards_bundle": FIXED}), encoding="utf-8")
    with pytest.raises(hc.HarnessError, match=r"\['cards_bundle'\] are manifest version 2 members"):
        hc.HarnessConfig.resolve(manifest=p, env=env(tmp_path), fetcher=Fake(build()))


def test_the_asset_name_follows_the_contract():
    assert cb.asset_name("CIRISAI/CIRISClient", "0.6.9") == "ciris-client-0.6.9-cards.zip"
    with pytest.raises(ValueError, match="https only"):
        cb.fetch("http://example.org/x.zip")


# ── every place that reads the card inputs gets the bundle ─────────────────────

@pytest.fixture()
def bundled(consumer, tmp_path, monkeypatch):
    """The consumer's manifest names the bundle; the fake fetcher is the module's default (as a job would run)."""
    m = manifest(consumer, PIN)
    fake = Fake(build())
    monkeypatch.setattr(cb, "FETCHER", fake)
    monkeypatch.setenv(cb.CACHE_ENV, str(tmp_path / "cache"))
    monkeypatch.chdir(consumer)
    old = hc.use(None)
    yield m, fake
    hc.use(old)


def test_the_card_model_is_loaded_from_the_bundle(bundled):
    from ciris_harness import csd_engine
    cfg = hc.current()
    mod = csd_engine.gate_module(cfg)
    assert getattr(mod, "FAKE_BUNDLE_MODEL", False) and Path(mod.__file__).is_relative_to(cfg.cards_bundle["root"])


def test_the_planner_reads_the_bundles_destinations_and_cases(bundled):
    from ciris_harness import card_plan as cp
    cfg = hc.current()
    assert cp.load_overlay(cfg=cfg).path == cfg.destinations and cfg.origin["destinations"] == "cards_bundle"
    assert cp.chain_cases("CSD-001", "CSD-001", {}) == []          # reads hc.current().need("cases"): the bundle's


def test_a_run_records_digests_name_the_bundle_not_the_runners_cache(bundled):
    from ciris_harness import run_record as rr
    cfg = hc.current()
    d = rr.digests(cfg, [cfg.cards / "CSD-001-hello.md"], cfg.destinations)
    assert list(d["cards"]) == ["cards_bundle:cards/CSD-001-hello.md"]
    assert list(d["registry"]) == ["cards_bundle:cards/ui_primitives.json"]


def test_resolve_records_the_bundle_and_says_so_when_it_cannot_be_fetched(bundled, tmp_path, monkeypatch):
    from ciris_harness import resolve as r
    _, fake = bundled
    cfg = hc.HarnessConfig.resolve(cwd=Path.cwd(), env={cb.CACHE_ENV: str(tmp_path / "cache")})
    assert hc.bundle_named(cfg)["version"] == VERSION and fake.urls
    monkeypatch.setattr(cb, "FETCHER", Fake(error=OSError("unreachable")))
    monkeypatch.setenv(cb.CACHE_ENV, str(tmp_path / "empty-cache"))
    rec = tmp_path / "records"
    assert r.main(["--root", ".", "--records", str(rec), "--inputs", json.dumps({"mode": "gate"})]) == 1
    doc = json.loads((rec / "resolve.json").read_text(encoding="utf-8"))
    assert doc["verdict"] == "error"
    assert "BundleError: the card bundle for client 0.6.9 could not be fetched" in doc["failure"]


def test_the_gate_job_reports_a_fetch_failure_as_error_by_name(bundled, tmp_path, monkeypatch):
    from ciris_harness import mesh
    monkeypatch.setattr(cb, "FETCHER", Fake(error=OSError("unreachable")))
    rec = tmp_path / "records"
    mesh.main(["--kind", "gate", "--records", str(rec)])
    doc = json.loads((rec / "gate.json").read_text(encoding="utf-8"))
    assert doc["verdict"] == "error" and "the card bundle for client 0.6.9 could not be fetched" in doc["failure"]


def test_the_log_gate_is_not_skipped_when_the_bundle_cannot_be_taken(bundled, tmp_path, monkeypatch):
    from ciris_harness import mesh
    monkeypatch.setattr(cb, "FETCHER", Fake(error=OSError("unreachable")))
    row = mesh.gate_row({}, Path.cwd(), {cb.CACHE_ENV: str(tmp_path / "c2")}, "mesh", {})
    assert row["verdict"] == "error" and "could not be fetched" in row["detail"]


def test_a_platform_leg_reports_a_fetch_failure_as_error_by_name(bundled, tmp_path, monkeypatch):
    from ciris_harness import platform_leg as pl
    monkeypatch.setattr(cb, "FETCHER", Fake(error=OSError("unreachable")))
    rec = tmp_path / "records"
    assert pl.main(["run", "--leg", json.dumps({"platform": "linux"}), "--records", str(rec),
                    "--work", str(tmp_path / "w")]) == 1
    doc = json.loads((rec / "platform-linux.json").read_text(encoding="utf-8"))
    assert doc["verdict"] == "error" and "the card bundle for client 0.6.9 could not be fetched" in doc["failure"]


def test_a_platform_leg_record_names_the_bundle(bundled, tmp_path):
    from ciris_harness import platform_leg as pl
    hc.current()
    rec = tmp_path / "records"
    assert pl.main(["run", "--leg", json.dumps({"platform": "linux"}), "--records", str(rec),
                    "--work", str(tmp_path / "w")]) == 0                   # no legs declared: unimplemented
    doc = json.loads((rec / "platform-linux.json").read_text(encoding="utf-8"))
    assert doc["verdict"] == "unimplemented" and doc["cards_bundle"]["commit"] == COMMIT


def test_first_run_says_so_instead_of_a_traceback(bundled, capsys, monkeypatch):
    from ciris_harness import first_run
    m, _ = bundled
    monkeypatch.setattr(cb, "FETCHER", Fake(error=OSError("unreachable")))
    monkeypatch.setenv(cb.CACHE_ENV, str(Path.cwd() / "no-cache"))
    assert first_run.main(["--manifest", str(m), "plan", "new_id"]) == 2
    assert "FAIL harness configuration: the card bundle for client 0.6.9 could not be fetched" in capsys.readouterr().err


def test_the_agent_example_names_a_pinned_bundle_and_no_local_card_member():
    ex = Path(__file__).resolve().parents[1] / "examples" / "agent" / hc.MANIFEST_NAME
    doc = hc.load_manifest(ex)
    spec = cb.parse_spec(doc["cards_bundle"], str(ex))
    assert spec["version"] == "pin" and not set(doc) & set(cb.BUNDLE_MEMBERS)
    rx = spec["pin_from"].split(":", 1)[1]
    import re
    assert re.search(rx, "ciris-server==0.6.8\nciris-client==0.6.7  # a comment\n", re.MULTILINE).group(1) == "0.6.7"


# ── the gate job: the producer's gate is the bundle's provenance; the consumer's own gate still runs ─────────

class _StubJourney:
    """A Journey over the fake bundle: its overlay names no destinations (the fake card model plans nothing)."""

    def __init__(self, cfg=None):
        self.cfg = cfg
        self.ov = type("Ov", (), {"destinations": {}})()


def _adapters(tmp_path, monkeypatch, body: str) -> str:
    """A consumer adapters module on sys.path, holding `consumer_gate`; its import name."""
    name = f"consumer_adapters_{abs(hash(body)) % 10 ** 8}"
    d = tmp_path / "adapters"
    d.mkdir(exist_ok=True)
    (d / f"{name}.py").write_text(body, encoding="utf-8")
    monkeypatch.syspath_prepend(str(d))
    return name


@pytest.fixture()
def gating(consumer, tmp_path, monkeypatch):
    from ciris_harness import card_plan as cp
    monkeypatch.setattr(cp, "Journey", _StubJourney)

    def no_exits(j):
        raise AssertionError("the producer's gate ran on a consumer whose cards come from a bundle")
    monkeypatch.setattr(cp, "check_exits", no_exits)
    monkeypatch.setattr(cb, "FETCHER", Fake(build()))
    monkeypatch.setenv(cb.CACHE_ENV, str(tmp_path / "cache"))

    def cfg(**more):
        return hc.HarnessConfig.resolve(manifest=manifest(consumer, PIN, **more), env=dict(__import__("os").environ))
    return cfg


def test_the_gate_of_bundled_cards_is_the_bundles_provenance_not_the_producers_gate(gating):
    from ciris_harness import mesh
    doc = mesh.gate("", gating())
    assert doc["verdict"] == "pass" and doc["gated_by"] == "producer" and "problems" not in doc
    assert doc["cards_bundle"] == {"repo": REPO, "version": VERSION, "version_from": PIN["pin_from"],
                                   "tag": f"v{VERSION}", "asset": f"ciris-client-{VERSION}-cards.zip",
                                   "client_version": VERSION, "commit": COMMIT, "sha256": doc["cards_bundle"]["sha256"],
                                   "url": doc["cards_bundle"]["url"]}
    assert f"gated by their producer, {REPO}, at commit {COMMIT}" in doc["gate"]


def test_the_gate_of_a_bundle_that_does_not_verify_is_error(gating, monkeypatch, tmp_path):
    from ciris_harness import mesh
    monkeypatch.setattr(cb, "FETCHER", Fake(build(tamper={"cards/CSD-001-hello.md": "planted"})))
    monkeypatch.setenv(cb.CACHE_ENV, str(tmp_path / "other-cache"))
    manifest(tmp_path / "agent", PIN)
    monkeypatch.chdir(tmp_path / "agent")
    old = hc.use(None)
    try:
        assert mesh.main(["--kind", "gate", "--records", str(tmp_path / "rec")]) == 1
    finally:
        hc.use(old)
    doc = json.loads((tmp_path / "rec" / "gate.json").read_text(encoding="utf-8"))
    assert doc["verdict"] == "error" and "has sha256" in doc["failure"] and "gated_by" not in doc


@pytest.mark.parametrize("body, verdict, why", [
    ("def consumer_gate(cfg, target):\n    return {'verdict': 'pass', 'failure': None, 'checked': 3}\n", "pass", None),
    ("def consumer_gate(cfg, target):\n    return {'verdict': 'fail', 'failure': 'two flows lack a card'}\n", "fail",
     "consumer_gate: two flows lack a card"),
    ("def consumer_gate(cfg, target):\n    raise RuntimeError('boom')\n", "error",
     "consumer_gate: consumer_gate raised RuntimeError: boom"),
    ("def consumer_gate(cfg, target):\n    return 'green'\n", "error", "consumer_gate: consumer_gate answered 'green'"),
])
def test_the_consumers_own_gate_still_runs_beside_the_bundle(gating, tmp_path, monkeypatch, body, verdict, why):
    from ciris_harness import mesh
    doc = mesh.gate("", gating(adapters=_adapters(tmp_path, monkeypatch, body)))
    assert doc["gated_by"] == "producer" and doc["verdict"] == verdict and doc["consumer_gate"]["verdict"] == verdict
    assert (doc["failure"] or None) == why or (why and why in doc["failure"])


def test_a_consumer_without_cards_runs_its_own_gate(tmp_path, monkeypatch):
    from ciris_harness import mesh
    name = _adapters(tmp_path, monkeypatch, "def consumer_gate(cfg, target):\n    return {'verdict': 'fail', "
                                            "'failure': target}\n")
    (tmp_path / hc.MANIFEST_NAME).write_text(json.dumps({"harness": 2, "host": "h", "adapters": name}), "utf-8")
    cfg = hc.HarnessConfig.resolve(manifest=tmp_path / hc.MANIFEST_NAME, env={})
    doc = mesh.gate("new_id", cfg)
    assert doc["verdict"] == "fail" and doc["failure"] == "consumer_gate: new_id"
    (tmp_path / hc.MANIFEST_NAME).write_text(json.dumps({"harness": 2, "host": "h"}), "utf-8")
    assert mesh.gate("", hc.HarnessConfig.resolve(manifest=tmp_path / hc.MANIFEST_NAME, env={})) is None


# ── the real thing: CIRISClient's published bundle (network; never skipped in CI) ────────────────────────────

REAL = {"version": "0.6.8", "sha256": "0c1c2115c3c60acbc5381f44fb7fac129986fa61bb2a048b7b29bf0b738cb60a",
        "files": 730, "commit": "e8dc7994"}


def _online() -> bool:
    import socket
    try:
        socket.create_connection(("github.com", 443), timeout=5).close()
        return True
    except OSError:
        return False


@pytest.mark.network
@pytest.mark.filterwarnings("ignore::DeprecationWarning")      # the producer's own code, not this engine's
def test_the_real_client_bundle_verifies_and_plans_both_first_run_destinations(tmp_path, monkeypatch):
    import os
    if not os.environ.get("CI") and not _online():
        pytest.skip("no network (this test is never skipped in CI)")
    from ciris_harness import card_plan as cp
    from ciris_harness import mesh
    from ciris_harness.first_run import DEFAULT_TEXTS
    root = tmp_path / "agent"
    root.mkdir()
    (root / "requirements.txt").write_text(f"ciris-client=={REAL['version']}  # pinned\n", encoding="utf-8")
    cfg = hc.HarnessConfig.resolve(manifest=manifest(root, PIN), env={cb.CACHE_ENV: str(tmp_path / "cache")})
    b = cfg.cards_bundle
    assert (b["version"], b["sha256"], b["files"], b["cache"]) == (REAL["version"], REAL["sha256"], REAL["files"],
                                                                   "fetched")
    assert b["commit"].startswith(REAL["commit"]) and set(b["members"]) == set(cb.BUNDLE_MEMBERS)
    old = hc.use(cfg)
    try:
        j = cp.Journey(cfg=cfg)
        steps = {d: len(cp.plan(j, d, texts=dict(DEFAULT_TEXTS)).as_dict()["steps"])
                 for d in ("new_id", "new_id_with_agent")}
        assert steps == {"new_id": 28, "new_id_with_agent": 35}, steps     # the bundle is pinned: so is its plan
        doc = mesh.gate("new_id", cfg)
        assert doc["verdict"] == "pass" and doc["gated_by"] == "producer" and doc["plan"]["steps"]
    finally:
        hc.use(old)
    again = hc.HarnessConfig.resolve(manifest=root / hc.MANIFEST_NAME, env={cb.CACHE_ENV: str(tmp_path / "cache")},
                                     fetcher=Fake(error=OSError("no second fetch")))
    assert again.cards_bundle["cache"] == "hit"


# ── a preview client's own bundle ─────────────────────────────────────────────

PREVIEW = "preview-0.6.19-cards"
PVERSION = "0.6.19+preview.g1a2b3c4"
PASSET = f"ciris-client-{PVERSION}-cards.zip"
API_URL = f"https://api.github.com/repos/{REPO}/releases/tags/{PREVIEW}"
PZIP_URL = f"https://github.com/{REPO}/releases/download/{PREVIEW}/ciris-client-0.6.19%2Bpreview.g1a2b3c4-cards.zip"


class Release:
    """An injectable fetcher that answers the GitHub API for one release, and serves its assets by URL."""

    def __init__(self, assets: dict, tag: str = PREVIEW, digests: dict | None = None):
        self.tag, self.assets, self.digests, self.urls = tag, assets, digests or {}, []

    def __call__(self, url: str, limit: int) -> bytes:
        self.urls.append(url)
        if url == f"https://api.github.com/repos/{REPO}/releases/tags/{self.tag}":
            return json.dumps({"tag_name": self.tag, "prerelease": True, "assets": [
                {"name": n, **({"digest": f"sha256:{self.digests[n]}"} if n in self.digests else {})}
                for n in self.assets]}).encode()
        for name, data in self.assets.items():
            if url == cb.download_url(REPO, self.tag, name):
                return data
        raise OSError(f"404 {url}")


def preview_assets(zip_bytes: bytes | None = None, *more: str) -> dict:
    return {PASSET: build(version=PVERSION) if zip_bytes is None else zip_bytes,
            f"ciris-client-{PVERSION}-localization.zip": b"not cards", "csd5-export.json": b"{}",
            **{n: build(version=PVERSION) for n in more}}


def test_a_preview_client_takes_its_own_releases_bundle_and_the_record_names_it(consumer, tmp_path):
    assets = preview_assets()
    fake = Release(assets)
    cfg = hc.HarnessConfig.resolve(manifest=manifest(consumer, PIN), env=env(tmp_path), fetcher=fake, client=PREVIEW)
    assert fake.urls == [API_URL, PZIP_URL]            # never the pin's v0.6.9 asset
    sha = hashlib.sha256(assets[PASSET]).hexdigest()
    assert hc.bundle_named(cfg) == {"repo": REPO, "version": PVERSION, "version_from": f"client {PREVIEW}",
                                    "tag": PREVIEW, "asset": PASSET, "client_version": PVERSION, "commit": COMMIT,
                                    "sha256": sha, "url": PZIP_URL}
    assert cfg.origin["cards"] == "cards_bundle" and cfg.card_files("CSD-001")
    assert cfg.as_dict()["cards_bundle"]["tag"] == PREVIEW


@pytest.mark.parametrize("where", ["components", "arm"])
def test_a_job_reads_the_preview_client_from_the_environment(consumer, tmp_path, where):
    e = env(tmp_path)
    pin_client = {"name": "client", "spec": "pin", "form": "pin"}
    preview_client = {"name": "client", "spec": PREVIEW, "form": "preview"}
    if where == "components":
        e["HARNESS_COMPONENTS"] = json.dumps({"client": preview_client})
    else:                                               # an A/B arm's own client replaces the run's
        e["HARNESS_COMPONENTS"] = json.dumps({"client": pin_client})
        e["HARNESS_ARM_CLIENT"] = json.dumps(preview_client)
    fake = Release(preview_assets())
    cfg = hc.HarnessConfig.resolve(manifest=manifest(consumer, PIN), env=e, fetcher=fake)
    assert cfg.cards_bundle["tag"] == PREVIEW and cfg.cards_bundle["client_version"] == PVERSION


@pytest.mark.parametrize("assets, want", [
    ({"ciris-client-0.6.19+preview.g1a2b3c4-localization.zip": b"x"}, "has no *-cards.zip asset"),
    (preview_assets(None, "ciris-client-0.6.19+preview.g9999999-cards.zip"), "has 2 *-cards.zip assets"),
    ({"cards-0.6.19-cards.zip": b"x"}, "names its bundle 'cards-0.6.19-cards.zip'"),
])
def test_a_preview_release_without_exactly_one_cards_asset_is_refused_by_name(consumer, tmp_path, assets, want):
    fake = Release(assets)
    with pytest.raises(cb.BundleError, match=r"release preview-0\.6\.19-cards of CIRISAI/CIRISClient") as e:
        hc.HarnessConfig.resolve(manifest=manifest(consumer, PIN), env=env(tmp_path), fetcher=fake, client=PREVIEW)
    assert want in str(e.value)
    assert fake.urls == [API_URL]                       # nothing downloaded, and never the pin's bundle


def test_a_preview_bundle_whose_manifest_names_another_version_is_refused(consumer, tmp_path):
    fake = Release(preview_assets(build(version="0.6.18")))
    with pytest.raises(cb.BundleError) as e:
        hc.HarnessConfig.resolve(manifest=manifest(consumer, PIN), env=env(tmp_path), fetcher=fake, client=PREVIEW)
    msg = str(e.value)
    assert f"release {PREVIEW}, asset {PASSET}" in msg
    assert f"says client_version '0.6.18', not '{PVERSION}'" in msg
    assert not list((tmp_path / "cache").rglob("manifest.json"))     # nothing kept


def test_a_preview_bundle_whose_sha256_is_not_the_releases_is_refused(consumer, tmp_path):
    assets = preview_assets()
    fake = Release(assets, digests={PASSET: "0" * 64})
    with pytest.raises(cb.BundleError, match="not the 0{64} the release names"):
        hc.HarnessConfig.resolve(manifest=manifest(consumer, PIN), env=env(tmp_path), fetcher=fake, client=PREVIEW)
    ok = Release(assets, digests={PASSET: hashlib.sha256(assets[PASSET]).hexdigest()})
    cfg = hc.HarnessConfig.resolve(manifest=manifest(consumer, PIN), env=env(tmp_path), fetcher=ok, client=PREVIEW)
    assert cfg.cards_bundle["cache"] == "fetched"
    again = hc.HarnessConfig.resolve(manifest=manifest(consumer, PIN), env=env(tmp_path), fetcher=ok, client=PREVIEW)
    assert again.cards_bundle["cache"] == "hit" and ok.urls.count(PZIP_URL) == 1


def test_a_preview_release_that_cannot_be_read_is_an_error_by_name(consumer, tmp_path):
    fake = Release(preview_assets(), tag="preview-other")
    with pytest.raises(cb.BundleError, match=f"the release {PREVIEW} of {REPO} could not be read"):
        hc.HarnessConfig.resolve(manifest=manifest(consumer, PIN), env=env(tmp_path), fetcher=fake, client=PREVIEW)


@pytest.mark.parametrize("client", ["pin", "", "v0.6.19", "sha:1a2b3c4", "none", None])
def test_every_other_client_form_takes_the_pinned_bundle_unchanged(consumer, tmp_path, client):
    fake = Fake(build())
    e = env(tmp_path)
    if client is None:                                  # a job whose run named a non-preview client
        e["HARNESS_COMPONENTS"] = json.dumps({"client": {"name": "client", "spec": "v0.6.19", "form": "tag"}})
    cfg = hc.HarnessConfig.resolve(manifest=manifest(consumer, PIN), env=e, fetcher=fake, client=client)
    assert fake.urls == [f"https://github.com/{REPO}/releases/download/v{VERSION}/ciris-client-{VERSION}-cards.zip"]
    assert cfg.cards_bundle["version"] == VERSION and cfg.cards_bundle["version_from"] == PIN["pin_from"]
    assert cfg.cards_bundle["tag"] == f"v{VERSION}"


def test_resolve_takes_the_bundle_of_the_client_the_run_spec_names(bundled, tmp_path, monkeypatch):
    from ciris_harness import resolve as r
    m, _ = bundled
    manifest(m.parent, PIN, runs="runs")
    fake = Release(preview_assets())                    # serves the preview release only: no pin asset to fetch
    monkeypatch.setattr(cb, "FETCHER", fake)
    (m.parent / "runs" / "preview.yaml").write_text(
        f"harness_run: 1\nrun: preview\ncomponents: {{client: {PREVIEW}}}\n", encoding="utf-8")
    rec = tmp_path / "records"
    assert r.main(["--root", ".", "--records", str(rec), "--inputs",
                   json.dumps({"mode": "gate", "spec": "preview"})]) == 0
    b = json.loads((rec / "resolve.json").read_text(encoding="utf-8"))["resolved"]["cards_bundle"]
    assert (b["tag"], b["asset"], b["client_version"]) == (PREVIEW, PASSET, PVERSION)
    assert fake.urls == [API_URL, PZIP_URL]


# ── the one read of the GitHub API: its token, and what GitHub says when it refuses ───────────────────────────────

TOKEN = "ghs_planted0123456789abcdefPLANTED"
PREVIEW_CLIENT = json.dumps({"client": {"name": "client", "spec": PREVIEW, "form": "preview"}})


def refusal(code: int = 403, reason: str = "rate limit exceeded", headers: dict | None = None) -> Exception:
    """What `fetch` raises when GitHub answers the API read with `code` (urllib's own error)."""
    import urllib.error
    return urllib.error.HTTPError(API_URL, code, reason, headers or {}, io.BytesIO(b""))


def no_token(monkeypatch) -> None:
    for name in cb.TOKEN_ENVS:
        monkeypatch.delenv(name, raising=False)


def test_a_read_github_refuses_as_too_many_requests_says_so_and_what_raises_the_limit(consumer, tmp_path, monkeypatch):
    """CIRISAgent runs 51058427649 and 51113576957: the gate job's read of the preview release was sent without a
    token, and its record said "HTTPError: HTTP Error 403: rate limit exceeded" and no more."""
    no_token(monkeypatch)
    with pytest.raises(cb.BundleError) as e:
        hc.HarnessConfig.resolve(manifest=manifest(consumer, PIN), env=env(tmp_path), fetcher=Fake(error=refusal()),
                                 client=PREVIEW)
    assert str(e.value) == (
        f"the card bundle for client {PREVIEW}: the release {PREVIEW} of {REPO} could not be read: {API_URL}: "
        "GitHub refused the read as too many requests (HTTP 403: rate limit exceeded). No token was sent ($GH_TOKEN "
        "or $GITHUB_TOKEN: neither is set), and GitHub counts such a read against the address it comes from, which a "
        "hosted runner shares with other jobs. A token in $GH_TOKEN raises the limit: in a workflow, `GH_TOKEN: "
        "${{ github.token }}` in the job's `env`")


@pytest.mark.parametrize("error, want", [
    (refusal(), "as too many requests (HTTP 403: rate limit exceeded), though a token was sent ($GH_TOKEN or "
                "$GITHUB_TOKEN is set): that token's own limit is used up"),
    (refusal(429, "Too Many Requests", {"retry-after": "60"}), "as too many requests (HTTP 429: Too Many Requests), "
                                                               "though a token was sent"),
    (refusal(403, "Forbidden"), "GitHub refused the read (HTTP 403: Forbidden), though a token was sent ($GH_TOKEN "
                                "or $GITHUB_TOKEN is set): that token may not read this repository"),
], ids=["the-limit", "429", "forbidden"])
def test_a_refusal_with_a_token_set_says_a_token_was_sent_and_never_the_token(consumer, tmp_path, monkeypatch, error,
                                                                              want):
    no_token(monkeypatch)
    monkeypatch.setenv("GH_TOKEN", TOKEN)
    with pytest.raises(cb.BundleError) as e:
        hc.HarnessConfig.resolve(manifest=manifest(consumer, PIN), env=env(tmp_path), fetcher=Fake(error=error),
                                 client=PREVIEW)
    assert want in str(e.value) and TOKEN not in str(e.value) and "raises the limit" not in str(e.value)


def test_what_github_says_decides_whether_it_was_too_many_requests(monkeypatch):
    no_token(monkeypatch)
    many = "GitHub refused the read as too many requests (HTTP 403: Forbidden). No token was sent"
    assert cb.refused(refusal(403, "Forbidden", {"x-ratelimit-remaining": "0"})).startswith(many)
    assert cb.refused(refusal(403, "Forbidden", {"retry-after": "30"})).startswith(many)
    plain = cb.refused(refusal(403, "Forbidden", {"x-ratelimit-remaining": "41"}))
    assert plain.startswith("GitHub refused the read (HTTP 403: Forbidden). No token was sent")
    assert "refuses it this way when that address has made too many" in plain and "raises the limit" in plain
    # any other failure keeps its own words
    assert cb.refused(refusal(404, "Not Found")) == "" and cb.refused(OSError("unreachable")) == ""
    assert cb.refused(refusal(500, "Server Error")) == ""


def test_the_token_is_sent_with_the_read_of_the_github_api_and_not_with_a_download(monkeypatch):
    seen = []

    class Answer:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self, n):
            return b"{}"

    def urlopen(req, timeout=None):
        seen.append((req.full_url, req.get_header("Authorization"), timeout))
        return Answer()
    monkeypatch.setattr(cb.urllib.request, "urlopen", urlopen)
    no_token(monkeypatch)
    monkeypatch.setenv("GH_TOKEN", TOKEN)
    assert cb.fetch(API_URL, 10) == b"{}" and cb.fetch(PZIP_URL, 10) == b"{}"
    assert seen == [(API_URL, f"Bearer {TOKEN}", cb.FETCH_TIMEOUT_S), (PZIP_URL, None, cb.FETCH_TIMEOUT_S)]
    no_token(monkeypatch)
    cb.fetch(API_URL, 10)
    assert seen[-1] == (API_URL, None, cb.FETCH_TIMEOUT_S)


def test_the_gate_reads_the_api_for_a_preview_client_and_its_record_says_why_github_refused(bundled, tmp_path,
                                                                                         monkeypatch):
    """Why the gate job has the caller's token: `mesh --kind gate` takes the cards, a preview client's through the
    GitHub API. Without a token on the runner, this is the record it writes."""
    from ciris_harness import mesh
    no_token(monkeypatch)
    monkeypatch.setenv("HARNESS_COMPONENTS", PREVIEW_CLIENT)
    fake = Fake(error=refusal())
    monkeypatch.setattr(cb, "FETCHER", fake)
    rec = tmp_path / "records"
    assert mesh.main(["--kind", "gate", "--records", str(rec)]) == 1
    doc = json.loads((rec / "gate.json").read_text(encoding="utf-8"))
    assert fake.urls == [API_URL] and doc["verdict"] == "error"
    assert f"could not be read: {API_URL}: GitHub refused the read as too many requests (HTTP 403: rate limit " \
           "exceeded). No token was sent" in doc["failure"]


def test_the_joint_check_takes_the_cards_too_so_its_step_has_the_token(bundled, tmp_path, monkeypatch):
    from ciris_harness import joint
    no_token(monkeypatch)
    monkeypatch.setenv("HARNESS_COMPONENTS", PREVIEW_CLIENT)
    fake = Fake(error=refusal())
    monkeypatch.setattr(cb, "FETCHER", fake)
    out = tmp_path / "joint"
    assert joint.main(["--spec", "pair", "--records", str(tmp_path / "r"), "--evidence", str(tmp_path / "e"),
                       "--out", str(out)]) == 0
    doc = json.loads((out / "joint-spec.json").read_text(encoding="utf-8"))
    assert fake.urls == [API_URL] and doc["verdict"] == "error"
    assert "GitHub refused the read as too many requests" in doc["failure"]
