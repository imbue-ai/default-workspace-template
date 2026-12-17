"""antigravity's tool-call labels. The claude peer is :mod:`harnesses.claude.tool_labels`;
the codex peer is :mod:`harnesses.codex.tool_labels`.

agy names every tool descriptively (``run_command``, ``read_file``, ``edit_file``). To make
agy read *identically* to the other harnesses, we synthesize labels from the shared
vocabulary -- mapping each agy tool to the same header noun (``Read``/``Edit``/``Bash``/
``Grep``/``WebSearch``/…) and caption verb claude reports and codex normalizes to -- using
the shared helpers in :mod:`harnesses.tool_labels`.

Both the current agy 1.5.x tool surface (``read_file``/``write_file``/``edit_file``/
``call_mcp_tool``/``update_steps``/``run_workflow``/``swarm``/``list_resources``/
``read_resource``) and legacy agy 1.1.x names (``view_file``/``write_to_file``/
``replace_file_content``/``grep_search``/``list_dir``/``find_by_name``) are mapped so old
and new transcripts render consistently.
"""

from __future__ import annotations

from typing import Any
from typing import Final

from imbue.chat.harnesses.tool_labels import GENERIC_CAPTION
from imbue.chat.harnesses.tool_labels import MAX_NOTE_LENGTH
from imbue.chat.harnesses.tool_labels import basename
from imbue.chat.harnesses.tool_labels import mcp_caption
from imbue.chat.harnesses.tool_labels import parse_input_preview
from imbue.chat.harnesses.tool_labels import past_tense
from imbue.chat.harnesses.tool_labels import quoted
from imbue.chat.harnesses.tool_labels import shorten
from imbue.imbue_common.pure import pure

# A target renderer: how a tool's target argument reads in the caption and chip.
_BASENAME: Final[str] = "basename"
_QUOTED: Final[str] = "quoted"
_SHORTEN: Final[str] = "shorten"

# agy tool -> (header noun, caption verb, arg keys for the target, target renderer). The
# nouns/verbs are the shared vocabulary (what claude reports, what codex normalizes to), so
# the harnesses read alike. Arg keys are tried in order; the first present string wins.
_LABELS: Final[dict[str, tuple[str, str, tuple[str, ...], str]]] = {
    # Current agy 1.5.x tool surface.
    "read_file": ("Read", "Reading", ("Path", "AbsolutePath", "TargetFile"), _BASENAME),
    "write_file": ("Write", "Writing", ("Path", "TargetFile"), _BASENAME),
    "edit_file": ("Edit", "Editing", ("Path", "TargetFile"), _BASENAME),
    "run_command": ("Bash", "Running", ("CommandLine",), _SHORTEN),
    "search_web": ("WebSearch", "Searching the web", ("query",), _QUOTED),
    "manage_task": ("Task", "Managing a background task", ("Action",), _QUOTED),
    "schedule": ("Schedule", "Scheduling", ("Prompt",), _QUOTED),
    "define_subagent": ("Agent", "Defining a sub-agent", ("Name",), _QUOTED),
    "manage_subagents": ("Agent", "Managing sub-agents", ("Action",), _QUOTED),
    "send_message": ("Message", "Messaging a sub-agent", ("Recipient",), _QUOTED),
    "ask_question": ("Question", "Asking a question", (), _QUOTED),
    "update_steps": ("Steps", "Updating steps", (), _SHORTEN),
    "run_workflow": ("Workflow", "Running workflow", ("Description", "ScriptPath"), _SHORTEN),
    "swarm": ("Swarm", "Managing swarm", ("action", "name"), _QUOTED),
    "list_resources": ("ListMcpResources", "Listing MCP resources", ("ServerName",), _SHORTEN),
    "read_resource": ("ReadMcpResource", "Reading MCP resource", ("Uri",), _SHORTEN),
    # Legacy agy 1.1.x tool names (kept for historical transcripts).
    "view_file": ("Read", "Reading", ("AbsolutePath", "TargetFile", "Path"), _BASENAME),
    "write_to_file": ("Write", "Writing", ("TargetFile", "Path"), _BASENAME),
    "replace_file_content": ("Edit", "Editing", ("TargetFile", "Path"), _BASENAME),
    "multi_replace_file_content": ("Edit", "Editing", ("TargetFile", "Path"), _BASENAME),
    "grep_search": ("Grep", "Searching", ("Query",), _QUOTED),
    "list_dir": ("List", "Listing", ("DirectoryPath",), _BASENAME),
    "find_by_name": ("Glob", "Searching", ("Pattern",), _QUOTED),
    "read_url_content": ("WebFetch", "Fetching page", ("Url", "URL"), _SHORTEN),
    "generate_image": ("ImageGen", "Generating an image", ("Prompt", "ImageName"), _QUOTED),
}

# Subagent delegation gets the exact fixed caption claude uses for its Agent/Task tools.
_SUBAGENT_TOOL_NAMES: Final[frozenset[str]] = frozenset({"invoke_subagent"})
_SUBAGENT_HEADER: Final[str] = "Tool: Agent"
_SUBAGENT_CAPTION: Final[str] = "Delegating to sub-agent…"

_RUN_COMMAND_TOOL_NAME: Final[str] = "run_command"
_CALL_MCP_TOOL_NAME: Final[str] = "call_mcp_tool"
_GREP_SEARCH_TOOL_NAME: Final[str] = "grep_search"

# Generic fallback keys for unmapped tools, ordered most specific first (mirroring claude).
_FALLBACK_PATH_KEYS: Final[tuple[str, ...]] = (
    "Path",
    "file_path",
    "AbsolutePath",
    "TargetFile",
    "DirectoryPath",
    "SearchPath",
)
_FALLBACK_TEXT_KEYS: Final[tuple[str, ...]] = ("CommandLine", "command", "Url", "Uri")
_FALLBACK_QUOTED_KEYS: Final[tuple[str, ...]] = ("Query", "Pattern")
_FALLBACK_PLAIN_KEYS: Final[tuple[str, ...]] = ("Description", "Prompt")


@pure
def _first_string_ci(args: dict[str, Any], keys: tuple[str, ...]) -> str | None:
    """The first key's non-empty string value, matched case-insensitively. agy is
    inconsistent about arg-key casing (``grep_search`` uses ``Query`` but ``search_web``
    uses ``query``), so we normalize both sides rather than enumerate every casing."""
    lowered = {key.lower(): value for key, value in args.items()}
    for key in keys:
        value = lowered.get(key.lower())
        if isinstance(value, str) and value:
            return value
    return None


@pure
def _render_target(value: str, renderer: str) -> str:
    if renderer == _BASENAME:
        return basename(value)
    if renderer == _QUOTED:
        return quoted(value)
    return shorten(value)


@pure
def _fallback_target(args: dict[str, Any]) -> str | None:
    """Best-effort target for an unmapped tool from common argument names."""
    path = _first_string_ci(args, _FALLBACK_PATH_KEYS)
    if path is not None:
        return basename(path)
    text = _first_string_ci(args, _FALLBACK_TEXT_KEYS)
    if text is not None:
        return shorten(text)
    searched = _first_string_ci(args, _FALLBACK_QUOTED_KEYS)
    if searched is not None:
        return quoted(searched)
    plain = _first_string_ci(args, _FALLBACK_PLAIN_KEYS)
    if plain is not None:
        return shorten(plain)
    return None


@pure
def tool_labels(tool_name: str, args_json: str, native_caption: str, tool_summary: str = "") -> tuple[str, str]:
    """``(header_label, caption_label)`` for one agy tool call.

    ``args_json`` is the raw (untruncated) ChatToolCall args JSON. ``native_caption`` is agy's
    model-authored ``toolAction`` verb phrase when present; ``tool_summary`` is its
    ``toolSummary`` noun phrase. Both serve as graceful fallbacks when synthesis finds no
    mapped tool or target.
    """
    if tool_name in _SUBAGENT_TOOL_NAMES:
        return _SUBAGENT_HEADER, _SUBAGENT_CAPTION

    args = parse_input_preview(args_json)

    if tool_name == _CALL_MCP_TOOL_NAME:
        mcp_tool = _first_string_ci(args, ("ToolName",))
        if mcp_tool is not None:
            return f"Tool: {mcp_tool}", f"Running {mcp_tool.replace('_', ' ')}"
        return f"Tool: {_CALL_MCP_TOOL_NAME}", (
            native_caption or (shorten(tool_summary) if tool_summary.strip() else "") or GENERIC_CAPTION
        )

    entry = _LABELS.get(tool_name)
    if entry is None:
        header = f"Tool: {tool_name}" if tool_name else "Tool"
        mcp = mcp_caption(tool_name)
        if mcp is not None:
            return header, mcp
        if native_caption:
            return header, native_caption
        if tool_summary.strip():
            return header, shorten(tool_summary)
        fallback = _fallback_target(args)
        if fallback is not None:
            return header, f"Running {fallback}"
        return header, GENERIC_CAPTION

    noun, verb, keys, renderer = entry
    header = f"Tool: {noun}"
    target = _first_string_ci(args, keys)
    if target is not None:
        return header, f"{verb} {_render_target(target, renderer)}"
    # No parseable target: prefer agy's own caption over a bare verb.
    return header, (native_caption or f"{verb}…")


@pure
def action_parts(tool_name: str, args_json: str) -> tuple[str, str]:
    """``(verb, target)`` for a tool chip -- what this agy call did, in past tense.

    An unmapped tool falls back to its own name plus any recognizable target (matching
    claude and grok) so future agy tool renames still name the tool rather than rendering
    ``Running tool…``.
    """
    if not tool_name:
        return "ran a tool", ""

    args = parse_input_preview(args_json)

    if tool_name in _SUBAGENT_TOOL_NAMES:
        delegated = _first_string_ci(args, ("Role", "TypeName", "Name"))
        return ("delegated", shorten(delegated)) if delegated is not None else ("delegated to a sub-agent", "")

    if tool_name == _CALL_MCP_TOOL_NAME:
        mcp_tool = _first_string_ci(args, ("ToolName",))
        if mcp_tool is not None:
            return f"called {mcp_tool.replace('_', ' ')}", ""
        return _CALL_MCP_TOOL_NAME, ""

    entry = _LABELS.get(tool_name)
    if entry is not None:
        _noun, verb, keys, renderer = entry
        target = _first_string_ci(args, keys)
        rendered_target = _render_target(target, renderer) if target is not None else ""
        if tool_name == _GREP_SEARCH_TOOL_NAME and target is not None:
            scope = _first_string_ci(args, ("SearchPath",))
            if scope is not None:
                rendered_target = f"{rendered_target} in {basename(scope)}"
        return past_tense(verb), rendered_target

    mcp = mcp_caption(tool_name)
    if mcp is not None:
        return f"called {mcp.removeprefix('Running ')}", _fallback_target(args) or ""

    return tool_name, _fallback_target(args) or ""


@pure
def action_note(tool_name: str, args_json: str, tool_summary: str = "") -> str | None:
    """The agent's own short description of a ``run_command`` call (``toolSummary``), or None.

    Mirrors claude's ``Bash.description`` note: only shell calls carry a model-authored
    summary, and absent summaries return None rather than being inferred.
    """
    if tool_name != _RUN_COMMAND_TOOL_NAME:
        return None
    summary = _first_string_ci(parse_input_preview(args_json), ("toolSummary",)) or tool_summary
    if not summary.strip():
        return None
    return shorten(summary, MAX_NOTE_LENGTH)


@pure
def shell_command(tool_name: str, args_json: str) -> str | None:
    """The shell command this tool call runs, or None if it is not a shell call.

    The ONE question each harness answers for itself. Whether that command is a tk lifecycle
    invocation is decided centrally (``tool_output.is_pure_tk_lifecycle_command`` for the hide
    rule, ``is_tk_lifecycle_anywhere`` for the truncation exemption), so the rules live in one
    place and cannot drift between harnesses.
    """
    if tool_name != _RUN_COMMAND_TOOL_NAME:
        return None
    return _first_string_ci(parse_input_preview(args_json), ("CommandLine",))
