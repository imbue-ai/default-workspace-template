"""An update's own commits are not a change to a creation, and the two sides have to agree on which they are.

``app_manifest.hardening`` tells an update's commits from the workspace's own by their subjects: the
merge of the upstream template, and the commit that records the new version once the update has
landed. The update-self skill writes both, and it cannot import the library that reads them (it is
staged and run from an archive of its own directory alone). This test lands an update with the
skill's own writers and holds the reader to what they wrote.
"""

from datetime import datetime, timezone
from pathlib import Path

from app_manifest.hardening import (
    HardeningState,
    HardenOperation,
    compute_hardening,
    mark_hardened,
)
from app_manifest.scope import parse_creation_spec
from app_manifest.testing import (
    commit_changes,
    commit_everything,
    init_git_repository,
    run_git,
    write_app_manifest,
    write_app_record,
    write_repo_file,
)
from update_self_skill.update_ledger import write_version_history_entry
from update_self_skill.update_runtime import Runner
from update_self_skill.update_self import UPDATE_SELF_MERGE_SUBJECT

_NEWS = parse_creation_spec("app:news")


def test_an_update_landed_by_the_skills_own_writers_leaves_a_hardened_app_hardened(
    tmp_path: Path,
) -> None:
    # A workspace with one app its user built, hardened.
    init_git_repository(tmp_path)
    write_repo_file(tmp_path, ".gitignore", "**/.hardened.json*\n")
    write_repo_file(tmp_path, "system/supervisord.conf", "")
    template = commit_everything(tmp_path, "Initial workspace commit")
    write_app_manifest(
        tmp_path,
        "news",
        'name = "news"\ndisplay_name = "News"\nicon = "icon.svg"\n',
        True,
    )
    write_app_record(tmp_path, "news", "news", {})
    commit_everything(tmp_path, "Build news")
    mark_hardened(
        tmp_path,
        [_NEWS],
        "HEAD",
        HardenOperation.CRYSTALLIZE,
        datetime.now(tz=timezone.utc),
    )

    # The update: the upstream template merged under the skill's subject, the worker's own commit
    # to the user's app, then the skill's record of the new version.
    run_git(tmp_path, ("checkout", "-q", "-b", "upstream", template))
    commit_changes(
        tmp_path,
        {"docs/whats-new.md": "the next release\n"},
        "Release the next template",
    )
    run_git(tmp_path, ("checkout", "-q", "main"))
    run_git(
        tmp_path,
        (
            "merge",
            "-q",
            "--no-ff",
            "-m",
            f"{UPDATE_SELF_MERGE_SUBJECT} (minds-v9.9.9)",
            "upstream",
        ),
    )
    merge = run_git(tmp_path, ("rev-parse", "HEAD")).strip()
    commit_changes(
        tmp_path,
        {"system/apps/news/uv.lock": "version = 1\n"},
        "Relock news against the new template",
    )
    write_version_history_entry(tmp_path, Runner(), "minds-v9.9.9", merge, "2026-12-10")

    assert compute_hardening(tmp_path, _NEWS).state is HardeningState.HARDENED

    # The workspace's own change after it is still seen.
    commit_changes(
        tmp_path, {"system/apps/news/server.py": "PORT = 2\n"}, "A chat changes news"
    )
    assert compute_hardening(tmp_path, _NEWS).state is HardeningState.CHANGED
