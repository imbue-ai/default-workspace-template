"""Which creations a harden pass has covered, and which it still owes one.

A harden pass that merges leaves a marker for each creation it covered,
``data/.state/hardening/<kind>/<folder>.json`` (``app/news.json`` for ``system/apps/news``), recording the commit the creation was hardened at.
It lives under ``data/``, which git ignores, so it travels with the workspace (and its backups) and not
with the history. A creation whose folder is renamed loses its marker unless the marker is moved with it;
one deleted leaves a marker nothing reads.

A creation with a marker is hardened until something of the workspace's own changes its
footprint: a commit on the checked-out line after the marker's, or a file left unsaved. What
an update brings is not such a change: the merge of the upstream template, and the commits
the update made on the way to landing it.
"""

import json
import os
import re
import tomllib
from collections.abc import Sequence
from contextlib import suppress
from datetime import datetime
from datetime import timezone
from enum import auto
from pathlib import Path
from typing import Final

from loguru import logger
from pydantic import Field
from pydantic import ValidationError

from app_manifest.errors import AppManifestError
from app_manifest.errors import ScopeComputationError
from app_manifest.manifest import APPS_DIRECTORY_PARTS
from app_manifest.primitives import RepoRelativePath
from app_manifest.primitives import is_path_covered_by
from app_manifest.records import AppOrigin
from app_manifest.records import AppRecord
from app_manifest.records import app_directory_prefix
from app_manifest.records import load_all_records
from app_manifest.records import modifying_paths
from app_manifest.scope import CreationScope
from app_manifest.scope import CreationSpec
from app_manifest.scope import CreationSpecType
from app_manifest.scope import HistoryCommit
from app_manifest.scope import compute_creation_scope
from app_manifest.scope import find_commit
from app_manifest.scope import find_common_ancestor
from app_manifest.scope import list_changed_files
from app_manifest.scope import list_first_parent_history
from app_manifest.scope import list_first_parent_shas
from app_manifest.scope import list_paths_differing_between_trees
from app_manifest.scope import list_tracked_files
from app_manifest.scope import list_tree_entries
from app_manifest.scope import list_uncommitted_paths
from app_manifest.scope import load_app_manifests
from app_manifest.scope import read_file_at_revision
from app_manifest.scope import split_against_creations
from app_manifest.selection import is_test_file_name
from imbue.imbue_common.enums import LowerCaseStrEnum
from imbue.imbue_common.enums import UpperCaseStrEnum
from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.model_update import to_update
from imbue.imbue_common.primitives import NonEmptyStr
from imbue.imbue_common.pure import pure

MARKERS_DIRECTORY: Final[str] = "data/.state/hardening"
_TICKETS_DIRECTORY: Final[str] = "data/.tickets"
_HARDEN_TASKS_DIRECTORY: Final[str] = "data/.tasks/harden"
# What under a workspace's repo root its hardening standing is read from, besides its history: the markers, and the
# tickets and harden task records the backfill of passes from before markers reads.
STANDING_RECORD_DIRECTORIES: Final[tuple[str, ...]] = (MARKERS_DIRECTORY, _TICKETS_DIRECTORY, _HARDEN_TASKS_DIRECTORY)

_APPS_DIRECTORY: Final[str] = "/".join(APPS_DIRECTORY_PARTS)
_SERVICES_DIRECTORY: Final[str] = "system/services"
_SKILLS_DIRECTORY: Final[str] = ".agents/skills"
_MARKER_KIND_BY_PARENT: Final[dict[str, str]] = {
    _APPS_DIRECTORY: CreationSpecType.APP.value,
    _SERVICES_DIRECTORY: CreationSpecType.SERVICE.value,
    _SKILLS_DIRECTORY: CreationSpecType.SKILL.value,
}
_THIRD_PARTY_SKILLS_FILE: Final[str] = ".agents/third-party-skills.toml"

# The subjects that mark the template's place in a workspace's history, as
# .agents/shared/scripts/agents_shared/resolve_template_base.py reads them, and the ones the update
# apply writes when it lands or undoes an update (the update-self skill's update_ledger.py and
# update_apply.py).
_INITIAL_WORKSPACE_COMMIT_SUBJECT: Final[str] = "Initial workspace commit"
_UPDATE_MERGE_SUBJECT_PREFIX: Final[str] = "update-self:"
_UPDATE_LANDED_SUBJECT_PREFIX: Final[str] = "version history: updated to "
_UPDATE_ROLLBACK_SUBJECT_PREFIXES: Final[tuple[str, ...]] = (
    "Roll back update apply",
    'Revert "Roll back update apply',
)


class HardenOperation(LowerCaseStrEnum):
    """What wrote a marker: one of the three harden operations, the backfill of a pass from before markers, or a
    migration that brought over a creation its old workspace had hardened."""

    CRYSTALLIZE = auto()
    UPDATE = auto()
    HEAL = auto()
    BACKFILL = auto()
    MIGRATE = auto()


# The operations a harden pass marks its creations with; BACKFILL is written only by ``backfill_markers``, and
# MIGRATE only by the migrate-workspace skill.
PASS_OPERATIONS: Final[tuple[HardenOperation, ...]] = (
    HardenOperation.CRYSTALLIZE,
    HardenOperation.UPDATE,
    HardenOperation.HEAL,
)


class HardeningState(UpperCaseStrEnum):
    """Where a creation stands against its marker."""

    HARDENED = auto()
    CHANGED = auto()
    UNMARKED = auto()


class MarkerWriteError(AppManifestError):
    """A marker cannot be written: the creation has no folder to hold one."""


class HardenedMarker(FrozenModel):
    """What a creation's marker file records."""

    commit: NonEmptyStr = Field(description="The full sha of the commit the creation was hardened at")
    hardened_at: datetime = Field(description="When the marker was written")
    operation: HardenOperation = Field(description="What wrote it")


class CreationHardening(FrozenModel):
    """One creation's standing: whether a harden pass covers what is there now."""

    creation: NonEmptyStr = Field(description="The creation as a pass names it: <type>:<name>")
    directory: RepoRelativePath = Field(description="The creation's own folder")
    state: HardeningState = Field(description="HARDENED, CHANGED since its marker, or UNMARKED")
    is_built_in: bool = Field(
        description="Whether the template came with it, so only a local change is the workspace's"
    )
    is_critical: bool = Field(
        description="Whether it is an app whose change lands through the update apply, never a plain merge"
    )
    marker: HardenedMarker | None = Field(
        description="Its marker, when it has one naming a commit the repository holds"
    )
    diff_base: NonEmptyStr | None = Field(
        description="The commit before its unhardened work, which a pass takes as its diff base; null when hardened"
    )
    oldest_unhardened_change_at: datetime | None = Field(
        description="When its oldest unhardened change was made; null when hardened"
    )
    newest_unhardened_commit: NonEmptyStr | None = Field(
        description="The newest commit of its unhardened work, which tells whether it has changed since a pass "
        "over it failed; null when hardened, or when its only unhardened work is unsaved"
    )
    uncommitted_paths: tuple[RepoRelativePath, ...] = Field(
        description="The paths of its footprint with unsaved work, which a pass needs committed first"
    )


class HardenPass(FrozenModel):
    """The creations one harden pass would cover: those whose footprints share a path."""

    creations: tuple[CreationHardening, ...] = Field(description="Each creation's standing, by name")
    diff_base: NonEmptyStr | None = Field(description="The commit before the unhardened work of all of them")
    oldest_unhardened_change_at: datetime | None = Field(description="The oldest unhardened change among them")


class HardeningStatus(FrozenModel):
    """Every creation a harden pass could cover, and the passes still owed."""

    template_base: NonEmptyStr = Field(description="The template commit the workspace is on")
    passes: tuple[HardenPass, ...] = Field(description="The passes owed, oldest unhardened change first")
    hardened: tuple[NonEmptyStr, ...] = Field(description="The creations whose marker covers what is there now")


class _WorkspaceHistory(FrozenModel):
    """What the checked-out line says of the workspace: where the template is, and its own commits."""

    template_base: NonEmptyStr = Field(description="The template commit the workspace is on")
    commits: tuple[HistoryCommit, ...] = Field(
        description="The commits since the workspace was created that are the workspace's own, newest first"
    )


@pure
def _spec_text(spec: CreationSpec) -> NonEmptyStr:
    return NonEmptyStr(f"{spec.type.value}:{spec.name}")


def creation_directory(repo_root: Path, spec: CreationSpec) -> RepoRelativePath:
    """The creation's own folder: an app's or a service's package directory, or a skill's
    directory. A skill an app carries is part of that app, so it names the app's folder.

    Raises MarkerWriteError for a creation that has no folder of its own, which is a shared
    script or reference and keeps no marker."""
    if spec.type is CreationSpecType.SHARED:
        raise MarkerWriteError(f"{_spec_text(spec)} is a shared script or reference, which keeps no marker")
    return RepoRelativePath(compute_creation_scope(repo_root, spec).primary[0].rstrip("/"))


def marker_path(repo_root: Path, spec: CreationSpec) -> Path:
    """Where the creation's marker is kept: ``data/.state/hardening/<kind>/<folder>.json``, named
    after the creation's own folder, so a skill an app carries shares the app's marker. Raises
    MarkerWriteError for a shared script or reference, which keeps none."""
    directory = creation_directory(repo_root, spec)
    parent, _, folder = directory.rpartition("/")
    kind = _MARKER_KIND_BY_PARENT.get(parent)
    if kind is None:
        raise MarkerWriteError(f"{_spec_text(spec)} is in {directory}, which is no creation's folder")
    return repo_root / MARKERS_DIRECTORY / kind / f"{folder}.json"


def read_marker(repo_root: Path, spec: CreationSpec) -> HardenedMarker | None:
    """The creation's marker, or None when it has none or the file is not a marker."""
    path = marker_path(repo_root, spec)
    try:
        return HardenedMarker.model_validate_json(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValidationError) as e:
        logger.warning("Reading {} as no marker, because it is not one: {}", path, e)
        return None


def write_marker(repo_root: Path, spec: CreationSpec, marker: HardenedMarker) -> Path:
    """Write the creation's marker, replacing the one it had in a single step.

    Raises MarkerWriteError when the file cannot be written."""
    path = marker_path(repo_root, spec)
    scratch = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        scratch.write_text(f"{json.dumps(marker.model_dump(mode='json'), indent=2)}\n", encoding="utf-8")
        scratch.replace(path)
    except OSError as e:
        with suppress(OSError):
            scratch.unlink(missing_ok=True)
        raise MarkerWriteError(f"cannot write {path}: {e}") from e
    return path


def mark_hardened(
    repo_root: Path, specs: Sequence[CreationSpec], commit: str, operation: HardenOperation, now: datetime
) -> tuple[Path, ...]:
    """Write the marker of each creation in ``specs`` at ``commit``, skipping a shared script or
    reference, which keeps none. Returns the markers written.

    Raises ScopeComputationError when the repository holds no such commit, and MarkerWriteError,
    once every other marker is written, when a creation is no longer there to mark or its marker
    cannot be written."""
    sha = find_commit(repo_root, commit)
    if sha is None:
        raise ScopeComputationError(f"{commit!r} names no commit in {repo_root}, so nothing was hardened at it")
    marker = HardenedMarker(commit=sha, hardened_at=now, operation=operation)
    written: dict[Path, None] = {}
    problems: list[str] = []
    for spec in specs:
        if spec.type is CreationSpecType.SHARED:
            continue
        try:
            if not (repo_root / creation_directory(repo_root, spec)).is_dir():
                raise MarkerWriteError("it is no longer in the workspace")
            written[write_marker(repo_root, spec, marker)] = None
        except (ScopeComputationError, MarkerWriteError) as e:
            problems.append(f"{_spec_text(spec)}: {e}")
    if problems:
        raise MarkerWriteError("not marked: " + "; ".join(problems))
    return tuple(written)


@pure
def _find_update_owned(commits: Sequence[HistoryCommit]) -> frozenset[str]:
    """The commits an update made, of a first-parent line given newest first.

    An update lands as the merge of the upstream template, then the commits its worker made on
    top, then the commit that records the new version. A merge among the worker's commits
    brought in the workspace's own work, so it is not the update's. An update that never
    recorded a version (it was interrupted, or predates the record) is told by its merge alone,
    since nothing says where its own commits end. A rollback, and the revert that undoes one,
    are the update apply's too.
    """
    owned: set[str] = set()
    oldest_first = list(reversed(commits))
    for index, commit in enumerate(oldest_first):
        if commit.subject.startswith(_UPDATE_ROLLBACK_SUBJECT_PREFIXES):
            owned.add(commit.sha)
        if not _is_update_merge(commit):
            continue
        owned.add(commit.sha)
        following = oldest_first[index + 1 :]
        end = next(
            (
                offset
                for offset, later in enumerate(following)
                if later.subject.startswith(_UPDATE_LANDED_SUBJECT_PREFIX) or _is_update_merge(later)
            ),
            None,
        )
        if end is None or _is_update_merge(following[end]):
            continue
        owned.update(later.sha for later in following[: end + 1] if len(later.parents) < 2)
    return frozenset(owned)


@pure
def _is_update_merge(commit: HistoryCommit) -> bool:
    return commit.subject.startswith(_UPDATE_MERGE_SUBJECT_PREFIX) and len(commit.parents) == 2


def _read_workspace_history(repo_root: Path) -> _WorkspaceHistory:
    """Raises ScopeComputationError when the checked-out line has no marker of where the template is."""
    template_base: str | None = None
    origin: str | None = None
    for commit in list_first_parent_history(repo_root, None, "HEAD", is_with_files=False):
        if template_base is None and _is_update_merge(commit):
            template_base = commit.parents[1]
        if commit.subject == _INITIAL_WORKSPACE_COMMIT_SUBJECT:
            origin = commit.sha
            break
    if origin is None:
        raise ScopeComputationError(
            f"the history of {repo_root} has no {_INITIAL_WORKSPACE_COMMIT_SUBJECT!r}, so nothing says which of its "
            "creations the template came with"
        )
    commits = list_first_parent_history(repo_root, origin, "HEAD", is_with_files=True)
    owned = _find_update_owned(commits)
    return _WorkspaceHistory(
        template_base=NonEmptyStr(template_base if template_base is not None else origin),
        commits=tuple(commit for commit in commits if commit.sha not in owned),
    )


def _read_third_party_skills(repo_root: Path) -> frozenset[str]:
    """The skills installed from elsewhere, which keep the shape they came with."""
    path = repo_root / _THIRD_PARTY_SKILLS_FILE
    if not path.is_file():
        return frozenset()
    try:
        skills = tomllib.loads(path.read_text(encoding="utf-8")).get("skills", {})
    except (OSError, tomllib.TOMLDecodeError) as e:
        raise ScopeComputationError(f"cannot read {path}: {e}") from e
    return frozenset(skills) if isinstance(skills, dict) else frozenset()


def _is_installed_app_modified(repo_root: Path, record: AppRecord, uncommitted: Sequence[RepoRelativePath]) -> bool:
    """Whether an installed app differs from what was installed, in what is committed or in unsaved
    work, in any path outside the regenerable set."""
    directory = app_directory_prefix(record)
    unsaved = [path for path in uncommitted if is_path_covered_by(directory, path)]
    if modifying_paths(unsaved):
        return True
    if not record.upstream_tree:
        return False
    try:
        differing = list_paths_differing_between_trees(repo_root, record.upstream_tree, f"HEAD:{directory}")
    except ScopeComputationError as e:
        logger.warning("Taking {} as modified, because its installed tree cannot be compared: {}", record.name, e)
        return True
    return bool(modifying_paths(differing))


def list_hardenable_creations(repo_root: Path) -> tuple[CreationSpec, ...]:
    """Every creation a harden pass could cover, each named once.

    They are the apps this workspace built, the installed apps it has modified, the services
    and skills it created, and whatever the template came with that the workspace has changed.
    A skill an app carries is part of that app, and a skill installed from elsewhere is left
    as it came.

    Raises ScopeComputationError when the history does not say where the template is.
    """
    repo_root = repo_root.resolve()
    return tuple(_list_hardenable(repo_root, _read_workspace_history(repo_root)))


def _list_hardenable(repo_root: Path, history: _WorkspaceHistory) -> dict[CreationSpec, bool]:
    """Each hardenable creation, with whether the template came with it."""
    uncommitted = list_uncommitted_paths(repo_root)
    base = history.template_base
    # The template's commit is an ancestor of HEAD, so this is everything the workspace has on top of it.
    local_changes = (*list_changed_files(repo_root, base, "HEAD").files, *uncommitted)
    held = frozenset(
        "/".join(path.split("/")[:3])
        for path in (*list_tracked_files(repo_root), *uncommitted)
        if path.count("/") >= 3
    )
    is_built_in_by_creation: dict[CreationSpec, bool] = {}

    # Apps: the template's tree says which it came with. An app with no record that the template did not bring is
    # the workspace's own all the same: it was built before records existed.
    package_by_record = {record.package: record for record in load_all_records(repo_root)}
    built_in_apps = list_tree_entries(repo_root, base, _APPS_DIRECTORY)
    for loaded in load_app_manifests(repo_root):
        package = loaded.manifest_path.parent.name
        record = package_by_record.get(package)
        spec = CreationSpec(type=CreationSpecType.APP, name=NonEmptyStr(loaded.manifest.name))
        if record is None:
            is_built_in_by_creation[spec] = package in built_in_apps
        elif record.origin is AppOrigin.LOCAL or _is_installed_app_modified(repo_root, record, uncommitted):
            is_built_in_by_creation[spec] = False

    # Services and skills: the template's tree says which it came with.
    for directory, spec_type in (
        (_SERVICES_DIRECTORY, CreationSpecType.SERVICE),
        (_SKILLS_DIRECTORY, CreationSpecType.SKILL),
    ):
        built_in = list_tree_entries(repo_root, base, directory)
        skipped = _read_third_party_skills(repo_root) if spec_type is CreationSpecType.SKILL else frozenset()
        for entry in sorted((repo_root / directory).iterdir()) if (repo_root / directory).is_dir() else ():
            if entry.is_symlink() or not entry.is_dir() or entry.name in skipped:
                continue
            # A directory git holds nothing of (the virtual environment a deleted creation left) is no creation.
            if f"{directory}/{entry.name}" not in held:
                continue
            is_built_in_by_creation[CreationSpec(type=spec_type, name=NonEmptyStr(entry.name))] = (
                entry.name in built_in
            )

    # What the template came with counts only once the workspace has changed it.
    hardenable: dict[CreationSpec, bool] = {}
    for spec, is_built_in in is_built_in_by_creation.items():
        if is_built_in and not _owned_paths_among(_scope_of(repo_root, spec), local_changes):
            continue
        hardenable[spec] = is_built_in
    return hardenable


def _scope_of(repo_root: Path, spec: CreationSpec) -> CreationScope:
    scope = compute_creation_scope(repo_root, spec)
    # The apps a skill is used by are what a pass over the skill reads, not part of what it owns.
    return scope.model_copy_update(to_update(scope.field_ref().context, ()))


@pure
def _owned_paths_among(scope: CreationScope, paths: Sequence[RepoRelativePath]) -> tuple[RepoRelativePath, ...]:
    """The ones of ``paths`` the creation's own files and references account for. A change to a
    shared configuration file is not a change to the creation whose block it holds."""
    unwired = scope.model_copy_update(to_update(scope.field_ref().wiring, ()))
    inside, _ = split_against_creations(paths, (unwired,))
    return inside


def compute_hardening(repo_root: Path, spec: CreationSpec) -> CreationHardening:
    """Where one creation stands against its marker.

    No marker, or one naming a commit the repository does not hold, is UNMARKED. Otherwise the
    creation is CHANGED when its footprint has unsaved work, or a commit after the marker's
    that an update did not make.
    """
    repo_root = repo_root.resolve()
    history = _read_workspace_history(repo_root)
    is_built_in = _list_hardenable(repo_root, history).get(spec, False)
    return _compute_hardening(repo_root, spec, history, list_uncommitted_paths(repo_root), is_built_in)


def _compute_hardening(
    repo_root: Path,
    spec: CreationSpec,
    history: _WorkspaceHistory,
    uncommitted: Sequence[RepoRelativePath],
    is_built_in: bool,
) -> CreationHardening:
    scope = _scope_of(repo_root, spec)
    marker = read_marker(repo_root, spec)
    if marker is not None and find_commit(repo_root, marker.commit) is None:
        marker = None

    # The workspace's own commits that changed the footprint and that no marker covers, newest first.
    covered = None if marker is None else list_first_parent_shas(repo_root, marker.commit, "HEAD")
    unhardened = [
        commit
        for commit in history.commits
        if (covered is None or commit.sha in covered) and _owned_paths_among(scope, commit.files)
    ]
    unsaved = _owned_paths_among(scope, uncommitted)

    if marker is None:
        state = HardeningState.UNMARKED
    elif unhardened or unsaved:
        state = HardeningState.CHANGED
    else:
        state = HardeningState.HARDENED

    oldest = unhardened[-1] if unhardened else None
    if state is HardeningState.HARDENED:
        diff_base = None
    elif marker is not None:
        diff_base = marker.commit
    elif is_built_in:
        diff_base = history.template_base
    elif oldest is not None:
        diff_base = oldest.parents[0] if oldest.parents else None
    else:
        diff_base = find_commit(repo_root, "HEAD")
    change_times = [commit.committed_at for commit in unhardened] + [
        _modified_at(repo_root / path) for path in unsaved
    ]
    return CreationHardening(
        creation=_spec_text(spec),
        directory=creation_directory(repo_root, spec),
        state=state,
        is_built_in=is_built_in,
        is_critical=_is_critical(repo_root, spec),
        marker=marker,
        diff_base=diff_base,
        oldest_unhardened_change_at=min(change_times)
        if change_times and state is not HardeningState.HARDENED
        else None,
        newest_unhardened_commit=unhardened[0].sha if unhardened and state is not HardeningState.HARDENED else None,
        uncommitted_paths=unsaved,
    )


def _modified_at(path: Path) -> datetime:
    """When an unsaved file was last written; a deleted one counts from now, since nothing says when it went."""
    try:
        return datetime.fromtimestamp(path.lstat().st_mtime, tz=timezone.utc)
    except OSError:
        return datetime.now(tz=timezone.utc)


def _is_critical(repo_root: Path, spec: CreationSpec) -> bool:
    if spec.type is not CreationSpecType.APP:
        return False
    return any(
        loaded.manifest.critical
        for loaded in load_app_manifests(repo_root)
        if spec.name in (loaded.manifest.name, loaded.manifest_path.parent.name)
    )


class TicketFile(FrozenModel):
    """One `tk` ticket file as written: its frontmatter fields, its title and the text after the frontmatter."""

    fields: dict[str, str] = Field(description="The frontmatter's fields, as text")
    title: str = Field(description="The title, from its `# ` heading; empty when it has none")
    body: str = Field(description="Everything after the frontmatter, the title heading included")


def read_ticket_file(path: Path) -> TicketFile | None:
    """A `tk` ticket file (`data/.tickets/<id>.md`, or a harden task file of the same shape), or None when it
    cannot be read or is not one."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError) as e:
        logger.debug("Reading {} as no ticket, because it cannot be read: {}", path, e)
        return None
    if not lines or lines[0].strip() != "---":
        return None
    fields: dict[str, str] = {}
    for index, line in enumerate(lines[1:], start=1):
        if line.strip() == "---":
            rest = lines[index + 1 :]
            title = next((body[2:].strip() for body in rest if body.startswith("# ")), "")
            return TicketFile(fields=fields, title=title, body="\n".join(rest))
        key, separator, value = line.partition(":")
        if separator:
            fields[key.strip()] = value.strip()
    return None


@pure
def group_by_overlap(
    creations: Sequence[tuple[CreationHardening, CreationScope]],
) -> tuple[tuple[CreationHardening, ...], ...]:
    """The creations in groups one harden pass covers: two that share any path of their own files
    and references are in one group, directly or through a third."""
    group_of = list(range(len(creations)))

    def find(index: int) -> int:
        while group_of[index] != index:
            group_of[index] = group_of[group_of[index]]
            index = group_of[index]
        return index

    owned = [
        tuple(str(path) for path in (*scope.primary, *(reference.path for reference in scope.references)))
        for _, scope in creations
    ]
    for first in range(len(creations)):
        for second in range(first + 1, len(creations)):
            if any(
                is_path_covered_by(one, other) or is_path_covered_by(other, one)
                for one in owned[first]
                for other in owned[second]
            ):
                group_of[find(second)] = find(first)
    groups: dict[int, list[CreationHardening]] = {}
    for index, (creation, _) in enumerate(creations):
        groups.setdefault(find(index), []).append(creation)
    return tuple(tuple(sorted(group, key=lambda creation: creation.creation)) for group in groups.values())


@pure
def order_passes(passes: Sequence[HardenPass]) -> tuple[HardenPass, ...]:
    """The passes with the oldest unhardened change first; one with no dated change goes last."""
    latest = datetime.max.replace(tzinfo=timezone.utc)
    return tuple(
        sorted(
            passes,
            key=lambda harden_pass: (
                harden_pass.oldest_unhardened_change_at or latest,
                harden_pass.creations[0].creation,
            ),
        )
    )


def compute_hardening_status(repo_root: Path) -> HardeningStatus:
    """Every hardenable creation's standing, with the ones owed a pass grouped and ordered.

    Raises ScopeComputationError when the history does not say where the template is.
    """
    repo_root = repo_root.resolve()
    history = _read_workspace_history(repo_root)
    uncommitted = list_uncommitted_paths(repo_root)
    standings: list[tuple[CreationHardening, CreationScope]] = []
    for spec, is_built_in in _list_hardenable(repo_root, history).items():
        standing = _compute_hardening(repo_root, spec, history, uncommitted, is_built_in)
        standings.append((standing, _scope_of(repo_root, spec)))
    owed = [pair for pair in standings if pair[0].state is not HardeningState.HARDENED]
    passes = [
        HardenPass(
            creations=group,
            diff_base=_find_pass_diff_base(repo_root, group),
            oldest_unhardened_change_at=min(
                (creation.oldest_unhardened_change_at for creation in group if creation.oldest_unhardened_change_at),
                default=None,
            ),
        )
        for group in group_by_overlap(owed)
    ]
    return HardeningStatus(
        template_base=history.template_base,
        passes=order_passes(passes),
        hardened=tuple(
            sorted(standing.creation for standing, _ in standings if standing.state is HardeningState.HARDENED)
        ),
    )


def _find_pass_diff_base(repo_root: Path, group: Sequence[CreationHardening]) -> NonEmptyStr | None:
    """The commit before the unhardened work of every creation in the group: the one all their diff bases descend from."""
    bases = list(dict.fromkeys(creation.diff_base for creation in group if creation.diff_base is not None))
    if not bases:
        return None
    return bases[0] if len(bases) == 1 else find_common_ancestor(repo_root, bases)


@pure
def render_hardening_status(status: HardeningStatus) -> str:
    """The status as JSON text, indented and newline-terminated."""
    return f"{json.dumps(status.model_dump(mode='json'), indent=2)}\n"


@pure
def describe_hardening_status(status: HardeningStatus) -> str:
    """The status as lines a person reads: one block per pass owed, then the hardened creations."""
    lines: list[str] = []
    for index, harden_pass in enumerate(status.passes, start=1):
        since = harden_pass.oldest_unhardened_change_at
        lines.append(
            f"pass {index}: {' '.join(creation.creation for creation in harden_pass.creations)}"
            f" (oldest unhardened change {since.isoformat() if since is not None else 'undated'},"
            f" diff base {harden_pass.diff_base or 'none'})"
        )
        for creation in harden_pass.creations:
            notes = [creation.state.value]
            if creation.is_built_in:
                notes.append("built-in")
            if creation.is_critical:
                notes.append("critical")
            if creation.uncommitted_paths:
                notes.append(f"{len(creation.uncommitted_paths)} unsaved")
            lines.append(f"  {creation.creation}: {', '.join(notes)}")
    if not status.passes:
        lines.append("no pass owed")
    if status.hardened:
        lines.append(f"hardened: {' '.join(status.hardened)}")
    return "\n".join(lines) + "\n"


# CLEANUP: remove backfill_markers and everything below it, its call in the Caretaker's check
# (caretaker.cli.backfill_markers_once), its call in the migrate-workspace skill (hardening_standing.py), the two
# directories it reads from STANDING_RECORD_DIRECTORIES, and CaretakerState.markers_backfilled_at, once
# workspaces whose harden passes ran before markers existed no longer matter, as workspaces to migrate from too.
# A workspace that has not run the backfill by then gets a full pass again for each creation those passes covered.
# Keep HardenOperation.BACKFILL: the markers the backfill wrote name it, and a marker that fails to read is no marker.
_PASS_TICKET_TITLE: Final[re.Pattern[str]] = re.compile(r"(crystallize|update|heal) (.+)")
# A lead words its own merge message, so only the worker's name is looked for in it: "Merge branch
# 'mngr/update-news'", "Merge update-news: tested", "Provisional merge of crystallize-news at milestone ...".
_PASS_MERGE_SUBJECT: Final[re.Pattern[str]] = re.compile(r"(?<![\w-])(crystallize|update|heal)-[A-Za-z0-9._]")
_DONE_REPORT_SUFFIX: Final[str] = "-status-done.md"


def backfill_markers(repo_root: Path, now: datetime) -> tuple[Path, ...]:
    """Write a marker for each creation a harden pass covered before markers existed, at that pass's merge.
    Returns the markers written.

    A creation with no marker (or one naming a commit the repository lacks) is marked at the newest merge of a
    harden worker's branch that changed it when a closed pass ticket or a done report names the creation, and
    otherwise at the newest such merge that added test files under its folder. Any other creation is left for a
    harden pass.

    Raises ScopeComputationError when the history does not say where the template is, and MarkerWriteError, once
    every other marker is written, when a marker cannot be written.
    """
    repo_root = repo_root.resolve()
    history = _read_workspace_history(repo_root)
    written: list[Path] = []
    problems: list[str] = []
    for spec in _list_hardenable(repo_root, history):
        marker = read_marker(repo_root, spec)
        if marker is not None and find_commit(repo_root, marker.commit) is not None:
            continue
        merge = _find_finished_pass_merge(repo_root, spec, history)
        if merge is None:
            continue
        try:
            written.append(
                write_marker(
                    repo_root, spec, HardenedMarker(commit=merge, hardened_at=now, operation=HardenOperation.BACKFILL)
                )
            )
        except MarkerWriteError as e:
            problems.append(f"{_spec_text(spec)}: {e}")
    if problems:
        raise MarkerWriteError("not marked: " + "; ".join(problems))
    return tuple(written)


def _find_finished_pass_merge(repo_root: Path, spec: CreationSpec, history: _WorkspaceHistory) -> NonEmptyStr | None:
    """The merge to mark ``spec`` at: the newest harden merge that changed it when a ticket or done report says a
    pass over it finished, else the newest one that added test files under its folder; None when there is none."""
    scope = _scope_of(repo_root, spec)
    merges = [
        commit
        for commit in history.commits
        if len(commit.parents) > 1
        and _PASS_MERGE_SUBJECT.search(commit.subject) is not None
        and _owned_paths_among(scope, commit.files)
    ]
    if not merges:
        return None
    names = frozenset({_spec_text(spec), spec.name})
    if _has_closed_pass_ticket(repo_root / _TICKETS_DIRECTORY, names) or _has_done_report(repo_root, names):
        return merges[0].sha
    directory = creation_directory(repo_root, spec)
    return next((merge.sha for merge in merges if _adds_test_files(repo_root, merge, directory)), None)


def _has_closed_pass_ticket(tickets_directory: Path, names: frozenset[str]) -> bool:
    if not tickets_directory.is_dir():
        return False
    for path in tickets_directory.glob("*.md"):
        ticket = read_ticket_file(path)
        if ticket is None or ticket.fields.get("status") != "closed":
            continue
        match = _PASS_TICKET_TITLE.fullmatch(ticket.title)
        if match is not None and not names.isdisjoint(match.group(2).split()):
            return True
    return False


def _has_done_report(repo_root: Path, names: frozenset[str]) -> bool:
    tasks_directory = repo_root / _HARDEN_TASKS_DIRECTORY
    if not tasks_directory.is_dir():
        return False
    for runtime_directory in tasks_directory.iterdir():
        task = read_ticket_file(runtime_directory / "task.md") if runtime_directory.is_dir() else None
        covered = task.fields.get("creations", "").split() if task is not None else []
        if not names.isdisjoint(covered) and any(runtime_directory.glob(f"reports/consumed/*{_DONE_REPORT_SUFFIX}")):
            return True
    return False


def _adds_test_files(repo_root: Path, merge: HistoryCommit, directory: RepoRelativePath) -> bool:
    """Whether ``merge`` brought a test file under ``directory`` that its first parent did not have."""
    return any(
        is_test_file_name(path)
        and is_path_covered_by(directory, path)
        and read_file_at_revision(repo_root, merge.parents[0], path) is None
        for path in merge.files
    )
