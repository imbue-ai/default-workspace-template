"""Whether the workspace still owes its owner the first run's provider page, asked of the app that serves it.

The page a new workspace's owner sees first is one of the workspace's apps', and so is whether it is still owed.
That app names the path that answers this in its manifest (``first_run_provider_step_path``). The shell asks there
over loopback as it serves its own page, so the page it serves can cover the desktop with the app's page from the
start. Without the answer the shell learns it from a window of that app once one has loaded, which is later. The
shell names no app: it asks whichever registered app declares the path.

The path answers ``{"is_pending": <bool>}`` to a ``GET``.
"""

from collections.abc import Sequence
from typing import Any
from typing import Final

import httpx
from loguru import logger
from pydantic import Field

from imbue.imbue_common.frozen_model import FrozenModel
from imbue.system_interface.shell.data_types import AppInventoryEntry

# The shell's own page waits on this answer, and the app answers it from one small file. An app that has not
# answered by then is starting or has hung, and says whether the page is owed once a window of it has loaded.
FIRST_RUN_PROVIDER_STEP_TIMEOUT_SECONDS: Final[float] = 0.5
_IS_PENDING_FIELD: Final[str] = "is_pending"


class FirstRunPageApp(FrozenModel):
    """The app whose first-run provider page is owed, as the shell's page needs it to find that app's origin."""

    name: str = Field(description="The app's registered name")
    label: str = Field(description="The app's origin label; empty on a row from before labels")
    url: str = Field(description="The app's registered loopback URL")


def _is_pending_answered(response: httpx.Response, url: str) -> bool:
    """Whether the app's answer says the page is owed. Anything that is not such an answer reads as not owed."""
    if response.status_code != httpx.codes.OK:
        logger.warning("The first-run provider step at {} answered {}", url, response.status_code)
        return False
    try:
        body: Any = response.json()
    except ValueError as e:
        logger.warning("The first-run provider step at {} answered something that is no JSON: {}", url, e)
        return False
    is_pending = body.get(_IS_PENDING_FIELD) if isinstance(body, dict) else None
    if not isinstance(is_pending, bool):
        logger.warning("The first-run provider step at {} answered without saying whether it is pending", url)
        return False
    return is_pending


def app_owing_first_run_provider_page(entries: Sequence[AppInventoryEntry]) -> FirstRunPageApp | None:
    """The app that says the first run's provider page is still owed, or None.

    None when no registered app declares the path, when the first one that does says the page is not owed, and when
    it does not say so in time.
    """
    for entry in entries:
        path = entry.row.first_run_provider_step_path
        if path is None:
            continue
        url = f"{str(entry.row.url).rstrip('/')}{path}"
        try:
            response = httpx.get(url, timeout=FIRST_RUN_PROVIDER_STEP_TIMEOUT_SECONDS)
        # A registered URL is kept as it was given, and one httpx cannot parse is no HTTPError.
        except (httpx.HTTPError, httpx.InvalidURL) as e:
            logger.debug("Could not ask the first-run provider step at {}: {}", url, e)
            return None
        if not _is_pending_answered(response, url):
            return None
        return FirstRunPageApp(name=str(entry.row.name), label=entry.row.label, url=str(entry.row.url))
    return None
