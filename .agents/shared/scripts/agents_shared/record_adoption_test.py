"""The ``## Adopted templates`` lines ``record_adoption.py`` writes, and when it writes none."""

from pathlib import Path

from update_self_skill.update_ledger import VERSION_HISTORY_REL, VERSION_HISTORY_STARTER

from agents_shared.record_adoption import record

_DIGEST = ("digest", "github.com/octo/digest")


def _ledger(workspace: Path) -> str:
    return (workspace / VERSION_HISTORY_REL).read_text()


def test_a_deleted_ledger_is_recreated_and_takes_the_entry_under_its_heading(
    tmp_path: Path,
) -> None:
    assert record(tmp_path, *_DIGEST, 3, "2026-12-18", "pulled the reminders column")

    ledger = _ledger(tmp_path)
    assert ledger.startswith(VERSION_HISTORY_STARTER)
    assert ledger.endswith(
        "\n### digest  --  github.com/octo/digest\n"
        "- v3  2026-12-18  pulled the reminders column\n"
    )


def test_a_retried_update_records_nothing_and_each_slug_keeps_its_own_heading(
    tmp_path: Path,
) -> None:
    record(tmp_path, *_DIGEST, 2, "2026-12-01", "first update")
    record(tmp_path, "tracker", "github.com/octo/tracker", 1, "2026-12-02", "adopted")
    after_both = _ledger(tmp_path)

    assert not record(tmp_path, *_DIGEST, 2, "2026-12-18", "first update, retried")
    assert _ledger(tmp_path) == after_both

    assert record(tmp_path, *_DIGEST, 4, "2026-12-18", "skipped v3")
    assert _ledger(tmp_path).endswith(
        "### digest  --  github.com/octo/digest\n"
        "- v2  2026-12-01  first update\n"
        "- v4  2026-12-18  skipped v3\n"
        "\n"
        "### tracker  --  github.com/octo/tracker\n"
        "- v1  2026-12-02  adopted\n"
    )


def test_a_hand_edited_section_heading_still_takes_the_entry(tmp_path: Path) -> None:
    ledger = tmp_path / VERSION_HISTORY_REL
    ledger.parent.mkdir(parents=True)
    ledger.write_text(
        "# Version history\n\n## Adopted templates  \n\n"
        "### digest  --  github.com/octo/digest\n"
        "- v2  2026-12-01  first update\n"
    )

    assert record(tmp_path, *_DIGEST, 3, "2026-12-18", "second update")

    assert _ledger(tmp_path).count("## Adopted templates") == 1
    assert _ledger(tmp_path).endswith(
        "- v2  2026-12-01  first update\n- v3  2026-12-18  second update\n"
    )
