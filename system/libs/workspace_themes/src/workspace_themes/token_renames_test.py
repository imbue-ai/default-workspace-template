import re
from pathlib import Path

from workspace_themes.token_renames import (
    COMPUTED_TOKEN_READS,
    CSS_TOKEN_RENAMES,
    contract_1_alias_css,
    rename_css_tokens,
    rename_source,
    rename_utilities_in_source,
)


def test_a_custom_property_is_renamed_where_declared_and_where_read() -> None:
    result = rename_css_tokens(
        ":root { --c-bg: #fff; }\n.a { color: var(--c-text-secondary); }"
    )

    assert (
        result.text
        == ":root { --color-surface: #fff; }\n.a { color: var(--color-content-subtle); }"
    )
    assert result.declared == (("--c-bg", "#fff"),)


def test_a_declared_hover_is_dropped_and_a_read_one_reads_the_computed_state() -> None:
    result = rename_css_tokens(
        ":root { --c-accent-hover: #123; }\n.a { background: var(--c-accent-hover); }"
    )

    assert "--c-accent-hover: #123" not in result.text
    assert "var(--_state-hover-primary)" in result.text
    assert result.dropped == ("--c-accent-hover",)


def test_radii_are_renamed_by_value_in_one_pass() -> None:
    text = ".a { border-radius: var(--radius-md); } .b { border-radius: var(--radius-lg); }"

    assert rename_css_tokens(text).text == (
        ".a { border-radius: var(--radius-sm); } .b { border-radius: var(--radius-md); }"
    )


def test_a_type_size_reads_its_value() -> None:
    assert (
        rename_css_tokens(".a { font-size: var(--font-size-helper); }").text
        == ".a { font-size: 12px; }"
    )


def test_an_old_name_that_is_also_a_new_one_is_renamed_once() -> None:
    source = 'const a = "bg-surface bg-page";'

    assert (
        rename_utilities_in_source(source)
        == 'const a = "bg-surface-raised bg-surface";'
    )


def test_utilities_keep_their_variants_and_opacity_and_dropped_ones_take_their_space() -> (
    None
):
    source = 'const a = "flex hover:bg-fill-hover leading-none bg-accent/20 [&_a]:text-accent";'

    assert rename_utilities_in_source(source) == (
        'const a = "flex hover:bg-neutral-hover bg-surface-primary-bold/20 [&_a]:text-surface-primary-bold";'
    )


def test_only_string_literals_are_renamed_and_comments_and_regexes_are_left_alone() -> (
    None
):
    source = (
        "// don't touch text-primary\n"
        "const re = /a'b/g;\n"
        'const s = `p-2 ${on ? "text-faint" : `${x} text-accent`}`;\n'
    )

    assert rename_utilities_in_source(source) == (
        "// don't touch text-primary\n"
        "const re = /a'b/g;\n"
        'const s = `p-2 ${on ? "text-content-subtlest" : `${x} text-surface-primary-bold`}`;\n'
    )


def test_prose_in_a_string_is_not_read_as_classes() -> None:
    source = 'const s = "Shows rounded corners";'

    assert rename_utilities_in_source(source) == source


def test_a_stylesheet_gets_only_the_custom_property_renames() -> None:
    assert rename_source(".text-primary { color: var(--c-accent); }", ".css") == (
        ".text-primary { color: var(--color-surface-primary-bold); }"
    )


def test_every_renamed_token_names_a_contract_2_token_or_a_computed_one() -> None:
    assert all(
        target is None or not target.startswith("--c-")
        for target in CSS_TOKEN_RENAMES.values()
    )


_ALIAS_PATTERN = re.compile(r"^  (--[\w-]+): var\((--[\w-]+)\);$", re.MULTILINE)


def test_an_old_name_is_aliased_only_when_its_token_is_declared() -> None:
    css = contract_1_alias_css(
        frozenset({"--color-surface", "--font-control", "--radius-sm"})
    )

    assert dict(_ALIAS_PATTERN.findall(css)) == {
        "--c-bg": "--color-surface",
        "--c-bg-chat": "--color-surface",
        "--c-bg-sidebar": "--color-surface",
        "--font-display": "--font-control",
    }
    assert contract_1_alias_css(frozenset({"--theme-private"})) == ""


def test_the_page_kit_gives_the_old_names_the_values_a_theme_s_bundle_does() -> None:
    kit_path = (
        Path(__file__).resolve().parents[3]
        / "workspace_ui"
        / "src"
        / "page"
        / "workspace_theme.css"
    )
    kit = dict(_ALIAS_PATTERN.findall(kit_path.read_text(encoding="utf-8")))
    every_token = frozenset(
        target for target in CSS_TOKEN_RENAMES.values() if target is not None
    ) | frozenset(COMPUTED_TOKEN_READS.values())
    bundle = dict(_ALIAS_PATTERN.findall(contract_1_alias_css(every_token)))

    # Under Standard contract 1's display face was the body face, so the kit keeps old headings in it; a theme that
    # sets a control face gives it to them through its bundle, as its contract-1 display face did.
    assert kit.pop("--font-display") == "--font-sans"
    assert bundle.pop("--font-display") == "--font-control"
    assert kit == bundle
