"""What ``review_template.py`` tells an adopting agent about a template from an older release.

The fixture is the case the report exists for: a template published on one template
release, adopted by a workspace on a later one that changed a shared reference the
template's skill follows, renamed a command it runs and renamed a skill it invokes.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

_SKILL = ".agents/skills/digest/SKILL.md"
_CORE = ".agents/shared/references/core.md"
_GUIDE = "docs/digest.md"
_GUIDE_TEXT = "# Digest\n\nStep one.\nStep two.\nStep three.\nStep four.\n"


def _env() -> dict[str, str]:
    return {
        **os.environ,
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_SYSTEM": os.devnull,
        "GIT_AUTHOR_NAME": "Test",
        "GIT_AUTHOR_EMAIL": "t@example.invalid",
        "GIT_COMMITTER_NAME": "Test",
        "GIT_COMMITTER_EMAIL": "t@example.invalid",
    }


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
        env=_env(),
    ).stdout.strip()


def _commit(repo: Path, files: dict[str, str], message: str) -> str:
    for relative, text in files.items():
        path = repo / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", message)
    return _git(repo, "rev-parse", "HEAD")


def _releases(root: Path) -> tuple[Path, str]:
    """The template repo at release one; returns (repo, release one)."""
    upstream = root / "upstream"
    upstream.mkdir()
    _git(upstream, "init", "-q", "-b", "main")
    release_one = _commit(
        upstream,
        {
            "pyproject.toml": '[project]\nname = "tools"\n\n[project.scripts]\n'
            'old-cmd = "tools.digest:main"\n',
            _CORE: "# Core\n\nRun the digest weekly.\n",
            ".agents/skills/old-skill/SKILL.md": "---\nname: old-skill\n---\n",
            _GUIDE: _GUIDE_TEXT,
        },
        "Template release one",
    )
    return upstream, release_one


def _template_on(
    root: Path,
    upstream: Path,
    release_one: str,
    *,
    records_base: bool,
    also_reads: str | None = None,
    extra_files: dict[str, str] | None = None,
) -> Path:
    template = root / "template"
    _git(root, "clone", "-q", str(upstream), str(template))
    files = {
        _SKILL: "---\nname: digest\n---\n\n"
        f"Read `{_CORE}`, run `old-cmd`, then hand over to the `old-skill` skill.\n"
        + (f"Then read `{also_reads}`.\n" if also_reads else ""),
        **(extra_files or {}),
    }
    if records_base:
        files["template.toml"] = (
            f'[base]\ncommit = "{release_one}"\nshared_references = ["{_CORE}"]\n'
        )
    _commit(template, files, "template: digest")
    return template


def _workspace_on_release_two(root: Path, upstream: Path) -> Path:
    _git(upstream, "mv", ".agents/skills/old-skill", ".agents/skills/new-skill")
    _commit(
        upstream,
        {
            "pyproject.toml": '[project]\nname = "tools"\n\n[project.scripts]\n'
            'new-cmd = "tools.digest:main"\n',
            _CORE: "# Core\n\nRun the digest daily.\n",
        },
        "Template release two",
    )
    workspace = root / "workspace"
    _git(root, "clone", "-q", str(upstream), str(workspace))
    _commit(workspace, {"notes.md": "mine\n"}, "Initial workspace commit")
    return workspace


def _review(workspace: Path, template: Path) -> str:
    return _review_run(workspace, template).stdout


def _review_run(workspace: Path, template: Path) -> subprocess.CompletedProcess[str]:
    _git(workspace, "fetch", "-q", str(template), "main")
    fetched = _git(workspace, "rev-parse", "FETCH_HEAD")

    def run(module: str, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-m", module, *args],
            cwd=workspace,
            capture_output=True,
            text=True,
            env=_env(),
        )

    trial = run("agents_shared.merge_template", "trial", "--fetched", fetched)
    assert trial.returncode == 0, trial.stderr
    review = run(
        "agents_shared.review_template",
        "--fetched",
        fetched,
        "--worktree",
        json.loads(trial.stdout)["worktree"],
    )
    assert review.returncode == 0, review.stderr
    return review


def test_the_review_shows_what_changed_under_the_template_and_where_it_uses_retired_names(
    tmp_path: Path,
) -> None:
    upstream, release_one = _releases(tmp_path)
    template = _template_on(tmp_path, upstream, release_one, records_base=True)
    workspace = _workspace_on_release_two(tmp_path, upstream)

    report = _review(workspace, template)

    assert f"Template base: {release_one} (from the template's manifest)" in report
    assert f"- {_CORE}: differs here" in report
    assert "-Run the digest weekly.\n+Run the digest daily." in report
    assert "- command `old-cmd` (pyproject.toml); the same code runs as new-cmd" in report
    assert "- skill `old-skill`, renamed `new-skill`" in report
    assert f"- `old-cmd` at {_SKILL}:5:" in report
    assert f"- `old-skill` at {_SKILL}:5:" in report


def test_a_template_published_before_the_record_is_reviewed_from_its_history(
    tmp_path: Path,
) -> None:
    upstream, release_one = _releases(tmp_path)
    template = _template_on(tmp_path, upstream, release_one, records_base=False)
    workspace = _workspace_on_release_two(tmp_path, upstream)

    report = _review(workspace, template)

    assert f"Template base: {release_one} (from the template's published history)" in report
    assert "listed by a crawl of the template's skills" in report
    assert f"- {_CORE}: differs here" in report
    assert f"- `old-cmd` at {_SKILL}:5:" in report


def test_a_shared_file_the_template_names_that_exists_nowhere_is_reported(
    tmp_path: Path,
) -> None:
    gone = ".agents/shared/references/gone.md"
    upstream, release_one = _releases(tmp_path)
    template = _template_on(
        tmp_path, upstream, release_one, records_base=False, also_reads=gone
    )
    workspace = _workspace_on_release_two(tmp_path, upstream)

    report = _review(workspace, template)

    assert f"- {gone}: in neither the template's base nor this workspace" in report
    assert f"- {gone}: the same here" not in report


def test_a_file_the_template_renamed_from_its_base_is_searched_for_retired_names(
    tmp_path: Path,
) -> None:
    upstream, release_one = _releases(tmp_path)
    template = _template_on(tmp_path, upstream, release_one, records_base=True)
    _git(template, "mv", _GUIDE, "docs/weekly-digest.md")
    _commit(
        template,
        {"docs/weekly-digest.md": _GUIDE_TEXT + "Then run old-cmd.\n"},
        "template: digest v2",
    )
    workspace = _workspace_on_release_two(tmp_path, upstream)

    report = _review(workspace, template)

    assert "- `old-cmd` at docs/weekly-digest.md:7:" in report


def test_a_name_the_template_brings_with_it_is_not_reported_as_retired(
    tmp_path: Path,
) -> None:
    """The template's own app installs `old-cmd` again, so the merged workspace has it."""
    upstream, release_one = _releases(tmp_path)
    template = _template_on(
        tmp_path,
        upstream,
        release_one,
        records_base=True,
        extra_files={
            "system/apps/digest/pyproject.toml": '[project]\nname = "digest"\n\n'
            '[project.scripts]\nold-cmd = "digest.main:main"\n'
        },
    )
    workspace = _workspace_on_release_two(tmp_path, upstream)

    report = _review(workspace, template)

    assert "command `old-cmd`" not in report
    assert "- skill `old-skill`, renamed `new-skill`" in report


def test_a_manifest_that_does_not_parse_is_reviewed_from_history_and_said_so(
    tmp_path: Path,
) -> None:
    upstream, release_one = _releases(tmp_path)
    template = _template_on(
        tmp_path,
        upstream,
        release_one,
        records_base=False,
        extra_files={"template.toml": "[base\ncommit = \n"},
    )
    workspace = _workspace_on_release_two(tmp_path, upstream)

    review = _review_run(workspace, template)

    assert "(from the template's published history)" in review.stdout
    assert "template.toml does not parse" in review.stderr
