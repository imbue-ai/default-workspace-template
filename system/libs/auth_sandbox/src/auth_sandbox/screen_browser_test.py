"""The script a page is shown with, run under node against stand-ins for the two latchkey modules it loads."""

import os
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import psutil
import pytest
from imbue.mngr.utils.polling import wait_for
from pydantic import SecretStr

from auth_sandbox.environment import sandbox_identity, sign_in_environment
from auth_sandbox.screen_browser import (
    CHECK_OPTION,
    OPEN_SCREEN_PAGE_SCRIPT,
    LatchkeyScreenBrowser,
)
from auth_sandbox.session import SessionSettings
from auth_sandbox.template_config import render_template_config
from auth_sandbox.testing import (
    LATCHKEY_KEY,
    SIGN_IN_WAIT_SECONDS,
    is_process_gone,
    read_screen_page_record,
    wait_for_a_shown_page,
    write_fake_latchkey_browser_modules,
)

_SIGN_IN_BROWSER = Path("/opt/auth-sandbox/sign-in-browser.sh")
_INSTALL_URL = "https://github.com/apps/imbue-studio"


def _latchkey_package(tmp_path: Path) -> Path:
    """A directory laid out as latchkey's npm package is: the CLI's entry point among its modules, and the
    ``latchkey`` executable a link to it. Answers the modules' directory."""
    source_directory = tmp_path / "lib" / "node_modules" / "latchkey" / "dist" / "src"
    source_directory.mkdir(parents=True)
    (source_directory / "cli.js").write_text("#!/usr/bin/env node\n")
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin" / "latchkey").symlink_to(source_directory / "cli.js")
    return source_directory


def _screen_browser(tmp_path: Path) -> LatchkeyScreenBrowser:
    """A Screen browser over a booted sandbox's latchkey directory and the ``latchkey`` of ``_latchkey_package``."""
    latchkey_directory = tmp_path / "latchkey"
    latchkey_directory.mkdir()
    (latchkey_directory / "config.json").write_text(
        render_template_config(_SIGN_IN_BROWSER, datetime.now(timezone.utc))
    )
    return LatchkeyScreenBrowser(
        latchkey_executable=tmp_path / "bin" / "latchkey",
        latchkey_directory=latchkey_directory,
        environment=sign_in_environment(
            os.environ,
            sandbox_identity({}, SessionSettings(fingerprint_seed=None, timezone=None)),
            latchkey_directory,
            SecretStr(LATCHKEY_KEY),
        ),
    )


def _run_script(*arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["node", str(OPEN_SCREEN_PAGE_SCRIPT), *arguments],
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )


def _child_pids() -> set[int]:
    return {child.pid for child in psutil.Process().children()}


def _wait_for_child_to_exit(pid: int) -> None:
    """Wait until a child of this process has exited, leaving its exit status for whoever started it to collect."""
    wait_for(
        lambda: os.waitid(os.P_PID, pid, os.WEXITED | os.WNOWAIT | os.WNOHANG)
        is not None,
        timeout=SIGN_IN_WAIT_SECONDS,
        poll_interval=0.02,
        error_message="the script never ended",
    )


def test_a_page_is_shown_in_the_sign_ins_browser_with_the_state_it_left_until_it_is_closed(
    tmp_path: Path, node_binary: str
) -> None:
    record_path = tmp_path / "record.jsonl"
    write_fake_latchkey_browser_modules(_latchkey_package(tmp_path), record_path)
    screen_browser = _screen_browser(tmp_path)

    assert screen_browser.open_page(_INSTALL_URL) is True

    launched, shown = wait_for_a_shown_page(record_path)
    # The browser the sandbox's config names, with the state the sign-in wrote, opened under the session's key
    # on the Screen's display.
    assert launched["options"] == {
        "browserStatePath": str(tmp_path / "latchkey" / "browser_state.json.enc"),
        "executablePath": str(_SIGN_IN_BROWSER),
    }
    assert launched["key"] == LATCHKEY_KEY
    assert launched["display"] == ":99"
    assert shown == {
        "event": "shown",
        "url": _INSTALL_URL,
        "options": {"waitUntil": "domcontentloaded"},
    }
    script_pid = launched["pid"]
    assert isinstance(script_pid, int)
    assert not is_process_gone(script_pid)

    screen_browser.close()

    assert is_process_gone(script_pid)
    # The script never returns to latchkey, which would write this browser's state over the sign-in's.
    assert [entry["event"] for entry in read_screen_page_record(record_path)] == [
        "launched",
        "shown",
    ]
    screen_browser.close()


def test_closing_the_pages_window_ends_the_script_without_an_error(
    tmp_path: Path, node_binary: str, logged_messages: list[str]
) -> None:
    record_path = tmp_path / "record.jsonl"
    write_fake_latchkey_browser_modules(
        _latchkey_package(tmp_path), record_path, is_window_closed_at_once=True
    )
    screen_browser = _screen_browser(tmp_path)

    assert screen_browser.open_page(_INSTALL_URL) is True
    launched, _ = wait_for_a_shown_page(record_path)
    script_pid = launched["pid"]
    assert isinstance(script_pid, int)
    _wait_for_child_to_exit(script_pid)
    screen_browser.close()

    assert [entry["event"] for entry in read_screen_page_record(record_path)] == [
        "launched",
        "shown",
    ]
    assert not any("exited" in message for message in logged_messages)


def test_a_page_that_does_not_finish_loading_stays_open(
    tmp_path: Path, node_binary: str
) -> None:
    record_path = tmp_path / "record.jsonl"
    write_fake_latchkey_browser_modules(
        _latchkey_package(tmp_path), record_path, is_page_loaded=False
    )
    screen_browser = _screen_browser(tmp_path)

    assert screen_browser.open_page(_INSTALL_URL) is True
    launched, _ = wait_for_a_shown_page(record_path)
    script_pid = launched["pid"]
    assert isinstance(script_pid, int)

    # The page is the person's to reload: the browser goes only when it is closed.
    with pytest.raises(TimeoutError):
        wait_for(lambda: is_process_gone(script_pid), timeout=0.5, poll_interval=0.02)
    screen_browser.close()
    assert is_process_gone(script_pid)


def test_a_script_that_cannot_show_the_page_is_reported_when_the_browser_is_closed(
    tmp_path: Path, node_binary: str, logged_messages: list[str]
) -> None:
    # A latchkey whose package holds neither module the script loads.
    _latchkey_package(tmp_path)
    screen_browser = _screen_browser(tmp_path)
    pids_before = _child_pids()

    assert screen_browser.open_page(_INSTALL_URL) is True
    (script_pid,) = _child_pids() - pids_before
    _wait_for_child_to_exit(script_pid)
    screen_browser.close()

    assert any(
        "The browser a page was shown in exited 1" in message
        for message in logged_messages
    )


def test_no_browser_is_started_for_a_sandbox_whose_config_names_none(
    tmp_path: Path, logged_messages: list[str]
) -> None:
    write_fake_latchkey_browser_modules(
        _latchkey_package(tmp_path), tmp_path / "record.jsonl"
    )
    screen_browser = _screen_browser(tmp_path)
    (tmp_path / "latchkey" / "config.json").write_text("{}")
    pids_before = _child_pids()

    assert screen_browser.open_page(_INSTALL_URL) is False

    assert _child_pids() - pids_before == set()
    assert any("names no browser" in message for message in logged_messages)
    screen_browser.close()


def test_the_scripts_check_passes_only_for_a_latchkey_that_has_what_opens_a_browser(
    tmp_path: Path, node_binary: str
) -> None:
    source_directory = _latchkey_package(tmp_path)
    latchkey = str(tmp_path / "bin" / "latchkey")

    without_the_modules = _run_script(CHECK_OPTION, latchkey)
    assert without_the_modules.returncode == 1
    assert "playwrightUtils.js" in without_the_modules.stderr

    write_fake_latchkey_browser_modules(source_directory, tmp_path / "record.jsonl")
    with_the_modules = _run_script(CHECK_OPTION, latchkey)
    assert with_the_modules.returncode == 0, with_the_modules.stderr
    # A check opens nothing.
    assert not (tmp_path / "record.jsonl").exists()

    (source_directory / "playwrightUtils.js").write_text("export const moved = 1;\n")
    with_another_module = _run_script(CHECK_OPTION, latchkey)
    assert with_another_module.returncode == 1
    assert "does not have what opens a sign-in's browser" in with_another_module.stderr


def test_the_script_refuses_other_arguments_and_a_missing_key(
    tmp_path: Path, node_binary: str
) -> None:
    source_directory = _latchkey_package(tmp_path)
    write_fake_latchkey_browser_modules(source_directory, tmp_path / "record.jsonl")

    # The last is what a shell hands it when no ``latchkey`` is on PATH.
    for arguments in (("https://example.com/",), (CHECK_OPTION,), (CHECK_OPTION, "")):
        usage = _run_script(*arguments)
        assert usage.returncode == 2, arguments
        assert "usage: open_screen_page.mjs <latchkey>" in usage.stderr

    environment = {
        name: value
        for name, value in os.environ.items()
        if name != "LATCHKEY_ENCRYPTION_KEY"
    }
    without_a_key = subprocess.run(
        [
            "node",
            str(OPEN_SCREEN_PAGE_SCRIPT),
            str(tmp_path / "bin" / "latchkey"),
            str(_SIGN_IN_BROWSER),
            str(tmp_path / "browser_state.json.enc"),
            _INSTALL_URL,
        ],
        env=environment,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert without_a_key.returncode == 1
    assert without_a_key.stderr.strip() == "LATCHKEY_ENCRYPTION_KEY is not set"
    assert not (tmp_path / "record.jsonl").exists()
