import json
import logging
from collections.abc import Callable
from pathlib import Path

import pytest

from ai_integration.agy_exec import (
    _conversation_id,
    _failure_detail,
    agy_completion_argv,
    agy_environment,
    agy_print_timeout_seconds,
    agy_run_dir,
    agy_task_argv,
    parse_agy_output,
    remove_agy_conversation,
)
from ai_integration.data_types import AIUsage
from ai_integration.errors import ProviderCallError, ProviderTimeoutError

_SUCCESS_ENVELOPE = {
    "conversation_id": "055a398f-db14-4c5f-abbb-1bf03f8120a7",
    "status": "SUCCESS",
    "response": "billing",
    "duration_seconds": 7.16,
    "num_turns": 1,
    "usage": {
        "input_tokens": 10415,
        "output_tokens": 657,
        "thinking_tokens": 616,
        "cache_read_tokens": 8113,
        "total_tokens": 11072,
    },
}


def _envelope(**overrides: object) -> str:
    return json.dumps({**_SUCCESS_ENVELOPE, **overrides}) + "\n"


def test_completion_argv_pins_default_mode_with_strict_permissions() -> None:
    argv = agy_completion_argv(model=None, print_timeout_seconds=290.0)

    assert argv == [
        "agy",
        "--output-format=json",
        "--disable-slash-commands",
        "--print-timeout=290.000s",
        '--settings={"agentMode":"","toolPermission":"strict"}',
    ]


def test_task_argv_approves_every_tool() -> None:
    argv = agy_task_argv(model=None, print_timeout_seconds=290.0)

    assert "--dangerously-skip-permissions" in argv
    assert not any(arg.startswith("--settings") for arg in argv)
    assert "-p" not in argv and "--print" not in argv


@pytest.mark.parametrize("argv_builder", [agy_completion_argv, agy_task_argv])
def test_argv_names_the_model_only_when_given(
    argv_builder: Callable[..., list[str]],
) -> None:
    with_model = argv_builder(model="gemini-3.8-flash", print_timeout_seconds=50.0)
    without_model = argv_builder(model=None, print_timeout_seconds=50.0)

    assert with_model[-1] == "--model=gemini-3.8-flash"
    assert not any(arg.startswith("--model") for arg in without_model)


@pytest.mark.parametrize(
    ("timeout_seconds", "expected"), [(300.0, 290.0), (1.0, 0.5), (15.0, 7.5)]
)
def test_print_timeout_leaves_a_margin_under_the_call_timeout(
    timeout_seconds: float, expected: float
) -> None:
    assert agy_print_timeout_seconds(timeout_seconds) == expected


def test_environment_sets_home_disables_auto_update_and_strips_other_google_credentials() -> (
    None
):
    base_environment = {
        "PATH": "/usr/bin",
        "HOME": "/home/user",
        "PWD": "/home/user/workspace",
        "GEMINI_API_KEY": "ambient",
        "GOOGLE_API_KEY": "ambient",
        "GOOGLE_APPLICATION_CREDENTIALS": "/adc.json",
        "GOOGLE_GEMINI_BASE_URL": "https://proxy",
        "GOOGLE_GENAI_USE_ENTERPRISE": "true",
        "GOOGLE_GENAI_USE_VERTEXAI": "true",
        "GOOGLE_VERTEX_BASE_URL": "https://vertex-proxy",
        "GOOGLE_CLOUD_PROJECT": "project",
        "GOOGLE_CLOUD_LOCATION": "us-central1",
        "GOOGLE_CLOUD_QUOTA_PROJECT": "quota-project",
        "CLOUDSDK_CONFIG": "/gcloud",
        "CLOUDSDK_CORE_ACCOUNT": "someone@example.com",
        "AGY_ADC_AUTH": "1",
        "AGY_CDE_SEAMLESS_AUTH": "1",
        "AGY_LLM_GATEWAY_URL": "https://gateway",
        "AGY_LLM_GATEWAY_MODELS": "gemini",
        "AGY_LLM_GATEWAY_CA_CERT": "/ca.pem",
        "AGY_ACP_ENABLE_GATEWAY_AUTH": "1",
        "MNGR_AGENT_STATE_DIR": "/agent/state",
    }

    environment = agy_environment(
        Path("/accounts/g1"), Path("/tmp/agy_x/cwd"), base_environment
    )

    assert environment == {
        "PATH": "/usr/bin",
        "HOME": "/accounts/g1",
        "PWD": "/tmp/agy_x/cwd",
        "AGY_CLI_DISABLE_AUTO_UPDATE": "true",
    }


def test_run_dir_is_the_working_dir_without_a_dot_segment(tmp_path: Path) -> None:
    scratch_dir = tmp_path / "scratch"
    scratch_dir.mkdir()

    assert agy_run_dir(Path("/srv/projects/work"), scratch_dir) == Path(
        "/srv/projects/work"
    )
    assert list(scratch_dir.iterdir()) == []


def test_run_dir_links_a_working_dir_with_a_dot_segment(tmp_path: Path) -> None:
    working_dir = tmp_path / ".hidden" / "work"
    working_dir.mkdir(parents=True)
    scratch_dir = tmp_path / "scratch"
    scratch_dir.mkdir()

    run_dir = agy_run_dir(working_dir, scratch_dir)

    assert run_dir.parent == scratch_dir
    assert run_dir.is_symlink()
    assert run_dir.resolve() == working_dir.resolve()


def test_parse_returns_the_response_and_its_usage() -> None:
    outcome = parse_agy_output(_envelope())

    assert outcome.text == "billing"
    assert outcome.usage == AIUsage(
        input_tokens=2302,
        output_tokens=1273,
        cache_read_tokens=8113,
        cache_write_tokens=0,
    )
    assert outcome.envelope == _SUCCESS_ENVELOPE


def test_parse_reads_the_result_after_other_lines() -> None:
    stdout = "Using project /tmp/agy_x/cwd\n" + _envelope(response="ok") + "\n"

    assert parse_agy_output(stdout).text == "ok"


def test_parse_trims_the_whitespace_around_the_result() -> None:
    assert parse_agy_output(_envelope(response="pong\n")).text == "pong"


def test_parse_keeps_a_next_line_character_inside_the_result() -> None:
    response = "line1\u0085line2 line3"
    stdout = (
        json.dumps({**_SUCCESS_ENVELOPE, "response": response}, ensure_ascii=False)
        + "\r\n"
    )

    assert parse_agy_output(stdout).text == response


def test_parse_raises_on_an_error_status_with_its_message() -> None:
    stdout = _envelope(
        status="ERROR", response="", error="quota exhausted", finished_reason="error"
    )

    with pytest.raises(
        ProviderCallError, match="agy ended with status ERROR: quota exhausted"
    ):
        parse_agy_output(stdout)


def test_parse_raises_a_timeout_on_a_print_timeout_result() -> None:
    stdout = _envelope(response="partial", finished_reason="print_timeout")

    with pytest.raises(ProviderTimeoutError, match="print timeout"):
        parse_agy_output(stdout)


@pytest.mark.parametrize("response", [None, "  \n"])
def test_parse_raises_without_a_response(response: str | None) -> None:
    envelope = {**_SUCCESS_ENVELOPE, "response": response}
    if response is None:
        del envelope["response"]

    with pytest.raises(ProviderCallError, match="agy gave no answer"):
        parse_agy_output(json.dumps(envelope))


def test_parse_raises_when_no_line_is_a_result() -> None:
    stdout = "CLI error: bubbletea: error opening TTY: could not open TTY\n"

    with pytest.raises(ProviderCallError, match="agy printed no result"):
        parse_agy_output(stdout)


@pytest.mark.parametrize("conversation_id", [None, 123, ""])
def test_a_result_naming_no_usable_conversation_still_parses(
    conversation_id: object,
) -> None:
    success = _envelope(conversation_id=conversation_id, response="hi")
    failure = _envelope(
        conversation_id=conversation_id,
        status="ERROR",
        response="",
        error="quota exhausted",
    )

    assert parse_agy_output(success).text == "hi"
    with pytest.raises(ProviderCallError, match="quota exhausted"):
        parse_agy_output(failure)
    assert _failure_detail(failure, "") == "quota exhausted"
    assert _conversation_id(success) is None


def test_the_conversation_id_is_read_from_the_result() -> None:
    assert _conversation_id(_envelope()) == _SUCCESS_ENVELOPE["conversation_id"]


_CALL_CONVERSATION_ID = "3f0c8a9e-5b1d-4c2a-9e7f-1a2b3c4d5e6f"
_OTHER_CONVERSATION_ID = "c2729bb1-e041-4d39-933e-1e11d04b5926"


def _write_agy_conversation(account_dir: Path, conversation_id: str) -> list[Path]:
    """Write the files agy keeps for one conversation in its home ``account_dir``; return them."""
    data_dir = account_dir / ".gemini" / "antigravity-cli"
    store = data_dir / "conversations" / f"{conversation_id}.db"
    lock = data_dir / "presence" / f"{conversation_id}.lock"
    brain = data_dir / "brain" / conversation_id
    for path in (store, lock):
        path.parent.mkdir(parents=True, exist_ok=True)
    journals = [
        store.with_name(f"{store.name}-wal"),
        store.with_name(f"{store.name}-shm"),
    ]
    for path in (store, lock, *journals):
        path.write_text("x")
    (brain / "scratch").mkdir(parents=True)
    (brain / "task.md").write_text("plan")
    return [store, *journals, lock, brain]


def test_remove_deletes_the_conversations_files_and_leaves_the_rest(
    tmp_path: Path,
) -> None:
    call_files = _write_agy_conversation(tmp_path, _CALL_CONVERSATION_ID)
    other_files = _write_agy_conversation(tmp_path, _OTHER_CONVERSATION_ID)
    summaries = tmp_path / ".gemini" / "antigravity-cli" / "conversation_summaries.db"
    summaries.write_text("index")

    remove_agy_conversation(tmp_path, _CALL_CONVERSATION_ID)

    assert [path for path in call_files if path.exists()] == []
    assert all(path.exists() for path in other_files)
    assert summaries.exists()


@pytest.mark.parametrize(
    ("conversation_id", "logged"),
    [
        pytest.param(None, "agy named no conversation", id="none"),
        pytest.param(
            "../" + _OTHER_CONVERSATION_ID, "not a conversation id", id="a-path"
        ),
        pytest.param(
            _OTHER_CONVERSATION_ID.upper(), "not a conversation id", id="upper-case"
        ),
        pytest.param("c1", "not a conversation id", id="not-a-uuid"),
    ],
)
def test_remove_deletes_nothing_without_a_conversation_id(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    conversation_id: str | None,
    logged: str,
) -> None:
    other_files = _write_agy_conversation(tmp_path, _OTHER_CONVERSATION_ID)

    with caplog.at_level(logging.WARNING, logger="ai_integration.agy_exec"):
        remove_agy_conversation(tmp_path, conversation_id)

    assert all(path.exists() for path in other_files)
    assert logged in caplog.text


def test_remove_logs_a_conversation_whose_store_is_not_there(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    store, *rest = _write_agy_conversation(tmp_path, _CALL_CONVERSATION_ID)
    store.unlink()

    with caplog.at_level(logging.WARNING, logger="ai_integration.agy_exec"):
        remove_agy_conversation(tmp_path, _CALL_CONVERSATION_ID)

    assert [path for path in rest if path.exists()] == []
    assert f"agy's conversation store {store} was not there to delete" in caplog.text


def test_remove_logs_nothing_when_it_deletes_the_whole_conversation(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    _write_agy_conversation(tmp_path, _CALL_CONVERSATION_ID)

    with caplog.at_level(logging.WARNING, logger="ai_integration.agy_exec"):
        remove_agy_conversation(tmp_path, _CALL_CONVERSATION_ID)

    assert caplog.text == ""


def test_remove_logs_a_file_it_cannot_delete_and_deletes_the_others(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    store, *rest = _write_agy_conversation(tmp_path, _CALL_CONVERSATION_ID)
    store.unlink()
    store.mkdir()
    (store / "inside").write_text("x")

    with caplog.at_level(logging.WARNING, logger="ai_integration.agy_exec"):
        remove_agy_conversation(tmp_path, _CALL_CONVERSATION_ID)

    assert store.is_dir()
    assert [path for path in rest if path.exists()] == []
    assert f"could not delete agy's conversation file {store}" in caplog.text
