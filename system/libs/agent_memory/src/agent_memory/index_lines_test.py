import pytest

from agent_memory.data_types import PointerLine
from agent_memory.index_lines import INDEX_ONLY_KEY
from agent_memory.index_lines import index_lines_by_key
from agent_memory.index_lines import line_key
from agent_memory.index_lines import parse_pointer_line
from agent_memory.index_lines import pointer_line
from agent_memory.index_lines import replace_key_lines
from agent_memory.index_lines import retarget_pointer_lines
from agent_memory.index_lines import set_pointer


@pytest.mark.parametrize(
    "line",
    [
        "- [Tea](tea.md) — likes tea",
        "- [Tea](tea.md) – likes tea",
        "- [Tea](tea.md) - likes tea",
        "- [Tea](tea.md): likes tea",
        "* [Tea](tea.md) : likes tea",
    ],
)
def test_every_separator_before_the_summary_reads_as_one_pointer_line(line: str) -> None:
    assert parse_pointer_line(line) == PointerLine(title="Tea", file_name="tea.md", hook="likes tea")


def test_a_pointer_line_without_a_summary_has_an_empty_hook() -> None:
    assert parse_pointer_line("- [Tea](tea.md)") == PointerLine(title="Tea", file_name="tea.md", hook="")


def test_a_line_pointing_into_a_folder_names_the_file_alone() -> None:
    assert parse_pointer_line("- [Tea](notes/tea.md) — x") == PointerLine(title="Tea", file_name="tea.md", hook="x")


@pytest.mark.parametrize("line", ["# Heading", "- Always add emoticons", "", "- [Tea](tea.txt) — not a note"])
def test_other_lines_are_not_pointer_lines(line: str) -> None:
    assert parse_pointer_line(line) is None


def test_a_pointer_line_belongs_to_its_note_and_every_other_line_to_the_index() -> None:
    assert line_key("- [Tea](tea.md) — x") == "tea.md"
    assert line_key("# Heading") == INDEX_ONLY_KEY
    assert line_key("- loose line") == INDEX_ONLY_KEY


def test_a_line_pointing_at_the_readme_or_the_index_belongs_to_the_index() -> None:
    assert line_key("- [README](README.md)") == INDEX_ONLY_KEY
    assert line_key("- [Index](MEMORY.md)") == INDEX_ONLY_KEY
    assert line_key("- [Hidden](.hidden.md)") == INDEX_ONLY_KEY


def test_the_index_s_lines_group_by_the_note_each_belongs_to() -> None:
    text = "# Index\n- [A](a.md) — 1\n- [B](b.md)\n- [A](a.md) — 2\n"
    assert index_lines_by_key(text) == {
        INDEX_ONLY_KEY: ["# Index", ""],
        "a.md": ["- [A](a.md) — 1", "- [A](a.md) — 2"],
        "b.md": ["- [B](b.md)"],
    }
    assert index_lines_by_key(None) == {}


def test_a_written_pointer_line_uses_the_em_dash_and_one_line_text() -> None:
    assert (
        pointer_line("Likes\ntea", "likes-tea.md", "user  likes\ntea")
        == "- [Likes tea](likes-tea.md) — user likes tea"
    )


def test_replacing_a_key_s_lines_keeps_every_other_line() -> None:
    text = "# Index\n- [A](a.md) — 1\n- [B](b.md)\n- [A](a.md) — 2\n"
    assert replace_key_lines(text, "a.md", ["- [A](a.md) — 1", "- [A](a.md) — 2"], []) == "# Index\n- [B](b.md)\n"
    assert replace_key_lines(text, "a.md", ["- [A](a.md) — 1", "- [A](a.md) — 2"], ["- [A](a.md) — 3"]) == (
        "# Index\n- [A](a.md) — 3\n- [B](b.md)\n"
    )
    assert replace_key_lines("# Index\n", "c.md", [], ["- [C](c.md)"]) == "# Index\n- [C](c.md)\n"
    assert replace_key_lines(None, "c.md", [], ["- [C](c.md)"]) == "- [C](c.md)"


def test_setting_a_pointer_replaces_the_note_s_first_line_drops_the_rest_or_appends_one() -> None:
    lines = ["# Index", "- [A](a.md) — 1", "- [B](b.md)", "- [A](a.md) — 2"]
    assert set_pointer(lines, "a.md", "- [A](a.md) — new") == ["# Index", "- [A](a.md) — new", "- [B](b.md)"]
    assert set_pointer(lines, "a.md", None) == ["# Index", "- [B](b.md)"]
    assert set_pointer(lines, "c.md", "- [C](c.md)") == [*lines, "- [C](c.md)"]


def test_retargeting_points_only_the_note_s_lines_at_its_new_file() -> None:
    text = "# Index\n- [Tea](tea.md) — tea\n- [Coffee](coffee.md) — tea.md is not this\n"
    assert retarget_pointer_lines(text, "tea.md", "green-tea.md") == (
        "# Index\n- [Tea](green-tea.md) — tea\n- [Coffee](coffee.md) — tea.md is not this\n"
    )
    assert retarget_pointer_lines(None, "tea.md", "green-tea.md") is None
