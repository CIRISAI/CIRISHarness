"""A consumer's joint check, for the tests: one punched link on each node's side, read from the node logs the node
chunks left under the records directory. Writes a `format: json` report."""
import json
import pathlib
import sys

records, out = pathlib.Path(sys.argv[1]), sys.argv[2]
logs = [p.read_text(encoding="utf-8") for p in records.rglob("node.log")]
ok = len(logs) == 2 and all("direct link ESTABLISHED" in t for t in logs)
json.dump({"tests": [{"name": "one link each side", "status": "pass" if ok else "fail"}]}, open(out, "w"))
