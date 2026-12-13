"""The package's own tests run against this tree's source, installed or not (`pip install -e .` also works).

PORTS. The stub-node tests take port pairs from the provider's range (native.PROVIDER_PORTS, 5100-5299). Two copies
of this suite on one machine both scanned from 5100, both found the same pair free, and the second stub to bind
failed with "Address already in use" (seen as flakes in test_native, test_roll and test_peer_churn). So each test
session claims one slice of that range with a lock file and sets $CIRIS_HARNESS_PORTS to it, which every PortPlan
made without a range reads (in this process and in any `ciris-harness` it starts). A run that finds every slice
taken uses the whole range, as before. Unset, the variable changes nothing: the production port plan is the same.

THE CLIP PROBE. A clip is verified by whatever `ffprobe` or `ffmpeg` the machine has (capture.find_probe), and the
clips these tests record are a few fake bytes no real probe can read. So every test starts on a machine with neither
(`no_clip_probe` below): the suite gives the same answer on a laptop with ffmpeg and a runner without. The probe's
own tests pass their `which` and `run`.
"""

import sys
import tempfile
from pathlib import Path

import pytest

SRC = str(Path(__file__).resolve().parents[1] / "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)

from ciris_harness import native  # noqa: E402  (after the path line above)

SLICES = 4                    # 4 x 50 ports = the provider's 200; 25 pairs a session, more than any test holds at once
LOCKS = Path(tempfile.gettempdir()) / "ciris-harness-test-ports"


def claim_slice():
    """(index, open lock file) for the first slice no other test session holds, or (None, None)."""
    try:
        import fcntl
    except ImportError:       # no flock (Windows): the whole range, as before
        return None, None
    LOCKS.mkdir(exist_ok=True)
    # From the top down: a process that does not take a slice (an older checkout, a real mesh) scans from 5100 up.
    for i in reversed(range(SLICES)):
        fh = open(LOCKS / f"slice-{i}.lock", "w")  # noqa: SIM115  (held open, so locked, for the whole session)
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return i, fh
        except OSError:
            fh.close()
    return None, None


def slice_range(i: int) -> tuple:
    lo, hi = native.PROVIDER_PORTS
    width = (hi - lo + 1) // SLICES
    return lo + i * width, lo + (i + 1) * width - 1


@pytest.fixture(scope="session", autouse=True)
def own_port_slice():
    i, fh = claim_slice()
    if i is None:
        yield None
        return
    lo, hi = slice_range(i)
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv(native.PORTS_ENV, f"{lo}-{hi}")
        yield (lo, hi)
    fh.close()


@pytest.fixture(autouse=True)
def no_clip_probe(monkeypatch):
    from ciris_harness import capture
    monkeypatch.setattr(capture, "_which", lambda name: None)
    monkeypatch.delenv(capture.FFMPEG_ENV, raising=False)


def pytest_configure(config):
    config.addinivalue_line("markers", "network: fetches from GitHub; skipped offline, never skipped in CI ($CI)")


@pytest.fixture(params=["memory", "artifacts"])
def places(request):
    """place -> that place's mailbox, all of one run: the mailbox contract, held by both mailboxes.

    `memory`: the one in-memory mailbox every place shares, which the engine's tests have always used. `artifacts`:
    an artifact mailbox per place, each in a job of its own, over one fake of GitHub's results service
    (fake_results.py). A test that takes this fixture runs once over each, so the coordinator, the worker, the
    barrier and the values are held to the same behaviour on both."""
    from ciris_harness import card_coordinator as cc
    if request.param == "memory":
        rv = cc.MemoryRendezvous()
        return lambda place: rv
    from fake_results import FakeResults
    svc = FakeResults()
    made: dict = {}

    def make(place: str):
        if place not in made:
            made[place] = svc.mailbox(place, box="r1")
        return made[place]
    make.service = svc
    return make
