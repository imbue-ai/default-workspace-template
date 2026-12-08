"""Grok's tool-call labels: ``Tool: Read`` for the header, ``Reading foo.py`` for the caption.

Grok Build 2.x reports the real tool name on every call (``Shell`` / ``Read`` / ``StrReplace`` / ...),
and mngr's common transcript names a call made through ``CallDynamicTool`` as the tool it calls, so the
header is that name and only the caption's verb and target are derived. The claude peer is
:mod:`harnesses.claude.tool_labels`.
"""

from typing import Any
from typing import Final

from imbue.chat.harnesses.tool_labels import GENERIC_CAPTION
from imbue.chat.harnesses.tool_labels import basename
from imbue.chat.harnesses.tool_labels import first_string_value
from imbue.chat.harnesses.tool_labels import past_tense
from imbue.chat.harnesses.tool_labels import quoted
from imbue.chat.harnesses.tool_labels import shorten
from imbue.chat.harnesses.tool_labels import stated_note
from imbue.imbue_common.pure import pure

SHELL_TOOL_NAME: Final[str] = "Shell"
SUBAGENT_TOOL_NAME: Final[str] = "Task"
_SUBAGENT_CAPTION: Final[str] = "Delegating to sub-agent…"

_VERB_BY_TOOL_NAME: Final[dict[str, str]] = {
    "Shell": "Running",
    "Read": "Reading",
    "Write": "Writing",
    "StrReplace": "Editing",
    "EditNotebook": "Editing notebook",
    "Grep": "Searching",
    "Glob": "Searching",
    "GetDynamicTools": "Loading tool",
    "GetMcpTools": "Loading tool",
}

# The tools whose target is what was looked for, with where as its scope.
_SEARCH_TOOL_NAMES: Final[tuple[str, ...]] = ("Grep", "Glob")

# Input keys that name what a call acts on, most specific first.
_TARGET_PATH_KEYS: Final[tuple[str, ...]] = ("path", "target_notebook")
_TARGET_TEXT_KEYS: Final[tuple[str, ...]] = ("command",)
_TARGET_QUOTED_KEYS: Final[tuple[str, ...]] = ("pattern", "glob_pattern")
_TARGET_PLAIN_KEYS: Final[tuple[str, ...]] = ("toolName", "description")
_SEARCH_SCOPE_KEYS: Final[tuple[str, ...]] = ("path", "target_directory")


@pure
def _named_target(tool_input: dict[str, Any]) -> str | None:
    path = first_string_value(tool_input, *_TARGET_PATH_KEYS)
    if path is not None:
        return basename(path)
    text = first_string_value(tool_input, *_TARGET_TEXT_KEYS)
    if text is not None:
        return shorten(text)
    searched = first_string_value(tool_input, *_TARGET_QUOTED_KEYS)
    if searched is not None:
        return quoted(searched)
    plain = first_string_value(tool_input, *_TARGET_PLAIN_KEYS)
    if plain is not None:
        return shorten(plain)
    return None


@pure
def _caption_target(tool_name: str, tool_input: dict[str, Any]) -> str | None:
    """What the call acts on, as it reads after the caption's verb; a shell call reads as its description."""
    if tool_name == SHELL_TOOL_NAME:
        described = first_string_value(tool_input, "description", "command")
        return shorten(described) if described is not None else None
    if tool_name in _SEARCH_TOOL_NAMES:
        searched = first_string_value(tool_input, *_TARGET_QUOTED_KEYS)
        if searched is not None:
            return quoted(searched)
    return _named_target(tool_input)


@pure
def _action_target(tool_name: str, tool_input: dict[str, Any]) -> str | None:
    """What the call acted on, for a chip; a shell call reads as its command, a search as its pattern and scope."""
    if tool_name == SHELL_TOOL_NAME:
        command = first_string_value(tool_input, "command")
        return shorten(command) if command is not None else None
    if tool_name in _SEARCH_TOOL_NAMES:
        searched = first_string_value(tool_input, *_TARGET_QUOTED_KEYS)
        if searched is not None:
            scope = first_string_value(tool_input, *_SEARCH_SCOPE_KEYS)
            return f"{quoted(searched)} in {basename(scope)}" if scope is not None else quoted(searched)
    return _named_target(tool_input)


@pure
def tool_labels(tool_name: str, tool_input: dict[str, Any]) -> tuple[str, str]:
    """``(header_label, caption_label)`` for one grok tool call."""
    header_label = f"Tool: {tool_name}" if tool_name else "Tool"
    if tool_name == SUBAGENT_TOOL_NAME:
        return header_label, _SUBAGENT_CAPTION
    verb = _VERB_BY_TOOL_NAME.get(tool_name)
    target = _caption_target(tool_name, tool_input)
    if verb is not None:
        return header_label, f"{verb} {target}" if target is not None else f"{verb}…"
    if target is not None:
        return header_label, f"Running {target}"
    return header_label, GENERIC_CAPTION


@pure
def action_parts(tool_name: str, tool_input: dict[str, Any]) -> tuple[str, str]:
    """``(verb, target)`` for a tool chip: what the call did, in past tense; a tool with no verb reads as its name."""
    if not tool_name:
        return "ran a tool", ""
    if tool_name == SUBAGENT_TOOL_NAME:
        delegated = first_string_value(tool_input, "description")
        return ("delegated", shorten(delegated)) if delegated is not None else ("delegated to a sub-agent", "")
    target = _action_target(tool_name, tool_input) or ""
    participle = _VERB_BY_TOOL_NAME.get(tool_name)
    return (past_tense(participle), target) if participle is not None else (tool_name, target)


@pure
def action_note(tool_name: str, tool_input: dict[str, Any]) -> str | None:
    """The agent's own description of a shell call or a delegation, or None when it wrote none."""
    if tool_name not in (SHELL_TOOL_NAME, SUBAGENT_TOOL_NAME):
        return None
    return stated_note(tool_input)


@pure
def shell_command(tool_name: str, tool_input: dict[str, Any]) -> str | None:
    """The shell command this tool call runs, or None if it is not a shell call."""
    if tool_name != SHELL_TOOL_NAME:
        return None
    command = tool_input.get("command")
    return command if isinstance(command, str) else None
