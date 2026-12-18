"""Tests for the promote gate.

This module decides whether a folder a sign-in just wrote to actually holds a working
credential, and it is the only thing standing between "the file was written" and "the
account is offered to the user". Every arm below is a judgement about a CLI's output, so
the runner is injected rather than shelling out to whatever binaries this machine has.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx
import pytest
from ai_integration.testing import write_agy_sign_in

from imbue.chat.harnesses.antigravity.account_binding import write_gemini_api_key
from imbue.chat.harnesses.harness_type import HarnessType
from imbue.chat.harnesses.signed_in import SignedIn
from imbue.chat.harnesses.signed_in import is_signed_in
from imbue.concurrency_group.errors import ProcessError


class _Finished:
    def __init__(self, returncode: int = 0, stdout: str = "", stderr: str = "", is_timed_out: bool = False) -> None:
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr
        self.is_timed_out = is_timed_out


def _runner_returning(finished: _Finished, seen: dict[str, Any] | None = None):
    def run(**kwargs: Any) -> _Finished:
        if seen is not None:
            seen.update(kwargs)
        return finished

    return run


@pytest.mark.parametrize(
    "finished",
    [
        _Finished(returncode=0, stderr="Warning: No models available. Use /login to log into a provider"),
        _Finished(
            returncode=1,
            stderr="Warning: models.json error: Availability refresh: Expected property name or '}' in JSON\n"
            "Warning: No models available. Use /login to log into a provider",
        ),
    ],
    ids=["empty-dir-or-unknown-provider", "malformed-auth-json"],
)
def test_pi_reads_its_actual_signed_out_message(tmp_path: Path, finished: _Finished) -> None:
    """What pi 1.10.0 prints for a folder it accepts no credential from: an empty dir and an unknown
    provider id exit ZERO, a malformed auth.json exits 1. Matching anything else makes NO
    unreachable and the gate a round trip that always says yes."""
    runner = _runner_returning(finished)
    assert is_signed_in(HarnessType.PI_CODING, tmp_path, runner) is SignedIn.NO


def test_pi_naming_models_is_a_working_credential(tmp_path: Path) -> None:
    runner = _runner_returning(_Finished(returncode=0, stdout="groq/llama-3.3-70b\ngroq/qwen"))
    assert is_signed_in(HarnessType.PI_CODING, tmp_path, runner) is SignedIn.YES


def test_the_probe_does_not_carry_the_servers_own_credentials(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`claude auth status --json` reports loggedIn on an ambient ANTHROPIC_API_KEY alone, so
    an upgraded workspace's leftover key would commit an EMPTY account folder as signed in,
    make it the most-recently-used, and launch every later chat with no credential."""
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-leftover")
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "sk-ant-oat01-leftover")
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    seen: dict[str, Any] = {}
    runner = _runner_returning(_Finished(returncode=0), seen)

    is_signed_in(HarnessType.CLAUDE, tmp_path, runner)

    env = seen["env"]
    assert "ANTHROPIC_API_KEY" not in env
    assert "CLAUDE_CODE_OAUTH_TOKEN" not in env
    assert env["PATH"] == "/usr/bin:/bin", "the ambient env is layered under, not replaced"
    assert env["CLAUDE_CONFIG_DIR"] == str(tmp_path)


def test_claude_and_codex_are_decided_by_the_exit_code(tmp_path: Path) -> None:
    for harness in (HarnessType.CLAUDE, HarnessType.CODEX):
        assert is_signed_in(harness, tmp_path, _runner_returning(_Finished(returncode=0))) is SignedIn.YES
        assert is_signed_in(harness, tmp_path, _runner_returning(_Finished(returncode=1))) is SignedIn.NO


def test_a_probe_that_cannot_run_is_unknown_not_signed_out(tmp_path: Path) -> None:
    """Collapsing this into NO would delete a folder the user just completed a browser OAuth
    into, because the probes shell out to CLIs that fetch over the network."""

    def run(**_kwargs: Any) -> _Finished:
        raise ProcessError(command=("claude",), stdout="", stderr="no such binary")

    assert is_signed_in(HarnessType.CLAUDE, tmp_path, run) is SignedIn.UNKNOWN


def test_a_timeout_is_unknown(tmp_path: Path) -> None:
    runner = _runner_returning(_Finished(is_timed_out=True))
    assert is_signed_in(HarnessType.ANTIGRAVITY, tmp_path, runner) is SignedIn.UNKNOWN


def test_agy_failing_for_any_other_reason_is_unknown(tmp_path: Path) -> None:
    """agy fetches the catalogue over the network, so a non-zero exit means "signed out OR
    the network blinked". Its text distinguishes them; without the guard a network failure
    would fall through to YES and commit a signed-out account."""
    runner = _runner_returning(_Finished(returncode=1, stderr="Error: connection reset"))
    assert is_signed_in(HarnessType.ANTIGRAVITY, tmp_path, runner) is SignedIn.UNKNOWN


def test_agy_saying_sign_in_is_signed_out(tmp_path: Path) -> None:
    runner = _runner_returning(_Finished(returncode=1, stderr="Please sign in to view available models."))
    assert is_signed_in(HarnessType.ANTIGRAVITY, tmp_path, runner) is SignedIn.NO


def test_grok_saying_not_logged_in_is_signed_out(tmp_path: Path) -> None:
    """What `grok whoami` printed on grok 2.0.13 for a home with no login and for an unusable one, exiting 0."""
    runner = _runner_returning(_Finished(returncode=0, stdout="Not logged in\n"))
    assert is_signed_in(HarnessType.GROK, tmp_path, runner) is SignedIn.NO


def test_grok_naming_an_account_is_signed_in(tmp_path: Path) -> None:
    runner = _runner_returning(_Finished(returncode=0, stdout="Logged in as someone@example.com\n"))
    assert is_signed_in(HarnessType.GROK, tmp_path, runner) is SignedIn.YES


def test_grok_failing_for_any_other_reason_is_unknown(tmp_path: Path) -> None:
    runner = _runner_returning(_Finished(returncode=1, stderr="Error: couldn't reach the sign-in server"))
    assert is_signed_in(HarnessType.GROK, tmp_path, runner) is SignedIn.UNKNOWN


def test_the_grok_probe_reads_the_account_folder_alone(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("XAI_API_KEY", "xai-the-servers-own")
    seen: dict[str, Any] = {}

    is_signed_in(HarnessType.GROK, tmp_path, _runner_returning(_Finished(returncode=0), seen))

    assert seen["command"] == ["grok", "whoami"]
    assert "XAI_API_KEY" not in seen["env"]
    assert seen["env"]["GROK_AUTH_PATH"] == str(tmp_path / "auth.json")


def test_a_harness_with_no_probe_is_taken_at_its_word(tmp_path: Path) -> None:
    def run(**_kwargs: Any) -> _Finished:
        raise AssertionError("nothing to ask")

    assert is_signed_in(HarnessType.OPENCODE, tmp_path, run) is SignedIn.YES


# an Antigravity account on a Gemini API key, which Google's API judges rather than agy

_GEMINI_KEY = "AIzaSyD-test-key-9f37b0"


def _gemini_answering(status_code: int, seen: list[tuple[str, dict[str, str]]] | None = None):
    def get(url: str, *, headers: dict[str, str], timeout: float) -> httpx.Response:
        if seen is not None:
            seen.append((url, headers))
        return httpx.Response(status_code, request=httpx.Request("GET", url, headers=headers))

    return get


def _no_cli(**_kwargs: Any) -> _Finished:
    raise AssertionError("an account on a key is not asked of agy, which lists models for any key")


@pytest.mark.parametrize(
    ("status_code", "verdict"),
    [
        pytest.param(200, SignedIn.YES, id="accepted"),
        pytest.param(400, SignedIn.NO, id="invalid-key"),
        pytest.param(401, SignedIn.NO, id="unauthenticated"),
        pytest.param(403, SignedIn.NO, id="forbidden"),
        pytest.param(429, SignedIn.UNKNOWN, id="rate-limited"),
        pytest.param(500, SignedIn.UNKNOWN, id="server-error"),
        pytest.param(302, SignedIn.UNKNOWN, id="redirect"),
        pytest.param(404, SignedIn.UNKNOWN, id="not-found"),
    ],
)
def test_a_gemini_key_is_judged_by_googles_answer(tmp_path: Path, status_code: int, verdict: SignedIn) -> None:
    """Only a refusal is a verdict on the key; a rate limit or an outage says nothing about it."""
    write_gemini_api_key(tmp_path, _GEMINI_KEY, None)

    assert is_signed_in(HarnessType.ANTIGRAVITY, tmp_path, _no_cli, _gemini_answering(status_code)) is verdict


def test_a_gemini_key_check_that_cannot_reach_google_is_unknown(tmp_path: Path) -> None:
    write_gemini_api_key(tmp_path, _GEMINI_KEY, None)

    def unreachable(url: str, **_kwargs: Any) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=httpx.Request("GET", url))

    assert is_signed_in(HarnessType.ANTIGRAVITY, tmp_path, _no_cli, unreachable) is SignedIn.UNKNOWN


def test_a_gemini_key_is_sent_in_its_header_and_never_in_the_url(tmp_path: Path) -> None:
    """A URL ends up in proxy and access logs; the header does not."""
    write_gemini_api_key(tmp_path, _GEMINI_KEY, None)
    seen: list[tuple[str, dict[str, str]]] = []

    is_signed_in(HarnessType.ANTIGRAVITY, tmp_path, _no_cli, _gemini_answering(200, seen))

    ((url, headers),) = seen
    assert url == "https://generativelanguage.googleapis.com/v1beta/models"
    assert _GEMINI_KEY not in url
    assert headers == {"x-goog-api-key": _GEMINI_KEY}


def test_a_gemini_key_with_an_endpoint_is_judged_there_and_not_by_google(tmp_path: Path) -> None:
    """A key a proxy issued means nothing to Google, which would refuse it."""
    write_gemini_api_key(tmp_path, _GEMINI_KEY, "http://127.0.0.1:4000")
    seen: list[tuple[str, dict[str, str]]] = []

    # A proxy that does not serve the listing answers 404, which is no verdict on the key.
    verdict = is_signed_in(HarnessType.ANTIGRAVITY, tmp_path, _no_cli, _gemini_answering(404, seen))

    assert verdict is SignedIn.UNKNOWN
    assert seen == [("http://127.0.0.1:4000/v1beta/models", {"x-goog-api-key": _GEMINI_KEY})]


def test_an_account_holding_a_google_sign_in_beside_a_key_is_asked_of_agy(tmp_path: Path) -> None:
    """The template runs agy on the sign-in whenever an account holds one, so that is the credential to judge."""
    write_gemini_api_key(tmp_path, _GEMINI_KEY, None)
    write_agy_sign_in(tmp_path)
    seen: dict[str, Any] = {}

    def no_http(*_args: Any, **_kwargs: Any) -> httpx.Response:
        raise AssertionError("a Google sign-in is agy's to judge")

    verdict = is_signed_in(
        HarnessType.ANTIGRAVITY, tmp_path, _runner_returning(_Finished(returncode=0, stdout="gemini-4"), seen), no_http
    )

    assert verdict is SignedIn.YES
    assert seen["command"] == ["agy", "models"]
