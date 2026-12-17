"""Every built-in app manifest validates, names a real supervisord program, is what
that program's registration line passes, and declares a memory band that exists.

Every manifest in the tree -- user-built apps included -- also validates against the real
repo root, which is what checks that its declared references (for an app with a record,
the ones its record lists) still exist where it says, and no two of them declare the same
name.
"""

import ast
import fnmatch
import os
import re
import tomllib
from pathlib import Path

import pytest
from app_install.operations import check as app_install_check
from app_manifest.errors import ManifestLoadError, RecordLoadError
from app_manifest.manifest import (
    MANIFEST_FILENAME,
    AppManifest,
    ManifestReadMode,
    TitleBarStyle,
    WindowOpensAt,
    WindowSettings,
    load_manifest,
)
from app_manifest.primitives import RESERVED_APP_NAMES
from app_manifest.records import (
    AppOrigin,
    AppRecord,
    RecordReference,
    load_all_records,
    write_record,
)
from app_manifest.scope import (
    APP_CONVENTIONS,
    SERVICE_CONVENTIONS,
    SKILL_CONVENTIONS,
    compute_app_scope,
    find_app_record,
    resolve_loaded_manifest,
)
from app_manifest.testing import write_app_manifest
from oom_priority import bands
from oom_priority.supervisord_testing import supervisord_commands
from workspace_bare_scripts import user_packages
from workspace_profile.manifest import find_off_grammar_default_chords

_REPO_ROOT = Path(__file__).resolve().parents[1]
_APPS_DIR = _REPO_ROOT / "system" / "apps"
_SUPERVISORD_CONF = _REPO_ROOT / "system" / "supervisord.conf"
_MNGR_ASSETS_DIR = _REPO_ROOT / "system" / "vendor" / "mngr-assets"
_FETCH_MNGR_ASSETS = _REPO_ROOT / "system" / "scripts" / "fetch_mngr_assets.sh"

_MANIFEST_FLAG = re.compile(r"--manifest\s+(\S+)")

# Where every app's console scripts are installed: the workspace venv, which
# ``uv sync --all-packages`` writes and every app's program runs its entry point from.
_VENV_BIN_PREFIX = ".venv/bin/"


# The apps the template ships: the root workspace members under system/apps, plus the
# manifest-only app the terminal runs. Only these are checked: a workspace built from the
# template may carry user-built apps, standalone projects the root members do not name,
# and this suite runs there too.
_MANIFEST_ONLY_BUILT_IN_APPS = ("terminal_pty",)
_BUILT_IN_APP_PACKAGES = tuple(
    sorted(
        {
            member.removeprefix("system/apps/")
            for member in user_packages.built_in_members(_REPO_ROOT)
            if member.startswith("system/apps/") and "*" not in member
        }
        | set(_MANIFEST_ONLY_BUILT_IN_APPS)
    )
)


def _built_in_manifest_paths() -> list[Path]:
    return [
        _APPS_DIR / package / MANIFEST_FILENAME for package in _BUILT_IN_APP_PACKAGES
    ]


def _every_manifest_path(repo_root: Path = _REPO_ROOT) -> list[Path]:
    """Every app.toml in the tree, user-built apps included; the suite runs inside workspaces."""
    return sorted((repo_root / "system" / "apps").glob(f"*/{MANIFEST_FILENAME}"))


def _installed_app_packages(repo_root: Path) -> frozenset[str]:
    """The directories under system/apps of the apps installed from someone else's
    repository: the ``package`` of every app record whose ``origin`` says so. A tree with
    no record directory has no installed app."""
    return frozenset(
        record.package
        for record in load_all_records(repo_root)
        if record.origin is AppOrigin.INSTALLED
    )


# Built-in apps the root project does not name, besides the manifest-only ones: Datalib is installed by its
# skill and runs its own server.
_UNNAMED_BUILT_IN_APPS = (*_MANIFEST_ONLY_BUILT_IN_APPS, "datalib")


_PROGRAM_APP_DIRECTORY_PATTERN = re.compile(r"system/apps/([A-Za-z0-9_.-]+)")


def _apps_without_a_record(repo_root: Path) -> list[str]:
    """The directories under system/apps of the apps the workspace built that have no record: each one no
    built-in app that holds a manifest or a Python project, which every app the workspace builds or installs
    has, or that a supervisord program runs from, as an app built before either did."""
    run_by_a_program = {
        match.group(1)
        for line in user_packages.program_commands(repo_root)
        for match in _PROGRAM_APP_DIRECTORY_PATTERN.finditer(line.command)
    }
    built_in = [
        *user_packages.built_in_members(repo_root),
        *user_packages.built_in_standalone_projects(repo_root),
        *(f"system/apps/{package}" for package in _UNNAMED_BUILT_IN_APPS),
    ]
    recorded = {record.package for record in load_all_records(repo_root)}
    apps_directory = repo_root / "system" / "apps"
    return [
        directory.name
        for directory in sorted(apps_directory.iterdir())
        if directory.is_dir()
        and (
            (directory / MANIFEST_FILENAME).is_file()
            or (directory / "pyproject.toml").is_file()
            or directory.name in run_by_a_program
        )
        and directory.name not in recorded
        and not any(
            fnmatch.fnmatchcase(f"system/apps/{directory.name}", member.rstrip("/"))
            for member in built_in
        )
    ]


def _manifest_read_mode(manifest_path: Path, repo_root: Path) -> ManifestReadMode:
    """Strict for an app this tree authors (a built-in, or one built here), whose manifest
    this suite is the check of; tolerant for an installed app, whose manifest may carry
    keys a newer template than this one declares."""
    if manifest_path.parent.name in _installed_app_packages(repo_root):
        return ManifestReadMode.TOLERANT
    return ManifestReadMode.STRICT


def _load_manifest(manifest_path: Path, repo_root: Path = _REPO_ROOT) -> AppManifest:
    """A manifest of the tree at ``repo_root``, validated against that root in the mode
    its app's origin calls for."""
    return load_manifest(
        manifest_path,
        repo_root=repo_root,
        mode=_manifest_read_mode(manifest_path, repo_root),
    )


def _check_app_loads(manifest_path: Path, repo_root: Path = _REPO_ROOT) -> None:
    """Raises when the manifest, or what the tree records about its app, does not load
    against ``repo_root``. An app with a record keeps its references in the record, which
    loading the manifest does not read."""
    manifest = _load_manifest(manifest_path, repo_root)
    resolve_loaded_manifest(repo_root, manifest_path, manifest)


def _manifests_sharing_a_name(repo_root: Path) -> list[str]:
    """One entry per app name that more than one manifest in the tree declares, with the
    path of each manifest declaring it."""
    paths_by_name: dict[str, list[str]] = {}
    for manifest_path in _every_manifest_path(repo_root):
        name = str(_load_manifest(manifest_path, repo_root).name)
        paths_by_name.setdefault(name, []).append(
            manifest_path.relative_to(repo_root).as_posix()
        )
    return sorted(
        f"{name}: {', '.join(paths)}"
        for name, paths in paths_by_name.items()
        if len(paths) > 1
    )


def _declared_wiring_programs(
    manifest_path: Path, repo_root: Path = _REPO_ROOT
) -> tuple[str, ...]:
    """The programs a manifest's ``[wiring]`` declares, as far as the tree reads them: none
    for an app with a record, whose background programs are its ``[[services]]`` and whose
    ``[wiring]``, when its publisher's manifest still carries one, is not read."""
    manifest = _load_manifest(manifest_path, repo_root)
    if find_app_record(repo_root, manifest_path, manifest) is not None:
        return ()
    return tuple(str(program) for program in manifest.wiring.programs)


def _program_commands() -> dict[str, str]:
    return supervisord_commands(_SUPERVISORD_CONF, ("program",))


def _program_or_listener_commands() -> dict[str, str]:
    """Every program and event listener the config declares: what a manifest's wiring may name."""
    return supervisord_commands(_SUPERVISORD_CONF, ("program", "eventlistener"))


def _manifest_path_constant(module_file: Path) -> str | None:
    """The ``MANIFEST_PATH = Path("...")`` an entry-point module declares, read from its source.

    Read rather than imported: an app's entry point pulls in its whole backend (the chat's loads
    mngr's configuration on import), which the root test environment does not set up.
    """
    for node in ast.walk(ast.parse(module_file.read_text())):
        if isinstance(node, ast.AnnAssign) and node.value is not None:
            target: ast.expr = node.target
            value: ast.expr = node.value
        elif isinstance(node, ast.Assign) and len(node.targets) == 1:
            target = node.targets[0]
            value = node.value
        else:
            continue
        if not (isinstance(target, ast.Name) and target.id == "MANIFEST_PATH"):
            continue
        for literal in ast.walk(value):
            if isinstance(literal, ast.Constant) and isinstance(literal.value, str):
                return literal.value
    return None


def _scripts_by_package() -> dict[Path, dict[str, str]]:
    """Every app package's ``[project.scripts]`` table, keyed by the package directory."""
    return {
        pyproject_path.parent: (
            tomllib.loads(pyproject_path.read_text())
            .get("project", {})
            .get("scripts", {})
        )
        for pyproject_path in sorted(_APPS_DIR.glob("*/pyproject.toml"))
    }


def _script_entry_points(script_name: str) -> list[tuple[Path, str]]:
    """Every app package declaring a console script, with the ``module:function`` it points at.

    One package may declare several (the terminal's declares ``terminal-app`` and
    ``terminal-pty`` both), and several packages may declare the same name, in which case the
    venv's bin directory holds only whichever installed last -- a declaration alone does not
    say a package runs anything.
    """
    return [
        (package, scripts[script_name])
        for package, scripts in _scripts_by_package().items()
        if script_name in scripts
    ]


def _entry_point_script(command: str) -> str | None:
    """The console script a program's command ends by running from the workspace venv, by name;
    ``None`` for a command that ends in anything else."""
    words = command.split()
    last = words[-1].strip('"') if words else ""
    return (
        last.removeprefix(_VENV_BIN_PREFIX)
        if last.startswith(_VENV_BIN_PREFIX)
        else None
    )


def _package_running_program(
    program: str, command_by_program: dict[str, str]
) -> Path | None:
    """The app package that runs a supervisord program: the sole declarer of the console script
    its command ends in, whose script is therefore the only one of that name in the venv.

    ``None``, so excusing nothing: a program with no block, one whose command runs something
    other than an app's entry point, and one whose script several packages declare -- which of
    those runs is not something this config decides. That last state is reported under its own
    name by ``test_no_two_app_packages_declare_the_same_console_script``, since the collision
    this silence leaves standing says nothing about the duplicated declaration behind it.
    """
    script = _entry_point_script(command_by_program.get(program, ""))
    if script is None:
        return None
    entry_points = _script_entry_points(script)
    if len(entry_points) != 1:
        return None
    return entry_points[0][0]


def _entry_point_manifest_paths(command: str) -> list[str]:
    """The manifest an app's own entry point registers with, when the program's command ends in one.

    A Python app runs its console script from the workspace venv and registers from inside it
    (the terminal's entry point calls ``app_manifest.registry.register_app`` with its manifest),
    so the manifest path is a constant the script's module exports as ``MANIFEST_PATH`` rather
    than a flag on the command line.
    """
    script = _entry_point_script(command)
    manifest_paths: list[str] = []
    for package_directory, entry_point in (
        _script_entry_points(script) if script else []
    ):
        module_name = entry_point.partition(":")[0]
        module_relative = Path(*module_name.split(".")).with_suffix(".py")
        for module_file in (
            package_directory / module_relative,
            package_directory / "src" / module_relative,
        ):
            if module_file.is_file():
                manifest_path = _manifest_path_constant(module_file)
                if manifest_path is not None:
                    manifest_paths.append(manifest_path)
                break
    return manifest_paths


@pytest.mark.parametrize(
    "manifest_path", _every_manifest_path(), ids=lambda path: path.parent.name
)
def test_every_manifest_validates_against_the_repo_root(manifest_path: Path) -> None:
    # Loading with the real root is what checks the [[references]] location rules and that
    # every referenced artifact still exists, so a deleted skill or doc fails here rather
    # than silently leaving a review pass pointed at nothing.
    _check_app_loads(manifest_path)


def test_no_two_manifests_declare_the_same_name() -> None:
    # Registration upserts an app's registry row by name alone, so the second of two apps
    # declaring one name would silently replace the first's row.
    shared = _manifests_sharing_a_name(_REPO_ROOT)

    assert shared == [], f"app names declared by more than one manifest: {shared}"


def _named_manifest(name: str) -> str:
    return f'name = "{name}"\ndisplay_name = "{name.title()}"\nicon = "icon.svg"\n'


def test_manifests_sharing_a_name_are_reported_with_the_name_and_each_path(
    tmp_path: Path,
) -> None:
    write_app_manifest(
        tmp_path, "notes", _named_manifest("notes"), is_icon_written=True
    )
    write_app_manifest(
        tmp_path, "journal", _named_manifest("notes"), is_icon_written=True
    )
    write_app_manifest(tmp_path, "news", _named_manifest("news"), is_icon_written=True)

    assert _manifests_sharing_a_name(tmp_path) == [
        "notes: system/apps/journal/app.toml, system/apps/notes/app.toml"
    ]


def _write_app_record(repo_root: Path, name: str, origin: AppOrigin) -> None:
    write_record(
        repo_root, AppRecord(name=name, package=name, port=8080, origin=origin)
    )


def test_only_an_installed_apps_manifest_may_carry_a_key_this_template_does_not_know(
    tmp_path: Path,
) -> None:
    manifest_paths = {
        name: write_app_manifest(
            tmp_path,
            name,
            f"{_named_manifest(name)}future_field = true\n",
            is_icon_written=True,
        )
        for name in ("notes", "journal", "news")
    }
    _write_app_record(tmp_path, "notes", AppOrigin.INSTALLED)
    _write_app_record(tmp_path, "journal", AppOrigin.LOCAL)

    assert _load_manifest(manifest_paths["notes"], tmp_path).name == "notes"
    # An app built here, and one with no record (a built-in), are checked strictly.
    for name in ("journal", "news"):
        with pytest.raises(ManifestLoadError, match="future_field"):
            _load_manifest(manifest_paths[name], tmp_path)


def test_a_record_reference_that_no_longer_exists_fails_the_check_of_its_app(
    tmp_path: Path,
) -> None:
    manifest_path = write_app_manifest(
        tmp_path, "notes", _named_manifest("notes"), is_icon_written=True
    )
    guide = tmp_path / "docs" / "notes-guide.md"
    guide.parent.mkdir()
    guide.write_text("# Notes\n")
    write_record(
        tmp_path,
        AppRecord(
            name="notes",
            package="notes",
            port=8080,
            origin=AppOrigin.LOCAL,
            references=(RecordReference(path="docs/notes-guide.md"),),
        ),
    )

    _check_app_loads(manifest_path, tmp_path)
    guide.unlink()
    with pytest.raises(RecordLoadError, match="docs/notes-guide.md"):
        _check_app_loads(manifest_path, tmp_path)


def test_every_app_the_workspace_built_has_a_record() -> None:
    # An app built before apps had records runs from a hand-written program file the
    # template no longer maintains; an update converts it before it lands.
    unrecorded = _apps_without_a_record(_REPO_ROOT)

    assert unrecorded == [], (
        "apps with no record under system/config/apps; write an app.toml for one that has "
        "none, then convert each with "
        f"`uv run --no-sync app-install migrate <package>`: {unrecorded}"
    )


def test_an_app_with_a_manifest_a_project_or_a_program_and_no_record_is_found(
    tmp_path: Path,
) -> None:
    (tmp_path / "pyproject.toml").write_text(
        '[tool.uv.workspace]\nmembers = ["system/apps/chat"]\n'
    )
    for name in ("chat", "notes", "journal"):
        write_app_manifest(tmp_path, name, _named_manifest(name), is_icon_written=True)
    _write_app_record(tmp_path, "notes", AppOrigin.LOCAL)
    ledger = tmp_path / "system" / "apps" / "ledger"
    ledger.mkdir()
    (ledger / "pyproject.toml").write_text('[project]\nname = "ledger"\n')
    board = tmp_path / "system" / "apps" / "board"
    board.mkdir()
    (board / "server.js").write_text("")
    dropins = tmp_path / "system" / "supervisord.conf.d"
    dropins.mkdir(parents=True)
    (dropins / "board.conf").write_text(
        '[program:board]\ncommand=bash -c "cd system/apps/board && exec node server.js"\n'
    )
    leftover = tmp_path / "system" / "apps" / "browser" / "src"
    leftover.mkdir(parents=True)

    assert _apps_without_a_record(tmp_path) == ["board", "journal", "ledger"]


def test_a_tree_with_no_app_records_has_no_installed_app(tmp_path: Path) -> None:
    manifest_path = write_app_manifest(
        tmp_path,
        "notes",
        f"{_named_manifest('notes')}future_field = true\n",
        is_icon_written=True,
    )

    assert _installed_app_packages(tmp_path) == frozenset()
    with pytest.raises(ManifestLoadError, match="future_field"):
        _load_manifest(manifest_path, tmp_path)


@pytest.mark.parametrize(
    "convention_path",
    sorted(set(APP_CONVENTIONS + SKILL_CONVENTIONS + SERVICE_CONVENTIONS)),
    ids=str,
)
def test_every_convention_doc_the_scope_file_names_exists(convention_path: str) -> None:
    # The scope file points every review pass at these; a renamed doc would otherwise
    # send them to nothing without a test noticing. A doc that links into mngr assets this
    # checkout never fetched (an npm build or test, or the apply, fetches them) is checked
    # against what the fetch brings instead.
    path = _REPO_ROOT / convention_path
    if path.is_symlink() and not path.exists():
        target = Path(os.path.normpath(path.parent / os.readlink(path)))
        if target.is_relative_to(_MNGR_ASSETS_DIR):
            asset = target.relative_to(_MNGR_ASSETS_DIR).as_posix()
            fetched = _fetched_mngr_asset_paths()
            assert any(
                asset == fetched_path or asset.startswith(f"{fetched_path}/")
                for fetched_path in fetched
            ), (
                f"{convention_path} links to {asset} in the mngr assets, which "
                f"{_FETCH_MNGR_ASSETS.relative_to(_REPO_ROOT)} does not fetch"
            )
            return
    assert path.is_file(), convention_path


def _fetched_mngr_asset_paths() -> tuple[str, ...]:
    """The mngr-relative paths ``fetch_mngr_assets.sh`` fetches into the assets dir."""
    match = re.search(
        r"^ASSET_PATHS=\(\n(.*?)^\)",
        _FETCH_MNGR_ASSETS.read_text(),
        re.MULTILINE | re.DOTALL,
    )
    assert match is not None, f"{_FETCH_MNGR_ASSETS} names no ASSET_PATHS"
    return tuple(line.strip() for line in match.group(1).splitlines() if line.strip())


@pytest.mark.parametrize(
    "manifest_path", _built_in_manifest_paths(), ids=lambda path: path.parent.name
)
def test_built_in_app_footprint_carries_the_drop_ins_that_run_it(
    manifest_path: Path,
) -> None:
    # The footprint's wiring is read off the real tree here, where every program block
    # is a drop-in: a finder that reads the daemon's config alone finds nothing for any
    # app, and the library's own tests write their own layout, so none of them sees that.
    manifest = _load_manifest(manifest_path)
    scope = compute_app_scope(_REPO_ROOT, manifest_path, manifest)
    sections_by_path = {entry.path: list(entry.sections) for entry in scope.wiring}

    for program in (manifest.program, *manifest.wiring.programs):
        dropin = f"system/supervisord.conf.d/{program}.conf"
        # A wiring program may be an event listener (the Screen's watcher), declared in its own section kind.
        assert sections_by_path.get(dropin) in (
            [f"program:{program}"],
            [f"eventlistener:{program}"],
        ), (
            f"{manifest_path} runs program {program!r}, whose drop-in the footprint does not "
            f"carry as wiring: {sections_by_path}"
        )


def test_every_declared_wiring_program_has_a_supervisord_block() -> None:
    command_by_program = _program_or_listener_commands()
    for manifest_path in _every_manifest_path():
        for program in _declared_wiring_programs(manifest_path):
            assert program in command_by_program, (
                f"{manifest_path} declares wiring program {program!r}, which neither "
                "system/supervisord.conf nor a drop-in beside it defines"
            )


def test_the_wiring_of_an_installed_app_is_not_held_to_this_tree(
    tmp_path: Path,
) -> None:
    wired = '[wiring]\nprograms = ["indexer-of-its-publisher"]\n'
    manifest_paths = {
        name: write_app_manifest(
            tmp_path, name, f"{_named_manifest(name)}{wired}", is_icon_written=True
        )
        for name in ("notes", "news")
    }
    _write_app_record(tmp_path, "notes", AppOrigin.INSTALLED)

    assert _declared_wiring_programs(manifest_paths["notes"], tmp_path) == ()
    assert _declared_wiring_programs(manifest_paths["news"], tmp_path) == (
        "indexer-of-its-publisher",
    )


def test_every_derived_file_is_what_app_install_generates() -> None:
    # The program files and skill links of the apps built or installed here are generated from
    # each app's manifest and record; one edited by hand, or left behind by a manifest that
    # changed, is put right with `uv run --no-sync app-install regenerate`.
    problems = app_install_check(_REPO_ROOT)

    assert problems == (), (
        "run `uv run --no-sync app-install regenerate` (to change what is generated, change "
        f"the app's manifest): {list(problems)}"
    )


def test_the_first_label_of_every_standalone_program_is_a_reserved_app_name() -> None:
    # An app named after a standalone program's first label would claim that program as
    # its <name>-<role> sidecar when its footprint is computed, so the label is reserved.
    manifests = [_load_manifest(path) for path in _every_manifest_path()]
    # A program an app's manifest declares as its wiring (the Screen's stack members) or as one of
    # its services (run as <name>-<role>) is that app's, not standalone.
    app_programs = (
        {manifest.program for manifest in manifests}
        | {program for manifest in manifests for program in manifest.wiring.programs}
        | {
            f"{manifest.name}-{service.role}"
            for manifest in manifests
            for service in manifest.services
        }
    )
    standalone_labels = {
        program.partition("-")[0]
        for program in _program_commands()
        if "-" in program and program not in app_programs
    }
    unreserved = sorted(standalone_labels - RESERVED_APP_NAMES)

    assert unreserved == [], (
        f"add these to RESERVED_APP_NAMES (and forward_port.py's RESERVED_NAMES): {unreserved}"
    )


def test_no_app_claims_another_apps_program_as_a_sidecar() -> None:
    # The sidecar rule is a prefix match on the app NAME (``scope.py``'s
    # ``sidecar_prefix``), so an app named ``pr`` claims ``program:pr-review`` as its
    # own. Reserving the first label of every standalone program (the test above)
    # does not cover this: both sides here carry a manifest, so neither is standalone,
    # and the collision is between two ordinary apps. Checked over every manifest in
    # the tree, user-built apps included, since that is where two such names would meet.
    # An app matching itself is no collision: a manifest may set ``program`` to its own
    # ``<name>-<role>`` form, and that program IS its sidecar. Neither is a program the
    # claiming app's own package runs: ``terminal_pty`` is only the manifest of an origin
    # the ``terminal`` package registers and runs (its ``terminal-pty`` console script), so
    # ``program:terminal-pty`` is the terminal's sidecar in fact as well as by name.
    command_by_program = _program_commands()
    manifest_by_package = {
        path.parent: _load_manifest(path) for path in _every_manifest_path()
    }
    collisions = sorted(
        f"{owner.name} would claim {claimed.program!r} (app {claimed.name})"
        for owner_package, owner in manifest_by_package.items()
        for claimed in manifest_by_package.values()
        if owner is not claimed
        and claimed.program.startswith(f"{owner.name}-")
        and owner_package
        != _package_running_program(claimed.program, command_by_program)
    )

    assert collisions == [], (
        f"apps whose names collide with another app's program: {collisions}"
    )


def test_no_two_app_packages_declare_the_same_console_script() -> None:
    # Every built-in app package installs into the one workspace venv, so two declaring one
    # script name leave one file in its bin directory for whichever installed last. It is also
    # what lets a supervisord command ending in a script name be traced back to the package
    # that runs it, which the sidecar guard above rests on. Checked over every app package,
    # user-built apps included: one declaring a built-in's script name would leave that
    # built-in's program with two packages to trace back to.
    packages_by_script: dict[str, list[str]] = {}
    for package, scripts in _scripts_by_package().items():
        for script_name in scripts:
            packages_by_script.setdefault(script_name, []).append(package.name)
    shared = sorted(
        f"{script_name}: {', '.join(sorted(packages))}"
        for script_name, packages in packages_by_script.items()
        if len(packages) > 1
    )

    assert shared == [], (
        f"console scripts declared by more than one app package: {shared}"
    )


def test_every_built_in_python_app_is_a_root_dependency() -> None:
    # A `uv sync` without --all-packages prunes every workspace member the root project does not
    # depend on, deleting the console scripts the apps' programs exec from .venv/bin.
    root = tomllib.loads((_REPO_ROOT / "pyproject.toml").read_text())
    dependencies = {
        re.split(r"[\s\[<>=!~;]", entry, maxsplit=1)[0]
        for entry in root["project"]["dependencies"]
    }
    missing = sorted(
        project_name
        for package in _BUILT_IN_APP_PACKAGES
        if (pyproject := _APPS_DIR / package / "pyproject.toml").is_file()
        and (project_name := tomllib.loads(pyproject.read_text())["project"]["name"])
        not in dependencies
    )

    assert missing == [], (
        f"built-in apps the root pyproject.toml does not depend on: {missing}"
    )


def test_every_built_in_app_directory_ships_a_manifest() -> None:
    # Every built-in app describes itself, whatever runs it.
    missing = [
        str(path.relative_to(_REPO_ROOT))
        for path in _built_in_manifest_paths()
        if not path.is_file()
    ]
    assert missing == [], f"built-in apps without an {MANIFEST_FILENAME}: {missing}"


@pytest.mark.parametrize(
    "manifest_path", _built_in_manifest_paths(), ids=lambda path: path.parent.name
)
def test_built_in_manifest_validates_and_matches_its_program(
    manifest_path: Path,
) -> None:
    manifest = _load_manifest(manifest_path)
    command_by_program = _program_commands()

    assert manifest.program in command_by_program, (
        f"{manifest_path} names program {manifest.program!r}, which supervisord.conf does not define"
    )
    # The registration is either a --manifest flag in the program's own command, in
    # a launcher script the command runs, or the MANIFEST_PATH constant of the app
    # entry point the command ends in.
    command = command_by_program[manifest.program]
    registration_sources = [command]
    for token in command.split():
        candidate = _REPO_ROOT / token
        if token.endswith(".sh") and candidate.is_file():
            registration_sources.append(candidate.read_text())
    manifest_flags = [
        match.group(1).strip('"')
        for source in registration_sources
        for match in _MANIFEST_FLAG.finditer(source)
    ] + _entry_point_manifest_paths(command)
    expected_relative = str(manifest_path.relative_to(_REPO_ROOT))
    # A launcher script may pass the manifest as "$REPO_ROOT/<relative path>", so an
    # absolute-looking flag counts when it ends with the repo-relative path.
    assert any(
        flag == expected_relative or flag.endswith(f"/{expected_relative}")
        for flag in manifest_flags
    ), (
        f"program {manifest.program!r} does not register with --manifest {expected_relative}: {manifest_flags}"
    )


@pytest.mark.parametrize(
    "manifest_path", _built_in_manifest_paths(), ids=lambda path: path.parent.name
)
def test_built_in_app_runs_its_entry_point_from_the_workspace_venv(
    manifest_path: Path,
) -> None:
    # The venv is an app's only install, and the update's pre-flight boots
    # ``.venv/bin/<script>``; a bare entry point is resolved through PATH, which can reach
    # some other install.
    manifest = _load_manifest(manifest_path)
    command = _program_commands()[manifest.program]
    script = _entry_point_script(command)

    assert script is not None, (
        f"program {manifest.program!r} does not exec from {_VENV_BIN_PREFIX}: {command}"
    )
    assert _script_entry_points(script), (
        f"no app package declares the console script {script!r}"
    )


@pytest.mark.parametrize(
    "manifest_path", _built_in_manifest_paths(), ids=lambda path: path.parent.name
)
def test_built_in_manifest_priority_is_a_band(manifest_path: Path) -> None:
    manifest = _load_manifest(manifest_path)

    assert manifest.priority in bands.SERVICE_BANDS, (
        f"{manifest_path} declares priority {manifest.priority!r}, which is not a SERVICE_BANDS key"
    )
    # A built-in never sits in the user band: that would shed it before every
    # user-created app.
    assert manifest.priority != "user"


@pytest.mark.parametrize(
    "manifest_path", _built_in_manifest_paths(), ids=lambda path: path.parent.name
)
def test_built_in_manifest_keybindings_spell_their_default_chords_in_the_grammar(
    manifest_path: Path,
) -> None:
    # The shell's Keyboard shortcuts dialog skips a registry row whose default chords are
    # off the grammar, and the app's own resolved-chords route refuses to load them.
    manifest = _load_manifest(manifest_path)

    assert find_off_grammar_default_chords(manifest.keybindings) == []


@pytest.mark.parametrize(
    "manifest_path",
    [
        path
        for path in _built_in_manifest_paths()
        if "preview" in tomllib.loads(path.read_text())
    ],
    ids=lambda path: path.parent.name,
)
def test_every_built_in_preview_boots_its_programs_entry_point(
    manifest_path: Path,
) -> None:
    # preview_app.py execs the preview command, or the program's name when the table names
    # none, with the venv's bin first on PATH; whatever the venv holds under that name is
    # what boots. Anything but the script the app's own program runs previews some other
    # package, or nothing.
    manifest = _load_manifest(manifest_path)
    launched = (
        manifest.preview.command[0]
        if manifest.preview.command
        else str(manifest.program)
    )
    program_script = _entry_point_script(_program_commands()[manifest.program])

    assert launched == program_script, (
        f"{manifest.name}'s preview runs {launched!r}, but its program runs {program_script!r}"
    )


def test_built_in_manifests_agree_with_the_contract_table() -> None:
    by_name = {
        str(manifest.name): manifest
        for manifest in map(_load_manifest, _built_in_manifest_paths())
    }

    assert by_name["system_interface"].internal is True
    assert by_name["system_interface"].critical is True
    # The terminal's pty origin (desktop-interface contracts.md section 2): ttyd, framed by the
    # terminal's wrapper page, never offered on its own.
    assert by_name["terminal-pty"].internal is True
    assert by_name["terminal-pty"].critical is True
    assert by_name["terminal-pty"].program == "terminal-pty"
    assert by_name["terminal-pty"].priority == "terminal"
    assert by_name["terminal-pty"].launch_paths == ()
    assert by_name["terminal-pty"].default_shortcuts == ()
    assert by_name["chat"].internal is False
    assert by_name["chat"].critical is True
    assert by_name["chat"].program == "chat"
    assert by_name["chat"].priority == "chat"
    assert by_name["terminal"].critical is True
    assert by_name["files"].critical is False
    assert by_name["screen"].critical is False
    # The Screen (docs/system/specs/screen/spec.md D2 and section 18): one page at its root, the browser a launch
    # path of it, the stack's programs and the watcher its wiring, never stopped for emptiness, band ``screen``.
    assert by_name["screen"].program == "screen"
    assert by_name["screen"].priority == "screen"
    assert by_name["screen"].system is True
    # Each of its launch paths is a desktop shortcut, as each is a launcher row.
    assert [
        (shortcut.launch, shortcut.mode)
        for shortcut in by_name["screen"].default_shortcuts
    ] == [
        ("screen", "focus"),
        ("browser", "focus"),
    ]
    assert [
        (entry.id, entry.path, entry.method.value)
        for entry in by_name["screen"].launch_paths
    ] == [
        ("screen", "/", "GET"),
        ("browser", "/launch/browser", "POST"),
    ]
    assert [param.name for param in by_name["screen"].launch_paths[1].params] == ["url"]
    assert by_name["screen"].wiring.programs == (
        "screen-xorg",
        "screen-session",
        "screen-pulse",
        "screen-neko",
        "screen-watch",
    )
    assert [
        (handler.type, handler.path) for handler in by_name["screen"].message_handlers
    ] == [("open:url", "/api/open-url")]
    # The actions the Keyboard shortcuts dialog lists (the user-profile-state spec in the mngr
    # repository, section 10): the terminal declares none, since xterm owns its page's keystrokes.
    assert {
        name: [str(action.id) for action in manifest.keybindings]
        for name, manifest in by_name.items()
        if manifest.keybindings
    } == {
        "system_interface": ["launcher-secondary-send"],
        "chat": ["send-message"],
        "files": [
            "select-all",
            "go-up",
            "back",
            "forward",
            "new-folder",
            "open",
            "rename",
            "delete",
            "clear-selection",
            "save-file",
        ],
    }
    # The stop-when-no-windows spec, section 4.2: Files, Getting Started, the Onboarding checklist, Routines,
    # Memory, System Monitor, and the Style Guide stop once no window shows them; the Screen never stops for
    # emptiness (the Screen spec, D3);
    # and the critical ones (which the manifest refuses the field on) never stop.
    assert {
        name: manifest.stop_when_no_windows for name, manifest in by_name.items()
    } == {
        "system_interface": False,
        "chat": False,
        "terminal": False,
        "terminal-pty": False,
        "files": True,
        "screen": False,
        "getting-started": True,
        "onboarding-checklist": True,
        "routines": True,
        "memory": True,
        "system-monitor": True,
        "style-guide": True,
    }
    # The composer's dictation (the workspace-voice-input spec in the mngr repository) is the one built-in that
    # listens, so the chat's frames alone are handed the microphone.
    assert {name for name, manifest in by_name.items() if manifest.uses_microphone} == {
        "chat"
    }
    # The onboarding checklist is the one built-in drawn as a small panel.
    assert {
        name: manifest.window
        for name, manifest in by_name.items()
        if manifest.window != WindowSettings()
    } == {
        "onboarding-checklist": WindowSettings(
            title_bar=TitleBarStyle.COMPACT,
            can_maximize=False,
            fits_content_height=True,
            opens_at=WindowOpensAt.BOTTOM_LEFT,
            open_width=260,
            open_height=220,
        )
    }
    # Where the minds Share tab lists each built-in: never for an internal one, under its System group for the
    # interfaces the workspace is built out of, and up front for the rest.
    assert {
        name: "internal"
        if manifest.internal
        else "system"
        if manifest.system
        else "app"
        for name, manifest in by_name.items()
    } == {
        "system_interface": "internal",
        "chat": "system",
        "terminal": "system",
        "terminal-pty": "internal",
        "files": "system",
        "screen": "system",
        "getting-started": "system",
        "onboarding-checklist": "system",
        "routines": "system",
        "memory": "system",
        "system-monitor": "system",
        "style-guide": "system",
    }
    # Getting Started (launcher-and-getting-started plan section 3.6): one window is what it is for, so its shortcut
    # focuses it like the Screen's; it declares no launch path, so the desktop synthesizes ``open`` at its root.
    assert by_name["getting-started"].critical is False
    assert by_name["getting-started"].program == "getting-started"
    assert by_name["getting-started"].priority == "getting-started"
    assert by_name["getting-started"].launch_paths == ()
    assert [
        (shortcut.launch, shortcut.mode)
        for shortcut in by_name["getting-started"].default_shortcuts
    ] == [("open", "focus")]
    assert by_name["getting-started"].pin is None
    # Its preview (update-app's preview_app.py) boots unregistered, so it does not re-point the live row.
    assert by_name["getting-started"].preview.command[:2] == (
        "getting-started",
        "--no-register",
    )
    # The Onboarding checklist: one window, its shortcut seeded and its launcher row listed right after the chat's
    # (the order below); the desktop's tour opens it by the one message type it registers.
    assert by_name["onboarding-checklist"].critical is False
    assert by_name["onboarding-checklist"].program == "onboarding-checklist"
    assert by_name["onboarding-checklist"].priority == "onboarding-checklist"
    assert by_name["onboarding-checklist"].launch_paths == ()
    assert [
        (shortcut.launch, shortcut.mode)
        for shortcut in by_name["onboarding-checklist"].default_shortcuts
    ] == [("open", "focus")]
    assert [
        (handler.type, handler.show, handler.reload_when_raised)
        for handler in by_name["onboarding-checklist"].message_handlers
    ] == [("onboarding:show-checklist", "/", True)]
    # Every built-in leaves its shortcuts to be seeded.
    assert [
        name for name, manifest in by_name.items() if not manifest.seeds_shortcuts
    ] == []
    # System Monitor: one polling page (its views are paths of it, reached inside the app), focused like Getting
    # Started, with its own band so it is shed after every user service.
    assert by_name["system-monitor"].critical is False
    assert by_name["system-monitor"].program == "system-monitor"
    assert by_name["system-monitor"].priority == "system-monitor"
    assert by_name["system-monitor"].launch_paths == ()
    assert [
        (shortcut.launch, shortcut.mode)
        for shortcut in by_name["system-monitor"].default_shortcuts
    ] == [("open", "focus")]
    # Routines: one window over the schedule, focused like System Monitor; the runner's notifications land on a
    # routine's page through the one message type it registers, with the library's routine_id field as the path.
    assert by_name["routines"].critical is False
    assert by_name["routines"].program == "routines"
    assert by_name["routines"].priority == "routines"
    assert by_name["routines"].launch_paths == ()
    assert [
        (shortcut.launch, shortcut.mode)
        for shortcut in by_name["routines"].default_shortcuts
    ] == [("open", "focus")]
    assert [
        (handler.type, handler.show) for handler in by_name["routines"].message_handlers
    ] == [("minds:show-routine", "/{routine_id}")]
    assert by_name["routines"].preview.env["ROUTINES_APP_PREVIEW"] == "1"
    # Memory: one window over the agents' memories, focused like Routines; the chat's memory cards link a note's
    # page by its address, so it registers no message type. Its preview runs read-only over the live memories.
    assert by_name["memory"].critical is False
    assert by_name["memory"].program == "memory"
    assert by_name["memory"].priority == "memory"
    assert by_name["memory"].launch_paths == ()
    assert [
        (shortcut.launch, shortcut.mode)
        for shortcut in by_name["memory"].default_shortcuts
    ] == [("open", "focus")]
    assert by_name["memory"].message_handlers == ()
    assert by_name["memory"].preview.env["MEMORY_APP_PREVIEW"] == "1"
    assert by_name["memory"].preview.copies == {}
    # One order for the built-ins: the desktop seeds its shortcuts in it and the launcher lists its apps in it.
    assert sorted(
        (manifest.launcher_rank, manifest.name)
        for manifest in by_name.values()
        if manifest.launcher_rank is not None
    ) == [
        (10, "chat"),
        (12, "onboarding-checklist"),
        (15, "getting-started"),
        (20, "files"),
        (30, "screen"),
        (40, "terminal"),
        (45, "routines"),
        (47, "memory"),
        (50, "system-monitor"),
    ]
    # The seeded shortcut modes of the Screen spec D2 and window-bound-resources.md section 3.1.
    for name, mode in (
        ("chat", "focus"),
        ("terminal", "new"),
        ("files", "new"),
        ("screen", "focus"),
    ):
        assert {shortcut.mode for shortcut in by_name[name].default_shortcuts} == {
            mode
        }, name
    # The desktop interface's launch paths (desktop-interface contracts.md section 2; the POST ones are the
    # post-launch-paths plan's section 7 and 8).
    assert by_name["system_interface"].launch_paths == ()
    assert [
        (entry.id, entry.path, entry.method.value)
        for entry in by_name["chat"].launch_paths
    ] == [
        ("root", "/", "GET"),
        ("main", "/api/chats/intake", "POST"),
        ("new", "/api/chats/intake", "POST"),
        ("send", "/api/chats/intake", "POST"),
        ("draft", "/api/chats/intake", "POST"),
        ("lounge", "/api/chats/intake", "POST"),
        ("app-chat", "/api/chats/intake", "POST"),
    ]
    assert [shortcut.launch for shortcut in by_name["chat"].default_shortcuts] == [
        "root"
    ]
    for name, launch_path, method in (
        ("terminal", "/new", "POST"),
        ("files", "/home/user/workspace/", "GET"),
    ):
        assert [
            (entry.id, entry.path, entry.method.value)
            for entry in by_name[name].launch_paths
        ] == [("new", launch_path, method)], name
        assert [shortcut.launch for shortcut in by_name[name].default_shortcuts] == [
            "new"
        ], name
    assert [param.name for param in by_name["chat"].launch_paths[0].params] == []
    assert [param.name for param in by_name["chat"].launch_paths[1].params] == [
        "message"
    ]
    assert [param.name for param in by_name["chat"].launch_paths[2].params] == [
        "account_id",
        "message",
    ]
    assert [param.name for param in by_name["chat"].launch_paths[3].params] == [
        "message"
    ]
    assert [param.name for param in by_name["chat"].launch_paths[4].params] == [
        "message"
    ]
    assert [param.name for param in by_name["chat"].launch_paths[5].params] == [
        "message"
    ]
    assert [param.name for param in by_name["chat"].launch_paths[6].params] == [
        "app",
        "app_display_name",
        "message",
    ]
    # The intake's presets (post-launch-paths plan section 3.5): how each launch path chooses the receiving chat.
    assert by_name["chat"].launch_paths[0].presets == {}
    assert by_name["chat"].launch_paths[1].presets == {"target": "main_chat"}
    assert by_name["chat"].launch_paths[2].presets == {"target": "new_chat"}
    assert by_name["chat"].launch_paths[3].presets == {"target": "chat_selector"}
    assert by_name["chat"].launch_paths[4].presets == {
        "target": "current_chat",
        "is_draft": "true",
    }
    # The tray's mention of a person (the multiplayer spec, section 7.5): drafted into the Lounge.
    assert by_name["chat"].launch_paths[5].presets == {
        "target": "lounge",
        "is_draft": "true",
    }
    # A window's "Chat about this app" (the multiplayer spec, section 9.2): the chat about the named app, which a
    # page's ask (``shell:ask-agent``) sends its text to through the path's text param.
    assert by_name["chat"].launch_paths[6].presets == {"target": "app_chat"}
    app_params = by_name["chat"].launch_paths[6].app_params
    assert app_params is not None
    assert (app_params.name, app_params.display_name) == ("app", "app_display_name")
    # The launcher's free-text rows (launcher-and-getting-started plan section 3.1): the chat's ``main`` (the
    # launcher's Enter) sends the typed text to the main chat, its ``new`` takes it as a new chat's first message,
    # its ``send`` as a message to an existing chat, and its ``draft`` as text for a composer; the ``lounge`` path
    # declares the mention param alone (the multiplayer spec, section 7.5), the ``app-chat`` path the app params
    # (section 9.2) with the text param an ask fills, and nothing else declares a text, draft, mention, or app param.
    assert by_name["chat"].launch_paths[0].text_param is None
    assert by_name["chat"].launch_paths[1].text_param == "message"
    assert by_name["chat"].launch_paths[2].text_param == "message"
    assert by_name["chat"].launch_paths[3].text_param == "message"
    assert by_name["chat"].launch_paths[4].text_param is None
    assert by_name["chat"].launch_paths[4].draft_param == "message"
    assert by_name["chat"].launch_paths[5].text_param is None
    assert by_name["chat"].launch_paths[5].draft_param is None
    assert by_name["chat"].launch_paths[5].mention_param == "message"
    assert [entry.mention_param for entry in by_name["chat"].launch_paths[:5]] == [
        None
    ] * 5
    assert by_name["chat"].launch_paths[6].mention_param is None
    assert [entry.text_param for entry in by_name["chat"].launch_paths[5:]] == [
        None,
        "message",
    ]
    assert [entry.draft_param for entry in by_name["chat"].launch_paths[5:]] == [
        None,
        None,
    ]
    assert [entry.app_params for entry in by_name["chat"].launch_paths[:6]] == [
        None
    ] * 6
    for name in ("terminal", "files"):
        assert by_name[name].launch_paths[0].text_param is None, name
        assert by_name[name].launch_paths[0].draft_param is None, name
        assert by_name[name].launch_paths[0].mention_param is None, name
        assert by_name[name].launch_paths[0].app_params is None, name
        assert by_name[name].launch_paths[0].presets == {}, name
    assert [param.name for param in by_name["terminal"].launch_paths[0].params] == [
        "workdir"
    ]
    assert [param.name for param in by_name["files"].launch_paths[0].params] == ["path"]


def test_every_package_the_template_ships_is_a_root_member() -> None:
    # A package under system/ that is neither a root member nor standalone would run as a
    # user package without being one: a package the template ships is listed, and a user
    # package carries its own lock.
    unlisted = [
        relative
        for relative in user_packages.user_packages(_REPO_ROOT)
        if not (_REPO_ROOT / relative / "uv.lock").is_file()
    ]
    assert unlisted == [], (
        f"{unlisted} sit under system/ with no uv.lock of their own and are not root "
        "workspace members. A package the template ships belongs in the root "
        "pyproject.toml's [tool.uv.workspace] members (or its exclude, for a built-in "
        "package that is its own project no workspace syncs); a user package is instead "
        f"converted to a standalone project ({user_packages.MIGRATION_REFERENCE})."
    )
