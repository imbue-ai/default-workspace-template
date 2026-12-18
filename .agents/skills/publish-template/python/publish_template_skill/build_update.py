"""Assemble the next version of a published template on top of its published tip.

The update counterpart of `build_template.py`, run by the background worker
`update-published-template` dispatches, from the worker's own git worktree, in the
publishing workspace's environment:

    uv run --no-sync --project /home/user/workspace \\
        /home/user/workspace/.agents/skills/publish-template/python/publish_template_skill/build_update.py \\
        --slug <slug> --published-tip <sha> --bundle <path> --delta <path>

An update must never regenerate what the published repo holds by hand (the manifest's
prose, the thumbnail, the adopters' Adaptation history), so where a first publish resets
to the template base, this resets to the PUBLISHED TIP and lays only the approved changes
over it:

1. load the published tip from the bundle the lead fetched, so the worker stays offline,
   and check it is the commit the lead named;
2. stage the delta's added and modified paths from this checkout, before the reset;
3. reset the worktree to the published tip;
4. overlay the staged paths and remove the delta's deleted ones;
5. scan the staged content for secrets, the same hard gate a first publish runs;
6. give the snapshot its empty version history, which also restores it on a tip
   published without one;
7. check the tree boots, and commit it as one commit parented on the published tip.

The delta file holds `git diff --name-status --no-renames` lines (`A`, `M` or `T`, then a
tab and the path, for a path to bring in; `D` for one to remove), scoped to what the user
approved. The recipe's modification rules and the manifest's version bump are the
worker's to apply afterwards: they need judgement, and the validator checks the result.

Exit codes: 0 = success; 1 = secret scan hit, or a required scanner was missing or
failed; 2 = usage error, or refused to run outside a throwaway linked worktree;
3 = the delta changes nothing in the published tree; 4 = boot smoke-check failed;
5 = the published tip could not be loaded from the bundle, or is not a bootable template
tree; 7 = the snapshot's empty version history could not be prepared or staged.
"""

import argparse
import os
import shutil
import subprocess
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from publish_template_skill.build_template import (
    BOOTABLE_PATHS,
    AssemblyError,
    boot_check,
    commit_snapshot,
    has_changes_beyond,
    live_workspace,
    overlay,
    require_throwaway_worktree,
    reset_to,
    scan_for_secrets,
    scratch_directories,
    snapshot_scan_tools,
    stage_path,
    stage_snapshot,
    write_empty_ledger,
)

_BRINGS_IN = frozenset({"A", "M", "T"})
_REMOVES = frozenset({"D"})
# Where the bundle's refs land: outside refs/heads and refs/tags, so nothing a later
# fetch or push names picks them up.
_BUNDLE_REFS = "refs/published-tip"


@dataclass(frozen=True)
class UpdateRequest:
    slug: str
    published_tip: str
    bundle: Path
    changed_paths: tuple[str, ...]
    deleted_paths: tuple[str, ...]


def read_delta(text: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """The paths to bring in and the paths to remove, from `--name-status` lines."""
    changed: list[str] = []
    deleted: list[str] = []
    for number, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        status, separator, path = line.partition("\t")
        if (
            not separator
            or not path
            or path.startswith("/")
            or ".." in Path(path).parts
        ):
            raise ValueError(
                f"line {number}: expected '<status><TAB><repo-relative path>', got {line!r}"
            )
        if status in _BRINGS_IN:
            changed.append(path)
        elif status in _REMOVES:
            deleted.append(path)
        else:
            raise ValueError(
                f"line {number}: status {status!r} is not one of A, M, T or D "
                "(produce the delta with --no-renames)"
            )
    return tuple(changed), tuple(deleted)


def load_published_tip(repo: Path, bundle: Path, published_tip: str) -> None:
    """Fetch the bundle's objects and check the tip the lead named is among them.

    Objects only, from a file: the worker never reaches the network.
    """
    fetched = subprocess.run(
        [
            "git",
            "fetch",
            "--no-tags",
            "--quiet",
            str(bundle),
            f"+refs/*:{_BUNDLE_REFS}/*",
        ],
        cwd=repo,
        capture_output=True,
        text=True,
    )
    if fetched.returncode != 0:
        raise AssemblyError(
            5,
            f"build_update: could not load the published tip from {bundle}: "
            f"{fetched.stderr.strip()}",
        )
    found = subprocess.run(
        ["git", "rev-parse", "--verify", "--quiet", f"{published_tip}^{{commit}}"],
        cwd=repo,
        capture_output=True,
        text=True,
    )
    if found.returncode != 0 or not found.stdout.strip().startswith(published_tip):
        raise AssemblyError(
            5,
            f"build_update: the bundle at {bundle} does not hold the published tip "
            f"{published_tip}; the lead's fetch and the bundle disagree",
        )
    missing = [
        required
        for required in BOOTABLE_PATHS
        if not subprocess.run(
            [
                "git",
                "ls-tree",
                "--name-only",
                f"{published_tip}^{{tree}}",
                "--",
                required,
            ],
            cwd=repo,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
    ]
    if missing:
        raise AssemblyError(
            5,
            f"build_update: the published tip {published_tip} is not a bootable template "
            f"tree; it is missing: {' '.join(missing)}",
        )


def remove_paths(repo: Path, deleted_paths: Sequence[str]) -> None:
    for relative in deleted_paths:
        path = repo / relative
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
        elif os.path.lexists(path):
            path.unlink()


def assemble_update(request: UpdateRequest, repo: Path, live: Path | None) -> None:
    require_throwaway_worktree(repo, live)
    load_published_tip(repo, request.bundle, request.published_tip)
    with scratch_directories() as (stage, tools):
        scan_script = snapshot_scan_tools(tools)
        for relative in request.changed_paths:
            stage_path(relative, repo, stage)

        reset_to(repo, request.published_tip)
        overlay(stage, repo)
        remove_paths(repo, request.deleted_paths)
        if request.changed_paths:
            scan_for_secrets(scan_script, stage)

        stage_snapshot(repo, ())
        if not has_changes_beyond(repo, request.published_tip):
            raise AssemblyError(
                3,
                "build_update: nothing to update -- the approved changes leave the published "
                "tree as it is",
            )
        write_empty_ledger(repo)
        boot_check(repo)
        stage_snapshot(repo, ())
        commit_snapshot(
            repo,
            request.published_tip,
            f"template: {request.slug} update\n\n"
            f"The approved changes laid over the published tip {request.published_tip}.",
        )


def print_summary(request: UpdateRequest) -> None:
    lines = [
        f"build_update: assembled the update of '{request.slug}' on the published tip "
        f"{request.published_tip}",
        "  brought in:",
        *(f"    - {relative}" for relative in request.changed_paths or ("(nothing)",)),
        "  removed:",
        *(f"    - {relative}" for relative in request.deleted_paths or ("(nothing)",)),
        "  boot smoke-check: passed",
        "  NEXT, before reporting done: re-apply the recipe's modification rules, update the",
        "  manifest, commit, and run the publishing workspace's validator with no flags.",
    ]
    print("\n".join(lines))


def parse_request(argv: Sequence[str] | None) -> UpdateRequest:
    parser = argparse.ArgumentParser(
        prog="build_update",
        description="Assemble the next version of a published template on its published tip.",
    )
    parser.add_argument("--slug", required=True)
    parser.add_argument("--published-tip", required=True)
    parser.add_argument("--bundle", required=True, type=Path)
    parser.add_argument(
        "--delta",
        required=True,
        type=Path,
        help="The approved changes, as `git diff --name-status --no-renames` lines",
    )
    args = parser.parse_args(argv)
    try:
        changed, deleted = read_delta(args.delta.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        parser.error(f"--delta {args.delta}: {e}")
    if not changed and not deleted:
        parser.error(f"--delta {args.delta} names no change")
    return UpdateRequest(
        slug=args.slug,
        published_tip=args.published_tip,
        bundle=args.bundle.resolve(),
        changed_paths=changed,
        deleted_paths=deleted,
    )


def main(argv: Sequence[str] | None = None) -> int:
    request = parse_request(argv)
    repo = Path(
        subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
    ).resolve()
    try:
        assemble_update(request, repo, live_workspace())
    except AssemblyError as e:
        print(str(e), file=sys.stderr)
        return e.exit_code
    print_summary(request)
    return 0


if __name__ == "__main__":
    sys.exit(main())
