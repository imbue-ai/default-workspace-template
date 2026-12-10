from typing import Any

import pytest

from imbue.chat.harnesses.grok.tool_labels import action_note
from imbue.chat.harnesses.grok.tool_labels import action_parts
from imbue.chat.harnesses.grok.tool_labels import shell_command
from imbue.chat.harnesses.grok.tool_labels import tool_labels


@pytest.mark.parametrize(
    "tool_name, tool_input, expected_labels, expected_action",
    [
        pytest.param(
            "Shell",
            {"command": "ls -a", "description": "list the files"},
            ("Tool: Shell", "Running list the files"),
            ("ran", "ls -a"),
            id="shell_captions_its_description_and_chips_its_command",
        ),
        pytest.param(
            "Shell", {"command": "ls -a"}, ("Tool: Shell", "Running ls -a"), ("ran", "ls -a"), id="shell_with_no_note"
        ),
        pytest.param(
            "Read",
            {"path": "/work/notes/plan.md", "limit": 80},
            ("Tool: Read", "Reading plan.md"),
            ("read", "plan.md"),
            id="read",
        ),
        pytest.param(
            "Write",
            {"path": "/work/out.txt", "contents": "x"},
            ("Tool: Write", "Writing out.txt"),
            ("wrote", "out.txt"),
            id="write",
        ),
        pytest.param(
            "StrReplace",
            {"path": "/work/app.py", "old_string": "a", "new_string": "b"},
            ("Tool: StrReplace", "Editing app.py"),
            ("edited", "app.py"),
            id="str_replace",
        ),
        pytest.param(
            "Grep",
            {"pattern": "TODO", "path": "/work/src"},
            ("Tool: Grep", 'Searching "TODO"'),
            ("searched", '"TODO" in src'),
            id="grep_names_what_was_sought_and_where",
        ),
        pytest.param(
            "Glob",
            {"glob_pattern": "*.py", "target_directory": "/work/src"},
            ("Tool: Glob", 'Searching "*.py"'),
            ("searched", '"*.py" in src'),
            id="glob",
        ),
        pytest.param(
            "GetDynamicTools",
            {"namespace": "cursor", "toolName": "AwaitShell"},
            ("Tool: GetDynamicTools", "Loading tool AwaitShell"),
            ("loaded tool", "AwaitShell"),
            id="get_dynamic_tools",
        ),
        pytest.param(
            "Task",
            {"description": "run the checks", "prompt": "run it", "subagent_type": "generalPurpose"},
            ("Tool: Task", "Delegating to sub-agent…"),
            ("delegated", "run the checks"),
            id="task",
        ),
        pytest.param(
            "Task",
            {"prompt": "run it"},
            ("Tool: Task", "Delegating to sub-agent…"),
            ("delegated to a sub-agent", ""),
            id="task_with_no_description",
        ),
        pytest.param(
            "AwaitShell",
            {"shell_id": "1234", "block_until_ms": 50000},
            ("Tool: AwaitShell", "Running tool…"),
            ("AwaitShell", ""),
            id="a_tool_with_no_verb_reads_as_its_name",
        ),
        pytest.param(
            "Delete",
            {"path": "/work/old.txt"},
            ("Tool: Delete", "Running old.txt"),
            ("Delete", "old.txt"),
            id="a_tool_with_no_verb_and_a_target",
        ),
        pytest.param("", {}, ("Tool", "Running tool…"), ("ran a tool", ""), id="no_tool_name"),
    ],
)
def test_a_call_is_labelled_by_its_tool_and_what_it_acts_on(
    tool_name: str, tool_input: dict[str, Any], expected_labels: tuple[str, str], expected_action: tuple[str, str]
) -> None:
    assert tool_labels(tool_name, tool_input) == expected_labels
    assert action_parts(tool_name, tool_input) == expected_action


def test_only_a_shell_call_and_a_delegation_carry_the_agents_own_note() -> None:
    assert action_note("Shell", {"command": "ls", "description": "List files"}) == "List files"
    assert action_note("Task", {"description": "run the checks"}) == "run the checks"
    assert action_note("Shell", {"command": "ls"}) is None
    assert action_note("Read", {"path": "/work/a.txt", "description": "not a note"}) is None


def test_only_a_shell_call_has_a_shell_command() -> None:
    assert shell_command("Shell", {"command": "tk start abc"}) == "tk start abc"
    assert shell_command("Shell", {"description": "a call with no command"}) is None
    assert shell_command("Read", {"command": "ls"}) is None
