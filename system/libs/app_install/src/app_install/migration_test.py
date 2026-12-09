import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from app_install.cli import main
from app_install.errors import AppAlreadyRegisteredError
from app_install.errors import AppNotFoundError
from app_install.migration import migrate_app
from app_install.operations import add_app
from app_install.operations import check
from app_install.testing import never_bound
from app_install.testing import write_app_file
from app_install.testing import write_user_app
from app_install.testing import write_workspace_file
from app_manifest.manifest import ManifestReadMode
from app_manifest.manifest import load_manifest
from app_manifest.records import AppOrigin
from app_manifest.records import AppRecord
from app_manifest.records import RecordReference
from app_manifest.records import load_record

# The program file the scaffold wrote for an app before program files were generated.
_HAND_WRITTEN_CONF = """\
[program:{name}]
command=python3 system/services/oom_priority/bin/oom_tag_service.py user bash -c "python3 system/scripts/workspace_bare_scripts/venv_links.py ensure-project system/apps/{package} && uv sync --locked --project system/apps/{package} && python3 system/scripts/forward_port.py --manifest system/apps/{package}/app.toml --url http://localhost:{port} && exec {entry_point}"
directory=/home/user/workspace
autostart=true
autorestart=true
startsecs=30
startretries=5
stopasgroup=true
killasgroup=true
stdout_logfile=/var/log/supervisor/{name}-stdout.log
stderr_logfile=/var/log/supervisor/{name}-stderr.log
stdout_logfile_maxbytes=10MB
stderr_logfile_maxbytes=10MB
stdout_logfile_backups=3
stderr_logfile_backups=3
"""

_OLD_LAYOUT_TABLES = """
# What was built for the app outside its folder.
[[references]]
path = ".agents/skills/weekly-review"
note = "Drives the weekly summary"

[[references]]
path = ".agents/skills/notes-export"
note = "Exports notes through its own Python project"

[[references]]
path = "docs/notes.md"
note = "Describes the notes format"

[scope]
exclude = ["system/apps/notes/fixtures/**", ".agents/skills/weekly-review/samples/**", "docs/drafts/**"]
"""


def _write_old_layout_app(repo_root: Path, entry_point: str = "system/apps/notes/.venv/bin/notes") -> str:
    """An app as the scaffold and an agent left it before apps had a record."""
    package = write_user_app(repo_root, "notes", _OLD_LAYOUT_TABLES)
    write_workspace_file(
        repo_root,
        "system/supervisord.conf.d/notes.conf",
        _HAND_WRITTEN_CONF.format(name="notes", package=package, port=8087, entry_point=entry_point),
    )
    write_workspace_file(repo_root, ".agents/skills/weekly-review/SKILL.md", "# Weekly review\n")
    write_workspace_file(repo_root, ".agents/skills/weekly-review/samples/one.md", "a sample\n")
    write_workspace_file(repo_root, ".agents/skills/notes-export/SKILL.md", "# Export\n")
    write_workspace_file(repo_root, ".agents/skills/notes-export/python/pyproject.toml", "[project]\nname = 'x'\n")
    write_workspace_file(repo_root, "docs/notes.md", "# Notes format\n")
    write_workspace_file(repo_root, "system/routines/notes-nightly.toml", 'title = "Tidy notes"\napp = "notes"\n')
    write_workspace_file(repo_root, "system/routines/morning-digest.toml", 'title = "Digest"\napp = "digest"\n')
    return package


def _tree(repo_root: Path) -> dict[str, str]:
    """Every file and link of the tree with what it holds, for telling whether anything changed."""
    return {
        path.relative_to(repo_root).as_posix(): (
            f"-> {path.readlink()}" if path.is_symlink() else path.read_text(encoding="utf-8")
        )
        for path in sorted(repo_root.rglob("*"))
        if path.is_symlink() or path.is_file()
    }


def test_converting_an_app_moves_its_routines_into_its_directory_and_records_its_references(tmp_path: Path) -> None:
    package = _write_old_layout_app(tmp_path)

    outcome = migrate_app(tmp_path, package, never_bound, is_dry_run=False, is_program_file_replaced=False)

    assert (outcome.is_converted, outcome.problems) == (True, ())
    assert outcome.plan.moves == (
        ("system/routines/notes-nightly.toml", "system/apps/notes/routines/notes-nightly.toml"),
    )
    assert outcome.plan.notes == (
        "the scope exclusion '.agents/skills/weekly-review/samples/**' names nothing inside the app and is dropped",
        "the scope exclusion 'docs/drafts/**' names nothing inside the app and is dropped",
    )
    # The record keeps the port the app already ran on, and lists everything the manifest named.
    assert load_record(tmp_path, "notes") == AppRecord(
        name="notes",
        package="notes",
        port=8087,
        origin=AppOrigin.LOCAL,
        references=(
            RecordReference(path=".agents/skills/weekly-review", note="Drives the weekly summary"),
            RecordReference(path=".agents/skills/notes-export", note="Exports notes through its own Python project"),
            RecordReference(path="docs/notes.md", note="Describes the notes format"),
        ),
    )
    # A skill stays where it is, with or without a Python project of its own.
    skill = tmp_path / ".agents" / "skills" / "weekly-review"
    assert skill.is_dir() and not skill.is_symlink()
    assert not (tmp_path / "system" / "apps" / "notes" / "skills").exists()
    assert (tmp_path / "system" / "apps" / "notes" / "routines" / "notes-nightly.toml").is_file()
    assert (tmp_path / "system" / "routines" / "morning-digest.toml").is_file()
    assert not (tmp_path / "system" / "routines" / "notes-nightly.toml").exists()
    assert (tmp_path / ".agents" / "skills" / "notes-export" / "python" / "pyproject.toml").is_file()
    manifest_text = (tmp_path / "system" / "apps" / "notes" / "app.toml").read_text()
    manifest = load_manifest(tmp_path / "system" / "apps" / "notes" / "app.toml", mode=ManifestReadMode.STRICT)
    assert "[[references]]" not in manifest_text
    assert manifest.references == ()
    assert [str(glob) for glob in manifest.scope.exclude] == ["fixtures/**"]
    conf = (tmp_path / "system" / "supervisord.conf.d" / "notes.conf").read_text()
    assert conf.startswith("# Generated by app-install from system/apps/notes/app.toml")
    assert "--url http://localhost:8087" in conf
    assert check(tmp_path) == ()


def test_a_reference_to_a_routine_the_conversion_moves_into_the_app_is_not_carried_into_the_record(
    tmp_path: Path,
) -> None:
    package = _write_old_layout_app(tmp_path)
    manifest = tmp_path / "system" / "apps" / package / "app.toml"
    manifest.write_text(
        manifest.read_text()
        + '\n[[references]]\npath = "system/routines/notes-nightly.toml"\nnote = "Tidies the notes every night"\n'
    )

    outcome = migrate_app(tmp_path, package, never_bound, is_dry_run=False, is_program_file_replaced=False)

    assert (outcome.is_converted, outcome.problems) == (True, ())
    assert "system/routines/notes-nightly.toml" not in [
        reference.path for reference in load_record(tmp_path, "notes").references
    ]
    assert (
        "the reference 'system/routines/notes-nightly.toml' is dropped: the routine moves into the app"
        in outcome.plan.notes
    )
    assert check(tmp_path) == ()


def test_a_dry_run_says_what_would_happen_and_changes_nothing(tmp_path: Path) -> None:
    package = _write_old_layout_app(tmp_path)
    before = _tree(tmp_path)

    outcome = migrate_app(tmp_path, package, never_bound, is_dry_run=True, is_program_file_replaced=False)

    assert (outcome.is_converted, outcome.problems, outcome.plan.port) == (False, (), 8087)
    assert len(outcome.plan.moves) == 1
    assert _tree(tmp_path) == before


def test_an_app_whose_program_file_is_not_what_its_manifest_generates_is_left_exactly_as_it_was(
    tmp_path: Path,
) -> None:
    # The program runs under a secret file the manifest does not declare.
    wrapped = "python3 system/scripts/with_secrets.py data/.secrets/notes.env -- system/apps/notes/.venv/bin/notes"
    package = _write_old_layout_app(tmp_path, entry_point=wrapped)
    before = _tree(tmp_path)

    outcome = migrate_app(tmp_path, package, never_bound, is_dry_run=False, is_program_file_replaced=False)

    assert outcome.is_converted is False
    assert len(outcome.problems) == 1
    assert outcome.problems[0].startswith(
        "system/supervisord.conf.d/notes.conf is not what the app's manifest generates"
    )
    assert "with_secrets.py data/.secrets/notes.env" in outcome.problems[0]
    assert _tree(tmp_path) == before


def test_declaring_how_the_app_runs_makes_the_same_app_convertible(tmp_path: Path) -> None:
    wrapped = "python3 system/scripts/with_secrets.py data/.secrets/notes.env -- system/apps/notes/.venv/bin/notes"
    package = _write_old_layout_app(tmp_path, entry_point=wrapped)
    manifest = tmp_path / "system" / "apps" / package / "app.toml"
    manifest.write_text(manifest.read_text() + '\n[[secrets]]\nfile = "notes"\nvariables = ["NOTES_API_KEY"]\n')

    outcome = migrate_app(tmp_path, package, never_bound, is_dry_run=False, is_program_file_replaced=False)

    assert (outcome.is_converted, outcome.problems) == (True, ())
    assert check(tmp_path) == ()


def test_a_switched_off_app_converts_with_its_program_file_replaced_and_each_dropped_line_noted(
    tmp_path: Path,
) -> None:
    package = _write_old_layout_app(tmp_path)
    conf = tmp_path / "system" / "supervisord.conf.d" / "notes.conf"
    conf.write_text(
        conf.read_text().replace("autostart=true", "autostart=false").replace("autorestart=true", "autorestart=false")
    )
    before = _tree(tmp_path)

    refused = migrate_app(tmp_path, package, never_bound, is_dry_run=False, is_program_file_replaced=False)
    assert refused.is_converted is False
    assert "--replace-program-files" in refused.problems[0]
    assert _tree(tmp_path) == before

    outcome = migrate_app(tmp_path, package, never_bound, is_dry_run=False, is_program_file_replaced=True)

    assert (outcome.is_converted, outcome.problems) == (True, ())
    assert (
        "system/supervisord.conf.d/notes.conf is replaced by the generated file, which drops: "
        "['autostart=false', 'autorestart=false']"
    ) in outcome.plan.notes
    assert "autostart=true" in conf.read_text()
    assert check(tmp_path) == ()


def test_an_app_registered_without_a_manifest_converts_on_its_old_port_once_it_has_one(tmp_path: Path) -> None:
    write_app_file(tmp_path, "shelf", "app.toml", 'name = "shelf"\ndisplay_name = "Shelf"\nicon = "icon.svg"\n')
    write_app_file(tmp_path, "shelf", "icon.svg", "<svg/>")
    write_workspace_file(
        tmp_path,
        "system/supervisord.conf.d/shelf.conf",
        "[program:shelf]\n"
        'command=bash -c "python3 system/scripts/forward_port.py --url http://localhost:8086 --name shelf '
        '--icon-file system/apps/shelf/icon.svg && exec shelf"\n'
        "startretries=1000000\n",
    )

    outcome = migrate_app(tmp_path, "shelf", never_bound, is_dry_run=False, is_program_file_replaced=True)

    assert (outcome.is_converted, outcome.problems, outcome.plan.port) == (True, (), 8086)
    assert any("startretries=1000000" in note for note in outcome.plan.notes)
    assert load_record(tmp_path, "shelf").port == 8086
    assert check(tmp_path) == ()


@pytest.mark.parametrize("is_program_file_replaced", [False, True])
def test_a_program_file_that_already_passes_the_port_converts_with_its_port_line_kept(
    tmp_path: Path, is_program_file_replaced: bool
) -> None:
    package = _write_old_layout_app(tmp_path)
    conf = tmp_path / "system" / "supervisord.conf.d" / "notes.conf"
    conf.write_text(conf.read_text().replace("directory=", 'environment=NOTES_PORT="8087"\ndirectory='))

    outcome = migrate_app(
        tmp_path, package, never_bound, is_dry_run=False, is_program_file_replaced=is_program_file_replaced
    )

    assert (outcome.is_converted, outcome.problems) == (True, ())
    assert not any("NOTES_PORT" in note for note in outcome.plan.notes)
    assert 'environment=NOTES_PORT="8087"' in conf.read_text()
    assert check(tmp_path) == ()


def test_a_program_file_spelled_differently_but_read_the_same_by_supervisord_converts_dropping_nothing(
    tmp_path: Path,
) -> None:
    package = _write_old_layout_app(tmp_path)
    conf = tmp_path / "system" / "supervisord.conf.d" / "notes.conf"
    conf.write_text(
        conf.read_text()
        .replace("autostart=true", "Autostart = true")
        .replace("autorestart=true", "autorestart: true ")
    )

    outcome = migrate_app(tmp_path, package, never_bound, is_dry_run=False, is_program_file_replaced=False)

    assert (outcome.is_converted, outcome.problems) == (True, ())
    assert not any("notes.conf" in note for note in outcome.plan.notes)
    assert check(tmp_path) == ()


def test_a_program_file_that_passes_the_port_is_refused_at_what_else_differs(tmp_path: Path) -> None:
    package = _write_old_layout_app(tmp_path)
    conf = tmp_path / "system" / "supervisord.conf.d" / "notes.conf"
    conf.write_text(
        conf.read_text()
        .replace("directory=", 'environment=NOTES_PORT="8087"\ndirectory=')
        .replace("autostart=true", "autostart=false")
    )

    outcome = migrate_app(tmp_path, package, never_bound, is_dry_run=False, is_program_file_replaced=False)

    assert outcome.is_converted is False
    assert outcome.problems[0].endswith("It first differs at: autostart=false")


@pytest.mark.parametrize(
    "environment_line",
    [
        'environment=NOTES_ACCOUNTS="a@b.c"',
        'environment = NOTES_ACCOUNTS="a@b.c"',
        'environment=\n    NOTES_ACCOUNTS="a@b.c"',
    ],
)
def test_replacing_a_program_file_never_drops_its_environment(tmp_path: Path, environment_line: str) -> None:
    package = _write_old_layout_app(tmp_path)
    conf = tmp_path / "system" / "supervisord.conf.d" / "notes.conf"
    conf.write_text(conf.read_text().replace("directory=", f"{environment_line}\ndirectory="))
    before = _tree(tmp_path)

    outcome = migrate_app(tmp_path, package, never_bound, is_dry_run=False, is_program_file_replaced=True)

    assert outcome.is_converted is False
    assert 'NOTES_ACCOUNTS="a@b.c"' in outcome.problems[0]
    assert _tree(tmp_path) == before


def test_replacing_a_program_file_never_drops_a_program_it_runs(tmp_path: Path) -> None:
    package = _write_old_layout_app(tmp_path)
    conf = tmp_path / "system" / "supervisord.conf.d" / "notes.conf"
    conf.write_text(conf.read_text() + "\n[program:notes-sync]\ncommand=system/apps/notes/.venv/bin/notes-sync\n")
    before = _tree(tmp_path)

    outcome = migrate_app(tmp_path, package, never_bound, is_dry_run=False, is_program_file_replaced=True)

    assert outcome.is_converted is False
    assert "'[program:notes-sync]'" in outcome.problems[0]
    assert _tree(tmp_path) == before


def test_an_environment_the_manifest_declares_is_kept_when_the_program_file_is_replaced(tmp_path: Path) -> None:
    package = _write_old_layout_app(tmp_path)
    conf = tmp_path / "system" / "supervisord.conf.d" / "notes.conf"
    conf.write_text(conf.read_text().replace("directory=", "environment=NOTES_ACCOUNTS='a@b.c'\ndirectory="))
    manifest = tmp_path / "system" / "apps" / package / "app.toml"
    manifest.write_text(
        manifest.read_text().replace(
            "\n# What was built",
            '\n[run]\nenv = { NOTES_ACCOUNTS = "a@b.c", NOTES_PORT = "{port:main}" }\n\n# What was built',
            1,
        )
    )

    outcome = migrate_app(tmp_path, package, never_bound, is_dry_run=False, is_program_file_replaced=True)

    assert (outcome.is_converted, outcome.problems) == (True, ())
    assert (
        "system/supervisord.conf.d/notes.conf is replaced by the generated file, which drops none of its lines"
        in outcome.plan.notes
    )
    assert 'environment=NOTES_ACCOUNTS="a@b.c",NOTES_PORT="8087"' in conf.read_text()
    assert check(tmp_path) == ()


def _write_old_layout_app_with_a_display_service(repo_root: Path, service_entry_point: str) -> str:
    """The old-layout app with a background program an agent gave a program file by hand, now declared as a
    service in its manifest."""
    package = _write_old_layout_app(repo_root)
    manifest = repo_root / "system" / "apps" / package / "app.toml"
    manifest.write_text(manifest.read_text() + '\n[[services]]\nrole = "display"\ncommand = "notes-display"\n')
    registration = (
        f" && python3 system/scripts/forward_port.py --manifest system/apps/{package}/app.toml "
        "--url http://localhost:8087"
    )
    write_workspace_file(
        repo_root,
        "system/supervisord.conf.d/notes-display.conf",
        _HAND_WRITTEN_CONF.format(
            name="notes-display", package=package, port=8087, entry_point=service_entry_point
        ).replace(registration, ""),
    )
    return package


def test_a_hand_written_program_file_of_a_declared_service_is_replaced_with_the_apps_own(tmp_path: Path) -> None:
    package = _write_old_layout_app_with_a_display_service(tmp_path, "system/apps/notes/.venv/bin/notes-display")

    outcome = migrate_app(tmp_path, package, never_bound, is_dry_run=False, is_program_file_replaced=False)

    assert (outcome.is_converted, outcome.problems) == (True, ())
    assert check(tmp_path) == ()


def test_a_services_program_file_that_is_not_what_the_manifest_generates_keeps_the_app_as_it_was(
    tmp_path: Path,
) -> None:
    package = _write_old_layout_app_with_a_display_service(
        tmp_path, "system/apps/notes/.venv/bin/notes-display --rotate"
    )
    before = _tree(tmp_path)

    outcome = migrate_app(tmp_path, package, never_bound, is_dry_run=False, is_program_file_replaced=False)

    assert outcome.is_converted is False
    assert len(outcome.problems) == 1
    assert outcome.problems[0].startswith(
        "system/supervisord.conf.d/notes-display.conf is not what the app's manifest generates"
    )
    assert "notes-display --rotate" in outcome.problems[0]
    assert _tree(tmp_path) == before


def test_a_conversion_that_fails_part_way_is_taken_back_step_by_step(tmp_path: Path) -> None:
    package = _write_old_layout_app(tmp_path)
    # Something that is not a directory sits where the records are kept, so writing the record fails after the
    # routine has moved and the manifest has been rewritten.
    write_workspace_file(tmp_path, "system/config/apps", "not a directory\n")
    before = _tree(tmp_path)

    outcome = migrate_app(tmp_path, package, never_bound, is_dry_run=False, is_program_file_replaced=False)

    assert outcome.is_converted is False
    assert len(outcome.problems) == 1
    assert outcome.problems[0].startswith("the conversion failed part-way")
    assert _tree(tmp_path) == before
    assert not (tmp_path / "system" / "apps" / "notes" / "routines").exists()


def test_an_app_with_no_program_file_gets_a_port_and_a_generated_one(tmp_path: Path) -> None:
    package = write_user_app(tmp_path, "notes")

    outcome = migrate_app(tmp_path, package, never_bound, is_dry_run=False, is_program_file_replaced=False)

    assert (outcome.is_converted, outcome.plan.port) == (True, 8080)
    assert (tmp_path / "system" / "supervisord.conf.d" / "notes.conf").is_file()
    assert check(tmp_path) == ()


def test_converting_an_app_gives_each_declared_port_a_number_and_keeps_one_its_row_already_has(
    tmp_path: Path,
) -> None:
    ports = '\n[[ports]]\nname = "stream"\nbrowser = true\n\n[[ports]]\nname = "metrics"\n'
    package = write_user_app(tmp_path, "notes", ports)
    write_workspace_file(
        tmp_path,
        "data/.state/apps.toml",
        '[[apps]]\nname = "notes"\nurl = "http://localhost:8087"\n\n'
        '[[apps]]\nname = "notes-stream"\nurl = "http://localhost:8095"\n',
    )

    outcome = migrate_app(tmp_path, package, never_bound, is_dry_run=False, is_program_file_replaced=False)

    assert (outcome.is_converted, outcome.plan.port, outcome.plan.ports) == (
        True,
        8087,
        {"stream": 8095, "metrics": 8080},
    )
    assert load_record(tmp_path, "notes").ports == {"stream": 8095, "metrics": 8080}
    conf = (tmp_path / "system" / "supervisord.conf.d" / "notes.conf").read_text()
    assert "forward_port.py --name notes-stream --url http://localhost:8095 --internal" in conf
    assert check(tmp_path) == ()


def test_a_port_with_a_fixed_number_keeps_an_app_from_converting(tmp_path: Path) -> None:
    package = write_user_app(tmp_path, "notes", '\n[[ports]]\nname = "stream"\nnumber = 9000\n')
    before = _tree(tmp_path)

    outcome = migrate_app(tmp_path, package, never_bound, is_dry_run=False, is_program_file_replaced=False)

    assert outcome.is_converted is False
    assert "gives the ports ['stream'] a number" in outcome.problems[0]
    assert _tree(tmp_path) == before


def test_wiring_programs_keep_an_app_from_converting_until_they_are_services(tmp_path: Path) -> None:
    package = write_user_app(tmp_path, "notes", '\n[wiring]\nprograms = ["notes-display"]\n')
    write_workspace_file(tmp_path, "system/supervisord.conf.d/notes-display.conf", "[program:notes-display]\n")
    before = _tree(tmp_path)

    outcome = migrate_app(tmp_path, package, never_bound, is_dry_run=False, is_program_file_replaced=False)

    assert outcome.is_converted is False
    assert "[wiring] programs ['notes-display']" in outcome.problems[0]
    assert _tree(tmp_path) == before


def test_an_app_that_already_has_a_record_or_no_manifest_is_refused(tmp_path: Path) -> None:
    package = write_user_app(tmp_path, "notes")
    add_app(tmp_path, package, None, never_bound)

    with pytest.raises(AppAlreadyRegisteredError):
        migrate_app(tmp_path, package, never_bound, is_dry_run=False, is_program_file_replaced=False)
    with pytest.raises(AppNotFoundError):
        migrate_app(tmp_path, "missing", never_bound, is_dry_run=False, is_program_file_replaced=False)


def test_the_command_reports_a_conversion_and_an_app_it_left_alone(tmp_path: Path) -> None:
    package = _write_old_layout_app(tmp_path)
    write_app_file(tmp_path, "shelf", "app.toml", 'name = "shelf"\ndisplay_name = "Shelf"\nicon = "icon.svg"\n')
    write_app_file(tmp_path, "shelf", "icon.svg", "<svg/>")
    write_workspace_file(
        tmp_path, "system/supervisord.conf.d/shelf.conf", "[program:shelf]\ncommand=dufs --port 8089\n"
    )
    runner = CliRunner()
    root = ["--repo-root", str(tmp_path)]

    planned = runner.invoke(main, [*root, "migrate", package, "--dry-run"])
    migrated = runner.invoke(main, [*root, "migrate", package])
    unconverted = runner.invoke(main, [*root, "migrate", "shelf"])

    assert (planned.exit_code, json.loads(planned.output)["result"]) == (0, "would_migrate")
    report = json.loads(migrated.output)
    assert (migrated.exit_code, report["result"], report["name"], report["port"]) == (0, "migrated", "notes", 8087)
    assert report["moves"] == [["system/routines/notes-nightly.toml", "system/apps/notes/routines/notes-nightly.toml"]]
    assert [reference["path"] for reference in report["references"]] == [
        ".agents/skills/weekly-review",
        ".agents/skills/notes-export",
        "docs/notes.md",
    ]
    left_alone = json.loads(unconverted.output)
    assert (unconverted.exit_code, left_alone["result"]) == (1, "unconverted")
    assert "system/supervisord.conf.d/shelf.conf is not what the app's manifest generates" in left_alone["problems"][0]

    replaced = runner.invoke(main, [*root, "migrate", "shelf", "--replace-program-files"])

    replaced_report = json.loads(replaced.output)
    assert (replaced.exit_code, replaced_report["result"]) == (0, "migrated")
    assert any(
        note.startswith("system/supervisord.conf.d/shelf.conf is replaced") for note in replaced_report["notes"]
    )
