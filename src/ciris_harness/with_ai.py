"""The with-AI first run's model: which provider, which named secret carries its key, whether that key is there and
whether the provider takes it. Decided BEFORE a leg is brought up, so a run that cannot be with-AI never boots an
emulator to find out, and never falls back to `mock` and passes (issue #13 row B9).

    model: openrouter:qwen/qwen3.6-35b-a3b                    # the workflow's `model` input (resolve checks its form)

A run spec may say how the run treats it (the model itself is always the input):

    model:
      required: true                         # a missing key is an `error`, not `unimplemented`
      key_check: provider                    # provider (default) | none | a command line (the consumer's own check)

THE PROVIDERS the workflow has a named secret for, and nothing else: `openrouter` (OPENROUTER_API_KEY), `anthropic`
(ANTHROPIC_API_KEY), `deepinfra` (DEEPINFRA_API_KEY). Another provider has no way to receive a key through the
reusable workflow, so it is `unimplemented`, naming that.

THE MOCK MODEL, asked for by name: `mock:<name>` (for example `mock:llm`) is a with-AI run against the consumer's
mock model. It needs no secret and nothing is checked; it is `pass` here, and the record says plainly that the with-AI
leg ran against the mock model. Bare `mock` (the workflow's default) is not a with-AI run at all. A REAL provider whose
key is missing is never turned into a mock run: only `mock:` is mock.

THE ADDRESS. A provider with an OpenAI-compatible address (BASE_URLS: openrouter, deepinfra) gives the first run a
`base_url` text as well, so a consumer can reach it through a generic "another provider" form (a typed address and
model) instead of a row of its own. Anthropic has none. A `mock:<name>` run gives MOCK_BASE_URL, an address no request
reaches, which the mock model ignores.

THE OUTCOMES, in order:
  * a provider with no named secret: `unimplemented`;
  * the key's secret empty or absent: `unimplemented`, naming the secret; `error` when `required: true`;
  * `key_check: provider`: the provider's own key endpoint is asked once, before bring-up. HTTP 401 or 403 is
    `error` (the provider refused the key: the product did nothing wrong). An answer that is neither (a 404 from a
    moved endpoint, a 5xx, no network) is recorded as `unchecked` and the run goes on; the first run then shows
    whether the key works. DeepInfra has no endpoint that refuses a bad key without spending, so it is
    `unchecked`;
  * `key_check: <command>`: the consumer's command, run with the key in its environment. Exit 0 goes on, exit 1 is
    `fail` (the consumer says a refusal is the product's), anything else `error`;
  * `key_check: none`: nothing is asked.
The key itself is never written anywhere: not in the record, the leg document, or a command line.
"""

from __future__ import annotations

import shlex
import subprocess
import urllib.error
import urllib.request
from typing import Callable, Optional

PROVIDER_SECRETS = {"openrouter": "OPENROUTER_API_KEY", "anthropic": "ANTHROPIC_API_KEY",
                    "deepinfra": "DEEPINFRA_API_KEY"}
#: The provider's own endpoint that answers 401/403 to a key it refuses, and how the key is sent.
KEY_ENDPOINTS = {
    "openrouter": ("https://openrouter.ai/api/v1/key", lambda k: {"Authorization": f"Bearer {k}"}),
    "anthropic": ("https://api.anthropic.com/v1/models",
                  lambda k: {"x-api-key": k, "anthropic-version": "2023-06-01"}),
}
MODEL_KEYS = {"required", "key_check"}
#: The mock model's provider: `mock` alone is no with-AI run; `mock:<name>` is a with-AI run against the mock model.
MOCK = "mock"
MOCK_SAYS = ("the with-AI leg ran against the MOCK model ({model}), not a real provider: it shows the with-AI path "
             "works end to end, not what any real model answers")
KEY_CHECK_TIMEOUT_S = 20
#: The OpenAI-compatible address of a provider that has one, which a with-AI first run types as its `base_url` text
#: (the leg passes `--text base_url=<url>`). A consumer whose app has no row of its own for the provider reaches it as
#: an OpenAI-compatible endpoint at this address; a provider absent here gives no `base_url`, and a consumer that
#: needs one fails at plan time, naming the text. Each is the URL CIRISAgent's validate-llm itself defaults the
#: provider to (release/3.1.0, `_get_llm_providers`): `other` with this address goes to the same OpenAI-compatible
#: call. Anthropic is not OpenAI-compatible there, so it has none.
BASE_URLS = {"openrouter": "https://openrouter.ai/api/v1", "deepinfra": "https://api.deepinfra.com/v1/openai"}
#: The `base_url` a `mock:<name>` run types: an address no request reaches. The consumer's mock model answers whatever
#: provider and address the form wrote (CIRISAgent's validate-llm answers the mock before any routing), so a form that
#: requires an address still goes on under the mock.
MOCK_BASE_URL = "http://127.0.0.1:9/v1"


def base_url(provider: str) -> Optional[str]:
    """The provider's OpenAI-compatible address (BASE_URLS; MOCK_BASE_URL for the mock), or None."""
    return MOCK_BASE_URL if provider == MOCK else BASE_URLS.get(provider)


def first_run_texts(model: str) -> tuple[dict, dict]:
    """(texts, from_env): what a with-AI first run types beyond first_run.DEFAULT_TEXTS for the run's `model`.
    `texts` maps a name to its value; `from_env` maps a name to the environment variable its value is read from (the
    key: never on a command line, never in a record). Bare `mock` and empty are not with-AI: ({}, {}).

    THE ONE SOURCE (CIRISAgent run 50953197024). The platform leg types these (text_argv) and the gate job plans the
    target with them (mesh.gate); the gate planned with DEFAULT_TEXTS alone and failed `new_id_with_agent` for want
    of `model`, while the legs typed it. Both call this, so they cannot drift apart again."""
    model = str(model or "").strip()
    if model in ("", MOCK):
        return {}, {}
    provider, mid = split(model)
    if provider == MOCK:
        texts, from_env = {"api_key": MOCK, "provider": MOCK, "model": mid}, {}
    else:
        texts = {"provider": provider, "model": mid}
        secret = PROVIDER_SECRETS.get(provider)
        from_env = {"api_key": secret} if secret else {}
    # the provider's OpenAI-compatible address (BASE_URLS), for a consumer that reaches it through a generic
    # provider form; a provider with none gives no `base_url` text
    url = base_url(provider)
    if url:
        texts["base_url"] = url
    return texts, from_env


def text_argv(model: str) -> list:
    """first_run_texts as `ciris-harness run` arguments: `--text-env` for each secret, `--text` for each value."""
    texts, from_env = first_run_texts(model)
    argv: list = []
    for k, var in from_env.items():
        argv += ["--text-env", f"{k}={var}"]
    for k, v in texts.items():
        argv += ["--text", f"{k}={v}"]
    return argv


def plan_texts(model: str, defaults: dict) -> dict:
    """The texts a plan of the first run holds, without any secret: `defaults` (first_run.DEFAULT_TEXTS), then
    first_run_texts, each secret as the placeholder `<$VAR>` (a plan needs the name, never the key)."""
    texts, from_env = first_run_texts(model)
    return {**defaults, **{k: f"<${var}>" for k, var in from_env.items()}, **texts}


class ModelError(ValueError):
    """A run spec's `model:` that cannot be used; the message names the member."""


def validate(doc, where: str = "run spec") -> dict:
    """The spec's `model:`, a mapping of MODEL_KEYS (the model itself is the workflow's `model` input)."""
    w = f"{where}: model"
    if not isinstance(doc, dict):
        raise ModelError(f"{w} is a mapping of {sorted(MODEL_KEYS)}; the model itself is the `model` input")
    bad = sorted(set(doc) - MODEL_KEYS)
    if bad:
        raise ModelError(f"{w}: unknown member(s) {bad}; a model has {sorted(MODEL_KEYS)}")
    if "required" in doc and not isinstance(doc["required"], bool):
        raise ModelError(f"{w}.required is true or false, not {doc['required']!r}")
    kc = doc.get("key_check", "provider")
    if not isinstance(kc, str) or not kc.strip():
        raise ModelError(f"{w}.key_check is `provider`, `none` or a command line, not {kc!r}")
    return doc


def split(model: str) -> tuple[str, str]:
    provider, _, mid = str(model).partition(":")
    return provider, mid


def _http(url: str, headers: dict, timeout: float) -> int:
    req = urllib.request.Request(url, headers={"User-Agent": "ciris-harness"})
    for name, value in headers.items():         # a provider's key goes to the provider, never on to a redirect's host
        req.add_unredirected_header(name, value)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 — https constants above
            return r.status
    except urllib.error.HTTPError as e:
        return e.code


def decide(model: str, env: dict, rules: Optional[dict] = None, http: Callable = _http,
           run: Optional[Callable] = None) -> dict:
    """{verdict, detail, provider, id, secret, key_check}: whether a with-AI run may go on (verdict `pass`), or why
    not. `env` holds the key; nothing returned contains it."""
    rules = rules or {}
    provider, mid = split(model)
    out = {"asked": model, "provider": provider, "id": mid, "secret": PROVIDER_SECRETS.get(provider),
           "required": bool(rules.get("required")), "key_check": None}
    if provider == MOCK and mid:
        return {**out, "secret": None, "key_check": "none", "verdict": "pass",
                "detail": MOCK_SAYS.format(model=model) + "; no secret, no key check"}
    if out["secret"] is None:
        return {**out, "verdict": "unimplemented",
                "detail": f"model {model!r}: provider {provider!r} has no named secret in the reusable workflow "
                          f"({', '.join(f'{p}: {s}' for p, s in PROVIDER_SECRETS.items())})"}
    key = env.get(out["secret"]) or ""
    if not key:
        return {**out, "verdict": "error" if out["required"] else "unimplemented",
                "detail": f"model {model!r}: the secret {out['secret']} is not set, so there is no key to run "
                          "with-AI; the run does not fall back to mock"
                          + (" (the run spec marks the model required)" if out["required"] else "")}
    how = str(rules.get("key_check") or "provider").strip()
    if how == "none":
        return {**out, "key_check": "none", "verdict": "pass", "detail": f"{out['secret']} is set; not checked"}
    if how == "provider":
        ep = KEY_ENDPOINTS.get(provider)
        if ep is None:
            return {**out, "key_check": "unchecked", "verdict": "pass",
                    "detail": f"{out['secret']} is set; {provider} has no endpoint that refuses a key without "
                              "spending, so it is unchecked"}
        try:
            code = http(ep[0], ep[1](key), KEY_CHECK_TIMEOUT_S)
        except (urllib.error.URLError, OSError) as e:
            return {**out, "key_check": "unchecked", "verdict": "pass",
                    "detail": f"{out['secret']} is set; {provider} did not answer the key check ({type(e).__name__})"}
        if code in (401, 403):
            return {**out, "key_check": "refused", "verdict": "error",
                    "detail": f"{provider} refused the key in {out['secret']} (HTTP {code}): the provider said no "
                              "before anything ran, which is not the product's failure"}
        if 200 <= code < 300:
            return {**out, "key_check": "accepted", "verdict": "pass",
                    "detail": f"{provider} accepted the key in {out['secret']}"}
        return {**out, "key_check": "unchecked", "verdict": "pass",
                "detail": f"{out['secret']} is set; {provider}'s key check answered HTTP {code}, neither yes nor no"}
    argv = shlex.split(how)
    try:
        rc = (run or _run)(argv, {**env})
    except (OSError, subprocess.SubprocessError) as e:
        return {**out, "key_check": "consumer", "verdict": "error",
                "detail": f"the consumer's key check did not run ({type(e).__name__}: {e})"}
    if rc == 0:
        return {**out, "key_check": "consumer", "verdict": "pass", "detail": "the consumer's key check passed"}
    return {**out, "key_check": "consumer", "verdict": "fail" if rc == 1 else "error",
            "detail": f"the consumer's key check exited {rc}" + (" (it counts a refused key as the product's)"
                                                                  if rc == 1 else "")}


def _run(argv: list, env: dict) -> int:
    return subprocess.run(argv, env=env, capture_output=True, timeout=120).returncode
