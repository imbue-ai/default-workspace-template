"""Record the version of an adopted template this workspace is now on, in its ledger.

    uv run --no-sync .agents/shared/scripts/agents_shared/record_adoption.py \\
        --slug <slug> --repo-url github.com/<owner>/<repo> --version <n> --note "<one line>"

Run by `update-installed-template` after a newer version of an adopted template landed.
Writes one line under `## Adopted templates` in `docs/VERSION_HISTORY.md`:

    ## Adopted templates

    ### <slug>  --  <repo-url>
    - v3  2026-12-18  pulled the reminders column; kept our own channel

The version is the one the template published (an adopter can skip versions), not a
count. A line for the same version under the slug's heading already records it, so a
retried update changes nothing. The line carries no commit: it says which published
version this workspace is on, not where a cut was made. A deleted ledger is recreated
from the template's starter first, with `update-self`'s own starter, so the format lives
in one place. Existing lines are copied through as they are.

The file is written, not committed: the update commits it with the rest of its work,
staging it by name.

Prints `recorded v<n>`, or `already recorded v<n>`.
"""

import argparse
import datetime
import re
import sys
from collections.abc import Sequence
from pathlib import Path

from update_self_skill.update_ledger import VERSION_HISTORY_REL, VERSION_HISTORY_STARTER

_SECTION = "## Adopted templates"
_VERSION = re.compile(r"^- v(\d+)\s")


def _next_heading(lines: list[str], start: int, prefixes: tuple[str, ...]) -> int:
    for index in range(start, len(lines)):
        if lines[index].startswith(prefixes):
            return index
    return len(lines)


def add_adoption_entry(
    lines: list[str], slug: str, repo_url: str, version: int, date: str, note: str
) -> bool:
    """Add the line in place; False when the slug's heading already records `version`."""
    section = next(
        (index for index, line in enumerate(lines) if line.rstrip() == _SECTION), None
    )
    if section is None:
        while lines and not lines[-1].strip():
            lines.pop()
        lines.extend(["", _SECTION])
        section = len(lines) - 1
    section_end = _next_heading(lines, section + 1, ("## ",))
    title = f"### {slug}  --  {repo_url}"
    heading = next(
        (
            index
            for index in range(section + 1, section_end)
            if lines[index].rstrip() == title
        ),
        None,
    )
    if heading is None:
        position = section_end
        while position - 1 > section and not lines[position - 1].strip():
            position -= 1
        lines[position:position] = ["", title]
        heading = position + 1
    block_end = _next_heading(lines, heading + 1, ("## ", "### "))
    entries = [index for index in range(heading + 1, block_end) if lines[index].strip()]
    for index in entries:
        match = _VERSION.match(lines[index])
        if match and int(match.group(1)) == version:
            return False
    position = entries[-1] + 1 if entries else heading + 1
    lines.insert(position, f"- v{version}  {date}  {note}")
    if position + 1 < len(lines) and lines[position + 1].startswith("#"):
        lines.insert(position + 1, "")
    return True


def record(
    workspace: Path, slug: str, repo_url: str, version: int, date: str, note: str
) -> bool:
    path = workspace / VERSION_HISTORY_REL
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(VERSION_HISTORY_STARTER, encoding="utf-8")
    lines = path.read_text(encoding="utf-8").splitlines()
    if not add_adoption_entry(lines, slug, repo_url, version, date, note):
        return False
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return True


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Record the adopted template's version in docs/VERSION_HISTORY.md."
    )
    parser.add_argument("--workspace", type=Path, default=Path("."))
    parser.add_argument("--slug", required=True)
    parser.add_argument("--repo-url", required=True, help="github.com/<owner>/<repo>")
    parser.add_argument(
        "--version",
        required=True,
        type=int,
        help="The version the template published (the n of its v<n>)",
    )
    parser.add_argument(
        "--note", required=True, help="One line on what the update brought"
    )
    parser.add_argument("--date", default=datetime.date.today().isoformat())
    args = parser.parse_args(argv)
    if args.version < 1:
        parser.error(f"--version must be at least 1, not {args.version}")
    if "\n" in args.note:
        parser.error("--note must be one line")
    is_new = record(
        args.workspace.resolve(),
        args.slug,
        args.repo_url,
        args.version,
        args.date,
        args.note,
    )
    print(f"{'recorded' if is_new else 'already recorded'} v{args.version}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
