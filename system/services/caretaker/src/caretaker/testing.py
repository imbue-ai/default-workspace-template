"""What the package's tests build: findings, a creation's standing, and a workspace the check can run in."""

import subprocess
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
from caretaker.findings import Finding
from caretaker.quiet_hours import QuietHours
from caretaker.state import FindingKind
from imbue.imbue_common.primitives import NonEmptyStr

# 03:00 UTC on a Thursday: inside the default quiet hours of a workspace that records no timezone.
TEST_NOW: Final[datetime] = datetime(2026, 12, 10, 3, 0, tzinfo=timezone.utc)
TEST_QUIET_HOURS: Final[QuietHours] = QuietHours(start_hour=2, end_hour=5, timezone_name="UTC", is_own=False)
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
    (root / "system" / "routines").mkdir(parents=True)
    (root / "system" / "routines" / "caretaker.toml").write_text(CARETAKER_DEFINITION, encoding="utf-8")
    (root / "system" / "supervisord.conf").write_text("", encoding="utf-8")
    (root / ".gitignore").write_text("data/\n**/.hardened.json*\n", encoding="utf-8")
    for arguments in (
        ("init", "-q", "-b", "main"),
        ("config", "user.email", "caretaker-test@example.invalid"),
        ("config", "user.name", "caretaker test"),
        ("add", "-A"),
        ("commit", "-q", "-m", "Initial workspace commit"),
    ):
        subprocess.run(["git", *arguments], cwd=root, check=True, capture_output=True)
