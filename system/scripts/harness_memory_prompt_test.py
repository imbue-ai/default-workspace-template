"""Tests that every harness is pointed at the workspace's shared memory folder and told the same rule for saving to it."""

from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[2]
_MNGR_SETTINGS = _REPO_ROOT / ".mngr" / "settings.toml"
_CLAUDE_SETTINGS = _REPO_ROOT / ".claude" / "settings.json"
_CLAUDE_MD = _REPO_ROOT / "CLAUDE.md"
_MEMORY_DIR = "/home/user/workspace/data/memories"
_MEMORY_PARAGRAPH_PREFIX = "Workspace memory:"
_SAVE_PARAGRAPH_PREFIX = "Check every message from the user"
_CLAUDE_SAVE_RULE_PREFIX = "Save a note"
_SAVE_RULE_LIST_OPENER = "when: "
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


def _paragraph_starting(agent_type: str, prefix: str) -> str:
    paragraphs = [
        paragraph
        for paragraph in _harness_prompt(agent_type).split("\n\n")
        if paragraph.startswith(prefix)
    ]
    assert len(paragraphs) == 1, (
        f"{agent_type}'s harness prompt has {len(paragraphs)} paragraphs starting "
        f"{prefix!r}; it needs exactly one"
    )
    return paragraphs[0]


def _memory_paragraph(agent_type: str) -> str:
    return _paragraph_starting(agent_type, _MEMORY_PARAGRAPH_PREFIX)


def _save_paragraph(agent_type: str) -> str:
    return _paragraph_starting(agent_type, _SAVE_PARAGRAPH_PREFIX)


def _claude_save_rule_sentences() -> list[str]:
    """The sentences of CLAUDE.md's rule for saving, the first cut to its list of occasions."""
    rules = [
        line
        for line in _CLAUDE_MD.read_text().splitlines()
        if line.startswith(_CLAUDE_SAVE_RULE_PREFIX)
    ]
    assert len(rules) == 1, (
        f"CLAUDE.md has {len(rules)} lines starting {_CLAUDE_SAVE_RULE_PREFIX!r}; it needs exactly one"
    )
    first, *rest = re.split(r"(?<=\.) (?=[A-Z])", rules[0])
    assert _SAVE_RULE_LIST_OPENER in first
    return [first.split(_SAVE_RULE_LIST_OPENER, 1)[1], *rest]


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


def test_every_non_claude_harness_gets_the_same_save_paragraph() -> None:
    paragraphs = {
        agent_type: _save_paragraph(agent_type) for agent_type in _NON_CLAUDE_HARNESSES
    }
    assert len(set(paragraphs.values())) == 1, (
        "the non-Claude harnesses' paragraphs on saving differ; keep them identical: "
        f"{json.dumps(paragraphs, indent=2)}"
    )


def test_claudes_save_rule_has_its_four_sentences() -> None:
    """When to save, what never to save, how to touch the index, and what to tell the user."""
    assert len(_claude_save_rule_sentences()) == 4


@pytest.mark.parametrize("agent_type", _NON_CLAUDE_HARNESSES)
def test_harness_save_rule_is_claudes(agent_type: str) -> None:
    """A chat saves the same things on every harness: each sentence of CLAUDE.md's rule is in the paragraph."""
    paragraph = _save_paragraph(agent_type)
    for sentence in _claude_save_rule_sentences():
        assert sentence in paragraph, (
            f"{agent_type}'s paragraph on saving lacks this sentence of CLAUDE.md's rule: {sentence!r}"
        )


def test_shared_memory_dir_is_claudes_auto_memory_directory() -> None:
    claude_dir = json.loads(_CLAUDE_SETTINGS.read_text())["autoMemoryDirectory"]
    assert claude_dir == _MEMORY_DIR
