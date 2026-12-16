"""The page's stylesheet keeps tabular digits on the figures only."""

import re
from pathlib import Path

_STYLESHEET = Path(__file__).parent / "assets" / "style.css"


def test_only_number_cells_get_tabular_digits() -> None:
    # In ABC Diatype, tabular-nums also gives letters, spaces and punctuation a fixed width, so a rule
    # that sets it on prose (a table, a caption, a meter label) makes that text read like a typewriter.
    rules = re.findall(
        r"([^{}]+)\{([^{}]*)\}",
        re.sub(r"/\*.*?\*/", "", _STYLESHEET.read_text(), flags=re.DOTALL),
    )
    selectors = [selector.strip() for selector, body in rules if "tabular-nums" in body]
    assert selectors == ["td.num"]
