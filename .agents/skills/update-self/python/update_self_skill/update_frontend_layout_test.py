import json
from pathlib import Path

from update_self_skill.update_classification import plan_apply
from update_self_skill.update_frontend_layout import read_frontend_layout


def _write_manifest(repo_root: Path, directory: str, manifest: dict) -> None:
    (repo_root / directory).mkdir(parents=True, exist_ok=True)
    (repo_root / directory / "package.json").write_text(json.dumps(manifest))


def _stamping_frontend(name: str, static: str, dependencies: list[str]) -> dict:
    stamp = f"{static}/.source-tree-hash"
    return {
        "name": name,
        "scripts": {
            "build": "vite build",
            "postbuild": f"git rev-parse HEAD:./ HEAD:../../../package-lock.json > {stamp}",
        },
        "dependencies": {dependency: "0.1.0" for dependency in dependencies},
    }


def _npm_workspace(repo_root: Path, packages: dict[str, dict]) -> None:
    _write_manifest(
        repo_root,
        "system",
        {
            "name": "frontends",
            "workspaces": [directory.removeprefix("system/") for directory in packages],
        },
    )
    for directory, manifest in packages.items():
        _write_manifest(repo_root, directory, manifest)


def _frontend_src(repo_root: Path, path: str) -> bool:
    return plan_apply([path], (), (), read_frontend_layout(repo_root)).frontend_src


def test_a_frontend_rebuilds_on_every_library_it_reaches_and_on_no_other(
    tmp_path: Path,
) -> None:
    _npm_workspace(
        tmp_path,
        {
            "system/apps/notes/frontend": _stamping_frontend(
                "notes-frontend", "../src/notes/static", ["@x/widgets"]
            ),
            "system/libs/widgets": {
                "name": "@x/widgets",
                "devDependencies": {"@x/tokens": "0.1.0"},
            },
            "system/libs/tokens": {"name": "@x/tokens"},
            "system/libs/unused": {"name": "@x/unused"},
        },
    )

    layout = read_frontend_layout(tmp_path)

    assert [(bundle.app, bundle.static_dir) for bundle in layout.bundles] == [
        ("notes", "system/apps/notes/src/notes/static")
    ]
    assert _frontend_src(tmp_path, "system/apps/notes/frontend/src/main.ts")
    assert _frontend_src(tmp_path, "system/libs/tokens/src/colors.ts")
    assert not _frontend_src(tmp_path, "system/libs/unused/src/index.ts")


def test_a_build_whose_bundle_cannot_be_found_still_rebuilds_on_its_changes(
    tmp_path: Path,
) -> None:
    """A ``postbuild`` that writes no stamp says nothing about where the bundle goes, so the
    apply can neither verify nor copy it; it still has to rebuild when its sources change."""
    _npm_workspace(
        tmp_path,
        {
            "system/apps/notes/frontend": {
                "name": "notes-frontend",
                "scripts": {"build": "vite build"},
                "dependencies": {"@x/widgets": "0.1.0"},
            },
            "system/libs/widgets": {"name": "@x/widgets"},
        },
    )

    layout = read_frontend_layout(tmp_path)

    assert layout.bundles == ()
    assert layout.unlocated == ("system/apps/notes/frontend",)
    assert _frontend_src(tmp_path, "system/apps/notes/frontend/src/main.ts")
    assert _frontend_src(tmp_path, "system/libs/widgets/src/button.ts")


def test_two_bundles_of_one_app_are_not_located_but_still_rebuild(tmp_path: Path) -> None:
    """The apply keys each bundle's stamp and pre-apply copy by its app, so two bundles of one
    app would overwrite each other's; it builds them live instead."""
    _npm_workspace(
        tmp_path,
        {
            "system/apps/notes/frontend": _stamping_frontend(
                "notes-frontend", "../src/notes/static", []
            ),
            "system/apps/notes/admin": _stamping_frontend(
                "notes-admin", "../src/notes/admin_static", []
            ),
            "system/apps/todo/frontend": _stamping_frontend(
                "todo-frontend", "../src/todo/static", []
            ),
        },
    )

    layout = read_frontend_layout(tmp_path)

    assert [bundle.app for bundle in layout.bundles] == ["todo"]
    assert sorted(layout.unlocated) == [
        "system/apps/notes/admin",
        "system/apps/notes/frontend",
    ]
    assert _frontend_src(tmp_path, "system/apps/notes/admin/src/main.ts")


def test_an_unreadable_npm_root_rebuilds_on_any_change_under_it(tmp_path: Path) -> None:
    """Which packages build is unknown, so a frontend change must not land unbuilt."""
    (tmp_path / "system").mkdir()
    (tmp_path / "system" / "package.json").write_text("{ not json")

    layout = read_frontend_layout(tmp_path)

    assert layout.is_npm_workspace
    assert _frontend_src(tmp_path, "system/apps/notes/frontend/src/main.ts")
    # The backend changes under the npm root still get their own work.
    plan = plan_apply(
        ["system/config/mngr_plugins.toml", "system/apps/notes/pyproject.toml"],
        (),
        (),
        layout,
    )
    assert plan.backend_manifest and plan.app_pyproject
