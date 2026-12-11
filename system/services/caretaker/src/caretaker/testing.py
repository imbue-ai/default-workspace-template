"""What the package's tests build: findings, a creation's standing, and a workspace the check can run in."""

import json
import os
from datetime import datetime
from datetime import timezone
from pathlib import Path
from typing import Final

from app_manifest.hardening import CreationHardening
from app_manifest.hardening import HardenPass
from app_manifest.hardening import HardeningState
from app_manifest.hardening import HardeningStatus
from app_manifest.primitives import RepoRelativePath
from app_manifest.testing import commit_everything
from app_manifest.testing import init_git_repository
from app_manifest.testing import write_repo_file
from caretaker.findings import Finding
from caretaker.quiet_hours import QuietHours
from caretaker.state import FindingKind
from chat_background_tasks.markers import MARKER_ROOT_ENV
from imbue.imbue_common.primitives import NonEmptyStr
from oom_priority.owners import AGENTS_ROUTE
from routines.mock_http_server_test import FakeHttpServer

# Where ``stand_in_mngr``'s stand-in writes the arguments it was run with.
_ARGV_FILENAME: Final[str] = "argv"
# 03:00 UTC on a Thursday: inside the default quiet hours of a workspace that records no timezone.
TEST_NOW: Final[datetime] = datetime(2026, 12, 10, 3, 0, tzinfo=timezone.utc)
TEST_QUIET_HOURS: Final[QuietHours] = QuietHours(
    start_hour=2, end_hour=5, timezone_name="UTC", is_own=False, is_updating_itself=True
)
TEST_COMMIT: Final[str] = "a" * 40
CARETAKER_DEFINITION: Final[str] = """title = "Nightly check-up"
what = "Checks the workspace each night."
every = "1d"
at = "02:00"
command = ["uv", "run", "--no-sync", "caretaker", "check"]
enabled = true
timeout = "12h"
"""


def make_finding(key: str, kind: FindingKind, fingerprint: str) -> Finding:
    return Finding(key=NonEmptyStr(key), kind=kind, summary=NonEmptyStr(f"{key} is wrong"), fingerprint=fingerprint)


def make_creation(creation: str, state: HardeningState, newest_unhardened_commit: str | None) -> CreationHardening:
    """A creation's standing as ``harden-status`` gives it."""
    return CreationHardening(
        creation=NonEmptyStr(creation),
        directory=RepoRelativePath(f"system/apps/{creation.partition(':')[2]}"),
        state=state,
        is_built_in=False,
        is_critical=False,
        marker=None,
        diff_base=NonEmptyStr(TEST_COMMIT),
        oldest_unhardened_change_at=TEST_NOW,
        newest_unhardened_commit=NonEmptyStr(newest_unhardened_commit) if newest_unhardened_commit else None,
        uncommitted_paths=(),
    )


def make_hardening(*creations: CreationHardening) -> HardeningStatus:
    """A harden status that owes one pass per creation given, in the order given."""
    return HardeningStatus(
        template_base=NonEmptyStr(TEST_COMMIT),
        passes=tuple(
            HardenPass(creations=(creation,), diff_base=creation.diff_base, oldest_unhardened_change_at=TEST_NOW)
            for creation in creations
        ),
        hardened=(),
    )


def init_caretaker_workspace(root: Path) -> None:
    """Make ``root`` a workspace as bootstrap leaves it, holding the Caretaker's routine."""
    write_repo_file(root, "system/routines/caretaker.toml", CARETAKER_DEFINITION)
    write_repo_file(root, "system/supervisord.conf", "")
    write_repo_file(root, ".gitignore", "data/\n")
    init_git_repository(root)
    commit_everything(root, "Initial workspace commit")


def write_ticket(
    directory: Path, ticket_id: str, title: str, status: str, changed_at: datetime, extra_fields: str, body: str
) -> Path:
    """A `tk` ticket file as `tk` writes it, last changed at ``changed_at``; ``extra_fields`` are more
    frontmatter lines (``assignee: chat-1``)."""
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{ticket_id}.md"
    path.write_text(f"---\nid: {ticket_id}\nstatus: {status}\ntype: task\n{extra_fields}---\n# {title}\n\n{body}\n")
    os.utime(path, (changed_at.timestamp(), changed_at.timestamp()))
    return path


def stand_in_mngr(directory: Path, listing: list[dict[str, object]], exit_code: int) -> dict[str, str]:
    """The environment of a workspace whose ``uv run mngr list --format jsonl`` prints ``listing`` and exits with
    ``exit_code``, as mngr does after failing on the agents it left out, with the background-task markers read
    from a folder of its own under ``directory``. ``recorded_mngr_argv`` reads back what it was run with."""
    directory.mkdir(parents=True, exist_ok=True)
    stand_in = directory / "uv"
    lines = "".join(f"{json.dumps(record)}\n" for record in listing)
    stand_in.write_text(
        f"#!/bin/sh\nprintf '%s\\n' \"$@\" > '{directory / _ARGV_FILENAME}'\ncat <<'EOF'\n{lines}EOF\n"
        + ("" if exit_code == 0 else f"echo 'mngr could not list an agent' >&2\nexit {exit_code}\n")
    )
    stand_in.chmod(0o755)
    return {
        "PATH": f"{directory}{os.pathsep}{os.environ.get('PATH', '')}",
        MARKER_ROOT_ENV: str(directory / "markers"),
    }


def recorded_mngr_argv(directory: Path) -> list[str]:
    """The ``mngr ...`` command the stand-in ``stand_in_mngr`` put in ``directory`` was last run with."""
    argv = (directory / _ARGV_FILENAME).read_text().splitlines()
    return argv[argv.index("mngr") :]


def mngr_agent(agent_id: str, name: str, state: str, labels: dict[str, str]) -> dict[str, object]:
    """One agent as ``mngr list --format jsonl`` prints it, as far as the Caretaker reads it."""
    return {"id": agent_id, "name": name, "state": state, "labels": labels}


def services_agent() -> dict[str, object]:
    """The workspace's own services agent as ``mngr list --format jsonl`` prints it, which every listing of the
    workspace's own host dir holds."""
    return mngr_agent("agent-services", "services", "RUNNING", {"is_primary": "true"})


def serve_chat_app(repo_root: Path, http_server: FakeHttpServer, agents: list[dict[str, object]]) -> None:
    """Register the chat app at ``http_server`` in the workspace's app registry, listing ``agents``."""
    registry = repo_root / "data" / ".state" / "apps.toml"
    registry.parent.mkdir(parents=True, exist_ok=True)
    registry.write_text(f'[[apps]]\nname = "chat"\nurl = "{http_server.url}"\n')
    http_server.answer("GET", AGENTS_ROUTE, (200, {"agents": agents}))
