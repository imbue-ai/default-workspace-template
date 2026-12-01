import json
from pathlib import Path
from typing import Any, Final

import pytest

from workspace_themes.workspace_color import (
    IMBUE_PRIMARY,
    KEY_NAMES,
    WorkspaceColorRecord,
    contrast,
    key_properties,
    normalize_hex,
    read_workspace_color,
    readable_primary,
    render_workspace_color_css,
    to_fixed,
    workspace_color_revision,
    workspace_keys,
    write_workspace_color,
)

# The keys the design spec's own color.js computes, from testdata/generate_workspace_color_golden.mjs.
_GOLDEN: Final[dict[str, dict[str, Any]]] = json.loads(
    (Path(__file__).parent / "testdata" / "workspace_color_golden.json").read_text(
        encoding="utf-8"
    )
)
_TOKENS_CSS: Final[Path] = (
    Path(__file__).resolve().parents[3] / "workspace_ui" / "src" / "tokens.css"
)


@pytest.mark.parametrize("pick", sorted(_GOLDEN))
def test_the_keys_match_what_color_js_computes(pick: str) -> None:
    expected = _GOLDEN[pick]

    keys = workspace_keys(pick)

    assert readable_primary(pick).is_moved == expected["moved"]
    for name in KEY_NAMES:
        key = getattr(keys, name)
        golden = expected["keys"][name]
        assert key.hex == golden["hex"], name
        assert key.lightness == pytest.approx(golden["L"], abs=1e-4), name
        assert key.chroma == pytest.approx(golden["C"], abs=1e-4), name
        assert key.hue == pytest.approx(golden["h"], abs=1e-4), name
    assert dict(key_properties(keys)) == expected["properties"]


def test_the_default_keys_in_tokens_css_are_imbue_s_courage() -> None:
    tokens = _TOKENS_CSS.read_text(encoding="utf-8")

    for name, value in key_properties(workspace_keys(IMBUE_PRIMARY)):
        # tokens.css writes the numbers without trailing zeros (175.7 for 175.70).
        written = value if value.startswith("#") else value.rstrip("0").rstrip(".")
        assert f"{name}: {written};" in tokens, name


@pytest.mark.parametrize("pick", [*sorted(_GOLDEN), "#7f00ff", "#00ffff", "#a8a8a8"])
def test_the_primary_s_own_text_reads_on_it(pick: str) -> None:
    primary = readable_primary(pick).primary

    best = max(contrast(primary.hex, "#ffffff"), contrast(primary.hex, "#000000"))
    assert best >= 4.5


def test_to_fixed_rounds_halves_up_like_javascript() -> None:
    assert to_fixed(0.125, 2) == "0.13"
    assert to_fixed(2.5, 0) == "3"
    assert to_fixed(175.7, 2) == "175.70"
    assert to_fixed(0.0, 4) == "0.0000"


def test_a_hex_colour_is_normalized_or_refused() -> None:
    assert normalize_hex(" #0B292B ") == "#0b292b"
    assert normalize_hex("abc") == "#aabbcc"
    assert normalize_hex("#12345") is None
    assert normalize_hex("teal") is None


def test_the_stylesheet_sets_the_keys_only_when_a_colour_is_kept() -> None:
    none_kept = render_workspace_color_css(WorkspaceColorRecord(hex=None))
    teal = render_workspace_color_css(WorkspaceColorRecord(hex="#0b292b"))

    assert "--key-" not in none_kept
    assert teal.startswith(
        "/* The keys for the workspace colour #0b292b. */\n:root {\n"
    )
    for name, value in _GOLDEN["#0b292b"]["properties"].items():
        assert f"  {name}: {value};\n" in teal


def test_the_revision_changes_with_the_colour() -> None:
    assert workspace_color_revision(WorkspaceColorRecord(hex=None)) == "1-default"
    assert workspace_color_revision(WorkspaceColorRecord(hex="#0b292b")) == "1-0b292b"


def test_a_kept_colour_reads_back_and_a_broken_one_reads_as_none(
    tmp_path: Path,
) -> None:
    state_path = tmp_path / "state" / "workspace_color.json"
    assert read_workspace_color(state_path) == WorkspaceColorRecord(hex=None)

    write_workspace_color(state_path, WorkspaceColorRecord(hex="#0b292b"))
    assert read_workspace_color(state_path) == WorkspaceColorRecord(hex="#0b292b")

    state_path.write_text('{"hex": "#0B292B"}', encoding="utf-8")
    assert read_workspace_color(state_path) == WorkspaceColorRecord(hex="#0b292b")

    state_path.write_text('{"hex": "teal"}', encoding="utf-8")
    assert read_workspace_color(state_path) == WorkspaceColorRecord(hex=None)

    state_path.write_text("not json", encoding="utf-8")
    assert read_workspace_color(state_path) == WorkspaceColorRecord(hex=None)
