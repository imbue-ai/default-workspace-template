"""Print the part of a source's ``datalib-step help <type>`` page that setting it up and reading it need.

Usage, from the repo root::

    uv run --no-sync .agents/skills/datalib/python/datalib_skill/source_help.py linear
    uv run --no-sync .agents/skills/datalib/python/datalib_skill/source_help.py email --way gmail

The whole page runs to 3,800 words for Linear and 7,400 for email, most of it reference
(why each limitation holds, every raw table's columns, example queries). This prints:

- the page's opening line, when the type has several ways in;
- each setup section's introduction, its limitations cut to their bolded first sentences, and
  its "Reading the copy" whole; with ``--way``, only the sections whose heading names that way;
- the sign-in note, the ingest methods and the least config, as printed;
- the raw store section's first paragraph, its "Is the copy complete?" whole, and the names of
  its tables.

A datalib release whose ``datalib-step help`` takes ``--full`` prints this same summary from
``datalib-step help <type>`` itself, and this script then prints that page as it is; once the
skill pins such a release, the skill can call ``datalib-step help <type>`` and this script goes.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from collections.abc import Sequence

DATALIB_STEP = "/home/user/.local/bin/datalib-step"
WRAP_WIDTH = 80

# A page that ends with this is already the summary (a datalib release that has `--full`).
SUMMARY_MARKER = "This is the summary."
SIGN_IN_NOTE_START = "The `latchkey auth` commands above"
METHODS_START = "Ingest methods:"


def split_at(text: str, prefix: str) -> tuple[str, list[str]]:
    """Split markdown at lines that start with ``prefix``: the text before the first, then each part with its line."""
    lines = text.split("\n")
    starts = [i for i, line in enumerate(lines) if line.startswith(prefix)]
    if not starts:
        return text, []
    head = "\n".join(lines[: starts[0]])
    parts = [
        "\n".join(lines[start:end])
        for start, end in zip(starts, [*starts[1:], len(lines)])
    ]
    return head, parts


def heading(part: str) -> str:
    return part.split("\n", 1)[0].lstrip("#").strip()


def wrap(text: str, indent: int) -> str:
    lines: list[str] = []
    line = ""
    for word in text.split():
        if line and len(line) + 1 + len(word) > WRAP_WIDTH:
            lines.append(line)
            line = " " * indent + word
        else:
            line = f"{line} {word}" if line else word
    lines.append(line)
    return "\n".join(lines)


def limitation_leads(subsection: str) -> list[str]:
    """Each bullet of a "Limitations" list, cut to its bolded first sentence; one with no bold lead is kept whole."""
    bullets: list[str] = []
    for line in subsection.split("\n")[1:]:
        if line.startswith("- "):
            bullets.append(line[2:].strip())
        elif bullets and line.startswith(" "):
            bullets[-1] += " " + line.strip()
    leads = []
    for bullet in bullets:
        if bullet.startswith("**") and "**" in bullet[2:]:
            leads.append("**" + bullet[2:].split("**", 1)[0] + "**")
        else:
            leads.append(bullet)
    return leads


def summarize_setup(section: str) -> str:
    intro, subsections = split_at(section, "### ")
    out = [intro.rstrip()]
    left_out = []
    for subsection in subsections:
        name = heading(subsection)
        if name == "Limitations":
            out.append(
                "### Limitations\n\n"
                + "\n".join(
                    wrap(f"- {lead}", 2) for lead in limitation_leads(subsection)
                )
            )
        elif name == "Reading the copy":
            out.append(subsection.rstrip())
        else:
            left_out.append(f'"{name}"')
    if left_out:
        out.append(wrap(f"Also on the full page: {', '.join(left_out)}.", 0))
    return "\n\n".join(out)


def summarize_raw_store(section: str) -> str:
    intro, subsections = split_at(section, "### ")
    paragraphs = intro.strip().split("\n\n")
    out = paragraphs[:2]
    tables = []
    for subsection in subsections:
        name = heading(subsection)
        if name == "Is the copy complete?":
            out.append(subsection.rstrip())
        else:
            tables.append(name)
    if tables:
        out.append(wrap(f"Its tables: {', '.join(tables)}.", 0))
    return "\n\n".join(out)


def split_page(page: str) -> tuple[str, list[str], str] | None:
    """A source page's opening, its setup sections (one per way in), and the rest: the sign-in note on.

    None for a page without the ingest methods line, which is not a source's page.
    """
    lines = page.split("\n")
    rest_start = next(
        (
            i
            for i, line in enumerate(lines)
            if line.startswith((SIGN_IN_NOTE_START, METHODS_START))
        ),
        None,
    )
    if rest_start is None:
        return None
    preamble, sections = split_at("\n".join(lines[:rest_start]), "## ")
    return preamble.strip(), sections, "\n".join(lines[rest_start:])


def ways(sections: list[str], way: str | None) -> list[str]:
    """The setup sections whose heading names ``way``; all of them when none does, or no way is given."""
    if way is None:
        return sections
    return [s for s in sections if way.lower() in heading(s).lower()] or sections


def keep_way(page: str, way: str | None) -> str:
    """A page datalib already printed as its summary, with only the setup sections that name ``way``."""
    parts = split_page(page)
    if parts is None or way is None:
        return page
    preamble, sections, rest = parts
    out = [preamble] if preamble else []
    out.extend(s.rstrip() for s in ways(sections, way))
    out.append(rest.strip())
    return "\n\n".join(out) + "\n"


def summarize(page: str, source_type: str, way: str | None) -> str:
    """The summary of a whole ``datalib-step help <type>`` page, as datalib printed it before ``--full``."""
    parts = split_page(page)
    if parts is None:
        return page
    preamble, sections, rest = parts
    # The rest is the sign-in note, the ingest methods and least config, and a line introducing
    # the raw store's section, which the section then follows.
    raw_heading = f"(`{source_type}`)"
    rest_lines = rest.split("\n")
    raw_start = next(
        (
            i
            for i, line in enumerate(rest_lines)
            if line.startswith("## ") and line.rstrip().endswith(raw_heading)
        ),
        len(rest_lines),
    )
    middle = "\n".join(rest_lines[:raw_start]).rstrip()
    raw = "\n".join(rest_lines[raw_start:])

    out = [preamble] if preamble else []
    out.extend(summarize_setup(s) for s in ways(sections, way))
    out.append(middle)
    if raw.strip():
        out.append(summarize_raw_store(raw))
    out.append(
        wrap(
            f"This is a summary. `datalib-step help {source_type}` prints the whole page: why each limitation "
            "holds and what changes it, and each raw table's columns, ids and example queries.",
            0,
        )
    )
    return "\n\n".join(out) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument(
        "source_type",
        help="the source's type, as `datalib-step help` lists them (linear, email, ...)",
    )
    parser.add_argument(
        "--way",
        help="for a type with several ways in, keep only the sections naming this one (gmail)",
    )
    parser.add_argument("--datalib-step", default=DATALIB_STEP, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    result = subprocess.run(
        [args.datalib_step, "help", args.source_type],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        sys.stderr.write(result.stderr or result.stdout)
        return result.returncode
    page = result.stdout
    if SUMMARY_MARKER in page[-400:]:
        sys.stdout.write(keep_way(page, args.way))
        return 0
    sys.stdout.write(summarize(page, args.source_type, args.way))
    return 0


if __name__ == "__main__":
    sys.exit(main())
