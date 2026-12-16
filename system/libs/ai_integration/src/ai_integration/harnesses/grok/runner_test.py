import json
import subprocess
import sys
from pathlib import Path
from typing import Final

import pytest

from ai_integration.data_types import AIFailureKind
from ai_integration.errors import (
    ProviderAuthError,
    ProviderCallError,
    ProviderTimeoutError,
)
from ai_integration.harnesses.grok.runner import (
    GrokRunner,
    grok_completion_argv,
    parse_grok_print_result,
)
from ai_integration.harnesses.runner import HarnessAnswer, HarnessCompletion
from ai_integration.testing import write_stub_executable

# Fields of the object grok 2.0.13 printed for a `grok -p --output-format json` run that answered.
_SUCCESS_RESULT: Final = json.dumps(
    {
        "stopReason": "end_turn",
        "type": "result",
        "subtype": "success",
        "is_error": False,
        "result": "Rome trip",
    }
)

# Stands in for grok: records what it ran with in the file STUB_SEEN names, makes a session in its home, answers.
_STUB_GROK = """
import json, os, pathlib, sys
home = pathlib.Path(os.environ["GROK_HOME"])
config = home / "config.toml"
seen = {
    "home": str(home),
    "auth": os.environ.get("GROK_AUTH_PATH"),
    "key": os.environ.get("XAI_API_KEY", "unset"),
    "files": sorted(os.listdir(".")),
    "prompt": sys.stdin.read(),
    "config": config.read_text() if config.is_file() else None,
}
pathlib.Path(os.environ["STUB_SEEN"]).write_text(json.dumps(seen))
(home / "sessions" / "00c65de4").mkdir(parents=True)
print(os.environ["STUB_RESULT"])
"""


def _complete(account_dir: Path, timeout_seconds: float = 8.0) -> HarnessAnswer:
    return GrokRunner().complete(
        HarnessCompletion(
            prompt="Plan Rome",
            system="Name this chat.",
            account_dir=account_dir,
            model=None,
            timeout_seconds=timeout_seconds,
        )
    )


def test_the_argv_reads_the_prompt_from_stdin_with_no_tools_for_one_turn() -> None:
    assert grok_completion_argv("Name this chat.") == [
        "grok",
        "-p",
        "--output-format",
        "json",
        "--system-prompt-override",
        "Name this chat.",
        "--verbatim",
        "--tools",
        "CallMcpTool",
        "--disallowed-tools",
        "CallMcpTool,GetMcpTools,ListMcpResources,FetchMcpResource",
        "--disable-web-search",
        "--max-turns",
        "1",
    ]


def test_a_completion_runs_on_the_accounts_credential_and_config_from_a_home_it_removes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stub_bin_dir: Path
) -> None:
    account_dir = tmp_path / "account"
    account_dir.mkdir()
    (account_dir / "config.toml").write_text('[models]\ndefault = "grok-build"\n')
    seen_path = tmp_path / "seen.json"
    write_stub_executable(stub_bin_dir, "grok", _STUB_GROK)
    monkeypatch.setenv("STUB_SEEN", str(seen_path))
    monkeypatch.setenv("STUB_RESULT", _SUCCESS_RESULT)
    monkeypatch.setenv("XAI_API_KEY", "the-servers-own")

    answer = _complete(account_dir)

    assert answer.text == "Rome trip"
    seen = json.loads(seen_path.read_text())
    assert seen["auth"] == str(account_dir / "auth.json")
    assert seen["key"] == "unset"
    assert seen["files"] == []
    assert seen["config"] == '[models]\ndefault = "grok-build"\n'
    assert seen["prompt"] == "Plan Rome"
    assert not Path(seen["home"]).exists()
    assert sorted(path.name for path in account_dir.iterdir()) == ["config.toml"]


def test_a_grok_that_is_not_signed_in_raises_an_auth_error_with_its_reason(
    tmp_path: Path, stub_bin_dir: Path
) -> None:
    write_stub_executable(
        stub_bin_dir,
        "grok",
        "import sys\nsys.stdin.read()\nsys.stderr.write('Error: not signed in\\n')\nsys.exit(1)\n",
    )

    with pytest.raises(ProviderAuthError, match="exited 1: Error: not signed in"):
        _complete(tmp_path / "account")


def test_a_grok_that_outlives_its_timeout_raises_a_timeout_error(
    tmp_path: Path, stub_bin_dir: Path
) -> None:
    write_stub_executable(stub_bin_dir, "grok", "import signal\nsignal.pause()\n")

    with pytest.raises(ProviderTimeoutError, match="within 1s"):
        _complete(tmp_path / "account", timeout_seconds=1.0)


def test_a_named_model_is_refused_without_running_grok(
    tmp_path: Path, stub_bin_dir: Path
) -> None:
    launched_path = tmp_path / "launched"
    write_stub_executable(
        stub_bin_dir,
        "grok",
        f"import pathlib\npathlib.Path({str(launched_path)!r}).touch()\n",
    )

    with pytest.raises(ProviderCallError, match="default model, not grok-4.7"):
        GrokRunner().complete(
            HarnessCompletion(
                prompt="Plan Rome",
                system="Name this chat.",
                account_dir=tmp_path / "account",
                model="grok-4.7",
                timeout_seconds=8.0,
            )
        )

    assert not launched_path.exists()


def test_an_account_config_that_cannot_be_copied_raises_a_provider_error_without_running_grok(
    tmp_path: Path, stub_bin_dir: Path
) -> None:
    launched_path = tmp_path / "launched"
    write_stub_executable(
        stub_bin_dir,
        "grok",
        f"import pathlib\npathlib.Path({str(launched_path)!r}).touch()\n",
    )
    account_dir = tmp_path / "account"
    account_dir.mkdir()
    (account_dir / "config.toml").write_text('[models]\ndefault = "grok-build"\n')
    # A zero file-size limit lets the scratch home be made but not the config's copy written, a stand-in for a
    # full disk that works even as root (which reads past a chmod). It binds the whole process, so the call runs
    # in a child of its own.
    completion_in_a_child = f"""
import resource
import signal
import tempfile
from pathlib import Path

from ai_integration.errors import ProviderCallError
from ai_integration.harnesses.grok.runner import GrokRunner
from ai_integration.harnesses.runner import HarnessCompletion

# tempfile finds its directory by writing a probe file, which the limit would refuse.
tempfile.gettempdir()
signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
resource.setrlimit(resource.RLIMIT_FSIZE, (0, resource.getrlimit(resource.RLIMIT_FSIZE)[1]))
completion = HarnessCompletion(
    prompt="Plan Rome", system="Name this chat.", account_dir=Path({str(account_dir)!r}), model=None, timeout_seconds=8.0
)
try:
    GrokRunner().complete(completion)
except ProviderCallError as e:
    raise SystemExit(str(e))
"""

    result = subprocess.run(
        [sys.executable, "-c", completion_in_a_child],
        capture_output=True,
        text=True,
        timeout=60,
    )

    assert result.returncode == 1
    assert "could not copy the account's grok config" in result.stderr
    assert not launched_path.exists()


def test_a_result_that_ended_its_turn_is_the_answer() -> None:
    assert parse_grok_print_result(_SUCCESS_RESULT).text == "Rome trip"


@pytest.mark.parametrize(
    "stdout",
    [
        "not json",
        # A turn that ended on a tool call at the turn limit, as grok 2.0.13 printed it.
        json.dumps(
            {
                "stopReason": "cancelled",
                "type": "result",
                "subtype": "error",
                "is_error": True,
                "result": "",
            }
        ),
        # grok reports a turn cut off at the token limit, or refused, as a success subtype.
        json.dumps(
            {
                "stopReason": "max_tokens",
                "type": "result",
                "subtype": "success",
                "is_error": False,
                "result": "Rome",
            }
        ),
        # A run grok marks an error, whatever its stop reason.
        json.dumps(
            {
                "stopReason": "end_turn",
                "type": "result",
                "subtype": "error",
                "is_error": True,
                "result": "Rome",
            }
        ),
        json.dumps(
            {
                "stopReason": "end_turn",
                "type": "result",
                "subtype": "success",
                "is_error": False,
            }
        ),
    ],
)
def test_an_unfinished_error_or_unreadable_result_raises(stdout: str) -> None:
    with pytest.raises(ProviderCallError):
        parse_grok_print_result(stdout)


def test_a_spent_plan_grok_names_a_rate_limit_is_a_usage_limit() -> None:
    """Grok Build 2.0.13's details for a spent plan, under the reason it gives a throttle too."""
    stdout = json.dumps(
        {
            "stopReason": "rate_limit",
            "type": "result",
            "subtype": "error",
            "is_error": True,
            "result": "You've hit your usage limit Get Cursor Pro for more Agent usage, unlimited Tab, and more.",
        }
    )

    with pytest.raises(ProviderCallError) as raised:
        parse_grok_print_result(stdout)

    assert raised.value.kind is AIFailureKind.USAGE_LIMIT
