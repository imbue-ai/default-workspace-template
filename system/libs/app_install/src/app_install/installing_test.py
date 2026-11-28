import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from app_install.cli import main
from app_install.conftest import RepositoryHostStandIn
from app_install.errors import CollisionError
from app_install.errors import NotAnAppError
from app_install.errors import RepositoryUnreachableError
from app_install.git import run_git
from app_install.installing import install_app
from app_install.mock_runtime_test import RecordingRuntime
from app_install.operations import AppState
from app_install.operations import add_app
from app_install.operations import check
from app_install.operations import list_apps
from app_install.testing import commit_all
from app_install.testing import make_published_app_repository
from app_install.testing import make_workspace_repository
from app_install.testing import never_bound
from app_install.testing import write_app_file
from app_install.testing import write_user_app
from app_install.testing import write_workspace_file
from app_manifest.records import AppOrigin
from app_manifest.records import load_all_records
from app_manifest.records import load_record

_NOTES_NEEDS = """
version = "0.2.0"

[[secrets]]
file = "notes"
variables = ["NOTES_API_KEY"]
note = "An API key from the account's settings page"

[[permissions]]
scope = "slack-api"
permission = "slack-read-all"

[[dependencies]]
name = "datalib"

[[adaptation]]
summary = "The digest channel is hardcoded"
"""


def _published_notes(tmp_path: Path) -> tuple[Path, str]:
    """A published notes app with two released versions and unreleased work on main; its URL and the commit of
    the newer release."""
    published = make_published_app_repository(tmp_path / "published-notes", "notes", '\nversion = "0.1.0"\n')
    run_git(published, ["tag", "v0.1.0"])
    (published / "app.toml").write_text('name = "notes"\ndisplay_name = "Notes"\nicon = "icon.svg"\n' + _NOTES_NEEDS)
    (published / "skills" / "weekly-review").mkdir(parents=True)
    (published / "skills" / "weekly-review" / "SKILL.md").write_text("# Weekly review\n")
    released = commit_all(published, "notes 0.2.0")
    run_git(published, ["tag", "v0.2.0"])
    (published / "UNRELEASED.md").write_text("not in any version\n")
    commit_all(published, "work after the release")
    return published, released


def _state(workspace: Path) -> tuple[str, str, str]:
    """The workspace repository's commit, what is uncommitted in it, and its worktrees."""
    return (
        run_git(workspace, ["rev-parse", "HEAD"]),
        run_git(workspace, ["status", "--porcelain"]),
        run_git(workspace, ["worktree", "list", "--porcelain"]),
    )


def test_installing_takes_the_latest_version_and_lands_the_app_registered_and_generated(tmp_path: Path) -> None:
    workspace = make_workspace_repository(tmp_path / "workspace")
    published, released = _published_notes(tmp_path)
    runtime = RecordingRuntime(repo_root=workspace)

    outcome = install_app(workspace, f"file://{published}", None, runtime, never_bound)

    record = load_record(workspace, "notes")
    assert outcome.record == record
    assert (record.origin, record.package, record.port) == (AppOrigin.INSTALLED, "notes", 8080)
    assert (record.upstream_url, record.upstream_commit, record.upstream_version) == (
        f"file://{published}",
        released,
        "0.2.0",
    )
    assert record.upstream_tree == run_git(published, ["rev-parse", f"{released}^{{tree}}"])
    assert outcome.ref == "v0.2.0"
    # The released tree is in the workspace, and nothing past the release.
    assert (workspace / "system" / "apps" / "notes" / "skills" / "weekly-review" / "SKILL.md").is_file()
    assert not (workspace / "system" / "apps" / "notes" / "UNRELEASED.md").exists()
    assert (workspace / ".agents" / "skills" / "weekly-review" / "SKILL.md").read_text() == "# Weekly review\n"
    assert "--url http://localhost:8080" in (workspace / "system" / "supervisord.conf.d" / "notes.conf").read_text()
    # Everything is committed, by the installer, with the publisher's history left out.
    assert run_git(workspace, ["status", "--porcelain"]) == ""
    assert run_git(workspace, ["log", "--format=%an", "-1"]) == "app-install"
    assert "notes: first version" not in run_git(workspace, ["log", "--format=%s"])
    assert run_git(workspace, ["rev-parse", "refs/app-upstream/notes"]) == released
    assert len(run_git(workspace, ["worktree", "list", "--porcelain"]).split("\n\n")) == 1
    assert check(workspace) == ()
    # What the app still needs is reported, and a program waiting on its secret file is not waited for.
    assert outcome.missing_secret_files == ("data/.secrets/notes.env",)
    assert outcome.missing_dependencies == ("datalib",)
    assert outcome.is_answering is False
    assert runtime.calls == ["install_environment apt=[]", "reload_programs"]


def test_an_app_with_everything_it_needs_is_waited_for_until_it_answers(tmp_path: Path) -> None:
    workspace = make_workspace_repository(tmp_path / "workspace")
    published = make_published_app_repository(tmp_path / "published-shelf", "shelf")
    runtime = RecordingRuntime(repo_root=workspace)

    outcome = install_app(workspace, f"file://{published}", None, runtime, never_bound)

    # With no version tag the app's main branch is what is installed, and its version is not known.
    assert (outcome.ref, outcome.record.upstream_version, outcome.is_answering) == ("main", "", True)
    assert runtime.calls == ["install_environment apt=[]", "reload_programs", "wait_for_port 8080"]


def test_an_app_the_workspace_ships_is_not_a_missing_dependency(tmp_path: Path) -> None:
    workspace = make_workspace_repository(tmp_path / "workspace")
    # An app the workspace ships has a manifest and no record.
    write_workspace_file(workspace, "system/apps/terminal/app.toml", 'name = "terminal"\ndisplay_name = "Terminal"\n')
    commit_all(workspace, "the terminal")
    published = make_published_app_repository(
        tmp_path / "published-notes",
        "notes",
        '\n[[dependencies]]\nname = "terminal"\n\n[[dependencies]]\nname = "datalib"\n',
    )

    outcome = install_app(workspace, f"file://{published}", None, RecordingRuntime(repo_root=workspace), never_bound)

    assert outcome.missing_dependencies == ("datalib",)


def test_a_named_ref_is_the_one_installed(tmp_path: Path) -> None:
    workspace = make_workspace_repository(tmp_path / "workspace")
    published, _ = _published_notes(tmp_path)

    outcome = install_app(
        workspace, f"file://{published}", "v0.1.0", RecordingRuntime(repo_root=workspace), never_bound
    )

    assert (outcome.ref, outcome.record.upstream_version) == ("v0.1.0", "0.1.0")
    assert not (workspace / "system" / "apps" / "notes" / "skills").exists()


def test_the_users_uncommitted_work_is_left_alone(tmp_path: Path) -> None:
    workspace = make_workspace_repository(tmp_path / "workspace")
    published = make_published_app_repository(tmp_path / "published-shelf", "shelf")
    write_workspace_file(workspace, "README.md", "a workspace, being edited\n")

    install_app(workspace, f"file://{published}", None, RecordingRuntime(repo_root=workspace), never_bound)

    assert run_git(workspace, ["status", "--porcelain"]) == "M README.md"
    assert (workspace / "README.md").read_text() == "a workspace, being edited\n"
    assert (workspace / "system" / "apps" / "shelf" / "app.toml").is_file()


def test_what_the_manifest_says_of_its_publishers_workspace_does_not_keep_the_app_out(tmp_path: Path) -> None:
    workspace = make_workspace_repository(tmp_path / "workspace")
    published = make_published_app_repository(
        tmp_path / "published-notes",
        "notes",
        '\nversion = "0.3.0"\n\n[[references]]\npath = ".agents/skills/weekly-review"\nnote = "Reads the notes"\n',
    )

    outcome = install_app(workspace, f"file://{published}", None, RecordingRuntime(repo_root=workspace), never_bound)

    # The path is one of the publisher's workspace, which this one does not have and is not held to.
    assert not (workspace / ".agents" / "skills" / "weekly-review").exists()
    assert load_record(workspace, "notes") == outcome.record
    assert outcome.record.upstream_version == "0.3.0"
    assert check(workspace) == ()


def test_a_repository_that_holds_no_app_is_refused_and_the_workspace_is_unchanged(tmp_path: Path) -> None:
    workspace = make_workspace_repository(tmp_path / "workspace")
    not_an_app = make_workspace_repository(tmp_path / "just-a-repository")
    before = _state(workspace)

    with pytest.raises(NotAnAppError, match="no app.toml"):
        install_app(workspace, f"file://{not_an_app}", None, RecordingRuntime(repo_root=workspace), never_bound)

    assert _state(workspace) == before


def test_an_app_that_would_collide_is_refused_and_the_workspace_is_unchanged(tmp_path: Path) -> None:
    workspace = make_workspace_repository(tmp_path / "workspace")
    write_workspace_file(workspace, ".agents/skills/weekly-review/SKILL.md", "# The workspace's own\n")
    commit_all(workspace, "a skill of the workspace's own")
    published, _ = _published_notes(tmp_path)
    before = _state(workspace)

    with pytest.raises(CollisionError) as raised:
        install_app(workspace, f"file://{published}", None, RecordingRuntime(repo_root=workspace), never_bound)

    assert raised.value.problems == ("the skill 'weekly-review' already exists at .agents/skills/weekly-review",)
    assert _state(workspace) == before
    assert load_all_records(workspace) == ()
    assert not (workspace / "system" / "apps" / "notes").exists()


def test_an_app_already_in_the_workspace_is_not_installed_twice(tmp_path: Path) -> None:
    workspace = make_workspace_repository(tmp_path / "workspace")
    published = make_published_app_repository(tmp_path / "published-shelf", "shelf")
    install_app(workspace, f"file://{published}", None, RecordingRuntime(repo_root=workspace), never_bound)
    before = _state(workspace)

    with pytest.raises(CollisionError, match="already in this workspace"):
        install_app(workspace, f"file://{published}", None, RecordingRuntime(repo_root=workspace), never_bound)

    assert _state(workspace) == before


def test_a_repository_that_cannot_be_read_is_reported_as_unreachable(tmp_path: Path) -> None:
    workspace = make_workspace_repository(tmp_path / "workspace")

    with pytest.raises(RepositoryUnreachableError) as raised:
        install_app(
            workspace, f"file://{tmp_path / 'nowhere'}", None, RecordingRuntime(repo_root=workspace), never_bound
        )

    assert raised.value.is_access_needed is False


def test_the_command_tells_a_repository_that_needs_access_from_one_that_lacks_the_ref(
    tmp_path: Path, repository_host: RepositoryHostStandIn
) -> None:
    workspace = make_workspace_repository(tmp_path / "workspace")
    published = make_published_app_repository(tmp_path / "published-shelf", "shelf")
    runner = CliRunner()
    root = ["--repo-root", str(workspace)]
    before = _state(workspace)

    refused = runner.invoke(main, [*root, "install", repository_host.repository_url])
    no_such_ref = runner.invoke(main, [*root, "install", f"file://{published}", "--branch", "no-such-branch"])

    assert (refused.exit_code, json.loads(refused.output)["result"]) == (1, "needs_github_access")
    report = json.loads(no_such_ref.output)
    assert (no_such_ref.exit_code, report["result"]) == (1, "unreachable")
    assert "no-such-branch" in report["detail"]
    assert _state(workspace) == before


def test_the_command_reports_what_was_installed_and_what_the_app_still_needs(tmp_path: Path) -> None:
    workspace = make_workspace_repository(tmp_path / "workspace")
    published, released = _published_notes(tmp_path)
    runner = CliRunner()
    root = ["--repo-root", str(workspace)]

    installed = runner.invoke(main, [*root, "install", f"file://{published}"])
    again = runner.invoke(main, [*root, "install", f"file://{published}"])
    not_an_app = runner.invoke(main, [*root, "install", f"file://{workspace}"])

    report = json.loads(installed.output)
    assert (installed.exit_code, report["result"], report["name"], report["version"]) == (
        0,
        "installed",
        "notes",
        "0.2.0",
    )
    assert (report["ref"], report["upstream_commit"], report["programs"]) == ("v0.2.0", released, ["notes"])
    assert report["needs"]["secrets"] == [
        {
            "file": "notes",
            "variables": ["NOTES_API_KEY"],
            "note": "An API key from the account's settings page",
            "is_present": False,
        }
    ]
    assert report["needs"]["permissions"] == [{"scope": "slack-api", "permission": "slack-read-all", "note": ""}]
    assert report["needs"]["missing_dependencies"] == ["datalib"]
    assert [note["summary"] for note in report["needs"]["adaptation"]] == ["The digest channel is hardcoded"]
    # No supervisord runs beside a bare repository, which the report says without failing the install.
    assert report["is_answering"] is False
    assert report["problems"][0].startswith("supervisord did not start the app's programs")
    assert (again.exit_code, json.loads(again.output)["result"]) == (1, "collision")
    assert (not_an_app.exit_code, json.loads(not_an_app.output)["result"]) == (1, "not_an_app")


def test_list_says_modified_only_for_a_committed_difference_outside_the_regenerable_set(tmp_path: Path) -> None:
    workspace = make_workspace_repository(tmp_path / "workspace")
    published = make_published_app_repository(tmp_path / "published-notes", "notes")
    (published / "uv.lock").write_text("the publisher's lock\n")
    (published / "notes.py").write_text("GREETING = 'hello'\n")
    commit_all(published, "notes: a greeting")
    install_app(workspace, f"file://{published}", None, RecordingRuntime(repo_root=workspace), never_bound)
    add_app(workspace, write_user_app(workspace, "shelf"), None, never_bound)
    commit_all(workspace, "Add the shelf app")
    runner = CliRunner()

    def listed() -> list[tuple[str, str, bool]]:
        report = json.loads(runner.invoke(main, ["--repo-root", str(workspace), "list"]).output)
        return [(app["name"], app["state"], app["is_linked"]) for app in report["apps"]]

    # An installed app is linked by the commit its install left; an app built here is not until it is linked.
    assert listed() == [("notes", "installed", True), ("shelf", "owned", False)]

    # A lock made again in this workspace is a function of the app's other files.
    write_app_file(workspace, "notes", "uv.lock", "relocked in this workspace\n")
    commit_all(workspace, "Upgrade the SDK in the app's lock")
    assert listed()[0] == ("notes", "installed", True)

    # An edit that is not committed is not yet part of the app's history.
    write_app_file(workspace, "notes", "notes.py", "GREETING = 'good morning'\n")
    assert listed()[0] == ("notes", "installed", True)

    commit_all(workspace, "Change the greeting")
    assert listed() == [("notes", "modified", True), ("shelf", "owned", False)]
    assert [app.state for app in list_apps(workspace)] == [AppState.MODIFIED, AppState.OWNED]


def test_installing_gives_each_port_the_app_declares_a_number_of_this_workspace(tmp_path: Path) -> None:
    workspace = make_workspace_repository(tmp_path / "workspace")
    add_app(workspace, write_user_app(workspace, "digest"), None, never_bound)
    commit_all(workspace, "Add the digest app")
    published = make_published_app_repository(
        tmp_path / "published-notes", "notes", '\nversion = "0.1.0"\n\n[[ports]]\nname = "stream"\nbrowser = true\n'
    )
    run_git(published, ["tag", "v0.1.0"])

    outcome = install_app(workspace, f"file://{published}", None, RecordingRuntime(repo_root=workspace), never_bound)

    assert (outcome.record.port, outcome.record.ports) == (8081, {"stream": 8082})
    assert load_record(workspace, "notes") == outcome.record
    conf = (workspace / "system" / "supervisord.conf.d" / "notes.conf").read_text()
    assert "forward_port.py --name notes-stream --url http://localhost:8082 --internal" in conf
    assert check(workspace) == ()
