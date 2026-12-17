"""The detached runners of the commands agents start with ``run_in_background.py``, found by their command lines.

``system/scripts/workspace_bare_scripts/run_in_background.py`` runs a command through a detached copy of itself
(``--foreground``) that starts a session of its own and drops ``MNGR_AGENT_ID`` from its own environment, so it
outlives a stop of its caller's agent and can still report. Its parent is pid 1, so neither the walk from a process
up to its agent nor the agent's id in its environment finds it, or the command under it. Its command line does: the
detached copy is passed the caller's agent (``--agent-id``), the chat it reports to (``--chat-id``) and what the
command is for (``--description``). A test pins these flags to the script's.

Stdlib-only (see ``paths``): the workspace memory command and the Caretaker's process findings read it, the first
under a plain ``python3``.
"""

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Final, NamedTuple

RUNNER_SCRIPT_NAME: Final[str] = "run_in_background.py"
FOREGROUND_FLAG: Final[str] = "--foreground"
AGENT_ID_FLAG: Final[str] = "--agent-id"
CHAT_ID_FLAG: Final[str] = "--chat-id"
DESCRIPTION_FLAG: Final[str] = "--description"
_COMMAND_SEPARATOR: Final[str] = "--"
_VALUED_FLAGS: Final[frozenset[str]] = frozenset(
    {AGENT_ID_FLAG, CHAT_ID_FLAG, DESCRIPTION_FLAG, "--task-dir"}
)


class BackgroundRunner(NamedTuple):
    """One detached runner: the agent that started its command (None when it was started outside an agent), the
    chat it reports to, and what its command is for."""

    agent_id: str | None
    chat_id: str | None
    description: str


def read_runner(argv: Sequence[str]) -> BackgroundRunner | None:
    """The runner ``argv`` is, or None for any other command line: a Python interpreter running
    ``run_in_background.py --foreground``, with its options before the ``--`` that starts its command."""
    if len(argv) < 2 or Path(argv[1]).name != RUNNER_SCRIPT_NAME:
        return None
    options = argv[2:]
    if _COMMAND_SEPARATOR in options:
        options = options[: options.index(_COMMAND_SEPARATOR)]
    if FOREGROUND_FLAG not in options:
        return None
    values: dict[str, str] = {}
    index = 0
    while index < len(options):
        flag = options[index]
        if flag in _VALUED_FLAGS and index + 1 < len(options):
            values[flag] = options[index + 1]
            index += 2
        else:
            index += 1
    return BackgroundRunner(
        values.get(AGENT_ID_FLAG) or None,
        values.get(CHAT_ID_FLAG) or None,
        " ".join(values.get(DESCRIPTION_FLAG, "").split()),
    )


def runners_by_pid(
    argv_by_pid: Mapping[int, Sequence[str]],
) -> dict[int, BackgroundRunner]:
    """pid -> runner for every runner among the command lines, by pid."""
    found: dict[int, BackgroundRunner] = {}
    for pid, argv in argv_by_pid.items():
        runner = read_runner(argv)
        if runner is not None:
            found[pid] = runner
    return found
