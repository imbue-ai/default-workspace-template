"""Tests that `autoMemoryDirectory` in `.claude/settings.json` points Claude at the workspace's memory folder.

Claude Code silently ignores a repo-relative `autoMemoryDirectory` and falls back
to `~/.claude/projects/<slug>/memory/`, and resolves a `~`-rooted one against the
agent's `HOME`, which is `/root` for some agents on Lima and Modal workspaces.
Only the absolute path lands every Claude agent in the shared, backed-up folder.
"""

from __future__ import annotations

import json
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[2]
_CLAUDE_SETTINGS = _REPO_ROOT / ".claude" / "settings.json"
_WORKSPACE_MEMORY_DIR = "/home/user/workspace/data/memories"


def test_auto_memory_directory_is_the_absolute_workspace_memory_folder() -> None:
    memory_dir = json.loads(_CLAUDE_SETTINGS.read_text()).get("autoMemoryDirectory")
    assert memory_dir == _WORKSPACE_MEMORY_DIR, (
        f"autoMemoryDirectory is {memory_dir!r}; use {_WORKSPACE_MEMORY_DIR!r}. A relative path is "
        "ignored by Claude Code and a ~-rooted one follows HOME, which varies by provider."
    )
