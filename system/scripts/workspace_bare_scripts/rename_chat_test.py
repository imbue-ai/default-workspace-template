"""Tests for rename_chat.py: the rename by title through the chat app the ``fake_chat_app`` fixture serves."""

from __future__ import annotations

import io
import os
from typing import Any

import pytest

from workspace_bare_scripts import rename_chat

_DOCS_CHAT_ID = "agent-0123456789abcdef0123456789abcdef"


def _run(*args: str) -> tuple[int, str, str]:
    stdout, stderr = io.StringIO(), io.StringIO()
    rc = rename_chat.main([*args], stdout=stdout, stderr=stderr)
    return rc, stdout.getvalue(), stderr.getvalue()


def _listing(*chats: tuple[str, str]) -> dict[str, Any]:
    return {
        "chats": [
            {"chat_id": chat_id, "title": title, "kind": "agent"}
            for chat_id, title in chats
        ],
        "main_chat_id": None,
    }


def test_the_chat_under_the_old_title_is_renamed_through_the_rename_route(
    fake_chat_app: Any,
) -> None:
    fake_chat_app.get_answers["/api/chats"] = (
        200,
        _listing(("agent-1", "Main chat"), (_DOCS_CHAT_ID, "Docs Chat")),
    )
    fake_chat_app.answers = [(200, {"chat_id": _DOCS_CHAT_ID, "title": "Notes Chat"})]

    rc, out, err = _run("--title", "Docs Chat", "--new-title", "Notes Chat")

    assert (rc, err) == (0, "")
    assert "Notes Chat" in out
    assert fake_chat_app.posted == [
        (f"/api/chats/{_DOCS_CHAT_ID}/rename", {"title": "Notes Chat"})
    ]


def test_no_chat_under_the_old_title_is_nothing_to_do(fake_chat_app: Any) -> None:
    fake_chat_app.get_answers["/api/chats"] = (200, _listing(("agent-1", "Main chat")))

    rc, out, _err = _run("--title", "Docs Chat", "--new-title", "Notes Chat")

    assert rc == 0
    assert "nothing to rename" in out
    assert fake_chat_app.posted == []


def test_a_refused_rename_and_an_unanswered_listing_exit_non_zero(
    fake_chat_app: Any,
) -> None:
    fake_chat_app.get_answers["/api/chats"] = (
        200,
        _listing((_DOCS_CHAT_ID, "Docs Chat")),
    )
    fake_chat_app.answers = [
        (409, {"detail": "A chat named 'Notes Chat' already exists"})
    ]
    rc, _out, err = _run("--title", "Docs Chat", "--new-title", "Notes Chat")
    assert rc == 1
    assert "already exists" in err

    fake_chat_app.get_answers["/api/chats"] = (200, {"chats": "nope"})
    rc, _out, err = _run("--title", "Docs Chat", "--new-title", "Notes Chat")
    assert rc == 2
    assert "no listing" in err

    del fake_chat_app.get_answers["/api/chats"]
    rc, _out, err = _run("--title", "Docs Chat", "--new-title", "Notes Chat")
    assert rc == 2
    assert "HTTP 404" in err


def _run_with_environment(
    overrides: dict[str, str], *args: str
) -> tuple[int, str, str]:
    """Run the script with this agent's own environment, so the registry the ``fake_chat_app``
    fixture writes is the one it reads, minus whatever chat this agent is running in (a test
    that wants one says so), plus ``overrides``."""
    environ = {
        name: value
        for name, value in os.environ.items()
        if name not in rename_chat.CHAT_ID_ENVIRONMENT_VARIABLES
    }
    environ.update(overrides)
    stdout, stderr = io.StringIO(), io.StringIO()
    rc = rename_chat.main([*args], environ=environ, stdout=stdout, stderr=stderr)
    return rc, stdout.getvalue(), stderr.getvalue()


def test_a_chat_named_by_id_is_renamed_without_listing_anything(
    fake_chat_app: Any,
) -> None:
    """--chat is the whole address: an agent renaming a chat it did not open has its id, not
    its title, and a listing would be a second way to fail."""
    fake_chat_app.answers = [(200, {"status": "ok"})]

    rc, out, err = _run_with_environment(
        {}, "--chat", _DOCS_CHAT_ID, "--new-title", "Notes"
    )

    assert (rc, err) == (0, "")
    assert _DOCS_CHAT_ID in out and "Notes" in out
    assert fake_chat_app.posted == [
        (f"/api/chats/{_DOCS_CHAT_ID}/rename", {"title": "Notes"})
    ]
    assert fake_chat_app.get_answers == {}


def test_the_chat_the_caller_runs_in_is_renamed_with_no_id_and_no_title(
    fake_chat_app: Any,
) -> None:
    """The agent's own case: "rename this chat". MINDS_CHAT_ID is the chat's id on an agent the
    chat app created, which is not the running agent's id once a chat has handed off."""
    fake_chat_app.answers = [(200, {"status": "ok"})]

    rc, _out, err = _run_with_environment(
        {"MINDS_CHAT_ID": "agent-chat", "MNGR_AGENT_ID": "agent-runtime"},
        "--new-title",
        "Notes",
    )

    assert (rc, err) == (0, "")
    assert fake_chat_app.posted == [
        ("/api/chats/agent-chat/rename", {"title": "Notes"})
    ]


def test_an_agent_that_is_its_own_chat_renames_itself_by_its_own_id(
    fake_chat_app: Any,
) -> None:
    fake_chat_app.answers = [(200, {"status": "ok"})]

    rc, _out, err = _run_with_environment(
        {"MINDS_CHAT_ID": "", "MNGR_AGENT_ID": "agent-self"}, "--new-title", "Notes"
    )

    assert (rc, err) == (0, "")
    assert fake_chat_app.posted == [
        ("/api/chats/agent-self/rename", {"title": "Notes"})
    ]


def test_nothing_naming_a_chat_is_refused_before_anything_is_sent(
    fake_chat_app: Any,
) -> None:
    rc, out, err = _run_with_environment({}, "--new-title", "Notes")

    assert (rc, out) == (2, "")
    assert "nothing says which chat" in err
    assert fake_chat_app.posted == []


def test_a_refusal_by_id_exits_non_zero_and_prints_the_reason(
    fake_chat_app: Any,
) -> None:
    fake_chat_app.answers = [(409, {"detail": "A chat named 'Notes' already exists"})]

    rc, _out, err = _run_with_environment(
        {}, "--chat", _DOCS_CHAT_ID, "--new-title", "Notes"
    )

    assert rc == 1
    assert "already exists" in err


def test_a_chat_and_a_title_together_are_refused(monkeypatch: Any) -> None:
    """Two addresses for one chat is a mistake in the call, not something to pick between.
    ``argparse`` is what refuses it, so nothing reaches the chat app."""
    with pytest.raises(SystemExit) as refused:
        _run_with_environment(
            {}, "--chat", _DOCS_CHAT_ID, "--title", "Docs Chat", "--new-title", "Notes"
        )
    assert refused.value.code == 2


def test_the_chat_id_is_found_by_the_exact_title_alone() -> None:
    chats = rename_chat.chats_listed(
        _listing(("agent-1", "Docs Chat"), ("agent-2", "docs chat"))
    )
    assert chats is not None
    assert rename_chat.chat_id_titled(chats, "Docs Chat") == "agent-1"
    assert rename_chat.chat_id_titled(chats, "Docs") is None
    assert rename_chat.chats_listed({"chats": "nope"}) is None
    assert rename_chat.chats_listed(None) is None
