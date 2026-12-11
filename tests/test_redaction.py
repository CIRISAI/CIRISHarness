"""run_record.scrub against secrets written the ways real logs write them.

The by-key and by-value rules were already tested (test_suite.py). These cases are the text patterns: a secret in a
log line whose key the redactor never sees. Each one leaked before the patterns below were added.
"""

from __future__ import annotations

import pytest

from ciris_harness import run_record as rr


@pytest.mark.parametrize("text, secret", [
    ("curl -H 'Authorization: Basic dXNlcjpwYXNzd29yZA=='", "dXNlcjpwYXNzd29yZA=="),
    ("Authorization: token ghp_abcdefghijklmnopqrstuvwxyz0123", "ghp_abcdefghijklmnopqrstuvwxyz0123"),
    ('{"authorization": "Digest abcdef0123456789"}', "abcdef0123456789"),
    ("Cookie: session=abcdef1234567890abcdef", "abcdef1234567890abcdef"),
    ("set-cookie: sid=0123456789abcdef; Path=/", "0123456789abcdef"),
    ("connecting to postgres://admin:hunter2hunter2@db:5432/x", "hunter2hunter2"),
    ("pip install git+https://x-access-token:ghs_0123456789abcdef@github.com/o/r", "ghs_0123456789abcdef"),
])
def test_a_secret_written_inside_a_log_line_is_redacted(text, secret):
    out = rr.scrub(text)
    assert secret not in out and rr.REDACTED in out


def test_the_url_keeps_its_shape_and_the_user_name():
    assert rr.scrub("postgres://admin:hunter2hunter2@db:5432/x") == f"postgres://admin:{rr.REDACTED}@db:5432/x"


def test_ordinary_lines_are_left_alone():
    for line in ("GET https://example.org/v1/health 200", "listening on http://127.0.0.1:5101",
                 "ssh://git@github.com/o/r", "cookies: 3 set", "authorization ok"):
        assert rr.scrub(line) == line


def test_environment_secrets_are_found_by_common_suffixes_too():
    env = {"SIGNING_KEY": "abcdefgh123", "ADMIN_PASS": "pppppppp", "NPM_PAT": "npm_xxxxxxxx",
           "GPG_PASSPHRASE": "correct horse", "OPENROUTER_API_KEY": "sk-or-123456",
           "PWD": "/home/runner/work", "OLDPWD": "/tmp", "KEYBOARD": "us-intl", "PATH": "/usr/bin"}
    assert set(rr.env_secrets(env)) == {"abcdefgh123", "pppppppp", "npm_xxxxxxxx", "correct horse", "sk-or-123456"}
