"""The open-steps reminder hook reminds an agent of the open steps of its own scope: its
recurrence's in a recurring chat, and its chat's outside one."""

import os
import subprocess
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[2]
_SCRIPT = _REPO_ROOT / "system" / "scripts" / "agent_open_tickets_reminder.sh"
_CHAT_ID = "agent-c"


def _write_open_step(tickets_dir: Path, ticket_id: str, title: str, scope: str) -> None:
    (tickets_dir / f"{ticket_id}.md").write_text(
        f"---\nid: {ticket_id}\nstatus: open\ndeps: []\nlinks: []\n"
        f"created: 2026-12-01T00:00:00.000000Z\ntype: task\npriority: 2\n"
        f"agent: {scope}\nstep: true\n---\n# {title}\n"
    )


def _reminder(tickets_dir: Path, recurrence_id: str | None) -> str:
    env = {
        **os.environ,
        "MNGR_AGENT_WORK_DIR": str(_REPO_ROOT),
        "TICKETS_DIR": str(tickets_dir),
        "MNGR_AGENT_NAME": "digest",
        "MINDS_CHAT_ID": _CHAT_ID,
    }
    if recurrence_id is not None:
        env["MINDS_RECURRENCE_ID"] = recurrence_id
    return subprocess.run(
        ["bash", str(_SCRIPT)],
        input="{}",
        env=env,
        capture_output=True,
        text=True,
        check=True,
    ).stdout


def test_an_agent_is_reminded_of_its_recurrences_steps_and_otherwise_of_its_chats(
    tmp_path: Path,
) -> None:
    tickets_dir = tmp_path / ".tickets"
    tickets_dir.mkdir()
    _write_open_step(
        tickets_dir, "t-step-r1", "Step of the last run", "recurrence-agent-r1"
    )
    _write_open_step(
        tickets_dir, "t-step-r2", "Step of this run", "recurrence-agent-r2"
    )
    _write_open_step(tickets_dir, "t-step-c", "Step of the chat", _CHAT_ID)

    in_recurrence = _reminder(tickets_dir, "recurrence-agent-r2")
    assert "Step of this run" in in_recurrence
    assert "Step of the last run" not in in_recurrence
    assert "Step of the chat" not in in_recurrence

    outside_recurrence = _reminder(tickets_dir, None)
    assert "Step of the chat" in outside_recurrence
    assert "Step of this run" not in outside_recurrence
    assert "Step of the last run" not in outside_recurrence
