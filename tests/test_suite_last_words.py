"""A suite that exits with no report names its last output lines in `why`."""
from ciris_harness import suite as su

USAGE = "usage: harness.native [-h] {pair,fold}\nharness.native: error: argument scenario: invalid choice: 'all'\n"


def test_no_report_names_the_suites_last_words():
    for fmt in ("native", "json", "junit"):
        got = su.ingest(fmt, None, USAGE, 2)
        assert got["verdict"] == "error"
        assert "invalid choice: 'all'" in got["why"], (fmt, got["why"])


def test_a_clean_exit_or_no_output_adds_nothing():
    assert "it said" not in su.ingest("json", None, "", 2)["why"]
    assert "it said" not in su.ingest("native", None, USAGE, 0)["why"]
