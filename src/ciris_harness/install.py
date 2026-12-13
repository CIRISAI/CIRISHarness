"""Components installed for a mesh-holding job: what `resolve` decided, put on this runner, before the mesh clock.

    ciris-harness install --work "$W"                  # reads $HARNESS_COMPONENTS; writes <work>/installed.json

`resolve` decides each component ONCE (components.py); this module installs exactly that decision, each into its own
venv under the work directory, and checks what it installed is what was decided:

  server  pin, vX.Y.Z      pip install ciris-server==<the release's PyPI version>
          test-X.Y.Z-<8>   the candidate prerelease's wheels from its GitHub release (`gh release download`), then
                           pip install --find-links <those> ciris-server==X.Y.Z (never from an index alone)
          pypi:X.Y.Z       pip download --no-deps, the file's sha256 checked against the one `resolve` recorded from
                           PyPI, then installed from that file
          wheel:<url>      fetched again, its sha256 checked against the run's, then installed from the file
          build            the consumer's own build (build.py), which the workflow's `build` job uploaded as
                           `harness-build-<name>` and this job downloaded under <work>/builds (or $HARNESS_BUILDS):
                           its build.json must name the resolved commit, the file's sha256 must be the one the build
                           recorded, the execute bit (which an artifact drops) is restored, and `--version` must say
                           what it said on the build's runner. A build the manifest did not declare is UNIMPLEMENTED.
                           A build PER PLATFORM (`runs_on` a map of runner OS to label) is the one built for
                           this runner's OS (build.json `platform`); an OS the map does not name is UNIMPLEMENTED.
                           A WHEEL build (`kind: wheel`) is not installed here: its sha256 is checked and its path is
                           handed to the consumer (HARNESS_<NAME>_WHEEL, the leg's `builds`, a suite's
                           `{<name>_wheel}`), whose host installs it. A platform wheel built on another OS is
                           UNIMPLEMENTED by name; a pure-Python one (`py*-none-any`) is usable on any OS
  agent   the same forms, with ciris-agent
  client  never installed here: an app is the platform job's
  edge    nothing of its own: it is the server build's pin (an `edge:` rev is unimplemented in components.py)

After an install the server's `ciris-server --version` must name the decided version, or the install FAILED: a
runner that quietly installed something else is the drift the resolver exists to stop (CIRISClient#166).

A local binary (`--server-bin PATH`, for a run on a desktop) is recorded as `local` with what its `--version` says;
it is never presented as the resolved release.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from ciris_harness import components as comp
from ciris_harness import harness_config as hc

INSTALLED, LOCAL, UNIMPLEMENTED, UNUSED, FAILED = "installed", "local", "unimplemented", "unused", "failed"
INSTALLABLE = ("server", "agent")
CONSOLE = {"server": "ciris-server", "agent": "ciris-agent"}
STATE = "installed.json"


@dataclass
class Installed:
    name: str
    status: str
    version: str = ""
    bin: str = ""
    python: str = ""
    note: str = ""
    detail: dict = field(default_factory=dict)

    @property
    def usable(self) -> bool:
        return self.status in (INSTALLED, LOCAL)

    def as_dict(self) -> dict:
        return {"name": self.name, "status": self.status, "version": self.version, "bin": self.bin,
                "python": self.python, "note": self.note, "detail": dict(self.detail)}


def _venv_bin(venv: Path) -> Path:
    return venv / ("Scripts" if os.name == "nt" else "bin")


def _run(cmd: list, **kw) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, **kw)


def version_of(binary: str, run: Callable = _run) -> str:
    """What `<bin> --version` says on its first line ("ciris-server 0.6.7" -> "0.6.7"), or ""."""
    try:
        got = run([binary, "--version"], timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    first = (got.stdout or "").strip().splitlines()[:1]
    return first[0].split()[-1].lstrip("v") if first and first[0].split() else ""


def _sha256(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def install_one(c: dict, work: Path, *, run: Callable = _run, fetch: Callable = comp.fetch,
                python: str = sys.executable) -> Installed:
    """One component identity (components.Component.as_dict()) installed into <work>/venvs/<name>."""
    name, form, status = c.get("name"), c.get("form"), c.get("status")
    if status == comp.UNUSED or form == "none":
        return Installed(name, UNUSED, note=c.get("note") or f"{name} is not part of this run")
    if name == "client":
        return Installed(name, UNUSED, note="the client is installed by the platform job (an app), never here")
    if name == "edge":
        return Installed(name, UNIMPLEMENTED if status == comp.UNIMPLEMENTED else UNUSED,
                         note=c.get("note") or "edge is the server build's own pin; nothing to install")
    if status == comp.UNIMPLEMENTED:
        return Installed(name, UNIMPLEMENTED, note=c.get("note") or "unimplemented")
    if form == "build":
        return install_built(c, work, run=run)
    dist = comp.PYPI_NAMES[name]
    detail = c.get("detail") or {}
    venv = Path(work) / "venvs" / name
    dl = Path(work) / "downloads" / name
    dl.mkdir(parents=True, exist_ok=True)
    got = run([python, "-m", "venv", str(venv)], timeout=300)
    if got.returncode != 0:
        return Installed(name, FAILED, note=f"python -m venv failed: {(got.stderr or got.stdout)[-400:]}")
    py = str(_venv_bin(venv) / ("python.exe" if os.name == "nt" else "python"))
    pip = [py, "-m", "pip", "install", "--quiet", "--disable-pip-version-check"]
    want = ""
    if form in ("pin", "tag"):
        want = str(detail.get("pypi") or c.get("version", "")).lstrip("v")
        cmd = pip + [f"{dist}=={want}"]
    elif form == "candidate":
        want = str(detail.get("pypi") or "")
        tag = c.get("version", "")
        g = run(["gh", "release", "download", tag, "-R", comp.REPOS[name], "-p", "*.whl", "-D", str(dl),
                 "--clobber"], timeout=600)
        if g.returncode != 0:
            return Installed(name, FAILED, want, note=f"gh release download {tag}: {(g.stderr or g.stdout)[-400:]}")
        cmd = pip + ["--find-links", str(dl), f"{dist}=={want}"]
    elif form == "pypi":
        want = c.get("version", "")
        g = run([py, "-m", "pip", "download", "--quiet", "--no-deps", "--only-binary", ":all:", "-d", str(dl),
                 f"{dist}=={want}"], timeout=600)
        if g.returncode != 0:
            return Installed(name, FAILED, want, note=f"pip download {dist}=={want}: {(g.stderr or g.stdout)[-400:]}")
        files = sorted(dl.glob("*.whl"))
        if not files:
            return Installed(name, FAILED, want, note=f"pip download {dist}=={want} left no wheel")
        f = files[-1]
        known = {x.get("filename"): x.get("sha256") for x in detail.get("files") or []}
        if f.name not in known:
            return Installed(name, FAILED, want, note=f"{f.name} is not among the files resolve recorded for "
                                                      f"{dist}=={want} ({sorted(known)})")
        if known[f.name] != _sha256(f):
            return Installed(name, FAILED, want, note=f"{f.name} has sha256 {_sha256(f)}, resolve recorded "
                                                      f"{known[f.name]}")
        cmd = pip + [str(f)]
    elif form == "wheel":
        want = c.get("version", "")
        data = fetch(detail["url"])
        if hashlib.sha256(data).hexdigest() != detail.get("sha256"):
            return Installed(name, FAILED, want, note=f"{detail['url']} no longer has the sha256 the run named "
                                                      f"({detail.get('sha256')})")
        f = dl / detail.get("filename", "component.whl")
        f.write_bytes(data)
        cmd = pip + [str(f)]
    else:
        return Installed(name, UNIMPLEMENTED, note=f"{name} form {form!r} is not installed by this harness")
    got = run(cmd, timeout=1200)
    if got.returncode != 0:
        return Installed(name, FAILED, want, note=f"{' '.join(cmd[3:])[:200]}: {(got.stderr or got.stdout)[-600:]}")
    binary = _venv_bin(venv) / (CONSOLE[name] + (".exe" if os.name == "nt" else ""))
    inst = Installed(name, INSTALLED, want, str(binary) if binary.exists() else "", py,
                     detail={"venv": str(venv), "form": form})
    if name == "server":
        if not binary.exists():
            return Installed(name, FAILED, want, note=f"{dist}=={want} installed no `{CONSOLE[name]}` console script")
        says = version_of(str(binary), run)
        inst.detail["says"] = says
        if want and says != want:
            return Installed(name, FAILED, want, str(binary), py,
                             note=f"the installed ciris-server says {says or 'nothing'} to --version; the run "
                                  f"resolved {want}")
    return inst


#: where a job downloaded the build artifacts (default <work>/builds)
BUILDS_ENV = "HARNESS_BUILDS"


def builds_dir(work: Path, env: Optional[dict] = None) -> Path:
    env = os.environ if env is None else env
    return Path(env[BUILDS_ENV]) if env.get(BUILDS_ENV) else Path(work) / "builds"


def this_os(system: Optional[str] = None) -> str:
    """This runner's OS as a build-per-platform key (harness_config.BUILD_OSES), or "" for another."""
    if system is None:
        from ciris_harness.build import runner_os  # noqa: PLC0415 - build imports this module
        system = runner_os()
    return next((k for k, v in hc.OS_SYSTEM.items() if v == system), "")


def install_built(c: dict, work: Path, *, run: Callable = _run, env: Optional[dict] = None,
                  system: Optional[str] = None) -> Installed:
    """A component the `build` job built: found by its build.json under the builds directory, and checked. A build
    per platform (its `runs_on` a map) is the one built for this runner's OS; an OS the map does not name is
    UNIMPLEMENTED by name, never another OS's build."""
    name, detail = c.get("name"), c.get("detail") or {}
    where = builds_dir(work, env)
    per_os = detail.get("runs_on") if isinstance(detail.get("runs_on"), dict) else None
    here = this_os(system) if per_os is not None else ""
    if per_os is not None and here not in per_os:
        return Installed(name, UNIMPLEMENTED, c.get("version", ""),
                         note=f"`build.{name}.runs_on` builds {name} on {sorted(per_os)}, and this runner is "
                              f"{here or system or 'of another OS'}: there is no build of {name} for it",
                         detail={"form": "build", "ref": c.get("commit") or detail.get("ref", ""),
                                 "runner_os": here, "platforms": sorted(per_os)})
    states = []
    for p in sorted(where.rglob("build.json")) if where.is_dir() else []:
        try:
            doc = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(doc, dict) and doc.get("component") == name and (per_os is None
                                                                       or doc.get("platform") == here):
            states.append((p, doc))
    if not states:
        art = f"harness-build-{name}" + (f"-{here}" if per_os is not None else "")
        return Installed(name, FAILED, c.get("version", ""),
                         note=f"no build of {name}" + (f" for {here}" if per_os is not None else "")
                              + f" under {where} (the build job's artifact {art}; was it downloaded?)")
    if len(states) > 1:
        return Installed(name, FAILED, note=f"{len(states)} builds of {name} under {where}: "
                                            f"{[p.as_posix() for p, _ in states]}")
    p, doc = states[0]
    want_ref = c.get("commit") or detail.get("ref", "")
    if doc.get("ref") != want_ref:
        return Installed(name, FAILED, note=f"the build of {name} is of {str(doc.get('ref'))[:12]}, and the run "
                                            f"resolved {str(want_ref)[:12]}")
    binary = p.parent / str(doc.get("file") or "")
    if not doc.get("file") or not binary.is_file():
        return Installed(name, FAILED, note=f"{p} names {doc.get('file')!r}, which is not beside it")
    if _sha256(binary) != doc.get("sha256"):
        return Installed(name, FAILED, note=f"{binary} has sha256 {_sha256(binary)}; the build recorded "
                                            f"{doc.get('sha256')}")
    if doc.get("kind") == "wheel":
        return _wheel_built(name, doc, binary, want_ref)
    plat = {"platform": doc["platform"], "runs_on": doc.get("runs_on")} if doc.get("platform") else {}
    binary.chmod(binary.stat().st_mode | 0o111)        # an artifact does not keep the execute bit
    says = version_of(str(binary), run)
    if says != (doc.get("version") or ""):
        return Installed(name, FAILED, says, str(binary),
                         note=f"the built {name} says {says or 'nothing'} to --version here ({sys.platform}), and "
                              f"said {doc.get('version') or 'nothing'} on the build's runner "
                              f"({doc.get('runs_on') or '?'}); a build runs only on a runner like the one it was "
                              "built on")
    return Installed(name, INSTALLED, says or c.get("version", ""), str(binary), "",
                     note=f"the consumer's build at {want_ref[:12]}",
                     detail={"form": "build", "ref": want_ref, "cmd": doc.get("cmd"), "output": doc.get("output"),
                             "sha256": doc.get("sha256"), "says": says, "duration_s": doc.get("duration_s"), **plat})


def _wheel_built(name: str, doc: dict, wheel: Path, ref: str) -> Installed:
    """A wheel the build job built, checked (its sha256 already was): handed to the consumer's host, which installs
    it. Usable on this runner when it is pure Python, or was built on a runner of this OS; else UNIMPLEMENTED."""
    from ciris_harness.build import runner_os  # noqa: PLC0415 - build imports this module
    facts = doc.get("wheel") or {}
    here, there = runner_os(), str(doc.get("os") or "")
    any_os = bool(facts.get("any_os"))
    detail = {"form": "build", "kind": "wheel", "ref": ref, "cmd": doc.get("cmd"), "output": doc.get("output"),
              "wheel": str(wheel), "filename": wheel.name, "sha256": doc.get("sha256"), "any_os": any_os,
              "built_on": there, "tags": facts.get("tags"), "duration_s": doc.get("duration_s"),
              **({"platform": doc["platform"], "runs_on": doc.get("runs_on")} if doc.get("platform") else {})}
    version = str(doc.get("version") or "")
    if not any_os and there != here:
        return Installed(name, UNIMPLEMENTED, version,
                         note=f"the built {name} is {wheel.name}, a {(facts.get('tags') or {}).get('platform', '?')} "
                              f"wheel built on {there or 'an unrecorded OS'} ({doc.get('runs_on') or '?'}); this "
                              f"runner is {here}, and a platform wheel runs only on a runner like the one it was "
                              "built on (a pure-Python py*-none-any wheel would run anywhere)",
                         detail=detail)
    why = (f"a pure-Python wheel, usable on any OS (built on {there})" if any_os else f"built on {there}, as here")
    return Installed(name, INSTALLED, version, "", "",
                     note=f"the consumer's build at {ref[:12]}: {wheel.name}, {why}; the host installs it",
                     detail=detail)


def install(identities: Optional[dict], work: Path, *, local: Optional[dict] = None, run: Callable = _run,
            fetch: Callable = comp.fetch, only=INSTALLABLE, built_only: bool = False) -> dict:
    """name -> Installed for every installable component; `local` maps a name to a binary on this machine."""
    out: dict = {}
    local = local or {}
    for name in only:
        if name in local:
            b = str(Path(local[name]).resolve())
            out[name] = Installed(name, LOCAL, version_of(b, run), b, sys.executable,
                                  note=f"a local binary ({b}), not the resolved release",
                                  detail={"says": version_of(b, run)})
            continue
        c = (identities or {}).get(name)
        if built_only and not (isinstance(c, dict) and c.get("form") == "build"):
            continue
        if not isinstance(c, dict):
            out[name] = Installed(name, UNUSED, note=f"{name}: resolve named no identity")
            continue
        out[name] = install_one(c, work, run=run, fetch=fetch)
    Path(work).mkdir(parents=True, exist_ok=True)
    (Path(work) / STATE).write_text(json.dumps({k: v.as_dict() for k, v in out.items()}, indent=1),
                                    encoding="utf-8")
    return out


def main(argv: Optional[list] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--work", default=os.environ.get("RUNNER_TEMP", ".") + "/harness")
    ap.add_argument("--server-bin", help="a local ciris-server instead of the resolved one (recorded as local)")
    ap.add_argument("--built-only", action="store_true",
                    help="install only the components the build job built (the platform job's use)")
    ap.add_argument("--github-env", type=Path,
                    help="append HARNESS_<NAME>_BIN (a wheel: HARNESS_<NAME>_WHEEL) and HARNESS_<NAME>_BUILT for "
                         "each built component")
    args = ap.parse_args(argv)
    out = install(comp.from_env(), Path(args.work), local={"server": args.server_bin} if args.server_bin else None,
                  built_only=args.built_only)
    for v in out.values():
        print(f"{v.name:>6}: {v.status:<13} {v.version or '-'} {v.bin}" + (f"   # {v.note}" if v.note else ""))
    if args.github_env:
        with args.github_env.open("a", encoding="utf-8") as fh:
            for v in out.values():
                if v.status == INSTALLED and v.detail.get("form") == "build":
                    n = v.name.upper()
                    if v.detail.get("kind") == "wheel":
                        fh.write(f"HARNESS_{n}_WHEEL={v.detail['wheel']}\nHARNESS_{n}_BUILT={v.detail['ref']}\n")
                    else:
                        fh.write(f"HARNESS_{n}_BIN={v.bin}\nHARNESS_{n}_BUILT={v.detail['ref']}\n")
    return 1 if any(v.status == FAILED for v in out.values()) else 0


if __name__ == "__main__":
    raise SystemExit(main())
