"""What the app that serves the first run's provider page says as the shell serves its own page.

The page a new workspace's owner sees first is one of the workspace's apps', and so is whether it is still owed.
That app names the path that answers this in its manifest (``first_run_provider_step_path``). The shell asks there
over loopback as it serves its own page, so the page it serves can cover the desktop with the app's page from the
start. Without the answer the shell learns it from a window of that app once one has loaded, which is later. The
shell names no app: it asks whichever registered app declares the path.

The path answers ``{"is_pending": <bool>}`` to a ``GET``, and may add ``"is_avatar_hold_possible_at_load": <bool>``:
whether a page of the app may hold the workspace's avatar out of sight from its first draw (``shell:avatar-hold``),
which the shell's page reads to keep the avatar unseen from its load until a page has said whether it holds it. The
one request carries both, and an answer without the second says no.
"""

from collections.abc import Sequence
from typing import Any
from typing import Final

import httpx
from loguru import logger
from pydantic import Field

from imbue.imbue_common.frozen_model import FrozenModel
from imbue.system_interface.shell.data_types import AppInventoryEntry

# The shell's own page waits on this answer, and the app answers it from small files. An app that has not
# answered by then is starting or has hung, and says whether the page is owed once a window of it has loaded.
FIRST_RUN_PROVIDER_STEP_TIMEOUT_SECONDS: Final[float] = 0.5
_IS_PENDING_FIELD: Final[str] = "is_pending"
_IS_AVATAR_HOLD_POSSIBLE_AT_LOAD_FIELD: Final[str] = "is_avatar_hold_possible_at_load"


class FirstRunPageApp(FrozenModel):
    """The app whose first-run provider page is owed, as the shell's page needs it to find that app's origin."""

    name: str = Field(description="The app's registered name")
    label: str = Field(description="The app's origin label; empty on a row from before labels")
    url: str = Field(description="The app's registered loopback URL")


class FirstRunProviderStepAnswer(FrozenModel):
    """What the app that declares a ``first_run_provider_step_path`` answered, read as the shell's page needs it."""

    app_owing_provider_page: FirstRunPageApp | None = Field(
        description="The app, when it says the first run's provider page is still owed; None otherwise"
    )
    is_avatar_hold_possible_at_load: bool = Field(
        description="Whether a page of the app may hold the workspace's avatar out of sight from its first draw"
    )


NO_FIRST_RUN_PROVIDER_STEP_ANSWER: Final[FirstRunProviderStepAnswer] = FirstRunProviderStepAnswer(
    app_owing_provider_page=None, is_avatar_hold_possible_at_load=False
)


def _answer_body(response: httpx.Response, url: str) -> dict[str, Any] | None:
    """The app's answer as a JSON object, or None (logged) for anything else."""
    if response.status_code != httpx.codes.OK:
        logger.warning("The first-run provider step at {} answered {}", url, response.status_code)
        return None
    try:
        body: Any = response.json()
    except ValueError as e:
        logger.warning("The first-run provider step at {} answered something that is no JSON: {}", url, e)
        return None
    if not isinstance(body, dict):
        logger.warning("The first-run provider step at {} answered something that is no object", url)
        return None
    return body


def _is_pending_answered(body: dict[str, Any], url: str) -> bool:
    """Whether the answer says the page is owed. An answer that does not say so as a boolean reads as not owed."""
    is_pending = body.get(_IS_PENDING_FIELD)
    if not isinstance(is_pending, bool):
        logger.warning("The first-run provider step at {} answered without saying whether it is pending", url)
        return False
    return is_pending


def _is_avatar_hold_possible_at_load_answered(body: dict[str, Any], url: str) -> bool:
    """Whether the answer says a page may hold the avatar from its first draw. Absent, as an app that does not know
    the fact answers, reads as no; so does a value that is no boolean."""
    if _IS_AVATAR_HOLD_POSSIBLE_AT_LOAD_FIELD not in body:
        return False
    is_possible = body[_IS_AVATAR_HOLD_POSSIBLE_AT_LOAD_FIELD]
    if not isinstance(is_possible, bool):
        logger.warning("The first-run provider step at {} answered a hold of the avatar that is no boolean", url)
        return False
    return is_possible


def ask_first_run_provider_step(entries: Sequence[AppInventoryEntry]) -> FirstRunProviderStepAnswer:
    """Ask the first registered app that declares the path, in one request, what it says of the first run.

    No app owes the page and no page may hold the avatar when no registered app declares the path, when it does
    not answer in time, and when it answers an error or something that is no JSON object.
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
            return NO_FIRST_RUN_PROVIDER_STEP_ANSWER
        body = _answer_body(response, url)
        if body is None:
            return NO_FIRST_RUN_PROVIDER_STEP_ANSWER
        app = FirstRunPageApp(name=str(entry.row.name), label=entry.row.label, url=str(entry.row.url))
        return FirstRunProviderStepAnswer(
            app_owing_provider_page=app if _is_pending_answered(body, url) else None,
            is_avatar_hold_possible_at_load=_is_avatar_hold_possible_at_load_answered(body, url),
        )
    return NO_FIRST_RUN_PROVIDER_STEP_ANSWER
