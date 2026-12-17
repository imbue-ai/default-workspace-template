import json
import os
import select
import signal
import time
from collections.abc import Callable
from pathlib import Path

import pydantic
import pytest

from ai_integration.account_calls import (
    DEFAULT_GEMINI_API_MODEL,
    DEFAULT_OPENAI_API_MODEL,
    complete_on_account,
    run_task_on_account,
)
from ai_integration.ai import complete, list_providers, run_task
from ai_integration.ai_accounts import (
    AIAccount,
    AICredential,
    pin_anthropic_key_of_account,
    read_ai_credential,
    resolve_ai_account,
    resolve_anthropic_pin_account,
)
from ai_integration.codex_models import (
    codex_model_options_path,
    read_codex_model_entries,
    write_codex_model_entries,
)
from ai_integration.data_types import (
    AIBilling,
    AIEffort,
    AIFailureKind,
    AIProvider,
    AIResult,
    AIUsage,
)
from ai_integration.effort import EFFORT_LEVELS_BY_ROUTE, EffortRoute
from ai_integration.errors import (
    AccountAndProviderBothNamedError,
    EmptySystemPromptError,
    ModelRequiredError,
    NoUsableAccountError,
    ProviderAuthError,
    ProviderCallError,
    ProviderTimeoutError,
    ProviderUsageLimitError,
    UnknownEffortError,
)
from ai_integration.litellm_call import LiteLLMReply, LiteLLMRequest
from ai_integration.testing import (
    STUB_CODEX_APP_SERVER,
    codex_model_entry,
    write_agy_gemini_api_key,
    write_agy_gemini_base_url,
    write_agy_sign_in,
    write_ai_accounts,
    write_grok_sign_in,
    write_pi_key,
    write_stub_executable,
)

# Stands in for claude: reports what it was run with as the result text of a success payload.
_STUB_CLAUDE = """
import json, os, sys
argv = sys.argv[1:]
def flag_file(flag):
    if flag not in argv:
        return None
    with open(argv[argv.index(flag) + 1], encoding="utf-8") as f:
        return f.read()
stdin_text = sys.stdin.read()
observed = {
    "argv": argv,
    "config_dir": os.environ.get("CLAUDE_CONFIG_DIR"),
    "ambient_credentials": sorted(
        name
        for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL", "CLAUDE_CODE_OAUTH_TOKEN")
        if name in os.environ
    ),
    "settings": json.loads(flag_file("--settings") or "null"),
    "system_prompt": flag_file("--system-prompt-file"),
    "append_system_prompt": flag_file("--append-system-prompt-file"),
    "stdin_length": len(stdin_text),
    "stdin_head": stdin_text[:100],
    "cwd": os.getcwd(),
    "disable_thinking": os.environ.get("CLAUDE_CODE_DISABLE_THINKING"),
}
print(json.dumps({
    "subtype": "success",
    "is_error": False,
    "result": json.dumps(observed),
    "total_cost_usd": 0.42,
    "usage": {"input_tokens": 5, "output_tokens": 3},
}))
"""

# Stands in for codex exec --json: reports what it was run with as its agent message, failing for a model
# STUB_REFUSED_MODEL names (after STUB_REFUSAL_SECONDS) and hanging for one STUB_HANGING_MODEL names, or for the
# default when STUB_HANGING_DEFAULT is set; the default fails with the message STUB_DEFAULT_FAILURE names, when set.
_STUB_CODEX = (
    STUB_CODEX_APP_SERVER
    + """
import json, os, signal, sys, threading
argv = sys.argv[1:]
model = argv[argv.index("--model") + 1] if "--model" in argv else None
if model is not None and model == os.environ.get("STUB_HANGING_MODEL"):
    signal.pause()
if model is None and os.environ.get("STUB_HANGING_DEFAULT"):
    signal.pause()
if model is None and os.environ.get("STUB_DEFAULT_FAILURE"):
    print(json.dumps({"type": "turn.failed", "error": {"message": os.environ["STUB_DEFAULT_FAILURE"]}}))
    sys.exit(1)
if model is not None and model == os.environ.get("STUB_REFUSED_MODEL"):
    threading.Event().wait(float(os.environ.get("STUB_REFUSAL_SECONDS", "0")))
    print(json.dumps({"type": "turn.failed", "error": {"message": f"model {model} is not supported"}}))
    sys.exit(1)
observed = {
    "argv": sys.argv[1:],
    "codex_home": os.environ.get("CODEX_HOME"),
    "has_openai_api_key": "OPENAI_API_KEY" in os.environ,
    "has_codex_api_key": "CODEX_API_KEY" in os.environ,
    "cwd": os.getcwd(),
    "stdin": sys.stdin.read(),
}
for event in (
    {"type": "thread.started", "thread_id": "t1"},
    {"type": "turn.started"},
    {"type": "item.completed", "item": {"id": "item_0", "type": "agent_message", "text": json.dumps(observed)}},
    {"type": "turn.completed", "usage": {"input_tokens": 40, "cached_input_tokens": 10, "output_tokens": 6}},
):
    print(json.dumps(event))
"""
)

# Stands in for pi --mode json: reports what it was run with as its answer.
_STUB_PI = """
import json, os, sys
argv = sys.argv[1:]
def flag_file(flag):
    if flag not in argv:
        return None
    with open(argv[argv.index(flag) + 1], encoding="utf-8") as f:
        return f.read()
key_names = {"ANTHROPIC_API_KEY", "GEMINI_API_KEY", "GROQ_API_KEY", "OPENAI_API_KEY", "OPENCODE_API_KEY", "OPENROUTER_API_KEY"}
observed = {
    "argv": argv,
    "cwd": os.getcwd(),
    "stdin": sys.stdin.read(),
    "agent_dir": os.environ.get("PI_CODING_AGENT_DIR"),
    "leaked": sorted(
        name for name in os.environ
        if name in key_names or name.startswith("AWS_") or name == "MNGR_AGENT_STATE_DIR"
    ),
    "system_prompt": flag_file("--system-prompt"),
    "appended": flag_file("--append-system-prompt"),
}
usage = {"input": 11, "output": 4, "cacheRead": 2, "cacheWrite": 0, "cost": {"total": 0.0042}}
for record in (
    {"type": "session", "version": 3, "id": "s1", "cwd": os.getcwd()},
    {"type": "message_end", "message": {"role": "user", "content": [{"type": "text", "text": "x"}]}},
    {"type": "message_end", "message": {
        "role": "assistant",
        "content": [{"type": "text", "text": json.dumps(observed)}],
        "usage": usage,
        "stopReason": "stop",
    }},
    {"type": "agent_settled"},
):
    print(json.dumps(record))
"""

_FAILING_STUB_PI = """
import json
print(json.dumps({"type": "session", "version": 3, "id": "s1"}))
print(json.dumps({"type": "message_end", "message": {
    "role": "assistant", "content": [], "stopReason": "error", "errorMessage": "401 invalid key",
}}))
"""

_STUB_PI_EXITING = """
import sys
sys.stderr.write("No API key found for groq.\\n")
sys.exit(1)
"""

# Stands in for agy --output-format json: reports what it was run with as its response.
_STUB_AGY = """
import json, os, pathlib, sys
pwd_env = os.environ.get("PWD", "")
home = pathlib.Path(os.environ["HOME"])
token = home / ".gemini" / "antigravity-cli" / "antigravity-oauth-token"
observed = {
    "argv": sys.argv[1:],
    "cwd": os.getcwd(),
    "pwd_env": pwd_env,
    "pwd_is_link": os.path.islink(pwd_env),
    "pwd_target": os.path.realpath(pwd_env),
    "home": str(home),
    "home_entries": sorted(str(path.relative_to(home)) for path in home.rglob("*")),
    "token_link": os.readlink(token) if token.is_symlink() else None,
    "auto_update": os.environ.get("AGY_CLI_DISABLE_AUTO_UPDATE"),
    "gemini_api_key": os.environ.get("GEMINI_API_KEY"),
    "gemini_base_url": os.environ.get("GOOGLE_GEMINI_BASE_URL"),
    "leaked": sorted(
        name for name in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "AGY_ADC_AUTH", "MNGR_AGENT_STATE_DIR")
        if name in os.environ
    ),
    "stdin": sys.stdin.read(),
}
print(json.dumps({
    "conversation_id": "c1",
    "status": "SUCCESS",
    "response": json.dumps(observed),
    "usage": {"input_tokens": 20, "output_tokens": 5, "thinking_tokens": 3, "cache_read_tokens": 8},
}))
"""

# Stands in for a CLI that fails, printing STUB_STDOUT and STUB_STDERR and exiting STUB_EXIT; each run adds a line to
# the file STUB_RUNS names, when set.
_FAILING_STUB = """
import os, sys
if os.environ.get("STUB_RUNS"):
    with open(os.environ["STUB_RUNS"], "a") as runs:
        runs.write("ran\\n")
sys.stdout.write(os.environ["STUB_STDOUT"])
sys.stderr.write(os.environ["STUB_STDERR"])
sys.exit(int(os.environ["STUB_EXIT"]))
"""

# Stands in for agy writing in its home: records the home in the file STUB_HOME_RECORD names,
# refreshes its sign-in in place and saves a conversation, then answers and exits STUB_EXIT,
# or hangs when STUB_HANG is set.
_STUB_AGY_WRITING_IN_ITS_HOME = """
import json, os, pathlib, signal, sys
home = pathlib.Path(os.environ["HOME"])
pathlib.Path(os.environ["STUB_HOME_RECORD"]).write_text(str(home))
data_dir = home / ".gemini" / "antigravity-cli"
(data_dir / "antigravity-oauth-token").write_text("refreshed-token")
(data_dir / "conversations").mkdir()
(data_dir / "conversations" / "c1.db").write_text("steps")
(data_dir / "brain" / "c1").mkdir(parents=True)
if os.environ.get("STUB_HANG"):
    signal.pause()
exit_code = int(os.environ.get("STUB_EXIT", "0"))
print(json.dumps({
    "conversation_id": "c1",
    "status": "ERROR" if exit_code == 1 else "SUCCESS",
    "response": "ok",
    "error": "quota exhausted" if exit_code == 1 else "",
    "finished_reason": "print_timeout" if exit_code == 3 else None,
}))
sys.exit(exit_code)
"""

# Stands in for grok -p --output-format json: reports what it was run with, and the text of any
# --system-prompt-file, as its answer, after writing in its home as grok does; records that home
# in the file STUB_HOME_RECORD names, refreshes
# the sign-in in place when STUB_REFRESH is set, hangs when STUB_HANG is set, and exits STUB_EXIT
# with grok's error object.
_STUB_GROK = """
import json, os, pathlib, signal, sys
home = pathlib.Path(os.environ["GROK_HOME"])
pathlib.Path(os.environ["STUB_HOME_RECORD"]).write_text(str(home))
config = home / "config.toml"
argv = sys.argv[1:]
system_prompt_file = argv[argv.index("--system-prompt-file") + 1] if "--system-prompt-file" in argv else None
observed = {
    "argv": argv,
    "system_prompt": pathlib.Path(system_prompt_file).read_text() if system_prompt_file else None,
    "cwd": os.getcwd(),
    "cwd_entries": sorted(os.listdir(".")),
    "home_entries": sorted(str(path.relative_to(home)) for path in home.rglob("*")),
    "config": config.read_text() if config.exists() else None,
    "config_is_link": config.is_symlink(),
    "auth_path": os.environ.get("GROK_AUTH_PATH"),
    "leaked": sorted(
        name for name in ("XAI_API_KEY", "GROK_SANDBOX", "CURSOR_API_KEY", "MNGR_AGENT_STATE_DIR")
        if name in os.environ
    ),
    "pins": {
        name: os.environ.get(name)
        for name in ("GROK_CHANGELOG_OFFLINE", "GROK_CLAUDE_SKILLS_ENABLED", "GROK_CURSOR_HOOKS_ENABLED",
                     "GROK_CODEX_SESSIONS_ENABLED", "GROK_SIGN_IN_CHOOSER", "NO_OPEN_BROWSER")
    },
    "stdin": sys.stdin.read(),
}
(home / "sessions" / "s1").mkdir(parents=True)
(home / "sessions" / "s1" / "session.sqlite").write_text("turns")
(home / "agent_id").write_text("agent-1")
if os.environ.get("STUB_REFRESH"):
    pathlib.Path(os.environ["GROK_AUTH_PATH"]).write_text('{"cursor::session": {"key": "refreshed-token"}}')
if os.environ.get("STUB_HANG"):
    signal.pause()
exit_code = int(os.environ.get("STUB_EXIT", "0"))
error = {"type": "error", "message": "Couldn't start session: not signed in"}
answer = {
    "stopReason": os.environ.get("STUB_STOP_REASON", "end_turn"),
    "type": "result",
    "subtype": "success",
    "is_error": False,
    "result": json.dumps(observed),
    "usage": {"input_tokens": 20, "output_tokens": 5, "cache_read_input_tokens": 8, "cache_creation_input_tokens": 2},
    "modelUsage": {"grok-4.7": {"modelCalls": 1}},
}
print(json.dumps(error if exit_code else answer))
sys.exit(exit_code)
"""

_MARKING_STUB = """
import os
with open(os.environ["STUB_MARKER"], "w") as f:
    f.write("ran")
"""

_HANGING_STUB = """
import signal
signal.pause()
"""

# Starts a grandchild that holds the fifo STUB_GRANDCHILD_FIFO names open, writes its pid there, then hangs.
_STUB_LEAVING_A_GRANDCHILD = """
import os, signal, subprocess
fd = os.open(os.environ["STUB_GRANDCHILD_FIFO"], os.O_WRONLY)
grandchild = subprocess.Popen(["sleep", "36284"], stdin=subprocess.DEVNULL, stdout=fd, stderr=subprocess.DEVNULL)
os.write(fd, f"{grandchild.pid}\\n".encode())
os.close(fd)
signal.pause()
"""

_STUB_PRINTING_NON_UTF8 = """
import sys
sys.stderr.buffer.write(b"\\xff\\xfe bad bytes")
sys.exit(1)
"""

_AMBIENT_CREDENTIALS = {
    "ANTHROPIC_API_KEY": "sk-ant-ambient",
    "ANTHROPIC_AUTH_TOKEN": "ambient-auth-token",
    "ANTHROPIC_BASE_URL": "https://ambient/",
    "CLAUDE_CODE_OAUTH_TOKEN": "sk-ant-oat01-ambient",
}

_CHATGPT_AUTH = {
    "auth_mode": "chatgpt",
    "OPENAI_API_KEY": None,
    "tokens": {"access_token": "token"},
}


def _unexpected_litellm_call(request: LiteLLMRequest) -> LiteLLMReply:
    raise AssertionError(f"litellm was called for {request.model}")


def _recording_litellm(
    requests: list[LiteLLMRequest],
) -> Callable[[LiteLLMRequest], LiteLLMReply]:
    def caller(request: LiteLLMRequest) -> LiteLLMReply:
        requests.append(request)
        return LiteLLMReply(
            text="billing",
            usage=AIUsage(input_tokens=9, output_tokens=2),
            cost_usd=0.003,
            raw={},
            effort=request.effort,
        )

    return caller


def _anthropic_account(tmp_path: Path) -> AIAccount:
    root = write_ai_accounts(tmp_path / "accounts", [("a1", "anthropic", "Anthropic")])
    return resolve_ai_account("a1", root)


def _openai_sign_in_root(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *models: dict[str, object],
) -> Path:
    """An accounts root holding one ChatGPT sign-in, ``o1``, that the public functions read, with ``models`` kept as its
    model list, else a list holding only a default model of no small family."""
    root = write_ai_accounts(tmp_path / "accounts", [("o1", "openai", "OpenAI")])
    (root / "o1" / "auth.json").write_text(json.dumps(_CHATGPT_AUTH))
    write_codex_model_entries(
        codex_model_options_path(root / "o1"),
        models or (codex_model_entry("gpt-6-sol", is_default=True),),
    )
    monkeypatch.setenv("MINDS_ACCOUNTS_ROOT", str(root))
    return root


def _pi_root(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    lane: str,
    display: str,
    provider_id: str,
) -> Path:
    """An accounts root holding one pi key account, ``p1``, that the public functions read."""
    root = write_ai_accounts(tmp_path / "accounts", [("p1", lane, display)])
    write_pi_key(root / "p1", provider_id)
    monkeypatch.setenv("MINDS_ACCOUNTS_ROOT", str(root))
    return root


def _google_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """An accounts root holding one Google sign-in, ``g1``, that the public functions read."""
    root = write_ai_accounts(tmp_path / "accounts", [("g1", "google", "Google")])
    write_agy_sign_in(root / "g1")
    monkeypatch.setenv("MINDS_ACCOUNTS_ROOT", str(root))
    return root


def _google_key_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """An accounts root holding one Google account on a Gemini API key, ``g1``, that the public functions read."""
    root = write_ai_accounts(tmp_path / "accounts", [("g1", "google", "Google")])
    write_agy_gemini_api_key(root / "g1", "AIza-account-key-3391")
    monkeypatch.setenv("MINDS_ACCOUNTS_ROOT", str(root))
    return root


def _grok_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stub_bin_dir: Path
) -> Path:
    """An accounts root holding one signed-in Grok account, ``x1``, that the public functions read, with the grok stub on PATH."""
    write_stub_executable(stub_bin_dir, "grok", _STUB_GROK)
    monkeypatch.setenv("STUB_HOME_RECORD", str(tmp_path / "grok-home"))
    root = write_ai_accounts(tmp_path / "accounts", [("x1", "grok", "Grok")])
    write_grok_sign_in(root / "x1")
    monkeypatch.setenv("MINDS_ACCOUNTS_ROOT", str(root))
    return root


def _complete_on(
    account: AIAccount,
    credential: AICredential,
    *,
    model: str | None = None,
    timeout_seconds: float = 8.0,
    litellm_caller: Callable[[LiteLLMRequest], LiteLLMReply] = _unexpected_litellm_call,
    effort: AIEffort | None = None,
) -> AIResult:
    return complete_on_account(
        "Classify: invoice overdue",
        system="You are a classifier.",
        model=model,
        account=account,
        credential=credential,
        timeout_seconds=timeout_seconds,
        litellm_caller=litellm_caller,
        effort=effort,
    )


def test_complete_on_an_anthropic_key_calls_litellm_with_the_key_and_proxy(
    tmp_path: Path, anthropic_snapshot_path: str
) -> None:
    account = _anthropic_account(tmp_path)
    (account.account_dir / "settings.json").write_text(
        json.dumps(
            {
                "env": {
                    "ANTHROPIC_API_KEY": "sk-ant-key",
                    "ANTHROPIC_BASE_URL": "https://proxy/",
                }
            }
        )
    )
    credential = read_ai_credential(
        account, anthropic_snapshot_path=anthropic_snapshot_path
    )
    requests: list[LiteLLMRequest] = []

    result = _complete_on(
        account,
        credential,
        timeout_seconds=12.5,
        litellm_caller=_recording_litellm(requests),
    )

    [request] = requests
    assert request.model == "anthropic/claude-haiku-4-5"
    assert request.api_key.get_secret_value() == "sk-ant-key"
    assert request.api_base == "https://proxy"
    assert (request.system, request.prompt) == (
        "You are a classifier.",
        "Classify: invoice overdue",
    )
    assert request.timeout_seconds == 12.5
    assert result.provider is AIProvider.ANTHROPIC
    assert result.model == "claude-haiku-4-5"
    assert result.billing is AIBilling.API_KEY
    assert result.cost_usd == 0.003
    assert result.text == "billing"


def test_complete_on_an_openai_key_uses_the_default_openai_model(
    tmp_path: Path,
) -> None:
    root = write_ai_accounts(tmp_path / "accounts", [("o1", "openai", "OpenAI")])
    (root / "o1" / "auth.json").write_text(
        json.dumps({"auth_mode": "apikey", "OPENAI_API_KEY": "sk-openai"})
    )
    account = resolve_ai_account("o1", root)
    credential = read_ai_credential(
        account, anthropic_snapshot_path=str(tmp_path / "unused.env")
    )
    requests: list[LiteLLMRequest] = []

    result = _complete_on(
        account, credential, litellm_caller=_recording_litellm(requests)
    )

    [request] = requests
    assert request.model == f"openai/{DEFAULT_OPENAI_API_MODEL}"
    assert request.api_key.get_secret_value() == "sk-openai"
    assert request.api_base is None
    assert result.provider is AIProvider.OPENAI
    assert result.model == DEFAULT_OPENAI_API_MODEL
    assert result.billing is AIBilling.API_KEY


def _openai_key_root_naming_an_endpoint(tmp_path: Path) -> Path:
    """An accounts root holding one OpenAI key account, ``o1``, whose codex config names a proxy."""
    root = write_ai_accounts(tmp_path / "accounts", [("o1", "openai", "OpenAI")])
    (root / "o1" / "auth.json").write_text(
        json.dumps({"auth_mode": "apikey", "OPENAI_API_KEY": "sk-openai"})
    )
    (root / "o1" / "config.toml").write_text(
        'openai_base_url = "http://127.0.0.1:4000/v1/"\n'
    )
    return root


def test_complete_on_an_openai_key_calls_litellm_at_the_endpoint_its_account_names(
    tmp_path: Path,
) -> None:
    account = resolve_ai_account("o1", _openai_key_root_naming_an_endpoint(tmp_path))
    credential = read_ai_credential(
        account, anthropic_snapshot_path=str(tmp_path / "unused.env")
    )
    requests: list[LiteLLMRequest] = []

    _complete_on(account, credential, litellm_caller=_recording_litellm(requests))

    [request] = requests
    assert request.api_key.get_secret_value() == "sk-openai"
    assert request.api_base == "http://127.0.0.1:4000/v1"


def test_complete_passes_the_callers_model_through(
    tmp_path: Path, anthropic_snapshot_path: str
) -> None:
    account = _anthropic_account(tmp_path)
    (account.account_dir / "settings.json").write_text(
        json.dumps({"env": {"ANTHROPIC_API_KEY": "sk-ant-key"}})
    )
    credential = read_ai_credential(
        account, anthropic_snapshot_path=anthropic_snapshot_path
    )
    requests: list[LiteLLMRequest] = []

    result = _complete_on(
        account,
        credential,
        model="claude-sonnet-4-5",
        litellm_caller=_recording_litellm(requests),
    )

    assert requests[0].model == "anthropic/claude-sonnet-4-5"
    assert result.model == "claude-sonnet-4-5"


def test_complete_on_an_anthropic_sign_in_runs_claude_on_that_account(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    anthropic_snapshot_path: str,
    stub_bin_dir: Path,
) -> None:
    write_stub_executable(stub_bin_dir, "claude", _STUB_CLAUDE)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "the-chats-own-account"))
    account = _anthropic_account(tmp_path)
    credential = read_ai_credential(
        account, anthropic_snapshot_path=anthropic_snapshot_path
    )
    for name, value in _AMBIENT_CREDENTIALS.items():
        monkeypatch.setenv(name, value)

    result = _complete_on(account, credential)

    observed = json.loads(result.text)
    assert observed["config_dir"] == str(account.account_dir)
    assert observed["ambient_credentials"] == []
    assert observed["system_prompt"] == "You are a classifier."
    assert observed["stdin_head"] == "Classify: invoice overdue"
    argv = observed["argv"]
    assert "--" not in argv and "Classify: invoice overdue" not in argv
    assert argv[argv.index("--model") + 1] == "claude-haiku-4-5"
    assert argv[argv.index("--tools") + 1] == ""
    assert result.billing is AIBilling.SUBSCRIPTION
    assert result.cost_usd is None
    assert result.usage is not None and result.usage.input_tokens == 5
    assert result.raw["total_cost_usd"] == 0.42


def test_complete_on_a_console_sign_in_reports_claudes_cost(
    tmp_path: Path, anthropic_snapshot_path: str, stub_bin_dir: Path
) -> None:
    write_stub_executable(stub_bin_dir, "claude", _STUB_CLAUDE)
    account = _anthropic_account(tmp_path)
    (account.account_dir / ".claude.json").write_text(
        json.dumps({"primaryApiKey": "sk-ant-console"})
    )
    credential = read_ai_credential(
        account, anthropic_snapshot_path=anthropic_snapshot_path
    )

    result = _complete_on(account, credential)

    assert result.billing is AIBilling.API_KEY
    assert result.cost_usd == 0.42


def test_run_task_on_an_anthropic_key_gives_claude_the_key_in_the_given_directory(
    tmp_path: Path, anthropic_snapshot_path: str, stub_bin_dir: Path
) -> None:
    write_stub_executable(stub_bin_dir, "claude", _STUB_CLAUDE)
    account = _anthropic_account(tmp_path)
    (account.account_dir / "settings.json").write_text(
        json.dumps(
            {
                "env": {
                    "ANTHROPIC_API_KEY": "sk-ant-key",
                    "ANTHROPIC_BASE_URL": "https://proxy/",
                }
            }
        )
    )
    credential = read_ai_credential(
        account, anthropic_snapshot_path=anthropic_snapshot_path
    )
    work_dir = tmp_path / "work"
    work_dir.mkdir()

    result = run_task_on_account(
        "Tidy the notes.",
        instructions="Only touch notes/.",
        model=None,
        account=account,
        credential=credential,
        working_dir=work_dir,
        timeout_seconds=8.0,
        effort=None,
    )

    observed = json.loads(result.text)
    assert observed["settings"] == {
        "env": {
            "ANTHROPIC_API_KEY": "sk-ant-key",
            "ANTHROPIC_BASE_URL": "https://proxy",
        }
    }
    assert observed["ambient_credentials"] == []
    assert Path(observed["cwd"]).resolve() == work_dir.resolve()
    assert observed["append_system_prompt"] == "Only touch notes/."
    assert observed["stdin_head"] == "Tidy the notes."
    argv = observed["argv"]
    assert argv[argv.index("--permission-mode") + 1] == "bypassPermissions"
    assert "--no-session-persistence" in argv
    assert result.billing is AIBilling.API_KEY
    assert result.cost_usd == 0.42


def test_run_task_on_a_pinned_key_overrides_the_accounts_own_proxy(
    tmp_path: Path, anthropic_snapshot_path: str, stub_bin_dir: Path
) -> None:
    write_stub_executable(stub_bin_dir, "claude", _STUB_CLAUDE)
    account = _anthropic_account(tmp_path)
    (account.account_dir / "settings.json").write_text(
        json.dumps(
            {
                "env": {
                    "ANTHROPIC_API_KEY": "sk-ant-rekeyed",
                    "ANTHROPIC_BASE_URL": "https://new-proxy/",
                }
            }
        )
    )
    snapshot = Path(anthropic_snapshot_path)
    snapshot.parent.mkdir(parents=True)
    snapshot.write_text("ANTHROPIC_API_KEY=sk-ant-pinned\n")
    credential = read_ai_credential(
        account, anthropic_snapshot_path=anthropic_snapshot_path
    )

    result = run_task_on_account(
        "Tidy the notes.",
        instructions=None,
        model=None,
        account=account,
        credential=credential,
        working_dir=tmp_path,
        timeout_seconds=8.0,
        effort=None,
    )

    assert json.loads(result.text)["settings"] == {
        "env": {
            "ANTHROPIC_API_KEY": "sk-ant-pinned",
            "ANTHROPIC_BASE_URL": "https://api.anthropic.com",
        }
    }


def test_a_prompt_longer_than_any_argv_allows_reaches_claude_on_stdin(
    tmp_path: Path, anthropic_snapshot_path: str, stub_bin_dir: Path
) -> None:
    write_stub_executable(stub_bin_dir, "claude", _STUB_CLAUDE)
    account = _anthropic_account(tmp_path)
    credential = read_ai_credential(
        account, anthropic_snapshot_path=anthropic_snapshot_path
    )
    long_text = "x" * 2_000_000

    result = complete_on_account(
        long_text,
        system=long_text,
        model=None,
        account=account,
        credential=credential,
        timeout_seconds=8.0,
        litellm_caller=_unexpected_litellm_call,
        effort=None,
    )

    observed = json.loads(result.text)
    assert observed["stdin_length"] == len(long_text)
    assert observed["system_prompt"] == long_text


def test_claude_that_outlives_its_timeout_raises_provider_timeout(
    tmp_path: Path, anthropic_snapshot_path: str, stub_bin_dir: Path
) -> None:
    write_stub_executable(stub_bin_dir, "claude", _HANGING_STUB)
    account = _anthropic_account(tmp_path)
    credential = read_ai_credential(
        account, anthropic_snapshot_path=anthropic_snapshot_path
    )

    with pytest.raises(ProviderTimeoutError, match="did not finish within 1s"):
        _complete_on(account, credential, timeout_seconds=1.0)


def test_complete_runs_codex_on_the_default_openai_account(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stub_bin_dir: Path
) -> None:
    write_stub_executable(stub_bin_dir, "codex", _STUB_CODEX)
    root = _openai_sign_in_root(tmp_path, monkeypatch)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-ambient")
    monkeypatch.setenv("CODEX_API_KEY", "sk-ambient-codex")

    result = complete("hello", system="Answer briefly.", timeout_seconds=8.0)

    observed = json.loads(result.text)
    assert observed["codex_home"] == str(root / "o1")
    assert observed["has_openai_api_key"] is False
    assert observed["has_codex_api_key"] is False
    assert observed["stdin"] == "Answer briefly.\n\nhello"
    argv = observed["argv"]
    assert argv[-2:] == ["--json", "-"]
    assert argv[argv.index("--sandbox") + 1] == "read-only"
    assert Path(observed["cwd"]).resolve() != Path.cwd().resolve()
    assert result.provider is AIProvider.OPENAI
    assert result.account_id == "o1"
    assert result.billing is AIBilling.SUBSCRIPTION
    assert result.cost_usd is None
    assert result.model is None
    assert result.usage == AIUsage(
        input_tokens=30, output_tokens=6, cache_read_tokens=10, cache_write_tokens=0
    )


def test_complete_on_a_provider_runs_on_the_account_list_providers_names_for_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stub_bin_dir: Path
) -> None:
    write_stub_executable(stub_bin_dir, "codex", _STUB_CODEX)
    root = write_ai_accounts(
        tmp_path / "accounts",
        [
            ("a1", "anthropic", "Anthropic"),
            ("o1", "openai", "OpenAI"),
            ("o2", "openai", "OpenAI"),
        ],
        mru="o2",
        default_account="a1",
    )
    for account_id in ("o1", "o2"):
        (root / account_id / "auth.json").write_text(json.dumps(_CHATGPT_AUTH))
    monkeypatch.setenv("MINDS_ACCOUNTS_ROOT", str(root))

    result = complete(
        "hello", system="Answer briefly.", provider="openai", timeout_seconds=8.0
    )

    assert result.account_id == "o1"
    assert result.provider is AIProvider.OPENAI
    assert json.loads(result.text)["codex_home"] == str(root / "o1")
    [openai_listing] = [
        row for row in list_providers() if row.provider is AIProvider.OPENAI
    ]
    assert openai_listing.account_id == result.account_id
    assert openai_listing.is_default is False


def test_run_task_on_a_provider_runs_on_that_providers_account(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stub_bin_dir: Path
) -> None:
    write_stub_executable(stub_bin_dir, "pi", _STUB_PI)
    root = write_ai_accounts(
        tmp_path / "accounts",
        [("a1", "anthropic", "Anthropic"), ("p1", "openrouter", "OpenRouter")],
        default_account="a1",
    )
    write_pi_key(root / "p1", "openrouter")
    monkeypatch.setenv("MINDS_ACCOUNTS_ROOT", str(root))

    result = run_task(
        "Tidy the notes.",
        provider=AIProvider.OPENROUTER,
        cwd=tmp_path,
        timeout_seconds=8.0,
    )

    assert result.account_id == "p1"
    assert json.loads(result.text)["agent_dir"] == str(root / "p1")


@pytest.mark.parametrize("call", ["complete", "run_task"])
def test_a_call_naming_both_an_account_and_a_provider_raises_before_running_anything(
    call: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stub_bin_dir: Path
) -> None:
    write_stub_executable(stub_bin_dir, "codex", _MARKING_STUB)
    marker = tmp_path / "codex-ran"
    monkeypatch.setenv("STUB_MARKER", str(marker))
    _openai_sign_in_root(tmp_path, monkeypatch)

    with pytest.raises(
        AccountAndProviderBothNamedError, match="Pass account= or provider=, not both"
    ) as raised:
        if call == "complete":
            complete(
                "hello",
                system="Answer briefly.",
                account="o1",
                provider="openai",
                timeout_seconds=8.0,
            )
        else:
            run_task(
                "hello",
                account="o1",
                provider="openai",
                cwd=tmp_path,
                timeout_seconds=8.0,
            )

    assert isinstance(raised.value, ValueError)
    assert not marker.exists()


def test_complete_on_a_provider_with_no_account_raises_no_usable_account(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _openai_sign_in_root(tmp_path, monkeypatch)

    with pytest.raises(
        NoUsableAccountError, match="No Gemini account is signed in to this workspace"
    ):
        complete(
            "hello", system="Answer briefly.", provider="google", timeout_seconds=8.0
        )


def test_run_task_runs_codex_in_the_given_directory_with_instructions_first(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stub_bin_dir: Path
) -> None:
    write_stub_executable(stub_bin_dir, "codex", _STUB_CODEX)
    _openai_sign_in_root(tmp_path, monkeypatch)
    work_dir = tmp_path / "work"
    work_dir.mkdir()

    result = run_task(
        "Tidy the notes.",
        instructions="Only touch notes/.",
        cwd=work_dir,
        timeout_seconds=8.0,
    )

    observed = json.loads(result.text)
    assert Path(observed["cwd"]).resolve() == work_dir.resolve()
    assert observed["stdin"] == "Only touch notes/.\n\nTidy the notes."
    argv = observed["argv"]
    assert argv[argv.index("--sandbox") + 1] == "danger-full-access"


def test_run_task_on_an_openai_key_names_the_endpoint_its_account_names_to_codex(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stub_bin_dir: Path
) -> None:
    write_stub_executable(stub_bin_dir, "codex", _STUB_CODEX)
    root = _openai_key_root_naming_an_endpoint(tmp_path)
    monkeypatch.setenv("MINDS_ACCOUNTS_ROOT", str(root))

    result = run_task("Tidy the notes.", cwd=tmp_path, timeout_seconds=8.0)

    observed = json.loads(result.text)
    assert observed["codex_home"] == str(root / "o1")
    argv = observed["argv"]
    endpoint_at = argv.index('openai_base_url="http://127.0.0.1:4000/v1"')
    assert argv[endpoint_at - 1] == "-c"
    assert endpoint_at < argv.index("--ignore-user-config")


def test_run_task_on_an_openai_sign_in_names_no_endpoint_to_codex(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stub_bin_dir: Path
) -> None:
    write_stub_executable(stub_bin_dir, "codex", _STUB_CODEX)
    root = _openai_sign_in_root(tmp_path, monkeypatch)
    (root / "o1" / "config.toml").write_text(
        'openai_base_url = "http://127.0.0.1:4000/v1"\n'
    )

    result = run_task("Tidy the notes.", cwd=tmp_path, timeout_seconds=8.0)

    argv = json.loads(result.text)["argv"]
    assert not any(arg.startswith("openai_base_url=") for arg in argv)


def test_codex_that_outlives_its_timeout_raises_provider_timeout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stub_bin_dir: Path
) -> None:
    write_stub_executable(stub_bin_dir, "codex", _HANGING_STUB)
    _openai_sign_in_root(tmp_path, monkeypatch)

    with pytest.raises(ProviderTimeoutError, match="did not finish within 1s"):
        complete("hello", system="Answer briefly.", timeout_seconds=1.0)


def test_a_missing_cli_raises_provider_call_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _openai_sign_in_root(tmp_path, monkeypatch)
    empty_bin_dir = tmp_path / "empty-bin"
    empty_bin_dir.mkdir()
    monkeypatch.setenv("PATH", str(empty_bin_dir))

    with pytest.raises(ProviderCallError, match="could not start codex"):
        complete("hello", system="Answer briefly.", timeout_seconds=8.0)


def _complete_through(
    cli: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    anthropic_snapshot_path: str,
    *,
    timeout_seconds: float,
) -> AIResult:
    """One completion on an account whose provider runs ``cli``."""
    if cli == "codex":
        _openai_sign_in_root(tmp_path, monkeypatch)
        return complete(
            "hello", system="Answer briefly.", timeout_seconds=timeout_seconds
        )
    elif cli == "pi":
        _pi_root(
            tmp_path,
            monkeypatch,
            lane="opencode-go",
            display="Opencode Go",
            provider_id="opencode-go",
        )
        return complete(
            "hello", system="Answer briefly.", timeout_seconds=timeout_seconds
        )
    elif cli == "agy":
        _google_root(tmp_path, monkeypatch)
        return complete(
            "hello", system="Answer briefly.", timeout_seconds=timeout_seconds
        )
    elif cli == "grok":
        root = write_ai_accounts(tmp_path / "accounts", [("x1", "grok", "Grok")])
        write_grok_sign_in(root / "x1")
        monkeypatch.setenv("MINDS_ACCOUNTS_ROOT", str(root))
        return complete(
            "hello", system="Answer briefly.", timeout_seconds=timeout_seconds
        )
    else:
        account = _anthropic_account(tmp_path)
        credential = read_ai_credential(
            account, anthropic_snapshot_path=anthropic_snapshot_path
        )
        return _complete_on(account, credential, timeout_seconds=timeout_seconds)


def _read_until_closed(fd: int, *, timeout_seconds: float) -> tuple[bytes, bool]:
    """What a fifo's writers wrote to it, and whether all of them closed it within the timeout."""
    deadline = time.monotonic() + timeout_seconds
    received = b""
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0 or not select.select([fd], [], [], remaining)[0]:
            return received, False
        chunk = os.read(fd, 4096)
        if not chunk:
            return received, True
        received += chunk


@pytest.mark.parametrize("cli", ["claude", "codex", "pi", "agy", "grok"])
def test_a_call_that_times_out_ends_every_process_its_cli_started(
    cli: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    anthropic_snapshot_path: str,
    stub_bin_dir: Path,
) -> None:
    write_stub_executable(stub_bin_dir, cli, _STUB_LEAVING_A_GRANDCHILD)
    fifo = tmp_path / "grandchild.fifo"
    os.mkfifo(fifo)
    monkeypatch.setenv("STUB_GRANDCHILD_FIFO", str(fifo))
    fifo_fd = os.open(fifo, os.O_RDONLY | os.O_NONBLOCK)
    try:
        with pytest.raises(ProviderTimeoutError, match="did not finish within 3s"):
            _complete_through(
                cli, tmp_path, monkeypatch, anthropic_snapshot_path, timeout_seconds=3.0
            )
        received, is_closed = _read_until_closed(fifo_fd, timeout_seconds=5.0)
    finally:
        os.close(fifo_fd)

    grandchild_pid = int(received)
    if not is_closed:
        os.kill(grandchild_pid, signal.SIGKILL)
    assert is_closed


@pytest.mark.parametrize("cli", ["claude", "codex", "pi", "agy", "grok"])
def test_a_cli_printing_bytes_that_are_not_utf8_raises_provider_call_error(
    cli: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    anthropic_snapshot_path: str,
    stub_bin_dir: Path,
) -> None:
    write_stub_executable(stub_bin_dir, cli, _STUB_PRINTING_NON_UTF8)

    with pytest.raises(ProviderCallError, match="exited 1: .*bad bytes"):
        _complete_through(
            cli, tmp_path, monkeypatch, anthropic_snapshot_path, timeout_seconds=8.0
        )


@pytest.mark.parametrize("cli", ["claude", "codex", "pi", "agy", "grok"])
def test_a_cli_that_cannot_be_run_raises_provider_call_error(
    cli: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    anthropic_snapshot_path: str,
    stub_bin_dir: Path,
) -> None:
    (stub_bin_dir / cli).write_text("not a program")
    monkeypatch.setenv("PATH", str(stub_bin_dir))

    with pytest.raises(ProviderCallError, match=f"could not start {cli}"):
        _complete_through(
            cli, tmp_path, monkeypatch, anthropic_snapshot_path, timeout_seconds=8.0
        )


def test_complete_runs_pi_on_a_key_account_with_its_provider_and_default_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stub_bin_dir: Path
) -> None:
    write_stub_executable(stub_bin_dir, "pi", _STUB_PI)
    root = _pi_root(
        tmp_path, monkeypatch, lane="api-key", display="Groq", provider_id="groq"
    )
    for name in ("GROQ_API_KEY", "ANTHROPIC_API_KEY", "AWS_PROFILE"):
        monkeypatch.setenv(name, "ambient")
    monkeypatch.setenv("MNGR_AGENT_STATE_DIR", str(tmp_path / "agent-state"))

    result = complete(
        "Classify: invoice overdue",
        system="You are a classifier.",
        timeout_seconds=8.0,
    )

    observed = json.loads(result.text)
    argv = observed["argv"]
    assert argv[argv.index("--provider") + 1] == "groq"
    assert argv[argv.index("--model") + 1] == "openai/gpt-oss-120b"
    assert "--no-tools" in argv
    assert "Classify: invoice overdue" not in argv
    assert observed["system_prompt"] == "You are a classifier."
    assert observed["stdin"] == "Classify: invoice overdue"
    assert observed["agent_dir"] == str(root / "p1")
    assert observed["leaked"] == []
    assert Path(observed["cwd"]).resolve() != Path.cwd().resolve()
    assert result.provider is AIProvider.API_KEY
    assert result.account_id == "p1"
    assert result.billing is AIBilling.API_KEY
    assert result.cost_usd == 0.0042
    assert result.model == "openai/gpt-oss-120b"
    assert result.usage == AIUsage(
        input_tokens=11, output_tokens=4, cache_read_tokens=2, cache_write_tokens=0
    )


def test_complete_on_an_anthropic_key_added_through_the_api_key_option_runs_pi_on_the_small_default(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stub_bin_dir: Path
) -> None:
    write_stub_executable(stub_bin_dir, "pi", _STUB_PI)
    _pi_root(
        tmp_path,
        monkeypatch,
        lane="api-key",
        display="Anthropic",
        provider_id="anthropic",
    )

    result = complete("hello", system="Answer briefly.", timeout_seconds=8.0)

    argv = json.loads(result.text)["argv"]
    assert argv[argv.index("--provider") + 1] == "anthropic"
    assert argv[argv.index("--model") + 1] == "claude-haiku-4-5"
    assert result.model == "claude-haiku-4-5"


def test_complete_passes_the_callers_model_to_pi(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stub_bin_dir: Path
) -> None:
    write_stub_executable(stub_bin_dir, "pi", _STUB_PI)
    _pi_root(
        tmp_path,
        monkeypatch,
        lane="openrouter",
        display="OpenRouter",
        provider_id="openrouter",
    )

    result = complete(
        "hello",
        system="Answer briefly.",
        model="anthropic/claude-sonnet-4.5",
        timeout_seconds=8.0,
    )

    argv = json.loads(result.text)["argv"]
    assert argv[argv.index("--provider") + 1] == "openrouter"
    assert argv[argv.index("--model") + 1] == "anthropic/claude-sonnet-4.5"
    assert result.model == "anthropic/claude-sonnet-4.5"
    assert result.provider is AIProvider.OPENROUTER


def test_complete_on_opencode_go_is_billed_to_the_subscription(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stub_bin_dir: Path
) -> None:
    write_stub_executable(stub_bin_dir, "pi", _STUB_PI)
    _pi_root(
        tmp_path,
        monkeypatch,
        lane="opencode-go",
        display="Opencode Go",
        provider_id="opencode-go",
    )

    result = complete("hello", system="Answer briefly.", timeout_seconds=8.0)

    assert result.provider is AIProvider.OPENCODE_GO
    assert result.billing is AIBilling.SUBSCRIPTION
    assert result.cost_usd is None
    assert result.model == "kimi-k2.6"
    assert result.usage is not None and result.usage.input_tokens == 11


def test_complete_on_a_pi_provider_without_a_default_requires_a_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stub_bin_dir: Path
) -> None:
    write_stub_executable(stub_bin_dir, "pi", _STUB_PI)
    _pi_root(
        tmp_path,
        monkeypatch,
        lane="api-key",
        display="Some New Provider",
        provider_id="some-new-provider",
    )

    with pytest.raises(ModelRequiredError, match="'some-new-provider'.*model="):
        complete("hello", system="Answer briefly.", timeout_seconds=8.0)
    result = complete(
        "hello", system="Answer briefly.", model="m1", timeout_seconds=8.0
    )

    argv = json.loads(result.text)["argv"]
    assert argv[argv.index("--provider") + 1] == "some-new-provider"
    assert argv[argv.index("--model") + 1] == "m1"


def test_run_task_runs_pi_with_tools_in_the_given_directory_and_instructions_appended(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stub_bin_dir: Path
) -> None:
    write_stub_executable(stub_bin_dir, "pi", _STUB_PI)
    _pi_root(
        tmp_path,
        monkeypatch,
        lane="openrouter",
        display="OpenRouter",
        provider_id="openrouter",
    )
    work_dir = tmp_path / "work"
    work_dir.mkdir()

    result = run_task(
        "Tidy the notes.",
        instructions="Only touch notes/.",
        cwd=work_dir,
        timeout_seconds=8.0,
    )

    observed = json.loads(result.text)
    assert Path(observed["cwd"]).resolve() == work_dir.resolve()
    assert "--no-tools" not in observed["argv"]
    assert observed["appended"] == "Only touch notes/."
    assert observed["system_prompt"] is None
    assert observed["stdin"] == "Tidy the notes."
    assert result.billing is AIBilling.API_KEY
    assert result.cost_usd == 0.0042


def test_pi_whose_model_call_fails_raises_provider_call_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stub_bin_dir: Path
) -> None:
    write_stub_executable(stub_bin_dir, "pi", _FAILING_STUB_PI)
    _pi_root(tmp_path, monkeypatch, lane="api-key", display="Groq", provider_id="groq")

    with pytest.raises(
        ProviderCallError, match="pi's model call failed: 401 invalid key"
    ):
        complete("hello", system="Answer briefly.", timeout_seconds=8.0)


def test_pi_that_exits_non_zero_raises_with_its_stderr(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stub_bin_dir: Path
) -> None:
    write_stub_executable(stub_bin_dir, "pi", _STUB_PI_EXITING)
    _pi_root(tmp_path, monkeypatch, lane="api-key", display="Groq", provider_id="groq")

    with pytest.raises(
        ProviderCallError, match="pi exited 1: No API key found for groq."
    ):
        complete("hello", system="Answer briefly.", timeout_seconds=8.0)


def test_complete_runs_agy_on_a_home_linking_the_google_accounts_sign_in(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stub_bin_dir: Path
) -> None:
    write_stub_executable(stub_bin_dir, "agy", _STUB_AGY)
    root = _google_root(tmp_path, monkeypatch)
    for name in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "AGY_ADC_AUTH"):
        monkeypatch.setenv(name, "ambient")
    monkeypatch.setenv("MNGR_AGENT_STATE_DIR", str(tmp_path / "agent-state"))

    result = complete("hello", system="Answer briefly.", timeout_seconds=8.0)

    observed = json.loads(result.text)
    token_path = Path(".gemini", "antigravity-cli", "antigravity-oauth-token")
    assert not Path(observed["home"]).is_relative_to(root)
    assert observed["home_entries"] == [
        ".gemini",
        ".gemini/antigravity-cli",
        ".gemini/antigravity-cli/antigravity-oauth-token",
    ]
    assert observed["token_link"] == str(root / "g1" / token_path)
    assert not Path(observed["home"]).exists()
    assert observed["auto_update"] == "true"
    assert observed["leaked"] == []
    assert observed["gemini_api_key"] is None
    assert observed["stdin"] == "Answer briefly.\n\nhello"
    argv = observed["argv"]
    assert '--settings={"agentMode":"","toolPermission":"strict"}' in argv
    assert "--output-format=json" in argv
    assert "--disable-slash-commands" in argv
    assert "--dangerously-skip-permissions" not in argv
    assert not any(arg.startswith("--model") for arg in argv)
    run_dir = Path(observed["cwd"]).resolve()
    assert not run_dir.is_relative_to(Path.cwd().resolve())
    assert Path(observed["pwd_target"]) == run_dir
    assert result.provider is AIProvider.GOOGLE
    assert result.billing is AIBilling.SUBSCRIPTION
    assert result.cost_usd is None
    assert result.model is None
    assert result.usage == AIUsage(
        input_tokens=12, output_tokens=8, cache_read_tokens=8, cache_write_tokens=0
    )
    assert result.raw["conversation_id"] == "c1"


def _gemini_key_account(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stub_bin_dir: Path
) -> tuple[AIAccount, AICredential, Path]:
    """The Gemini API key account of ``_google_key_root``, its credential, and the file an agy run would write."""
    write_stub_executable(stub_bin_dir, "agy", _MARKING_STUB)
    marker = tmp_path / "agy-ran"
    monkeypatch.setenv("STUB_MARKER", str(marker))
    root = _google_key_root(tmp_path, monkeypatch)
    account = resolve_ai_account("g1", root)
    credential = read_ai_credential(
        account, anthropic_snapshot_path=str(tmp_path / "unused.env")
    )
    return account, credential, marker


def test_complete_on_a_gemini_api_key_calls_the_gemini_api_through_litellm_on_the_default_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stub_bin_dir: Path
) -> None:
    account, credential, agy_marker = _gemini_key_account(
        tmp_path, monkeypatch, stub_bin_dir
    )
    requests: list[LiteLLMRequest] = []

    result = _complete_on(
        account, credential, litellm_caller=_recording_litellm(requests)
    )

    [request] = requests
    assert request.model == f"gemini/{DEFAULT_GEMINI_API_MODEL}"
    assert request.api_key.get_secret_value() == "AIza-account-key-3391"
    assert request.api_base is None
    assert (request.system, request.prompt) == (
        "You are a classifier.",
        "Classify: invoice overdue",
    )
    assert result.provider is AIProvider.GOOGLE
    assert result.model == DEFAULT_GEMINI_API_MODEL
    assert result.billing is AIBilling.API_KEY
    assert result.cost_usd == 0.003
    assert result.text == "billing"
    assert not agy_marker.exists()


def test_complete_on_a_gemini_api_key_passes_the_callers_model_to_the_gemini_api(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stub_bin_dir: Path
) -> None:
    account, credential, agy_marker = _gemini_key_account(
        tmp_path, monkeypatch, stub_bin_dir
    )
    requests: list[LiteLLMRequest] = []

    result = _complete_on(
        account,
        credential,
        model="gemini-4-neon",
        litellm_caller=_recording_litellm(requests),
    )

    assert requests[0].model == "gemini/gemini-4-neon"
    assert result.model == "gemini-4-neon"
    assert not agy_marker.exists()


def test_calls_on_a_gemini_api_key_that_names_an_endpoint_go_to_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stub_bin_dir: Path
) -> None:
    """complete() hands litellm the endpoint with the API version; run_task() exports it to agy as it is."""
    write_stub_executable(stub_bin_dir, "agy", _STUB_AGY)
    root = _google_key_root(tmp_path, monkeypatch)
    write_agy_gemini_base_url(root / "g1", "http://127.0.0.1:4000")
    monkeypatch.delenv("GOOGLE_GEMINI_BASE_URL", raising=False)
    account = resolve_ai_account("g1", root)
    credential = read_ai_credential(
        account, anthropic_snapshot_path=str(tmp_path / "unused.env")
    )
    requests: list[LiteLLMRequest] = []
    work_dir = tmp_path / "work"
    work_dir.mkdir()

    _complete_on(account, credential, litellm_caller=_recording_litellm(requests))
    task_result = run_task("Tidy the notes.", cwd=work_dir, timeout_seconds=8.0)

    assert requests[0].api_base == "http://127.0.0.1:4000/v1beta"
    assert json.loads(task_result.text)["gemini_base_url"] == "http://127.0.0.1:4000"


def test_run_task_on_a_gemini_api_key_runs_agy_on_the_key_with_every_tool_approved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stub_bin_dir: Path
) -> None:
    write_stub_executable(stub_bin_dir, "agy", _STUB_AGY)
    _google_key_root(tmp_path, monkeypatch)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    work_dir = tmp_path / "work"
    work_dir.mkdir()

    result = run_task("Tidy the notes.", cwd=work_dir, timeout_seconds=8.0)

    observed = json.loads(result.text)
    assert observed["gemini_api_key"] == "AIza-account-key-3391"
    assert observed["gemini_base_url"] is None
    assert observed["home_entries"] == []
    assert observed["token_link"] is None
    assert Path(observed["cwd"]).resolve() == work_dir.resolve()
    argv = observed["argv"]
    assert "--dangerously-skip-permissions" in argv
    assert [arg for arg in argv if arg.startswith("--settings")] == [
        '--settings={"modelProvider":"gemini"}'
    ]
    assert result.billing is AIBilling.API_KEY
    assert result.cost_usd is None


def test_run_task_runs_agy_with_every_tool_approved_in_the_given_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stub_bin_dir: Path
) -> None:
    write_stub_executable(stub_bin_dir, "agy", _STUB_AGY)
    _google_root(tmp_path, monkeypatch)
    work_dir = tmp_path / "work"
    work_dir.mkdir()

    result = run_task(
        "Tidy the notes.",
        instructions="Only touch notes/.",
        cwd=work_dir,
        timeout_seconds=8.0,
    )

    observed = json.loads(result.text)
    assert Path(observed["cwd"]).resolve() == work_dir.resolve()
    assert "--dangerously-skip-permissions" in observed["argv"]
    assert observed["stdin"] == "Only touch notes/.\n\nTidy the notes."


def test_run_task_runs_agy_through_a_link_for_a_hidden_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stub_bin_dir: Path
) -> None:
    write_stub_executable(stub_bin_dir, "agy", _STUB_AGY)
    _google_root(tmp_path, monkeypatch)
    work_dir = tmp_path / ".hidden" / "work"
    work_dir.mkdir(parents=True)

    result = run_task("Tidy the notes.", cwd=work_dir, timeout_seconds=8.0)

    observed = json.loads(result.text)
    assert observed["pwd_is_link"] is True
    assert not any(part.startswith(".") for part in Path(observed["pwd_env"]).parts)
    assert Path(observed["pwd_target"]) == work_dir.resolve()
    assert Path(observed["cwd"]).resolve() == work_dir.resolve()


def _failing_cli(
    monkeypatch: pytest.MonkeyPatch,
    stub_bin_dir: Path,
    cli: str,
    *,
    stdout: str,
    stderr: str,
    exit_code: int,
) -> None:
    write_stub_executable(stub_bin_dir, cli, _FAILING_STUB)
    monkeypatch.setenv("STUB_STDOUT", stdout)
    monkeypatch.setenv("STUB_STDERR", stderr)
    monkeypatch.setenv("STUB_EXIT", str(exit_code))


def _agy_result_line(**fields: object) -> str:
    return json.dumps({"status": "ERROR", "response": "", **fields}) + "\n"


def test_agy_reporting_an_error_status_raises_provider_call_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stub_bin_dir: Path
) -> None:
    _failing_cli(
        monkeypatch,
        stub_bin_dir,
        "agy",
        stdout=_agy_result_line(
            error="invalid model selection", finished_reason="error"
        ),
        stderr="",
        exit_code=1,
    )
    _google_root(tmp_path, monkeypatch)

    with pytest.raises(
        ProviderCallError, match="agy exited 1: invalid model selection"
    ):
        complete("hello", system="Answer briefly.", timeout_seconds=8.0)


_AGY_API_ERROR_LINE = (
    'AGY_ERROR: {"code":400,"status":"INVALID_ARGUMENT",'
    '"message":"API key not valid. Please pass a valid API key."}\n'
)


@pytest.mark.parametrize(
    ("stdout", "stderr", "raised", "message"),
    [
        pytest.param(
            _agy_result_line(
                status="SUCCESS",
                response="half an ans",
                finished_reason="print_timeout",
            ),
            "",
            ProviderTimeoutError,
            "agy hit its print timeout",
            id="print-timeout-result",
        ),
        pytest.param(
            _agy_result_line(error="model call failed", finished_reason="error"),
            _AGY_API_ERROR_LINE,
            ProviderCallError,
            "agy exited 3: model call failed; stderr: AGY_ERROR: .*API key not valid",
            id="error-result",
        ),
        pytest.param(
            "",
            _AGY_API_ERROR_LINE,
            ProviderCallError,
            "agy exited 3: AGY_ERROR: .*API key not valid",
            id="no-result-api-error",
        ),
        pytest.param(
            "",
            "[agy] print timeout (7.5s) expired\n",
            ProviderTimeoutError,
            "agy hit its print timeout: \\[agy\\] print timeout",
            id="no-result-print-timeout",
        ),
    ],
)
def test_agy_exiting_3_is_a_timeout_only_when_its_print_timeout_expired(
    stdout: str,
    stderr: str,
    raised: type[Exception],
    message: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    stub_bin_dir: Path,
) -> None:
    """agy exits 3 on its print timeout and on a turn that failed on a model or API error;
    only the result's ``finished_reason``, or the stderr line without a result, tells them apart."""
    _failing_cli(
        monkeypatch, stub_bin_dir, "agy", stdout=stdout, stderr=stderr, exit_code=3
    )
    _google_root(tmp_path, monkeypatch)

    with pytest.raises(raised, match=message):
        complete("hello", system="Answer briefly.", timeout_seconds=8.0)


def test_agy_refuses_an_empty_prompt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stub_bin_dir: Path
) -> None:
    write_stub_executable(stub_bin_dir, "agy", _MARKING_STUB)
    marker = tmp_path / "agy-ran"
    monkeypatch.setenv("STUB_MARKER", str(marker))
    _google_root(tmp_path, monkeypatch)

    with pytest.raises(ProviderCallError, match="empty prompt"):
        run_task(" \n", cwd=tmp_path, timeout_seconds=8.0)

    assert not marker.exists()


def _files_under(directory: Path) -> list[Path]:
    return sorted(path.relative_to(directory) for path in directory.rglob("*"))


def _google_account_whose_agy_writes_in_its_home(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stub_bin_dir: Path
) -> tuple[Path, Path]:
    """A Google account whose agy writes in its home; returns the account folder and the file the stub records that home in."""
    write_stub_executable(stub_bin_dir, "agy", _STUB_AGY_WRITING_IN_ITS_HOME)
    home_record = tmp_path / "agy-home"
    monkeypatch.setenv("STUB_HOME_RECORD", str(home_record))
    return _google_root(tmp_path, monkeypatch) / "g1", home_record


def _assert_the_call_left_nothing_but_the_refreshed_token(
    account_dir: Path, account_files: list[Path], home_record: Path
) -> None:
    home = Path(home_record.read_text())
    assert not home.is_relative_to(account_dir)
    assert not home.exists()
    assert _files_under(account_dir) == account_files
    token = account_dir / ".gemini" / "antigravity-cli" / "antigravity-oauth-token"
    assert token.read_text() == "refreshed-token"


@pytest.mark.parametrize("call", ["complete", "run_task"])
def test_an_agy_call_writes_in_a_home_it_deletes_and_refreshes_the_accounts_token(
    call: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stub_bin_dir: Path
) -> None:
    account_dir, home_record = _google_account_whose_agy_writes_in_its_home(
        tmp_path, monkeypatch, stub_bin_dir
    )
    account_files = _files_under(account_dir)

    if call == "complete":
        result = complete("hello", system="Answer briefly.", timeout_seconds=8.0)
    else:
        result = run_task("Tidy the notes.", cwd=tmp_path, timeout_seconds=8.0)

    assert result.text == "ok"
    _assert_the_call_left_nothing_but_the_refreshed_token(
        account_dir, account_files, home_record
    )


@pytest.mark.parametrize(
    ("environment", "raised", "message"),
    [
        pytest.param(
            {"STUB_EXIT": "1"}, ProviderCallError, "quota exhausted", id="error"
        ),
        pytest.param(
            {"STUB_EXIT": "3"},
            ProviderTimeoutError,
            "print timeout",
            id="print-timeout",
        ),
        pytest.param(
            {"STUB_HANG": "1"},
            ProviderTimeoutError,
            "did not finish within 3s",
            id="timeout",
        ),
    ],
)
def test_an_agy_call_that_fails_deletes_its_home(
    environment: dict[str, str],
    raised: type[Exception],
    message: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    stub_bin_dir: Path,
) -> None:
    account_dir, home_record = _google_account_whose_agy_writes_in_its_home(
        tmp_path, monkeypatch, stub_bin_dir
    )
    account_files = _files_under(account_dir)
    for name, value in environment.items():
        monkeypatch.setenv(name, value)

    with pytest.raises(raised, match=message):
        complete("hello", system="Answer briefly.", timeout_seconds=3.0)

    _assert_the_call_left_nothing_but_the_refreshed_token(
        account_dir, account_files, home_record
    )


def _contents_under(directory: Path) -> dict[Path, bytes]:
    return {
        path.relative_to(directory): path.read_bytes()
        for path in directory.rglob("*")
        if path.is_file()
    }


def test_complete_runs_grok_with_no_tools_on_a_home_it_deletes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stub_bin_dir: Path
) -> None:
    root = _grok_root(tmp_path, monkeypatch, stub_bin_dir)
    account_dir = root / "x1"
    account_contents = _contents_under(account_dir)
    for name in ("XAI_API_KEY", "GROK_SANDBOX", "CURSOR_API_KEY"):
        monkeypatch.setenv(name, "ambient")
    monkeypatch.setenv("MNGR_AGENT_STATE_DIR", str(tmp_path / "agent-state"))

    result = complete("hello", system="Answer briefly.", timeout_seconds=8.0)

    observed = json.loads(result.text)
    home = Path((tmp_path / "grok-home").read_text())
    assert not home.is_relative_to(account_dir)
    assert not home.exists()
    assert observed["home_entries"] == ["config.toml"]
    assert observed["config"] == (account_dir / "config.toml").read_text()
    assert observed["config_is_link"] is False
    assert observed["auth_path"] == str(account_dir / "auth.json")
    assert _contents_under(account_dir) == account_contents
    assert observed["leaked"] == []
    assert set(observed["pins"].values()) <= {"0", "1", "false"}
    assert observed["system_prompt"] == "Answer briefly."
    assert observed["stdin"] == "Answer briefly.\n\nhello"
    assert observed["cwd_entries"] == []
    assert not Path(observed["cwd"]).resolve().is_relative_to(Path.cwd().resolve())
    argv = observed["argv"]
    assert "Answer briefly." not in argv
    assert argv[argv.index("--max-turns") + 1] == "1"
    assert "--always-approve" not in argv
    assert "--model" not in argv
    assert result.provider is AIProvider.GROK
    assert result.account_id == "x1"
    assert result.billing is AIBilling.SUBSCRIPTION
    assert result.cost_usd is None
    assert result.model == "grok-4.7"
    assert result.usage == AIUsage(
        input_tokens=20, output_tokens=5, cache_read_tokens=8, cache_write_tokens=2
    )
    assert result.raw["stopReason"] == "end_turn"


def test_complete_passes_the_callers_model_to_grok(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stub_bin_dir: Path
) -> None:
    _grok_root(tmp_path, monkeypatch, stub_bin_dir)

    result = complete(
        "hello", system="Answer briefly.", model="grok-4.6", timeout_seconds=8.0
    )

    argv = json.loads(result.text)["argv"]
    assert argv[argv.index("--model") + 1] == "grok-4.6"
    assert result.model == "grok-4.6"


@pytest.mark.parametrize(
    "system", ["- Answer in one word.", "--verbose answers are fine."]
)
def test_complete_gives_grok_a_system_prompt_that_starts_with_a_dash(
    system: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    stub_bin_dir: Path,
) -> None:
    _grok_root(tmp_path, monkeypatch, stub_bin_dir)

    result = complete("hello", system=system, timeout_seconds=8.0)

    observed = json.loads(result.text)
    assert observed["system_prompt"] == system
    assert system not in observed["argv"]


def test_run_task_runs_grok_with_every_tool_approved_in_the_given_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stub_bin_dir: Path
) -> None:
    root = _grok_root(tmp_path, monkeypatch, stub_bin_dir)
    work_dir = tmp_path / "work"
    work_dir.mkdir()
    (work_dir / "notes.md").write_text("notes")

    result = run_task(
        "Tidy the notes.",
        instructions="Only touch notes.md.",
        provider="grok",
        cwd=work_dir,
        timeout_seconds=8.0,
    )

    observed = json.loads(result.text)
    assert Path(observed["cwd"]).resolve() == work_dir.resolve()
    assert observed["cwd_entries"] == ["notes.md"]
    assert "--always-approve" in observed["argv"]
    assert observed["system_prompt"] is None
    assert observed["stdin"] == "Only touch notes.md.\n\nTidy the notes."
    assert observed["auth_path"] == str(root / "x1" / "auth.json")
    assert not Path((tmp_path / "grok-home").read_text()).exists()
    assert result.provider is AIProvider.GROK


def test_a_grok_call_that_refreshes_the_sign_in_leaves_the_refreshed_one_in_the_account(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stub_bin_dir: Path
) -> None:
    account_dir = _grok_root(tmp_path, monkeypatch, stub_bin_dir) / "x1"
    account_files = _files_under(account_dir)
    monkeypatch.setenv("STUB_REFRESH", "1")

    run_task("Tidy the notes.", cwd=tmp_path, timeout_seconds=8.0)

    assert _files_under(account_dir) == account_files
    assert "refreshed-token" in (account_dir / "auth.json").read_text()


@pytest.mark.parametrize(
    ("environment", "raised", "message"),
    [
        pytest.param(
            {"STUB_EXIT": "1"},
            ProviderCallError,
            "grok exited 1: Couldn't start session: not signed in",
            id="error",
        ),
        pytest.param(
            {"STUB_STOP_REASON": "max_tokens"},
            ProviderCallError,
            "grok gave no answer \\(stopReason='max_tokens'\\)",
            id="cut-off",
        ),
        pytest.param(
            {"STUB_HANG": "1"},
            ProviderTimeoutError,
            "grok did not finish within 3s",
            id="timeout",
        ),
    ],
)
def test_a_grok_call_that_fails_deletes_its_home_and_leaves_the_account_as_it_was(
    environment: dict[str, str],
    raised: type[Exception],
    message: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    stub_bin_dir: Path,
) -> None:
    account_dir = _grok_root(tmp_path, monkeypatch, stub_bin_dir) / "x1"
    account_contents = _contents_under(account_dir)
    for name, value in environment.items():
        monkeypatch.setenv(name, value)

    with pytest.raises(raised, match=message):
        complete("hello", system="Answer briefly.", timeout_seconds=3.0)

    assert not Path((tmp_path / "grok-home").read_text()).exists()
    assert _contents_under(account_dir) == account_contents


def test_complete_on_a_signed_out_grok_account_raises_before_running_grok(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stub_bin_dir: Path
) -> None:
    root = _grok_root(tmp_path, monkeypatch, stub_bin_dir)
    (root / "x1" / "auth.json").unlink()

    with pytest.raises(
        NoUsableAccountError, match=r"Grok account Grok \(Grok Build\) is signed out"
    ):
        complete("hello", system="Answer briefly.", timeout_seconds=8.0)

    assert not (tmp_path / "grok-home").exists()


@pytest.mark.parametrize("system", ["", " \n"])
def test_complete_refuses_an_empty_system_prompt_before_running_the_cli(
    system: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    stub_bin_dir: Path,
) -> None:
    write_stub_executable(stub_bin_dir, "pi", _MARKING_STUB)
    marker = tmp_path / "pi-ran"
    monkeypatch.setenv("STUB_MARKER", str(marker))
    _pi_root(tmp_path, monkeypatch, lane="api-key", display="Groq", provider_id="groq")

    with pytest.raises(EmptySystemPromptError, match="non-empty system prompt"):
        complete("hello", system=system, timeout_seconds=8.0)

    assert not marker.exists()


def test_pin_anthropic_key_snapshots_the_accounts_key_and_proxy(
    tmp_path: Path, anthropic_snapshot_path: str
) -> None:
    account = _anthropic_account(tmp_path)
    (account.account_dir / "settings.json").write_text(
        json.dumps(
            {
                "env": {
                    "ANTHROPIC_API_KEY": "sk-ant-key",
                    "ANTHROPIC_BASE_URL": "https://proxy/",
                }
            }
        )
    )

    written = pin_anthropic_key_of_account(
        account, anthropic_snapshot_path=anthropic_snapshot_path
    )

    assert written == anthropic_snapshot_path
    assert (
        Path(written).read_text()
        == "ANTHROPIC_API_KEY=sk-ant-key\nANTHROPIC_BASE_URL=https://proxy/\n"
    )


@pytest.mark.parametrize(
    ("lane", "display"), [("anthropic", "Anthropic"), ("openai", "OpenAI")]
)
def test_pin_anthropic_key_refuses_an_account_without_an_anthropic_key(
    lane: str, display: str, tmp_path: Path, anthropic_snapshot_path: str
) -> None:
    root = write_ai_accounts(tmp_path / "accounts", [("acct", lane, display)])
    (root / "acct" / "auth.json").write_text(json.dumps(_CHATGPT_AUTH))
    account = resolve_ai_account("acct", root)

    with pytest.raises(NoUsableAccountError, match="no key to pin"):
        pin_anthropic_key_of_account(
            account, anthropic_snapshot_path=anthropic_snapshot_path
        )

    assert not Path(anthropic_snapshot_path).exists()


@pytest.mark.parametrize(
    ("default_account", "named", "expected"),
    [("o1", None, "a1"), ("a2", None, "a2"), ("a2", "o1", "o1")],
)
def test_resolve_anthropic_pin_account_is_the_named_account_else_the_anthropic_providers(
    default_account: str, named: str | None, expected: str, tmp_path: Path
) -> None:
    root = write_ai_accounts(
        tmp_path / "accounts",
        [
            ("a1", "anthropic", "Anthropic"),
            ("o1", "openai", "OpenAI"),
            ("a2", "anthropic", "Anthropic"),
        ],
        mru="a2",
        default_account=default_account,
    )

    assert resolve_anthropic_pin_account(named, root).account_id == expected


def test_pin_anthropic_key_pins_the_anthropic_providers_key_while_the_default_is_another_provider(
    tmp_path: Path, anthropic_snapshot_path: str
) -> None:
    root = write_ai_accounts(
        tmp_path / "accounts",
        [("o1", "openai", "OpenAI"), ("a1", "anthropic", "Anthropic")],
        mru="o1",
    )
    (root / "a1" / "settings.json").write_text(
        json.dumps({"env": {"ANTHROPIC_API_KEY": "sk-ant-key"}})
    )

    pin_anthropic_key_of_account(
        resolve_anthropic_pin_account(None, root),
        anthropic_snapshot_path=anthropic_snapshot_path,
    )

    assert resolve_ai_account(None, root).account_id == "o1"
    assert Path(anthropic_snapshot_path).read_text() == "ANTHROPIC_API_KEY=sk-ant-key\n"


def test_ai_result_rejects_a_cost_on_subscription_billing() -> None:
    with pytest.raises(pydantic.ValidationError, match="no dollar cost"):
        AIResult(
            text="billing",
            provider=AIProvider.ANTHROPIC,
            account_id="a1",
            model="claude-haiku-4-5",
            usage=None,
            billing=AIBilling.SUBSCRIPTION,
            cost_usd=0.1,
            raw={},
        )


def _claude_error_result(text: str, **fields: object) -> str:
    """A ``claude -p`` JSON result for a failed model request: ``is_error`` under ``subtype`` success (2.1.328)."""
    return (
        json.dumps(
            {
                "type": "result",
                "subtype": "success",
                "is_error": True,
                "result": text,
                "total_cost_usd": 0,
                "usage": {"input_tokens": 0, "output_tokens": 0},
                **fields,
            }
        )
        + "\n"
    )


def _codex_failed_turn(message: str) -> str:
    return "".join(
        json.dumps(event) + "\n"
        for event in (
            {"type": "thread.started", "thread_id": "t1"},
            {"type": "turn.started"},
            {"type": "turn.failed", "error": {"message": message}},
        )
    )


def _pi_failed_call(error_message: str) -> str:
    return "".join(
        json.dumps(record) + "\n"
        for record in (
            {"type": "session", "version": 3, "id": "s1"},
            {
                "type": "message_end",
                "message": {
                    "role": "assistant",
                    "content": [],
                    "stopReason": "error",
                    "errorMessage": error_message,
                },
            },
        )
    )


_CLAUDE_FIVE_HOUR_LIMIT = _claude_error_result(
    "You've hit your 5-hour limit · resets 1:50pm (America/Los_Angeles)",
    api_error_status=429,
    api_error="usage_limit_reached",
)
# codex 0.169.0's wording for a spent ChatGPT plan, as its rollout records it.
_CODEX_USAGE_LIMIT_MESSAGE = (
    "You’ve hit your usage limit. Upgrade to Pro (https://chatgpt.com/explore/pro), visit "
    "https://chatgpt.com/settings/usage to purchase more credits or try again at 5:00 PM."
)
# pi 0.87.1's message for the ChatGPT backend's usage_limit_reached.
_PI_CHATGPT_USAGE_LIMIT = _pi_failed_call(
    "You have hit your ChatGPT usage limit (plus plan). Try again in ~42 min."
)
# Grok Build 2.0.13's result for a spent plan, which it names rate_limit like a throttle.
_GROK_SPENT_PLAN = json.dumps(
    {
        "stopReason": "rate_limit",
        "type": "result",
        "subtype": "error",
        "is_error": True,
        "result": "You've hit your usage limit Get Cursor Pro for more Agent usage, unlimited Tab, and more.",
    }
)
# Measured from pi run against a bogus Anthropic key.
_PI_REJECTED_KEY = _pi_failed_call(
    '401 {"type":"error","error":{"type":"authentication_error","message":"API key is invalid."},"request_id":null}'
)


@pytest.mark.parametrize(
    ("cli", "stdout", "stderr", "exit_code", "raised", "kind", "message"),
    [
        pytest.param(
            "claude",
            _CLAUDE_FIVE_HOUR_LIMIT,
            "",
            1,
            ProviderUsageLimitError,
            AIFailureKind.USAGE_LIMIT,
            "You've hit your 5-hour limit",
            id="claude-usage-limit",
        ),
        pytest.param(
            "claude",
            _CLAUDE_FIVE_HOUR_LIMIT,
            "",
            0,
            ProviderUsageLimitError,
            AIFailureKind.USAGE_LIMIT,
            "You've hit your 5-hour limit",
            id="claude-usage-limit-exiting-0",
        ),
        pytest.param(
            "claude",
            _claude_error_result(
                "API Error: Request rejected (429) · this may be a temporary capacity issue.",
                api_error_status=429,
            ),
            "",
            1,
            ProviderCallError,
            AIFailureKind.RATE_LIMIT,
            "Request rejected \\(429\\)",
            id="claude-transient-throttle",
        ),
        pytest.param(
            "claude",
            _claude_error_result(
                "Invalid API key · Fix external API key", api_error_status=401
            ),
            "",
            1,
            ProviderAuthError,
            AIFailureKind.AUTH,
            "Invalid API key",
            id="claude-rejected-key",
        ),
        # Claude Code's wording for a revoked sign-in names no credential, so only the 401 says it is one.
        pytest.param(
            "claude",
            _claude_error_result(
                "OAuth token revoked · Please run /login", api_error_status=401
            ),
            "",
            1,
            ProviderAuthError,
            AIFailureKind.AUTH,
            "OAuth token revoked",
            id="claude-revoked-sign-in",
        ),
        pytest.param(
            "claude",
            "",
            "Prompt is too long",
            1,
            ProviderCallError,
            AIFailureKind.CONTEXT_TOO_LONG,
            "Prompt is too long",
            id="claude-context-too-long-on-stderr",
        ),
        pytest.param(
            "claude",
            json.dumps(
                {
                    "type": "result",
                    "subtype": "success",
                    "is_error": False,
                    "result": "Your error says Invalid API key: you've hit your 5-hour limit.",
                    "total_cost_usd": 0.001,
                }
            ),
            "",
            1,
            ProviderCallError,
            None,
            "claude -p exited 1: .*Invalid API key",
            id="claude-answer-exiting-1",
        ),
        pytest.param(
            "claude",
            json.dumps(
                {
                    "type": "result",
                    "subtype": "error_during_execution",
                    "is_error": True,
                    "errors": [],
                }
            ),
            "Error: Invalid API key · Please run /login",
            1,
            ProviderAuthError,
            AIFailureKind.AUTH,
            "no error detail reported; stderr: Error: Invalid API key",
            id="claude-error-result-explained-on-stderr",
        ),
        pytest.param(
            "codex",
            _codex_failed_turn(_CODEX_USAGE_LIMIT_MESSAGE),
            "",
            1,
            ProviderUsageLimitError,
            AIFailureKind.USAGE_LIMIT,
            "hit your usage limit",
            id="codex-usage-limit",
        ),
        pytest.param(
            "codex",
            _codex_failed_turn("unexpected status 401 Unauthorized"),
            "",
            1,
            ProviderAuthError,
            AIFailureKind.AUTH,
            "exited 1: codex exec turn failed: unexpected status 401 Unauthorized",
            id="codex-rejected-sign-in",
        ),
        pytest.param(
            "codex",
            "",
            "Error: unexpected status 401 Unauthorized: Incorrect API key provided",
            1,
            ProviderAuthError,
            AIFailureKind.AUTH,
            "401 Unauthorized",
            id="codex-rejected-sign-in-on-stderr-alone",
        ),
        pytest.param(
            "pi",
            _PI_CHATGPT_USAGE_LIMIT,
            "",
            0,
            ProviderUsageLimitError,
            AIFailureKind.USAGE_LIMIT,
            "hit your ChatGPT usage limit",
            id="pi-usage-limit",
        ),
        pytest.param(
            "pi",
            _PI_CHATGPT_USAGE_LIMIT,
            "",
            1,
            ProviderUsageLimitError,
            AIFailureKind.USAGE_LIMIT,
            "hit your ChatGPT usage limit",
            id="pi-usage-limit-exiting-1-with-nothing-on-stderr",
        ),
        pytest.param(
            "pi",
            _PI_CHATGPT_USAGE_LIMIT,
            "(node:4242) [DEP0040] DeprecationWarning: The `punycode` module is deprecated.",
            1,
            ProviderUsageLimitError,
            AIFailureKind.USAGE_LIMIT,
            "hit your ChatGPT usage limit",
            id="pi-usage-limit-exiting-1-with-a-warning-on-stderr",
        ),
        pytest.param(
            "pi",
            _pi_failed_call("Connection error."),
            "(node:4242) [DEP0040] DeprecationWarning: The `punycode` module is deprecated.",
            1,
            ProviderCallError,
            None,
            "pi exited 1: pi's model call failed: Connection error.; stderr: ",
            id="pi-unclassified-failure-exiting-1-with-a-warning-on-stderr",
        ),
        pytest.param(
            "pi",
            _PI_REJECTED_KEY,
            "",
            0,
            ProviderAuthError,
            AIFailureKind.AUTH,
            "API key is invalid",
            id="pi-rejected-key",
        ),
        pytest.param(
            "agy",
            _agy_result_line(
                error="You have exhausted your quota on this model.",
                finished_reason="error",
            ),
            "",
            1,
            ProviderUsageLimitError,
            AIFailureKind.USAGE_LIMIT,
            "exhausted your quota",
            id="agy-usage-limit",
        ),
        pytest.param(
            "agy",
            _agy_result_line(error="model call failed", finished_reason="error"),
            _AGY_API_ERROR_LINE,
            3,
            ProviderAuthError,
            AIFailureKind.AUTH,
            "API key not valid",
            id="agy-rejected-key",
        ),
        pytest.param(
            "grok",
            _GROK_SPENT_PLAN,
            "",
            0,
            ProviderUsageLimitError,
            AIFailureKind.USAGE_LIMIT,
            "hit your usage limit",
            id="grok-usage-limit",
        ),
        pytest.param(
            "grok",
            _GROK_SPENT_PLAN,
            "",
            1,
            ProviderUsageLimitError,
            AIFailureKind.USAGE_LIMIT,
            "hit your usage limit",
            id="grok-usage-limit-exiting-1",
        ),
        pytest.param(
            "grok",
            json.dumps(
                {
                    "stopReason": "rate_limit",
                    "type": "result",
                    "subtype": "error",
                    "is_error": True,
                    "result": "Rate limit exceeded",
                }
            ),
            "",
            1,
            ProviderCallError,
            AIFailureKind.RATE_LIMIT,
            "grok exited 1: Rate limit exceeded",
            id="grok-throttle-named-by-its-stop-reason-exiting-1",
        ),
        pytest.param(
            "grok",
            json.dumps(
                {
                    "stopReason": "max_tokens",
                    "type": "result",
                    "subtype": "success",
                    "is_error": False,
                    "result": "Your error says Invalid API key: you've hit your usage limit and",
                }
            ),
            "",
            1,
            ProviderCallError,
            None,
            "grok exited 1: no output",
            id="grok-cut-off-answer-exiting-1",
        ),
        pytest.param(
            "grok",
            "",
            "Error: not signed in",
            1,
            ProviderAuthError,
            AIFailureKind.AUTH,
            "not signed in",
            id="grok-signed-out",
        ),
    ],
)
def test_a_failed_call_raises_the_error_its_cli_names_with_the_providers_words(
    cli: str,
    stdout: str,
    stderr: str,
    exit_code: int,
    raised: type[ProviderCallError],
    kind: AIFailureKind | None,
    message: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    anthropic_snapshot_path: str,
    stub_bin_dir: Path,
) -> None:
    _failing_cli(
        monkeypatch,
        stub_bin_dir,
        cli,
        stdout=stdout,
        stderr=stderr,
        exit_code=exit_code,
    )

    with pytest.raises(ProviderCallError, match=message) as error:
        _complete_through(
            cli, tmp_path, monkeypatch, anthropic_snapshot_path, timeout_seconds=8.0
        )

    assert (type(error.value), error.value.kind) == (raised, kind)


_LUNA = codex_model_entry("gpt-5.6-luna", efforts=("low", "medium", "high"))
_NEWER_LUNA = codex_model_entry("gpt-6-luna", efforts=("low", "medium", "high"))
_DEFAULT_SOL = codex_model_entry(
    "gpt-6.2-sol", efforts=("low", "medium", "high", "xhigh", "max"), is_default=True
)


def _codex_argv(result: AIResult) -> list[str]:
    argv = json.loads(result.text)["argv"]
    assert isinstance(argv, list)
    return argv


def _codex_model_of(argv: list[str]) -> str | None:
    return argv[argv.index("--model") + 1] if "--model" in argv else None


def _codex_effort_of(argv: list[str]) -> str | None:
    efforts = [
        argument for argument in argv if argument.startswith("model_reasoning_effort=")
    ]
    return json.loads(efforts[0].partition("=")[2]) if efforts else None


def test_complete_on_a_chatgpt_sign_in_runs_the_newest_small_model_the_account_offers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stub_bin_dir: Path
) -> None:
    write_stub_executable(stub_bin_dir, "codex", _STUB_CODEX)
    _openai_sign_in_root(tmp_path, monkeypatch, _DEFAULT_SOL, _LUNA, _NEWER_LUNA)

    result = complete("hello", system="Answer briefly.", timeout_seconds=8.0)

    assert _codex_model_of(_codex_argv(result)) == "gpt-6-luna"
    assert result.model == "gpt-6-luna"
    assert result.effort is None


def test_complete_on_a_chatgpt_sign_in_with_no_small_model_runs_the_default(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stub_bin_dir: Path
) -> None:
    write_stub_executable(stub_bin_dir, "codex", _STUB_CODEX)
    _openai_sign_in_root(tmp_path, monkeypatch, _DEFAULT_SOL)

    result = complete("hello", system="Answer briefly.", timeout_seconds=8.0)

    assert _codex_model_of(_codex_argv(result)) is None
    assert result.model is None


def test_complete_runs_the_model_the_caller_names_over_the_small_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stub_bin_dir: Path
) -> None:
    write_stub_executable(stub_bin_dir, "codex", _STUB_CODEX)
    _openai_sign_in_root(tmp_path, monkeypatch, _DEFAULT_SOL, _LUNA)

    result = complete(
        "hello", system="Answer briefly.", model="gpt-6.2-sol", timeout_seconds=8.0
    )

    assert _codex_model_of(_codex_argv(result)) == "gpt-6.2-sol"
    assert result.model == "gpt-6.2-sol"


def test_a_small_model_the_account_refuses_falls_back_to_the_default(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stub_bin_dir: Path
) -> None:
    write_stub_executable(stub_bin_dir, "codex", _STUB_CODEX)
    _openai_sign_in_root(tmp_path, monkeypatch, _DEFAULT_SOL, _LUNA)
    monkeypatch.setenv("STUB_REFUSED_MODEL", "gpt-5.6-luna")

    result = complete(
        "hello",
        system="Answer briefly.",
        effort=AIEffort.MAX,
        timeout_seconds=8.0,
    )

    argv = _codex_argv(result)
    assert _codex_model_of(argv) is None
    assert result.model is None
    assert (_codex_effort_of(argv), result.effort) == ("max", AIEffort.MAX)


def test_a_failure_on_the_default_model_too_names_both_failures_and_keeps_its_kind(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stub_bin_dir: Path
) -> None:
    write_stub_executable(stub_bin_dir, "codex", _STUB_CODEX)
    _openai_sign_in_root(tmp_path, monkeypatch, _DEFAULT_SOL, _LUNA)
    monkeypatch.setenv("STUB_REFUSED_MODEL", "gpt-5.6-luna")
    monkeypatch.setenv("STUB_DEFAULT_FAILURE", _CODEX_USAGE_LIMIT_MESSAGE)

    with pytest.raises(ProviderUsageLimitError) as raised:
        complete("hello", system="Answer briefly.", timeout_seconds=8.0)

    assert "gpt-5.6-luna: " in str(raised.value)
    assert "the account's default model: " in str(raised.value)


@pytest.mark.parametrize(
    ("message", "raised"),
    [
        pytest.param(
            _CODEX_USAGE_LIMIT_MESSAGE, ProviderUsageLimitError, id="usage-limit"
        ),
        pytest.param(
            "unexpected status 401 Unauthorized",
            ProviderAuthError,
            id="rejected-sign-in",
        ),
    ],
)
def test_a_small_model_failing_for_the_whole_account_is_not_tried_again_on_the_default(
    message: str,
    raised: type[ProviderCallError],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    stub_bin_dir: Path,
) -> None:
    _failing_cli(
        monkeypatch,
        stub_bin_dir,
        "codex",
        stdout=_codex_failed_turn(message),
        stderr="",
        exit_code=1,
    )
    runs = tmp_path / "runs"
    monkeypatch.setenv("STUB_RUNS", str(runs))
    _openai_sign_in_root(tmp_path, monkeypatch, _DEFAULT_SOL, _LUNA)

    with pytest.raises(raised) as failure:
        complete("hello", system="Answer briefly.", timeout_seconds=8.0)

    assert "the account's default model" not in str(failure.value)
    assert runs.read_text().splitlines() == ["ran"]


def test_a_model_the_caller_names_is_not_replaced_when_it_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stub_bin_dir: Path
) -> None:
    write_stub_executable(stub_bin_dir, "codex", _STUB_CODEX)
    _openai_sign_in_root(tmp_path, monkeypatch, _DEFAULT_SOL, _LUNA)
    monkeypatch.setenv("STUB_REFUSED_MODEL", "gpt-5.6-luna")

    with pytest.raises(ProviderCallError, match="model gpt-5.6-luna is not supported"):
        complete(
            "hello",
            system="Answer briefly.",
            model="gpt-5.6-luna",
            timeout_seconds=8.0,
        )


def test_a_small_model_that_times_out_is_not_tried_again_on_the_default(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stub_bin_dir: Path
) -> None:
    write_stub_executable(stub_bin_dir, "codex", _STUB_CODEX)
    _openai_sign_in_root(tmp_path, monkeypatch, _DEFAULT_SOL, _LUNA)
    monkeypatch.setenv("STUB_HANGING_MODEL", "gpt-5.6-luna")
    started = time.monotonic()

    with pytest.raises(ProviderTimeoutError):
        complete("hello", system="Answer briefly.", timeout_seconds=1.0)

    assert time.monotonic() - started < 4.0


def test_a_slow_refusal_and_a_hanging_default_end_within_the_calls_timeout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stub_bin_dir: Path
) -> None:
    write_stub_executable(stub_bin_dir, "codex", _STUB_CODEX)
    _openai_sign_in_root(tmp_path, monkeypatch, _DEFAULT_SOL, _LUNA)
    monkeypatch.setenv("STUB_REFUSED_MODEL", "gpt-5.6-luna")
    monkeypatch.setenv("STUB_REFUSAL_SECONDS", "1.5")
    monkeypatch.setenv("STUB_HANGING_DEFAULT", "1")
    started = time.monotonic()

    with pytest.raises(ProviderTimeoutError):
        complete("hello", system="Answer briefly.", timeout_seconds=2.5)

    assert time.monotonic() - started < 3.5


def test_a_chatgpt_sign_in_with_no_kept_model_list_has_its_codex_list_it_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stub_bin_dir: Path
) -> None:
    write_stub_executable(stub_bin_dir, "codex", _STUB_CODEX)
    root = _openai_sign_in_root(tmp_path, monkeypatch)
    kept = codex_model_options_path(root / "o1")
    kept.unlink()
    monkeypatch.setenv("STUB_CODEX_MODELS", json.dumps([_DEFAULT_SOL, _LUNA]))
    record = tmp_path / "probes.jsonl"
    monkeypatch.setenv("STUB_CODEX_RECORD", str(record))

    first = complete("hello", system="Answer briefly.", timeout_seconds=8.0)
    second = complete("hello", system="Answer briefly.", timeout_seconds=8.0)

    assert (first.model, second.model) == ("gpt-5.6-luna", "gpt-5.6-luna")
    assert len(record.read_text().splitlines()) == 1
    assert read_codex_model_entries(kept) == (_DEFAULT_SOL, _LUNA)


def test_a_chatgpt_sign_in_whose_codex_lists_nothing_runs_the_default(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stub_bin_dir: Path
) -> None:
    write_stub_executable(stub_bin_dir, "codex", _STUB_CODEX)
    root = _openai_sign_in_root(tmp_path, monkeypatch)
    codex_model_options_path(root / "o1").unlink()

    result = complete("hello", system="Answer briefly.", timeout_seconds=8.0)

    assert result.model is None
    assert not codex_model_options_path(root / "o1").exists()


@pytest.mark.parametrize(
    ("asked", "ran"),
    [
        (AIEffort.OFF, AIEffort.LOW),
        (AIEffort.MEDIUM, AIEffort.MEDIUM),
        (AIEffort.MAX, AIEffort.HIGH),
    ],
)
def test_effort_on_a_codex_model_is_clamped_to_the_levels_that_model_lists(
    asked: AIEffort,
    ran: AIEffort,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    stub_bin_dir: Path,
) -> None:
    write_stub_executable(stub_bin_dir, "codex", _STUB_CODEX)
    _openai_sign_in_root(tmp_path, monkeypatch, _DEFAULT_SOL, _LUNA)

    result = complete(
        "hello", system="Answer briefly.", effort=asked, timeout_seconds=8.0
    )

    assert _codex_effort_of(_codex_argv(result)) == ran.value
    assert result.effort is ran


def test_effort_on_a_codex_model_the_account_does_not_list_runs_in_codexs_range(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stub_bin_dir: Path
) -> None:
    write_stub_executable(stub_bin_dir, "codex", _STUB_CODEX)
    _openai_sign_in_root(tmp_path, monkeypatch, _DEFAULT_SOL)

    result = complete(
        "hello",
        system="Answer briefly.",
        model="gpt-7-nova",
        effort=AIEffort.MAX,
        timeout_seconds=8.0,
    )

    codex_highest = EFFORT_LEVELS_BY_ROUTE[EffortRoute.CODEX][-1]
    assert _codex_effort_of(_codex_argv(result)) == codex_highest.value
    assert result.effort is codex_highest


def test_run_task_on_a_chatgpt_sign_in_keeps_the_default_model_at_its_levels(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stub_bin_dir: Path
) -> None:
    write_stub_executable(stub_bin_dir, "codex", _STUB_CODEX)
    _openai_sign_in_root(tmp_path, monkeypatch, _DEFAULT_SOL, _LUNA)

    result = run_task(
        "Tidy the notes.", cwd=tmp_path, effort="max", timeout_seconds=8.0
    )

    argv = _codex_argv(result)
    assert _codex_model_of(argv) is None
    assert (_codex_effort_of(argv), result.effort) == ("max", AIEffort.MAX)


def test_run_task_with_no_effort_names_none_to_codex(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stub_bin_dir: Path
) -> None:
    write_stub_executable(stub_bin_dir, "codex", _STUB_CODEX)
    _openai_sign_in_root(tmp_path, monkeypatch, _DEFAULT_SOL, _LUNA)

    result = run_task("Tidy the notes.", cwd=tmp_path, timeout_seconds=8.0)

    assert _codex_effort_of(_codex_argv(result)) is None
    assert result.effort is None


@pytest.mark.parametrize("call", ["complete", "run_task"])
def test_an_unknown_effort_raises_before_running_anything(
    call: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stub_bin_dir: Path
) -> None:
    write_stub_executable(stub_bin_dir, "pi", _MARKING_STUB)
    marker = tmp_path / "pi-ran"
    monkeypatch.setenv("STUB_MARKER", str(marker))
    _pi_root(tmp_path, monkeypatch, lane="api-key", display="Groq", provider_id="groq")

    with pytest.raises(UnknownEffortError, match="'extreme'"):
        if call == "complete":
            complete("hello", system="Answer briefly.", effort="extreme")
        else:
            run_task("hello", cwd=tmp_path, effort="extreme")

    assert not marker.exists()


def _claude_sign_in_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = write_ai_accounts(tmp_path / "accounts", [("a1", "anthropic", "Anthropic")])
    monkeypatch.setenv("MINDS_ACCOUNTS_ROOT", str(root))
    return root


@pytest.mark.parametrize(
    ("asked", "flag", "disable_thinking", "ran"),
    [
        (AIEffort.OFF, "low", "1", AIEffort.OFF),
        ("minimal", "low", None, AIEffort.LOW),
        (AIEffort.MAX, "max", None, AIEffort.MAX),
        (None, None, None, None),
    ],
)
def test_effort_on_a_claude_sign_in_is_its_effort_flag_or_thinking_turned_off(
    asked: AIEffort | str | None,
    flag: str | None,
    disable_thinking: str | None,
    ran: AIEffort | None,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    anthropic_snapshot_path: str,
    stub_bin_dir: Path,
) -> None:
    write_stub_executable(stub_bin_dir, "claude", _STUB_CLAUDE)
    monkeypatch.delenv("CLAUDE_CODE_DISABLE_THINKING", raising=False)
    _claude_sign_in_root(tmp_path, monkeypatch)

    result = complete(
        "hello", system="Answer briefly.", effort=asked, timeout_seconds=8.0
    )

    observed = json.loads(result.text)
    argv = observed["argv"]
    assert (argv[argv.index("--effort") + 1] if "--effort" in argv else None) == flag
    assert observed["disable_thinking"] == disable_thinking
    assert result.effort is ran


def test_run_task_on_a_claude_sign_in_names_the_effort(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    anthropic_snapshot_path: str,
    stub_bin_dir: Path,
) -> None:
    write_stub_executable(stub_bin_dir, "claude", _STUB_CLAUDE)
    _claude_sign_in_root(tmp_path, monkeypatch)

    result = run_task(
        "Tidy the notes.", cwd=tmp_path, effort=AIEffort.HIGH, timeout_seconds=8.0
    )

    argv = json.loads(result.text)["argv"]
    assert argv[argv.index("--effort") + 1] == "high"
    assert result.effort is AIEffort.HIGH


def test_effort_on_an_anthropic_key_goes_to_litellm_with_its_providers_levels(
    tmp_path: Path, anthropic_snapshot_path: str
) -> None:
    account = _anthropic_account(tmp_path)
    (account.account_dir / "settings.json").write_text(
        json.dumps({"env": {"ANTHROPIC_API_KEY": "sk-ant-key"}})
    )
    credential = read_ai_credential(
        account, anthropic_snapshot_path=anthropic_snapshot_path
    )
    requests: list[LiteLLMRequest] = []

    result = _complete_on(
        account,
        credential,
        litellm_caller=_recording_litellm(requests),
        effort=AIEffort.MEDIUM,
    )

    assert requests[0].effort is AIEffort.MEDIUM
    assert (
        requests[0].effort_levels
        == EFFORT_LEVELS_BY_ROUTE[EffortRoute.LITELLM_ANTHROPIC]
    )
    assert result.effort is AIEffort.MEDIUM


def test_effort_on_a_gemini_key_goes_to_litellm_with_geminis_levels(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stub_bin_dir: Path
) -> None:
    account, credential, _ = _gemini_key_account(tmp_path, monkeypatch, stub_bin_dir)
    requests: list[LiteLLMRequest] = []

    _complete_on(
        account,
        credential,
        litellm_caller=_recording_litellm(requests),
        effort=AIEffort.MAX,
    )

    assert (
        requests[0].effort_levels == EFFORT_LEVELS_BY_ROUTE[EffortRoute.LITELLM_GEMINI]
    )


def test_effort_on_a_google_sign_in_is_clamped_to_agys_levels(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stub_bin_dir: Path
) -> None:
    write_stub_executable(stub_bin_dir, "agy", _STUB_AGY)
    _google_root(tmp_path, monkeypatch)

    result = complete(
        "hello", system="Answer briefly.", effort=AIEffort.OFF, timeout_seconds=8.0
    )

    assert "--effort=low" in json.loads(result.text)["argv"]
    assert result.effort is AIEffort.LOW


def test_effort_on_a_grok_sign_in_is_clamped_to_groks_levels(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stub_bin_dir: Path
) -> None:
    _grok_root(tmp_path, monkeypatch, stub_bin_dir)

    result = complete(
        "hello", system="Answer briefly.", effort=AIEffort.MAX, timeout_seconds=8.0
    )

    argv = json.loads(result.text)["argv"]
    assert argv[argv.index("--reasoning-effort") + 1] == "high"
    assert result.effort is AIEffort.HIGH


def _pi_thinking(result: AIResult) -> str | None:
    argv = json.loads(result.text)["argv"]
    return argv[argv.index("--thinking") + 1] if "--thinking" in argv else None


def test_a_pi_completion_naming_no_effort_runs_with_thinking_off(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stub_bin_dir: Path
) -> None:
    write_stub_executable(stub_bin_dir, "pi", _STUB_PI)
    _pi_root(tmp_path, monkeypatch, lane="api-key", display="Groq", provider_id="groq")

    result = complete("hello", system="Answer briefly.", timeout_seconds=8.0)

    assert (_pi_thinking(result), result.effort) == ("off", AIEffort.OFF)


@pytest.mark.parametrize("call", ["complete", "run_task"])
def test_effort_on_pi_is_its_thinking_level(
    call: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stub_bin_dir: Path
) -> None:
    write_stub_executable(stub_bin_dir, "pi", _STUB_PI)
    _pi_root(tmp_path, monkeypatch, lane="api-key", display="Groq", provider_id="groq")

    if call == "complete":
        result = complete(
            "hello", system="Answer briefly.", effort="xhigh", timeout_seconds=8.0
        )
    else:
        result = run_task("hello", cwd=tmp_path, effort="xhigh", timeout_seconds=8.0)

    assert (_pi_thinking(result), result.effort) == ("xhigh", AIEffort.XHIGH)


def test_a_pi_task_naming_no_effort_leaves_pis_default(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stub_bin_dir: Path
) -> None:
    write_stub_executable(stub_bin_dir, "pi", _STUB_PI)
    _pi_root(tmp_path, monkeypatch, lane="api-key", display="Groq", provider_id="groq")

    result = run_task("hello", cwd=tmp_path, timeout_seconds=8.0)

    assert (_pi_thinking(result), result.effort) == (None, None)
