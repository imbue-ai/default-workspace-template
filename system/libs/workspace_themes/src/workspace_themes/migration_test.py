from pathlib import Path

from workspace_themes.migration import find_merge_warnings
from workspace_themes.migration import migrate_style_text
from workspace_themes.migration import migrate_theme_folder


def _theme(folder: Path, tokens: str) -> Path:
    folder.mkdir(parents=True)
    (folder / "theme.toml").write_text(
        'contract = 1\nid = "paper"\nname = "Paper"\ndescription = "d"\n[styles]\nfiles = ["tokens.css"]\n',
        encoding="utf-8",
    )
    (folder / "tokens.css").write_text(tokens, encoding="utf-8")
    return folder


def test_a_contract_1_theme_is_renamed_and_moved_to_contract_2(tmp_path: Path) -> None:
    folder = _theme(tmp_path / "paper", ":root {\n  --c-bg: #fefefe;\n  --c-accent: #112233;\n}\n")

    migration = migrate_theme_folder(folder)

    assert (folder / "tokens.css").read_text(encoding="utf-8") == (
        ":root {\n  --surface-page: #fefefe;\n  --primary-surface: #112233;\n}\n"
    )
    assert "contract = 2" in (folder / "theme.toml").read_text(encoding="utf-8")
    assert migration.warnings == ()


def test_running_it_again_changes_nothing(tmp_path: Path) -> None:
    folder = _theme(tmp_path / "paper", ":root { --c-bg: #fefefe; }\n")
    migrate_theme_folder(folder)
    after_first = (folder / "tokens.css").read_text(encoding="utf-8")

    migrate_theme_folder(folder)

    assert (folder / "tokens.css").read_text(encoding="utf-8") == after_first


def test_the_old_control_radius_also_becomes_the_new_one() -> None:
    migrated = migrate_style_text(":root {\n  --radius-md: 2px;\n}\n").text

    assert "--radius-sm: 2px;" in migrated
    assert "--radius-lg: 2px;" in migrated


def test_merged_colours_a_page_colour_and_a_display_face_are_reported() -> None:
    warnings = find_merge_warnings(
        [
            ("--c-bg", "#d4d0c8"),
            ("--c-bg-chat", "#ffffff"),
            ("--font-display", "Tahoma"),
        ]
    )

    assert any("--surface-page" in warning and "--c-bg-chat" in warning for warning in warnings)
    assert any("--font-display" in warning for warning in warnings)
