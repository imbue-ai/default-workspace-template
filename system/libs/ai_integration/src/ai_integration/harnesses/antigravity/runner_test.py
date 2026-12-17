import functools
import json
from collections.abc import Callable
from pathlib import Path

import pytest
from pydantic import SecretStr

from ai_integration.data_types import AIEffort, AIUsage
from ai_integration.errors import ProviderCallError, ProviderTimeoutError
from ai_integration.harnesses.antigravity.runner import (
    AGY_GEMINI_API_KEY_FILENAME,
    agy_completion_argv,
    agy_environment,
    agy_print_timeout_seconds,
    agy_run_dir,
    agy_task_argv,
    link_agy_sign_in,
    parse_agy_output,
    read_agy_gemini_api_key,
    read_agy_gemini_base_url,
)
from ai_integration.testing import (
    write_agy_gemini_api_key,
    write_agy_gemini_base_url,
    write_agy_sign_in,
)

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
    argv = agy_task_argv(
        model=None, print_timeout_seconds=290.0, is_on_gemini_key=False
    )

    assert argv == [
        "agy",
        "--output-format=json",
        "--disable-slash-commands",
        "--print-timeout=290.000s",
        "--dangerously-skip-permissions",
    ]


@pytest.mark.parametrize("is_task", [False, True], ids=["completion", "task"])
def test_argv_names_the_effort_only_when_given(is_task: bool) -> None:
    def argv(effort: AIEffort | None) -> list[str]:
        if is_task:
            return agy_task_argv(
                model=None,
                print_timeout_seconds=290.0,
                is_on_gemini_key=False,
                effort=effort,
            )
        return agy_completion_argv(
            model=None, print_timeout_seconds=290.0, effort=effort
        )

    assert argv(AIEffort.XHIGH)[-1] == "--effort=xhigh"
    assert not any(argument.startswith("--effort") for argument in argv(None))


def test_task_argv_on_a_gemini_key_sets_only_the_gemini_model_provider() -> None:
    argv = agy_task_argv(model=None, print_timeout_seconds=290.0, is_on_gemini_key=True)

    assert argv == [
        "agy",
        "--output-format=json",
        "--disable-slash-commands",
        "--print-timeout=290.000s",
        "--dangerously-skip-permissions",
        '--settings={"modelProvider":"gemini"}',
    ]


@pytest.mark.parametrize(
    "argv_builder",
    [
        agy_completion_argv,
        functools.partial(agy_task_argv, is_on_gemini_key=False),
        functools.partial(agy_task_argv, is_on_gemini_key=True),
    ],
    ids=["completion", "task", "task-on-gemini-key"],
)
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
        Path("/tmp/agy_home_x"),
        Path("/tmp/agy_x/cwd"),
        base_environment,
        gemini_api_key=None,
        gemini_base_url="https://proxy.example.invalid",
    )

    assert environment == {
        "PATH": "/usr/bin",
        "HOME": "/tmp/agy_home_x",
        "PWD": "/tmp/agy_x/cwd",
        "AGY_CLI_DISABLE_AUTO_UPDATE": "true",
    }


def test_environment_on_a_gemini_key_exports_that_key_in_place_of_an_ambient_one() -> (
    None
):
    base_environment = {
        "PATH": "/usr/bin",
        "GEMINI_API_KEY": "ambient",
        "GOOGLE_API_KEY": "ambient",
    }

    environment = agy_environment(
        Path("/tmp/agy_home_x"),
        Path("/tmp/agy_x/cwd"),
        base_environment,
        gemini_api_key=SecretStr("AIza-account-key-4417"),
        gemini_base_url=None,
    )

    assert environment == {
        "PATH": "/usr/bin",
        "HOME": "/tmp/agy_home_x",
        "PWD": "/tmp/agy_x/cwd",
        "AGY_CLI_DISABLE_AUTO_UPDATE": "true",
        "GEMINI_API_KEY": "AIza-account-key-4417",
    }


def test_environment_on_a_gemini_key_with_an_endpoint_exports_it_in_place_of_an_ambient_one() -> (
    None
):
    base_environment = {
        "PATH": "/usr/bin",
        "GOOGLE_GEMINI_BASE_URL": "https://ambient.example.invalid",
    }

    environment = agy_environment(
        Path("/tmp/agy_home_x"),
        Path("/tmp/agy_x/cwd"),
        base_environment,
        gemini_api_key=SecretStr("sk-proxy-key-4418"),
        gemini_base_url="http://127.0.0.1:4000",
    )

    assert environment["GEMINI_API_KEY"] == "sk-proxy-key-4418"
    assert environment["GOOGLE_GEMINI_BASE_URL"] == "http://127.0.0.1:4000"


def test_gemini_api_key_of_an_account_without_a_key_file_is_none(
    tmp_path: Path,
) -> None:
    assert read_agy_gemini_api_key(tmp_path) is None


def test_gemini_api_key_of_a_missing_account_folder_is_none(tmp_path: Path) -> None:
    assert read_agy_gemini_api_key(tmp_path / "gone") is None


@pytest.mark.parametrize("content", ["", " \n\t\n"])
def test_gemini_api_key_of_a_blank_key_file_is_none(
    content: str, tmp_path: Path
) -> None:
    (tmp_path / AGY_GEMINI_API_KEY_FILENAME).write_text(content)

    assert read_agy_gemini_api_key(tmp_path) is None


def test_gemini_api_key_of_a_key_file_that_is_not_utf8_is_none(tmp_path: Path) -> None:
    (tmp_path / AGY_GEMINI_API_KEY_FILENAME).write_bytes(b"\xff\xfeAIza\n")

    assert read_agy_gemini_api_key(tmp_path) is None


def test_gemini_api_key_of_a_key_path_that_is_a_folder_is_none(tmp_path: Path) -> None:
    (tmp_path / AGY_GEMINI_API_KEY_FILENAME).mkdir()

    assert read_agy_gemini_api_key(tmp_path) is None


def test_gemini_api_key_is_the_key_file_without_its_trailing_newline(
    tmp_path: Path,
) -> None:
    write_agy_gemini_api_key(tmp_path, "AIza-account-key-5823")

    api_key = read_agy_gemini_api_key(tmp_path)

    assert api_key is not None
    assert api_key.get_secret_value() == "AIza-account-key-5823"


def test_a_google_sign_in_outranks_the_gemini_api_key(tmp_path: Path) -> None:
    write_agy_gemini_api_key(tmp_path, "AIza-account-key-6091")
    write_agy_sign_in(tmp_path)

    assert read_agy_gemini_api_key(tmp_path) is None


def test_gemini_base_url_is_the_endpoint_file_without_its_trailing_slash(
    tmp_path: Path,
) -> None:
    write_agy_gemini_api_key(tmp_path, "sk-proxy-key-6092")
    write_agy_gemini_base_url(tmp_path, "http://127.0.0.1:4000/")

    assert read_agy_gemini_base_url(tmp_path) == "http://127.0.0.1:4000"


def test_gemini_base_url_of_a_key_account_that_names_none_is_none(
    tmp_path: Path,
) -> None:
    write_agy_gemini_api_key(tmp_path, "AIza-account-key-6093")

    assert read_agy_gemini_base_url(tmp_path) is None


@pytest.mark.parametrize("has_sign_in", [False, True], ids=["no-key", "google-sign-in"])
def test_gemini_base_url_of_an_account_agy_runs_on_no_key_as_is_none(
    tmp_path: Path, has_sign_in: bool
) -> None:
    """An endpoint left beside a sign-in, or with no key, names where nothing is sent."""
    write_agy_gemini_base_url(tmp_path, "http://127.0.0.1:4000")
    if has_sign_in:
        write_agy_gemini_api_key(tmp_path, "sk-proxy-key-6094")
        write_agy_sign_in(tmp_path)

    assert read_agy_gemini_base_url(tmp_path) is None


def test_the_home_holds_only_a_link_to_the_accounts_sign_in(tmp_path: Path) -> None:
    account_dir = tmp_path / "accounts" / "g1"
    home_dir = tmp_path / "home"
    home_dir.mkdir()

    link_agy_sign_in(account_dir, home_dir)

    token = home_dir / ".gemini" / "antigravity-cli" / "antigravity-oauth-token"
    assert sorted(path.relative_to(home_dir) for path in home_dir.rglob("*")) == [
        Path(".gemini"),
        Path(".gemini/antigravity-cli"),
        Path(".gemini/antigravity-cli/antigravity-oauth-token"),
    ]
    assert token.is_symlink()
    assert token.readlink() == (
        account_dir / ".gemini" / "antigravity-cli" / "antigravity-oauth-token"
    )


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
