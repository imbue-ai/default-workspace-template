"""Deterministic helpers for the safe, background-worker-driven update-self flow.

The update-self orchestration is mostly agent judgement (triage conflicts,
judge whether the user's creations survived, work the report's impact
analysis). This script owns the parts that are *deterministic* and therefore
belong in tested code rather than agent prose:

``resolve-target``
    Resolve the ref to update to. Default is the release the workspace's release
    channel is on -- the ``minds-v*`` tag it names, and only that one; an explicit
    override may name a specific tag, an upstream branch (qualified to
    ``upstream/<branch>``), or any other ref, and is reported back as exceeding
    the ceiling when it cannot be proven to sit at or below it.

    The ceiling is the newest release the workspace may take. The workspace reads
    it itself: its update dispatcher asks the release feed for its channel's
    version at most once an hour, and this command reads what it last read, so no
    Imbue Studio app has to be running. A pass the workspace or Imbue Studio
    started names the ceiling in its first message instead (``--ceiling``). When
    there is none, or it names a release the upstream does not carry, the command
    **fails** rather than choosing some other release: which way out is right is
    the skill's call. Releases above the ceiling are treated as absent: only an
    ``--override`` naming one puts it in the output.

    A default target the workspace is **already on** is a refusal too: the command
    asks git whether the chosen ref is already an ancestor of ``HEAD``, rather
    than spending a worker and a validation run on a merge that changes nothing. A workspace *behind* the ceiling still updates to it.

``classify-merge``
    Split the files upstream changed into the reconciled **merged** set (local
    also diverged there -- validate) vs the clean **pulled-in** set (local left
    it untouched, so the merge just took upstream -- trust as upstream-tested),
    and map each file onto its change class and its test project. This drives
    both validation depth (merged set) and what ``apply`` must do to make the
    live workspace consistent with the merge. ``has_merge_work``
    is the mechanical half of the review-gate rule: true whenever the merged
    set is non-empty (any merge work at all happened). A false value is
    necessary but not sufficient to skip the gates -- the worker's impact
    analysis must also find no user-created code affected, and the worker must
    have authored no in-branch edits of its own (which this diff cannot see at
    all); the worker reference owns that half. ``local_only`` lists the files
    only the workspace changed, and ``has_local_footprint`` says whether any
    local content (merged or local-only) is outside the docs class -- the
    mechanical answer to "does this workspace have code of its own that the
    update could break", which scopes the worker's impact analysis and its
    validation.

``agent-restart-verdict``
    Whether the update changes what a running agent's harness loaded when it started (a
    harness version pin, Antigravity's in its installer included, or a harness extension
    tree), so the lead must restart the agents after the apply, and which changes say so.
    The worker's §4d rule reads it.

``footprint-ranges``
    Name the two commit ranges the worker reads each app's footprint over:
    what the workspace itself changed, and what the update changes in the tree
    the live workspace runs. Anchored on this pass's merge commit, so a fix
    committed on top of it leaves them unchanged, and shifted past the
    rollback reverts of a pass after rolled-back updates (whether the target
    moved or not).

``changelog-entries``
    List the target's root CHANGELOG.md section for each release newer than the base's
    -- the raw input for the worker's "what's new" report. ``--out`` writes their text
    to one file.

``retired-names``
    List the names the tree itself declares that the target no longer has: the
    ``[project.scripts]`` commands of every ``pyproject.toml`` and the skill
    directories under ``.agents/skills/``, each renamed skill with its new name.
    The worker's impact analysis searches the user's creations for each.

``pending-rollbacks``
    List the rollbacks of earlier updates that nothing has undone yet, newest
    first -- the commits the worker reverts before it merges, since until then git
    counts the content they removed as merged. ``apply`` refuses a merge ref that
    still carries one, by the same rule.

``restart-agents``
    After a successful apply, restart every chat that has ended its turn (not the pass's own,
    not its worker, not one the pass's resume started after the update landed, not a room),
    through the chat app; with ``--only-out-of-date``, only those whose agent's mngr-written
    files the update's mngr would rewrite (``mngr upgrade --dry-run``). Unless the update's
    agent upgrade is off, each restart upgrades those files while the agent is down. Report as
    JSON which were restarted, which were left running because they were busy (``busy_with``
    says with what), which failed, which were restarted on the files they had
    (``not_updated``), and whether the pass's own chat is out of date.

``restart-self``
    Detach a helper that restarts the pass's own chat once its last turn ends, upgrading its
    agent's files as ``restart-agents`` does, then sends it a note (a
    ``<background-task-report>``, one line to the user) asking it to confirm the restart, or,
    when the restart does not happen, a note saying so. The helper drops ``MNGR_AGENT_ID`` so
    the restart's stop does not kill it.

``bootstrap-skill``
    Stage the copy of the update-self skill (SKILL.md, references, scripts) that
    the rest of the pass runs, at a single fixed path, and report whether it
    differs from the local copy. Normally that staged copy is the target ref's
    *own* copy (extracted from the already-fetched object); when the ref predates
    the skill it is the local copy instead. A ref that names no commit is refused
    with nothing staged. Otherwise the fixed path is left
    populated with a runnable flow, so the lead and worker can dispatch against it
    by literal path without carrying any value across shell invocations. This is
    what lets the flow, after resolving the target, hand off to the update-self
    process *as it exists at the version being updated to* -- so fixes to the
    update flow itself are applied live rather than being gated on the
    possibly-stale local copy. ``differs`` gates only which SKILL.md prose the
    lead follows, not the path.

``stage-shared-prose``
    Stage, beside the staged skill, the prose outside the skill's own directory
    that the flow reads: ``.agents/shared/``. It comes from the same place the
    staged skill did (the target ref, or the local tree when the ref predates the
    skill), so the staged flow never reads a shared file from a workspace tree
    older than itself.
    It is a command of its own, run from the staged copy, and not a part of
    ``bootstrap-skill``: that one runs from the workspace's own copy of this
    skill, which on a workspace older than this command stages the skill alone.

``bridge-history``
    Give ``HEAD`` a merge base with the target when the workspace predates the
    template's history rewrite: a ``git replace`` graft names the workspace's
    fork point as a parent of its rewritten twin, for as long as the two
    histories share no commit. A no-op for every other workspace, and the call
    that drops the graft once a merge has landed. ``--drop`` removes the
    recorded graft whatever the histories: the pass's teardown.

``update-machine``
    Ask the workspace's machine for the doorway the release names, before the
    update changes anything in the workspace. A release names the version of the
    machine's doorway it was released with in ``system/config/doorway.toml``, and
    this reads the target ref's copy of that file, not the checkout's. It asks
    nothing when the release names no version, when the environment names no
    gateway, when the gateway does not serve the machine's update (it answers
    403 or 404), when the gateway is the Imbue Studio app's and does not
    answer, and when the machine runs that version already. Otherwise it asks the machine to update
    to exactly that version on the workspace's release channel and waits for
    the run to end. A machine that updated, or that runs a later version, lets
    the update go on. Any other answer ends the run: the command records the
    ``STUCK`` verdict with the reason (the version asked for, what the machine
    answered, and the end of its log) and exits non-zero with the same reason.

``apply``
    Land a prepared merge and make the live workspace consistent with it, as
    one atomic, idempotent, rollback-on-failure motion inside a single
    near-OOM-exempt process: merge (fast-forward for update-self, ordinary for
    the careful flow for a critical app), pre-apply state snapshots, dependency refresh,
    provisioner run, frontend build (or the worker's already-built bundle),
    pre-flight, restart, health probes, the VERSION_HISTORY.md ledger entry,
    and ``env-converge upgrade``. On any failure it reverts the entire merge
    as a forward revert commit and restores the pre-apply snapshots -- plain
    file copies needing no network, no package manager, and no working
    ``mngr``. A full-information marker under ``data/.state/update-apply/``
    makes an interruption detectable: written before the merge, updated per
    phase, cleared on every exit path. Exit codes: 0 applied / 2 rolled back /
    3 emergency / 1 precondition (nothing changed). An update's landing
    (``--target-ref``) first asks the machine as ``update-machine`` does, so no
    release lands on a machine that did not take its doorway; that stop is a
    precondition too.

``recover``
    Roll an interrupted apply back from its marker. ``--if-stale`` is the
    unattended guard (bootstrap at boot, the recovery cron every ~5 minutes):
    it acts only when the marker's recorded process is dead and the marker has
    gone a grace period without an update, and silently exits 0 in every
    normal state. ``--no-restart`` is the boot path (nothing is running yet,
    so disk state is the whole job); it leaves the programs the apply found
    running for the next pass, which starts any left stopped once supervisord
    answers, even with no marker left. Bare ``recover`` is the explicit
    agent-driven rollback. Exit codes: 0 rolled back (or nothing to do) /
    1 the tree restore failed, marker kept for the next pass / 3 the tree is
    rolled back but the pre-apply state or health could not be put back
    (emergency recorded, marker cleared).

Impact analysis -- which services and skills depend on a changed file -- is
deliberately NOT scripted here beyond ``retired-names``: it requires open-ended
exploration (imports, shelled-out scripts, API-surface coupling) that a
deterministic helper would only pretend to cover. The worker reference owns that
recipe.

This module is the command line: argument parsing and the git-touching wrappers;
``scripts/update_self.py`` is its entry stub, run with the system ``python3`` and
no venv; the stub puts the skill's ``python/`` directory on ``sys.path``, which
is what makes this package importable (the whole skill directory is staged and
run as one unit). The logic lives in the package's other modules:
``update_target`` (which ref to update to), ``update_classification`` (change
classes and the apply plan), ``update_apply_contract`` (every path, phase,
verdict and record the Imbue Studio app, bootstrap and the system interface read),
``update_layout``, ``update_banding``, ``update_runtime``,
``update_environment``, ``update_probes``, ``update_ledger``,
``update_history_bridge``, ``update_whats_new`` (what ``changelog-entries``
lists), ``update_retired_names`` (the commands and skills a release drops),
``update_machine`` (asking the machine for the doorway a release names),
``update_apply`` (the apply and recover
orchestration), ``update_chat_pause`` (``run-status stop-chats`` /
``resume-chats``), ``update_app_pause`` (``run-status stop-apps`` /
``resume-apps``), ``update_resume_note`` (the note a resumed chat is
sent) and ``update_agent_restarts`` (restarting agents onto what an update
installed).
"""

from __future__ import annotations

import argparse
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import time
from pathlib import Path
from typing import Callable, Sequence

from update_self_skill.run_in_background import (
    OWN_OOM_SCORE_ADJ_PATH,
    move_to_runner_oom_band,
    own_chat_id,
)
from update_self_skill.update_agent_restarts import (
    ChatListUnavailableError,
    compose_self_restart_note,
    read_restart_report,
    restart_idle_agents,
    restart_self_when_idle,
    start_self_restart,
)
from update_self_skill.update_agent_upgrade import (
    is_agent_upgrade_on,
    out_of_date_agent_ids,
)
from update_self_skill.update_app_pause import start_programs, stop_programs
from update_self_skill.update_apply import (
    UpdateRollbackHistory,
    apply_update,
    confirm_last,
    pending_update_rollbacks,
    read_pass_scope,
    recover,
    rollback_last,
    update_rollback_history,
)
from update_self_skill.update_apply_contract import (
    DEFAULT_RECOVER_GRACE_SECONDS,
    ENV_DRI_AGENT,
    RUN_VERDICT_STUCK,
    RUN_VERDICTS,
    STARTED_BY_VALUES,
    RunStatus,
    StoppedAgent,
    describe_run,
    dispatched_started_by,
    read_run_status,
    recurrence_id_from_environ,
    run_status_path,
    write_run_status,
)
from update_self_skill.update_chat_pause import (
    AgentListingError,
    LeadIdentity,
    MainChatPauseError,
    UnknownAgentError,
    list_agents,
    merge_stopped,
    pause,
    pause_routines,
    read_background_runners,
    read_main_chat_id,
    resume,
    resume_routines,
    run_command,
    select_pause_targets,
    send_note,
    stop_runner,
)
from update_self_skill.update_classification import (
    AGY_INSTALLER_NAME,
    MNGR_SETTINGS_PATH,
    HarnessPinFiles,
    agent_restart_verdict,
    classify_merge,
)
from update_self_skill.update_environment import default_sweep_homes
from update_self_skill.update_git import (
    UpstreamFetchError,
    fetch_upstream,
    run_git_with_public_fallback,
)
from update_self_skill.update_history_bridge import (
    DEFAULT_STATE_PATH,
    HistoryBridgeError,
    bridge_history,
    drop_history_bridge,
)
from update_self_skill.update_layout import PROVISIONER_SCRIPT
from update_self_skill.update_machine import (
    DOORWAY_CONFIG_PATH,
    MachineGateway,
    MachineUpdateStoppedError,
    stop_detail,
    update_machine_for_release,
)
from update_self_skill.update_retired_names import (
    SKILLS_DIR,
    EntryPoint,
    UnreadablePyprojectError,
    entry_points,
    is_pyproject,
    removed_entry_points,
    retired_skills,
)
from update_self_skill.update_runtime import (
    ApplyPreconditionError,
    HttpClient,
    Runner,
    Spawner,
)
from update_self_skill.update_target import (
    CeilingNotReleasedError,
    ChannelVersionUnavailableError,
    DesktopVersionUnavailableError,
    NoUpdateTargetError,
    already_current_message,
    fetch_desktop_template_ref,
    is_workspace_without_update_settings,
    read_channel_template_ref,
    read_release_channel,
    resolve_target,
)
from update_self_skill.update_whats_new import list_whats_new

# The repo-relative directory holding the update-self skill (SKILL.md,
# references/, scripts/, python/). Used by ``bootstrap-skill`` to extract the target
# ref's own copy of the flow.
SKILL_DIR_REL = ".agents/skills/update-self"

# Where ``bootstrap-skill`` and ``stage-shared-prose`` stage, relative to the repo root.
STAGING_DIR_REL = "data/.tasks/update-self/skill-at-target"

# The prose outside the skill's own directory that the staged flow reads, staged
# beside it by ``stage-shared-prose``. A path the skill's markdown names outside
# these and outside ``SKILL_DIR_REL`` would be read from the workspace's own tree,
# which may be older than the flow following it.
STAGED_PROSE_PATHS = (".agents/shared",)

# The runnable entry point beside this package: the module itself cannot be run by path.
# own-process: outlives-caller -- restart-self's helper restarts the chat that started it, so it must outlive that chat's processes
ENTRY_STUB_PATH = Path(__file__).resolve().parents[2] / "scripts" / "update_self.py"


def _git(args: Sequence[str], repo_root: Path) -> str:
    """Run a git command in ``repo_root`` and return its stdout (stripped)."""
    result = subprocess.run(
        ["git", *args],
        cwd=repo_root,
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout.strip()


def _list_names(output: str) -> list[str]:
    return [line for line in output.splitlines() if line]


def _is_already_merged(ref: str, repo_root: Path) -> bool:
    """Whether ``ref`` is already reachable from ``HEAD``, so merging it changes nothing.

    Cannot use :func:`_git` (``check=True``): exit 1 is the ordinary "not an
    ancestor" answer, not a failure. Any other code is a real git error -- a ref
    that does not resolve, or no ``HEAD`` at all -- and is raised rather than read
    as "not merged".
    """
    result = subprocess.run(
        ["git", "merge-base", "--is-ancestor", ref, "HEAD"],
        cwd=repo_root,
        capture_output=True,
        text=True,
    )
    if result.returncode not in (0, 1):
        result.check_returncode()
    return result.returncode == 0


def _names_commit(ref: str, repo_root: Path) -> bool:
    """Whether ``ref`` resolves to a commit in ``repo_root``.

    Exit 1 from ``rev-parse --verify --quiet`` is the ordinary "no such commit"
    answer; any other non-zero code is a real git error and is raised.
    """
    result = subprocess.run(
        ["git", "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"],
        cwd=repo_root,
        capture_output=True,
    )
    if result.returncode not in (0, 1):
        result.check_returncode()
    return result.returncode == 0


def _repo_root(args: argparse.Namespace) -> Path:
    """The ``--repo-root`` value, whether given before or after the subcommand.

    The attribute is absent (not defaulted) when the flag was never passed --
    see the ``SUPPRESS`` note in ``main`` -- so the cwd fallback lives here.
    """
    return getattr(args, "repo_root", Path.cwd())


def _ceiling(args: argparse.Namespace, repo_root: Path) -> str | None:
    """The newest release the workspace may take: the one named on the command line, else the one its release
    channel is on. None only for an override in a workspace that has read no channel: the user named the
    version, so there being nothing to compare it against is not a fault."""
    if args.ceiling is not None:
        return args.ceiling
    try:
        return read_channel_template_ref(repo_root)
    except ChannelVersionUnavailableError as channel_error:
        try:
            desktop_ref = _desktop_template_ref(repo_root)
        except DesktopVersionUnavailableError as desktop_error:
            if args.override is None:
                # Opening the workspace in an app that writes no update settings changes nothing, so what
                # that app answered is the part the user can act on.
                raise ChannelVersionUnavailableError(
                    f"{channel_error} The Imbue Studio app was asked instead: {desktop_error}"
                ) from desktop_error
            return None
        if desktop_ref is not None:
            return desktop_ref
        if args.override is None:
            raise
        return None


def _desktop_template_ref(repo_root: Path) -> str | None:
    """The release a desktop app from before the update settings supports, for a workspace that holds none;
    None for a workspace that holds settings. ``DesktopVersionUnavailableError`` when no such app answers."""
    if not is_workspace_without_update_settings(repo_root):
        return None
    return fetch_desktop_template_ref()


def _cmd_fetch_upstream(args: argparse.Namespace) -> int:
    repo_root = _repo_root(args)
    fetch_upstream(repo_root, remote=args.remote, unshallow=not args.no_unshallow)
    return 0


def _cmd_resolve_target(args: argparse.Namespace) -> int:
    repo_root = _repo_root(args)
    tags = _list_names(
        _git(["tag", "--list", "minds-v*"], repo_root)
        if args.local_tags
        else run_git_with_public_fallback(
            ["ls-remote", "--tags", "--refs", args.remote, "minds-v*"], repo_root
        )
    )
    if not args.local_tags:
        # ``ls-remote`` lines are ``<sha>\trefs/tags/<tag>``; take the tag.
        tags = [line.rsplit("/", 1)[-1] for line in tags]
    ceiling = _ceiling(args, repo_root)
    # A symref (``<remote>/HEAD``) prints as an empty line and drops out: it is
    # not a branch, and qualifying an override of ``HEAD`` would retarget it.
    remote_branches = _list_names(
        _git(
            [
                "for-each-ref",
                "--format=%(if)%(symref)%(then)%(else)%(refname:lstrip=3)%(end)",
                f"refs/remotes/{args.remote}/",
            ],
            repo_root,
        )
    )
    target = resolve_target(
        args.override,
        tags,
        remote=args.remote,
        ceiling=ceiling,
        remote_branches=remote_branches,
        is_local_tags=args.local_tags,
    )
    # Only the default path: an override was asked for by name, and the rule that
    # it is never silently blocked outranks saving a no-op merge.
    if args.override is None and _is_already_merged(target.ref, repo_root):
        raise NoUpdateTargetError(already_current_message(target.ref))
    print(
        json.dumps(
            {
                "ref": target.ref,
                "kind": target.kind,
                "ceiling": target.ceiling,
                "exceeds_ceiling": target.exceeds_ceiling,
            }
        )
    )
    return 0


def _cmd_classify_merge(args: argparse.Namespace) -> int:
    repo_root = _repo_root(args)
    # A --local that already contains --target is a degenerate invocation: the
    # merge base collapses to the target itself, the "upstream changed" diff is
    # empty, and an 800-file merge silently classifies as nothing at all. This
    # happens when the guide's post-merge `--local HEAD^1` is re-run after any
    # commit was added on top of the merge (HEAD^1 is then the merge commit,
    # not the pre-merge local). Refuse loudly instead of printing the empty
    # classification.
    contains = subprocess.run(
        ["git", "merge-base", "--is-ancestor", args.target, args.local],
        cwd=repo_root,
        capture_output=True,
        text=True,
    )
    if contains.returncode not in (0, 1):
        contains.check_returncode()
    if contains.returncode == 0:
        print(
            f"error: --local ({args.local}) already contains --target "
            f"({args.target}), so the merge base collapses to the target and "
            "every upstream change would classify as empty. Did you mean the "
            "merge commit's first parent? While HEAD is the merge commit that "
            "is --local HEAD^1; after further commits on top, name the merge "
            "commit itself (--local <merge-sha>^1).",
            file=sys.stderr,
        )
        return 1
    base = args.base or _git(["merge-base", args.local, args.target], repo_root)
    upstream_changed = _list_names(
        _git(["diff", "--name-only", base, args.target], repo_root)
    )
    local_changed = _list_names(
        _git(["diff", "--name-only", base, args.local], repo_root)
    )
    result = classify_merge(upstream_changed, local_changed)
    print(
        json.dumps(
            {
                "base": base,
                "merged": result.merged,
                "pulled_in": result.pulled_in,
                "reveal_classes_merged": result.reveal_classes_merged,
                "reveal_classes_pulled_in": result.reveal_classes_pulled_in,
                "projects_to_validate": result.projects_to_validate,
                "has_merge_work": result.has_merge_work,
                "local_only": result.local_only,
                "has_local_footprint": result.has_local_footprint,
            },
            indent=2,
        )
    )
    return 0


def _file_at(ref: str, path: str, repo_root: Path) -> str:
    """``path`` as it is at ``ref``; empty when it does not exist there."""
    if not _git(["ls-tree", "--name-only", ref, "--", path], repo_root):
        return ""
    return subprocess.run(
        ["git", "show", f"{ref}:{path}"],
        cwd=repo_root,
        check=True,
        capture_output=True,
        text=True,
    ).stdout


def _harness_pin_files_at(ref: str, repo_root: Path) -> HarnessPinFiles:
    """The files ``ref``'s tree pins its harnesses' versions in, whichever name its Antigravity
    installer goes by there."""
    agy_installers = [
        path
        for path in _list_names(
            _git(["ls-tree", "--name-only", ref, "--", "system/scripts/"], repo_root)
        )
        if AGY_INSTALLER_NAME.match(path)
    ]
    return HarnessPinFiles(
        setup_system=_file_at(ref, PROVISIONER_SCRIPT, repo_root),
        mngr_settings=_file_at(ref, MNGR_SETTINGS_PATH, repo_root),
        agy_installer=_file_at(ref, agy_installers[0], repo_root)
        if agy_installers
        else "",
    )


def _cmd_agent_restart_verdict(args: argparse.Namespace) -> int:
    repo_root = _repo_root(args)
    verdict = agent_restart_verdict(
        _list_names(_git(["diff", "--name-only", args.before, args.after], repo_root)),
        _harness_pin_files_at(args.before, repo_root),
        _harness_pin_files_at(args.after, repo_root),
    )
    print(
        json.dumps(
            {"needed": verdict.is_needed, "triggers": list(verdict.triggers)}, indent=2
        )
    )
    return 0


UPDATE_SELF_MERGE_SUBJECT = "update-self: merge upstream template"


class NoUpdateMergeError(Exception):
    """The branch carries no ``update-self`` merge of the requested target."""


def _commit_sha(ref: str, repo_root: Path) -> str:
    return _git(["rev-parse", f"{ref}^{{commit}}"], repo_root)


def _latest_commit_with_subject(
    subject_prefix: str, revision_range: str, repo_root: Path
) -> str | None:
    found = _git(
        [
            "log",
            "--format=%H %s",
            "--fixed-strings",
            f"--grep={subject_prefix}",
            revision_range,
        ],
        repo_root,
    )
    for line in _list_names(found):
        sha, _, subject = line.partition(" ")
        if subject.startswith(subject_prefix):
            return sha
    return None


def _before_rollback_reverts(
    commit: str, history: UpdateRollbackHistory, repo_root: Path
) -> str:
    """The commit under the run of update-rollback reverts ending at ``commit``
    (``commit`` itself when it is not one): the tree before the worker's first step."""
    while commit in history.reverts:
        commit = _commit_sha(f"{commit}^", repo_root)
    return commit


def _has_update_rolled_back_since(earlier: str, commit: str, repo_root: Path) -> bool:
    """Whether ``commit``'s history since ``earlier`` holds an update rollback that
    nothing there has undone."""
    return bool(pending_update_rollbacks(earlier, commit, repo_root, Runner()))


def _first_attempt_first_parent(
    merge: str, history: UpdateRollbackHistory, repo_root: Path
) -> str:
    """The first parent of the first merge in ``merge``'s chain of retries.

    A merge made while an earlier landed merge's rollback was still in force
    under it -- directly, under the reverts of it that the pass's first step
    committed, or under the workspace's own later commits -- was made on top
    of that rolled-back attempt; the chain ends at a merge made on the
    workspace's own line, whose first parent carries none of those releases.
    """
    first_parent = _commit_sha(f"{merge}^1", repo_root)
    while True:
        before_reverts = _before_rollback_reverts(first_parent, history, repo_root)
        earlier = _latest_commit_with_subject(
            UPDATE_SELF_MERGE_SUBJECT, before_reverts, repo_root
        )
        if earlier is None:
            if first_parent in history.reverts or first_parent in history.rollbacks:
                raise NoUpdateMergeError(
                    f"{first_parent} rolls back an update or reverts its rollback, "
                    f"but no earlier '{UPDATE_SELF_MERGE_SUBJECT}' commit precedes it"
                )
            return first_parent
        if not _has_update_rolled_back_since(earlier, before_reverts, repo_root):
            return first_parent
        first_parent = _commit_sha(f"{earlier}^1", repo_root)


def footprint_ranges(target: str, repo_root: Path) -> dict[str, str]:
    """The two commit ranges the worker reads each app's footprint over.

    The local range is what the workspace itself changed since it forked from
    the target's line; the update range is what the update changes in the tree
    the live workspace runs. Both are anchored on this pass's
    ``update-self: merge upstream template`` commit rather than on ``HEAD``, so
    a fix committed on top of the merge leaves them unchanged.

    A pass after rolled-back updates shifts the anchors. The worker first reverts
    every update rollback nothing has undone, so when the target moved, the
    merge's first parent is the last of those reverts, which already carries the
    landed releases: the update range starts under the whole run of reverts
    instead, at the tree the live workspace runs. On a retry of the same target
    the reverts leave ``git merge`` nothing to do, so the merge found is the
    landed attempt's own; the reverts are then the whole update, and the local
    range runs to the commit under them, which carries every local commit since
    that attempt branched. That commit runs the tree from before every
    rolled-back attempt, so its fork point is taken from the first attempt in
    the chain rather than from the landed one, which may itself have been made
    on top of an earlier release. A user's rollback of an app change, and its
    revert, carry the same subjects but are the workspace's own history, and
    shift nothing.
    """
    target_sha = _commit_sha(target, repo_root)
    merge = _latest_commit_with_subject(UPDATE_SELF_MERGE_SUBJECT, "HEAD", repo_root)
    if merge is None:
        raise NoUpdateMergeError(
            f"no '{UPDATE_SELF_MERGE_SUBJECT}' commit on this branch"
        )
    parents = _git(["log", "-1", "--format=%P", merge], repo_root).split()
    if len(parents) != 2 or parents[1] != target_sha:
        raise NoUpdateMergeError(
            f"the latest '{UPDATE_SELF_MERGE_SUBJECT}' commit ({merge}) does not "
            f"merge {target}; an earlier update's merge carries the same subject"
        )
    first_parent = parents[0]
    history = update_rollback_history(target, "HEAD", repo_root, Runner())
    since_merge = _list_names(
        _git(["rev-list", "--first-parent", f"{merge}..HEAD"], repo_root)
    )
    same_target_revert = next(
        (commit for commit in since_merge if commit in history.reverts), None
    )
    if same_target_revert is not None:
        local_fork = _first_attempt_first_parent(merge, history, repo_root)
        local_ref = update_base = _before_rollback_reverts(
            same_target_revert, history, repo_root
        )
        update_ref = same_target_revert
    else:
        local_fork = local_ref = first_parent
        update_base = _before_rollback_reverts(first_parent, history, repo_root)
        update_ref = merge
    local_base = _git(["merge-base", local_fork, target_sha], repo_root)
    return {
        "merge": merge,
        "local_base": local_base,
        "local_ref": local_ref,
        "update_base": update_base,
        "update_ref": update_ref,
    }


def _cmd_footprint_ranges(args: argparse.Namespace) -> int:
    try:
        ranges = footprint_ranges(args.target, _repo_root(args))
    except NoUpdateMergeError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    print(json.dumps(ranges, indent=2))
    return 0


def _cmd_changelog_entries(args: argparse.Namespace) -> int:
    print(
        json.dumps(
            list_whats_new(args.base, args.target, _repo_root(args), Runner(), args.out)
        )
    )
    return 0


def _entry_points_at(ref: str, repo_root: Path) -> tuple[list[EntryPoint], list[str]]:
    """Every entry point the tree at ``ref`` declares, and the manifests that do not parse."""
    found: list[EntryPoint] = []
    unreadable: list[str] = []
    tracked = _list_names(
        _git(["ls-tree", "-r", "--full-tree", "--name-only", ref], repo_root)
    )
    for path in filter(is_pyproject, tracked):
        try:
            found.extend(entry_points(path, _git(["show", f"{ref}:{path}"], repo_root)))
        except UnreadablePyprojectError:
            unreadable.append(path)
    return found, unreadable


def _skills_at(ref: str, repo_root: Path) -> list[str]:
    listed = _git(
        ["ls-tree", "-d", "--full-tree", "--name-only", ref, f"{SKILLS_DIR}/"],
        repo_root,
    )
    return [Path(path).name for path in _list_names(listed)]


def _cmd_retired_names(args: argparse.Namespace) -> int:
    repo_root = _repo_root(args)
    base_entries, base_unreadable = _entry_points_at(args.base, repo_root)
    target_entries, target_unreadable = _entry_points_at(args.target, repo_root)
    # ``-l0`` lifts the rename limit, so a release that moves many skill files at once
    # is still traced; ``top`` anchors the pathspec at the repository root.
    renames = _list_names(
        _git(
            [
                "diff",
                "--name-status",
                "-M",
                "-l0",
                "--diff-filter=R",
                args.base,
                args.target,
                "--",
                f":(top){SKILLS_DIR}",
            ],
            repo_root,
        )
    )
    renamed_files = [
        (old_path, new_path)
        for _, old_path, new_path in (line.split("\t") for line in renames)
    ]
    removed_skills, renamed_skills = retired_skills(
        _skills_at(args.base, repo_root),
        _skills_at(args.target, repo_root),
        renamed_files,
    )
    print(
        json.dumps(
            {
                "removed_entry_points": removed_entry_points(
                    base_entries, target_entries
                ),
                "removed_skills": removed_skills,
                "renamed_skills": renamed_skills,
                "unreadable_pyprojects": sorted({*base_unreadable, *target_unreadable}),
            },
            indent=2,
        )
    )
    return 0


def _cmd_pending_rollbacks(args: argparse.Namespace) -> int:
    for rollback in pending_update_rollbacks(
        args.target, "HEAD", _repo_root(args), Runner()
    ):
        print(rollback)
    return 0


def _is_in_ref(ref: str, path: str, repo_root: Path) -> bool:
    return (
        subprocess.run(
            ["git", "cat-file", "-e", f"{ref}:{path}"],
            cwd=repo_root,
            capture_output=True,
        ).returncode
        == 0
    )


def _extract_from_ref(
    ref: str, paths: Sequence[str], dest_root: Path, repo_root: Path
) -> None:
    """Lay ``paths`` as they are at ``ref`` down under ``dest_root``.

    ``git archive`` reads the already-fetched objects: no network, and no change
    to the working tree.
    """
    archive = subprocess.run(
        ["git", "archive", ref, *paths],
        cwd=repo_root,
        check=True,
        capture_output=True,
    )
    with tarfile.open(fileobj=io.BytesIO(archive.stdout)) as tar:
        tar.extractall(dest_root, filter="data")


def _staging_root(args: argparse.Namespace, repo_root: Path) -> Path:
    dest = Path(args.dest)
    return (dest if dest.is_absolute() else repo_root / dest).resolve()


def _cmd_stage_shared_prose(args: argparse.Namespace) -> int:
    repo_root = _repo_root(args).resolve()
    dest_root = _staging_root(args, repo_root)
    if not _names_commit(args.ref, repo_root):
        print(
            f"error: {args.ref} does not name a commit in this workspace, so there "
            "is no release to stage the shared prose of.",
            file=sys.stderr,
        )
        return 1

    # The same choice ``bootstrap-skill`` made for the skill itself: a ref that
    # predates the skill has the local flow staged, which names the local tree's files.
    is_from_ref = _is_in_ref(args.ref, SKILL_DIR_REL, repo_root)
    if is_from_ref:
        missing = [
            path
            for path in STAGED_PROSE_PATHS
            if not _is_in_ref(args.ref, path, repo_root)
        ]
    else:
        missing = [
            path for path in STAGED_PROSE_PATHS if not (repo_root / path).is_dir()
        ]
    if missing:
        where = args.ref if is_from_ref else "this workspace's tree"
        print(
            f"error: {where} has no {', '.join(missing)}, which the update-self flow "
            "staged for this pass reads. Nothing was staged.",
            file=sys.stderr,
        )
        return 1

    for path in STAGED_PROSE_PATHS:
        staged = dest_root / path
        if staged.exists():
            shutil.rmtree(staged)
    if is_from_ref:
        dest_root.mkdir(parents=True, exist_ok=True)
        _extract_from_ref(args.ref, STAGED_PROSE_PATHS, dest_root, repo_root)
    else:
        for path in STAGED_PROSE_PATHS:
            shutil.copytree(
                repo_root / path,
                dest_root / path,
                ignore=shutil.ignore_patterns("__pycache__"),
            )
    print(
        json.dumps(
            {
                "staged_root": str(dest_root),
                "paths": list(STAGED_PROSE_PATHS),
                "source": "ref" if is_from_ref else "local",
                "ref": args.ref,
            }
        )
    )
    return 0


def _chat_id_or_complain(args: argparse.Namespace) -> str:
    chat_id = args.chat_id or own_chat_id(os.environ)
    if not chat_id:
        print(
            "error: no chat id: pass --chat-id or run as an agent (MINDS_CHAT_ID or MNGR_AGENT_ID).",
            file=sys.stderr,
        )
    return chat_id


def _cmd_restart_agents(args: argparse.Namespace) -> int:
    chat_id = _chat_id_or_complain(args)
    if not chat_id:
        return 1
    repo_root = _repo_root(args).resolve()
    status = read_run_status(repo_root)
    started_after_landing = (
        set()
        if status is None
        else {
            entry.chat_id
            for entry in status.stopped_agents
            if entry.is_started_after_landing
        }
    )
    runner = Runner()
    try:
        report = restart_idle_agents(
            repo_root,
            chat_id,
            started_after_landing,
            HttpClient(),
            args.only_out_of_date,
            (
                lambda agent_ids: out_of_date_agent_ids(
                    runner, repo_root, agent_ids, os.environ
                )
            )
            if is_agent_upgrade_on(repo_root)
            else None,
        )
    except ChatListUnavailableError as exc:
        print(f"error: no agent was restarted: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(report, indent=2))
    return 1 if report["failed"] else 0


def _cmd_restart_self(args: argparse.Namespace) -> int:
    chat_id = _chat_id_or_complain(args)
    if not chat_id:
        return 1
    repo_root = _repo_root(args).resolve()
    if args.wait:
        # The helper has to outlive the chat it restarts, so it leaves the band of the tool
        # call that started it, which is shed before the agent.
        move_to_runner_oom_band(OWN_OOM_SCORE_ADJ_PATH)
        return restart_self_when_idle(
            repo_root,
            chat_id,
            HttpClient(),
            Runner(),
            is_agent_upgrade_on(repo_root),
            recurrence_id_from_environ(),
        )
    if not args.reason or args.restart_report is None:
        print(
            "error: --reason (what the restart picks up, in one plain line) and --restart-report "
            "(the file restart-agents' output went to) are required.",
            file=sys.stderr,
        )
        return 1
    note_path = start_self_restart(
        repo_root,
        compose_self_restart_note(
            args.reason, read_restart_report(Path(args.restart_report))
        ),
        os.environ,
        helper_argv=[
            sys.executable,
            str(ENTRY_STUB_PATH),
            "restart-self",
            "--wait",
            "--chat-id",
            chat_id,
            "--repo-root",
            str(repo_root),
        ],
    )
    print(
        f"This chat restarts once this turn ends, and then receives the note at {note_path}. "
        "Nothing needs to wait on it."
    )
    return 0


def _cmd_bootstrap_skill(args: argparse.Namespace) -> int:
    repo_root = _repo_root(args).resolve()
    dest_root = _staging_root(args, repo_root)
    staged_skill = dest_root / SKILL_DIR_REL

    # Checked first: the skill-dir probe below cannot tell a ref that names
    # nothing from one that predates the skill.
    if not _names_commit(args.ref, repo_root):
        print(
            f"error: {args.ref} does not name a commit in this workspace, so there "
            "is no target to update to. It is not a release, remote branch or "
            "commit that has been fetched.",
            file=sys.stderr,
        )
        return 1

    # Always stage into a clean dir. The flow runs the skill from ``staged_skill``
    # unconditionally (a single fixed path the lead and worker both reference by
    # literal -- no state carried across shell invocations), so this command must
    # leave a runnable copy there in *every* case, including the ref-predates-skill
    # fallback below.
    if dest_root.exists():
        shutil.rmtree(dest_root)
    dest_root.mkdir(parents=True)

    if not _is_in_ref(args.ref, SKILL_DIR_REL, repo_root):
        # The target ref predates the skill, so there is no target copy to hand
        # off to: stage the *local* copy at the fixed path (so the worker still
        # finds the flow there) and report ``differs=False`` -- the caller stays
        # on the local flow. Skip ``__pycache__`` so stale bytecode caches
        # never ride along.
        shutil.copytree(
            repo_root / SKILL_DIR_REL,
            staged_skill,
            ignore=shutil.ignore_patterns("__pycache__"),
        )
        print(
            json.dumps(
                {"skill_dir": str(staged_skill), "differs": False, "ref": args.ref}
            )
        )
        return 0

    _extract_from_ref(args.ref, [SKILL_DIR_REL], dest_root, repo_root)

    # Whether the ref's skill differs from the local working-tree copy. Let git
    # do the compare: ``git diff`` ignores untracked files, so the ``__pycache__/
    # *.pyc`` that importing the package drops into ``python/`` never registers as
    # a spurious difference. ``--quiet`` exits 0 if identical, 1 on any
    # difference; ``check_returncode`` surfaces any other code as a real git error.
    diff = subprocess.run(
        ["git", "diff", "--quiet", args.ref, "--", SKILL_DIR_REL],
        cwd=repo_root,
        capture_output=True,
    )
    if diff.returncode not in (0, 1):
        diff.check_returncode()
    differs = diff.returncode == 1
    print(
        json.dumps(
            {"skill_dir": str(staged_skill), "differs": differs, "ref": args.ref}
        )
    )
    return 0


def _cmd_bridge_history(args: argparse.Namespace) -> int:
    repo_root = _repo_root(args).resolve()
    state = Path(args.state)
    state = state if state.is_absolute() else repo_root / state
    if args.drop:
        print(drop_history_bridge(repo_root, state).to_json())
        return 0
    print(bridge_history(repo_root, args.ref, state).to_json())
    return 0


def _update_machine_or_stop(ref: str, repo_root: Path) -> str:
    """Ask this workspace's machine for the doorway ``ref`` names, and say what that came to.

    Asked before the update changes anything in the workspace. A machine that does not take
    the doorway ends the run: the ``STUCK`` verdict is recorded with the reason, which is
    where the owner reads it, and the same reason is raised for the agent running the update.
    """
    result = update_machine_for_release(
        _file_at(ref, DOORWAY_CONFIG_PATH, repo_root),
        read_release_channel(repo_root),
        MachineGateway.from_environ(os.environ),
    )
    if not result.is_stopped:
        return result.summary
    reason = f"{result.summary} Nothing in this workspace was changed."
    _record_run_verdict(
        repo_root,
        os.environ.get(ENV_DRI_AGENT, ""),
        RUN_VERDICT_STUCK,
        detail=stop_detail(reason, result.log_tail),
    )
    log_tail = result.log_tail.strip()
    raise MachineUpdateStoppedError(
        f"{reason}\n"
        "The update stops here, and its STUCK verdict is recorded with this reason: record "
        "no other, and do not ask the machine again in this pass. What the machine has done "
        "by itself, and what you and the user decide next, is in this skill's "
        'references/apply-outcomes.md, "The machine did not take its update".'
        + (f"\n--- the end of the machine's log ---\n{log_tail}" if log_tail else "")
    )


def _cmd_update_machine(args: argparse.Namespace) -> int:
    repo_root = _repo_root(args).resolve()
    if not _names_commit(args.ref, repo_root):
        print(
            f"error: {args.ref} does not name a commit in this workspace, so there is no "
            "release to read the machine's version from. The machine was asked for nothing, "
            "and no verdict was recorded.",
            file=sys.stderr,
        )
        return 1
    print(_update_machine_or_stop(args.ref, repo_root))
    return 0


def _cmd_apply(args: argparse.Namespace) -> int:
    if args.target_ref is not None and args.keep_rollback_point:
        raise SystemExit(
            "error: an update-self landing (--target-ref) cannot keep a rollback point: it must "
            "fast-forward, and only an ordinary merge can be rolled back later. Land it with --ff-only "
            "and without --keep-rollback-point; the apply still reverts itself on any failure."
        )
    # The worker's `update-self:` merge is found by walking HEAD's first-parent
    # line; an ordinary merge puts it on a second parent, where that walk finds
    # the previous update's instead.
    if args.target_ref is not None and not args.ff_only:
        raise SystemExit(
            "error: an update-self landing (--target-ref) must fast-forward; pass --ff-only."
        )
    if args.ff_only and args.keep_rollback_point:
        # rollback-last reverts the kept point with `git revert -m 1`, which only a merge
        # commit takes; a fast-forward lands none, so the point could never be taken back.
        raise SystemExit(
            "error: --keep-rollback-point needs an ordinary merge to roll back later; "
            "it cannot be combined with --ff-only."
        )
    if args.keep_rollback_point != (args.pass_scope is not None):
        raise SystemExit(
            "error: --keep-rollback-point and --pass-scope go together: the rollback point "
            "records the pass's apps and services from its scope file."
        )
    try:
        pass_scope = (
            read_pass_scope(args.pass_scope) if args.pass_scope is not None else []
        )
    except ValueError as exc:
        raise SystemExit(f"error: --pass-scope: {exc}") from exc
    repo_root = _repo_root(args).resolve()

    def require_machine(target_ref: str) -> None:
        sys.stderr.write(f"{_update_machine_or_stop(target_ref, repo_root)}\n")

    return apply_update(
        args.merge_ref,
        repo_root,
        ff_only=args.ff_only,
        worker_tree=None if args.worker_tree is None else Path(args.worker_tree),
        target_ref=args.target_ref,
        runner=Runner(),
        http=HttpClient(),
        spawner=Spawner(),
        sweep_homes=default_sweep_homes(),
        keep_rollback_point=args.keep_rollback_point,
        pass_scope=pass_scope,
        require_machine=require_machine,
    )


def _cmd_rollback_last(args: argparse.Namespace) -> int:
    return rollback_last(_repo_root(args).resolve(), runner=Runner(), http=HttpClient())


def _cmd_confirm_last(args: argparse.Namespace) -> int:
    return confirm_last(_repo_root(args).resolve())


def _cmd_run_status_start(args: argparse.Namespace) -> int:
    repo_root = _repo_root(args).resolve()
    chat_agent_name = args.chat or os.environ.get(ENV_DRI_AGENT, "")
    if not chat_agent_name:
        print(
            f"error: no chat agent name: pass --chat or run with {ENV_DRI_AGENT} set.",
            file=sys.stderr,
        )
        return 1
    now = time.time
    # A start keeps the chats an earlier start paused and has not brought back, this chat's own
    # (re-taking its lease, resuming after an override) or a lead's that ended before its resume:
    # nothing else could ever resume them.
    earlier = read_run_status(repo_root)
    recurrence_id = recurrence_id_from_environ()
    is_earlier_another_run = earlier is not None and not earlier.is_run_of(
        chat_agent_name, recurrence_id
    )
    still_paused = (
        [entry for entry in earlier.stopped_agents if not entry.is_resume_done]
        if earlier is not None
        else []
    )
    if still_paused and earlier is not None and is_earlier_another_run:
        print(
            f"Carried over {len(still_paused)} chat(s) or agent(s) {earlier.chat_agent_name} paused and "
            "did not bring back; this run's resume-chats brings them back."
        )
    # Apps an earlier start stopped and did not bring back carry over for the same reason the
    # chats do, and more sharply: nothing else ever starts them.
    still_stopped = list(earlier.stopped_programs) if earlier is not None else []
    if still_stopped and earlier is not None and is_earlier_another_run:
        print(
            f"Carried over {len(still_stopped)} app(s) {earlier.chat_agent_name} stopped and did "
            "not start again; this run's resume-apps starts them."
        )
    lead = LeadIdentity.from_environ(os.environ)
    write_run_status(
        RunStatus(
            chat_agent_name=chat_agent_name,
            started_at=now(),
            updated_at=0.0,
            started_by=args.started_by
            or dispatched_started_by(
                repo_root, chat_agent_name, lead.chat_id, recurrence_id
            ),
            stopped_agents=still_paused,
            stopped_programs=still_stopped,
        ),
        repo_root,
        now,
    )
    print(f"Recorded the run's start for {chat_agent_name}.")
    return 0


def _record_run_verdict(
    repo_root: Path,
    recorder: str,
    verdict: str,
    *,
    detail: str = "",
    resulting_ref: str = "",
    in_place_compatible_ref: str = "",
    recurrence_id: str | None = None,
) -> None:
    """Record the run's one terminal verdict onto ``recorder``'s record."""
    now = time.time
    # A verdict with no record of its own start still deserves one: the app
    # can at least report how the run ended, and the env names the agent.
    status = _run_status_for_recorder(
        repo_root, recorder, now, recurrence_id=recurrence_id
    )
    status.verdict = verdict
    status.detail = detail
    status.resulting_ref = resulting_ref
    status.in_place_compatible_ref = in_place_compatible_ref
    status.verdict_at = now()
    # A verdict ends the run, so a hold it was recorded under ends with it,
    # and so does the worker it had delegated to.
    status.is_holding = False
    status.hold_detail = ""
    status.worker_agent_name = None
    write_run_status(status, repo_root, now)


def _cmd_run_status_verdict(args: argparse.Namespace) -> int:
    repo_root = _repo_root(args).resolve()
    # A recorder outside the run that names its recurrence is closing out that run alone: a
    # record of another recurrence is a run started since, which a fresh record would replace.
    current = read_run_status(repo_root)
    if (
        args.recurrence_id
        and current is not None
        and current.recurrence_id not in (None, args.recurrence_id)
    ):
        print(
            f"error: {run_status_path(repo_root)} records "
            f"{describe_run(current.chat_agent_name, current.recurrence_id)}, another run than "
            f"{args.recurrence_id}'s; recorded nothing.",
            file=sys.stderr,
        )
        return 1
    _record_run_verdict(
        repo_root,
        args.chat or os.environ.get(ENV_DRI_AGENT, ""),
        args.verdict,
        detail=args.detail,
        resulting_ref=args.resulting_ref,
        in_place_compatible_ref=args.in_place_compatible_ref,
        recurrence_id=args.recurrence_id,
    )
    print(f"Recorded the {args.verdict} verdict.")
    return 0


def _run_status_for_recorder(
    repo_root: Path,
    recorder: str,
    now: Callable[[], float],
    *,
    recurrence_id: str | None = None,
) -> RunStatus:
    """The current run record if it is ``recorder``'s run, else a fresh one under that name.

    ``recurrence_id`` is the run's recurrence, for a recorder outside it; by default, this
    process's own.

    The app matches a record to a workspace's row by its recurrence id, or by chat name when
    it has none, so writing this pass's facts onto another pass's record would file them under
    a run the app is not watching.
    """
    status = read_run_status(repo_root)
    recurrence_id = recurrence_id or recurrence_id_from_environ()
    if (
        status is not None
        and recorder
        and not status.is_run_of(recorder, recurrence_id)
    ):
        recorded = describe_run(status.chat_agent_name, status.recurrence_id)
        writer = describe_run(recorder, recurrence_id)
        sys.stderr.write(
            f"warning: {run_status_path(repo_root)} records {recorded}, "
            f"not {writer}; recording under {writer} instead.\n"
        )
        status = None
    if status is None:
        status = RunStatus(
            chat_agent_name=recorder,
            started_at=now(),
            updated_at=0.0,
        )
    return status


def _cmd_run_status_delegate(args: argparse.Namespace) -> int:
    repo_root = _repo_root(args).resolve()
    now = time.time
    recorder = args.chat or os.environ.get(ENV_DRI_AGENT, "")
    status = _run_status_for_recorder(repo_root, recorder, now)
    status.worker_agent_name = args.worker
    write_run_status(status, repo_root, now)
    print(f"Recorded the hand-off to worker {args.worker}.")
    return 0


def _cmd_run_status_hold(args: argparse.Namespace) -> int:
    repo_root = _repo_root(args).resolve()
    now = time.time
    recorder = args.chat or os.environ.get(ENV_DRI_AGENT, "")
    status = _run_status_for_recorder(repo_root, recorder, now)
    status.is_holding = True
    status.hold_detail = args.detail
    write_run_status(status, repo_root, now)
    print("Recorded the hold.")
    return 0


def _cmd_run_status_resume(args: argparse.Namespace) -> int:
    repo_root = _repo_root(args).resolve()
    now = time.time
    recorder = args.chat or os.environ.get(ENV_DRI_AGENT, "")
    status = _run_status_for_recorder(repo_root, recorder, now)
    status.is_holding = False
    status.hold_detail = ""
    write_run_status(status, repo_root, now)
    print("Cleared the hold.")
    return 0


PROC_DIR = Path("/proc")


def _cmd_run_status_stop_chats(args: argparse.Namespace) -> int:
    repo_root = _repo_root(args).resolve()
    now = time.time
    lead = LeadIdentity.from_environ(os.environ)
    if not lead.agent_id:
        print(
            "error: MNGR_AGENT_ID is not set, so this run cannot tell its own chat and worker "
            "from the ones to pause; run it as the update's lead.",
            file=sys.stderr,
        )
        return 1
    recorder = args.chat or os.environ.get(ENV_DRI_AGENT, "")
    status = _run_status_for_recorder(repo_root, recorder, now)
    routine_problems: list[str] = []
    if not args.agent:
        # The apply's pause holds the routines too, and they go first: a routine's run waiting on its chat is then
        # stopped as paused, not failed by the chat stopping under it. Their pause belongs to this run, whose record
        # says so.
        write_run_status(status, repo_root, now)
        routines = pause_routines(run_command, repo_root)
        for line in routines.lines:
            print(line)
        routine_problems = routines.problems
    try:
        targets = select_pause_targets(
            list_agents(run_command),
            read_background_runners(PROC_DIR),
            lead,
            args.agent,
            read_main_chat_id(repo_root),
        )
    except (AgentListingError, UnknownAgentError, MainChatPauseError) as e:
        print(f"error: {e}; no chat was paused.", file=sys.stderr)
        _print_problems(routine_problems)
        return 1
    if not targets:
        if args.agent:
            print("Nothing to pause: every agent named is already stopped.")
        else:
            print("Nothing to pause: no other chat or background agent is busy.")
        _print_problems(routine_problems)
        return 1 if routine_problems else 0

    def record(stopped: StoppedAgent) -> None:
        merge_stopped(status.stopped_agents, stopped)
        write_run_status(status, repo_root, now)

    problems = [*routine_problems, *pause(targets, run_command, stop_runner, record)]
    _print_problems(problems)
    return 1 if problems else 0


def _print_problems(problems: list[str]) -> None:
    for problem in problems:
        print(f"error: {problem}", file=sys.stderr)


def _cmd_run_status_started_by(args: argparse.Namespace) -> int:
    repo_root = _repo_root(args).resolve()
    lead = LeadIdentity.from_environ(os.environ)
    print(
        dispatched_started_by(
            repo_root,
            args.chat or lead.agent_name,
            args.chat_id or lead.chat_id,
            recurrence_id_from_environ(),
        )
        or "unknown"
    )
    return 0


def _cmd_run_status_stop_apps(args: argparse.Namespace) -> int:
    repo_root = _repo_root(args).resolve()
    now = time.time
    recorder = args.chat or os.environ.get(ENV_DRI_AGENT, "")
    status = _run_status_for_recorder(repo_root, recorder, now)

    def record(program: str, is_stopped: bool) -> None:
        if program not in status.stopped_programs:
            status.stopped_programs.append(program)
        write_run_status(status, repo_root, now)
        if is_stopped:
            print(f"Stopped {program}.")
        else:
            print(
                f"Recorded {program} as this run's to start again; its stop never answered, "
                "so whether it is down is unknown."
            )

    problems = stop_programs(args.program, record)
    for problem in problems:
        print(f"error: {problem}", file=sys.stderr)
    return 1 if problems else 0


def _cmd_run_status_resume_apps(args: argparse.Namespace) -> int:
    repo_root = _repo_root(args).resolve()
    now = time.time
    recorder = args.chat or os.environ.get(ENV_DRI_AGENT, "")
    status = _run_status_for_recorder(repo_root, recorder, now)
    if not status.stopped_programs:
        print("Nothing to start: this run's record names no app it stopped.")
        return 0

    def forget(program: str, is_started: bool) -> None:
        status.stopped_programs.remove(program)
        write_run_status(status, repo_root, now)
        if is_started:
            print(f"Started {program}.")

    problems = start_programs(list(status.stopped_programs), forget)
    for problem in problems:
        print(f"error: {problem}", file=sys.stderr)
    return 1 if problems else 0


def _cmd_run_status_resume_chats(args: argparse.Namespace) -> int:
    repo_root = _repo_root(args).resolve()
    now = time.time
    recorder = args.chat or os.environ.get(ENV_DRI_AGENT, "")
    status = _run_status_for_recorder(repo_root, recorder, now)
    problems: list[str] = []
    if not status.stopped_agents:
        print("Nothing to resume: this run's record names no paused chat or agent.")
    # An agent left stopped as idle goes through the resume, which names it for the results message.
    elif all(entry.is_restarted and entry.is_told for entry in status.stopped_agents):
        print(
            "Nothing to resume: every paused chat is running again and has been told."
        )
    else:

        def save() -> None:
            write_run_status(status, repo_root, now)

        problems = resume(
            status.stopped_agents,
            run_command,
            lambda chat_id, note: send_note(repo_root, run_command, chat_id, note),
            landed_ref=args.landed or None,
            wip_commit=args.wip_commit,
            save=save,
        )
    # The routines run again after the chats are back, so a routine's run the pause stopped finds its chat at work
    # again and waits on that turn rather than starting another.
    routines = resume_routines(run_command, repo_root)
    for line in routines.lines:
        print(line)
    problems = [*problems, *routines.problems]
    _print_problems(problems)
    return 1 if problems else 0


def _cmd_recover(args: argparse.Namespace) -> int:
    return recover(
        _repo_root(args).resolve(),
        if_stale=args.if_stale,
        grace_seconds=args.grace_seconds,
        no_restart=args.no_restart,
        runner=Runner(),
        http=HttpClient(),
    )


def build_parser() -> argparse.ArgumentParser:
    # ``--repo-root`` lives on a shared parent parser so it is accepted both
    # before and after the subcommand (an option defined only on the top-level
    # parser would reject ``update_self.py <subcommand> --repo-root X``).
    # The default must be ``SUPPRESS``, not a value: on Python < 3.13 a
    # subparser re-applies its defaults over the namespace the top-level parser
    # already filled in (bpo-9351), so a concrete default here would clobber a
    # ``--repo-root`` given before the subcommand. With ``SUPPRESS`` the
    # attribute is only set when the flag is actually passed; ``_repo_root``
    # falls back to cwd.
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--repo-root",
        type=Path,
        default=argparse.SUPPRESS,
        help="Repo root the git subcommands run in (default: cwd).",
    )
    parser = argparse.ArgumentParser(description=__doc__, parents=[common])
    sub = parser.add_subparsers(dest="command", required=True)

    fetch_parser = sub.add_parser(
        "fetch-upstream",
        help="Ensure the template upstream remote exists, unshallow if needed, and fetch "
        "tags forced -- falling back past a broken latchkey gateway rewrite for public upstreams.",
        parents=[common],
    )
    fetch_parser.add_argument(
        "--remote", default="upstream", help="Remote to fetch from (default: upstream)."
    )
    fetch_parser.add_argument(
        "--no-unshallow",
        action="store_true",
        help="Skip unshallowing a shallow clone before fetching tags.",
    )
    fetch_parser.set_defaults(func=_cmd_fetch_upstream)

    resolve_parser = sub.add_parser(
        "resolve-target", help="Resolve the update target ref.", parents=[common]
    )
    resolve_parser.add_argument(
        "--override",
        default=None,
        help="A tag, a branch of --remote (qualified to <remote>/<branch>), or "
        "any other ref to update to (default: the release the workspace's release "
        "channel is on).",
    )
    resolve_parser.add_argument(
        "--remote", default="upstream", help="Remote to read tags and branches from."
    )
    resolve_parser.add_argument(
        "--local-tags",
        action="store_true",
        help="Read already-fetched local tags instead of querying the remote.",
    )
    resolve_parser.add_argument(
        "--app-version",
        "--ceiling",
        dest="ceiling",
        default=None,
        help="The newest release the workspace may take, and the one it updates to "
        "(default: the release its release channel is on, as the workspace last "
        "read it). A ref that is not a release tag is a fault: pass --override to "
        "say what to take instead.",
    )
    resolve_parser.set_defaults(func=_cmd_resolve_target)

    classify_parser = sub.add_parser(
        "classify-merge",
        help="Split the changed files into merged, pulled-in and local-only, and classify each.",
        parents=[common],
    )
    classify_parser.add_argument(
        "--target", required=True, help="The upstream ref being merged in."
    )
    classify_parser.add_argument(
        "--local",
        default="HEAD",
        help="The local ref (default HEAD; use HEAD^1 after the merge commit).",
    )
    classify_parser.add_argument(
        "--base",
        default=None,
        help="Merge base (default: git merge-base <local> <target>).",
    )
    classify_parser.set_defaults(func=_cmd_classify_merge)

    restart_verdict_parser = sub.add_parser(
        "agent-restart-verdict",
        help="Whether the update changes what running agents' harnesses loaded at start, and what does.",
        parents=[common],
    )
    restart_verdict_parser.add_argument(
        "--before",
        required=True,
        help="The tree the running agents started from: the one the live workspace runs "
        "(footprint-ranges' update_base).",
    )
    restart_verdict_parser.add_argument(
        "--after",
        default="HEAD",
        help="The tree the apply lands (default HEAD).",
    )
    restart_verdict_parser.set_defaults(func=_cmd_agent_restart_verdict)

    ranges_parser = sub.add_parser(
        "footprint-ranges",
        help="Print the local and update commit ranges the worker reads each "
        "app's footprint over, anchored on this pass's update-self merge.",
        parents=[common],
    )
    ranges_parser.add_argument(
        "--target", required=True, help="The upstream ref this pass merged."
    )
    ranges_parser.set_defaults(func=_cmd_footprint_ranges)

    changelog_parser = sub.add_parser(
        "changelog-entries",
        help="List the target's root CHANGELOG.md section for each release newer than "
        "the base's.",
        parents=[common],
    )
    changelog_parser.add_argument("--base", required=True, help="Base ref.")
    changelog_parser.add_argument("--target", required=True, help="Target ref.")
    changelog_parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Write the listed sections' text to this file, newest first.",
    )
    changelog_parser.set_defaults(func=_cmd_changelog_entries)

    retired_parser = sub.add_parser(
        "retired-names",
        help="List the commands ([project.scripts] of every pyproject.toml) and the "
        "skill directories the target no longer has, as JSON. Reads only.",
        parents=[common],
    )
    retired_parser.add_argument("--base", required=True, help="Base ref.")
    retired_parser.add_argument("--target", required=True, help="Target ref.")
    retired_parser.set_defaults(func=_cmd_retired_names)

    pending_parser = sub.add_parser(
        "pending-rollbacks",
        help="List the rollbacks of earlier updates that nothing has undone yet, "
        "newest first: the commits to revert before merging the target.",
        parents=[common],
    )
    pending_parser.add_argument(
        "--target", required=True, help="The ref this pass merges."
    )
    pending_parser.set_defaults(func=_cmd_pending_rollbacks)

    restart_agents_parser = sub.add_parser(
        "restart-agents",
        help="Restart every chat that has ended its turn (not this pass's own, not its worker, not "
        "one this pass's resume started after the update landed, not a room) onto what the update "
        "installed, "
        "and report which were restarted, left running, failed, or kept their old agent files.",
        parents=[common],
    )
    restart_agents_parser.add_argument(
        "--chat-id",
        default="",
        help="This pass's own chat, which is left alone (default: $MINDS_CHAT_ID, else $MNGR_AGENT_ID).",
    )
    restart_agents_parser.add_argument(
        "--only-out-of-date",
        action="store_true",
        help="Restart only the chats whose agent's mngr-written files the update's mngr would rewrite.",
    )
    restart_agents_parser.set_defaults(func=_cmd_restart_agents)

    restart_self_parser = sub.add_parser(
        "restart-self",
        help="Restart this pass's own chat once its turn ends, then send it a note to confirm the "
        "restart to the user.",
        parents=[common],
    )
    restart_self_parser.add_argument(
        "--chat-id",
        default="",
        help="The chat to restart (default: $MINDS_CHAT_ID, else $MNGR_AGENT_ID).",
    )
    restart_self_parser.add_argument(
        "--reason",
        default="",
        help="What the restart picks up, in one plain line (e.g. 'Claude Code 2.1.300'); the note names it.",
    )
    restart_self_parser.add_argument(
        "--restart-report",
        default=None,
        help="The file restart-agents printed its report into; one with no report (restart-agents "
        "failed) makes the note say the other chats were not restarted.",
    )
    restart_self_parser.add_argument(
        "--wait",
        action="store_true",
        help="Wait and restart in this process (what the detached helper runs) instead of detaching one.",
    )
    restart_self_parser.set_defaults(func=_cmd_restart_self)

    bootstrap_parser = sub.add_parser(
        "bootstrap-skill",
        help="Extract the target ref's own update-self skill into a staging dir "
        "and report whether it differs from the local copy.",
        parents=[common],
    )
    bootstrap_parser.add_argument(
        "--ref",
        required=True,
        help="The resolved target ref to extract the skill from.",
    )
    bootstrap_parser.add_argument(
        "--dest",
        default=STAGING_DIR_REL,
        help=f"Staging dir the skill is extracted into (default: {STAGING_DIR_REL}).",
    )
    bootstrap_parser.set_defaults(func=_cmd_bootstrap_skill)

    stage_prose_parser = sub.add_parser(
        "stage-shared-prose",
        help="Stage the prose outside the skill's own directory that the flow "
        "reads, from the release being updated to, beside the staged skill.",
        parents=[common],
    )
    stage_prose_parser.add_argument(
        "--ref",
        required=True,
        help="The resolved target ref, as given to bootstrap-skill.",
    )
    stage_prose_parser.add_argument(
        "--dest",
        default=STAGING_DIR_REL,
        help=f"Staging dir bootstrap-skill staged into (default: {STAGING_DIR_REL}).",
    )
    stage_prose_parser.set_defaults(func=_cmd_stage_shared_prose)

    bridge_parser = sub.add_parser(
        "bridge-history",
        help="Graft a workspace that predates the template's history rewrite onto "
        "the target's history while they share no commit; drop the graft after.",
        parents=[common],
    )
    bridge_mode = bridge_parser.add_mutually_exclusive_group(required=True)
    bridge_mode.add_argument("--ref", help="The resolved target ref.")
    bridge_mode.add_argument(
        "--drop",
        action="store_true",
        help="Only remove a graft this subcommand recorded, whatever the histories.",
    )
    bridge_parser.add_argument(
        "--state",
        default=DEFAULT_STATE_PATH,
        help=f"Where the graft is recorded (default: {DEFAULT_STATE_PATH}).",
    )
    bridge_parser.set_defaults(func=_cmd_bridge_history)

    machine_parser = sub.add_parser(
        "update-machine",
        help="Ask the workspace's machine for the doorway the release names, before "
        "the update changes anything in the workspace; a machine that does not take "
        "it ends the run, with the reason recorded and printed.",
        parents=[common],
    )
    machine_parser.add_argument(
        "--ref",
        required=True,
        help="The resolved target ref, whose system/config/doorway.toml names the version.",
    )
    machine_parser.set_defaults(func=_cmd_update_machine)

    apply_parser = sub.add_parser(
        "apply",
        help="Land a prepared merge and make the live workspace consistent with "
        "it: one atomic, idempotent, rollback-on-failure motion (merge, "
        "snapshots, env refresh, provisioner, build, pre-flight, restart, "
        "probes, ledger, env-converge).",
        parents=[common],
    )
    apply_parser.add_argument(
        "--merge-ref",
        required=True,
        help="The worker branch / prepared merge commit to land.",
    )
    apply_parser.add_argument(
        "--ff-only",
        action="store_true",
        help="Require a fast-forward landing (the update-self flow; the worker "
        "branched off this HEAD). Default is an ordinary merge "
        "(the careful flow for a critical app).",
    )
    apply_parser.add_argument(
        "--worker-tree",
        default=None,
        metavar="PATH",
        help="The worker's checkout, whose already-built bundles (the artifacts "
        "the worker validated) are installed as-is when every app's is there and "
        "verified against the merged source; a live build is the fallback.",
    )
    apply_parser.add_argument(
        "--target-ref",
        default=None,
        help="The release this update lands (update-self mode, which requires "
        "--ff-only): enables the VERSION_HISTORY.md ledger entry and the post-success "
        "`env-converge upgrade`, refuses a merge ref that still carries a "
        "rollback of an earlier update it has not reverted, and first asks the "
        "workspace's machine for the doorway the release names, as update-machine does.",
    )
    apply_parser.add_argument(
        "--keep-rollback-point",
        action="store_true",
        help="Keep the pre-apply copies and record what the apply touched (the "
        "careful flow for a critical app): the shell raises a notice offering "
        "the previous version back until a person confirms the update, and the "
        "next apply replaces the point.",
    )
    apply_parser.add_argument(
        "--pass-scope",
        type=Path,
        default=None,
        help="The harden pass's scope file (`app-manifest pass-scope`), with "
        "--keep-rollback-point: the rollback point records its apps and services "
        "and the programs its wiring names, so a rollback restarts them too.",
    )
    apply_parser.set_defaults(func=_cmd_apply)

    rollback_parser = sub.add_parser(
        "rollback-last",
        help="Take the kept rollback point back: forward-revert the merge, restore "
        "the copies, restart only the touched programs, and record the outcome in "
        "the notice.",
        parents=[common],
    )
    rollback_parser.set_defaults(func=_cmd_rollback_last)

    confirm_parser = sub.add_parser(
        "confirm-last",
        help="Close the notice: drop the rollback-point record, and the kept copies "
        "with it unless a rollback already ran on the point (it discarded them if it "
        "worked, and kept them for an agent if it did not).",
        parents=[common],
    )
    confirm_parser.set_defaults(func=_cmd_confirm_last)

    recover_parser = sub.add_parser(
        "recover",
        help="Roll back an interrupted apply from its marker (dependency-free: "
        "git restore + snapshot copies).",
        parents=[common],
    )
    recover_parser.add_argument(
        "--if-stale",
        action="store_true",
        help="Unattended guard (boot/cron): act only when the marker's process "
        "is dead and the marker is older than the grace period; silently "
        "exit 0 in every normal state.",
    )
    recover_parser.add_argument(
        "--grace-seconds",
        type=float,
        default=DEFAULT_RECOVER_GRACE_SECONDS,
        help="How long a marker must have gone without an update before "
        "--if-stale acts (default: %(default)s).",
    )
    recover_parser.add_argument(
        "--no-restart",
        action="store_true",
        help="Boot path: restore disk state only, without service restarts or "
        "health probes (services boot fresh from the restored state).",
    )
    recover_parser.set_defaults(func=_cmd_recover)

    run_status_parser = sub.add_parser(
        "run-status",
        help="Record this run for the Imbue Studio app (data/.state/update-apply/run.json).",
        parents=[common],
    )
    run_status_sub = run_status_parser.add_subparsers(
        dest="run_status_command", required=True
    )
    start_parser = run_status_sub.add_parser(
        "start",
        help="Record that a run has begun, replacing the previous run's record but keeping "
        "the chats it paused and has not brought back.",
        parents=[common],
    )
    start_parser.add_argument(
        "--chat",
        default="",
        help=f"This run's chat agent name (default: ${ENV_DRI_AGENT}).",
    )
    start_parser.add_argument(
        "--started-by",
        choices=STARTED_BY_VALUES,
        default=None,
        help="How the run was started (default: what the app's last dispatch recorded "
        "for this chat, else nothing).",
    )
    start_parser.set_defaults(func=_cmd_run_status_start)
    verdict_parser = run_status_sub.add_parser(
        "verdict",
        help="Record the run's one terminal verdict onto the current record.",
        parents=[common],
    )
    verdict_parser.add_argument(
        "verdict",
        choices=RUN_VERDICTS,
        help="How the run ended.",
    )
    verdict_parser.add_argument(
        "--chat",
        default="",
        help=f"This run's chat agent name (default: ${ENV_DRI_AGENT}).",
    )
    verdict_parser.add_argument(
        "--detail",
        default="",
        help="One plain-language line for the Imbue Studio app's modal.",
    )
    verdict_parser.add_argument(
        "--resulting-ref",
        default="",
        help="The ref the workspace is on now (success verdicts).",
    )
    verdict_parser.add_argument(
        "--recurrence-id",
        default=None,
        help="The recurrence of the run this verdict is for, from a recorder outside it (the "
        "template's update dispatcher): a record of another recurrence is left as it is and the "
        "command exits 1, and a record with no recurrence id is matched by --chat.",
    )
    verdict_parser.add_argument(
        "--in-place-compatible-ref",
        default="",
        help="On REFUSED/NEEDS_RECREATION: the newest ref that could still be "
        "applied in place, when one exists.",
    )
    verdict_parser.set_defaults(func=_cmd_run_status_verdict)
    delegate_parser = run_status_sub.add_parser(
        "delegate",
        help="Record the background worker this run has handed its work to, so "
        "the app reads the worker's liveness while this chat waits on it.",
        parents=[common],
    )
    delegate_parser.add_argument(
        "worker",
        help="The worker agent's name (as `mngr list` shows it).",
    )
    delegate_parser.add_argument(
        "--chat",
        default="",
        help=f"This run's chat agent name (default: ${ENV_DRI_AGENT}).",
    )
    delegate_parser.set_defaults(func=_cmd_run_status_delegate)
    hold_parser = run_status_sub.add_parser(
        "hold",
        help="Record that the run has stopped to ask the user something, and what.",
        parents=[common],
    )
    hold_parser.add_argument(
        "--chat",
        default="",
        help=f"This run's chat agent name (default: ${ENV_DRI_AGENT}).",
    )
    hold_parser.add_argument(
        "--detail",
        default="",
        help="One plain-language line naming what the run is waiting on.",
    )
    hold_parser.set_defaults(func=_cmd_run_status_hold)
    resume_parser = run_status_sub.add_parser(
        "resume",
        help="Clear the hold: the user answered and the run is moving again.",
        parents=[common],
    )
    resume_parser.add_argument(
        "--chat",
        default="",
        help=f"This run's chat agent name (default: ${ENV_DRI_AGENT}).",
    )
    resume_parser.set_defaults(func=_cmd_run_status_resume)
    stop_chats_parser = run_status_sub.add_parser(
        "stop-chats",
        help="Pause the workspace's routines and the other chats and background agents "
        "that are busy (or only the agents named), recording each so resume-chats brings it "
        "back. A busy main chat is only interrupted: the chat app starts it again as soon as "
        "it stops.",
        parents=[common],
    )
    stop_chats_parser.add_argument(
        "--agent",
        action="append",
        default=[],
        metavar="NAME",
        help="Pause this chat or background agent whatever it is doing (to free memory); "
        "repeatable, and refused for the main chat. One idle when paused stays stopped "
        "through the resume. Without it, the routines and every busy one are paused.",
    )
    stop_chats_parser.add_argument(
        "--chat",
        default="",
        help=f"This run's chat agent name (default: ${ENV_DRI_AGENT}).",
    )
    stop_chats_parser.set_defaults(func=_cmd_run_status_stop_chats)
    resume_chats_parser = run_status_sub.add_parser(
        "resume-chats",
        help="Start every agent stop-chats paused again and send each chat concerned the "
        "resume note, leaving one that was idle when paused stopped, then let the routines "
        "run again; safe to re-run.",
        parents=[common],
    )
    resume_chats_parser.add_argument(
        "--landed",
        default="",
        metavar="REF",
        help="The release the apply landed; leave it out when the update did not land.",
    )
    resume_chats_parser.add_argument(
        "--wip-commit",
        default="",
        metavar="SHA",
        help="The commit holding the workspace's uncommitted work, when this run made one.",
    )
    resume_chats_parser.add_argument(
        "--chat",
        default="",
        help=f"This run's chat agent name (default: ${ENV_DRI_AGENT}).",
    )
    resume_chats_parser.set_defaults(func=_cmd_run_status_resume_chats)
    started_by_parser = run_status_sub.add_parser(
        "started-by",
        help="Print how the app started this run: scheduled, immediate, or unknown.",
        parents=[common],
    )
    started_by_parser.add_argument(
        "--chat",
        default="",
        help=f"This run's chat agent name (default: ${ENV_DRI_AGENT}).",
    )
    started_by_parser.add_argument(
        "--chat-id",
        default="",
        help="This run's chat id (default: $MINDS_CHAT_ID, else $MNGR_AGENT_ID). "
        "Either identifier matching the dispatch settles it, since a rename makes "
        "the name stale under a live chat.",
    )
    started_by_parser.set_defaults(func=_cmd_run_status_started_by)
    stop_apps_parser = run_status_sub.add_parser(
        "stop-apps",
        help="Stop these apps' supervisord programs to free memory, recording each so "
        "resume-apps starts it again.",
        parents=[common],
    )
    stop_apps_parser.add_argument(
        "program",
        nargs="+",
        help="The supervisord program of an app the workspace's memory listing shows.",
    )
    stop_apps_parser.add_argument(
        "--chat",
        default="",
        help=f"This run's chat agent name (default: ${ENV_DRI_AGENT}).",
    )
    stop_apps_parser.set_defaults(func=_cmd_run_status_stop_apps)
    resume_apps_parser = run_status_sub.add_parser(
        "resume-apps",
        help="Start every app stop-apps stopped; safe to re-run, and a no-op when none "
        "was stopped.",
        parents=[common],
    )
    resume_apps_parser.add_argument(
        "--chat",
        default="",
        help=f"This run's chat agent name (default: ${ENV_DRI_AGENT}).",
    )
    resume_apps_parser.set_defaults(func=_cmd_run_status_resume_apps)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except (
        CeilingNotReleasedError,
        ChannelVersionUnavailableError,
        NoUpdateTargetError,
        ApplyPreconditionError,
        HistoryBridgeError,
        UpstreamFetchError,
    ) as e:
        # These carry the "why you cannot update right now" explanation the lead
        # relays to the user, so print the message alone: a traceback would bury it
        # and read as a crash rather than a refusal.
        print(f"error: {e}", file=sys.stderr)
        return 1
    except subprocess.CalledProcessError as e:
        print(f"error: git command failed: {e}", file=sys.stderr)
        return 1


def shed_protection_target(argv: Sequence[str]) -> Path | None:
    """The repo root to band for when ``argv`` names apply/recover, else None.

    Only those two band themselves: they are the motions that can be
    interrupted half-way through replacing what the workspace runs, and the
    ones holding the only copies of what it ran before. A crude parse rather
    than argparse, because banding must happen before ``main`` does anything.
    """
    tokens = list(argv)
    repo_root = Path.cwd()
    subcommand: str | None = None
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if token == "--repo-root" and index + 1 < len(tokens):
            repo_root = Path(tokens[index + 1])
            index += 2
            continue
        if token.startswith("--repo-root="):
            repo_root = Path(token.split("=", 1)[1])
            index += 1
            continue
        if subcommand is None and not token.startswith("-"):
            subcommand = token
        index += 1
    if subcommand in ("apply", "recover", "rollback-last"):
        return repo_root
    return None
