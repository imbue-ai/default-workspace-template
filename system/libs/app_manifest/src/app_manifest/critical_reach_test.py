import json
from collections.abc import Sequence
from pathlib import Path

import pytest
from click.testing import CliRunner

from app_manifest.cli import app_manifest_cli
from app_manifest.critical_reach import ReachReason
from app_manifest.critical_reach import find_critical_reach
from app_manifest.errors import CriticalReachError
from app_manifest.testing import commit_changes
from app_manifest.testing import commit_everything
from app_manifest.testing import init_git_repository
from app_manifest.testing import run_git
from app_manifest.testing import write_app_manifest
from app_manifest.testing import write_repo_file

_ROOT_PYPROJECT = """
[project]
name = "workspace"
version = "0.1.0"

[tool.uv.workspace]
members = ["system/libs/*", "system/apps/*"]
"""


def _python_package(
    repo_root: Path,
    directory: str,
    name: str,
    dependencies: Sequence[str],
    extra_tables: str = "",
) -> None:
    listed = ", ".join(f'"{dependency}"' for dependency in dependencies)
    write_repo_file(
        repo_root,
        f"{directory}/pyproject.toml",
        f'[project]\nname = "{name}"\ndependencies = [{listed}]\n{extra_tables}',
    )
    write_repo_file(repo_root, f"{directory}/src/{name.replace('-', '_')}/__init__.py", "")


def _critical_manifest(name: str, program: str | None = None) -> str:
    program_line = f'program = "{program}"\n' if program is not None else ""
    return f'name = "{name}"\ndisplay_name = "{name.title()}"\nicon = "icon.svg"\ncritical = true\n{program_line}'


def _npm_package(repo_root: Path, directory: str, name: str, dependencies: Sequence[str], builds: bool) -> None:
    scripts = {"build": "vite build"} if builds else {"test": "vitest run"}
    manifest = {"name": name, "dependencies": {dependency: "0.1.0" for dependency in dependencies}, "scripts": scripts}
    write_repo_file(repo_root, f"{directory}/package.json", json.dumps(manifest))


def _build_workspace(repo_root: Path) -> None:
    """Four critical apps and an ordinary one over a few libraries.

    - ``shell``: Python on ``corelib``; a frontend built on the ``ui`` npm library.
    - ``chat``: Python on ``midlib`` (which is on ``corelib``), with ``devlib`` only in a
      dependency group and ``extralib`` only in an extra; a frontend built on ``ui`` and ``voice``.
    - ``term``: Python on nothing, declaring the ``pty-serve`` console script; no frontend.
    - ``pty``: no code of its own; its program runs ``term``'s ``pty-serve``.
    - ``notes``: not critical, on ``corelib``.
    """
    init_git_repository(repo_root)
    write_repo_file(repo_root, "pyproject.toml", _ROOT_PYPROJECT)
    _python_package(repo_root, "system/libs/corelib", "corelib", ())
    _python_package(repo_root, "system/libs/midlib", "midlib", ("corelib>=0.1",))
    _python_package(repo_root, "system/libs/devlib", "devlib", ())
    _python_package(repo_root, "system/libs/extralib", "extralib", ())

    write_app_manifest(repo_root, "shell", _critical_manifest("shell"), is_icon_written=True)
    _python_package(repo_root, "system/apps/shell", "shell", ("corelib",))
    write_app_manifest(repo_root, "chat", _critical_manifest("chat"), is_icon_written=True)
    _python_package(
        repo_root,
        "system/apps/chat",
        "chat",
        ("midlib",),
        '\n[project.optional-dependencies]\nextra = ["extralib"]\n\n[dependency-groups]\ndev = ["devlib"]\n',
    )
    write_app_manifest(repo_root, "term", _critical_manifest("term"), is_icon_written=True)
    _python_package(repo_root, "system/apps/term", "term", (), '\n[project.scripts]\npty-serve = "term.pty:main"\n')
    write_app_manifest(repo_root, "pty", _critical_manifest("pty", program="pty"), is_icon_written=True)
    write_app_manifest(
        repo_root, "notes", 'name = "notes"\ndisplay_name = "Notes"\nicon = "icon.svg"\n', is_icon_written=True
    )
    _python_package(repo_root, "system/apps/notes", "notes", ("corelib",))
    write_repo_file(
        repo_root,
        "system/supervisord.conf.d/pty.conf",
        "[program:pty]\ncommand=python3 system/scripts/wrap.py pty .venv/bin/pty-serve --port 1\n",
    )
    write_repo_file(repo_root, "system/scripts/wrap.py", "")

    write_repo_file(
        repo_root,
        "system/package.json",
        json.dumps({"name": "frontends", "workspaces": ["libs/ui", "libs/voice", "apps/*/frontend"]}),
    )
    write_repo_file(repo_root, "system/package-lock.json", "{}")
    _npm_package(repo_root, "system/libs/ui", "@workspace/ui", (), builds=False)
    _npm_package(repo_root, "system/libs/voice", "@workspace/voice", ("@workspace/ui",), builds=False)
    _npm_package(repo_root, "system/apps/shell/frontend", "shell-frontend", ("@workspace/ui",), builds=True)
    _npm_package(
        repo_root, "system/apps/chat/frontend", "chat-frontend", ("@workspace/ui", "@workspace/voice"), builds=True
    )
    commit_everything(repo_root, "workspace")


def _reached(repo_root: Path, paths: Sequence[str]) -> set[tuple[str, str, ReachReason]]:
    return {(str(reach.app), str(reach.source), reach.reason) for reach in find_critical_reach(repo_root, paths)}


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    repo_root = tmp_path / "workspace"
    _build_workspace(repo_root)
    return repo_root


def test_a_runtime_dependency_reaches_the_app_and_a_dev_only_one_does_not(workspace: Path) -> None:
    assert _reached(workspace, ["system/libs/midlib/src/midlib/__init__.py"]) == {
        ("chat", "system/libs/midlib", ReachReason.PYTHON_DEPENDENCY)
    }
    assert _reached(workspace, ["system/libs/devlib/src/devlib/__init__.py", "system/libs/extralib"]) == set()


def test_a_transitive_runtime_dependency_reaches_every_app_that_imports_it(workspace: Path) -> None:
    # The chat reaches corelib only through midlib; notes depends on it too, but is not critical.
    assert _reached(workspace, ["system/libs/corelib/pyproject.toml"]) == {
        ("chat", "system/libs/corelib", ReachReason.PYTHON_DEPENDENCY),
        ("shell", "system/libs/corelib", ReachReason.PYTHON_DEPENDENCY),
    }


def test_an_npm_library_reaches_only_the_critical_apps_built_on_it(workspace: Path) -> None:
    assert _reached(workspace, ["system/libs/voice/src/index.ts"]) == {
        ("chat", "system/libs/voice", ReachReason.NPM_DEPENDENCY)
    }
    assert _reached(workspace, ["system/libs/ui/src/index.ts"]) == {
        ("chat", "system/libs/ui", ReachReason.NPM_DEPENDENCY),
        ("shell", "system/libs/ui", ReachReason.NPM_DEPENDENCY),
    }


def test_the_npm_root_reaches_every_critical_app_that_builds_a_bundle(workspace: Path) -> None:
    assert _reached(workspace, ["system/package-lock.json"]) == {
        ("chat", "system/package-lock.json", ReachReason.NPM_ROOT),
        ("shell", "system/package-lock.json", ReachReason.NPM_ROOT),
    }


def test_the_python_root_reaches_every_critical_app_whose_code_runs_in_the_root_environment(
    workspace: Path,
) -> None:
    """The pty app has no Python of its own, but its program runs a root member's console script."""
    assert {(app, reason) for app, _, reason in _reached(workspace, ["uv.lock", "pyproject.toml"])} == {
        (app, ReachReason.PYTHON_ROOT) for app in ("chat", "pty", "shell", "term")
    }


def test_an_app_is_reached_through_the_code_its_program_runs_from_elsewhere(workspace: Path) -> None:
    """The pty app has no code of its own: its program block runs the term package's console
    script, wrapped by a script it names, so the block's file, both, and what term imports, reach it."""
    assert _reached(
        workspace,
        ["system/apps/term/src/term/pty.py", "system/scripts/wrap.py", "system/supervisord.conf.d/pty.conf"],
    ) == {
        ("pty", "system/supervisord.conf.d/pty.conf", ReachReason.WIRING),
        ("pty", "system/apps/term", ReachReason.PROGRAM),
        ("pty", "system/scripts/wrap.py", ReachReason.PROGRAM),
        ("term", "system/apps/term", ReachReason.OWN_TREE),
    }
    commit_changes(
        workspace,
        {
            "system/apps/term/pyproject.toml": '[project]\nname = "term"\ndependencies = ["corelib"]\n\n'
            '[project.scripts]\npty-serve = "term.pty:main"\n'
        },
        "term imports corelib",
    )
    assert ("pty", "system/libs/corelib", ReachReason.PYTHON_DEPENDENCY) in _reached(
        workspace, ["system/libs/corelib"]
    )


def test_an_app_is_reached_through_the_code_a_shell_script_in_its_program_runs(workspace: Path) -> None:
    """app-install writes a user app's program as one ``bash -c`` script chaining its setup steps
    and its server, so what that script runs reaches the app as its command's own words do, a
    file named through ``./`` as itself."""
    write_app_manifest(workspace, "board", _critical_manifest("board"), is_icon_written=True)
    write_repo_file(
        workspace,
        "system/supervisord.conf.d/board.conf",
        "[program:board]\ncommand=python3 system/scripts/wrap.py board bash -c "
        '"python3 ./system/scripts/link.py ensure && exec .venv/bin/pty-serve --port 2"\n',
    )
    write_repo_file(workspace, "system/scripts/link.py", "")

    assert {
        (source, reason)
        for app, source, reason in _reached(workspace, ["system/scripts", "system/apps/term"])
        if app == "board"
    } == {
        ("system/scripts/wrap.py", ReachReason.PROGRAM),
        ("system/scripts/link.py", ReachReason.PROGRAM),
        ("system/apps/term", ReachReason.PROGRAM),
    }


def test_a_program_word_too_long_to_be_a_file_name_names_no_file(workspace: Path) -> None:
    """A word past the file-name limit (an inline ``python3 -c`` body, say) is not a path, so the
    files the rest of the command names still reach the app."""
    inline_code = "VALUE=" + "1" * 300
    write_app_manifest(workspace, "board", _critical_manifest("board"), is_icon_written=True)
    write_repo_file(
        workspace,
        "system/supervisord.conf.d/board.conf",
        f"[program:board]\ncommand=bash -c \"python3 -c '{inline_code}' && exec python3 system/scripts/link.py\"\n",
    )
    write_repo_file(workspace, "system/scripts/link.py", "")

    assert ("board", "system/scripts/link.py", ReachReason.PROGRAM) in _reached(workspace, ["system/scripts"])


def test_a_directory_path_reaches_every_source_inside_it(workspace: Path) -> None:
    assert {(app, source) for app, source, _ in _reached(workspace, ["system/libs/"])} == {
        ("chat", "system/libs/corelib"),
        ("chat", "system/libs/midlib"),
        ("chat", "system/libs/ui"),
        ("chat", "system/libs/voice"),
        ("shell", "system/libs/corelib"),
        ("shell", "system/libs/ui"),
    }


@pytest.mark.parametrize(
    ("manifest", "error"),
    [
        (b'name = "broken"\ncritical = true\n', "critical = true but does not load"),
        (b"name = \ncritical = true\n", "cannot tell whether .* is critical"),
        (b'name = "broken\xff"\ncritical = true\n', "cannot tell whether .* is critical"),
    ],
    ids=["critical-but-invalid", "not-toml", "not-utf-8"],
)
def test_a_manifest_that_might_be_critical_but_does_not_load_fails_the_reach(
    workspace: Path, manifest: bytes, error: str
) -> None:
    write_app_manifest(workspace, "broken", "", is_icon_written=False).write_bytes(manifest)

    with pytest.raises(CriticalReachError, match=error):
        find_critical_reach(workspace, ["system/libs/corelib"])


def test_the_command_prints_the_reach_of_a_diff_and_nothing_for_a_change_that_reaches_no_critical_app(
    workspace: Path,
) -> None:
    base = run_git(workspace, ("rev-parse", "HEAD")).strip()
    commit_changes(
        workspace,
        {"system/libs/midlib/src/midlib/core.py": "VALUE = 2\n", "system/apps/notes/src/notes/core.py": "X = 1\n"},
        "change midlib and notes",
    )

    reached = CliRunner().invoke(
        app_manifest_cli, ["critical-reach", "--repo-root", str(workspace), "--diff-base", base]
    )
    unreached = CliRunner().invoke(
        app_manifest_cli, ["critical-reach", "--repo-root", str(workspace), "system/apps/notes", "system/libs/devlib"]
    )

    assert reached.exit_code == 0, reached.output
    assert reached.output == "chat <- system/libs/midlib (python dependency)\n"
    assert unreached.exit_code == 0, unreached.output
    assert unreached.output == ""


def test_the_command_diffs_the_diff_ref_rather_than_the_checkout_it_judges_by(workspace: Path) -> None:
    """The careful flow's freshness check judges by the worker's checkout what the served branch
    changed, so the diffed ref is not the checkout's HEAD."""
    base = run_git(workspace, ("rev-parse", "HEAD")).strip()
    run_git(workspace, ("checkout", "-q", "-b", "served"))
    commit_changes(workspace, {"system/libs/midlib/src/midlib/core.py": "VALUE = 2\n"}, "served changes midlib")
    run_git(workspace, ("checkout", "-q", "main"))
    commit_changes(workspace, {"system/apps/notes/src/notes/core.py": "X = 1\n"}, "worker changes notes")
    arguments = ["critical-reach", "--repo-root", str(workspace), "--diff-base", base]

    served = CliRunner().invoke(app_manifest_cli, [*arguments, "--diff-ref", "served"])
    own = CliRunner().invoke(app_manifest_cli, arguments)

    assert served.exit_code == 0, served.output
    assert served.output == "chat <- system/libs/midlib (python dependency)\n"
    assert own.exit_code == 0, own.output
    assert own.output == ""


def test_the_command_fails_on_a_path_that_is_not_repo_root_relative(workspace: Path) -> None:
    """An absolute path would match no source and read as reaching nothing, so it fails instead."""
    absolute = CliRunner().invoke(
        app_manifest_cli,
        ["critical-reach", "--repo-root", str(workspace), str(workspace / "system/apps/chat/src")],
    )
    relative = CliRunner().invoke(
        app_manifest_cli, ["critical-reach", "--repo-root", str(workspace), "./system/apps/chat/src/"]
    )

    assert absolute.exit_code != 0
    assert "must be relative to the repo root" in absolute.output
    assert relative.exit_code == 0, relative.output
    assert relative.output == "chat <- system/apps/chat (own tree)\n"
