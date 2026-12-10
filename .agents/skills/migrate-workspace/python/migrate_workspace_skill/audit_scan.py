"""Finding the call sites in the old workspace's files that need a second look.

Holds the ``audit-scan`` subcommand.
"""

from __future__ import annotations

import argparse
import re
from pathlib import Path
from typing import Mapping, NamedTuple, Sequence

from migrate_workspace_skill.checkpoints import cached, emit
from migrate_workspace_skill.legacy_paths import read_path_list
from migrate_workspace_skill.source_ssh import read_remote_files, ssh_target

# What each audit kind looks for, and why the skill cares:
#
# ``latchkey``   -- every call site that will need a permission grant here.
#                   Grants are keyed to the *host*, so this workspace starts
#                   deny-all no matter what the old one had.
# ``ai``         -- every call into Claude, so the AI-integration review can
#                   move it onto the current credential resolver and decide
#                   whether re-snapshotting the credential is safe.
# ``legacy-path`` -- hard-coded old paths and retired substrate names, which
#                   resolve to nothing here.
# ``retired-skill`` -- references to skills that were renamed, which a migrated
#                   skill or doc will otherwise send the agent looking for.
AUDIT_PATTERNS: Mapping[str, tuple[re.Pattern[str], ...]] = {
    "latchkey": (
        # Any latchkey CLI invocation, allowing for interposed options such as
        # `latchkey --account alice@example.com curl ...`.
        re.compile(r"\blatchkey\b[^\n]*?\b(?:curl|services|auth)\b"),
        re.compile(r"latchkey-self\.invalid"),
        re.compile(r"permission-requests"),
        re.compile(r"LATCHKEY_GATEWAY"),
    ),
    "ai": (
        re.compile(r"claude_p\b"),
        re.compile(r"\bclaude\s+-p\b"),
        re.compile(r"\blitellm\b"),
        re.compile(r"ANTHROPIC_(?:API_KEY|BASE_URL)"),
        re.compile(r"read_workspace_ai_credentials"),
        re.compile(r"anthropic\.env"),
    ),
    "legacy-path": (
        re.compile(r"/mngr/(?:code|worktree)"),
        re.compile(r"(?<![\w./-])runtime/"),
        re.compile(r"(?<![\w./-])uploads/"),
        re.compile(r"applications\.toml"),
        re.compile(r"deferred-install"),
        re.compile(r"runtime-sync"),
        # The removed desktop helper; `uv run --no-sync workspace-layout` replaced it, with changed flags.
        re.compile(r"\blayout\.py\b"),
    ),
    "retired-skill": (
        re.compile(r"build-web-service"),
        re.compile(r"update-service\b"),
        re.compile(r"(?:crystallize|update|heal|harden)-artifact"),
        re.compile(r"artifact-(?:skill|service|system-interface)"),
        # The latchkey skill is now `connect-external-service`. Matched as a path
        # into the old directory or as prose naming it, never as bare `latchkey`,
        # which every legitimate CLI call carries (those are the `latchkey` kind).
        re.compile(r"skills/latchkey\b"),
        re.compile(r"latchkey`? skill"),
    ),
}


class AuditFinding(NamedTuple):
    """One audit hit: which file and line, which kind, and the matched text."""

    kind: str
    path: str
    line_number: int
    line: str
    matched: str


def scan_audit(
    files: Mapping[str, str], kinds: Sequence[str] | None = None
) -> list[AuditFinding]:
    """Scan file contents for every configured audit pattern.

    ``files`` maps path to contents; ``kinds`` restricts which
    :data:`AUDIT_PATTERNS` groups run (default: all). A line matching several
    patterns yields one finding per *kind*, not per pattern, so a call site with
    two latchkey markers is reported once.
    """
    selected = tuple(kinds) if kinds else tuple(AUDIT_PATTERNS)
    findings: list[AuditFinding] = []
    for path in sorted(files):
        for line_number, line in enumerate(files[path].splitlines(), 1):
            for kind in selected:
                for pattern in AUDIT_PATTERNS[kind]:
                    match = pattern.search(line)
                    if match is not None:
                        findings.append(
                            AuditFinding(
                                kind=kind,
                                path=path,
                                line_number=line_number,
                                line=line.strip()[:300],
                                matched=match.group(0),
                            )
                        )
                        break
    return findings


def cmd_audit_scan(args: argparse.Namespace) -> int:
    if cached(args, "audit.json"):
        return 0
    paths = read_path_list(args.paths_from, args.paths)
    if args.ssh_host:
        files = read_remote_files(ssh_target(args), paths)
    else:
        files = {
            path: Path(path).read_text(encoding="utf-8", errors="replace")
            for path in paths
            if Path(path).is_file()
        }
    findings = scan_audit(files, args.kind or None)
    by_kind: dict[str, list[dict[str, object]]] = {kind: [] for kind in AUDIT_PATTERNS}
    for finding in findings:
        by_kind[finding.kind].append(finding._asdict())
    return emit(
        args,
        "audit.json",
        {
            "scanned": sorted(files),
            "unreadable": sorted(set(paths) - set(files)),
            "findings": by_kind,
            "caveat": (
                "Pattern matching finds call sites, not intent. Every AI finding still needs a "
                "billing judgement, and a latchkey finding names a scope to request, not a "
                "grant to assume."
            ),
        },
    )
