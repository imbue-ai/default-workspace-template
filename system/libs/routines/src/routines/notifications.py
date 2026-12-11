"""The Imbue Studio feed, reached through the latchkey gateway as the notify-user script reaches it."""

from collections.abc import Mapping
from typing import Final

import httpx
from latchkey_access.gateway import GatewayAccess
from loguru import logger
from pydantic import Field

from routines.interfaces import NotifierInterface
from routines.primitives import RoutineId

AGENT_ID_ENV: Final[str] = "MNGR_AGENT_ID"
# The workspace message the desktop delivers when the entry is opened; the Routines app's manifest handles it.
SHOW_ROUTINE_MESSAGE_TYPE: Final[str] = "minds:show-routine"
NOTIFY_TIMEOUT_SECONDS: Final[float] = 10.0


def post_agent_notification(
    environ: Mapping[str, str], agent_id: str, title: str | None, message: str, destination: Mapping[str, str] | None
) -> bool:
    """Post one entry to the Imbue Studio feed as ``agent_id``, which may be any agent on this host: a chat agent's
    entry is filed under its chat, and with no destination opening it shows that chat. Answers whether the app took
    it; every failure is logged and swallowed, since a notification is never worth failing a run over."""
    gateway = GatewayAccess.from_environ(dict(environ))
    if gateway is None:
        logger.warning("Skipped a notification: the latchkey gateway environment is not set")
        return False
    if not agent_id:
        logger.warning("Skipped a notification: no agent was named to post it as")
        return False
    headers = {"Content-Type": "application/json", **gateway.headers()}
    payload: dict[str, object] = {"message": message}
    if title is not None:
        payload["title"] = title
    if destination is not None:
        payload["destination"] = dict(destination)
    url = gateway.url(f"/minds-api-proxy/api/v1/agents/{agent_id}/notifications")
    try:
        response = httpx.post(url, json=payload, headers=headers, timeout=NOTIFY_TIMEOUT_SECONDS)
    except httpx.HTTPError as e:
        logger.warning(
            "Skipped a notification: the Imbue Studio app could not be reached ({})",
            e,
        )
        return False
    if response.status_code != 200:
        logger.warning(
            "Skipped a notification: the Imbue Studio app answered {}",
            response.status_code,
        )
        return False
    return True


class GatewayNotifier(NotifierInterface):
    """Posts to the app's per-agent notifications route as the services agent."""

    environ: dict[str, str] = Field(frozen=True, description="The process environment the gateway is named in")

    def notify(self, routine_id: RoutineId, title: str, message: str) -> bool:
        return post_agent_notification(
            self.environ,
            self.environ.get(AGENT_ID_ENV, ""),
            title,
            message,
            {"type": SHOW_ROUTINE_MESSAGE_TYPE, "routine_id": str(routine_id)},
        )
