import time
from abc import ABC
from abc import abstractmethod
from collections.abc import Mapping
from enum import auto
from typing import Final

import httpx
from loguru import logger
from pydantic import ConfigDict
from pydantic import Field

from imbue.imbue_common.enums import UpperCaseStrEnum
from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.mutable_model import MutableModel
from imbue.imbue_common.pure import pure
from share_gateway.materials import ShareMaterials

# The connector gets this long to answer one request; the library waits 8 seconds for the service, which includes
# one connector attempt.
CONNECTOR_TIMEOUT_SECONDS: Final[float] = 5.0
# An answer slower than this is warned about, since the connector is degrading before it times out.
_SLOW_ANSWER_SECONDS: Final[float] = 2.0
_REFUSED_STATUSES: Final[frozenset[int]] = frozenset({400, 413, 422})
_RATE_LIMITED_STATUS: Final[int] = 429


class ConnectorAnswer(UpperCaseStrEnum):
    """What the connector's answer to one request means for the entry it carried."""

    ACCEPTED = auto()
    REFUSED = auto()
    RETRY = auto()
    RATE_LIMITED = auto()
    UNREACHABLE = auto()


class ConnectorReply(FrozenModel):
    """The connector's answer to one request, and the status it came with, which the outbox logs."""

    answer: ConnectorAnswer = Field(description="What the answer means for the entry the request carried")
    status: int | None = Field(description="The HTTP status; None when no answer came")


class ConnectorClientInterface(MutableModel, ABC):
    """Posts an outbox entry's body to the connector's inbox routes."""

    @abstractmethod
    def post(self, materials: ShareMaterials, path: str, body: Mapping[str, object]) -> ConnectorReply:
        """POST ``body`` to the connector's ``path`` with the share's relay token; never raises."""


class HttpConnectorClient(ConnectorClientInterface):
    """Posts to the connector over HTTP."""

    model_config = ConfigDict(arbitrary_types_allowed=True, extra="forbid", frozen=False)

    transport: httpx.BaseTransport | None = Field(
        default=None, frozen=True, description="A test's stand-in for the network; the real one when None"
    )

    def post(self, materials: ShareMaterials, path: str, body: Mapping[str, object]) -> ConnectorReply:
        started_at = time.monotonic()
        client = httpx.Client(transport=self.transport, timeout=CONNECTOR_TIMEOUT_SECONDS)
        with client:
            try:
                response = client.post(
                    f"{materials.connector_url}{path}",
                    json=dict(body),
                    headers={"Authorization": f"Bearer {materials.relay_token}"},
                )
            except (httpx.TimeoutException, httpx.ConnectError) as e:
                logger.debug("Failed to reach the connector for {} ({})", path, type(e).__name__)
                return ConnectorReply(answer=ConnectorAnswer.UNREACHABLE, status=None)
            # Any other failure, a body that cannot be decoded included, may pass. A malformed connector URL in
            # share.env is refused before any request, outside ``HTTPError``.
            except (httpx.HTTPError, httpx.InvalidURL) as e:
                logger.debug("Failed to post {} to the connector ({})", path, type(e).__name__)
                return ConnectorReply(answer=ConnectorAnswer.RETRY, status=None)
        elapsed_seconds = time.monotonic() - started_at
        if elapsed_seconds > _SLOW_ANSWER_SECONDS:
            logger.warning("Received the connector's answer for {} slowly ({:.1f}s)", path, elapsed_seconds)
        return ConnectorReply(answer=answer_for_status(response.status_code), status=response.status_code)


@pure
def answer_for_status(status: int) -> ConnectorAnswer:
    """What a status means, as the connector's README tells a sender: 200 stops, 400, 413 and 422 can never be
    accepted, and anything else (a 401 a new token may end, a 404 from a connector rolled back, a 5xx) is retried."""
    if status == 200:
        return ConnectorAnswer.ACCEPTED
    elif status in _REFUSED_STATUSES:
        return ConnectorAnswer.REFUSED
    elif status == _RATE_LIMITED_STATUS:
        return ConnectorAnswer.RATE_LIMITED
    else:
        return ConnectorAnswer.RETRY
