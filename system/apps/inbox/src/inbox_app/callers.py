"""Who may call which of the inbox's routes, read from the identity header the proxy that admitted a request
stamped (``imbue.app_sdk.identity``), as the chat app reads it.

A request with no header came through no proxy: a program inside the workspace, which counts as the owner. A
header that does not parse raises the app SDK's ``InvalidIdentityHeaderError``, which the request guard answers with
a 400. Must be called while a request is being served.
"""

from typing import Final

from flask import request

from imbue.app_sdk.identity import IDENTITY_HEADER
from imbue.app_sdk.identity import is_owner_participant
from imbue.app_sdk.identity import parse_identity_header
from inbox_app.data_types import RefusalCode
from inbox_app.errors import CallerRefusedError

IN_WORKSPACE_ONLY_DETAIL: Final[str] = "Only a program inside this workspace can call this."
OWNER_ONLY_DETAIL: Final[str] = "Only the owner of this workspace can call this."


def refuse_unless_inside_the_workspace() -> None:
    """Refuse a request a proxy stamped, whoever it vouches for: every page's request, the owner's included,
    reaches the app through a proxy, so this keeps the senders' routes to the workspace's own programs."""
    if parse_identity_header(request.headers.get(IDENTITY_HEADER)).is_header_present:
        raise CallerRefusedError(RefusalCode.IN_WORKSPACE_ONLY, IN_WORKSPACE_ONLY_DETAIL)


def refuse_unless_owner() -> None:
    """Refuse a request from anyone but the owner: a visitor or a visiting agent the proxy vouched for."""
    if not is_owner_participant(parse_identity_header(request.headers.get(IDENTITY_HEADER))):
        raise CallerRefusedError(RefusalCode.OWNER_ONLY, OWNER_ONLY_DETAIL)
