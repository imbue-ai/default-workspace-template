from pathlib import Path

from workspace_themes.lint import find_literal_looks_in_text


def test_a_contract_1_token_name_is_flagged_and_a_contract_2_one_is_not() -> None:
    text = ".a { color: var(--c-text-primary); }\n.b { color: var(--content); }\n.c { z-index: var(--z-overlay); }\n"

    findings = find_literal_looks_in_text(Path("page.css"), text)

    assert [finding.line_number for finding in findings] == [1, 3]
    assert all("rename-tokens" in finding.message for finding in findings)
