"""The secret aggregation the manifest writer does: declarations found, merged, checked
against the tree's references and the workspace's own files, and rendered into both
halves of the manifest."""

import shutil
import tomllib
from pathlib import Path

import pytest

from publish_template_skill import write_template_manifest as writer

_REPO_ROOT = Path(__file__).resolve().parents[5]

_SKILL_WITH_SECRETS = """---
name: fetch-widgets
description: Fetch widgets.
secrets:
  - file: widget
    variables: [WIDGET_TOKEN, WIDGET_ORG]
    note: "a Widget API token from Settings > API"
metadata:
  author: imbue
---

# Fetch widgets
"""

_APP_WITH_SECRET = """
name = "widget-app"
display_name = "Widget App"
icon = "icon.svg"

[[secrets]]
file = "widget"
variables = ["WIDGET_TOKEN"]
note = "a Widget API token"

[[secrets]]
file = "mailer"
variables = ["SMTP_PASSWORD"]
"""


def _tree(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    (root / "system/apps/widget_app").mkdir(parents=True)
    (root / "system/apps/widget_app/app.toml").write_text(_APP_WITH_SECRET)
    (root / ".agents/skills/fetch-widgets").mkdir(parents=True)
    (root / ".agents/skills/fetch-widgets/SKILL.md").write_text(_SKILL_WITH_SECRETS)
    (root / "system/supervisord.conf.d").mkdir(parents=True)
    (root / "system/supervisord.conf.d/widget-app.conf").write_text(
        '[program:widget-app]\ncommand=bash -c "python3 system/scripts/with_secrets.py data/.secrets/widget.env -- widget-app"\n'
    )
    return root


def _workspace(tmp_path: Path, files: dict[str, str]) -> Path:
    workspace = tmp_path / "workspace"
    (workspace / "data/.secrets").mkdir(parents=True)
    for name, text in files.items():
        (workspace / "data/.secrets" / f"{name}.env").write_text(text)
    return workspace


def test_declarations_from_apps_and_skills_merge_by_file(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    declarations = writer.collect_declarations(
        root, ["system/apps/widget_app", ".agents/skills/fetch-widgets"]
    )
    assert sorted(declarations) == ["mailer", "widget"]
    widget = declarations["widget"]
    assert widget.variables == ["WIDGET_TOKEN", "WIDGET_ORG"]
    assert widget.note == "a Widget API token; a Widget API token from Settings > API"
    assert widget.sources == [
        "system/apps/widget_app/app.toml",
        ".agents/skills/fetch-widgets/SKILL.md",
    ]


def test_a_skill_outside_the_include_paths_is_not_read(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    assert sorted(writer.collect_declarations(root, ["system/apps/widget_app"])) == [
        "mailer",
        "widget",
    ]
    assert writer.collect_declarations(root, ["docs"]) == {}


def test_an_undeclared_reference_and_a_missing_variable_stop_the_publish(
    tmp_path: Path,
) -> None:
    root = _tree(tmp_path)
    declarations = writer.collect_declarations(root, ["system/apps/widget_app"])
    workspace = _workspace(
        tmp_path, {"widget": "WIDGET_TOKEN='t'\n", "mailer": "OTHER='x'\n"}
    )
    problems = writer.check_declarations(
        declarations, {"widget": ["a.conf"], "ghost": ["b.conf"]}, workspace
    )
    assert len(problems) == 2
    assert any(
        "ghost" in problem and "no included app.toml" in problem for problem in problems
    )
    assert any(
        "SMTP_PASSWORD" in problem and "mailer.env" in problem for problem in problems
    )


def test_a_complete_workspace_passes_and_the_check_is_skipped_without_one(
    tmp_path: Path,
) -> None:
    root = _tree(tmp_path)
    declarations = writer.collect_declarations(root, ["system/apps/widget_app"])
    workspace = _workspace(
        tmp_path,
        {"widget": "export WIDGET_TOKEN='t'\n", "mailer": "SMTP_PASSWORD='p'\n"},
    )
    references = {"widget": ["system/supervisord.conf.d/widget-app.conf"]}
    assert writer.check_declarations(declarations, references, workspace) == []
    assert writer.check_declarations(declarations, references, None) == []


@pytest.mark.parametrize(
    "raw",
    [
        {"file": "Widget", "variables": ["A"]},
        {"file": "widget", "variables": []},
        {"file": "widget", "variables": ["1A"]},
        {"file": "widget"},
        {"file": "widget", "variables": ["A"], "note": 3},
        "widget",
    ],
)
def test_a_malformed_declaration_is_refused(raw: object) -> None:
    with pytest.raises(writer.SecretDeclarationError):
        writer._validated_declaration(raw, "app.toml")


def test_the_skill_front_matter_parser_reads_only_the_secrets_list() -> None:
    entries = writer.parse_skill_secrets(_SKILL_WITH_SECRETS)
    assert entries == [
        {
            "file": "widget",
            "variables": ["WIDGET_TOKEN", "WIDGET_ORG"],
            "note": "a Widget API token from Settings > API",
        }
    ]
    assert writer.parse_skill_secrets("---\nname: x\ndescription: y\n---\n# x\n") == []
    assert (
        writer.parse_skill_secrets("# no front matter\nsecrets:\n  - file: x\n") == []
    )


def test_the_rendered_manifest_and_markdown_lines_agree(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    declarations = writer.collect_declarations(root, ["system/apps/widget_app"])
    rendered = writer.render_manifest(
        slug="widget",
        title="Widget",
        description="A widget.",
        version="v1",
        manifest_format="v2",
        thumbnail="template.svg",
        include=["system/apps/widget_app"],
        data_include=[],
        lineage=[],
        secret_declarations=declarations,
    )
    assert (
        '[[requirements.secret]]\nfile = "mailer"\nvariables = ["SMTP_PASSWORD"]\nnote = ""\n'
        in rendered
    )
    assert (
        '[[requirements.secret]]\nfile = "widget"\nvariables = ["WIDGET_TOKEN"]\nnote = "a Widget API token"\n'
        in rendered
    )
    lines = writer.render_requires_secret_lines(declarations)
    assert lines == (
        "- requires_secret: data/.secrets/mailer.env with SMTP_PASSWORD\n"
        "- requires_secret: data/.secrets/widget.env with WIDGET_TOKEN (a Widget API token)\n"
    )
    assert writer.render_requires_secret_lines({}) == ""


def _run_main(
    root: Path, output: Path, *includes: str, previous: Path | None = None
) -> int:
    include_args = [arg for include in includes for arg in ("--include", include)]
    previous_args = ["--previous-manifest", str(previous)] if previous else []
    return writer.main(
        [
            "--slug",
            "w",
            "--title",
            "W",
            "--description",
            "d",
            "--version",
            "v1",
            "--format",
            "v2",
            "--thumbnail",
            "template.svg",
            *include_args,
            *previous_args,
            "--repo-root",
            str(root),
            "--output",
            str(output),
        ]
    )


def test_main_refuses_an_undeclared_reference_and_writes_nothing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _tree(tmp_path)
    (root / "system/supervisord.conf.d/ghost.conf").write_text(
        "[program:ghost]\ncommand=x data/.secrets/ghost.env\n"
    )
    output = tmp_path / "template.toml"

    status = _run_main(
        root, output, "system/apps/widget_app", "system/supervisord.conf.d/ghost.conf"
    )

    assert status == 1
    assert "ghost" in capsys.readouterr().err
    assert not output.exists()


def test_main_refuses_a_previous_manifest_it_cannot_read(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The lineage chain lives only in the manifest being replaced, so an unreadable one
    stops the publish with the writer's own failure rather than a crash."""
    previous = tmp_path / "previous.toml"
    previous.write_text("[template\nslug = \n")
    output = tmp_path / "template.toml"

    status = _run_main(
        _tree(tmp_path), output, "system/apps/widget_app", previous=previous
    )

    assert status == 1
    assert str(previous) in capsys.readouterr().err
    assert not output.exists()


def test_main_writes_a_manifest_alongside_the_stock_workspace_programs(
    tmp_path: Path,
) -> None:
    """Every snapshot carries the base's programs; their secrets are not the template's to declare."""
    root = _tree(tmp_path)
    shutil.copytree(
        _REPO_ROOT / "system/supervisord.conf.d",
        root / "system/supervisord.conf.d",
        dirs_exist_ok=True,
    )
    output = tmp_path / "template.toml"

    assert _run_main(root, output, "system/apps/widget_app") == 0
    assert output.is_file()


def test_rewriting_the_base_table_leaves_the_rest_of_the_manifest_as_published() -> (
    None
):
    """An update rewrites only `[base]`: a published manifest is otherwise the user's."""
    published = writer.render_manifest(
        slug="demo",
        title="Demo",
        description="A demo.",
        version="v1",
        manifest_format="v2",
        thumbnail="template.svg",
        include=["system/apps/demo"],
        data_include=[],
        lineage=[],
        secret_declarations={},
        base_commit="a" * 40,
        shared_references=[".agents/shared/references/glossary.md"],
    )

    rewritten = writer.replace_base_table(
        published, "a" * 40, [".agents/shared/references/glossary.md"]
    )
    updated = writer.replace_base_table(
        published, "b" * 40, [".agents/shared/references/apps/code.md"]
    )

    assert rewritten == published
    assert updated == published.replace("a" * 40, "b" * 40).replace(
        "references/glossary.md", "references/apps/code.md"
    )


_HAND_EDITED_MANIFEST = """format = "v2"

[template]
slug = "demo"
# the user's own note on the title
title = "Demo"
description = "A demo."
thumbnail = "template.svg"
version = "v3"
# How this template is derived.
[recipe]
include = ["system/apps/demo"]
"""


@pytest.mark.parametrize(
    "existing_base",
    [
        None,
        '[base]  # generated\ncommit = "{old}"\n\nshared_references = []\n',
        '[ base ]\ncommit = "{old}"\nshared_references = []\n',
    ],
)
def test_rewriting_the_base_table_of_a_hand_edited_manifest_keeps_it_valid(
    existing_base: str | None,
) -> None:
    """The published manifest is edited by hand before every push, so its layout is not
    the generated one: a comment among `[template]`'s keys, no blank line before the next
    table's comment, a header with a comment or spaces, a blank line inside `[base]`."""
    manifest = _HAND_EDITED_MANIFEST
    if existing_base is not None:
        manifest = manifest.replace(
            "# How this", existing_base.format(old="a" * 40) + "# How this"
        )
    references = [".agents/shared/references/glossary.md"]

    rewritten = writer.replace_base_table(manifest, "b" * 40, references)

    parsed = tomllib.loads(rewritten)
    assert parsed["template"] == tomllib.loads(_HAND_EDITED_MANIFEST)["template"]
    assert parsed["base"] == {"commit": "b" * 40, "shared_references": references}
    assert "# the user's own note on the title" in rewritten
    assert "# How this template is derived.\n[recipe]" in rewritten
    assert writer.replace_base_table(rewritten, "b" * 40, references) == rewritten
