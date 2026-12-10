from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from migrate_workspace_skill import migrate_workspace


def test_convert_packages_dry_runs_every_landed_package_that_is_not_standalone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "workspace"
    root.mkdir()
    (root / "pyproject.toml").write_text(
        '[tool.uv.workspace]\nmembers = ["system/libs/applib"]\n\n'
        "[tool.uv.sources]\napplib = { workspace = true }\n"
    )
    (root / "uv.lock").write_text("version = 1\n")
    for relative, text in (
        ("system/libs/applib", '[project]\nname = "applib"\n'),
        (
            "system/apps/landed",
            '[project]\nname = "landed"\ndependencies = ["applib"]\n',
        ),
        ("system/apps/already", '[project]\nname = "already"\n'),
    ):
        (root / relative).mkdir(parents=True)
        (root / relative / "pyproject.toml").write_text(text)
    (root / "system/apps/already/uv.lock").write_text("version = 1\n")
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    monkeypatch.chdir(root)
    landed_before = (root / "system/apps/landed/pyproject.toml").read_text()

    code = migrate_workspace.main(["convert-packages", "--dry-run"])

    out = capfd.readouterr().out
    assert code == 0
    assert "system/apps/already: already a standalone project; nothing to do" in out
    assert "`applib` becomes an editable path source (../../libs/applib)" in out
    assert (root / "system/apps/landed/pyproject.toml").read_text() == landed_before
    assert not (root / "system/apps/landed/uv.lock").exists()


def test_convert_packages_converts_a_user_lib_before_the_app_that_uses_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    # The app cannot lock on the lib until the lib is standalone, so the lib goes first.
    root = tmp_path / "workspace"
    root.mkdir()
    (root / "pyproject.toml").write_text(
        '[tool.uv.workspace]\nmembers = ["system/libs/app_schema"]\n\n'
        "[tool.uv.sources]\napp-schema = { workspace = true }\n"
    )
    (root / "uv.lock").write_text("version = 1\n")
    for relative, text in (
        ("system/libs/app_schema", '[project]\nname = "app-schema"\n'),
        (
            "system/libs/notes_core",
            '[project]\nname = "notes-core"\ndependencies = ["app-schema"]\n',
        ),
        (
            "system/apps/board",
            '[project]\nname = "board"\ndependencies = ["notes-core"]\n\n'
            "[tool.uv.sources]\nnotes-core = { workspace = true }\n",
        ),
    ):
        (root / relative).mkdir(parents=True)
        (root / relative / "pyproject.toml").write_text(text)
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    monkeypatch.chdir(root)

    code = migrate_workspace.main(["convert-packages", "--dry-run"])

    out = capfd.readouterr().out
    assert code == 0
    assert out.index("system/libs/notes_core:") < out.index("system/apps/board:")


def test_convert_packages_goes_on_past_a_package_it_cannot_convert(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "workspace"
    root.mkdir()
    (root / "pyproject.toml").write_text("[tool.uv.workspace]\nmembers = []\n")
    (root / "uv.lock").write_text("version = 1\n")
    for relative, text in (
        ("system/libs/unnamed", "[tool.uv]\npackage = false\n"),
        ("system/apps/board", '[project]\nname = "board"\n'),
    ):
        (root / relative).mkdir(parents=True)
        (root / relative / "pyproject.toml").write_text(text)
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    monkeypatch.chdir(root)

    code = migrate_workspace.main(["convert-packages", "--dry-run"])

    captured = capfd.readouterr()
    assert code == 1
    assert "system/libs/unnamed/pyproject.toml names no project" in captured.err
    assert "system/apps/board:" in captured.out
