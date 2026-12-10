"""Deterministic helpers for pulling an old Imbue Studio workspace into this one.

The migration is mostly agent judgement -- deciding what a user-authored file
*means* in the new tree, whether a migrated app actually shows the user's own
data, which of two colliding ports to keep. This script owns the parts that are
mechanical, and therefore belong in tested code rather than agent prose. Every
subcommand prints JSON on stdout.

Source inspection (each reaches the old workspace over the brokered SSH session,
so all of these take the ``--ssh-*`` options):

``detect-layout``
    Classify the source tree as pre-declutter or current-layout by inspecting it,
    and report the roots (repo checkout, mngr host dir, worktrees) that follow
    from that. The version range is context, not the test: a pre-0.3.9 workspace
    has no version marker on disk at all.

``baseline-diff``
    Resolve the source's own template base -- named by the NEWEST first-parent
    template-state marker (an ``update-self:`` merge's upstream parent, or the
    ``Initial workspace commit``) -- and diff the source's checked-out tree
    against it. That yields what the user authored in that workspace and
    excludes template-version drift by construction. No resolvable base means no
    automation.

``list-agents``
    Enumerate the source's agents from ``<host_dir>/agents/*/data.json`` and
    ``<host_dir>/preserved/`` with each one's harness, account and work dir,
    and map each to the sessions it resumes: a claude agent's JSONLs via
    ``claude_session_id_history``, a codex agent's rollout via
    ``codex_root_session``. A deleted agent is read from its archive's
    preservation manifest (an older archive's ``data.json``; the oldest carry
    neither, and are read from the archive's ``<name>--<agent id>`` folder
    name), counted in ``deleted_count``, and listed with a reason it is not
    recreated. Neither names a folder, so such an agent's work dir is empty.

``classify-branches``
    Split the source's ``mngr/*`` branches into merged (tip already reachable
    from the checked-out branch) and unmerged (carrying work the migrated tree
    does not contain).

``list-ports`` / ``list-jobs``
    The source's registered app ports (registry file + supervisord program
    blocks) and its scheduled-job entries, with each job command path-rewritten
    for this workspace.

``state-entries``
    Sort the top-level entries of the source's ``data/.state/``: the owner's
    choices the data copy brings over, the old machine's own state it leaves
    behind, and any other entry, which the copy leaves behind too and the
    user decides on.

``audit-scan``
    Grep named source files for latchkey call sites, AI-integration call sites,
    hard-coded legacy paths, and references to retired skills.

Copying from the source (over the same SSH session, so it takes the
``--ssh-*`` options too):

``copy-data``
    Copy the source's data tree into this workspace's checkout, leaving out its
    per-workspace secrets (its backup, tunnel and published-share identity), its
    agents' run state, and all of its machine state but what the user chose and
    what their routines have run (``state-entries`` sorts it). Keeps every file
    already here, and reports the ones it kept whose contents differ on the
    source.

Local (no SSH):

``map-paths``
    Map legacy repo-relative paths onto their current-layout counterparts,
    flagging the ones that are genuinely ambiguous rather than guessing.

``rewrite-refs``
    Rewrite legacy path references inside already-migrated files, reporting every
    substitution it made.

``recreate-agents``
    Recreate each enumerated agent here via ``mngr create --type <harness>
    --template chat --adopt <session.jsonl>``, bound to the account it ran on
    and in the folder it worked in, and stop it, so its full history renders in
    a tab and a message revives it. Idempotent: already-recreated agents are
    skipped.

``restore-desktops``
    Read the source's desktops off it (the shell's own state files, staged under
    the checkpoint dir) and import them into this workspace's shell: every
    desktop with its shortcuts and windows, each visitor's own desktop, and each
    person's arrangement, which every browser of theirs takes up on its first
    arrival here. A chat's window follows the chat recreated from it (the
    recreate-agents ledger); a window or shortcut of something not here is left
    behind and named.

Deliberately NOT scripted: deciding an ambiguous path mapping, judging whether a
rewritten skill still means what it meant, semantic porting of template-file
edits, and the verification checklist. Those need open-ended reading, and a
helper that pretended to cover them would give the agent false confidence -- so
an incomplete or ambiguous result is reported as such and handed back to prose.

The git/ssh/mngr-touching subcommands are thin wrappers over the pure functions
below, which carry all the logic and are covered by ``migrate_workspace_test.py``.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import Mapping, NamedTuple, Sequence

from agents_shared import resolve_template_base
from update_self_skill import user_package_migration, user_packages
from workspace_layout.state_names import (
    DESKTOP_STATE_FILE_GLOBS,
    DESKTOP_STATE_FILENAMES,
)

# The old workspace could not be reached at all (host offline, or -- most often
# in a long pass -- an expired SSH grant). Distinct from a generic failure so the
# worker can re-broker the grant and retry rather than reporting stuck.
EXIT_SSH_UNREACHABLE = 3

# The source has no resolvable template base, so the baseline diff -- the one
# conclusive mechanism the automated flow rests on -- cannot be computed.
EXIT_NO_TEMPLATE_BASE = 4


# Source layout detection

LAYOUT_PRE_DECLUTTER = "pre-declutter"
LAYOUT_CURRENT = "current"
LAYOUT_UNKNOWN = "unknown"


class SourceRoots(NamedTuple):
    """Where the source workspace keeps its checkout, mngr state, and worktrees.

    ``layout`` is one of :data:`LAYOUT_PRE_DECLUTTER`, :data:`LAYOUT_CURRENT`, or
    :data:`LAYOUT_UNKNOWN`; ``reason`` names the evidence, so an unknown verdict
    is explainable rather than just unhelpful.
    """

    layout: str
    repo_root: str
    host_dir: str
    worktrees_dir: str
    reason: str


_PRE_DECLUTTER_ROOTS = SourceRoots(
    layout=LAYOUT_PRE_DECLUTTER,
    repo_root="/mngr/code",
    host_dir="/mngr",
    worktrees_dir="/mngr/worktree",
    reason="",
)
_CURRENT_ROOTS = SourceRoots(
    layout=LAYOUT_CURRENT,
    repo_root="/home/user/workspace",
    host_dir="/home/user/.mngr",
    worktrees_dir="/home/user/worktrees",
    reason="",
)


def detect_layout(existing_paths: Sequence[str]) -> SourceRoots:
    """Classify the source layout from which of a probe set of paths exist.

    ``existing_paths`` is the subset of :data:`LAYOUT_PROBE_PATHS` that the
    source actually has. The test is the tree itself, never a version string: the
    reorganization shipped in no ``minds-v*`` tag, and a 0.3.8 workspace carries
    no version marker on disk (``VERSION_HISTORY.md`` only appeared between 0.3.8
    and 0.3.9). Ambiguous or unrecognized evidence returns
    :data:`LAYOUT_UNKNOWN` -- the flow stops and asks rather than migrating from
    a tree it cannot describe.
    """
    present = set(existing_paths)
    is_current = "/home/user/workspace/system" in present
    is_pre = "/mngr/code/runtime" in present or "/mngr/code/supervisord.conf" in present
    if is_current and not is_pre:
        return _CURRENT_ROOTS._replace(
            reason="/home/user/workspace/system exists: the current three-way system/ layout"
        )
    if is_pre and not is_current:
        return _PRE_DECLUTTER_ROOTS._replace(
            reason="the repo root is /mngr/code with a runtime/ directory and a root supervisord.conf"
        )
    if is_current and is_pre:
        return _CURRENT_ROOTS._replace(
            layout=LAYOUT_UNKNOWN,
            reason="both layouts' markers are present; the source tree is mid-migration or hand-edited",
        )
    return _CURRENT_ROOTS._replace(
        layout=LAYOUT_UNKNOWN,
        reason="neither layout's markers are present; this may not be an Imbue Studio workspace checkout",
    )


# The paths whose existence decides the layout. Probed in one batched remote
# call (see ``_cmd_detect_layout``) rather than one round trip each.
LAYOUT_PROBE_PATHS: tuple[str, ...] = (
    "/home/user/workspace/system",
    "/home/user/workspace/data",
    "/mngr/code/runtime",
    "/mngr/code/supervisord.conf",
)


# Legacy path mapping


class PathMapping(NamedTuple):
    """One legacy path resolved onto the current layout.

    ``new_path`` is the mapping's best answer and ``rule`` the prefix that
    produced it. ``alternatives`` is non-empty exactly when the mapping is
    **ambiguous** -- the old tree collapsed a distinction the new one makes, so
    the answer depends on what the file *is*, which only reading it can settle.
    An ambiguous mapping is a question for the agent, not a result to apply.
    """

    old_path: str
    new_path: str
    rule: str
    alternatives: tuple[str, ...]

    @property
    def is_ambiguous(self) -> bool:
        return bool(self.alternatives)


# Legacy repo-relative prefix -> current repo-relative prefix. Matched
# longest-prefix-first, so the per-package entries below win over the bare
# ``libs/`` and ``runtime/`` fallbacks. A trailing slash means "directory
# prefix"; an entry without one matches that exact path only.
LEGACY_PATH_MAP: Mapping[str, str] = {
    # The runtime/ + uploads/ state tree became the data/ scheme.
    "runtime/memory/": "data/memories/",
    "runtime/tickets/": "data/.tickets/",
    "runtime/harden/": "data/.tasks/",
    "runtime/secrets/": "data/.secrets/",
    "runtime/oom_priority/": "data/.state/oom_priority/",
    "runtime/applications.toml": "data/.state/apps.toml",
    "runtime/backup.toml": "data/system/backup.toml",
    "uploads/": "data/uploads/",
    "github_sync.toml": "data/system/github_sync.toml",
    # Root files that moved under system/ or docs/.
    "parent.toml": "system/config/parent.toml",
    "skills-lock.json": ".agents/skills-lock.json",
    "VERSION_HISTORY.md": "docs/VERSION_HISTORY.md",
    "supervisord.conf": "system/supervisord.conf",
    "Dockerfile": "system/Dockerfile",
    "style_guide.md": "docs/system/style_guide.md",
    "test_meta_ratchets.py": "system/test_meta_ratchets.py",
    "test_mngr_template_stacking.py": "system/test_mngr_template_stacking.py",
    "scripts/": "system/scripts/",
    "blueprint/": "docs/system/blueprint/",
    "specs/": "docs/system/specs/",
    "dev/changelog/": "system/changelog/",
    "changelog/": "system/changelog/",
    "vendor/": "system/vendor/",
    # The built-in packages, split three ways out of the old flat libs/.
    "apps/system_interface/": "system/apps/system_interface/",
    "libs/app_watcher/": "system/services/app_watcher/",
    "libs/bootstrap/": "system/libs/bootstrap/",
    "libs/browser/": "system/apps/screen/",
    "libs/cloudflare_tunnel/": "system/services/cloudflare_tunnel/",
    "libs/github_sync/": "system/libs/github_sync/",
    "libs/host_backup/": "system/services/host_backup/",
    "libs/mngr_cli_contract/": "system/libs/mngr_cli_contract/",
    "libs/oom_priority/": "system/services/oom_priority/",
    "libs/tk_command_parsing/": "system/libs/tk_command_parsing/",
}

# The two prefixes the old tree overloaded. ``libs/<pkg>`` held apps, background
# services, and support libraries alike; ``runtime/<name>`` held per-app data,
# per-skill state, machine state, and flow scratch. The new tree distinguishes
# all of those, so the mapping depends on what the thing *is* -- these produce a
# best guess plus the real alternatives, flagged ambiguous.
_AMBIGUOUS_PREFIXES: Mapping[str, tuple[str, ...]] = {
    "libs/": ("system/apps/", "system/services/", "system/libs/"),
    "runtime/": ("data/.apps/", "data/.skills/", "data/.state/"),
}


def _normalize_repo_relative(path: str) -> str:
    """Strip leading ``./`` segments and any leading ``/`` from a repo-relative path.

    Deliberately not ``lstrip("./")``, which strips *characters* and would turn
    ``.agents/skills/x`` into ``agents/skills/x``.
    """
    normalized = path
    while normalized.startswith("./"):
        normalized = normalized[2:]
    return normalized.lstrip("/")


def map_legacy_path(old_path: str) -> PathMapping:
    """Map one legacy repo-relative path onto the current layout.

    Longest matching prefix wins. A path already in the current layout (or with
    no legacy counterpart) maps to itself with an empty ``rule``. A path under an
    overloaded legacy prefix (see :data:`_AMBIGUOUS_PREFIXES`) comes back with
    ``alternatives`` populated: the first alternative is the best guess and the
    caller must decide, not apply.
    """
    normalized = _normalize_repo_relative(old_path)
    for prefix in sorted(LEGACY_PATH_MAP, key=len, reverse=True):
        if prefix.endswith("/"):
            if normalized.startswith(prefix):
                new = LEGACY_PATH_MAP[prefix] + normalized[len(prefix) :]
                return PathMapping(old_path, new, prefix, ())
        elif normalized == prefix:
            return PathMapping(old_path, LEGACY_PATH_MAP[prefix], prefix, ())
    for prefix, alternatives in _AMBIGUOUS_PREFIXES.items():
        if normalized.startswith(prefix):
            remainder = normalized[len(prefix) :]
            candidates = tuple(alt + remainder for alt in alternatives)
            return PathMapping(old_path, candidates[0], prefix, candidates)
    return PathMapping(old_path, normalized, "", ())


# Absolute roots that moved wholesale with the user-data layout, including the
# old image's ``/code`` and ``/worktree`` safety-net symlinks.
LEGACY_ABSOLUTE_MAP: tuple[tuple[str, str], ...] = (
    ("/mngr/code", "/home/user/workspace"),
    ("/mngr/worktree", "/home/user/worktrees"),
    ("/mngr", "/home/user/.mngr"),
    ("/code", "/home/user/workspace"),
    ("/worktree", "/home/user/worktrees"),
)

# The absolute repo roots a legacy reference can be qualified by, and the one it
# becomes. A repo-relative move has to be applied at both forms -- bare
# (``runtime/memory/x``) and root-qualified (``/mngr/code/runtime/memory/x``) --
# because the boundary rule that keeps ``runtime/`` from matching inside
# ``data/runtime/`` also keeps it from matching after a repo root.
_LEGACY_REPO_ROOTS: tuple[str, ...] = ("/mngr/code", "/code")
CURRENT_REPO_ROOT = "/home/user/workspace"


class Substitution(NamedTuple):
    """One rewrite the reference rewriter made, for its report."""

    line_number: int
    old_text: str
    new_text: str


def _boundaried(literal: str) -> re.Pattern[str]:
    """Match ``literal`` only where it starts a real path token.

    The lookbehind rejects an adjoining word character, ``/``, ``.``, or ``-``, so
    ``runtime/`` never matches inside ``myruntime/`` or ``data/runtime/`` (the
    latter already being a current-layout path). A literal that does *not* end in
    ``/`` additionally needs a trailing boundary, or ``/code`` would rewrite
    ``/coder``; a directory prefix needs none, since the ``/`` is the boundary and
    a lookahead would reject the very thing it prefixes.
    """
    trailing = "" if literal.endswith("/") else r"(?![\w-])"
    return re.compile(rf"(?<![\w./-]){re.escape(literal)}{trailing}")


def _rewrite_rules() -> list[tuple[str, str]]:
    """Build the ordered (legacy, current) literal pairs the rewriter applies.

    Three forms per repo-relative move -- root-qualified, bare-with-slash, and
    bare-without-slash -- plus the absolute-root moves, all sorted longest
    literal first so a specific rule always beats the generic one it sits inside
    (``/mngr/code/runtime/tickets/`` before ``/mngr/code`` before ``/mngr``).

    The no-slash form is generated only for a **multi-segment** legacy key. A
    single-segment one would produce a bare-word rule (``changelog``,
    ``scripts``, ``uploads``) that fires on ordinary English prose, whereas
    ``runtime/memory`` or ``dev/changelog`` is unambiguously a path.
    """
    rules: list[tuple[str, str]] = []
    for old, new in LEGACY_PATH_MAP.items():
        for root in _LEGACY_REPO_ROOTS:
            rules.append((f"{root}/{old}", f"{CURRENT_REPO_ROOT}/{new}"))
        rules.append((old, new))
        stem = old.rstrip("/")
        if old.endswith("/") and "/" in stem:
            for root in _LEGACY_REPO_ROOTS:
                rules.append(
                    (f"{root}/{stem}", f"{CURRENT_REPO_ROOT}/{new.rstrip('/')}")
                )
            rules.append((stem, new.rstrip("/")))
    rules.extend(LEGACY_ABSOLUTE_MAP)
    return sorted(rules, key=lambda rule: len(rule[0]), reverse=True)


def rewrite_legacy_references(text: str) -> tuple[str, list[Substitution]]:
    """Rewrite legacy absolute and repo-relative path references in ``text``.

    Applies the absolute-root moves and the unambiguous entries of
    :data:`LEGACY_PATH_MAP` (see :func:`_rewrite_rules` for the forms and their
    ordering). The ambiguous prefixes are deliberately left alone, since picking
    one silently is exactly the false confidence this script must not
    manufacture. Returns the rewritten text and one :class:`Substitution` per
    change, so every rewrite can be reported rather than applied invisibly.
    """
    rules = _rewrite_rules()
    substitutions: list[Substitution] = []
    rewritten_lines: list[str] = []
    for line_number, line in enumerate(text.splitlines(keepends=True), 1):
        updated = line
        for old, new in rules:
            # A function replacement, not a template string, so nothing in the
            # destination path is read as a backreference.
            replaced = _boundaried(old).sub(lambda _match, new=new: new, updated)
            if replaced != updated:
                substitutions.append(Substitution(line_number, old, new))
                updated = replaced
        rewritten_lines.append(updated)
    return "".join(rewritten_lines), substitutions


# Template base resolution

# The template-base rule is shared with publish-template and
# update-published-template, so it lives in ``agents_shared.resolve_template_base``;
# this module applies it to the source's log, which it reads over SSH.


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


# Branch classification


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


# The data tree's per-workspace secrets

# The files under the data tree's secrets directory that are identity minted
# for one workspace rather than user content, so the copy must leave them
# behind: a backup repository keyed by the old workspace's own random password
# (the credentials in use, those of a setup it had not finished, and every copy
# it kept aside, any of which this workspace's own backup setup would otherwise
# install as its own), a tunnel minted per agent id, and the published share's
# whole identity (its relay materials, auth label, gateway signing key, grants
# document, grantee identities, TLS material, and the visiting-agent registry).
# Copying any of the share files would make this workspace present the old
# one's hostname and certificate and have two machines claim one share.
DATA_SECRETS_EXCLUDED_FROM_COPY = (
    "restic.env",
    "restic.env.*",
    "cloudflare_tunnel.env",
    "share.env",
    "share_auth_label",
    "share_gateway_signing_key",
    "share_grants.toml",
    "share_grants.toml.lock",
    "share_identities.json",
    "share_tls/",
    "agent_access/",
)

# The secrets directory under each layout's data root (``data/`` here,
# ``runtime/`` on a pre-declutter source).
_SECRETS_DIR_BY_LAYOUT = {LAYOUT_CURRENT: ".secrets", LAYOUT_PRE_DECLUTTER: "secrets"}

# The data root under each layout's repo root.
_DATA_DIR_BY_LAYOUT = {LAYOUT_CURRENT: "data", LAYOUT_PRE_DECLUTTER: "runtime"}

# The machine state under each layout's data root (``data/.state/`` here; a
# pre-declutter source has none).
_STATE_DIR_BY_LAYOUT = {LAYOUT_CURRENT: ".state"}

# What comes over of the source's machine state, relative to that directory; a
# trailing slash names a directory brought whole. The directory holds what a
# program keeps about its machine and can rebuild, or must not outlive it, so
# nothing else in it is copied, whichever program wrote it: this workspace's
# programs would read the source's record of its backup setup, its initial
# data, its update runs or its share as their own. The exceptions are what the
# user chose and what their routines have run: the timezone and whether the
# owner chose it, the update settings, the version they skipped and the update
# rows they dismissed, each routine's switch and schedule with its run history,
# the history of the scheduled jobs routines were made from (``routines
# migrate-cron`` reads it), what the owner allowed the caretaker to do, with
# its logs, and the picture, tour and gauge they chose in the shell.
STATE_CARRIED = (
    "user_timezone",
    "user_timezone_source",
    "update-apply/settings.json",
    "update-apply/skipped-target.json",
    "update-apply/dismissals.json",
    "routines/",
    "jobs/",
    "caretaker/",
    "system_interface/avatar_selection.json",
    "system_interface/tour.json",
    "system_interface/resource_gauge_state.json",
)

# The top-level entries of the machine state known to be the old machine's own. An entry in neither list is
# one nobody has sorted: the copy leaves it behind too, and ``state-entries`` hands it to the user to decide.
STATE_LEFT_BEHIND = frozenset(
    {
        "README.md",
        "agent_access",
        "app_install",
        "app_sync",
        "apps.toml",
        "backup_setup",
        "browser-fleet.json",
        "chat",
        "cron.d",
        "datalib-app",
        "disk_ballast",
        "getting-started",
        "initial_chat_created",
        "initial_data",
        "isolated-instances",
        "last-restic-prune",
        "last-slow-backup-notice",
        "onboarding_activity",
        "oom_priority",
        "owner_exec_inner.toml",
        "presence",
        "profile",
        "screen",
        "share",
        "share_domain",
        "share_gateway",
        "system-monitor",
        "system_interface",
        "terminal",
        "update-apply",
        "update-self",
        "welcome",
        "workspace_main_branch_initialized",
    }
)

# What of a carried directory is the machine's all the same: the routines'
# locks, and the day their housekeeping last ran.
_STATE_CARRIED_EXCEPT = ("routines/**.lock", "routines/housekeeping.json")


def _state_rsync_filter_args(state_dir: str) -> list[str]:
    """The flags that bring ``STATE_CARRIED`` and nothing else of ``state_dir``.

    rsync takes the first rule that matches a path, so each carried name is
    included ahead of the rule that excludes its siblings.
    """
    flags = [f"--exclude=/{state_dir}/{path}" for path in _STATE_CARRIED_EXCEPT]
    partly_carried: list[str] = []
    for path in STATE_CARRIED:
        parent, is_nested, _ = path.rstrip("/").partition("/")
        if is_nested and parent not in partly_carried:
            partly_carried.append(parent)
            flags.append(f"--include=/{state_dir}/{parent}/")
        flags.append(f"--include=/{state_dir}/{path}")
    flags.extend(f"--exclude=/{state_dir}/{parent}/*" for parent in partly_carried)
    flags.append(f"--exclude=/{state_dir}/*")
    return flags


class StateEntries(NamedTuple):
    """The source's machine-state entries, sorted: what comes over, what stays, and what the user decides."""

    carried: tuple[str, ...]
    left_behind: tuple[str, ...]
    unclassified: tuple[str, ...]


def _top_level(path: str) -> str:
    return path.split("/", 1)[0]


def classify_state_entries(names: Sequence[str]) -> StateEntries:
    """Sort the top-level entries of the source's machine-state directory.

    A lock file is the old machine's. An entry only some of whose contents come over (``update-apply``) is
    both: the carried paths under it are listed as carried, and the entry as left behind.
    """
    present = {name.rstrip("/") for name in names if name.strip()}
    carried = tuple(path for path in STATE_CARRIED if _top_level(path) in present)
    carried_tops = {_top_level(path) for path in carried}
    left_behind = tuple(
        sorted(
            name
            for name in present
            if name in STATE_LEFT_BEHIND or name.endswith(".lock")
        )
    )
    unclassified = tuple(
        sorted(name for name in present - set(left_behind) - carried_tops)
    )
    return StateEntries(
        carried=carried, left_behind=left_behind, unclassified=unclassified
    )


# What the source's agents kept of their own runs, relative to its data root: the scratch of
# the flows whose single-flight checks would find it here and take it for a run in flight
# (an update's, this migration's own), the task files and reports of its background workers
# and harden passes (each naming an agent and a branch of the old workspace), the worktrees
# of its careful app edits (a git worktree is bound to the repository it was made in), the
# background commands its chats started, and every
# step record -- the progress markers private to the chat turn that made them, which a
# recreated chat would be reminded of as its own open work. The owner's regular tickets come
# over.
_RUN_STATE_EXCLUDED_BY_LAYOUT = {
    LAYOUT_CURRENT: (
        ".tasks/update-self/",
        ".tasks/migrate-workspace/",
        ".tasks/launch-task/",
        ".tasks/harden/",
        ".tasks/critical-live/",
        ".tasks/run-in-background/",
        ".tickets/*-step-*",
    )
}


# The shell's state, relative to a data root. Its desktop state is machine state the data copy leaves behind: the
# live shell here would read copied files behind its back, and they name clients and chats that do not exist here,
# so ``restore-desktops`` imports it through the shell instead.
SHELL_STATE_DIR = ".state/system_interface"


def desktop_state_listing_command(state_dir: str) -> str:
    """Shell that prints, one per line and relative to ``state_dir``, every desktop-state file the source has.

    A builder rather than an inline argument so it can be run against a real shell without an SSH target; a source
    with no state directory prints nothing.
    """
    names = " ".join(_shell_quote(name) for name in DESKTOP_STATE_FILENAMES)
    globs = " ".join(DESKTOP_STATE_FILE_GLOBS)
    return (
        f"cd {_shell_quote(state_dir)} 2>/dev/null || exit 0; "
        f'for path in {names} {globs}; do [ -f "$path" ] && printf \'%s\\n\' "$path"; done; exit 0'
    )


def data_rsync_filter_args(layout: str) -> list[str]:
    """The filter flags an rsync of the source's data root takes: one per excluded secret, one
    per piece of its agents' run state, and the ones that bring only ``STATE_CARRIED`` of its
    machine state.

    Anchored at the data root (the leading ``/``), so a user file that happens
    to share a name elsewhere in the tree still comes over.
    """
    secrets_dir = _SECRETS_DIR_BY_LAYOUT[layout]
    return [
        *(
            f"--exclude=/{secrets_dir}/{name}"
            for name in DATA_SECRETS_EXCLUDED_FROM_COPY
        ),
        *(
            f"--exclude=/{path}"
            for path in _RUN_STATE_EXCLUDED_BY_LAYOUT.get(layout, ())
        ),
        *(
            _state_rsync_filter_args(_STATE_DIR_BY_LAYOUT[layout])
            if layout in _STATE_DIR_BY_LAYOUT
            else []
        ),
    ]


# Agent enumeration and session resolution

# The one agent never brought over: it is the source workspace's primary agent
# (``is_primary=true``), and a second primary makes this workspace ambiguous to
# discovery. Its background services are provided here by our own primary.
EXCLUDED_AGENT_NAME = "system-services"

# The labels that survive recreation. The creation labels drive the OOM shedding
# bands, so a migrated chat must keep the one it had; ``project`` ties the agent
# to its workspace grouping.
_USER_CREATED_LABEL = "user_created"
_AGENT_CREATED_LABEL = "agent_created"
_CARRIED_LABELS = (_USER_CREATED_LABEL, _AGENT_CREATED_LABEL, "project")

# The label the chat app stamps with the account a chat runs on; the recreated
# agent is bound to the same account here.
ACCOUNT_LABEL = "account"

# The label the chat app titles a chat by.
DISPLAY_NAME_LABEL = "display_name"

# The harnesses whose sessions this flow can enumerate and adopt.
HARNESS_CLAUDE = "claude"
HARNESS_CODEX = "codex"

# Where the chat app keeps one folder per signed-in provider account; a chat's
# transcripts sit under its account's folder, and a recreated chat is bound to
# the same folder here.
DEFAULT_ACCOUNTS_DIR = "/home/user/.minds/accounts"


class SourceAgent(NamedTuple):
    """One agent found on the source host, with the sessions it should resume."""

    name: str
    agent_id: str
    labels: dict[str, str]
    is_preserved: bool
    harness: str
    account_id: str
    work_dir: str
    session_files: tuple[str, ...]
    unresolved_session_ids: tuple[str, ...]
    excluded_because: str


# What a deleted agent's archive records it as, in ``<host_dir>/preserved/<name>--<id>/``: mngr writes a
# preservation manifest there on destroy, whose ``identity`` names the agent. An archive from before the
# manifest carries the agent's own ``data.json`` instead, and the oldest carry neither: only the folder's name
# says which agent it was.
PRESERVATION_MANIFEST_NAME = "manifest.json"
AGENT_RECORD_NAME = "data.json"

# Why a deleted agent is not recreated: its whole archive comes over as it is, so the
# ``find-transcripts`` skill reads it here as it did there. One the owner asks for by name is
# recreated as a chat by clearing this reason in the inventory the worker is handed.
DELETED_AGENT_EXCLUSION = (
    "deleted on the source; its archive comes over with the other deleted chats' "
    "(readable as a past transcript), and it is recreated as a chat only if the user asks"
)


class AgentRecord(NamedTuple):
    """What a source agent's own record names: its name, id, harness, labels and folder."""

    name: str
    agent_id: str
    harness: str
    labels: dict[str, str]
    work_dir: str


def parse_agent_record(
    raw: str, is_preserved: bool, fallback_name: str
) -> AgentRecord | None:
    """Parse a live agent's ``data.json``, or a deleted one's preservation manifest or legacy ``data.json``.

    ``None`` for a record that is not JSON or not an object. A manifest names
    no folder: a deleted agent's work dir is ``""``.
    """
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict):
        return None
    identity = data.get("identity")
    if is_preserved and isinstance(identity, dict):
        labels = {str(k): str(v) for k, v in (identity.get("labels") or {}).items()}
        return AgentRecord(
            name=str(identity.get("agent_name") or fallback_name),
            agent_id=str(identity.get("agent_id") or fallback_name),
            harness=str(identity.get("agent_type") or HARNESS_CLAUDE),
            labels=labels,
            work_dir="",
        )
    labels = {str(k): str(v) for k, v in (data.get("labels") or {}).items()}
    return AgentRecord(
        name=str(data.get("name") or fallback_name),
        agent_id=str(data.get("id") or fallback_name),
        harness=str(data.get("type") or HARNESS_CLAUDE),
        labels=labels,
        work_dir=str(data.get("work_dir") or ""),
    )


# What divides an archive folder's name into the agent's name and id: mngr names it ``<name>--<agent id>``.
_ARCHIVE_NAME_SEPARATOR = "--agent-"


def agent_record_from_archive_name(
    archive_name: str, is_codex: bool
) -> AgentRecord | None:
    """What an archive with no record of its own says of its agent: the name and id in its folder's name.

    ``None`` for a folder name that is not ``<name>--agent-<hex>``. Such an archive names no labels and no
    folder.
    """
    name, separator, agent_hex = archive_name.rpartition(_ARCHIVE_NAME_SEPARATOR)
    if not separator or not name or not agent_hex:
        return None
    return AgentRecord(
        name=name,
        agent_id=f"agent-{agent_hex}",
        harness=HARNESS_CODEX if is_codex else HARNESS_CLAUDE,
        labels={},
        work_dir="",
    )


def is_excluded_agent(name: str, labels: Mapping[str, str]) -> str:
    """Return why an agent must not be recreated here, or ``""`` to bring it over.

    Only the source's primary agent is excluded, matched by its
    ``is_primary=true`` label and by name (a hand-made or partially-written
    ``data.json`` can be missing the label).
    """
    if labels.get("is_primary") == "true":
        return (
            "the source workspace's primary services agent; this workspace has its own"
        )
    if name == EXCLUDED_AGENT_NAME:
        return f"named {EXCLUDED_AGENT_NAME}: the source's primary services agent"
    return ""


def resolve_agent_sessions(
    history_text: str, session_paths: Sequence[str]
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Resolve an agent's ``claude_session_id_history`` to session JSONL paths.

    ``history_text`` is that file's contents -- an append-only log of
    ``"<session_id> <source>"`` lines, oldest first. ``session_paths`` is the
    flat listing of ``<session_id>.jsonl`` files in a ``projects/`` tree; this
    file is what makes the mapping possible at all, since every chat created on
    the same provider account shares that account's ``CLAUDE_CONFIG_DIR`` and so
    their sessions sit in one tree with nothing but the id to tell them apart.

    Returns ``(session_files, unresolved_ids)`` with the files in history order
    and duplicates dropped, so passing them to ``--adopt`` in order resumes the
    agent's most recent session. ``unresolved_ids`` are history entries with no
    file on disk (an aborted session, or one whose transcript was pruned); they
    are reported rather than silently dropped.
    """
    by_stem = {Path(path).stem: path for path in session_paths}
    session_files: list[str] = []
    unresolved: list[str] = []
    seen: set[str] = set()
    for line in history_text.splitlines():
        session_id = line.strip().split(" ")[0] if line.strip() else ""
        if not session_id or session_id in seen:
            continue
        seen.add(session_id)
        resolved = by_stem.get(session_id)
        if resolved is None:
            unresolved.append(session_id)
        else:
            session_files.append(resolved)
    return tuple(session_files), tuple(unresolved)


def resolve_codex_session(
    root_session_id: str, rollout_paths: Sequence[str]
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Resolve a codex agent's session to the one rollout file to adopt.

    Codex keeps its transcripts as date-nested ``rollout-<timestamp>-<id>.jsonl``
    files under the agent's own codex home, and mngr records the id it resumes
    in the agent's ``codex_root_session``. That rollout is the one to adopt;
    an agent with no recorded root falls back to its newest rollout (the
    timestamp in the name sorts), and one with no rollout at all has nothing
    to adopt. A recorded id with no file on disk is reported, not dropped.

    ``rollout_paths`` are the rollouts under this one agent's state directory.
    Returns ``(session_files, unresolved_ids)`` in the shape of
    :func:`resolve_agent_sessions`.
    """
    if root_session_id:
        for path in rollout_paths:
            if Path(path).stem.endswith(f"-{root_session_id}"):
                return (path,), ()
        return (), (root_session_id,)
    if rollout_paths:
        return (max(rollout_paths, key=lambda path: Path(path).name),), ()
    return (), ()


def plan_agent_names(
    existing: Sequence[str], desired: Sequence[tuple[str, str]]
) -> dict[str, str]:
    """Assign each source agent a free name here, auto-suffixing collisions.

    ``desired`` is ``(agent_id, name)`` pairs and the result is keyed by
    **agent id**, not name: the inventory can legitimately hold two agents with
    the same name (a destroyed agent preserved under a name a later one reused),
    and a name-keyed result would collapse them into one.

    An agent-name collision is cosmetic -- the agent carries no wiring another
    agent could conflict with -- so it is resolved automatically as ``<name>-2``,
    ``<name>-3``, ... and reported. (Apps, skills, and ports collide for real and
    are never auto-resolved; the skill stops and asks for those.) Later entries
    also avoid names taken by earlier ones.
    """
    taken = set(existing)
    resolved: dict[str, str] = {}
    for agent_id, name in desired:
        candidate = name
        suffix = 2
        while candidate in taken:
            candidate = f"{name}-{suffix}"
            suffix += 1
        taken.add(candidate)
        resolved[agent_id] = candidate
    return resolved


def derive_recreate_labels(
    source_labels: Mapping[str, str], display_name: str = ""
) -> list[str]:
    """Return the ``KEY=VALUE`` labels a recreated agent keeps.

    Carries the source's own creation label so the recreated agent lands in the
    same OOM shedding band, plus ``project``. When the source carried neither
    creation label (an early workspace, or a hand-made agent), defaults to
    ``user_created=true``: a migrated chat is the user's content, and an
    unbanded agent would otherwise be shed ahead of workers. ``display_name``
    (see :func:`recreated_display_name`) is the title the chat app shows.
    """
    labels = [
        f"{key}={source_labels[key]}" for key in _CARRIED_LABELS if key in source_labels
    ]
    if not any(
        key in source_labels for key in (_USER_CREATED_LABEL, _AGENT_CREATED_LABEL)
    ):
        labels.insert(0, f"{_USER_CREATED_LABEL}=true")
    if display_name:
        labels.append(f"{DISPLAY_NAME_LABEL}={display_name}")
    return labels


def recreated_display_name(
    source_labels: Mapping[str, str], source_name: str, created_name: str
) -> str:
    """The title a recreated chat is shown under: its source's, numbered like its name when that was taken here.

    The chat app titles a chat by its ``display_name`` label and names the agent
    after the title's canonical form ("Chat 2" -> "Chat-2"), so a chat renamed
    from ``Main`` to ``Main-2`` on a collision is titled "Main 2". ``""`` for a
    source with no title, which the chat app then shows by its agent name.
    """
    title = source_labels.get(DISPLAY_NAME_LABEL, "")
    if not title or created_name == source_name:
        return title
    return f"{title} {created_name.removeprefix(source_name).lstrip('-')}"


def account_binding_args(harness: str, account_dir: str) -> list[str]:
    """The ``mngr create`` arguments that bind a new agent of ``harness`` to the account folder.

    The same binding the chat app gives a chat it creates
    (``system/apps/chat/imbue/chat/harnesses/account_binding.py``), which has
    to ride the create: mngr starts the agent and waits for readiness before
    returning, so a binding applied afterwards would land after the first turn
    ran on the wrong credential. Claude binds through its config dir, which
    mngr sources from the agent's env file; codex binds by repointing the
    ``auth.json`` link that provisioning writes under the agent's own codex
    home at the account's, through a provision command that runs after
    provisioning and before the start (the state dir is only known then, so
    the shell expands it). Another harness gets no binding here and so runs
    on the workspace's default account.
    """
    if harness == HARNESS_CLAUDE:
        return ["--env", f"CLAUDE_CONFIG_DIR={account_dir}"]
    if harness == HARNESS_CODEX:
        codex_home = '"$MNGR_AGENT_STATE_DIR"/plugin/codex/home'
        source = _shell_quote(f"{account_dir}/auth.json")
        return [
            "--extra-provision-command",
            f"mkdir -p {codex_home} && ln -sfn {source} {codex_home}/auth.json",
        ]
    return []


def account_process_env(harness: str, account_dir: str) -> dict[str, str]:
    """The environment the ``mngr create`` process itself runs under to bind a new agent to the account folder.

    The create's own environment, on top of :func:`account_binding_args`: the
    workspace runs claude without a per-agent config dir
    (``isolate_local_config_dir = false``), and in that mode mngr files an
    adopted session under the ``CLAUDE_CONFIG_DIR`` of the process running the
    create -- never under the ``--env`` value, which only reaches the agent's
    env file. A migrating chat runs with its own account folder in that
    variable, so without this every adopted claude session would land in the
    migrating chat's account while the recreated chat read from its own, and
    come back empty. The same scoping the chat app gives its own CLI calls
    (``AccountBinding.account_env``). Codex copies a rollout into the agent's
    own codex home, which the process env plays no part in, so it and any other
    harness get nothing here.
    """
    if harness == HARNESS_CLAUDE and account_dir:
        return {"CLAUDE_CONFIG_DIR": account_dir}
    return {}


def build_recreate_argv(
    name: str,
    harness: str,
    session_files: Sequence[str],
    source_labels: Mapping[str, str],
    work_dir: str,
    agent_id: str,
    account_dir: str = "",
    display_name: str = "",
    mngr_binary: str = "mngr",
) -> list[str]:
    """Build the ``mngr create`` argv that recreates one agent here, dormant.

    ``--type`` selects the harness the way the chat app does (there is no
    per-harness create template); ``--template chat`` matches how the chat app
    creates a chat agent, so the recreated agent gets a tab, and that template
    runs it in place (``transfer = none``) rather than cutting a worktree.
    ``--from :<work_dir>`` names that place: this workspace's checkout for an
    agent that worked in the source's, or the folder a project-folder agent
    worked in, which the data step brought over at the same path. It is always
    passed, because without it mngr runs the agent in the git root of the
    create's cwd, and the migrator runs from its own worktree. Each ``--adopt``
    copies one session in, and the last one listed is the session it resumes.
    ``account_dir`` binds the agent to the account it ran on (see
    :func:`account_binding_args`) and stamps the chat app's account label, so
    the app shows which account the chat is on.
    ``--no-connect`` keeps the create from attaching a terminal. ``agent_id``
    is a fresh one (see ``chat_app_contract.mint_agent_id``), and names the
    agent's chat in its environment, as the chat app's own creates do.
    """
    argv = [
        mngr_binary,
        "create",
        name,
        "--id",
        agent_id,
        "--type",
        harness,
        "--template",
        "chat",
        "--env",
        f"MINDS_CHAT_ID={agent_id}",
        "--no-connect",
        "--from",
        f":{work_dir}",
    ]
    for session_file in session_files:
        argv.extend(["--adopt", session_file])
    for label in derive_recreate_labels(source_labels, display_name):
        argv.extend(["--label", label])
    if account_dir:
        argv.extend(account_binding_args(harness, account_dir))
        argv.extend(["--label", f"{ACCOUNT_LABEL}={Path(account_dir).name}"])
    return argv


# App ports


class AppPort(NamedTuple):
    """One app's registered name and port on the source, and where that was found."""

    name: str
    port: int
    url: str
    found_in: str


# The forward_port.py call every app's supervisord program block chains before
# its own start command. Reading the block rather than only the registry file
# matters: the registry is runtime state that a stopped workspace's app may never
# have written, while the block is committed. The call's flags run to the next
# ``&&`` or line end.
_PROGRAM_HEADER_RE = re.compile(r"^\[program:(?P<program>[^\]]+)\]", re.MULTILINE)
_FORWARD_PORT_CALL_RE = re.compile(r"forward_port\.py(?P<flags>[^\n&]*)")
_URL_FLAG_RE = re.compile(r"--url\s+(?P<url>http://localhost:(?P<port>\d+))")
_NAME_FLAG_RE = re.compile(r"--name\s+(?P<name>[\w-]+)")


def _forward_port_calls_in(block: str, program: str | None) -> list[AppPort]:
    ports: list[AppPort] = []
    for call in _FORWARD_PORT_CALL_RE.finditer(block):
        flags = call.group("flags")
        url_match = _URL_FLAG_RE.search(flags)
        name_match = _NAME_FLAG_RE.search(flags)
        name = name_match.group("name") if name_match is not None else program
        if url_match is None or name is None:
            continue
        # A program line that registers the same name at one port twice is one row here.
        if any(
            port.name == name and port.port == int(url_match.group("port"))
            for port in ports
        ):
            continue
        ports.append(
            AppPort(
                name=name,
                port=int(url_match.group("port")),
                url=url_match.group("url"),
                found_in="supervisord.conf",
            )
        )
    return ports


def parse_supervisord_ports(text: str) -> list[AppPort]:
    """Extract each app's name and port from ``forward_port.py`` calls in a supervisord config.

    A call names its app with ``--name``, or registers through the app's manifest
    (``--manifest system/apps/<package>/app.toml``), in which case the name is the
    enclosing ``[program:<name>]``: an app's supervisord program is its registered
    name, and a program name is exactly the wiring a collision is about.
    """
    headers = list(_PROGRAM_HEADER_RE.finditer(text))
    ports = _forward_port_calls_in(
        text[: headers[0].start()] if headers else text, None
    )
    for index, header in enumerate(headers):
        end = headers[index + 1].start() if index + 1 < len(headers) else len(text)
        ports.extend(
            _forward_port_calls_in(text[header.start() : end], header.group("program"))
        )
    return ports


# The registry's array-of-tables key: ``applications`` pre-rename, ``apps``
# after. Both hold ``name`` + ``url`` entries, so one parser covers a source of
# either vintage.
_REGISTRY_KEYS = ("apps", "applications")


def parse_apps_registry(toml_text: str) -> list[AppPort]:
    """Extract registered app names and ports from an apps/applications registry.

    Accepts both the current ``[[apps]]`` shape and the pre-rename
    ``[[applications]]`` one. An entry whose URL carries no parseable port is
    skipped -- it is a registration the migration cannot act on mechanically, and
    the supervisord scan is the authoritative source anyway. A row whose
    ``instances_url`` names a second port (an app serving its instances API
    beside a wrapped server, such as the terminal's 7682) reports that port too:
    it is listening just as surely, and only the registry knows about it.
    """
    parsed = tomllib.loads(toml_text)
    ports: list[AppPort] = []
    seen: set[tuple[str, int]] = set()
    for key in _REGISTRY_KEYS:
        for entry in parsed.get(key, []):
            name = entry.get("name")
            if not name:
                continue
            for url_key in ("url", "instances_url"):
                url = entry.get(url_key, "")
                match = re.search(r":(\d+)", url)
                if match is None:
                    continue
                port = int(match.group(1))
                if (name, port) in seen:
                    continue
                seen.add((name, port))
                ports.append(
                    AppPort(
                        name=name,
                        port=port,
                        url=url,
                        found_in=f"registry [[{key}]] {url_key}",
                    )
                )
    return ports


def reconcile_ports(
    source_ports: Sequence[AppPort], local_ports: Sequence[AppPort]
) -> dict[str, list[dict[str, object]]]:
    """Split the source's app ports into free, name-colliding, and port-colliding.

    A collision on either the app *name* or the *port* is real wiring conflict --
    two apps cannot own one supervisord program name or one listening port -- so
    neither is auto-resolved here. They are returned for the skill to stop and
    ask about.
    """
    local_by_name = {port.name: port for port in local_ports}
    local_by_port = {port.port: port for port in local_ports}
    result: dict[str, list[dict[str, object]]] = {
        "free": [],
        "name_collisions": [],
        "port_collisions": [],
    }
    for port in source_ports:
        entry: dict[str, object] = {
            "name": port.name,
            "port": port.port,
            "found_in": port.found_in,
        }
        if port.name in local_by_name:
            entry["collides_with"] = local_by_name[port.name]._asdict()
            result["name_collisions"].append(entry)
        elif port.port in local_by_port:
            entry["collides_with"] = local_by_port[port.port]._asdict()
            result["port_collisions"].append(entry)
        else:
            result["free"].append(entry)
    return result


# Scheduled jobs


class CronEntry(NamedTuple):
    """One scheduled-job drop-in from the source, with its command path-rewritten."""

    job_name: str
    original: str
    rewritten: str
    is_commented: bool


def parse_cron_entries(job_name: str, text: str) -> list[CronEntry]:
    """Parse one ``/etc/cron.d``-style drop-in into its schedule lines, rewritten.

    Comment lines are carried through as ``is_commented`` entries rather than
    dropped: a commented-out line is a paused job the user may want back, and
    silently losing it would be indistinguishable from never having had it.
    Environment-assignment lines (``PATH=...``) are not schedule lines and are
    skipped.
    """
    entries: list[CronEntry] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        is_commented = line.startswith("#")
        payload = line.lstrip("#").strip() if is_commented else line
        if not payload or re.match(r"^[A-Z_]+\s*=", payload):
            continue
        rewritten, _ = rewrite_legacy_references(payload)
        entries.append(
            CronEntry(
                job_name=job_name,
                original=payload,
                rewritten=rewritten,
                is_commented=is_commented,
            )
        )
    return entries


# Audit scanning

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


# SSH plumbing


def build_ssh_argv(
    host: str, user: str, port: int, key_path: str, remote_command: str
) -> list[str]:
    """Build the argv that runs ``remote_command`` on the source workspace.

    ``BatchMode=yes`` keeps a failed or expired grant from hanging on a password
    prompt, and the two host-key options keep a re-brokered grant on a re-created
    container from tripping a known-hosts mismatch -- the grant itself is the
    authorization, and it is time-limited by the hub.
    """
    return [
        *_ssh_command_prefix(port, key_path),
        f"{user}@{host}",
        "--",
        remote_command,
    ]


def _ssh_command_prefix(port: int, key_path: str) -> list[str]:
    return [
        "ssh",
        "-i",
        key_path,
        "-p",
        str(port),
        "-o",
        "BatchMode=yes",
        "-o",
        "StrictHostKeyChecking=no",
        "-o",
        "UserKnownHostsFile=/dev/null",
    ]


class SshTarget(NamedTuple):
    """The brokered SSH connection to the source workspace."""

    host: str
    user: str
    port: int
    key_path: str


def _ssh_target(args: argparse.Namespace) -> SshTarget:
    return SshTarget(
        host=args.ssh_host,
        user=args.ssh_user,
        port=args.ssh_port,
        key_path=args.ssh_key,
    )


class SshError(Exception):
    """The source workspace could not be reached (offline host, or expired grant)."""


def run_remote(target: SshTarget, remote_command: str) -> str:
    """Run one shell command on the source and return its stdout.

    Raises :class:`SshError` when ssh itself fails to connect. A non-zero exit
    from the *remote command* is not an error here: several probes (a missing
    file, an empty glob) legitimately exit non-zero, and the callers below read
    the stdout they got.

    stdout is decoded with ``errors="replace"`` rather than ``text=True``: some
    commands ``cat`` files the caller named without knowing their type (the audit
    scan walks the whole baseline set, which includes committed PNGs), and a
    strict utf-8 decode would abort the entire pass on the first binary byte.
    Callers grep or json-parse the result, so a replacement char in a binary blob
    is harmless; a crash is not.
    """
    result = subprocess.run(
        build_ssh_argv(
            target.host, target.user, target.port, target.key_path, remote_command
        ),
        capture_output=True,
        check=False,
    )
    # OpenSSH reserves 255 for its own failures (connect refused, auth denied,
    # host unreachable); anything else is the remote command's own exit code.
    if result.returncode == 255:
        raise SshError(
            result.stderr.decode("utf-8", "replace").strip()
            or "ssh failed to connect to the source workspace"
        )
    return result.stdout.decode("utf-8", "replace")


_FILE_SENTINEL = "===MIGRATE-WORKSPACE-FILE==="

# How many files one batched remote read asks for. Batching is what keeps a
# large audit set from costing one ssh handshake per file; the cap keeps the
# generated shell command well inside the remote shell's argument limit.
_READ_BATCH_SIZE = 60


def _read_file_command(path: str) -> str:
    """Shell snippet that emits one sentinel-delimited section for ``path``.

    The trailing ``echo`` after ``cat`` is load-bearing: many of the files read
    this way (``data.json`` in particular) have no final newline, so without it
    the next file's ``echo <sentinel>`` would print onto the same line as this
    file's last byte -- the sentinel would no longer start its line, and
    :func:`_split_file_stream` would fold the following file into this one. The
    extra newline it introduces is immaterial to callers, which json-parse or
    grep the result, and :func:`_split_file_stream` normalises trailing newlines
    away in any case.
    """
    quoted = _shell_quote(path)
    return (
        f"if [ -f {quoted} ]; then "
        f"echo {_shell_quote(_FILE_SENTINEL + ' ' + path)}; cat {quoted}; echo; fi"
    )


def _supervisord_dropin_listing_command(supervisord_conf: str) -> str:
    """Shell that prints, one per line, every regular file in ``<supervisord_conf>.d/``.

    That directory is the template's convention for where every program lives (pinned by
    ``system/test_supervisord_layout.py``), so it is assumed rather than read out of the config.
    The glob is the shell's own, against the quoted path, so a source path holding a space stays
    one path and a source with no drop-in directory prints nothing.

    A builder rather than an inline argument so it can be run against a real shell without an SSH
    target, the way :func:`_read_file_command` is.
    """
    quoted = _shell_quote(supervisord_conf)
    return f'for path in {quoted}.d/*.conf; do [ -f "$path" ] || continue; printf \'%s\\n\' "$path"; done'


def _list_remote_supervisord_dropins(
    target: SshTarget, supervisord_conf: str
) -> list[str]:
    """The SOURCE's drop-in paths, or [] when it has none (a source predating the split)."""
    listing = run_remote(target, _supervisord_dropin_listing_command(supervisord_conf))
    return sorted(line.strip() for line in listing.splitlines() if line.strip())


def _read_remote_files(target: SshTarget, paths: Sequence[str]) -> dict[str, str]:
    """Read many remote files in as few round trips as possible, keyed by path.

    Remote reads go over the network, so batching matters: one handshake per file
    would dominate the whole pass. Each file is emitted between sentinel lines so
    the concatenated stream can be split back apart; a missing or unreadable file
    simply yields no section, and the caller reports it as unread rather than
    treating it as empty.
    """
    contents: dict[str, str] = {}
    unique = list(dict.fromkeys(paths))
    for start in range(0, len(unique), _READ_BATCH_SIZE):
        batch = unique[start : start + _READ_BATCH_SIZE]
        script = "; ".join(_read_file_command(path) for path in batch)
        contents.update(_split_file_stream(run_remote(target, script)))
    return contents


def _split_file_stream(stream: str) -> dict[str, str]:
    """Split a sentinel-delimited concatenation of remote file contents by path."""
    contents: dict[str, str] = {}
    current: str | None = None
    buffer: list[str] = []
    for line in stream.splitlines():
        if line.startswith(_FILE_SENTINEL + " "):
            if current is not None:
                contents[current] = "\n".join(buffer)
            current = line[len(_FILE_SENTINEL) + 1 :]
            buffer = []
        elif current is not None:
            buffer.append(line)
    if current is not None:
        contents[current] = "\n".join(buffer)
    return contents


def _shell_quote(value: str) -> str:
    """Single-quote ``value`` for a POSIX shell."""
    return "'" + value.replace("'", "'\\''") + "'"


def _remote_git(target: SshTarget, repo_root: str, git_args: str) -> str:
    return run_remote(target, f"git -C {_shell_quote(repo_root)} {git_args}")


# Checkpointing

# Where a pass keeps its cached scans and its agent-recreation ledger, relative
# to this workspace's checkout. Under ``data/.tasks/`` with the other
# flow-internal scratch.
DEFAULT_CHECKPOINT_DIR = "data/.tasks/migrate-workspace"


def _local_repo_root(args: argparse.Namespace) -> Path:
    """This workspace's checkout: the ``--local-repo-root`` value, or the default.

    The migrator runs in a worktree of its own, and everything under a
    worktree's ``data/`` is ignored by git, so a merge of the migrator's branch
    never carries it. What the script writes under ``data/`` therefore goes to
    the checkout, never to the directory it was run from.
    """
    return Path(getattr(args, "local_repo_root", CURRENT_REPO_ROOT))


def _checkpoint_dir_value(args: argparse.Namespace) -> Path:
    """The ``--checkpoint-dir`` value, whether given before or after the subcommand.

    The attribute is absent (not defaulted) when the flag was never passed -- see
    the ``SUPPRESS`` note in :func:`main` -- so the default lives here.
    """
    if hasattr(args, "checkpoint_dir"):
        return Path(args.checkpoint_dir)
    return _local_repo_root(args) / DEFAULT_CHECKPOINT_DIR


def _checkpoint_path(args: argparse.Namespace, name: str) -> Path:
    directory = _checkpoint_dir_value(args)
    directory.mkdir(parents=True, exist_ok=True)
    return directory / name


def _emit(args: argparse.Namespace, checkpoint_name: str, payload: object) -> int:
    """Print ``payload`` as JSON and checkpoint it under the flow's task dir.

    The checkpoint is what makes an interrupted pass resumable without
    re-scanning the source: a re-run with the same arguments serves the cached
    result unless ``--refresh`` is passed.
    """
    path = _checkpoint_path(args, checkpoint_name)
    text = json.dumps(payload, indent=2)
    path.write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0


def _cached(args: argparse.Namespace, checkpoint_name: str) -> bool:
    """Serve a previous run's checkpoint, if one exists and ``--refresh`` was not passed."""
    if getattr(args, "refresh", False):
        return False
    path = _checkpoint_dir_value(args) / checkpoint_name
    if not path.is_file():
        return False
    sys.stdout.write(path.read_text(encoding="utf-8"))
    return True


# Subcommands


def _cmd_detect_layout(args: argparse.Namespace) -> int:
    if _cached(args, "layout.json"):
        return 0
    target = _ssh_target(args)
    probe = "; ".join(
        f"[ -e {_shell_quote(path)} ] && echo {_shell_quote(path)}"
        for path in LAYOUT_PROBE_PATHS
    )
    existing = [
        line.strip() for line in run_remote(target, probe).splitlines() if line.strip()
    ]
    roots = detect_layout(existing)
    return _emit(
        args,
        "layout.json",
        {
            "layout": roots.layout,
            "repo_root": roots.repo_root,
            "host_dir": roots.host_dir,
            "worktrees_dir": roots.worktrees_dir,
            "reason": roots.reason,
            "probed_present": existing,
        },
    )


def _cmd_baseline_diff(args: argparse.Namespace) -> int:
    if _cached(args, "baseline.json"):
        return 0
    target = _ssh_target(args)
    log_lines = _remote_git(
        target,
        args.repo_root,
        " ".join(
            _shell_quote(arg) for arg in resolve_template_base.FIRST_PARENT_LOG_ARGS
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
    return _emit(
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


def _cmd_list_agents(args: argparse.Namespace) -> int:
    if _cached(args, "agents.json"):
        return 0
    from migrate_workspace_skill.chat_app_contract import (
        HARNESS_ROOM,
        ROOM_TRANSCRIPT_RELATIVE_PATH,
    )

    target = _ssh_target(args)
    host_dir = args.host_dir
    accounts_dir = args.accounts_dir
    # Claude files a chat's sessions under the config dir it runs with: the
    # account's folder on a current source, the primary agent's state dir on an
    # older one, so both trees are walked. Codex keeps each agent's rollouts
    # under that agent's own codex home, and a room its one transcript under its
    # state dir.
    listing = run_remote(
        target,
        f"ls -1 {_shell_quote(host_dir + '/agents')} 2>/dev/null; "
        f"echo '---'; ls -1 {_shell_quote(host_dir + '/preserved')} 2>/dev/null; "
        f"echo '---'; find {_shell_quote(host_dir)} {_shell_quote(accounts_dir)} "
        "-path '*/projects/*' -name '*.jsonl' 2>/dev/null; "
        f"echo '---'; find {_shell_quote(host_dir)} -path '*/plugin/codex/home/sessions/*' "
        "-name 'rollout-*.jsonl' 2>/dev/null; "
        f"echo '---'; find {_shell_quote(host_dir)} "
        f"-path {_shell_quote('*/' + str(ROOM_TRANSCRIPT_RELATIVE_PATH))} 2>/dev/null",
    )
    live_names, preserved_names, session_paths, rollout_paths, room_paths = (
        _split_sections(listing, 5)
    )
    read_targets: list[str] = []
    for parent, entries in (("agents", live_names), ("preserved", preserved_names)):
        for entry in entries:
            read_targets.append(f"{host_dir}/{parent}/{entry}/{AGENT_RECORD_NAME}")
            if parent == "preserved":
                read_targets.append(
                    f"{host_dir}/{parent}/{entry}/{PRESERVATION_MANIFEST_NAME}"
                )
            read_targets.append(
                f"{host_dir}/{parent}/{entry}/claude_session_id_history"
            )
            read_targets.append(f"{host_dir}/{parent}/{entry}/codex_root_session")
    files = _read_remote_files(target, read_targets)

    agents: list[SourceAgent] = []
    unreadable: list[str] = []
    for parent, entries in (("agents", live_names), ("preserved", preserved_names)):
        for entry in entries:
            agent_dir = f"{host_dir}/{parent}/{entry}"
            is_preserved = parent == "preserved"
            record_path = f"{agent_dir}/{AGENT_RECORD_NAME}"
            if is_preserved and f"{agent_dir}/{PRESERVATION_MANIFEST_NAME}" in files:
                record_path = f"{agent_dir}/{PRESERVATION_MANIFEST_NAME}"
            raw = files.get(record_path)
            if raw is not None:
                record = parse_agent_record(raw, is_preserved, fallback_name=entry)
            elif is_preserved:
                record = agent_record_from_archive_name(
                    entry, is_codex=f"{agent_dir}/codex_root_session" in files
                )
            else:
                record = None
            if record is None:
                unreadable.append(record_path)
                continue
            if record.harness == HARNESS_ROOM:
                room_transcript = f"{agent_dir}/{ROOM_TRANSCRIPT_RELATIVE_PATH}"
                session_files = (
                    (room_transcript,) if room_transcript in room_paths else ()
                )
                unresolved: tuple[str, ...] = ()
            elif record.harness == HARNESS_CODEX:
                session_files, unresolved = resolve_codex_session(
                    files.get(f"{agent_dir}/codex_root_session", "").strip(),
                    [
                        path
                        for path in rollout_paths
                        if path.startswith(agent_dir + "/")
                    ],
                )
            else:
                session_files, unresolved = resolve_agent_sessions(
                    files.get(f"{agent_dir}/claude_session_id_history", ""),
                    session_paths,
                )
            excluded_because = is_excluded_agent(record.name, record.labels)
            if is_preserved and not excluded_because:
                excluded_because = DELETED_AGENT_EXCLUSION
            agents.append(
                SourceAgent(
                    name=record.name,
                    agent_id=record.agent_id,
                    labels=record.labels,
                    is_preserved=is_preserved,
                    harness=record.harness,
                    account_id=record.labels.get(ACCOUNT_LABEL, ""),
                    work_dir=record.work_dir,
                    session_files=session_files,
                    unresolved_session_ids=unresolved,
                    excluded_because=excluded_because,
                )
            )
    return _emit(
        args,
        "agents.json",
        {
            "host_dir": host_dir,
            "accounts_dir": accounts_dir,
            "agents": [
                agent._asdict() for agent in sorted(agents, key=lambda a: a.name)
            ],
            "unreadable": unreadable,
            "deleted_count": sum(1 for agent in agents if agent.is_preserved),
            "caveat": (
                "Deleted agents (is_preserved) are listed but not recreated: their archives "
                "come over whole and stay readable as past transcripts; clear one's "
                "excluded_because to recreate it as a chat. "
                "An agent with no session file has no transcript to adopt -- it can be "
                "recreated empty or skipped, which is a question for the user. Sessions are "
                "enumerated for claude and codex agents, and a room's one transcript file is "
                "its session; another harness's agent is listed with none. An agent with no "
                "account label is recreated on this workspace's default account."
            ),
        },
    )


def _split_sections(stream: str, count: int) -> list[list[str]]:
    """Split a ``---``-delimited batched-probe stream into ``count`` line lists."""
    sections: list[list[str]] = [[]]
    for line in stream.splitlines():
        if line.strip() == "---":
            sections.append([])
        elif line.strip():
            sections[-1].append(line.strip())
    while len(sections) < count:
        sections.append([])
    return sections[:count]


def _cmd_classify_branches(args: argparse.Namespace) -> int:
    if _cached(args, "branches.json"):
        return 0
    target = _ssh_target(args)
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
    return _emit(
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


def _cmd_list_ports(args: argparse.Namespace) -> int:
    if _cached(args, "ports.json"):
        return 0
    target = _ssh_target(args)
    repo_root = args.repo_root
    remote_paths = [
        f"{repo_root}/{rel}"
        for rel in (
            "system/supervisord.conf",
            "supervisord.conf",
            "data/.state/apps.toml",
            "runtime/applications.toml",
        )
    ]
    # The source's programs live one per file under system/supervisord.conf.d/, so the fixed
    # list above would find none of them. Enumerate the drop-ins first (one extra round trip)
    # and read them in the same batched pass; a source predating the split declares its
    # programs in the main config, which is already listed.
    remote_paths.extend(
        _list_remote_supervisord_dropins(target, f"{repo_root}/system/supervisord.conf")
    )
    remote_files = _read_remote_files(target, remote_paths)
    source_ports: list[AppPort] = []
    for path, text in sorted(remote_files.items()):
        if path.endswith(".conf"):
            source_ports.extend(parse_supervisord_ports(text))
        else:
            source_ports.extend(parse_apps_registry(text))
    local_ports = _local_ports()
    return _emit(
        args,
        "ports.json",
        {
            "read": sorted(remote_files),
            "source_ports": [port._asdict() for port in source_ports],
            **reconcile_ports(source_ports, local_ports),
            "caveat": (
                "Name and port collisions are NOT auto-resolved: an app's program name and "
                "listening port are real wiring. Ask the user before renaming or re-porting one."
            ),
        },
    )


def _local_ports() -> list[AppPort]:
    """The app ports already taken in this workspace, from its own config and registry."""
    ports: list[AppPort] = []
    # Every program lives in its own drop-in, so scanning only the main config would see
    # no ports at all and report every real app as free -- collisions would surface as two
    # programs bound to the same port after the migration, not here.
    for conf in _local_supervisord_configs(Path()):
        ports.extend(parse_supervisord_ports(conf.read_text(encoding="utf-8")))
    registry = Path("data/.state/apps.toml")
    if registry.is_file():
        ports.extend(parse_apps_registry(registry.read_text(encoding="utf-8")))
    return ports


def _local_supervisord_configs(repo_root: Path) -> list[Path]:
    """This workspace's supervisord config files: the main one plus every drop-in beside it.

    The drop-in directory is ``system/supervisord.conf.d/`` by convention (pinned by
    ``system/test_supervisord_layout.py``), the same directory the source-side listing assumes.
    """
    main = repo_root / "system/supervisord.conf"
    if not main.is_file():
        return []
    dropins = sorted(
        path
        for path in (repo_root / "system/supervisord.conf.d").glob("*.conf")
        if path.is_file()
    )
    return [main] + dropins


def _cmd_list_jobs(args: argparse.Namespace) -> int:
    if _cached(args, "jobs.json"):
        return 0
    target = _ssh_target(args)
    # The durable copies under the repo are the definition; /etc/cron.d is the
    # live installation of them. Read both -- a job installed live but never
    # written durably would otherwise be invisible.
    listing = run_remote(
        target,
        f"ls -1 {_shell_quote(args.repo_root + '/data/.state/cron.d')} 2>/dev/null; "
        "echo '---'; ls -1 /etc/cron.d 2>/dev/null",
    )
    durable_names, live_names = _split_sections(listing, 2)
    durable_dir = f"{args.repo_root}/data/.state/cron.d"
    files = _read_remote_files(
        target,
        [f"{durable_dir}/{name}" for name in durable_names]
        + [f"/etc/cron.d/{name}" for name in live_names],
    )
    entries: list[CronEntry] = []
    for path, text in sorted(files.items()):
        entries.extend(parse_cron_entries(Path(path).name, text))
    return _emit(
        args,
        "jobs.json",
        {
            "durable": durable_names,
            "live": live_names,
            "entries": [entry._asdict() for entry in entries],
            "caveat": (
                "Each rewritten command must be verified to actually resolve in this workspace "
                "before the job is reported as scheduled -- a rewritten path can still name a "
                "script that was never migrated."
            ),
        },
    )


def _cmd_audit_scan(args: argparse.Namespace) -> int:
    if _cached(args, "audit.json"):
        return 0
    paths = _read_path_list(args.paths_from, args.paths)
    if args.ssh_host:
        files = _read_remote_files(_ssh_target(args), paths)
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
    return _emit(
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


def _read_path_list(paths_from: str | None, paths: Sequence[str]) -> list[str]:
    """Collect the file list from ``--paths-from`` (one per line; ``-`` for stdin) and positionals."""
    collected = list(paths)
    if paths_from == "-":
        collected.extend(line.strip() for line in sys.stdin if line.strip())
    elif paths_from:
        collected.extend(
            line.strip()
            for line in Path(paths_from).read_text(encoding="utf-8").splitlines()
            if line.strip()
        )
    return collected


def _cmd_map_paths(args: argparse.Namespace) -> int:
    mappings = [
        map_legacy_path(path) for path in _read_path_list(args.paths_from, args.paths)
    ]
    payload = {
        "mappings": [
            {
                "old_path": mapping.old_path,
                "new_path": mapping.new_path,
                "rule": mapping.rule,
                "is_ambiguous": mapping.is_ambiguous,
                "alternatives": list(mapping.alternatives),
            }
            for mapping in mappings
        ],
        "ambiguous_count": sum(1 for mapping in mappings if mapping.is_ambiguous),
    }
    print(json.dumps(payload, indent=2))
    return 0


def _cmd_rewrite_refs(args: argparse.Namespace) -> int:
    report: list[dict[str, object]] = []
    for path in _read_path_list(args.paths_from, args.paths):
        file_path = Path(path)
        if not file_path.is_file():
            report.append({"path": path, "skipped": "not a regular file"})
            continue
        original = file_path.read_text(encoding="utf-8")
        rewritten, substitutions = rewrite_legacy_references(original)
        if substitutions and not args.dry_run:
            file_path.write_text(rewritten, encoding="utf-8")
        report.append(
            {
                "path": path,
                "changed": bool(substitutions) and not args.dry_run,
                "substitutions": [sub._asdict() for sub in substitutions],
            }
        )
    print(
        json.dumps(
            {
                "dry_run": args.dry_run,
                "files": report,
                "caveat": (
                    "Only mechanical path references are rewritten; the ambiguous legacy "
                    "prefixes are left alone on purpose. Read each rewritten file end to end to "
                    "confirm it still means what it meant."
                ),
            },
            indent=2,
        )
    )
    return 0


class DataCopyError(Exception):
    """rsync could not copy the source's data tree."""


# rsync's exit status for a partial transfer due to vanished source files.
_RSYNC_EXIT_VANISHED = 24


def _run_data_rsync(arguments: Sequence[str], files_from: Sequence[str] = ()) -> str:
    """Run one rsync of the data copy and return its stdout.

    ``files_from`` narrows it to those paths, relative to the source's data root;
    one the source has removed since they were listed is skipped.
    """
    result = subprocess.run(
        [
            "rsync",
            *arguments,
            *(["--files-from=-", "--ignore-missing-args"] if files_from else []),
        ],
        input="".join(f"{path}\n" for path in files_from),
        capture_output=True,
        text=True,
        check=False,
    )
    # rsync passes on the 255 OpenSSH reserves for its own failures.
    if result.returncode == 255:
        raise SshError(
            result.stderr.strip() or "ssh failed to connect to the source workspace"
        )
    # The source is a live workspace, so a file vanishing mid-transfer is
    # expected; rsync still transferred everything else.
    if result.returncode == _RSYNC_EXIT_VANISHED:
        sys.stderr.write(result.stderr)
    elif result.returncode != 0:
        raise DataCopyError(
            f"rsync exited {result.returncode}: {result.stderr.strip()}"
        )
    return result.stdout


def _itemized_files_to_transfer(itemized: str) -> list[str]:
    """The regular files an ``--itemize-changes`` run transfers, or a dry run would."""
    return [
        line.split(" ", 1)[1]
        for line in itemized.splitlines()
        if line.startswith(">f") and " " in line
    ]


def _cmd_copy_data(args: argparse.Namespace) -> int:
    from migrate_workspace_skill.routines_contract import (
        clear_runs_in_flight,
        routine_ticks_held_off,
    )

    target = _ssh_target(args)
    data_dir = _DATA_DIR_BY_LAYOUT[args.layout]
    source_data_root = f"{args.repo_root.rstrip('/')}/{data_dir}"
    source = f"{target.user}@{target.host}:{source_data_root}/"
    local_repo_root = _local_repo_root(args)
    destination = local_repo_root / "data"
    destination.mkdir(parents=True, exist_ok=True)
    shared = [
        "--archive",
        "--rsh",
        " ".join(
            _shell_quote(part)
            for part in _ssh_command_prefix(target.port, target.key_path)
        ),
        *data_rsync_filter_args(args.layout),
        # The names a run prints are read back, so rsync must print them
        # unescaped in any locale.
        "--itemize-changes",
        "--8-bit-output",
    ]
    endpoints = [source, f"{destination}/"]
    with routine_ticks_held_off(local_repo_root):
        copied = _itemized_files_to_transfer(
            _run_data_rsync([*shared, "--ignore-existing", *endpoints])
        )
        clear_runs_in_flight(local_repo_root, copied)
    # A file kept here differs from the source's by more than its timestamp only
    # when its checksum does. The quick check narrows the files to checksum, so
    # the source is not read end to end.
    compare = [*shared, "--dry-run", "--existing"]
    candidates = _itemized_files_to_transfer(_run_data_rsync([*compare, *endpoints]))
    kept_here = (
        _itemized_files_to_transfer(
            _run_data_rsync([*compare, "--checksum", *endpoints], candidates)
        )
        if candidates
        else []
    )
    return _emit(
        args,
        "data-copy.json",
        {
            "destination": str(destination),
            "kept_here": sorted(kept_here),
            "caveat": (
                "Every file already here was kept. kept_here lists the ones whose contents "
                "differ on the source: decide each (keep this workspace's, take the "
                "source's, or merge the two)."
            ),
        },
    )


def _cmd_state_entries(args: argparse.Namespace) -> int:
    if _cached(args, "state-entries.json"):
        return 0
    state_dir = _STATE_DIR_BY_LAYOUT.get(args.layout)
    listing = (
        run_remote(
            _ssh_target(args),
            "ls -1A "
            + _shell_quote(
                f"{args.repo_root.rstrip('/')}/{_DATA_DIR_BY_LAYOUT[args.layout]}/{state_dir}"
            )
            + " 2>/dev/null",
        )
        if state_dir is not None
        else ""
    )
    entries = classify_state_entries(listing.splitlines())
    return _emit(
        args,
        "state-entries.json",
        {
            "carried": list(entries.carried),
            "left_behind": list(entries.left_behind),
            "unclassified": list(entries.unclassified),
            "caveat": (
                "The data copy brings the carried paths and leaves every other entry of .state/ "
                "behind, unclassified ones included. Read each unclassified entry on the source, "
                "then tell the user what it holds and whether you would bring it (only when it "
                "records something the owner chose or made rather than what a program keeps about "
                "that machine), and record their answer: the worker copies each one they chose "
                "over after the data copy."
            ),
        },
    )


def _skipped_result(agent: Mapping[str, object], reason: str) -> dict[str, object]:
    """The recreate-agents result for an agent left alone this run, with why."""
    return {
        "source_agent_id": agent["agent_id"],
        "name": agent["name"],
        "status": "skipped",
        "reason": reason,
    }


def _cmd_recreate_agents(args: argparse.Namespace) -> int:
    from migrate_workspace_skill.chat_app_contract import (
        HARNESS_ROOM,
        build_room_recreate_argv,
        copy_chat_records,
        discard_chat_records,
        mint_agent_id,
        room_process_env,
    )

    inventory = json.loads(Path(args.agents_json).read_text(encoding="utf-8"))
    ledger_path = _checkpoint_path(args, "recreated-agents.jsonl")
    already: dict[str, str] = {}
    if ledger_path.is_file():
        for line in ledger_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                record = json.loads(line)
                already[record["source_agent_id"]] = record["created_name"]

    candidates = [
        agent for agent in inventory["agents"] if not agent["excluded_because"]
    ]
    pending = [agent for agent in candidates if agent["agent_id"] not in already]
    existing_names = _local_agent_names(args.mngr_binary)
    name_plan = plan_agent_names(
        [*existing_names, *already.values()],
        [(agent["agent_id"], agent["name"]) for agent in pending],
    )

    # Staged sessions are looked up by file name anywhere under the staging
    # dir: session ids are UUIDs, so names cannot collide, and keeping the
    # source's tree is what lets codex's adopt find the ``sessions/`` root
    # above a rollout. Every room's transcript has the same name, so a room's
    # is found at its place in that tree instead.
    sessions_dir = Path(args.sessions_dir)
    staged_by_name = {path.name: path for path in sessions_dir.rglob("*.jsonl")}
    results: list[dict[str, object]] = []
    for agent in pending:
        created_name = name_plan[agent["agent_id"]]
        is_room = agent["harness"] == HARNESS_ROOM
        if is_room:
            staged = [
                sessions_dir / Path(remote).relative_to(inventory["host_dir"])
                for remote in agent["session_files"]
            ]
            missing = [str(path) for path in staged if not path.is_file()]
        else:
            session_names = [Path(remote).name for remote in agent["session_files"]]
            missing = [name for name in session_names if name not in staged_by_name]
            staged = [staged_by_name[name] for name in session_names if not missing]
        if missing:
            results.append(
                _skipped_result(agent, f"session files not staged locally: {missing}")
            )
            continue
        work_dir = (
            str(_local_repo_root(args))
            if agent["work_dir"] in ("", args.source_repo_root)
            else agent["work_dir"]
        )
        if not Path(work_dir).is_dir():
            results.append(
                _skipped_result(
                    agent,
                    f"its work dir {work_dir} is not present here; bring it over first",
                )
            )
            continue
        # A room runs on no account, whatever account label an older create stamped on it.
        account_dir = (
            str(Path(args.accounts_dir) / agent["account_id"])
            if agent["account_id"] and not is_room
            else ""
        )
        if account_dir and not Path(account_dir).is_dir():
            results.append(
                _skipped_result(
                    agent,
                    f"its account folder {account_dir} is not present here; bring the accounts over first",
                )
            )
            continue
        session_files = [str(path) for path in staged]
        display_name = recreated_display_name(
            agent["labels"], agent["name"], created_name
        )
        created_agent_id = mint_agent_id()
        local_repo_root = _local_repo_root(args)
        chat_records = copy_chat_records(
            local_repo_root, agent["agent_id"], created_agent_id
        )
        if is_room:
            argv = build_room_recreate_argv(
                created_name,
                created_agent_id,
                work_dir,
                session_files[0] if session_files else "",
                derive_recreate_labels(agent["labels"], display_name),
                mngr_binary=args.mngr_binary,
            )
            create_env = room_process_env(os.environ)
        else:
            argv = build_recreate_argv(
                created_name,
                agent["harness"],
                session_files,
                agent["labels"],
                work_dir,
                created_agent_id,
                account_dir=account_dir,
                display_name=display_name,
                mngr_binary=args.mngr_binary,
            )
            create_env = {
                **os.environ,
                **account_process_env(agent["harness"], account_dir),
            }
        create = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            check=False,
            env=create_env,
        )
        if create.returncode != 0:
            discard_chat_records(local_repo_root, created_agent_id)
            results.append(
                {
                    "source_agent_id": agent["agent_id"],
                    "name": agent["name"],
                    "status": "failed",
                    "argv": argv,
                    "stderr": create.stderr.strip()[:2000],
                }
            )
            continue
        # Leave a chat dormant: the tab renders from the adopted JSONL regardless
        # of process state, and a message revives the agent. Recreating every old
        # agent *running* would flood the workspace with live processes. A room
        # stays up: a message does not revive a stopped one, and its process only
        # reads its pane.
        is_stopped = (
            not is_room
            and subprocess.run(
                [args.mngr_binary, "stop", created_name],
                capture_output=True,
                text=True,
                check=False,
            ).returncode
            == 0
        )
        record = {
            "source_agent_id": agent["agent_id"],
            "source_name": agent["name"],
            "created_name": created_name,
            "created_agent_id": created_agent_id,
            "renamed": created_name != agent["name"],
            "adopted_sessions": session_files,
            "stopped": is_stopped,
            "chat_records": chat_records,
        }
        with ledger_path.open("a", encoding="utf-8") as ledger:
            ledger.write(json.dumps(record) + "\n")
        results.append({**record, "status": "created"})

    print(
        json.dumps(
            {
                "already_recreated": already,
                "excluded": [
                    {"name": agent["name"], "reason": agent["excluded_because"]}
                    for agent in inventory["agents"]
                    if agent["excluded_because"]
                ],
                "results": results,
                "ledger": str(ledger_path),
            },
            indent=2,
        )
    )
    return 0 if all(result["status"] != "failed" for result in results) else 1


def _stage_source_desktop_state(
    target: SshTarget, source_state_dir: str, staging_dir: Path
) -> None:
    """Copy the source's desktop-state files under ``staging_dir`` at their places relative to its shell's state
    directory."""
    relative_paths = [
        line.strip()
        for line in run_remote(
            target, desktop_state_listing_command(source_state_dir)
        ).splitlines()
        if line.strip()
    ]
    contents = _read_remote_files(
        target, [f"{source_state_dir}/{relative}" for relative in relative_paths]
    )
    for relative in relative_paths:
        text = contents.get(f"{source_state_dir}/{relative}")
        if text is None:
            continue
        destination = staging_dir / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(text, encoding="utf-8")


def _staged_source_desktops(args: argparse.Namespace) -> tuple[Path, list[str]]:
    """The checkpoint directory holding the source's desktop-state files, and the files it holds.

    A first pass, or ``--refresh``, stages them afresh into a directory of its own and only then puts it in place of
    the old one, so a later pass never reads a staging that was cut short or files the source no longer has."""
    staging_dir = _checkpoint_path(args, "source-desktops")
    if getattr(args, "refresh", False) or not staging_dir.is_dir():
        incoming = staging_dir.with_name(f"{staging_dir.name}.incoming")
        if incoming.exists():
            shutil.rmtree(incoming)
        incoming.mkdir()
        _stage_source_desktop_state(
            _ssh_target(args),
            f"{args.repo_root}/{_DATA_DIR_BY_LAYOUT[LAYOUT_CURRENT]}/{SHELL_STATE_DIR}",
            incoming,
        )
        if staging_dir.exists():
            shutil.rmtree(staging_dir)
        incoming.rename(staging_dir)
    staged = sorted(
        str(path.relative_to(staging_dir))
        for path in staging_dir.rglob("*")
        if path.is_file()
    )
    return staging_dir, staged


def _created_agent_id_by_source_id(ledger_path: Path) -> dict[str, str]:
    """The recreated agents' ids by their source's, from the recreate-agents ledger; empty with no ledger."""
    if not ledger_path.is_file():
        return {}
    created: dict[str, str] = {}
    for line in ledger_path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            record = json.loads(line)
            if record.get("created_agent_id"):
                created[record["source_agent_id"]] = record["created_agent_id"]
    return created


def _cmd_restore_desktops(args: argparse.Namespace) -> int:
    from imbue.system_interface.shell.desktop_export import export_desktops
    from workspace_layout.client import ShellLayoutClient
    from workspace_layout.errors import ShellRefusedOpError, ShellUnreachableError
    from workspace_layout.shell_url import shell_base_url

    from migrate_workspace_skill.desktop_restore import (
        chat_ids_named_by,
        plan_desktop_import,
        themes_left_behind,
    )

    if args.layout != LAYOUT_CURRENT:
        print(
            json.dumps(
                {
                    "status": "not_carried",
                    "reason": "a pre-declutter workspace kept its windows in a layout this one cannot read",
                }
            )
        )
        return 0
    if _cached(args, "desktops-restored.json"):
        return 0

    staging_dir, staged = _staged_source_desktops(args)
    export = export_desktops(staging_dir)
    if export is None:
        print(
            json.dumps(
                {
                    "status": "not_carried",
                    "reason": "the old workspace kept no desktops",
                    "staged": staged,
                }
            )
        )
        return 0
    ledger_path = _checkpoint_path(args, "recreated-agents.jsonl")
    if chat_ids_named_by(export) and not ledger_path.is_file():
        print(
            json.dumps(
                {
                    "status": "chats_not_recreated",
                    "detail": f"the old desktops show chats, and no chat has been recreated yet ({ledger_path} "
                    "is missing): run recreate-agents first, so each chat window can follow its chat",
                }
            )
        )
        return 1

    shell = ShellLayoutClient(
        shell_url=shell_base_url(), requester=None, timeout_seconds=30.0
    )
    try:
        inventory = shell.inventory()
        plan = plan_desktop_import(
            export,
            {
                str(app.name): frozenset(
                    str(launch_path.id) for launch_path in app.launch_paths
                )
                for app in inventory.apps
            },
            _created_agent_id_by_source_id(ledger_path),
        )
        left_behind = [entry.model_dump(mode="json") for entry in plan.left_behind]
        if args.dry_run:
            print(
                json.dumps(
                    {
                        "status": "planned",
                        "body": plan.body.model_dump(mode="json"),
                        "left_behind": left_behind,
                    },
                    indent=2,
                )
            )
            return 0
        answer = shell.import_desktops(plan.body)
    except (ShellUnreachableError, ShellRefusedOpError) as e:
        print(json.dumps({"status": "failed", "detail": str(e)}))
        return 1
    name_by_desktop_id = {desktop.id: desktop.name for desktop in plan.body.desktops}
    return _emit(
        args,
        "desktops-restored.json",
        {
            "status": "restored",
            "desktops": [
                name_by_desktop_id[desktop_id] for desktop_id in answer.desktop_ids
            ],
            "visitors": [
                visitor.email or str(visitor.user_id) for visitor in plan.body.visitors
            ],
            "arrangements_for": [
                str(arrangement.participant) for arrangement in plan.body.arrangements
            ],
            "rearranged_clients": [
                str(client_id) for client_id in answer.rearranged_client_ids
            ],
            "carried_until": answer.carried_until.isoformat(),
            "left_behind": [
                *left_behind,
                *(
                    entry.model_dump(mode="json")
                    for entry in themes_left_behind(answer, plan.body)
                ),
            ],
        },
    )


def _local_agent_names(mngr_binary: str) -> list[str]:
    """The agent names already in use on this host."""
    result = subprocess.run(
        [mngr_binary, "ls", "--format", "json"],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        return []
    return [
        str(agent.get("name", ""))
        for agent in json.loads(result.stdout).get("agents", [])
    ]


# CLI


def _add_ssh_options(parser: argparse.ArgumentParser, required: bool) -> None:
    parser.add_argument(
        "--ssh-host", required=required, help="Source workspace SSH host."
    )
    parser.add_argument("--ssh-user", default="root", help="Source workspace SSH user.")
    parser.add_argument(
        "--ssh-port", type=int, default=22, help="Source workspace SSH port."
    )
    parser.add_argument(
        "--ssh-key",
        default="/tmp/mind_key",
        help="Private key of the brokered SSH grant.",
    )


def build_parser() -> argparse.ArgumentParser:
    """Build the CLI. Separate from :func:`main` so the wiring is exercisable."""
    # ``--checkpoint-dir`` and ``--refresh`` live on a shared parent parser so
    # they are accepted both before and after the subcommand (an option defined
    # only on the top-level parser would reject
    # ``migrate_workspace.py <subcommand> --refresh``). Both defaults must be
    # ``SUPPRESS``, not values: a subparser re-applies its own defaults over the
    # namespace the top-level parser already filled in, so a concrete default
    # here would SILENTLY discard a flag given *before* the subcommand -- writing
    # checkpoints to the wrong directory with no error. With ``SUPPRESS`` the
    # attribute is only set when the flag is actually passed, and
    # ``_checkpoint_dir_value`` / ``_cached`` supply the fallbacks. (Same reason
    # ``update_self.py`` suppresses its ``--repo-root``.)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--checkpoint-dir",
        default=argparse.SUPPRESS,
        help=f"Where progress and cached scans are checkpointed (default: {DEFAULT_CHECKPOINT_DIR} under --local-repo-root).",
    )
    common.add_argument(
        "--local-repo-root",
        default=argparse.SUPPRESS,
        help=f"This workspace's checkout (default: {CURRENT_REPO_ROOT}).",
    )
    common.add_argument(
        "--refresh",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Re-run instead of serving this pass's cached checkpoint.",
    )
    parser = argparse.ArgumentParser(description=__doc__, parents=[common])
    sub = parser.add_subparsers(dest="command", required=True)

    layout_parser = sub.add_parser(
        "detect-layout",
        help="Classify the source tree as pre-declutter or current, and report its roots.",
        parents=[common],
    )
    _add_ssh_options(layout_parser, required=True)
    layout_parser.set_defaults(func=_cmd_detect_layout)

    baseline_parser = sub.add_parser(
        "baseline-diff",
        help="Diff the source's tree against its own template base to find the user's own work.",
        parents=[common],
    )
    _add_ssh_options(baseline_parser, required=True)
    baseline_parser.add_argument(
        "--repo-root",
        required=True,
        help="The source's repo checkout (from detect-layout).",
    )
    baseline_parser.add_argument(
        "--layout",
        required=True,
        choices=[LAYOUT_PRE_DECLUTTER, LAYOUT_CURRENT],
        help="The source's layout (from detect-layout); selects whether paths are mapped.",
    )
    baseline_parser.set_defaults(func=_cmd_baseline_diff)

    agents_parser = sub.add_parser(
        "list-agents",
        help="Enumerate the source's agents and the session files each should adopt.",
        parents=[common],
    )
    _add_ssh_options(agents_parser, required=True)
    agents_parser.add_argument(
        "--host-dir",
        required=True,
        help="The source's mngr host dir (from detect-layout).",
    )
    agents_parser.add_argument(
        "--accounts-dir",
        default=DEFAULT_ACCOUNTS_DIR,
        help="The source's chat accounts dir, where a claude chat's sessions are filed.",
    )
    agents_parser.set_defaults(func=_cmd_list_agents)

    copy_data_parser = sub.add_parser(
        "copy-data",
        help="Copy the source's data tree into this workspace's checkout, keeping every file already here.",
        parents=[common],
    )
    _add_ssh_options(copy_data_parser, required=True)
    copy_data_parser.add_argument(
        "--repo-root",
        required=True,
        help="The source's repo root (from detect-layout).",
    )
    copy_data_parser.add_argument(
        "--layout",
        required=True,
        choices=sorted(_DATA_DIR_BY_LAYOUT),
        help="The source layout (from detect-layout).",
    )
    copy_data_parser.set_defaults(func=_cmd_copy_data)

    branches_parser = sub.add_parser(
        "classify-branches",
        help="Split the source's mngr/* branches into merged and unmerged.",
        parents=[common],
    )
    _add_ssh_options(branches_parser, required=True)
    branches_parser.add_argument(
        "--repo-root", required=True, help="The source's repo checkout."
    )
    branches_parser.set_defaults(func=_cmd_classify_branches)

    ports_parser = sub.add_parser(
        "list-ports",
        help="List the source's registered app ports and reconcile them against this workspace.",
        parents=[common],
    )
    _add_ssh_options(ports_parser, required=True)
    ports_parser.add_argument(
        "--repo-root", required=True, help="The source's repo checkout."
    )
    ports_parser.set_defaults(func=_cmd_list_ports)

    jobs_parser = sub.add_parser(
        "list-jobs",
        help="List the source's scheduled-job entries with their commands path-rewritten.",
        parents=[common],
    )
    _add_ssh_options(jobs_parser, required=True)
    jobs_parser.add_argument(
        "--repo-root", required=True, help="The source's repo checkout."
    )
    jobs_parser.set_defaults(func=_cmd_list_jobs)

    state_parser = sub.add_parser(
        "state-entries",
        help="Sort the source's data/.state/ entries into brought over, left behind, and ones to decide on.",
        parents=[common],
    )
    _add_ssh_options(state_parser, required=True)
    state_parser.add_argument(
        "--repo-root",
        required=True,
        help="The source's repo root (from detect-layout).",
    )
    state_parser.add_argument(
        "--layout",
        required=True,
        choices=sorted(_DATA_DIR_BY_LAYOUT),
        help="The source layout (from detect-layout).",
    )
    state_parser.set_defaults(func=_cmd_state_entries)

    audit_parser = sub.add_parser(
        "audit-scan",
        help="Scan files for latchkey, AI-integration, legacy-path, and retired-skill references.",
        parents=[common],
    )
    _add_ssh_options(audit_parser, required=False)
    audit_parser.add_argument(
        "--kind",
        action="append",
        choices=sorted(AUDIT_PATTERNS),
        help="Restrict to one audit kind [repeatable]; default: all.",
    )
    audit_parser.add_argument(
        "--paths-from", help="File listing paths to scan, one per line ('-' for stdin)."
    )
    audit_parser.add_argument("paths", nargs="*", help="Paths to scan.")
    audit_parser.set_defaults(func=_cmd_audit_scan)

    map_parser = sub.add_parser(
        "map-paths",
        help="Map legacy repo-relative paths onto the current layout, flagging ambiguous ones.",
        parents=[common],
    )
    map_parser.add_argument(
        "--paths-from", help="File listing paths to map, one per line ('-' for stdin)."
    )
    map_parser.add_argument("paths", nargs="*", help="Legacy paths to map.")
    map_parser.set_defaults(func=_cmd_map_paths)

    rewrite_parser = sub.add_parser(
        "rewrite-refs",
        help="Rewrite legacy path references inside migrated files, reporting every substitution.",
        parents=[common],
    )
    rewrite_parser.add_argument(
        "--paths-from",
        help="File listing paths to rewrite, one per line ('-' for stdin).",
    )
    rewrite_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Report the substitutions without writing.",
    )
    rewrite_parser.add_argument("paths", nargs="*", help="Files to rewrite in place.")
    rewrite_parser.set_defaults(func=_cmd_rewrite_refs)

    recreate_parser = sub.add_parser(
        "recreate-agents",
        help="Recreate the source's agents here as dormant chats with their sessions adopted.",
        parents=[common],
    )
    recreate_parser.add_argument(
        "--agents-json", required=True, help="The list-agents output to recreate from."
    )
    recreate_parser.add_argument(
        "--sessions-dir",
        required=True,
        help="Local directory holding the session JSONLs copied off the source, searched recursively.",
    )
    recreate_parser.add_argument(
        "--source-repo-root",
        required=True,
        help="The source's repo root (from detect-layout); an agent that worked elsewhere is recreated in that folder.",
    )
    recreate_parser.add_argument(
        "--accounts-dir",
        default=DEFAULT_ACCOUNTS_DIR,
        help="This workspace's chat accounts dir, holding the account folders the chats are bound to.",
    )
    recreate_parser.add_argument(
        "--mngr-binary", default="mngr", help="The mngr binary to call."
    )
    recreate_parser.set_defaults(func=_cmd_recreate_agents)

    desktops_parser = sub.add_parser(
        "restore-desktops",
        help="Bring the source's desktops, their visitors, and each person's arrangement of them into this workspace's shell.",
        parents=[common],
    )
    _add_ssh_options(desktops_parser, required=True)
    desktops_parser.add_argument(
        "--repo-root",
        required=True,
        help="The source's repo checkout (from detect-layout).",
    )
    desktops_parser.add_argument(
        "--layout",
        required=True,
        choices=[LAYOUT_PRE_DECLUTTER, LAYOUT_CURRENT],
        help="The source's layout (from detect-layout); a pre-declutter source's windows are not carried.",
    )
    desktops_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print the import and what it leaves behind; change nothing.",
    )
    desktops_parser.set_defaults(func=_cmd_restore_desktops)

    convert_parser = sub.add_parser(
        "convert-packages",
        help="Convert every landed user app, service and lib to a standalone uv project.",
    )
    convert_parser.add_argument(
        "--shared-lock",
        type=Path,
        default=None,
        help="The source workspace's uv.lock, the versions its packages ran on.",
    )
    convert_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print each package's changes; make none.",
    )
    convert_parser.set_defaults(func=_cmd_convert_packages)

    return parser


# The order the kinds are converted in: a package cannot lock on a user lib that is not
# converted yet, and apps and services are what use libs.
_CONVERSION_ORDER = ("system/libs/", "system/services/", "system/apps/")


def _conversion_rank(package: str) -> int:
    return next(
        (
            rank
            for rank, parent in enumerate(_CONVERSION_ORDER)
            if package.startswith(parent)
        ),
        len(_CONVERSION_ORDER),
    )


def _cmd_convert_packages(args: argparse.Namespace) -> int:
    """Convert the landed user packages with update-self's migration, the one writer of the
    standalone layout for packages that predate it; one that fails leaves the rest to go on."""
    repo_root = Path.cwd().resolve()
    is_any_failed = False
    for package in sorted(user_packages.user_packages(repo_root), key=_conversion_rank):
        is_any_failed |= (
            user_package_migration.migrate(
                repo_root, package, args.shared_lock, args.dry_run
            )
            != 0
        )
    return 1 if is_any_failed else 0


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except DataCopyError as exc:
        print(
            json.dumps({"error": "data_copy_failed", "detail": str(exc)}),
            file=sys.stderr,
        )
        return 1
    except SshError as exc:
        print(
            json.dumps(
                {
                    "error": "ssh_unreachable",
                    "detail": str(exc),
                    "hint": (
                        "The source workspace could not be reached. The brokered SSH grant is "
                        "time-limited -- re-request it and retry; if that fails, the old host is "
                        "offline and must be started first."
                    ),
                }
            ),
            file=sys.stderr,
        )
        return EXIT_SSH_UNREACHABLE


if __name__ == "__main__":
    sys.exit(main())
