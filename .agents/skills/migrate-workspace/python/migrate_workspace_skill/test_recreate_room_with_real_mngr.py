"""Integration test: ``recreate-agents`` brings a chat room over through the real ``mngr create``.

A room has no session to adopt and runs on no account, so it is created the way the chat app creates one and its
transcript is copied in by a provision command; only the real CLI proves the copy lands before the room starts and
that the workspace's create defaults are cleared.
"""

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from imbue.chat.testing import prepare_isolated_mngr_host_dir, private_tmux_server

from migrate_workspace_skill import migrate_workspace

_ROOM_ID = "agent-2b8a61fdd6344a57af5d180b20e98ddb"
_SOURCE_HOST_DIR = "/home/user/.mngr"
_TRANSCRIPT = "events/room/common_transcript/events.jsonl"
# ``room_agent.py`` needs a workspace, so a sleep stands in; the number is unique so nothing else runs it. The
# create defaults stamp an account the way the workspace's account store does, which a room's create must clear.
_PROJECT_SETTINGS = (
    "is_allowed_in_pytest = true\n\n[commands.create]\nensure_clean = false\n\n"
    '[agent_types.room]\nparent_type = "command"\ncommand = "sleep 73917"\n'
)
_PROJECT_LOCAL_SETTINGS = (
    'is_allowed_in_pytest = true\n\n[commands.create]\ntype = "claude"\nlabel__extend = ["account=acct-stamped-73917"]\n'
    'env__extend = ["CLAUDE_CONFIG_DIR=/nonexistent/accounts/acct-stamped-73917"]\n'
)
_ROOM_LINES = (
    '{"type": "header", "event_id": "header-old"}\n'
    '{"type": "step", "event_id": "room-1", "source": "user", "message": "lunch?", "extra": {"message_id": "m-1"}}\n'
)


@pytest.mark.timeout(180)
def test_recreate_agents_brings_a_room_over_running_on_no_account_with_its_transcript_and_records(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    if shutil.which("mngr") is None:
        pytest.skip("mngr binary not on PATH")
    host_dir = tmp_path / "host"
    prepare_isolated_mngr_host_dir(host_dir)
    checkout = tmp_path / "workspace"
    (checkout / ".mngr").mkdir(parents=True)
    (checkout / ".mngr" / "settings.toml").write_text(_PROJECT_SETTINGS)
    (checkout / ".mngr" / "settings.local.toml").write_text(_PROJECT_LOCAL_SETTINGS)
    subprocess.run(["git", "init", "-q", str(checkout)], check=True, timeout=30)
    source_records = checkout / "data/.apps/chat/chats" / _ROOM_ID
    source_records.mkdir(parents=True)
    (source_records / "authors.jsonl").write_text(
        '{"message_id": "m-1", "author": "name:Bea"}\n'
    )
    sessions = tmp_path / "sessions"
    staged_room = sessions / "agents" / _ROOM_ID / _TRANSCRIPT
    staged_room.parent.mkdir(parents=True)
    staged_room.write_text(_ROOM_LINES)
    # Another agent's transcript of the same name, which the room's lookup must not pick up.
    other = sessions / "agents" / "agent-other" / "events/services/events.jsonl"
    other.parent.mkdir(parents=True)
    other.write_text("{}\n")
    inventory = tmp_path / "agents.json"
    inventory.write_text(
        json.dumps(
            {
                "host_dir": _SOURCE_HOST_DIR,
                "agents": [
                    {
                        "agent_id": _ROOM_ID,
                        "name": "Lounge",
                        "harness": "room",
                        "session_files": [
                            f"{_SOURCE_HOST_DIR}/agents/{_ROOM_ID}/{_TRANSCRIPT}"
                        ],
                        "work_dir": "/mngr-vol/home/workspace",
                        "account_id": "4a61187ada4a4009be59523c69e79189",
                        "labels": {"user_created": "true", "display_name": "Lounge"},
                        "excluded_because": "",
                    }
                ],
            }
        )
    )
    for key in (
        "MNGR_AGENT_ID",
        "MNGR_AGENT_NAME",
        "MNGR_AGENT_STATE_DIR",
        "MNGR_AGENT_WORK_DIR",
    ):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("MNGR_HOST_DIR", str(host_dir))
    monkeypatch.setenv("MNGR_PREFIX", "rrm-")
    monkeypatch.chdir(checkout)

    with private_tmux_server(monkeypatch):
        try:
            code = migrate_workspace.main(
                [
                    "recreate-agents",
                    "--checkpoint-dir",
                    str(tmp_path / "checkpoints"),
                    "--agents-json",
                    str(inventory),
                    "--sessions-dir",
                    str(sessions),
                    "--source-repo-root",
                    "/mngr-vol/home/workspace",
                    "--local-repo-root",
                    str(checkout),
                ]
            )
            output = capfd.readouterr().out
            (agent_dir,) = (host_dir / "agents").iterdir()
            record = json.loads((agent_dir / "data.json").read_text())
            env_file = (agent_dir / "env").read_text()
            transcript = (agent_dir / _TRANSCRIPT).read_text()
            listed = subprocess.run(
                ["mngr", "list", "--format", "json", "--provider", "local"],
                capture_output=True,
                text=True,
                timeout=60,
            )
        finally:
            subprocess.run(
                ["mngr", "destroy", "Lounge", "--force"],
                capture_output=True,
                timeout=60,
            )

    assert code == 0, output
    (ledger,) = [
        json.loads(line)
        for line in (tmp_path / "checkpoints" / "recreated-agents.jsonl")
        .read_text()
        .splitlines()
    ]
    assert ledger["created_agent_id"] == agent_dir.name
    assert record["type"] == "room"
    assert record["work_dir"] == str(checkout)
    assert record["labels"]["display_name"] == "Lounge"
    assert "account" not in record["labels"]
    assert "CLAUDE_CONFIG_DIR" not in env_file
    assert transcript == _ROOM_LINES
    assert (
        checkout / "data/.apps/chat/chats" / agent_dir.name / "authors.jsonl"
    ).read_text() == (source_records / "authors.jsonl").read_text()
    assert ledger["chat_records"] == "copied"
    (listed_room,) = json.loads(listed.stdout)["agents"]
    assert listed_room["state"] != "STOPPED"
