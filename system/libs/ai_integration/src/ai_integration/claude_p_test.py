"""Unit tests for the copyable ``claude_p`` helper.

These guard the parts that are easy to get wrong and that the module docstring
promises: flag emission per scenario, the success-vs-error JSON arm handling, the
session-var scrub, and how a call from a service launches ``claude`` (against a
stub ``claude`` on ``PATH``, since the real binary needs a live sign-in).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from ai_integration import claude_p
from ai_integration.data_types import AIEffort
from ai_integration.testing import UNREADABLE_INDEX_CONTENTS, write_ai_accounts


def test_completion_argv_disables_tools_and_sets_system() -> None:
    argv = claude_p._completion_argv(
        "classify this",
        model="claude-haiku-4-5",
        system="You are a classifier.",
    )
    assert argv[:2] == ["claude", "-p"]
    assert (
        "--output-format" in argv and argv[argv.index("--output-format") + 1] == "json"
    )
    assert argv[argv.index("--system-prompt") + 1] == "You are a classifier."
    # tools="" is the meaningful "disable every tool" value and must be emitted.
    assert argv[argv.index("--tools") + 1] == ""
    assert "--append-system-prompt" not in argv
    assert "--permission-mode" not in argv


def test_completion_argv_does_not_persist_its_session() -> None:
    argv = claude_p._completion_argv(
        "classify this", model="claude-haiku-4-5", system="You are a classifier."
    )
    assert "--no-session-persistence" in argv


def test_task_argv_keeps_tools_and_sets_permission_mode() -> None:
    argv = claude_p._task_argv(
        "do work",
        model="claude-haiku-4-5",
        system=None,
        append_system="Only touch data/.",
        permission_mode="bypassPermissions",
    )
    # tools=None leaves the flag off entirely, inheriting the default tool set.
    assert "--tools" not in argv
    assert argv[argv.index("--append-system-prompt") + 1] == "Only touch data/."
    assert argv[argv.index("--permission-mode") + 1] == "bypassPermissions"
    assert "--system-prompt" not in argv


def test_task_argv_does_not_persist_its_session() -> None:
    argv = claude_p._task_argv(
        "do work",
        model="claude-haiku-4-5",
        system=None,
        append_system=None,
        permission_mode="bypassPermissions",
    )
    assert "--no-session-persistence" in argv


def test_dash_leading_prompt_follows_the_option_terminator() -> None:
    prompt = "---\nname: some-skill\n---\nSummarize this skill."
    completion = claude_p._completion_argv(
        prompt, model="claude-haiku-4-5", system="You summarize."
    )
    task = claude_p._task_argv(
        prompt,
        model="claude-haiku-4-5",
        system=None,
        append_system=None,
        permission_mode="bypassPermissions",
    )
    for argv in (completion, task):
        assert argv[-2:] == ["--", prompt]
        assert argv.index("--") == len(argv) - 2


def _success_payload(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "subtype": "success",
        "is_error": False,
        "result": "the answer",
        "total_cost_usd": 0.0123,
        "usage": {
            "input_tokens": 100,
            "output_tokens": 20,
            "cache_read_input_tokens": 5,
            "cache_creation_input_tokens": 7,
        },
    }
    payload.update(overrides)
    return payload


def test_parse_result_rejects_non_object_payloads() -> None:
    # claude -p is asked for --output-format json, but a list / number / null is
    # still possible external output; validation must surface it as ClaudeCLIError
    # rather than letting a non-object reach the field reads.
    for payload in ([1, 2, 3], "a string", 42, None):
        with pytest.raises(claude_p.ClaudeCLIError, match="expected result shape"):
            claude_p._parse_result(payload)


def test_parse_result_rejects_wrong_typed_fields() -> None:
    # A present-but-wrong-typed field is malformed output: a non-string result or
    # a non-numeric cost fails validation rather than being silently accepted.
    with pytest.raises(claude_p.ClaudeCLIError, match="expected result shape"):
        claude_p._parse_result(_success_payload(result=123))
    with pytest.raises(claude_p.ClaudeCLIError, match="expected result shape"):
        claude_p._parse_result(_success_payload(total_cost_usd="free"))


def test_parse_result_success_extracts_text_cost_and_usage() -> None:
    result = claude_p._parse_result(_success_payload())
    assert result.text == "the answer"
    assert result.cost_usd == 0.0123
    assert result.usage.input_tokens == 100
    assert result.usage.output_tokens == 20
    assert result.usage.cache_read_tokens == 5
    assert result.usage.cache_write_tokens == 7
    assert result.raw["subtype"] == "success"


def test_parse_result_raises_on_error_arm() -> None:
    payload = {
        "subtype": "error_max_turns",
        "is_error": True,
        "errors": ["hit the turn limit"],
        "total_cost_usd": 0.5,
        "usage": {"input_tokens": 1, "output_tokens": 1},
    }
    with pytest.raises(claude_p.ClaudeCLIError, match="error_max_turns"):
        claude_p._parse_result(payload)


def test_parse_result_error_arm_tolerates_non_string_errors() -> None:
    # claude -p output is external JSON: a non-string element in 'errors' must
    # still raise ClaudeCLIError (with the detail stringified), not a TypeError
    # from str.join inside the error path.
    payload = {
        "subtype": "error_during_execution",
        "is_error": True,
        "errors": [{"code": 42}, "and a string"],
        "total_cost_usd": 0.5,
        "usage": {"input_tokens": 1, "output_tokens": 1},
    }
    with pytest.raises(claude_p.ClaudeCLIError, match="and a string"):
        claude_p._parse_result(payload)


def test_parse_result_raises_when_subtype_not_success() -> None:
    # is_error may be absent/false but a non-success subtype must still raise,
    # rather than be treated as an empty-text success.
    with pytest.raises(claude_p.ClaudeCLIError):
        claude_p._parse_result(_success_payload(subtype="error_during_execution"))


def test_parse_result_raises_on_missing_result_text() -> None:
    payload = _success_payload()
    del payload["result"]
    with pytest.raises(claude_p.ClaudeCLIError, match="result"):
        claude_p._parse_result(payload)


def test_parse_result_raises_on_missing_cost() -> None:
    payload = _success_payload()
    del payload["total_cost_usd"]
    with pytest.raises(claude_p.ClaudeCLIError, match="total_cost_usd"):
        claude_p._parse_result(payload)


def test_parse_result_defaults_cache_tokens_to_zero() -> None:
    result = claude_p._parse_result(
        _success_payload(usage={"input_tokens": 3, "output_tokens": 4})
    )
    assert result.usage.cache_read_tokens == 0
    assert result.usage.cache_write_tokens == 0


def test_parse_result_rejects_malformed_usage_tokens() -> None:
    # The usage block is validated too: a non-integer token count is malformed
    # output and raises rather than silently reading as some default.
    with pytest.raises(claude_p.ClaudeCLIError, match="expected result shape"):
        claude_p._parse_result(_success_payload(usage={"input_tokens": "lots"}))


def test_child_env_unsets_session_id(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(claude_p._MAIN_CLAUDE_SESSION_ID, "main-session")
    monkeypatch.setenv("MNGR_AGENT_NAME", "lead")
    env = claude_p._child_env()
    assert claude_p._MAIN_CLAUDE_SESSION_ID not in env
    # Without the opt-in, the mngr identity vars are left in place.
    assert env.get("MNGR_AGENT_NAME") == "lead"


def test_child_env_strips_mngr_vars_when_requested(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MNGR_AGENT_NAME", "lead")
    monkeypatch.setenv("MNGR_AGENT_STATE_DIR", "/tmp/state")
    env = claude_p._child_env(strip_mngr_agent_vars=True)
    assert "MNGR_AGENT_NAME" not in env
    assert "MNGR_AGENT_STATE_DIR" not in env
    # The real environment is untouched (we only scrub the copy).
    assert os.environ.get("MNGR_AGENT_NAME") == "lead"


def _write_claude_accounts(
    home: Path,
    account_ids: tuple[str, ...],
    *,
    mru: str,
    default_account: str | None = None,
    codex_account_ids: tuple[str, ...] = (),
) -> Path:
    """Give ``home`` these claude accounts, in index order; return the accounts root.

    Any ``codex_account_ids`` are written ahead of them, as the oldest accounts.
    """
    return write_ai_accounts(
        home / ".minds" / "accounts",
        [(a, "openai", "OpenAI") for a in codex_account_ids]
        + [(a, "anthropic", "Anthropic") for a in account_ids],
        mru=mru,
        default_account=default_account,
    )


def _make_default_account(home: Path) -> Path:
    """Give ``home`` one claude account, recorded as the most recently used; return its folder."""
    return (
        _write_claude_accounts(home, ("acct-claude",), mru="acct-claude")
        / "acct-claude"
    )


def _use_accounts_under(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Make ``home`` the HOME and its ``.minds/accounts`` the accounts root, as in a workspace."""
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("MINDS_ACCOUNTS_ROOT", str(home / ".minds" / "accounts"))


def test_default_account_is_not_read_from_home(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    _make_default_account(tmp_path)
    monkeypatch.setenv("MINDS_ACCOUNTS_ROOT", str(tmp_path / "empty-accounts"))

    assert "CLAUDE_CONFIG_DIR" not in claude_p._child_env()


def test_child_env_keeps_the_agents_own_account(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Inside an agent, the child runs on the chat's account, not the workspace default."""
    _use_accounts_under(tmp_path, monkeypatch)
    _make_default_account(tmp_path)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", "/accounts/the-chats-own")

    assert claude_p._child_env()["CLAUDE_CONFIG_DIR"] == "/accounts/the-chats-own"


@pytest.mark.parametrize(
    ("default_account", "mru", "expected"),
    [
        pytest.param(
            "acct-oldest", "acct-recent", "acct-oldest", id="pinned-claude-account"
        ),
        pytest.param(
            "acct-codex", "acct-recent", "acct-oldest", id="pinned-codex-account"
        ),
        pytest.param(
            None, "acct-recent", "acct-oldest", id="claude-most-recently-used"
        ),
    ],
)
def test_child_env_runs_on_the_default_claude_account(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    default_account: str | None,
    mru: str,
    expected: str,
) -> None:
    """Outside an agent, the child runs on the Claude account a ``provider="anthropic"`` call
    would: the pinned default when it is a Claude account, else the oldest."""
    _use_accounts_under(tmp_path, monkeypatch)
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    accounts = _write_claude_accounts(
        tmp_path,
        ("acct-oldest", "acct-recent"),
        mru=mru,
        default_account=default_account,
        codex_account_ids=("acct-codex",),
    )

    assert claude_p._child_env()["CLAUDE_CONFIG_DIR"] == str(accounts / expected)


def test_child_env_leaves_config_dir_unset_without_an_account(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With no account to name, the child keeps claude's own default, ~/.claude."""
    _use_accounts_under(tmp_path, monkeypatch)
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)

    assert "CLAUDE_CONFIG_DIR" not in claude_p._child_env()


@pytest.mark.parametrize(
    "contents",
    list(UNREADABLE_INDEX_CONTENTS.values()),
    ids=list(UNREADABLE_INDEX_CONTENTS),
)
def test_child_env_leaves_config_dir_unset_for_an_index_it_cannot_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, contents: bytes
) -> None:
    _use_accounts_under(tmp_path, monkeypatch)
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    accounts = _write_claude_accounts(tmp_path, ("a1",), mru="a1")
    (accounts / "index.json").write_bytes(contents)

    assert "CLAUDE_CONFIG_DIR" not in claude_p._child_env()


# Stands in for claude: reports the config dir it was given and whether its stdin is
# at EOF (readable at once and empty), as the result text of a success payload.
_STUB_CLAUDE = """#!/usr/bin/env python3
import json, os, select
stdin_at_eof = bool(select.select([0], [], [], 1.0)[0]) and os.read(0, 1) == b""
observed = {"config_dir": os.environ.get("CLAUDE_CONFIG_DIR"), "stdin_at_eof": stdin_at_eof}
print(json.dumps({"subtype": "success", "result": json.dumps(observed), "total_cost_usd": 0}))
"""

_SERVICE_CALL = """
from ai_integration.claude_p import claude_p_completion
print(claude_p_completion("hello", system="Answer briefly.").text)
"""


def _complete_from_a_service(tmp_path: Path, home: Path) -> dict[str, object]:
    """Run one completion the way a supervisord service does; return what claude saw.

    The caller's environment has no ``CLAUDE_CONFIG_DIR``, and its stdin is a pipe
    nothing ever closes.
    """
    service_dir = tmp_path / "service"
    service_dir.mkdir()
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    stub = bin_dir / "claude"
    stub.write_text(_STUB_CLAUDE)
    stub.chmod(0o755)
    env = {k: v for k, v in os.environ.items() if k != "CLAUDE_CONFIG_DIR"}
    env["HOME"] = str(home)
    env["MINDS_ACCOUNTS_ROOT"] = str(home / ".minds" / "accounts")
    env["PATH"] = f"{bin_dir}{os.pathsep}{env.get('PATH', '')}"
    stdin_read, stdin_write = os.pipe()
    try:
        proc = subprocess.run(
            [sys.executable, "-c", _SERVICE_CALL],
            cwd=service_dir,
            stdin=stdin_read,
            capture_output=True,
            text=True,
            env=env,
            timeout=8,
        )
    finally:
        os.close(stdin_read)
        os.close(stdin_write)
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)


def test_completion_from_a_service_runs_claude_on_the_default_account(
    tmp_path: Path,
) -> None:
    home = tmp_path / "home"
    account_dir = _make_default_account(home)

    observed = _complete_from_a_service(tmp_path, home)

    assert observed["config_dir"] == str(account_dir)


def test_completion_from_a_service_gives_claude_a_closed_stdin(tmp_path: Path) -> None:
    home = tmp_path / "home"
    _make_default_account(home)

    observed = _complete_from_a_service(tmp_path, home)

    assert observed["stdin_at_eof"] is True


def _isolate_credential_sources(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Path:
    """Point every credential source at an empty tmp dir; return a settings path.

    CLAUDE_CONFIG_DIR points at the tmp dir for settings and the process-env
    credential vars are cleared; each test passes ``_snapshot_path(tmp_path)``
    for the snapshot, so a real one in the workspace never reaches it.
    """
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    _clear_credential_env_vars(monkeypatch)
    return tmp_path / "settings.json"


def _isolate_credential_sources_in_home(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Like ``_isolate_credential_sources``, but as a service sees it: no
    CLAUDE_CONFIG_DIR, and HOME (so ~/.claude and ~/.minds) is the tmp dir."""
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    _use_accounts_under(tmp_path, monkeypatch)
    _clear_credential_env_vars(monkeypatch)


def _snapshot_path(tmp_path: Path) -> str:
    """Where a test's own snapshot lives, laid out as the workspace lays it out."""
    return str(tmp_path / "data" / ".secrets" / "anthropic.env")


def _clear_credential_env_vars(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in ("ANTHROPIC_API_KEY", "ANTHROPIC_BASE_URL", "CLAUDE_CODE_OAUTH_TOKEN"):
        monkeypatch.delenv(var, raising=False)


def test_credentials_prefer_snapshot_over_settings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The setup-time snapshot pins a keyed integration across later auth changes."""
    settings = _isolate_credential_sources(tmp_path, monkeypatch)
    settings.write_text(
        '{"env": {"ANTHROPIC_API_KEY": "sk-new-key", "ANTHROPIC_BASE_URL": "https://new/"}}'
    )
    snapshot = tmp_path / "data" / ".secrets" / "anthropic.env"
    snapshot.parent.mkdir(parents=True)
    snapshot.write_text(
        "ANTHROPIC_API_KEY=sk-pinned-key\nANTHROPIC_BASE_URL=https://pinned/\n"
    )

    creds = claude_p.read_workspace_ai_credentials(_snapshot_path(tmp_path))

    assert creds.api_key == "sk-pinned-key"
    assert creds.base_url == "https://pinned/"


def test_a_snapshotted_key_never_takes_the_settings_base_url(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A key pinned without a base URL stays on the direct API after the account moves to a proxy."""
    settings = _isolate_credential_sources(tmp_path, monkeypatch)
    settings.write_text(
        '{"env": {"ANTHROPIC_API_KEY": "sk-new-key", "ANTHROPIC_BASE_URL": "https://new-proxy/"}}'
    )
    snapshot = tmp_path / "data" / ".secrets" / "anthropic.env"
    snapshot.parent.mkdir(parents=True)
    snapshot.write_text("ANTHROPIC_API_KEY=sk-pinned-key\n")

    creds = claude_p.read_workspace_ai_credentials(_snapshot_path(tmp_path))

    assert creds.api_key == "sk-pinned-key"
    assert creds.base_url is None


def test_credentials_fall_back_to_settings_without_snapshot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _isolate_credential_sources(tmp_path, monkeypatch)
    settings.write_text('{"env": {"ANTHROPIC_API_KEY": "sk-settings-key"}}')

    creds = claude_p.read_workspace_ai_credentials(_snapshot_path(tmp_path))

    assert creds.api_key == "sk-settings-key"
    assert creds.base_url is None


def test_credentials_read_default_claude_dir_without_config_dir_or_account(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With CLAUDE_CONFIG_DIR unset and no provider account, the resolver reads
    the shared ~/.claude/settings.json instead of skipping settings entirely."""
    _isolate_credential_sources_in_home(tmp_path, monkeypatch)
    default_dir = tmp_path / ".claude"
    default_dir.mkdir()
    (default_dir / "settings.json").write_text(
        '{"env": {"ANTHROPIC_API_KEY": "sk-default-dir-key"}}'
    )

    creds = claude_p.read_workspace_ai_credentials(_snapshot_path(tmp_path))

    assert creds.api_key == "sk-default-dir-key"


def test_credentials_read_the_default_account_when_config_dir_env_unset(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A service or cron job reads the workspace's default account, not ~/.claude."""
    _isolate_credential_sources_in_home(tmp_path, monkeypatch)
    account_dir = _make_default_account(tmp_path)
    (account_dir / "settings.json").write_text(
        '{"env": {"ANTHROPIC_API_KEY": "sk-account-key"}}'
    )
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude" / "settings.json").write_text(
        '{"env": {"ANTHROPIC_API_KEY": "sk-shared-key"}}'
    )

    assert (
        claude_p.read_workspace_ai_credentials(_snapshot_path(tmp_path)).api_key
        == "sk-account-key"
    )


def test_credentials_never_take_oauth_token_from_snapshot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A hand-edited token line in the snapshot is ignored: tokens cannot auth API calls."""
    _isolate_credential_sources(tmp_path, monkeypatch)
    snapshot = tmp_path / "data" / ".secrets" / "anthropic.env"
    snapshot.parent.mkdir(parents=True)
    snapshot.write_text("CLAUDE_CODE_OAUTH_TOKEN=sk-ant-oat01-handwritten\n")

    assert (
        claude_p.read_workspace_ai_credentials(_snapshot_path(tmp_path)).oauth_token
        is None
    )


def test_write_snapshot_captures_key_and_base_url_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The snapshot writer records the key + base URL, owner-only, and never the token."""
    settings = _isolate_credential_sources(tmp_path, monkeypatch)
    settings.write_text(
        '{"env": {"ANTHROPIC_API_KEY": "sk-live-key", "ANTHROPIC_BASE_URL": "https://proxy/",'
        ' "CLAUDE_CODE_OAUTH_TOKEN": "sk-ant-oat01-secret"}}'
    )

    written = claude_p.write_anthropic_env_snapshot(_snapshot_path(tmp_path))

    snapshot = Path(written)
    assert written == _snapshot_path(tmp_path)
    content = snapshot.read_text()
    assert (
        content == "ANTHROPIC_API_KEY=sk-live-key\nANTHROPIC_BASE_URL=https://proxy/\n"
    )
    assert (snapshot.stat().st_mode & 0o777) == 0o600


def test_write_snapshot_raises_without_a_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A keyless workspace has nothing to snapshot; the writer says so instead of writing junk."""
    settings = _isolate_credential_sources(tmp_path, monkeypatch)
    settings.write_text('{"env": {"CLAUDE_CODE_OAUTH_TOKEN": "sk-ant-oat01-secret"}}')

    with pytest.raises(claude_p.ClaudeCLIError, match="nothing to snapshot"):
        claude_p.write_anthropic_env_snapshot(_snapshot_path(tmp_path))
    assert not (tmp_path / "data" / ".secrets" / "anthropic.env").exists()


def test_snapshot_path_is_the_workspace_secrets_dir_from_any_cwd() -> None:
    """The snapshot never resolves against the caller's cwd: run from a skill or app
    directory, a relative path would put the key in a file git sees, which Claude
    Code then diffs, key included, into the session transcript."""
    path = claude_p.ANTHROPIC_ENV_SNAPSHOT_PATH
    assert path == "/home/user/workspace/data/.secrets/anthropic.env"


def test_child_env_runs_on_the_named_account_over_claude_config_dir(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", "/accounts/chat")

    env = claude_p._child_env(account_dir="/accounts/named")

    assert env["CLAUDE_CONFIG_DIR"] == "/accounts/named"


_AMBIENT_CREDENTIALS = {
    "ANTHROPIC_API_KEY": "sk-ant-ambient",
    "ANTHROPIC_AUTH_TOKEN": "ambient-auth-token",
    "ANTHROPIC_BASE_URL": "https://ambient/",
    "CLAUDE_CODE_OAUTH_TOKEN": "sk-ant-oat01-ambient",
}


def _set_ambient_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in _AMBIENT_CREDENTIALS.items():
        monkeypatch.setenv(name, value)


def test_child_env_for_a_named_account_drops_the_process_envs_credentials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _set_ambient_credentials(monkeypatch)

    env = claude_p._child_env(account_dir="/accounts/named")

    assert not set(_AMBIENT_CREDENTIALS) & set(env)
    assert os.environ["CLAUDE_CODE_OAUTH_TOKEN"] == "sk-ant-oat01-ambient"


def test_child_env_without_a_named_account_keeps_the_process_envs_credentials(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    _set_ambient_credentials(monkeypatch)

    env = claude_p._child_env()

    assert {name: env[name] for name in _AMBIENT_CREDENTIALS} == _AMBIENT_CREDENTIALS


def test_credentials_of_a_named_account_ignore_the_process_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate_credential_sources(tmp_path, monkeypatch)
    _set_ambient_credentials(monkeypatch)
    named_dir = tmp_path / "named"
    named_dir.mkdir()

    named = claude_p.read_workspace_ai_credentials(
        _snapshot_path(tmp_path), account_dir=str(named_dir)
    )
    unnamed = claude_p.read_workspace_ai_credentials(_snapshot_path(tmp_path))

    assert named == claude_p.WorkspaceAICredentials(
        api_key=None, base_url=None, oauth_token=None
    )
    assert unnamed.api_key == "sk-ant-ambient"


def test_write_snapshot_of_a_named_account_captures_its_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    chat_settings = _isolate_credential_sources(tmp_path, monkeypatch)
    chat_settings.write_text('{"env": {"ANTHROPIC_API_KEY": "sk-chat-key"}}')
    named_dir = tmp_path / "named"
    named_dir.mkdir()
    (named_dir / "settings.json").write_text(
        '{"env": {"ANTHROPIC_API_KEY": "sk-named-key"}}'
    )

    written = claude_p.write_anthropic_env_snapshot(
        _snapshot_path(tmp_path), account_dir=str(named_dir)
    )

    assert Path(written).read_text() == "ANTHROPIC_API_KEY=sk-named-key\n"


def test_credentials_read_the_named_account_not_claude_config_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    chat_settings = _isolate_credential_sources(tmp_path, monkeypatch)
    chat_settings.write_text('{"env": {"ANTHROPIC_API_KEY": "sk-chat-key"}}')
    named_dir = tmp_path / "named"
    named_dir.mkdir()
    (named_dir / "settings.json").write_text(
        '{"env": {"ANTHROPIC_API_KEY": "sk-named-key"}}'
    )

    creds = claude_p.read_workspace_ai_credentials(
        _snapshot_path(tmp_path), account_dir=str(named_dir)
    )

    assert creds.api_key == "sk-named-key"


# Stands in for claude: reports its working directory, argv and CLAUDE_CODE_DISABLE_THINKING as the result text.
_STUB_CLAUDE_REPORTING_ITS_RUN = """#!/usr/bin/env python3
import json, os, sys
observed = {"cwd": os.getcwd(), "argv": sys.argv[1:], "disable_thinking": os.environ.get("CLAUDE_CODE_DISABLE_THINKING")}
print(json.dumps({"subtype": "success", "result": json.dumps(observed), "total_cost_usd": 0}))
"""

_HANGING_STUB_CLAUDE = """#!/usr/bin/env python3
import signal
signal.pause()
"""


def _put_stub_claude_on_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, source: str
) -> None:
    """Put a stub ``claude`` first on PATH, with HOME (so ~/.minds) an empty tmp dir."""
    _use_accounts_under(tmp_path, monkeypatch)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    stub = bin_dir / "claude"
    stub.write_text(source)
    stub.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}")


def test_task_runs_in_the_given_cwd(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _put_stub_claude_on_path(tmp_path, monkeypatch, _STUB_CLAUDE_REPORTING_ITS_RUN)
    work_dir = tmp_path / "work"
    work_dir.mkdir()

    result = claude_p.claude_p_task("do work", cwd=str(work_dir), timeout_seconds=8)

    assert Path(json.loads(result.text)["cwd"]).resolve() == work_dir.resolve()


def test_a_claude_that_outlives_its_timeout_raises_a_timeout_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _put_stub_claude_on_path(tmp_path, monkeypatch, _HANGING_STUB_CLAUDE)

    with pytest.raises(claude_p.ClaudeCLITimeoutError, match="within 1s") as raised:
        claude_p.claude_p_completion(
            "hello", system="Answer briefly.", timeout_seconds=1.0
        )

    assert isinstance(raised.value, claude_p.ClaudeCLIError)


def test_completion_argv_names_no_model_for_the_accounts_default() -> None:
    argv = claude_p._completion_argv(
        "classify this", model=None, system="You are a classifier."
    )

    assert "--model" not in argv


def _completion_observed_by_claude(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    model: str | None = "claude-haiku-4-5",
    effort: AIEffort | None = None,
) -> dict[str, object]:
    """Run one completion on an account folder, the prompt on stdin; return what the stub claude saw."""
    _put_stub_claude_on_path(tmp_path, monkeypatch, _STUB_CLAUDE_REPORTING_ITS_RUN)
    result = claude_p.claude_p_completion(
        "hello",
        system="Answer briefly.",
        model=model,
        strip_mngr_agent_vars=True,
        account_dir=str(tmp_path / "account"),
        timeout_seconds=8,
        is_prompt_text_outside_argv=True,
        effort=effort,
    )
    return json.loads(result.text)


def test_completion_argv_on_an_account_is_the_one_its_callers_have_always_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    observed = _completion_observed_by_claude(tmp_path, monkeypatch)

    argv = observed["argv"]
    assert isinstance(argv, list)
    assert argv[:4] == ["-p", "--output-format", "json", "--system-prompt-file"]
    assert argv[5:] == [
        "--model",
        "claude-haiku-4-5",
        "--tools",
        "",
        "--no-session-persistence",
    ]


def test_completion_on_the_accounts_default_model_names_none(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    observed = _completion_observed_by_claude(tmp_path, monkeypatch, model=None)

    argv = observed["argv"]
    assert isinstance(argv, list)
    assert "--model" not in argv


@pytest.mark.parametrize("effort", [None, AIEffort.LOW, AIEffort.MAX])
def test_completion_leaves_thinking_as_the_environment_has_it_unless_effort_is_off(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, effort: AIEffort | None
) -> None:
    monkeypatch.setenv("CLAUDE_CODE_DISABLE_THINKING", "")

    observed = _completion_observed_by_claude(tmp_path, monkeypatch, effort=effort)

    assert observed["disable_thinking"] == ""


def test_completion_at_effort_off_turns_thinking_off_at_the_lowest_effort(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CLAUDE_CODE_DISABLE_THINKING", "")

    observed = _completion_observed_by_claude(
        tmp_path, monkeypatch, effort=AIEffort.OFF
    )

    assert observed["disable_thinking"] == "1"
    argv = observed["argv"]
    assert isinstance(argv, list)
    assert argv[argv.index("--effort") + 1] == "low"


@pytest.mark.parametrize("effort", [AIEffort.LOW, AIEffort.XHIGH, AIEffort.MAX])
def test_completion_names_the_effort_to_claude(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, effort: AIEffort
) -> None:
    observed = _completion_observed_by_claude(tmp_path, monkeypatch, effort=effort)

    argv = observed["argv"]
    assert isinstance(argv, list)
    assert argv[argv.index("--effort") + 1] == effort.value


def test_completion_naming_no_effort_leaves_the_models_default(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    observed = _completion_observed_by_claude(tmp_path, monkeypatch)

    argv = observed["argv"]
    assert isinstance(argv, list)
    assert "--effort" not in argv


@pytest.mark.parametrize(
    ("effort", "disable_thinking"), [(AIEffort.OFF, "1"), (AIEffort.HIGH, None)]
)
def test_task_runs_at_the_effort_asked(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    effort: AIEffort,
    disable_thinking: str | None,
) -> None:
    _put_stub_claude_on_path(tmp_path, monkeypatch, _STUB_CLAUDE_REPORTING_ITS_RUN)
    monkeypatch.delenv("CLAUDE_CODE_DISABLE_THINKING", raising=False)

    result = claude_p.claude_p_task("do work", timeout_seconds=8, effort=effort)

    observed = json.loads(result.text)
    assert observed["disable_thinking"] == disable_thinking
    assert "--effort" in observed["argv"]
