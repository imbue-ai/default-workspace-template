"""Tests that every non-Claude harness prompt points at the workspace's shared memory folder."""

from __future__ import annotations

import json
import tomllib
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[2]
_MNGR_SETTINGS = _REPO_ROOT / ".mngr" / "settings.toml"
_CLAUDE_SETTINGS = _REPO_ROOT / ".claude" / "settings.json"
_CONTAINER_HOME = "/home/user"
_MEMORY_DIR = f"{_CONTAINER_HOME}/workspace/data/memories"
_MEMORY_PARAGRAPH_PREFIX = "Workspace memory:"
_AGENT_TYPES = tomllib.loads(_MNGR_SETTINGS.read_text())["agent_types"]
_NON_CLAUDE_HARNESSES = tuple(
    sorted(
        name
        for name, config in _AGENT_TYPES.items()
        if "parent_type" not in config and name != "claude"
    )
)


def _harness_prompt(agent_type: str) -> str:
    return "\n".join(_AGENT_TYPES[agent_type].get("append_system_prompt__extend", []))


def _memory_paragraph(agent_type: str) -> str:
    paragraphs = [
        paragraph
        for paragraph in _harness_prompt(agent_type).split("\n\n")
        if paragraph.startswith(_MEMORY_PARAGRAPH_PREFIX)
    ]
    assert len(paragraphs) == 1, (
        f"{agent_type}'s harness prompt has {len(paragraphs)} paragraphs starting "
        f"{_MEMORY_PARAGRAPH_PREFIX!r}; it needs exactly one"
    )
    return paragraphs[0]


def test_non_claude_harnesses_are_found() -> None:
    assert "codex" in _NON_CLAUDE_HARNESSES


@pytest.mark.parametrize("agent_type", _NON_CLAUDE_HARNESSES)
def test_harness_prompt_points_at_the_shared_memory_index(agent_type: str) -> None:
    """The paragraph names the index by absolute path: agy runs with a per-agent HOME."""
    assert f"{_MEMORY_DIR}/MEMORY.md" in _memory_paragraph(agent_type)


def test_every_non_claude_harness_gets_the_same_memory_paragraph() -> None:
    paragraphs = {
        agent_type: _memory_paragraph(agent_type)
        for agent_type in _NON_CLAUDE_HARNESSES
    }
    assert len(set(paragraphs.values())) == 1, (
        "the non-Claude harnesses' memory paragraphs differ; keep them identical: "
        f"{json.dumps(paragraphs, indent=2)}"
    )


def test_shared_memory_dir_is_claudes_auto_memory_directory() -> None:
    claude_dir = json.loads(_CLAUDE_SETTINGS.read_text())["autoMemoryDirectory"]
    assert claude_dir.replace("~", _CONTAINER_HOME, 1) == _MEMORY_DIR
