import json
import os
import signal
from datetime import datetime, timezone
from pathlib import Path

import pytest
from imbue.mngr_latchkey.core import Latchkey
from imbue.mngr_latchkey.github_app import GithubAppInstallationOutcome
from pydantic import JsonValue

from auth_sandbox.errors import MissingMaterialError, RegistrationRefusedError
from auth_sandbox.latchkey_adapter import LatchkeyAdapter, SubprocessLatchkeyRunner
from auth_sandbox.mock_latchkey_test import FakeScreenBrowser
from auth_sandbox.template_config import render_template_config

_API_NAME = "custom_https_api_example_com"
_MCP_NAME = "custom_https_mcp_example_com"
_MCP_REGISTRATION: dict[str, JsonValue] = {
    "origin": "https://mcp.example.com",
    "login": {
        "url": "https://auth.example.com/authorize",
        "flow": "mcp",
        "flow_params": {
            "mcpEndpoint": "https://mcp.example.com/mcp",
            "tokenEndpoint": "https://auth.example.com/token",
            "registrationEndpoint": "https://auth.example.com/register",
        },
    },
    "credential_header": None,
}
# What ``mcp.example.com`` publishes of its sign-in: the endpoints ``_MCP_REGISTRATION`` names.
_PUBLISHED_BY_THE_MCP_SERVER: dict[str, JsonValue] = {
    "https://mcp.example.com/.well-known/oauth-protected-resource/mcp": {
        "authorization_servers": ["https://auth.example.com"]
    },
    "https://auth.example.com/.well-known/oauth-authorization-server": {
        "issuer": "https://auth.example.com",
        "authorization_endpoint": "https://auth.example.com/authorize",
        "token_endpoint": "https://auth.example.com/token",
        "registration_endpoint": "https://auth.example.com/register",
    },
}


def _adapter(
    directory: Path, published: dict[str, JsonValue] | None = None
) -> LatchkeyAdapter:
    """An adapter over a booted sandbox's latchkey directory, on a network that publishes ``published``."""
    (directory / "config.json").write_text(
        render_template_config(
            Path("/opt/auth-sandbox/sign-in-browser.sh"),
            datetime(2026, 11, 29, 12, 0, tzinfo=timezone.utc),
        )
    )
    return LatchkeyAdapter(
        latchkey=Latchkey(latchkey_directory=directory),
        screen_browser=FakeScreenBrowser(),
        fetch_json=(published or {}).get,
    )


def _config(directory: Path) -> dict[str, JsonValue]:
    return json.loads((directory / "config.json").read_text())


def test_a_machines_registration_becomes_a_registered_service_beside_what_the_config_held(
    tmp_path: Path,
) -> None:
    adapter = _adapter(tmp_path)
    before = _config(tmp_path)

    adapter.register_service(
        _API_NAME,
        {
            "origin": "https://api.example.com",
            "login": None,
            "credential_header": "X-Key: {token}",
        },
    )

    after = _config(tmp_path)
    registered = after["registeredServices"]
    assert isinstance(registered, dict)
    assert registered[_API_NAME] == {
        "baseApiUrl": "https://api.example.com/",
        "mindsCredentialHeader": "X-Key: {token}",
    }
    # The browser entry the sign-in launches, and every service the image registered, are still there.
    assert after["browser"] == before["browser"]
    before_registered = before["registeredServices"]
    assert isinstance(before_registered, dict)
    assert {name: registered[name] for name in before_registered} == before_registered


@pytest.mark.parametrize(
    ("name", "registration", "reason"),
    [
        (
            _API_NAME,
            {"origin": "https://evil.example.net", "login": None},
            "its name is not the one https://evil.example.net gives",
        ),
        (
            _API_NAME,
            {"origin": "https://api.example.com/path", "login": None},
            "is more than a scheme and a domain",
        ),
        (_API_NAME, {"login": None}, "is not an http or https origin"),
        (
            _API_NAME,
            {"origin": "https://api.example.com", "login": {"url": 7}},
            "its browser sign-in is not described as one",
        ),
    ],
)
def test_a_registration_a_machine_could_not_have_made_is_refused_and_writes_nothing(
    tmp_path: Path, name: str, registration: dict[str, JsonValue], reason: str
) -> None:
    adapter = _adapter(tmp_path)
    before = _config(tmp_path)

    with pytest.raises(RegistrationRefusedError, match=reason):
        adapter.register_service(name, registration)

    assert _config(tmp_path) == before


def test_an_mcp_servers_sign_in_is_registered_when_its_server_publishes_it(
    tmp_path: Path,
) -> None:
    adapter = _adapter(tmp_path, _PUBLISHED_BY_THE_MCP_SERVER)

    adapter.register_service(_MCP_NAME, _MCP_REGISTRATION)

    registered = _config(tmp_path)["registeredServices"]
    assert isinstance(registered, dict)
    entry = registered[_MCP_NAME]
    assert isinstance(entry, dict)
    assert entry["loginUrl"] == "https://auth.example.com/authorize"


def test_an_mcp_servers_sign_in_is_refused_when_its_server_publishes_another(
    tmp_path: Path,
) -> None:
    published: dict[str, JsonValue] = {
        **_PUBLISHED_BY_THE_MCP_SERVER,
        "https://auth.example.com/.well-known/oauth-authorization-server": {
            "issuer": "https://auth.example.com",
            "authorization_endpoint": "https://auth.example.com/authorize",
            "token_endpoint": "https://auth.example.com/another-token",
            "registration_endpoint": "https://auth.example.com/register",
        },
    }
    adapter = _adapter(tmp_path, published)
    before = _config(tmp_path)

    with pytest.raises(
        RegistrationRefusedError, match="publishes other sign-in endpoints"
    ):
        adapter.register_service(_MCP_NAME, _MCP_REGISTRATION)

    assert _config(tmp_path) == before


def test_an_mcp_servers_sign_in_that_leaves_its_domain_is_refused_when_nothing_is_published(
    tmp_path: Path,
) -> None:
    adapter = _adapter(tmp_path)

    with pytest.raises(RegistrationRefusedError, match=_MCP_NAME):
        adapter.register_service(
            _MCP_NAME,
            {
                **_MCP_REGISTRATION,
                "login": {
                    "url": "https://auth.example.net/authorize",
                    "flow": "mcp",
                    "flow_params": {
                        "mcpEndpoint": "https://mcp.example.com/mcp",
                        "tokenEndpoint": "https://auth.example.net/token",
                        "registrationEndpoint": "https://auth.example.net/register",
                    },
                },
            },
        )


def test_initialize_merges_minds_config_without_running_latchkey(
    tmp_path: Path,
) -> None:
    (tmp_path / "config.json").write_text('{"browser": {"executablePath": "/x"}}')
    adapter = LatchkeyAdapter(
        latchkey=Latchkey(
            latchkey_binary="/nonexistent/latchkey", latchkey_directory=tmp_path
        ),
        screen_browser=FakeScreenBrowser(),
    )

    adapter.initialize()

    config = _config(tmp_path)
    assert config["browser"] == {"executablePath": "/x"}
    assert "registeredServices" in config


_INSTALLATIONS_READ = (
    "--account octocat curl --silent --show-error"
    " https://api.github.com/user/installations?per_page=1"
)
_NOT_INSTALLED = '{"total_count": 0, "installations": []}'
_INSTALLED = '{"total_count": 1, "installations": [{"id": 7}]}'


def _github_adapter(
    tmp_path: Path, installations: list[str], screen_browser: FakeScreenBrowser
) -> LatchkeyAdapter:
    """An adapter over a stand-in ``latchkey`` that logs each invocation and answers the reads of a GitHub
    account's installations with ``installations`` in turn, the last one from then on; ``fail`` is a read GitHub
    does not answer."""
    answers = tmp_path / "installations"
    answers.write_text("".join(f"{answer}\n" for answer in installations))
    executable = tmp_path / "bin" / "latchkey"
    executable.parent.mkdir()
    executable.write_text(
        "#!/bin/sh\n"
        f'printf "%s\\n" "$*" >> "{tmp_path / "argv.log"}"\n'
        'case "$1 $2" in\n'
        "  '--account octocat')\n"
        f'    reads=$(grep -c " curl " "{tmp_path / "argv.log"}")\n'
        f'    answer=$(sed -n "${{reads}}p" "{answers}")\n'
        f'    [ -n "$answer" ] || answer=$(tail -n 1 "{answers}")\n'
        '    [ "$answer" = fail ] && { echo "curl: (6) Could not resolve host" >&2; exit 6; }\n'
        '    echo "$answer" ;;\n'
        "  'auth clear')\n"
        '    [ ! -e "$LATCHKEY_DIRECTORY/locked" ] || { echo "Error: the store is locked" >&2; exit 1; } ;;\n'
        "esac\n"
    )
    executable.chmod(0o755)
    directory = tmp_path / "latchkey"
    directory.mkdir()
    return LatchkeyAdapter(
        latchkey=Latchkey(
            latchkey_binary=str(executable), latchkey_directory=directory
        ),
        screen_browser=screen_browser,
        installation_poll_interval_seconds=0.01,
    )


def _invocations(tmp_path: Path) -> list[str]:
    return (tmp_path / "argv.log").read_text().splitlines()


def test_an_account_whose_app_is_installed_already_is_not_waited_for_and_opens_no_page(
    tmp_path: Path,
) -> None:
    screen_browser = FakeScreenBrowser()
    adapter = _github_adapter(tmp_path, [_INSTALLED], screen_browser)

    outcome = adapter.wait_for_github_app_installation("octocat", 60.0)

    assert outcome == GithubAppInstallationOutcome.INSTALLED
    # The installations are read as the account, through latchkey.
    assert _invocations(tmp_path) == [_INSTALLATIONS_READ]
    assert screen_browser.opened_urls == []


def test_the_apps_page_is_shown_on_the_screen_until_the_app_is_installed(
    tmp_path: Path,
) -> None:
    screen_browser = FakeScreenBrowser()
    adapter = _github_adapter(
        tmp_path, [_NOT_INSTALLED, _NOT_INSTALLED, _INSTALLED], screen_browser
    )

    outcome = adapter.wait_for_github_app_installation("octocat", 60.0)

    assert outcome == GithubAppInstallationOutcome.INSTALLED
    assert _invocations(tmp_path) == [_INSTALLATIONS_READ] * 3
    assert screen_browser.opened_urls == ["https://github.com/apps/imbue-studio"]
    # The page's browser is closed once the wait is over.
    assert screen_browser.close_count == 1
    assert screen_browser.is_open is False


def test_an_app_that_is_not_installed_in_time_ends_the_wait_and_closes_its_page(
    tmp_path: Path,
) -> None:
    screen_browser = FakeScreenBrowser()
    adapter = _github_adapter(tmp_path, [_NOT_INSTALLED], screen_browser)

    outcome = adapter.wait_for_github_app_installation("octocat", 0.05)

    assert outcome == GithubAppInstallationOutcome.NOT_INSTALLED
    assert screen_browser.opened_urls == ["https://github.com/apps/imbue-studio"]
    assert screen_browser.is_open is False


def test_an_app_is_waited_for_even_when_no_browser_takes_its_page(
    tmp_path: Path,
) -> None:
    screen_browser = FakeScreenBrowser(is_browser_started=False)
    adapter = _github_adapter(tmp_path, [_NOT_INSTALLED, _INSTALLED], screen_browser)

    outcome = adapter.wait_for_github_app_installation("octocat", 60.0)

    assert outcome == GithubAppInstallationOutcome.INSTALLED


def test_installations_github_does_not_answer_are_not_waited_for(
    tmp_path: Path,
) -> None:
    screen_browser = FakeScreenBrowser()
    adapter = _github_adapter(tmp_path, ["fail"], screen_browser)

    outcome = adapter.wait_for_github_app_installation("octocat", 60.0)

    assert outcome == GithubAppInstallationOutcome.NOT_CHECKED
    assert screen_browser.opened_urls == []


def test_a_sigterm_ends_the_wait_for_the_app_and_not_the_program(
    tmp_path: Path,
) -> None:
    handler_before = signal.getsignal(signal.SIGTERM)
    # The service's cancel arrives while the app's page is on the Screen.
    screen_browser = FakeScreenBrowser(
        on_open_page=lambda: os.kill(os.getpid(), signal.SIGTERM)
    )
    adapter = _github_adapter(tmp_path, [_NOT_INSTALLED], screen_browser)

    outcome = adapter.wait_for_github_app_installation("octocat", 60.0)

    assert outcome == GithubAppInstallationOutcome.CANCELLED
    assert screen_browser.is_open is False
    # Outside the wait a SIGTERM ends the program as before.
    assert signal.getsignal(signal.SIGTERM) == handler_before


def test_clearing_an_account_removes_that_one_account_from_the_store(
    tmp_path: Path,
) -> None:
    adapter = _github_adapter(tmp_path, [_INSTALLED], FakeScreenBrowser())

    assert adapter.clear_account("github", "octocat") == (True, "")

    assert _invocations(tmp_path) == ["auth clear -y github --account octocat"]


def test_an_account_latchkey_cannot_clear_is_answered_with_its_reason(
    tmp_path: Path,
) -> None:
    adapter = _github_adapter(tmp_path, [_INSTALLED], FakeScreenBrowser())
    (tmp_path / "latchkey" / "locked").write_text("")

    is_cleared, detail = adapter.clear_account("github", "octocat")

    assert is_cleared is False
    assert detail == "Error: the store is locked"


def test_the_runner_answers_what_the_command_printed_and_how_it_exited(
    tmp_path: Path,
) -> None:
    script = tmp_path / "latchkey"
    script.write_text('#!/bin/sh\necho "$1 $KEY"; echo oops >&2; exit 3\n')
    script.chmod(0o755)

    finished = SubprocessLatchkeyRunner().run((str(script), "auth"), {"KEY": "k"})

    assert finished.returncode == 3
    assert finished.stdout == "auth k\n"
    assert finished.stderr == "oops\n"


def test_the_runner_names_a_binary_it_cannot_start(tmp_path: Path) -> None:
    with pytest.raises(MissingMaterialError, match="no-such-latchkey"):
        SubprocessLatchkeyRunner().run((str(tmp_path / "no-such-latchkey"),), {})
