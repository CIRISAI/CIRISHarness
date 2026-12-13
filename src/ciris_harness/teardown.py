"""Teardown, run under `if: always()` inside the job that holds the mesh (and by the watchdog at the deadline).

    ciris-harness teardown --work "$RUNNER_TEMP/harness"

Whatever started something registered it in `<work>/harness-state.json` (`register_*` below). Teardown then:
  1. signs every registered session out (`POST <node>/v1/auth/logout`, as card_reach.sign_out does);
  2. SIGTERMs each registered process group and SIGKILLs what is left after the grace (30 s, as CIRISServer's
     harness/native/mesh.py does);
  3. stops and removes the registered docker containers (`docker rm -f`), by name, or every container carrying a
     label (`label=<key>[=<value>]`); with no `docker` on the runner each is named as an error;
  4. replaces every secret value it has (rr.env_secrets of its own environment) in each registered evidence
     directory (a lane's suites' `{work}/evidence/`, lanes.py), after the processes are stopped and before the
     job's upload: so a cancelled job, or a harness that died mid-suite, never uploads a key the suite wrote there.
     An evidence directory the suite did not scrub itself, whose secret names (registered by the suite, never their
     values) teardown does not have, is removed instead and said so: unscrubbed evidence is never left to upload;
  5. deletes the registered homes, and only those under the work directory or $RUNNER_TEMP (a home anywhere else
     is named and left alone: teardown never deletes outside the run's own space).
A cancelled job still runs `always()` steps; a lost runner takes its processes with it. Either way the network side
is left to the identity TTL (capped.py). Every action and its outcome goes in `<work>/teardown.json`.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import signal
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


def scrub_evidence(d: Path, secrets=()) -> Optional[dict]:
    """Every secret value replaced by `[redacted]` in each file under an evidence directory; None when there is
    none. Symlinks are removed first, and anything that is not a plain file or directory (a fifo, a socket): the
    upload follows a link out of the directory, and the scrub reads only what is in it. The files are otherwise the
    suite's own, unparsed."""
    d = Path(d)
    if d.is_symlink():                       # the directory itself a link: nothing of it is the suite's own
        d.unlink()
        return {"dir": str(d), "files": 0, "bytes": 0, "secrets_replaced": 0, "removed": [str(d)]}
    if not d.is_dir():
        return None
    removed = []
    for top, dirs, names in os.walk(d, followlinks=False):
        for n in [*dirs, *names]:
            p = Path(top) / n
            if p.is_symlink() or not (p.is_dir() or p.is_file()):
                p.unlink()
                removed.append(str(p.relative_to(d)))
        dirs[:] = [x for x in dirs if (Path(top) / x).is_dir() and not (Path(top) / x).is_symlink()]
    needles = [x.encode("utf-8") for x in dict.fromkeys(secrets) if isinstance(x, str) and len(x) >= 6]
    files = size = hits = 0
    for p in sorted(d.rglob("*")):
        if not p.is_file() or p.is_symlink():
            continue
        files += 1
        data = p.read_bytes()
        size += len(data)
        new = data
        for n in needles:
            if n in new:
                hits += new.count(n)
                new = new.replace(n, rr.REDACTED.encode("utf-8"))
        if new is not data:
            p.write_bytes(new)
    return {"dir": str(d), "files": files, "bytes": size, "secrets_replaced": hits, "removed": sorted(removed)}


def _evidence(doc: dict, env: dict, roots: list) -> list:
    """Each registered evidence directory scrubbed with the secrets teardown has, or removed when it was never
    scrubbed and teardown lacks one of the secrets the suite had."""
    secrets, have, out = rr.env_secrets(env), set(rr.env_secret_names(env)), []
    for e in doc["evidence"]:
        d = Path(e["dir"])
        if not d.exists():
            continue
        missing = [n for n in e.get("names") or [] if n not in have]
        if missing and not e.get("scrubbed"):
            if not any(r in d.resolve().parents for r in roots):
                out.append({"dir": str(d), "result": "left alone: not under the work directory or $RUNNER_TEMP"})
                continue
            shutil.rmtree(d, ignore_errors=True)
            out.append({"dir": str(d), "result": f"removed: never scrubbed, and teardown does not have {missing} "
                                                 "to replace (unscrubbed evidence is never left to upload)"})
            continue
        out.append({"dir": str(d), "result": "scrubbed", **(scrub_evidence(d, secrets) or {})})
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
             docker: Optional[Callable] = None, env: Optional[dict] = None) -> dict:
    work = Path(work)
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
        for x in out["processes"]:
            if _alive(x["pgid"]):
                try:
                    os.killpg(x["pgid"], signal.SIGKILL)
                    x["result"] += f", SIGKILL after {grace:.0f} s"
                except ProcessLookupError:
                    pass
                except PermissionError as e:
                    x["result"] += f", SIGKILL refused ({e})"
    out["containers"] = remove_containers(doc["containers"], docker)
    out["evidence"] = _evidence(doc, dict(os.environ if env is None else env), roots)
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
    args = ap.parse_args(argv)
    out = teardown(Path(args.work), args.grace)
    print(f"teardown: {len(out['sessions'])} session(s) signed out, {len(out['processes'])} process group(s) "
          f"stopped, {len(out['containers'])} container selector(s) removed, "
          f"{sum(1 for e in out['evidence'] if e['result'] == 'scrubbed')} evidence dir(s) scrubbed, "
          f"{sum(1 for h in out['homes'] if h['result'] == 'deleted')} home(s) deleted")
    for e in out["evidence"]:
        if e["result"] != "scrubbed":
            print(f"teardown: evidence {e['dir']}: {e['result']}")
    for c in out["containers"]:
        if c["result"].startswith("error"):
            print(f"teardown: container {c['container']}: {c['result']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
