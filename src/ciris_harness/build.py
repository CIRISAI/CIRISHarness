"""The reusable workflow's `build` job: the consumer's OWN build of a component, run, checked and handed on.

    ciris-harness build --records records --out "$RUNNER_TEMP/harness-build"     # reads $HARNESS_BUILD

WHY. A consumer's pull request has to test its own build, not a release: without this every PR run of CIRISServer
read `unimplemented` (`server: build`), so its mesh CI could not move onto the harness (CIRISServer#987).

WHAT IT KNOWS. Nothing about Rust, Cargo or any one consumer. The consumer's manifest says, per component
(harness_config.builds_of):

    "build": {"server": {"cmd": "cargo build --profile harness --bin ciris-server",
                         "output": "target/harness/ciris-server",
                         "setup_action": "./.github/actions/harness-build-setup",
                         "runs_on": "ubuntu-latest", "timeout_minutes": 60}}

`resolve` turns a `build` / `build:<sha>` component into one entry of the job's matrix ($HARNESS_BUILD, the entry
as JSON: component, ref, cmd, output, ...). The workflow checks the consumer out at `ref` and runs its setup action
(toolchains and caches are the consumer's); this module then:

  1. runs `cmd` at the consumer's root as an argv (split like a shell, run without one), through retry-on-fetch
     (fetch_retry.py: a fetch failure is retried, a compile error never), bounded by `timeout_minutes`;
  2. checks `output` exists, is a file and is executable: a build that "passed" and produced nothing is a FAIL;
  3. records its sha256 and what `<output> --version` says, and the build's duration;
  4. stages the binary and `build.json` (all of the above) in --out, which the workflow uploads as
     `harness-build-<component>`; the mesh and platform jobs download it, and install.py installs it as form
     `build` (the execute bit restored, the sha256 checked against build.json, the version asked again);
  5. writes `build-<component>.json` in --records, so the merged run record names the build's ref, command,
     duration, output sha256 and version, and a failed build is the run's `fail`, by name.

A WHEEL (`"kind": "wheel"`, `"output": "dist/*.whl"`). The agent's build is a wheel the leg installs, not an
executable. Then step 2 is: the glob matches exactly one file (none, or several, is a FAIL naming them), whose name
parses as a wheel's (PEP 427) and whose `*.dist-info/METADATA` names the same version as the file name; step 3
records the wheel's own version, its tags, and whether it is pure Python (`py*-none-any`: usable on a runner of any
OS) instead of asking `--version`. The runner's OS is recorded for every build, so install.py can say by name that a
platform wheel built on one OS is `unimplemented` on another.

A BUILD PER PLATFORM (`"runs_on": {"linux": ..., "macos": ..., "windows": ...}`). resolve writes one entry per OS
the run's legs need, with `platform` and `name` `<component>-<os>`; the same cmd runs on each runner. The entry's
runner must be of that OS (a `runs_on.macos` that names a Linux runner is a FAIL by name), the record names the
platform beside its runner and sha256, and the artifacts are `harness-build-<component>-<os>` and the record
`build-<component>-<os>.json`, so each leg installs the build for its own OS.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform as _platform
import re
import shlex
import shutil
import signal
import subprocess
import sys
import threading
import time
import zipfile
from email.parser import HeaderParser
from pathlib import Path
from typing import Callable, Optional

from ciris_harness import components as comp
from ciris_harness import fetch_retry
from ciris_harness import harness_config as hc
from ciris_harness import install as inst
from ciris_harness import teardown as td

#: the environment variable the workflow passes the matrix entry in (toJSON(matrix.build))
ENV = "HARNESS_BUILD"
#: what the staged directory says about the binary beside it
STATE = "build.json"
#: the artifact a component's build is uploaded as, and the mesh and platform jobs download
ARTIFACT_PREFIX = "harness-build-"
#: rc of a build the engine ended at its limit (as coreutils `timeout` says it)
TIMED_OUT = 124
#: The workflow's limits (literals in harness.yml; a test holds them to these): the build step is a few minutes
#: over the engine's own bound, so the engine ends a hung build first and still writes its record; the job bounds
#: checkout and install (10 each), the setup action (40), the build step and the two uploads (15 each).
SETUP_STEP_MIN = 40
BUILD_STEP_MIN = hc.BUILD_MAX_MINUTES + 5
JOB_TIMEOUT_MIN = 10 + 10 + 10 + SETUP_STEP_MIN + BUILD_STEP_MIN + 15 + 15


#: A wheel's file name (PEP 427): name-version[-build]-python-abi-platform.whl
WHEEL_FILE_RE = re.compile(r"^(?P<dist>[^-]+)-(?P<version>[^-]+)(?:-(?P<build>\d[^-]*))?-(?P<python>[^-]+)"
                           r"-(?P<abi>[^-]+)-(?P<platform>[^-]+)\.whl$")


def runner_os() -> str:
    """The OS of the runner a build ran on, or an install runs on: Linux, Darwin or Windows."""
    return _platform.system()


def wheel_facts(path: Path) -> dict:
    """What a wheel says about itself: {filename, dist, version, tags, any_os}; ValueError naming what is wrong.
    `any_os` is a pure-Python wheel (every python tag `py*`, abi `none`, platform `any`): one file for every OS."""
    m = WHEEL_FILE_RE.match(path.name)
    if not m:
        raise ValueError(f"`{path.name}` is not a wheel's file name (name-version-python-abi-platform.whl)")
    try:
        with zipfile.ZipFile(path) as z:
            metas = [n for n in z.namelist() if re.fullmatch(r"[^/]+\.dist-info/METADATA", n)]
            if len(metas) != 1:
                raise ValueError(f"`{path.name}` has {len(metas)} *.dist-info/METADATA files; a wheel has one")
            meta = HeaderParser().parsestr(z.read(metas[0]).decode("utf-8", errors="replace"))
    except zipfile.BadZipFile as e:
        raise ValueError(f"`{path.name}` is not a zip archive ({e})") from None
    says = str(meta.get("Version") or "").strip()
    if says != m.group("version"):
        raise ValueError(f"`{path.name}` is version {m.group('version')} by its name, and its METADATA says "
                         f"{says or 'no version'}")
    py, abi, plat = m.group("python"), m.group("abi"), m.group("platform")
    any_os = (all(t.startswith("py") for t in py.split(".")) and abi == "none"
              and all(t == "any" for t in plat.split(".")))
    return {"filename": path.name, "dist": m.group("dist"), "version": says,
            "tags": {"python": py, "abi": abi, "platform": plat}, "any_os": any_os}


class BuildError(ValueError):
    """The entry is not one this engine can run; the message names the key."""


def entry_from(raw: str) -> dict:
    """The matrix entry, checked: the keys resolve writes, the cmd and output as builds_of allows them."""
    try:
        e = json.loads(raw or "")
    except ValueError as err:
        raise BuildError(f"${ENV} is not JSON ({err})") from None
    if not isinstance(e, dict):
        raise BuildError(f"${ENV} is a JSON object (one entry of resolve's `build` output)")
    for k in ("component", "ref", "cmd", "output"):
        if not isinstance(e.get(k), str) or not e[k]:
            raise BuildError(f"${ENV} has no `{k}`")
    if "platform" in e and e["platform"] not in hc.BUILD_OSES:
        raise BuildError(f"${ENV} platform {e['platform']!r} is not one of {list(hc.BUILD_OSES)}")
    if "runs_on" in e and not isinstance(e["runs_on"], str):
        raise BuildError(f"${ENV} runs_on is the one label of this entry's runner, not {e['runs_on']!r} (resolve "
                         "writes one entry per platform)")
    if not comp.SHA_RE.match(e["ref"]) or len(e["ref"]) != 40:
        raise BuildError(f"${ENV} ref {e['ref']!r} is not a full commit (resolve names one)")
    body = {k: e[k] for k in hc.BUILD_KEYS if k in e and k != "setup_action"}
    try:
        checked = hc.builds_of({e["component"]: body}, Path("."), f"${ENV}")[e["component"]]
    except hc.HarnessError as err:
        raise BuildError(str(err)) from None
    return {**e, **checked, "setup_action": e.get("setup_action", ""), "name": e.get("name") or e["component"]}


def timed(timeout_s: float) -> Callable:
    """A fetch_retry runner that ends the command (its whole process group) after `timeout_s`."""
    def run(cmd, cwd, out):
        try:
            p = subprocess.Popen(list(cmd), cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                 encoding="utf-8", errors="replace", bufsize=1, start_new_session=True)
        except (FileNotFoundError, NotADirectoryError, PermissionError) as e:
            msg = f"{cmd[0]}: cannot run ({e})"
            print(msg, file=out, flush=True)
            return 127, msg
        fired = threading.Event()

        def kill():
            fired.set()
            td.stop_group(p, td.KILL or signal.SIGTERM, grace=None)   # the reader below waits on it
        t = threading.Timer(timeout_s, kill)
        t.daemon = True
        t.start()
        lines = []
        assert p.stdout is not None
        try:
            for line in p.stdout:
                lines.append(line)
                out.write(line)
            out.flush()
            rc = p.wait()
        finally:
            t.cancel()
        if fired.is_set():
            msg = f"the build ran past its {timeout_s:.0f} s limit and was ended"
            print(f"::error::{msg}", file=out, flush=True)
            return TIMED_OUT, "".join(lines) + msg
        return rc, "".join(lines)
    return run


def _sha256(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def run_build(entry: dict, root: Path, out_dir: Path, *, runner: Optional[Callable] = None,
              sleep: Callable[[float], None] = time.sleep, out=None) -> dict:
    """Build one component; the record (verdict pass or fail, never partial). Stages the binary on a pass."""
    name = entry["component"]
    argv = shlex.split(entry["cmd"])
    limit_s = entry["timeout_minutes"] * 60
    b: dict = {"component": name, "ref": entry["ref"], "cmd": entry["cmd"], "argv": argv,
               "output": entry["output"], "runs_on": entry.get("runs_on", ""),
               "setup_action": entry.get("setup_action", ""), "timeout_minutes": entry["timeout_minutes"]}
    if entry.get("platform"):
        b["platform"] = entry["platform"]
        here, want = runner_os(), hc.OS_SYSTEM[entry["platform"]]
        if here != want:
            return _doc("fail", f"{name}: the {entry['platform']} build ran on a {here} runner "
                                f"({entry.get('runs_on') or '?'}); `build.{name}.runs_on.{entry['platform']}` names a "
                                f"runner that is not {want}", b)
    head = _git_head(root)
    b["checkout"] = head
    if head and head != entry["ref"]:
        return _doc("fail", f"the checkout is at {head[:12]}, and the build was resolved at {entry['ref'][:12]}", b)
    t0 = time.monotonic()
    res = fetch_retry.run(argv, str(root), runner=runner or timed(limit_s), sleep=sleep, out=out)
    b["duration_s"] = round(time.monotonic() - t0, 1)
    b["attempts"] = [{"n": a.n, "rc": a.rc, "matched": a.matched} for a in res.attempts]
    if res.rc != 0:
        why = ("the build ran past its limit of " f"{entry['timeout_minutes']} min" if res.rc == TIMED_OUT else
               f"the build failed (exit {res.rc}" + (f", after {res.retried} fetch retr"
                                                     f"{'y' if res.retried == 1 else 'ies'}" if res.retried else "")
               + ")")
        return _doc("fail", f"{name}: {why}: {entry['cmd']}", b)
    b["os"] = runner_os()
    if entry.get("kind") == "wheel":
        b["kind"] = "wheel"
        hits = sorted(p for p in Path(root).glob(entry["output"]) if p.is_file())
        if len(hits) != 1:
            got = (f"matched {len(hits)} files ({[p.relative_to(root).as_posix() for p in hits]})" if hits else
                   "matched no file")
            return _doc("fail", f"{name}: the build passed and `{entry['output']}` {got}; a wheel build makes "
                                "exactly one wheel", b)
        produced = hits[0]
        try:
            facts = wheel_facts(produced)
        except ValueError as e:
            return _doc("fail", f"{name}: {e}", b)
        b["wheel"] = {**facts, "any_os_says": (
            f"a pure-Python wheel ({facts['tags']['python']}-none-any): usable on a runner of any OS" if facts["any_os"]
            else f"a {facts['tags']['platform']} wheel: usable only on a {b['os']} runner like the one it was built on")}
        b["version"] = facts["version"]
    else:
        produced = Path(root) / entry["output"]
        if not produced.is_file():
            return _doc("fail", f"{name}: the build passed and `{entry['output']}` is not a file it produced", b)
        if not os.access(produced, os.X_OK):
            return _doc("fail", f"{name}: `{entry['output']}` is not executable", b)
    b["sha256"] = _sha256(produced)
    b["size"] = produced.stat().st_size
    if entry.get("kind") != "wheel":
        b["version"] = inst.version_of(str(produced))
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    staged = out_dir / produced.name
    shutil.copy2(produced, staged)
    b["file"] = produced.name
    (out_dir / STATE).write_text(json.dumps(b, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    note = ("" if b["version"] else f"; `{entry['output']} --version` said nothing") if "wheel" not in b else (
        f"; {b['wheel']['any_os_says']}")
    print(f"{name}: built {b['file']} in {b['duration_s']} s, sha256 {b['sha256'][:16]}, version "
          f"{b['version'] or '-'}{note}", file=out or sys.stdout, flush=True)
    return _doc("pass", None, b)


def _git_head(root: Path) -> str:
    try:
        r = subprocess.run(["git", "rev-parse", "HEAD"], cwd=str(root), capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return ""
    return r.stdout.strip() if r.returncode == 0 else ""


def _doc(verdict: str, why: Optional[str], b: dict) -> dict:
    doc = {"command": "build", "started": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "verdict": verdict,
           "ok": verdict == "pass", "failure": why, "build": b}
    comps = comp.from_env()
    if comps is not None:
        doc["components"] = comps
    return doc


def main(argv: Optional[list] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--entry", default=os.environ.get(ENV, ""), help=f"the matrix entry (default ${ENV})")
    ap.add_argument("--root", default=".", help="the consumer's checkout")
    ap.add_argument("--records", default="records")
    ap.add_argument("--out", default=os.environ.get("RUNNER_TEMP", ".") + "/harness-build",
                    help="where the binary and build.json are staged for upload")
    ap.add_argument("--summary", type=Path, default=os.environ.get("GITHUB_STEP_SUMMARY") or None)
    args = ap.parse_args(argv)
    records = Path(args.records)
    records.mkdir(parents=True, exist_ok=True)
    try:
        entry = entry_from(args.entry)
        doc = run_build(entry, Path(args.root).resolve(), Path(args.out))
        name = entry["name"]             # the component, or <component>-<os> for a build per platform
    except BuildError as e:
        doc, name = _doc("error", f"BuildError: {e}", {}), "unknown"
    (records / f"build-{name}.json").write_text(json.dumps(doc, indent=1, sort_keys=True, default=str) + "\n",
                                                encoding="utf-8")
    b = doc["build"]
    line = (f"build {name}: {doc['verdict']}" + (f" ({doc['failure']})" if doc["failure"] else "")
            + (f"; {b.get('duration_s')} s, sha256 {b['sha256'][:16]}, version {b.get('version') or '-'}"
               if b.get("sha256") else ""))
    print(line, file=sys.stderr if doc["verdict"] != "pass" else sys.stdout)
    if args.summary:
        with Path(args.summary).open("a", encoding="utf-8") as fh:
            fh.write(f"- {line}\n")
    return 0 if doc["verdict"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
