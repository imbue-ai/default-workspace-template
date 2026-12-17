import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from app_install.cli import main
from app_install.conftest import ChatAppStandIn
from app_install.conftest import RepositoryHostStandIn
from app_install.errors import CollisionError
from app_install.errors import NotAnAppError
from app_install.errors import RepositoryUnreachableError
from app_install.errors import WorkspaceSourceError
from app_install.git import run_git
from app_install.installing import install_app
from app_install.mock_runtime_test import RecordingRuntime
from app_install.operations import AppState
from app_install.operations import add_app
from app_install.operations import check
from app_install.operations import list_apps
from app_install.testing import commit_all
from app_install.testing import leave_new_checkouts_stale
from app_install.testing import make_published_app_repository
from app_install.testing import make_workspace_repository
from app_install.testing import never_bound
from app_install.testing import register_chat_app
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


def test_an_app_is_installed_in_a_worktree_whose_index_holds_stale_stat_data(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace = make_workspace_repository(tmp_path / "workspace")
    published = make_published_app_repository(tmp_path / "published-shelf", "shelf")
    leave_new_checkouts_stale(tmp_path / "stale-checkout-git", monkeypatch)

    outcome = install_app(workspace, f"file://{published}", None, RecordingRuntime(repo_root=workspace), never_bound)

    assert outcome.record == load_record(workspace, "shelf")
    assert (workspace / "system" / "apps" / "shelf" / "app.toml").is_file()
    assert run_git(workspace, ["status", "--porcelain"]) == ""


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


def test_an_install_at_the_end_of_a_creation_hands_the_app_over_to_the_first_chat(
    tmp_path: Path, chat_app: ChatAppStandIn
) -> None:
    workspace = make_workspace_repository(tmp_path / "workspace")
    published, _released = _published_notes(tmp_path)
    register_chat_app(workspace, chat_app.url)
    chat_app.answers = [(200, {"outcome": "taken", "chat_id": "agent-1"})]
    url = f"file://{published}"

    installed = CliRunner().invoke(main, ["--repo-root", str(workspace), "install", url, "--hand-over-to-first-chat"])

    report = json.loads(installed.output)
    assert (installed.exit_code, report["result"], report["name"]) == (0, "installed", "notes")
    assert report["first_chat_handover"] == {"result": "taken", "chat_id": "agent-1", "detail": ""}
    assert chat_app.posted == [
        (
            "/api/chats/first-chat-handover",
            {
                "turn_text": "**notes** is installed in this workspace. "
                "Setting it up continues here once you sign in.",
                "first_message": f"/install-app {url}",
            },
        )
    ]


def test_an_install_that_fell_short_is_handed_over_too_and_stays_refused(
    tmp_path: Path, chat_app: ChatAppStandIn
) -> None:
    workspace = make_workspace_repository(tmp_path / "workspace")
    register_chat_app(workspace, chat_app.url)
    url = f"file://{workspace}"
    before = _state(workspace)

    not_an_app = CliRunner().invoke(main, ["--repo-root", str(workspace), "install", url, "--hand-over-to-first-chat"])

    report = json.loads(not_an_app.output)
    assert (not_an_app.exit_code, report["result"]) == (1, "not_an_app")
    assert report["first_chat_handover"] == {"result": "kept", "chat_id": "", "detail": ""}
    assert chat_app.posted == [
        (
            "/api/chats/first-chat-handover",
            {
                "turn_text": "The app wasn't installed: that address doesn't hold an app. "
                f"({report['detail']}) Installing it continues here once you sign in.",
                "first_message": f"/install-app {url}",
            },
        )
    ]
    assert _state(workspace) == before


def test_a_handover_the_chat_app_does_not_take_leaves_the_install_installed(
    tmp_path: Path, chat_app: ChatAppStandIn
) -> None:
    workspace = make_workspace_repository(tmp_path / "workspace")
    published, _released = _published_notes(tmp_path)
    register_chat_app(workspace, chat_app.url)
    chat_app.answers = [(500, {"detail": "Internal server error: the disk is full"})]

    installed = CliRunner().invoke(
        main, ["--repo-root", str(workspace), "install", f"file://{published}", "--hand-over-to-first-chat"]
    )

    report = json.loads(installed.output)
    assert (installed.exit_code, report["result"], report["name"]) == (0, "installed", "notes")
    assert report["first_chat_handover"] == {
        "result": "failed",
        "chat_id": "",
        "detail": "Internal server error: the disk is full",
    }
    assert load_record(workspace, "notes").origin is AppOrigin.INSTALLED


def test_an_install_run_without_the_flag_leaves_nothing_for_the_first_chat(
    tmp_path: Path, chat_app: ChatAppStandIn
) -> None:
    workspace = make_workspace_repository(tmp_path / "workspace")
    published, _released = _published_notes(tmp_path)
    register_chat_app(workspace, chat_app.url)

    installed = CliRunner().invoke(main, ["--repo-root", str(workspace), "install", f"file://{published}"])

    report = json.loads(installed.output)
    assert (installed.exit_code, report["result"]) == (0, "installed")
    assert "first_chat_handover" not in report
    assert chat_app.posted == []


_PROJECT_ON_WORKSPACE_CODE = """\
[project]
name = "notes"
version = "0.1.0"
dependencies = ["helper"]

[tool.uv.sources]
helper = { path = "../../libs/helper", editable = true }
"""


def _published_notes_on_workspace_code(tmp_path: Path) -> Path:
    """A published notes app whose project depends on a library of the workspace it was built in."""
    published = make_published_app_repository(tmp_path / "published-notes", "notes")
    (published / "pyproject.toml").write_text(_PROJECT_ON_WORKSPACE_CODE)
    (published / "uv.lock").write_text("the publisher's lock\n")
    commit_all(published, "notes: uses the workspace's helper library")
    return published


def _workspace_with_helper_library(tmp_path: Path) -> Path:
    workspace = make_workspace_repository(tmp_path / "workspace")
    write_workspace_file(workspace, "system/libs/helper/pyproject.toml", '[project]\nname = "helper"\n')
    commit_all(workspace, "The workspace's helper library")
    return workspace


def test_an_app_on_workspace_code_gets_a_lock_of_this_workspace_when_its_own_does_not_hold(tmp_path: Path) -> None:
    workspace = _workspace_with_helper_library(tmp_path)
    published = _published_notes_on_workspace_code(tmp_path)
    runtime = RecordingRuntime(repo_root=workspace, lock_failure="error: The lockfile needs to be updated")

    outcome = install_app(workspace, f"file://{published}", None, runtime, never_bound)

    assert outcome.workspace_packages == ("system/libs/helper",)
    assert "relock_app notes" in runtime.calls
    assert run_git(workspace, ["show", "HEAD:system/apps/notes/uv.lock"]) == "relocked"
    assert run_git(workspace, ["status", "--porcelain"]) == ""
    # A lock is made from the app's other files, so the app is still as it was installed.
    (listed,) = list_apps(workspace)
    assert listed.state is AppState.INSTALLED


def test_an_app_on_workspace_code_keeps_a_lock_that_holds_here(tmp_path: Path) -> None:
    workspace = _workspace_with_helper_library(tmp_path)
    published = _published_notes_on_workspace_code(tmp_path)
    runtime = RecordingRuntime(repo_root=workspace)

    outcome = install_app(workspace, f"file://{published}", None, runtime, never_bound)

    assert outcome.workspace_packages == ("system/libs/helper",)
    assert "check_lock" in runtime.calls
    assert "relock_app notes" not in runtime.calls
    assert run_git(workspace, ["show", "HEAD:system/apps/notes/uv.lock"]) == "the publisher's lock"


def test_an_app_on_code_this_workspace_does_not_have_is_refused_and_the_workspace_is_unchanged(
    tmp_path: Path,
) -> None:
    workspace = make_workspace_repository(tmp_path / "workspace")
    published = _published_notes_on_workspace_code(tmp_path)
    before = _state(workspace)

    with pytest.raises(WorkspaceSourceError, match="system/libs/helper, part of an Imbue Studio workspace"):
        install_app(workspace, f"file://{published}", None, RecordingRuntime(repo_root=workspace), never_bound)

    assert _state(workspace) == before


def test_an_app_that_depends_on_nothing_of_the_workspace_has_its_lock_left_alone(tmp_path: Path) -> None:
    workspace = make_workspace_repository(tmp_path / "workspace")
    published = make_published_app_repository(tmp_path / "published-notes", "notes")
    (published / "pyproject.toml").write_text('[project]\nname = "notes"\nversion = "0.1.0"\n')
    commit_all(published, "notes: a project of its own")
    runtime = RecordingRuntime(repo_root=workspace, lock_failure="error: The lockfile needs to be updated")

    outcome = install_app(workspace, f"file://{published}", None, runtime, never_bound)

    assert outcome.workspace_packages == ()
    assert "check_lock" not in runtime.calls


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


def test_installing_steps_over_a_port_recorded_only_in_the_primary_checkout(tmp_path: Path) -> None:
    workspace = make_workspace_repository(tmp_path / "workspace")
    # Not committed, so the worktree the app is installed in does not hold digest's record, and no program
    # line names a port no browser reaches.
    digest_package = write_user_app(workspace, "digest", '\n[[ports]]\nname = "metrics"\n')
    digest = add_app(workspace, digest_package, None, never_bound)
    published = make_published_app_repository(
        tmp_path / "published-notes", "notes", '\nversion = "0.1.0"\n\n[[ports]]\nname = "metrics"\n'
    )

    outcome = install_app(workspace, f"file://{published}", None, RecordingRuntime(repo_root=workspace), never_bound)

    assert (digest.record.port, digest.record.ports) == (8080, {"metrics": 8081})
    assert (outcome.record.port, outcome.record.ports) == (8082, {"metrics": 8083})
    assert check(workspace) == ()
