from datetime import datetime
from datetime import timedelta
from datetime import timezone
from pathlib import Path

import pytest

from app_manifest.errors import ScopeComputationError
from app_manifest.hardening import HardenOperation
from app_manifest.hardening import HardeningState
from app_manifest.hardening import MARKERS_DIRECTORY
from app_manifest.hardening import MarkerWriteError
from app_manifest.hardening import backfill_markers
from app_manifest.hardening import compute_hardening
from app_manifest.hardening import compute_hardening_status
from app_manifest.hardening import list_hardenable_creations
from app_manifest.hardening import mark_hardened
from app_manifest.hardening import marker_path
from app_manifest.hardening import read_marker
from app_manifest.primitives import AppName
from app_manifest.records import AppOrigin
from app_manifest.records import AppRecord
from app_manifest.records import write_record
from app_manifest.scope import list_first_parent_history
from app_manifest.scope import parse_creation_spec
from app_manifest.testing import commit_changes
from app_manifest.testing import commit_everything
from app_manifest.testing import commit_everything_at
from app_manifest.testing import init_git_repository
from app_manifest.testing import merge_branch
from app_manifest.testing import run_git
from app_manifest.testing import write_app_manifest
from app_manifest.testing import write_app_record
from app_manifest.testing import write_app_skill
from app_manifest.testing import write_repo_file

_NOW = datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc)
_NEWS = parse_creation_spec("app:news")


def _manifest(name: str) -> str:
    return f'name = "{name}"\ndisplay_name = "{name.title()}"\nicon = "icon.svg"\n'


def _build_workspace(repo_root: Path) -> None:
    """A workspace as bootstrap leaves it: a built-in app, skill and service under the commit
    that marks where the template is, with data/ ignored as the template's own ignore file does."""
    init_git_repository(repo_root)
    write_repo_file(repo_root, ".gitignore", "data/\n")
    write_app_manifest(repo_root, "files", _manifest("files"), is_icon_written=True)
    write_repo_file(repo_root, "system/apps/files/server.py", "PORT = 1\n")
    write_repo_file(repo_root, ".agents/skills/assist/SKILL.md", "# assist\n")
    write_repo_file(repo_root, "system/services/backup/run.sh", "#!/bin/sh\n")
    write_repo_file(repo_root, "system/supervisord.conf", "")
    commit_everything(repo_root, "Initial workspace commit")


def _build_app(repo_root: Path, name: str, committed_at: datetime) -> str:
    """Commit an app the workspace built, as ``build-app`` leaves it: its directory and its record."""
    write_app_manifest(repo_root, name, _manifest(name), is_icon_written=True)
    write_repo_file(repo_root, f"system/apps/{name}/server.py", "PORT = 2\n")
    write_app_record(repo_root, name, name, {})
    return commit_everything_at(repo_root, f"Build {name}", committed_at)


def _land_update(repo_root: Path, upstream_changes: dict[str, str], worker_changes: dict[str, str]) -> None:
    """Land an update the way the apply does: the merge of the upstream template, the worker's own
    commits on top, then the commit that records the new version."""
    base = run_git(repo_root, ("log", "--format=%H", "--grep", "Initial workspace commit", "-1")).strip()
    run_git(repo_root, ("checkout", "-q", "-b", "upstream", base))
    commit_changes(repo_root, upstream_changes, "Release the next template")
    run_git(repo_root, ("checkout", "-q", "main"))
    run_git(
        repo_root, ("merge", "-q", "--no-ff", "-m", "update-self: merge upstream template (minds-v9.9.9)", "upstream")
    )
    commit_changes(repo_root, worker_changes, "Relock the user's packages against the new template")
    commit_changes(
        repo_root,
        {"docs/VERSION_HISTORY.md": "- updated to minds-v9.9.9\n"},
        "version history: updated to minds-v9.9.9",
    )
    run_git(repo_root, ("branch", "-q", "-D", "upstream"))


def _mark(repo_root: Path, *creations: str) -> None:
    mark_hardened(
        repo_root, [parse_creation_spec(creation) for creation in creations], "HEAD", HardenOperation.UPDATE, _NOW
    )


def test_a_creation_is_unmarked_until_a_pass_marks_it_and_hardened_once_one_does(tmp_path: Path) -> None:
    _build_workspace(tmp_path)
    built_at = _build_app(tmp_path, "news", _NOW - timedelta(days=3))
    before_the_app = run_git(tmp_path, ("rev-parse", f"{built_at}^")).strip()

    unmarked = compute_hardening(tmp_path, _NEWS)

    assert unmarked.state is HardeningState.UNMARKED
    assert unmarked.marker is None
    # A pass over an app that was never hardened starts from before the app existed.
    assert unmarked.diff_base == before_the_app
    assert unmarked.oldest_unhardened_change_at == _NOW - timedelta(days=3)

    _mark(tmp_path, "app:news")
    hardened = compute_hardening(tmp_path, _NEWS)

    assert hardened.state is HardeningState.HARDENED
    assert hardened.marker is not None and hardened.marker.commit == built_at
    assert hardened.diff_base is None
    assert hardened.oldest_unhardened_change_at is None
    # The marker is under data/, named after the creation's folder, and git does not see it.
    assert marker_path(tmp_path, _NEWS) == tmp_path / MARKERS_DIRECTORY / "app/news.json"
    assert run_git(tmp_path, ("status", "--porcelain")) == ""


def test_a_commit_after_the_marker_makes_the_creation_changed_from_the_markers_commit(tmp_path: Path) -> None:
    _build_workspace(tmp_path)
    built_at = _build_app(tmp_path, "news", _NOW - timedelta(days=3))
    _mark(tmp_path, "app:news")
    write_repo_file(tmp_path, "system/apps/news/server.py", "PORT = 3\n")
    commit_everything_at(tmp_path, "Add a headline filter", _NOW - timedelta(days=1))

    standing = compute_hardening(tmp_path, _NEWS)

    assert standing.state is HardeningState.CHANGED
    assert standing.diff_base == built_at
    assert standing.oldest_unhardened_change_at == _NOW - timedelta(days=1)


def test_a_commit_elsewhere_after_the_marker_leaves_the_creation_hardened(tmp_path: Path) -> None:
    _build_workspace(tmp_path)
    _build_app(tmp_path, "news", _NOW - timedelta(days=3))
    _mark(tmp_path, "app:news")
    _build_app(tmp_path, "weather", _NOW - timedelta(days=1))

    assert compute_hardening(tmp_path, _NEWS).state is HardeningState.HARDENED


def test_a_marker_naming_a_commit_the_repository_lacks_is_no_marker(tmp_path: Path) -> None:
    # A workspace rebuilt from its synced history can carry a marker over from a history it no longer has.
    _build_workspace(tmp_path)
    _build_app(tmp_path, "news", _NOW - timedelta(days=3))
    _mark(tmp_path, "app:news")
    path = marker_path(tmp_path, _NEWS)
    path.write_text(path.read_text().replace(run_git(tmp_path, ("rev-parse", "HEAD")).strip(), "0" * 40))

    standing = compute_hardening(tmp_path, _NEWS)

    assert standing.state is HardeningState.UNMARKED
    assert standing.marker is None


def test_unsaved_work_in_the_footprint_makes_a_hardened_creation_changed(tmp_path: Path) -> None:
    _build_workspace(tmp_path)
    _build_app(tmp_path, "news", _NOW - timedelta(days=3))
    _mark(tmp_path, "app:news")
    write_repo_file(tmp_path, "system/apps/news/server.py", "PORT = 4\n")
    write_repo_file(tmp_path, "system/apps/news/draft.py", "VALUE = 1\n")
    write_repo_file(tmp_path, "notes-to-self.md", "elsewhere\n")

    standing = compute_hardening(tmp_path, _NEWS)

    assert standing.state is HardeningState.CHANGED
    assert set(standing.uncommitted_paths) == {"system/apps/news/server.py", "system/apps/news/draft.py"}


def test_what_an_update_brings_and_commits_does_not_change_a_creation(tmp_path: Path) -> None:
    _build_workspace(tmp_path)
    _build_app(tmp_path, "news", _NOW - timedelta(days=3))
    write_repo_file(tmp_path, "system/apps/files/server.py", "PORT = 10\n")
    commit_everything(tmp_path, "Change the built-in files app locally")
    _mark(tmp_path, "app:news", "app:files")

    _land_update(
        tmp_path,
        upstream_changes={"system/apps/files/README.md": "new in this release\n"},
        worker_changes={"system/apps/news/uv.lock": "version = 1\n"},
    )

    # The update's merge changed the built-in app and its worker changed the user's app; neither is the workspace's.
    assert compute_hardening(tmp_path, _NEWS).state is HardeningState.HARDENED
    assert compute_hardening(tmp_path, parse_creation_spec("app:files")).state is HardeningState.HARDENED

    write_repo_file(tmp_path, "system/apps/news/server.py", "PORT = 5\n")
    commit_everything(tmp_path, "A chat changes the app after the update")

    assert compute_hardening(tmp_path, _NEWS).state is HardeningState.CHANGED


def test_a_merge_is_listed_with_the_files_it_brought_and_with_none_when_none_are_asked_for(tmp_path: Path) -> None:
    _build_workspace(tmp_path)
    run_git(tmp_path, ("checkout", "-q", "-b", "side"))
    commit_changes(tmp_path, {"system/apps/files/extra.py": "VALUE = 1\n"}, "Work on a branch")
    run_git(tmp_path, ("checkout", "-q", "main"))
    run_git(tmp_path, ("merge", "-q", "--no-ff", "-m", "Merge the branch", "side"))

    (with_files, *_) = list_first_parent_history(tmp_path, None, "HEAD", is_with_files=True)
    (without_files, *_) = list_first_parent_history(tmp_path, None, "HEAD", is_with_files=False)

    assert (with_files.subject, with_files.files) == ("Merge the branch", ("system/apps/files/extra.py",))
    # Whatever the git version prints for a merge by default, no diff is read as a list of names.
    assert (without_files.subject, without_files.files) == ("Merge the branch", ())


def test_an_update_that_recorded_no_version_hides_only_its_merge(tmp_path: Path) -> None:
    # Nothing says where such an update's own commits end, so a later commit of the workspace's
    # must never be taken for one of them.
    _build_workspace(tmp_path)
    _build_app(tmp_path, "news", _NOW - timedelta(days=3))
    _mark(tmp_path, "app:news")
    base = run_git(tmp_path, ("log", "--format=%H", "--grep", "Initial workspace commit", "-1")).strip()
    run_git(tmp_path, ("checkout", "-q", "-b", "upstream", base))
    commit_changes(tmp_path, {"system/apps/files/README.md": "new\n"}, "Release the next template")
    run_git(tmp_path, ("checkout", "-q", "main"))
    run_git(tmp_path, ("merge", "-q", "--no-ff", "-m", "update-self: merge upstream template", "upstream"))
    write_repo_file(tmp_path, "system/apps/news/server.py", "PORT = 6\n")
    commit_everything(tmp_path, "A chat changes the app")

    assert compute_hardening(tmp_path, _NEWS).state is HardeningState.CHANGED


def test_a_built_in_is_listed_only_once_the_workspace_has_changed_it(tmp_path: Path) -> None:
    _build_workspace(tmp_path)

    assert list_hardenable_creations(tmp_path) == ()

    write_repo_file(tmp_path, "system/apps/files/server.py", "PORT = 10\n")
    write_repo_file(tmp_path, ".agents/skills/assist/SKILL.md", "# assist, changed here\n")
    commit_everything(tmp_path, "Change two built-ins locally")
    write_repo_file(tmp_path, "system/services/backup/run.sh", "#!/bin/sh\nexit 0\n")

    listed = {f"{spec.type.value}:{spec.name}" for spec in list_hardenable_creations(tmp_path)}

    # The service's change is only unsaved work, which counts as much as a commit.
    assert listed == {"app:files", "skill:assist", "service:backup"}
    files = compute_hardening(tmp_path, parse_creation_spec("app:files"))
    assert files.is_built_in
    assert files.state is HardeningState.UNMARKED
    # A pass over a changed built-in starts from the template the workspace is on.
    assert files.diff_base == compute_hardening_status(tmp_path).template_base


def test_an_app_built_before_records_existed_is_the_workspaces_own(tmp_path: Path) -> None:
    _build_workspace(tmp_path)
    write_app_manifest(tmp_path, "news", _manifest("news"), is_icon_written=True)
    write_repo_file(tmp_path, "system/apps/news/server.py", "PORT = 2\n")
    commit_everything(tmp_path, "Build news, with no record")

    news = compute_hardening(tmp_path, _NEWS)

    assert list_hardenable_creations(tmp_path) == (_NEWS,)
    assert not news.is_built_in
    assert news.state is HardeningState.UNMARKED


def test_a_created_skill_and_service_are_listed_and_a_third_party_skill_is_not(tmp_path: Path) -> None:
    _build_workspace(tmp_path)
    write_repo_file(tmp_path, ".agents/skills/weekly-digest/SKILL.md", "# digest\n")
    write_repo_file(tmp_path, ".agents/skills/pdf/SKILL.md", "# pdf\n")
    write_repo_file(tmp_path, ".agents/third-party-skills.toml", '[skills]\npdf = "https://example.invalid/pdf"\n')
    write_repo_file(tmp_path, "system/services/inbox_poller/run.py", "VALUE = 1\n")
    # A folder git holds nothing of is what a deleted creation leaves behind, not a creation.
    (tmp_path / "system/services/gone/.venv").mkdir(parents=True)
    commit_everything(tmp_path, "Create a skill and a service, install a skill")

    listed = {f"{spec.type.value}:{spec.name}" for spec in list_hardenable_creations(tmp_path)}

    assert listed == {"skill:weekly-digest", "service:inbox_poller"}


def test_an_installed_app_is_listed_only_once_it_is_modified(tmp_path: Path) -> None:
    _build_workspace(tmp_path)
    write_app_manifest(tmp_path, "weather", _manifest("weather"), is_icon_written=True)
    write_repo_file(tmp_path, "system/apps/weather/uv.lock", "version = 1\n")
    commit_everything(tmp_path, "Install weather")
    installed_tree = run_git(tmp_path, ("rev-parse", "HEAD:system/apps/weather")).strip()
    write_record(
        tmp_path,
        AppRecord(
            name=AppName("weather"),
            package="weather",
            port=8080,
            origin=AppOrigin.INSTALLED,
            upstream_url="https://example.invalid/weather",
            upstream_tree=installed_tree,
        ),
    )
    commit_everything(tmp_path, "Record weather")

    assert list_hardenable_creations(tmp_path) == ()

    # A regenerated lockfile alone is not a modification.
    write_repo_file(tmp_path, "system/apps/weather/uv.lock", "version = 2\n")
    commit_everything(tmp_path, "Relock weather")
    assert list_hardenable_creations(tmp_path) == ()

    write_repo_file(tmp_path, "system/apps/weather/server.py", "UNITS = 'metric'\n")
    commit_everything(tmp_path, "Show metric units")

    assert list_hardenable_creations(tmp_path) == (parse_creation_spec("app:weather"),)


def test_apps_sharing_a_referenced_skill_form_one_pass_and_unrelated_apps_form_two(tmp_path: Path) -> None:
    _build_workspace(tmp_path)
    write_repo_file(tmp_path, ".agents/skills/fetch-feeds/SKILL.md", "# fetch\n")
    for name, days_ago in (("news", 5), ("podcasts", 4), ("weather", 2)):
        write_app_manifest(tmp_path, name, _manifest(name), is_icon_written=True)
        references = {} if name == "weather" else {".agents/skills/fetch-feeds": "Fetches its feed"}
        write_app_record(tmp_path, name, name, references)
        commit_everything_at(tmp_path, f"Build {name}", _NOW - timedelta(days=days_ago))

    status = compute_hardening_status(tmp_path)

    # The shared skill joins the two apps that use it, and is itself a creation in their pass.
    assert [[creation.creation for creation in harden_pass.creations] for harden_pass in status.passes] == [
        ["app:news", "app:podcasts", "skill:fetch-feeds"],
        ["app:weather"],
    ]


def test_passes_are_ordered_by_their_oldest_unhardened_change(tmp_path: Path) -> None:
    _build_workspace(tmp_path)
    _build_app(tmp_path, "weather", _NOW - timedelta(days=2))
    _build_app(tmp_path, "news", _NOW - timedelta(days=9))
    _build_app(tmp_path, "podcasts", _NOW - timedelta(days=5))
    _mark(tmp_path, "app:news")
    write_repo_file(tmp_path, "system/apps/news/server.py", "PORT = 7\n")
    commit_everything_at(tmp_path, "Change news", _NOW - timedelta(hours=1))

    status = compute_hardening_status(tmp_path)

    # News was built first, but what is unhardened in it is its newest change.
    assert [harden_pass.creations[0].creation for harden_pass in status.passes] == [
        "app:podcasts",
        "app:weather",
        "app:news",
    ]
    assert status.passes[2].diff_base == compute_hardening(tmp_path, _NEWS).diff_base
    assert status.hardened == ()


def test_an_app_that_carries_skills_has_one_marker_in_the_apps_folder(tmp_path: Path) -> None:
    _build_workspace(tmp_path)
    _build_app(tmp_path, "news", _NOW - timedelta(days=3))
    write_app_skill(tmp_path, "news", "news-refresh")
    commit_everything(tmp_path, "Give news a skill of its own")

    written = mark_hardened(
        tmp_path,
        [parse_creation_spec("app:news"), parse_creation_spec("skill:news-refresh")],
        "HEAD",
        HardenOperation.CRYSTALLIZE,
        _NOW,
    )

    assert written == (tmp_path / MARKERS_DIRECTORY / "app/news.json",)
    assert not (tmp_path / MARKERS_DIRECTORY / "skill").exists()
    # The carried skill is the app's, so it is not a creation of its own.
    assert list_hardenable_creations(tmp_path) == (_NEWS,)
    assert compute_hardening(tmp_path, _NEWS).state is HardeningState.HARDENED


def test_marking_skips_a_shared_reference_and_reports_a_creation_that_is_gone(tmp_path: Path) -> None:
    _build_workspace(tmp_path)
    _build_app(tmp_path, "news", _NOW - timedelta(days=3))
    write_repo_file(tmp_path, ".agents/shared/references/feeds.md", "# feeds\n")
    commit_everything(tmp_path, "Add a shared reference")
    # A marker whose path something else holds cannot be written.
    (tmp_path / MARKERS_DIRECTORY / "service/backup.json").mkdir(parents=True)
    specs = [
        parse_creation_spec(spec)
        for spec in ("shared:references/feeds.md", "service:deleted", "service:backup", "app:news")
    ]

    with pytest.raises(MarkerWriteError, match=r"service:deleted.*service:backup"):
        mark_hardened(tmp_path, specs, "HEAD", HardenOperation.UPDATE, _NOW)

    # The creation that is still there was marked all the same, and the failed write left no scratch file.
    marker = read_marker(tmp_path, _NEWS)
    assert marker is not None and marker.operation is HardenOperation.UPDATE
    assert sorted(path.name for path in (tmp_path / MARKERS_DIRECTORY).rglob("*")) == [
        "app",
        "backup.json",
        "news.json",
        "service",
    ]


def test_marking_refuses_a_commit_the_repository_lacks(tmp_path: Path) -> None:
    _build_workspace(tmp_path)
    _build_app(tmp_path, "news", _NOW - timedelta(days=3))

    with pytest.raises(ScopeComputationError, match="names no commit"):
        mark_hardened(tmp_path, [_NEWS], "0" * 40, HardenOperation.UPDATE, _NOW)

    assert read_marker(tmp_path, _NEWS) is None


def test_the_backfill_marks_what_a_finished_pass_covered_before_markers_existed(tmp_path: Path) -> None:
    _build_workspace(tmp_path)
    for name in ("news", "weather", "podcasts", "notes"):
        _build_app(tmp_path, name, _NOW - timedelta(days=3))
    # news: a pass whose ticket was closed; its merge is the newest harden merge that changed it.
    merge_branch(tmp_path, "mngr/crystallize-news", {"system/apps/news/a.py": "A = 1\n"}, "Merge crystallize-news")
    news_merge = merge_branch(
        tmp_path, "mngr/update-news", {"system/apps/news/b.py": "B = 1\n"}, "Merge branch 'mngr/update-news'"
    )
    # A merge that names no harden worker is not a pass's, even when it changed the app.
    merge_branch(tmp_path, "redesign", {"system/apps/news/style.css": "body {}\n"}, "Merge the news redesign")
    write_repo_file(tmp_path, "data/.tickets/t-news1.md", "---\nid: t-news1\nstatus: closed\n---\n# update app:news\n")
    # weather: no record of the pass is left, but its merge added the app's tests.
    weather_merge = merge_branch(
        tmp_path,
        "mngr/crystallize-weather",
        {"system/apps/weather/server_test.py": "def test_port() -> None:\n    pass\n"},
        "Merge crystallize-weather: tested",
    )
    # podcasts: a harden merge with neither a record of the pass finishing nor tests, and an open ticket.
    merge_branch(tmp_path, "mngr/update-podcasts", {"system/apps/podcasts/a.py": "A = 1\n"}, "Merge update-podcasts")
    write_repo_file(
        tmp_path, "data/.tickets/t-pod1.md", "---\nid: t-pod1\nstatus: in_progress\n---\n# update app:podcasts\n"
    )
    # notes: a done report of a pass whose task named it.
    notes_merge = merge_branch(tmp_path, "mngr/heal-notes", {"system/apps/notes/a.py": "A = 1\n"}, "Merge heal-notes")
    write_repo_file(
        tmp_path, "data/.tasks/harden/heal-notes/task.md", "---\noperation: heal\ncreations: app:notes\n---\n# Task\n"
    )
    write_repo_file(
        tmp_path, "data/.tasks/harden/heal-notes/reports/consumed/20261201T100000Z-status-done.md", "done\n"
    )
    written = backfill_markers(tmp_path, _NOW)

    assert sorted(path.name for path in written) == ["news.json", "notes.json", "weather.json"]
    for name, merge in (("news", news_merge), ("weather", weather_merge), ("notes", notes_merge)):
        marker = read_marker(tmp_path, parse_creation_spec(f"app:{name}"))
        assert marker is not None and (marker.commit, marker.operation) == (merge, HardenOperation.BACKFILL)
    # What changed after the pass's merge is still owed a pass; what did not is hardened.
    assert compute_hardening(tmp_path, _NEWS).state is HardeningState.CHANGED
    assert compute_hardening(tmp_path, parse_creation_spec("app:weather")).state is HardeningState.HARDENED
    assert compute_hardening(tmp_path, parse_creation_spec("app:podcasts")).state is HardeningState.UNMARKED
    # A creation with a marker is left as it is.
    assert backfill_markers(tmp_path, _NOW + timedelta(days=1)) == ()


def test_a_history_with_no_workspace_commit_is_refused(tmp_path: Path) -> None:
    init_git_repository(tmp_path)
    write_repo_file(tmp_path, "README.md", "# not a workspace\n")
    commit_everything(tmp_path, "A plain repository")

    with pytest.raises(ScopeComputationError, match="Initial workspace commit"):
        compute_hardening_status(tmp_path)
