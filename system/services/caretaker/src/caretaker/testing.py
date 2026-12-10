"""What the package's tests build: findings, a creation's standing, and a workspace the check can run in."""

import os
from datetime import datetime
from datetime import timezone
from pathlib import Path
from typing import Final

from app_manifest.hardening import CreationHardening
from app_manifest.hardening import HardenPass
from app_manifest.hardening import HardeningState
from app_manifest.hardening import HardeningStatus
from app_manifest.hardening import PassEvidence
from app_manifest.hardening import PassTicket
from app_manifest.primitives import RepoRelativePath
from app_manifest.testing import commit_everything
from app_manifest.testing import init_git_repository
from app_manifest.testing import write_repo_file
from caretaker.findings import Finding
from caretaker.quiet_hours import QuietHours
from caretaker.state import FindingKind
from imbue.imbue_common.primitives import NonEmptyStr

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


def make_creation(
    creation: str, state: HardeningState, newest_unhardened_commit: str | None, is_with_evidence: bool
) -> CreationHardening:
    """A creation's standing as ``harden-status`` gives it, with a closed pass ticket as its evidence when asked."""
    evidence = (
        PassEvidence(
            closed_tickets=(
                (PassTicket(ticket_id=NonEmptyStr("t-1"), title=NonEmptyStr(f"update {creation}"), closed_at=""),)
                if is_with_evidence
                else ()
            ),
            done_reports=(),
            merges=(),
        )
        if state is HardeningState.UNMARKED
        else None
    )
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
        evidence=evidence,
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
