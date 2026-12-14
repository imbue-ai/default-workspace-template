"""Rename a chat through the chat app: the one an agent is running in, one named by id, or one
found by its title.

Three ways to say which chat, and every one of them ends in the same
``POST /api/chats/<id>/rename`` on the chat app, whose own guards decide (a name another chat
already has, a chat still converging, the services agent):

- ``--chat <id>``: that chat, by id. An agent naming another chat uses this.
- neither ``--chat`` nor ``--title``: the chat the caller is running in, from ``MINDS_CHAT_ID``
  (an agent the chat app created) or else ``MNGR_AGENT_ID`` (an agent that is its own chat). So
  an agent asked to rename the chat it is in needs neither the chat's id nor its title, which
  is what makes the rename survive the chat having been renamed before.
- ``--title <old title>``: the chat titled exactly that, found in ``GET /api/chats``. For an app
  whose ``display_name`` changed: every window's "Chat about this app" opens the chat about the
  app, titled ``<display_name> Chat`` when it is made (the multiplayer spec, section 9). The
  button finds that chat again by the ``app_chat`` label it carries, whatever its title; the
  title is what no longer matches the app, so the chat under the old title is renamed to the
  new one (the ``build-app`` skill, "Renaming an app"), which also keeps a chat from before the
  label, found by its title alone, findable.

The chat app is reached as ``message_chat.py`` reaches it: its registry row, else the fixed
fallback.

A chat's name is not display only -- it is the mngr name too, so renaming a chat renames its
agent and moves its tmux session, which is why the chat app and not this script owns the
write.

Exit codes:
    0  -- renamed, or no chat carries the old title (nothing to do)
    1  -- the chat app refused the rename (the reason is printed)
    2  -- nothing said which chat to rename, or the chat app could not be reached or answered
          no listing

Standard-library only, like ``message_chat.py`` beside it (whose chat-app helpers it imports),
so it runs under a plain ``python3``.
"""

from __future__ import annotations

import argparse
import os
import sys
import urllib.parse
from pathlib import Path
from typing import IO

from workspace_bare_scripts.message_chat import (
    ChatAppUnreachableError,
    chat_app_url,
    get_json,
    post_json,
)

CHATS_PATH = "/api/chats"

# The environment says which chat the caller is running in: the chat's id on an agent the chat
# app created, the agent's own id on one that is its own chat (as ``request_secret.py`` reads
# it). Order matters: a chat that has handed off between agents has an id of its own that is no
# longer the agent's.
CHAT_ID_ENVIRONMENT_VARIABLES = ("MINDS_CHAT_ID", "MNGR_AGENT_ID")

EXIT_OK = 0
EXIT_REFUSED = 1
EXIT_UNREACHABLE = 2


def current_chat_id(environ: dict[str, str]) -> str | None:
    """The id of the chat the caller runs in, or None when the environment names none."""
    for variable in CHAT_ID_ENVIRONMENT_VARIABLES:
        value = environ.get(variable, "").strip()
        if value:
            return value
    return None


def chats_listed(listing: object) -> list[object] | None:
    """The chats of a ``GET /api/chats`` answer, or None for a body of another shape (no listing at all)."""
    if not isinstance(listing, dict) or not isinstance(listing.get("chats"), list):
        return None
    return listing["chats"]


def chat_id_titled(chats: list[object], title: str) -> str | None:
    """The id of the listed chat titled exactly ``title``, or None."""
    for chat in chats:
        if (
            isinstance(chat, dict)
            and chat.get("title") == title
            and isinstance(chat.get("chat_id"), str)
        ):
            return chat["chat_id"]
    return None


def rename_chat_by_id(
    base_url: str, chat_id: str, new_title: str, stdout: IO[str], stderr: IO[str]
) -> int:
    """Rename the chat ``chat_id`` to ``new_title`` through the chat app at ``base_url``, and answer the
    script's exit code (the module docstring): what was done goes to ``stdout``, a refusal or a chat app
    that could not be reached to ``stderr``."""
    try:
        answer = post_json(
            base_url,
            f"/api/chats/{urllib.parse.quote(chat_id, safe='')}/rename",
            {"title": new_title},
        )
    except ChatAppUnreachableError as exc:
        print(str(exc), file=stderr)
        return EXIT_UNREACHABLE
    if answer.status != 200:
        print(f"the chat app refused the rename: {answer.detail}", file=stderr)
        return EXIT_REFUSED
    print(f"renamed chat {chat_id} to {new_title!r}", file=stdout)
    return EXIT_OK


def rename_chat(
    base_url: str, title: str, new_title: str, stdout: IO[str], stderr: IO[str]
) -> int:
    """Rename the chat titled exactly ``title`` to ``new_title`` through the chat app at ``base_url``, and
    answer the script's exit code (the module docstring): what was done goes to ``stdout``, a refusal or a
    chat app that could not be reached or answered no listing to ``stderr``."""
    try:
        listed = get_json(base_url, CHATS_PATH)
    except ChatAppUnreachableError as exc:
        print(str(exc), file=stderr)
        return EXIT_UNREACHABLE
    if listed.status != 200:
        print(
            f"the chat app answered HTTP {listed.status} to the chat listing",
            file=stderr,
        )
        return EXIT_UNREACHABLE
    chats = chats_listed(listed.body)
    if chats is None:
        print("the chat app answered no listing", file=stderr)
        return EXIT_UNREACHABLE
    chat_id = chat_id_titled(chats, title)
    if chat_id is None:
        print(f"no chat is titled {title!r}; nothing to rename", file=stdout)
        return EXIT_OK
    return rename_chat_by_id(base_url, chat_id, new_title, stdout, stderr)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Rename a chat: the one you are running in (the default), one named by id, or the one "
            "titled exactly --title."
        )
    )
    which = parser.add_mutually_exclusive_group()
    which.add_argument(
        "--chat",
        metavar="CHAT_ID",
        help="The id of the chat to rename ($MINDS_CHAT_ID, or the id of an agent that is its own chat).",
    )
    which.add_argument(
        "--title",
        help="The exact title of the chat to rename, for a chat whose id is not known.",
    )
    parser.add_argument("--new-title", required=True, help="The title to give the chat")
    return parser


def main(
    argv: list[str] | None = None,
    environ: dict[str, str] | None = None,
    stdout: IO[str] = sys.stdout,
    stderr: IO[str] = sys.stderr,
) -> int:
    args = _build_parser().parse_args(argv)
    resolved_environ = dict(os.environ) if environ is None else environ
    base_url = chat_app_url(resolved_environ, Path.cwd())
    if args.title is not None:
        return rename_chat(base_url, args.title, args.new_title, stdout, stderr)
    chat_id = args.chat or current_chat_id(resolved_environ)
    if chat_id is None:
        print(
            "nothing says which chat to rename: pass --chat, or run this from inside a chat "
            "(MINDS_CHAT_ID or MNGR_AGENT_ID in the environment)",
            file=stderr,
        )
        return EXIT_UNREACHABLE
    return rename_chat_by_id(base_url, chat_id, args.new_title, stdout, stderr)
