"""A consumer of the call matrix with no client and no node: it reads the spec file and writes a results file.

What it does comes from $FAKE_CONSUMER (JSON), so a test plants one defect at a time:

    report      {cell: "ran" | "failed" | any other word}; default: every cell asked for, and `setup`, "ran"
    failure     {cell: why it failed}
    setup       the setup row's name, reported first when given
    again       the again row's name, reported last when given and the spec asks for a call per cell
    omit        [cells left out of the results]
    extra       [results appended as they are]
    no_results  write no results file
    bad_results write a results file that is not JSON
    sleep       seconds to sleep before writing anything
    exit        the exit code
    say_token   print the first session, as a careless consumer would
    seen        a path: what this process saw of the spec file is written there (its mode, its content's keys)
"""

from __future__ import annotations

import json
import os
import stat
import sys
import time


def main() -> int:
    do = json.loads(os.environ.get("FAKE_CONSUMER") or "{}")
    path = os.environ[do.get("spec_env", "CIRIS_CALL_MATRIX")]
    spec = json.loads(open(path, encoding="utf-8").read())
    if do.get("seen"):
        with open(do["seen"], "w", encoding="utf-8") as f:
            json.dump({"mode": stat.S_IMODE(os.stat(path).st_mode), "spec": {**spec, "a": {**spec["a"], "token": "?"},
                                                                             "b": {**spec["b"], "token": "?"}},
                       "has_tokens": bool(spec["a"]["token"] and spec["b"]["token"]), "cwd": os.getcwd(),
                       # the files beside the results file, as they are WHILE the command runs
                       "modes": {name: stat.S_IMODE(os.stat(os.path.join(os.path.dirname(spec["results"]), name)).st_mode)
                                 for name in sorted(os.listdir(os.path.dirname(spec["results"])))
                                 if os.path.isfile(os.path.join(os.path.dirname(spec["results"]), name))}}, f)
    if do.get("say_token"):
        print(f"joining with Authorization: Bearer {spec['a']['token']} and again {spec['a']['token']}")
    time.sleep(float(do.get("sleep", 0)))
    if do.get("no_results"):
        return int(do.get("exit", 0))
    if do.get("bad_results"):
        open(spec["results"], "w", encoding="utf-8").write("{not json")
        return int(do.get("exit", 0))
    names = ([do["setup"]] if do.get("setup") else []) + list(spec["cells"])
    if do.get("again") and spec["call_per_cell"]:
        names.append(do["again"])
    cells = []
    for name in names:
        if name in do.get("omit", []):
            continue
        status = do.get("report", {}).get(name, "ran")
        cell = {"name": name, "status": status, "seconds": 1.5,
                "measured": {"frames": 30, "call_per_cell": spec["call_per_cell"]}}
        if status == "failed":
            cell["failure"] = do.get("failure", {}).get(name, "it did not see what it names")
        cells.append(cell)
    cells += do.get("extra", [])
    with open(spec["results"], "w", encoding="utf-8") as f:
        json.dump({"cells": cells}, f)
    return int(do.get("exit", 0))


if __name__ == "__main__":
    sys.exit(main())
