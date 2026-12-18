"""The callback of a sign-in in the owner's own browser, on its way to the latchkey that waits for it.

Latchkey waits for an authorization code on a loopback server of its own, on a port it carries as the last
dot-separated part of the authorization request's ``state``. The provider sends the code to the owner's browser,
which is not in the sandbox, so the web client carries the callback's query here and the service repeats it to that
server. Where it goes is read from the authorization address the sandbox recorded itself, and never from the
request: a caller chooses what the callback says, and nothing of where it is sent.
"""

import hmac
import http.client
from collections.abc import Mapping, Sequence
from typing import Final
from urllib.parse import parse_qsl, urlencode, urlsplit

from imbue.imbue_common.pure import pure
from loguru import logger

from auth_sandbox.errors import RequestBodyError

# Where latchkey's loopback server takes a callback, unless a service's login names a path of its own; such a
# service is not signed in to in the owner's own browser.
OAUTH_CALLBACK_PATH: Final[str] = "/oauth2callback"
LOOPBACK_HOST: Final[str] = "localhost"
CALLBACK_DELIVERY_TIMEOUT_SECONDS: Final[float] = 10.0
# A callback is a code or a refusal and the ``state``; a provider's longest are a few kilobytes.
MAX_CALLBACK_PARAMETERS_LENGTH: Final[int] = 16 * 1024
_STATE_PARAMETER: Final[str] = "state"
_MAX_PORT: Final[int] = 65535

CallbackParameters = tuple[tuple[str, str], ...]


@pure
def parse_callback_parameters(document: Mapping[str, object]) -> CallbackParameters:
    """The query a callback carried, as the names and values it holds; a field the body holds besides is ignored.

    Raises:
        RequestBodyError: when the body names no query string, naming the field and never its value.
    """
    parameters = document.get("parameters")
    if (
        not isinstance(parameters, str)
        or not parameters
        or len(parameters) > MAX_CALLBACK_PARAMETERS_LENGTH
    ):
        raise RequestBodyError("'parameters' must be a query string")
    try:
        # A JSON string may hold a lone surrogate, which neither the comparison of the ``state`` nor the request
        # to latchkey's server can encode.
        parameters.encode("utf-8")
    except UnicodeEncodeError as e:
        raise RequestBodyError("'parameters' must be a query string") from e
    return tuple(parse_qsl(parameters, keep_blank_values=True))


@pure
def _state_among(parameters: Sequence[tuple[str, str]]) -> str | None:
    for name, value in parameters:
        if name == _STATE_PARAMETER:
            return value
    return None


@pure
def state_of_authorization_url(authorization_url: str) -> str | None:
    """The ``state`` latchkey put into the authorization address, or None for an address that carries none."""
    return _state_among(parse_qsl(urlsplit(authorization_url).query))


@pure
def carries_state(parameters: Sequence[tuple[str, str]], expected_state: str) -> bool:
    """Whether a callback answers the authorization request whose ``state`` is ``expected_state``, compared in
    constant time."""
    state = _state_among(parameters)
    return state is not None and hmac.compare_digest(
        state.encode("utf-8"), expected_state.encode("utf-8")
    )


@pure
def loopback_port_of_state(state: str) -> int | None:
    """The port latchkey waits on, which is the last dot-separated part of its ``state``, or None for a ``state``
    that ends in no port."""
    port = state.rpartition(".")[2]
    if not (port.isascii() and port.isdigit()) or not 0 < int(port) <= _MAX_PORT:
        return None
    return int(port)


def deliver_to_loopback(
    port: int, parameters: Sequence[tuple[str, str]], timeout_seconds: float
) -> bool:
    """Repeat a callback to latchkey's loopback server, and say whether the server answered, whatever it answered.

    A server that is gone, or that does not answer in ``timeout_seconds``, did not: the login has ended. Nothing
    of the callback is logged.
    """
    connection = http.client.HTTPConnection(
        LOOPBACK_HOST, port, timeout=timeout_seconds
    )
    try:
        connection.request("GET", f"{OAUTH_CALLBACK_PATH}?{urlencode(parameters)}")
        connection.getresponse().read()
    except (OSError, http.client.HTTPException) as e:
        logger.info(
            "The sign-in's loopback server on port {} did not answer the callback: {}",
            port,
            type(e).__name__,
        )
        return False
    finally:
        connection.close()
    return True
