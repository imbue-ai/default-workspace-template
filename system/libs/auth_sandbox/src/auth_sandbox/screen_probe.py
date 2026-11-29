"""Whether the sandbox's Screen answers, which the service's own health route answers with: the web client cannot
ask the Screen itself, whose gate refuses a request from outside that carries no owner session."""

from typing import Final

import httpx2
from loguru import logger
from pydantic import Field

from auth_sandbox.interfaces import ScreenProbeInterface
from auth_sandbox.primitives import HEALTH_ROUTE, SCREEN_SERVICE_URL

# The Screen answers its health route from memory, over loopback.
_PROBE_TIMEOUT_SECONDS: Final[float] = 2.0
_HTTP_OK: Final[int] = 200


class HttpScreenProbe(ScreenProbeInterface):
    """Asks the Screen's health route over loopback, where its gate admits the sandbox itself."""

    health_url: str = Field(
        default=f"{SCREEN_SERVICE_URL}{HEALTH_ROUTE}",
        frozen=True,
        description="The Screen's health route",
    )

    def is_healthy(self) -> bool:
        try:
            response = httpx2.get(self.health_url, timeout=_PROBE_TIMEOUT_SECONDS)
        except httpx2.HTTPError as e:
            logger.trace(
                "The Screen's health at {} did not answer: {}", self.health_url, e
            )
            return False
        return response.status_code == _HTTP_OK
