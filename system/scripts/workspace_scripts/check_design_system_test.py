from workspace_scripts.check_design_system import Finding
from workspace_scripts.check_design_system import AllowEntry
from workspace_scripts.check_design_system import find_in_text
from workspace_scripts.check_design_system import is_allowed


def _whats(path: str, text: str) -> list[int]:
    return [finding.line_number for finding in find_in_text(path, text)]


def test_raw_looks_in_markup_are_found_and_tokens_and_geometry_pass() -> None:
    text = "\n".join(
        [
            'const a = "text-content bg-surface-raised rounded-lg h-control-md";',
            'const b = "text-[13px] w-[420px]";',
            'const c = "max-w-[480px] top-[3px] bg-(--color-border-strong)";',
            'const d = "opacity-55 z-50 duration-250";',
            'const e = "p-1.75 bg-surface-primary-bold/15";',
            'const f = "color: #fff";',
            "// a comment with #fff and text-[13px]",
            'const g = { style: { left: `${x}px`, color: "red" } };',
        ]
    )

    assert _whats("system/apps/x/frontend/src/v.ts", text) == [2, 4, 5, 6, 8]


def test_hand_written_css_with_literals_is_found_and_tokens_pass() -> None:
    text = "\n".join(
        [
            ".a { font-size: 13px; }",
            ".b { font-size: var(--x); border-radius: var(--radius-lg); }",
            ".c { box-shadow: 0 1px 2px black; }",
            ".d { z-index: 50; }",
            ".e { animation: spin 0.7s linear infinite; }",
        ]
    )

    assert _whats("system/apps/x/frontend/src/style.css", text) == [1, 3, 4]


def test_an_allowlist_entry_matches_its_file_and_a_piece_of_the_line() -> None:
    finding = Finding("a/b.ts", 3, "a literal colour", 'const ink = "#20100a";')
    entry = AllowEntry("a/b.ts", "#20100a", "the character's ink is artwork")

    assert is_allowed(finding, [entry]) == entry
    assert is_allowed(finding._replace(path="a/c.ts"), [entry]) is None
