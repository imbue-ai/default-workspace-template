"""The ``agent-access`` CLI as the desktop runs it: ``--json`` answers on stdout, JSON refusals on stderr."""

import json
from datetime import datetime
from datetime import timezone
from pathlib import Path

import pytest
from share_grants.agent_grants import AGENT_INVITES_FILE
from share_grants.agent_grants import load_agent_invites

from share_gateway.agent_access import AGENT_ACCESS_OPERATIONS
from share_gateway.agent_access import default_agent_access_paths
from share_gateway.agent_access import mint_invite
from share_gateway.agent_cli import run
from share_gateway.caddyfile import APPS_TOML_PATH
from share_gateway.testing import AgentKeyPair
from share_gateway.testing import join_as_agent
from share_gateway.testing import make_workspace_repo

_PRIMER = "# {{workspace_name}}\n"
_INVITE = "Join {{auth_origin}} with {{code}} as {{name_placeholder}}\n"


@pytest.fixture
def workspace_cwd(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    repo = make_workspace_repo(tmp_path, _PRIMER, _INVITE)
    monkeypatch.chdir(repo)
    monkeypatch.setenv("MNGR_AGENT_STATE_DIR", str(tmp_path / "state"))
    return repo


def test_invite_and_list_answer_json_on_stdout(workspace_cwd: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert run(["invite", "--granter", "user:owner", "--name-hint", "Ada", "--json"]) == 0
    invite = json.loads(capsys.readouterr().out)
    assert invite["granter"] == "user:owner" and invite["scope"] == "workspace"
    assert invite["is_published"] is False and invite["auth_origin"] == ""
    assert invite["code"] in invite["instructions"] and "as Ada" in invite["instructions"]
    assert len(load_agent_invites(AGENT_INVITES_FILE)) == 1

    assert run(["list", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == {"agents": [], "operations": list(AGENT_ACCESS_OPERATIONS)}
    events = (workspace_cwd.parent / "state" / "events" / "agent_access" / "events.jsonl").read_text()
    minted_event = json.loads(events.splitlines()[0])
    assert minted_event["type"] == "invite_minted" and minted_event["via"].startswith("cli")


def test_a_refusal_is_one_json_object_on_stderr_with_json_and_a_line_without(
    workspace_cwd: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run(["revoke", "va-" + "0" * 32, "--revoker", "user:owner", "--owner", "--json"]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert json.loads(captured.err) == {
        "error": "no agent va-" + "0" * 32,
        "kind": "refused",
    }

    assert run(["revoke", "va-" + "0" * 32, "--revoker", "user:owner", "--owner"]) == 2
    assert capsys.readouterr().err == f"agent-access: no agent va-{'0' * 32}\n"

    assert run(["invite", "--granter", "user:owner", "--scope", "no-such-app", "--json"]) == 2
    assert json.loads(capsys.readouterr().err)["kind"] == "refused"

    assert run(["invite", "--granter", "user:owner", "--expires-in-days", "0", "--json"]) == 2
    assert "positive number of days" in json.loads(capsys.readouterr().err)["error"]
    assert len(load_agent_invites(AGENT_INVITES_FILE)) == 0


def test_waiting_invites_are_listed_and_cancelled(workspace_cwd: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert run(["invites", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == {"invites": []}
    assert run(["invite", "--granter", "user:owner", "--name-hint", "Ada", "--json"]) == 0
    minted = json.loads(capsys.readouterr().out)

    assert run(["invites", "--json"]) == 0
    listed = json.loads(capsys.readouterr().out)["invites"]
    assert [invite["invite_id"] for invite in listed] == [minted["invite_id"]]
    assert listed[0]["scope"] == "workspace" and listed[0]["granter"] == "user:owner"
    assert listed[0]["name_hint"] == "Ada" and listed[0]["expires_at"] == minted["expires_at"]
    assert minted["code"] not in json.dumps(listed)

    assert run(["cancel-invite", "vi-" + "0" * 32, "--canceller", "user:owner", "--owner", "--json"]) == 2
    assert json.loads(capsys.readouterr().err)["kind"] == "refused"
    assert run(["cancel-invite", minted["invite_id"], "--canceller", "user:owner", "--owner", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == {"cancelled": minted["invite_id"]}
    assert load_agent_invites(AGENT_INVITES_FILE) == []
    assert run(["invites"]) == 0
    assert capsys.readouterr().out == "No invites are waiting.\n"


def test_edit_changes_an_agents_apps_and_removes_it_with_its_last_app(
    workspace_cwd: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    APPS_TOML_PATH.parent.mkdir(parents=True, exist_ok=True)
    APPS_TOML_PATH.write_text(
        '[[apps]]\nname = "chat"\nlabel = "chat-ch111111"\nurl = "http://127.0.0.1:8010"\n\n'
        '[[apps]]\nname = "files"\nlabel = "files-fi111111"\nurl = "http://127.0.0.1:8300"\n\n'
        '[[apps]]\nname = "terminal-pty"\nlabel = "terminal-pty-tp111111"\nurl = "http://127.0.0.1:7682"\n'
        "internal = true\n"
    )
    paths = default_agent_access_paths(None)
    now = datetime.now(timezone.utc)
    named = join_as_agent(
        paths,
        mint_invite(paths, ["chat"], "user:owner", "", None, now, via="test").code,
        AgentKeyPair(),
        "Ada",
        now,
    ).grant
    whole = join_as_agent(
        paths,
        mint_invite(paths, "workspace", "user:owner", "", None, now, via="test").code,
        AgentKeyPair(),
        "Whole",
        now,
    ).grant

    edit = ["edit", named.agent_id, "--editor", "user:owner", "--owner", "--json"]
    assert run([*edit, "--add-apps", "files"]) == 0
    added = json.loads(capsys.readouterr().out)
    assert added["revoked"] is None and added["agent"]["scope"] == ["chat", "files"]
    assert added["agent"]["agent_id"] == named.agent_id and "token_sha256" not in added["agent"]

    assert run([*edit, "--add-apps", "terminal-pty"]) == 2
    assert "not a grantable app" in json.loads(capsys.readouterr().err)["error"]
    assert run(edit) == 2
    assert json.loads(capsys.readouterr().err)["kind"] == "refused"
    assert run(["edit", whole.agent_id, "--editor", "user:owner", "--owner", "--remove-apps", "chat", "--json"]) == 2
    assert "whole workspace" in json.loads(capsys.readouterr().err)["error"]

    assert run([*edit, "--remove-apps", "chat, files"]) == 0
    assert json.loads(capsys.readouterr().out) == {"agent": None, "revoked": named.agent_id}
    assert run(["list", "--json"]) == 0
    assert [agent["agent_id"] for agent in json.loads(capsys.readouterr().out)["agents"]] == [whole.agent_id]


def test_a_malformed_grants_file_is_reported_as_misconfigured(
    workspace_cwd: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    grants_path = workspace_cwd / "data" / ".secrets" / "agent_access" / "grants.toml"
    grants_path.parent.mkdir(parents=True)
    grants_path.write_text("[[agents]]\nagent_id = 'va-bad'\n")
    assert run(["list", "--json"]) == 3
    assert json.loads(capsys.readouterr().err)["kind"] == "misconfigured"


def test_an_unreadable_app_registry_is_reported_as_misconfigured_rather_than_as_no_apps(
    workspace_cwd: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    apps_toml_path = workspace_cwd / "data" / ".state" / "apps.toml"
    apps_toml_path.parent.mkdir(parents=True, exist_ok=True)
    apps_toml_path.write_text("[[apps]\nname = ")

    assert run(["invite", "--granter", "user:owner", "--scope", "web", "--json"]) == 3
    assert json.loads(capsys.readouterr().err)["kind"] == "misconfigured"
    assert len(load_agent_invites(AGENT_INVITES_FILE)) == 0


def test_an_edit_against_an_unreadable_app_registry_is_reported_as_misconfigured(
    workspace_cwd: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    apps_toml_path = workspace_cwd / "data" / ".state" / "apps.toml"
    apps_toml_path.parent.mkdir(parents=True, exist_ok=True)
    apps_toml_path.write_text("[[apps]\nname = ")

    assert run(["edit", "va-any", "--editor", "user:owner", "--owner", "--add-apps", "files", "--json"]) == 3
    assert json.loads(capsys.readouterr().err)["kind"] == "misconfigured"


def test_changes_refuses_a_naive_since(workspace_cwd: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert run(["changes", "--since", "2026-10-15T18:00:00", "--json"]) == 2
    assert "timezone" in json.loads(capsys.readouterr().err)["error"]
    assert run(["changes", "--since", "2000-01-01T00:00:00Z"]) == 0
    feed = json.loads(capsys.readouterr().out)
    assert [entry["subject"] for entry in feed["commits"]] == ["Initial workspace commit"]
