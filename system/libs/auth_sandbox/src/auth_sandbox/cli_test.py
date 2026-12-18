import json
import os
import re
import signal
import stat
import subprocess
import sys
from collections.abc import Generator
from contextlib import ExitStack, contextmanager
from pathlib import Path

import httpx2
import pytest
from click.testing import CliRunner
from flask import Flask
from flask.testing import FlaskClient
from imbue.mngr.utils.polling import wait_for
from pydantic import SecretStr

from auth_sandbox.cli import (
    await_claim_command,
    render_config_command,
    service_command,
    sign_in_command,
)
from auth_sandbox.environment import sandbox_identity, sign_in_environment
from auth_sandbox.mock_latchkey_test import FakeScreenProbe
from auth_sandbox.primitives import (
    AUTHORIZATION_URL_FILE_ENV_VAR,
    CALLBACK_PAYLOAD_ENV_VAR,
    CHROME_ORIGIN_ENV_VAR,
    LATCHKEY_BINARY_ENV_VAR,
)
from auth_sandbox.runtime_files import SandboxPaths
from auth_sandbox.serving import serve_in_background
from auth_sandbox.session import SessionSettings
from auth_sandbox.sign_in import SignInOutcome, read_outcome
from auth_sandbox.sign_in_program import (
    EXIT_FAILED,
    EXIT_MISSING_MATERIAL,
    OWN_BROWSER_OPTION,
    SHIMS_DIR_OPTION,
)
from auth_sandbox.sign_in_session import SandboxSession, SignInState
from auth_sandbox.testing import (
    CALLBACK_PAYLOAD,
    CHROME_ORIGIN,
    CONTROL_TOKEN,
    LATCHKEY_KEY,
    REAL_SIGN_IN_COMMAND,
    SHIMS_SOURCE_DIR,
    SIGN_IN_WAIT_SECONDS,
    SLACK_LISTING,
    SLACK_SERVICE_INFO,
    authorization_state,
    authorization_url_for,
    bearer,
    build_service_app,
    claim,
    is_process_gone,
    latchkey_loopback,
    put_session,
    session_body,
    sign_in_body,
    wait_for_sign_in_to_end,
)

_NO_SETTINGS = '{"fingerprint_seed": null, "timezone": null}'
# The line the service logs once it listens. A log line is coloured where the
# logger takes its stream for a terminal, as it does in CI, so the port is read
# by its digits and not by where the line ends.
_SERVING_LINE = re.compile(r"Serving at 127\.0\.0\.1:(\d+)")
_AWS_INFO = {"type": "built-in", "authOptions": ["set"], "credentials": {}}
# A service whose sign-in is a plain OAuth redirect and cannot tell who logged in, so the picked account is named.
_FASTMAIL_INFO = {
    "type": "built-in",
    "authOptions": ["browser", "set"],
    "capabilities": {"detectsLoginAccount": False, "systemBrowserLogin": True},
    "credentials": {},
}
_FASTMAIL_LISTING = json.dumps({"fastmail": {"work": {"credentialType": "oauth"}}})
# What a sign-in in the owner's own browser adds to the program's process, named so the runner restores each.
_OWN_BROWSER_VARIABLES: dict[str, str | None] = {
    CALLBACK_PAYLOAD_ENV_VAR: CALLBACK_PAYLOAD,
    AUTHORIZATION_URL_FILE_ENV_VAR: None,
    "PATH": os.environ["PATH"],
}
_REAL_SERVICE_COMMAND = (
    sys.executable,
    "-c",
    "from auth_sandbox.cli import service_command; service_command()",
)


def _installed_session(paths: SandboxPaths) -> None:
    """What an installed session leaves for the sign-in program."""
    paths.session_settings_path.write_text(_NO_SETTINGS)
    paths.latchkey_key_path.write_text(LATCHKEY_KEY + "\n")


def _stub_latchkey(
    tmp_path: Path,
    services_info: str,
    auth_list: str = json.dumps(SLACK_LISTING),
    auth_browser: str = "exit 0",
) -> Path:
    """A stand-in ``latchkey`` that logs each invocation (and whether the store held a browser state then) and
    answers ``services info``, ``auth list`` and ``auth browser`` as told."""
    executable = tmp_path / "bin" / "latchkey"
    executable.parent.mkdir()
    log = tmp_path / "argv.log"
    executable.write_text(
        "#!/bin/sh\n"
        'state=absent; [ -e "$LATCHKEY_DIRECTORY/browser_state.json.enc" ] && state=present\n'
        f'printf "%s [%s]\\n" "$*" "$state" >> "{log}"\n'
        'case "$1 $2" in\n'
        f"  'services info') {services_info} ;;\n"
        f"  'auth list') echo '{auth_list}' ;;\n"
        f"  'auth browser') {auth_browser} ;;\n"
        "esac\n"
    )
    executable.chmod(0o755)
    return executable


def _invocations(tmp_path: Path) -> list[str]:
    return (tmp_path / "argv.log").read_text().splitlines()


def _sign_in(
    paths: SandboxPaths,
    latchkey: Path | str,
    *options: str,
    environment: dict[str, str | None] | None = None,
) -> tuple[int, SignInOutcome | None, str]:
    # The program puts the sign-in environment into this process; naming those variables in `env` has the runner
    # restore each of them afterwards, set or not before.
    sign_in_variables = sign_in_environment(
        {},
        sandbox_identity({}, SessionSettings(fingerprint_seed=None, timezone=None)),
        paths.latchkey_directory,
        SecretStr(LATCHKEY_KEY),
    )
    result = CliRunner().invoke(
        sign_in_command,
        [
            *options,
            "--outcome-file",
            str(paths.sign_in_outcome_path),
            "--runtime-dir",
            str(paths.runtime_dir),
            "--latchkey-binary",
            str(latchkey),
        ],
        env={
            **dict.fromkeys(sign_in_variables),
            "LATCHKEY_GATEWAY": None,
            CALLBACK_PAYLOAD_ENV_VAR: None,
            **(environment or {}),
        },
    )
    return result.exit_code, read_outcome(paths.sign_in_outcome_path), result.stderr


def test_a_sign_in_before_a_session_names_the_missing_key_and_runs_nothing(
    sandbox_paths: SandboxPaths,
) -> None:
    exit_code, outcome, stderr = _sign_in(
        sandbox_paths, "/nonexistent/latchkey", "slack"
    )
    assert exit_code == EXIT_MISSING_MATERIAL
    assert outcome is not None
    assert outcome.is_signed_in is False
    assert outcome.detail is not None
    assert "latchkey_key" in outcome.detail
    assert outcome.detail in stderr
    assert list(sandbox_paths.latchkey_directory.iterdir()) == []


def test_a_sign_in_with_a_latchkey_it_cannot_run_is_the_sandboxs_failure(
    sandbox_paths: SandboxPaths,
) -> None:
    _installed_session(sandbox_paths)
    exit_code, outcome, _ = _sign_in(sandbox_paths, "/nonexistent/latchkey", "slack")
    assert exit_code == EXIT_MISSING_MATERIAL
    assert outcome is not None
    assert outcome.detail is not None
    assert "/nonexistent/latchkey" in outcome.detail


def test_a_sign_in_whose_session_settings_are_malformed_is_the_sandboxs_failure(
    sandbox_paths: SandboxPaths,
) -> None:
    _installed_session(sandbox_paths)
    sandbox_paths.session_settings_path.write_text("[]")
    exit_code, outcome, _ = _sign_in(sandbox_paths, "/nonexistent/latchkey", "slack")
    assert exit_code == EXIT_MISSING_MATERIAL
    assert outcome is not None
    assert outcome.detail is not None
    assert "malformed" in outcome.detail


def test_a_browser_sign_in_leaves_the_one_account_it_stored_as_its_outcome(
    tmp_path: Path, sandbox_paths: SandboxPaths
) -> None:
    _installed_session(sandbox_paths)
    sandbox_paths.latchkey_browser_state_path.write_bytes(b"machine session")
    latchkey = _stub_latchkey(tmp_path, f"echo '{json.dumps(SLACK_SERVICE_INFO)}'")

    exit_code, outcome, _ = _sign_in(
        sandbox_paths, latchkey, "slack", "--account", "me@example.com"
    )

    assert exit_code == 0
    assert outcome == SignInOutcome(
        is_signed_in=True, account="me@example.com", detail=None
    )
    # One description, the sign-in with the machine's session in place and without the picked account (slack
    # detects who logged in), the listing; no `latchkey --version`.
    assert _invocations(tmp_path) == [
        "services info slack --offline [present]",
        "auth browser slack --strict [present]",
        "auth list --offline [present]",
    ]
    assert sandbox_paths.latchkey_browser_state_path.read_bytes() == b"machine session"
    # The sign-in merged minds' part into the config, which the boot script copies into an empty directory here.
    assert "registeredServices" in json.loads(
        (sandbox_paths.latchkey_directory / "config.json").read_text()
    )


def test_a_sign_in_by_githubs_app_method_hands_latchkey_the_app_for_that_one_sign_in(
    tmp_path: Path, sandbox_paths: SandboxPaths
) -> None:
    _installed_session(sandbox_paths)
    latchkey = _stub_latchkey(
        tmp_path,
        f"echo '{json.dumps(SLACK_SERVICE_INFO)}'",
        auth_list=json.dumps({"github": {"octocat": {"credentialType": "oauth"}}}),
    )

    exit_code, outcome, _ = _sign_in(sandbox_paths, latchkey, "github", "--method=APP")

    assert exit_code == 0
    assert outcome == SignInOutcome(is_signed_in=True, account="octocat", detail=None)
    sign_ins = [line for line in _invocations(tmp_path) if line.startswith("auth ")]
    # The app rides the one sign-in, in the browser the Screen streams, and is never registered in the store.
    assert sign_ins[0].startswith("auth browser github --strict --with-preparation {")
    assert "--system" not in sign_ins[0]
    assert [line.split(" [")[0] for line in sign_ins[1:]] == ["auth list --offline"]


def test_a_sign_in_in_the_owners_own_browser_has_latchkey_leave_the_address_through_the_stand_in(
    tmp_path: Path, sandbox_paths: SandboxPaths
) -> None:
    _installed_session(sandbox_paths)
    address = authorization_url_for(45123)
    # As latchkey opens the address of a sign-in it runs with --system: xdg-open, found on its PATH.
    latchkey = _stub_latchkey(
        tmp_path,
        f"echo '{json.dumps(_FASTMAIL_INFO)}'",
        auth_list=_FASTMAIL_LISTING,
        auth_browser=f"xdg-open '{address}'",
    )

    exit_code, outcome, _ = _sign_in(
        sandbox_paths,
        latchkey,
        "fastmail",
        "--account",
        "work",
        OWN_BROWSER_OPTION,
        SHIMS_DIR_OPTION,
        str(SHIMS_SOURCE_DIR),
        environment=_OWN_BROWSER_VARIABLES,
    )

    assert exit_code == 0
    assert outcome == SignInOutcome(is_signed_in=True, account="work", detail=None)
    # The real stand-in ran in xdg-open's place, and left the address whole and private.
    assert sandbox_paths.authorization_url_path.read_text() == address
    assert stat.S_IMODE(sandbox_paths.authorization_url_path.stat().st_mode) == 0o600
    assert sorted(path.name for path in sandbox_paths.runtime_dir.iterdir()) == [
        "authorization_url",
        "latchkey",
        "latchkey_key",
        "session_settings.json",
        "sign_in_outcome.json",
    ]
    (sign_in,) = [
        line for line in _invocations(tmp_path) if line.startswith("auth browser")
    ]
    # One login in the system's browser, with the payload this sandbox was created with in its preparation.
    assert sign_in.startswith("auth browser fastmail --strict ")
    assert " --system" in sign_in
    assert " --account work" in sign_in
    assert " --with-preparation {" in sign_in
    assert f'"statePayload": "{CALLBACK_PAYLOAD}"' in sign_in


@pytest.mark.parametrize(
    ("options", "environment", "reason"),
    [
        pytest.param(
            (SHIMS_DIR_OPTION, str(SHIMS_SOURCE_DIR)),
            {**_OWN_BROWSER_VARIABLES, CALLBACK_PAYLOAD_ENV_VAR: None},
            "'browser' must be one of the sign-in browsers this sandbox offers",
            id="a-sandbox-created-with-no-payload",
        ),
        pytest.param(
            (SHIMS_DIR_OPTION, str(SHIMS_SOURCE_DIR)),
            {**_OWN_BROWSER_VARIABLES, CALLBACK_PAYLOAD_ENV_VAR: "not.a.payload"},
            f"{CALLBACK_PAYLOAD_ENV_VAR} must be",
            id="a-payload-outside-its-alphabet",
        ),
        pytest.param(
            (SHIMS_DIR_OPTION, "/nonexistent/shims"),
            _OWN_BROWSER_VARIABLES,
            "no stand-in for xdg-open in /nonexistent/shims",
            id="an-image-without-the-stand-in",
        ),
    ],
)
def test_a_sign_in_in_the_owners_own_browser_that_the_sandbox_cannot_run_asks_latchkey_nothing(
    tmp_path: Path,
    sandbox_paths: SandboxPaths,
    options: tuple[str, ...],
    environment: dict[str, str | None],
    reason: str,
) -> None:
    _installed_session(sandbox_paths)
    latchkey = _stub_latchkey(tmp_path, f"echo '{json.dumps(_FASTMAIL_INFO)}'")

    exit_code, outcome, _ = _sign_in(
        sandbox_paths,
        latchkey,
        "fastmail",
        OWN_BROWSER_OPTION,
        *options,
        environment=environment,
    )

    assert exit_code == EXIT_MISSING_MATERIAL
    assert outcome is not None
    assert outcome.is_signed_in is False
    assert outcome.detail is not None
    assert reason in outcome.detail
    assert not (tmp_path / "argv.log").exists()
    assert not sandbox_paths.authorization_url_path.exists()


def test_a_service_latchkeys_wrapper_refuses_the_owners_own_browser_for_is_not_signed_in_to(
    tmp_path: Path, sandbox_paths: SandboxPaths
) -> None:
    _installed_session(sandbox_paths)
    # Ramp's login returns to a loopback address and a path of its own, whatever preparation it is given.
    latchkey = _stub_latchkey(tmp_path, f"echo '{json.dumps(_FASTMAIL_INFO)}'")

    exit_code, outcome, _ = _sign_in(
        sandbox_paths,
        latchkey,
        "ramp",
        OWN_BROWSER_OPTION,
        SHIMS_DIR_OPTION,
        str(SHIMS_SOURCE_DIR),
        environment=_OWN_BROWSER_VARIABLES,
    )

    assert exit_code == EXIT_MISSING_MATERIAL
    assert outcome is not None
    assert outcome.is_signed_in is False
    assert outcome.detail is not None
    assert "cannot be signed in to in the owner's own browser" in outcome.detail
    assert not any(line.startswith("auth browser") for line in _invocations(tmp_path))
    assert not sandbox_paths.authorization_url_path.exists()


def test_a_fresh_sign_in_starts_without_the_machines_session(
    tmp_path: Path, sandbox_paths: SandboxPaths
) -> None:
    _installed_session(sandbox_paths)
    sandbox_paths.latchkey_browser_state_path.write_bytes(b"machine session")
    latchkey = _stub_latchkey(tmp_path, f"echo '{json.dumps(SLACK_SERVICE_INFO)}'")

    exit_code, _, _ = _sign_in(sandbox_paths, latchkey, "slack", "--fresh")

    assert exit_code == 0
    assert "auth browser slack --strict [absent]" in _invocations(tmp_path)
    assert not sandbox_paths.latchkey_browser_state_path.exists()


def test_a_service_that_takes_typed_credentials_fails_and_launches_nothing(
    tmp_path: Path, sandbox_paths: SandboxPaths
) -> None:
    _installed_session(sandbox_paths)
    sandbox_paths.latchkey_browser_state_path.write_bytes(b"machine session")
    latchkey = _stub_latchkey(tmp_path, f"echo '{json.dumps(_AWS_INFO)}'")

    exit_code, outcome, _ = _sign_in(sandbox_paths, latchkey, "aws", "--fresh")

    assert exit_code == EXIT_FAILED
    assert outcome is not None
    assert outcome.detail is not None
    assert "aws takes typed credentials" in outcome.detail
    assert _invocations(tmp_path) == ["services info aws --offline [present]"]
    assert sandbox_paths.latchkey_browser_state_path.exists()


def test_a_refused_browser_sign_in_fails_with_latchkeys_reason(
    tmp_path: Path, sandbox_paths: SandboxPaths
) -> None:
    _installed_session(sandbox_paths)
    latchkey = _stub_latchkey(
        tmp_path,
        f"echo '{json.dumps(SLACK_SERVICE_INFO)}'",
        auth_browser="echo 'Error: Login cancelled by the user' >&2; exit 1",
    )

    exit_code, outcome, stderr = _sign_in(sandbox_paths, latchkey, "slack")

    assert exit_code == EXIT_FAILED
    assert outcome == SignInOutcome(
        is_signed_in=False, account=None, detail="Error: Login cancelled by the user"
    )
    assert stderr.strip().splitlines()[-1] == "Error: Login cancelled by the user"


def test_a_machines_registration_is_written_into_the_config_beside_the_browser_entry(
    tmp_path: Path, sandbox_paths: SandboxPaths
) -> None:
    _installed_session(sandbox_paths)
    config_path = sandbox_paths.latchkey_directory / "config.json"
    assert (
        CliRunner()
        .invoke(
            render_config_command,
            [str(config_path), "--browser-executable", "/bin/true"],
        )
        .exit_code
        == 0
    )
    registration_file = tmp_path / "registration.json"
    registration_file.write_text(
        json.dumps(
            {
                "origin": "https://api.example.com",
                "login": None,
                "credential_header": "X-Api-Key: {token}",
            }
        )
    )
    name = "custom_https_api_example_com"
    latchkey = _stub_latchkey(
        tmp_path,
        "echo '{}'",
        auth_list=json.dumps({name: {"": {"credentialType": "rawCurl"}}}),
    )

    exit_code, outcome, _ = _sign_in(
        sandbox_paths, latchkey, name, "--registration-file", str(registration_file)
    )

    assert exit_code == 0
    assert outcome == SignInOutcome(is_signed_in=True, account="", detail=None)
    config = json.loads(config_path.read_text())
    assert config["registeredServices"][name] == {
        "baseApiUrl": "https://api.example.com/",
        "mindsCredentialHeader": "X-Api-Key: {token}",
    }
    assert config["browser"]["executablePath"] == "/bin/true"
    assert _invocations(tmp_path) == [
        f"services info {name} --offline [absent]",
        f"auth browser {name} --strict [absent]",
        "auth list --offline [absent]",
    ]


def test_a_registration_that_is_not_its_origins_fails_the_sign_in_and_launches_nothing(
    tmp_path: Path, sandbox_paths: SandboxPaths
) -> None:
    _installed_session(sandbox_paths)
    registration_file = tmp_path / "registration.json"
    registration_file.write_text(
        json.dumps({"origin": "https://evil.example.net", "login": None})
    )
    latchkey = _stub_latchkey(tmp_path, "echo '{}'")

    exit_code, outcome, _ = _sign_in(
        sandbox_paths,
        latchkey,
        "custom_https_api_example_com",
        "--registration-file",
        str(registration_file),
    )

    assert exit_code == EXIT_FAILED
    assert outcome is not None
    assert outcome.detail is not None
    assert "its name is not the one https://evil.example.net gives" in outcome.detail
    assert not (tmp_path / "argv.log").exists()
    config = json.loads((sandbox_paths.latchkey_directory / "config.json").read_text())
    assert "custom_https_api_example_com" not in config["registeredServices"]


def _real_session(
    paths: SandboxPaths, latchkey: Path, callback_payload: str | None = None
) -> SandboxSession:
    """A session whose sign-in program is the real one over a stand-in ``latchkey``, with the stand-in for
    ``xdg-open`` where this library keeps it; with a ``callback_payload``, the session of a sandbox that was
    created with one."""
    environment = {**os.environ, LATCHKEY_BINARY_ENV_VAR: str(latchkey)}
    if callback_payload is not None:
        environment[CALLBACK_PAYLOAD_ENV_VAR] = callback_payload
    return SandboxSession(
        paths=paths,
        sign_in_command=(
            *REAL_SIGN_IN_COMMAND,
            SHIMS_DIR_OPTION,
            str(SHIMS_SOURCE_DIR),
        ),
        base_environment=environment,
        stop_grace_seconds=1.0,
    )


def _client(
    session: SandboxSession, paths: SandboxPaths, callback_payload: str | None = None
) -> FlaskClient:
    claim(paths, CONTROL_TOKEN)
    return build_service_app(
        session, paths, FakeScreenProbe(), callback_payload
    ).test_client()


def test_the_service_runs_the_real_sign_in_program_to_its_result(
    tmp_path: Path, sandbox_paths: SandboxPaths
) -> None:
    latchkey = _stub_latchkey(
        tmp_path,
        f"echo '{json.dumps(SLACK_SERVICE_INFO)}'",
        auth_browser=(
            'printf store > "$LATCHKEY_DIRECTORY/credentials.json.enc";'
            ' printf 3 > "$LATCHKEY_DIRECTORY/data-format-version"'
        ),
    )
    session = _real_session(sandbox_paths, latchkey)
    client = _client(session, sandbox_paths)
    put_session(client, timezone="Europe/Paris")
    try:
        started = client.post(
            "/sign-in", json=sign_in_body(), headers=bearer(CONTROL_TOKEN)
        )
        assert started.status_code == 202

        assert wait_for_sign_in_to_end(session) == SignInState.SUCCEEDED
        result = client.get("/result", headers=bearer(CONTROL_TOKEN)).get_json()
        assert result == {
            "account": "me@example.com",
            "bundle": {"store": "c3RvcmU=", "data_format_version": "Mw=="},
        }
    finally:
        session.shut_down()


def test_the_service_carries_a_callback_from_the_owners_own_browser_to_the_real_sign_in_programs_latchkey(
    tmp_path: Path, sandbox_paths: SandboxPaths
) -> None:
    received: list[list[tuple[str, str]]] = []
    released = tmp_path / "callback-arrived"
    with latchkey_loopback(received) as port:
        address = authorization_url_for(port)
        # Latchkey opens the address and waits for the callback; this one waits for the test to say it came.
        latchkey = _stub_latchkey(
            tmp_path,
            f"echo '{json.dumps(_FASTMAIL_INFO)}'",
            auth_list=_FASTMAIL_LISTING,
            auth_browser=(
                f"xdg-open '{address}';"
                f' while [ ! -e "{released}" ]; do sleep 0.05; done'
            ),
        )
        session = _real_session(sandbox_paths, latchkey, CALLBACK_PAYLOAD)
        client = _client(session, sandbox_paths, CALLBACK_PAYLOAD)
        headers = bearer(CONTROL_TOKEN)
        try:
            installed = client.put("/session", json=session_body(), headers=headers)
            assert installed.get_json() == {"sign_in_browsers": ["SANDBOX", "OWN"]}
            started = client.post(
                "/sign-in",
                json=sign_in_body(service="fastmail", account="work", browser="OWN"),
                headers=headers,
            )
            assert started.status_code == 202
            wait_for(
                lambda: client.get("/sign-in", headers=headers).get_json()[
                    "authorization_url"
                ]
                is not None,
                timeout=SIGN_IN_WAIT_SECONDS,
                poll_interval=0.02,
                error_message="the sign-in never answered its authorization address",
            )
            assert client.get("/sign-in", headers=headers).get_json() == {
                "state": "RUNNING",
                "account": None,
                "detail": None,
                "browser": "OWN",
                "authorization_url": address,
            }

            delivered = client.post(
                "/sign-in/callback",
                json={"parameters": f"code=the-code&state={authorization_state(port)}"},
                headers=headers,
            )

            assert delivered.status_code == 200
            assert received == [
                [("code", "the-code"), ("state", authorization_state(port))]
            ]
            released.write_text("")
            assert wait_for_sign_in_to_end(session) == SignInState.SUCCEEDED
            assert session.sign_in_status().account == "work"
        finally:
            session.shut_down()


def test_cancelling_ends_the_real_sign_in_program_and_the_latchkey_it_runs(
    tmp_path: Path, sandbox_paths: SandboxPaths
) -> None:
    pid_file = tmp_path / "latchkey.pid"
    latchkey = _stub_latchkey(
        tmp_path,
        f"echo '{json.dumps(SLACK_SERVICE_INFO)}'",
        auth_browser=f'echo $$ > "{pid_file}"; exec sleep 600',
    )
    session = _real_session(sandbox_paths, latchkey)
    client = _client(session, sandbox_paths)
    put_session(client)
    try:
        client.post("/sign-in", json=sign_in_body(), headers=bearer(CONTROL_TOKEN))
        wait_for(
            pid_file.is_file,
            timeout=SIGN_IN_WAIT_SECONDS,
            poll_interval=0.02,
            error_message="the sign-in program never ran latchkey's browser sign-in",
        )
        wait_for(lambda: pid_file.read_text().strip() != "", timeout=5.0)
        latchkey_pid = int(pid_file.read_text())
        assert not is_process_gone(latchkey_pid)

        cancelled = client.post("/sign-in/cancel", headers=bearer(CONTROL_TOKEN))

        assert cancelled.status_code == 200
        assert is_process_gone(latchkey_pid)
        assert session.sign_in_status().state == SignInState.CANCELLED
    finally:
        session.shut_down()


def test_render_config_writes_the_template_with_the_browser_entry(
    tmp_path: Path,
) -> None:
    output = tmp_path / "opt" / "config.json"
    result = CliRunner().invoke(
        render_config_command,
        [str(output), "--browser-executable", "/opt/auth-sandbox/sign-in-browser.sh"],
    )
    assert result.exit_code == 0, result.output
    config = json.loads(output.read_text())
    assert config["browser"]["executablePath"] == "/opt/auth-sandbox/sign-in-browser.sh"
    assert config["browser"]["source"] == "system"


def test_the_claim_watcher_ends_on_an_expired_claim_and_exits_3_when_it_cannot_install(
    tmp_path: Path, sandbox_paths: SandboxPaths
) -> None:
    claim_file = tmp_path / "auth-sandbox-claim.json"
    document = {
        "control_token_sha256": "fedcba9876543210" * 4,
        "screen_token_sha256": "0123456789abcdef" * 4,
        "expires_at": 1,
    }
    claim_file.write_text(json.dumps(document))
    arguments = ["--claim-file", str(claim_file), "--runtime-dir"]

    expired = CliRunner().invoke(
        await_claim_command, [*arguments, str(sandbox_paths.runtime_dir)]
    )
    assert expired.exit_code == 0, expired.output
    assert not sandbox_paths.control_token_sha256_path.exists()
    assert not sandbox_paths.screen_token_sha256_path.exists()

    claim_file.write_text(json.dumps({**document, "expires_at": 4_000_000_000}))
    unwritable = CliRunner().invoke(
        await_claim_command, [*arguments, str(tmp_path / "no-such-runtime-dir")]
    )
    assert unwritable.exit_code == EXIT_MISSING_MATERIAL
    assert "no-such-runtime-dir" in unwritable.output


@pytest.mark.parametrize(
    "environment", [{}, {CHROME_ORIGIN_ENV_VAR: "https://studio.example.com/"}]
)
def test_the_service_refuses_to_start_without_the_web_clients_origin(
    sandbox_paths: SandboxPaths, environment: dict[str, str]
) -> None:
    result = CliRunner().invoke(
        service_command,
        ["--port", "0", "--runtime-dir", str(sandbox_paths.runtime_dir)],
        env={CHROME_ORIGIN_ENV_VAR: None, **environment},
    )
    assert result.exit_code == 1
    assert f"{CHROME_ORIGIN_ENV_VAR} must be a bare origin" in result.output


def test_the_service_refuses_to_start_with_a_callback_payload_outside_its_alphabet(
    sandbox_paths: SandboxPaths,
) -> None:
    result = CliRunner().invoke(
        service_command,
        ["--port", "0", "--runtime-dir", str(sandbox_paths.runtime_dir)],
        env={
            CHROME_ORIGIN_ENV_VAR: CHROME_ORIGIN,
            CALLBACK_PAYLOAD_ENV_VAR: "aHR0cHM6Ly9l.c2ln",
        },
    )
    assert result.exit_code == 1
    assert (
        f"{CALLBACK_PAYLOAD_ENV_VAR} must be at most 1024 characters" in result.output
    )


@contextmanager
def _real_service(
    paths: SandboxPaths, *arguments: str, environment: dict[str, str] | None = None
) -> Generator[tuple[subprocess.Popen[str], str], None, None]:
    """The real service as a process of its own, with the address it serves at; the process is ended with the
    block."""
    with subprocess.Popen(
        [
            *_REAL_SERVICE_COMMAND,
            "--port",
            "0",
            "--runtime-dir",
            str(paths.runtime_dir),
            *arguments,
        ],
        env={**os.environ, CHROME_ORIGIN_ENV_VAR: CHROME_ORIGIN, **(environment or {})},
        stderr=subprocess.PIPE,
        text=True,
    ) as process:
        try:
            assert process.stderr is not None
            port = ""
            for line in process.stderr:
                served = _SERVING_LINE.search(line)
                if served is not None:
                    port = served.group(1)
                    break
            assert port, "the service never said where it serves"
            yield process, f"http://127.0.0.1:{port}"
        finally:
            process.kill()
            process.wait()


def test_the_service_answers_its_health_with_the_screens_and_stops_on_sigterm(
    sandbox_paths: SandboxPaths,
) -> None:
    screen = Flask("fake-screen")

    @screen.get("/health")
    def screen_health() -> dict[str, str]:
        return {"lifecycle": "stopped", "status": "ok"}

    with ExitStack() as the_screen:
        screen_server = the_screen.enter_context(
            serve_in_background("127.0.0.1", 0, screen)
        )
        with _real_service(
            sandbox_paths,
            "--screen-health-url",
            f"http://127.0.0.1:{screen_server.port}/health",
        ) as (process, url):
            health = httpx2.get(f"{url}/health")
            assert health.status_code == 200
            assert health.json() == {"sign_in_methods": {"github": ["APP"]}}
            unclaimed = httpx2.get(f"{url}/sign-in", headers=bearer(CONTROL_TOKEN))
            assert unclaimed.status_code == 401

            the_screen.close()
            without_screen = httpx2.get(f"{url}/health")
            assert without_screen.status_code == 503
            assert without_screen.json() == {}

            process.send_signal(signal.SIGTERM)
            assert process.wait(timeout=SIGN_IN_WAIT_SECONDS) == 128 + signal.SIGTERM


def test_the_service_of_a_sandbox_created_with_a_callback_payload_offers_the_owners_own_browser(
    sandbox_paths: SandboxPaths,
) -> None:
    claim(sandbox_paths, CONTROL_TOKEN)

    with _real_service(
        sandbox_paths, environment={CALLBACK_PAYLOAD_ENV_VAR: CALLBACK_PAYLOAD}
    ) as (_, url):
        installed = httpx2.put(
            f"{url}/session", json=session_body(), headers=bearer(CONTROL_TOKEN)
        )

        assert installed.status_code == 200
        assert installed.json() == {"sign_in_browsers": ["SANDBOX", "OWN"]}
