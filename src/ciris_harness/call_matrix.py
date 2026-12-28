"""The call matrix: two scratch nodes, a keyed room, and a CONSUMER'S own clients in one call (docs/call-matrix.md).

    ciris-harness call-matrix --node-binary <ciris-server> --work DIR
    ciris-harness call-matrix --node-binary <ciris-server> --work DIR --cells audio_only,screen_share
    ciris-harness call-matrix --node-binary <ciris-server> --work DIR --call-per-cell --wait-between-calls 20

WHAT IS THE ENGINE'S AND WHAT IS THE CONSUMER'S. The engine stands up two `ciris-server` nodes with a pair room
between their owners, writes a SPEC FILE (where the nodes answer, an owner session on each, the room, the cells
asked for), runs the consumer's command with the file's path in an environment variable, reads the RESULTS FILE the
command writes, and prints and records the board. The consumer's command is its own clients: two of them, one on
each node, in one call, one thing varied per cell, each cell judged by what the other end measured. The command,
where it runs, the variable's name, the cells and the rows the matrix does not cover come from the consumer's
manifest (`call_matrix`, harness_config.call_matrix_of) or from flags. Nothing here knows a build tool.

THE BOARD has one row per cell, and four words:

    ran       the consumer ran it and saw what the cell names
    FAILED    the consumer ran it and did not; the row says what failed (a wait that ran out is one of these)
    error     the run cannot say: the cell was asked for and the consumer gave no result for it, or gave one this
              engine cannot read; the results file is missing; the command ran out of its time
    not run   the cell was not asked for in this run, or it is one of the consumer's `not_run` rows

Only `ran` is a pass. The exit code is 1 when any row is FAILED or error, and 0 otherwise; the record's verdict is
one of the four statuses: `error` over `fail` over `unimplemented` (every cell asked for ran, and `--cells` left
some of the matrix out) over `pass` (every cell of the matrix ran).

ONE CALL, OR A CALL PER CELL. By default the consumer sets one call up and runs every cell in it, so a cell is about
what a call carries. `--call-per-cell` asks it to give each cell a call of its own, made again in the same room
`--wait-between-calls` seconds after the call before was left: that is the check of a call made right after
another. The spec file says which (`call_per_cell`, `wait_between_calls_s`); the consumer does it. Two rows may be
the consumer's own, reported without being named to it: the matrix's `setup` row (the call itself, in every run) and
its `again` row (of the calls made again, how many connected: a row of a call-per-cell run and of no other).

THE NODES ARE THIS RUN'S OWN. They come from the package's own scenario `pair_room` (`ciris-harness server
pair_room --keep --mint-key-ids`, docs/server.md): each has a key label minted for the run, a home under `--work`,
and no bootstrap, so no real install's key is opened and no host outside this machine is dialled. Both are stopped
when the run ends, however it ends, and their homes are deleted unless `--keep`. The spec file holds the two owner
sessions: it is created mode 0600, deleted when the run ends however it ends, and the sessions die with the nodes.
No session is printed or written to the board, the record or the saved output of the consumer's command.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shlex
import shutil
import signal
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional, Sequence

from ciris_harness import harness_config as hc
from ciris_harness import native
from ciris_harness import run_record as rr
from ciris_harness import teardown as td

#: The spec file's and the results file's format (docs/call-matrix.md). A change a consumer must follow bumps it.
SCHEMA = 1
RAN, FAILED, ERROR, NOT_RUN = "ran", "FAILED", "error", "not run"
#: The words a results file may use for a cell: it ran and saw what it names, or it did not.
RESULT_STATUSES = ("ran", "failed")
#: Seconds the consumer's command may take, when `--timeout` names none.
TIMEOUT_S = 1800.0
#: Seconds the pair may take to come up (two nodes, two claims, the codes, the room).
PAIR_TIMEOUT_S = 900.0
#: Seconds a node may take to exit after it is told to stop, before its process group is killed.
STOP_GRACE_S = 30.0
PAIR_SCENARIO = "pair_room"


class MatrixError(RuntimeError):
    """The run could not be set up or read; the message says what, and it becomes an `error` on the board."""


def cannot_stop_nodes(which: Callable = shutil.which, groups: Optional[bool] = None) -> str:
    """Why this machine cannot run the matrix, or "": the run must be able to tell its own node from any other
    program and stop it. That takes process groups (POSIX; Windows has none) and `ps`. Asked before anything is
    started: a pair that cannot be stopped is never brought up."""
    if not (hasattr(os, "getpgid") if groups is None else groups):      # where there are groups, both are there
        return ("the call matrix does not run on this system yet: it has no process groups, so the run could not "
                "stop the two nodes it starts (Windows; CIRISHarness#66)")
    if not which("ps"):
        return ("the call matrix needs `ps` to tell its own nodes from other programs before it stops them, and "
                "there is none on PATH (in a slim container, install procps)")
    return ""


# ── the cells ────────────────────────────────────────────────────────────────

def own_rows(matrix: dict) -> tuple:
    """The rows the consumer's command makes itself and is never asked for by name: `setup` and `again`."""
    return tuple(n for n in (matrix.get("setup"), matrix.get("again")) if n)


def pick(matrix: dict, asked: Optional[str], call_per_cell: bool = False) -> list:
    """The rows this run asks for, in the matrix's order. No `asked`: every cell. An unknown name is refused by
    name, never skipped. The `setup` row is always one of them; the `again` row is one exactly when every cell gets
    a call of its own; neither is asked for by name."""
    names = [c["name"] for c in matrix["cells"]]
    cells = [n for n in names if n not in own_rows(matrix)]
    want = cells
    if asked:
        want = [c.strip() for c in asked.split(",") if c.strip()]
        unknown = [c for c in want if c not in cells]
        if unknown:
            own = [c for c in unknown if c in own_rows(matrix)]
            why = f"; {', '.join(own)} is the run's own row, not one to ask for" if own else ""
            raise hc.HarnessError(f"no such cell: {', '.join(unknown)} (cells: {', '.join(cells)}){why}")
    return [n for n in names if n in want or n == matrix.get("setup")
            or (call_per_cell and n == matrix.get("again"))]


def flag_matrix(cmd: str, cells: str, cwd: Path, spec_env: str) -> dict:
    """A matrix from flags alone, for a repository with no manifest member: the cells are the ones asked for."""
    at = "--cmd"
    names = [c.strip() for c in (cells or "").split(",") if c.strip()]
    if not names:
        raise hc.HarnessError("with no `call_matrix` member in the manifest, --cells names the cells the command "
                              "runs (there is no list to take them from)")
    bad = [n for n in names if not hc.CELL_NAME_RE.match(n)]
    if bad or len(set(names)) != len(names):
        raise hc.HarnessError(f"--cells: a cell's name is lower case letters, digits and `_`, each once, not {names}")
    if not cwd.is_dir():
        raise hc.HarnessError(f"--cwd names {cwd}, which is not a directory")
    return {"cmd": hc.matrix_cmd(cmd, at), "cwd": ".", "root": cwd, "cwd_from": "--cwd",
            "spec_env": hc.matrix_spec_env(spec_env, at),
            "title": "", "setup": "", "again": "", "cells": [{"name": n, "what": ""} for n in names], "not_run": []}


# ── the pair ─────────────────────────────────────────────────────────────────

@dataclass
class PairUp:
    """Two nodes with a keyed room between their owners: where each answers, an owner session on each, the room."""

    a_url: str
    b_url: str
    room: str
    a_token: str = field(repr=False, default="")
    b_token: str = field(repr=False, default="")
    server: str = "?"

    def secrets(self) -> tuple:
        return tuple(t for t in (self.a_token, self.b_token) if t)


class ScenarioPair:
    """The pair, from the package's own `pair_room` scenario left running (`ciris-harness server pair_room --keep
    --mint-key-ids`): its report names where each node answers and the room, and each owner's session is in a file
    only this user reads. The engine starts it as a command, as it starts any consumer's suite, and stops the nodes
    with its own teardown (teardown.py), by the process group each node wrote. Everything is under `<work>/mesh`."""

    def __init__(self, binary: Path, work: Path, run: Callable = subprocess.run) -> None:
        self.binary, self.dir, self.log, self._run = Path(binary), Path(work) / "mesh", Path(work) / "pair.txt", run

    def _harness(self, *argv: str) -> list:
        return [sys.executable, "-m", hc.ENGINE_PACKAGE, "server", *argv]

    def up(self) -> PairUp:
        why = cannot_stop_nodes()
        if why:
            raise MatrixError(why)
        if not self.binary.is_file():
            raise MatrixError(f"no ciris-server at {self.binary}")
        if self.dir.exists():
            # Nodes an earlier run under this directory left, if it was killed. One that cannot be told to be that
            # run's is not stopped, and then its home is not deleted from under it either: the run does not start.
            did = self.down(keep=False)
            left = did.get("left_alone") or []
            if left:
                raise MatrixError(
                    f"{self.dir} holds a pidfile from an earlier run whose process could not be told to be that "
                    "run's node, so nothing here was stopped or deleted: "
                    + "; ".join(f"{x['node']} (process {x['pid']}: {x['why']})" for x in left)
                    + ". Use another --work, or stop that node and delete the directory")
            still = did.get("not_gone") or []
            if still:
                raise MatrixError(
                    f"{self.dir} holds a node of an earlier run that was killed and is not gone, so no node is "
                    "started over it: " + not_gone_text(still)
                    + ". Use another --work, or wait for that process to go and delete the directory")
            shutil.rmtree(self.dir)             # a run starts on homes of its own, never on an earlier run's
        cmd = self._harness(PAIR_SCENARIO, "--binary", str(self.binary), "--work", str(self.dir), "--keep",
                            "--mint-key-ids")
        with private_file(self.log) as out:
            try:
                got = self._run(cmd, stdout=out, stderr=subprocess.STDOUT, timeout=PAIR_TIMEOUT_S)
            except subprocess.TimeoutExpired:
                raise MatrixError(f"the two nodes were not up and paired in {PAIR_TIMEOUT_S:.0f} s; see "
                                  f"{self.log}") from None
        try:
            report = json.loads((self.dir / "report.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise MatrixError(f"`server {PAIR_SCENARIO}` exited {got.returncode} and left no report; see "
                              f"{self.log}") from None
        if got.returncode != 0 or report.get("verdict") != "PASS":
            failed, broken = report.get("failures") or [], report.get("broken") or []
            what = "; ".join(x for x in (f"{len(failed)} failed: {failed}" if failed else "",
                                         f"{len(broken)} broken: {broken}" if broken else "") if x)
            raise MatrixError(f"the two nodes did not come up paired: `server {PAIR_SCENARIO}` said "
                              f"{report.get('verdict')} ({what or 'it names no step'}); see {self.log}")
        people = [n for n in (report.get("nodes") or {}).values() if not n.get("canonical")]
        room = (report.get("values") or {}).get("room")
        if len(people) != 2 or not room:
            raise MatrixError(f"`server {PAIR_SCENARIO}` passed and its report names {len(people)} people and room "
                              f"{room!r}; it should name two and a room")
        tokens = []
        for n in people:
            try:
                tokens.append(Path(n["token_file"]).read_text(encoding="utf-8").strip())
            except (OSError, KeyError):
                tokens.append("")
        if not all(tokens):
            raise MatrixError("a node of the pair left no owner session to hand to the consumer's command")
        _, health = native.http("GET", people[0]["url"] + "/health", timeout=5)
        server = str(health.get("version") or "?") if isinstance(health, dict) else "?"
        return PairUp(a_url=people[0]["url"], b_url=people[1]["url"], room=room, a_token=tokens[0],
                      b_token=tokens[1], server=server)

    def _pids(self) -> list:
        """(node directory, the process its pidfile names), for each pidfile."""
        out = []
        for f in self.dir.glob("*/pid"):
            try:
                out.append((f.parent, int(f.read_text().strip())))
            except (OSError, ValueError):
                continue
        return out

    def down(self, keep: bool) -> dict:
        """Stop both nodes (this run's own, by the process group each wrote in its pidfile), delete each session
        file, and delete the homes unless `keep`. It is the engine's own teardown (teardown.py: SIGTERM to each
        group, the grace, then SIGKILL and a wait for the group to be gone; homes only under this directory), so a
        node that ignores the first signal is still gone when this returns. A pidfile whose process is not seen to
        be the node of this directory is left alone and named in `left_alone`. A node still there after its kill
        and teardown's wait is named in `not_gone`, with teardown's own row for it, and keeps its pidfile, so the
        next run on this directory looks at that process again before it starts. Safe to call when nothing came
        up. Returns what teardown did."""
        if not self.dir.is_dir():
            return {}
        # Only what the pidfiles name now: a registry left by an earlier teardown here would name groups that are
        # long gone, and a number that is gone can be another program's by now.
        (self.dir / td.STATE).unlink(missing_ok=True)
        left, ours = [], {}
        for node_dir, pid in self._pids():
            # A pidfile outlives a node that was killed, and its number can be another program's by now: a group is
            # signalled only when the process is seen to be the node started on this directory.
            why = not_this_node(pid, node_dir)
            if why is None:
                continue                         # it has exited: nothing to stop
            if why:
                left.append({"node": node_dir.name, "pid": pid, "why": why})
            else:
                td.register_process(self.dir, pid)
                ours[pid] = node_dir.name
        # A node that was left alone may still be running: its home and its pidfile stay where they are.
        running = {x["node"] for x in left}
        not_gone: list = []
        if not keep:
            for home in self.dir.glob("*/home"):
                if home.parent.name not in running:
                    td.register_home(self.dir, home)
        try:
            did = td.teardown(self.dir, grace=STOP_GRACE_S, roots=[self.dir], env={})
            not_gone += [{"node": ours[x["pgid"]], "pid": x["pgid"], "result": x["result"]}
                         for x in did.get("processes") or [] if x.get("not_gone") and x["pgid"] in ours]
            return {**did, "left_alone": left, "not_gone": not_gone}
        finally:
            # The pidfile of a node that is not gone stays: it is how the next run here finds that process.
            kept = running | {x["node"] for x in not_gone}
            for f in (*(f for f in self.dir.glob("*/pid") if f.parent.name not in kept),
                      *self.dir.glob("*/token"), self.dir / td.STATE):
                f.unlink(missing_ok=True)


def not_gone_text(rows: Sequence[dict]) -> str:
    """The nodes still there after their kill, each with the row teardown wrote for it."""
    return "; ".join(f"{x['node']} (process {x['pid']}: {x['result']})" for x in rows)


def not_this_node(pid: int, node_dir: Path) -> Optional[str]:
    """"" when process `pid` is the node started on `node_dir`: its command line, as `ps` gives it, names that
    directory (a node is started with `--home <node_dir>/home`). None when there is no such process now. Otherwise
    why it is not known to be that node (a command line that names another place, or no `ps` to ask), and the
    caller then leaves the process alone and says so."""
    try:
        got = subprocess.run(["ps", "-ww", "-p", str(pid), "-o", "command="], capture_output=True, text=True,
                             timeout=10)
    except (OSError, subprocess.TimeoutExpired) as e:
        return f"its command line could not be read ({type(e).__name__})"
    line = got.stdout.strip()
    if got.returncode != 0 or not line:
        return None
    places = {str(node_dir), str(node_dir.resolve())}
    if any(place + os.sep in line or line.endswith(place) for place in places):
        return ""
    return "its command line does not name this run's node directory"


# ── the spec file, the consumer's command, the results file ─────────────────

def private_file(path: Path, mode: str = "w"):
    """A new, empty file only this user can read, open for writing. A file already at `path` is removed first and
    never reused: opening one for truncation would keep whatever wider permissions an earlier run or another tool
    left on it, and what is then written could be read by others until the run's end."""
    path.unlink(missing_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    return os.fdopen(fd, mode, **({} if "b" in mode else {"encoding": "utf-8"}))


def write_spec(path: Path, pair: PairUp, cells: Sequence[str], results: Path, call_per_cell: bool,
               wait_between_calls: float) -> None:
    """The spec file, readable by this user only from the moment it exists (created 0600, never widened). The
    results file is put there too, empty and 0600, for the consumer to write into: a command that quotes a session
    in a failure then writes it to a file nobody else reads. (A consumer that replaces the file, and does not write
    into it, chooses its own permissions.)"""
    doc = {"schema": SCHEMA,
           "a": {"url": pair.a_url, "token": pair.a_token}, "b": {"url": pair.b_url, "token": pair.b_token},
           "room": pair.room, "cells": list(cells), "results": str(results),
           "call_per_cell": bool(call_per_cell), "wait_between_calls_s": float(wait_between_calls)}
    private_file(results).close()
    with private_file(path) as f:
        json.dump(doc, f)


def run_consumer(argv: Sequence[str], cwd: Path, env: dict, timeout: float, log: Path, secrets: tuple = ()) -> dict:
    """Run the consumer's command to its end or to `timeout`, its output saved to `log` with every session replaced.
    {returncode (None when it ran out of time or could not start), seconds, problem}."""
    t0 = time.monotonic()
    code: Optional[int] = None
    problem = ""
    try:
        with private_file(log, "wb") as out:
            try:
                proc = subprocess.Popen(list(argv), cwd=str(cwd), env=env, stdout=out, stderr=subprocess.STDOUT,
                                        start_new_session=True)
            except OSError as e:
                return {"returncode": None, "seconds": 0.0, "problem": f"the consumer's command did not start: {e}"}
            try:
                code = proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                problem = f"the consumer's command ran out of its {timeout:.0f} s and was stopped"
                td.stop_group(proc, grace=15.0, kill_wait=15.0)
            except BaseException:
                td.stop_group(proc, grace=15.0, kill_wait=15.0)   # an interrupt: it does not outlive the run
                raise
    finally:
        _scrub_file(log, secrets)
    return {"returncode": code, "seconds": round(time.monotonic() - t0, 1), "problem": problem}


def left_texts(work: Path, results: Path) -> list:
    """Every text file a run leaves under its directory that a session could have been written into: the consumer's
    results and output, the output of bringing the pair up, the pair's report, each node's log. (Not a node's home,
    which is deleted unless `--keep` and is the node's own store.)"""
    mesh = work / "mesh"
    return [results, work / "consumer.txt", work / "pair.txt", mesh / "report.json", *sorted(mesh.glob("*/node.log"))]


def _scrub_file(path: Path, secrets: tuple) -> None:
    """Replace every session in a file that is there; a file that holds none is not rewritten."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return
    clean = rr.scrub_text(text, secrets)
    if clean != text:
        path.write_text(clean, encoding="utf-8")


def read_results(path: Path) -> tuple:
    """(the results file's cells, why it could not be read). A missing or unreadable file is said, never guessed."""
    # Empty is the file as the engine put it there for the command to write into: nothing was written.
    if not path.is_file() or path.stat().st_size == 0:
        return [], f"the consumer's command wrote no results file ({path.name})"
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return [], f"the results file is not JSON ({e})"
    cells = doc.get("cells") if isinstance(doc, dict) else None
    if not isinstance(cells, list):
        return [], "the results file is not {\"cells\": [...]}"
    return cells, ""


# ── the board ────────────────────────────────────────────────────────────────

#: Why the `again` row is not run when every cell is run in one call.
AGAIN_NOT_RUN = "every cell was run in one call; --call-per-cell makes each a call of its own"


def judge(matrix: dict, asked: Sequence[str], results: Sequence[Any], why_missing: str = "") -> list:
    """One row per cell of the matrix, in its order, then one per result the matrix cannot place. A row is
    {name, status, what, detail, seconds, measured}. `why_missing` is said on each cell that was asked for and has
    no result (the results file was missing, the command ran out of time)."""
    by_name: dict = {}
    stray = []
    known = {c["name"] for c in matrix["cells"]}
    for r in results:
        name = r.get("name") if isinstance(r, dict) else None
        if not isinstance(name, str) or name not in known:
            stray.append({"name": str(name), "status": ERROR, "what": "", "seconds": 0.0, "measured": {},
                          "detail": "the consumer reported a cell the matrix does not have"
                          if isinstance(r, dict) else f"a result is not an object: {str(r)[:80]}"})
        elif name in by_name:
            by_name[name] = {**by_name[name], "twice": True}
        else:
            by_name[name] = r
    rows = []
    for c in matrix["cells"]:
        name, r = c["name"], by_name.get(c["name"])
        row = {"name": name, "what": c["what"], "detail": "", "seconds": 0.0, "measured": {}}
        if r is None:
            if name in asked:
                # Asked for and no result is the run's failure to say, not a skip and never a pass.
                row.update(status=ERROR, detail="asked for, and the consumer gave no result for it"
                           + (f" ({why_missing})" if why_missing else ""))
            else:
                row.update(status=NOT_RUN, detail=AGAIN_NOT_RUN if name == matrix.get("again")
                           else "not asked for in this run")
            rows.append(row)
            continue
        seconds = r.get("seconds")
        row["seconds"] = float(seconds) if isinstance(seconds, (int, float)) and not isinstance(seconds, bool) else 0.0
        row["measured"] = {str(k): v for k, v in (r.get("measured") or {}).items()} \
            if isinstance(r.get("measured"), dict) else {}
        status = r.get("status")
        if r.get("twice"):
            row.update(status=ERROR, detail="the consumer reported this cell twice")
        elif status == "ran":
            row.update(status=RAN)
        elif status == "failed":
            row.update(status=FAILED, detail=str(r.get("failure") or "the consumer gave no reason"))
        else:
            row.update(status=ERROR, detail=f"the consumer reported status {status!r}; a cell is "
                                            f"{' or '.join(RESULT_STATUSES)}")
        if name not in asked and row["status"] != ERROR:
            row["detail"] = (row["detail"] + " " if row["detail"] else "") + "(reported though not asked for)"
        rows.append(row)
    return rows + stray


def verdict_of(rows: Sequence[dict], problems: Sequence[str], narrowed: bool = False) -> str:
    """One of the four statuses, the worst first: error, fail, unimplemented, pass. `narrowed`: `--cells` left some
    of the matrix out, so the run that follows is a part of it and never a pass."""
    statuses = {r["status"] for r in rows}
    if problems or ERROR in statuses:
        return "error"
    if FAILED in statuses:
        return "fail"
    if narrowed or RAN not in statuses:
        return "unimplemented"
    return "pass"


def board(matrix: dict, rows: Sequence[dict], problems: Sequence[str], server: str, call_per_cell: bool = False,
          wait_between_calls: float = 0.0, narrowed: bool = False) -> str:
    """The matrix as text: which way it ran, a row for every cell, the consumer's `not_run` rows, and what went
    wrong with the run."""
    title = matrix.get("title") or "two clients, two nodes"
    how = (f"a call per cell, each made {wait_between_calls:g} s after the call before was left" if call_per_cell
           else "every cell in one call")
    lines = [f"call matrix: {title} (ciris-server {server}), {how}", ""]
    for r in rows:
        what = f": {r['what']}" if r["what"] else ""
        took = f" ({r['seconds']:.0f} s)" if r["status"] in (RAN, FAILED) else ""
        if r["status"] in (NOT_RUN, ERROR):
            lines.append(f"  {r['status']:8} {r['name']}: {r['detail']}")
        else:
            lines.append(f"  {r['status']:8} {r['name']}{took}{what}")
            if r["detail"]:
                lines.append(f"           {'what failed: ' if r['status'] == FAILED else ''}{r['detail']}")
        for k, v in r["measured"].items():
            lines.append(f"           {k}: {v}")
    if matrix.get("not_run"):
        lines.append("")
        lines += [f"  {NOT_RUN:8} {r['name']}: {r['why']}" for r in matrix["not_run"]]
    if problems:
        lines.append("")
        lines += [f"  {ERROR:8} {p}" for p in problems]
    count = {s: sum(r["status"] == s for r in rows) for s in (RAN, FAILED, ERROR, NOT_RUN)}
    lines += ["", f"{count[RAN]} ran, {count[FAILED]} failed, {count[ERROR] + len(problems)} error, "
                  f"{count[NOT_RUN] + len(matrix.get('not_run') or [])} not run: "
                  f"{verdict_of(rows, problems, narrowed)}"]
    return "\n".join(lines)


# ── the run ──────────────────────────────────────────────────────────────────

def run(matrix: dict, asked: Sequence[str], work: Path, pair: Any, *, call_per_cell: bool = False,
        wait_between_calls: float = 0.0, timeout: float = TIMEOUT_S, keep: bool = False, wrap: Sequence[str] = (),
        record: Optional[Path] = None, cfg: Optional[hc.HarnessConfig] = None, binary: Optional[Path] = None,
        env: Optional[dict] = None, log: Callable[[str], None] = print) -> int:
    """One run of the matrix. `pair` has `up() -> PairUp` and `down(keep)`. Writes `<work>/board.txt`,
    `<work>/consumer.txt` and the record; returns the exit code (1 when any row is FAILED or error)."""
    work = Path(work).resolve()
    work.mkdir(parents=True, exist_ok=True)
    spec_file, results_file = work / "matrix.json", work / "results.json"
    results_file.unlink(missing_ok=True)
    argv = [*wrap, *shlex.split(matrix["cmd"])]
    cwd = (Path(matrix["root"]) / matrix["cwd"]).resolve()
    narrowed = set(asked) != set(pick(matrix, None, call_per_cell))
    request = {"cells": list(asked), "call_per_cell": bool(call_per_cell),
               "wait_between_calls_s": float(wait_between_calls), "timeout_s": float(timeout), "keep": bool(keep),
               # Where the command ran, in full, and where that came from: the manifest's own `cwd` (relative to
               # the manifest, the same on every machine) or the `--cwd` flag.
               "cmd": argv, "cwd": str(cwd), "cwd_from": matrix.get("cwd_from") or "manifest",
               "cwd_in_manifest": None if matrix.get("cwd_from") else matrix["cwd"],
               "spec_env": matrix["spec_env"]}
    up: Optional[PairUp] = None
    problems: list = []
    results: list = []
    why_missing = ""
    consumer: dict = {}
    t0 = time.monotonic()
    started = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    try:
        try:
            up = pair.up()
        except MatrixError as e:
            problems.append(str(e))
            why_missing = "the two nodes did not come up"
        if up is not None:
            log(f"two nodes paired and the room keyed after {time.monotonic() - t0:.0f} s (ciris-server {up.server})")
            write_spec(spec_file, up, [c for c in asked if c not in own_rows(matrix)], results_file, call_per_cell,
                       wait_between_calls)
            consumer = run_consumer(argv, cwd, {**(os.environ if env is None else env), matrix["spec_env"]: str(spec_file)},
                                    timeout, work / "consumer.txt", up.secrets())
            if consumer["problem"]:
                problems.append(consumer["problem"])
                why_missing = consumer["problem"]
            results, unread = read_results(results_file)
            if unread:
                code = consumer.get("returncode")
                problems.append(unread + (f"; the command exited {code}" if code is not None else "")
                                + f"; its output is in {work / 'consumer.txt'}")
                why_missing = why_missing or unread
    finally:
        spec_file.unlink(missing_ok=True)
        try:
            did = pair.down(keep) or {}
            left = did.get("left_alone") or []
            if left:
                problems.append("not stopped, because it could not be told to be this run's node: "
                                + "; ".join(f"{x['node']} (process {x['pid']}: {x['why']})" for x in left))
            if did.get("not_gone"):
                # Every cell may have run, and it is still not a pass: a node of this run is still there.
                problems.append("not gone after it was killed: " + not_gone_text(did["not_gone"]))
        except Exception as e:  # noqa: BLE001 - the board is still written; a node left running is said, loudly
            problems.append(f"stopping the nodes raised {type(e).__name__}: {e}")
        finally:
            if up is not None:
                # Here and not on the way through: a command that was interrupted may have written part of its
                # results, and a session quoted in them must not outlive the run either. The same for every other
                # text the run leaves, once the nodes have stopped writing theirs.
                for f in left_texts(work, results_file):
                    _scrub_file(f, up.secrets())
                try:
                    os.chmod(results_file, 0o600)        # also when the consumer replaced it with a file of its own
                except OSError:
                    pass
    secrets = up.secrets() if up is not None else ()
    # A consumer may quote a session in a failure: it is replaced before the rows are printed or written anywhere.
    rows = rr.redact(judge(matrix, asked, results, why_missing), secrets)
    problems = list(rr.redact(problems, secrets))
    code = consumer.get("returncode")
    if code not in (None, 0) and not problems and all(r["status"] in (RAN, NOT_RUN) for r in rows):
        problems.append(f"the consumer's command exited {code} though no cell it reported failed; its output is in "
                        f"{work / 'consumer.txt'}")
    verdict = verdict_of(rows, problems, narrowed)
    server = up.server if up is not None else "?"
    text = board(matrix, rows, problems, server, call_per_cell, wait_between_calls, narrowed)
    log(text)
    (work / "board.txt").write_text(text + "\n", encoding="utf-8")
    rec = rr.Recorder("call-matrix", request, secrets=secrets)
    rec.doc["started"] = started
    eng = rr.engine_version()
    rec.doc["harness"] = {"version": eng["version"], "engine": eng, "record": rr.RECORD_VERSION,
                          "consumer": cfg.describe() if cfg is not None else "unknown",
                          "config": cfg.as_dict() if cfg is not None else None}
    rec.doc["components"] = {**(rec.doc.get("components") or {}),
                             "server": {"version": server, "binary_sha256": _sha256(binary), "from": "/health"}}
    rec.doc["matrix"] = {"schema": SCHEMA, "title": matrix.get("title") or "", "rows": rows,
                         "not_run": matrix.get("not_run") or [], "problems": problems,
                         "consumer": {k: consumer.get(k) for k in ("returncode", "seconds")}}
    bad = [r["name"] for r in rows if r["status"] in (FAILED, ERROR)]
    rec.doc["verdict"] = verdict
    rec.verdict(verdict == "pass", None if verdict == "pass" else
                "; ".join(([f"cells {', '.join(bad)}"] if bad else []) + problems) or
                "cells of the matrix were not asked for")
    out = rec.write(record or work / "record.json")
    log(f"board: {work / 'board.txt'}  record: {out}")
    return 1 if verdict in ("fail", "error") else 0


def _sha256(path: Optional[Path]) -> Optional[str]:
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest() if path is not None else None
    except OSError:
        return None


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="ciris-harness call-matrix", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--node-binary", type=Path, required=True, help="the ciris-server both nodes run")
    ap.add_argument("--work", type=Path, required=True,
                    help="a directory for this run: the node homes and logs, the board, the record")
    ap.add_argument("--cells", help="comma-separated cell names; every cell of the matrix when absent")
    ap.add_argument("--call-per-cell", action="store_true",
                    help="each cell in a call of its own, made again in the same room (default: every cell in one "
                         "call)")
    ap.add_argument("--wait-between-calls", type=float, default=0.0, metavar="S",
                    help="with --call-per-cell: seconds between one call being left and the next being made (default "
                         "0: at once)")
    ap.add_argument("--timeout", type=float, default=TIMEOUT_S, metavar="S",
                    help="seconds the consumer's command may take, a wait for a lock included (default %(default).0f)")
    ap.add_argument("--keep", action="store_true",
                    help="leave the node homes for a look (the nodes are stopped and the sessions deleted either way)")
    ap.add_argument("--wrap", default="", metavar="CMD",
                    help="words put before the consumer's command, such as a lock that lets one heavy build run at "
                         "a time")
    ap.add_argument("--manifest", type=Path, help=f"the consumer's {hc.MANIFEST_NAME} (default: found from here up)")
    ap.add_argument("--cmd", help="the consumer's command, when the manifest has no `call_matrix` member (or to "
                                  "replace its `cmd`)")
    ap.add_argument("--cwd", type=Path, help="where --cmd runs (default: here)")
    ap.add_argument("--spec-env", help=f"the variable the command reads the spec file's path from (default: the "
                                       f"member's, else {hc.CALL_MATRIX_SPEC_ENV})")
    ap.add_argument("--record", type=Path, help="where the run record goes (default: <work>/record.json)")
    args = ap.parse_args(argv)
    cfg: Optional[hc.HarnessConfig] = None
    try:
        # A manifest that is there is read, and a wrong one is said; only where there is none do the flags stand alone.
        found = hc.HarnessConfig._find_manifest(args.manifest, dict(os.environ), Path.cwd(), True)
        cfg = hc.HarnessConfig.resolve(manifest=found) if found is not None else None
        matrix = dict(cfg.call_matrix) if cfg is not None and cfg.call_matrix else None
        if matrix is None:
            if not args.cmd:
                where = (f"the manifest {cfg.manifest} has no `call_matrix` member" if cfg is not None
                         else f"there is no {hc.MANIFEST_NAME} from here up")
                raise hc.HarnessError(f"{where}, and no --cmd was given: there is no command to run")
            matrix = flag_matrix(args.cmd, args.cells or "", (args.cwd or Path.cwd()).resolve(),
                                 args.spec_env or hc.CALL_MATRIX_SPEC_ENV)
        else:
            if args.cmd:
                matrix["cmd"] = hc.matrix_cmd(args.cmd, "--cmd")
            if args.cwd:
                if not args.cwd.is_dir():
                    raise hc.HarnessError(f"--cwd names {args.cwd}, which is not a directory")
                matrix["root"], matrix["cwd"], matrix["cwd_from"] = args.cwd.resolve(), ".", "--cwd"
            if args.spec_env:
                matrix["spec_env"] = hc.matrix_spec_env(args.spec_env, "--spec-env")
        asked = pick(matrix, args.cells, args.call_per_cell)
        unset = [n for n in matrix.get("requires_env") or [] if not os.environ.get(n)]
        if unset:
            # Before a node or a build: without it every cell would read as failed, and none was ever tried (#76).
            raise hc.HarnessError(f"not run: {', '.join(unset)} {'is' if len(unset) == 1 else 'are'} not set, and "
                                  "the call matrix's `requires_env` names it. No node was started")
        why = cannot_stop_nodes()
        if why:
            raise hc.HarnessError(why)
        wrap = shlex.split(args.wrap)
        if args.timeout <= 0 or args.wait_between_calls < 0:
            raise hc.HarnessError("--timeout is more than 0 and --wait-between-calls is 0 or more")
        if args.wait_between_calls and not args.call_per_cell:
            # A wait that means nothing is refused, not ignored.
            raise hc.HarnessError("--wait-between-calls is the time between calls, and without --call-per-cell "
                                  "there is one call")
    except (hc.HarnessError, ValueError) as e:
        print(f"call-matrix: {e}", file=sys.stderr)
        return 2
    # A stop asked of this process still runs the clean-up: the spec file goes and the nodes are stopped.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    return run(matrix, asked, args.work, ScenarioPair(args.node_binary.resolve(), args.work.resolve()),
               call_per_cell=args.call_per_cell, wait_between_calls=args.wait_between_calls, timeout=args.timeout,
               keep=args.keep, wrap=wrap, record=args.record, cfg=cfg, binary=args.node_binary)


if __name__ == "__main__":
    raise SystemExit(main())
