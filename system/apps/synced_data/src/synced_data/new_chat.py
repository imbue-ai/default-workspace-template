"""Starting a new chat from the page, through the workspace shell.

The page's own way to hand the shell a text (``shell:start-with-text``) runs the launcher's primary text action,
which on a stock workspace sends to the main chat. A question from this app (add a source, change one, debug a
failed sync) belongs in a chat of its own, so the app asks the shell's layout service to open the chat app's
``new`` launch path, whose text becomes a new chat's first message, on the screen of the person who clicked.
"""

import json
import os
import urllib.error
import urllib.request
from typing import Final

# The shell's layout service, which every agent's window commands talk to over loopback.
SHELL_URL: Final[str] = os.environ.get(
    "MINDS_WORKSPACE_SERVER_URL", "http://127.0.0.1:8000"
).rstrip("/")
_LAYOUT_OP_ROUTE: Final[str] = "/api/layout/broadcast"
# The chat app and its launch path that makes a new chat with a first message (system/apps/chat/app.toml).
CHAT_APP: Final[str] = "chat"
NEW_CHAT_LAUNCH: Final[str] = "new"
_SHELL_TIMEOUT_SECONDS: Final[float] = 30.0


class NewChatError(Exception):
    """The new chat could not be started; the message says why, in the person's terms."""


def start_new_chat(
    text: str, client_id: str | None, shell_url: str = SHELL_URL
) -> None:
    """Open a new chat whose first message is ``text``, on client ``client_id``'s screen (the shell picks when None)."""
    args: dict[str, object] = {
        "app": CHAT_APP,
        "launch": NEW_CHAT_LAUNCH,
        "params": {"message": text},
        "if_present": "new",
    }
    if client_id:
        args["client"] = client_id
    request = urllib.request.Request(
        f"{shell_url}{_LAYOUT_OP_ROUTE}",
        data=json.dumps({"op": "open", "args": args, "requester": None}).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=_SHELL_TIMEOUT_SECONDS):
            return
    except urllib.error.HTTPError as error:
        detail = error.read().decode("utf-8", errors="replace").strip()[:300]
        raise NewChatError(
            f"The workspace couldn't start a chat: {detail or error.code}"
        ) from error
    except (urllib.error.URLError, OSError) as error:
        raise NewChatError(
            "The workspace isn't answering right now. Try again in a minute."
        ) from error
