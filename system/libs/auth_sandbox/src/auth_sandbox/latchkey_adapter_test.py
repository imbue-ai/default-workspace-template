import json
from datetime import datetime, timezone
from pathlib import Path

import pytest
from imbue.mngr_latchkey.core import Latchkey
from pydantic import JsonValue

from auth_sandbox.errors import MissingMaterialError, RegistrationRefusedError
from auth_sandbox.latchkey_adapter import LatchkeyAdapter, SubprocessLatchkeyRunner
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
        )
    )

    adapter.initialize()

    config = _config(tmp_path)
    assert config["browser"] == {"executablePath": "/x"}
    assert "registeredServices" in config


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
