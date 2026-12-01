import json
import os
import re
import signal
import subprocess
import sys
from contextlib import ExitStack
from datetime import datetime, timezone
from pathlib import Path

import httpx2
import pytest
from click.testing import CliRunner
from flask import Flask
from flask.testing import FlaskClient
from imbue.mngr.utils.polling import wait_for
from imbue.mngr_latchkey.core import STUDIO_GITHUB_APP_CLIENT_ID
from pydantic import SecretStr

from auth_sandbox.cli import (
    await_claim_command,
    render_config_command,
    service_command,
    sign_in_command,
)
from auth_sandbox.environment import sandbox_identity, sign_in_environment
from auth_sandbox.mock_latchkey_test import FakeScreenProbe
from auth_sandbox.primitives import CHROME_ORIGIN_ENV_VAR, LATCHKEY_BINARY_ENV_VAR
from auth_sandbox.runtime_files import SandboxPaths
from auth_sandbox.serving import serve_in_background
from auth_sandbox.session import SessionSettings
from auth_sandbox.sign_in import SignInOutcome, read_outcome
from auth_sandbox.sign_in_program import EXIT_FAILED, EXIT_MISSING_MATERIAL
from auth_sandbox.sign_in_session import SandboxSession, SignInState
from auth_sandbox.template_config import render_template_config
from auth_sandbox.testing import (
    CHROME_ORIGIN,
    CONTROL_TOKEN,
    GITHUB_APP_LISTING,
    LATCHKEY_KEY,
    REAL_SIGN_IN_COMMAND,
    SIGN_IN_WAIT_SECONDS,
    SLACK_LISTING,
    SLACK_SERVICE_INFO,
    bearer,
    build_service_app,
    claim,
    is_process_gone,
    put_session,
    sign_in_body,
    wait_for_a_shown_page,
    wait_for_sign_in_to_end,
    write_fake_latchkey_browser_modules,
)

_NO_SETTINGS = '{"fingerprint_seed": null, "timezone": null}'
# The line the service logs once it listens. A log line is coloured where the
# logger takes its stream for a terminal, as it does in CI, so the port is read
# by its digits and not by where the line ends.
_SERVING_LINE = re.compile(r"Serving at 127\.0\.0\.1:(\d+)")
_AWS_INFO = {"type": "built-in", "authOptions": ["set"], "credentials": {}}
_GITHUB_INFO = {
    "type": "built-in",
    "authOptions": ["browser", "set"],
    "credentials": {},
}
_INSTALLATIONS_READ = (
    "--account octocat curl --silent --show-error"
    " https://api.github.com/user/installations?per_page=1"
)
_SIGN_IN_BROWSER = Path("/opt/auth-sandbox/sign-in-browser.sh")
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
    installations: str = "exit 0",
) -> Path:
    """A stand-in ``latchkey`` that logs each invocation (and whether the store held a browser state then) and
    answers ``services info``, ``auth list``, ``auth browser`` and a read of the account octocat's GitHub app
    installations as told."""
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
        f"  '--account octocat') {installations} ;;\n"
        "esac\n"
    )
    executable.chmod(0o755)
    return executable


def _invocations(tmp_path: Path) -> list[str]:
    return (tmp_path / "argv.log").read_text().splitlines()


def _sign_in(
    paths: SandboxPaths, latchkey: Path | str, *options: str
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
        env={**dict.fromkeys(sign_in_variables), "LATCHKEY_GATEWAY": None},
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


def _github_stub_latchkey(tmp_path: Path, installation_count: int) -> Path:
    """A stand-in ``latchkey`` whose GitHub sign-in stores the account octocat with the GitHub app's tokens, and
    which answers that account's installations with ``installation_count``. Stand-ins for the modules a page is
    shown with are beside it, recording to ``screen-page.jsonl``."""
    latchkey = _stub_latchkey(
        tmp_path,
        f"echo '{json.dumps(_GITHUB_INFO)}'",
        auth_list=json.dumps(GITHUB_APP_LISTING),
        installations=f"echo '{json.dumps({'total_count': installation_count})}'",
    )
    write_fake_latchkey_browser_modules(latchkey.parent, tmp_path / "screen-page.jsonl")
    return latchkey


def _booted(paths: SandboxPaths) -> None:
    """The template config the boot script copies into the sandbox's latchkey directory."""
    (paths.latchkey_directory / "config.json").write_text(
        render_template_config(_SIGN_IN_BROWSER, datetime.now(timezone.utc))
    )


def test_a_github_sign_in_authorizes_the_app_in_latchkeys_own_browser_and_reads_its_installations(
    tmp_path: Path, sandbox_paths: SandboxPaths
) -> None:
    _installed_session(sandbox_paths)
    latchkey = _github_stub_latchkey(tmp_path, installation_count=1)

    exit_code, outcome, _ = _sign_in(sandbox_paths, latchkey, "github")

    assert exit_code == 0
    assert outcome == SignInOutcome(is_signed_in=True, account="octocat", detail=None)
    described, prepared, signed_in, listed, installations = _invocations(tmp_path)
    assert described == "services info github --offline [absent]"
    # The GitHub app Imbue Studio provides is registered first, so the sign-in authorizes it.
    assert prepared.startswith("auth prepare github {")
    preparation = json.loads(
        prepared.removeprefix("auth prepare github ").removesuffix(" [absent]")
    )
    assert preparation["clientId"] == STUDIO_GITHUB_APP_CLIENT_ID
    # The browser latchkey drives on the Screen: a sandbox has no system browser, and none is asked for.
    assert signed_in == "auth browser github --strict [absent]"
    assert listed == "auth list --offline [absent]"
    assert installations == f"{_INSTALLATIONS_READ} [absent]"
    # The app is installed, so its page is never shown.
    assert not (tmp_path / "screen-page.jsonl").exists()


def test_a_github_sign_in_whose_time_is_up_fails_without_its_app_and_removes_the_account(
    tmp_path: Path, sandbox_paths: SandboxPaths, node_binary: str
) -> None:
    _installed_session(sandbox_paths)
    _booted(sandbox_paths)
    latchkey = _github_stub_latchkey(tmp_path, installation_count=0)
    # A claim that is over leaves the sign-in no time to wait for the app.
    claim_file = tmp_path / "auth-sandbox-claim.json"
    claim_file.write_text(
        json.dumps(
            {
                "control_token_sha256": "fedcba9876543210" * 4,
                "screen_token_sha256": "0123456789abcdef" * 4,
                "expires_at": 1,
            }
        )
    )

    exit_code, outcome, _ = _sign_in(
        sandbox_paths, latchkey, "github", "--claim-file", str(claim_file)
    )

    assert exit_code == EXIT_FAILED
    assert outcome == SignInOutcome(
        is_signed_in=False,
        account=None,
        detail=(
            "The Imbue Studio GitHub app was not installed for 'octocat' in time. Install it at"
            " https://github.com/apps/imbue-studio and sign in again."
        ),
    )
    # The app's page was shown in the sandbox's sign-in browser, and its browser is gone with the wait.
    launched, shown = wait_for_a_shown_page(tmp_path / "screen-page.jsonl")
    assert launched["options"] == {
        "browserStatePath": str(sandbox_paths.latchkey_browser_state_path),
        "executablePath": str(_SIGN_IN_BROWSER),
    }
    assert shown["url"] == "https://github.com/apps/imbue-studio"
    script_pid = launched["pid"]
    assert isinstance(script_pid, int)
    assert is_process_gone(script_pid)
    assert (
        _invocations(tmp_path)[-1] == "auth clear -y github --account octocat [absent]"
    )


def _real_session(paths: SandboxPaths, latchkey: Path) -> SandboxSession:
    return SandboxSession(
        paths=paths,
        sign_in_command=REAL_SIGN_IN_COMMAND,
        base_environment={**os.environ, LATCHKEY_BINARY_ENV_VAR: str(latchkey)},
        stop_grace_seconds=1.0,
    )


def _client(session: SandboxSession, paths: SandboxPaths) -> FlaskClient:
    claim(paths, CONTROL_TOKEN)
    return build_service_app(session, paths, FakeScreenProbe()).test_client()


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


def test_cancelling_a_github_sign_in_that_waits_for_its_app_closes_the_apps_page_and_removes_the_account(
    tmp_path: Path, sandbox_paths: SandboxPaths, node_binary: str
) -> None:
    _booted(sandbox_paths)
    latchkey = _github_stub_latchkey(tmp_path, installation_count=0)
    # The program ends by itself once it is told to stop, well within the time it is given here.
    session = SandboxSession(
        paths=sandbox_paths,
        sign_in_command=REAL_SIGN_IN_COMMAND,
        base_environment={**os.environ, LATCHKEY_BINARY_ENV_VAR: str(latchkey)},
        stop_grace_seconds=SIGN_IN_WAIT_SECONDS,
    )
    client = _client(session, sandbox_paths)
    put_session(client)
    try:
        client.post(
            "/sign-in",
            json=sign_in_body(service="github"),
            headers=bearer(CONTROL_TOKEN),
        )
        launched, shown = wait_for_a_shown_page(tmp_path / "screen-page.jsonl")
        assert shown["url"] == "https://github.com/apps/imbue-studio"
        assert launched["key"] == LATCHKEY_KEY
        script_pid = launched["pid"]
        assert isinstance(script_pid, int)
        assert not is_process_gone(script_pid)
        assert session.sign_in_status().state == SignInState.RUNNING

        cancelled = client.post("/sign-in/cancel", headers=bearer(CONTROL_TOKEN))

        assert cancelled.status_code == 200
        assert session.sign_in_status().state == SignInState.CANCELLED
        assert is_process_gone(script_pid)
        # The program removed the account before it went, so the owner may sign in as another one here.
        assert _invocations(tmp_path)[-1].startswith(
            "auth clear -y github --account octocat "
        )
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
        with subprocess.Popen(
            [
                *_REAL_SERVICE_COMMAND,
                "--port",
                "0",
                "--runtime-dir",
                str(sandbox_paths.runtime_dir),
                "--screen-health-url",
                f"http://127.0.0.1:{screen_server.port}/health",
            ],
            env={**os.environ, CHROME_ORIGIN_ENV_VAR: CHROME_ORIGIN},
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
                url = f"http://127.0.0.1:{port}"

                health = httpx2.get(f"{url}/health")
                assert health.status_code == 200
                assert health.json() == {}
                unclaimed = httpx2.get(f"{url}/sign-in", headers=bearer(CONTROL_TOKEN))
                assert unclaimed.status_code == 401

                the_screen.close()
                without_screen = httpx2.get(f"{url}/health")
                assert without_screen.status_code == 503
                assert without_screen.json() == {}

                process.send_signal(signal.SIGTERM)
                assert (
                    process.wait(timeout=SIGN_IN_WAIT_SECONDS) == 128 + signal.SIGTERM
                )
            finally:
                process.kill()
                process.wait()
