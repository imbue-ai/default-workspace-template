"""Theme contract 1 to contract 2 (docs/system/design-system.md): rewrites a theme folder's token names in place,
keeping everything else in its files as written, and says what a person should look at.

The names come from ``token_renames``. Beyond the renames, two carry-overs keep a contract-1 theme looking as it did:
- Contract 1's buttons and fields were drawn at ``--radius-md``; contract 2 draws them at ``--radius-lg``. The rename
  moves ``--radius-md`` to ``--radius-sm`` (by value), so a theme that set it also gets ``--radius-lg`` at that value.
- Contract 1's display face (``--font-display``) set titles, buttons and menus; contract 2's control face sets the
  words on things you press, so the face moves there. Headings are drawn in the body face now (reported)."""

import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Final

from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.pure import pure
from pydantic import Field

from workspace_themes.contract import (
    APP_STYLES_DIRECTORY,
    CONTRACT_VERSION,
    STYLE_FILE_SUFFIX,
    THEME_MANIFEST_FILENAME,
)
from workspace_themes.token_renames import CSS_TOKEN_RENAMES, rename_css_tokens

_CONTRACT_LINE_PATTERN: Final = re.compile(
    r"^(\s*contract\s*=\s*)1(\s*(#.*)?)$", re.MULTILINE
)
# Contract 1's control radius, whose declaration also becomes contract 2's.
_CONTROL_RADIUS_SOURCE: Final[str] = "--radius-md"
_CONTROL_RADIUS_TARGET: Final[str] = "--radius-lg"
_DECLARED_CONTROL_RADIUS_PATTERN: Final = re.compile(
    r"(?<![\w-])--radius-sm(\s*:[^;}]*;)"
)

# The page colour, and the content colours contract 1's apps drew their pages in: contract 2 draws app pages in the
# page colour, and the content colours became the raised surface (fields, cards, menus).
PAGE_TOKEN: Final[str] = "--c-bg"
CONTENT_TOKENS: Final[tuple[str, ...]] = ("--c-surface", "--c-bg-chat")
_DISPLAY_FACE_TOKEN: Final[str] = "--font-display"


class StyleMigration(FrozenModel):
    """A style file's text in contract 2's names, and the contract-1 declarations it read and dropped."""

    text: str = Field(description="The rewritten text")
    dropped: tuple[str, ...] = Field(
        default=(), description="Tokens whose declarations were removed"
    )
    declared: tuple[tuple[str, str], ...] = Field(
        default=(),
        description="Each contract-1 token the text declared, with its value",
    )


class FolderMigration(FrozenModel):
    """What moving a theme folder to contract 2 dropped, and what in it a person should look at."""

    dropped: tuple[str, ...] = Field(
        default=(), description="Tokens whose declarations were removed"
    )
    warnings: tuple[str, ...] = Field(
        default=(),
        description="What the theme set that contract 2 cannot keep as it was",
    )


@pure
def migrate_style_text(text: str) -> StyleMigration:
    """Renames every contract-1 token, declared or referenced, and carries the control radius over."""
    result = rename_css_tokens(text)
    declared_names = {name for name, _ in result.declared}
    migrated = result.text
    if (
        _CONTROL_RADIUS_SOURCE in declared_names
        and "--radius-control" not in declared_names
    ):
        migrated = _DECLARED_CONTROL_RADIUS_PATTERN.sub(
            lambda match: f"--radius-sm{match.group(1)}\n  {_CONTROL_RADIUS_TARGET}{match.group(1)}",
            migrated,
            count=1,
        )
    return StyleMigration(
        text=migrated, dropped=result.dropped, declared=result.declared
    )


def _listed(names: Sequence[str], values: Mapping[str, Sequence[str]]) -> str:
    return ", ".join(f"{name} ({' / '.join(values[name])})" for name in names)


@pure
def find_merge_warnings(declared: Sequence[tuple[str, str]]) -> tuple[str, ...]:
    """What a contract-1 theme set that contract 2 cannot keep as it was: tokens that became one with different
    values, a content colour that no longer colours the app pages, and a display face headings no longer use."""
    values: dict[str, list[str]] = {}
    for name, declared_value in declared:
        value = " ".join(declared_value.split()).lower()
        if value not in values.setdefault(name, []):
            values[name].append(value)
    by_target: dict[str, list[str]] = {}
    for name in values:
        target = CSS_TOKEN_RENAMES.get(name)
        if target is not None:
            by_target.setdefault(target, []).append(name)
    warnings: list[str] = []
    for target, names in by_target.items():
        merged_values = {value for name in names for value in values[name]}
        if len(names) > 1 and len(merged_values) > 1:
            warnings.append(
                f"{_listed(names, values)} are one token in contract 2, {target}, which keeps the one declared last; "
                "check it is the colour the theme should have"
            )
    page = values.get(PAGE_TOKEN, [])
    unlike_page = [
        name
        for name in CONTENT_TOKENS
        if any(value not in page for value in values.get(name, []))
    ]
    if unlike_page:
        page_note = (
            f"{PAGE_TOKEN} ({' / '.join(page)})"
            if page
            else f"{PAGE_TOKEN}, which the theme does not set"
        )
        warnings.append(
            f"app pages are drawn in the page colour now, --color-surface (was {page_note}), so "
            f"{_listed(unlike_page, values)} now colours only fields, cards and menus (--color-surface-raised); set "
            "--color-surface to that colour if the pages should keep it"
        )
    if _DISPLAY_FACE_TOKEN in values:
        warnings.append(
            f"{_DISPLAY_FACE_TOKEN} ({' / '.join(values[_DISPLAY_FACE_TOKEN])}) now sets the words on buttons and "
            "other controls (--font-control); headings are drawn in the body face, so restyle the title parts in the "
            "theme's parts if they should keep it"
        )
    return tuple(warnings)


@pure
def migrate_manifest_text(text: str) -> str:
    return _CONTRACT_LINE_PATTERN.sub(rf"\g<1>{CONTRACT_VERSION}\g<2>", text, count=1)


def is_contract_1_theme(folder: Path) -> bool:
    manifest_path = folder / THEME_MANIFEST_FILENAME
    if not manifest_path.is_file():
        return False
    return (
        _CONTRACT_LINE_PATTERN.search(manifest_path.read_text(encoding="utf-8"))
        is not None
    )


def _style_files(folder: Path) -> list[Path]:
    files = sorted(folder.glob(f"*{STYLE_FILE_SUFFIX}"))
    files.extend(sorted((folder / APP_STYLES_DIRECTORY).glob(f"*{STYLE_FILE_SUFFIX}")))
    return [path for path in files if path.is_file()]


def migrate_theme_folder(folder: Path) -> FolderMigration:
    """Rewrites a contract-1 theme folder to contract 2 and says what it dropped and what to look at. A folder
    already on contract 2 is left alone, so running it again changes nothing."""
    if not is_contract_1_theme(folder):
        return FolderMigration()
    dropped: list[str] = []
    declared: list[tuple[str, str]] = []
    for path in _style_files(folder):
        original = path.read_text(encoding="utf-8")
        result = migrate_style_text(original)
        dropped.extend(result.dropped)
        declared.extend(result.declared)
        if result.text != original:
            path.write_text(result.text, encoding="utf-8")
    manifest_path = folder / THEME_MANIFEST_FILENAME
    manifest_path.write_text(
        migrate_manifest_text(manifest_path.read_text(encoding="utf-8")),
        encoding="utf-8",
    )
    return FolderMigration(
        dropped=tuple(dropped), warnings=find_merge_warnings(declared)
    )
