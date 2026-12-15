"""``apply`` lands a prepared merge and makes the live workspace consistent with
it, as one deterministic, idempotent, rollback-on-failure motion: merge,
state snapshots, dependency refresh, provisioner run, frontend build (or the
worker's already-built bundle), pre-flight, restart, health probes, the
version-history ledger entry, and the environment converge. On any failure it
reverts the entire merge and restores the pre-apply snapshots -- a recovery
path needing no network, no package manager, and no working ``mngr``.

It serves every update flow, not just update-self: the careful flow for a critical app
hands it an ordinary merge and its own already-built bundle, so both flows
land the same way. What it must protect is therefore whole-repo -- the root
venv every app runs from, the mngr tool environment, ``node_modules`` and the
built bundle are all copied aside first -- and what it
must survive includes its own death,
which is what the persistent marker and ``recover`` are for.
"""

from __future__ import annotations

import datetime
import fcntl
import json
import os
import re
import shutil
import subprocess
import sys
import time
import tomllib
import traceback
from collections.abc import Generator, Mapping
from contextlib import contextmanager, nullcontext
from pathlib import Path
from typing import Callable, Collection, NamedTuple, Sequence

from update_self_skill import tool_env, user_packages
from update_self_skill.update_agent_upgrade import (
    is_agent_upgrade_on,
    upgrade_stopped_agents,
)
from update_self_skill.update_apply_contract import (
    ENV_DRI_AGENT,
    PHASE_BUILT,
    PHASE_MERGED,
    PHASE_PROVISIONED,
    PHASE_REFRESHED,
    PHASE_RESTARTED,
    PHASE_SNAPSHOTTED,
    PHASE_STARTED,
    ApplyMarker,
    LastGoodRecord,
    SnapshotRecord,
    VenvSwap,
    clear_emergency,
    clear_last_good,
    clear_marker,
    clear_provision_incomplete,
    default_is_pid_a_live_apply,
    provision_incomplete_path,
    read_last_good,
    read_marker,
    read_run_status,
    recurrence_id_from_environ,
    rollback_lock_path,
    snapshots_root,
    write_emergency,
    write_last_good,
    write_marker,
    write_provision_incomplete,
)
from update_self_skill.update_banding import (
    ExpendWrapper,
    as_expendable,
    keep_protected,
)
from update_self_skill.update_chat_pause import MNGR_STOP_START_TIMEOUT_SECONDS
from update_self_skill.update_classification import (
    CLASS_DOCKERFILE,
    ApplyPlan,
    classify_path,
    plan_apply,
    read_provisioner_inputs,
)
from update_self_skill.update_environment import (
    BACKEND_SNAPSHOT_NAMES,
    ENVIRONMENT_REFRESH_TIMEOUT_SECONDS,
    begin_venv_swap,
    discard_snapshots,
    finish_venv_swap,
    refresh_backend_dependencies,
    remove_shadowing_mngr_installs,
    resolve_tool_destinations,
    restore_snapshots,
    run_provisioner,
    switch_venv,
    sync_changed_user_packages,
    sync_workspace_venv,
    take_snapshots,
    undo_venv_swap,
)
from update_self_skill.update_frontend_layout import (
    FrontendBundle,
    FrontendLayout,
    read_frontend_layout,
)
from update_self_skill.update_layout import (
    APPS_DIR,
    BUNDLE_STAMP_FILENAME,
    DEFAULT_WORKSPACE_URL,
    ENV_WORKSPACE_URL,
    MANIFEST_FILENAME,
    MNGR_ASSETS_DIR,
    MNGR_ASSETS_SCRIPT,
    MNGR_ASSETS_STAGING_DIR,
    NPM_ROOT_DIR,
    PROVISIONER_SCRIPT,
    SUPERVISORD_CONF,
    SUPERVISORD_DROPIN_DIR,
    SYSTEM_INTERFACE_DIR,
)
from update_self_skill.update_ledger import (
    LedgerCommitError,
    write_version_history_entry,
)
from update_self_skill.update_probes import (
    HEALTH_PATH,
    SHELL_PROGRAM,
    describe_app_frontend_failure,
    describe_frontend_failure,
    has_chat_program,
    preflight,
    preflight_chat,
    prune_registry_rows_of_removed_programs,
    read_critical_apps,
    read_critical_programs,
    refresh_workspace_view,
    wait_settled,
)
from update_self_skill.update_program_restore import (
    clear_programs_to_start_again,
    read_programs_to_start_again,
    read_started_programs,
    record_programs_to_start_again,
    restore_stopped_programs,
)
from update_self_skill.update_runtime import (
    ApplyFailed,
    ApplyPreconditionError,
    HttpClient,
    Runner,
    Spawner,
    abort_in_progress_merge,
    assert_clean_tree,
    detail_block,
    diff_name_status,
    git_out,
    run_checked,
)

# Per-step wall-clock budgets for the forward apply steps. Nothing about an
# update should take anywhere near an hour, yet the old reveal ran for 1h28m
# before anyone asked whether it was stuck -- so a hung step (an `npm ci`
# stalled under load, a provisioner download that never completes) has to
# become a rollback with a named phase rather than an open-ended wait. Sized
# generously; the per-phase timings the marker records are the input for
# tuning them down. The rollback and recovery paths carry no budgets: there is
# no further rollback to absorb a timeout there.
_NPM_CI_TIMEOUT_SECONDS = 1200.0

_FRONTEND_BUILD_TIMEOUT_SECONDS = 1200.0


_RESTART_TIMEOUT_SECONDS = 600.0

_ENV_CONVERGE_TIMEOUT_SECONDS = 1200.0
# own-process: other-tier -- update-self runs on the bare tier, and env-converge is the merged tree's venv-tier command
_ENV_CONVERGE_UPGRADE_ARGV = ("uv", "run", "--no-sync", "env-converge", "upgrade")

# The services restart a moment earlier re-runs the one-shot env-converge program,
# and an update that advances a unit's pins (a browser engine, a desktop stack) can
# keep it installing -- and holding the dpkg lock -- for many minutes.
_BOOT_CONVERGE_WAIT_SECONDS = 900.0
_BOOT_CONVERGE_POLL_SECONDS = 10.0


def _wait_for_boot_converge(
    runner: Runner,
    repo_root: Path,
    sleeper: Callable[[float], None],
    now: Callable[[], float],
) -> None:
    """Wait (bounded) for the one-shot env-converge program to finish before the
    upgrade's apt steps, so they do not contend with its installs for the dpkg
    lock; apt's own lock timeout backstops whatever this cannot see."""
    deadline = now() + _BOOT_CONVERGE_WAIT_SECONDS
    while True:
        try:
            status = runner.run(
                ["supervisorctl", "status", "env-converge"],
                cwd=str(repo_root),
                capture_output=True,
                text=True,
                check=False,
            )
        except OSError as exc:
            # No supervisorctl to ask: nothing observable to wait on, and apt's
            # own lock timeout still guards the upgrade's steps.
            sys.stderr.write(
                f"warning: could not ask supervisorctl about the boot env-converge ({exc}); "
                "skipping the wait -- the upgrade's apt steps rely on apt's own lock timeout.\n"
            )
            return
        stdout = getattr(status, "stdout", "") or ""
        if not any(state in stdout for state in ("RUNNING", "STARTING")):
            return
        if now() >= deadline:
            sys.stderr.write(
                f"warning: env-converge was still running after {_BOOT_CONVERGE_WAIT_SECONDS:g}s; "
                "the upgrade's apt steps rely on apt's own lock timeout.\n"
            )
            return
        sleeper(_BOOT_CONVERGE_POLL_SECONDS)


def _restore_tree(
    name_status: Sequence[tuple[str, str]],
    rollback_to: str,
    repo_root: Path,
    runner: Runner,
) -> None:
    """Restore every changed path to its ``rollback_to`` state, staged for commit.

    Added-since paths are removed; modified/deleted paths are checked out from
    the known-good revision. Idempotent: re-running over an already-restored
    tree checks out and removes the same paths to the same state.
    """
    for status, path in name_status:
        if status.startswith("A"):
            runner.run(
                ["git", "rm", "--force", "--ignore-unmatch", path],
                cwd=str(repo_root),
                capture_output=True,
                text=True,
                check=True,
            )
        else:
            runner.run(
                ["git", "checkout", rollback_to, "--", path],
                cwd=str(repo_root),
                capture_output=True,
                text=True,
                check=True,
            )


# The subject every rollback commit carries. Load-bearing, not cosmetic: the
# rollback is a *forward* revert, so the reverted merge stays in HEAD's
# ancestry and an ancestry check alone cannot tell "already applied" from
# "applied and undone". This prefix is how :func:`_has_rollback_since` tells
# them apart.
_ROLLBACK_SUBJECT_PREFIX = "Roll back update apply"

# The trailer an update's rollback carries, naming the release it rolled back. A
# rollback of an app change writes the same subject without it, and only an update's
# is a later update-self pass's to undo (:func:`pending_update_rollbacks`).
_ROLLED_BACK_UPDATE_TRAILER = "Rolled-back-update"


def _commit_rollback(
    repo_root: Path,
    runner: Runner,
    rollback_to: str,
    reason: str,
    *,
    rolled_back_update: str | None,
) -> None:
    """Commit the staged restore as a forward revert, if there is anything to
    commit (a re-entered rollback may find the commit already landed).
    ``rolled_back_update`` is the release an update's rollback rolled back, and
    None for any other apply's.

    The gate asks the index, not ``git status``: the commit stages nothing of
    its own, and status also lists untracked files, over which a commit of an
    empty index fails -- which would keep the marker at every boot.
    """
    staged_argv = ["git", "diff", "--cached", "--quiet"]
    staged = runner.run(
        staged_argv,
        cwd=str(repo_root),
        capture_output=True,
        text=True,
        check=False,
    )
    returncode = getattr(staged, "returncode", 0)
    if returncode == 0:
        return
    if returncode != 1:
        raise subprocess.CalledProcessError(
            returncode,
            staged_argv,
            output=getattr(staged, "stdout", ""),
            stderr=getattr(staged, "stderr", ""),
        )
    message = f"{_ROLLBACK_SUBJECT_PREFIX} (restore to {rollback_to[:12]})\n\n{reason}"
    if rolled_back_update is not None:
        message += f"\n\n{_ROLLED_BACK_UPDATE_TRAILER}: {rolled_back_update}"
    runner.run(
        ["git", "commit", "--no-verify", "-m", message],
        cwd=str(repo_root),
        capture_output=True,
        text=True,
        check=True,
    )


def _is_merge_landed(merge_ref: str, repo_root: Path, runner: Runner) -> bool:
    """Whether ``merge_ref`` is already reachable from ``HEAD``."""
    result = runner.run(
        ["git", "merge-base", "--is-ancestor", merge_ref, "HEAD"],
        cwd=str(repo_root),
        capture_output=True,
        text=True,
        check=False,
    )
    returncode = getattr(result, "returncode", 0)
    if returncode not in (0, 1):
        stderr = (getattr(result, "stderr", "") or "").strip()
        raise ApplyPreconditionError(f"could not resolve {merge_ref}: {stderr}")
    return returncode == 0


def _has_rollback_since(merge_ref: str, repo_root: Path, runner: Runner) -> bool:
    """Whether a rollback commit sits between ``merge_ref`` and ``HEAD``.

    The one signal that distinguishes an already-*applied* merge from an
    already-*undone* one, both of which are ancestors of ``HEAD``: only the
    undone one has a :data:`_ROLLBACK_SUBJECT_PREFIX` commit on top of it.
    Scoped to ``merge_ref..HEAD``, and matching a subject this script itself
    writes, so ordinary workspace commits can never trip it.
    """
    log = git_out(runner, repo_root, ["log", "--format=%s", f"{merge_ref}..HEAD"])
    return any(line.startswith(_ROLLBACK_SUBJECT_PREFIX) for line in log.splitlines())


# An update-self landing is the worker's merge, committed under this subject prefix
# (the update-self worker reference); resolve_template_base.py reads the same marker.
_UPDATE_SELF_SUBJECT_PREFIX = "update-self:"

_ROLLBACK_SUBJECT = re.compile(
    rf"^{re.escape(_ROLLBACK_SUBJECT_PREFIX)} \(restore to (?P<restore_to>[0-9a-f]+)\)"
)

# The line `git revert` puts in every revert commit's body.
_REVERTS_COMMIT = re.compile(
    r"^This reverts commit (?P<sha>[0-9a-f]{40})\b", re.MULTILINE
)


def _log_records(
    runner: Runner, repo_root: Path, args: Sequence[str], fields: int
) -> list[list[str]]:
    """Each commit ``git log args`` prints, split into its ``fields`` fields, for a
    format whose fields are NUL-separated and whose records end in 0x1e (a body spans
    lines, so a newline cannot end a record)."""
    return [
        record.strip("\n").split("\x00", fields - 1)
        for record in git_out(runner, repo_root, args).split("\x1e")
        if record.strip()
    ]


# CLEANUP: remove this function, its call in _update_rollbacks_in,
# _UPDATE_SELF_SUBJECT_PREFIX, and the restore_to group of _ROLLBACK_SUBJECT once every
# workspace runs a release whose apply writes the _ROLLED_BACK_UPDATE_TRAILER: landing
# that release reverted every older update's rollback, and each later one records it.
def _undid_update_content(
    rollback: str,
    restore_to: str,
    update_rollbacks: Collection[str],
    repo_root: Path,
    runner: Runner,
) -> bool:
    """Whether the history ``rollback`` undid carries update content: an update-self
    landing, or the revert of an earlier update's rollback -- how an update's rollback
    made before the apply recorded the release it rolled back is recognised.

    The second case is a retry of a release already in history: its merge adds no
    commit, so all it landed was the revert that put the release back.
    """
    undone = _log_records(
        runner,
        repo_root,
        [
            "log",
            "--first-parent",
            "--format=%s%x00%b%x1e",
            f"{restore_to}..{rollback}^",
        ],
        fields=2,
    )
    for subject, body in undone:
        if subject.startswith(_UPDATE_SELF_SUBJECT_PREFIX) or any(
            sha in update_rollbacks for sha in _REVERTS_COMMIT.findall(body)
        ):
            return True
    return False


def _rollback_log(
    target_ref: str, tip: str, repo_root: Path, runner: Runner
) -> list[list[str]]:
    """Each commit in ``target_ref..tip``, newest first, as its sha, subject, the release
    its :data:`_ROLLED_BACK_UPDATE_TRAILER` names, and body."""
    return _log_records(
        runner,
        repo_root,
        [
            "log",
            "--topo-order",
            "--format=%H%x00%s%x00"
            f"%(trailers:key={_ROLLED_BACK_UPDATE_TRAILER},valueonly)%x00%b%x1e",
            f"{target_ref}..{tip}",
        ],
        fields=4,
    )


def _update_rollbacks_in(
    newest_first: Sequence[Sequence[str]], repo_root: Path, runner: Runner
) -> set[str]:
    """The update rollbacks among ``newest_first`` (:func:`_rollback_log`'s records):
    each carrying the :data:`_ROLLED_BACK_UPDATE_TRAILER`, or made before the apply
    wrote it and undoing history that carries update content
    (:func:`_undid_update_content`)."""
    # Oldest first, so an earlier update's rollback is known before a later rollback
    # that undid its revert is classified.
    update_rollbacks: set[str] = set()
    for sha, subject, rolled_back_update, _body in reversed(newest_first):
        rollback = _ROLLBACK_SUBJECT.match(subject)
        if rollback is not None and (
            rolled_back_update.strip()
            or _undid_update_content(
                sha, rollback.group("restore_to"), update_rollbacks, repo_root, runner
            )
        ):
            update_rollbacks.add(sha)
    return update_rollbacks


class UpdateRollbackHistory(NamedTuple):
    """The rollbacks of updates in a range of history, undone or not, and the commits
    there that revert one (what the update-self worker's first step commits)."""

    rollbacks: frozenset[str]
    reverts: frozenset[str]


def update_rollback_history(
    target_ref: str, tip: str, repo_root: Path, runner: Runner
) -> UpdateRollbackHistory:
    """The update rollbacks in ``target_ref..tip`` and their reverts, told from a user's
    rollback of an app change (and its revert) by :func:`pending_update_rollbacks`'s
    rule, although both carry the same subject."""
    newest_first = _rollback_log(target_ref, tip, repo_root, runner)
    rollbacks = _update_rollbacks_in(newest_first, repo_root, runner)
    return UpdateRollbackHistory(
        rollbacks=frozenset(rollbacks),
        reverts=frozenset(
            sha
            for sha, _subject, _rolled_back_update, body in newest_first
            if any(reverted in rollbacks for reverted in _REVERTS_COMMIT.findall(body))
        ),
    )


def pending_update_rollbacks(
    target_ref: str, tip: str, repo_root: Path, runner: Runner
) -> list[str]:
    """The rollbacks of updates on ``tip`` that nothing has undone yet, newest first --
    the order to revert them in.

    Looks at ``target_ref..tip``: everything the workspace committed that the target
    does not carry. An update's rollback is one carrying the
    :data:`_ROLLED_BACK_UPDATE_TRAILER`, or one made before the apply wrote it whose
    undone history carries update content (:func:`_undid_update_content`); a user who
    asked for an app change back must keep it rolled back. A rollback is undone by a
    later revert of it that is not itself undone, so reverting a revert puts a rollback
    back in force. Until each is reverted, git counts the content it removed as merged,
    and merging any later release lands only what that release changed since: the old
    release plus a few files, which the apply's probes cannot tell from a good update.
    """
    newest_first = _rollback_log(target_ref, tip, repo_root, runner)
    update_rollbacks = _update_rollbacks_in(newest_first, repo_root, runner)
    # Newest first, so a commit's own undoing is known before its reverts are counted.
    undone: set[str] = set()
    pending: list[str] = []
    for sha, _subject, _rolled_back_update, body in newest_first:
        if sha in undone:
            continue
        undone.update(_REVERTS_COMMIT.findall(body))
        if sha in update_rollbacks:
            pending.append(sha)
    return pending


def _refuse_a_merge_that_leaves_an_update_rolled_back(
    target_ref: str, merge_ref: str, repo_root: Path, runner: Runner
) -> None:
    """Refuse to apply ``merge_ref`` while it still carries an update's rollback that it
    has not reverted, whether it re-merges that release or a newer one.

    Reverting the rollback on the worker's branch is what puts the content back (the
    update-self worker reference's first step does it).
    """
    pending = pending_update_rollbacks(target_ref, merge_ref, repo_root, runner)
    if not pending:
        return
    reverts = "; ".join(f"git revert --no-edit {sha[:12]}" for sha in pending)
    raise ApplyPreconditionError(
        f"{merge_ref} still carries {len(pending)} earlier update rollback(s) it has "
        "not reverted, so git counts that content as merged and this update would "
        f"land only what {target_ref} changed since: the tree would be the previous "
        "release plus a few files, which the probes cannot tell from a good update. "
        "Revert each on the worker's branch first, in this order "
        f"(`{reverts}`, per the update-self worker reference), then re-run. Nothing "
        "was changed."
    )


def expected_frontend_tree_hash(
    repo_root: Path, runner: Runner, bundle: FrontendBundle
) -> str | None:
    """The stamp the merged tree's own build of one bundle writes: the hashes of the trees its
    ``postbuild`` names, resolved as that ``postbuild`` resolves them. ``None`` when git cannot
    answer (verification then degrades to the page-only check with a warning rather than
    blocking an apply over a read failure)."""
    frontend_dir = repo_root / bundle.frontend_dir
    result = runner.run(
        ["git", "rev-parse", *(f"HEAD:{path}" for path in bundle.stamped_paths)],
        cwd=str(frontend_dir),
        capture_output=True,
        text=True,
        check=False,
    )
    if getattr(result, "returncode", 0) != 0:
        return None
    return (getattr(result, "stdout", "") or "").strip() or None


def _holds_a_page(bundle_dir: Path) -> bool:
    """Whether a build wrote a bundle into ``bundle_dir`` at all: vite empties it first, and
    every bundle carries at least one HTML document."""
    return bundle_dir.is_dir() and any(bundle_dir.glob("*.html"))


def _read_bundle_stamp(bundle_dir: Path) -> str | None:
    try:
        return (bundle_dir / BUNDLE_STAMP_FILENAME).read_text().strip() or None
    except OSError:
        return None


def _worker_bundle_reject_reason(source: Path, expected_hash: str | None) -> str | None:
    """Why the worker tree's bundle for one app (``source``) cannot be installed as-is, or
    ``None``.

    The stamp check is what keeps a stale-but-populated directory from being
    copied over the live UI while the source says otherwise -- the "source
    updated, UI didn't" state a user once had to catch by eye. A rejected
    bundle is not a failed apply: the live build remains the fallback, so the
    correct bundle is still produced (only the "what the worker validated is
    what ships" guarantee is lost, which the caller's note says).
    """
    if not _holds_a_page(source):
        return "holds no built bundle (no HTML document)"
    if expected_hash is None:
        # Cannot verify (git could not resolve the merged frontend tree); the
        # page-only acceptance is all there is.
        return None
    stamp = _read_bundle_stamp(source)
    if stamp is None:
        return (
            f"carries no {BUNDLE_STAMP_FILENAME} stamp, so it cannot be verified "
            "against the merged source"
        )
    if stamp != expected_hash:
        return (
            f"was built from frontend source trees {_one_line(stamp)}, but the merged "
            f"tree's are {_one_line(expected_hash)} -- it is stale"
        )
    return None


def _assert_bundles_built(
    repo_root: Path,
    expected_hashes: Mapping[str, str | None] | None,
    *,
    live_service_restarted: bool,
    bundles: Sequence[FrontendBundle],
) -> None:
    """Raise unless the build actually left every servable bundle (``bundles``) of the
    merged source behind.

    A build tool that empties its output directory and then exits 0 without
    writing passes an exit-code check while leaving nothing to serve; the page
    check catches that. The stamp comparison is the consistency check on top:
    whatever is installed (a copied worker bundle, or a live build whose
    postbuild stamped it) must have been built from the merged tree's frontend
    source. It is skipped when ``expected_hashes`` is ``None`` (recovery
    rebuilds on a rolled-back tree, where the pre-stamp build is normal) and
    degrades to a warning when a bundle simply carries no stamp (a build
    without a git repo writes none).
    """
    for bundle in bundles:
        static = repo_root / bundle.static_dir
        if not _holds_a_page(static):
            raise ApplyFailed(
                f"the frontend build reported success but wrote no {bundle.app} bundle "
                f"({static} holds no HTML document)",
                live_service_restarted=live_service_restarted,
            )
        expected_hash = (
            None if expected_hashes is None else expected_hashes.get(bundle.app)
        )
        if expected_hash is None:
            continue
        stamp = _read_bundle_stamp(repo_root / bundle.static_dir)
        if stamp is None:
            sys.stderr.write(
                f"note: the installed {bundle.app} bundle carries no {BUNDLE_STAMP_FILENAME} "
                "stamp, so it could not be verified against the merged source.\n"
            )
            continue
        if stamp != expected_hash:
            raise ApplyFailed(
                f"the installed {bundle.app} bundle does not correspond to the merged source "
                f"(built from {_one_line(stamp)}, merged tree is {_one_line(expected_hash)})",
                live_service_restarted=live_service_restarted,
            )


def _one_line(stamp: str) -> str:
    """A stamp's tree hashes on one line, for a message."""
    return " ".join(stamp.split())


def _install_or_build_bundles(
    worker_tree: Path | None,
    bundles: Sequence[FrontendBundle],
    repo_root: Path,
    runner: Runner,
    expend: ExpendWrapper,
    timeout: float,
) -> None:
    """Put the merged source's bundles in place: the worker's, or a live build.

    ``worker_tree`` is the worker's checkout once the caller has verified each of its
    ``bundles`` against the merged source (:func:`_worker_bundle_reject_reason`); each is
    copied over the app's served directory as-is, so what the worker validated is
    exactly what ships. Otherwise one ``npm run build`` at the npm root emits them all.
    """
    if worker_tree is not None:
        for bundle in bundles:
            source = worker_tree / bundle.static_dir
            destination = repo_root / bundle.static_dir
            try:
                shutil.rmtree(destination, ignore_errors=True)
                # A fresh mtime, not the worker's: `app-manifest ensure-frontends` reads a
                # stamp older than the mngr-assets fetch or the merge above as stale.
                shutil.copytree(source, destination, copy_function=shutil.copy)
            except OSError as exc:
                raise ApplyFailed(
                    f"installing the worker's built {bundle.app} bundle from {source} failed "
                    f"({type(exc).__name__}: {exc})"
                ) from exc
        return
    run_checked(
        runner,
        expend(["npm", "run", "build"]),
        repo_root / NPM_ROOT_DIR,
        "npm run build",
        timeout=timeout,
    )


class RecoveryOutcome(NamedTuple):
    """What a rollback's recovery confirmed.

    ``is_recovered`` is the exit-code question: the backend is healthy, and so
    is the frontend when one was expected. ``is_frontend_confirmed`` is the
    stricter fact the emergency record and the closing line turn on -- the
    live UI was probed and serves a working frontend -- which can hold even
    when none was expected (the rollback put a UI back that was already down
    when the apply began).
    """

    is_recovered: bool
    is_frontend_confirmed: bool


_NOT_RECOVERED = RecoveryOutcome(is_recovered=False, is_frontend_confirmed=False)


class _RestoredFrontend(NamedTuple):
    """What a restored tree's frontend looks like: where npm runs, which bundles it serves, and
    whether it builds one this apply cannot locate."""

    npm_root: Path
    bundles: tuple[FrontendBundle, ...]
    has_unlocated: bool
    is_npm_workspace: bool


# CLEANUP: drop the non-workspace branch below and the always-True arm of
# ``_is_recovery_npm_ci_needed`` once every workspace has updated past the release that
# introduced the ``system/`` npm workspace: a rollback can then only land on a tree
# that has it.
def _is_shell_bundle(bundle: FrontendBundle) -> bool:
    return bundle.frontend_dir.startswith(f"{SYSTEM_INTERFACE_DIR}/")


def _restored_frontend_layout(
    repo_root: Path, forward: FrontendLayout
) -> _RestoredFrontend:
    """The frontend layout of the tree the rollback restored, out of ``forward``, the layout
    of the tree it rolled back from.

    A tree with no npm workspace at ``system/`` and no chat frontend builds its one
    bundle from the shell's own frontend directory, with the node_modules there. The
    forward apply never asks this (the merged tree always has the workspace), but a
    rollback lands on whatever tree the workspace ran before -- which, workspace or not,
    serves only the bundles whose frontends it carries: one from before an app's
    frontend existed (getting_started's, say) cannot build that app's bundle. Where each
    bundle goes is read from the forward tree, whose ``postbuild``s stamp every bundle; a
    tree from before the stamps does not say.

    A frontend is told by its tracked manifest, not its directory: the rollback removes the
    tracked files, but the forward build leaves ignored files under a frontend's
    ``node_modules`` (vite's own temp files), and git cannot remove a directory that still
    holds them, so a frontend's directory outlives its removal.
    """
    # The shell's bundle is served by every tree the workspace ever ran, manifest or not;
    # every other bundle depends on the restored tree carrying its app's frontend.
    served = tuple(
        bundle
        for bundle in forward.bundles
        if _is_shell_bundle(bundle)
        or (repo_root / bundle.frontend_dir / "package.json").is_file()
    )
    has_unlocated = any(
        (repo_root / package_dir / "package.json").is_file()
        for package_dir in forward.unlocated
    )
    if (repo_root / NPM_ROOT_DIR / "package.json").is_file():
        return _RestoredFrontend(repo_root / NPM_ROOT_DIR, served, has_unlocated, True)
    shell_frontend = next(
        (bundle.frontend_dir for bundle in served if _is_shell_bundle(bundle)),
        f"{SYSTEM_INTERFACE_DIR}/frontend",
    )
    return _RestoredFrontend(repo_root / shell_frontend, served, has_unlocated, False)


def _remove_outputs_the_restored_tree_does_not_produce(
    repo_root: Path, forward: FrontendLayout, frontend: _RestoredFrontend
) -> None:
    """Remove what the forward apply generated that the restored tree has no producer for.

    A bundle the restored tree does not serve (the chat's on a tree with no chat
    frontend, getting_started's on one from before that app), and the mngr assets on a
    tree from before their fetch script. None was there before the apply, so none has
    a copy to put back, the tree restore only touches tracked paths, and the restored
    tree neither tracks nor ignores them -- left standing they keep the tree dirty and
    every later apply refused. Every rollback path lands on such a tree the same way.
    """
    for bundle in forward.bundles:
        unserved_static = repo_root / bundle.static_dir
        if bundle not in frontend.bundles and unserved_static.exists():
            shutil.rmtree(unserved_static)
    if not (repo_root / MNGR_ASSETS_SCRIPT).is_file():
        for assets in (MNGR_ASSETS_DIR, MNGR_ASSETS_STAGING_DIR):
            if (repo_root / assets).exists():
                shutil.rmtree(repo_root / assets)


def _read_lockfile_packages(path: Path) -> dict[str, object] | None:
    """The ``packages`` map of an npm lockfile, or ``None`` when there is no readable one."""
    try:
        packages = json.loads(path.read_text()).get("packages", {})
    except (OSError, ValueError, AttributeError):
        return None
    return packages if isinstance(packages, dict) else None


def _is_npm_install_stale(npm_root: Path) -> bool:
    """Whether ``npm_root`` lacks a finished npm install of its lockfile, so a build there
    may have no tsc or vite, or miss a dependency the lockfile added.

    The node_modules directory standing is no sign of one: ``npm ci`` empties it but
    keeps the directory, so one that died leaves it empty or half-filled. npm records
    the tree it installed in ``node_modules/.package-lock.json``, written only once an
    install completes (``npm ci`` deletes it first), and an install from an older
    lockfile lacks or misversions an entry of ``package-lock.json``. An optional entry
    may be absent: npm skips the builds of other platforms.
    """
    installed = _read_lockfile_packages(
        npm_root / "node_modules" / ".package-lock.json"
    )
    if installed is None:
        return True
    wanted = _read_lockfile_packages(npm_root / "package-lock.json")
    if wanted is None:
        return False
    for location, entry in wanted.items():
        if "node_modules/" not in location or not isinstance(entry, dict):
            continue
        found = installed.get(location)
        if found is None:
            if entry.get("optional") or entry.get("devOptional"):
                continue
            return True
        if not isinstance(found, dict):
            return True
        if (found.get("version"), found.get("resolved")) != (
            entry.get("version"),
            entry.get("resolved"),
        ):
            return True
    return False


def _reinstall_stale_npm_dependencies(
    repo_root: Path, runner: Runner, expend: ExpendWrapper
) -> None:
    """Bring the live node_modules up to the landed lockfile when they lag it.

    Installing the worker's bundles skips the pre-build ``npm ci``, so a merge that
    moved the lockfile leaves the live install behind it, and the next build in this
    tree runs against it. Never fatal: the update is landed, and an install that dies
    empties node_modules, which the next apply's pre-build check reinstalls.
    """
    npm_root = repo_root / NPM_ROOT_DIR
    if not _is_npm_install_stale(npm_root):
        return
    try:
        run_checked(
            runner,
            expend(["npm", "ci"]),
            npm_root,
            "npm ci",
            timeout=_NPM_CI_TIMEOUT_SECONDS,
        )
    except ApplyFailed as exc:
        sys.stderr.write(
            f"warning: {NPM_ROOT_DIR}/node_modules did not match the landed package-lock.json, "
            f"and reinstalling it failed ({exc}), which can leave it empty: a frontend build "
            f"there fails until it is reinstalled. The update is applied and serving; the next "
            f"apply reinstalls it before any build, or run `npm ci` in {NPM_ROOT_DIR}/ once "
            "the cause is fixed.\n"
        )
        return
    sys.stderr.write(
        f"refresh: reinstalled {NPM_ROOT_DIR}/node_modules to match the landed package-lock.json\n"
    )


def _is_recovery_npm_ci_needed(
    layout: _RestoredFrontend, restored: Collection[str]
) -> bool:
    """Whether the restored tree's node_modules must be reinstalled before its rebuild:
    the workspace's when its copy could not be put back (the forward ``npm ci`` replaced
    it), the shell frontend's own (a tree without the workspace) always -- the forward
    ``npm ci`` at the workspace root empties every member's node_modules, the shell
    frontend's included, and nothing copied that one aside."""
    if layout.is_npm_workspace:
        return "node_modules" not in restored
    return True


def _recover_running_state(
    plan: ApplyPlan,
    repo_root: Path,
    base_url: str,
    runner: Runner,
    http: HttpClient,
    sleeper: Callable[[float], None],
    *,
    live_service_restarted: bool,
    snapshots: Sequence[SnapshotRecord],
    is_frontend_expected: bool,
    provisioner_ran: bool,
    venv_swap: VenvSwap | None,
    programs_started_before_restart: Sequence[str] | None,
) -> RecoveryOutcome:
    """After the tree is restored to known-good, restore the pre-apply state and
    confirm the workspace is healthy.

    The frontend is always probed once the backend answers, but only held
    against the rollback when ``is_frontend_expected``: a UI that was already
    down when the apply began does not make the rollback a failure, while one
    that works afterwards is still worth knowing about (it is what lets the
    emergency record come down).

    Restores are file copies and the venv's link switched back (no network, no
    package manager, no ``mngr``); rebuild/refresh fallbacks run only where there
    is no copy to put back. The
    provisioner re-run is best-effort by design: a failure (often no network),
    a hang past its budget, or a spawn failure still counts as recovered, with
    the tools named as left ahead of the tree. Nothing here is tagged
    expendable -- there is no further rollback to absorb a shed. Never raises:
    this is the last line of defense, and the exit code is all the caller has
    to go on.
    """
    try:
        failed = set(restore_snapshots(snapshots))
        restored = {record.name for record in snapshots} - failed
        # By where each copy came from, not its name: a marker an older apply wrote
        # names its copies its own way.
        restored_sources = {
            Path(record.source).resolve()
            for record in snapshots
            if record.name not in failed
        }
        is_venv_restored = venv_swap is None or undo_venv_swap(repo_root, venv_swap)
        if provisioner_ran:
            provisioner_failure = run_provisioner(runner, repo_root)
            if provisioner_failure is not None:
                sys.stderr.write(
                    "recovery: re-running the provisioner from the restored tree failed "
                    f"({provisioner_failure}), so the globally pinned tools may be left "
                    "ahead of the tree. The rollback still counts as recovered -- re-run "
                    f"`bash {PROVISIONER_SCRIPT}` once the cause (often no network) is fixed.\n"
                )
        # Only the bundles the restored tree serves count, at the npm root that tree
        # has: a rollback into a tree without the npm workspace has neither a chat
        # bundle to restore nor a workspace to build it from.
        frontend = _restored_frontend_layout(repo_root, plan.frontend_layout)
        _remove_outputs_the_restored_tree_does_not_produce(
            repo_root, plan.frontend_layout, frontend
        )
        if plan.frontend and (
            frontend.has_unlocated
            or any(
                (repo_root / bundle.static_dir).resolve() not in restored_sources
                for bundle in frontend.bundles
            )
        ):
            # No copy to put back: compile from source. node_modules likewise
            # has to match the restored lockfile when its own copy is gone, and
            # has to be a finished install of it at all: a forward pass that
            # installed a worker bundle never ran `npm ci`, one whose `npm ci`
            # died emptied it, and an earlier bundle install left it on an older
            # lockfile.
            if _is_npm_install_stale(frontend.npm_root) or (
                plan.frontend_manifest
                and _is_recovery_npm_ci_needed(frontend, restored)
            ):
                run_checked(runner, ["npm", "ci"], frontend.npm_root, "npm ci")
            run_checked(
                runner,
                ["npm", "run", "build"],
                frontend.npm_root,
                "npm run build",
            )
            # No stamp comparison here: the tree is rolled back, and an older
            # tree's build may predate the stamping postbuild step.
            _assert_bundles_built(
                repo_root, None, live_service_restarted=False, bundles=frontend.bundles
            )
        destinations = resolve_tool_destinations(plan, runner)
        if plan.backend_manifest and not BACKEND_SNAPSHOT_NAMES <= restored:
            refresh_backend_dependencies(
                repo_root,
                runner,
                keep_protected,
                destinations,
                is_mngr_source_required=False,
            )
        elif not is_venv_restored:
            sync_workspace_venv(repo_root, runner, keep_protected)
        if live_service_restarted:
            run_checked(
                runner,
                ["mngr", "start", "--restart", "system-services"],
                repo_root,
                "mngr start --restart",
            )
        # Settled, not point-in-time, for the same reason as the apply path: a
        # single 200 can land while supervisord is still turning the pid over. Every
        # critical app the user can open is held beside the shell, read off the
        # restored tree: a tree whose manifests declare none is confirmed by the
        # shell alone.
        unsettled = wait_settled(
            http,
            repo_root,
            runner,
            sleeper,
            shell_url=f"{base_url}{HEALTH_PATH}",
            programs=sorted({SHELL_PROGRAM, *read_critical_programs(repo_root)}),
            app_names=read_critical_apps(repo_root),
            require_stable_pid=live_service_restarted,
        )
        if unsettled is not None:
            sys.stderr.write(
                f"recovery: the workspace did not settle healthy ({unsettled})\n"
            )
        elif live_service_restarted:
            _restart_programs_the_restart_stopped(
                repo_root, runner, programs_started_before_restart, sleeper
            )
    except (ApplyFailed, OSError) as exc:
        sys.stderr.write(f"recovery step failed: {exc}\n")
        return _NOT_RECOVERED
    if unsettled is not None:
        return _NOT_RECOVERED
    frontend_failure = describe_frontend_failure(http, base_url, sleeper)
    if frontend_failure is not None:
        if is_frontend_expected:
            sys.stderr.write(f"recovery left the frontend broken: {frontend_failure}\n")
            return _NOT_RECOVERED
        sys.stderr.write(
            "recovery: the live UI is not serving a working frontend, and was not "
            "when the apply began either, so the rollback is not held to that "
            f"standard: {frontend_failure}\n"
        )
    refresh_workspace_view(repo_root, runner)
    return RecoveryOutcome(
        is_recovered=True, is_frontend_confirmed=frontend_failure is None
    )


def _restart_programs_the_restart_stopped(
    repo_root: Path,
    runner: Runner,
    started_before: Sequence[str] | None,
    sleeper: Callable[[float], None],
) -> None:
    """Start again what was running before the services restart and is stopped now, and
    say what came back and what did not: a program left off is otherwise noticed only
    when something it does goes missing."""
    if not started_before:
        return
    restore = restore_stopped_programs(repo_root, runner, started_before, sleeper)
    if restore.started:
        was, does = ("was", "does") if len(restore.started) == 1 else ("were", "do")
        sys.stderr.write(
            f"restart: started {', '.join(restore.started)} again, which {was} running "
            f"before the restart and {does} not start at boot\n"
        )
    for problem in restore.problems:
        sys.stderr.write(
            f"warning: {problem}; it was running before the restart, so start it by hand "
            "once the cause is fixed\n"
        )


def _leave_programs_to_start_again(
    repo_root: Path, started_before: Sequence[str] | None
) -> None:
    """On the boot path nothing is running to start: leave what was running before the
    restart for the recovery guard, which starts it once supervisord is up."""
    if not started_before:
        return
    try:
        record_programs_to_start_again(repo_root, started_before)
    except OSError as exc:
        sys.stderr.write(
            f"warning: could not leave {', '.join(started_before)} for the recovery guard to "
            f"start again ({exc}); start any of them that is stopped by hand once the "
            "workspace is up\n"
        )
        return
    sys.stderr.write(
        f"recover: left {', '.join(started_before)} for the recovery guard, which starts "
        "again each of them the restart left stopped once the services are up\n"
    )


def _start_again_what_a_boot_rollback_left(
    repo_root: Path, runner: Runner, sleeper: Callable[[float], None]
) -> None:
    """Start the programs a boot-time rollback left to start, once supervisord answers;
    until it does, the list stays for the next pass."""
    programs = read_programs_to_start_again(repo_root)
    if programs is None:
        return
    if read_started_programs(repo_root, runner) is None:
        sys.stderr.write(
            "note: supervisord is not answering yet, so the programs a boot-time rollback "
            "left to start again wait for the next pass\n"
        )
        return
    _restart_programs_the_restart_stopped(repo_root, runner, programs, sleeper)
    clear_programs_to_start_again(repo_root)


def _phase_timing_line(marker: ApplyMarker) -> str:
    """One stderr line of per-phase durations, from the marker's timings.

    The benchmarking input for tuning the poll and step budgets -- and, read
    from an interrupted apply's marker, what names the phase it hung in.
    """
    if not marker.phase_timings:
        return ""
    previous = marker.started_at
    parts: list[str] = []
    for phase, at in sorted(marker.phase_timings.items(), key=lambda item: item[1]):
        parts.append(f"{phase} +{at - previous:.1f}s")
        previous = at
    return "apply phase timings: " + ", ".join(parts) + "\n"


def _report_rolled_back(is_frontend_confirmed: bool) -> None:
    if is_frontend_confirmed:
        sys.stderr.write(
            "rolled back to last-known-good; the live workspace is confirmed healthy. "
            "The requested update did NOT land -- the worker branch and its report are "
            "kept, so once the failure is diagnosed a retry is a quick re-land.\n"
        )
    else:
        sys.stderr.write(
            "rolled back to last-known-good and the backend is healthy, but the live UI "
            "was not serving a working frontend before this apply either, so the "
            "rollback was not held to that standard and cannot confirm it. The requested "
            "update did NOT land -- diagnose both before retrying (the worker branch and "
            "its report are kept).\n"
        )


def _report_emergency(
    plan: ApplyPlan,
    repo_root: Path,
    reason: str,
    dri_agent: str,
    now: Callable[[], float],
) -> None:
    sys.stderr.write(
        "EMERGENCY: rollback did not restore a healthy workspace. The system interface "
        "may be down; manual intervention is required.\n"
    )
    # Durable, because stderr reaches whoever ran the apply and this state
    # outlives them: the banner reads this file, and so does the next agent.
    write_emergency(repo_root, reason, dri_agent, now)
    # The pre-apply copies outlive this failure on purpose: putting one back is
    # a plain file copy that needs neither npm nor a registry, so it is the way
    # out of exactly the failure that gets here. Only pointed at when the apply
    # touched the frontend -- after a backend-only apply the bundle copy is
    # byte-identical to what is already being served.
    for bundle in plan.frontend_layout.bundles:
        bundle_copy = snapshots_root(repo_root) / bundle.snapshot_name
        if plan.frontend and bundle_copy.exists():
            sys.stderr.write(
                f"the pre-apply {bundle.app} bundle was kept at {bundle_copy} -- copying it over "
                f"{repo_root / bundle.static_dir} restores the UI without needing npm or a "
                "registry. Delete it once you have.\n"
            )


def _stop_update_worker(repo_root: Path, runner: Runner, dri_agent: str) -> None:
    """Stop the worker the run record names, keeping it, so its idle session's memory is free
    for the apply's boots and build.

    Only when ``dri_agent`` is the run's lead, in the run's recurrence when both have one: a
    critical-app pass lands through this same apply from another chat, possibly while the
    update's worker is still mid-work, and every update in the one Updates chat has the same
    lead's name. By the lead's apply the worker's ``done`` is in hand, and a retry's catch-up
    message starts it again with its branch and conversation intact. A stop that fails holds
    the apply back no more than a worker left running would.
    """
    status = read_run_status(repo_root)
    if (
        status is None
        or not dri_agent
        or not status.is_run_of(dri_agent, recurrence_id_from_environ())
    ):
        return
    worker = status.worker_agent_name
    if not worker:
        return
    try:
        completed = runner.run(
            ["mngr", "stop", worker],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            check=False,
            timeout=MNGR_STOP_START_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        sys.stderr.write(
            f"warning: could not stop the update worker {worker} ({type(exc).__name__}: {exc}); "
            "applying with it running.\n"
        )
        return
    if completed.returncode != 0:
        sys.stderr.write(
            f"warning: could not stop the update worker {worker}: `mngr stop` exited "
            f"{completed.returncode}: {(completed.stderr or '').strip()}; applying with it running.\n"
        )
        return
    sys.stderr.write(
        f"stopped the update worker {worker} to free its memory for the apply.\n"
    )


def apply_update(
    merge_ref: str,
    repo_root: Path,
    *,
    ff_only: bool,
    worker_tree: Path | None,
    target_ref: str | None,
    runner: Runner,
    http: HttpClient,
    spawner: Spawner,
    sleeper: Callable[[float], None] = time.sleep,
    base_url: str | None = None,
    now: Callable[[], float] = time.time,
    today: str | None = None,
    is_pid_live: Callable[[int], bool] = default_is_pid_a_live_apply,
    expend: ExpendWrapper = as_expendable,
    sweep_homes: Sequence[Path],
    keep_rollback_point: bool = False,
    pass_scope: Sequence[PassCreation] = (),
    require_machine: Callable[[str], None] | None = None,
) -> int:
    """Land ``merge_ref`` and make the live workspace consistent with it, as one
    atomic, idempotent, rollback-on-failure motion. Returns the process exit
    code: 0 applied / 2 rolled back / 3 emergency / 1 precondition.

    ``sweep_homes`` are the homes swept for stale mngr installs after the refresh,
    and for the per-app tool installs older builds made once the update has landed
    (:func:`update_environment.default_sweep_homes` for a live apply).

    Idempotent throughout: every phase checks current state before acting
    (merge already landed -> skip; snapshot already taken -> reuse; ledger
    entry present -> skip), so re-running ``apply`` after any interruption is
    safe -- that re-run *is* the DRI agent's recovery path.

    With ``keep_rollback_point`` a successful apply leaves its snapshots in
    place and writes the rollback-point record the shell raises its notice
    from (:func:`rollback_last`, :func:`confirm_last`); any apply, with the
    flag or without, first discards the previous record's snapshots.
    ``pass_scope`` is the harden pass the merge lands (:func:`read_pass_scope`):
    its ordinary apps and services join the record beside the critical apps.

    ``require_machine`` is called with ``target_ref`` before an update's landing
    changes anything: it asks the workspace's machine for the doorway that release
    names, and raises :class:`ApplyPreconditionError` when the machine does not
    take it. An apply that resumes an interrupted one does not ask again.
    """
    resolved_base = (
        base_url or os.environ.get(ENV_WORKSPACE_URL, DEFAULT_WORKSPACE_URL)
    ).rstrip("/")

    # One in-flight apply at a time, keyed on the marker. A live marker with a
    # dead process is this apply's own interrupted predecessor: adopt it (same
    # merge), or send the caller to ``recover`` (a different merge).
    marker = read_marker(repo_root)
    if marker is not None:
        if marker.pid != os.getpid() and is_pid_live(marker.pid):
            sys.stderr.write(
                f"error: another apply is already running (pid {marker.pid}, started by "
                f"'{marker.dri_agent}'); refusing to interleave with it.\n"
            )
            return 1
        if marker.merge_ref != merge_ref:
            sys.stderr.write(
                f"error: an interrupted apply of a different merge ({marker.merge_ref}) "
                "left the workspace mid-motion; run "
                "`python3 .agents/skills/update-self/scripts/update_self.py recover` "
                "to roll it back before applying anything else.\n"
            )
            return 1
        sys.stderr.write(
            f"resuming the interrupted apply of {merge_ref} (last completed phase: "
            f"{marker.phase}).\n"
        )
        marker.pid = os.getpid()
        # The re-run's own flags win over the recorded ones -- the DRI agent
        # re-invokes with the same command, and a deliberate change (say a
        # corrected --worker-tree) must not be silently ignored.
        marker.ff_only = ff_only
        marker.target_ref = target_ref
        marker.worker_tree = None if worker_tree is None else str(worker_tree)
        # A kill inside ``git merge`` leaves the merge staged but uncommitted.
        # That half-motion is this apply's own, so undo it and re-merge from a
        # clean tree rather than refusing on the dirt it left. Only here: on a
        # fresh apply an in-progress merge belongs to someone else, and the
        # clean-tree refusal below is the right answer.
        abort_in_progress_merge(repo_root, runner)

    assert_clean_tree(repo_root, runner)

    is_resumed = marker is not None
    if marker is None:
        marker = ApplyMarker(
            dri_agent=os.environ.get(ENV_DRI_AGENT, ""),
            rollback_to=git_out(runner, repo_root, ["rev-parse", "HEAD"]),
            merge_ref=merge_ref,
            target_ref=target_ref,
            ff_only=ff_only,
            worker_tree=None if worker_tree is None else str(worker_tree),
            phase=PHASE_STARTED,
            pid=os.getpid(),
            started_at=now(),
            updated_at=now(),
        )
    # Resolve the merge ref (read-only) BEFORE the marker is written: an
    # unresolvable ref raises the precondition error, and raising after the
    # write would leave a marker behind for an apply that never started --
    # showing the "update interrupted" banner and blocking other applies until
    # a needless `recover`. (A *resumed* apply's pre-existing marker survives
    # the raise, which is right: `recover` must still be able to roll it back.)
    is_merge_landed = _is_merge_landed(merge_ref, repo_root, runner)
    # A rolled-back merge is still an *ancestor* of HEAD -- the rollback is a
    # forward revert -- so without this an apply of it would skip the merge,
    # find an empty diff, and report "nothing live needed to change" plus a
    # version-history line for an update the tree does not contain. Re-running
    # the apply genuinely cannot re-land reverted content, so say so and stop.
    if is_merge_landed and _has_rollback_since(merge_ref, repo_root, runner):
        raise ApplyPreconditionError(
            f"{merge_ref} was landed and then rolled back, so its content is no "
            "longer in the tree even though the commit is still in history. "
            "Re-running the apply cannot re-land it: land a branch that reverts the "
            "rollback on top of the current HEAD instead. Nothing was changed."
        )
    # The retry that follows such a rollback has the same trap one step later: its
    # branch lands the rolled-back content only if it reverts the rollback.
    if target_ref is not None and not is_merge_landed:
        _refuse_a_merge_that_leaves_an_update_rolled_back(
            target_ref, merge_ref, repo_root, runner
        )
        # An interrupted apply asked before it began, and has to be free to finish
        # whatever the machine answers now.
        if require_machine is not None and not is_resumed:
            require_machine(target_ref)
    # A fresh apply replaces whatever rollback point the last one kept: its copies
    # describe a tree this apply is about to move past. A resumed apply already
    # did this on its first run, and its own copies now live where the old ones did.
    # Under the rollback point's lock: a rollback-last launched from the notice may be
    # restoring from those copies right now.
    if read_last_good(repo_root) is not None and marker.phase == PHASE_STARTED:
        try:
            with _holding_rollback_point_lock(repo_root):
                clear_last_good(repo_root)
                discard_snapshots(repo_root)
        except RollbackPointBusyError:
            sys.stderr.write(
                "error: a rollback of the last update is running; apply once it has "
                "settled. Nothing was changed.\n"
            )
            return 1
    write_marker(marker, repo_root, now)
    # Before the refresh, which may replace the mngr this calls.
    if marker.phase == PHASE_STARTED:
        _stop_update_worker(repo_root, runner, marker.dri_agent)

    def _advance(phase: str) -> None:
        marker.phase = phase
        marker.phase_timings[phase] = now()
        write_marker(marker, repo_root, now)

    # Land the merge (skipped when already landed: idempotent re-entry).
    if not is_merge_landed:
        merge_argv = (
            ["git", "merge", "--ff-only", merge_ref]
            if ff_only
            else ["git", "merge", "--no-ff", "--no-edit", merge_ref]
        )
        result = runner.run(
            merge_argv, cwd=str(repo_root), capture_output=True, text=True, check=False
        )
        if getattr(result, "returncode", 0) != 0:
            # Nothing has landed: abort any half-merge, drop the marker, and
            # report as a precondition failure (exit 1, workspace untouched).
            runner.run(
                ["git", "merge", "--abort"],
                cwd=str(repo_root),
                capture_output=True,
                text=True,
                check=False,
            )
            clear_marker(repo_root)
            stderr = (getattr(result, "stderr", "") or "").strip()
            sys.stderr.write(
                f"error: merging {merge_ref} failed (exit {result.returncode}): {stderr}\n"
                "Nothing was changed. "
                + (
                    "A refused fast-forward means HEAD moved under the pass -- "
                    "keep the worker and have it merge the current HEAD into its branch "
                    "and re-verify (update-self SKILL.md, 5b); "
                    "do not destroy it or resolve this by hand.\n"
                    if ff_only
                    else "For a worker's pass branch, have the worker merge the current HEAD "
                    "into its branch, resolve the conflict there and re-verify "
                    "(harden-contention.md, 'Catching up a stale pass'), rather than "
                    "resolving it by hand; a branch with no worker (a forward revert) is "
                    "re-created off the current HEAD.\n"
                )
            )
            return 1
    _advance(PHASE_MERGED)

    name_status = diff_name_status(repo_root, marker.rollback_to, runner)
    plan = plan_apply(
        [path for _, path in name_status],
        read_provisioner_inputs(repo_root),
        user_packages.user_packages(repo_root),
        read_frontend_layout(repo_root),
    )

    unresolved_frontend_failure: str | None = None
    provisioner_failure: str | None = None
    # The regression baseline: whether a working frontend is owed afterwards
    # is decided by what was being served *before* the apply -- measured
    # once and persisted, so a resumed apply is not judged against the
    # wreckage its own interrupted run left: the rollback's recovery and its
    # report are held to this baseline, so leaving it unmeasured would
    # falsely report a healthy UI as already-broken after a rollback.
    if marker.frontend_expected is None:
        marker.frontend_expected = (
            describe_frontend_failure(http, resolved_base, sleeper) is None
        )
        write_marker(marker, repo_root, now)
    is_frontend_expected = bool(marker.frontend_expected)

    # Decide up front whether the worker's already-built bundle will be
    # installed: when it will, the npm dependency refresh below is dead
    # work on the critical path (installing the bundle is a plain copy that
    # needs no node_modules), and `npm ci` is the slowest, most
    # memory-hungry step of the whole motion. The stamp comparison is what
    # makes this decision trustworthy -- an unverifiable or stale bundle is
    # rejected here, so the live-build fallback (and its npm refresh) still
    # runs for it.
    expected_bundle_hashes: dict[str, str | None] | None = None
    usable_worker_tree: Path | None = None
    bundles = plan.frontend_layout.bundles
    if plan.frontend:
        expected_bundle_hashes = {}
        for bundle in bundles:
            expected_bundle_hashes[bundle.app] = expected_frontend_tree_hash(
                repo_root, runner, bundle
            )
            if expected_bundle_hashes[bundle.app] is None:
                sys.stderr.write(
                    f"note: could not resolve the merged tree's {bundle.frontend_dir} hash, so "
                    f"the {bundle.app} bundle cannot be verified against the merged source; "
                    "accepting it on its HTML documents alone.\n"
                )
        for package_dir in plan.frontend_layout.unlocated:
            sys.stderr.write(
                f"note: the merged {package_dir}/package.json builds a bundle, but its postbuild "
                "writes no stamp this apply can read, so the bundle cannot be found, verified "
                "or installed from the worker's tree; building live instead.\n"
            )
        is_served_tree = (
            marker.worker_tree is not None
            and Path(marker.worker_tree).resolve() == repo_root.resolve()
        )
        if is_served_tree:
            # Its bundles are the ones the install replaces: copying them over themselves
            # deletes them before the copy reads them.
            sys.stderr.write(
                f"note: --worker-tree {marker.worker_tree} is the served checkout itself, "
                "not a worker's; building live instead.\n"
            )
        elif marker.worker_tree is not None and not plan.frontend_layout.unlocated:
            # All or nothing: the bundles are built together from one tree, and a
            # live build emits them all, so one that cannot be installed means a
            # live build for all of them.
            worker_tree = Path(marker.worker_tree)
            rejections = {
                bundle: _worker_bundle_reject_reason(
                    worker_tree / bundle.static_dir,
                    expected_bundle_hashes[bundle.app],
                )
                for bundle in bundles
            }
            if all(reason is None for reason in rejections.values()):
                usable_worker_tree = worker_tree
            else:
                for bundle, reason in rejections.items():
                    if reason is not None:
                        sys.stderr.write(
                            f"note: the worker's {bundle.app} bundle at "
                            f"{worker_tree / bundle.static_dir} {reason}; building live instead.\n"
                        )

    failure: ApplyFailed | None = None
    is_npm_install_caught_up = False
    try:
        destinations = resolve_tool_destinations(plan, runner)
        marker.snapshots = take_snapshots(
            plan, repo_root, destinations, marker.snapshots
        )
        # The venv is not copied aside: the merged tree is synced into a fresh target,
        # pre-flighted from it, and swapped in by link just before the restart, so the
        # venv the services run stays untouched until then and a rollback switches back.
        if plan.resyncs_venv:
            marker.venv_swap = begin_venv_swap(repo_root, runner, marker.venv_swap)
        _advance(PHASE_SNAPSHOTTED)
        fresh_venv = None if marker.venv_swap is None else Path(marker.venv_swap.new)

        # Whether the npm manifest *changed* says nothing about whether the
        # dependencies are *installed*: a merge that touches neither
        # package.json nor package-lock.json still has to build, and a tree
        # whose install is missing or lags its lockfile has no tsc or vite, or
        # not every dependency, to build with. Either is reason enough to
        # refresh. The bundle-copy shortcut still wins over both: installing a
        # verified worker bundle needs no node_modules, and the install catches
        # up once the update has landed.
        if usable_worker_tree is None and (
            plan.frontend_manifest
            or (plan.frontend and _is_npm_install_stale(repo_root / NPM_ROOT_DIR))
        ):
            run_checked(
                runner,
                expend(["npm", "ci"]),
                repo_root / NPM_ROOT_DIR,
                "npm ci",
                timeout=_NPM_CI_TIMEOUT_SECONDS,
            )
        if plan.backend_manifest:
            refresh_backend_dependencies(
                repo_root,
                runner,
                expend,
                destinations,
                ENVIRONMENT_REFRESH_TIMEOUT_SECONDS,
                environment=fresh_venv,
            )
        elif plan.app_pyproject:
            sync_workspace_venv(
                repo_root,
                runner,
                expend,
                ENVIRONMENT_REFRESH_TIMEOUT_SECONDS,
                environment=fresh_venv,
            )
        sync_changed_user_packages(
            repo_root,
            [path for _, path in name_status],
            runner,
            expend,
            ENVIRONMENT_REFRESH_TIMEOUT_SECONDS,
        )
        for stale in remove_shadowing_mngr_installs(runner, sweep_homes):
            sys.stderr.write(
                f"refresh: removed {stale}, a stale mngr install that shadowed the refreshed one\n"
            )
        _advance(PHASE_REFRESHED)

        # The provisioner runs before any restart, so nothing boots into a
        # tree whose pinned global toolchain has not caught up with it. Its
        # failure alone does not roll the merge back: a failed tool install
        # leaves the tree and services consistent, and re-running the
        # provisioner later is cheap and merge-independent -- whereas the
        # rollback costs the whole release plus a retry through the worker. So the
        # apply carries on to the restart and the probes; a load-bearing
        # provisioner change (a node bump, a new apt dependency) still
        # fails those and still rolls back, and a landed update records
        # the gap (``write_provision_incomplete``) rather than hiding it.
        if plan.provisioner:
            # Recorded before the run is attempted, like the restart flag:
            # a provisioner that fails part-way (or is killed) may already
            # have moved global tool state, so recovery must re-run it from
            # the restored tree (best-effort) even then.
            marker.provisioner_ran = True
            write_marker(marker, repo_root, now)
            provisioner_failure = run_provisioner(runner, repo_root)
            if provisioner_failure is not None:
                sys.stderr.write(
                    f"warning: {provisioner_failure}\nContinuing without rolling "
                    "back: the tree and services stay consistent without the "
                    "provisioner, so the update lands if the probes pass and is "
                    "recorded as provisioning-incomplete; if they fail it rolls "
                    "back as usual.\n"
                )
            _advance(PHASE_PROVISIONED)

        # The pre-flight runs before the bundle is touched: it needs only
        # the merged tree and its refreshed environment, and a merged
        # backend that cannot boot is then rejected while the live bundle
        # is still the one that was serving, instead of after ``static/``
        # has been rewritten and must be restored from its snapshot.
        preflight_failure = preflight(
            repo_root, http, spawner, sleeper, expend, venv=fresh_venv
        )
        if preflight_failure is not None:
            raise ApplyFailed(
                f"merged backend failed to boot in a pre-flight check{preflight_failure.cause}; "
                "live service not restarted",
                detail=preflight_failure.output
                or "(the pre-flight boot wrote nothing at all)",
                detail_heading="pre-flight boot output",
            )
        # The chat is pre-flighted beside the shell, only where the merged tree runs it
        # as its own program: it is the process that imports mngr and the harness
        # plugins, so it is where a bad plugin table or a missing dependency fails.
        if has_chat_program(repo_root):
            chat_preflight_failure = preflight_chat(
                repo_root, http, spawner, sleeper, expend, venv=fresh_venv
            )
            if chat_preflight_failure is not None:
                raise ApplyFailed(
                    f"merged chat app failed to boot in a pre-flight check{chat_preflight_failure.cause}; "
                    "live service not restarted",
                    detail=chat_preflight_failure.output
                    or "(the pre-flight boot wrote nothing at all)",
                    detail_heading="chat pre-flight boot output",
                )

        if plan.frontend:
            _install_or_build_bundles(
                usable_worker_tree,
                bundles,
                repo_root,
                runner,
                expend,
                _FRONTEND_BUILD_TIMEOUT_SECONDS,
            )
            _assert_bundles_built(
                repo_root,
                expected_bundle_hashes,
                live_service_restarted=False,
                bundles=bundles,
            )
            _advance(PHASE_BUILT)

        # A registry row whose program the merged tree no longer declares would
        # survive the restart (nothing but the program itself ever rewrote it), so
        # it goes before the fresh shell reads the registry; a rolled-back program
        # registers itself again on its next start.
        for pruned in prune_registry_rows_of_removed_programs(repo_root, runner):
            sys.stderr.write(
                f"refresh: removed the registry row of '{pruned}': the merged tree declares no "
                "supervisord program for it\n"
            )
        # Every apply restarts the services agent, whatever the diff: the
        # running chat app imports mngr in-process, the shell and
        # the chat both import the workspace libraries and re-read
        # ``.mngr/settings.toml`` per request, and every other supervisord program runs whatever
        # code was on disk when it started -- so a restart is the only way
        # to make "the merged tree is live" true for all of them at once,
        # and deciding it per path is a list nobody keeps complete.
        # Recorded before the restart is attempted, so a kill anywhere past
        # this line leaves a marker that tells recovery to restart.
        if marker.venv_swap is not None:
            switch_venv(repo_root, marker.venv_swap)
        # What is running now, before the restart replaces supervisord: a resumed apply
        # keeps the list its first run took, since its own restart may have stopped them.
        if marker.programs_started_before_restart is None:
            started_before = read_started_programs(repo_root, runner)
            if started_before is None:
                sys.stderr.write(
                    "warning: supervisorctl gave no status before the restart, so a program "
                    "started by hand that does not start at boot may be left stopped; check "
                    "`supervisorctl status` once the update lands\n"
                )
            marker.programs_started_before_restart = (
                [] if started_before is None else list(started_before)
            )
            # A list an earlier boot-time rollback left is superseded by this one; a
            # rolled-back tree whose guard predates the list never reads or removes it.
            clear_programs_to_start_again(repo_root)
        marker.live_service_restarted = True
        write_marker(marker, repo_root, now)
        run_checked(
            runner,
            ["mngr", "start", "--restart", "system-services"],
            repo_root,
            "mngr start --restart",
            live_service_restarted=True,
            timeout=_RESTART_TIMEOUT_SECONDS,
        )
        _advance(PHASE_RESTARTED)
        # Every critical app the user can open restarts with the shell (all are the
        # services agent's programs), so each one's health route answering is the
        # update's health too: the chat is the process that imports mngr, and the
        # terminal is what the not-built placeholder hands over. Which apps those
        # are comes from the merged tree's manifests; where each is reached follows
        # the registry as the app re-registers. The verdict is settled state --
        # several consecutive healthy answers on unchanging supervisord pids -- and
        # the failure names what the last poll found.
        unsettled = wait_settled(
            http,
            repo_root,
            runner,
            sleeper,
            shell_url=f"{resolved_base}{HEALTH_PATH}",
            programs=sorted({SHELL_PROGRAM, *read_critical_programs(repo_root)}),
            app_names=read_critical_apps(repo_root),
            require_stable_pid=True,
        )
        if unsettled is not None:
            raise ApplyFailed(
                f"the workspace did not settle into a healthy state after restart ({unsettled})",
                live_service_restarted=True,
            )

        # Scoped to a *regression*: only a frontend that was serving before
        # this apply has to be serving after it. Ahead of the view refresh,
        # so an apply that regressed the frontend rolls back rather than
        # asking every open view to reload into it.
        unresolved_frontend_failure = describe_frontend_failure(
            http, resolved_base, sleeper
        )
        if unresolved_frontend_failure is not None:
            if is_frontend_expected:
                raise ApplyFailed(
                    "the live UI stopped serving a working frontend: "
                    f"{unresolved_frontend_failure}",
                    live_service_restarted=True,
                )
            sys.stderr.write(
                "warning: the live UI is not serving a working frontend, and was "
                "not before this apply either, so it was not rolled back for it: "
                f"{unresolved_frontend_failure}\n"
            )
        # Past the last rollback point: nothing after the probes can raise
        # ApplyFailed, so the interruption marker and the snapshots come
        # down NOW -- before the view refresh (a shell reloading into a
        # lingering marker would render the "update was interrupted"
        # banner over an apply that just succeeded) and before the
        # post-success bookkeeping (so an unattended ``recover`` can never
        # roll back an update that already went live; the ledger append
        # and env-converge are both safely re-runnable without a marker).
        sys.stderr.write(_phase_timing_line(marker))
        if provisioner_failure is not None:
            write_provision_incomplete(
                repo_root, provisioner_failure, marker.dri_agent, merge_ref, now
            )
        elif plan.provisioner:
            clear_provision_incomplete(repo_root)
        clear_marker(repo_root, landed_at=now())
        # After the marker: a kill before this leaves the old venv to the next sweep
        # rather than to a recovery that would switch back to it.
        if marker.venv_swap is not None:
            finish_venv_swap(marker.venv_swap)
        if keep_rollback_point and not name_status:
            # A merge that changed nothing landed no commit: ``rollback_to`` is
            # HEAD, and a record naming it would offer to revert whatever merge
            # HEAD already was.
            sys.stderr.write(
                "note: the merge changed no files, so there is no rollback point to keep.\n"
            )
            discard_snapshots(repo_root)
        elif keep_rollback_point:
            # Before the record: it is what lets a rollback start, and a rollback
            # restoring node_modules while `npm ci` rewrites them leaves a mixed tree.
            _reinstall_stale_npm_dependencies(repo_root, runner, expend)
            is_npm_install_caught_up = True
            # The copies stay where they are, and the record says what this apply
            # touched, so the shell can offer the previous version back until a
            # person confirms the update or the next apply replaces the point.
            touched = _touched_critical_apps(plan, name_status, repo_root)
            ride_along = _ride_along(
                pass_scope, name_status, {name for name, _ in touched}
            )
            write_last_good(
                LastGoodRecord(
                    merge_sha=git_out(runner, repo_root, ["rev-parse", "HEAD"]),
                    rollback_to=marker.rollback_to,
                    applied_at=now(),
                    driven_by=marker.dri_agent,
                    snapshots=list(marker.snapshots),
                    programs=sorted(
                        {program for _, program in touched if program is not None}
                        | set(ride_along.programs)
                    ),
                    apps=[name for name, _ in touched] + ride_along.apps,
                    needs_system_services_restart=_needs_system_services_restart(
                        plan, [path for _, path in name_status]
                    ),
                    unrestarted=ride_along.unrestarted,
                ),
                repo_root,
            )
        else:
            discard_snapshots(repo_root)
        # The emergency record only comes down on confirmed health, which
        # is more than this exit code carries: an apply over a UI that was
        # already broken lands, exits 0 naming the breakage, and leaves a
        # user who still cannot see the workspace -- exactly the state the
        # record exists to keep visible. Confirmed means probed and
        # working, whatever the baseline was: an apply that lands over a
        # broken UI and finds it working afterwards is the repair the
        # record was waiting for.
        if unresolved_frontend_failure is None:
            clear_emergency(repo_root)
        refresh_workspace_view(repo_root, runner)
        # Last: a start can take minutes, and nothing above waits on these programs. Past
        # the marker, so a kill during it cannot roll back an update that settled healthy.
        _restart_programs_the_restart_stopped(
            repo_root, runner, marker.programs_started_before_restart, sleeper
        )
    except ApplyFailed as failed:
        failure = failed
    except Exception as unexpected:
        # The last resort, and the one place a blind catch is the correct
        # answer: past this point the merge is landed and the pre-apply
        # copies are the only ones left, so an exception nobody predicted
        # must still reach the rollback below. Letting it escape is what
        # strands the workspace half-applied -- which is how a bands module
        # older than this script (an AttributeError inside `as_expendable`)
        # and a missing executable have each already got out. The traceback
        # goes in `detail` so the DRI agent can still see the bug the
        # rollback just tidied away.
        failure = ApplyFailed(
            f"the apply raised an unexpected {type(unexpected).__name__}: {unexpected}",
            live_service_restarted=marker.live_service_restarted,
            detail=traceback.format_exc(),
            detail_heading="traceback",
        )
    if failure is not None:
        sys.stderr.write(
            f"apply failed: {failure}\n{detail_block(failure)}"
            f"{_phase_timing_line(marker)}"
            f"rolling back to {marker.rollback_to[:12]} and restoring the "
            "workspace...\n"
        )
        try:
            _restore_tree(name_status, marker.rollback_to, repo_root, runner)
            _commit_rollback(
                repo_root,
                runner,
                marker.rollback_to,
                f"Apply failed and was auto-reverted: {failure.headline()}",
                rolled_back_update=marker.target_ref,
            )
            outcome = _recover_running_state(
                plan,
                repo_root,
                resolved_base,
                runner,
                http,
                sleeper,
                live_service_restarted=failure.live_service_restarted
                or marker.live_service_restarted,
                snapshots=marker.snapshots,
                is_frontend_expected=is_frontend_expected,
                provisioner_ran=marker.provisioner_ran,
                venv_swap=marker.venv_swap,
                programs_started_before_restart=marker.programs_started_before_restart,
            )
        except (subprocess.CalledProcessError, OSError) as rollback_exc:
            sys.stderr.write(f"the rollback itself failed: {rollback_exc}\n")
            outcome = _NOT_RECOVERED
        if outcome.is_recovered:
            clear_marker(repo_root)
            discard_snapshots(repo_root)
            # Same rule as the success path: only a probed, working
            # frontend takes the record down.
            if outcome.is_frontend_confirmed:
                clear_emergency(repo_root)
            _report_rolled_back(outcome.is_frontend_confirmed)
            return 2
        # The marker is cleared even on the emergency path: this is a
        # deliberate, fully-reported exit, and re-running the same failed
        # rollback from cron would not help. The snapshots are kept -- they
        # are the operator's way back, and so is the emergency record the
        # report writes in the marker's place.
        clear_marker(repo_root)
        _report_emergency(
            plan,
            repo_root,
            f"apply of {merge_ref} failed and its rollback could not restore "
            f"health: {failure.headline()}",
            marker.dri_agent,
            now,
        )
        return 3

    # Only an update that re-synced the venv can have moved mngr.
    if plan.resyncs_venv and is_agent_upgrade_on(repo_root):
        # A rollback-last of the point just kept would move mngr and the agents' files under the pass.
        try:
            with (
                _holding_rollback_point_lock(repo_root)
                if keep_rollback_point
                else nullcontext()
            ):
                upgrade_stopped_agents(runner, repo_root)
        except RollbackPointBusyError:
            sys.stderr.write(
                "warning: a rollback or confirm of the rollback point just kept is running, so the "
                "stopped agents were not upgraded.\n"
            )

    # CLEANUP: remove this block with tool_env.remove_app_tool_installs.
    # Only once the merged tree is live and healthy, and before env-converge re-captures
    # its uv tool record, which would otherwise keep listing the removed tools. Never
    # fatal: the update has landed.
    try:
        for removed in tool_env.remove_app_tool_installs(
            sweep_homes, repo_root / APPS_DIR
        ):
            sys.stderr.write(
                f"refresh: removed {removed}, an app tool the workspace venv replaces\n"
            )
    except OSError as exc:
        sys.stderr.write(
            f"warning: could not remove the per-app tool installs older builds made ({exc}); "
            "the update is applied, and every app runs from the workspace venv regardless.\n"
        )

    # Post-success bookkeeping (update-self mode only).
    if target_ref is not None:
        # The fast-forward lands the worker branch's tip, so the sha is
        # re-derivable on any re-run -- which is what keeps the ledger append a
        # no-op after an interruption.
        try:
            merge_sha = git_out(runner, repo_root, ["rev-parse", merge_ref])
            write_version_history_entry(
                repo_root,
                runner,
                target_ref,
                merge_sha,
                today or datetime.date.today().isoformat(),
            )
        except (LedgerCommitError, subprocess.CalledProcessError, OSError) as exc:
            sys.stderr.write(
                f"warning: the update landed but the version-history entry could not "
                f"be recorded ({exc}); record it manually per the update-self skill.\n"
            )
        # The one moment package versions are allowed to move. Post-success
        # only, so a failed apply never moved apt state; a failure here is
        # reported but does not un-apply the update.
        _wait_for_boot_converge(runner, repo_root, sleeper, now)
        try:
            converge = runner.run(
                list(_ENV_CONVERGE_UPGRADE_ARGV),
                cwd=str(repo_root),
                capture_output=True,
                text=True,
                check=False,
                timeout=_ENV_CONVERGE_TIMEOUT_SECONDS,
            )
        except (subprocess.TimeoutExpired, OSError) as exc:
            converge = subprocess.CompletedProcess(
                list(_ENV_CONVERGE_UPGRADE_ARGV),
                returncode=124,
                stdout="",
                stderr=(
                    f"did not finish within {_ENV_CONVERGE_TIMEOUT_SECONDS:g}s"
                    if isinstance(exc, subprocess.TimeoutExpired)
                    else f"could not be run ({exc})"
                ),
            )
        if getattr(converge, "returncode", 0) != 0:
            stderr = (getattr(converge, "stderr", "") or "").strip()
            sys.stderr.write(
                f"warning: `uv run --no-sync env-converge upgrade` failed (exit "
                f"{converge.returncode}): {stderr}\nThe update is applied; re-run it "
                "once the cause is fixed so the pinned apt snapshot advances.\n"
            )
        elif getattr(converge, "stdout", ""):
            sys.stdout.write(converge.stdout)

    # After the bookkeeping: it is optional and can run for minutes, so an apply cut
    # off during it has still recorded the update.
    if not is_npm_install_caught_up:
        _reinstall_stale_npm_dependencies(repo_root, runner, expend)

    if provisioner_failure is not None:
        sys.stderr.write(
            f"applied with incomplete provisioning: {provisioner_failure}\nThe update "
            "is landed and the live workspace is healthy, but the pinned global "
            f"toolchain did not catch up with the tree. Re-run `bash {PROVISIONER_SCRIPT}` "
            "once the cause is fixed; the gap is recorded at "
            f"{provision_incomplete_path(repo_root)} until a provisioner run succeeds.\n"
        )
    if unresolved_frontend_failure is not None:
        sys.stderr.write(
            "applied: the update landed and the backend is healthy, but the live UI is "
            "still not serving a working frontend: "
            f"{unresolved_frontend_failure}. That was already true before this apply, "
            "so it was not rolled back for it -- report it and diagnose it separately.\n"
        )
        return 0
    sys.stderr.write(
        "applied: the update is landed and the live workspace is confirmed healthy.\n"
    )
    return 0


def _touched_critical_apps(
    plan: ApplyPlan,
    name_status: Sequence[tuple[str, str]],
    repo_root: Path,
) -> list[tuple[str, str | None]]:
    """The critical apps included in this apply's rollback: ``(name, program)``.

    Read off the merged tree's manifests: an app is touched when a changed path is
    under its directory, when the bundle it owns was rebuilt, when the apply re-synced
    the workspace venv every app runs from (a backend manifest or app pyproject
    change), or, for the shell, when anything the shell's process runs changed. A
    frontend apply replaces every bundle, so include each critical owner even if that
    app's source was unchanged. An extra restart is acceptable; rollback targeting
    does not need to compare installed and kept source stamps. An app the merge added
    has no program once a rollback removes it, so it is named with ``None`` for its
    program: nothing to restart or wait on.
    """
    paths = [path for _, path in name_status]
    added_paths = {path for status, path in name_status if status.startswith("A")}
    apps_dir = repo_root / APPS_DIR
    if not apps_dir.is_dir():
        return []
    # Every package the build emits from, the ones whose bundle cannot be located included
    # (an unreadable npm root stands for all of them).
    rebuilt_frontend_dirs = (
        [
            *(bundle.frontend_dir for bundle in plan.frontend_layout.bundles),
            *plan.frontend_layout.unlocated,
        ]
        if plan.frontend
        else []
    )
    touched: list[tuple[str, str | None]] = []
    for directory in sorted(apps_dir.iterdir()):
        manifest_path = directory / MANIFEST_FILENAME
        if not manifest_path.is_file():
            continue
        try:
            manifest = tomllib.loads(manifest_path.read_text())
        except (OSError, tomllib.TOMLDecodeError):
            continue
        name = manifest.get("name")
        if (
            not isinstance(name, str)
            or not name
            or manifest.get("critical") is not True
        ):
            continue
        app_directory = f"{APPS_DIR}/{directory.name}"
        is_touched = (
            any(path.startswith(f"{app_directory}/") for path in paths)
            or any(
                frontend_dir.startswith(f"{app_directory}/")
                or app_directory.startswith(f"{frontend_dir}/")
                for frontend_dir in rebuilt_frontend_dirs
            )
            or plan.resyncs_venv
            or (name == SHELL_PROGRAM and plan.backend)
        )
        if not is_touched:
            continue
        if f"{app_directory}/{MANIFEST_FILENAME}" in added_paths:
            touched.append((name, None))
            continue
        program = manifest.get("program")
        touched.append(
            (name, program if isinstance(program, str) and program else name)
        )
    return touched


class PassCreation(NamedTuple):
    """One creation of the harden pass an apply lands, as ``app-manifest pass-scope`` wrote it."""

    type: str
    name: str
    primary: str
    programs: tuple[str, ...]


_PROGRAM_SECTION_PREFIX = "program:"
# The file whose addition marks a creation the merge brought in, by type.
_ADDED_MARKER_BY_TYPE = {"app": MANIFEST_FILENAME, "service": "pyproject.toml"}


def read_pass_scope(path: Path) -> list[PassCreation]:
    """The creations in a pass scope file, each with the supervisord programs its
    footprint's wiring names. Raises ``ValueError`` on a file that is not one."""
    try:
        raw = json.loads(path.read_text())
        return [
            PassCreation(
                type=str(entry["creation"]["type"]),
                name=str(entry["creation"]["name"]),
                primary=str(entry["primary"][0]),
                programs=tuple(
                    section.removeprefix(_PROGRAM_SECTION_PREFIX)
                    for wiring in entry["wiring"]
                    for section in wiring["sections"]
                    if section.startswith(_PROGRAM_SECTION_PREFIX)
                ),
            )
            for entry in raw["creations"]
        ]
    except (OSError, json.JSONDecodeError, KeyError, IndexError, TypeError) as exc:
        raise ValueError(f"{path} is not a pass scope file ({exc})") from exc


class RideAlong(NamedTuple):
    """What the rollback takes back for the pass's creations that are not critical apps."""

    apps: list[str]
    programs: list[str]
    unrestarted: list[str]


def _ride_along(
    creations: Sequence[PassCreation],
    name_status: Sequence[tuple[str, str]],
    critical_apps: Collection[str],
) -> RideAlong:
    """The ordinary apps and services of the pass: the apps the notice names, the programs
    a rollback restarts, and the creations it has no program to restart for.

    The pass scope's wiring is the one account of what runs each creation, so the
    programs come from it. A creation the merge added is removed by the rollback, so it
    has nothing to restart; an ordinary one with no wiring (a service a routine runs,
    say) is left for the agent to restart, and the notice names it.
    """
    added_paths = {path for status, path in name_status if status.startswith("A")}
    apps: list[str] = []
    programs: list[str] = []
    unrestarted: list[str] = []
    for creation in creations:
        if creation.type not in _ADDED_MARKER_BY_TYPE or creation.name in critical_apps:
            continue
        if creation.type == "app":
            apps.append(creation.name)
        is_added = (
            f"{creation.primary.rstrip('/')}/{_ADDED_MARKER_BY_TYPE[creation.type]}"
            in added_paths
        )
        if is_added:
            continue
        if creation.programs:
            programs.extend(creation.programs)
        else:
            unrestarted.append(creation.name)
    return RideAlong(apps=apps, programs=programs, unrestarted=unrestarted)


# The trees a rollback cannot undo by restarting programs: the bootstrap and the
# services agent's own setup run before supervisord, so restoring them takes the
# services agent restarting.
_SERVICES_SETUP_PREFIXES = ("system/scripts/bootstrap", "system/libs/bootstrap/")


def _needs_system_services_restart(plan: ApplyPlan, paths: Sequence[str]) -> bool:
    if plan.provisioner:
        return True
    for path in paths:
        if classify_path(path).reveal_class == CLASS_DOCKERFILE:
            return True
        if any(path.startswith(prefix) for prefix in _SERVICES_SETUP_PREFIXES):
            return True
    return False


class RollbackPointBusyError(Exception):
    """Another rollback-last or confirm-last holds the rollback point's lock."""


@contextmanager
def _holding_rollback_point_lock(repo_root: Path) -> Generator[None, None, None]:
    """Hold the rollback point's lock for the body, or raise ``RollbackPointBusyError`` at once."""
    lock_path = rollback_lock_path(repo_root)
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with open(lock_path, "w") as lock_file:
        try:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RollbackPointBusyError(str(lock_path)) from exc
        yield


# What the notice reads while a rollback runs, step by step.
_ROLLBACK_PROGRESS_REVERTING = "Reverting the update"
_ROLLBACK_PROGRESS_RESTORING = "Restoring the previous version"
_ROLLBACK_PROGRESS_UPGRADING_AGENTS = "Bringing your chats up to date"
_ROLLBACK_PROGRESS_RESTARTING = "Restarting"
_ROLLBACK_PROGRESS_CHECKING = "Checking that everything came back"
SERVICES_RESTART_COMMAND = "mngr start --restart system-services"
# What the notice says of a rollback that restored the files of an update that changed
# how the workspace starts, which a restart of the workspace's system services finishes.
# The command stays out of it: the shell's notice shows it behind "See details" and hands
# it to the agent it asks to finish.
SERVICES_RESTART_OUTCOME = (
    "The previous version is restored. To finish, the workspace needs to restart."
)


def _record_rollback_progress(
    record: LastGoodRecord, repo_root: Path, progress: str
) -> None:
    record.progress = progress
    write_last_good(record, repo_root)


def _settle_rollback_record(
    record: LastGoodRecord, repo_root: Path, outcome: str
) -> None:
    """Write the outcome the notice shows and stop it reading as a rollback in flight.

    A record with ``progress`` set and no ``outcome`` is what the shell refuses both
    verbs on, so every way out of a rollback has to come through here -- including the
    ones nobody predicted -- or the notice sits on the user's desktop with no way to close
    it.
    """
    record.progress = None
    record.outcome = outcome
    write_last_good(record, repo_root)


def _finish_rollback(record: LastGoodRecord, repo_root: Path, outcome: str) -> None:
    """Settle the record and drop the copies; the record stays until a person closes it."""
    _settle_rollback_record(record, repo_root, outcome)
    discard_snapshots(repo_root)


def rollback_last(
    repo_root: Path,
    *,
    runner: Runner,
    http: HttpClient,
    sleeper: Callable[[float], None] = time.sleep,
    base_url: str | None = None,
    now: Callable[[], float] = time.time,
    is_pid_live: Callable[[int], bool] = default_is_pid_a_live_apply,
) -> int:
    """Take the kept rollback point back: the apply's own forward revert plus snapshot restore,
    restarting only the touched programs. Returns 0 rolled back / 1 refused / 3 emergency.

    The outcome is written into the record (the notice shows it) rather than sent to
    the agent that drove the apply; the record stays until a person closes it.

    Held under an exclusive lock for its whole run. The shell serializes its own
    launches and holds each until the script has written its first progress, but
    a second rollback-last (run by hand, or launched beside a hand-run one) or a
    confirm-last can still land while this one runs; it must refuse without
    touching the record or the copies, or it would settle the record over the
    one this run is writing -- and, once this run has committed its revert,
    revert that again.
    """
    try:
        with _holding_rollback_point_lock(repo_root):
            return _rollback_last_locked(
                repo_root,
                runner=runner,
                http=http,
                sleeper=sleeper,
                base_url=base_url,
                now=now,
                is_pid_live=is_pid_live,
            )
    except RollbackPointBusyError:
        sys.stderr.write(
            "error: another rollback or confirm of this point is already running.\n"
        )
        return 1


def _rollback_last_locked(
    repo_root: Path,
    *,
    runner: Runner,
    http: HttpClient,
    sleeper: Callable[[float], None],
    base_url: str | None,
    now: Callable[[], float],
    is_pid_live: Callable[[int], bool],
) -> int:
    record = read_last_good(repo_root)
    if record is None:
        sys.stderr.write("error: no kept rollback point; nothing to roll back to.\n")
        return 1
    if record.outcome is not None:
        sys.stderr.write(
            f"error: this rollback point is already settled: {record.outcome}\n"
        )
        return 1
    if record.progress is not None:
        # No rollback holds the lock, so one stopped without settling the record.
        # Its revert may already be committed; another run would revert that
        # again (or conflict on it) and settle the record an agent needs to
        # finish the job by hand from the kept copies.
        sys.stderr.write(
            f"error: an earlier rollback of this point stopped partway ({record.progress}); "
            "finish it by hand from the kept copies, then close the notice with confirm-last.\n"
        )
        return 1
    marker = read_marker(repo_root)
    if marker is not None and is_pid_live(marker.pid):
        sys.stderr.write(
            f"error: an apply is running (pid {marker.pid}); a rollback cannot interleave with it.\n"
        )
        return 1
    assert_clean_tree(repo_root, runner)
    resolved_base = (
        base_url or os.environ.get(ENV_WORKSPACE_URL, DEFAULT_WORKSPACE_URL)
    ).rstrip("/")

    _record_rollback_progress(record, repo_root, _ROLLBACK_PROGRESS_REVERTING)
    try:
        return _run_rollback(
            record,
            repo_root,
            runner=runner,
            http=http,
            sleeper=sleeper,
            resolved_base=resolved_base,
            now=now,
        )
    except BaseException as exc:
        # From the progress write above until an outcome is written, the notice reads
        # as a rollback in flight and refuses every verb, so an exception that simply
        # ended this (detached) script would leave it that way on the user's desktop
        # forever. Settle it with what happened, keep the copies -- the tree may be
        # half-restored and they are what an agent finishes by hand from -- and let the
        # traceback out to the log the launcher captured.
        _settle_rollback_record(
            record,
            repo_root,
            f"The rollback stopped partway through ({type(exc).__name__}: {exc}). The "
            "previous version's copies are still kept. Ask your agent to look at it.",
        )
        raise


def _run_rollback(
    record: LastGoodRecord,
    repo_root: Path,
    *,
    runner: Runner,
    http: HttpClient,
    sleeper: Callable[[float], None],
    resolved_base: str,
    now: Callable[[], float],
) -> int:
    """Revert the merge forward, restore the copies, restart the touched programs, and
    confirm health. Every ``return`` here has already settled the record."""
    # Read before the revert, while the tree that built the update's bundles is on disk.
    forward_layout = read_frontend_layout(repo_root)
    reverted = runner.run(
        ["git", "revert", "-m", "1", "--no-commit", record.merge_sha],
        cwd=str(repo_root),
        capture_output=True,
        text=True,
        check=False,
    )
    if getattr(reverted, "returncode", 0) != 0:
        runner.run(
            ["git", "revert", "--abort"],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            check=False,
        )
        stderr = (getattr(reverted, "stderr", "") or "").strip()
        # The copies stay, as after every other failed rollback: the agent that
        # finishes the revert by hand restores the previous version from them.
        _settle_rollback_record(
            record,
            repo_root,
            f"The update could not be reverted, so nothing was changed: {stderr or 'git revert failed'}. "
            "The previous version's copies are still kept. Ask your agent to look at it.",
        )
        return 1
    _commit_rollback(
        repo_root,
        runner,
        record.rollback_to,
        f"Rolled back on the user's request from the update notice (reverting {record.merge_sha[:12]})",
        rolled_back_update=None,
    )

    _record_rollback_progress(record, repo_root, _ROLLBACK_PROGRESS_RESTORING)
    failed = restore_snapshots(record.snapshots)
    try:
        _remove_outputs_the_restored_tree_does_not_produce(
            repo_root,
            forward_layout,
            _restored_frontend_layout(repo_root, forward_layout),
        )
    except OSError as exc:
        failed.append(
            f"files the update left that the previous version does not use ({exc})"
        )
    changed = git_out(
        runner, repo_root, ["diff", "--name-only", record.rollback_to, record.merge_sha]
    ).splitlines()
    # The venv is never copied aside (the apply swapped a fresh one in and deleted the
    # old), so an update that re-synced it is undone by syncing the restored tree.
    resyncs_venv = plan_apply(
        changed,
        read_provisioner_inputs(repo_root),
        user_packages.user_packages(repo_root),
        forward_layout,
    ).resyncs_venv
    if resyncs_venv:
        try:
            sync_workspace_venv(repo_root, runner, keep_protected)
        except (ApplyFailed, OSError, RuntimeError) as exc:
            failed.append(f"the workspace's Python environment ({exc})")
    if failed:
        reason = (
            f"The source was reverted, but recovery could not restore: {', '.join(sorted(failed))}. "
            "The previous version's copies are still kept. Ask your agent to repair "
            "the incomplete restoration before restarting the workspace."
        )
        write_emergency(repo_root, reason, record.driven_by, now)
        _settle_rollback_record(record, repo_root, reason)
        sys.stderr.write(f"rollback incomplete: {reason}\n")
        return 3
    if resyncs_venv and is_agent_upgrade_on(repo_root):
        _record_rollback_progress(
            record, repo_root, _ROLLBACK_PROGRESS_UPGRADING_AGENTS
        )
        upgrade_stopped_agents(runner, repo_root)
    if any(
        path == SUPERVISORD_CONF or path.startswith(SUPERVISORD_DROPIN_DIR)
        for path in changed
    ):
        for argv in (["supervisorctl", "reread"], ["supervisorctl", "update"]):
            runner.run(
                argv, cwd=str(repo_root), capture_output=True, text=True, check=False
            )

    unrestarted_note = (
        f" {', '.join(record.unrestarted)} did not restart with it; ask your agent "
        "to restart them."
        if record.unrestarted
        else ""
    )
    if record.needs_system_services_restart:
        _finish_rollback(
            record,
            repo_root,
            f"{SERVICES_RESTART_OUTCOME}{unrestarted_note}",
        )
        sys.stderr.write(
            "rolled back: the files are restored; the workspace's system services must be restarted "
            "to finish "
            f"(`{SERVICES_RESTART_COMMAND}`).{unrestarted_note}\n"
        )
        return 0

    programs = list(record.programs)
    if programs:
        # An update that touched no program's code or bundle (a supervisord drop-in
        # alone, say) has nothing to restart; supervisorctl refuses a bare restart.
        _record_rollback_progress(
            record, repo_root, f"{_ROLLBACK_PROGRESS_RESTARTING} {', '.join(programs)}"
        )
        restarted = runner.run(
            ["supervisorctl", "restart", *programs],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            check=False,
        )
        if getattr(restarted, "returncode", 0) != 0:
            stderr = (
                getattr(restarted, "stderr", "")
                or getattr(restarted, "stdout", "")
                or ""
            ).strip()
            sys.stderr.write(f"warning: supervisorctl restart reported: {stderr}\n")
    _record_rollback_progress(record, repo_root, _ROLLBACK_PROGRESS_CHECKING)
    # Only the critical programs gate the verdict, as they gate the apply's: an ordinary
    # app or service that does not come back is the agent's to fix, not an emergency.
    critical_programs = {SHELL_PROGRAM, *read_critical_programs(repo_root)}
    waited_programs = [program for program in programs if program in critical_programs]
    app_names = [name for name in read_critical_apps(repo_root) if name in record.apps]
    unsettled = wait_settled(
        http,
        repo_root,
        runner,
        sleeper,
        shell_url=f"{resolved_base}{HEALTH_PATH}",
        programs=sorted({SHELL_PROGRAM, *waited_programs}),
        app_names=app_names,
        require_stable_pid=bool(waited_programs),
    )
    if unsettled is None:
        unsettled = _describe_restored_frontend_failure(
            http, repo_root, resolved_base, sleeper, waited_programs, app_names
        )
    if unsettled is not None:
        write_emergency(
            repo_root,
            f"a rollback from the update notice restored the previous version but the "
            f"workspace did not settle healthy: {unsettled}",
            record.driven_by,
            now,
        )
        # The copies stay: they are what an agent finishes the recovery from, and
        # the emergency record names where they are.
        _settle_rollback_record(
            record,
            repo_root,
            f"The previous version is restored, but the workspace did not come back healthy: "
            f"{unsettled}. The previous version's copies are still kept. Ask your agent to "
            "look at it.",
        )
        sys.stderr.write(f"rollback did not restore health: {unsettled}\n")
        return 3
    refresh_workspace_view(repo_root, runner)
    _finish_rollback(
        record, repo_root, f"Rolled back to the previous version.{unrestarted_note}"
    )
    sys.stderr.write(
        f"rolled back: the previous version is restored and healthy.{unrestarted_note}\n"
    )
    return 0


def _describe_restored_frontend_failure(
    http: HttpClient,
    repo_root: Path,
    resolved_base: str,
    sleeper: Callable[[float], None],
    programs: Sequence[str],
    app_names: Sequence[str],
) -> str | None:
    """Why a restored app serves no page, or ``None`` when every restored one does.

    The settled verdict asks the shell's health and each app's health route, both
    of which answer over a missing bundle: a restored copy that did not restore the
    page (the copy emptied, say) would otherwise read as a rollback that worked,
    and the copies would be discarded on that word.
    """
    if SHELL_PROGRAM in programs:
        shell_failure = describe_frontend_failure(http, resolved_base, sleeper)
        if shell_failure is not None:
            return shell_failure
    for app_name in app_names:
        app_failure = describe_app_frontend_failure(http, repo_root, app_name)
        if app_failure is not None:
            return app_failure
    return None


def confirm_last(repo_root: Path) -> int:
    """Close the notice: drop the record, and the kept copies with it while no rollback
    has run on the point. Idempotent.

    A record a rollback has touched loses only the record. A rollback that worked
    discarded its copies itself; one that failed kept them on purpose, and its outcome
    tells the user so and to ask an agent, with ``emergency.json`` naming where they
    are -- the Close that dismisses that outcome must not take them away. The next
    apply discards whatever is left.

    Refused (1) while a rollback holds the rollback point's lock: it restores from the
    copies this would discard.
    """
    try:
        with _holding_rollback_point_lock(repo_root):
            record = read_last_good(repo_root)
            if record is None:
                sys.stderr.write("no kept rollback point; nothing to confirm.\n")
                return 0
            is_untouched = record.progress is None and record.outcome is None
            clear_last_good(repo_root)
            if is_untouched:
                discard_snapshots(repo_root)
    except RollbackPointBusyError:
        sys.stderr.write(
            "error: a rollback of this point is running; confirm once it has settled.\n"
        )
        return 1
    if is_untouched:
        sys.stderr.write("confirmed: the kept rollback point is discarded.\n")
    else:
        sys.stderr.write(
            "closed: the rollback's outcome is dismissed; its copies are as it left them.\n"
        )
    return 0


def recover(
    repo_root: Path,
    *,
    if_stale: bool,
    grace_seconds: float,
    no_restart: bool,
    runner: Runner,
    http: HttpClient,
    sleeper: Callable[[float], None] = time.sleep,
    base_url: str | None = None,
    now: Callable[[], float] = time.time,
    is_pid_live: Callable[[int], bool] = default_is_pid_a_live_apply,
) -> int:
    """Roll back an interrupted apply from its marker.

    ``--if-stale`` is the unattended guard (boot and cron): act only when a
    marker exists, its recorded process is dead, and it has gone ``grace``
    without an update -- and stay silent in every normal state, because the
    cron runs forever. With no marker it still starts what a boot-time
    rollback left (below). Bare ``recover`` is the explicit agent-driven
    rollback.

    ``--no-restart`` is the boot path: nothing is running yet, so disk state is
    the whole job (bootstrap starts the services fresh from the restored tree)
    and the health probes would only time out against a server that has not
    booted. It leaves the programs the marker found running for a later pass
    without ``--no-restart`` that finds no marker, which starts any of them
    left stopped once supervisord answers and then drops the list. The marker
    survives a failed *tree restore* (exit 1) so the next pass retries it; a
    rollback that restored the tree but could not put the pre-apply state back
    (boot path) or confirm a healthy workspace (live path) clears the marker
    and records the emergency (exit 3), like the apply's own emergency path --
    re-running the same failed rollback from cron would not help, and the
    record is what makes the state visible once the marker is gone.
    """
    resolved_base = (
        base_url or os.environ.get(ENV_WORKSPACE_URL, DEFAULT_WORKSPACE_URL)
    ).rstrip("/")
    marker = read_marker(repo_root)
    if marker is None:
        if not no_restart:
            _start_again_what_a_boot_rollback_left(repo_root, runner, sleeper)
        if not if_stale:
            sys.stderr.write("no interrupted apply to recover (no marker found).\n")
        return 0
    if is_pid_live(marker.pid):
        if if_stale:
            return 0
        sys.stderr.write(
            f"error: the apply (pid {marker.pid}) is still running; refusing to roll "
            "back underneath it.\n"
        )
        return 1
    if if_stale and (now() - marker.updated_at) < grace_seconds:
        # Freshly dead: give the DRI agent its window to simply re-run the
        # idempotent apply before the unattended path rolls it back.
        return 0

    sys.stderr.write(
        f"recovering an interrupted apply of {marker.merge_ref} (last completed "
        f"phase: {marker.phase}, DRI agent: '{marker.dri_agent}'); rolling back to "
        f"{marker.rollback_to[:12]}...\n"
    )
    # This process now owns the marker: a DRI agent re-running the apply
    # meanwhile would otherwise see the dead apply's pid, adopt the marker, and
    # merge concurrently with this rollback. With a live pid recorded it
    # refuses instead, like it does for a running apply.
    marker.pid = os.getpid()
    write_marker(marker, repo_root, now)
    name_status = diff_name_status(repo_root, marker.rollback_to, runner)
    # Read before the tree restore, like the rest of the plan: the bundles to remove are
    # the ones the interrupted apply's tree builds.
    plan = plan_apply(
        [path for _, path in name_status],
        read_provisioner_inputs(repo_root),
        user_packages.user_packages(repo_root),
        read_frontend_layout(repo_root),
    )
    try:
        # Before anything commits: an apply killed inside its merge left the
        # merge staged, and committing on top of that would land it instead of
        # rolling it back.
        abort_in_progress_merge(repo_root, runner)
        _restore_tree(name_status, marker.rollback_to, repo_root, runner)
        _commit_rollback(
            repo_root,
            runner,
            marker.rollback_to,
            f"Interrupted apply of {marker.merge_ref} (last completed phase: "
            f"{marker.phase}) rolled back by recover",
            rolled_back_update=marker.target_ref,
        )
    except (subprocess.CalledProcessError, OSError) as exc:
        # The marker is kept: the tree is still mid-motion and a later recover
        # (or the DRI agent) must be able to try again.
        sys.stderr.write(f"recover: restoring the tree failed: {exc}\n")
        return 1

    if no_restart:
        failed = restore_snapshots(marker.snapshots)
        # A venv that cannot be switched back is re-synced by the boot that follows.
        if marker.venv_swap is not None:
            undo_venv_swap(repo_root, marker.venv_swap)
        _remove_outputs_the_restored_tree_does_not_produce(
            repo_root,
            plan.frontend_layout,
            _restored_frontend_layout(repo_root, plan.frontend_layout),
        )
        if marker.provisioner_ran:
            provisioner_failure = run_provisioner(runner, repo_root)
            if provisioner_failure is not None:
                sys.stderr.write(
                    "recover: re-running the provisioner from the restored tree failed "
                    f"({provisioner_failure}); the globally pinned tools may be left "
                    "ahead of the tree.\n"
                )
        _leave_programs_to_start_again(
            repo_root, marker.programs_started_before_restart
        )
        clear_marker(repo_root)
        if failed:
            # The copies stay, for the same reason the emergency path keeps
            # them: a restore that failed for anything other than a missing
            # copy (a full disk, a permission fault) leaves the copy sitting
            # right there, and putting it back by hand is the way out. Deleting
            # them here would destroy the only remaining route.
            reason = (
                f"could not restore: {', '.join(sorted(failed))}. The tree is "
                "rolled back but the pre-apply state is NOT -- the copies are kept at "
                f"{snapshots_root(repo_root)}, so copying one back by hand is the "
                "quickest repair; whatever has no copy left has to be rebuilt. "
                "Services will boot against that mismatch."
            )
            sys.stderr.write(f"recover: {reason}\n")
            # Nothing is running to probe, so this is the boot path's emergency:
            # the marker is gone, the services are about to boot over a
            # non-restored venv or bundle, and without the record nothing
            # would show it.
            write_emergency(
                repo_root,
                f"an interrupted apply of {marker.merge_ref} was rolled back at boot, "
                f"but {reason}",
                marker.dri_agent,
                now,
            )
            return 3
        discard_snapshots(repo_root)
        sys.stderr.write(
            "recovered: the tree and pre-apply state are rolled back; services will "
            "boot fresh from the restored state.\n"
        )
        return 0

    outcome = _recover_running_state(
        plan,
        repo_root,
        resolved_base,
        runner,
        http,
        sleeper,
        live_service_restarted=marker.live_service_restarted,
        snapshots=marker.snapshots,
        is_frontend_expected=bool(marker.frontend_expected),
        provisioner_ran=marker.provisioner_ran,
        venv_swap=marker.venv_swap,
        programs_started_before_restart=marker.programs_started_before_restart,
    )
    if outcome.is_recovered:
        clear_marker(repo_root)
        discard_snapshots(repo_root)
        # Same rule again, and it decides both what this clears and what it
        # may claim: only a probed, working frontend is confirmed health. A
        # rollback that could not be held to that standard -- no working UI
        # when the apply began, or an apply killed before it measured its
        # baseline (the marker predates the merge, the baseline probe follows
        # it) -- and finds the UI still down has confirmed the backend and
        # nothing else, and this line, often the only account of an
        # unattended recovery, must not sign off on more.
        if outcome.is_frontend_confirmed:
            clear_emergency(repo_root)
            confirmation = "the live workspace is confirmed healthy"
        else:
            unheld = (
                "the live UI was not serving a working frontend when that apply began "
                "either"
                if marker.frontend_expected is False
                else "that apply was killed before it recorded whether the live UI was "
                "serving a working frontend"
            )
            confirmation = (
                f"the backend is healthy, but {unheld}, so this rollback was not held "
                "to that standard and cannot confirm it"
            )
        sys.stderr.write(
            f"recovered: the interrupted apply is rolled back and {confirmation}. The "
            "worker branch and its report are kept, so a diagnosed retry is a quick "
            "re-land.\n"
        )
        return 0
    clear_marker(repo_root)
    _report_emergency(
        plan,
        repo_root,
        f"an interrupted apply of {marker.merge_ref} (last completed phase: "
        f"{marker.phase}) was rolled back, but the live workspace could not be "
        "confirmed healthy",
        marker.dri_agent,
        now,
    )
    return 3
