"""Theme contract 1's names to contract 2's (docs/system/design-system.md): the one table every rename reads.

Two tables, applied in one pass each so an old name that is also a new one (contract 1's white ``bg-surface``
became ``bg-surface-raised`` while its page ``bg-page`` became ``bg-surface``) is never renamed twice:

- ``CSS_TOKEN_RENAMES``: custom properties, for style files (a theme's, a plain-HTML app's) and inline styles.
- ``UTILITY_RENAMES``: the shared library's Tailwind utilities, for the markup of apps built on it.

A rename runs once over text written against contract 1. It is not idempotent: run it again over contract-2 text and
it renames names that are already new."""

import re
from collections.abc import Mapping
from typing import Final

from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.pure import pure
from pydantic import Field

# A contract-1 custom property, and what reads in its place. ``None``: the token is gone because contract 2 computes
# it (hover and pressed) and a declaration of it is dropped; a reference to it reads the value in
# ``COMPUTED_TOKEN_READS``.
CSS_TOKEN_RENAMES: Final[Mapping[str, str | None]] = {
    "--c-bg": "--color-surface",
    "--c-bg-chat": "--color-surface",
    "--c-bg-sidebar": "--color-surface",
    "--c-surface-secondary": "--color-surface-sunken",
    "--c-bg-code": "--color-surface-sunken",
    "--c-surface": "--color-surface-raised",
    "--c-bg-composer": "--color-surface-raised",
    "--c-text-primary": "--color-content",
    "--c-text-secondary": "--color-content-subtle",
    "--c-text-faint": "--color-content-subtlest",
    "--c-border": "--color-border",
    "--c-border-code": "--color-border",
    "--c-border-strong": "--color-border-strong",
    "--c-border-faint": "--color-border-subtle",
    "--c-accent": "--color-surface-primary-bold",
    "--c-text-on-accent": "--color-content-on-primary",
    "--c-accent-light": "--color-surface-selected",
    "--c-bg-user-bubble": "--color-surface-accent",
    "--c-bubble-other": "--color-surface-sunken",
    "--c-fill-faint": "--color-surface-sunken",
    "--c-danger": "--color-surface-danger-bold",
    "--c-danger-bg": "--color-surface-danger",
    "--c-danger-border": "--color-surface-danger",
    "--c-warning": "--color-surface-warning-bold",
    "--c-warning-bg": "--color-surface-warning",
    "--c-success": "--color-surface-success-bold",
    "--c-success-bg": "--color-surface-success",
    "--c-success-border": "--color-surface-success",
    "--c-inverse-surface": "--color-surface-inverse",
    "--c-stop-button": "--color-surface-inverse",
    "--c-step-done": "--color-surface-success-bold",
    "--c-step-pending": "--color-border-strong",
    "--c-shadow-raised": "--shadow-raised",
    "--c-shadow-overlay": "--shadow-overlay",
    "--c-accent-hover": None,
    "--c-danger-hover": None,
    "--c-inverse-surface-hover": None,
    "--c-stop-button-hover": None,
    "--c-fill-hover": None,
    "--c-fill-active": None,
    "--font-display": "--font-control",
    "--weight-semibold": "--font-weight-bold",
    "--dur-fast": "--duration-fast",
    "--dur-base": "--duration-base",
    "--dur-slow": "--duration-slow",
    "--z-content": "--layer-content",
    "--z-sticky": "--layer-floating",
    "--z-overlay": "--layer-overlay",
    "--z-popover": "--layer-popover",
    "--z-tooltip": "--layer-tooltip",
    # Radii are renamed by value: contract 1's md/lg (6/8) are contract 2's sm/md, its 12px control radius is lg,
    # and its 4px sm (which contract 2 has no step for) keeps its name and becomes 6px.
    "--radius-md": "--radius-sm",
    "--radius-lg": "--radius-md",
    "--radius-control": "--radius-lg",
}

# What a reference to a computed contract-1 token reads in contract 2: the state the system computes for it.
COMPUTED_TOKEN_READS: Final[Mapping[str, str]] = {
    "--c-accent-hover": "--_state-hover-primary",
    "--c-danger-hover": "--_state-hover-danger",
    "--c-inverse-surface-hover": "--_state-hover-inverse",
    "--c-stop-button-hover": "--_state-hover-inverse",
    "--c-fill-hover": "--_state-hover-neutral",
    "--c-fill-active": "--_state-pressed-neutral",
}

# Contract-1 type sizes, which contract 2 carries only inside its type roles: a reference reads the size itself.
REMOVED_SIZE_TOKENS: Final[Mapping[str, str]] = {
    "--font-size-heading-lg": "24px",
    "--font-size-heading": "20px",
    "--font-size-body": "14px",
    "--font-size-row": "14px",
    "--font-size-helper": "12px",
    "--font-size-tag": "10px",
}

# A contract-1 utility of the shared library, and the contract-2 class in its place ("" drops it: the type role or
# the component now carries what it set).
UTILITY_RENAMES: Final[Mapping[str, str]] = {
    # text
    "text-primary": "text-content",
    "text-secondary": "text-content-subtle",
    "text-faint": "text-content-subtlest",
    "text-on-accent": "text-content-on-primary",
    "text-accent": "text-surface-primary-bold",
    "text-accent-hover": "text-primary-hover",
    "text-danger": "text-content-danger",
    "text-warning": "text-content-warning",
    "text-success": "text-content-success",
    "text-step-done": "text-content-success",
    "text-step-pending": "text-border-strong",
    "fill-faint": "fill-content-subtlest",
    "stroke-default": "stroke-border",
    "stroke-accent": "stroke-surface-primary-bold",
    # edges
    "border-faint": "border-border-strong",
    "border-code": "border-border",
    "border-accent": "border-border-selected",
    "border-accent-hover": "border-border-selected",
    "border-danger-border": "border-transparent",
    "border-success-border": "border-transparent",
    "border-warning": "border-transparent",
    "border-danger-hover": "border-transparent",
    "border-stop": "border-transparent",
    "border-stop-hover": "border-transparent",
    "border-inverse": "border-transparent",
    "border-inverse-hover": "border-transparent",
    "outline-accent": "outline-border-focused",
    "ring-accent": "ring-border-selected",
    "ring-danger": "ring-border-danger",
    "ring-sidebar": "ring-surface",
    # surfaces and fills
    "bg-page": "bg-surface",
    "bg-chat": "bg-surface",
    "bg-sidebar": "bg-surface",
    "bg-surface-secondary": "bg-surface-sunken",
    "bg-code": "bg-surface-sunken",
    "bg-surface": "bg-surface-raised",
    "bg-composer": "bg-surface-raised",
    "to-composer": "to-surface-raised",
    "bg-user-bubble": "bg-surface-accent",
    "bg-bubble-other": "bg-surface-sunken",
    "bg-fill-faint": "bg-surface-sunken",
    "bg-fill-hover": "bg-neutral-hover",
    "bg-fill-active": "bg-neutral-pressed",
    "bg-accent": "bg-surface-primary-bold",
    "bg-accent-hover": "bg-primary-hover",
    "bg-accent-light": "bg-surface-selected",
    "bg-inverse": "bg-surface-inverse",
    "bg-stop": "bg-surface-inverse",
    "bg-stop-hover": "bg-inverse-hover",
    "bg-danger": "bg-surface-danger-bold",
    "bg-danger-surface": "bg-surface-danger",
    "bg-warning": "bg-surface-warning-bold",
    "bg-warning-surface": "bg-surface-warning",
    "bg-success": "bg-surface-success-bold",
    "bg-success-surface": "bg-surface-success",
    "bg-faint": "bg-content-subtlest",
    "bg-primary": "bg-content",
    "bg-strong": "bg-border-strong",
    "bg-default": "bg-border",
    # type
    "type-heading-lg": "type-display",
    "type-helper": "type-caption",
    "type-tag": "type-micro",
    "type-section": "type-label",
    "text-(length:--font-size-heading-lg)": "type-display",
    "text-(length:--font-size-heading)": "type-heading",
    "text-(length:--font-size-body)": "type-body",
    "text-(length:--font-size-row)": "type-body",
    "text-(length:--font-size-helper)": "type-caption",
    "text-(length:--font-size-tag)": "type-micro",
    "text-2xl": "type-display",
    "text-lg": "type-heading",
    "text-sm": "type-body",
    "text-xs": "type-caption",
    "font-semibold": "font-bold",
    "font-normal": "font-regular",
    "font-(family-name:--font-display)": "",
    "font-display": "",
    "tracking-wide": "",
    "tracking-[0.005em]": "",
    "tracking-[0.01em]": "",
    "leading-none": "",
    "leading-tight": "",
    "leading-snug": "",
    "leading-normal": "",
    "leading-relaxed": "",
    "leading-5": "",
    # shape, depth, motion, layers
    "rounded": "rounded-sm",
    "rounded-md": "rounded-sm",
    "rounded-lg": "rounded-md",
    "rounded-control": "rounded-lg",
    "rounded-[12px]": "rounded-lg",
    "shadow-sm": "shadow-raised",
    "shadow-md": "shadow-overlay",
    "shadow-lg": "shadow-overlay",
    "duration-(--dur-fast)": "duration-fast",
    "duration-(--dur-base)": "duration-base",
    "duration-(--dur-slow)": "duration-slow",
    "duration-300": "duration-gesture",
    "z-(--z-content)": "z-content",
    "z-(--z-sticky)": "z-floating",
    "z-(--z-overlay)": "z-overlay",
    "z-(--z-popover)": "z-popover",
    "z-(--z-tooltip)": "z-tooltip",
}

# Rounded corners by side keep the side and rename the size: rounded-t-md -> rounded-t-sm.
_SIDED_RADIUS_RENAMES: Final[Mapping[str, str]] = {
    "": "sm",
    "md": "sm",
    "lg": "md",
    "control": "lg",
}
_SIDED_RADIUS_PATTERN: Final = re.compile(
    r"^rounded-(t|r|b|l|s|e|tl|tr|br|bl|ss|se|es|ee)(?:-(md|lg|control))?$"
)

_CSS_TOKEN_PATTERN: Final = re.compile(
    r"(?<![\w-])("
    + "|".join(
        sorted(
            map(re.escape, [*CSS_TOKEN_RENAMES, *REMOVED_SIZE_TOKENS]),
            key=len,
            reverse=True,
        )
    )
    + r")(?![\w-])(\s*:[^;}]*;?)?"
)


# Radii keep their names across the contracts with new values, so an old name cannot read a new one.
_ALIASED_TOKEN_READS: Final[Mapping[str, str]] = {
    **{
        name: target
        for name, target in CSS_TOKEN_RENAMES.items()
        if target is not None and not name.startswith("--radius-")
    },
    **COMPUTED_TOKEN_READS,
}


@pure
def contract_1_alias_css(declared: frozenset[str]) -> str:
    """A rule giving each contract-1 name the contract-2 token it became, for the tokens in ``declared`` only.

    A page written against contract 1 that sets its own look reads the old names, which a contract-2 theme no longer
    declares; with this rule after the theme's files it follows the theme again. A name whose token the theme does
    not declare is left out, so the page keeps its own value for it rather than reading a token it does not have.
    Empty when nothing declared has an old name."""
    lines = [
        f"  {name}: var({target});"
        for name, target in _ALIASED_TOKEN_READS.items()
        if target in declared
    ]
    if not lines:
        return ""
    return ":root {\n" + "\n".join(lines) + "\n}\n"


class CssRenameResult(FrozenModel):
    """A style text in contract 2's names, with what contract 1 declared and what was dropped."""

    text: str = Field(description="The rewritten text")
    dropped: tuple[str, ...] = Field(
        default=(), description="Computed tokens whose declarations were removed"
    )
    declared: tuple[tuple[str, str], ...] = Field(
        default=(),
        description="Each contract-1 token the text declared, with its value",
    )


@pure
def rename_css_tokens(text: str) -> CssRenameResult:
    """Renames every contract-1 custom property in a style text, declared or referenced. A declared computed token
    becomes a comment; a referenced one reads the computed state. A referenced type size reads the size itself."""
    dropped: list[str] = []
    declared: list[tuple[str, str]] = []

    def rewrite(match: re.Match[str]) -> str:
        name, declaration = match.group(1), match.group(2)
        if declaration is not None:
            declared.append((name, declaration.strip().lstrip(":").rstrip(";").strip()))
        if name in REMOVED_SIZE_TOKENS:
            if declaration is not None:
                dropped.append(name)
                return f"/* {name}: contract 2 sets sizes in its type roles */"
            return match.group(0)
        renamed = CSS_TOKEN_RENAMES[name]
        if declaration is not None:
            if renamed is None:
                dropped.append(name)
                return f"/* {name}: contract 2 computes hover and pressed states */"
            return renamed + declaration
        return renamed if renamed is not None else COMPUTED_TOKEN_READS[name]

    renamed_text = _CSS_TOKEN_PATTERN.sub(rewrite, text)
    renamed_text = _rename_size_references(renamed_text)
    return CssRenameResult(
        text=renamed_text, dropped=tuple(dropped), declared=tuple(declared)
    )


_SIZE_REFERENCE_PATTERN: Final = re.compile(
    r"var\(\s*(" + "|".join(map(re.escape, REMOVED_SIZE_TOKENS)) + r")\s*(?:,[^)]*)?\)"
)


def _rename_size_references(text: str) -> str:
    return _SIZE_REFERENCE_PATTERN.sub(
        lambda match: REMOVED_SIZE_TOKENS[match.group(1)], text
    )


@pure
def renamed_utility(utility: str) -> str | None:
    """The contract-2 class for a contract-1 utility (without variants), or None when it has no rename."""
    if utility in UTILITY_RENAMES:
        return UTILITY_RENAMES[utility]
    sided = _SIDED_RADIUS_PATTERN.match(utility)
    if sided is not None:
        return f"rounded-{sided.group(1)}-{_SIDED_RADIUS_RENAMES[sided.group(2) or '']}"
    return None


@pure
def rename_class_list(classes: str) -> str:
    """Renames every contract-1 utility in a whitespace-separated class list, keeping its variants and opacity."""
    renamed: list[str] = []
    for token in classes.split():
        replacement = _rename_class_token(token)
        if replacement:
            renamed.append(replacement)
    return " ".join(renamed)


def _rename_class_token(token: str) -> str:
    prefix_end = _variant_prefix_end(token)
    variants, rest = token[:prefix_end], token[prefix_end:]
    important = "!" if rest.startswith("!") else ""
    rest = rest[len(important) :]
    utility, slash, opacity = rest.partition("/")
    if slash and not opacity.isdigit():
        utility, slash, opacity = rest, "", ""
    replacement = renamed_utility(utility)
    if replacement is None:
        return token
    if replacement == "":
        return ""
    return f"{variants}{important}{replacement}{slash}{opacity}"


def _variant_prefix_end(token: str) -> int:
    """Where a class's variants end: after the last ``:`` outside brackets and parentheses."""
    depth = 0
    end = 0
    for index, char in enumerate(token):
        if char in "[(":
            depth += 1
        elif char in "])":
            depth -= 1
        elif char == ":" and depth == 0:
            end = index + 1
    return end


_REGEX_AFTER_CHARS: Final[str] = "(,=:[!&|?{};+-*%<>~^"
_REGEX_AFTER_KEYWORDS: Final[frozenset[str]] = frozenset(
    {
        "return",
        "typeof",
        "case",
        "do",
        "else",
        "in",
        "of",
        "new",
        "delete",
        "void",
        "throw",
        "yield",
        "await",
    }
)


def _string_segments(text: str) -> list[tuple[int, int]]:
    """The spans of literal text in a TypeScript or JavaScript source: the inside of every quoted string, and of every
    template literal between its ``${...}`` holes (whose code is scanned in turn). Comments and regex literals are
    skipped, so an apostrophe in either is never read as a quote."""
    segments: list[tuple[int, int]] = []
    _scan_code(text, 0, segments, is_hole=False)
    return segments


def _scan_code(
    text: str, index: int, segments: list[tuple[int, int]], is_hole: bool
) -> int:
    depth = 0
    previous = ""
    length = len(text)
    while index < length:
        char = text[index]
        if char in "\"'":
            end = index + 1
            while end < length and text[end] != char and text[end] != "\n":
                end += 2 if text[end] == "\\" else 1
            segments.append((index + 1, min(end, length)))
            index = end + 1
            previous = "a"
        elif char == "`":
            index = _scan_template(text, index + 1, segments)
            previous = "a"
        elif text.startswith("//", index):
            newline = text.find("\n", index)
            index = length if newline == -1 else newline
        elif text.startswith("/*", index):
            close = text.find("*/", index + 2)
            index = length if close == -1 else close + 2
        elif char == "/" and (
            previous == ""
            or previous in _REGEX_AFTER_CHARS
            or previous in _REGEX_AFTER_KEYWORDS
        ):
            index = _skip_regex(text, index + 1)
            previous = "a"
        elif char == "{":
            depth += 1
            previous = char
            index += 1
        elif char == "}":
            if is_hole and depth == 0:
                return index
            depth -= 1
            previous = char
            index += 1
        elif char.isalnum() or char in "_$":
            end = index
            while end < length and (text[end].isalnum() or text[end] in "_$"):
                end += 1
            word = text[index:end]
            previous = word if word in _REGEX_AFTER_KEYWORDS else "a"
            index = end
        else:
            if not char.isspace():
                previous = char if char not in ")]" else "a"
            index += 1
    return index


def _scan_template(text: str, index: int, segments: list[tuple[int, int]]) -> int:
    """Scans a template literal from just after its opening backtick; returns the index after its closing one."""
    start = index
    length = len(text)
    while index < length:
        char = text[index]
        if char == "\\":
            index += 2
        elif char == "`":
            segments.append((start, index))
            return index + 1
        elif text.startswith("${", index):
            segments.append((start, index))
            index = _scan_code(text, index + 2, segments, is_hole=True) + 1
            start = index
        else:
            index += 1
    segments.append((start, length))
    return length


def _skip_regex(text: str, index: int) -> int:
    in_class = False
    length = len(text)
    while index < length:
        char = text[index]
        if char == "\\":
            index += 2
            continue
        if char == "\n":
            return index
        if char == "[":
            in_class = True
        elif char == "]":
            in_class = False
        elif char == "/" and not in_class:
            index += 1
            while index < length and text[index].isalpha():
                index += 1
            return index
        index += 1
    return index


@pure
def rename_utilities_in_source(text: str) -> str:
    """Renames contract-1 utilities inside every string literal of a TypeScript or JavaScript source, leaving code,
    comments and the literals' own spacing as they were (a dropped class takes its separating space with it)."""
    pieces: list[str] = []
    cursor = 0
    for start, end in _string_segments(text):
        pieces.append(text[cursor:start])
        pieces.append(_rename_spaced(text[start:end]))
        cursor = end
    pieces.append(text[cursor:])
    return "".join(pieces)


_CLASS_TOKEN_PATTERN: Final = re.compile(r"^[!a-z0-9\-\[\]():/.&_%#,>=*@~+'\"]+$")


def _looks_like_class_list(text: str) -> bool:
    """Whether a piece of a literal is a class list rather than prose: every word could be a class (no capitals,
    no sentence punctuation) and at least one has a hyphen, as every utility the tables rename does but ``rounded``."""
    words = text.split()
    return (
        bool(words)
        and all(_CLASS_TOKEN_PATTERN.match(word) for word in words)
        and any("-" in word for word in words)
    )


def _rename_spaced(text: str) -> str:
    if not _looks_like_class_list(text):
        return text
    pieces = re.split(r"(\s+)", text)
    out: list[str] = []
    for piece in pieces:
        if piece == "" or piece.isspace():
            out.append(piece)
            continue
        out.append(_rename_class_token(piece))
    joined = "".join(out)
    if joined == text:
        return text
    # A dropped class leaves two spaces, or one at an edge it did not have before.
    collapsed = re.sub(r"(?<=\S)  +(?=\S)", " ", joined)
    if not text[:1].isspace():
        collapsed = collapsed.lstrip(" ")
    if not text[-1:].isspace():
        collapsed = collapsed.rstrip(" ")
    return collapsed


@pure
def rename_source(text: str, suffix: str) -> str:
    """Renames a source file's contract-1 names by its kind: custom properties everywhere, utilities in the string
    literals of TypeScript and JavaScript."""
    renamed = rename_css_tokens(text).text
    if suffix in (".ts", ".tsx", ".js", ".mjs"):
        renamed = rename_utilities_in_source(renamed)
    return renamed
