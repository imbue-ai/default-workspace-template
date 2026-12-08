"""Whether the workspace's agents load their provider accounts' cloud connections, read and changed where the app
that holds the setting keeps it.

A provider account can have third-party services connected on the provider's own side, which an agent can load in
place of the connections made through the workspace. Whether the workspace's agents do is the setting of one of the
workspace's apps, which names the path that reads and changes it in its manifest (``cloud_connections_path``). The
shell passes the owner's read and write there over loopback, so the app keeps the one place the setting is written
and a client outside the workspace, which cannot call the app itself, still reaches it. The shell names no app: it
asks whichever registered app declares the path.

The path answers ``{"is_enabled"}``, to a ``GET`` and to a ``PUT`` whose body is the same.
"""

from collections.abc import Sequence
from typing import Any
from typing import Final

import httpx
from loguru import logger

from imbue.imbue_common.pure import pure
from imbue.system_interface.shell.data_types import AppInventoryEntry
from imbue.system_interface.shell.errors import CloudConnectionsUnavailableError
from imbue.system_interface.shell.errors import CloudConnectionsUnsupportedError

IS_ENABLED_FIELD: Final[str] = "is_enabled"

# One loopback request an app answers from two small files; an app that takes longer than this has hung.
CLOUD_CONNECTIONS_TIMEOUT_SECONDS: Final[float] = 10.0
# What an app from before the path answers a request to it with.
_NO_SUCH_ROUTE_STATUSES: Final[frozenset[int]] = frozenset({404, 405})
_NOT_THE_SETTING_DETAIL: Final[str] = (
    "The app that holds the cloud connections setting answered something other than the setting."
)


@pure
def cloud_connections_url(entries: Sequence[AppInventoryEntry]) -> str:
    """Where the workspace's cloud connections setting is read and changed: the registered URL of the first app
    that declares the path, plus the path. Raises ``CloudConnectionsUnsupportedError`` when no registered app
    declares one, which is a workspace whose app has not registered under a template that has the path."""
    for entry in entries:
        if entry.row.cloud_connections_path is not None:
            return f"{str(entry.row.url).rstrip('/')}{entry.row.cloud_connections_path}"
    raise CloudConnectionsUnsupportedError(
        "No app of this workspace holds a cloud connections setting the workspace can read and change."
    )


def _setting_answered(response: httpx.Response, url: str) -> bool:
    """Whether the connections are on, out of the app's answer.

    A path the app does not serve raises ``CloudConnectionsUnsupportedError``: that is an app from before the
    setting. Any other answer that is not the setting (another status, another shape, a field that is no switch)
    raises ``CloudConnectionsUnavailableError``.
    """
    if response.status_code in _NO_SUCH_ROUTE_STATUSES:
        raise CloudConnectionsUnsupportedError(
            "The app that holds the cloud connections setting is from before it could be read and changed here."
        )
    if response.status_code != httpx.codes.OK:
        logger.warning("The cloud connections setting at {} answered {}", url, response.status_code)
        raise CloudConnectionsUnavailableError(
            f"The app that holds the cloud connections setting answered {response.status_code}."
        )
    try:
        body: Any = response.json()
    except ValueError as e:
        raise CloudConnectionsUnavailableError(_NOT_THE_SETTING_DETAIL) from e
    is_enabled = body.get(IS_ENABLED_FIELD) if isinstance(body, dict) else None
    if not isinstance(is_enabled, bool):
        raise CloudConnectionsUnavailableError(_NOT_THE_SETTING_DETAIL)
    return is_enabled


def _exchange(method: str, url: str, body: dict[str, bool] | None) -> bool:
    try:
        response = httpx.request(method, url, json=body, timeout=CLOUD_CONNECTIONS_TIMEOUT_SECONDS)
    except httpx.HTTPError as e:
        logger.warning("Could not reach the cloud connections setting at {}: {}", url, e)
        raise CloudConnectionsUnavailableError(
            "The app that holds the cloud connections setting is not running, or did not answer."
        ) from e
    return _setting_answered(response, url)


def read_cloud_connections(entries: Sequence[AppInventoryEntry]) -> bool:
    """Whether the connections are on, as the app that holds the setting answers it."""
    return _exchange("GET", cloud_connections_url(entries), None)


def change_cloud_connections(entries: Sequence[AppInventoryEntry], is_enabled: bool) -> bool:
    """Turn the workspace's cloud connections on or off, and answer whether they are then on."""
    return _exchange("PUT", cloud_connections_url(entries), {IS_ENABLED_FIELD: is_enabled})
