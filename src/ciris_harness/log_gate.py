"""The log gate (H6): after a mesh, a roll or a platform leg, the logs the consumer names are read for lines it
denies, less the lines it allows. One gate for every place a node runs, so a suite no longer carries its own.

The manifest's `log_gate` member names the file; a run spec's `log_gate:` replaces it for that run (a mapping of
the same members, or a path to such a file, relative to the consumer's checkout). JSON or YAML:

    harness_log_gate: 1
    says: "no new ERROR or CRITICAL line, outside the incidents QA drives on purpose"   # and `$comment`: free text
    mesh: ["{work}/nodes/*/*.log"]                   # read after the mesh job's suites or topology
    roll: ["{roll}/to.log"]                          # read after a roll
    legs: ["{incidents_log}"]                        # read on every platform leg, before its teardown
    deny: ['\\bERROR\\b', '\\bCRITICAL\\b']          # regular expressions (Python `re`), case-sensitive
    allow: ['MOCK LLM', 'GRACEFUL SHUTDOWN']         # a line one of these matches is never a deny line
    flood: {match: WARNING, threshold: 50, split: " - "}   # the same line, over and over: see THE FLOOD RULE
    max_lines: 20                                     # deny lines kept in the record (default 20, at most 200)
    line_width: 300                                   # characters kept of each (default 300, at most 2000)

THE PLACES. `mesh`, `roll` and `legs` each list paths or globs; a place with no list has no gate there. `{name}`
slots are filled from the place: in the mesh `{work}` (the job's work directory; a suite's own is
`{work}/suites/<name>`), `{target}` and `{seed}`; in a roll also `{roll}` (the roll's directory: `from.log`,
`to.log`) and `{home}`; on a leg every slot a leg suite has (`{work}`, `{evidence}`, `{platform}`, `{kind}`, and
whatever the host put in `leg.vars`, such as `{incidents_log}`).

THE BASELINE. On a leg, each log that already exists when the mesh clock starts (before the host's `node`) is
measured, and only what is written after that is read: a desktop home's old incidents are not this run's. A log
that is shorter at the end than at the baseline was replaced, and is read whole. The mesh's and a roll's logs are
under a new work directory, so they are read whole.

The engine's own lines in a suite's or a roll's log (`=== harness: run <argv>`) are not read: they echo the
command, which may hold a pattern.

THE FLOOD RULE (`flood:`, optional; CIRISAgent's incidents gate has it). Among the lines no `allow` pattern matches and
no `deny` pattern matches, those `match` matches are reduced to a signature and counted across the place's logs; a
signature seen `threshold` times or more (default 50, at least 2) is `fail`, "flood (Nx): <signature>". The
signature: with `normalize: default` (or `none`), an id like a UUID becomes `<id>`, a run of 12 or more hex digits
`<hex>`, and every number `<n>`; with `split`, only what follows the last of the first `split_max` (default 3)
separators is kept (the agent's `split(" - ", 3)[-1]`); it is cut to 160 characters. It reads from the same
baseline as the deny scan, and a log it cannot read is `error`, as for deny. Why: 352 identical warnings and no
ERROR line, which a gate that only denies lines passes.

THE VERDICT. A deny line is `fail`: the record names the file, the line number and the line, redacted (run_record
scrub_text: the run's secrets by value, any bearer by pattern) and cut to `line_width`; at most `max_lines` are
kept, and the record says how many more there were. A log the gate was told to read that is not there (a path that
does not exist, a glob that matches nothing, a slot this place has no value for, a file that cannot be read) is
`error`: the gate could not certify the run, which is neither a pass nor a fail. Both together are `error`, with
the deny lines still listed.

REFUSED AT RESOLVE, by name: an unknown member, a pattern that does not compile, an empty `deny` list (a gate that
denies nothing passes everything), and a gate that names no log in any place (a gate that reads nothing must not
pass).
"""

from __future__ import annotations

import glob as globmod
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from ciris_harness import run_record as rr

GATE_VERSION = 1
PLACES = ("mesh", "roll", "legs")
GATE_KEYS = {"harness_log_gate", "says", "$comment", "deny", "allow", "max_lines", "line_width", "flood", *PLACES}
FLOOD_KEYS = {"match", "threshold", "normalize", "split", "split_max"}
FLOOD_THRESHOLD = 50
SIGNATURE_WIDTH = 160
#: The default normalization of a flood line, in order (CIRISAgent tools/qa_runner/runner.py, the WARNING flood).
NORMALIZE = ((re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F-]{8,}"), "<id>"), (re.compile(r"\b[0-9a-fA-F]{12,}\b"), "<hex>"),
             (re.compile(r"\d+"), "<n>"))
MAX_LINES, MAX_LINES_CEILING = 20, 200
LINE_WIDTH, LINE_WIDTH_CEILING = 300, 2000
NAME = "log gate"
#: The engine's own lines in a suite's or a roll's log (`=== harness: run <argv>`): never the product's, and the
#: argv they echo may hold a pattern, so the gate does not read them.
ENGINE_LINE = "=== harness: "


class LogGateError(ValueError):
    """The log gate declaration cannot be used; the message names the member and the file."""


def compile_patterns(patterns, what: str, flags: int = 0) -> list:
    """Each pattern compiled, or a LogGateError naming the one that does not compile (roll's `deny` uses this too)."""
    if not isinstance(patterns, list) or not all(isinstance(x, str) and x for x in patterns):
        raise LogGateError(f"{what} is a list of patterns (regular expressions)")
    out = []
    for x in patterns:
        try:
            out.append(re.compile(x, flags))
        except re.error as e:
            raise LogGateError(f"{what}: {x!r} is not a pattern ({e})") from None
    return out


@dataclass
class Gate:
    deny: list
    allow: list = field(default_factory=list)
    places: dict = field(default_factory=dict)
    max_lines: int = MAX_LINES
    line_width: int = LINE_WIDTH
    says: str = ""
    source: str = ""
    #: the flood rule: {match, threshold, normalize, split, split_max}, or None
    flood: Optional[dict] = None

    def __post_init__(self) -> None:
        self._deny = compile_patterns(self.deny, f"{self.source}: deny")
        self._allow = compile_patterns(self.allow, f"{self.source}: allow") if self.allow else []
        self._flood = compile_patterns([self.flood["match"]], f"{self.source}: flood.match")[0] if self.flood else None

    def allowed(self, line: str) -> bool:
        return line.startswith(ENGINE_LINE) or any(rx.search(line) for rx in self._allow)

    def floods(self, line: str) -> Optional[str]:
        """The line's flood signature, when it is a flood line (and not allowed, and not a deny line); else None."""
        if self._flood is None or self.allowed(line) or any(rx.search(line) for rx in self._deny):
            return None
        if not self._flood.search(line):
            return None
        sig = line
        if self.flood.get("normalize", "default") == "default":
            for rx, sub in NORMALIZE:
                sig = rx.sub(sub, sig)
        if self.flood.get("split"):
            sig = sig.split(self.flood["split"], int(self.flood.get("split_max", 3)))[-1]
        return sig.strip()[:SIGNATURE_WIDTH]

    def logs(self, place: str) -> list:
        return list(self.places.get(place) or [])

    def denies(self, line: str) -> bool:
        if line.startswith(ENGINE_LINE):
            return False
        return any(rx.search(line) for rx in self._deny) and not any(rx.search(line) for rx in self._allow)

    def as_dict(self) -> dict:
        return {"source": self.source, "says": self.says, "deny": self.deny, "allow": self.allow, "flood": self.flood,
                **{p: self.logs(p) for p in PLACES if self.logs(p)}}


def validate(doc, where: str = "log gate") -> Gate:
    if not isinstance(doc, dict):
        raise LogGateError(f"{where}: a mapping with deny, allow and the logs of {list(PLACES)}")
    if "harness_log_gate" in doc and (doc["harness_log_gate"] != GATE_VERSION
                                      or isinstance(doc["harness_log_gate"], bool)):
        raise LogGateError(f"{where}: `harness_log_gate` is {GATE_VERSION}, not {doc['harness_log_gate']!r}")
    bad = sorted(set(doc) - GATE_KEYS)
    if bad:
        raise LogGateError(f"{where}: unknown member(s) {bad}; a log gate has {sorted(GATE_KEYS)}")
    if not doc.get("deny"):
        raise LogGateError(f"{where}: `deny` is empty; a gate that denies nothing passes everything, so name the "
                           "lines it fails on, or declare no gate")
    places = {}
    for p in PLACES:
        v = doc.get(p)
        if v is None:
            continue
        if not isinstance(v, list) or not all(isinstance(x, str) and x.strip() for x in v):
            raise LogGateError(f"{where}: `{p}` is a list of log paths or globs, not {v!r}")
        if v:
            places[p] = list(v)
    if not places:
        raise LogGateError(f"{where}: no log is named in any of {list(PLACES)}; a gate that reads nothing must not "
                           "pass")
    nums = {}
    for k, default, ceiling in (("max_lines", MAX_LINES, MAX_LINES_CEILING),
                                ("line_width", LINE_WIDTH, LINE_WIDTH_CEILING)):
        v = doc.get(k, default)
        if isinstance(v, bool) or not isinstance(v, int) or not 1 <= v <= ceiling:
            raise LogGateError(f"{where}: `{k}` is a whole number from 1 to {ceiling}, not {v!r}")
        nums[k] = v
    flood = doc.get("flood")
    if flood is not None:
        if not isinstance(flood, dict):
            raise LogGateError(f"{where}: `flood` is a mapping of {sorted(FLOOD_KEYS)}")
        bad = sorted(set(flood) - FLOOD_KEYS)
        if bad:
            raise LogGateError(f"{where}: flood: unknown member(s) {bad}; a flood rule has {sorted(FLOOD_KEYS)}")
        if not isinstance(flood.get("match"), str) or not flood["match"]:
            raise LogGateError(f"{where}: flood.match is a pattern (the lines counted, e.g. WARNING)")
        th = flood.get("threshold", FLOOD_THRESHOLD)
        if isinstance(th, bool) or not isinstance(th, int) or th < 2:
            raise LogGateError(f"{where}: flood.threshold is a whole number of 2 or more, not {th!r}")
        if flood.get("normalize", "default") not in ("default", "none"):
            raise LogGateError(f"{where}: flood.normalize is `default` or `none`, not {flood.get('normalize')!r}")
        if "split" in flood and (not isinstance(flood["split"], str) or not flood["split"]):
            raise LogGateError(f"{where}: flood.split is the text before the message (e.g. ' - '), not "
                               f"{flood['split']!r}")
        sm = flood.get("split_max", 3)
        if isinstance(sm, bool) or not isinstance(sm, int) or sm < 1:
            raise LogGateError(f"{where}: flood.split_max is a whole number of 1 or more, not {sm!r}")
        flood = {"normalize": "default", **flood, "threshold": th}
    if "says" in doc and not isinstance(doc["says"], str):
        raise LogGateError(f"{where}: `says` is a sentence")
    try:
        return Gate(list(doc["deny"]), list(doc.get("allow") or []), places, says=str(doc.get("says") or ""),
                    source=where, flood=flood, **nums)
    except LogGateError as e:
        raise LogGateError(str(e)) from None


def load(path: Path) -> Gate:
    import yaml  # noqa: PLC0415  (a JSON file is YAML too)
    p = Path(path)
    try:
        doc = yaml.safe_load(p.read_text(encoding="utf-8"))
    except OSError as e:
        raise LogGateError(f"{p}: the log gate file cannot be read ({e})") from None
    except yaml.YAMLError as e:
        raise LogGateError(f"{p}: the log gate file is neither JSON nor YAML ({e})") from None
    return validate(doc, str(p))


def for_run(manifest_gate: Optional[Path], spec: Optional[dict], root: Path) -> Optional[Gate]:
    """The gate this run uses: the run spec's `log_gate` (a mapping, or a path in the checkout), else the
    manifest's file, else none."""
    v = (spec or {}).get("log_gate")
    if v is not None:
        if isinstance(v, dict):
            return validate(v, "run spec: log_gate")
        if isinstance(v, str) and v.strip():
            p = Path(root) / v
            if not p.is_file():
                raise LogGateError(f"run spec: log_gate names {v!r}, which is not a file in the checkout")
            return load(p)
        raise LogGateError(f"run spec: log_gate is a mapping or a path to a log gate file, not {v!r}")
    if manifest_gate is not None:
        return load(Path(manifest_gate))
    return None


# ── reading ───────────────────────────────────────────────────────────────────

def _paths(template: str, values: dict) -> tuple[list, Optional[str]]:
    """(files, why-not): the template's slots filled (suite.expand, unquoted), then the glob or the path."""
    from ciris_harness import suite as su  # noqa: PLC0415  (suite imports teardown; the gate is read late)
    try:
        path = su.expand(template, values, f"log gate {template!r}", quote=False)
    except su.UnavailableSlot as e:
        return [], f"{template}: {e.why}"
    except su.SuiteError as e:
        return [], str(e)
    if any(c in path for c in "*?["):
        hits = sorted(p for p in globmod.glob(path) if Path(p).is_file())
        return hits, None if hits else f"{path}: the glob matches no file"
    return ([path], None) if Path(path).is_file() else ([], f"{path}: no such log")


def baseline(gate: Optional[Gate], place: str, values: dict) -> dict:
    """path -> size, for each named log that exists now. A slot with no value yet is skipped: that log is read
    whole at the end."""
    out: dict = {}
    for t in (gate.logs(place) if gate else []):
        files, _ = _paths(t, values)
        for f in files:
            try:
                out[f] = Path(f).stat().st_size
            except OSError:
                pass
    return out


def scan(gate: Optional[Gate], place: str, values: dict, base: Optional[dict] = None, secrets=()) -> Optional[dict]:
    """The gate's row for this place ({name, verdict, detail, files, lines, more}), or None when the gate names no
    log here. Each stored line is redacted and cut."""
    if gate is None or not gate.logs(place):
        return None
    base = base or {}
    files, missing, lines, total = [], [], [], 0
    sigs: dict = {}
    for t in gate.logs(place):
        paths, why = _paths(t, values)
        if why:
            missing.append(why)
        for f in paths:
            start = base.get(f, 0)
            row = {"path": f, "from_byte": start, "lines_read": 0, "deny": 0}
            try:
                size = Path(f).stat().st_size
                if size < start:
                    row.update(from_byte=0, note="shorter than at the baseline (replaced); read whole")
                    start = 0
                with open(f, "rb") as fh:
                    first = fh.read(start).count(b"\n") if start else 0     # line numbers count from the top
                    data = fh.read()
            except OSError as e:
                missing.append(f"{f}: cannot be read ({e})")
                row["error"] = str(e)
                files.append(row)
                continue
            for i, raw in enumerate(data.decode("utf-8", errors="replace").splitlines(), start=first + 1):
                row["lines_read"] += 1
                if gate.denies(raw):
                    row["deny"] += 1
                    total += 1
                    if len(lines) < gate.max_lines:
                        lines.append({"file": f, "line": i,
                                      "text": rr.scrub_text(raw.rstrip(), secrets)[:gate.line_width]})
                    continue
                sig = gate.floods(raw)
                if sig is not None:
                    sigs[sig] = sigs.get(sig, 0) + 1
            files.append(row)
    more = total - len(lines)
    th = (gate.flood or {}).get("threshold", FLOOD_THRESHOLD)
    floods = [{"signature": rr.scrub_text(k, secrets), "count": n}
              for k, n in sorted(sigs.items(), key=lambda kv: -kv[1]) if n >= th]
    flood_text = "; ".join(f"flood ({x['count']}x): {x['signature']}" for x in floods[:3])
    if missing:
        verdict = "error"
        detail = "CANNOT CERTIFY: " + "; ".join(missing)
        if total:
            detail += f"; and {total} deny line(s)"
        if floods:
            detail += f"; and {len(floods)} flood(s)"
    elif total or floods:
        verdict = "fail"
        parts = []
        if total:
            parts.append(f"{total} deny line(s): " + "; ".join(
                f"{Path(x['file']).name}:{x['line']}: {x['text'][:160]}" for x in lines[:3])
                + (f"; and {total - 3} more" if total > 3 else ""))
        if floods:
            parts.append(flood_text + (f"; and {len(floods) - 3} more flood(s)" if len(floods) > 3 else ""))
        detail = "; ".join(parts)
    else:
        verdict = "pass"
        detail = f"{sum(r['lines_read'] for r in files)} line(s) read in {len(files)} log(s), none denied"
    return {"name": NAME, "verdict": verdict, "detail": detail, "seconds": 0, "place": place,
            "source": gate.source, "files": files, "lines": lines, "more": more, "missing": missing,
            "floods": floods}
