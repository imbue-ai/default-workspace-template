"""Whether the workspace's agents load their provider accounts' cloud connections, read and changed where the app
that holds the setting keeps it.

A provider account can have third-party services connected on the provider's own side, which an agent can load in
place of the connections made through the workspace. Whether the workspace's agents do is the setting of one of the
workspace's apps, which names the path that reads and changes it in its manifest (``cloud_connections_path``). The
shell passes the owner's read and write there over loopback, so the app keeps the one place the setting is written
and a client outside the workspace, which cannot call the app itself, still reaches it. The shell names no app: it
asks whichever registered app declares the path.

The path answers ``{"is_enabled", "is_changeable"}``, to a ``GET`` and to a ``PUT`` whose body is
``{"is_enabled"}``.
"""

from collections.abc import Sequence
from typing import Any
from typing import Final

import httpx
from loguru import logger

from imbue.imbue_common.pure import pure
from imbue.system_interface.shell.data_types import AppInventoryEntry
from imbue.system_interface.shell.errors import CloudConnectionsRefusedError
from imbue.system_interface.shell.errors import CloudConnectionsUnavailableError
from imbue.system_interface.shell.errors import CloudConnectionsUnsupportedError

IS_ENABLED_FIELD: Final[str] = "is_enabled"
IS_CHANGEABLE_FIELD: Final[str] = "is_changeable"
CLOUD_CONNECTIONS_FIELDS: Final[tuple[str, ...]] = (IS_ENABLED_FIELD, IS_CHANGEABLE_FIELD)

# One loopback request an app answers from two small files; an app that takes longer than this has hung.
CLOUD_CONNECTIONS_TIMEOUT_SECONDS: Final[float] = 10.0
# What an app from before the path answers a request to it with.
_NO_SUCH_ROUTE_STATUSES: Final[frozenset[int]] = frozenset({404, 405})
_DETAIL_FIELD: Final[str] = "detail"
_NOT_THE_SETTING_DETAIL: Final[str] = (
    "The app that holds the cloud connections setting answered something other than the setting."
)
_REFUSED_DETAIL: Final[str] = "The app that holds the cloud connections setting refused the change."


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


def _json_object(response: httpx.Response) -> dict[str, Any] | None:
    try:
        body: Any = response.json()
    except ValueError:
        return None
    return body if isinstance(body, dict) else None


def _setting_answered(response: httpx.Response, url: str) -> dict[str, bool]:
    """The setting out of the app's answer.

    A path the app does not serve raises ``CloudConnectionsUnsupportedError``: that is an app from before the
    setting. A 403 raises ``CloudConnectionsRefusedError`` with the app's own reason. Any other answer that is not
    the setting (another status, another shape, a field that is no switch) raises
    ``CloudConnectionsUnavailableError``.
    """
    if response.status_code in _NO_SUCH_ROUTE_STATUSES:
        raise CloudConnectionsUnsupportedError(
            "The app that holds the cloud connections setting is from before it could be read and changed here."
        )
    if response.status_code == httpx.codes.FORBIDDEN:
        detail = (_json_object(response) or {}).get(_DETAIL_FIELD)
        raise CloudConnectionsRefusedError(detail if isinstance(detail, str) and detail else _REFUSED_DETAIL)
    if response.status_code != httpx.codes.OK:
        logger.warning("The cloud connections setting at {} answered {}", url, response.status_code)
        raise CloudConnectionsUnavailableError(
            f"The app that holds the cloud connections setting answered {response.status_code}."
        )
    body = _json_object(response)
    if body is None:
        raise CloudConnectionsUnavailableError(_NOT_THE_SETTING_DETAIL)
    setting = {name: body.get(name) for name in CLOUD_CONNECTIONS_FIELDS}
    if any(not isinstance(value, bool) for value in setting.values()):
        raise CloudConnectionsUnavailableError(_NOT_THE_SETTING_DETAIL)
    return {name: value is True for name, value in setting.items()}


def _exchange(method: str, url: str, body: dict[str, bool] | None) -> dict[str, bool]:
    try:
        response = httpx.request(method, url, json=body, timeout=CLOUD_CONNECTIONS_TIMEOUT_SECONDS)
    except httpx.HTTPError as e:
        logger.warning("Could not reach the cloud connections setting at {}: {}", url, e)
        raise CloudConnectionsUnavailableError(
            "The app that holds the cloud connections setting is not running, or did not answer."
        ) from e
    return _setting_answered(response, url)


def read_cloud_connections(entries: Sequence[AppInventoryEntry]) -> dict[str, bool]:
    """The setting, as the app that holds it answers it."""
    return _exchange("GET", cloud_connections_url(entries), None)


def change_cloud_connections(entries: Sequence[AppInventoryEntry], is_enabled: bool) -> dict[str, bool]:
    """Turn the workspace's cloud connections on or off, and answer the setting as it then stands."""
    return _exchange("PUT", cloud_connections_url(entries), {IS_ENABLED_FIELD: is_enabled})
