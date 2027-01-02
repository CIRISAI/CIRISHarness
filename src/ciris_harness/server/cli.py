"""CIRISServer's own scenarios, on real nodes on this machine (docs/server.md).

    ciris-harness server <scenario> --binary target/debug/ciris-server [--topology pair] [--keep]
    ciris-harness server list --binary B --work DIR   # the full list a release is checked with (`list --help`)
    ciris-harness server roll --binary OLD --roll-to NEW [--topology pair]
    ciris-harness server topologies          # the built-in topologies
    ciris-harness server call_parts_merge --records DIR   # a call measured on several machines, as one table
    ciris-harness server down --work DIR     # stop a --keep mesh
    ciris-harness server peer up|code|add|chat|accept|say|name|status|down --work DIR
                                                  # a FIELD PEER: one kept node on the LAN address
                                                  # that a phone or desktop app adds by contact code
                                                  # (peer.py; `peer --help`)

The scenarios are the verbs below; docs/server.md says what each one proves and what it needs. `all` is one pair of
people through the basic stages, not every scenario.

`--binary` is a production `ciris-server` (`cargo build --bin ciris-server`).
Every node is started with an explicit `--bootstrap`, so no node dials
anything outside this mesh. Ports come from 4600–4799. Node logs:
<work>/<node>/node.log; the run's record: <work>/report.json.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import traceback
from pathlib import Path

from ciris_harness.server import scenarios as sc
from ciris_harness.server import topology as topo
from ciris_harness.server.mesh import Mesh, MeshError


def _take_scenarios(argv: list[str]) -> tuple[list[Path], list[str]]:
    """(directories of more scenario modules, argv unchanged). Read before the parser is built: the scenarios they
    register are verbs it must know."""
    dirs = [Path(d) for d in os.environ.get("CIRIS_HARNESS_SERVER_SCENARIOS", "").split(os.pathsep) if d]
    for i, a in enumerate(argv):
        if a == "--scenarios" and i + 1 < len(argv):
            dirs.append(Path(argv[i + 1]))
        elif a.startswith("--scenarios="):
            dirs.append(Path(a.split("=", 1)[1]))
    return dirs, argv


def _fold_python(args: argparse.Namespace) -> tuple[str, str]:
    """(python, why-not). The fold needs a Python whose `ciris_server` is the
    0.6 wheel: it has `serve_with_python_adapter` and no `edge` module."""
    import subprocess
    py = args.fold_python or os.environ.get("HARNESS_FOLD_PYTHON", "")
    if not py:
        return "", ("no 0.6 wheel to fold: pass --fold-python (or HARNESS_FOLD_PYTHON) naming a Python "
                    "whose ciris_server is the 0.6 wheel")
    probe = ("import ciris_server as c, sys; "
             "sys.exit(0 if hasattr(c, 'serve_with_python_adapter') and not hasattr(c, 'edge') else 3)")
    got = subprocess.run([py, "-I", "-c", probe], capture_output=True, text=True)
    if got.returncode != 0:
        return "", f"{py}: ciris_server there is not the 0.6 wheel ({(got.stderr or 'has .edge: a 0.5 wheel').strip()[-300:]})"
    return py, ""


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    for stream in (sys.stdout, sys.stderr):
        # A Windows console's own encoding has no box-drawing line, and the verdict is printed under one.
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
        except (AttributeError, ValueError, OSError):
            pass
    if argv and argv[0] == "peer":
        # A field peer: one kept node a real device can add (peer.py).
        from ciris_harness.server.peer import main as peer_main
        return peer_main(argv[1:])
    if argv and argv[0] == "call_parts_merge":
        # Every part's records of a call measured on several machines, as one table (ext/call_parts_scenarios.py).
        from ciris_harness.server.ext.call_parts_scenarios import merge_main
        return merge_main(argv[1:])
    if argv and argv[0] == "list":
        # The full scenario list, each scenario its own process (list_run.py).
        from ciris_harness.server.list_run import main as list_main
        return list_main(argv[1:])
    extra, argv = _take_scenarios(argv)
    for d in extra:
        sc.load_scenarios_from(d)
    ap = argparse.ArgumentParser(prog="ciris-harness server", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("verb", choices=sorted(sc.SCENARIOS) + ["roll", "topologies", "down"])
    ap.add_argument("--binary", type=Path, help="the ciris-server to run (roll: the OLD one)")
    ap.add_argument("--roll-to", type=Path, help="roll: the NEW ciris-server")
    ap.add_argument("--topology", default="", help="a built-in name or a .json/.yaml file (default: the scenario's)")
    ap.add_argument("--work", type=Path, default=None)
    ap.add_argument("--keep", action="store_true", help="leave the nodes running")
    ap.add_argument("--include-known-red", action="store_true",
                    help="run the steps marked known_red (a filed defect) to see whether they are fixed")
    ap.add_argument("--scenarios", action="append", default=[], metavar="DIR", type=Path,
                    help="load more scenario modules (*_scenarios.py) from DIR (repeatable; also "
                         "CIRIS_HARNESS_SERVER_SCENARIOS, separated like PATH)")
    ap.add_argument("--mint-key-ids", action="store_true",
                    help="start every node with a --key-id minted for this run, for a machine that also has a real "
                         "install (not for a topology with an AI in a home)")
    ap.add_argument("--ready-wait", type=float, default=240)
    ap.add_argument("--arrive-wait", type=float, default=180)
    ap.add_argument("--rust-log", default="info")
    ap.add_argument("--churn", type=int, default=150, help="seat_churn: throwaway claimed nodes the seat meets first")
    ap.add_argument("--churn-wave", type=int, default=6, help="seat_churn: throwaway nodes alive at once")
    ap.add_argument("--settle", type=int, default=120,
                    help="seat_peer_memory: seconds after the last throwaway node is gone before the seat's heap is read")
    ap.add_argument("--peer-heap-kb", type=float, default=64.0,
                    help="seat_peer_memory: budget for heap the seat still holds per peer that has gone (KiB)")
    ap.add_argument("--seat-env", action="append", default=[], metavar="K=V",
                    help="an environment setting for the canonical(s) (repeatable)")
    ap.add_argument("--seat-idle-cpu", type=float, default=0.5,
                    help="seat_churn: the seat's CPU budget (cores) a minute after the pair left")
    ap.add_argument("--seat-ids-per-row", type=float, default=0.0,
                    help="seat_churn: budget for ids advertised per row served while the pair is up (0: report only)")
    ap.add_argument("--fold-python", default="", help="fold: a Python with the 0.6 ciris_server wheel")
    ap.add_argument("--agent-dir", default=os.environ.get("HARNESS_AGENT_DIR", ""),
                    help="fold: a CIRISAgent checkout; its BrainAdapter is the fold's adapter")
    ap.add_argument("--no-call", action="store_true", help="roll: check chat only after each replacement")
    args = ap.parse_args(argv)
    sc.INCLUDE_KNOWN_RED = args.include_known_red

    if args.verb == "topologies":
        print(json.dumps(topo.BUILTIN, indent=1))
        return 0
    work = args.work or Path(os.environ.get("TMPDIR", "/tmp")) / f"ciris06-harness-{args.verb}"
    if args.verb == "down":
        print(json.dumps({"stopped": Mesh.down(work)}))
        return 0
    if args.binary is None:
        ap.error(f"--binary is required for {args.verb}")
    if args.verb == "roll" and args.roll_to is None:
        ap.error("roll needs --roll-to NEW")

    default_topo, stages = sc.SCENARIOS.get(args.verb, ("pair", []))
    try:
        t = topo.load(args.topology or default_topo)
    except topo.Unrealizable as e:
        print(json.dumps({"verdict": "UNREALIZABLE", "error": str(e)}))
        return 2

    fold_py = ""
    if any(n.get("fold") for n in t["nodes"]):
        fold_py, why = _fold_python(args)
        if not fold_py:
            result = {"verdict": "SKIPPED", "why": why}
            print("═══ VERDICT", json.dumps(result, indent=1))
            return 0
    if args.agent_dir:
        os.environ["HARNESS_AGENT_DIR"] = args.agent_dir

    # A home that starts without an AI may be given one by a stage (home_gains_ai), so the option counts there too.
    mesh = Mesh(args.binary, work, keep=args.keep, rust_log=args.rust_log, fold_python=fold_py or args.fold_python,
                mint_key_ids=args.mint_key_ids)
    code = 0
    with mesh:
        try:
            if args.verb == "roll":
                from ciris_harness.server.roll import roll
                result = roll(mesh, args, t)
            else:
                result = sc.run_stages(mesh, args, t, stages)
        except MeshError as e:
            result = {"verdict": "BROKEN", "error": str(e)[:2000]}
        except Exception:  # noqa: BLE001
            result = {"verdict": "CRASH", "error": traceback.format_exc()[-2000:]}
        code = {"PASS": 0, "SKIPPED": 0, "FAIL": 1, "BROKEN": 2}.get(result.get("verdict"), 3)
        summary = {k: v for k, v in result.items() if k not in ("steps", "values")}
        print("═══ VERDICT", json.dumps(summary, indent=1, default=str))
        report = {"verb": args.verb, "topology": t, "binary": str(mesh.binary),
                  "roll_to": str(args.roll_to) if args.roll_to else None,
                  "include_known_red": args.include_known_red, **result, "nodes": mesh.state()}
        (mesh.work / "report.json").write_text(json.dumps(report, indent=1, default=str), encoding="utf-8")
        print(f"report: {mesh.work / 'report.json'}")
        if args.keep:
            print(f"nodes left running — `ciris-harness server down --work {mesh.work}` stops them")
            mesh.write_tokens()
            print(json.dumps(mesh.state(), indent=1))
    return code


if __name__ == "__main__":
    sys.exit(main())
