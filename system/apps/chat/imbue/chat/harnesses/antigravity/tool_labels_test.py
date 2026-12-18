"""Unit tests for antigravity tool labels -- confirming the shared claude/codex vocabulary."""

from __future__ import annotations

import pytest

from imbue.chat.harnesses.antigravity.tool_labels import action_note
from imbue.chat.harnesses.antigravity.tool_labels import action_parts
from imbue.chat.harnesses.antigravity.tool_labels import shell_command
from imbue.chat.harnesses.antigravity.tool_labels import tool_labels


def test_run_command_reads_like_bash() -> None:
    header, caption = tool_labels(
        "run_command", '{"CommandLine":"python3 showcase.py"}', "Running python3 showcase.py"
    )
    assert header == "Tool: Bash"
    assert caption == "Running python3 showcase.py"


@pytest.mark.parametrize(
    "tool_name, args_json, expected",
    [
        pytest.param("read_file", '{"Path":"/home/user/app.py"}', ("Tool: Read", "Reading app.py"), id="read_file"),
        pytest.param("write_file", '{"Path":"/a/b/notes.md"}', ("Tool: Write", "Writing notes.md"), id="write_file"),
        pytest.param(
            "edit_file", '{"Path":"/home/user/showcase.py"}', ("Tool: Edit", "Editing showcase.py"), id="edit_file"
        ),
        pytest.param("update_steps", '{"steps":[]}', ("Tool: Steps", "Updating steps…"), id="update_steps"),
        pytest.param(
            "run_workflow",
            '{"Description":"Fan out review"}',
            ("Tool: Workflow", "Running workflow Fan out review"),
            id="run_workflow",
        ),
        pytest.param("swarm", '{"action":"status"}', ("Tool: Swarm", 'Managing swarm "status"'), id="swarm"),
        pytest.param(
            "call_mcp_tool",
            '{"ServerName":"t3-code","ToolName":"delegate_task","Arguments":{}}',
            ("Tool: delegate_task", "Running delegate task"),
            id="call_mcp_tool",
        ),
        pytest.param(
            "list_resources",
            '{"ServerName":"t3-code"}',
            ("Tool: ListMcpResources", "Listing MCP resources t3-code"),
            id="list_resources",
        ),
        pytest.param(
            "read_resource",
            '{"ServerName":"t3-code","Uri":"file:///docs/api.md"}',
            ("Tool: ReadMcpResource", "Reading MCP resource file:///docs/api.md"),
            id="read_resource",
        ),
    ],
)
def test_current_agy_tools_map_to_shared_vocabulary(tool_name: str, args_json: str, expected: tuple[str, str]) -> None:
    assert tool_labels(tool_name, args_json, "") == expected


def test_edit_uses_basename_target() -> None:
    header, caption = tool_labels("replace_file_content", '{"TargetFile":"/home/user/showcase.py"}', "ignored")
    assert header == "Tool: Edit"
    assert caption == "Editing showcase.py"


def test_write_reads_like_write() -> None:
    header, caption = tool_labels("write_to_file", '{"TargetFile":"/a/b/notes.md","CodeContent":"..."}', "x")
    assert (header, caption) == ("Tool: Write", "Writing notes.md")


def test_grep_quotes_the_query() -> None:
    header, caption = tool_labels("grep_search", '{"Query":"magic"}', "Grep search showcase.py")
    assert header == "Tool: Grep"
    assert caption == 'Searching "magic"'


def test_list_dir_diverges_naturally() -> None:
    header, caption = tool_labels("list_dir", '{"DirectoryPath":"/home/user"}', "Listing directory /home/user")
    assert (header, caption) == ("Tool: List", "Listing user")


def test_web_search_matches_codex_phrase() -> None:
    # agy's real search_web uses a lowercase "query" key (grep_search uses "Query");
    # the label match is case-insensitive so both read the same.
    header, caption = tool_labels("search_web", '{"query":"gemini docs"}', "Web search")
    assert (header, caption) == ("Tool: WebSearch", 'Searching the web "gemini docs"')


def test_invoke_subagent_matches_claude_fixed_caption() -> None:
    header, caption = tool_labels("invoke_subagent", '{"Name":"researcher"}', "x")
    assert (header, caption) == ("Tool: Agent", "Delegating to sub-agent…")


def test_unmapped_agy_only_tool_falls_back_to_native_caption() -> None:
    header, caption = tool_labels("some_future_tool", '{"Whatever":"x"}', "Doing a new thing")
    assert header == "Tool: some_future_tool"
    assert caption == "Doing a new thing"


def test_unmapped_tool_falls_back_to_tool_summary_then_target_then_generic() -> None:
    assert tool_labels("some_future_tool", "{}", "", "Custom summary") == ("Tool: some_future_tool", "Custom summary")
    assert tool_labels("some_future_tool", '{"Path":"/a/b.py"}', "") == ("Tool: some_future_tool", "Running b.py")
    assert tool_labels("some_future_tool", "{}", "") == ("Tool: some_future_tool", "Running tool…")


def test_direct_mcp_tool_name_uses_mcp_caption() -> None:
    assert tool_labels("mcp__deepwiki__ask_question", "{}", "") == (
        "Tool: mcp__deepwiki__ask_question",
        "Running ask question",
    )


def test_the_rest_of_agys_declared_tools_are_mapped_to_shared_vocabulary() -> None:
    assert tool_labels("find_by_name", '{"Pattern":"*.py"}', "") == ("Tool: Glob", 'Searching "*.py"')
    assert tool_labels("read_url_content", '{"Url":"https://example.com"}', "") == (
        "Tool: WebFetch",
        "Fetching page https://example.com",
    )
    assert tool_labels("manage_task", '{"Action":"list"}', "")[0] == "Tool: Task"
    assert tool_labels("schedule", '{"Prompt":"digest"}', "")[0] == "Tool: Schedule"
    assert tool_labels("define_subagent", '{"name":"researcher"}', "")[0] == "Tool: Agent"
    assert tool_labels("manage_subagents", '{"Action":"list"}', "")[0] == "Tool: Agent"
    assert tool_labels("send_message", '{"Recipient":"conv-1"}', "")[0] == "Tool: Message"
    assert tool_labels("ask_question", "{}", "")[0] == "Tool: Question"


def test_no_target_and_no_native_caption_uses_bare_verb() -> None:
    header, caption = tool_labels("run_command", "{}", "")
    assert header == "Tool: Bash"
    assert caption == "Running…"


def test_malformed_args_falls_back_to_native_caption() -> None:
    header, caption = tool_labels("run_command", "{not json", "Running something")
    assert caption == "Running something"


def test_shell_command_reads_agys_command_key_and_ignores_other_tools() -> None:
    assert shell_command("run_command", '{"CommandLine":"ls -la"}') == "ls -la"
    assert shell_command("read_file", '{"Path":"/x"}') is None
    assert shell_command("view_file", '{"AbsolutePath":"/x"}') is None
    assert shell_command("run_command", "not json") is None


@pytest.mark.parametrize(
    "tool_name, args_json, expected",
    [
        pytest.param("read_file", '{"Path":"/home/user/src/app.py"}', ("read", "app.py"), id="read_file"),
        pytest.param("write_file", '{"Path":"/a/b/notes.md"}', ("wrote", "notes.md"), id="write_file"),
        pytest.param("edit_file", '{"Path":"/a/b/views.ts"}', ("edited", "views.ts"), id="edit_file"),
        pytest.param("run_command", '{"CommandLine":"uv run pytest"}', ("ran", "uv run pytest"), id="run_command"),
        pytest.param("search_web", '{"query":"gemini docs"}', ("searched the web", '"gemini docs"'), id="search_web"),
        pytest.param(
            "read_url_content",
            '{"Url":"https://example.com"}',
            ("fetched", "https://example.com"),
            id="read_url_content",
        ),
        pytest.param(
            "grep_search",
            '{"Query":"harness","SearchPath":"system/apps/chat/src"}',
            ("searched", '"harness" in src'),
            id="grep_search_with_scope",
        ),
        pytest.param(
            "invoke_subagent",
            '{"Role":"Codebase Researcher","TypeName":"research"}',
            ("delegated", "Codebase Researcher"),
            id="invoke_subagent_with_role",
        ),
        pytest.param("invoke_subagent", "{}", ("delegated to a sub-agent", ""), id="invoke_subagent_bare"),
        pytest.param(
            "call_mcp_tool",
            '{"ServerName":"t3-code","ToolName":"delegate_task"}',
            ("called delegate task", ""),
            id="call_mcp_tool",
        ),
        pytest.param("call_mcp_tool", "{}", ("call_mcp_tool", ""), id="call_mcp_tool_without_name"),
        pytest.param("update_steps", '{"steps":[]}', ("updated steps", ""), id="update_steps"),
        pytest.param("run_workflow", '{"Description":"Sweep tests"}', ("ran workflow", "Sweep tests"), id="workflow"),
        pytest.param(
            "mcp__notion__search",
            '{"query":"roadmap"}',
            ("called search", '"roadmap"'),
            id="direct_mcp_tool",
        ),
        pytest.param(
            "some_future_tool",
            '{"Path":"/a/b/file.py"}',
            ("some_future_tool", "file.py"),
            id="unknown_tool_names_itself",
        ),
        pytest.param("", "{}", ("ran a tool", ""), id="nameless"),
    ],
)
def test_agy_action_parts(tool_name: str, args_json: str, expected: tuple[str, str]) -> None:
    assert action_parts(tool_name, args_json) == expected


def test_action_note_reads_tool_summary_for_run_command_only() -> None:
    assert (
        action_note("run_command", '{"CommandLine":"git status","toolSummary":"Git status check"}')
        == "Git status check"
    )
    assert action_note("run_command", '{"CommandLine":"git status"}', "Body summary") == "Body summary"
    assert action_note("run_command", '{"CommandLine":"git status"}', "") is None
    assert action_note("read_file", '{"Path":"/a/b.py","toolSummary":"Ignored"}', "Ignored") is None
