"""Tests for converting an old-layout user package to a standalone project.

The fixture is a workspace as an update leaves it: upstream's root members name only the
built-in library, while the user's app (``widget``) still leans on the root workspace -- no
lock of its own, its shared library through the root's ``{ workspace = true }`` source, and
a program running it from the root venv. Locks are real (``uv lock``, offline: the fixture
has only path dependencies); syncing and the uv cache are stood in for.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tomllib
from collections.abc import Sequence
from pathlib import Path

import pytest

from update_self_skill import user_package_migration as migration
from update_self_skill import user_packages

_OLD_PROGRAM = (
    "python3 system/services/oom_priority/bin/oom_tag_service.py user bash -c "
    '"python3 system/scripts/forward_port.py --manifest system/apps/widget/app.toml'
    ' --url http://localhost:8091 && exec .venv/bin/widget-app"'
)


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def _root_pyproject(members: Sequence[str]) -> str:
    listed = ", ".join(f'"{member}"' for member in members)
    return f"""[project]
name = "workspace"
version = "0.1.0"
requires-python = ">=3.12"
dependencies = [
    "applib",
    # the user's app, from before user packages were standalone
    "widget",
]

[tool.uv.workspace]
members = [{listed}]

[tool.uv.sources]
applib = {{ workspace = true }}
widget = {{ workspace = true }}
"""


class _Uv:
    """Runs ``uv lock`` and git for real (offline); answers ``uv cache dir``; records the rest."""

    def __init__(self, cache_dir: Path) -> None:
        self.cache_dir = cache_dir
        self.calls: list[list[str]] = []

    def __call__(self, command: Sequence[str], cwd: Path) -> migration.Completed:
        argv = list(command)
        self.calls.append(argv)
        if argv == ["uv", "cache", "dir"]:
            return migration.Completed(0, f"{self.cache_dir}\n", "")
        if argv[:2] == ["uv", "lock"] or argv[0] == "git":
            result = subprocess.run(
                argv,
                cwd=cwd,
                capture_output=True,
                text=True,
                env={**os.environ, "UV_OFFLINE": "1"},
            )
            return migration.Completed(result.returncode, result.stdout, result.stderr)
        return migration.Completed(0, "", "")


class _CannedLock:
    """Answers every command with ``result``, recording the package each ``uv lock`` names."""

    def __init__(self, result: migration.Completed) -> None:
        self.result = result
        self.locked: list[str] = []

    def __call__(self, command: Sequence[str], cwd: Path) -> migration.Completed:
        self.locked.append(command[3])
        return self.result


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    root = tmp_path / "workspace"
    _write(
        root / "system/libs/applib/pyproject.toml",
        '[project]\nname = "applib"\nversion = "0.1.0"\nrequires-python = ">=3.12"\n',
    )
    _write(
        root / "system/apps/widget/pyproject.toml",
        '[project]\nname = "widget"\nversion = "0.1.0"\nrequires-python = ">=3.12"\n'
        'dependencies = ["applib"]\n\n[project.scripts]\nwidget-app = "widget.runner:main"\n',
    )
    _write(
        root / user_packages.SUPERVISORD_DROPIN_DIR / "widget.conf",
        f"[program:widget]\ncommand={_OLD_PROGRAM}\ndirectory=/home/user/workspace\n",
    )
    _write(
        root / ".agents/skills/report/SKILL.md",
        "Run `uv run --no-sync widget-app --report` for today's numbers.\n",
    )
    # The lock the app ran on: the old layout, where the globs made it a member.
    _write(root / "pyproject.toml", _root_pyproject(["system/libs/*", "system/apps/*"]))
    locked = subprocess.run(
        ["uv", "lock"],
        cwd=root,
        capture_output=True,
        text=True,
        env={**os.environ, "UV_OFFLINE": "1"},
    )
    assert locked.returncode == 0, locked.stderr
    shutil.copy(root / "uv.lock", tmp_path / "pre-merge.lock")
    # The update's merge: upstream's explicit members.
    _write(root / "pyproject.toml", _root_pyproject(["system/libs/applib"]))
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    subprocess.run(["git", "add", "-A"], cwd=root, check=True)
    return root


def test_migrate_converts_an_old_layout_app_to_a_standalone_project(
    workspace: Path, tmp_path: Path
) -> None:
    uv = _Uv(tmp_path / "cache" / "uv")
    assert user_packages.standalone_problems(workspace, "system/apps/widget")

    code = migration.main(
        [
            "--repo-root",
            str(workspace),
            "migrate",
            "system/apps/widget",
            "--shared-lock",
            str(tmp_path / "pre-merge.lock"),
        ],
        run=uv,
    )

    assert code == 0
    app = workspace / "system/apps/widget"
    pyproject = tomllib.loads((app / "pyproject.toml").read_text())
    assert pyproject["tool"]["uv"]["sources"] == {
        "applib": {"path": "../../libs/applib", "editable": True}
    }
    root = tomllib.loads((workspace / "pyproject.toml").read_text())
    assert root["project"]["dependencies"] == ["applib"]
    assert root["tool"]["uv"]["sources"] == {"applib": {"workspace": True}}
    # Its own lock, locked for real from the seed, and current.
    lock = tomllib.loads((app / "uv.lock").read_text())
    assert {package["name"] for package in lock["package"]} >= {"widget", "applib"}
    check = subprocess.run(
        ["uv", "lock", "--check", "--project", "system/apps/widget"],
        cwd=workspace,
        capture_output=True,
        text=True,
        env={**os.environ, "UV_OFFLINE": "1"},
    )
    assert check.returncode == 0, check.stderr
    # The program and the one-off now run it from its own project.
    assert user_packages.standalone_problems(workspace, "system/apps/widget") == []
    assert (workspace / ".agents/skills/report/SKILL.md").read_text() == (
        "Run `uv run --no-sync --project system/apps/widget widget-app --report` for today's numbers.\n"
    )
    assert (app / ".venv").is_symlink()
    assert ["uv", "sync", "--locked", "--project", "system/apps/widget"] in uv.calls


class _UvWhoseSyncFails(_Uv):
    """``_Uv``, but the package's ``uv sync`` (the migration's last step) fails."""

    def __call__(self, command: Sequence[str], cwd: Path) -> migration.Completed:
        if list(command)[:2] == ["uv", "sync"]:
            self.calls.append(list(command))
            return migration.Completed(1, "", "error: network unreachable")
        return super().__call__(command, cwd)


class _UvWhoseSyncCannotStart(_Uv):
    """``_Uv``, but the package's ``uv sync`` cannot be started at all."""

    def __call__(self, command: Sequence[str], cwd: Path) -> migration.Completed:
        if list(command)[:2] == ["uv", "sync"]:
            self.calls.append(list(command))
            raise FileNotFoundError(2, "No such file or directory", "uv")
        return super().__call__(command, cwd)


@pytest.mark.parametrize(
    ("uv_class", "reason"),
    [
        (_UvWhoseSyncFails, "network unreachable"),
        (_UvWhoseSyncCannotStart, "No such file or directory"),
    ],
    ids=["sync-failed", "sync-cannot-start"],
)
def test_a_migration_that_fails_part_way_puts_every_file_back(
    workspace: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    uv_class: type[_Uv],
    reason: str,
) -> None:
    # convert-packages migrates each package in-process, so a failure that is not the
    # migration's own still has to come back as 1 for it to go on to the next package.
    written = [
        workspace / "pyproject.toml",
        workspace / "uv.lock",
        workspace / "system/apps/widget/pyproject.toml",
        workspace / user_packages.SUPERVISORD_DROPIN_DIR / "widget.conf",
        workspace / ".agents/skills/report/SKILL.md",
    ]
    before = {path: path.read_bytes() for path in written}
    uv = uv_class(tmp_path / "cache" / "uv")

    code = migration.main(
        [
            "--repo-root",
            str(workspace),
            "migrate",
            "system/apps/widget",
            "--shared-lock",
            str(tmp_path / "pre-merge.lock"),
        ],
        run=uv,
    )

    assert code == 1
    assert reason in capsys.readouterr().err
    # It got as far as relocking the root before the sync failed.
    assert ["uv", "lock"] in uv.calls
    assert {path: path.read_bytes() for path in written} == before
    assert not (workspace / "system/apps/widget/uv.lock").exists()
    # So a second run migrates it rather than calling it standalone already.
    assert user_packages.standalone_problems(workspace, "system/apps/widget")


def test_a_uv_run_program_line_ends_standalone_and_its_comment_names_the_project(
    workspace: Path, tmp_path: Path
) -> None:
    # The drop-in is both a program and an agent-facing file: its command line and its
    # comment are each rewritten, the one-off rewrite on top of the program's.
    conf = workspace / user_packages.SUPERVISORD_DROPIN_DIR / "widget.conf"
    conf.write_text(
        "# Check it with `uv run --no-sync widget-app --report`.\n"
        "[program:widget]\n"
        "command=python3 system/services/oom_priority/bin/oom_tag_service.py user"
        " uv run widget-app --port 9\n"
    )

    code = migration.main(
        [
            "--repo-root",
            str(workspace),
            "migrate",
            "system/apps/widget",
            "--shared-lock",
            str(tmp_path / "pre-merge.lock"),
        ],
        run=_Uv(tmp_path / "cache" / "uv"),
    )

    assert code == 0
    assert user_packages.standalone_problems(workspace, "system/apps/widget") == []
    assert conf.read_text().splitlines()[0] == (
        "# Check it with `uv run --no-sync --project system/apps/widget widget-app --report`."
    )


def test_the_root_changelogs_keep_a_one_off_as_it_was_written(
    workspace: Path, tmp_path: Path
) -> None:
    released = (
        "- Added: `uv run --no-sync widget-app --report` prints today's numbers.\n"
    )
    changelogs = [
        _write(workspace / name, released)
        for name in ("CHANGELOG.md", "UNABRIDGED_CHANGELOG.md")
    ]
    subprocess.run(["git", "add", "-A"], cwd=workspace, check=True)

    code = migration.main(
        [
            "--repo-root",
            str(workspace),
            "migrate",
            "system/apps/widget",
            "--shared-lock",
            str(tmp_path / "pre-merge.lock"),
        ],
        run=_Uv(tmp_path / "cache" / "uv"),
    )

    assert code == 0
    assert [path.read_text() for path in changelogs] == [released, released]
    # The same one-off in a skill is rewritten, so the changelogs were skipped, not missed.
    assert (
        "--project system/apps/widget widget-app"
        in (workspace / ".agents/skills/report/SKILL.md").read_text()
    )


def test_a_dry_run_says_what_it_would_change_and_changes_nothing(
    workspace: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    before = {
        path: path.read_text()
        for path in workspace.rglob("*")
        if path.is_file() and ".git" not in path.parts
    }

    code = migration.main(
        ["--repo-root", str(workspace), "migrate", "system/apps/widget", "--dry-run"],
        run=_Uv(tmp_path / "cache" / "uv"),
    )

    assert code == 0
    out = capsys.readouterr().out
    assert "`applib` becomes an editable path source (../../libs/applib)" in out
    assert "`widget` leaves the root pyproject's dependencies and sources" in out
    assert "rewrites system/supervisord.conf.d/widget.conf" in out
    assert "rewrites .agents/skills/report/SKILL.md" in out
    after = {
        path: path.read_text()
        for path in workspace.rglob("*")
        if path.is_file() and ".git" not in path.parts
    }
    assert after == before


@pytest.mark.parametrize(
    "command",
    [
        "python3 system/services/oom_priority/bin/oom_tag_service.py user .venv/bin/widget-app",
        "python3 system/services/oom_priority/bin/oom_tag_service.py user uv run widget-app --port 9",
        _OLD_PROGRAM,
        'bash -c "uv sync --all-packages --frozen && exec nice -n 5 .venv/bin/widget-app"',
        'bash -c "exec python3 system/scripts/with_secrets.py data/.secrets/w.env -- .venv/bin/widget-app"',
        'dash -c "uv sync --all-packages --frozen && exec .venv/bin/widget-app"',
    ],
)
def test_every_old_program_form_becomes_one_the_standalone_check_accepts(
    command: str,
) -> None:
    rewritten = migration._program_rewrite(
        command, "system/apps/widget", ["widget-app"]
    )

    assert rewritten is not None
    assert (
        user_packages.program_problems(rewritten, "system/apps/widget", ["widget-app"])
        == []
    )
    # Whatever wrapped it before still wraps it.
    for kept in (
        "oom_tag_service.py user",
        "forward_port.py",
        "with_secrets.py",
        "nice -n 5",
        "--port 9",
    ):
        if kept in command:
            assert kept in rewritten


@pytest.mark.parametrize(
    "run",
    [
        "uv run widget-app --port 9",
        "uv run --package widget --frozen widget-app --port 9",
        "uv run --with flask --python 3.12 widget-app --port 9",
        'bash -c "exec uv run --frozen widget-app --port 9"',
    ],
)
def test_a_uv_run_becomes_an_exec_of_the_script_with_none_of_uvs_options(
    run: str,
) -> None:
    # The standalone check accepts a line whose exec still carries a stray option value
    # (`exec widget .../widget-app`), so the exec step itself is what has to be right.
    rewritten = migration._program_rewrite(
        f"python3 system/services/oom_priority/bin/oom_tag_service.py user {run}",
        "system/apps/widget",
        ["widget-app"],
    )

    assert rewritten is not None
    assert user_packages.command_steps(rewritten)[-1] == [
        "exec",
        "system/apps/widget/.venv/bin/widget-app",
        "--port",
        "9",
    ]


def test_an_older_scaffolds_registration_by_name_is_kept_as_written() -> None:
    # Those scaffolds named the console script after the app, and passed that name to the
    # registration step too.
    registration = (
        "python3 system/scripts/forward_port.py --url http://localhost:8091"
        " --name widget-app --program widget-app"
    )
    rewritten = migration._program_rewrite(
        "python3 system/services/oom_priority/bin/oom_tag_service.py user bash -c "
        f'"{registration} && uv run widget-app"',
        "system/apps/widget",
        ["widget-app"],
    )

    assert rewritten is not None
    steps = user_packages.command_steps(rewritten)
    assert steps[-2:] == [
        registration.split(),
        ["exec", "system/apps/widget/.venv/bin/widget-app"],
    ]
    assert (
        user_packages.program_problems(rewritten, "system/apps/widget", ["widget-app"])
        == []
    )


def test_a_wrapper_before_a_uv_run_stays_while_the_uv_run_goes() -> None:
    rewritten = migration._program_rewrite(
        'bash -c "exec nice -n 5 uv run --package widget widget-app"',
        "system/apps/widget",
        ["widget-app"],
    )

    assert rewritten is not None
    assert user_packages.command_steps(rewritten)[-1] == [
        "exec",
        "nice",
        "-n",
        "5",
        "system/apps/widget/.venv/bin/widget-app",
    ]


@pytest.mark.parametrize(
    "step",
    ["PORT=9 exec widget-app", "PORT=9 widget-app", "PORT=9 uv run widget-app"],
)
def test_a_steps_variable_assignment_stays_in_front_of_its_exec(step: str) -> None:
    # `exec PORT=9 ...` would exec a command named `PORT=9`, and the app never starts.
    rewritten = migration._program_rewrite(
        f'bash -c "{step}"', "system/apps/widget", ["widget-app"]
    )

    assert rewritten is not None
    assert user_packages.command_steps(rewritten)[-1] == [
        "PORT=9",
        "exec",
        "system/apps/widget/.venv/bin/widget-app",
    ]


def test_a_programs_shell_steps_keep_their_expansions_redirections_and_operators() -> (
    None
):
    # Modelled on the built-in agent-observer program: a step that may fail with a warning,
    # then the app. Every step but the sync and the app's own is kept as written.
    command = (
        "python3 system/services/oom_priority/bin/oom_tag_service.py user bash -c "
        '"mkdir -p \\"$WIDGET_DIR\\" 2>/dev/null || echo \'no dir\' >&2; '
        'uv sync --all-packages --frozen && exec .venv/bin/widget-app --port $WIDGET_PORT"'
    )

    rewritten = migration._program_rewrite(
        command, "system/apps/widget", ["widget-app"]
    )

    assert rewritten is not None
    words = user_packages.split_words(rewritten)
    assert words[: words.index("bash")] == user_packages.split_words(command)[:3]
    assert words[words.index("-c") + 1] == (
        "python3 system/scripts/workspace_bare_scripts/venv_links.py ensure-project system/apps/widget"
        " && uv sync --locked --project system/apps/widget"
        " && { mkdir -p \"$WIDGET_DIR\" 2>/dev/null || echo 'no dir' >&2;"
        " exec system/apps/widget/.venv/bin/widget-app --port $WIDGET_PORT; }"
    )
    assert (
        user_packages.program_problems(rewritten, "system/apps/widget", ["widget-app"])
        == []
    )


@pytest.mark.parametrize(
    ("script", "expected"),
    [
        (
            "widget-app || sleep 5",
            "{ system/apps/widget/.venv/bin/widget-app || sleep 5; }",
        ),
        (
            "widget-app; echo done",
            "{ system/apps/widget/.venv/bin/widget-app; echo done; }",
        ),
    ],
)
def test_a_script_with_steps_after_it_is_not_execd(script: str, expected: str) -> None:
    # exec would replace the shell, and the steps after the script would never run.
    rewritten = migration._program_rewrite(
        f'bash -c "{script}"', "system/apps/widget", ["widget-app"]
    )

    assert rewritten is not None
    words = user_packages.split_words(rewritten)
    assert words[words.index("-c") + 1].endswith(f" && {expected}")
    assert (
        user_packages.program_problems(rewritten, "system/apps/widget", ["widget-app"])
        == []
    )


@pytest.mark.parametrize(
    ("shell", "flag"), [("bash", "-lc"), ("dash", "-c"), ("/bin/zsh", "-c")]
)
def test_a_program_keeps_the_shell_it_ran_under(shell: str, flag: str) -> None:
    # A login shell sources the profile the program's environment comes from.
    rewritten = migration._program_rewrite(
        f'{shell} {flag} "source ~/.profile && exec widget-app"',
        "system/apps/widget",
        ["widget-app"],
    )

    assert rewritten is not None
    assert user_packages.split_words(rewritten)[:2] == [shell, flag]
    assert (
        user_packages.program_problems(rewritten, "system/apps/widget", ["widget-app"])
        == []
    )


def test_a_program_that_runs_another_packages_script_is_left_alone() -> None:
    assert (
        migration._program_rewrite(
            "python3 system/services/oom_priority/bin/oom_tag_service.py chat .venv/bin/chat-app",
            "system/apps/widget",
            ["widget-app"],
        )
        is None
    )


def test_a_program_that_changes_directory_before_its_script_is_left_for_a_hand_rewrite() -> (
    None
):
    # The exec's venv path is repo-relative, so after the `cd` it would name nothing.
    assert (
        migration._program_rewrite(
            'bash -c "cd system/apps/widget && exec uv run widget-app"',
            "system/apps/widget",
            ["widget-app"],
        )
        is None
    )


def test_relock_holds_a_directly_declared_root_pinned_package_to_the_root_pin(
    tmp_path: Path,
) -> None:
    root = tmp_path / "workspace"
    _write(
        root / "pyproject.toml",
        "[tool.uv.workspace]\nmembers = []\n\n[tool.uv.sources]\n"
        'imbue-mngr = { git = "https://github.com/imbue-ai/mngr", rev = "abc123", subdirectory = "libs/mngr" }\n',
    )
    app = root / "system/apps/widget"
    _write(
        app / "pyproject.toml",
        '[project]\nname = "widget"\ndependencies = ["imbue-mngr", "flask"]\n',
    )
    # Locked with no source of its own, it took imbue-mngr from the index.
    _write(
        app / "uv.lock",
        '[[package]]\nname = "imbue-mngr"\nversion = "0.2.0"\nsource = { registry = "https://pypi.org/simple" }\n',
    )
    locks: list[str] = []

    def run(command: Sequence[str], cwd: Path) -> migration.Completed:
        locks.append(" ".join(command))
        return migration.Completed(0, "", "")

    pinned = migration.align_pins(root, "system/apps/widget", run)

    assert pinned == ["imbue-mngr"]
    sources = tomllib.loads((app / "pyproject.toml").read_text())["tool"]["uv"][
        "sources"
    ]
    assert sources == {
        "imbue-mngr": {
            "git": "https://github.com/imbue-ai/mngr",
            "rev": "abc123",
            "subdirectory": "libs/mngr",
        }
    }
    assert locks == ["uv lock --project system/apps/widget"]


def test_relock_writes_its_pins_above_the_comment_that_heads_the_next_table(
    tmp_path: Path,
) -> None:
    root = tmp_path / "workspace"
    _write(
        root / "pyproject.toml",
        "[tool.uv.workspace]\nmembers = []\n\n[tool.uv.sources]\n"
        'imbue-mngr = { git = "https://github.com/imbue-ai/mngr", rev = "new", subdirectory = "libs/mngr" }\n'
        'imbue-common = { git = "https://github.com/imbue-ai/mngr", rev = "new", subdirectory = "libs/imbue_common" }\n',
    )
    app = root / "system/apps/widget"
    _write(
        app / "pyproject.toml",
        '[project]\nname = "widget"\ndependencies = ["imbue-mngr", "imbue-common"]\n\n'
        "[tool.uv.sources]\n"
        'imbue-mngr = { git = "https://github.com/imbue-ai/mngr", rev = "old", subdirectory = "libs/mngr" }\n\n'
        + migration._TY_PROJECT_TABLE,
    )
    _write(app / "uv.lock", "")

    migration.align_pins(
        root, "system/apps/widget", lambda command, cwd: migration.Completed(0, "", "")
    )

    assert (app / "pyproject.toml").read_text() == (
        '[project]\nname = "widget"\ndependencies = ["imbue-mngr", "imbue-common"]\n\n'
        "[tool.uv.sources]\n"
        'imbue-common = { git = "https://github.com/imbue-ai/mngr", rev = "new", subdirectory = "libs/imbue_common" }\n'
        'imbue-mngr = { git = "https://github.com/imbue-ai/mngr", rev = "new", subdirectory = "libs/mngr" }\n\n'
        + migration._TY_PROJECT_TABLE
    )


def _git(*argv: str, cwd: Path) -> str:
    return subprocess.run(
        ["git", "-c", "user.email=t@example.com", "-c", "user.name=t", *argv],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def _common_repo(tmp_path: Path) -> tuple[str, str, str]:
    """A local git repository of ``imbue-common`` at two commits: its URL, the older rev
    (an earlier update's pin) and the newer one (the root's pin after this update)."""
    repo = tmp_path / "imbue-common"
    _write(
        repo / "pyproject.toml",
        '[project]\nname = "imbue-common"\nversion = "0.1.0"\nrequires-python = ">=3.12"\n\n'
        '[build-system]\nrequires = ["hatchling"]\nbuild-backend = "hatchling.build"\n\n'
        '[tool.hatch.build.targets.wheel]\npackages = ["src/imbue_common"]\n',
    )
    _write(repo / "src/imbue_common/__init__.py", "")
    _git("init", "-q", cwd=repo)
    _git("add", "-A", cwd=repo)
    _git("commit", "-qm", "first", cwd=repo)
    older = _git("rev-parse", "HEAD", cwd=repo)
    _write(repo / "NOTES", "second\n")
    _git("add", "-A", cwd=repo)
    _git("commit", "-qm", "second", cwd=repo)
    return f"file://{repo}", older, _git("rev-parse", "HEAD", cwd=repo)


def _pinned_workspace(tmp_path: Path) -> tuple[Path, str, str]:
    """A workspace whose root pins ``imbue-common`` at the newer rev, with a built-in library
    (``applib``) that takes it from the root's source; returns it, the URL and the older rev."""
    url, older, newer = _common_repo(tmp_path)
    root = tmp_path / "workspace"
    _write(
        root / "pyproject.toml",
        '[project]\nname = "workspace"\nversion = "0.1.0"\nrequires-python = ">=3.12"\n\n'
        '[tool.uv.workspace]\nmembers = ["system/libs/applib"]\n\n[tool.uv.sources]\n'
        f'imbue-common = {{ git = "{url}", rev = "{newer}" }}\n',
    )
    _write(
        root / "system/libs/applib/pyproject.toml",
        '[project]\nname = "applib"\nversion = "0.1.0"\nrequires-python = ">=3.12"\n'
        'dependencies = ["imbue-common"]\n',
    )
    return root, url, older


def _user_package(
    root: Path,
    relative: str,
    name: str,
    dependencies: dict[str, str],
    own_pin: str | None,
) -> Path:
    """A standalone user package taking ``dependencies`` (name: directory) by path, and
    ``imbue-common`` from its own git source at ``own_pin`` when one is given."""
    package_dir = root / relative
    requirements = [*dependencies, *(["imbue-common"] if own_pin else [])]
    sources = "".join(
        f'{dependency} = {{ path = "{os.path.relpath(root / directory, package_dir)}", editable = true }}\n'
        for dependency, directory in dependencies.items()
    )
    if own_pin:
        sources += own_pin
    listed = ", ".join(f'"{requirement}"' for requirement in requirements)
    _write(
        package_dir / "pyproject.toml",
        f'[project]\nname = "{name}"\nversion = "0.1.0"\nrequires-python = ">=3.12"\n'
        f"dependencies = [{listed}]\n\n[tool.uv.sources]\n{sources}",
    )
    return package_dir


def test_relock_moves_a_packages_own_stale_pin_to_the_roots_before_it_locks(
    tmp_path: Path,
) -> None:
    # The package's own pin stays at its rev while the root's moves on, and the built-in
    # library brings the root's: two URLs for one package, which uv refuses to lock.
    root, url, older = _pinned_workspace(tmp_path)
    app = _user_package(
        root,
        "system/apps/widget",
        "widget",
        {"applib": "system/libs/applib"},
        f'imbue-common = {{ git = "{url}", rev = "{older}" }}\n',
    )
    root_source = tomllib.loads((root / "pyproject.toml").read_text())["tool"]["uv"][
        "sources"
    ]["imbue-common"]

    code = migration.main(
        ["--repo-root", str(root), "relock", "system/apps/widget"],
        run=_Uv(tmp_path / "cache" / "uv"),
    )

    assert code == 0
    sources = tomllib.loads((app / "pyproject.toml").read_text())["tool"]["uv"][
        "sources"
    ]
    assert sources["imbue-common"] == root_source
    assert (app / "uv.lock").is_file()


def test_relock_all_relocks_a_user_library_before_the_app_that_takes_it(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # The stale pin is the library's: the app has none of its own, so relocking the app
    # before the library fails however the app's own sources are aligned.
    root, url, older = _pinned_workspace(tmp_path)
    _user_package(
        root,
        "system/libs/archive",
        "archive",
        {"applib": "system/libs/applib"},
        f'imbue-common = {{ git = "{url}", rev = "{older}" }}\n',
    )
    _user_package(
        root, "system/apps/widget", "widget", {"archive": "system/libs/archive"}, None
    )
    uv = _Uv(tmp_path / "cache" / "uv")

    code = migration.main(["--repo-root", str(root), "relock", "--all"], run=uv)

    assert code == 0, capsys.readouterr().err
    locks = [call[3] for call in uv.calls if call[:3] == ["uv", "lock", "--project"]]
    assert locks.index("system/libs/archive") < locks.index("system/apps/widget")
    assert (root / "system/apps/widget/uv.lock").is_file()


def test_a_relock_whose_lock_fails_leaves_the_packages_pyproject_as_it_was(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # A rerun once the cause is fixed moves the stale pin again, so it reports the
    # pyproject it changed for the commit beside the new lock.
    root, url, older = _pinned_workspace(tmp_path)
    app = _user_package(
        root,
        "system/apps/widget",
        "widget",
        {"applib": "system/libs/applib"},
        f'imbue-common = {{ git = "{url}", rev = "{older}" }}\n',
    )
    before = (app / "pyproject.toml").read_text()

    code = migration.main(
        ["--repo-root", str(root), "relock", "system/apps/widget"],
        run=_CannedLock(migration.Completed(1, "", "no solution found")),
    )

    assert code == 1
    assert "no solution found" in capsys.readouterr().err
    assert (app / "pyproject.toml").read_text() == before


def test_relock_all_skips_a_package_whose_library_did_not_relock(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root, _url, _older = _pinned_workspace(tmp_path)
    _user_package(root, "system/libs/archive", "archive", {}, None)
    _user_package(
        root, "system/apps/widget", "widget", {"archive": "system/libs/archive"}, None
    )
    run = _CannedLock(migration.Completed(1, "", "no solution found"))

    code = migration.main(["--repo-root", str(root), "relock", "--all"], run=run)

    assert code == 1
    assert run.locked == ["system/libs/archive"]
    errors = capsys.readouterr().err
    assert "system/libs/archive: error:" in errors
    assert "system/apps/widget: skipped; it takes system/libs/archive" in errors


def test_relock_all_reports_a_user_pyproject_that_does_not_parse_as_an_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root, _url, _older = _pinned_workspace(tmp_path)
    _write(root / "system/apps/widget/pyproject.toml", "[project\n")
    run = _CannedLock(migration.Completed(0, "", ""))

    code = migration.main(["--repo-root", str(root), "relock", "--all"], run=run)

    assert code == 1
    assert run.locked == []
    assert "error: " in capsys.readouterr().err


def test_relock_of_a_path_with_no_package_is_an_error_not_a_traceback(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root, _url, _older = _pinned_workspace(tmp_path)
    run = _CannedLock(migration.Completed(0, "", ""))

    code = migration.main(
        ["--repo-root", str(root), "relock", "system/apps/missing"], run=run
    )

    assert code == 1
    assert run.locked == []
    assert "error: " in capsys.readouterr().err


def test_a_package_that_is_still_a_root_member_is_refused(tmp_path: Path) -> None:
    root = tmp_path / "workspace"
    _write(
        root / "pyproject.toml", '[tool.uv.workspace]\nmembers = ["system/apps/*"]\n'
    )
    _write(root / "system/apps/widget/pyproject.toml", '[project]\nname = "widget"\n')

    with pytest.raises(migration.MigrationError, match="root workspace member"):
        migration.plan_migration(
            root, "system/apps/widget", None, migration.run_subprocess
        )


def test_a_package_whose_pyproject_does_not_parse_is_an_error_not_a_traceback(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # convert-packages migrates each package in-process and goes on past one that
    # answers 1, so a parse failure has to come back as that answer.
    root = tmp_path / "workspace"
    _write(root / "pyproject.toml", "[tool.uv.workspace]\nmembers = []\n")
    _write(root / "system/apps/board/pyproject.toml", "[project\nname = ")
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)

    code = migration.main(
        ["--repo-root", str(root), "migrate", "system/apps/board", "--dry-run"]
    )

    assert code == 1
    assert "system/apps/board/pyproject.toml does not parse" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("test_source", "dependency"),
    [
        ("def test_runs() -> None:\n    pass\n", "pytest"),
        (
            "from imbue.imbue_common.ratchet_testing import standard_ratchet_checks as rc\n",
            "imbue-common[testing]",
        ),
    ],
)
def test_a_package_with_tests_gets_what_they_run_with_and_its_own_pytest_root(
    workspace: Path, test_source: str, dependency: str
) -> None:
    _write(workspace / "system/apps/widget/src/widget/runner_test.py", test_source)

    plan = migration.plan_migration(
        workspace, "system/apps/widget", None, migration.run_subprocess
    )

    pyproject = tomllib.loads(plan.package_text)
    assert pyproject["dependency-groups"]["dev"] == [dependency]
    assert pyproject["tool"]["pytest"]["ini_options"] == {"testpaths": ["."]}


_ROOT_ONLY_MODULE = ".agents/skills/report/python/report.py"


def _ty_checked_files(project_dir: Path) -> set[str]:
    """The files ``ty check`` reports on, run from ``project_dir`` the way an app's own type check is."""
    result = subprocess.run(
        [
            str(Path(sys.executable).parent / "ty"),
            "check",
            "--output-format",
            "concise",
        ],
        cwd=project_dir,
        capture_output=True,
        text=True,
        check=False,
    )
    # 0 or 1 means ty checked; anything else (a config it cannot read) reports no files at all.
    assert result.returncode in (0, 1), result.stdout + result.stderr
    return {
        line.split(":")[0] for line in result.stdout.splitlines() if "error[" in line
    }


def test_a_package_that_type_checks_itself_gets_ty_at_the_roots_pin_and_its_own_ty_project(
    workspace: Path,
) -> None:
    # The root project checks the workspace's skills against the root venv; from an app's
    # directory and venv their imports cannot resolve, so the app's check must not reach them.
    root_pyproject = workspace / "pyproject.toml"
    root_pyproject.write_text(
        root_pyproject.read_text()
        + '\n[dependency-groups]\ndev = ["ty==0.0.85"]\n\n[tool.ty.src]\ninclude = [".agents"]\n'
    )
    _write(workspace / _ROOT_ONLY_MODULE, "import only_in_the_root_venv\n")
    app = workspace / "system/apps/widget"
    _write(app / "src/widget/runner.py", "def main() -> None:\n    pass\n")
    _write(
        app / "test_widget_ratchets.py",
        "from pathlib import Path\n\n"
        "from imbue.imbue_common.ratchet_testing.ratchets import check_no_type_errors\n\n\n"
        "def test_no_type_errors() -> None:\n"
        "    check_no_type_errors(Path(__file__).parent)\n",
    )
    assert any(path.endswith(_ROOT_ONLY_MODULE) for path in _ty_checked_files(app))

    plan = migration.plan_migration(
        workspace, "system/apps/widget", None, migration.run_subprocess
    )
    (app / "pyproject.toml").write_text(plan.package_text)

    pyproject = tomllib.loads(plan.package_text)
    assert sorted(pyproject["dependency-groups"]["dev"]) == [
        "imbue-common[testing]",
        "ty==0.0.85",
    ]
    assert pyproject["tool"]["ty"] == {}
    assert not any(path.endswith(_ROOT_ONLY_MODULE) for path in _ty_checked_files(app))


def test_a_dev_group_written_on_one_line_comes_out_one_requirement_per_line(
    workspace: Path,
) -> None:
    root_pyproject = workspace / "pyproject.toml"
    root_pyproject.write_text(
        root_pyproject.read_text() + '\n[dependency-groups]\ndev = ["ty==0.0.85"]\n'
    )
    app = workspace / "system/apps/widget"
    pyproject_path = app / "pyproject.toml"
    pyproject_path.write_text(
        pyproject_path.read_text()
        + '\n[dependency-groups]\ndev = ["responses>=0.25"]  # the fixture server\n'
    )
    _write(
        app / "test_widget_ratchets.py",
        "from imbue.imbue_common.ratchet_testing.ratchets import check_no_type_errors\n",
    )

    plan = migration.plan_migration(
        workspace, "system/apps/widget", None, migration.run_subprocess
    )

    assert (
        "dev = [  # the fixture server\n"
        '    "ty==0.0.85",\n'
        '    "imbue-common[testing]",\n'
        '    "responses>=0.25",\n'
        "]\n"
    ) in plan.package_text


def test_a_dev_group_added_to_existing_dependency_groups_goes_above_the_next_tables_comment() -> (
    None
):
    text = (
        '[dependency-groups]\ndocs = ["mkdocs"]\n\n'
        "# The test server.\n[tool.widget]\nport = 9\n"
    )

    assert migration._add_dev_requirement(text, "pytest") == (
        '[dependency-groups]\ndocs = ["mkdocs"]\ndev = [\n    "pytest",\n]\n\n'
        "# The test server.\n[tool.widget]\nport = 9\n"
    )


def test_a_package_whose_tests_do_not_type_check_it_gets_no_ty(workspace: Path) -> None:
    _write(
        workspace / "system/apps/widget/src/widget/runner_test.py",
        "def test_runs() -> None:\n    pass\n",
    )

    plan = migration.plan_migration(
        workspace, "system/apps/widget", None, migration.run_subprocess
    )

    pyproject = tomllib.loads(plan.package_text)
    assert pyproject["dependency-groups"]["dev"] == ["pytest"]
    assert "ty" not in pyproject["tool"]


def test_a_user_package_on_a_user_lib_gets_a_path_source_to_it(tmp_path: Path) -> None:
    # The old layout's globs made the user's own lib a member too, so an app reached it
    # through a workspace source; both are user packages now.
    root = tmp_path / "workspace"
    _write(root / "pyproject.toml", "[tool.uv.workspace]\nmembers = []\n")
    _write(root / "uv.lock", "version = 1\n")
    _write(
        root / "system/libs/notes_core/pyproject.toml",
        '[project]\nname = "notes-core"\n',
    )
    _write(
        root / "system/apps/board/pyproject.toml",
        '[project]\nname = "board"\ndependencies = ["notes-core"]\n\n'
        "[tool.uv.sources]\nnotes-core = { workspace = true }\n",
    )
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)

    plan = migration.plan_migration(
        root, "system/apps/board", None, migration.run_subprocess
    )

    assert tomllib.loads(plan.package_text)["tool"]["uv"]["sources"] == {
        "notes-core": {"path": "../../libs/notes_core", "editable": True}
    }


@pytest.mark.parametrize(
    "lib_sources",
    [
        "\n[tool.uv.sources]\napp-schema = { workspace = true }\n",
        # The older scaffold's shape: no sources of its own, the root's gave it app-schema.
        "",
    ],
    ids=["own-workspace-source", "root-sources-only"],
)
def test_a_package_on_a_user_lib_not_converted_yet_is_refused_before_anything_is_written(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], lib_sources: str
) -> None:
    # uv cannot lock a path dependency that still takes code from the workspace, so the
    # lib has to go first; refusing in the plan keeps the app from being half-migrated.
    root = tmp_path / "workspace"
    _write(root / "pyproject.toml", "[tool.uv.workspace]\nmembers = []\n")
    _write(root / "uv.lock", "version = 1\n")
    _write(
        root / "system/libs/notes_core/pyproject.toml",
        '[project]\nname = "notes-core"\ndependencies = ["app-schema"]\n' + lib_sources,
    )
    board = _write(
        root / "system/apps/board/pyproject.toml",
        '[project]\nname = "board"\ndependencies = ["notes-core"]\n\n'
        "[tool.uv.sources]\nnotes-core = { workspace = true }\n",
    )
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    before = board.read_text()

    code = migration.main(["--repo-root", str(root), "migrate", "system/apps/board"])

    assert code == 1
    assert "migrate system/libs/notes_core first" in capsys.readouterr().err
    assert board.read_text() == before
    assert not (root / "system/apps/board/uv.lock").exists()


def test_ratchet_tests_get_the_testing_extra_though_the_package_declares_imbue_common(
    workspace: Path,
) -> None:
    pyproject = workspace / "system/apps/widget/pyproject.toml"
    pyproject.write_text(
        pyproject.read_text().replace('["applib"]', '["applib", "imbue-common"]')
    )
    _write(
        workspace / "system/apps/widget/test_widget_ratchets.py",
        "from imbue.imbue_common.ratchet_testing import standard_ratchet_checks as rc\n",
    )

    plan = migration.plan_migration(
        workspace, "system/apps/widget", None, migration.run_subprocess
    )

    assert tomllib.loads(plan.package_text)["dependency-groups"]["dev"] == [
        "imbue-common[testing]"
    ]


def test_a_package_below_the_workspaces_python_floor_is_raised_to_it(
    workspace: Path,
) -> None:
    # An older scaffold wrote >=3.11, which cannot lock standalone against libraries that
    # require the root's >=3.12; the package ran on the root's interpreter all along.
    root_pyproject = workspace / "pyproject.toml"
    root_pyproject.write_text(
        root_pyproject.read_text().replace(
            'requires-python = ">=3.12"', 'requires-python = ">=3.13"'
        )
    )
    pyproject = workspace / "system/apps/widget/pyproject.toml"
    pyproject.write_text(
        pyproject.read_text().replace(
            'requires-python = ">=3.12"', 'requires-python = ">=3.11"'
        )
    )

    plan = migration.plan_migration(
        workspace, "system/apps/widget", None, migration.run_subprocess
    )

    assert tomllib.loads(plan.package_text)["project"]["requires-python"] == ">=3.13"
    assert (
        "raises its requires-python to the workspace's floor, which its libraries need"
        in plan.notes
    )


def _give_root_a_cooldown(workspace: Path) -> None:
    root_pyproject = workspace / "pyproject.toml"
    root_pyproject.write_text(
        root_pyproject.read_text() + '\n[tool.uv]\nexclude-newer = "14 days"\n'
    )


@pytest.mark.parametrize(
    ("root_has_cooldown", "package_uv_table", "expected_uv_settings"),
    [
        (True, "", {"exclude-newer": "14 days"}),
        (
            True,
            '[tool.uv]\nrequired-version = ">=0.10"\n',
            {"required-version": ">=0.10", "exclude-newer": "14 days"},
        ),
        (True, '[tool.uv]\nexclude-newer = "7 days"\n', {"exclude-newer": "7 days"}),
        (False, "", {}),
    ],
)
def test_a_package_gets_the_roots_dependency_cooldown_unless_it_sets_its_own(
    workspace: Path,
    root_has_cooldown: bool,
    package_uv_table: str,
    expected_uv_settings: dict[str, str],
) -> None:
    if root_has_cooldown:
        _give_root_a_cooldown(workspace)
    pyproject = workspace / "system/apps/widget/pyproject.toml"
    pyproject.write_text(pyproject.read_text() + "\n" + package_uv_table)

    plan = migration.plan_migration(
        workspace, "system/apps/widget", None, migration.run_subprocess
    )

    uv_settings = tomllib.loads(plan.package_text)["tool"]["uv"]
    assert {
        key: value for key, value in uv_settings.items() if key != "sources"
    } == expected_uv_settings
    assert uv_settings["sources"] == {
        "applib": {"path": "../../libs/applib", "editable": True}
    }


def test_a_migrated_package_locks_within_the_roots_dependency_cooldown(
    workspace: Path, tmp_path: Path
) -> None:
    _give_root_a_cooldown(workspace)

    code = migration.main(
        [
            "--repo-root",
            str(workspace),
            "migrate",
            "system/apps/widget",
            "--shared-lock",
            str(tmp_path / "pre-merge.lock"),
        ],
        run=_Uv(tmp_path / "cache" / "uv"),
    )

    assert code == 0
    lock = tomllib.loads((workspace / "system/apps/widget/uv.lock").read_text())
    assert lock["options"]["exclude-newer-span"] == "P14D"
