"""Print a workspace's template base: the pristine template commit it is on now.

The base comes from the NEWEST template-state marker on HEAD's first-parent
history:

- ``Initial workspace commit`` -- bootstrap writes it on top of the cloned
  template, so the marker itself is the base.
- an ``update-self:`` merge -- the base is its SECOND parent, the upstream
  template commit it merged. Never the merge itself: its tree and its
  first-parent history hold everything the workspace built before the update,
  so treating it as a base publishes (or hides) all of that.

A commit whose subject starts ``update-self:`` but is not a two-parent merge
merged nothing from upstream, so it is not a marker. Neither is a commit a
later one undid, and that is in force: a ``git revert`` of it (how an update is
undone by hand), or an update rollback (``Roll back update apply (restore to
<sha>)``, which the apply writes when it rolls an update back) of the stretch
of history it is in. The base is then the marker before it.

``--origin`` prints the workspace's own creation commit instead -- see
:func:`find_workspace_origin`.

Usage (cwd = the repo, or pass ``--repo``):

    python3 .agents/shared/scripts/agents_shared/resolve_template_base.py [--repo DIR] [--origin]

Prints the resolved sha on stdout and exits 0; exits 1 with a message on
stderr when HEAD's first-parent history has no marker, and 2 when git could
not read that history at all. Only the 1 means "this repo has no marker", so
only the 1 may be answered with a caller's own fallback.

To apply either rule to a log read some other way (such as over SSH), run
``git`` with :data:`FIRST_PARENT_LOG_ARGS` and pass its output to
:func:`find_template_base` or :func:`find_workspace_origin`.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path
from typing import NamedTuple, Sequence

# One NUL-terminated record per commit (``-z``), since a body spans lines, with
# its fields split by the unit separator, which no subject or body holds.
FIRST_PARENT_LOG_ARGS = (
    "log",
    "--first-parent",
    "-z",
    "--format=%H%x1f%P%x1f%s%x1f%b",
    "HEAD",
)

_INITIAL_WORKSPACE_COMMIT_SUBJECT = "Initial workspace commit"
_UPDATE_SELF_SUBJECT_PREFIX = "update-self:"

# The line ``git revert`` puts in every revert commit's body.
_REVERTS_COMMIT = re.compile(
    r"^This reverts commit (?P<sha>[0-9a-f]{40})\b", re.MULTILINE
)

# The subject update-self's apply gives a rollback, naming the commit it put the
# tree back to; everything after that commit up to the rollback is undone.
_ROLLBACK_SUBJECT = re.compile(
    r"^Roll back update apply \(restore to (?P<restore_to>[0-9a-f]+)\)"
)


class _Commit(NamedTuple):
    sha: str
    parents: tuple[str, ...]
    subject: str
    body: str


def _parse_first_parent_log(first_parent_log: str) -> list[_Commit]:
    commits = []
    for record in first_parent_log.split("\0"):
        if not record.strip():
            continue
        sha, parents, subject, body = record.strip("\n").split("\x1f", 3)
        commits.append(_Commit(sha, tuple(parents.split()), subject, body))
    return commits


def _commits_in_force(commits: Sequence[_Commit]) -> list[_Commit]:
    """The commits of a newest-first first-parent log that nothing later undid.

    A commit is undone by a revert of it, or by a rollback whose restore point
    is older than it, provided that revert or rollback is in force itself:
    reverting a revert, or a rollback, puts what it undid back.
    """
    reverted: set[str] = set()
    restore_to: str | None = None
    in_force = []
    for index, commit in enumerate(commits):
        if restore_to is not None:
            if not commit.sha.startswith(restore_to):
                continue
            restore_to = None
        if commit.sha in reverted:
            continue
        reverted.update(_REVERTS_COMMIT.findall(commit.body))
        rollback = _ROLLBACK_SUBJECT.match(commit.subject)
        # A rollback whose restore point is not on this line undid something
        # this log cannot place, so nothing is skipped for it.
        if rollback is not None and any(
            older.sha.startswith(rollback.group("restore_to"))
            for older in commits[index + 1 :]
        ):
            restore_to = rollback.group("restore_to")
        in_force.append(commit)
    return in_force


def find_template_base(first_parent_log: str) -> str | None:
    """Return the template base named by the newest marker in force, or None without one.

    ``first_parent_log`` is the output of ``git`` with
    :data:`FIRST_PARENT_LOG_ARGS`, newest first.
    """
    for commit in _commits_in_force(_parse_first_parent_log(first_parent_log)):
        if commit.subject == _INITIAL_WORKSPACE_COMMIT_SUBJECT:
            return commit.sha
        if (
            commit.subject.startswith(_UPDATE_SELF_SUBJECT_PREFIX)
            and len(commit.parents) == 2
        ):
            return commit.parents[1]
    return None


def find_workspace_origin(first_parent_log: str) -> str | None:
    """Return the workspace's own creation commit, or None without one.

    Bootstrap writes exactly one ``Initial workspace commit`` per workspace, so
    the NEWEST one on the first-parent chain is this workspace's and everything
    the workspace ever committed descends from it. Older ones belong to someone
    else: the template repo is itself developed from workspaces, and an agent
    created from a published template carries the source agent's marker too.
    Dating a workspace by one of those reports a stranger's creation, and
    treating one as the boundary of the workspace's own work rejects every
    legitimate template base.

    ``first_parent_log`` is as for :func:`find_template_base`.
    """
    for commit in _parse_first_parent_log(first_parent_log):
        if commit.subject == _INITIAL_WORKSPACE_COMMIT_SUBJECT:
            return commit.sha
    return None


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repo", type=Path, default=Path("."))
    parser.add_argument(
        "--origin",
        action="store_true",
        help="print the workspace's own creation commit instead of its template base",
    )
    args = parser.parse_args(argv)
    # stderr is left alone rather than captured: when git itself fails (not a
    # repo, unborn HEAD) its own message is the only thing that says why, and
    # the caller is an agent reading this script's stderr.
    log = subprocess.run(
        ["git", "-C", str(args.repo), *FIRST_PARENT_LOG_ARGS],
        check=False,
        stdout=subprocess.PIPE,
        text=True,
    )
    if log.returncode != 0:
        # Its own status, never the no-marker 1: the callers answer that one by
        # falling back to the first-parent root, which is a wrong base here
        # rather than a missing one.
        print(
            f"resolve_template_base.py: git could not read HEAD's first-parent "
            f"history in {args.repo} (exit {log.returncode}, see above)",
            file=sys.stderr,
        )
        return 2
    if args.origin:
        resolved = find_workspace_origin(log.stdout)
        missing = "no 'Initial workspace commit' on HEAD's first-parent history"
    else:
        resolved = find_template_base(log.stdout)
        missing = (
            "no 'Initial workspace commit' or 'update-self:' merge on HEAD's "
            "first-parent history"
        )
    if resolved is None:
        print(f"resolve_template_base.py: {missing}", file=sys.stderr)
        return 1
    print(resolved)
    return 0


if __name__ == "__main__":
    sys.exit(main())
