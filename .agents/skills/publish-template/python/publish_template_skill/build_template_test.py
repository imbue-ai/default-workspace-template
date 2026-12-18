"""What `build_template.py` actually writes into a published snapshot.

These run the real assembly over a real repo and assert on the files a publisher
ships, because every one of them is read by someone who is not the publisher: a
human browsing GitHub reads the generated README.
"""

import subprocess
import sys
import tomllib
from html.parser import HTMLParser
from pathlib import Path
from xml.etree import ElementTree

import pytest
from update_self_skill.update_ledger import VERSION_HISTORY_STARTER

from publish_template_skill.build_template import (
    AssemblyRequest,
    render_manifest_markdown,
    render_placeholder_thumbnail,
    render_readme,
    reset_to,
)
from publish_template_skill.publish_testing import (
    REAL_ASSEMBLY_TIMEOUT_SECONDS,
    REPO_ROOT,
    git,
    linked_worktree,
    make_source_repo,
    needs_scanners,
    run_assembly,
)
from publish_template_skill.validate_template import load_schema_module
from publish_template_skill.write_template_manifest import render_manifest

_RESOLVE_TEMPLATE_BASE = (
    REPO_ROOT / ".agents/shared/scripts/agents_shared/resolve_template_base.py"
)


def _declare_secret(source: Path) -> None:
    """Give the demo app a `[[secrets]]` declaration, and the live workspace the file it names.

    The env file stays untracked: it is what the writer checks the declaration
    against, never something the snapshot may contain.
    """
    (source / "system/apps/demo/app.toml").write_text(
        'name = "demo"\ndisplay_name = "Demo"\nicon = "icon.svg"\n\n'
        '[[secrets]]\nfile = "demo"\nvariables = ["DEMO_TOKEN"]\nnote = "a Demo API token"\n'
    )
    git(source, "add", "-A")
    git(source, "commit", "-qm", "Declare the demo app's secret")
    (source / "data/.secrets").mkdir(parents=True)
    (source / "data/.secrets/demo.env").write_text("DEMO_TOKEN='x'\n")


def _update_self(source: Path, base_ref: str) -> None:
    """Build a second app, then land an update-self merge of a new template release.

    Afterwards the published app changes again, so it has work on both sides of
    the update -- the shape a user publishing one app out of several has.
    """
    (source / "system/apps/music_scout").mkdir(parents=True)
    (source / "system/apps/music_scout/main.py").write_text("scout = 1\n")
    git(source, "add", "-A")
    git(source, "commit", "-qm", "Build music scout")
    git(source, "checkout", "-q", "-b", "upstream", f"{base_ref}^")
    (source / "system/release_two.md").write_text("two\n")
    git(source, "add", "-A")
    git(source, "commit", "-qm", "Template release two")
    git(source, "checkout", "-q", "-")
    git(
        source,
        "merge",
        "-q",
        "--no-ff",
        "upstream",
        "-m",
        "update-self: merge upstream template (minds-v0.0.2)",
    )
    (source / "system/apps/demo/main.py").write_text("x = 20\n")
    git(source, "add", "-A")
    git(source, "commit", "-qm", "Improve the app being published")


def _resolve_base(source: Path) -> str:
    return subprocess.run(
        [sys.executable, str(_RESOLVE_TEMPLATE_BASE), "--repo", str(source)],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def _assemble(
    cwd: Path,
    base_ref: str,
    *extra: str,
    live_workspace: Path | None = None,
    includes: tuple[str, ...] = ("system/apps/demo", "mcp-servers.json"),
) -> subprocess.CompletedProcess[str]:
    return run_assembly(
        "publish_template_skill.build_template",
        cwd,
        [
            "--base-ref",
            base_ref,
            "--slug",
            "demo",
            "--title",
            "Demo",
            "--description",
            "A demo.",
            *(arg for path in includes for arg in ("--include", path)),
            *extra,
        ],
        live_workspace=live_workspace,
    )


@pytest.fixture(scope="module")
def built_snapshot(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A template assembled by the real script, in a real linked worktree."""
    root = tmp_path_factory.mktemp("publish")
    source, base_ref = make_source_repo(root, has_base_ledger=False)
    _declare_secret(source)
    worktree = linked_worktree(source, root)

    completed = _assemble(
        worktree,
        base_ref,
        "--include",
        "docs/VERSION_HISTORY.md",
        live_workspace=source,
    )

    assert completed.returncode == 0, completed.stdout + completed.stderr
    return worktree


def test_assembly_refuses_to_run_outside_a_throwaway_worktree(tmp_path: Path) -> None:
    """The guard that exists because this once wiped a live workspace.

    Assembly resets the tree and runs `git clean -fdxq`, which deletes
    untracked AND gitignored files -- in a live agent that is `data/`, `.mngr/`,
    and the secrets. Run from a main worktree it must refuse before touching
    anything, rather than succeed and report a publish.
    """
    source, base_ref = make_source_repo(tmp_path)
    (source / "data").mkdir()
    (source / "data/important.db").write_text("PRECIOUS USER DATA")

    completed = _assemble(source, base_ref)

    assert completed.returncode == 2, completed.stdout + completed.stderr
    assert "MAIN worktree" in completed.stderr
    assert (source / "data/important.db").read_text() == "PRECIOUS USER DATA"


@needs_scanners
def test_a_declared_secret_lands_in_both_halves_of_the_manifest(
    built_snapshot: Path,
) -> None:
    """The TOML entry is generated from the app's declaration, and template.md gets
    the matching requires_secret: line, which the validator counts against it."""
    toml_text = (built_snapshot / "template.toml").read_text()
    assert (
        '[[requirements.secret]]\nfile = "demo"\nvariables = ["DEMO_TOKEN"]\n'
        'note = "a Demo API token"\n'
    ) in toml_text
    markdown = (built_snapshot / "template.md").read_text()
    assert (
        "- requires_secret: data/.secrets/demo.env with DEMO_TOKEN (a Demo API token)"
        in markdown
    )
    assert "DEMO_TOKEN='x'" not in markdown
    assert not (built_snapshot / "data/.secrets/demo.env").exists()


@needs_scanners
def test_the_manifest_trio_is_written(built_snapshot: Path) -> None:
    # The three files an adopter's tooling looks for. Absence of the TOML is
    # what marks a repo as the older v1 format, so a missing one is not a
    # cosmetic gap -- it silently changes how the template is read.
    assert (built_snapshot / "template.md").is_file()
    assert (built_snapshot / "template.toml").is_file()
    assert (built_snapshot / "template.svg").is_file()


@needs_scanners
def test_the_readme_is_regenerated_to_describe_this_template(
    built_snapshot: Path,
) -> None:
    """The base README describes the generic workspace template, not this one.

    The repo's landing page is what decides whether anyone boots the thing, so
    assembly overwrites it wholesale rather than leaving the base text.
    """
    readme = (built_snapshot / "README.md").read_text()

    assert "# Demo" in readme
    assert "# base" not in readme
    # The repo does not exist yet, so the call-to-action carries a placeholder
    # creating the repo fills in; the pre-push gate refuses a push that still has it.
    assert "MINDS_TEMPLATE_REPO_URL" in readme


@needs_scanners
def test_snapshot_commits_only_the_empty_version_history(built_snapshot: Path) -> None:
    ledger = subprocess.check_output(
        ["git", "show", "HEAD:docs/VERSION_HISTORY.md"], cwd=built_snapshot
    )
    assert ledger == VERSION_HISTORY_STARTER.encode("utf-8")


@needs_scanners
@pytest.mark.timeout(REAL_ASSEMBLY_TIMEOUT_SECONDS)
def test_assembly_reports_a_version_history_failure(tmp_path: Path) -> None:
    source, base_ref = make_source_repo(tmp_path, has_base_ledger=False)
    worktree = linked_worktree(source, tmp_path)
    original_head = git(worktree, "rev-parse", "HEAD")
    ledger = worktree / "docs/VERSION_HISTORY.md"
    ledger.unlink()
    ledger.mkdir()
    (ledger / "entry.md").write_text(
        "A directory cannot be the version history file.\n"
    )

    completed = _assemble(
        worktree, base_ref, includes=("system/apps/demo", "docs/VERSION_HISTORY.md")
    )

    assert completed.returncode == 7, completed.stdout + completed.stderr
    assert "could not prepare and stage the empty version history" in completed.stderr
    assert git(worktree, "rev-parse", "HEAD") == original_head


@needs_scanners
@pytest.mark.timeout(REAL_ASSEMBLY_TIMEOUT_SECONDS)
def test_private_history_alone_is_nothing_to_publish(tmp_path: Path) -> None:
    source, base_ref = make_source_repo(tmp_path)
    worktree = linked_worktree(source, tmp_path)
    original_head = git(worktree, "rev-parse", "HEAD")

    completed = _assemble(worktree, base_ref, includes=("docs/VERSION_HISTORY.md",))

    assert completed.returncode == 3, completed.stdout + completed.stderr
    assert "nothing to publish" in completed.stderr
    assert git(worktree, "rev-parse", "HEAD") == original_head


def test_assembly_refuses_an_update_self_merge_as_the_base(tmp_path: Path) -> None:
    """The merge's tree and history hold the whole pre-update workspace.

    The script must refuse it before the reset, whatever the caller resolved.
    """
    source, base_ref = make_source_repo(tmp_path)
    _update_self(source, base_ref)
    merge = git(source, "rev-parse", "HEAD^")
    worktree = linked_worktree(source, tmp_path)

    completed = _assemble(worktree, merge)

    assert completed.returncode == 5, completed.stdout + completed.stderr
    assert "Initial workspace commit" in completed.stderr
    assert (worktree / "system/apps/music_scout/main.py").is_file()


@needs_scanners
@pytest.mark.timeout(REAL_ASSEMBLY_TIMEOUT_SECONDS)
def test_an_updated_workspace_publishes_only_the_selected_app(tmp_path: Path) -> None:
    source, base_ref = make_source_repo(tmp_path)
    _update_self(source, base_ref)
    music_scout_commit = git(source, "rev-parse", "HEAD~2")
    resolved = _resolve_base(source)
    worktree = linked_worktree(source, tmp_path)

    completed = _assemble(worktree, resolved)

    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert (worktree / "system/apps/demo/main.py").read_text() == "x = 20\n"
    assert (worktree / "system/release_two.md").is_file()
    assert (worktree / "docs/VERSION_HISTORY.md").read_bytes() == (
        VERSION_HISTORY_STARTER.encode("utf-8")
    )
    assert not (worktree / "system/apps/music_scout").exists()
    history = git(worktree, "rev-list", "HEAD").splitlines()
    assert music_scout_commit not in history


@needs_scanners
@pytest.mark.timeout(REAL_ASSEMBLY_TIMEOUT_SECONDS)
def test_an_agent_created_from_a_published_template_can_publish(tmp_path: Path) -> None:
    """Its history carries the source agent's Initial workspace commit too.

    The published snapshot is parented on the source's marker and the adopter
    clones it with full history, so only the adopter's own, newest marker may
    decide whether a base carries workspace work.
    """
    source, source_base = make_source_repo(tmp_path)
    snapshot = git(
        source, "commit-tree", "HEAD^{tree}", "-p", source_base, "-m", "template: demo"
    )
    git(source, "reset", "-q", "--hard", snapshot)
    git(source, "commit", "-q", "--allow-empty", "-m", "Initial workspace commit")
    (source / "system/apps/demo/main.py").write_text("x = 30\n")
    git(source, "add", "-A")
    git(source, "commit", "-qm", "Remix the adopted app")
    resolved = _resolve_base(source)
    worktree = linked_worktree(source, tmp_path)

    completed = _assemble(worktree, resolved)

    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert (worktree / "system/apps/demo/main.py").read_text() == "x = 30\n"


@needs_scanners
@pytest.mark.timeout(REAL_ASSEMBLY_TIMEOUT_SECONDS)
def test_an_opted_in_data_path_ships_from_the_live_workspace(tmp_path: Path) -> None:
    """The worker's worktree never has the data; only the live workspace does.

    That worktree is a `transfer = "git-worktree"` checkout, which carries no
    gitignored file, and all of `data/` is gitignored -- so the path has to be
    read from the live workspace, and then force-added past the same gitignore
    to reach the commit. Writing the data into the worktree instead would
    manufacture the one precondition production does not supply, and the test
    would pass over a snapshot that ships nothing.
    """
    source, base_ref = make_source_repo(tmp_path)
    (source / "data/demo").mkdir(parents=True)
    (source / "data/demo/seed.json").write_text('{"rows": 1}\n')
    worktree = linked_worktree(source, tmp_path)
    assert not (worktree / "data/demo").exists(), "the checkout must not carry data/"

    completed = _assemble(
        worktree, base_ref, "--data-include", "data/demo", live_workspace=source
    )

    assert completed.returncode == 0, completed.stdout + completed.stderr
    shipped = git(worktree, "ls-tree", "-r", "--name-only", "HEAD").splitlines()
    assert "data/demo/seed.json" in shipped


def _publishable_skill(source: Path, linked: str) -> None:
    """A skill of the workspace's own that follows the base's shared reference and
    `linked`, and a shared reference of the base's."""
    (source / ".agents/skills/digest").mkdir(parents=True)
    (source / ".agents/skills/digest/SKILL.md").write_text(
        "---\nname: digest\ndescription: Builds the digest.\n---\n\n"
        f"Read `.agents/shared/references/core.md`, then `{linked}`.\n"
    )
    git(source, "add", "-A")
    git(source, "commit", "-qm", "the digest skill")


def _with_base_reference(root: Path) -> tuple[Path, str]:
    return make_source_repo(
        root, base_files={".agents/shared/references/core.md": "# Core\n"}
    )


@needs_scanners
@pytest.mark.timeout(REAL_ASSEMBLY_TIMEOUT_SECONDS)
def test_a_skill_following_a_shared_file_the_template_would_not_carry_is_refused(
    tmp_path: Path,
) -> None:
    source, base_ref = _with_base_reference(tmp_path)
    (source / ".agents/shared/references/mine.md").write_text("# Mine\n")
    _publishable_skill(source, ".agents/shared/references/mine.md")
    worktree = linked_worktree(source, tmp_path)

    refused = _assemble(worktree, base_ref, includes=(".agents/skills/digest",))

    assert refused.returncode == 8, refused.stdout + refused.stderr
    assert ".agents/shared/references/mine.md (named by digest)" in refused.stderr
    assert "core.md" not in refused.stderr


@needs_scanners
@pytest.mark.timeout(REAL_ASSEMBLY_TIMEOUT_SECONDS)
def test_the_manifest_records_the_base_and_the_shared_files_the_skills_follow(
    tmp_path: Path,
) -> None:
    source, base_ref = _with_base_reference(tmp_path)
    (source / ".agents/shared/references/mine.md").write_text("# Mine\n")
    _publishable_skill(source, ".agents/shared/references/mine.md")
    worktree = linked_worktree(source, tmp_path)

    completed = _assemble(
        worktree,
        base_ref,
        includes=(".agents/skills/digest", ".agents/shared/references/mine.md"),
    )

    assert completed.returncode == 0, completed.stdout + completed.stderr
    base = tomllib.loads((worktree / "template.toml").read_text())["base"]
    assert base == {
        "commit": git(source, "rev-parse", base_ref),
        "shared_references": [
            ".agents/shared/references/core.md",
            ".agents/shared/references/mine.md",
        ],
    }


def test_a_failing_git_step_reports_what_git_said(
    tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    """The worker reports a failed assembly's stderr verbatim, so git's own reason has
    to be in it."""
    source, _ = make_source_repo(tmp_path)

    with pytest.raises(subprocess.CalledProcessError):
        reset_to(source, "no-such-ref")

    assert "no-such-ref" in capfd.readouterr().err


def test_a_title_outside_ascii_reads_the_same_in_both_halves_of_the_manifest(
    tmp_path: Path,
) -> None:
    """The validator holds template.md's front matter to template.toml, so the user's
    own words, accents and emoji included, have to survive both encodings."""
    title = "Café Digest 🚀"
    description = "Résumé of the week's mail, “quoted” and all."
    (tmp_path / "template.toml").write_text(
        render_manifest(
            slug="demo",
            title=title,
            description=description,
            version="v1",
            manifest_format="v2",
            thumbnail="template.svg",
            include=["system/apps/demo"],
            data_include=[],
            lineage=[],
            secret_declarations={},
        ),
        encoding="utf-8",
    )
    markdown = render_manifest_markdown(
        AssemblyRequest(
            base_ref="HEAD",
            slug="demo",
            title=title,
            description=description,
            include_paths=("system/apps/demo",),
            data_include_paths=(),
        ),
        description,
        "",
    )
    schema = load_schema_module(
        REPO_ROOT
        / ".agents/skills/publish-template/python/publish_template_skill/validate_template.py"
    )

    manifest = schema.load_template_manifest(tmp_path / "template.toml")

    assert manifest.template.title == title
    assert schema.check_markdown_agreement(manifest, markdown) == ()


class _HeroAlt(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.alts: list[str | None] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "img":
            self.alts.append(dict(attrs).get("alt"))


def test_a_title_with_quotes_reads_back_from_the_thumbnail_and_the_readme() -> None:
    """The title lands in an SVG and an HTML attribute, so a quote or an ampersand in
    the user's words must not end the attribute or break the SVG."""
    title = 'The "Daily" Digest & <More>'

    svg = ElementTree.fromstring(render_placeholder_thumbnail(title))
    hero = _HeroAlt()
    hero.feed(render_readme(title, "A digest."))

    assert svg.get("aria-label") == title
    assert hero.alts[0] == title
