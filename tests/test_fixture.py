"""Fixtures (issue #13 A1, A7): a roll's home taken from `{url, sha256}` (https only, capped, digest checked,
extracted only when every entry stays inside the home), and a run's home packed into a fixture with a manifest,
only a home the run created, only from a run that passed. A planted escape, symlink, oversize zip and foreign home
are each refused by name."""

from __future__ import annotations

import hashlib
import io
import json
import os
import socket
import stat
import zipfile

import pytest

from ciris_harness import fixture as fx
from ciris_harness import resolve as r
from ciris_harness import roll as rl
from ciris_harness import run_spec
from ciris_harness import teardown as td


def zipped(files: dict, links: dict | None = None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for k, v in files.items():
            z.writestr(k, v)
        for k, target in (links or {}).items():
            info = zipfile.ZipInfo(k)
            info.external_attr = (stat.S_IFLNK | 0o777) << 16
            z.writestr(info, target)
    return buf.getvalue()


def ref(data: bytes) -> dict:
    return {"url": "https://example.org/f.zip", "sha256": hashlib.sha256(data).hexdigest()}


def test_a_url_fixture_is_fetched_with_a_cap_checked_and_extracted(tmp_path):
    data = zipped({"data/agent.db": "rows", fx.MANIFEST: json.dumps({"name": "f", "harness_fixture": 1})})
    seen = []
    got = fx.take(ref(data), tmp_path / "home", lambda url, limit: seen.append(limit) or data)
    assert seen == [fx.FETCH_MAX_BYTES] and (tmp_path / "home" / "data" / "agent.db").read_text() == "rows"
    assert got["files"] == 2 and got["manifest"]["name"] == "f" and got["sha256"] == ref(data)["sha256"]


@pytest.mark.parametrize("files, links, want", [
    ({"../outside": "x"}, None, "leaves the home"),
    ({"/etc/passwd": "x"}, None, "leaves the home"),
    ({"a/../../b": "x"}, None, "leaves the home"),
    ({"ok": "x"}, {"link": "/etc"}, "is a symlink"),
])
def test_an_entry_that_would_leave_the_home_is_refused_and_nothing_is_written(tmp_path, files, links, want):
    data = zipped(files, links)
    with pytest.raises(fx.FixtureError, match=want):
        fx.take(ref(data), tmp_path / "home", lambda u, n: data)
    assert not (tmp_path / "home").exists() or not any((tmp_path / "home").iterdir())


def test_a_fixture_over_the_cap_a_wrong_digest_and_a_plain_url_are_refused(tmp_path, monkeypatch):
    data = zipped({"a": "x" * 100})
    with pytest.raises(fx.FixtureError, match="has sha256"):
        fx.take({**ref(data), "sha256": "0" * 64}, tmp_path / "h", lambda u, n: data)
    monkeypatch.setattr(fx, "FETCH_MAX_BYTES", 10)
    with pytest.raises(fx.FixtureError, match="larger than 10 bytes"):
        fx.take(ref(data), tmp_path / "h", lambda u, n: data)
    with pytest.raises(fx.FixtureError, match="url is https://"):
        fx.take({**ref(data), "url": "http://example.org/f.zip"}, tmp_path / "h", lambda u, n: data)
    monkeypatch.setattr(fx, "EXTRACT_MAX_BYTES", 50)
    monkeypatch.setattr(fx, "FETCH_MAX_BYTES", 10 ** 6)
    with pytest.raises(fx.FixtureError, match="unpacks to more than 50 bytes"):
        fx.take(ref(data), tmp_path / "h", lambda u, n: data)


def test_the_roll_takes_a_url_named_by_the_target_and_resolve_lets_it_through(tmp_path):
    data = zipped({"data/agent.db": "rows"})
    target = f"https://example.org/f.zip#sha256={hashlib.sha256(data).hexdigest()}"
    got = rl.fetch_fixture({"pick": "x"}, tmp_path / "home", tmp_path, target=target, fetch=lambda u, n: data)
    assert got["kind"] == "url" and (tmp_path / "home" / "data" / "agent.db").is_file()
    assert r.artifact_fixture({"fixture": {"pick": "x"}}, target) == ""
    assert "unimplemented" in r.artifact_fixture({"fixture": {"pick": "x"}}, "123/upgrade-fixture-x")
    with pytest.raises(rl.RollError, match="url is https://"):
        rl.validate({"fixture": {"url": "http://x/f.zip", "sha256": "0" * 64}, "boot": {"cmd": "x", "ready": "y"},
                     "check": "c"})


# ── making one ───────────────────────────────────────────────────────────────

def home_with_everything(work):
    home = work / "roll" / "home"
    (home / "data").mkdir(parents=True)
    (home / "logs").mkdir()
    (home / "data" / "agent.db").write_bytes(b"rows")
    (home / "keys.json").write_text('{"seed": "the node key"}')
    (home / "logs" / "incidents.log").write_text("ERROR")
    (home / "data" / "agent.lock").write_text("")
    (home / "node.pid").write_text("123")
    s = socket.socket(socket.AF_UNIX)
    here = os.getcwd()
    os.chdir(home)                                   # AF_UNIX paths are short: bind by a relative name
    try:
        s.bind("api.sock")
    finally:
        os.chdir(here)
        s.close()
    os.symlink("/etc/hosts", home / "hosts")
    td.register_home(work, home)
    return home


@pytest.mark.skipif(not hasattr(socket, "AF_UNIX"), reason="a socket file needs AF_UNIX")
def test_a_created_home_is_packed_with_sockets_locks_and_logs_left_out_and_is_reproducible(tmp_path):
    work = tmp_path / "w"
    home = home_with_everything(work)
    meta = {"home": "roll", "commit": "f" * 40, "components": {"agent": {"version": "2.9.0"}}}
    doc = fx.pack(home, work / "fixture", "upgrade-fixture-agent", created=td.registered_homes(work), work=work,
                  meta=meta)
    names = sorted(zipfile.ZipFile(work / "fixture" / "upgrade-fixture-agent.zip").namelist())
    assert names == ["data/agent.db", fx.MANIFEST, "keys.json"]
    why = {x["path"]: x["why"] for x in doc["left_out"]}
    assert set(why) == {"api.sock", "hosts", "logs/incidents.log", "data/agent.lock", "node.pid"}
    assert why["api.sock"].startswith("not a regular file") and "excluded by" in why["data/agent.lock"]
    assert doc["sha256"] == hashlib.sha256((work / "fixture" / "upgrade-fixture-agent.zip").read_bytes()).hexdigest()
    assert json.loads((work / "fixture" / "upgrade-fixture-agent.json").read_text())["commit"] == "f" * 40
    assert "not redacted" in doc["warning"]
    again = fx.pack(home, work / "fixture2", "upgrade-fixture-agent", created=td.registered_homes(work), work=work,
                    meta=meta)
    assert again["sha256"] == doc["sha256"]                       # the same home packs to the same bytes
    # and a later run takes it back by URL
    data = (work / "fixture" / "upgrade-fixture-agent.zip").read_bytes()
    got = fx.take({"url": "https://example.org/x.zip", "sha256": doc["sha256"]}, tmp_path / "later", lambda u, n: data)
    assert got["manifest"]["home"] == "roll" and (tmp_path / "later" / "keys.json").is_file()


def test_a_home_the_run_did_not_create_is_refused(tmp_path):
    work = tmp_path / "w"
    mine = work / "roll" / "home"
    mine.mkdir(parents=True)
    (mine / "a").write_text("x")
    with pytest.raises(fx.FixtureError, match="is not a home this run created"):
        fx.pack(mine, work / "fixture", "f", created=[], work=work)
    elsewhere = tmp_path / "someone" / "home"
    elsewhere.mkdir(parents=True)
    (elsewhere / "a").write_text("x")
    with pytest.raises(fx.FixtureError, match="is not a home this run created"):
        fx.pack(elsewhere, work / "fixture", "f", created=[str(elsewhere)], work=work)


@pytest.mark.parametrize("doc, want", [
    ({"home": "roll"}, "fixture_out.name is a name"),
    ({"home": "../x", "name": "f"}, "fixture_out.home is a name"),
    ({"home": "roll", "name": "f", "exclude": "*.log"}, "exclude is a list of patterns"),
    ({"home": "roll", "name": "f", "keep": True}, "unknown member(s) ['keep']"),
])
def test_fixture_out_is_checked_by_name(doc, want):
    with pytest.raises(run_spec.SpecError) as e:
        run_spec.validate({"harness_run": 1, "run": "x", "fixture_out": doc})
    assert want in str(e.value)
