"""Converting an app built before the self-contained layout into a user app with a record.

Such an app sits under ``system/apps/`` with a manifest and a hand-written program file. Its
routines are under ``system/routines/``, each naming the app in its ``app`` field, and its
manifest's ``[[references]]`` names what else in the workspace was built for it. Converting it
moves the routines into the app's directory, moves the references into its record (apart from one
naming a routine that moves), and replaces its program file with the generated one. A skill a
reference names stays where it is: a skill joins an app only when the app is published.

A conversion either completes or changes nothing. It is planned in full before anything is
written, every step it then takes is undone if a later one fails, and an app whose existing
program file runs something other than what its manifest generates is left as it is, with the
reason, for an agent to bring its manifest in line. The program file's other supervisord settings
are the generated file's, and each one it replaces is noted.
"""

import re
import shutil
import tomllib
from collections.abc import Callable
from enum import auto
from pathlib import Path
from typing import Final

import tomlkit
from imbue.imbue_common.enums import UpperCaseStrEnum
from imbue.imbue_common.frozen_model import FrozenModel
from loguru import logger
from pydantic import Field

from app_install.collisions import find_collisions
from app_install.derived import derive_files
from app_install.derived import describe_differences
from app_install.derived import program_names
from app_install.derived import write_derived_files
from app_install.errors import AppAlreadyRegisteredError
from app_install.errors import AppNotFoundError
from app_install.paths import APP_ROUTINES_DIRNAME
from app_install.paths import APPS_DIRECTORY
from app_install.paths import ROUTINES_DIRECTORY
from app_install.paths import app_directory
from app_install.paths import manifest_path
from app_install.paths import program_conf_path
from app_install.ports import allocate_named_ports
from app_install.ports import allocate_port
from app_install.ports import local_port_of_row
from app_install.ports import read_registry_rows
from app_manifest.errors import AppManifestError
from app_manifest.manifest import AppManifest
from app_manifest.manifest import ManifestReadMode
from app_manifest.manifest import load_manifest
from app_manifest.manifest import port_row_name
from app_manifest.manifest import scaffold_env_prefix
from app_manifest.records import AppOrigin
from app_manifest.records import AppRecord
from app_manifest.records import RecordReference
from app_manifest.records import load_all_records
from app_manifest.records import record_path
from app_manifest.records import write_record

_REGISTERED_URL_PATTERN: Final[re.Pattern[str]] = re.compile(r"--url\s+http://(?:localhost|127\.0\.0\.1):(\d+)")
_COMMENT_PREFIXES: Final[tuple[str, ...]] = ("#", ";")
_COMMAND_KEY: Final[str] = "command"
_ENVIRONMENT_KEY: Final[str] = "environment"
# A step of a program's command that registers the app, up to the separator that ends it.
_REGISTRATION_STEP_PATTERN: Final[re.Pattern[str]] = re.compile(r"python3 system/scripts/forward_port\.py[^&;|\"\n]*")
_REGISTRATION_MARK: Final[str] = "<registration> "
# One ``NAME=value`` pair of a supervisord ``environment=`` line, whose quoted values may hold commas.
_ENVIRONMENT_PAIR_PATTERN: Final[re.Pattern[str]] = re.compile(r"""([A-Za-z_][A-Za-z0-9_]*)=("[^"]*"|'[^']*'|[^,]*)""")


class _UndoKind(UpperCaseStrEnum):
    MOVE_BACK = auto()
    RESTORE_TEXT = auto()
    DELETE = auto()
    REMOVE_EMPTY_DIRECTORY = auto()


class _UndoStep(FrozenModel):
    """How to take back one step of a conversion."""

    kind: _UndoKind = Field(description="What undoing the step does")
    path: Path = Field(description="The path the step left changed")
    original_path: Path | None = Field(default=None, description="Where a moved path came from")
    original_text: str | None = Field(default=None, description="What a rewritten file held")


class MigrationPlan(FrozenModel):
    """Everything converting one app will do, or why it cannot be converted."""

    name: str = Field(description="The app's name")
    package: str = Field(description="The app's directory under system/apps/")
    port: int = Field(description="The port the app keeps")
    ports: dict[str, int] = Field(description="The port of each further one the app's manifest declares, by name")
    moves: tuple[tuple[str, str], ...] = Field(
        description="Each routine file that moves into the app, as (from, to), repo-relative"
    )
    references: tuple[RecordReference, ...] = Field(description="What the app's record lists as using the app")
    scope_exclude: tuple[str, ...] = Field(description="The manifest's scope exclusions, relative to the app")
    notes: tuple[str, ...] = Field(description="What the conversion drops or leaves for a person to look at")
    problems: tuple[str, ...] = Field(description="Why the app cannot be converted as it is; empty when it can")


class MigrateOutcome(FrozenModel):
    """What a conversion did."""

    plan: MigrationPlan = Field(description="What was planned")
    is_converted: bool = Field(description="Whether the app is now a user app with a record")
    problems: tuple[str, ...] = Field(description="Why it was not converted; empty when it was")


def _own_port(repo_root: Path, manifest: AppManifest) -> int | None:
    """The port the app already runs on: the one its program registers, else the one its registry row names."""
    conf = program_conf_path(repo_root, str(manifest.program))
    if conf.is_file():
        match = _REGISTERED_URL_PATTERN.search(conf.read_text(encoding="utf-8"))
        if match is not None:
            return int(match.group(1))
    for row in read_registry_rows(repo_root):
        port = local_port_of_row(row) if row.get("name") == str(manifest.name) else None
        if port is not None:
            return port
    return None


def _own_named_ports(repo_root: Path, manifest: AppManifest) -> dict[str, int]:
    """The port each further one the manifest declares already runs on: the one a registry row named after the
    app and the port holds, so that a page that reaches it keeps its address."""
    port_by_row_name = {str(row.get("name")): local_port_of_row(row) for row in read_registry_rows(repo_root)}
    own_ports: dict[str, int] = {}
    for declared in manifest.ports:
        port = port_by_row_name.get(port_row_name(str(manifest.name), declared.name))
        if port is not None:
            own_ports[declared.name] = port
    return own_ports


def _routine_files_of(repo_root: Path, name: str) -> list[Path]:
    routines: list[Path] = []
    for path in sorted((repo_root / ROUTINES_DIRECTORY).glob("*.toml")):
        try:
            owner = tomllib.loads(path.read_text(encoding="utf-8")).get("app")
        except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as e:
            logger.debug("Not moving the routine {}, which cannot be read: {}", path, e)
            continue
        if owner == name:
            routines.append(path)
    return routines


def _line_key(line: str) -> str:
    """A program file line's setting, or the whole line for a section header."""
    return line if line.startswith("[") else line.partition("=")[0].strip()


def _settings_by_key(text: str) -> dict[str, str]:
    """A program file's section headers and settings, each by its key, without comments: a value continued on
    indented lines, as a multi-line ``environment=`` is, is joined onto its setting's line."""
    lines: list[str] = []
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith(_COMMENT_PREFIXES):
            continue
        if line[0].isspace() and lines:
            lines[-1] = f"{lines[-1]} {line.strip()}"
        else:
            lines.append(line)
    return {_line_key(line): line for line in lines}


def _environment_of(line: str | None) -> dict[str, str]:
    """The variables an ``environment=`` line sets, each value without the quotes around it."""
    if line is None:
        return {}
    variables: dict[str, str] = {}
    for name, raw in _ENVIRONMENT_PAIR_PATTERN.findall(line.partition("=")[2]):
        value = raw.strip()
        is_quoted = len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'"
        variables[name] = value[1:-1] if is_quoted else value
    return variables


def _comparable_line(key: str, line: str | None) -> str | None:
    """The line as it is compared, with a ``command=`` line's registration steps made alike: the generated file
    registers the app from its manifest, where one made before the app had a manifest registered it by name and
    icon."""
    if line is None or key != _COMMAND_KEY:
        return line
    marked = _REGISTRATION_STEP_PATTERN.sub(_REGISTRATION_MARK, line)
    return re.sub(f"(?:{re.escape(_REGISTRATION_MARK)}&& )+", _REGISTRATION_MARK + "&& ", marked)


def _program_file_differences(
    repo_root: Path, record: AppRecord, manifest: AppManifest
) -> tuple[list[str], list[str]]:
    """Why each existing program file of the app cannot be replaced by the generated one, and what replacing it
    changes in how supervisord runs the program.

    A file can be replaced when it runs the same command with the same environment as the generated one, apart
    from how it registers the app and the port the main program's generated file passes in the environment, which
    an app built before the port left its code already has as its default. Every other setting is the generated
    file's to make, and one it makes differently is noted.
    """
    generated_by_path = derive_files(repo_root, record, manifest).text_by_path
    main_program = str(manifest.program)
    conventional_port_variable = f"{scaffold_env_prefix(manifest.name)}_PORT"
    problems: list[str] = []
    notes: list[str] = []
    for program in program_names(manifest):
        conf = program_conf_path(repo_root, program)
        if not conf.is_file():
            continue
        relative_conf = conf.relative_to(repo_root).as_posix()
        existing = _settings_by_key(conf.read_text(encoding="utf-8"))
        generated = _settings_by_key(generated_by_path[relative_conf])
        existing_environment = _environment_of(existing.get(_ENVIRONMENT_KEY))
        generated_environment = _environment_of(generated.get(_ENVIRONMENT_KEY))
        if program == main_program and conventional_port_variable not in existing_environment:
            generated_environment.pop(conventional_port_variable, None)
        # A section only the old file has runs something the generated one would drop.
        run_keys = [*dict.fromkeys(key for key in (*generated, *existing) if key.startswith("[")), _COMMAND_KEY]
        differing = next(
            (
                existing.get(key, f"no {key} line")
                for key in run_keys
                if _comparable_line(key, existing.get(key)) != _comparable_line(key, generated.get(key))
            ),
            None,
        )
        if differing is None and existing_environment != generated_environment:
            differing = existing.get(_ENVIRONMENT_KEY, "no environment line")
        if differing is not None:
            problems.append(
                f"{relative_conf} is not what the app's manifest generates, so it is kept as it is; say how the "
                "app runs in app.toml ([run], [[services]], [[secrets]]) and convert it again. It first differs "
                f"at: {differing}"
            )
            continue
        for key, line in existing.items():
            if key.startswith("[") or key in (_COMMAND_KEY, _ENVIRONMENT_KEY) or generated.get(key) == line:
                continue
            notes.append(
                f"{relative_conf}: {line!r} is replaced by the generated {generated[key]!r}"
                if key in generated
                else f"{relative_conf}: {line!r} is dropped"
            )
    return problems, notes


def plan_migration(repo_root: Path, package: str, is_bound: Callable[[int], bool]) -> MigrationPlan:
    """What converting the app at ``system/apps/<package>`` would do.

    Raises AppNotFoundError for a directory with no manifest and AppAlreadyRegisteredError for an app that
    already has a record.
    """
    path = manifest_path(repo_root, package)
    if not path.is_file():
        raise AppNotFoundError(f"no app at {app_directory(repo_root, package).relative_to(repo_root).as_posix()}")
    records = load_all_records(repo_root)
    if any(record.package == package for record in records):
        raise AppAlreadyRegisteredError(f"the app at system/apps/{package} already has a record")
    # An app built before today's template may carry a key this one no longer knows.
    manifest = load_manifest(path, repo_root=repo_root, mode=ManifestReadMode.TOLERANT)
    name = str(manifest.name)
    port = _own_port(repo_root, manifest)
    if port is None:
        port = allocate_port(repo_root, records, None, is_bound)
    ports = allocate_named_ports(
        repo_root,
        records,
        [declared.name for declared in manifest.ports],
        _own_named_ports(repo_root, manifest),
        {port},
        is_bound,
    )
    record = AppRecord(name=manifest.name, package=package, port=port, ports=ports, origin=AppOrigin.LOCAL)
    app_relative = (APPS_DIRECTORY / package).as_posix()
    # The program files the app was given by hand are the app's own; the generated ones replace them.
    own_program_files = frozenset(
        program_conf_path(repo_root, program).relative_to(repo_root).as_posix() for program in program_names(manifest)
    )
    problems: list[str] = list(find_collisions(repo_root, package, manifest, own_program_files))
    notes: list[str] = []
    if manifest.wiring.programs:
        problems.append(
            f"its manifest lists [wiring] programs {[str(program) for program in manifest.wiring.programs]}; "
            "declare each as a [[services]] entry and convert it again"
        )
    fixed_port_names = [declared.name for declared in manifest.ports if declared.number is not None]
    if fixed_port_names:
        problems.append(
            f"its manifest gives the ports {fixed_port_names} a number; the workspace allocates the ports of an "
            "app with a record, so take each number out and convert it again"
        )
    program_file_problems, program_file_notes = _program_file_differences(repo_root, record, manifest)
    problems.extend(program_file_problems)
    notes.extend(program_file_notes)

    moves: list[tuple[str, str]] = []
    for routine in _routine_files_of(repo_root, name):
        target = f"{app_relative}/{APP_ROUTINES_DIRNAME}/{routine.name}"
        if (repo_root / target).exists():
            problems.append(f"{target} already exists, so the routine {routine.stem} cannot move into the app")
            continue
        moves.append((routine.relative_to(repo_root).as_posix(), target))
    # A routine that moves into the app is inside its footprint from then on, where no reference may point.
    moved_sources = frozenset(source for source, _ in moves)
    references: list[RecordReference] = []
    for reference in manifest.references:
        if str(reference.path) in moved_sources:
            notes.append(f"the reference {str(reference.path)!r} is dropped: the routine moves into the app")
            continue
        references.append(RecordReference(path=str(reference.path), note=str(reference.note or "")))

    scope_exclude: list[str] = []
    for glob in (str(glob) for glob in manifest.scope.exclude):
        if glob.startswith(f"{app_relative}/"):
            scope_exclude.append(glob.removeprefix(f"{app_relative}/"))
        else:
            notes.append(f"the scope exclusion {glob!r} names nothing inside the app and is dropped")
    return MigrationPlan(
        name=name,
        package=package,
        port=port,
        ports=ports,
        moves=tuple(moves),
        references=tuple(references),
        scope_exclude=tuple(scope_exclude),
        notes=tuple(notes),
        problems=tuple(problems),
    )


def _rewritten_manifest_text(text: str, scope_exclude: tuple[str, ...]) -> str:
    """The manifest without the tables a user app no longer declares, its comments kept."""
    document = tomlkit.parse(text)
    for table in ("references", "wiring"):
        if table in document:
            del document[table]
    if "scope" in document:
        if scope_exclude:
            document["scope"] = {"exclude": list(scope_exclude)}
        else:
            del document["scope"]
    return document.as_string()


def _undo(steps: list[_UndoStep]) -> None:
    for step in reversed(steps):
        if step.kind is _UndoKind.MOVE_BACK and step.original_path is not None:
            shutil.move(step.path, step.original_path)
        elif step.kind is _UndoKind.RESTORE_TEXT and step.original_text is not None:
            step.path.write_text(step.original_text, encoding="utf-8")
        elif step.kind is _UndoKind.DELETE:
            if step.path.is_symlink() or step.path.is_file():
                step.path.unlink()
        elif step.kind is _UndoKind.REMOVE_EMPTY_DIRECTORY:
            if step.path.is_dir() and not any(step.path.iterdir()):
                step.path.rmdir()
        else:
            logger.warning("An undo step of kind {} for {} had nothing to restore", step.kind, step.path)


def _apply(repo_root: Path, plan: MigrationPlan, steps: list[_UndoStep]) -> tuple[str, ...]:
    """Carry the plan out, recording how to take each step back; returns what is wrong with the result."""
    for source, target in plan.moves:
        target_path = repo_root / target
        if not target_path.parent.is_dir():
            steps.append(_UndoStep(kind=_UndoKind.REMOVE_EMPTY_DIRECTORY, path=target_path.parent))
            target_path.parent.mkdir(parents=True)
        shutil.move(repo_root / source, target_path)
        steps.append(_UndoStep(kind=_UndoKind.MOVE_BACK, path=target_path, original_path=repo_root / source))

    manifest_file = manifest_path(repo_root, plan.package)
    manifest_text = manifest_file.read_text(encoding="utf-8")
    steps.append(_UndoStep(kind=_UndoKind.RESTORE_TEXT, path=manifest_file, original_text=manifest_text))
    manifest_file.write_text(_rewritten_manifest_text(manifest_text, plan.scope_exclude), encoding="utf-8")
    manifest = load_manifest(manifest_file, repo_root=repo_root, mode=ManifestReadMode.TOLERANT)

    record = AppRecord(
        name=manifest.name,
        package=plan.package,
        port=plan.port,
        ports=plan.ports,
        origin=AppOrigin.LOCAL,
        references=plan.references,
    )
    record_file = record_path(repo_root, plan.name)
    if not record_file.parent.is_dir():
        steps.append(_UndoStep(kind=_UndoKind.REMOVE_EMPTY_DIRECTORY, path=record_file.parent))
    steps.append(_UndoStep(kind=_UndoKind.DELETE, path=record_file))
    write_record(repo_root, record)

    derived = derive_files(repo_root, record, manifest)
    for relative_path in sorted(set(derived.text_by_path) | set(derived.link_target_by_path)):
        path = repo_root / relative_path
        if path.is_file() and not path.is_symlink():
            steps.append(
                _UndoStep(kind=_UndoKind.RESTORE_TEXT, path=path, original_text=path.read_text(encoding="utf-8"))
            )
        else:
            steps.append(_UndoStep(kind=_UndoKind.DELETE, path=path))
    write_derived_files(repo_root, plan.package, derived)
    return (
        *find_collisions(repo_root, plan.package, manifest, frozenset()),
        *describe_differences(repo_root, plan.package, derived),
    )


def migrate_app(repo_root: Path, package: str, is_bound: Callable[[int], bool], is_dry_run: bool) -> MigrateOutcome:
    """Convert the app at ``system/apps/<package>`` into a user app, or leave it exactly as it was.

    Raises AppNotFoundError for a directory with no manifest and AppAlreadyRegisteredError for an app that
    already has a record; anything else that keeps the app from converting is in the outcome's problems.
    """
    plan = plan_migration(repo_root, package, is_bound)
    if plan.problems or is_dry_run:
        return MigrateOutcome(plan=plan, is_converted=False, problems=plan.problems)
    steps: list[_UndoStep] = []
    try:
        problems = _apply(repo_root, plan, steps)
    except (OSError, AppManifestError) as e:
        _undo(steps)
        return MigrateOutcome(plan=plan, is_converted=False, problems=(f"the conversion failed part-way: {e}",))
    if problems:
        _undo(steps)
        return MigrateOutcome(plan=plan, is_converted=False, problems=problems)
    return MigrateOutcome(plan=plan, is_converted=True, problems=())
