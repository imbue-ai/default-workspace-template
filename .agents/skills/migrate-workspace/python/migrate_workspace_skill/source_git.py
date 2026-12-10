"""The old workspace's git: what the user changed since its template base, and its branches.

The template-base rule is shared with publish-template and update-published-template,
so it lives in ``agents_shared.resolve_template_base``; this module applies it to the
source's log, which it reads over SSH.

Holds the ``baseline-diff`` and ``classify-branches`` subcommands.
"""

from __future__ import annotations

import argparse
import json
from typing import NamedTuple, Sequence

from agents_shared import resolve_template_base

from migrate_workspace_skill.checkpoints import cached, emit
from migrate_workspace_skill.legacy_paths import PathMapping, map_legacy_path
from migrate_workspace_skill.source_layout import LAYOUT_PRE_DECLUTTER
from migrate_workspace_skill.source_ssh import (
    SshTarget,
    run_remote,
    shell_quote,
    ssh_target,
)

# The source has no resolvable template base, so the baseline diff -- the one
# conclusive mechanism the automated flow rests on -- cannot be computed.
EXIT_NO_TEMPLATE_BASE = 4


class BaselineEntry(NamedTuple):
    """One file the user authored or changed relative to the source's template base."""

    status: str
    path: str
    mapped_path: str
    is_ambiguous: bool
    alternatives: tuple[str, ...]


def parse_baseline_diff(
    name_status_lines: Sequence[str], layout: str
) -> list[BaselineEntry]:
    """Parse ``git diff --name-status`` output into mapped baseline entries.

    Each path is carried through :func:`map_legacy_path` when the source is
    pre-declutter, and left alone otherwise. Rename lines (``R100\\told\\tnew``)
    are reported at their new path -- that is where the content lives now.
    """
    entries: list[BaselineEntry] = []
    for line in name_status_lines:
        if not line.strip():
            continue
        fields = line.rstrip("\n").split("\t")
        status = fields[0]
        path = fields[-1]
        mapping = (
            map_legacy_path(path)
            if layout == LAYOUT_PRE_DECLUTTER
            else PathMapping(path, path, "", ())
        )
        entries.append(
            BaselineEntry(
                status=status,
                path=path,
                mapped_path=mapping.new_path,
                is_ambiguous=mapping.is_ambiguous,
                alternatives=mapping.alternatives,
            )
        )
    return entries


class BranchClassification(NamedTuple):
    """The source's ``mngr/*`` branches split by whether their work is already in the tree.

    ``merged`` branch tips are reachable from the source's checked-out branch, so
    the migrated tree already contains their work. ``unmerged`` ones carry work
    it does not -- each is a decision for the user, not something to drop.
    """

    merged: list[dict[str, str]]
    unmerged: list[dict[str, str]]


def classify_branches(
    ref_lines: Sequence[str], merged_branch_lines: Sequence[str], head_branch: str
) -> BranchClassification:
    """Split ``mngr/*`` branches into merged vs unmerged.

    ``ref_lines`` is ``git for-each-ref --format='%(objectname) %(refname:short)'
    refs/heads/mngr`` output; ``merged_branch_lines`` is ``git branch --merged``
    output (whose current-branch line is prefixed ``* ``). The checked-out branch
    itself is excluded from both buckets -- it is the migrated tree, not a
    branch with a disposition.
    """
    merged_names = {
        line.lstrip("*+ ").strip() for line in merged_branch_lines if line.strip()
    }
    classification = BranchClassification(merged=[], unmerged=[])
    for line in ref_lines:
        stripped = line.strip()
        if not stripped:
            continue
        sha, _, name = stripped.partition(" ")
        name = name.strip()
        if not name or name == head_branch:
            continue
        bucket = (
            classification.merged if name in merged_names else classification.unmerged
        )
        bucket.append({"branch": name, "tip": sha})
    return classification


def _remote_git(target: SshTarget, repo_root: str, git_args: str) -> str:
    return run_remote(target, f"git -C {shell_quote(repo_root)} {git_args}")


def cmd_baseline_diff(args: argparse.Namespace) -> int:
    if cached(args, "baseline.json"):
        return 0
    target = ssh_target(args)
    log_lines = _remote_git(
        target,
        args.repo_root,
        " ".join(
            shell_quote(arg) for arg in resolve_template_base.FIRST_PARENT_LOG_ARGS
        ),
    ).splitlines()
    base = resolve_template_base.find_template_base(log_lines)
    if base is None:
        print(
            json.dumps(
                {
                    "resolvable": False,
                    "reason": (
                        "no first-parent 'update-self:' or 'Initial workspace commit' marker: "
                        "this repo was not created by the workspace bootstrap, so there is no "
                        "template state to diff the user's own work against"
                    ),
                }
            )
        )
        return EXIT_NO_TEMPLATE_BASE
    name_status = _remote_git(
        target, args.repo_root, f"diff --name-status -M {base} -- ."
    ).splitlines()
    untracked = [
        line.strip()
        for line in _remote_git(
            target, args.repo_root, "ls-files --others --exclude-standard"
        ).splitlines()
        if line.strip()
    ]
    entries = parse_baseline_diff(name_status, args.layout)
    entries.extend(
        parse_baseline_diff([f"??\t{path}" for path in untracked], args.layout)
    )
    base_subject = _remote_git(
        target, args.repo_root, f"log -1 --format='%s' {base}"
    ).strip()
    return emit(
        args,
        "baseline.json",
        {
            "resolvable": True,
            "base": base,
            "base_subject": base_subject,
            "layout": args.layout,
            "entries": [entry._asdict() for entry in entries],
            "ambiguous_count": sum(1 for entry in entries if entry.is_ambiguous),
            "caveat": (
                "Best-effort: the diff is exact about what changed since the template base, "
                "but a path mapping flagged ambiguous, and anything the user created outside "
                "the repo, still needs checking against the source tree."
            ),
        },
    )


def cmd_classify_branches(args: argparse.Namespace) -> int:
    if cached(args, "branches.json"):
        return 0
    target = ssh_target(args)
    head_branch = _remote_git(
        target, args.repo_root, "rev-parse --abbrev-ref HEAD"
    ).strip()
    refs = _remote_git(
        target,
        args.repo_root,
        "for-each-ref --format='%(objectname) %(refname:short)' refs/heads/mngr",
    ).splitlines()
    merged = _remote_git(
        target, args.repo_root, "branch --merged HEAD --list 'mngr/*'"
    ).splitlines()
    classification = classify_branches(refs, merged, head_branch)
    return emit(
        args,
        "branches.json",
        {
            "head_branch": head_branch,
            "merged": classification.merged,
            "unmerged": classification.unmerged,
            "caveat": (
                "An unmerged branch carries work that is NOT in the migrated tree. Fetching it "
                "preserves the commits; what to do with each one is the user's decision."
            ),
        },
    )
