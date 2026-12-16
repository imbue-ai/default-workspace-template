"""The Grok lane's sign-in: `grok login` on the account folder, read from the screens grok 2.0.13 printed."""

import json
import os
from pathlib import Path
from typing import Final

import pytest

from imbue.chat.accounts import accounts_root
from imbue.chat.accounts import harness_for
from imbue.chat.accounts import read_index
from imbue.chat.harnesses.auth_flows import AuthFlowService
from imbue.chat.harnesses.auth_flows import FlowError
from imbue.chat.harnesses.auth_flows import FlowShape
from imbue.chat.harnesses.auth_flows import FlowState
from imbue.chat.harnesses.harness_type import HarnessType
from imbue.chat.harnesses.signed_in import SignedIn
from imbue.chat.testing import FakePexpectProcess
from imbue.chat.testing import put_stand_in_cli_on_path

_SCREENS: Final[dict[str, str]] = json.loads((Path(__file__).parent / "fixtures" / "sign_in_screens.json").read_text())
_LOGIN_URL: Final = (
    "https://cursor.com/loginDeepControl?challenge=CHALLENGE&uuid=00000000-0000-0000-0000-000000000000"
    "&mode=login&redirectTarget=cli&surface=grok-build"
)
# The words grok 2.0.13 carries for a finished sign-in. No sign-in was approved for the captures, so this line is
# the binary's own string rather than a recorded screen.
_SIGNED_IN_LINE: Final = "Signed in as someone@example.com\r\n"


def _service(tmp_path: Path, process: FakePexpectProcess, probe_answer: SignedIn = SignedIn.YES) -> AuthFlowService:
    return AuthFlowService.create(
        home=tmp_path,
        work_dir=tmp_path / "work",
        spawner=lambda *_a, **_k: process,
        probe=lambda *_a: probe_answer,
    )


def _finished_login(output: str, exitstatus: int) -> FakePexpectProcess:
    process = FakePexpectProcess([(0, "")], drain_chunks=[_SCREENS["login"], output], exitstatus=exitstatus)
    process.exit()
    return process


def test_grok_login_shows_its_page_and_asks_for_nothing_back(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The real PTY path on grok's screen, from a stand-in that prints it and logs what it was started with."""
    env_log = tmp_path / "grok-env.log"
    screen = tmp_path / "grok-login-screen.txt"
    screen.write_text(_SCREENS["login"])
    argv_log = put_stand_in_cli_on_path(
        tmp_path,
        "grok",
        f"""for name in GROK_AUTH_PATH GROK_HOME GROK_SIGN_IN_CHOOSER NO_OPEN_BROWSER XAI_API_KEY CURSOR_API_KEY; do
  printf '%s=%s\\n' "$name" "$(printenv "$name" || echo unset)" >> "{env_log}"
done
cat "{screen}"
exec sleep 60""",
        monkeypatch,
    )
    monkeypatch.setenv("XAI_API_KEY", "xai-the-servers-own")
    monkeypatch.setenv("CURSOR_API_KEY", "the-servers-own")
    work_dir = tmp_path / "workspace"
    work_dir.mkdir()
    service = AuthFlowService.create(home=tmp_path, work_dir=work_dir, probe=lambda *_a: SignedIn.YES)

    started = service.start("grok", "cursor")

    assert (started.shape, started.url, started.code, started.relay_url) == (
        FlowShape.URL_THEN_WAIT,
        _LOGIN_URL,
        None,
        None,
    )
    assert service.poll(started.flow_id).state is FlowState.PENDING
    with pytest.raises(FlowError):
        service.submit_code(started.flow_id, "123456")
    (account_dir,) = (path for path in accounts_root(tmp_path).iterdir() if path.is_dir())
    service.abort(started.flow_id)
    assert argv_log.read_text().splitlines() == ["login"]
    assert env_log.read_text().splitlines() == [
        f"GROK_AUTH_PATH={account_dir / 'auth.json'}",
        f"GROK_HOME={account_dir}",
        "GROK_SIGN_IN_CHOOSER=false",
        "NO_OPEN_BROWSER=1",
        "XAI_API_KEY=unset",
        "CURSOR_API_KEY=unset",
    ]


def test_grok_login_still_waiting_at_the_sign_in_deadline_is_ended_and_its_folder_removed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A page that went away mid-sign-in without its abort leaves `grok login` to the flow's deadline."""
    pid_file = tmp_path / "grok-login.pid"
    screen = tmp_path / "grok-login-screen.txt"
    screen.write_text(_SCREENS["login"])
    put_stand_in_cli_on_path(tmp_path, "grok", f'echo $$ > "{pid_file}"\ncat "{screen}"\nexec sleep 60', monkeypatch)
    work_dir = tmp_path / "workspace"
    work_dir.mkdir()
    service = AuthFlowService.create(home=tmp_path, work_dir=work_dir, probe=lambda *_a: SignedIn.YES)
    started = service.start("grok", "cursor")
    login_pid = int(pid_file.read_text())
    session = service._session
    assert session is not None and session.timer is not None
    assert session.timer.interval == 900.0

    session.timer.function(*session.timer.args)

    status = service.poll(started.flow_id)
    assert (status.state, status.detail) == (
        FlowState.FAILED,
        "The sign-in timed out. Start over to get a fresh link.",
    )
    with pytest.raises(ProcessLookupError):
        os.kill(login_pid, 0)
    assert not any(path.is_dir() for path in accounts_root(tmp_path).iterdir())


def test_grok_finishing_its_sign_in_commits_a_grok_account(tmp_path: Path) -> None:
    service = _service(tmp_path, _finished_login(_SIGNED_IN_LINE, 0), probe_answer=SignedIn.NO)
    started = service.start("grok", "cursor")

    assert service.poll(started.flow_id).state is FlowState.OK
    (account,) = read_index(tmp_path).accounts
    assert (account.lane, harness_for(account)) == ("grok", HarnessType.GROK)


def test_grok_saying_its_sign_in_failed_fails_the_flow_with_its_reason(tmp_path: Path) -> None:
    """The flow says Grok did not accept the sign-in, and keeps Grok's own words for "See details"."""
    failure = _SCREENS["login_server_unreachable"].removeprefix(_SCREENS["login"])
    service = _service(tmp_path, _finished_login(failure, 1))
    started = service.start("grok", "cursor")

    status = service.poll(started.flow_id)

    assert (status.state, status.detail) == (
        FlowState.FAILED,
        "Grok didn't accept that sign-in. If it fails again, use a different provider.",
    )
    assert "couldn't reach the sign-in server. Check your connection and try again." in (status.details or "")
    assert read_index(tmp_path).accounts == ()
