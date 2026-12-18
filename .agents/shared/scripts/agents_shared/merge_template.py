"""Merge a fetched template into this workspace off the live tree, check it boots, then land it.

Shared by `use-template` (adopting a template) and `update-installed-template` (pulling a
newer version of one). A template is unverified third-party code, so it is never merged
straight into the live tree: the merge runs in a throwaway worktree, is checked there,
and only then is the live tree fast-forwarded onto the exact commit that was checked.

Run from the repo root, after the template's branch is fetched:

    uv run --no-sync .agents/shared/scripts/agents_shared/merge_template.py trial \\
        --fetched <sha> [--allow-unrelated-histories]
    uv run --no-sync .agents/shared/scripts/agents_shared/merge_template.py land --worktree <path>
    uv run --no-sync .agents/shared/scripts/agents_shared/merge_template.py discard --worktree <path>

`trial` adds a worktree off HEAD, merges the fetched commit there and runs the boot check.
A conflict that is only the template's empty `docs/VERSION_HISTORY.md` against this
workspace's own ledger is settled by keeping this workspace's ledger in full. On success it
prints the worktree, the fetched commit and the merge commit as JSON and leaves the worktree for the caller's
own checks (a fix it commits there lands with the merge). Without
`--allow-unrelated-histories`, a template that shares no history with this workspace is
refused: an update of one adopted before always shares it, so a missing base means the
wrong repository.

`land` re-runs the boot check on the worktree's commit, fast-forwards the live tree onto
it, removes the worktree, and stamps an exemption on each skill that fails a skill check
(`validate_skill.py --stamp`), printing what it stamped. Nothing is committed beyond the
merge: the stamp is the caller's to commit with the rest.

`discard` removes a worktree `trial` left.

Exit codes: 0 = done; 1 = git failed in a way not listed here (its message is on stderr);
2 = usage error; 3 = the merge conflicts (the conflicted paths are printed, and the
worktree is removed); 4 = the histories are unrelated and `--allow-unrelated-histories`
was not given (the worktree is removed); 5 = the merged tree does not boot (the worktree
is removed); 6 = the worktree has uncommitted changes, or the live tree cannot
fast-forward onto it because it moved or holds uncommitted changes the merge would
overwrite (the worktree is kept).
"""

import argparse
import json
import os
import subprocess
import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path

from agents_shared.supervisord_boot_check import realizes_programs
from agents_shared.validate_skill import stamp_exemptions

LEDGER = "docs/VERSION_HISTORY.md"
# `trial` names its worktree with this, so `land` and `discard` act on no other worktree.
TRIAL_PREFIX = "merge-template-"
# A checkout of the workspace is not for the small in-memory /tmp of a workspace. An
# explicit TMPDIR still decides.
_SCRATCH_PARENT = Path("/var/tmp")


class MergeTemplateError(Exception):
    def __init__(self, exit_code: int, message: str) -> None:
        self.exit_code = exit_code
        super().__init__(message)


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)


def _git_out(cwd: Path, *args: str) -> str:
    completed = _git(cwd, *args)
    if completed.returncode != 0:
        raise MergeTemplateError(
            1, f"git {' '.join(args)} failed: {completed.stderr.strip()}"
        )
    return completed.stdout.strip()


def _repo_root() -> Path:
    return Path(_git_out(Path.cwd(), "rev-parse", "--show-toplevel")).resolve()


def _remove_worktree(repo: Path, worktree: Path) -> None:
    _git_out(repo, "worktree", "remove", "--force", str(worktree))


def _remove_worktree_after(repo: Path, worktree: Path) -> None:
    """Remove the worktree once the outcome is settled: a failure here is reported
    without replacing that outcome."""
    try:
        _remove_worktree(repo, worktree)
    except MergeTemplateError as e:
        print(
            f"merge_template: warning: {worktree} was left behind ({e}); remove it with "
            "`git worktree remove --force`",
            file=sys.stderr,
        )


def _conflicted_paths(worktree: Path) -> list[str]:
    listed = _git_out(worktree, "diff", "--name-only", "--diff-filter=U")
    return [path for path in listed.splitlines() if path]


def _keep_own_ledger(worktree: Path, conflicted: list[str]) -> list[str]:
    """Settle the ledger's conflict with this workspace's side; return what is left."""
    if LEDGER not in conflicted:
        return conflicted
    _git_out(worktree, "checkout", "--ours", "--", LEDGER)
    _git_out(worktree, "add", "--", LEDGER)
    return [path for path in conflicted if path != LEDGER]


def trial(repo: Path, fetched: str, is_unrelated_allowed: bool) -> dict[str, str]:
    commit = _git_out(repo, "rev-parse", "--verify", f"{fetched}^{{commit}}")
    parent = (
        _SCRATCH_PARENT
        if not os.environ.get("TMPDIR") and _SCRATCH_PARENT.is_dir()
        else None
    )
    worktree = Path(tempfile.mkdtemp(prefix=TRIAL_PREFIX, dir=parent))
    try:
        _git_out(repo, "worktree", "add", "-q", "--detach", str(worktree), "HEAD")
    except MergeTemplateError:
        worktree.rmdir()
        raise
    try:
        if (
            not is_unrelated_allowed
            and not _git(repo, "merge-base", "HEAD", commit).stdout.strip()
        ):
            raise MergeTemplateError(
                4,
                "the template shares no history with this workspace; a template it "
                "adopted before always does, so this is probably the wrong repository",
            )
        merge_args = [
            "merge",
            "--no-edit",
            *(["--allow-unrelated-histories"] if is_unrelated_allowed else []),
            commit,
        ]
        merged = _git(worktree, *merge_args)
        if merged.returncode != 0:
            conflicted = _conflicted_paths(worktree)
            if not conflicted:
                raise MergeTemplateError(
                    1,
                    f"git merge failed: {merged.stderr.strip() or merged.stdout.strip()}",
                )
            remaining = _keep_own_ledger(worktree, conflicted)
            if remaining:
                raise MergeTemplateError(
                    3,
                    "the merge conflicts in:\n"
                    + "\n".join(f"  {path}" for path in remaining),
                )
            _git_out(worktree, "commit", "--no-edit", "-q")
        if not realizes_programs(worktree):
            raise MergeTemplateError(
                5,
                "the merged tree does not boot: system/supervisord.conf realizes no "
                "program (see the reason above)",
            )
    except MergeTemplateError:
        _remove_worktree_after(repo, worktree)
        raise
    return {
        "worktree": str(worktree),
        "fetched": commit,
        "merged": _git_out(worktree, "rev-parse", "HEAD"),
    }


def _require_trial_worktree(repo: Path, worktree: Path) -> None:
    listed = _git_out(repo, "worktree", "list", "--porcelain").splitlines()
    worktrees = {
        Path(line.removeprefix("worktree ")).resolve()
        for line in listed
        if line.startswith("worktree ")
    }
    resolved = worktree.resolve()
    if (
        resolved not in worktrees
        or resolved == repo
        or not resolved.name.startswith(TRIAL_PREFIX)
    ):
        raise MergeTemplateError(2, f"{worktree} is not a trial worktree of {repo}")


def land(repo: Path, worktree: Path) -> list[str]:
    _require_trial_worktree(repo, worktree)
    if _git_out(worktree, "status", "--porcelain"):
        raise MergeTemplateError(
            6,
            f"{worktree} has uncommitted changes; commit them there, or discard the trial",
        )
    if not realizes_programs(worktree):
        _remove_worktree_after(repo, worktree)
        raise MergeTemplateError(
            5,
            "the merged tree does not boot: system/supervisord.conf realizes no program "
            "(see the reason above)",
        )
    merged = _git_out(worktree, "rev-parse", "HEAD")
    landed = _git(repo, "merge", "--ff-only", "-q", merged)
    if landed.returncode != 0:
        raise MergeTemplateError(
            6,
            "the live tree cannot fast-forward onto the checked merge: it moved since the "
            "trial, or holds uncommitted changes the merge would overwrite. The trial "
            f"worktree is kept. git said: {landed.stderr.strip()}",
        )
    _remove_worktree_after(repo, worktree)
    return stamp_exemptions(repo)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Merge a fetched template off the live tree, check it boots, then land it."
    )
    commands = parser.add_subparsers(dest="command", required=True)
    trial_parser = commands.add_parser(
        "trial", help="Merge in a throwaway worktree and check it"
    )
    trial_parser.add_argument(
        "--fetched", required=True, help="The fetched template commit"
    )
    trial_parser.add_argument(
        "--allow-unrelated-histories",
        action="store_true",
        help="A first adoption: the template may share no history with this workspace",
    )
    for name, help_text in (
        ("land", "Fast-forward the live tree onto the checked merge"),
        ("discard", "Remove a trial worktree"),
    ):
        sub = commands.add_parser(name, help=help_text)
        sub.add_argument("--worktree", required=True, type=Path)
    args = parser.parse_args(argv)

    try:
        repo = _repo_root()
        if args.command == "trial":
            print(json.dumps(trial(repo, args.fetched, args.allow_unrelated_histories)))
        elif args.command == "land":
            for change in land(repo, args.worktree):
                print(f"stamped {change}")
            print("landed")
        else:
            _require_trial_worktree(repo, args.worktree)
            _remove_worktree(repo, args.worktree)
    except MergeTemplateError as e:
        print(f"merge_template: {e}", file=sys.stderr)
        return e.exit_code
    return 0


if __name__ == "__main__":
    sys.exit(main())
