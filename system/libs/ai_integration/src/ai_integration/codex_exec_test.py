from pathlib import Path

import pytest

from ai_integration.codex_exec import (
    CODEX_TASK_SANDBOX,
    CodexConfigError,
    CodexSandboxMode,
    codex_exec_argv,
    codex_exec_environment,
    parse_codex_exec_output,
    read_codex_base_url,
)
from ai_integration.data_types import AIUsage
from ai_integration.errors import ProviderCallError

_SUCCESS_OUTPUT = """\
{"type":"thread.started","thread_id":"0199a213-81c0-7800-8aa1-bbab2a035a53"}
{"type":"turn.started"}
{"type":"item.completed","item":{"id":"item_0","type":"reasoning","text":"**Classifying the email**"}}
{"type":"item.completed","item":{"id":"item_1","type":"agent_message","text":"billing"}}
{"type":"turn.completed","usage":{"input_tokens":2104,"cached_input_tokens":1024,"cache_write_input_tokens":0,"output_tokens":12,"reasoning_output_tokens":0}}
"""

_RECOVERED_RETRY_OUTPUT = """\
{"type":"thread.started","thread_id":"t1"}
{"type":"turn.started"}
{"type":"error","message":"Reconnecting... 1/5 (stream disconnected before completion)"}
{"type":"item.completed","item":{"id":"item_0","type":"agent_message","text":"ok"}}
{"type":"turn.completed","usage":{"input_tokens":10,"cached_input_tokens":0,"output_tokens":2,"reasoning_output_tokens":0}}
"""

_FAILED_TURN_OUTPUT = """\
{"type":"thread.started","thread_id":"t1"}
{"type":"turn.started"}
{"type":"turn.failed","error":{"message":"unexpected status 401 Unauthorized"}}
"""


def test_completion_argv_is_the_proven_one_shot_argv_with_json() -> None:
    assert codex_exec_argv(model=None, sandbox_mode=CodexSandboxMode.READ_ONLY) == [
        "codex",
        "exec",
        "--ignore-user-config",
        "--ignore-rules",
        "--ephemeral",
        "--skip-git-repo-check",
        "--sandbox",
        "read-only",
        "--color",
        "never",
        "--json",
        "-",
    ]


def test_tool_less_argv_turns_every_acting_tool_off_ahead_of_the_one_shot_flags() -> (
    None
):
    argv = codex_exec_argv(
        model=None, sandbox_mode=CodexSandboxMode.READ_ONLY, is_tool_less=True
    )

    overrides = [argv[index + 1] for index, word in enumerate(argv) if word == "-c"]
    assert overrides == [
        "features.shell_tool=false",
        "features.unified_exec=false",
        "features.view_image=false",
        "features.image_generation=false",
        "features.apps=false",
        "features.plugins=false",
        "features.browser_use=false",
        "features.computer_use=false",
        "features.memories=false",
        "features.goals=false",
        "features.multi_agent=false",
        "features.tool_suggest=false",
        "features.code_mode_host=false",
        'web_search="disabled"',
    ]
    assert argv[: 2 + 2 * len(overrides)] == [
        "codex",
        "exec",
        *[word for override in overrides for word in ("-c", override)],
    ]
    assert argv[2 + 2 * len(overrides)] == "--ignore-user-config"


def test_argv_names_the_instructions_file_as_a_quoted_config_value() -> None:
    argv = codex_exec_argv(
        model=None,
        sandbox_mode=CodexSandboxMode.READ_ONLY,
        instructions_path=Path('/tmp/a "b"/instructions.md'),
    )

    assert argv[2:4] == [
        "-c",
        'model_instructions_file="/tmp/a \\"b\\"/instructions.md"',
    ]


def test_argv_names_the_model_when_given() -> None:
    argv = codex_exec_argv(model="gpt-x", sandbox_mode=CodexSandboxMode.READ_ONLY)

    assert argv[:4] == ["codex", "exec", "--model", "gpt-x"]


def test_argv_sets_the_reasoning_effort_after_the_model() -> None:
    argv = codex_exec_argv(
        model="gpt-6-luna",
        sandbox_mode=CodexSandboxMode.READ_ONLY,
        reasoning_effort="low",
    )

    assert argv == [
        "codex",
        "exec",
        "--model",
        "gpt-6-luna",
        "-c",
        'model_reasoning_effort="low"',
        "--ignore-user-config",
        "--ignore-rules",
        "--ephemeral",
        "--skip-git-repo-check",
        "--sandbox",
        "read-only",
        "--color",
        "never",
        "--json",
        "-",
    ]


def test_argv_sets_no_reasoning_effort_unless_given() -> None:
    argv = codex_exec_argv(model="gpt-x", sandbox_mode=CodexSandboxMode.READ_ONLY)

    assert "-c" not in argv


def test_argv_names_the_endpoint_ahead_of_the_flag_that_drops_the_accounts_config() -> (
    None
):
    argv = codex_exec_argv(
        model="gpt-6-luna",
        sandbox_mode=CodexSandboxMode.READ_ONLY,
        reasoning_effort="low",
        base_url="http://127.0.0.1:4000/v1",
    )

    assert argv[:8] == [
        "codex",
        "exec",
        "--model",
        "gpt-6-luna",
        "-c",
        'model_reasoning_effort="low"',
        "-c",
        'openai_base_url="http://127.0.0.1:4000/v1"',
    ]
    assert argv[8] == "--ignore-user-config"


def test_argv_names_no_endpoint_unless_given() -> None:
    argv = codex_exec_argv(model=None, sandbox_mode=CodexSandboxMode.READ_ONLY)

    assert not any(arg.startswith("openai_base_url=") for arg in argv)


@pytest.mark.parametrize(
    ("config_text", "expected"),
    [
        pytest.param(
            'cli_auth_credentials_store = "file"\nopenai_base_url = "http://127.0.0.1:4000/v1"\n',
            "http://127.0.0.1:4000/v1",
            id="named",
        ),
        pytest.param(
            'openai_base_url = " https://proxy.example/v1/ "\n',
            "https://proxy.example/v1",
            id="trailing-slash",
        ),
        pytest.param('cli_auth_credentials_store = "file"\n', None, id="not-named"),
        pytest.param(None, None, id="no-config"),
    ],
)
def test_the_endpoint_is_the_one_the_accounts_codex_config_names(
    tmp_path: Path, config_text: str | None, expected: str | None
) -> None:
    if config_text is not None:
        (tmp_path / "config.toml").write_text(config_text)

    assert read_codex_base_url(tmp_path) == expected


@pytest.mark.parametrize(
    "config_bytes",
    [
        pytest.param(b"openai_base_url = \n", id="not-toml"),
        pytest.param(b'openai_base_url = "\xff"\n', id="not-utf8"),
    ],
)
def test_a_codex_config_that_cannot_be_read_raises(
    tmp_path: Path, config_bytes: bytes
) -> None:
    (tmp_path / "config.toml").write_bytes(config_bytes)

    with pytest.raises(CodexConfigError, match="cannot be read"):
        read_codex_base_url(tmp_path)


@pytest.mark.parametrize(
    "value",
    [
        '""',
        '"127.0.0.1:4000/v1"',
        '"ftp://proxy.example"',
        "4000",
        '"http://:4000/v1"',
        '"http://[proxy]/v1"',
        '"http://[::1:4000/v1"',
    ],
)
def test_a_codex_config_naming_an_endpoint_that_is_not_an_http_url_raises(
    tmp_path: Path, value: str
) -> None:
    (tmp_path / "config.toml").write_text(f"openai_base_url = {value}\n")

    with pytest.raises(CodexConfigError, match="not an http\\(s\\) URL"):
        read_codex_base_url(tmp_path)


def test_task_sandbox_is_full_access() -> None:
    argv = codex_exec_argv(model=None, sandbox_mode=CODEX_TASK_SANDBOX)

    assert argv[argv.index("--sandbox") + 1] == "danger-full-access"


def test_environment_binds_codex_home_and_strips_ambient_credentials(
    tmp_path: Path,
) -> None:
    base_environment = {
        "OPENAI_API_KEY": "sk-ambient",
        "CODEX_API_KEY": "sk-codex",
        "CODEX_ACCESS_TOKEN": "token",
        "MNGR_AGENT_STATE_DIR": "/agents/lead",
        "PATH": "/usr/bin",
        "CODEX_HOME": "/elsewhere",
    }
    original = dict(base_environment)

    environment = codex_exec_environment(tmp_path / "acct", base_environment)

    assert environment == {"PATH": "/usr/bin", "CODEX_HOME": str(tmp_path / "acct")}
    assert base_environment == original


def test_parse_returns_the_last_agent_message_and_its_usage() -> None:
    outcome = parse_codex_exec_output(_SUCCESS_OUTPUT)

    assert outcome.text == "billing"
    assert outcome.usage == AIUsage(
        input_tokens=1080,
        output_tokens=12,
        cache_read_tokens=1024,
        cache_write_tokens=0,
    )
    assert len(outcome.events) == 5
    assert outcome.events[0] == {
        "type": "thread.started",
        "thread_id": "0199a213-81c0-7800-8aa1-bbab2a035a53",
    }


def test_parse_keeps_unicode_line_separators_inside_an_event() -> None:
    answer = "a b c\u0085d"
    stdout = (
        '{"type":"turn.started"}\r\n'
        f'{{"type":"item.completed","item":{{"id":"item_0","type":"agent_message","text":"{answer}"}}}}\n'
        '{"type":"turn.completed","usage":{"input_tokens":1,"output_tokens":1}}\n'
    )

    assert parse_codex_exec_output(stdout).text == answer


def test_parse_ignores_an_error_the_turn_recovered_from() -> None:
    outcome = parse_codex_exec_output(_RECOVERED_RETRY_OUTPUT)

    assert outcome.text == "ok"
    assert outcome.events[2]["type"] == "error"


def test_parse_ignores_non_fatal_error_items() -> None:
    output = (
        '{"type":"item.completed","item":{"id":"item_0","type":"error","message":"a tool was refused"}}\n'
        + _SUCCESS_OUTPUT
    )

    assert parse_codex_exec_output(output).text == "billing"


def test_parse_raises_on_a_failed_turn_with_its_message() -> None:
    with pytest.raises(ProviderCallError, match="401 Unauthorized"):
        parse_codex_exec_output(_FAILED_TURN_OUTPUT)


def test_parse_raises_when_the_turn_never_completes() -> None:
    output = '{"type":"turn.started"}\n{"type":"error","message":"stream disconnected for good"}\n'

    with pytest.raises(
        ProviderCallError,
        match="without completing its turn: stream disconnected for good",
    ):
        parse_codex_exec_output(output)


def test_parse_raises_without_an_agent_message() -> None:
    output = (
        '{"type":"item.completed","item":{"id":"item_0","type":"reasoning","text":"thinking"}}\n'
        '{"type":"turn.completed","usage":{"input_tokens":1,"output_tokens":1}}\n'
    )

    with pytest.raises(ProviderCallError, match="no answer"):
        parse_codex_exec_output(output)


@pytest.mark.parametrize(
    "line", ["Reading prompt from stdin...", "[1, 2]", '{"no_type": true}']
)
def test_parse_raises_on_a_line_that_is_not_an_event(line: str) -> None:
    with pytest.raises(ProviderCallError, match="not an event"):
        parse_codex_exec_output(f"{line}\n{_SUCCESS_OUTPUT}")
