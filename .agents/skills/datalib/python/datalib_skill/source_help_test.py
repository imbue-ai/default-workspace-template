"""Tests for the datalib skill's source_help.py, on a page shaped as datalib printed `help <type>` before `--full`."""

from __future__ import annotations

import stat
from pathlib import Path

import pytest

from datalib_skill import source_help

# One type with two ways in, the shape `datalib-step help email` has: a line naming the ways, a
# setup section per way, the sign-in note, the ingest methods and least config, then the raw
# store's section.
_PAGE = """\
This type covers 2 ways in, one section each: Mail (mbox), Gmail.

## Mail (mbox)

`type = "mail"` — an mbox file on disk (`mbox`).

### Limitations

- **Only what the file holds.** Cause: it is a file.

## Gmail

`type = "mail"` — Gmail's API through latchkey (`gmail`).

```sh
latchkey auth browser google
```

### Different labels to different depths

A long note on `fetch` sections that the summary leaves out.

### Limitations

- **With nothing set, a year of mail is copied.** Cause: the default
  `since`. Set `since` to change it.
- **Deletions are seen on the next
  sync.** Cause: the history API.
- A limitation with no bold lead.

### Reading the copy

The copy is the raw store; `payload` is the message's envelope.

The `latchkey auth` commands above sign in on the machine you run them on.

Ingest methods: the `ingest` step's params hold one of these tables,
`[steps.params.<method>]`:
  mbox         reads files on disk
  gmail        reaches a live service

# A Gmail account.
[[groups]]
id = "gmail"

What this source's raw store holds, table by table:

## Mail (`mail`)

Every way into mail writes one schema.

**Which id is which:** a long table the summary leaves out.

### Is the copy complete?

```sql
SELECT * FROM problems;
```

### `emails`

| column | what it holds |
|---|---|
| `id` | the message |

### `mailboxes`

One row per label.
"""


def test_the_summary_keeps_each_limitation_lead_the_reading_and_the_check() -> None:
    summary = source_help.summarize(_PAGE, "mail", way=None)

    assert summary.startswith("This type covers 2 ways in")
    assert "- **Only what the file holds.**\n" in summary
    assert "- **With nothing set, a year of mail is copied.**\n" in summary
    assert "- **Deletions are seen on the next sync.**\n" in summary
    assert "- A limitation with no bold lead." in summary
    assert "Cause:" not in summary
    assert "### Reading the copy\n\nThe copy is the raw store" in summary
    assert "latchkey auth browser google" in summary
    assert "The `latchkey auth` commands above" in summary
    assert '[[groups]]\nid = "gmail"' in summary
    assert "What this source's raw store holds" in summary
    assert "## Mail (`mail`)\n\nEvery way into mail writes one schema." in summary
    assert (
        "### Is the copy complete?\n\n```sql\nSELECT * FROM problems;\n```" in summary
    )
    assert "Its tables: `emails`, `mailboxes`." in summary
    assert "`datalib-step help mail` prints the whole page" in summary


def test_the_summary_names_what_it_leaves_out() -> None:
    summary = source_help.summarize(_PAGE, "mail", way=None)

    assert "A long note on `fetch` sections" not in summary
    assert 'Also on the full page: "Different labels to different depths".' in summary
    assert "a long table the summary leaves out" not in summary
    assert "| `id` | the message |" not in summary


def test_a_way_keeps_only_the_sections_that_name_it() -> None:
    summary = source_help.summarize(_PAGE, "mail", way="gmail")

    assert "## Gmail" in summary
    assert "## Mail (mbox)" not in summary
    assert "Only what the file holds" not in summary
    # The raw store is shared by every way in, so it stays.
    assert "### Is the copy complete?" in summary


def test_a_way_that_names_no_section_keeps_them_all() -> None:
    summary = source_help.summarize(_PAGE, "mail", way="jmap")

    assert "## Gmail" in summary
    assert "## Mail (mbox)" in summary


def test_a_page_of_another_shape_is_printed_whole() -> None:
    page = "## Something\n\nNo methods line here.\n"

    assert source_help.summarize(page, "something", way=None) == page


def _fake_datalib_step(tmp_path: Path, page: str) -> Path:
    page_file = tmp_path / "page.txt"
    page_file.write_text(page)
    script = tmp_path / "datalib-step"
    script.write_text(f'#!/bin/sh\ncat "{page_file}"\n')
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    return script


def test_main_summarizes_the_page_datalib_step_prints(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    script = _fake_datalib_step(tmp_path, _PAGE)

    assert (
        source_help.main(["mail", "--way", "gmail", "--datalib-step", str(script)]) == 0
    )

    out = capsys.readouterr().out
    assert out == source_help.summarize(_PAGE, "mail", way="gmail")


def test_main_prints_a_page_that_is_already_the_summary_as_it_is(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    page = (
        _PAGE
        + "\nThis is the summary. `datalib-step help mail --full` prints the whole page.\n"
    )
    script = _fake_datalib_step(tmp_path, page)

    assert source_help.main(["mail", "--datalib-step", str(script)]) == 0

    assert capsys.readouterr().out == page


def test_a_page_already_summarized_keeps_only_the_way_asked_for(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    page = (
        _PAGE
        + "\nThis is the summary. `datalib-step help mail --full` prints the whole page.\n"
    )
    script = _fake_datalib_step(tmp_path, page)

    assert (
        source_help.main(["mail", "--way", "gmail", "--datalib-step", str(script)]) == 0
    )

    out = capsys.readouterr().out
    assert "## Gmail" in out
    assert "## Mail (mbox)" not in out
    assert "A long note on `fetch` sections" in out
    assert out.rstrip().endswith(
        "`datalib-step help mail --full` prints the whole page."
    )
