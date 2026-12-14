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
of history it is in. The base is then the marker before it. A revert counts
from the first-parent commit that holds it or merged it in, so one made on a
branch of its own undoes the update once that branch is merged.

``--origin`` prints the workspace's own creation commit instead -- see
:func:`find_workspace_origin`.

Usage (cwd = the repo, or pass ``--repo``):

    python3 .agents/shared/scripts/agents_shared/resolve_template_base.py [--repo DIR] [--origin]

Prints the resolved sha on stdout and exits 0; exits 1 with a message on
stderr when HEAD's first-parent history has no marker, and 2 when git could
not read HEAD's history at all. Only the 1 means "this repo has no marker", so
only the 1 may be answered with a caller's own fallback.

To apply either rule to a repo read some other way (such as over SSH), give
:func:`find_template_base` a function that runs ``git`` there, or run ``git``
with :data:`FIRST_PARENT_LOG_ARGS` and pass its output to
:func:`find_workspace_origin`.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import NamedTuple, Sequence

# One NUL-terminated record per commit (``-z``), since a body spans lines, with
# its fields split by the unit separator, which no subject or body holds.
_LOG_FORMAT_ARGS = ("-z", "--format=%H%x1f%P%x1f%s%x1f%b")
FIRST_PARENT_LOG_ARGS = ("log", "--first-parent", *_LOG_FORMAT_ARGS, "HEAD")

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


def _parse_log(log: str) -> list[_Commit]:
    commits = []
    for record in log.split("\0"):
        if not record.strip():
            continue
        sha, parents, subject, body = record.strip("\n").split("\x1f", 3)
        commits.append(_Commit(sha, tuple(parents.split()), subject, body))
    return commits


def _is_marker(commit: _Commit) -> bool:
    return commit.subject == _INITIAL_WORKSPACE_COMMIT_SUBJECT or (
        commit.subject.startswith(_UPDATE_SELF_SUBJECT_PREFIX)
        and len(commit.parents) == 2
    )


def _base_of(marker: _Commit) -> str:
    if marker.subject == _INITIAL_WORKSPACE_COMMIT_SUBJECT:
        return marker.sha
    return marker.parents[1]


def _own_line(line: Sequence[_Commit]) -> Sequence[_Commit]:
    """The first-parent ``line`` down to the workspace's creation, or all of it without one.

    What is older is the template's own history, which undoes nothing of this
    workspace's.
    """
    for index, commit in enumerate(line):
        if commit.subject == _INITIAL_WORKSPACE_COMMIT_SUBJECT:
            return line[: index + 1]
    return line


def _merged_in(
    line: Sequence[_Commit], history: Sequence[_Commit]
) -> dict[str, list[_Commit]]:
    """For each commit of the first-parent ``line``, the commits it merged in, newest first.

    A commit belongs to the oldest merge that reaches it: that is where it took
    effect. A merge inside a merged branch is no boundary of its own, so a revert
    it brought counts even when that branch went on to revert the merge.
    ``history`` is newest first with every commit ahead of its parents.
    """
    by_sha = {commit.sha: commit for commit in history}
    order = {commit.sha: index for index, commit in enumerate(history)}
    seen = {commit.sha for commit in line}
    merged_in: dict[str, list[_Commit]] = {}
    for commit in reversed(line):
        pending = list(commit.parents[1:])
        merged = []
        while pending:
            sha = pending.pop()
            if sha in seen or sha not in by_sha:
                continue
            seen.add(sha)
            merged.append(by_sha[sha])
            pending.extend(by_sha[sha].parents)
        if merged:
            merged_in[commit.sha] = sorted(merged, key=lambda one: order[one.sha])
    return merged_in


def _commits_in_force(
    commits: Sequence[_Commit], merged_in: dict[str, list[_Commit]]
) -> list[_Commit]:
    """The commits of a newest-first first-parent log that nothing later undid.

    A commit is undone by a revert of it, or by a rollback whose restore point
    is older than it, provided that revert or rollback is in force itself:
    reverting a revert, or a rollback, puts what it undid back. A revert on a
    branch is in force once a commit in force merged it in (``merged_in``), so
    reverting that merge puts back what the branch undid.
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
        for held in (commit, *merged_in.get(commit.sha, ())):
            if held.sha not in reverted:
                reverted.update(_REVERTS_COMMIT.findall(held.body))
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


def find_template_base(git: Callable[[Sequence[str]], str]) -> str | None:
    """Return the template base named by the newest marker in force, or None without one.

    ``git`` runs ``git`` in the repo with the arguments it is given and returns
    its output. It is called for HEAD's first-parent history and, when the
    workspace merged a branch of its own, for what those merges brought in.
    """
    line = _parse_log(git(FIRST_PARENT_LOG_ARGS))
    own_line = _own_line(line)
    bases = [_base_of(commit) for commit in own_line if _is_marker(commit)]
    if not bases:
        return None
    merged_in: dict[str, list[_Commit]] = {}
    if any(len(commit.parents) > 1 and not _is_marker(commit) for commit in own_line):
        # Everything the line's tip reaches except the upstream template's
        # history, which is most of it. The tip, not HEAD, which may have moved
        # since the line was read.
        excluded = (f"^{base}" for base in bases)
        merged_in = _merged_in(
            own_line,
            _parse_log(
                git(("log", "--topo-order", *_LOG_FORMAT_ARGS, line[0].sha, *excluded))
            ),
        )
    for commit in _commits_in_force(line, merged_in):
        if _is_marker(commit):
            return _base_of(commit)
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

    ``first_parent_log`` is the output of ``git`` with
    :data:`FIRST_PARENT_LOG_ARGS`, newest first.
    """
    for commit in _parse_log(first_parent_log):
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

    def git(git_args: Sequence[str]) -> str:
        # stderr is left alone rather than captured: when git itself fails (not
        # a repo, unborn HEAD) its own message is the only thing that says why,
        # and the caller is an agent reading this script's stderr.
        return subprocess.run(
            ["git", "-C", str(args.repo), *git_args],
            check=True,
            stdout=subprocess.PIPE,
            text=True,
        ).stdout

    try:
        if args.origin:
            resolved = find_workspace_origin(git(FIRST_PARENT_LOG_ARGS))
            missing = "no 'Initial workspace commit' on HEAD's first-parent history"
        else:
            resolved = find_template_base(git)
            missing = (
                "no 'Initial workspace commit' or 'update-self:' merge on HEAD's "
                "first-parent history"
            )
    except subprocess.CalledProcessError as failure:
        # Its own status, never the no-marker 1: the callers answer that one by
        # falling back to the first-parent root, which is a wrong base here
        # rather than a missing one.
        print(
            f"resolve_template_base.py: git could not read HEAD's history in "
            f"{args.repo} (exit {failure.returncode}, see above)",
            file=sys.stderr,
        )
        return 2
    if resolved is None:
        print(f"resolve_template_base.py: {missing}", file=sys.stderr)
        return 1
    print(resolved)
    return 0


if __name__ == "__main__":
    sys.exit(main())
