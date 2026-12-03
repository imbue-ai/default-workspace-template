"""The design system's strict check: no raw look in the template's own apps (docs/system/design-system.md).

Every colour, size, radius, shadow, duration, layer and type setting in a built-in app or the shared library comes
from a token. This finds the ones that do not: hex and rgb()/hsl()/oklch() colours, arbitrary Tailwind values for a
look (``text-[13px]``, ``rounded-[18px]``, ``h-[37px]``, ``bg-[#fff]``), off-scale numbers (``opacity-55``,
``z-50``, ``duration-250``, ``p-1.75``), inline styles that set a look, and literal looks in hand-written CSS. Widths
and positions have no scale (a component keeps its own), so ``w-[420px]``, ``max-w-[480px]`` and ``top-[3px]`` pass.

A value that is legitimately outside the system (app artwork, the terminal's palette, colours that encode data) is
listed in ``system/libs/workspace_ui/design-allowlist.json`` with the file, a piece of the line, and the reason.

This is the template's rule for itself, not a user's: it runs as its own step of the template's CI, never inside a
workspace's test gate. Users' apps, and users' changes to built-in ones, may leave the system when they ask to.

Run it from the repo root::

    uv run --no-sync system/scripts/workspace_scripts/check_design_system.py

Exits 1 and lists ``path:line: what -- the line`` for each finding; 0 when there are none. ``--stale`` also lists
allowlist entries that no longer match anything.
"""

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Final
from typing import NamedTuple

REPO_ROOT: Final[Path] = Path(__file__).resolve().parents[3]
ALLOWLIST_PATH: Final[Path] = REPO_ROOT / "system/libs/workspace_ui/design-allowlist.json"

# What is checked: the shared library's sources and every built-in app's frontend.
SOURCE_GLOBS: Final[tuple[str, ...]] = (
    "system/libs/workspace_ui/src/**/*.ts",
    "system/libs/workspace_ui/src/**/*.css",
    "system/apps/*/frontend/src/**/*.ts",
    "system/apps/*/frontend/src/**/*.css",
    "system/apps/*/frontend/index.html",
    "system/apps/*/src/**/*.html",
    "system/apps/*/src/**/*.css",
    "system/apps/*/src/**/*.py",
    "system/apps/*/imbue/**/*.py",
    "system/apps/*/imbue/**/*.html",
)
# A Python file is checked only when it carries a page (an HTML template in a string).
_PAGE_IN_PYTHON: Final = re.compile(r"<!doctype html|<html", re.IGNORECASE)
# Where the system itself is defined: the tokens, the fonts, and the two stylesheets that set the type roles and
# components from them (the library's Tailwind layer and the page kit's plain CSS).
EXEMPT_FILES: Final[frozenset[str]] = frozenset(
    {
        "system/libs/workspace_ui/src/tokens.css",
        "system/libs/workspace_ui/src/fonts.css",
        "system/libs/workspace_ui/src/base.css",
        "system/libs/workspace_ui/src/page/workspace_theme.css",
    }
)
SKIPPED_SUFFIXES: Final[tuple[str, ...]] = (".test.ts", ".d.ts")
SKIPPED_PARTS: Final[frozenset[str]] = frozenset({"node_modules", "dist", "static", "testing", "vendor"})

_COLOR_PATTERN: Final = re.compile(
    r"(?<![\w&/-])#(?:[0-9a-fA-F]{8}|[0-9a-fA-F]{6}|[0-9a-fA-F]{3,4})(?![\w-])|\b(?:rgba?|hsla?|oklch|oklab|lab|lch)\("
)
# A utility with an arbitrary [value]; the prefixes whose values are geometry rather than a look are allowed.
_ARBITRARY_PATTERN: Final = re.compile(r"(?<![\w-])((?:[\w-]+:)*)(-?[a-z][a-z0-9-]*?)-\[([^\]\s]+)\]")
_GEOMETRY_PREFIXES: Final[frozenset[str]] = frozenset(
    {
        "w",
        "min-w",
        "max-w",
        "max-h",
        "basis",
        "grid-cols",
        "grid-rows",
        "col-span",
        "row-span",
        "inset",
        "inset-x",
        "inset-y",
        "top",
        "right",
        "bottom",
        "left",
        "translate-x",
        "translate-y",
        "-translate-x",
        "-translate-y",
        "-top",
        "-left",
        "-right",
        "-bottom",
        "aspect",
        "line-clamp",
        "content",
        "animate",
        "origin",
        "scroll-mt",
        "scroll-pt",
        "columns",
        "flex",
        "grow",
        "shrink",
        "order",
        "cursor",
        "will-change",
        "transition",
        "object",
        "bg-position",
        "mask",
        "field-sizing",
        "wrap",
        "direction",
    }
)
_OFF_SCALE_PATTERNS: Final[tuple[tuple[re.Pattern[str], str], ...]] = (
    (re.compile(r"(?<![\w-])opacity-(?!0\b|100\b|disabled\b|dimmed\b)\d+\b"), "an opacity off the system's two"),
    (re.compile(r"(?<![\w-])-?z-(?![0-3]\b)\d+\b"), "a raw layer; use z-floating/overlay/popover/tooltip"),
    (re.compile(r"(?<![\w-])(?:duration|delay)-\d+\b"), "a raw duration; use duration-fast/base/slow/gesture"),
    (
        re.compile(r"(?<![\w-])-?(?:p[xytrblse]?|m[xytrblse]?|gap(?:-[xy])?|space-[xy])-\d+\.(?:25|75)\b"),
        "spacing off the 4px grid and its half-steps",
    ),
    (re.compile(r"(?<![\w-])(?:font|text|leading|tracking|rounded|shadow|ease)-\(\s*(?!--)"), "a raw value"),
    (
        re.compile(r"(?<![\w-])(?:bg|text|border|ring|outline|fill|stroke|divide)-[a-z-]+/\d+\b"),
        "a token colour made translucent: a colour off the system",
    ),
)
# Inline style keys that set a look (geometry keys -- left, top, width, transform -- are fine).
_STYLE_LOOK_PATTERN: Final = re.compile(
    r"\b(?:color|background|backgroundColor|borderColor|border|borderRadius|boxShadow|fontSize|fontFamily|"
    r"fontWeight|lineHeight|letterSpacing|opacity|zIndex|transition|outline)\s*:\s*+(?![\w.]*\s*[,}]|`?var\()"
)
_STYLE_ATTRIBUTE_PATTERN: Final = re.compile(r"\bstyle\s*[:=]")
# Hand-written CSS: declarations that set a look with a literal.
_CSS_LITERAL_PATTERNS: Final[tuple[tuple[re.Pattern[str], str], ...]] = (
    (re.compile(r"\bfont-size\s*:\s*+(?!var\(|inherit|100%|1em|0\b)[\d.]+(?:px|rem|em)"), "a literal font size"),
    (re.compile(r"\bfont-family\s*:\s*+(?!var\(|inherit)"), "a literal font family"),
    (re.compile(r"\bfont-weight\s*:\s*+(?!var\(|inherit)\d"), "a literal font weight"),
    (re.compile(r"\bline-height\s*:\s*+(?!var\(|inherit|round\()[\d.]"), "a literal line height"),
    (re.compile(r"\bletter-spacing\s*:\s*+(?!0\b|normal|inherit)"), "letter spacing (the system has none)"),
    (re.compile(r"\bborder-radius\s*:\s*+(?!var\(|0\b|inherit|50%)"), "a literal radius"),
    (re.compile(r"\bbox-shadow\s*:\s*+(?!var\(|none|inherit|$)"), "a literal shadow"),
    (re.compile(r"\bz-index\s*:\s*+(?!var\(|[0-3]\b|auto|inherit)"), "a raw layer"),
    (re.compile(r"\b(?:transition|animation)(?:-duration)?\s*:[^;]*\b\d+m?s\b(?![^;]*infinite)"), "a raw duration"),
)
_COMMENT_LINE: Final = re.compile(r"^\s*(?://|/\*|\*(?!\s*[{,]))")


class Finding(NamedTuple):
    path: str
    line_number: int
    what: str
    line: str


class AllowEntry(NamedTuple):
    path: str
    match: str
    reason: str


def load_allowlist(path: Path = ALLOWLIST_PATH) -> list[AllowEntry]:
    if not path.is_file():
        return []
    raw = json.loads(path.read_text(encoding="utf-8"))
    return [AllowEntry(entry["path"], entry["match"], entry["reason"]) for entry in raw["entries"]]


def _source_files() -> list[Path]:
    files: set[Path] = set()
    for pattern in SOURCE_GLOBS:
        files.update(REPO_ROOT.glob(pattern))
    return sorted(
        path
        for path in files
        if path.is_file()
        and not path.name.endswith(SKIPPED_SUFFIXES)
        and not path.name.startswith("test_")
        and not SKIPPED_PARTS.intersection(path.relative_to(REPO_ROOT).parts[:-1])
        and path.relative_to(REPO_ROOT).as_posix() not in EXEMPT_FILES
    )


def find_in_text(relative_path: str, text: str) -> list[Finding]:
    """Every raw look in one file's text."""
    findings: list[Finding] = []
    is_css = relative_path.endswith((".css", ".py"))
    is_markup = relative_path.endswith((".html", ".py"))
    for number, line in enumerate(text.splitlines(), start=1):
        if _COMMENT_LINE.match(line):
            continue
        code = re.sub(r"/\*.*?\*/", "", line)
        code = re.sub(r"(?<![:\w])//.*$", "", code) if not is_css else code
        what = _find_in_line(code, is_css=is_css, is_markup=is_markup)
        if what is not None:
            findings.append(Finding(relative_path, number, what, line.strip()))
    return findings


def _find_in_line(code: str, is_css: bool, is_markup: bool) -> str | None:
    if _COLOR_PATTERN.search(code):
        return "a literal colour; use a colour token"
    if is_css:
        for pattern, what in _CSS_LITERAL_PATTERNS:
            if pattern.search(code):
                return what
        return None
    for match in _ARBITRARY_PATTERN.finditer(code):
        prefix, value = match.group(2), match.group(3)
        # A variant (@max-[620px]:, group-[.open]/tool:) is a condition, not a look; a regex's character class
        # ([A-Za-z0-9_-]) is not a class at all.
        if re.match(r"(?:/[\w-]+)?:", code[match.end() :]) or re.search(r"[a-z]-[a-z]|[A-Z]-[A-Z]|0-9", value):
            continue
        if prefix in _GEOMETRY_PREFIXES or value.startswith(("env(", "var(--")) and "," not in value:
            continue
        return f"an arbitrary value ({prefix}-[{value}]); use the token for it"
    for pattern, what in _OFF_SCALE_PATTERNS:
        if pattern.search(code):
            return what
    if _STYLE_ATTRIBUTE_PATTERN.search(code) and _STYLE_LOOK_PATTERN.search(code):
        return "an inline style that sets a look; use a class with tokens"
    if is_markup and re.search(r"\bstyle\s*=\s*\"[^\"]*(?:color|font|radius|shadow)", code):
        return "an inline style that sets a look"
    return None


def is_allowed(finding: Finding, allowlist: list[AllowEntry]) -> AllowEntry | None:
    for entry in allowlist:
        if entry.path == finding.path and entry.match in finding.line:
            return entry
    return None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n", 1)[0])
    parser.add_argument("--stale", action="store_true", help="Also list allowlist entries that match nothing")
    args = parser.parse_args()
    allowlist = load_allowlist()
    used: set[AllowEntry] = set()
    failures: list[Finding] = []
    for path in _source_files():
        relative = path.relative_to(REPO_ROOT).as_posix()
        text = path.read_text(encoding="utf-8", errors="replace")
        if path.suffix == ".py" and (path.name.endswith("_test.py") or not _PAGE_IN_PYTHON.search(text)):
            continue
        for finding in find_in_text(relative, text):
            entry = is_allowed(finding, allowlist)
            if entry is None:
                failures.append(finding)
            else:
                used.add(entry)
    for finding in failures:
        print(f"{finding.path}:{finding.line_number}: {finding.what} -- {finding.line[:160]}")
    stale = [entry for entry in allowlist if entry not in used]
    if args.stale:
        for entry in stale:
            print(f"stale allowlist entry: {entry.path}: {entry.match!r}")
    if failures:
        print(
            f"\n{len(failures)} raw looks. Use a token or a shared component; a value that is truly outside the "
            f"system goes in {ALLOWLIST_PATH.relative_to(REPO_ROOT)} with its reason.",
            file=sys.stderr,
        )
        return 1
    return 1 if args.stale and stale else 0


if __name__ == "__main__":
    sys.exit(main())
