"""Tests for the chat app's entry point: the CLI args and the state they build."""

from pathlib import Path

import pytest

from imbue.chat.accounts import index_path
from imbue.chat.chat_settings import ChatSettings
from imbue.chat.chat_settings import FastModeMode
from imbue.chat.chat_settings import SETTINGS_FILENAME
from imbue.chat.config import Config
from imbue.chat.main import MANIFEST_PATH
from imbue.chat.main import _parse_args
from imbue.chat.main import _reconcile_account_store
from imbue.chat.main import build_application
from imbue.chat.main import build_production_state
from imbue.chat.message_stamps import STAMPS_FILENAME
from imbue.chat.primitives import ChatId
from imbue.chat.secret_requests import SECRET_REQUESTS_DIRNAME
from imbue.chat.state import ChatAppState
from imbue.chat.state import state_of


def _built_state(argv: list[str]) -> ChatAppState:
    return state_of(build_application(Config(), _parse_args(argv)))


def test_build_application_defaults_have_no_filters() -> None:
    """With no CLI filter args, the app carries no provider/include/exclude filters."""
    state = _built_state([])
    try:
        assert state.provider_names is None
        assert state.include_filters == ()
        assert state.exclude_filters == ()
    finally:
        state.shutdown()


def test_build_application_threads_filters_through() -> None:
    """CLI filter args reach the app's state as provider/include/exclude filters."""
    state = _built_state(
        [
            "--provider",
            "local",
            "--include",
            'state == "RUNNING"',
            "--exclude",
            'name == "test"',
        ]
    )
    try:
        assert state.provider_names == ("local",)
        assert state.include_filters == ('state == "RUNNING"',)
        assert state.exclude_filters == ('name == "test"',)
    finally:
        state.shutdown()


def test_registration_defaults_to_the_manifest_and_is_skippable() -> None:
    """A plain boot registers the chat's manifest; ``--no-register`` is for a throwaway boot."""
    assert _parse_args([]).manifest == MANIFEST_PATH
    assert _parse_args([]).no_register is False
    assert _parse_args(["--no-register"]).no_register is True


def test_preflight_is_off_by_default_and_a_flag_of_its_own() -> None:
    """``--preflight`` is the update apply's throwaway boot; a plain boot never takes it."""
    assert _parse_args([]).preflight is False
    assert _parse_args(["--preflight"]).preflight is True


def test_chat_writes_land_in_the_configured_data_dir(tmp_path: Path) -> None:
    """The chat's data directory is the config's: a secondary chat pointed at a scratch copy writes nowhere else."""
    state = build_production_state(Config(chat_data_dir=tmp_path / "scratch"), is_secondary=True)
    try:
        state.agent_manager.record_message_sent(ChatId("agent-stamped"))
        state.chat_settings.write(ChatSettings(fast_mode_default=FastModeMode.ON))
        filed = state.secret_requests.file_request("agent-stamped", "scratch-probe", ["PROBE_TOKEN"], "r")
        assert (tmp_path / "scratch" / STAMPS_FILENAME).exists()
        assert (tmp_path / "scratch" / SETTINGS_FILENAME).exists()
        assert (tmp_path / "scratch" / SECRET_REQUESTS_DIRNAME / f"{filed.request.request_id}.json").exists()
    finally:
        state.shutdown()


@pytest.mark.skipif(
    not Path("/proc").is_dir(), reason="boot reaps sign-in processes through /proc before it reads the index"
)
def test_boot_survives_an_account_index_that_is_not_utf8() -> None:
    """supervisord restarts a chat that dies at boot, forever, and the chat is the only UI that can fix the index."""
    path = index_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    unreadable = b'{"version": 2, "accounts": [\xff\xfe]}'
    path.write_bytes(unreadable)

    _reconcile_account_store()

    assert path.read_bytes() == unreadable
