"""Where the card runner finds what it runs: one configuration object, and no implicit repo root.

    cfg = HarnessConfig.resolve()                         # the manifest found from the working directory up
    cfg = HarnessConfig.resolve(manifest="ciris-harness.json", cards="FSD/CSD")   # an argument beats the manifest

A consuming repository commits `ciris-harness.json` at its root (CIRISClient's is the worked example). Every member is
resolved, in order, from: an explicit argument, the manifest, then the environment (`CIRIS_HARNESS_<MEMBER>`, upper
case). Paths in the manifest are relative to the manifest's directory; paths from an argument or the environment
are relative to the working directory. The manifest is found from `manifest=`, else `$CIRIS_HARNESS_MANIFEST`, else
the first `ciris-harness.json` in the working directory or one of its parents (as git finds `.git`); nothing is ever
derived from where this file sits.

The manifest is validated strictly: an unknown member, a member of the wrong type, or a path that does not exist
fails loudly by name, because a misspelt key that is silently ignored is a run against the wrong cards.

TWO VERSIONS. `"harness": 1` is read exactly as before: `host`, `cards`, `registry` and `card_model` are required,
and only the version-1 members are known. `"harness": 2` requires only `host`: the card members are needed only by
a command that plans cards (`need_cards()`, which names every one missing), so a consumer with no cards (the
server's suites, edge, RATCHET) loads a configuration without vendoring the client's. Version 2 adds the flat path
members in `V2_MEMBERS`; naming one in a version-1 manifest fails by name and says to bump the version. One of
them are not paths: `build` maps a component to how the consumer builds it (builds_of, BUILD_KEYS; build.py), and
`pins` maps the server or the client to the file and regex its `pin` is read from (pins_of; resolve.host_pins).
`call_matrix` is the consumer's own clients in one call: the command, where it runs, and its cells
(call_matrix_of, CALL_MATRIX_KEYS; call_matrix.py).

THE CARD BUNDLE. `cards_bundle` (version 2) names another repository's release that publishes the card members
(cards_bundle.py): resolve fetches it (or takes it from the runner's cache), verifies every file, and sets the members
the bundle provides to paths inside it, with origin `cards_bundle`. A member given both locally (argument, manifest or
environment) and by the bundle is refused by name; a bundle that cannot be fetched is a BundleError, never a fall back.

THE ENGINE. `ENGINE_MODULES` below is the `ciris_harness` package, module for module. The layering tests
(the package's tests/test_layering.py, and CIRISClient's testing/test_harness_layering.py) hold each of them to
imports of the standard library, PyYAML and each other, and the package to exactly this list.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

#: The engine: these modules are the `ciris_harness` package, and nothing else is.
ENGINE_MODULES = (
    "harness_config",     # this file: the configuration, the manifest, the engine list
    "harness_ports",      # the protocols the engine drives through, and the registry hosts plug into
    "csd_engine",         # the card loader and the state explorer, the only door to check_csd5
    "card_plan",          # the planner over the explorer
    "card_drive",         # the driver of one device
    "card_dial",          # dials: several devices
    "card_coordinator",   # one coordinator, executors, rendezvous
    "card_reach",         # reachability providers
    "case_proxy",         # fault injection in front of a node
    "api_device",         # a device that is a bare HTTP API, not an app
    "run_record",         # the seeded, replayable run record
    "first_run",          # the CLI, and the five-platform entry `establish`
    "components",         # components to exact identities (server, agent, client, edge), for the record
    "run_spec",           # the versioned run spec: a dial, extended (display names, stills)
    "capped",             # the cap: mesh time clamped to 60 (330 for a no-node suite run), the mesh clock and watchdog, identity TTL, job timeout
    "resolve",            # the reusable workflow's `resolve` job
    "mesh",               # the bodies of the `gate`, `mesh` and `platform` jobs, each writing a record
    "teardown",           # the `if: always()` teardown: sign out, stop process groups, delete homes
    "verdict",            # the `verdict` job: merge records into one of the four statuses
    "stills",             # stills at named moments, through the Screen seam, with a manifest beside the record
    "capture",            # what `capture` asks for, which device a leg is, the leg's stills row
    "ab",                 # A/B: two client arms of one spec, the comparison record and the side-by-side page
    "scene",              # mode scene: beats cut from the cards' plan, pace, content, media, display names
    "crossrun",           # a scene across runners: legs as coordinator and workers, the mailbox, the barrier
    "artifact_mailbox",   # the mailbox of a run across runners, in the run's own artifacts (no token a person makes)
    "crossdial",          # a dial across runners: apps on legs, nodes on chunks of their own, values, NAT facts
    "joint",              # a joint check: one consumer command over every place's evidence, in the verdict job
    "platform_leg",       # the platform port: one app up on one runner, in the engine's order and limits (H11)
    "fetch_retry",        # retry-on-fetch: a build retried only when it failed to fetch (packaging/gradle_retry.sh)
    "suite",              # the suite port: a consumer's command run against the pinned components, its report ingested
    "install",            # the resolved components installed on a runner (venvs), checked against the decision
    "native",             # the native provider: ciris-server nodes on loopback from a topology; ports; the schedule
    "roll",               # mode roll: the long jump (a from-version's home booted by the to-version)
    "peer_churn",         # the seat_peer_memory case: throwaway peers against one seat, its heap read (CIRISEdge#1117)
    "build",              # the `build` job: the consumer's own build of a component, checked, hashed and handed on
    "log_gate",           # the log gate (H6): named logs read for deny lines after a mesh, a roll or a leg
    "with_ai",            # the with-AI first run's model: its provider's named secret, present and taken, or why not
    "fixture",            # a roll's home from a URL fixture, and a run's home packed as a fixture
    "roll_leg",           # mode roll on a platform leg: the host runs the from-version, the consumer's upgrade replaces it
    "cards_bundle",       # the card inputs fetched from another repository's release, verified, cached
    "lanes",              # lanes (H13): a no-node suite run over several runners, the deal of its cases, completeness
    "cycles",             # cycles: an app sent to the background and brought back, judged resumed and not restarted
    "facts",              # a device's own facts, from the host, as answers under every explicit one; where each came from
    "journey",            # journeys: a task across cards from an owned app, the shell's presses, a seed, the counts
    "call_matrix",        # the call matrix: two scratch nodes, a keyed room, and the consumer's own clients in one call
    "scroll_reach",       # scroll reach: every screen a run visits, scrolled to its ends; a tagged element out of reach fails
    "smart_home",         # a simulated home (Home Assistant in a container) an AI assistant is asked to change, and the check
)
#: The package the engine modules live in.
ENGINE_PACKAGE = "ciris_harness"

MANIFEST_NAME = "ciris-harness.json"
#: The manifest versions this engine reads; the last is the current one.
MANIFEST_VERSIONS = (1, 2)
MANIFEST_VERSION = MANIFEST_VERSIONS[-1]
ENV_PREFIX = "CIRIS_HARNESS_"

#: member -> kind. `file`/`dir` members must be one; `path` must exist as either; `module` is a dotted import name;
#: `str` is free text.
MEMBERS: dict[str, str] = {
    "host": "str",                # a name for the host repository, written into every run record
    "cards": "dir",               # the card directory (one CSD-NNN-*.md per screen)
    "registry": "file",           # ui_primitives.json, vendored from CIRISConstitution
    "card_model": "file",         # the module that holds the card loader and the explorer (check_csd5.py)
    "overlays": "dir",            # case overlays
    "destinations": "overlays",   # the destinations overlay: a file, a directory of them, or a list (named ends,
                                  # journeys, and their post-conditions; card_plan.load_overlay)
    "cases": "file",              # the generated cases (check_csd5.py --cases)
    "dials": "dir",               # dial files
    "source_root": "dir",         # the source tree the tag scan reads
    "adapters": "module",         # the host's adapters: imported by name, registers against harness_ports
    # version 2
    "runs": "dir",                # run specs (`harness_run: 1`), found by name by the workflow's `spec` input
    "topologies": "path",         # the consumer's topologies (a file, or a directory of them)
    "bindings": "file",           # routes for api devices (api_device), per instance
    "known_red": "file",          # steps or scenarios marked known red
    "log_gate": "file",           # the log gate's expected incidents and deny patterns
    "baselines": "path",          # the gate's baselines
    "strings": "file",            # the English strings the card model reads `reason:` keys from
    "namespaces": "file",         # CIRISConstitution's namespace registry
    "transitions": "file",        # CIRISConstitution's transitions.json
    "formal": "dir",              # generated TLA+ modules
    "csd4_catalog": "dir",        # the CSD/4 topology catalogue
    "csd4_requirements": "file",  # the CSD/4 requirements
    "platform_legs": "file",      # the platform legs: per platform, the build command and limits (platform_leg.py)
    "build": "builds",            # component -> how the consumer builds it ({cmd, output, ...}; see BUILD_KEYS)
    "cards_bundle": "bundle",     # the card members from another repository's release ({repo, version, pin_from})
    "pins": "pins",               # component -> "<path>:<regex>": its `pin` read from a file, never from the adapters
    "call_matrix": "matrix",      # the consumer's clients in one call: {cmd, cwd, spec_env, cells, ...} (call_matrix.py)
}
#: Members a manifest of each version knows.
V1_MEMBERS = ("host", "cards", "registry", "card_model", "overlays", "destinations", "cases", "dials", "source_root",
              "adapters")
V2_MEMBERS = tuple(m for m in MEMBERS if m not in V1_MEMBERS)
#: Members required by each version (version 2: the card members only when a command plans cards).
REQUIRED = {1: ("host", "cards", "registry", "card_model"), 2: ("host",)}
#: What a command that plans cards needs.
CARD_MEMBERS = ("cards", "registry", "card_model")
#: Members of the manifest that are not configuration.
META = {"harness", "$comment"}


class HarnessError(ValueError):
    """The configuration is incomplete or wrong; the message names the member and where it came from."""


@dataclass(frozen=True)
class HarnessConfig:
    host: str
    cards: Path | None = None
    registry: Path | None = None
    card_model: Path | None = None
    overlays: Path | None = None
    #: a file or a directory, or a tuple of them (several files: card_plan.overlay_files)
    destinations: Path | tuple | None = None
    cases: Path | None = None
    dials: Path | None = None
    source_root: Path | None = None
    adapters: str | None = None
    runs: Path | None = None
    topologies: Path | None = None
    bindings: Path | None = None
    known_red: Path | None = None
    log_gate: Path | None = None
    baselines: Path | None = None
    strings: Path | None = None
    namespaces: Path | None = None
    transitions: Path | None = None
    formal: Path | None = None
    csd4_catalog: Path | None = None
    csd4_requirements: Path | None = None
    platform_legs: Path | None = None
    build: dict | None = field(default=None, hash=False)   # component -> its build (builds_of)
    #: the card bundle taken (cards_bundle.py): repo, version, commit, the zip's sha256, ... ; None without one
    cards_bundle: dict | None = field(default=None, hash=False)
    #: component -> {"from": "<path>:<regex>", "path": Path, "regex": str} (pins_of); None without one
    pins: dict | None = field(default=None, hash=False)
    #: the consumer's call matrix (call_matrix_of): cmd, cwd, root, spec_env, title, setup, cells, not_run; or None
    call_matrix: dict | None = field(default=None, hash=False)
    manifest: Path | None = None
    #: the manifest version the configuration was read as (the current one when there is no manifest)
    version: int = MANIFEST_VERSION
    #: member -> "argument" | "manifest" | "environment" | "cards_bundle": where each value came from, for the record
    origin: dict = field(default_factory=dict, compare=False, hash=False)

    # ── resolving ────────────────────────────────────────────────────────────

    @classmethod
    def resolve(cls, manifest: str | Path | None = None, env: dict | None = None, cwd: str | Path | None = None,
                search: bool = True, fetcher=None, client: str | None = None, bundle: bool = True,
                **given) -> "HarnessConfig":
        """Arguments first, then the manifest, then the environment. `search=False`: no manifest unless named.
        With `cards_bundle`, the members the bundle provides are its paths, and giving one of them too is refused;
        `fetcher(url, limit) -> bytes` replaces the HTTPS fetch (cards_bundle.py). `client` is the run's client spec
        (None: the one the environment passes a job); a `preview-<tag>` client takes that release's bundle.
        `bundle=False` leaves the card bundle untaken (and its members unset): for reading another member, such as
        `runs`, before the run's client is known."""
        env = dict(os.environ if env is None else env)
        cwd = Path(cwd) if cwd is not None else Path.cwd()
        unknown = set(given) - set(MEMBERS)
        if unknown:
            raise HarnessError(f"unknown harness argument(s) {sorted(unknown)}; the members are {sorted(MEMBERS)}")
        mpath = cls._find_manifest(manifest, env, cwd, search)
        doc = load_manifest(mpath) if mpath is not None else {}
        version = doc.get("harness", MANIFEST_VERSION)
        values: dict = {}
        origin: dict = {}
        for name, kind in MEMBERS.items():
            required = name in REQUIRED[version]
            if given.get(name) is not None:
                values[name], origin[name] = _value(name, kind, given[name], cwd, "argument"), "argument"
            elif name in doc:
                values[name], origin[name] = _value(name, kind, doc[name], mpath.parent, f"manifest {mpath}"), "manifest"
            elif env.get(ENV_PREFIX + name.upper()):
                values[name] = _value(name, kind, env[ENV_PREFIX + name.upper()], cwd, f"${ENV_PREFIX}{name.upper()}")
                origin[name] = "environment"
            elif required:
                where = f"the manifest {mpath}" if mpath is not None else f"any manifest (no {MANIFEST_NAME} from {cwd} up)"
                raise HarnessError(f"harness member `{name}` is not given: no argument, not in {where}, "
                                   f"and ${ENV_PREFIX}{name.upper()} is unset")
        if not bundle:
            values.pop("cards_bundle", None)
        if values.get("cards_bundle") is not None:
            from ciris_harness import cards_bundle as cb  # noqa: PLC0415 - it imports this module
            base = mpath.parent if origin["cards_bundle"] == "manifest" else cwd
            found, values["cards_bundle"] = cb.take(values["cards_bundle"], base, env, fetcher, client)
            twice = sorted(m for m in found if m in origin)
            if twice:
                said = ", ".join(f"`{m}` ({origin[m]})" for m in twice)
                raise HarnessError(f"harness member(s) {said} are given here and by the card bundle for client "
                                   f"{values['cards_bundle']['version']} ({values['cards_bundle']['repo']}); a "
                                   "member comes from one place: drop the local one")
            for m, p in found.items():
                values[m], origin[m] = p, "cards_bundle"
        return cls(manifest=mpath, origin=origin, version=version, **values)

    @staticmethod
    def _find_manifest(manifest, env: dict, cwd: Path, search: bool) -> Path | None:
        if manifest is not None:
            p = Path(manifest)
            p = p if p.is_absolute() else cwd / p
            if not p.is_file():
                raise HarnessError(f"the harness manifest {p} does not exist")
            return p.resolve()
        if env.get(ENV_PREFIX + "MANIFEST"):
            p = Path(env[ENV_PREFIX + "MANIFEST"])
            p = p if p.is_absolute() else cwd / p
            if not p.is_file():
                raise HarnessError(f"${ENV_PREFIX}MANIFEST names {p}, which does not exist")
            return p.resolve()
        if not search:
            return None
        for d in (cwd.resolve(), *cwd.resolve().parents):
            if (d / MANIFEST_NAME).is_file():
                return d / MANIFEST_NAME
        return None

    # ── what the runner asks of it ───────────────────────────────────────────

    def need(self, name: str) -> Path:
        """An optional path member the caller cannot do without; a HarnessError naming it when it is not set."""
        v = getattr(self, name)
        if v is None:
            raise HarnessError(f"this run needs the harness member `{name}`, and the configuration does not set it "
                               f"(manifest {self.manifest or 'none'})")
        return v

    def need_cards(self) -> None:
        """A command that plans cards needs the card members; a HarnessError naming every one that is not set."""
        missing = [m for m in CARD_MEMBERS if getattr(self, m) is None]
        if missing:
            want = ", ".join(f"`{m}`" for m in CARD_MEMBERS)
            unset = ", ".join(f"`{m}`" for m in missing)
            raise HarnessError(f"this command plans cards and needs the harness members {want}; the configuration "
                               f"does not set {unset} (manifest {self.manifest or 'none'}, harness {self.version})")

    def card_files(self, card_id: str) -> list[Path]:
        self.need_cards()
        return sorted(self.cards.glob(f"{card_id}-*.md"))

    def as_dict(self) -> dict:
        """The configuration in effect, as the run record writes it (paths relative to the manifest's directory)."""
        base = self.manifest.parent if self.manifest is not None else None

        def rel(p):
            if isinstance(p, tuple):
                return [rel(x) for x in p]
            if not isinstance(p, Path):
                return p
            inside = self.bundle_rel(p)
            if inside is not None:
                return inside
            if base is not None:
                try:
                    return p.resolve().relative_to(base.resolve()).as_posix()
                except ValueError:
                    pass
            return p.as_posix()
        # Version-1 members always (a record cut before version 2 compares like with like); later ones when set.
        out = {k: rel(getattr(self, k)) for k in MEMBERS if k in V1_MEMBERS or getattr(self, k) is not None}
        if self.pins is not None:
            out["pins"] = {n: v["from"] for n, v in self.pins.items()}
        if self.call_matrix is not None:
            out["call_matrix"] = {k: v for k, v in self.call_matrix.items() if k != "root"}
        out["manifest"] = self.manifest.as_posix() if self.manifest is not None else None
        out["harness"] = self.version
        out["origin"] = dict(self.origin)
        return out

    def bundle_rel(self, p) -> str | None:
        """`cards_bundle:<path in the bundle>` for a path inside the unpacked card bundle (the same on every runner,
        wherever its cache is), else None."""
        if not self.cards_bundle or not self.cards_bundle.get("root"):
            return None
        try:
            return "cards_bundle:" + Path(p).resolve().relative_to(Path(self.cards_bundle["root"]).resolve()).as_posix()
        except ValueError:
            return None

    def describe(self) -> str:
        """`git describe` of the tree the manifest sits in (the consumer's version a record names), or `unknown`."""
        where = self.manifest.parent if self.manifest is not None else Path.cwd()
        try:
            r = subprocess.run(["git", "describe", "--tags", "--always", "--dirty"], cwd=str(where),
                               capture_output=True, text=True, timeout=10, encoding="utf-8")
        except (OSError, subprocess.SubprocessError):
            return "unknown"
        return r.stdout.strip() or "unknown"


def load_manifest(path: Path) -> dict:
    """The manifest, validated: a JSON object, `harness` the version this engine reads, no member it does not know."""
    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise HarnessError(f"{path}: not JSON ({e})") from None
    if not isinstance(doc, dict):
        raise HarnessError(f"{path}: a harness manifest is a JSON object")
    v = doc.get("harness")
    if isinstance(v, bool) or v not in MANIFEST_VERSIONS:
        known = " or ".join(str(x) for x in MANIFEST_VERSIONS)
        raise HarnessError(f"{path}: `harness` is {known} (the manifest versions this engine reads), not {v!r}")
    unknown = set(doc) - set(MEMBERS) - META
    if unknown:
        raise HarnessError(f"{path}: unknown member(s) {sorted(unknown)}; a manifest has {sorted(set(MEMBERS) | META)}")
    later = sorted(set(doc) & set(V2_MEMBERS)) if v == 1 else []
    if later:
        raise HarnessError(f"{path}: member(s) {later} are manifest version 2 members, and this manifest says "
                           "`harness: 1`; make it `harness: 2`")
    return doc


# ─── the `build` member: the consumer's own build of a component ─────────────

#: The components a consumer may build itself: the ones a mesh job installs (install.INSTALLABLE).
BUILDABLE = ("server", "agent")
#: The keys of one build; `cmd` and `output` are required.
BUILD_KEYS = ("cmd", "output", "runs_on", "setup_action", "timeout_minutes", "kind")
#: What a build produces (`kind`): one executable that answers `--version` (the default, and the only kind before
#: wheels), or one wheel, named by a glob that must match exactly one `.whl` (build.py, install.py). A build of the
#: default kind is written without `kind`, as before.
BUILD_KINDS = ("executable", "wheel")
BUILD_KIND_DEFAULT = "executable"
#: The components whose build may be a wheel: the server is booted by the engine (native.py) from one executable.
WHEEL_BUILDABLE = ("agent",)
#: The ONE setup action the workflow can call: `uses:` takes no expression, so the path is fixed, as the platform
#: job's `.github/actions/harness-platform` is. It is resolved against the consumer's checkout.
SETUP_ACTION = "./.github/actions/harness-build-setup"
#: The engine's bound on one build command, and its default. The workflow's build step is a few minutes longer,
#: so the engine ends a hung build first and still writes its record.
BUILD_MAX_MINUTES = 90
BUILD_DEFAULT_MINUTES = 60
BUILD_RUNS_ON = "ubuntu-latest"
#: A build PER PLATFORM: `runs_on` may map a runner OS to a label, one build on each (a platform wheel, or a native
#: executable, runs only on a runner of the OS it was built on). The keys are the OSes of the runners the jobs run
#: on, not the leg names: an Android leg runs on a Linux runner and an iOS leg on a macOS one (PLATFORM_OS), so they
#: take the `linux` and `macos` builds. A `py*-none-any` wheel built once runs on every OS and needs no map.
BUILD_OSES = ("linux", "macos", "windows")
#: the runner OS each leg platform runs on (resolve.RUNS_ON's labels), and the mesh and suite jobs' (linux)
PLATFORM_OS = {"linux": "linux", "android": "linux", "windows": "windows", "macos": "macos", "ios": "macos"}
MESH_OS = "linux"
#: what platform.system() says on a runner of each OS (build.runner_os)
OS_SYSTEM = {"linux": "Linux", "macos": "Darwin", "windows": "Windows"}
RUNNER_LABEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
#: A build line is an argv (split like a shell would, run without one): these are a shell's, and refused by name.
SHELL_OPERATORS = ("|", "&", ";", "<", ">", "`", "$(", "\n")


def runs_on_of(runs_on, at: str):
    """`runs_on`, checked: one runner label (one build, as before), or a map {os: label} over BUILD_OSES (one build
    per OS a run's legs need). Every refusal names the key."""
    if isinstance(runs_on, str):
        if not RUNNER_LABEL_RE.match(runs_on):
            raise HarnessError(f"{at}: `runs_on` is one runner label, or a map of runner OS to label "
                               f"({', '.join(BUILD_OSES)}), not {runs_on!r}")
        return runs_on
    if not isinstance(runs_on, dict) or not runs_on:
        raise HarnessError(f"{at}: `runs_on` is one runner label, or a non-empty map of runner OS to label "
                           f"({', '.join(BUILD_OSES)}), not {runs_on!r}")
    for k, label in runs_on.items():
        if k not in BUILD_OSES:
            means = (f"; a {k} leg runs on a {PLATFORM_OS[k]} runner and takes the `{PLATFORM_OS[k]}` build"
                     if k in PLATFORM_OS else "")
            raise HarnessError(f"{at}: `runs_on` names {k!r}; its keys are the runner OSes "
                               f"{list(BUILD_OSES)}{means}")
        if not isinstance(label, str) or not RUNNER_LABEL_RE.match(label):
            raise HarnessError(f"{at}: `runs_on.{k}` is one runner label, not {label!r}")
    return {k: runs_on[k] for k in BUILD_OSES if k in runs_on}


def builds_of(raw, base: Path, where: str) -> dict:
    """The `build` member, validated, with its defaults filled: {component: {cmd, output, runs_on, setup_action,
    timeout_minutes}}. `runs_on` is a label, or a map {os: label} for a build per platform (runs_on_of). Every
    refusal names the component and the key."""
    if isinstance(raw, str):                       # from the environment: JSON
        try:
            raw = json.loads(raw)
        except ValueError as e:
            raise HarnessError(f"harness member `build` ({where}) is not JSON ({e})") from None
    if not isinstance(raw, dict) or not raw:
        raise HarnessError(f"harness member `build` ({where}) maps a component ({', '.join(BUILDABLE)}) to its "
                           f"build, not {raw!r}")
    out = {}
    for name, body in raw.items():
        at = f"harness member `build.{name}` ({where})"
        if name not in BUILDABLE:
            raise HarnessError(f"harness member `build` ({where}) names {name!r}; a consumer builds "
                               f"{' or '.join(BUILDABLE)} (a client is the platform job's build)")
        if not isinstance(body, dict):
            raise HarnessError(f"{at} is an object with {list(BUILD_KEYS)}, not {body!r}")
        unknown = sorted(set(body) - set(BUILD_KEYS))
        if unknown:
            raise HarnessError(f"{at}: unknown key(s) {unknown}; a build has {list(BUILD_KEYS)}")
        for k in ("cmd", "output"):
            if not isinstance(body.get(k), str) or not body[k].strip():
                raise HarnessError(f"{at}: `{k}` is required, a non-empty string, not {body.get(k)!r}")
        cmd = body["cmd"]
        bad = [op for op in SHELL_OPERATORS if op in cmd]
        if bad:
            raise HarnessError(f"{at}: `cmd` is one command line, run without a shell; it contains {bad}. Put a "
                               "pipeline or a sequence in a script in your repository and name the script")
        try:
            shlex.split(cmd)
        except ValueError as e:
            raise HarnessError(f"{at}: `cmd` does not split into words ({e})") from None
        kind = body.get("kind", BUILD_KIND_DEFAULT)
        if kind not in BUILD_KINDS:
            raise HarnessError(f"{at}: `kind` is one of {list(BUILD_KINDS)} (default {BUILD_KIND_DEFAULT}), not "
                               f"{kind!r}")
        o = Path(body["output"])
        if o.is_absolute() or ".." in o.parts:
            raise HarnessError(f"{at}: `output` is a path relative to the consumer's root, inside it, not "
                               f"{body['output']!r}")
        if kind == "wheel" and name not in WHEEL_BUILDABLE:
            raise HarnessError(f"{at}: `kind: wheel` is for {' or '.join(WHEEL_BUILDABLE)} (a wheel the leg's host "
                               f"installs); the {name} is booted by the harness itself, so its build is one "
                               "executable")
        if kind == "wheel" and not o.name.endswith(".whl"):
            raise HarnessError(f"{at}: a `kind: wheel` build's `output` is a glob ending in `.whl` (for example "
                               f"`dist/*.whl`) that matches the one wheel the build makes, not {body['output']!r}")
        runs_on = runs_on_of(body.get("runs_on", BUILD_RUNS_ON), at)
        setup = body.get("setup_action", "")
        if setup:
            if setup != SETUP_ACTION:
                raise HarnessError(f"{at}: `setup_action` is {SETUP_ACTION!r} (a workflow's `uses:` takes no "
                                   f"expression, so the harness calls that one path), not {setup!r}")
            if not any((base / setup / f).is_file() for f in ("action.yml", "action.yaml")):
                raise HarnessError(f"{at}: `setup_action` names {setup}, and {base / setup} has no action.yml")
        t = body.get("timeout_minutes", BUILD_DEFAULT_MINUTES)
        if isinstance(t, bool) or not isinstance(t, int) or not 1 <= t <= BUILD_MAX_MINUTES:
            raise HarnessError(f"{at}: `timeout_minutes` is a whole number from 1 to {BUILD_MAX_MINUTES} (the "
                               f"workflow's build step is bounded just above it), not {t!r}")
        out[name] = {"cmd": cmd, "output": o.as_posix(), "runs_on": runs_on, "setup_action": setup,
                     "timeout_minutes": t}
        if kind != BUILD_KIND_DEFAULT:
            out[name]["kind"] = kind
    return out


# ─── the `pins` member: what `pin` means, read from a file ───────────────────

#: The components whose `pin` is the consumer's to say (components.resolve_component reads pins for these).
PINNABLE = ("server", "client")
PIN_VERSION_RE = re.compile(r"^\d+\.\d+\.\d+$")


def pins_of(raw, base: Path, where: str) -> dict:
    """The `pins` member, validated: {component: {"from", "path", "regex"}}. `"<path>:<regex>"` names a file of the
    consumer's (relative to the manifest, inside it) and a regex with one group, the X.Y.Z version, matched line by
    line (as `cards_bundle.pin_from` is). resolve reads it and looks the release tag `vX.Y.Z` up, so a `pin` needs
    no import of the adapters module (resolve.host_pins)."""
    if isinstance(raw, str):                       # from the environment: JSON
        try:
            raw = json.loads(raw)
        except ValueError as e:
            raise HarnessError(f"harness member `pins` ({where}) is not JSON ({e})") from None
    if not isinstance(raw, dict) or not raw:
        raise HarnessError(f"harness member `pins` ({where}) maps a component ({', '.join(PINNABLE)}) to "
                           f"\"<path>:<regex>\", not {raw!r}")
    out = {}
    for name, val in raw.items():
        at = f"harness member `pins.{name}` ({where})"
        if name not in PINNABLE:
            raise HarnessError(f"harness member `pins` ({where}) names {name!r}; a consumer pins "
                               f"{' or '.join(PINNABLE)}")
        if not isinstance(val, str) or ":" not in val:
            raise HarnessError(f"{at} is \"<path>:<regex>\" (the file that names the version, and a regex with one "
                               f"group), not {val!r}")
        path, rx = val.split(":", 1)
        pp = Path(path)
        if not path or pp.is_absolute() or ".." in pp.parts:
            raise HarnessError(f"{at}: the path is relative to the manifest and inside it, not {path!r}")
        try:
            groups = re.compile(rx).groups
        except re.error as e:
            raise HarnessError(f"{at}: the regex {rx!r} does not compile ({e})") from None
        if groups != 1:
            raise HarnessError(f"{at}: the regex {rx!r} has {groups} groups; it has exactly one, the version")
        out[name] = {"from": val, "path": base / pp, "regex": rx}
    return out


def pinned_version(name: str, pin: dict) -> str:
    """The X.Y.Z a `pins` entry reads from its file; HarnessError naming the file when it names none, or two."""
    f = Path(pin["path"])
    if not f.is_file():
        raise HarnessError(f"pins.{name}: {f} is not a file (pins.{name} {pin['from']!r})")
    found = sorted({m.group(1) for m in re.finditer(pin["regex"], f.read_text(encoding="utf-8"), re.MULTILINE)})
    if not found:
        raise HarnessError(f"pins.{name}: no line of {f} matches {pin['regex']!r}")
    if len(found) > 1:
        raise HarnessError(f"pins.{name}: {pin['regex']!r} matches {found} in {f}; it names one version")
    if not PIN_VERSION_RE.match(found[0]):
        raise HarnessError(f"pins.{name}: {f} names {found[0]!r}, not X.Y.Z")
    return found[0]


# ─── the `call_matrix` member: the consumer's own clients in one call ────────

#: The keys of the member; `cmd` and `cells` are required.
CALL_MATRIX_KEYS = ("cmd", "cwd", "spec_env", "title", "setup", "again", "cells", "not_run", "requires_env")
#: The variable the consumer's command reads the spec file's path from, when the member names none.
CALL_MATRIX_SPEC_ENV = "CIRIS_CALL_MATRIX"
ENV_NAME_RE = re.compile(r"^[A-Z][A-Z0-9_]*$")
CELL_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_]*$")


def matrix_cmd(cmd, at: str) -> str:
    """One command line, checked as a build's is: an argv run without a shell. Every refusal names `at`."""
    if not isinstance(cmd, str) or not cmd.strip():
        raise HarnessError(f"{at}: `cmd` is required, a non-empty string, not {cmd!r}")
    bad = [op for op in SHELL_OPERATORS if op in cmd]
    if bad:
        raise HarnessError(f"{at}: `cmd` is one command line, run without a shell; it contains {bad}. Put a "
                           "pipeline or a sequence in a script in your repository and name the script")
    try:
        shlex.split(cmd)
    except ValueError as e:
        raise HarnessError(f"{at}: `cmd` does not split into words ({e})") from None
    return cmd


def matrix_spec_env(name, at: str) -> str:
    if not isinstance(name, str) or not ENV_NAME_RE.match(name):
        raise HarnessError(f"{at}: `spec_env` is an environment variable's name (A-Z, 0-9, _), not {name!r}")
    if name.startswith(ENV_PREFIX):
        raise HarnessError(f"{at}: `spec_env` is {name!r}; names that start with {ENV_PREFIX} are the manifest "
                           "members' own, so a command that reads the manifest would take the path for a member")
    return name


def matrix_requires_env(names, at: str) -> list:
    """The variables the consumer's command cannot do without (`ANDROID_HOME`), by name; their values are never read."""
    if not isinstance(names, list) or not all(isinstance(n, str) and ENV_NAME_RE.match(n) for n in names):
        raise HarnessError(f"{at}: `requires_env` is a list of environment variables' names (A-Z, 0-9, _), not {names!r}")
    twice = sorted({n for n in names if names.count(n) > 1})
    if twice:
        raise HarnessError(f"{at}: `requires_env` names {twice} twice")
    return list(names)


def _matrix_rows(raw, key: str, second: str, at: str) -> list:
    """`cells` ([{name, what}]) or `not_run` ([{name, why}]), checked: a list of objects, each name once."""
    if not isinstance(raw, list):
        raise HarnessError(f"{at}: `{key}` is a list of {{\"name\": ..., \"{second}\": ...}}, not {raw!r}")
    out, seen = [], set()
    for i, row in enumerate(raw):
        if not isinstance(row, dict) or set(row) != {"name", second}:
            raise HarnessError(f"{at}: `{key}[{i}]` is {{\"name\": ..., \"{second}\": ...}} and nothing else, not "
                               f"{row!r}")
        name, text = row["name"], row[second]
        if not isinstance(name, str) or not name.strip() or not isinstance(text, str) or not text.strip():
            raise HarnessError(f"{at}: `{key}[{i}]`: `name` and `{second}` are non-empty strings, not {row!r}")
        if key == "cells" and not CELL_NAME_RE.match(name):
            raise HarnessError(f"{at}: `cells[{i}].name` is lower case letters, digits and `_` (it is typed after "
                               f"--cells), not {name!r}")
        if name in seen:
            raise HarnessError(f"{at}: `{key}` names {name!r} twice")
        seen.add(name)
        out.append({"name": name, second: text})
    return out


def call_matrix_of(raw, base: Path, where: str) -> dict:
    """The `call_matrix` member, validated, with its defaults filled: {cmd, cwd, root, spec_env, title, setup,
    again, cells: [{name, what}], not_run: [{name, why}], requires_env: [name]}. `cmd` is one command line run without a shell in `cwd`
    (relative to the manifest, inside it); `cells` is the matrix in the order it is run and printed. Two of its rows
    may be the command's own, made without being named to it: `setup` (the call itself, a row of every run) and
    `again` (what a run with a call per cell adds: of the calls made again, how many connected; a row of such a run
    and of no other). `not_run` is what the matrix does not cover, printed with every run. Every refusal names the
    key."""
    at = f"harness member `call_matrix` ({where})"
    if isinstance(raw, str):                       # from the environment: JSON
        try:
            raw = json.loads(raw)
        except ValueError as e:
            raise HarnessError(f"{at} is not JSON ({e})") from None
    if not isinstance(raw, dict):
        raise HarnessError(f"{at} is an object with {list(CALL_MATRIX_KEYS)}, not {raw!r}")
    unknown = sorted(set(raw) - set(CALL_MATRIX_KEYS))
    if unknown:
        raise HarnessError(f"{at}: unknown key(s) {unknown}; a call matrix has {list(CALL_MATRIX_KEYS)}")
    cmd = matrix_cmd(raw.get("cmd"), at)
    cwd = raw.get("cwd", ".")
    cp = Path(cwd) if isinstance(cwd, str) and cwd else None
    if cp is None or cp.is_absolute() or ".." in cp.parts:
        raise HarnessError(f"{at}: `cwd` is a directory relative to the manifest, inside it, not {cwd!r}")
    if not (base / cp).is_dir():
        raise HarnessError(f"{at}: `cwd` names {base / cp}, which is not a directory")
    cells = _matrix_rows(raw.get("cells"), "cells", "what", at)
    if not cells:
        raise HarnessError(f"{at}: `cells` is required and names at least one cell")
    names = [c["name"] for c in cells]
    setup, again = raw.get("setup", ""), raw.get("again", "")
    for key, own in (("setup", setup), ("again", again)):
        if own and own not in names:
            raise HarnessError(f"{at}: `{key}` names {own!r}, which is not one of `cells` ({', '.join(names)})")
    if setup and setup == again:
        raise HarnessError(f"{at}: `setup` and `again` both name {setup!r}; they are two rows")
    if len(names) == len([n for n in (setup, again) if n]):
        raise HarnessError(f"{at}: `cells` names only the command's own rows ({', '.join(names)}); a matrix has a "
                           "cell to ask for")
    not_run = _matrix_rows(raw.get("not_run", []), "not_run", "why", at)
    both = sorted(set(names) & {r["name"] for r in not_run})
    if both:
        raise HarnessError(f"{at}: {both} are in `cells` and in `not_run`; a cell is run or it is not")
    title = raw.get("title", "")
    if not isinstance(title, str):
        raise HarnessError(f"{at}: `title` is a string, not {title!r}")
    return {"cmd": cmd, "cwd": cp.as_posix(), "root": base,
            "spec_env": matrix_spec_env(raw.get("spec_env", CALL_MATRIX_SPEC_ENV), at), "title": title,
            "setup": setup, "again": again, "cells": cells, "not_run": not_run,
            "requires_env": matrix_requires_env(raw.get("requires_env", []), at)}


def _value(name: str, kind: str, raw, base: Path, where: str):
    if kind == "builds":
        return builds_of(raw, base, where)
    if kind == "pins":
        return pins_of(raw, base, where)
    if kind == "matrix":
        return call_matrix_of(raw, base, where)
    if kind == "bundle":
        from ciris_harness import cards_bundle as cb  # noqa: PLC0415 - it imports this module
        return cb.parse_spec(raw, where)
    if kind == "overlays":
        # one file, a directory of them, or a list of either: each must exist (card_plan.overlay_files reads them)
        if isinstance(raw, list):
            if not raw:
                raise HarnessError(f"harness member `{name}` ({where}) is a file, a directory or a non-empty list")
            return tuple(_value(name, "path", x, base, where) for x in raw)
        return _value(name, "path", raw, base, where)
    if not isinstance(raw, (str, Path)) or not str(raw):
        raise HarnessError(f"harness member `{name}` ({where}) is a non-empty string, not {raw!r}")
    if kind == "str":
        return str(raw)
    if kind == "module":
        if not all(part.isidentifier() for part in str(raw).split(".")):
            raise HarnessError(f"harness member `{name}` ({where}) is a dotted module name, not {raw!r}")
        return str(raw)
    p = Path(raw)
    p = p if p.is_absolute() else base / p
    if kind == "dir" and not p.is_dir():
        raise HarnessError(f"harness member `{name}` ({where}) names {p}, which is not a directory")
    if kind == "file" and not p.is_file():
        raise HarnessError(f"harness member `{name}` ({where}) names {p}, which is not a file")
    if kind == "path" and not p.exists():
        raise HarnessError(f"harness member `{name}` ({where}) names {p}, which does not exist")
    return p


# ─── the configuration in effect ─────────────────────────────────────────────

_CURRENT: HarnessConfig | None = None


def current() -> HarnessConfig:
    """The configuration a run uses when none is passed: `use()`'s, else resolved once from the working directory."""
    global _CURRENT
    if _CURRENT is None:
        _CURRENT = HarnessConfig.resolve()
    return _CURRENT


#: What a job record says of the card bundle: where it came from, what it is (cards_bundle.py).
BUNDLE_RECORD_KEYS = ("repo", "version", "version_from", "tag", "asset", "client_version", "commit", "sha256",
                      "url")


def bundle_named(cfg: HarnessConfig | None = None) -> dict | None:
    """The card bundle of `cfg` (else of the configuration already in effect; never resolves one) as a job record
    names it: repo, version, where the version came from, commit, the zip's sha256, url. None without a bundle."""
    cfg = cfg if cfg is not None else _CURRENT
    if cfg is None or not cfg.cards_bundle:
        return None
    return {k: cfg.cards_bundle.get(k) for k in BUNDLE_RECORD_KEYS}


def use(cfg: HarnessConfig | None) -> HarnessConfig | None:
    """Make `cfg` the configuration in effect (None: resolve again on next use). Returns the one it replaced."""
    global _CURRENT
    old, _CURRENT = _CURRENT, cfg
    return old


#: A consumer's callable, named `package.module:function`.
CALLABLE_RE = re.compile(r"^[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*:[A-Za-z_]\w*$")


def import_callable(name: str, what: str = "callable"):
    """A consumer's function named `module:function`, imported as `import_adapters` imports the adapters module: by
    name, with the consumer's root already importable (the engine never edits sys.path). A HarnessError naming it
    when the name is malformed, the module cannot be imported, or it has no such callable."""
    import importlib
    if not isinstance(name, str) or not CALLABLE_RE.match(name):
        raise HarnessError(f"the {what} is named `package.module:function`, not {name!r}")
    mod_name, fn_name = name.split(":")
    try:
        mod = importlib.import_module(mod_name)
    except ModuleNotFoundError as e:
        raise HarnessError(f"the {what} {name} cannot be imported ({e}); run from the consumer's root with it on "
                           f"PYTHONPATH (the reusable workflow sets PYTHONPATH to the consumer's checkout)") from None
    except Exception as e:  # noqa: BLE001 - the consumer's module raised while importing: say what it raised
        raise HarnessError(f"the {what} {name}: importing {mod_name} raised {type(e).__name__}: {e}") from None
    fn = getattr(mod, fn_name, None)
    if not callable(fn):
        raise HarnessError(f"the {what} {name}: {mod_name} has no callable {fn_name!r}")
    return fn


def import_adapters(cfg: "HarnessConfig"):
    """The consumer's `adapters` module. The engine never edits sys.path (tests/test_layering.py); the consumer's
    root must already be importable: `python -m` from the root does that, and the reusable workflow sets
    PYTHONPATH to the consumer's checkout for its console-script steps. When it is not, say so by name."""
    import importlib
    try:
        return importlib.import_module(cfg.adapters)
    except ModuleNotFoundError as e:
        root = Path(cfg.manifest).resolve().parent if cfg.manifest is not None else None
        raise HarnessError(f"the adapters module {cfg.adapters} cannot be imported ({e}); run from the consumer's "
                           f"root with it on PYTHONPATH (PYTHONPATH={root})") from None
