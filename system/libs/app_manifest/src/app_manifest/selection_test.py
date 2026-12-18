import json
from pathlib import Path

import pytest

from app_manifest.errors import SuiteSelectionError
from app_manifest.primitives import RepoRelativePath
from app_manifest.registry import SHELL_PAGE_KIT_PATHS
from app_manifest.selection import ALWAYS_RUN_GUARDS
from app_manifest.selection import ChangedPathClass
from app_manifest.selection import CreationReach
from app_manifest.selection import SuiteSelection
from app_manifest.selection import load_repo_layout
from app_manifest.selection import read_projectless_user_apps
from app_manifest.selection import render_command_line
from app_manifest.selection import render_selection
from app_manifest.selection import select_tests
from app_manifest.testing import build_selection_workspace
from app_manifest.testing import commit_everything
from app_manifest.testing import declare_root_dependency
from app_manifest.testing import declare_shell_build
from app_manifest.testing import remove_shell_modules
from app_manifest.testing import selection_lock
from app_manifest.testing import write_app_manifest
from app_manifest.testing import write_app_record
from app_manifest.testing import write_app_skill
from app_manifest.testing import write_repo_file
from app_manifest.testing import write_supervisord_dropin

_ALWAYS_RUN = " ".join(("uv", "run", "--no-sync", "pytest", *sorted({*ALWAYS_RUN_GUARDS, "system/test_layout.py"})))
_FULL_ROOT = "uv run --no-sync pytest"
_BAND_CHECK = "uv run --no-sync pytest system/services/oom_priority/bin/oom_tag_service_test.py"
_CHAT_WHOLE_WITHOUT_BROWSER = (
    "(cd system/apps/chat && uv run --no-sync pytest --deselect imbue/chat/test_ratchets.py::test_no_type_errors)"
)
_CHAT_WHOLE_WITH_BROWSER = "(cd system/apps/chat && uv run --no-sync pytest -m '' --deselect imbue/chat/test_ratchets.py::test_no_type_errors)"
_CHAT_TYPE_CHECK = "(cd system/apps/chat && uv run --no-sync ty check)"
_CHAT_BROWSER_AND_FRONTEND = "(cd system/apps/chat && uv run --no-sync pytest --no-cov -m 'browser or frontend')"
_FRONTEND_BUILD = ["uv run --no-sync app-manifest ensure-frontends"]


def _select(repo_root: Path, paths: list[str], lockfile_texts: tuple[str, str] | None = None) -> SuiteSelection:
    return select_tests(load_repo_layout(repo_root), paths, lockfile_texts, None)


def _command_lines(selection: SuiteSelection) -> list[str]:
    return [render_command_line(command) for command in selection.commands]


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    build_selection_workspace(tmp_path)
    return tmp_path


def test_the_real_repository_selects_without_a_missing_guard() -> None:
    # The guard lists name real files by hand, and a rename elsewhere in the repository makes
    # every selection fail, which no synthetic workspace can show.
    repo_root = Path(__file__).resolve().parents[5]

    selection = _select(
        repo_root,
        ["system/libs/workspace_ui/src/base.css", "system/supervisord.conf.d/chat.conf"],
    )

    assert set(ALWAYS_RUN_GUARDS) <= {arg for command in selection.commands for arg in command.argv}


def test_a_shared_library_change_runs_its_suite_and_every_transitive_consumer(
    workspace: Path,
) -> None:
    selection = _select(workspace, ["system/libs/corelib/src/corelib/core.py"])

    assert _command_lines(selection) == [
        _ALWAYS_RUN,
        # notes reaches corelib only through midlib.
        "uv run --no-sync pytest system/apps/notes",
        "uv run --no-sync pytest system/libs/corelib",
        "uv run --no-sync pytest system/libs/midlib",
        # Reached through a library, the chat app runs without its browser tests.
        _CHAT_WHOLE_WITHOUT_BROWSER,
        _CHAT_TYPE_CHECK,
    ]
    assert not selection.is_full_root


def test_a_shared_library_test_change_runs_only_the_librarys_own_suite(workspace: Path) -> None:
    selection = _select(workspace, ["system/libs/corelib/src/corelib/core_test.py"])

    assert _command_lines(selection) == [_ALWAYS_RUN, "uv run --no-sync pytest system/libs/corelib"]


@pytest.mark.parametrize(
    "path",
    [
        "system/libs/midlib/src/midlib/core.py",
        # Reaches the root project through midlib, which depends on it.
        "system/libs/corelib/src/corelib/core.py",
    ],
)
def test_a_package_the_root_project_depends_on_runs_the_full_root_suite(workspace: Path, path: str) -> None:
    declare_root_dependency(workspace, "midlib")

    selection = _select(workspace, [path])

    assert selection.is_full_root
    assert _FULL_ROOT in _command_lines(selection)
    assert f"{path} (full root suite)" in render_selection(selection)
    # A test file is run by nothing that depends on its package.
    test_only = _select(workspace, ["system/libs/midlib/src/midlib/core_test.py"])
    assert _command_lines(test_only) == [_ALWAYS_RUN, "uv run --no-sync pytest system/libs/midlib"]


def test_a_consumer_change_does_not_run_what_it_consumes(workspace: Path) -> None:
    selection = _select(workspace, ["system/apps/notes/src/notes/core.py"])

    assert _command_lines(selection) == [_ALWAYS_RUN, "uv run --no-sync pytest system/apps/notes"]


@pytest.mark.parametrize(
    ("path", "expected_runs"),
    [
        ("system/apps/notes/src/notes/core.py", [_ALWAYS_RUN, "uv run --no-sync pytest system/apps/notes"]),
        # Reaches notes through midlib.
        (
            "system/libs/midlib/src/midlib/core.py",
            [_ALWAYS_RUN, "uv run --no-sync pytest system/apps/notes", "uv run --no-sync pytest system/libs/midlib"],
        ),
    ],
)
@pytest.mark.parametrize("is_declared", [True, False])
def test_without_the_shells_build_only_a_run_of_a_package_declaring_it_builds_the_frontends_first(
    workspace: Path, path: str, expected_runs: list[str], is_declared: bool
) -> None:
    if is_declared:
        declare_shell_build(workspace, "system/apps/notes")
    remove_shell_modules(workspace)

    selection = _select(workspace, [path])

    build = _FRONTEND_BUILD if is_declared else []
    assert _command_lines(selection) == [*build, *expected_runs]


def test_without_the_shells_build_the_full_root_suite_builds_the_frontends_first(workspace: Path) -> None:
    remove_shell_modules(workspace)

    selection = _select(workspace, ["system/scripts/forward_port.py"])

    assert _command_lines(selection) == [*_FRONTEND_BUILD, _FULL_ROOT]


def test_with_the_modules_built_but_not_the_page_kit_a_declaring_packages_run_builds_the_frontends_first(
    workspace: Path,
) -> None:
    declare_shell_build(workspace, "system/apps/notes")
    (workspace / SHELL_PAGE_KIT_PATHS[0]).unlink()

    selection = _select(workspace, ["system/apps/notes/src/notes/core.py"])

    assert _command_lines(selection) == [*_FRONTEND_BUILD, _ALWAYS_RUN, "uv run --no-sync pytest system/apps/notes"]


def test_without_the_shells_build_a_skill_whose_python_package_declares_it_builds_the_frontends_first(
    workspace: Path,
) -> None:
    # A skill's suite runs from the skill's directory, and its package is the python/ beneath it.
    root_pyproject = workspace / "pyproject.toml"
    fixture_members = 'members = ["system/libs/*", "system/apps/*"]'
    root_text = root_pyproject.read_text()
    assert fixture_members in root_text
    root_pyproject.write_text(
        root_text.replace(fixture_members, 'members = ["system/libs/*", "system/apps/*", ".agents/skills/*/python"]')
    )
    write_repo_file(
        workspace,
        ".agents/skills/refresh/python/pyproject.toml",
        '[project]\nname = "refresh-skill"\ndependencies = []\n',
    )
    write_repo_file(workspace, ".agents/skills/refresh/python/refresh_skill/__init__.py", "")
    commit_everything(workspace, "give the skill a python package")
    declare_shell_build(workspace, ".agents/skills/refresh/python")
    remove_shell_modules(workspace)

    selection = _select(workspace, [".agents/skills/refresh/scripts/refresh.py"])

    assert _command_lines(selection) == [
        *_FRONTEND_BUILD,
        _ALWAYS_RUN,
        "uv run --no-sync pytest .agents/skills/refresh",
    ]


def test_a_shell_build_declaration_that_is_not_a_boolean_fails_the_selection(workspace: Path) -> None:
    pyproject = workspace / "system/apps/notes/pyproject.toml"
    pyproject.write_text(pyproject.read_text() + '\n[tool.app-manifest]\ntests-need-shell-build = "true"\n')
    commit_everything(workspace, "declare the shell build as a string")

    with pytest.raises(SuiteSelectionError, match="tests-need-shell-build must be true or false"):
        _select(workspace, ["system/apps/notes/src/notes/core.py"])


def test_without_the_shells_build_a_run_that_reaches_no_declaring_package_builds_nothing(
    workspace: Path,
) -> None:
    declare_shell_build(workspace, "system/apps/notes")
    remove_shell_modules(workspace)

    selection = _select(workspace, ["system/libs/corelib/src/corelib/core_test.py"])

    assert _command_lines(selection) == [_ALWAYS_RUN, "uv run --no-sync pytest system/libs/corelib"]


def test_a_skill_change_runs_only_that_skills_suite(workspace: Path) -> None:
    selection = _select(workspace, [".agents/skills/refresh/scripts/refresh.py"])

    assert _command_lines(selection) == [_ALWAYS_RUN, "uv run --no-sync pytest .agents/skills/refresh"]
    assert selection.paths[0].classes == (ChangedPathClass.SKILL,)


def test_a_skills_python_project_runs_as_part_of_the_skills_suite(workspace: Path) -> None:
    root_pyproject = workspace / "pyproject.toml"
    root_pyproject.write_text(
        root_pyproject.read_text().replace('"system/apps/*"]', '"system/apps/*", ".agents/skills/*/python"]', 1)
    )
    write_repo_file(
        workspace,
        ".agents/skills/refresh/python/pyproject.toml",
        '[project]\nname = "refresh-skill"\ndependencies = ["corelib"]\n\n'
        '[tool.hatch.build.targets.wheel]\npackages = ["refresh_skill"]\n',
    )
    write_repo_file(workspace, ".agents/skills/refresh/python/refresh_skill/__init__.py", "")
    write_repo_file(
        workspace, ".agents/skills/refresh/python/refresh_skill/core_test.py", "def test_core() -> None:\n    pass\n"
    )
    write_app_manifest(
        workspace,
        "notes",
        'name = "notes"\ndisplay_name = "Notes"\nicon = "icon.svg"\n\n'
        '[[references]]\npath = ".agents/skills/refresh"\n',
        is_icon_written=True,
    )
    commit_everything(workspace, "the refresh skill's python project depends on corelib")

    selection = _select(workspace, ["system/libs/corelib/src/corelib/core.py", "system/apps/notes/src/notes/core.py"])

    skill_runs = [line for line in _command_lines(selection) if ".agents/skills/refresh" in line]
    assert skill_runs == ["uv run --no-sync pytest .agents/skills/refresh"]


@pytest.mark.parametrize(
    "path",
    [
        "system/scripts/forward_port.py",
        # Beside the guards but not one: it applies to every root-collected test under system/.
        "system/conftest.py",
    ],
)
def test_a_path_outside_every_package_and_skill_runs_the_full_root_suite(workspace: Path, path: str) -> None:
    selection = _select(workspace, [path])

    assert _command_lines(selection) == [_FULL_ROOT]
    assert selection.is_full_root
    assert selection.paths[0].classes == (ChangedPathClass.UNOWNED,)
    assert f"{path} (full root suite)" in render_selection(selection)


def test_a_changed_test_file_outside_every_package_runs_only_itself(workspace: Path) -> None:
    selection = _select(workspace, ["system/scripts/forward_port_test.py"])

    assert _command_lines(selection) == [
        _ALWAYS_RUN,
        "uv run --no-sync pytest system/scripts/forward_port_test.py",
    ]


def test_the_full_root_suite_replaces_the_root_collected_runs_but_not_the_own_root_suites(
    workspace: Path,
) -> None:
    selection = _select(
        workspace,
        ["unknown.bin", "system/libs/midlib/src/midlib/core.py", "system/apps/chat/imbue/chat/server.py"],
    )

    lines = _command_lines(selection)
    assert _FULL_ROOT in lines
    assert _ALWAYS_RUN not in lines
    assert "uv run --no-sync pytest system/libs/midlib" not in lines
    assert _CHAT_WHOLE_WITH_BROWSER in lines


def test_a_supervisord_block_runs_the_app_it_starts_and_the_band_check(workspace: Path) -> None:
    write_supervisord_dropin(workspace, "notes", ("program:notes",))
    commit_everything(workspace, "wire notes")

    selection = _select(workspace, ["system/supervisord.conf.d/notes.conf"])

    assert _command_lines(selection) == [
        _ALWAYS_RUN,
        "uv run --no-sync pytest system/apps/notes",
        _BAND_CHECK,
    ]
    assert selection.paths[0].classes == (ChangedPathClass.WIRING,)


def test_a_supervisord_block_no_app_owns_runs_the_band_check(workspace: Path) -> None:
    # A service's block: no manifest claims it, but it still has to name its OOM band.
    write_supervisord_dropin(workspace, "fetcher", ("program:fetcher",))
    commit_everything(workspace, "wire a service")

    selection = _select(workspace, ["system/supervisord.conf.d/fetcher.conf"])

    assert _command_lines(selection) == [_ALWAYS_RUN, _BAND_CHECK]
    assert not selection.is_full_root


def test_a_named_test_file_inside_a_selected_whole_suite_runs_only_there(workspace: Path) -> None:
    write_supervisord_dropin(workspace, "fetcher", ("program:fetcher",))
    write_repo_file(workspace, "system/services/oom_priority/bin/oom_tag_service.py", "BANDS = ()\n")
    commit_everything(workspace, "wire a service")

    selection = _select(
        workspace,
        ["system/supervisord.conf.d/fetcher.conf", "system/services/oom_priority/bin/oom_tag_service.py"],
    )

    assert _command_lines(selection) == [_ALWAYS_RUN, "uv run --no-sync pytest system/services/oom_priority"]


def test_documentation_alone_selects_nothing(workspace: Path) -> None:
    selection = _select(
        workspace,
        [
            "system/libs/corelib/README.md",
            "docs/system/blueprint/plan.md",
            "system/changelog/work.md",
            ".agents/changelog/work.md",
        ],
    )

    assert selection.commands == ()
    assert render_selection(selection) == "# every changed path is documentation, so nothing to run\n"


def test_prose_the_always_run_checks_read_runs_the_always_run_set(workspace: Path) -> None:
    # The live-prose terminology ratchets read the root prose and docs/, so an edit to them
    # alone can fail an always-run guard.
    selection = _select(workspace, ["AGENTS.md", "README.md", "docs/guide.md"])

    assert _command_lines(selection) == [_ALWAYS_RUN]
    assert {entry.classes for entry in selection.paths} == {(ChangedPathClass.GUARD,)}


def test_documentation_beside_code_adds_nothing_to_what_the_code_selects(workspace: Path) -> None:
    with_docs = _select(workspace, ["system/libs/corelib/README.md", "system/libs/midlib/src/midlib/core.py"])
    without_docs = _select(workspace, ["system/libs/midlib/src/midlib/core.py"])

    assert _command_lines(with_docs) == _command_lines(without_docs)


def test_every_non_documentation_change_runs_the_always_run_set(workspace: Path) -> None:
    selection = _select(workspace, ["system/test_layout.py"])

    assert _command_lines(selection) == [_ALWAYS_RUN]
    assert selection.paths[0].classes == (ChangedPathClass.GUARD,)


@pytest.mark.parametrize(
    ("guard", "changed_path"),
    [
        ("system/scripts/provision_guard_test.py", "system/test_layout.py"),
        ("system/services/oom_priority/bin/oom_tag_service_test.py", "system/supervisord.conf.d/fetcher.conf"),
    ],
    ids=["always-run", "wiring"],
)
def test_a_listed_guard_git_does_not_track_fails_the_selection(workspace: Path, guard: str, changed_path: str) -> None:
    (workspace / guard).unlink()
    commit_everything(workspace, "drop a guard")

    with pytest.raises(SuiteSelectionError, match=guard):
        _select(workspace, [changed_path])


def test_agent_prose_outside_every_skill_runs_only_the_always_run_set(workspace: Path) -> None:
    write_repo_file(workspace, ".agents/shared/references/dispatch.md", "# dispatch\n")
    write_repo_file(workspace, ".agents/shared/scripts/dispatch.py", "X = 1\n")
    commit_everything(workspace, "shared agent prose and a shared script")

    prose = _select(workspace, [".agents/shared/references/dispatch.md"])
    script = _select(workspace, [".agents/shared/scripts/dispatch.py"])

    assert _command_lines(prose) == [_ALWAYS_RUN]
    assert _command_lines(script) == [_FULL_ROOT]


def test_agent_prose_an_app_manifest_references_runs_that_app(workspace: Path) -> None:
    write_repo_file(workspace, ".agents/shared/references/notes-guide.md", "# guide\n")
    write_app_manifest(
        workspace,
        "notes",
        'name = "notes"\ndisplay_name = "Notes"\nicon = "icon.svg"\n\n'
        '[[references]]\npath = ".agents/shared/references/notes-guide.md"\n',
        is_icon_written=True,
    )
    commit_everything(workspace, "notes references a shared guide")

    selection = _select(workspace, [".agents/shared/references/notes-guide.md"])

    assert _command_lines(selection) == [_ALWAYS_RUN, "uv run --no-sync pytest system/apps/notes"]
    assert selection.paths[0].classes == (
        ChangedPathClass.GUARD,
        ChangedPathClass.MANIFEST_REFERENCE,
    )


def test_a_shared_frontend_library_change_builds_then_runs_consumer_checks_and_browser_tests(
    workspace: Path,
) -> None:
    selection = _select(workspace, ["system/libs/ui/src/index.ts"])

    assert _command_lines(selection) == [
        *_FRONTEND_BUILD,
        "(cd system && npm test --workspace=apps/chat/frontend --workspace=libs/ui)",
        "(cd system && npm run lint --workspace=apps/chat/frontend --workspace=libs/ui)",
        "(cd system && npm run format:check --workspace=apps/chat/frontend --workspace=libs/ui)",
        # The library has no build, so the build does not type-check it.
        "(cd system && npm run typecheck --workspace=libs/ui)",
        _ALWAYS_RUN,
        # Only the chat app's browser and frontend tests can observe the library.
        _CHAT_BROWSER_AND_FRONTEND,
    ]


def test_the_npm_roots_prebuild_script_runs_every_frontends_checks_instead_of_the_full_root_suite(
    workspace: Path,
) -> None:
    selection = _select(workspace, ["system/scripts/fetch_mngr_assets.sh"])

    assert _command_lines(selection) == [
        *_FRONTEND_BUILD,
        "(cd system && npm test --workspace=apps/chat/frontend --workspace=libs/ui)",
        "(cd system && npm run lint --workspace=apps/chat/frontend --workspace=libs/ui)",
        "(cd system && npm run format:check --workspace=apps/chat/frontend --workspace=libs/ui)",
        "(cd system && npm run typecheck --workspace=libs/ui)",
        _ALWAYS_RUN,
        _CHAT_BROWSER_AND_FRONTEND,
    ]


def test_a_backend_change_to_the_app_runs_its_browser_tests_and_splits_out_its_type_check(
    workspace: Path,
) -> None:
    selection = _select(workspace, ["system/apps/chat/imbue/chat/server.py"])

    assert _command_lines(selection) == [
        # The browser tests skip when the bundles are missing, so they are built first.
        *_FRONTEND_BUILD,
        _ALWAYS_RUN,
        _CHAT_WHOLE_WITH_BROWSER,
        _CHAT_TYPE_CHECK,
    ]


def test_a_frontend_change_to_the_app_runs_its_npm_checks_and_only_its_browser_and_frontend_tests(
    workspace: Path,
) -> None:
    selection = _select(workspace, ["system/apps/chat/frontend/src/main.ts"])

    # No Python code loads the frontend, so neither the rest of the suite nor the type check runs.
    assert _command_lines(selection) == [
        *_FRONTEND_BUILD,
        "(cd system && npm test --workspace=apps/chat/frontend)",
        "(cd system && npm run lint --workspace=apps/chat/frontend)",
        "(cd system && npm run format:check --workspace=apps/chat/frontend)",
        _ALWAYS_RUN,
        _CHAT_BROWSER_AND_FRONTEND,
    ]


def test_a_changed_test_file_of_the_app_runs_alone_with_every_marker(workspace: Path) -> None:
    selection = _select(workspace, ["system/apps/chat/imbue/chat/test_e2e.py"])

    # Nothing else in the suite imports it, so neither the rest of the suite nor the type check runs.
    assert _command_lines(selection) == [
        *_FRONTEND_BUILD,
        _ALWAYS_RUN,
        "(cd system/apps/chat && uv run --no-sync pytest --no-cov -m '' imbue/chat/test_e2e.py)",
    ]


def test_a_frontend_change_with_a_new_browser_test_runs_that_file_once_and_not_the_whole_suite(
    workspace: Path,
) -> None:
    selection = _select(
        workspace, ["system/apps/chat/frontend/src/main.ts", "system/apps/chat/imbue/chat/test_e2e.py"]
    )

    lines = _command_lines(selection)
    assert (
        "(cd system/apps/chat && uv run --no-sync pytest --no-cov -m 'browser or frontend' --ignore=imbue/chat/test_e2e.py)"
        in lines
    )
    assert "(cd system/apps/chat && uv run --no-sync pytest --no-cov -m '' imbue/chat/test_e2e.py)" in lines
    assert _CHAT_WHOLE_WITH_BROWSER not in lines
    assert _CHAT_TYPE_CHECK not in lines


def test_an_app_reached_through_a_library_and_its_frontend_adds_only_its_browser_tests(
    workspace: Path,
) -> None:
    selection = _select(workspace, ["system/libs/corelib/src/corelib/core.py", "system/libs/ui/src/index.ts"])

    lines = _command_lines(selection)
    # The default run already holds the frontend-marked tests.
    assert _CHAT_WHOLE_WITHOUT_BROWSER in lines
    assert "(cd system/apps/chat && uv run --no-sync pytest --no-cov -m browser)" in lines
    assert _CHAT_BROWSER_AND_FRONTEND not in lines
    assert lines[-1] == _CHAT_TYPE_CHECK


def test_a_frontend_change_to_an_app_the_root_suite_runs_runs_its_whole_suite(
    workspace: Path,
) -> None:
    write_repo_file(
        workspace,
        "system/package.json",
        json.dumps({"name": "frontends", "workspaces": ["libs/ui", "apps/chat/frontend", "apps/notes/frontend"]}),
    )
    write_repo_file(
        workspace,
        "system/apps/notes/frontend/package.json",
        json.dumps({"name": "notes-frontend", "scripts": {"build": "vite build", "test": "vitest run"}}),
    )
    write_repo_file(workspace, "system/apps/notes/frontend/src/main.ts", "export {};\n")
    commit_everything(workspace, "notes gets a frontend")

    selection = _select(workspace, ["system/apps/notes/frontend/src/main.ts"])

    # The selection cannot tell whether any of the app's tests carry the browser or frontend
    # marker, and a marker run that collects nothing fails, so the app runs whole.
    assert _command_lines(selection) == [
        *_FRONTEND_BUILD,
        "(cd system && npm test --workspace=apps/notes/frontend)",
        _ALWAYS_RUN,
        "uv run --no-sync pytest system/apps/notes",
    ]


def test_a_frontend_change_does_not_reach_the_python_consumers_of_the_apps_package(
    workspace: Path,
) -> None:
    write_repo_file(
        workspace,
        "system/apps/shelf/pyproject.toml",
        '[project]\nname = "shelf"\ndependencies = ["chat"]\n\n'
        '[tool.hatch.build.targets.wheel]\npackages = ["src/shelf"]\n',
    )
    write_repo_file(workspace, "system/apps/shelf/src/shelf/__init__.py", "")
    write_repo_file(workspace, "system/apps/shelf/src/shelf/shelf_test.py", "def test_shelf() -> None:\n    pass\n")
    commit_everything(workspace, "an app that depends on the chat app")

    frontend = _select(workspace, ["system/apps/chat/frontend/src/main.ts"])
    backend = _select(workspace, ["system/apps/chat/imbue/chat/server.py"])

    assert "uv run --no-sync pytest system/apps/shelf" not in _command_lines(frontend)
    assert _CHAT_BROWSER_AND_FRONTEND in _command_lines(frontend)
    assert "uv run --no-sync pytest system/apps/shelf" in _command_lines(backend)


def test_a_path_an_app_manifest_references_runs_that_app_and_the_references_tests(
    workspace: Path,
) -> None:
    write_app_manifest(
        workspace,
        "notes",
        'name = "notes"\ndisplay_name = "Notes"\nicon = "icon.svg"\n\n'
        '[[references]]\npath = ".agents/skills/refresh"\n',
        is_icon_written=True,
    )
    commit_everything(workspace, "notes references the refresh skill")

    from_reference = _select(workspace, [".agents/skills/refresh/scripts/refresh.py"])
    from_app = _select(workspace, ["system/apps/notes/src/notes/core.py"])

    expected = [
        _ALWAYS_RUN,
        "uv run --no-sync pytest .agents/skills/refresh",
        "uv run --no-sync pytest system/apps/notes",
    ]
    assert _command_lines(from_reference) == expected
    assert from_reference.paths[0].classes == (
        ChangedPathClass.SKILL,
        ChangedPathClass.MANIFEST_REFERENCE,
    )
    assert _command_lines(from_app) == expected


def test_an_upgraded_lock_entry_runs_the_members_that_depend_on_it(workspace: Path) -> None:
    selection = _select(workspace, ["uv.lock"], (selection_lock("2.0"), selection_lock("2.1")))

    assert _command_lines(selection) == [
        _ALWAYS_RUN,
        "uv run --no-sync pytest system/apps/notes",
        "uv run --no-sync pytest system/libs/corelib",
        "uv run --no-sync pytest system/libs/midlib",
        _CHAT_WHOLE_WITHOUT_BROWSER,
        _CHAT_TYPE_CHECK,
    ]


def test_an_upgrade_reaching_a_package_the_root_project_depends_on_runs_the_full_root_suite(
    workspace: Path,
) -> None:
    # requests reaches midlib through corelib.
    declare_root_dependency(workspace, "midlib")

    selection = _select(workspace, ["uv.lock"], (selection_lock("2.0"), selection_lock("2.1")))

    assert selection.is_full_root
    assert _command_lines(selection) == [_FULL_ROOT, _CHAT_WHOLE_WITHOUT_BROWSER, _CHAT_TYPE_CHECK]


def test_a_lock_that_only_adds_packages_runs_nothing_beyond_the_adder(workspace: Path) -> None:
    base_lock = selection_lock("2.0")
    head_lock = (
        base_lock
        + '\n[[package]]\nname = "newdep"\nversion = "1.0"\nsource = { registry = "https://pypi.org/simple" }\n'
    )

    selection = _select(workspace, ["uv.lock", "system/libs/midlib/pyproject.toml"], (base_lock, head_lock))

    assert _command_lines(selection) == [
        _ALWAYS_RUN,
        "uv run --no-sync pytest system/apps/notes",
        "uv run --no-sync pytest system/libs/midlib",
    ]


def test_a_lock_that_does_not_parse_brings_in_the_full_root_suite(workspace: Path) -> None:
    selection = _select(workspace, ["uv.lock"], ("not [ toml", selection_lock("2.0")))

    assert _command_lines(selection) == [_FULL_ROOT]
    assert any("cannot parse the base uv.lock" in note for note in selection.notes)


def test_the_full_root_suite_names_only_the_paths_that_brought_it_in(workspace: Path) -> None:
    selection = _select(workspace, ["uv.lock", "unknown.bin"], (selection_lock("2.0"), selection_lock("2.1")))

    full_root = next(command for command in selection.commands if command.argv == ("uv", "run", "--no-sync", "pytest"))
    # The lock's upgrade reached only its dependents; the unknown file is why the full root runs.
    assert [reason.path for reason in full_root.reasons] == ["unknown.bin"]
    assert _CHAT_WHOLE_WITHOUT_BROWSER in _command_lines(selection)


def test_a_lock_with_no_base_to_compare_brings_in_the_full_root_suite(workspace: Path) -> None:
    selection = _select(workspace, ["uv.lock"], None)

    assert _command_lines(selection) == [_FULL_ROOT]
    assert selection.paths[0].classes == (ChangedPathClass.LOCKFILE,)


def test_an_ignored_vendored_subtree_selects_none_of_its_tests(workspace: Path) -> None:
    write_repo_file(
        workspace,
        "pyproject.toml",
        (workspace / "pyproject.toml")
        .read_text()
        .replace('"--ignore=system/apps/chat"', '"--ignore=system/apps/chat", "--ignore=system/vendor/tool"'),
    )
    write_repo_file(workspace, "system/vendor/tool/pyproject.toml", '[tool.pytest.ini_options]\naddopts = ["-q"]\n')
    write_repo_file(workspace, "system/vendor/tool/tool_test.py", "import corelib\n")
    commit_everything(workspace, "vendor a tool")

    selection = _select(workspace, ["system/vendor/tool/tool_test.py"])

    assert not any("system/vendor/tool" in line for line in _command_lines(selection))


def test_a_selection_that_runs_nothing_still_prints_its_notes(workspace: Path) -> None:
    """A note says what the selection could not settle, which matters most when nothing runs."""
    write_repo_file(workspace, ".agents/skills/untested/SKILL.md", "# untested\n")
    reach = CreationReach(
        paths=(RepoRelativePath("uv.lock"),),
        lockfile_texts=("not [ toml", "not [ toml either"),
        creation_directories=(RepoRelativePath(".agents/skills/untested"),),
    )

    selection = select_tests(load_repo_layout(workspace), [], None, reach)

    assert selection.commands == ()
    assert len(selection.notes) == 1
    assert selection.notes[0].endswith("; every creation's own suite runs")
    assert f"# note: {selection.notes[0]}\n" in render_selection(selection)


def test_a_catch_up_runs_nothing_for_a_documentation_creation(workspace: Path) -> None:
    """A change to a documentation file selects no tests, so the root configuration coming in
    under a catch-up selects none for a creation that is one, unlike a shared script."""
    write_repo_file(workspace, "docs/specs/plan.md", "# plan\n")
    reach = CreationReach(
        paths=(RepoRelativePath("conftest.py"),),
        lockfile_texts=None,
        creation_directories=(RepoRelativePath("docs/specs/plan.md"),),
    )

    selection = select_tests(load_repo_layout(workspace), [], None, reach)

    assert selection.commands == ()


_POLLER_SYNC = "uv sync --locked --project system/services/poller"


def _user_package(workspace: Path, *, has_tests: bool, dependencies: str = "[]") -> None:
    # The fixture's root members glob system/libs and system/apps, so a package under
    # system/services is a user package: a standalone project the root does not name.
    write_repo_file(
        workspace,
        "system/services/poller/pyproject.toml",
        f'[project]\nname = "poller"\ndependencies = {dependencies}\n\n'
        '[tool.hatch.build.targets.wheel]\npackages = ["src/poller"]\n',
    )
    write_repo_file(workspace, "system/services/poller/src/poller/__init__.py", "")
    write_repo_file(workspace, "system/services/poller/src/poller/poll.py", "INTERVAL = 1\n")
    if has_tests:
        write_repo_file(
            workspace, "system/services/poller/src/poller/poll_test.py", "def test_interval() -> None:\n    pass\n"
        )
    commit_everything(workspace, "add a user package")


def test_a_user_package_runs_its_own_suite_from_its_own_directory(workspace: Path) -> None:
    _user_package(workspace, has_tests=True)

    selection = _select(workspace, ["system/services/poller/src/poller/poll.py"])

    own = [command for command in selection.commands if command.working_directory == "system/services/poller"]
    assert [command.argv[:4] for command in own] == [("uv", "run", "--no-sync", "pytest")]
    # Nothing at the root names the package but the sync of its own venv, which comes first.
    naming_the_package = [
        command.argv
        for command in selection.commands
        if command.working_directory == "." and any("system/services/poller" in word for word in command.argv)
    ]
    assert naming_the_package == [("uv", "sync", "--locked", "--project", "system/services/poller")]
    lines = _command_lines(selection)
    assert lines.index("uv sync --locked --project system/services/poller") == lines.index(
        "(cd system/services/poller && uv run --no-sync pytest -m '')"
    ) - 1
    assert not any(command.kind == "import_check" for command in selection.commands)


@pytest.mark.parametrize(
    ("path", "own_run"),
    [
        ("system/services/poller/src/poller/poll.py", "(cd system/services/poller && uv run --no-sync pytest -m '')"),
        (
            "system/services/poller/src/poller/poll_browser_test.py",
            "(cd system/services/poller && uv run --no-sync pytest -m '' src/poller/poll_browser_test.py)",
        ),
    ],
)
@pytest.mark.parametrize("is_fresh_worktree", [False, True])
def test_a_user_service_builds_no_frontend(workspace: Path, path: str, own_run: str, is_fresh_worktree: bool) -> None:
    _user_package(workspace, has_tests=True)
    write_repo_file(
        workspace,
        "system/services/poller/src/poller/poll_browser_test.py",
        "import pytest\n\n\n@pytest.mark.browser\ndef test_page() -> None:\n    pass\n",
    )
    commit_everything(workspace, "add a browser test")
    if is_fresh_worktree:
        remove_shell_modules(workspace)

    selection = _select(workspace, [path])

    assert _command_lines(selection) == [_ALWAYS_RUN, _POLLER_SYNC, own_run]


def _user_app(workspace: Path) -> None:
    # The fixture's root members glob system/apps, so the root excludes this one to make it a user package.
    root_pyproject = workspace / "pyproject.toml"
    fixture_exclude = 'exclude = ["system/libs/ui"]'
    root_text = root_pyproject.read_text()
    assert fixture_exclude in root_text
    root_pyproject.write_text(root_text.replace(fixture_exclude, 'exclude = ["system/libs/ui", "system/apps/digest"]'))
    write_repo_file(workspace, "system/apps/digest/pyproject.toml", '[project]\nname = "digest"\ndependencies = []\n')
    write_repo_file(workspace, "system/apps/digest/src/digest/__init__.py", "")
    write_repo_file(workspace, "system/apps/digest/src/digest/runner.py", "PORT = 1\n")
    write_repo_file(
        workspace,
        "system/apps/digest/test_menu.py",
        "import pytest\n\n\n@pytest.mark.browser\ndef test_menu() -> None:\n    pass\n",
    )
    commit_everything(workspace, "add a user app")


@pytest.mark.parametrize(
    ("path", "own_run"),
    [
        ("system/apps/digest/src/digest/runner.py", "(cd system/apps/digest && uv run --no-sync pytest -m '')"),
        ("system/apps/digest/test_menu.py", "(cd system/apps/digest && uv run --no-sync pytest -m '' test_menu.py)"),
    ],
)
@pytest.mark.parametrize("is_fresh_worktree", [False, True])
@pytest.mark.parametrize("is_declared", [True, False])
def test_a_user_apps_run_builds_the_frontends_first_only_where_it_declares_them_and_they_are_not_built(
    workspace: Path, path: str, own_run: str, is_fresh_worktree: bool, is_declared: bool
) -> None:
    # A browser test of the app's real right-click menu reads the shell's built modules
    # (``serving_built_shell_modules``), which a fresh worktree lacks; the app declares that it does.
    _user_app(workspace)
    if is_declared:
        declare_shell_build(workspace, "system/apps/digest")
    if is_fresh_worktree:
        remove_shell_modules(workspace)

    selection = _select(workspace, [path])

    build = _FRONTEND_BUILD if is_fresh_worktree and is_declared else []
    assert _command_lines(selection) == [
        *build,
        _ALWAYS_RUN,
        "uv sync --locked --project system/apps/digest",
        own_run,
    ]


def test_a_change_to_a_library_a_user_package_depends_on_runs_the_user_packages_suite(workspace: Path) -> None:
    _user_package(workspace, has_tests=True, dependencies='["corelib"]')

    selection = _select(workspace, ["system/libs/corelib/src/corelib/core.py"])

    own = [command for command in selection.commands if command.working_directory == "system/services/poller"]
    assert [command.argv[:4] for command in own] == [("uv", "run", "--no-sync", "pytest")]
    assert any(
        "system/services/poller depends on system/libs/corelib" in str(reason.detail) for reason in own[0].reasons
    )


def test_a_changed_package_with_no_tests_gets_an_import_check_in_its_own_environment(
    workspace: Path,
) -> None:
    _user_package(workspace, has_tests=False)
    write_repo_file(workspace, "system/libs/quiet/pyproject.toml", '[project]\nname = "quiet"\n')
    write_repo_file(workspace, "system/libs/quiet/src/quiet/__init__.py", "")
    commit_everything(workspace, "add a member with no tests")

    selection = _select(
        workspace,
        [
            "system/services/poller/src/poller/poll.py",
            "system/libs/quiet/src/quiet/__init__.py",
            "system/libs/corelib/src/corelib/core.py",
        ],
    )

    import_checks = [
        (command.working_directory, command.argv) for command in selection.commands if command.kind == "import_check"
    ]
    assert import_checks == [
        (".", ("uv", "run", "--no-sync", "python", "-c", "import quiet")),
        ("system/services/poller", ("uv", "run", "--no-sync", "python", "-c", "import poller")),
    ]
    # The user package's venv is synced once, ahead of the check that imports from it; a
    # member's check runs from the root venv, which the gate never syncs.
    lines = _command_lines(selection)
    assert [line for line in lines if line.startswith("uv sync")] == [_POLLER_SYNC]
    assert lines.index(_POLLER_SYNC) < lines.index("(cd system/services/poller && uv run --no-sync python -c 'import poller')")


def test_an_import_check_names_the_module_uvs_build_backend_is_told_to_build(workspace: Path) -> None:
    # A namespace package: no imbue/__init__.py for a scan of the directory to find.
    write_repo_file(
        workspace,
        "system/libs/widget/pyproject.toml",
        '[project]\nname = "widget"\n\n[tool.uv.build-backend]\nmodule-root = ""\nmodule-name = "imbue.widget"\n',
    )
    write_repo_file(workspace, "system/libs/widget/imbue/widget/__init__.py", "")
    commit_everything(workspace, "add a namespace member with no tests")

    selection = _select(workspace, ["system/libs/widget/imbue/widget/__init__.py"])

    assert [command.argv for command in selection.commands if command.kind == "import_check"] == [
        ("uv", "run", "--no-sync", "python", "-c", "import imbue.widget")
    ]


_NOTES_SUITE = "uv run --no-sync pytest system/apps/notes"


def _notes_as_a_user_app(workspace: Path) -> None:
    """Give the notes app a record that lists the refresh skill, a skill of its own, a service,
    and the program files generated for it. Its manifest still references ``run_notes.sh``."""
    write_app_manifest(
        workspace,
        "notes",
        'name = "notes"\ndisplay_name = "Notes"\nicon = "icon.svg"\n\n'
        '[[references]]\npath = "system/scripts/run_notes.sh"\n\n'
        '[[services]]\nrole = "indexer"\ncommand = "notes-indexer"\n',
        is_icon_written=True,
    )
    write_app_record(workspace, "notes", "notes", {".agents/skills/refresh": "Calls POST /api/notes"})
    write_app_skill(workspace, "notes", "notes-digest")
    write_repo_file(workspace, "system/apps/notes/routines/daily.toml", 'schedule = "0 7 * * *"\n')
    write_repo_file(workspace, "system/apps/notes/env.d/2000-notes.sh", "#!/bin/sh\n")
    write_supervisord_dropin(workspace, "notes", ("program:notes",))
    write_supervisord_dropin(workspace, "notes-indexer", ("program:notes-indexer",))
    commit_everything(workspace, "notes becomes a user app")


def test_a_path_a_user_apps_record_lists_runs_that_app_and_one_only_its_manifest_lists_does_not(
    workspace: Path,
) -> None:
    _notes_as_a_user_app(workspace)

    from_record = _select(workspace, [".agents/skills/refresh/scripts/refresh.py"])
    from_manifest = _select(workspace, ["system/scripts/run_notes.sh"])
    from_app = _select(workspace, ["system/apps/notes/src/notes/core.py"])

    expected = [_ALWAYS_RUN, "uv run --no-sync pytest .agents/skills/refresh", _NOTES_SUITE]
    assert _command_lines(from_record) == expected
    assert from_record.paths[0].classes == (ChangedPathClass.SKILL, ChangedPathClass.MANIFEST_REFERENCE)
    assert _command_lines(from_app) == expected
    assert from_manifest.paths[0].classes == (ChangedPathClass.UNOWNED,)


@pytest.mark.parametrize("path", ["system/config/apps/notes.toml", ".agents/skills/notes-digest"])
def test_a_user_apps_record_and_the_link_to_a_skill_it_carries_run_that_app(workspace: Path, path: str) -> None:
    _notes_as_a_user_app(workspace)

    selection = _select(workspace, [path])

    assert _command_lines(selection) == [_ALWAYS_RUN, _NOTES_SUITE]
    assert selection.paths[0].classes == (ChangedPathClass.USER_APP_FILE,)
    assert not selection.is_full_root


@pytest.mark.parametrize(
    "path",
    [
        "system/apps/notes/skills/notes-digest/SKILL.md",
        "system/apps/notes/routines/daily.toml",
        "system/apps/notes/env.d/2000-notes.sh",
    ],
)
def test_what_a_user_app_carries_in_its_directory_is_a_change_to_that_app(workspace: Path, path: str) -> None:
    _notes_as_a_user_app(workspace)

    selection = _select(workspace, [path])

    # The app's own suite, and the tests of what its record lists: the skill that drives it.
    assert _command_lines(selection) == [
        _ALWAYS_RUN,
        "uv run --no-sync pytest .agents/skills/refresh",
        _NOTES_SUITE,
    ]
    assert selection.paths[0].classes == (ChangedPathClass.PACKAGE,)


def test_a_user_apps_service_program_file_runs_that_app(workspace: Path) -> None:
    _notes_as_a_user_app(workspace)

    selection = _select(workspace, ["system/supervisord.conf.d/notes-indexer.conf"])

    assert _command_lines(selection) == [_ALWAYS_RUN, _NOTES_SUITE, _BAND_CHECK]
    assert selection.paths[0].classes == (ChangedPathClass.WIRING,)


def _wrapped_server(workspace: Path, *, has_record: bool) -> list[str]:
    """An app that is no Python project: a manifest, a file that looks like a test, and its
    program; returns every path of it a change can touch."""
    write_app_manifest(
        workspace, "wrapped", 'name = "wrapped"\ndisplay_name = "Wrapped"\nicon = "icon.svg"\n', is_icon_written=True
    )
    write_repo_file(workspace, "system/apps/wrapped/test_server.py", "def test_upstream() -> None:\n    pass\n")
    write_supervisord_dropin(workspace, "wrapped", ("program:wrapped",))
    paths = [
        "system/apps/wrapped/app.toml",
        "system/apps/wrapped/test_server.py",
        "system/supervisord.conf.d/wrapped.conf",
    ]
    if has_record:
        write_app_record(workspace, "wrapped", "wrapped", {})
        paths.append("system/config/apps/wrapped.toml")
    commit_everything(workspace, "add a wrapped server")
    return paths


def test_a_user_app_that_is_no_python_project_has_no_suite_to_run(workspace: Path) -> None:
    paths = _wrapped_server(workspace, has_record=True)

    selection = _select(workspace, paths)

    assert _command_lines(selection) == [_ALWAYS_RUN, _BAND_CHECK]
    assert not selection.is_full_root
    assert {str(entry.path): entry.classes for entry in selection.paths} == {
        "system/apps/wrapped/app.toml": (ChangedPathClass.PACKAGE,),
        "system/apps/wrapped/test_server.py": (ChangedPathClass.PACKAGE,),
        "system/config/apps/wrapped.toml": (ChangedPathClass.USER_APP_FILE,),
        "system/supervisord.conf.d/wrapped.conf": (ChangedPathClass.WIRING,),
    }


def test_an_app_with_no_record_and_no_python_project_keeps_its_root_collected_tests(workspace: Path) -> None:
    paths = _wrapped_server(workspace, has_record=False)

    selection = _select(workspace, paths)

    assert _command_lines(selection) == [_ALWAYS_RUN, "uv run --no-sync pytest system/apps/wrapped", _BAND_CHECK]


@pytest.mark.parametrize(("has_record", "expected"), [(True, ("system/apps/wrapped",)), (False, ())])
def test_the_root_run_leaves_out_only_a_user_app_that_is_no_python_project(
    workspace: Path, has_record: bool, expected: tuple[str, ...]
) -> None:
    # The notes app is a user app with a project of its own, which runs as its own pytest root.
    _notes_as_a_user_app(workspace)
    _wrapped_server(workspace, has_record=has_record)

    assert read_projectless_user_apps(workspace) == expected
