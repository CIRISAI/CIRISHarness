"""Teardown, run under `if: always()` inside the job that holds the mesh (and by the watchdog at the deadline).

    ciris-harness teardown --work "$RUNNER_TEMP/harness"

Whatever started something registered it in `<work>/harness-state.json` (`register_*` below). Teardown then:
  1. signs every registered session out (`POST <node>/v1/auth/logout`, as card_reach.sign_out does);
  2. SIGTERMs each registered process group and SIGKILLs what is left after the grace (30 s, as CIRISServer's
     harness/native/mesh.py does), then waits for what it killed to be gone (KILL_WAIT_S): a kill is asked for,
     not done, when `killpg` returns, and the steps below are for after the processes have stopped;
  3. stops and removes the registered docker containers (`docker rm -f`), by name, or every container carrying a
     label (`label=<key>[=<value>]`); with no `docker` on the runner each is named as an error;
  4. replaces every secret value it has (rr.env_secrets of its own environment) in each registered evidence
     directory (a lane's suites' `{work}/evidence/`, lanes.py), after the processes are stopped and before the
     job's upload: so a cancelled job, or a harness that died mid-suite, never uploads a key the suite wrote there.
     An evidence directory the suite did not scrub itself, whose secret names (registered by the suite, never their
     values) teardown does not have, is removed instead and said so: unscrubbed evidence is never left to upload.
     A successful scrub leaves MARKER; on any exception teardown deletes the evidence instead; and the workflow's
     gate (`--gate`) deletes every evidence directory whose marker is missing or stale before the upload;
  5. deletes the registered homes, and only those under the work directory or $RUNNER_TEMP (a home anywhere else
     is named and left alone: teardown never deletes outside the run's own space).
A cancelled job still runs `always()` steps; a lost runner takes its processes with it. Either way the network side
is left to the identity TTL (capped.py). Every action and its outcome goes in `<work>/teardown.json`.
"""

from __future__ import annotations

import argparse
import glob
import hashlib
import json
import os
import shutil
import signal
import stat
import subprocess
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable, Optional

from ciris_harness import run_record as rr

STATE = "harness-state.json"
GRACE_S = 30.0
#: How long teardown waits for a group it SIGKILLed to be gone. A kill takes effect when the kernel next runs the
#: process, which on a busy machine is not before `killpg` returns; a group still there after this is named.
KILL_WAIT_S = 10.0
#: The registry is read, changed and written; nodes may register from several threads (peer_churn).
_LOCK = threading.RLock()


def _state(work: Path) -> dict:
    p = Path(work) / STATE
    if not p.is_file():
        return {"pgids": [], "homes": [], "sessions": [], "containers": [], "evidence": []}
    doc = json.loads(p.read_text(encoding="utf-8"))
    return {"pgids": doc.get("pgids") or [], "homes": doc.get("homes") or [], "sessions": doc.get("sessions") or [],
            "containers": doc.get("containers") or [], "evidence": doc.get("evidence") or []}


def _save(work: Path, doc: dict) -> None:
    Path(work).mkdir(parents=True, exist_ok=True)
    (Path(work) / STATE).write_text(json.dumps(doc, indent=1), encoding="utf-8")


def register_process(work: Path, pgid: int) -> None:
    with _LOCK:
        doc = _state(work)
        doc["pgids"].append(int(pgid))
        _save(work, doc)


def register_home(work: Path, home: Path) -> None:
    with _LOCK:
        doc = _state(work)
        doc["homes"].append(str(Path(home).resolve()))
        _save(work, doc)


def register_session(work: Path, node_url: str, token: str) -> None:
    with _LOCK:
        doc = _state(work)
        doc["sessions"].append({"node_url": node_url, "token": token})
        _save(work, doc)


def registered_homes(work: Path) -> list:
    """The homes this run registered (fixture.pack packs only these)."""
    with _LOCK:
        return list(_state(work)["homes"])


def register_containers(work: Path, selectors) -> None:
    """Docker containers a suite starts: a name, or `label=<key>[=<value>]` for every container carrying it."""
    with _LOCK:
        doc = _state(work)
        doc["containers"] += [str(s) for s in selectors if str(s) not in doc["containers"]]
        _save(work, doc)


def register_evidence(work: Path, d: Path, secret_names) -> None:
    """An evidence directory a suite may write to, and the names of the secrets in its environment (never their
    values): teardown scrubs it, or removes it when it cannot."""
    d = str(Path(d).resolve())
    with _LOCK:
        doc = _state(work)
        doc["evidence"] = [e for e in doc["evidence"] if e.get("dir") != d] + [
            {"dir": d, "names": sorted(set(secret_names)), "scrubbed": False}]
        _save(work, doc)


def mark_evidence_scrubbed(work: Path, d: Path) -> None:
    d = str(Path(d).resolve())
    with _LOCK:
        doc = _state(work)
        for e in doc["evidence"]:
            if e.get("dir") == d:
                e["scrubbed"] = True
        _save(work, doc)


#: Written into an evidence directory by a scrub that finished with nothing left it could not scrub: the scrub's
#: summary and a hash of every file it left. The workflow uploads an evidence directory only when this is there and
#: still matches its files (gate_evidence); a run cancelled before the scrub therefore uploads no evidence at all.
MARKER = "harness-scrubbed.json"


def _why(e: BaseException) -> str:
    return f"{type(e).__name__}: {getattr(e, 'strerror', None) or e}"


def _ours(p: Path) -> bool:
    """Whether this process owns `p`, and so may chmod it. A suite's container running as root writes files the
    runner user does not own; those are never chmodded, only removed."""
    euid = getattr(os, "geteuid", None)
    try:
        return euid is not None and os.lstat(p).st_uid == euid()
    except OSError:
        return False


def _unlock(p: Path, bits: int) -> bool:
    """Add `bits` to the mode of a file or directory of our own; False when it is not ours or the chmod fails."""
    if not _ours(p):
        return False
    try:
        os.chmod(p, stat.S_IMODE(os.lstat(p).st_mode) | bits)
        return True
    except OSError:
        return False


def _rm(p: Path) -> None:
    """Remove a file, link or tree, opening our own directories on the way; raises OSError when it cannot."""
    if p.is_dir() and not p.is_symlink():
        try:
            children = list(p.iterdir())
        except PermissionError:
            if not _unlock(p, stat.S_IRWXU):
                raise
            children = list(p.iterdir())
        if children and not os.access(p, os.W_OK | os.X_OK):
            _unlock(p, stat.S_IRWXU)
        for c in children:
            _rm(c)
        try:
            p.rmdir()
        except PermissionError:
            if not _unlock(p.parent, stat.S_IRWXU):
                raise
            p.rmdir()
        return
    try:
        p.unlink()
    except FileNotFoundError:
        return
    except PermissionError:
        if not _unlock(p.parent, stat.S_IRWXU):
            raise
        p.unlink()


def _remove(p: Path) -> Optional[str]:
    """Remove what the scrub cannot use. None when it is gone; otherwise why it is still there. Never raises."""
    try:
        _rm(p)
    except FileNotFoundError:
        pass
    except OSError as e:
        return _why(e)
    return None if not os.path.lexists(p) else "still there"


def _read_bytes(p: Path) -> bytes:
    try:
        return p.read_bytes()
    except PermissionError:
        if not _unlock(p, stat.S_IRUSR | stat.S_IWUSR):
            raise
        return p.read_bytes()


def _write_bytes(p: Path, data: bytes) -> None:
    try:
        p.write_bytes(data)
    except PermissionError:
        if not _unlock(p, stat.S_IRUSR | stat.S_IWUSR):
            raise
        p.write_bytes(data)


def _digest(rows: list) -> str:
    h = hashlib.sha256()
    for rel, sha in sorted(rows):
        h.update(f"{rel}\0{sha}\n".encode("utf-8"))
    return h.hexdigest()


def evidence_fingerprint(d: Path) -> tuple[int, str]:
    """(files, sha256 over every file's path and content) of an evidence directory, the marker left out. Raises
    OSError when a file cannot be read and ValueError on anything that is not a plain file or directory: either
    way the directory is not what the scrub left."""
    d, rows = Path(d), []
    for top, dirs, names in os.walk(d, followlinks=False, onerror=_raise):
        for n in dirs:
            if (Path(top) / n).is_symlink():
                raise ValueError(f"{Path(top) / n} is a link")
        for n in names:
            p = Path(top) / n
            rel = p.relative_to(d).as_posix()
            if rel == MARKER:
                continue
            if p.is_symlink() or not p.is_file():
                raise ValueError(f"{rel} is not a plain file")
            rows.append((rel, hashlib.sha256(p.read_bytes()).hexdigest()))
    return len(rows), _digest(rows)


def _raise(e: OSError) -> None:
    raise e


def scrub_evidence(d: Path, secrets=()) -> Optional[dict]:
    """Every secret value replaced by `[redacted]` in each file under an evidence directory; None when there is
    none. Symlinks are removed first, and anything that is not a plain file or directory (a fifo, a socket): the
    upload follows a link out of the directory, and the scrub reads only what is in it. The files are otherwise the
    suite's own, unparsed.

    NEVER RAISES FOR ONE FILE. A file or directory it cannot open, read or rewrite (a suite's root container wrote it
    with mode 600: RATCHET run 49057347349) is chmodded when it is ours, and otherwise removed and named under
    `could_not_scrub` as "removed: could not scrub (<reason>)"; one that cannot even be removed is named under `left`.
    Only a scrub that left nothing it could not scrub (`ok`) writes the MARKER; a marker from an earlier scrub is
    removed before this one starts, so a scrub that dies half way leaves none."""
    d = Path(d)
    if d.is_symlink():                       # the directory itself a link: nothing of it is the suite's own
        why = _remove(d)
        return {"dir": str(d), "files": 0, "bytes": 0, "secrets_replaced": 0, "removed": [str(d)],
                "could_not_scrub": [], "left": [] if why is None else [{"path": str(d), "result": why}],
                "ok": why is None}
    if not d.is_dir():
        return None
    removed: list = []
    unscrubbed: list = []
    left: list = []

    def rel(p: Path) -> str:
        return p.relative_to(d).as_posix() if p != d else "."

    def drop(p: Path, reason: str) -> None:
        why = _remove(p)
        if why is None:
            unscrubbed.append({"path": rel(p), "result": f"removed: could not scrub ({reason})"})
        else:
            left.append({"path": rel(p), "result": f"could not scrub ({reason}) and could not remove ({why})"})

    marker = d / MARKER
    if os.path.lexists(marker):
        why = _remove(marker)
        if why is not None:
            left.append({"path": MARKER, "result": f"an earlier scrub's marker could not be removed ({why})"})
    files_found: list = []

    def visit(dirp: Path) -> None:
        try:
            entries = sorted(os.scandir(dirp), key=lambda x: x.name)
        except OSError as e:
            if not _unlock(dirp, stat.S_IRWXU):
                drop(dirp, _why(e))
                return
            try:
                entries = sorted(os.scandir(dirp), key=lambda x: x.name)
            except OSError as e2:
                drop(dirp, _why(e2))
                return
        for ent in entries:
            p = Path(ent.path)
            try:
                link, is_dir, is_file = ent.is_symlink(), ent.is_dir(follow_symlinks=False), \
                    ent.is_file(follow_symlinks=False)
            except OSError as e:
                drop(p, _why(e))
                continue
            if link or not (is_dir or is_file):
                why = _remove(p)
                if why is None:
                    removed.append(rel(p))
                else:
                    left.append({"path": rel(p), "result": f"a link or special file that could not be removed ({why})"})
            elif is_dir:
                visit(p)
            else:
                files_found.append(p)
    visit(d)
    needles = [x.encode("utf-8") for x in dict.fromkeys(secrets) if isinstance(x, str) and len(x) >= 6]
    files = size = hits = 0
    rows: list = []
    for p in files_found:
        try:
            data = _read_bytes(p)
        except OSError as e:
            drop(p, _why(e))
            continue
        new, n_hits = data, 0
        for n in needles:
            if n in new:
                n_hits += new.count(n)
                new = new.replace(n, rr.REDACTED.encode("utf-8"))
        if new is not data:
            try:
                _write_bytes(p, new)
            except OSError as e:
                drop(p, _why(e))
                continue
        files, size, hits = files + 1, size + len(data), hits + n_hits
        rows.append((rel(p), hashlib.sha256(new).hexdigest()))
    out = {"dir": str(d), "files": files, "bytes": size, "secrets_replaced": hits, "removed": sorted(removed),
           "could_not_scrub": unscrubbed, "left": left, "ok": False}
    if not left and d.is_dir():
        doc = {"scrubbed": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "files": files, "bytes": size,
               "secrets_replaced": hits, "removed": len(removed), "could_not_scrub": len(unscrubbed),
               "files_sha256": _digest(rows)}
        try:
            try:
                marker.write_text(json.dumps(doc, indent=1), encoding="utf-8")
            except PermissionError:
                if not _unlock(d, stat.S_IRWXU):
                    raise
                marker.write_text(json.dumps(doc, indent=1), encoding="utf-8")
            out["ok"] = True
        except OSError as e:
            left.append({"path": MARKER, "result": f"the marker could not be written ({_why(e)})"})
    return out


def gate_evidence(patterns) -> dict:
    """The upload's gate: each evidence directory matching `patterns` (globs) is kept only when the MARKER is there
    and still matches its files; every other one is deleted. `ship` is true when something is kept and nothing
    unscrubbed is left; the workflow uploads evidence only then. Never raises."""
    dirs = sorted({p for pat in patterns for p in glob.glob(str(pat))})
    out, kept, stuck = [], 0, False
    for s in dirs:
        d = Path(s)
        if not os.path.lexists(d):
            continue
        reason = None
        try:
            if d.is_symlink() or not d.is_dir():
                reason = "removed: not a directory"
            else:
                doc = json.loads((d / MARKER).read_text(encoding="utf-8"))
                if evidence_fingerprint(d)[1] != doc.get("files_sha256"):
                    reason = "removed: its files changed after the scrub"
        except FileNotFoundError:
            reason = "removed: no marker of a successful scrub"
        except (OSError, ValueError, AttributeError) as e:
            reason = f"removed: it cannot be checked against its marker ({_why(e)})"
        if reason is None:
            kept += 1
            out.append({"dir": str(d), "result": "scrubbed"})
            continue
        why = _remove(d)
        if why is not None:
            stuck = True
            reason = f"could not remove ({why}): {reason.removeprefix('removed: ')}"
        out.append({"dir": str(d), "result": reason})
    return {"ship": kept > 0 and not stuck, "dirs": out}


def _evidence(doc: dict, env: dict, roots: list, extra=()) -> list:
    """Each evidence directory (registered by a suite, or named with --evidence) scrubbed with the secrets teardown
    has, or removed when it was never scrubbed and teardown lacks one of the secrets the suite had. A scrub that
    raises, or that left something it could not scrub, removes the directory: raw evidence is never left to upload."""
    secrets, have, out = rr.env_secrets(env), set(rr.env_secret_names(env)), []
    named = [str(Path(x).resolve()) for x in extra]
    rows = [*doc["evidence"], *({"dir": x, "names": [], "named": True} for x in named
                                if x not in {e.get("dir") for e in doc["evidence"]})]
    for e in rows:
        d = Path(e["dir"])
        if not os.path.lexists(d):
            continue
        ours = e.get("named") or e["dir"] in named or any(r in d.resolve().parents for r in roots)
        missing = [n for n in e.get("names") or [] if n not in have]
        if missing and not e.get("scrubbed"):
            if not ours:
                out.append({"dir": str(d), "result": "left alone: not under the work directory or $RUNNER_TEMP"})
                continue
            why = _remove(d)
            out.append({"dir": str(d), "result": f"removed: never scrubbed, and teardown does not have {missing} "
                                                 "to replace (unscrubbed evidence is never left to upload)"
                        + ("" if why is None else f"; could not remove ({why})")})
            continue
        try:
            got = scrub_evidence(d, secrets)
        except Exception as ex:  # noqa: BLE001 — whatever broke, the evidence goes
            why = _remove(d)
            out.append({"dir": str(d), "result": f"removed: the scrub raised ({_why(ex)})"
                        + ("" if why is None else f"; could not remove ({why})")})
            continue
        if got is not None and not got.get("ok"):
            why = _remove(d)
            out.append({"dir": str(d), "result": "removed: the scrub left what it could not scrub"
                        + ("" if why is None else f"; could not remove ({why})"), **got})
            continue
        out.append({"dir": str(d), "result": "scrubbed", **(got or {})})
    return out


def purge_evidence(work: Path, extra=()) -> list:
    """Every evidence directory teardown knows of, deleted: registered by a suite (when the registry can still be
    read), named with --evidence, or a suite's `{work}/suites/*/evidence`. Teardown's answer to any exception."""
    work, dirs = Path(work), [Path(x) for x in extra]
    try:
        dirs += [Path(e["dir"]) for e in _state(work)["evidence"]]
    except Exception:  # noqa: BLE001 — a registry that cannot be read still leaves the globbed directories
        pass
    dirs += [Path(p) for p in glob.glob(str(work / "suites" / "*" / "evidence"))]
    out, seen = [], set()
    for d in dirs:
        key = str(d.resolve())
        if key in seen or not os.path.lexists(d):
            continue
        seen.add(key)
        why = _remove(d)
        out.append({"dir": key, "result": "removed: teardown raised before it could scrub"
                    + ("" if why is None else f"; could not remove ({why})")})
    return out


def _docker(args: list, timeout: float = 60) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(["docker", *args], capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(["docker", *args], 124, "", f"docker {' '.join(args)} did not answer "
                                                                       f"in {timeout:.0f} s")
    except OSError as e:
        return subprocess.CompletedProcess(["docker", *args], 127, "", f"docker did not run ({e})")


def docker_present(path: Optional[str] = None) -> bool:
    return shutil.which("docker", path=path) is not None


def remove_containers(selectors, docker: Optional[Callable] = None) -> list:
    """`docker rm -f` each container named, or carrying the label; one row per selector. Never raises."""
    if not selectors:
        return []
    if docker is None:
        if not docker_present():
            return [{"container": s, "result": "error: containers were declared, and docker is not on this runner"}
                    for s in selectors]
        docker = _docker
    out = []
    for s in selectors:
        if s.startswith("label="):
            got = docker(["ps", "-aq", "--filter", s])
            ids = (got.stdout or "").split()
            if got.returncode != 0:
                res = f"error: docker ps exited {got.returncode}: {(got.stderr or '').strip()[-200:]}"
            elif not ids:
                res = "none left"
            else:
                rm = docker(["rm", "-f", *ids])
                res = (f"removed {len(ids)}" if rm.returncode == 0 else
                       f"error: docker rm exited {rm.returncode}: {(rm.stderr or '').strip()[-200:]}")
        else:
            rm = docker(["rm", "-f", s])
            err = (rm.stderr or "").strip()
            res = "removed" if rm.returncode == 0 else "already gone" if "No such container" in err else \
                f"error: docker rm exited {rm.returncode}: {err[-200:]}"
        out.append({"container": s, "result": res})
    return out


def _logout(node_url: str, token: str) -> str:
    req = urllib.request.Request(node_url.rstrip("/") + "/v1/auth/logout", data=b"{}", method="POST",
                                 headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return f"HTTP {r.status}"
    except urllib.error.HTTPError as e:
        return f"HTTP {e.code}"
    except (urllib.error.URLError, OSError) as e:
        return f"unreachable ({e})"


KILL = getattr(signal, "SIGKILL", None)        # Windows has no SIGKILL (and no process groups to send it to)


def _signal_group(proc: subprocess.Popen, sig: int) -> bool:
    """Signal `proc`'s process group; False when the group is already gone. A group that refuses the signal (EPERM:
    macOS answers it for a group whose leader exited during boot) gets the signal on `proc` itself instead."""
    try:
        os.killpg(proc.pid, sig)
        return True
    except ProcessLookupError:
        return False
    except OSError:
        try:
            proc.send_signal(sig)
            return True
        except OSError:
            return False


def _wait(proc: subprocess.Popen, seconds: Optional[float]) -> Optional[int]:
    if seconds is None:
        return proc.poll()
    try:
        return proc.wait(timeout=seconds)
    except subprocess.TimeoutExpired:
        return None


def stop_group(proc: subprocess.Popen, sig: int = signal.SIGTERM, grace: Optional[float] = 10.0,
               kill_wait: float = 10.0) -> Optional[int]:
    """Stop a process started in its own session (start_new_session) and everything in its group: `sig` to the
    group, `grace` seconds to exit, then SIGKILL to the group and `kill_wait` more. `grace=None` signals and returns
    without waiting (a timer thread whose caller is already waiting on the process). Without process groups (Windows)
    the process itself is killed. Returns the exit code, or None while it has not been reaped. Never raises for a
    group that is gone or refuses a signal: the one place the engine stops a process group."""
    if proc.poll() is not None:
        return proc.returncode
    if not hasattr(os, "killpg"):
        proc.kill()
        return _wait(proc, None if grace is None else kill_wait)
    if not _signal_group(proc, sig):
        return proc.poll()
    code = _wait(proc, grace)
    if code is None and grace is not None and sig != KILL:
        _signal_group(proc, KILL)
        code = _wait(proc, kill_wait)
    return code


def _reap(pgid: int) -> None:
    """Collect exited members of a group this process started, so a zombie is not taken for a live process."""
    if not hasattr(os, "WNOHANG"):
        return
    while True:
        try:
            pid, _ = os.waitpid(-pgid, os.WNOHANG)
        except ChildProcessError:
            return
        if pid == 0:
            return


def _alive(pgid: int) -> bool:
    _reap(pgid)
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def teardown(work: Path, grace: float = GRACE_S, logout: Callable[[str, str], str] = _logout,
             roots: Optional[list] = None, sleep: Callable[[float], None] = time.sleep,
             docker: Optional[Callable] = None, env: Optional[dict] = None, evidence=(),
             kill_wait: Optional[float] = None) -> dict:
    """Everything above, in order. `evidence`: directories to scrub besides the registered ones (the platform leg's
    `evidence/`). `kill_wait`: seconds to wait for a SIGKILLed group to be gone (KILL_WAIT_S). ON ANY EXCEPTION, here or in what it calls (or a cancel's KeyboardInterrupt), every evidence
    directory teardown knows of is deleted, the deletion is written to teardown.json, and the exception goes on:
    raw evidence is never left for the upload."""
    work = Path(work)
    try:
        return _teardown(work, grace, logout, roots, sleep, docker, env, evidence,
                         KILL_WAIT_S if kill_wait is None else kill_wait)
    except BaseException as e:
        rows = purge_evidence(work, evidence)
        try:
            work.mkdir(parents=True, exist_ok=True)
            (work / "teardown.json").write_text(json.dumps({"error": _why(e), "evidence": rows}, indent=1),
                                                encoding="utf-8")
        except OSError:
            pass
        raise


def _teardown(work: Path, grace, logout, roots, sleep, docker, env, evidence, kill_wait) -> dict:
    doc = _state(work)
    roots = [Path(r).resolve() for r in (roots if roots is not None else
                                         [work, *([os.environ["RUNNER_TEMP"]] if os.environ.get("RUNNER_TEMP") else [])])]
    out: dict = {"sessions": [], "processes": [], "containers": [], "evidence": [], "homes": []}
    for s in doc["sessions"]:
        out["sessions"].append({"node_url": s["node_url"], "result": logout(s["node_url"], s["token"])})
    if doc["pgids"] and not hasattr(os, "killpg"):
        out["processes"] = [{"pgid": p, "result": "unimplemented: no process groups on this OS (Windows); the "
                                                  "job's end stops them"} for p in doc["pgids"]]
    else:
        for p in doc["pgids"]:
            try:
                os.killpg(p, signal.SIGTERM)
                out["processes"].append({"pgid": p, "result": "SIGTERM"})
            except ProcessLookupError:
                out["processes"].append({"pgid": p, "result": "already gone"})
            except OSError as e:
                # EPERM (macOS answers it for a group whose leader exited during boot): record it and go on, so
                # one group that refuses a signal cannot leave every group after it running.
                out["processes"].append({"pgid": p, "result": f"SIGTERM refused ({e})"})
        end = time.monotonic() + grace
        while any(_alive(x["pgid"]) for x in out["processes"]) and time.monotonic() < end:
            sleep(0.2)
        killed = []
        for x in out["processes"]:
            if _alive(x["pgid"]):
                try:
                    os.killpg(x["pgid"], signal.SIGKILL)
                    x["result"] += f", SIGKILL after {grace:.0f} s"
                    killed.append(x)
                except ProcessLookupError:
                    pass
                except PermissionError as e:
                    x["result"] += f", SIGKILL refused ({e})"
        # `killpg` returning is the kill asked for, not the group gone: the kernel ends each process when it next
        # runs it. Without this wait a caller that looked at once found the process still there, and the evidence
        # and the homes below were handled under a process that had not stopped yet.
        end = time.monotonic() + kill_wait
        while any(_alive(x["pgid"]) for x in killed) and time.monotonic() < end:
            sleep(0.05)
        for x in killed:
            if _alive(x["pgid"]):
                # Also what an exited process looks like while its parent, another program, has not collected it.
                x["result"] += f", not gone {kill_wait:g} s after SIGKILL"
                x["not_gone"] = True                     # for a caller to read without reading the sentence
    out["containers"] = remove_containers(doc["containers"], docker)
    out["evidence"] = _evidence(doc, dict(os.environ if env is None else env), roots, evidence)
    for h in doc["homes"]:
        hp = Path(h).resolve()
        if not any(r in hp.parents for r in roots):          # strictly inside the run's own space
            out["homes"].append({"home": h, "result": "left alone: not under the work directory or $RUNNER_TEMP"})
            continue
        shutil.rmtree(hp, ignore_errors=True)
        out["homes"].append({"home": h, "result": "deleted" if not hp.exists() else "could not delete"})
    work.mkdir(parents=True, exist_ok=True)
    (work / "teardown.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    return out


def main(argv: Optional[list] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--work", default=os.environ.get("RUNNER_TEMP", ".") + "/harness")
    ap.add_argument("--grace", type=float, default=GRACE_S)
    ap.add_argument("--evidence", action="append", default=[],
                    help="an evidence directory to scrub besides the registered ones (repeatable)")
    ap.add_argument("--gate", action="append", default=[],
                    help="only the upload's gate: keep each evidence directory matching this glob whose scrub marker "
                         "matches its files, delete every other one (repeatable); nothing else is torn down")
    ap.add_argument("--github-output", help="with --gate: append ship=true|false here")
    args = ap.parse_args(argv)
    if args.gate:
        got = gate_evidence(args.gate)
        for d in got["dirs"]:
            print(f"evidence gate: {d['dir']}: {d['result']}")
        print(f"evidence gate: ship={'true' if got['ship'] else 'false'}"
              + ("" if got["ship"] else " (no scrubbed evidence is uploaded)"))
        if args.github_output:
            with open(args.github_output, "a", encoding="utf-8") as fh:
                fh.write(f"ship={'true' if got['ship'] else 'false'}\n")
        return 0
    out = teardown(Path(args.work), args.grace, evidence=args.evidence)
    print(f"teardown: {len(out['sessions'])} session(s) signed out, {len(out['processes'])} process group(s) "
          f"stopped, {len(out['containers'])} container selector(s) removed, "
          f"{sum(1 for e in out['evidence'] if e['result'] == 'scrubbed')} evidence dir(s) scrubbed, "
          f"{sum(1 for h in out['homes'] if h['result'] == 'deleted')} home(s) deleted")
    for e in out["evidence"]:
        if e["result"] != "scrubbed":
            print(f"teardown: evidence {e['dir']}: {e['result']}")
        for x in [*(e.get("could_not_scrub") or []), *(e.get("left") or [])]:
            print(f"teardown: evidence {e['dir']}/{x['path']}: {x['result']}")
    for c in out["containers"]:
        if c["result"].startswith("error"):
            print(f"teardown: container {c['container']}: {c['result']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
