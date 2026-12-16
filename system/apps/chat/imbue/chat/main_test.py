"""Tests for the chat app's entry point: the CLI args, the state they build, and boot's account reconcile."""

import importlib.metadata
import json
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any
from typing import Final

import pytest
from ai_integration.account_index import UnreadableAccountIndexError
from ai_integration.testing import UNREADABLE_INDEX_CONTENTS
from loguru import logger
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

from imbue.chat.accounts import AccountError
from imbue.chat.accounts import commit_account
from imbue.chat.accounts import index_path
from imbue.chat.accounts import mint_account_dir
from imbue.chat.accounts import reconcile
from imbue.chat.accounts import regenerate_create_defaults
from imbue.chat.chat_recurrences import RecurrenceCall
from imbue.chat.chat_recurrences import RecurrenceRefusalReason
from imbue.chat.chat_recurrences import RecurrenceRefused
from imbue.chat.chat_settings import ChatSettings
from imbue.chat.chat_settings import FastModeMode
from imbue.chat.chat_settings import SETTINGS_FILENAME
from imbue.chat.config import Config
from imbue.chat.harnesses.binding import ensure_every_account_settings
from imbue.chat.main import MANIFEST_PATH
from imbue.chat.main import _parse_args
from imbue.chat.main import _reconcile_account_store
from imbue.chat.main import build_application
from imbue.chat.main import build_production_state
from imbue.chat.message_stamps import STAMPS_FILENAME
from imbue.chat.primitives import ChatId
from imbue.chat.primitives import CreateTemplate
from imbue.chat.recurring_chats import RECURRING_CHATS_FILENAME
from imbue.chat.recurring_chats import RecurrenceRecipe
from imbue.chat.recurring_chats import RecurringChatKey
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


_BOOT_INDEX_CASES: Final = ("malformed-json", "not-utf8", "too-deeply-nested", "newer-version")


def _store_under_an_unreadable_index(contents: bytes) -> tuple[Path, Path]:
    """A committed account's folder and an uncommitted one, under an index holding ``contents``."""
    committed_id, committed = mint_account_dir()
    commit_account(committed_id, "anthropic", "Anthropic")
    _, uncommitted = mint_account_dir()
    index_path().write_bytes(contents)
    return committed, uncommitted


@pytest.mark.parametrize("case", _BOOT_INDEX_CASES)
def test_every_index_read_at_boot_raises_the_error_boot_degrades_on(case: str) -> None:
    """Called one by one because on macOS boot stops at the missing /proc before it reads the index."""
    contents = UNREADABLE_INDEX_CONTENTS[case]
    folders = _store_under_an_unreadable_index(contents)

    for boot_read in (reconcile, ensure_every_account_settings, regenerate_create_defaults):
        with pytest.raises(AccountError) as raised:
            boot_read()
        assert type(raised.value.__cause__) is UnreadableAccountIndexError

    assert index_path().read_bytes() == contents
    assert all(folder.is_dir() for folder in folders)


@pytest.mark.skipif(
    not Path("/proc").is_dir(), reason="boot reaps sign-in processes through /proc before it reads the index"
)
@pytest.mark.parametrize("case", _BOOT_INDEX_CASES)
def test_boot_logs_an_unreadable_index_and_carries_on(case: str) -> None:
    """supervisord restarts a chat that dies at boot, forever, and the chat is the only UI that can fix the index."""
    contents = UNREADABLE_INDEX_CONTENTS[case]
    folders = _store_under_an_unreadable_index(contents)
    records: list[Any] = []
    handler_id = logger.add(lambda message: records.append(message.record), level="ERROR")
    try:
        _reconcile_account_store()
    finally:
        logger.remove(handler_id)

    (failure,) = [r for r in records if r["message"].startswith("Could not reconcile the account store")]
    assert isinstance(failure["exception"].value, AccountError)
    assert type(failure["exception"].value.__cause__) is UnreadableAccountIndexError
    assert index_path().read_bytes() == contents
    assert all(folder.is_dir() for folder in folders)


# Standard library modules sys.stdlib_module_names leaves out: sysconfig's build data, named for the platform
_UNLISTED_STANDARD_LIBRARY_PREFIX: Final = "_sysconfigdata_"


def _modules_loaded_by_importing(modules: Sequence[str]) -> set[str]:
    """The modules a fresh interpreter loads to import ``modules``."""
    source = (
        "import json, sys\nbefore = set(sys.modules)\n"
        + "".join(f"import {module}\n" for module in modules)
        + "print(json.dumps(sorted(set(sys.modules) - before)))\n"
    )
    completed = subprocess.run(
        [sys.executable, "-I", "-c", source], capture_output=True, text=True, check=True, timeout=60
    )
    return set(json.loads(completed.stdout))


def _third_party_top_levels(modules: set[str]) -> set[str]:
    return {
        top_level
        for top_level in (module.partition(".")[0] for module in modules)
        if top_level not in sys.stdlib_module_names and not top_level.startswith(_UNLISTED_STANDARD_LIBRARY_PREFIX)
    }


def _distribution_closure(distribution: str) -> set[str]:
    """``distribution`` and every distribution it requires, directly or through another, with no extras."""
    closure: set[str] = set()
    pending = [canonicalize_name(distribution)]
    while pending:
        name = pending.pop()
        if name in closure:
            continue
        closure.add(name)
        requirements = [Requirement(text) for text in importlib.metadata.requires(name) or []]
        pending.extend(
            canonicalize_name(requirement.name)
            for requirement in requirements
            if requirement.marker is None or requirement.marker.evaluate({"extra": ""})
        )
    return closure


# The library's grok runner imports mngr's grok plugin by design; the chat loads that plugin at start for its own grok
# binding whatever the library does.
_LIBRARY_MODULES_ON_MNGR_GROK: Final = frozenset({"ai_integration.harnesses.grok.runner"})


@pytest.mark.timeout(60)
def test_the_ai_library_brings_no_third_party_package_into_the_chats_start_beyond_pydantic_and_imbue_common() -> None:
    at_start = _modules_loaded_by_importing(["imbue.chat.main"])
    library_modules = sorted(
        module
        for module in at_start
        if module.partition(".")[0] == "ai_integration" and module not in _LIBRARY_MODULES_ON_MNGR_GROK
    )
    loaded_by_library = _modules_loaded_by_importing(library_modules)
    distributions_by_module = importlib.metadata.packages_distributions()
    allowed = _distribution_closure("pydantic") | _distribution_closure("imbue-common")

    assert {"ai_integration.harnesses.claude.runner", "ai_integration.harnesses.codex.runner"} <= set(library_modules)
    assert "pydantic" in at_start
    assert {"litellm", "openai"} & _third_party_top_levels(at_start) == set()
    # imbue is a namespace several distributions share, so its modules are checked one level down.
    assert (
        sorted(
            module
            for module in loaded_by_library
            if module.startswith("imbue.") and not module.startswith("imbue.imbue_common")
        )
        == []
    )
    assert (
        sorted(
            module
            for module in _third_party_top_levels(loaded_by_library) - {"ai_integration", "imbue"}
            if not {canonicalize_name(owner) for owner in distributions_by_module.get(module, [])} & allowed
        )
        == []
    )


def test_the_recurring_chats_file_is_the_one_in_the_configured_data_dir(tmp_path: Path) -> None:
    """The file sits beside the main chat's pointer, and one this build cannot read there refuses every call."""
    data_dir = tmp_path / "scratch"
    data_dir.mkdir()
    path = data_dir / RECURRING_CHATS_FILENAME
    path.write_text('{"version": 2, "chats": {}}')
    state = build_production_state(Config(chat_data_dir=data_dir))
    try:
        answer = state.agent_manager.new_recurrence(
            RecurringChatKey("update"),
            RecurrenceCall(
                recipe=RecurrenceRecipe(title="Updates", template=CreateTemplate.CHAT, labels={}),
                opening_message="/update-self",
                request_id="attempt-1",
                interrupt=False,
                account=None,
            ),
        )
    finally:
        state.shutdown()

    assert answer == RecurrenceRefused(
        reason=RecurrenceRefusalReason.UNAVAILABLE,
        detail=f"the recurring chats file at {path} is version 2, but this build knows 1",
    )
